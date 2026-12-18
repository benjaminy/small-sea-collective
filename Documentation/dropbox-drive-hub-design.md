# Dropbox and Drive berths in the Hub: a design sketch

This December 11 sketch compares the alternatives before implementation.
The [completed design record](../Archive/design-record-dropbox-drive-hub-index/design.md) covers the Hub implementation and the December 18 runs.
An experiment of option A beside option B passed all four checks on both services; with batched index updates, A costs the writer 1 to 2 more seconds per publication than B (see "Results").
It builds on the probes and the direct-link experiment in [Teammate reads on Dropbox and Google Drive](dropbox-drive-reads.md), and on the read URL from [Public reads on Cloudflare R2](r2-public-reads.md).

## The problem

On Dropbox and Drive, a teammate can read an object anonymously only through a URL that the provider assigned to that object.
The reader can't turn a path into that URL.
The Hub's peer reader works by path: cod-sync, ssc-files and the Manager ask it for `{teammate, berth, path}`, and it fetches that path from the teammate's announced storage (`_download_peer_file_for` in `backend.py`).
So something has to tell a reading Hub which URL holds each path.

The experiment answered this for one cod-sync chain: each link carries its bundle's URL and the previous link's URL.
But peers read more than one chain's links and bundles:

- **Several chains per berth.**
  ssc-files keeps a registry chain and one chain per niche, each under its own path prefix, so a berth has one `latest-link.yaml` per chain, and new niches appear over time.
- **`signals.yaml`**, which the owner's Hub overwrites with compare-and-swap and teammates poll.
- **Runtime artifacts in Core**, such as `runtime/redistribution/{target}/{sender}.json`, which the reader finds by computing the path.
  No chain names them.

Chain-carried links cover none of these.
A teammate polling `signals.yaml` or the Manager computing a redistribution path already knows the path it wants; only the Hub, which resolves paths for all three callers, is in a position to turn it into a URL.

## Option A: a per-berth path index (recommended)

The owner's Hub keeps one file per berth, `link-index.yaml`, mapping each path it has written to that object's URL:

```yaml
version: 1
objects:
  latest-link.yaml:
    url: https://www.dropbox.com/scl/fi/.../latest-link.yaml?dl=1
    file: id:...
  B-3f9c....bundle:
    url: https://www.dropbox.com/scl/fi/.../B-3f9c....bundle?dl=1
    file: id:...
```

Each entry also carries the provider's ID for the file, which the owner's devices use on Drive (below).

The storage announcement carries the index's URL.
A reading Hub fetches the index, looks up the path, and fetches the URL.
It fetches only over HTTPS from the provider's own hosts (for Dropbox, `dropbox.com` and `dropboxusercontent.com`; for Drive, `drive.google.com` and `drive.usercontent.google.com`), and it follows redirects one at a time, checking each destination before sending anything to it, so an index can't send it to an arbitrary server.

On the owner's side, when the Hub creates an object at a new path, it makes the object's URL (Dropbox: create a shared link; Drive: build the download URL from the file ID) and adds the entry to the index with a compare-and-swap, retrying on conflict.
Entries are only ever added, so a retry merges by taking the union.
Overwriting an existing path, as for `latest-link.yaml` and `signals.yaml`, keeps its URL on both services and doesn't touch the index.
`upload_to_cloud` returns only after the index has the entry, so by the time cod-sync writes a head naming a new link or bundle, the index already lists them.

### When the reader fetches the index again

A path missing from the reader's cached index means different things depending on why the reader asked:

- **The reader has evidence the path exists.**
  A head names a link, or a link names a bundle.
  The index the reader holds is older than the head, so it fetches the index again, and keeps retrying for a while if the path is still missing (a cache may be serving an old index; see the costs below).
- **The reader is polling for something that may not exist.**
  `signals.yaml` on a quiet berth, or the head of a niche nobody has created.
  Fetching the whole index on every such poll would make an idle teammate download it again and again.
  The reader reports the path absent from its cached index, and refreshes that index at most once per interval.

The Hub's peer reader sees only paths, so it can't tell the two cases apart by itself.
One way: the Hub treats `latest-link.yaml` and `signals.yaml` as polls, and every other path as named by something it already read.
Another: the reading client says which case it is in.
The experiment should test both cases before we choose.

### On Dropbox, a create writes its bytes last

On Dropbox the owner's devices read and overwrite by path, and a file has to exist before it has a URL to index.
So if a Hub stopped between creating a file and adding its entry, the owner's devices would see the file while teammates wouldn't.
For a first `latest-link.yaml` or `signals.yaml` that lasts: later writes overwrite the file in place and never add the missing entry.

So a create on Dropbox takes three steps:
create an empty file in `add` mode, make sure the index names whatever file is at the path, then write the bytes with a compare-and-swap on the empty file.
If the Hub stops partway, it leaves an empty file, with or without an entry, and an empty file means "not created yet" to every reader.
The next device to create the path finds the file, adds an entry naming that file's own ID, and writes its bytes.
Adding that entry is safe because Dropbox paths are unique, so the file there is the one the index must name; if the first Hub is only slow, its own retry finds its file ID in the entry and carries on.
The cost is one more upload and one more read on each create of a fixed path, and no caller can create an empty object at such a path.
Bundles and links have random names that no other device creates, so they skip the three steps: a stranded one is only wasted storage.

### On Drive, the index decides which file a path means

Drive allows two files with the same name in a folder.
With an index, the file a path means is the one the index names, and adding the entry with compare-and-swap gives create-only.
This works only if every device updates the same index file, so the index's file ID comes from setup and travels with the berth; no device ever finds the index by name.

When two devices create the same path, each creates its own file and then tries to add its entry.
The one whose compare-and-swap finds the path already listed has lost.
It must check which file the entry names before it cleans up:
if a device's index write landed but the reply was lost, its retry finds its own file ID in the entry, and that means it won.
Deleting that file as a losing candidate would break the winning entry.
Only a device that finds another file ID in the entry deletes its own file and reports a create conflict.
The owner's Hub can use the index for its own reads and writes too, instead of finding files by name.

### What the index does and doesn't protect

- **Path binding.**
  In encrypted mode every envelope is bound to its team, berth and path, so a reader refuses an object made for another path (`publication_not_authentic`).
  That doesn't show the object is the current version: an older authentic envelope for the same path still passes that check.
  Before the index, serving an old envelope meant changing what the provider holds at that path.
  With an index, whoever can change the index can point the path at any URL that serves an old envelope; the host restriction above narrows that to URLs on the provider's own hosts.
  Whether readers detect such a rollback by other means (for example cod-sync refusing a head older than one it has seen) is outside this sketch.
  Passthrough reads have no path binding at all, from any provider.
- **Path disclosure.**
  Anyone who gets the index's URL can list every path in the berth.
  Bundle and link names are random, but redistribution paths carry the target's and sender's device key IDs.
  Teammates can compute those paths anyway; the risk is an outsider who obtains the URL, through a leaked invitation, a provider's logs, or a link scanner.
  One remedy to consider later: key the index by an HMAC of each path, with a key only teammates hold, so a reader can look up a path it knows but no one can list them.
- The timing experiment doesn't sign or hide the index.

### Costs

- **Every new object adds an index read and compare-and-swap write** for the owner.
  Publishing a commit creates two new objects, so that is several more API calls on top of the experiment's 7 to 12 seconds.
  A Hub could batch the bundle and link into one index update, but the Hub's upload API handles one path per call.
- **The index grows with every object ever written.**
  At roughly 150 bytes per entry, 10,000 objects make a 1.5 MB index that a reader fetches again whenever it meets a new path.
  Splitting it by path prefix or by period is possible later.
- **Dropbox serves links with `cache-control: max-age=60`.**
  A cache between a reader and Dropbox could serve a stale index for up to a minute.
  The reader would then see a new head naming a link the index doesn't have yet; that is the first case above, so it retries.
  The same cache could serve a stale `latest-link.yaml`, which cod-sync already tolerates.

### Why A

- **It covers every path**, including signals, runtime artifacts and chains that don't exist yet, and it keeps cod-sync, ssc-files and the Manager unchanged: they still read by path.
- **It answers "absent" without guessing.**
  A path not in a fresh index is absent.
  The reader never has to interpret Dropbox's HTML page or Drive's `500`.
  It also removes the empty `latest-link.yaml` the experiment needed, because a head that doesn't exist yet simply has no entry.
  (On Dropbox, an interrupted create can leave an empty head, which readers treat the same way.)
- **It gives Drive create-only**, as above.
- **It fits the R2 shape.**
  R2's explicit setup turns on a public domain and records a read URL; for Dropbox and Drive, explicit setup creates the empty index and its URL, the folder share on Drive, and records the index's URL in the same place.
  Provider quirks stay in the adapters.

## Option B: links carried in the chain (the experiment)

cod-sync asks the store for each object's URL and puts the URLs in the signed link, as the experiment does.
It costs no extra file and no extra write, and the URLs are signed.
But it covers only chain objects, so signals and runtime artifacts would still need another mechanism, probably an index like A's.
It also crosses layers in the Hub:
the reading Hub would have to learn URLs either by parsing the cod-sync links it decrypts, which makes the Hub understand cod-sync's format, or from URLs the client sends, which turns the peer endpoint into a general fetcher of whatever URL the client names.
And on Dropbox the next writer needs a lookup to find the previous link's URL.

The `direct_links` hook in cod-sync (commit 0d95e4b) exists for this option.
It stays through the experiment, as B's baseline.
If A wins and the experiment is the hook's only caller, we then decide whether keeping B runnable justifies a hook in cod-sync.

## Option C: the reader uses its own account or our API key

- **Drive: listing with Small Sea's API key works.**
  The reads probe found a file by name in a link-shared folder with only an API key, including a file created after the folder was shared, and downloaded it.
  It needs no per-object URLs and no index.
  Its costs: every Hub ships our API key, all readers share one project's quota (the rclone lesson), and names in a folder aren't unique, so the reader must handle two files with the same name.
  It is Drive's fallback if A fails there.
- **Dropbox: reading by path with Bob's own token is untested.**
  It would make every teammate get a Dropbox account, which is the cost [the reads note](dropbox-drive-reads.md) tries to avoid.

## How option A would fit the Hub and the Manager

1. **Setup.**
   `enable_public_reads()` for `dropbox` and `gdrive` creates the berth's folder (and on Drive shares it with anyone holding the link), creates an empty `link-index.yaml`, gets its URL, and returns that URL.
   The Hub records it in `berth_cloud_allocation`, and the Manager signs it into the next storage announcement, exactly as for R2.
2. **The announcement's read route.**
   One read route per announcement, with a kind and a URL, replacing R2's `read_url`:
   kind `base_url` means "append the path" (R2 today), and kind `index_url` means "look the path up".
   Two nullable columns would leave every reader to decide what it means when both are set.
   The team schema version goes up, but not until the experiment has decided between A and B; the experiment takes the route as an argument.
3. **Writes.**
   The Dropbox and Gdrive adapters gain index upkeep on creates.
   The Gdrive adapter also needs its compare-and-swap moved to the v2 API (it fails today; see the reads note) and its path lookups moved to the index.
4. **Peer reads.**
   `_download_peer_file_for` gains a branch for kind `index_url`: look the path up in a cached index, refresh it by the rule above, and fetch the URL anonymously from an allowed host.
   The current Dropbox branch, which reads a teammate's folder with the reader's own Dropbox token, assumes everyone shares one Dropbox account and would go.
5. **Invitations and new devices.**
   `proxy_cloud_file` and `bootstrap_cloud_file` read by explicit coordinates; they take the read route the same way they take `read_url` now.

## Plan: an experiment before the Hub

Run A in `Experiments/real_providers/` (`test_link_index.py`, `index_stores.py`), with B on the same services as the comparison.
For each, measure two times per publication:
how long until the writer reports success, and how long until an anonymous reader can fetch everything the new head names.
The 7 to 12 seconds recorded so far measure only the first.

A is ready for the Hub when the experiment shows four things:

1. **Two Drive writers claiming one path through one index.**
   Setup provisions one index and gives its file ID to both devices; they create the same path with different bytes at once.
   Exactly one reports success, and both owners and the anonymous reader retrieve the winner's bytes.
   A writer whose index update lands but who doesn't get the reply finds its own file ID on retry and reports success, without deleting anything.
2. **Index misses with and without evidence.**
   A reader that sees a head naming a link its cached index lacks catches up.
   A reader polling for a path nobody has created doesn't download the index on every poll.
3. **Publication and read times** that don't make A clearly worse than B.
4. **A writer that stops after creating a first head.**
   On Dropbox, a writer creates `latest-link.yaml` and stops before any index update, losing everything it held in memory.
   A fresh writer retries, and then the owner and an anonymous reader fetch the same chain.

## Results (December 2)

The second full run of `test_link_index.py` passed on both services, one test account each.
The first run passed on Drive and never reached Dropbox, whose access token had expired;
in it, one racing Drive publication stopped before its head write, because the index read checked the index's etag before and after reading it, and the other device wrote in between.
Reading the etag once, before the bytes, is enough: if another device writes in between, the following compare-and-swap fails and the writer reads the index again.
The second run included that change.

- **Two writers claiming one path.**
  Exactly one won on each service.
  On Dropbox, `add` mode refused the second upload (`path/conflict/file`), so the index never had to decide.
  On Drive, both devices created files, the second index write lost, and that device deleted its file: one file with the name remained.
  Both owners and an anonymous reader read the winner's bytes.
  A device whose index write landed while it saw a simulated transport error instead of the reply found its own file ID on retry, reported success, and kept its file.
- **Index misses.**
  Six idle polls, three for a head that didn't exist yet and three for an uncreated niche's head, fetched the index once.
  A reader whose index predated a new head fetched the index once more and caught up.
  A new reader walked a two-link chain in 5 requests, one of them the index.
- **Races in cod-sync chains.**
  In both races on both services, the loser wrote its head and lost: Dropbox refused it with `path/conflict/file` and Drive v2 with an etag mismatch, and a first head on Drive lost through the index.
- **Times,** in seconds from the start of each publication, for three commits each:

  | | Dropbox A | Dropbox B | Drive A | Drive B |
  |---|---|---|---|---|
  | writer reports success | 11.4–11.6 | 8.3–8.7 | 8.8–9.9 | 5.2–5.4 |
  | reader holds the new head and all it names | 14.0–14.4 | 10.2–10.7 | 11.8–12.8 | 7.2–7.4 |

  A costs the writer about 3 seconds more per publication on Dropbox and 4 on Drive, from one index read and compare-and-swap for each of the two new objects (we haven't measured the split).
  Once the writer is done, a reader needs about 2.5 seconds on either option, so the index adds little on the reading side.
  The reader in this test started after the writer returned and fetched the head every half second, so these times are when the reader finished, not the moment the objects became readable; a real reader waits for a signal or a notification.

Checks 1 and 2 of the plan hold.
Whether a 40 to 75 percent longer publication is "clearly worse" is a judgment for a human.

### Batched index updates (third run)

In a third run, the owner's store could also hold back the bundle's and the link's index entries and add both in one update just before the head write; a first head's own entry joins that update.
The head write still follows the index update, so a reader never sees a head that names something the index lacks.
All 8 tests passed: the chain test ran per-object and batched on both services, and in all eight races the loser lost at its head write, as before.

| | Dropbox A | Dropbox A batched | Dropbox B | Drive A | Drive A batched | Drive B |
|---|---|---|---|---|---|---|
| writer reports success | 11.9–13.9 | 9.8–10.3 | 8.6–9.5 | 9.4–10.3 | 7.3–7.9 | 5.6–7.3 |
| reader holds the new head and all it names | 14.5–17.0 | 12.7–13.0 | 10.5–11.4 | 12.5–13.2 | 10.3–11.0 | 7.6–9.6 |

Batching saved about 2 seconds per publication on both services.
Batched A cost the writer about 1 second more than B on Dropbox and about 2 seconds more on Drive.
The same option's times moved by up to a second between runs (Dropbox B took 8.3 to 8.7 seconds in the second run), so these differences are rough.

In the Hub, batching needs one of two things:
the Hub's upload API accepts several objects in one call, or the Hub holds a session's index entries across requests until the head write, which is what the experiment imitates.
We prefer the first: one request per publication, naming the objects that belong together and the path to create or conditionally replace last.
The caller knows those facts, and the Hub doesn't need to learn cod-sync's file names.
Holding entries would make "upload succeeded" mean "not visible to teammates yet", depending on what the caller does next, and two publications in one session would share pending entries, which the experiment never tried.

An earlier version of this section said a Hub that stopped while holding entries would cost only storage, since the head never moved.
That is wrong for a first head on Dropbox: in the experiment's stores, the first head was the create that preceded the index update, so a writer stopping there left a head that owners could read and teammates couldn't, and later publications overwrote it without adding its entry.
The stores now create fixed paths on Dropbox as described in "On Dropbox, a create writes its bytes last".
Against a local fake of Dropbox, the new test for this case (check 4) fails with the old create and passes with the new one; the fourth run, below, passed it on both services.

These runs counted a race as passing when exactly one writer reported success.
The test now also requires the loser to fail at its head write with a compare-and-swap conflict, which every loser in these runs did.


### Recovery after a stopped writer (fourth run, December 11)

The fourth run included the three-step create on Dropbox, the crash test (check 4), the stricter race assertions, and the reader's per-hop redirect check.
All 10 tests passed on both services.
The Drive tests passed only after a new sign-in: Google refused to refresh the Drive token from December 2, most likely because it expires refresh tokens after 7 days for apps in testing mode.

| | Dropbox A | Dropbox A batched | Dropbox B | Drive A | Drive A batched | Drive B |
|---|---|---|---|---|---|---|
| writer reports success | 11.8–12.4 | 9.8–10.5 | 8.3–8.8 | 8.0–8.4 | 6.7–6.9 | 4.9–5.4 |
| reader holds the new head and all it names | 14.0–15.3 | 12.3–12.9 | 10.0–10.4 | 11.0–11.4 | 9.6–10.4 | 6.9–7.5 |

Batched A again cost the writer about 1.5 seconds more than B on both services.
The timed publications all extend an existing head, so these times don't include the three-step create, which only a first head pays.

## What would change this recommendation

- If an index compare-and-swap per new object makes publishing or reading much slower, B for chain objects plus a small index for the rest would win.
- If anonymous downloads hit rate limits, every option that reads per object suffers, and Drive's API-key listing might do better there.
- If Dropbox's 60-second caching shows up in practice, readers need longer retries for the first kind of miss, whichever option we pick.
