# Option A in the Hub: design notes

**Status (December 11):** first draft; nothing is decided and nothing is built.
It maps the choices the Hub faces in carrying option A from the experiment into Small Sea, recommends where the evidence points, and marks what is still open.
Background: [the design sketch](../../Documentation/dropbox-drive-hub-design.md) (why A, and the four experiment runs) and [the reads note](../../Documentation/dropbox-drive-reads.md) (what each provider does).

## What the Hub has to do

For a berth on Dropbox or Drive, the owner's Hub keeps `link-index.yaml`, which maps each path to an anonymous URL, and a teammate's Hub reads by looking paths up in it.
The experiment's `IndexedBerth` already does the owner's half by path, without knowing cod-sync; `IndexReader` does the reader's half.
The Hub needs those two pieces plus six things the experiment skipped:

1. setup that creates the berth's folder and index, and records the index's URL;
2. a way for the storage announcement to say "look paths up in this index";
3. every own-berth write going through the index: cod-sync objects, `signals.yaml`, and runtime artifacts;
4. one request per publication, so the bundle's and link's index entries go in one update;
5. peer reads, invitation reads and bootstrap reads through the index;
6. a Drive adapter that works at all: compare-and-swap through v2, files in a shared folder instead of `appDataFolder`, and IDs from the index instead of name lookups.

Each section below takes one of these.

## 1. Where the index code lives

**Option 1a: a wrapper over a raw adapter (recommended).**
A new `IndexedStorageAdapter` implements today's adapter interface (`download`, `upload_overwrite`, `upload_fresh`, `upload_if_match`) on top of a raw Dropbox or Drive adapter, the way `IndexedBerth` sits over `DropboxIndexRaw` and `DriveIndexRaw`.
The raw adapters gain the small operations the experiment used: `create`, `read`, `update`, `discard`, `read_index`, `write_index`, and on Dropbox `entry_at`.
Everything above the adapter (`upload_to_cloud`, `_bump_berth_signal`, runtime artifacts) keeps calling the same four methods.
The index rules (adding entries with compare-and-swap, a lost reply, Drive's create-only, Dropbox's three-step create) live in one place and get one set of micro tests.

**Option 1b: index upkeep inside each adapter.**
Fewer classes, but the same retry and recovery logic twice, and the Drive and Dropbox versions would drift.

## 2. Setup and the index's location

`enable_public_reads()` already runs only at explicit setup and returns a URL that the Hub records in `berth_cloud_allocation.read_url`.
For Dropbox and Drive it would:

- **Dropbox:** create `link-index.yaml` in the berth's folder (`add` mode), create its shared link, and return the link.
- **Drive:** the berth's folder must already be a shared folder (see section 6); create the index file and return its download URL.

Every owner device must update the same index.
On Dropbox the path is fixed, so that's automatic.
On Drive the index's file ID is the shared fact, and **the read URL already contains it** (`drive.google.com/uc?export=download&id=…`), so the owner's devices can take the ID from the recorded URL instead of a new column.
That needs no new Hub write, but it ties the owner's own lookups to the format of a URL meant for readers.
A separate column for the index's file ID is the explicit alternative; it would be a new entry in the spec's table of permitted Hub writes.

**Two devices setting up at once.**
Today's `_writeback_read_url` overwrites unconditionally.
With an index, two devices that set up the same berth at once on Drive would each create an index file, and whichever writeback came second would win while the first device keeps writing to the loser.
The writeback must become conditional (set only if `read_url` is still empty or already equal), and the loser must delete its index and use the winner's.
On Dropbox the second `add` fails, so the loser just reads the existing link.

## 3. How the announcement says "use the index"

The announcement carries `protocol`, `url`, `location` and `read_url`.
A reader needs to know whether `read_url` is a base to append the path to (R2) or an index to look paths up in.

- **3a: a `read_route_kind` field** (`base_url` or `index_url`), signed with the rest.
  The sketch and the teammate's earlier notes chose this.
  It needs a team schema change, a signature-format change, and updates wherever announcements are compared (the Hub's `_require_own_storage_announcement` and the Manager's announcement checks compare all four fields today).
- **3b: the kind follows from the protocol.**
  `dropbox` and `gdrive` always mean an index, and `r2` always means a base URL.
  No schema change.
  It stops working the day one protocol needs both kinds, such as an index on S3 to hide listings.
- **3c: the kind in the URL**, for example a fragment `#index`.
  No schema change and explicit, but it overloads a URL with a meaning no other reader of it would expect.

Recommendation: **3b for the first build, with 3a kept as the planned replacement.**
The AGENTS.md rule is to defer decisions the next step will change, and the first build will show whether anything else wants an index.
This reverses the sketch's choice of an explicit kind, for that reason only.

## 4. Writes through the index

Today's adapter interface has three write modes, and each has a meaning on an indexed berth:

| Mode | Path not in the index | Path in the index |
|---|---|---|
| `upload_fresh` (create-only) | create, then add the entry; on Dropbox, the three steps | conflict |
| `upload_if_match` | conflict | overwrite with compare-and-swap; the entry doesn't change |
| `upload_overwrite` | create as above; if another device created it first, overwrite theirs | overwrite |

Who uses each:

- cod-sync's `SmallSeaStore`: create-only for bundles and links, create-only or compare-and-swap for the head.
- `_bump_berth_signal`: create-only for the first `signals.yaml`, then compare-and-swap.
- `upload_runtime_artifact`: overwrite or compare-and-swap, at fixed paths like `runtime/redistribution/{target}/{sender}.json`.

**Which paths need Dropbox's three-step create.**
The experiment sent only cod-sync heads through it, because the caller knew bundle and link names were random.
The adapter sees only paths.
Options:

- **4a: every create on Dropbox takes three steps.**
  Simple and safe, at one more upload and one more read per bundle and link; we haven't measured what that adds to a publication.
- **4b: the caller says the name is unique.**
  A flag on the upload request; cod-sync sets it for bundles and links.
- **4c: the request in section 5 implies it.**
  Objects in a publication request are unique names by contract; anything uploaded alone takes three steps.

Recommendation: 4c, which falls out of section 5 for free, with 4a as the fallback if section 5 waits.

**The owner's index cache.**
Drive owners look up every file ID in the index, and every create reads the index before its compare-and-swap.
The Hub builds a new adapter for every operation, so a cache has to live on the backend, keyed by berth, and refresh on a miss.
It is Hub-local runtime state, which the Hub may keep without a spec exception.

## 5. One request per publication

The experiment saved about 2 seconds per publication by adding the bundle's and link's entries in one index update just before the head write.
The teammate's notes and the last round settled that the caller should say which objects belong together, rather than the Hub holding entries between requests.
The shape is still open:

- **5a: everything in one HTTP request.**
  `POST /cloud_publication` with the bundle, the link, the head, and the head's expected etag or "create".
  The Hub creates the objects, adds their entries in one update, then writes the head.
  Simple and stateless, but a large bundle travels base64-encoded inside one JSON body, as single uploads already do.
- **5b: upload unlisted, then commit by name.**
  The client uploads the bundle and link with a flag that says "don't index yet", then sends a commit request naming those paths and carrying the head.
  The provider holds the objects between requests, not the Hub; on commit the Hub needs each object's URL and ID again (Dropbox: list or create its link by path; Drive: find the ID by name, which is safe for random names).
  A client that never commits leaves unindexed objects, which cost only storage.
  This costs the commit a lookup per object that 5a doesn't need.

On the cod-sync side, the protocol calls `put_bundle`, `put_link` and `put_latest_link` separately.
Two ways to keep that:

- **5c: `SmallSeaStore` holds the bundle and link on the client** and sends everything with `put_latest_link`.
  The protocol is unchanged, but a bundle failure would surface in the head phase, which changes how cod-sync classifies the failure (a failure before the head write is retryable without settlement; the Hub would have to report "nothing applied" distinctly, as `write_never_applied` already does for conditional writes).
- **5d: an optional store method**, `put_publication(bundle, link, head, expected_etag)`, which the protocol calls when a store has it, as it does for `direct_links` today.
  The phases stay explicit, at the cost of a second publication path inside cod-sync.

Recommendation: decide after a first build without batching.
Per-object A worked in every run and cost the writer about 3 to 4 seconds more than B; a first build that gets the index, reads and Drive right, and adds batching second, would leave this choice until the Hub's own timings exist.
If batching goes in the first build, 5a with 5d is the smallest change I can see.

## 6. The Drive adapter

The current adapter is marked as not fit for cod-sync data, for three reasons the experiment answered:

- **Compare-and-swap** moves to the v2 API's `If-Match`, as `_put_if_match` does in the experiment; v3 ignores preconditions silently.
- **Folder.** `appDataFolder` can't be shared, so the berth's location becomes an ordinary folder that the app creates and shares with anyone holding the link.
  Materialization already writes back a provider-issued locator (`berth_cloud_allocation.location`) conditionally, so creating the folder there fits the existing spec entry.
  Sharing it is a management call, so it belongs with explicit setup (section 2), next to creating the index.
- **IDs** come from the index, so `path_metadata` (today a per-account cache of name→ID, shared by every berth on the account) goes away for indexed berths.

The sign-in scope stays `drive.file`.
Two things to settle with a human first:

- **Drive v2.** Compare-and-swap depends on it alone. We know of no announced end, but should check before building on it.
- **Testing-mode tokens.** Google expired the experiment's refresh token after about a week; every Hub would hit that until the app is verified and published.

## 7. Reads

**Peer reads.** `_download_peer_file_for` gains an index branch: look the path up in a cached copy of the teammate's index, refresh it by the rules the experiment tested, and fetch the URL anonymously, following redirects one at a time and only to the provider's own hosts.
The cache is per teammate and berth, in memory.

**Which misses are polls.**
A miss means "fetch the index again and wait" when the reader has evidence the path exists, and "absent, unless the cached index is old" when it is polling.
The Hub sees only paths.

- **7a: the Hub decides by path.** `signals.yaml` and anything ending in `latest-link.yaml` are polls; everything else is evidence.
  It makes the Hub know a cod-sync file name.
- **7b: the client says so** with a parameter on `/peer_cloud_file`, such as `expect=present`, which `PeerSmallSeaStore` sets for links and bundles.
  The Hub's own `signals.yaml` reads are polls.

Recommendation: 7b; it keeps cod-sync's names out of the Hub, and the default (a poll) is the cheap one.

**ETags.**
`_download_from_read_url` fails a read with no ETag, and the Hub uses peer etags to notice change: `get_peer_core_signal_etag` and cod-sync's head reads compare them.
The experiment's reader didn't need one, and we haven't checked whether Dropbox's or Drive's anonymous downloads return a stable ETag.
If they don't, the Hub can hash the bytes; that works for change detection but not for anything that sends the value back to the provider, and a reader never does.
This needs a probe before the read path is built.

**Invitations and bootstrap.** `proxy_cloud_file` and `bootstrap_cloud_file` take a `read_url` and fetch `{read_url}/{path}`.
They need the same branch.
Bootstrap supports only S3 and R2 today; adding Dropbox and Drive there is part of this work, since a new device of an owner whose NoteToSelf lives on Drive must read it before it has credentials.
(Whether a new device should read its own NoteToSelf through the anonymous route at all, rather than with the owner's credentials once signed in, is a question for whoever owns bootstrap.)

**What goes.** The Dropbox branches in `_download_peer_file_for` and `proxy_cloud_file` read a teammate's folder with the reader's own token, which assumes everyone shares one Dropbox account.
They would go.

## 8. Tests

Micro tests run against fakes of the two providers' HTTP APIs through `httpx.MockTransport`, as the experiment's local harness does, covering the index rules (lost reply, Drive's losing create, Dropbox's stranded empty file), the three write modes, setup races, and reads with and without evidence.
`Experiments/real_providers/` stays the opt-in check against the real services, now pointed at the Hub's adapters instead of its own stores.

## A possible order of work

1. Probe: ETags on anonymous Dropbox and Drive downloads.
2. The indexed adapter wrapper and the Dropbox raw adapter, with micro tests.
3. Setup and the read route (3b), and peer reads through the index; Dropbox end to end with per-object index updates.
4. The Drive adapter (v2, shared folder, IDs from the index).
5. Invitations and bootstrap through the index.
6. One request per publication, if the Hub's own timings call for it.

## Questions for a human

1. Read route: protocol-implied kind now (3b), or the schema change now (3a)?
2. Batching: in the first build, or after it?
3. Drive's index ID: read from the recorded URL, or a new column with its own spec entry?
4. Is it acceptable that Dropbox and Drive berths keep relying on Drive v2 and on a Google app that stays in testing mode until someone verifies it?
