# Dropbox and Drive berths in the Hub: a design sketch

**Status (December 2):** a proposal; nothing is built.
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

## Option A: a per-berth path index (recommended)

The owner's Hub keeps one file per berth, `link-index.yaml`, mapping each path it has written to that object's URL:

```yaml
version: 1
objects:
  latest-link.yaml: https://www.dropbox.com/scl/fi/.../latest-link.yaml?dl=1
  B-3f9c....bundle: https://www.dropbox.com/scl/fi/.../B-3f9c....bundle?dl=1
  signals.yaml: ...
```

The storage announcement carries the index's URL.
A reading Hub fetches the index, looks up the path, and fetches the URL.
It keeps the index in memory and fetches it again only when a path is missing, so a reader that is up to date pays one extra request per new object, not per read.

On the owner's side, when the Hub creates an object at a new path, it makes the object's URL (Dropbox: create a shared link; Drive: build the download URL from the file ID) and adds the entry to the index with a compare-and-swap, retrying on conflict.
Entries are only ever added, so a retry merges by taking the union.
Overwriting an existing path, as for `latest-link.yaml` and `signals.yaml`, keeps its URL on both services and doesn't touch the index.
`upload_to_cloud` returns only after the index has the entry, so by the time cod-sync writes a head naming a new link or bundle, the index already lists them.

Why I prefer it:

- **It covers every path**, including signals, runtime artifacts and chains that don't exist yet, and it keeps cod-sync, ssc-files and the Manager unchanged: they still read by path.
- **It answers "absent" cleanly.**
  A path not in the index is absent.
  The reader never has to interpret Dropbox's HTML page or Drive's `500`.
  It also removes the empty `latest-link.yaml` the experiment needed, because a head that doesn't exist yet simply has no entry.
- **On Drive, it settles which file a path means.**
  Drive allows two files with the same name in a folder.
  With an index, the file a path means is the one the index names, and adding the entry with compare-and-swap gives create-only:
  if two devices create the same path, the one whose index write loses deletes its file and reports a create conflict.
  The owner's Hub can use the index for its own reads and writes too, instead of finding files by name.
- **It fits the R2 shape.**
  R2's explicit setup turns on a public domain and records a read URL; for Dropbox and Drive, explicit setup creates the empty index and its URL, the folder share on Drive, and records the index's URL in the same place.
  Provider quirks stay in the adapters.
- **The index needs no signature of its own.**
  In encrypted mode every envelope is bound to its team, berth and path, so a reader refuses an object fetched from the wrong URL (`publication_not_authentic`).
  Passthrough reads have no such guarantee today, from any provider.
  Anyone who can change Alice's index can already change the objects it points to.

What it costs:

- **Every new object adds an index read and compare-and-swap write** for the owner.
  Publishing a commit creates two new objects, so that is several more API calls on top of the experiment's 7 to 12 seconds.
  A Hub could batch the bundle and link into one index update, but the Hub's upload API handles one path per call.
- **The index grows with every object ever written.**
  At roughly 150 bytes per entry, 10,000 objects make a 1.5 MB index that a reader fetches again whenever it meets a new path.
  Splitting it by path prefix or by period is possible later.
- **Dropbox serves links with `cache-control: max-age=60`.**
  A cache between a reader and Dropbox could serve a stale index for up to a minute.
  The reader would then see a new head naming a link the index doesn't have yet and must treat it as "not yet", not as "missing forever".
  The same cache could serve a stale `latest-link.yaml`, which cod-sync already tolerates.

## Option B: links carried in the chain (the experiment)

cod-sync asks the store for each object's URL and puts the URLs in the signed link, as the experiment does.
It costs no extra file and no extra write, and the URLs are signed.
But it covers only chain objects, so signals and runtime artifacts would still need another mechanism, probably an index like A's.
It also crosses layers in the Hub:
the reading Hub would have to learn URLs either by parsing the cod-sync links it decrypts, which makes the Hub understand cod-sync's format, or from URLs the client sends, which turns the peer endpoint into a general fetcher of whatever URL the client names.
And on Dropbox the next writer needs a lookup to find the previous link's URL.

The `direct_links` hook in cod-sync (commit 0d95e4b) exists for this option.
If we choose A, nothing in production calls it; it can stay for the experiment or go.

## Option C: the reader uses its own account

Untested on both services:
Bob reads Alice's shared Dropbox folder by path with his own Dropbox token, or reads Alice's Drive folder by listing it with Small Sea's API key.
Both need no per-object URLs.
The Dropbox route makes every teammate get a Dropbox account, which is the cost [the reads note](dropbox-drive-reads.md) tries to avoid.
The Drive route ships our API key in every Hub and puts all readers on one project's quota, the rclone lesson.
It is worth a probe only if A turns out too slow or too large.

## How option A fits the Hub and the Manager

1. **Setup.**
   `enable_public_reads()` for `dropbox` and `gdrive` creates the berth's folder (and on Drive shares it with anyone holding the link), creates an empty `link-index.yaml`, gets its URL, and returns that URL.
   The Hub records it in `berth_cloud_allocation`, and the Manager signs it into the next storage announcement, exactly as for R2.
2. **The announcement field.**
   R2's `read_url` means "a base URL; append the path".
   The index URL means something else, so I'd add a separate column, `link_index_url`, rather than let the protocol change what `read_url` means.
   The team schema version goes up.
3. **Writes.**
   The Dropbox and Gdrive adapters gain index upkeep on creates.
   The Gdrive adapter also needs its compare-and-swap moved to the v2 API (it fails today; see the reads note) and its path lookups moved to the index.
4. **Peer reads.**
   `_download_peer_file_for` gains a branch: when the transport has a `link_index_url`, look the path up in a cached index and fetch the URL anonymously.
   The current Dropbox branch, which reads a teammate's folder with the reader's own Dropbox token, assumes everyone shares one Dropbox account and would go.
5. **Invitations and new devices.**
   `proxy_cloud_file` and `bootstrap_cloud_file` read by explicit coordinates; they take the index URL the same way they take `read_url` now.

## Decisions for a human

- A, B, or a probe of C first.
- If A: a separate announcement column, or one "read route" field with a kind.
- Whether the cod-sync `direct_links` hook stays once A is chosen.
- Whether to run A as an experiment first, in `Experiments/real_providers/` against the real services, before touching the Hub.
  I'd do that: it would measure the index's cost on publish time, which is the main unknown, and test the Drive create-only argument above with two racing devices.

## What would change this recommendation

- If an index compare-and-swap per new object makes publishing much slower than it already is, B for chain objects plus a small index for the rest would win.
- If anonymous downloads hit rate limits, every option that reads per object suffers, and C's authenticated reads might do better.
- If Dropbox's 60-second caching shows up in practice, the reader needs a retry rule for "the head names something the index lacks", whichever option we pick.
