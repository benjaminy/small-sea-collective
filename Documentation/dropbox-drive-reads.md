# Teammate reads on Dropbox and Google Drive

**Status (December 2):** probes done, nothing built.
Each finding below comes from one run against one test account per service.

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

### Open questions

- **The first Drive head.**
  cod-sync's first publication must be create-only, so that one of two racing first publishers loses.
  On Drive that works only if both writers know `latest-link.yaml`'s ID before either publishes.
  For example, the Manager's one-time berth setup could create the head file and record its ID where every device finds it; nothing is decided.
- **The next writer needs the current archive's URL.**
  Bob can walk the chain, but a device extending it must put the URL of the current `L-{uid}.yaml` in the new link, and no link records that URL.
  A link can't carry its own URL: on Dropbox the URL exists only after the file does.
  An owner-side lookup should supply it: on Dropbox, asking to create the link again returns the existing one; on Drive, the owner can find the ID by name.
  The writer reads the head with its own credentials, so checking the archive's bytes doesn't need the URL.
  The next experiment should include a second writer.
- **Where the links go in a link file.**
  The format's `extensions` is open and covered by signing, so links could go there; or the format could gain a required field.
  Either way, links must be signed, or anyone who can write to the storage could point Bob elsewhere.
- **How the Hub's peer reader fits.**
  cod-sync asks the Hub for objects by path; with direct links, the reader must learn each path's URL from link files it has already read.
  Whether that mapping belongs in cod-sync or in the Hub's adapter is undecided.
- **Absence.** Dropbox answers a dead link with `200` and an HTML page, and Drive answers an unknown ID with `500`.
  Readers need a provider-specific rule for "this object doesn't exist", and cod-sync's first read depends on it.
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
