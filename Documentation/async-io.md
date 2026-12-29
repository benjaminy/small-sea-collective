# Async I/O in Small Sea

Small Sea is moving its I/O to async code, so that one slow Hub, storage provider, or Git command does not stall everything else a process is doing.
New async code uses [AnyIO](https://anyio.readthedocs.io/) on the asyncio backend: task groups for background work, cancel scopes for timeouts and shielding.
FastAPI, Starlette, and httpx already run on AnyIO.
This note records the rules the first async code settled on, and the questions it left open.
The design discussion is [issue #188](https://github.com/benjaminy/small-sea-collective/issues/188).

The rules come from code that already follows them:
Cod Sync's transfers and async Git modules (`packages/cod-sync/cod_sync/`),
the Hub session (`packages/small-sea-client/small_sea_client/client.py`),
and the Hub's peer watcher (`packages/small-sea-hub/small_sea_hub/server.py`).
Tide Table (`packages/tide-table/`) was written before we chose AnyIO and still uses plain asyncio.
It is a finished demo, and we left it as it is.

## Interface shape

Cod Sync publication and fetch, its store interface, and Hub session calls are async-only.
They live in `cod_sync.protocol`, `cod_sync.store`, and `small_sea_client.client`.
Local Git work stays synchronous in `cod_sync.repo`, `cod_sync.git`, and `cod_sync.verify`.
Their async versions live beside them in `cod_sync.async_repo`, `cod_sync.async_git`, and `cod_sync.async_verify`, because CodSync runs Git without blocking the event loop.
An async module shares its sync twin's exceptions, result types, and pure helpers, and imports them rather than copying them.
No method is sometimes awaitable and sometimes not.

## Who owns what

**HTTP clients.**
The caller creates one `httpx.AsyncClient` whose `base_url` is the Hub, and passes it to every session, store, and signer it builds.
The caller closes the client, after stopping everything that uses it.
The client's timeout must outlast the longest watch the caller asks for, because the Hub holds a watch open until something changes.
(Tide Table uses the watch timeout plus 30 seconds.)

The Manager and Files open Hub clients per call (`_hub_http` in the Manager and `hub_http` in Files).
Their web routes, scripts and micro tests can enter through different event loops.
Closing each client at the end of its call keeps connections on the loop that opened them.

**Streamed responses and temporary files.**
A call that opens a streamed download, or makes a temporary directory, finishes with it before returning.
Neither outlives the call, even when the call is cancelled.

**Background tasks.**
Background tasks run in a task group, and whoever owns the task group stops them by cancelling it.
The `async with` block that holds the group does not end until every task in it has finished.
Stop tasks before closing the HTTP client they use, and before the Hub they talk to shuts down.
When tasks feed one another, nest their task groups so the ones that start work stop first.

The Hub's lifespan owns one task group.
The peer watcher runs in it, and so do the ntfy listeners, which session routes start through `app.state.task_group`.
Shutting the Hub down cancels the group.

## Git commands

Cod Sync runs Git with `anyio.open_process`, in Git's own process group.
When the caller cancels, or the call fails while Git still runs, Cod Sync sends SIGTERM to the whole group, waits up to five seconds, then sends SIGKILL to anything still running.
It does this inside `anyio.CancelScope(shield=True)`, so the cancellation does not cut the stop short.
The cancellation reaches the caller only after every process in the group has exited.

SIGTERM comes first because Git then removes its lock files, such as `index.lock`.
A SIGKILL would leave them behind, and the next write would fail.
The signal goes to the whole group because Git starts children (ssh, hooks, the signing program), and a child left running could hold Git's output pipes open or outlive Git unnoticed.

## Cancelling around durable changes

A single Git command may be cancelled; the rule above stops it cleanly.
A change that takes several steps and must not stop halfway — a merge that runs Git and then records its result, for example — runs in a shielded cancel scope while it holds its lock:

```python
async with store.lock:
    with anyio.CancelScope(shield=True):
        await store.merge(teammate_id)
```

A cancellation that arrives during the merge waits until the shielded block ends, and the caller sees it then.
The lock is released either way.

A shielded block also ignores the deadlines of the scopes around it.
If the change waits on the network, as a merge does when it asks the Hub to sign its commit, a dead Hub keeps the change waiting forever.
Do not fix that with a deadline around the whole block:
it could expire after Git has changed the repository but before the result is recorded, which is the half-finished state the shield exists to prevent.
Put the deadline on the network step alone, such as the HTTP client's timeout on the signing request, and only on a step whose failure the change already handles, the way it handles a failed Git command.

Tide Table's merge worker (`handle_event` in `spikes/two_teammates_demo.py`) does the same thing in plain asyncio, with a separate task and `asyncio.shield`.
Its conflict resolution (`resolve` in `spikes/caldav_spike.py`) does not wait for the shielded task when its caller is cancelled.
The caller returns at once, while the resolution still holds the lock and is using the repository.

## Local SQLite

Short SQLite reads and writes on local files stay synchronous and run on the event loop.
So do the small file operations of Cod Sync's local-folder store.
We do not use aiosqlite: it runs SQLite in a thread, and that buys nothing for queries this short.

## When a call blocks the event loop

In the long run we want async code throughout.
Where a library has no async version, use a worker process rather than a thread, knowing that stopping the process does not undo a write the provider already received.

For now, keep a synchronous call when the experiment can wait for it.
Change it when something else must run during the wait, or when blocking would put data at risk or invalidate a result.
For example, a peer watcher waiting on an unreachable bucket must still let the Hub answer a local request.
A micro test holds the peer read open and checks that the Hub answers before the read finishes.

Prefer an async client for network I/O and the async Git runner for subprocesses when the caller needs that concurrency.
A worker process can help if a blocking library does expensive work that we need to be able to stop.
AnyIO's `to_process.run_sync` waits for a running call by default.
With `cancellable=True`, cancellation abruptly terminates the worker.
A storage provider that already received a request can still apply the write after the worker dies.

Avoid worker threads unless they buy something the experiment needs.
The Hub watcher uses `_in_thread` as a temporary bridge to blocking adapters.
With `abandon_on_cancel=True`, the watcher can exit while the thread finishes its call.
Revisit that bridge when the adapter changes.
Keeping a thread long term would need a compelling reason specific to that call.

Before introducing an await, check what another task could change during the wait.
While uploads used Sender Keys, for example, two that shared a key had to stay in order from reading its position through saving the advanced key.
If a caller releases a lock on cancellation while a write is still in flight, the next caller can start too soon.
Sometimes keeping a short section synchronous protects the experiment.
The Manager's NoteToSelf push holds a SQLite writer reservation while Git reads the live database.
If it awaited Git there, a second SQLite writer on the event loop could block the task that must release the reservation.

## Event loops in tests

An AnyIO event belongs to the event loop that first waits on it.
Waiting on it from another loop raises an error.
An AnyIO lock on asyncio belongs to no loop, so an object that outlives one loop can keep its locks; TeamManager's per-team locks rely on this.
In production each process has one loop, but each FastAPI `TestClient` starts its own, so an event left in `app.state` by one test can belong to a loop that has already finished.
The Hub creates its watcher lock at each startup.
A watch with a timeout of 0 checks for news and returns without touching the berth's event at all.

## Open questions

- If a caller cancels a publish after sending the head write, what does the next attempt observe when the provider applies that write late?
  A fetch interrupted around a peer-pin update poses a similar question about the local ref.
- Which blocking calls interfere with the next experiment?
  Candidates include a Hub request waiting on cloud storage, a Manager route running local Git, and a Files merge waiting for the Git signing helper to contact the Hub.
