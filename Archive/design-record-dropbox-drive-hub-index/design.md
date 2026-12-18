# Indexed Dropbox and Google Drive storage in the Hub

**Completed December 18, 2026.**
Alice on Google Drive and Bob on Dropbox exchanged Files changes and linked second devices through the Hub.
The four-device runs covered both Bob being online and Bob returning after Alice’s first device went offline.
The separate allocation dispute experiment used a fake Drive.
We deferred batching and cheaper Dropbox creates.
[#318](https://github.com/benjaminy/small-sea-collective/issues/318) tracks [redundant signal reads](watcher.md).
The questions under "Not covered yet" remain open.
Background: [the design sketch](../../Documentation/dropbox-drive-hub-design.md) (why A, and the four experiment runs) and [the reads note](../../Documentation/dropbox-drive-reads.md) (what each provider does).

## Decisions so far

| Question | Decision |
|---|---|
| How the announcement says "use the index" | The protocol decides: `dropbox` and `gdrive` mean an index, `r2` a base URL. One function, shared by every Hub read path, makes that mapping. No `read_route_kind` field; we reconsider only with a concrete reason. |
| Batching | Deferred (December 18), along with cheaper Dropbox creates (callers declaring names unique, section 3). The timed run measured both costs: Dropbox's three-step create is about six times a compare-and-swap, and a publication costs about 16 seconds on Dropbox and 7 on Drive. Signal reads took about half the cumulative time in measured storage operations. Measure publication latency again after reducing redundant reads. |
| Drive's index file ID | Its own allocation column, `index_file_id`, written by the Manager. (Superseded: parsing it from the read URL stopped working once 2b made the ID exist before any read URL does.) |
| Drive's setup race | 2b: the Manager allocates with IDs Drive generated, which it gets through the Hub. Setup checks what's there after a 409 and never regenerates IDs. Team creation and acceptance stay offline by leaving a Drive berth unallocated. |
| Drive v2 and testing-mode sign-in | Both accepted for R&D, as separate risks. Keep the stale-etag probe (`probe_gdrive_cas.py`) as an opt-in regression check; find out whether the app can leave testing mode without a full verification, since `drive.file` is a non-sensitive scope. |

## What the Hub has to do

For a berth on Dropbox or Drive, the owner's Hub keeps `link-index.yaml`, which maps each path to an anonymous URL, and a teammate's Hub reads by looking paths up in it.
The experiment's `IndexedBerth` does the owner's half by path, without knowing cod-sync; `IndexReader` does the reader's half.
The Hub needs those two pieces plus:

1. setup that creates the berth's folder and index, and records the index's URL, without two devices creating two indexes;
2. every own-berth write going through the index: cod-sync objects, `signals.yaml`, and runtime artifacts;
3. peer reads, invitation reads and bootstrap reads through the index;
4. a Drive adapter that works at all: compare-and-swap through v2, files in a shared folder instead of `appDataFolder`, and IDs from the index instead of name lookups.

## 1. Where the index code lives

A new `IndexedStorageAdapter` implements today's adapter interface (`download`, `upload_overwrite`, `upload_fresh`, `upload_if_match`) on top of a raw Dropbox or Drive adapter, the way `IndexedBerth` sits over `DropboxIndexRaw` and `DriveIndexRaw`.
The raw adapters gain the small operations the experiment used.
Everything above the adapter (`upload_to_cloud`, `_bump_berth_signal`, runtime artifacts) keeps calling the same four methods.
The index rules (adding entries with compare-and-swap, a lost reply, Drive's create-only, Dropbox's three-step create, the empty-file contract) live in one place with one set of micro tests.
(The alternative, index upkeep inside each adapter, would repeat the retry and recovery logic twice.)

## 2. Setup

`enable_public_reads()` runs only at explicit setup and returns a URL that the Hub records in `berth_cloud_allocation.read_url`.
Every push calls explicit setup first (`ensure_cloud_ready` in the Manager's NoteToSelf and team pushes, and in ssc-files' sync), so on every device setup runs again and again; it must be idempotent, and two devices running it must end up with one index.

### Dropbox: idempotent because every name is fixed

The berth's folder is a path (the allocation's `location`), and the index's path in it is fixed.
Setup uploads an empty index in `add` mode; if one exists, it keeps it.
It then lists or creates the index's shared link, and reuses an existing one when Dropbox reports `shared_link_already_exists`.
Two devices running setup at once, whether or not their NoteToSelf replicas have synchronized, end with the same index and the same URL.
So Dropbox needs no coordination, and the first build covers it.

### Drive: two devices can create two indexes

On Drive, a folder and the index are found by ID, and a create always makes a new file.
A conditional `read_url` writeback arbitrates only between writers on one database.
Two devices whose NoteToSelf replicas haven't synchronized can each create a folder and an index, each record its own in its own database, each publish through its own, and only then synchronize, leaving two indexes that each hold publications the other lacks.
The existing check for multiple allocation rows wouldn't catch this, since both devices changed the same row.

Two ways out, neither tested:

- **2a: the allocating device finishes setup before the allocation is usable elsewhere.**
  The Manager that creates the allocation runs setup and records the folder and index before its NoteToSelf push carries the row to sibling devices.
  A sibling whose row has no read URL reports "setup incomplete" instead of creating anything.
  The open part is how the Hub tells the allocating device's setup call from a sibling's, since both call the same endpoint.
- **2b: the allocation carries IDs generated in advance.**
  Drive's `files.generateIds` returns IDs that a later create may use, and a second create with the same ID fails with `409`, which the reads probe confirmed for files.
  If the Manager asked the Hub for a folder ID and an index ID when it allocates (the Hub makes the provider call; the Manager records the result), every device's setup would create the same two files, and the second create of each would fail harmlessly.
  This makes setup idempotent the way Dropbox's fixed names do.
  Unknowns: whether a pre-generated ID works for a folder, whether such IDs expire before use, and what the allocation needs to store (the folder ID fits `location`; the index ID would be a second value).

Either way, no device deletes an index it finds it lost to: once an index may have received publications, it is evidence to keep until someone understands what happened.

Recommendation: 2b, since it removes the coordination problem rather than managing it.
The probe (`probe_index_reads.py`, December 12, one test account) found that it works for both files the berth needs: a folder created with a generated ID succeeded, a second create with the same ID returned `409 A file already exists with the provided ID`, and the same held for an index file created inside that folder.
Still unknown: whether generated IDs expire if unused for a while, which matters because the allocation and the first setup may be days apart.

### Before setup finishes

Ordinary I/O also materializes storage, but only explicit setup may create the index.
An upload, a download or a signal bump on an indexed berth whose allocation has no read URL fails with a new `CloudSetupIncompleteExn` (a `CloudStorageRequiredExn`, reason `cloud_setup_incomplete`).
Creating objects before the index exists would recreate the invisible publication that the fourth run fixed.

## 3. Writes through the index

| Mode | Path not in the index | Path in the index, empty file | Path in the index, with bytes |
|---|---|---|---|
| `upload_fresh` (create-only) | create, then add the entry; on Dropbox, the three steps | finish the create: write over the empty file with compare-and-swap | conflict |
| `upload_if_match` | conflict | conflict | overwrite with compare-and-swap; the entry doesn't change |
| `upload_overwrite` | create as above; if another device created it first, overwrite theirs | write over the empty file | overwrite |

Callers: cod-sync's `SmallSeaStore` (create-only for bundles and links; create-only or compare-and-swap for the head), `_bump_berth_signal` (create-only for the first `signals.yaml`, then compare-and-swap), and `upload_runtime_artifact` (overwrite or compare-and-swap).

**The empty-file contract.**
An interrupted three-step create on Dropbox leaves an empty file, with or without an entry.
The wrapper treats an empty file as absent everywhere: an owner's `download` reports it absent, a create finishes it, and a reader treats an empty object as absent.
So the wrapper refuses a zero-byte upload on an indexed berth.
No current caller uploads zero bytes: cod-sync objects, `signals.yaml` and runtime artifacts all have content, and encrypted uploads are never empty.

**Every Dropbox create takes three steps** in the first build, bundles and links included.
The adapter sees only paths, and the experiment's shortcut for random names came from the caller.
Measure what the extra upload and read cost per publication; one request per publication would later let the caller declare its names unique.

**Paths that differ only in case.**
Dropbox paths are case-insensitive, but index keys are not.
If one device creates `L-1.yaml` and another then creates `l-1.yaml`, the second create reports a conflict, as it should, but leaves a second index entry naming the same file.
The index therefore assumes callers never use two paths that differ only in case.
Today's callers meet that: cod-sync generates lowercase hexadecimal names and rejects uppercase ones.
The wrapper reserves the index's own path under any spelling.

**Caches.**
The owner's Hub caches each berth's index on the backend, since it builds a new adapter for every operation; the cache is keyed by allocation ID, account and location, so a replaced allocation never sees the old one's entries.
A reader's cache is keyed by the index URL it read, for the same reason.
Both refresh on a miss.
A reader merges each index it fetches into the entries it already knows, since entries are only ever added; replacing them would let a fetch that finished late hide entries a newer fetch had found.

## 4. Reads

**Peer reads.** `_download_peer_file_for` gains an index branch: look the path up in a cached copy of the teammate's index, refresh it by the rules the experiment tested, and fetch the URL anonymously, following redirects one at a time, over HTTPS, and only to the provider's own hosts.

**Which misses are polls.**
The client says so: `/peer_cloud_file` takes `expect_present`, which `PeerSmallSeaStore` sets for links and bundles.
Without it, a miss is a poll: the Hub reports the path absent and fetches the index again at most every 10 seconds.
With it, the Hub fetches the index again and keeps retrying for up to 90 seconds.
The Hub's own `signals.yaml` reads are polls.

**ETags.**
The Hub uses peer etags to notice change (`get_peer_core_signal_etag`, and cod-sync's head reads), and `_download_from_read_url` fails a read with no ETag.
The probe (December 12) found:
- **Dropbox** serves an ETag from `dl.dropboxusercontent.com` (such as `1797085277371661d`); two reads of the same bytes got the same ETag, and an overwrite changed it.
- **Drive** serves no ETag from `drive.usercontent.google.com`, only `Last-Modified`.

So the reader uses the response's ETag if there is one (Dropbox) and otherwise a SHA-256 of the bytes (Drive), which detects change but can't be sent back to the provider; a reader never does.
Dropbox serves these files as `application/binary`, not `application/octet-stream`; the reader refuses only HTML, so that is fine.

**Invitations and bootstrap.** Both `proxy_cloud_file` and `bootstrap_cloud_file` read Dropbox and Drive objects through the index.

**What goes.** The Dropbox branches in `_download_peer_file_for` and `proxy_cloud_file` read a teammate's folder with the reader's own token, which assumes everyone shares one Dropbox account.

## 5. The Drive adapter

- **Compare-and-swap** moves to the v2 API's `If-Match`, as `_put_if_match` does in the experiment; v3 ignores preconditions silently.
- **Folder.** `appDataFolder` can't be shared, so the berth's location becomes an ordinary folder that the app creates and shares with anyone holding the link (and see section 2 for who creates it).
- **IDs** come from the index, so `path_metadata` (a per-account cache of name→ID shared by every berth on the account) goes away for indexed berths.

## 6. Tests

Micro tests run against fakes of the providers' HTTP APIs (respx, as the existing Dropbox adapter tests do), covering the index rules, the three write modes, the empty-file contract, setup run twice, the pre-setup refusal, and reads with and without `expect_present`.
`Experiments/real_providers/` stays the opt-in check against the real services.

## Order of work

1. Probe: ETags on anonymous Dropbox and Drive downloads, and Drive folders created with generated IDs.
2. Settle Drive's setup (section 2).
3. The wrapper and Dropbox end to end, including interrupted creates and `signals.yaml`.
4. Drive, and a demonstration that two independently signed-in devices extend the same chain, with an experiment that uses two real NoteToSelf replicas and delays their synchronization during setup.
5. Invitations and new-device bootstrap.
6. Measure publication times, and decide on batching.

Step 3 doesn't depend on step 2, so it was built first.

## Built so far

- `small_sea_hub/adapters/indexed.py`: `IndexedStorageAdapter` (the owner's side, for Dropbox), `IndexReader` (a teammate's side), and `read_route_kind`.
- `SmallSeaDropboxAdapter` gained the raw operations; the backend wraps every Dropbox adapter in `IndexedStorageAdapter`, refuses ordinary I/O before setup (`cloud_setup_incomplete`), and reads Dropbox and Drive read URLs through the index.
  The Dropbox branches that read with the reader's own token are gone.
- `/peer_cloud_file` and `/cloud_proxy` take `expect_present`; cod-sync's peer and proxy stores send it for links and bundles.
- Micro tests: `packages/small-sea-hub/tests/test_indexed_dropbox.py`, against a stateful fake of the Dropbox endpoints, and two in cod-sync's `test_hub_stores.py`.
- Opt-in: `Experiments/real_providers/test_hub_index_adapter.py`, the Hub's adapter and reader against the real Dropbox, passed on December 12 (one run, one test account): setup twice, creates, compare-and-swap, overwrite, a reader catching up on a path its cached index lacked, a stopped create finished by the next one, and two devices creating one path at once (the loser got `path/conflict/file`).
- `probe_index_reads.py` (step 1); results in sections 2 and 4.

- Drive (step 4): `SmallSeaGDriveAdapter` is now the raw Drive operations (the `appDataFolder` adapter is gone); `IndexedStorageAdapter` has a branch for providers whose owner also reads through the index.
  Setup creates the folder and index with the allocation's generated IDs and checks the existing file after a 409.
  The Hub's `POST /manager/cloud_storage/{id}/drive_ids` returns two generated IDs; the allocation gained `index_file_id` (NoteToSelf shared schema 61), which allocation snapshots carry.
  The Manager's allocation functions raise `DriveIdsRequired` on a Drive account without IDs; team creation and acceptance leave the berth unallocated, and the NoteToSelf push, route preparation and reconciliation fetch the IDs and allocate.
- Micro tests: `test_indexed_gdrive.py` (a stateful fake of Drive in `tests/fake_google_drive.py`), an end-to-end test in `test_cloud_api.py` (IDs from the endpoint, allocation, `cloud_setup_incomplete` before setup, setup, upload, owner read, anonymous read), and the Manager's `test_drive_allocation.py`.

The two-device experiment ([Experiments/drive_two_devices](../../Experiments/drive_two_devices/README.md)) ran on December 12 against the fake Drive.
Two devices that allocate before syncing end with two folders and a pause, which each device resolves; a shared allocation gives one folder.
It also found that a device whose folder lost can't publish to the chosen one afterwards, for reasons that aren't about Drive: its Core chain diverges from its sibling's and nothing joins them.

- Opt-in: `test_hub_indexed_gdrive`, in the same file, passed against the real Drive on December 18 (one run, one test account, 38 seconds), with folder and index IDs from `generate_ids`:
  - setup twice gave one URL and one index file, so sharing the folder a second time is harmless;
  - creates, compare-and-swap and overwrite behaved, and two overwrites left one file;
  - Bob caught up on a path his cached index lacked;
  - after Alice overwrote a head Bob had read, his next anonymous download (0.4 seconds later) returned the new bytes, so this run saw no stale cache;
  - a create that stopped after its file and before its index entry read as absent to the owner and to Bob, the next create succeeded, and the stopped create's file remained in the folder;
  - of two devices creating one path at once, one won, the other got "another device created it first", and its file was deleted.

- The original two-person scenario passed on December 18 with Alice on the real Drive and Bob on the real Dropbox, one device each (`Experiments/real_providers/test_two_people.py`, one run, 170 seconds); see [its README](../../Experiments/real_providers/README.md#providers).
  This ran the Hubs' routes and the Manager's allocation end to end, including Drive IDs through the Hub, Bob's acceptance of Alice's invitation, and a sender-key distribution left in Bob's berth and read by Alice.

- Identity bootstrap (step 5): a joining device reads NoteToSelf through the berth's index, which the welcome bundle's descriptor names as its read URL; `/bootstrap/cloud_file` takes `expect_present`.
  Micro tests in the Hub's `test_bootstrap_decryption.py` and the Manager's `test_identity_join_r2.py`.
  The four-device two-person runs (bob-online and bob-offline) passed on the real Drive and Dropbox on December 18, 943 seconds together.
  Alice's second device used a refresh token from its own sign-in (same app, same Google account) and published into the folder and index her first device's sign-in had created, so under `drive.file` a second sign-in reaches the first one's files.
  Bob's second device reused his Dropbox refresh token.
- Measured (step 6), December 18, one timed four-device run on the real Drive and Dropbox: a Dropbox create takes about 6.5 seconds against 1.1 for a compare-and-swap, so the three-step create costs about six times as much; a Drive create takes about 3 seconds against 1.
  A publication (bundle, link, head) costs roughly 16 seconds on Dropbox and 7 on Drive in provider calls.
  The [experiment](../../Experiments/real_providers/README.md#providers) attributed about half the cumulative time in measured operations to `signals.yaml` reads.
  The Hubs work concurrently, so this does not tell us how much faster the run would be without redundant reads.
  Batching and cheaper Dropbox creates are deferred until the watcher is fixed and the run is measured again (see "Decisions so far").

Not covered yet:
- Drive: whether unused generated IDs expire;
- invitations and linked-device bootstrap through Dropbox or Drive, other than as the four-device run exercised them;
- micro tests of the NoteToSelf push and route-preparation paths fetching Drive IDs (reconciliation's is tested);
- a Drive create whose index write fails leaves a file no index names; nothing cleans it up;
- a failed OAuth refresh can return HTTP 500 outside the Drive IDs endpoint ([#321](https://github.com/benjaminy/small-sea-collective/issues/321)).
