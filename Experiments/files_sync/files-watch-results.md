# Automatic sync with the real Files command

`ssc-files watch TEAM FOLDER` keeps one folder in step across Alice's own computers until she presses Ctrl-C.
**Once two computers can verify each other, she needs no sync control for ordinary edits.**
**The first edit on a newly linked laptop also arrives by itself if the Manager is open, with the team connected, on both computers.**
Without that, it never arrived.
The [first-use runs](files-first-use.md) found that B's Manager can close once it has sent the permission to sign that B's first fetch creates.

## Running it

These runs use two watcher processes, two Hub processes, the real signing program and one local MinIO.
From the repository root, with `minio` on the path:

```sh
.venv/bin/python Experiments/files_sync/files_watch_run.py --check first_edit
.venv/bin/python Experiments/files_sync/files_watch_run.py --check open_managers
.venv/bin/python Experiments/files_sync/files_watch_run.py --check everyday
.venv/bin/python Experiments/files_sync/files_watch_run.py --check pauses
.venv/bin/python Experiments/files_sync/files_watch_run.py --check interruptions
.venv/bin/python Experiments/files_sync/files_watch_run.py --check new_key
.venv/bin/python Experiments/files_sync/files_watch_run.py --check idle
```

Since December 29, 2026, `new_key` checks the opposite of what it did before.
A computer that replaces its key no longer uploads old work again, because each delivery carries its older keys too.

Each takes one to three minutes, and they can run at the same time.
Without `--check`, the script sets up both computers and prints a `watch` command for each of two terminals.
Edit the folders it names with any editor.
Type `core` to do the Manager's part of the first handoff, and `quit` to stop.

## The first edit on a newly linked laptop, 2026-12-23

No Manager was running in this run.
The harness called the Manager's code directly where the table says a person did something.

| What happened | What the computers said |
| --- | --- |
| B saved and uploaded its first edit. | B: “Uploaded.” and “Up to date with your storage.” |
| A found the edit but could not verify it. | A: “An update is waiting that this computer can't verify (missing_authority). It was not applied.” |
| 33 seconds passed and nothing changed. | Nothing new on either computer. |
| A person pushed the team from B's Manager. 15 seconds later the edit still had not arrived. | Nothing new. |
| The harness fetched and integrated team changes on A. Neither the Manager's web page nor its command line offered this step. | A applied B's original edit about 2 seconds later. |
| B made a second edit. | It arrived with nobody's help. |

B's Hub delivered its sender key by itself.
What A lacked was B's permission to sign, which travels in Core.
Nothing in this setup publishes or collects Core unless a person asks the Manager to.
Waiting longer would not have helped, and B gave Alice no reason to think anything was wrong.

The Hubs ran their background round every 5 seconds.
A Hub's default is 60, so the sender key could take longer to arrive in ordinary use.

### With a Manager open on both computers

The Manager now [exchanges Core between a person's own computers](../../packages/small-sea-manager/spec.md#sync) by itself.
In the `open_managers` run, B's first edit reached A 11 seconds after B saved it, and nobody touched either Manager after connecting the team.
Both Managers then settled with nothing left to push.
They exchanged every 5 seconds in this run; the default is 60, so expect up to a few minutes.

Building this showed that taking in B's Core used to leave A unable to push Core at all.
A now records both histories, so its next push is accepted.

## Everything else, 2026-12-23

The harness did the Manager's steps first in these runs.

| Try this | Result |
| --- | --- |
| Edit on B, edit on A, delete a file on A | Both edits arrived in about 6 seconds with the same commit and bytes. The deletion arrived. |
| Leave both alone for 8 seconds | No further commits. |
| Stop storage, edit on B, press Ctrl-C on B, restore storage, start B again | A got that same commit with no further edit. |
| Leave another folder manual, with an unsaved edit in it | Its commit, its files and its stored objects did not change. |
| Replace B's folder with an empty one, then put it back | B paused and committed nothing. A kept its files. Sync resumed. |
| Edit different lines without storage | Both computers settled on one version with both edits. |
| Edit the same line without storage | One computer paused, and both versions were kept. After a person ran the two commands it printed, both computers had the merged version. |

A polling interval of 2 seconds was used; the command's default is 15.

The [micro tests](../../packages/ssc-files/tests/test_watch.py) also cover an edit made during a fetch, losing an upload race, a folder that is missing or reassigned, and a manual folder when the readers marker changes.
They use a local folder in place of the Hub and storage.
The [earlier demo](files-auto-sync.md) now runs the same watcher and still passes its checks.

## Interruptions and changed keys, 2026-12-23

| Try this | Result |
| --- | --- |
| Stop B's Hub, edit on B, start the Hub again | B said that it had no saved version yet and left the edit in the folder. The edit arrived once the Hub was back. |
| Edit on both computers and kill Files and its Git on B, seven times at random moments within 5 seconds | The first run got stuck, as described below. After the fix, every edit reached both computers in all six runs. |
| Kill B when Git has combined two edits but not yet committed the result | B finished the merge after restarting, and both computers held the same version. |
| Replace B's sender key while nothing is edited | B uploaded the folder in full again, once, with no new commit. The manual folder was left alone. |

**A kill during a merge used to stop sync for good.**
Git's half-finished merge looked the same as a person merging by hand, so B paused and waited for someone who wasn't there.
In these runs B finished a merge if the staged files matched Git's conflict-free result.
We changed that rule on 2026-12-24.

## Review and rerun, 2026-12-24

A person can leave exactly the same files staged with `git merge --no-commit` while deciding whether to accept them.
Files now pauses on every open merge.
In the `interruptions` run, B paused after restarting, the harness acted for Alice and published the reviewed result, and both computers converged.

Micro tests also replaced a watched folder with a populated directory and changed the registered checkout during exchange.
The watcher stopped without syncing the replacement.
New registrations use absolute paths so starting Files from another directory cannot select a different folder.
The watcher now skips untracked scratch names itself.
Manual status and publish still see them unless Git already ignores them.
We left existing exclude files alone because we cannot tell who added a rule.

Micro tests cover stopping after the folder's upload but before the registry's.
The next start uploads the registry, both when it lists a new folder and when it only needs a fresh upload.

## Traffic while idle, 2026-12-23

Both Hubs and both watchers ran at their default settings, 60 and 15 seconds, for one minute each way.
The counts are MinIO's own, for both computers together.

| Running | Requests a minute, before | Requests a minute, now |
| --- | --- | --- |
| Two Hubs | 33 | 11 |
| Two Hubs and two watchers | 129 | 43 |

Nothing was uploaded and no commit was made.
The Hub used to create the bucket and set its public-read policy again before every read.
It now does that once for each bucket while it runs, and whenever an app asks for setup, as before a push.
All the remaining requests are reads.
With the watchers running, they download 45 KB a minute.

## Waiting on the Hub instead of looking in storage, 2026-12-24

The watcher now waits for the Hub to report a push or a change in the team, and no longer looks in storage every 15 seconds.
With `--ntfy` the harness turns the Hubs' own polling off too, so that only ntfy tells them of changes.

| Running, for both computers together | Requests a minute |
| --- | --- |
| Two Hubs, polling every 60 seconds | 13 |
| The same Hubs and two watchers | 13 |
| Two Hubs with ntfy and no polling | 0 |
| The same Hubs and two watchers | 0 |

With `--ntfy`, the checks `everyday`, `open_managers`, `pauses`, `interruptions`, `new_key` and `idle` passed.
In `everyday`, an edit reached the other folder in 4.7 and 4.9 seconds.
Each watcher still looks at its own folder once a second.
Without ntfy, a change waits for the Hub's next poll, up to 60 seconds at the default setting, where the watcher used to find it within about 15.

## The Manager waits on the Hub too, 2026-12-25

An open Manager used to check the team's stored Core every 60 seconds for changes from Alice's other computers.
It now waits for the Hub to report news of the team.
In `open_managers`, B's first edit after linking, which A can't use until both Managers have exchanged B's signing key, reached A in:

| Setup | Seconds |
| --- | --- |
| Before, ntfy only, Managers checking every 5 seconds | 13 |
| Now, ntfy only | 4 |
| Now, Hubs polling every 5 seconds | 11 |

Each number is from one run.
While nobody edits, two open Managers add no storage requests with ntfy and no polling.
With Hubs polling every 60 seconds they add 2 a minute for both computers together, 16 instead of 14.
That is probably each Hub reading one more small signal file, because an open Manager gives it another session to watch.

With `--ntfy`, `first_edit`, `everyday`, `new_key` and `idle` passed as well.
One `idle --ntfy` run failed first, because the harness combined Core on A without telling A's Hub, as the Manager does.
The harness now tells it.

## What got in the way

- **Correction, 2026-12-24.** B can attach a folder if Alice knows its name.
  In the `pauses` run B used `fetch Garden plans --from-self`, then `checkout ROOT PARTICIPANT Garden plans PATH`, then `merge Garden plans --from-self`.
  Fetch creates the local Git repository that checkout needs.
  The harness no longer merges the registry privately before checkout.
  In the [later first-use run](files-first-use.md), `fetch Garden --from-self` listed the names on B.
- **Running the printed commands takes several long arguments.**
  `publish` wants the Files directory and participant ID, although `watch`, `push` and `merge` read them from the configuration.

## Limits

- The harness did all the linking and Manager work, and scripted all the edits.
  No person has used the command.
- An editor could still write to a file at the moment Git replaces it.
  Use disposable folders.
- Ctrl-C reaches Git as well as Files.
  Stopping in the middle of applying an update has not been tried.
- The watcher compares directories only within one run.
  It cannot detect a replacement made before startup or guarantee that a directory stays put during a Git command.
- A kill while Git is halfway through writing a file could leave a shortened file, which the next start would save as an edit.
  None of the kills hit that moment.
  No Git lock files were left behind either; one would make Git refuse until a person removes it.
- The key replacement was simulated on B, without removing a teammate.
- Not tried: two watchers on one folder.

## What to change next

- **The Manager has to be open and connected on both computers.**
  If it isn't, B still says “Uploaded” and gives no hint that A can't use the edit.
- **Alice can still get stuck if she makes different team decisions on two computers before pushing either.**
  For example, she invites Bob on A and Carol on B.
  Both are kept, but the second computer can't push, and the Manager offers no way to combine them.
  An invitation made on one computer and pushed does reach the other.

Pausing on overlapping edits should stay, because someone has to choose.
