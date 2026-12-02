# Teammate reads on Dropbox and Google Drive

**Status (December 2):** probes done; the direct-link read model works in an experiment with real cod-sync chains on both services (below).
Nothing is built into the Hub.
Each finding comes from one run against one test account per service.

## The question

Can Bob follow Alice's berth on Dropbox or Google Drive using only what she gave him, without an account on her service and without a secret that every Hub would have to carry?
The test is the one the [real-provider experiment](../Experiments/real_providers/README.md) uses: after Alice publishes a change and goes offline, can Bob fetch her current `latest-link.yaml` and every new object it names?

cod-sync also needs two kinds of write from the owner's side ([format spec](../packages/cod-sync/Documentation/format-spec.md)): create-only writes for bundles and archived links, and compare-and-swap on `latest-link.yaml`.

## Assumption: one Small Sea app per provider

Small Sea registers one app with each provider, and all of a person's berths live where that app can reach.
On Dropbox that is the app folder (`/Apps/<app name>/`).
On Drive it cannot be the hidden `appDataFolder` that the Hub's adapter uses today, because Drive does not let anyone share that folder.
Berths would live in ordinary folders that the app creates, which the `drive.file` scope can reach.

An installed Hub is a public client: whatever credentials it ships with, anyone can extract.
So a read model may rely on the app's public identifiers but not on its secret.
(Google's sign-in for desktop apps still sends the client secret; Google treats it as public for that client type.)

## What the probes established

The probes are in `Experiments/real_providers/`: `probe_dropbox_reads.py`, `probe_gdrive_reads.py`, `probe_gdrive_cas.py` and `probe_direct_links.py`.

### Dropbox

- **An app-folder app can share a folder or a file by public link.**
- **Reading a file by path inside a shared folder link needs a credential.**
  `sharing/get_shared_link_file` refused a call with no authorization.
  It accepted the owner's token and the app's key and secret (Basic auth); another account's token is untested.
  The app-secret route is out, for the reason above.
  Through that API, a missing file returned `shared_link_access_denied`, the same answer as a refusal, so a reader can't tell "not there yet" from "not allowed".
- **The whole shared folder downloads anonymously as a zip** (`dl=1` on the folder link).
  That needs no credential, but every read fetches the whole berth.
- **A file's own shared link serves it to anyone.**
  With `dl=1`, the read redirects to `dl.dropboxusercontent.com`; a 2 MB binary came back intact.
  After an overwrite, the same link served the new bytes 1.1 seconds later.
  Responses carry `cache-control: max-age=60`, so a caching proxy between Bob and Dropbox could serve an old `latest-link.yaml` for up to a minute.
- **A file link belongs to the file, not the path.**
  After the file was deleted, the link returned `200` with a 240 KB HTML page from `www.dropbox.com`; a reader must check the host or content type, not just the status.
  A new file uploaded at the same path did not revive the link.
  Overwriting in place keeps the link working.
- **Conditional writes work.**
  `add` mode refused to replace an existing file (`path/conflict/file`).
  `update` with a stale `rev` was refused; with the current `rev` it succeeded, even when the bytes were unchanged (`strict_conflict`).
- Reads through a shared link return the file's `rev`, and every read and write saw changes within about a second.

### Google Drive

- **With only an API key, Bob can find a file by name in a link-shared folder and download it**, including a file created after the folder was shared.
  A missing name returns an empty list, which cleanly means "absent".
  With no key at all, listing was refused.
  An API key identifies the Google Cloud project for quota and grants no access by itself, so shipping it in the Hub exposes our quota, not anyone's data.
- **Download by file ID needs no credential at all** (`drive.google.com/uc?export=download&id=…`, served from `drive.usercontent.google.com`).
  A 2 MB binary came back intact, and responses are not cacheable (`max-age=0`).
  After an update, the same ID served the new bytes 1.0 second later.
  A deleted file returned `404`; a made-up ID returned `500`, so absence can look like a server error.
- No resource key was needed; Drive assigns them only to older files.
- **Create-only works by file ID, not by name.**
  Names in a folder are not unique: a second `a.txt` was created beside the first.
  Creating a file with an ID from `files.generateIds` and then creating again with the same ID returned `409 A file already exists with the provided ID`.
- **Compare-and-swap works only through the v2 API.**
  v2 returns an `etag` (as a header and a metadata field), and a v2 media update with a bogus or stale `If-Match` returned `412` and did not land; with the current etag it succeeded.
  v3 returns no ETag on metadata, media downloads, lists or uploads, and **v3 ignores preconditions silently**: `If-Match` with a bogus or stale value and `If-Unmodified-Since` with a date in 2000 all returned `200`, and the writes landed.
  The v2 etag looked like the modification time in milliseconds (`MTc5NjIzNjMwMjIxNA` decodes to `1796236302214`, matching `modifiedTime`); that is an inference from one value.
  Google steers developers to v3; we know of no announced end for v2, but depending on it is a risk.
- The API-key read reported `a.txt` at version 3 while the owner's read moments later said 4, so version numbers may not agree across readers right away.

### The current Drive adapter can't do a safe conditional update

`SmallSeaGDriveAdapter` takes its `If-Match` value from the ETag header of a v3 metadata read.
v3 returned no such header, so the adapter raises `CloudValidatorMissingExn` on every conditional update.
Passing a v2 etag to the v3 update would be worse: v3 would ignore it and overwrite.
The format spec also marks the adapter as non-conforming because Drive names aren't unique.
Generated IDs answer that only partly: a create with an ID that already exists fails, but two devices that each generate an ID for `latest-link.yaml` would both succeed and leave two heads.
See "The first Drive head" below.

## A read model: direct links carried in the chain

Both services serve a single file to anyone through a link, with no credential.
So Alice's chain could carry its own links:

- Alice's storage announcement (and her invitation) carries one fixed link to her `latest-link.yaml`.
- Each link file carries a direct link to its bundle and to the previous archived link.
  Since `latest-link.yaml` has the same content as the newest `L-{uid}.yaml`, Bob can walk the whole chain from the one fixed link.
- `latest-link.yaml` is always overwritten in place, never deleted and recreated, so its link stays valid on both services.

What each service needs from the writer:

| | Dropbox | Drive |
|---|---|---|
| Make an object readable | one API call per object to create its link | nothing; the folder's share covers it, and the ID is known at creation |
| Create-only | `add` mode | create with an ID from `files.generateIds`, which excludes a second file only if every writer uses the same ID |
| Compare-and-swap on the head | `update` with `rev` | v2 update with `If-Match` |

This changes the read URL from the [R2 note](r2-public-reads.md), where a read URL is a base under which Bob fetches any key.
Here the links are per object and travel inside the data, so the reader can't turn a path into a URL on its own.

## The direct-link experiment (December 2)

`Experiments/real_providers/test_direct_links.py` runs real cod-sync chains with the stores in `direct_link_stores.py`.
Alice's two devices write with her token; Bob reads with no credential, from one URL.
These stores talk to the providers directly, which only experiments may do; in Small Sea the Hub would do this work.
Both services passed every step in one run (about 50 seconds each).

How the experiment answers the earlier design questions:

- **Links go in `extensions.direct_links`, signed.**
  cod-sync now uploads the bundle, asks a store that has a `direct_links(link)` method for URLs, and only then signs and writes the link, because Dropbox gives a file a URL only once it exists.
  Each link carries its bundle's URL and the previous archived link's URL.
- **Setup creates an empty `latest-link.yaml`.**
  Both services need the head to exist before it has a URL to put in an invitation.
  An empty head means "no chain yet", so the first publication is a compare-and-swap from the empty file, not a create.
  On Drive this also answers which file is the head: setup creates it once, and every device uses its ID.
- **The next writer looks up the current archive's URL.**
  A link can't carry its own URL, so a device extending the chain finds the previous archived link's URL with the owner's token: on Dropbox it lists the file's existing shared links, and on Drive it finds the file's ID by name.

What the run showed:

- Bob found the empty berth, fetched the first head in 2 requests, and caught up on the second head in 2 more.
  A reader with no history walked the whole chain: 2 links, 2 bundles, 4 requests.
- Alice's second device fetched with her token and extended the chain.
- When both devices published competing commits at once, exactly one won; so did one of two first publications racing on a new berth.
  In a second run, three of the four losers wrote their head and lost the compare-and-swap (`CasConflictError`), so the services' conditional writes, not timing, decided those races.
  The fourth, on Dropbox's ongoing chain, stopped earlier, while looking up the previous archived link's URL, and cod-sync reported the publication retryable with nothing written.
  The likely cause: both devices found no link for the same file and both tried to create one, and Dropbox refuses the second with `shared_link_already_exists`.
  The output didn't include the error's text; the store now reads the existing link in that case, and the experiment prints the cause.
  In a third run, after that change, all four losers lost the compare-and-swap: Dropbox refused the stale head write with `path/conflict/file`, and Drive v2 with an etag mismatch.
  That run doesn't show whether the two devices raced to create the same link again, so the fix is plausible but not demonstrated.
- Publishing took 7 to 12 seconds, against about 2 seconds for Bob's fetches.
  Each publication makes many API calls (uploads, link creation or lookup, and on Drive name lookups and etag reads); we haven't measured where the time goes.

## Open questions

- **Who sets up the berth.**
  In the experiment, one device creates the empty head and the others are told its ID and URL.
  In Small Sea, the Manager's one-time berth setup is the natural place, and the head's URL belongs in the storage announcement; nothing is decided.
- **How the Hub's peer reader fits.**
  cod-sync asks the Hub for objects by path; with direct links, the reader must learn each path's URL from link files it has already read.
  Whether that mapping belongs in cod-sync or in the Hub's adapter is undecided.
  [A design sketch](dropbox-drive-hub-design.md) proposes a per-berth path index kept by the Hub.
- **Absence.** Dropbox answers a dead link with `200` and an HTML page, and Drive answers an unknown ID with `500`.
  The experiment's reader treats an empty head as "no chain yet" and an HTML page or a 404 as a missing object; a Drive `500` stays an error.
  An HTML page could also be something else, such as Drive's warning page for large files, so this rule needs care.
- **Limits.** Untested: rate limits on anonymous downloads, and how either service treats large files.
  From memory and unchecked: Drive serves a virus-scan warning page instead of large files.
- **The Drive alternative.** Listing by name with an API key also works and needs no links in the data, at the cost of shipping our API key and sharing one project's quota among all Hubs.
- **Drive v2.** Compare-and-swap rests on v2 alone.
  Before building on it, check Google's deprecation notices; and the deferred versioning-then-detect design in the experiment README would avoid compare-and-swap entirely.
- **Quota for one shared app.**
  Google limits API queries per client ID, and rclone learned what that means for a shared one: all its users shared one Google client ID, heavy users exhausted it for everyone, and other projects reused it.
  rclone's [Drive docs](https://rclone.org/drive/) now say that ID is being retired during 2026 and tell users to create their own.
  A Small Sea app, and a shipped API key, would face the same per-project quota, though each person's traffic should be far lighter than a sync tool's, and anonymous downloads by file ID don't count against API quota (their own limits are untested).
  The plan is still one app that a person signs in to, after Google verifies it; asking each person to create their own app would end Drive as a mass-market option.
- Bob reading with his own Dropbox or Google account is untested; it would only matter if every teammate had to have an account on every service their teammates use.
