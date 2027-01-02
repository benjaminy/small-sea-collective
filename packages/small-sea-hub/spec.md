---
id: small-sea-hub
version: 1
status: experimental
---

## Purpose

The Small Sea Hub is a local service that runs on each user's device.
It is the sole gateway between applications and Small Sea services.
Apps never access these services directly; they go through the Hub.

The Hub has two main jobs:
1. Mediate access to general-purpose cloud services (storage, notifications, VPN, etc.) on behalf of apps.
2. Gate that access through sessions, so users can control which apps access which berths.

Currently the Hub serves its API over HTTP.
There could be a reason for a different protocol in the future (direct IPC or something).
However, the whole Small Sea framework is designed with local-first application styles in mind, where waiting on responses from the network should be minimized.
So interactions with the Hub should generally be off an app's critical path.
If apps have a need for low-latency communication among teammates, they should open VPN connections through Small Sea, then sending communicating through the VPN will not involve the Hub.

## Sessions

Sessions are how apps gain access to Hub services.
A session is scoped to exactly one berth (one team + one app).

**The PIN protects the use of a person's Small Sea resources outside this computer:** their cloud storage, their notifications, and their connections to teammates.
No app uses those through the Hub until the person has agreed to that app, for that team.
Protecting what is stored on this computer, such as files, keys and storage credentials, is a separate question, and the PIN doesn't answer it.
The two meet in one place: a program that can read the stored credentials could use the storage without the Hub.

Opening a session is a two-step flow that requires user approval:

**Step 1 — Request.**
The app posts `POST /sessions/request` with the participant nickname, app name, team name,
and a human-readable client name (shown in the approval prompt).
The Hub generates a random 3-digit PIN, writes a pending session row (TTL: 5 minutes),
and sends an OS notification to the user containing the PIN and the client name.
A desktop can drop a notification without telling the Hub, so with `SMALL_SEA_PRINT_PINS=1` the Hub also prints the PIN, for the person who started it.
Whoever sets that must keep the Hub's output away from apps and logs.
The response returns a `pending_id` that the app uses in the next step.

**Step 2 — Confirm.**
The user reads the PIN from the OS notification and types it into the requesting app.
The app posts `POST /sessions/confirm` with the `pending_id` and `pin`.
If the PIN matches and has not expired, the Hub creates a permanent session and returns
a 32-byte Bearer token (hex-encoded). All subsequent API calls use this token in the
`Authorization: Bearer <token>` header.

**The Hub limits guessing,** since there are only 1,000 PINs.
Five wrong tries use up a PIN, and the app has to ask for a new one, which the person sees.
After 15 wrong tries in ten minutes for one berth, however many requests they were spread over, the Hub takes no more requests or PINs for that berth until fewer than 15 are that recent.
Sessions that already exist keep working, and so do requests for other berths.
So a misbehaving program can keep the person from connecting an app, one berth at a time, and they see its requests.
The counts are in memory, and start again when the Hub does.

The app says its own name, and the Hub can't check it, so the notification shows only what the app claims to be.

Sessions do not expire. There is no revocation endpoint yet — killing the Hub process
and clearing its local DB is the current escape hatch.

`GET /session/info` exposes the public metadata boundary for an existing session.
It currently returns stable hex-string IDs for `participant_hex`, `team_id`, `teammate_id` and `berth_id`, plus friendly `team_name` and `app_name`, client, and mode.
`teammate_id` is the participant's own ID in the team; it is null in a NoteToSelf session.
Hub session rows also store an opaque `app_id` internally.
That field may be exposed in a future API or wrapped by an app-home helper, but apps should not infer identity from friendly names or read Manager/Core databases directly to recover IDs.

`GET /session/peers` lists the other teammates, including removed ones, so an app can still name the author of old work.
Each has a `status` of `active`, `removed` or `disputed`, which the Manager decides.

`POST /session/verify` judges every commit reachable from a head, and names the teammate who signed each authorized one.
Any teammate's signature passes, so an app that credits one person must compare the names.
The Hub checks each valid signature once and remembers, until it restarts, which key signed the commit and the scope it names.
It judges the authority of that key afresh on every request, so a change in the team takes effect at once.
A commit signed by a removed teammate is still `authorized` if this Hub judged it so before it learned of the removal.
Otherwise the result is `needs_decision`: the app asks its user, then sends the exact commit IDs they accepted to `POST /session/accept_commits`.
The Hub refuses the entire request with 409 unless every ID is pending from verification in this session.
Acceptance consumes those pending decisions.
The device remembers accepted commits across restarts, but apps must verify outstanding work again after a Hub restart.
See [What happens to work a removed teammate signed?](../../Documentation/removed-teammate-work.md)

### Bootstrap-scoped transport

Identity bootstrap now uses a second, narrower capability alongside normal
sessions.

- `POST /bootstrap/sessions` creates a short-lived bootstrap token bound to a
  specific remote descriptor (`protocol`, `url`, `bucket`).
- `GET /bootstrap/cloud_file` uses that token to read NoteToSelf bootstrap
  artifacts from the bound location.

A token can instead name a participant (`participant_hex`) and the secret of a join attempt (`attempt_secret`).
The Hub then decrypts NoteToSelf reads for a joining device.
It does so only while this installation is preparing that identity join attempt, which the Manager records in the participant's device-local database when it opens the welcome bundle.
The record holds a hash of the attempt's secret; the Manager keeps the secret in memory.
The participant ID is public, so it alone opens nothing.
On every read, the Hub takes the location, publication context and expiry from that record, refuses once a retry has replaced the attempt, and decrypts with the key staged with it.
The Manager removes the record when the attempt succeeds or fails, which ends the token's access; it leaves a newer attempt's record in place.
The Hub reads an S3 remote with anonymous S3 requests.
Cloudflare R2 refuses those, so for an R2 remote the record also holds the bucket's public read URL, and the Hub reads through it; a participant-bound token is the only kind that can read R2.
An installation that already holds the participant has no pending join, so it cannot use this route to read NoteToSelf in plaintext.

These bootstrap tokens are intentionally **not** normal berth sessions:

- they do not rely on participant/team/app lookup
- they are not accepted by ordinary session routes like `/session/info` or
  `/cloud_file`
- they are limited to bootstrap transport only

A descriptor-bound token supports S3 only.
A token bound to a pending identity join also supports R2, Dropbox and Google Drive.
For Dropbox and Drive the Hub uses the index URL in the pending join record to find each object without the owner's credentials.
When a published head names a link or bundle, the caller sets `expect_present` so the Hub retries if the index has yet to show it.

### Restart resilience

**Goal:** restarting the Hub should be minimally disruptive to apps. Open network
connections will close (unavoidable), but apps that reconnect should be able to resume
without re-opening sessions or losing sync state.

Everything important is persisted to durable storage:

| Data | Where stored |
|---|---|
| Session tokens and all session metadata | Hub SQLite DB (`small_sea_collective_local.db`) |
| Peer cloud locations | Team DB (`teammate_berth_storage_announcement`), synced via Cod Sync |
| Signal file contents (push counts) | Cloud storage (`signals.yaml`) |
| Cloud locator metadata | NoteToSelf shared DB (`cloud_storage` table) |
| Berth cloud allocations | NoteToSelf shared DB (`berth_cloud_allocation` table) |
| Cloud credentials | NoteToSelf device-local DB (`cloud_storage_credential` table) |

The Hub's in-process state (`watched_sessions`, `watched_peers`, `peer_counts`, `own_counts`) is
derived entirely from these durable sources and is **rebuilt at startup**:

1. `watched_sessions` is repopulated by reading all confirmed session rows from the Hub DB.
2. `watched_peers` is repopulated by reading each session's team DB teammate list (excluding self).
3. `peer_counts` and `own_counts` are repopulated by the peer watcher's first pass (which runs immediately on startup rather than after the full poll interval).

This means that after a Hub restart, an app that reconnects with its existing session token
and calls `POST /notifications/watch` will receive updated counts within the watcher's first
polling pass (~seconds), not after the full 60-second interval.

For automated tests, a Hub started with `SMALL_SEA_SANDBOX_MODE=1` returns the PIN to a client named `"Smoke Tests"`
in the `/sessions/request` response rather than sending an OS notification.
Any other Hub treats that name like any other. `small-sea` never turns sandbox mode on.

## Relationship with Small Sea Manager

The Hub has a special relationship with the Small Sea Manager app.
Small Sea Manager writes the databases that the Hub reads to do its work: team membership, app registrations, cloud service credentials, etc.

The Hub reads those databases directly.
It makes management changes through the Manager, and writes them itself only where it holds
the execution responsibility that produces the result:

| Storage | Permitted Hub write | Limit |
| --- | --- | --- |
| NoteToSelf `core.db`, `berth_cloud_allocation.location` | A provider-issued locator for an existing allocation | The Hub receives the result of materialization. It does not choose or replace the allocation, and the conditional writeback rejects a result for an allocation that has since changed. |
| NoteToSelf `core.db`, `berth_cloud_allocation.read_url` | The HTTPS read URL that explicit storage setup produced for public reads: a base URL (R2) or the berth's index URL (Dropbox, Google Drive); the protocol says which | Written only by explicit setup (`/cloud/setup` and the Manager's per-berth setup), for the same allocation ID and account it set up. The Manager signs it into the next storage announcement. |
| NoteToSelf `device_local.db`, cloud credentials | A refreshed access token and expiry | Refresh happens during Hub provider I/O. This is not authority to create an account or to connect, replace, or disconnect credentials. |
| NoteToSelf `device_local.db`, cryptographic runtime state | Upload keys, which one is in use, and delivery and receipt marks | The Hub performs the operation that advances this state. Membership, admission, and key-distribution policy stay with the Manager. |

Everything else the Manager owns: account registration, credential connect, replace and
disconnect, storage allocation, app registration and activation, and membership.
Hub-local runtime records are ordinary Hub responsibility rather than exceptions to this,
including sessions, sightings, and the mark that an admission event was notified.

Manager never reads the Hub's local database directly; Hub-local tables are exposed,
when needed, through Hub APIs. Session rows remain Hub-private.
The shared databases are the contract between them.

Physical schema ownership is separate from authority over decisions.
`small-sea-note-to-self` owns the shared and device-local NoteToSelf schema,
Manager provisioning owns the team Core schema, and the Hub owns its own local schema.
A Hub reader consumes the schema the repository currently defines.

**Directory layout the Hub expects:**

```
{root_dir}/
  small_sea_collective_local.db          ← Hub-private session DB
  Logging/
    small_sea_hub.log
  Participants/
    {participant_hex}/
      NoteToSelf/
        Sync/
          core.db                        ← shared NoteToSelf DB (written by Manager)
        Local/
          device_local.db                ← device-local NoteToSelf DB (written by Manager)
      {TeamName}/
        Sync/
          core.db                        ← Team DB (written by Manager, synced via Cod Sync)
```

**Tables the Hub reads from shared NoteToSelf** (`NoteToSelf/Sync/core.db`):

| Table | Used for |
|---|---|
| `nickname` | Resolving a participant by human name during session request |
| `team` | Looking up team ID for any session (including non-NoteToSelf teams) |
| `app`, `team_app_berth` | Participant-level app registration and NoteToSelf berth lookup |
| `cloud_storage` | Shared cloud account locator metadata |
| `berth_cloud_allocation` | Local participant's selected storage location for a berth |
| `notification_service` | Shared notification-service metadata |

**Tables the Hub reads from device-local NoteToSelf** (`NoteToSelf/Local/device_local.db`):

| Table | Used for |
|---|---|
| `cloud_storage_credential` | Device-local cloud auth material |
| `notification_service_credential` | Device-local notification auth material |
| `upload_key`, `upload_key_in_use` | The keys that encrypt and open uploads |

**Tables the Hub reads from a team DB** (`{TeamName}/Sync/core.db`):

| Table | Used for |
|---|---|
| `app`, `team_app_berth` | Team-level app activation and berth lookup |
| `teammate_berth_storage_announcement` | Peer-readable storage location for `(teammate_id, berth_id)` |

## Cloud Storage

The Hub's primary implemented service today is cloud storage.
Apps upload and download opaque files through the Hub.
A valid Hub session authorizes an app to act in a berth, but it does not imply
that cloud storage exists for that berth.
Cloud storage availability is Manager-provisioned state.

The target model separates four concepts:

- **Cloud account locator:** participant-scoped shared metadata in
  `cloud_storage`, such as provider protocol and endpoint.
- **Device cloud credential:** device-local auth material in
  `local.cloud_storage_credential`.
- **Berth cloud allocation:** the local participant's chosen provider-facing
  location for one berth, stored as explicit Manager-owned allocation state.
- **Teammate berth storage announcement:** a signed team-visible announcement
  for `(teammate_id, berth_id)` telling peers where that teammate stores readable
  data for that berth.

The Hub must not synthesize provider-facing locations from `berth_id` as a
hidden default. If a session is valid but no berth cloud allocation exists,
cloud-file operations return a structured repairable error.

### Supported Protocols

**S3-compatible** (`protocol = "s3"`): Any S3-compatible endpoint (AWS, MinIO, etc.).
Requires `url` in shared `cloud_storage`, a berth allocation whose `location`
is the bucket name, plus `access_key` and `secret_key` in local
`cloud_storage_credential`.
Uses AWS Signature Version 4.
For S3, Manager-generated requested bucket names should obey provider naming
rules, for example `ss-{uuid7_hex}`.
To make a bucket public, the Hub applies a public-read bucket policy.
If the provider refuses the policy, as Backblaze B2 does, the Hub applies the canned ACL `public-read` instead.
Current peer S3 reads use anonymous reads from public-readable buckets. Whether
public-readable buckets remain the medium-term model is an open question.

**Cloudflare R2** (`protocol = "r2"`): S3 for object I/O, and Cloudflare's API for public reads.
Requires `url` in shared `cloud_storage` (the R2 S3 endpoint, which names the account and, if any, the jurisdiction) and an account-owned R2 API token in local `cloud_storage_credential.access_token`.
The token is long-lived, and the OAuth refresh logic does not apply to it.
The Hub derives the S3 key pair: the access key is the token's ID, which it looks up once per process through Cloudflare's token verification API, and the secret is the SHA-256 of the token value.
R2 refuses public bucket policies and ACLs, and anonymous S3 reads.
Explicit storage setup turns on the bucket's `r2.dev` domain through Cloudflare's API and records it as the allocation's `read_url`.
Ordinary object I/O never calls Cloudflare's API.

**Reads through a read URL:** when a teammate's selected announcement, or an invitation's inviter route, carries a `read_url`, the Hub reads through it anonymously instead of using the protocol's own reader.
The protocol decides what the URL means (`read_route_kind`): for Dropbox and Google Drive it is an index (see Dropbox below); for every other protocol it is a base URL, and the Hub fetches `{read_url}/{path}` with an anonymous HTTPS GET.
A 404 means the object is absent.
A newly turned-on `r2.dev` domain refuses some reads with 401 for about a minute, so the Hub retries a 401 once a second for up to 90 seconds before reporting a failure.
The Hub refuses a read URL that is not HTTPS, and encodes the key as a URL path, so characters like `#` and `?` stay part of the key.

**Google Drive** (`protocol = "gdrive"`): OAuth2.
Requires shared `client_id`, plus local `client_secret` and `refresh_token`.
The Hub refreshes the access token transparently before each operation and
persists the new token back to local `cloud_storage_credential`.

A Drive berth is an indexed berth, like Dropbox below: a folder shared with anyone holding its link, holding `link-index.yaml` and one file per object.
Drive names aren't unique and every create makes a new file, so two devices can't agree on a folder or index by name.
Instead the Manager asks the Hub for two IDs (`POST /manager/cloud_storage/{id}/drive_ids`, which calls Drive's `files.generateIds`) before it writes the allocation, and records them: the folder's ID as `location` and the index's as `index_file_id`.
Explicit setup creates the folder and the index with those IDs, shares the folder, and records the index's download URL as `read_url`.
Drive refuses a second create with the same ID (409); setup then checks that the existing file is a folder named `small-sea-{folder ID}` (or, for the index, a file named `link-index.yaml` in that folder whose contents decode as an index) and not trashed, so two devices' setups end with one folder and one index.
Setup shares the folder only after both checks pass, so it never makes public a folder it didn't create.
If the index or a file it names is gone, owner reads and writes report a provider failure, not an absent object.
An allocation without `index_file_id` reports `cloud_user_action_required` at setup; only a new allocation can fix it.

The owner finds every object through the index, as teammates do.
A create makes a new file, then adds its entry to the index with compare-and-swap; if another device's entry for the path got there first, the Hub deletes its own file and reports a conflict.
Compare-and-swap uses Drive's v2 API, since v3 ignores `If-Match` without saying so.
Drive's anonymous downloads carry no ETag, so a teammate's Hub uses a SHA-256 of the bytes.

**Dropbox** (`protocol = "dropbox"`): OAuth2.
Requires shared `client_id` and local `refresh_token`.
The Hub refreshes the access token as it does for Google Drive, but a sign-in made from the Manager has no `client_secret`, so the Hub sends none.
The berth allocation `location` is the folder prefix.

A teammate can read a Dropbox file anonymously only through that file's own shared link, so a Dropbox berth is an *indexed berth*.
The owner's Hub keeps `link-index.yaml` in the berth's folder, mapping each path it has created to the file's ID and anonymous URL.
Explicit storage setup creates the index (create-only, so a second device or a second run finds the same file) and its shared link, and records that link as the allocation's `read_url`.
Until then, ordinary I/O on the berth fails with `cloud_storage_required` / `cloud_setup_incomplete`, so no object exists that the index doesn't name.

The owner reads and overwrites by path.
A create takes three steps, so a Hub that stops partway never leaves a file the owner can read and teammates can't: create an empty file in create-only mode (or find the one already there), make sure the index names that file, then write the bytes with a compare-and-swap on the empty file.
An empty file therefore means "created but not yet written": a download reports it absent, the next create finishes it, and the Hub refuses a zero-byte upload to an indexed berth.
The Hub keeps the last index it read per allocation, account and location.

A teammate's Hub keeps one cached copy of each index, per index URL.
It looks a path up in the cached index, and follows redirects one at a time, over HTTPS, and only to the provider's own hosts (`dropbox.com` and `dropboxusercontent.com`, or `drive.google.com` and `drive.usercontent.google.com`, or their subdomains), checking each destination before sending anything to it.
A path missing from the cached index is absent, and the Hub fetches the index again at most every 10 seconds, unless the reader passed `expect_present` (a head names the object): then the Hub fetches the index again and keeps trying for up to 90 seconds.
An empty object is absent; an HTML page in place of an object the index names is a failure, not an absence.
When the response has no ETag, the Hub uses a SHA-256 of the bytes as the etag.

### Credential Management

Cloud storage locator metadata is stored in shared NoteToSelf; credentials and
refresh state are stored in device-local NoteToSelf.
For OAuth-based providers (Google Drive, Dropbox), the Hub handles token refresh transparently.
It stores a new access token only if the refresh token it used is still the one stored.
So a refresh that finishes after the Manager has replaced or removed the credentials changes nothing.

If the provider refuses the refresh, operations report `cloud_sign_in_required`, and only the person signing in again can help.
If the provider's token service can't be reached or fails, they report `cloud_sign_in_unavailable`, and a later try may work.
Neither changes the allocation or the stored credentials.
An access token that the provider revokes before it expires (up to four hours on Dropbox) still shows up as an ordinary provider failure until then.

**Signing in** is the Manager's decision, and the swap of codes for credentials is internet traffic, so they divide it:
the Manager sends the person's browser to the provider, receives the one-time code and stores the credentials;
the Hub swaps the code (`POST /manager/cloud_sign_in`) and returns the credentials without storing or logging them.

Credential storage is likely to evolve — options include OS keyring integration, a local vault,
or delegation to the encryption layer once that is implemented.

### Berth Allocation Resolution

For own cloud-file operations, the Hub uses the confirmed session's resolved
`berth_id` to look up `berth_cloud_allocation` in shared NoteToSelf.
It then joins the allocation's `cloud_storage_id` to shared `cloud_storage`
and device-local `cloud_storage_credential`.

The Hub does not re-read the team Core DB on every file operation. The session
was opened only after the berth was resolved from the appropriate DB, and the
session carries that `berth_id`. If a team berth is later removed while an old
session still exists, that is a general stale-session problem; orphaned
allocation rows are inert unless a valid session resolves to the same
`berth_id`.

If the allocation is missing, the Hub returns `cloud_location_missing`. If the
allocation exists but this device lacks credentials for the selected cloud
account, the Hub returns `cloud_credentials_missing`.

### Provider Materialization

The Manager records desired or finalized provider-facing locations. The Hub
materializes them against the provider. Materialization is lazy but explicit:
the Hub may materialize the recorded allocation on `POST /cloud/setup` or on
the first storage operation that needs it. Team creation, app activation, and
session open do not pre-materialize storage.

Materialization is idempotent. The Hub persists no separate per-allocation
materialization status; the allocation row is the durable record.
A running Hub remembers in memory which allocations it has materialized, and skips the provider calls on later reads and writes.
`POST /cloud/setup` always makes them.
If someone deletes a bucket while the Hub runs, reads and writes fail until the next explicit setup, which apps request before each push, or until the Hub restarts.

Some providers accept a Manager-chosen locator. Others may return a
provider-issued final locator during materialization. When a provider returns a
different final locator, the Hub may write that locator back to
`berth_cloud_allocation` as a narrow exception to "Manager decides": the Hub is
recording provider reality, not choosing policy. The writeback must be
conditional on the allocation still matching the materialization request. If a
conditional update loses a local race, the Hub re-reads and proceeds if
possible, or returns `cloud_allocation_conflict`.

"Still matching" is allocation identity, not location text.
The Manager may replace an allocation while a provider call is in flight, and the replacement carries a fresh allocation ID.
Every materialization outcome the Hub reports as success -- with or without a locator writeback -- must first prove that the stored row is the same allocation ID and the same `cloud_storage_id` it materialized against.
Two accounts can name the same location string, so a matching location alone proves nothing.
A superseded materialization returns `cloud_allocation_conflict`.

A teammate berth storage announcement is a signed selection of a route for one
teammate and berth.
Manager signs only a final locator: one the provider will not rewrite.
As an issuer-side publication discipline, that means publishing only after Hub
has successfully materialized the selected location once and any
provider-issued final locator has been durably recorded.
That readiness check prevents publication of an unresolved route; it is not a
certificate of current or future reachability.
Readers must handle all provider failures when they attempt I/O.

The publisher is Manager, not the Hub: the Hub performs provider I/O and any
narrow locator writeback, and Manager remains the only component that reads or
writes the team Core DB.

`POST /cloud/setup` is deliberately ungated — `materialize_for_session` does not
require an own-storage announcement — so an invitee can materialize their Core
location before they have any route to announce. That carve-out is what makes
first-contact route preparation possible.

Materialization outcomes:

| Outcome | Storage operation response | `POST /cloud/setup` response |
|---|---|---|
| `materialized` | Proceed with the operation. | `200` with `{ "status": "materialized", "location": "..." }` |
| `materialized_with_locator` | Persist final locator, then proceed. | `200` with `{ "status": "materialized_with_locator", "location": "..." }` |
| `needs_user_action` | `409` with `reason: "cloud_user_action_required"` | `409` with `reason: "cloud_user_action_required"` |
| `failed` | `409` with `reason: "cloud_materialization_failed"` | `409` with `reason: "cloud_materialization_failed"` |
| conditional writeback conflict | Re-read and proceed if possible, otherwise `409` with `reason: "cloud_allocation_conflict"` | Same as storage operation |

When the adapter knows which provider operation refused, a `cloud_materialization_failed` response also carries `failed_operation` (for S3, `CreateBucket` or `PutBucketAcl`; a refused `PutBucketPolicy` only appears in the log, because the ACL fallback follows it; for R2, `CreateBucket`, `VerifyToken` or `EnableR2DevDomain`, with Cloudflare's error code, or the HTTP status when the body carries none, or the transport error's name when no response arrived) and `provider_code` (the provider's error code, such as `AccessDenied`).
The Hub also logs both at warning level.

### Peer Storage Routing

Peer reads are scoped by `(teammate_id, berth_id)`, not just by teammate and not
just by berth. For the current session's berth, the Hub selects the target
teammate's newest valid `teammate_berth_storage_announcement` by sorting
`announcement_id` descending. `announcement_id` is UUIDv7, so that ordering is
the "newest valid" rule. `announced_at` is display/audit data and is not the
ordering authority.

An announcement is valid when its signature verifies and the signer key is
currently trusted for the announcing teammate. There is no max-age policy in v1.
A valid `teammate_berth_storage_announcement` is the only source of peer storage
routing; `team_device` carries device identity only and has no transport
columns, so there is no legacy fallback. Peer reads with no valid announcement
return `404` for every berth, including the Core berth; the Hub must not
synthesize a formula bucket or recover routing from identity rows.

Own-storage file operations normally require a matching trusted announcement
before proceeding. There is one local-writer bootstrap allowance: if the
trusted selection is missing but a matching announcement verifies under this
device's current team-device key, the Hub may proceed with the own write/read.
This lets an invitee push an accepted-but-not-finalized team repo before the
trust-chain update has been adopted locally. Peer reads never use this
allowance.

Remote reads from another device of the same teammate use the announcement path, not this device's local allocation.
A participant's devices share one allocation and one route per berth;
there is no owner device, and any currently trusted team-device key may publish or repair the route
([#224](https://github.com/benjaminy/small-sea-collective/issues/224#issuecomment-5548215384)).
A sibling's local view of that shared allocation, and any location it has already materialized,
can still diverge from this device's until the shared NoteToSelf state converges.

Two disconnected siblings can each rotate the same berth, which leaves more than one live allocation once their NoteToSelf states merge.
The Hub resolves every own-berth provider operation -- uploads, downloads, materialization, runtime artifacts and signals -- at one allocation lookup, and that lookup is where the resulting pause is enforced.
It reads the Manager's `berth_source_pause` row and the berth's allocations in one read transaction, and refuses with `berth_source_paused` when a pause is held, or `berth_source_ambiguous` when several rows are live, whatever an earlier recorded choice says.
The Hub decides nothing about placement and writes neither table; it reads the state the Manager committed.
The single exception is the Manager-only investigation path, which reads one named retained candidate so a person can look at both locations while the berth is paused.
It resolves that candidate's route from the device's own retained evidence rather than from its caller, and never materializes, writes back a locator, or bumps a signal.

#### First contact

Peer routing is circular on first contact: fetching a new teammate's Core chain
to obtain their announcement requires already knowing their storage. Nothing in
the Hub resolves that. The invitee's Core route reaches the inviter through the
acceptance courier, and the inviter's Manager inserts it as an ordinary row; see
the Manager spec's "First-contact route delivery". The Hub gains no new routing
authority and no new trust path from it: a couriered row activates through the
same membership-cert trust as any other announcement.

### Concurrency

V1 assumes at most one Hub process per device, per participant root. Multiple
Manager-like local clients, such as the Manager web UI, Manager CLI commands,
scripts, or test harnesses, coordinate through SQLite transactions and
conditional updates.

Cross-device first-use races are possible because sibling devices sync through Cod Sync rather than shared SQLite locks.
Two sibling devices may both materialize locations before sync convergence.
For provider-issued locators, that can create orphaned provider objects.

Newest-by-UUIDv7 selection does not by itself make such a race safe.
The publisher mints `announcement_id` immediately before signing, from the predecessor it has observed locally,
so a device that settles a route, pauses, and resumes after a sibling has published a successor
can mint a greater ID for the superseded location.
Peers would then route to that superseded location.
The Manager spec states the same limit:
"Ordering across devices publishing concurrently is not settled by this rule."

Coordinating sibling publication so this cannot happen is open work;
see [#238](https://github.com/benjaminy/small-sea-collective/issues/238).
This section describes what is decided, not a protocol the Hub implements today.

### CAS Uploads

`POST /cloud_file` accepts an optional `expected_etag` field.
When provided, the upload is conditional: if the current ETag of the remote file does not match,
the Hub returns `409 Conflict` with `detail: "CAS conflict: file was modified concurrently"`.
This is used by Cod Sync to detect concurrent writes to the bundle-chain head.

### Waiting for a Slow Service

Dropbox and Google Drive can take many seconds over one upload, and the Hub answers other requests meanwhile (`small_sea_hub/waiting.py`).
So two uploads to one berth can overlap in one Hub, as they always could from two devices, and the same compare-and-swap writes keep them from losing each other's files.
If a session closes while its upload waits, the Hub still finishes the upload and counts it.
Requests to S3 and R2 don't do this yet: while one of them waits for an own-storage upload or download, the Hub answers nobody.

## Notifications

The Hub supports push notifications via two adapters. A shared
`notification_service` row must be present in NoteToSelf, and any needed auth
tokens live in device-local `notification_service_credential`.

### Supported protocols

**ntfy** (`protocol = "ntfy"`): Self-hosted or public pub/sub service.
Requires `url` (ntfy server base URL).
Participants who choose the same server share the topic `ss-<berth_id>` for that berth.
The Hub listens once per server and berth and retries failed announcements separately for each destination.

**Gotify** (`protocol = "gotify"`): Self-hosted push notification server.
Requires `url` (Gotify server base URL), `access_key` (app token for publishing), and
`access_token` (client token for reading, defaults to app token if omitted).
The Hub only publishes to Gotify; nothing reads Gotify messages yet.

### Learning of a teammate's push without polling

After an upload with `notify`, the Hub publishes `{"event": "push", "count": N}` to the berth's ntfy topic.
The message says only that something changed; the count in `signals.yaml` is what teammates' Hubs act on.

Each Hub listens to the topic of every berth its sessions use, and to their teams' Core topics, where teammates deliver upload keys.
It runs a watcher pass:

- on each push message; it ignores any other text on the topic.
- each time a connection opens, which finds pushes announced while it was not listening.
  A connection that falls silent for 100 seconds counts as dead, since ntfy sends a keepalive every 45 seconds by default.
- when the Manager calls `POST /manager/team_changed`.

Passes run one at a time, and requests that arrive during a pass share the next one.

If the Hub stores an upload but cannot raise the count in `signals.yaml`, it keeps trying for as long as it runs, in rounds of about two minutes that each watcher pass can start again.
The upload itself has succeeded, so the app is not told.
If the Hub stops first, other computers find the upload when they next [look anyway](#sync-notification-endpoints).

If ntfy does not accept a push message, the Hub retries it for about two minutes and then logs a warning.
When the server itself is down, teammates' Hubs lose their connections too, and catch up when they reconnect.
A Hub that stops between the upload and the message does not announce that push when it restarts.

The Hub also polls every `SMALL_SEA_WATCHER_INTERVAL` seconds (60 by default), which covers teams without a shared ntfy server.
Setting it to 0 turns polling off after one pass at startup.
That is for experiments: some failed work, such as an unfinished inbox read, is retried only on a later pass.

### Watcher-triggered notifications

When a teammate's push count increases, the Hub sends “A teammate has pushed new data” through the recipient's configured service, if any.
It sends at most one alert per participant and berth in each round.
The recipient may use a different server from the sender, or the sender may have no service.
A Hub sends no alert if it already heard the sender's own announcement on the recipient's ntfy server, because the recipient's phone got that one too.
It also sends none for the first counts it reads from a teammate after starting or opening a session, because those pushes may be old.
If a Hub's poll finds a push before the announcement arrives, people on that topic can still see both.
These plain-text alerts do not trigger watcher passes.

When the peer watcher adopts a new local team-DB view, it also asks the
Manager-owned admission-event helper for newly visible teammate
`LINKED_DEVICE` events. The Hub does not inspect admission-event SQL or decide
event taxonomy; it only delivers the returned plain-text notification payloads
through the configured adapter. A missing adapter or failed publish records no
local `notified` mark, and the watcher retries eligible events on later ticks
using notification retry state separate from runtime-reconciliation revision
tracking.

### Future: Apprise

[Apprise](https://github.com/caronc/apprise) is a Python meta-library that wraps ~100
notification services (Slack, Telegram, Pushover, Gotify, ntfy, email, and many others) behind
a single `apprise://` URL scheme. Adding an Apprise adapter would give the Hub coverage of
most remaining services without individual implementations. Planned for the future.

## Real-Time Connectivity

An app can send small messages straight to one teammate's computer until an end time.
By default the Hub accepts live connections only from its own computer.
With `SMALL_SEA_LIVE_ON_NETWORK=true` it accepts them from the network too, which we've tried [between two laptops](../../Experiments/rendezvous/README.md#findings-between-two-laptops).
Either way, apps can reach the Hub's own API only from the same computer.
Then `SMALL_SEA_LIVE_RELAY=<file>` lets it use this person's relay, either Cloudflare's or one they run. [`relay.py`](small_sea_hub/relay.py) says what the file holds.
`SMALL_SEA_LIVE_LOOKUP=<URL>`, such as `stun:stun.cloudflare.com:3478`, names a server that tells the Hub its public address, which is often all that two home networks need to connect directly.
The Hub's log says what kinds of path a session has and which it uses, such as the local network or the internet, without the address.
`SMALL_SEA_LIVE_AVOID_TAILSCALE=true` is for trials: the Hub then doesn't offer or dial Tailscale addresses, and warns in its log if a session gets such a path anyway.
The code is in [`live.py`](small_sea_hub/live.py), and [`link.py`](../small-sea-live/small_sea_live/link.py) wraps [Iroh](https://github.com/n0-computer/iroh-ffi), which makes the connection.
If Iroh can't, [`webrtc.py`](../small-sea-live/small_sea_live/webrtc.py) makes one with [aiortc](https://github.com/aiortc/aiortc).
The app isn't told which one is in use.

The app opens a WebSocket at `/live` with its session token, and says whom to share with and until when, or which offer it accepts.
The live session lasts as long as that WebSocket, so an app that crashes ends it.
`GET /live` lists open sessions and unanswered offers, and `/notifications/watch` wakes when either changes.

The sender's Hub writes its open offers to `runtime/live/<sender>.json` in the team's Core storage, [sealed to each of the recipient's computers](../small-sea-manager/small_sea_manager/live_offers.py), and rewrites the file when a session ends.
One of those computers connects with its team-device key.
The sender's Hub lets it in only if that key belongs to the invited teammate, by its own view of the team, and none of the teammate's other computers has answered.
It then says how many seconds are left, so the two needn't agree on what time it is.

If that computer can't connect, after 10 seconds its Hub writes a reply to its own `runtime/live/` file, sealed only to the computer that made the offer.
The reply says where to reach it, and the sender's Hub calls back.
Both keep trying, so it's enough if either can reach the other.
The sender's Hub ignores a reply unless it answers an open offer and comes from a computer of the person invited, by its own view of the team.
If two of that person's computers reply, it takes the first that it connects to, and calls the other to say so.
An attempt to connect that fails or takes too long, or that another connection replaces, never ends the session.

With `SMALL_SEA_LIVE_ON_NETWORK=true`, the offer also holds a WebRTC invitation for each of the recipient's computers, and each computer is sent only its own.
The sender's Hub adds these just after it first writes the offer.
A reply answers one.
Each names the certificate that its writer will use, so both Hubs know who is there because the offer and reply were sealed and signed.
An invitation works once, so the sender's Hub writes another after a failure or a loss, or when its addresses change, and the other Hub answers it without asking anyone.
If both ways work at about the same time, the sender's Hub keeps Iroh's connection.
When attempts keep failing, the sender's Hub waits longer each time before the next invitation, up to 30 seconds.

One person's relay is enough for both.
Their Hub makes a password that expires, and seals it for the other in the offer or the reply.
The key that makes passwords never leaves the Hub that holds it.
The password lasts a little longer than the session.
Before they connect, the Hub that replies goes by how long the offer says was left when it was written, because their clocks may disagree.
So its password can also outlast the session by however long the offer waited.
Nobody can take it back before then, so a teammate could use the relay for something else, even after being removed.
A password can last at most 48 hours, which is Cloudflare's limit, so a longer session is cut off then and reconnects with a new one.
If only the one who accepts has a relay, the sender's Hub learns of it from the reply and writes a new invitation, which takes another trip through storage.
Whoever runs the relay sees both computers' internet addresses, and when and how much they send, but not what.
Both Hubs ask the relay for an address as soon as they prepare for WebRTC, so it sees them even if they then connect directly.
The log says when a relay has heard from this Hub, and whether it knows its public address.
If the file can't be used, the Hub warns in its log and works without a relay.

One person's address lookup is enough for both, in the same way, and it needs no password.
Whoever runs that server sees both computers' internet addresses and when they prepare to connect, and nothing after that except the packets that keep an invitation open.

Once one computer is let in, the sender's Hub closes its invitations to the others, and writes a new one only if one of them answers, to tell it that it's too late.
It keeps one ready for the computer that's connected, in case the connection is lost.
While an invitation waits, the Hub sends the relay or the lookup server a packet every 15 seconds.

The Hub that replied gives up as `unreachable` after 150 seconds if it never connects, or 270 if its person has a relay or an address lookup.
It rewrites the reply if its addresses change, and clears it when the session ends.

Whoever can read a teammate's storage sees that this file changed and how many envelopes it holds, but not whether they are offers or replies.
If Alice's file changes and then Bob's, that hints that he is answering her.

Before each message, the sender's Hub checks the clock and whether the team has changed.
It ends the session if the teammate has been removed.
A removal that is only disputed doesn't end it.

If the connection is lost, the session is `interrupted`, and the computer that answered keeps dialing until the end time.
It may come back in without asking anyone.
If the offer goes from the sender's storage in the meantime, that ends the session too, as `offer_gone`.
The sender probably stopped, but a damaged or missing file looks the same.
If the sender's addresses change, its Hub rewrites the offer, and the other Hub dials the new ones.
When a session ends, the Hub tells the app at once and then takes the offer out of storage, trying again until that works.
Iroh takes about 30 seconds to notice a lost connection.
Over WebRTC the two Hubs check on each other every 5 seconds, and notice within about 25.
An app that sends nothing doesn't look like a lost connection.

## Encryption Layer

Encrypted-mode sessions publish and read objects through [Cuttlefish uploads](../cuttlefish/cuttlefish/uploads.py).
Each device has one lasting key for everything it uploads to a team, and signs with its identity key.
The Hub encrypts on upload and decrypts on download, transparent to apps.
Passthrough-mode sessions move raw bytes and receive none of the guarantees below.
See the top-level spec for wider context.

### The publication claim

A successful encrypted read means: a device that the accepted team Core associates with the teammate this read expected published these exact bytes for this team, this berth, and this exact logical path.

It does not mean that teammate performed the provider upload, that the provider served the object from its original location, or that this is the newest version.
Copying identical bytes preserves their signatures.
Freshness and provider equivocation are separate concerns (#265).

### Authenticated publication context

Every encrypted upload binds a publication context:

```
["small-sea/object-publication", 1, <team_id hex>, <berth_id hex>, <path>]
```

serialized as compact UTF-8 JSON.
It is logical, not physical: the provider descriptor is deliberately absent, so an object copied to another authorized location keeps its identity and a retained candidate can be inspected at an old location.

`path` is the exact string the Hub received after JSON body or query-parameter decoding, with no normalization.
Two different strings are two different objects even where a provider treats them as aliases.
A reader must present the same string.

The signature covers the team, the context, the device's public key, the key's label, the nonce and the ciphertext, under a purpose of its own.
The encryption covers the first four as well.

A stored object is three parts separated by newlines: the format name `small-sea/upload/1`, one line of JSON with the team, context, writer, key label, nonce and signature, and then the ciphertext as raw bytes.
Any other format is refused; there is no fallback to an older envelope.
Each field has one accepted spelling, so any changed byte is refused.
[Cuttlefish](../cuttlefish/cuttlefish/envelope.py) defines the layout for both the Hub and the Manager.

### Choosing the key for an upload

Before each team upload, the Hub compares the removals that Core records now with those that the device's key lists.
If they differ, it makes a new key first.
This works even if the upload comes before the next watcher round.
Core can record the removal of a teammate, but not yet of a single device, so a stolen device goes on getting keys.
Without an adopted anchor the Hub can't tell who has been removed, so it refuses the upload with 409 `authority_anchor_absent`.

A key that the device already holds is never deleted, including the keys of someone since removed.

### Noticing that this device has forgotten something

A device restored from a backup may have forgotten a removal, and would share new work with the person removed.
[What can a returning computer safely do?](../../Documentation/crypto/returning-computers.md) explains what the Hub can and can't notice.

Before a device first encrypts with a key, the Hub stores a signed note that names the key, at `runtime/upload-keys/in-use/<device>.json` in the team's own Core storage.
It reads the note before it shares anything with a team, unless it has looked in the last five minutes.
The Hub refuses with 409 `history_forgotten` if:

- the note names a key that the device doesn't hold, or
- the device's key lists a removal that Core doesn't mention.

This covers uploads to any of the team's berths, deliveries of keys, invitation snapshots, and starting a live session, which ends with the reason `history_forgotten`, or `storage_not_checked` if this device's storage couldn't be read.
Reading isn't refused, but a read of this device's own upload gives the same error if it signed the upload with a key that it doesn't hold.
If storage can't be read, or the note isn't signed by this device, nothing is shared either.
If there is no note, the Hub writes one.

### Leaving keys for other devices

On each watcher round, the Hub leaves this device's list of keys for every accepted device that hasn't been sent that list, at `runtime/upload-keys/<target>/<sender>.json` in the team's Core storage.
The list holds this device's own keys and those it holds from the same person's other devices, because one of those may be gone when a newcomer arrives.
It never holds a teammate's key.
The Hub looks again when Core changes, when this device receives a key, or when a delivery failed.

The upload doesn't wait for recipients to collect their deliveries.
Once they do, they can read everything that those keys have ever encrypted, including work from before they joined.

### Expected publisher

Object coordinates and device ownership are separate facts.
The context carries no publisher identity; the signature identifies the device, and the Hub finds whose it is by tracing its key through the signed records in Core to the team's first member.
A row in Core's `team_device` table is not enough.
Tracing includes people since removed, because it says whose an upload is, and not whether their work is still accepted.
The Hub remembers the answer until the team's records change.
Sibling devices work without special handling because they resolve to the same teammate.
A label inside a payload never overrides that answer, and a key that happens to decrypt never chooses the expected publisher.

| Read | Expected publisher |
|---|---|
| Own cloud read | The local teammate resolved from session management state |
| Peer cloud read | The teammate the request named |
| Retained-candidate inspection | The local teammate, using the logical path |

Plaintext is returned only after the signature, context and ownership checks all succeed.
Reading changes no stored keys.
Keeping decryption keys does not decide which publications belong to accepted history.

### Read outcomes

Missing evidence and refused publications stay distinguishable, and neither may reach a client as success or as an absent object.

| Outcome | HTTP | `error` |
|---|---|---|
| No key with the label that the upload names | 409 | `upload_key_unavailable` |
| Nothing in Core shows whose device signed it | 409 | `device_ownership_unavailable` |
| Device associated with more than one teammate | 409 | `device_ownership_ambiguous` |
| The read cannot name an expected publisher | 409 | `expected_publisher_unknown` |
| Bytes refused: bad signature, header, context, ciphertext or envelope | 502 | `publication_not_authentic` (with `reason`) |
| Provider-confirmed absence | 404 | — |

For a team upload, the 409 outcomes also carry `writer_device_key_id` and `key_label`: the device that signed it and the key that opens it.
They are hints for finding what is missing.
Cod Sync's Hub stores preserve prerequisite codes in `PublicationPendingError.reason`; Manager's peer Core fetch preserves them in `CorePublicationPendingError.reason`.

The 409 outcomes are prerequisites, not verdicts.
When a fetch stops on any of these outcomes, the error's `missing_commit` names the commit to look for, if a link that the reader could open names it.
It is the publisher’s claim, so a reader still verifies whatever copy it finds.
If the latest link opens but its bundle does not, `unreadable_latest_head` names the advertised head even when the reader already has that commit.
A verified keeper copy lets the reader open the history under the keeper’s ref.
Cod Sync still requires a readable and verified publication to advance the publisher’s ref.
Ownership outcomes are reported only for bytes whose signature, header, and context already verify; altered bytes are refused with 502 even when ownership evidence is also missing.
Ownership is checked before the key is looked for, so an upload from a stranger never prompts a search for a key.
A new invitee's own read waits this way until its accepted ownership row reaches its Core snapshot; reads from an already recognized teammate continue meanwhile.
Retrying is the caller's business — the Hub runs no polling, resolution, or recovery on its behalf.
An empty ownership mapping never authorizes accepting a publication.

### Routes that are raw transport

These routes move bytes and make no publication claim.
Do not describe transport success on any of them as authenticated publication.

| Route | Contract | Who validates the contents |
|---|---|---|
| Any passthrough-mode own/peer/inspection read | Returns the bytes the provider holds, including any legacy plaintext NoteToSelf objects | The accepting app |
| `GET /cloud_proxy` | Raw read for invitation acceptance; the NoteToSelf session grants transport permission, not the remote team's publication identity | The Manager, which unlocks the one object with the invitation's key, compares its SHA-256, and then checks that the inviter signed both. What the invitee can't check is whether the invitation itself came from the right person — bootstrap trust is #262 |
| `GET /bootstrap/cloud_file` with a descriptor-bound token | Raw bytes from the bound location | The bootstrap consumer. Downloaded Core cannot establish its own trust anchor (#262) |
| Runtime artifact own/peer reads | Deliberately outside group encryption: a delivery of the first key cannot be locked with that key, so each is sealed to one device | `receive_delivery`, in the Manager's `upload_key_delivery.py`, which has its own signature check and requires the sender to be a device of the expected teammate under the adopted anchor |
| Notification signals | Hints, not authenticated object bodies | — |

A bootstrap token bound to a pending identity join is not raw transport: the Hub decrypts through it as described under [NoteToSelf](#notetoself).

### NoteToSelf

NoteToSelf has no `team_device` projection and no upload keys, so it does not use the encryption described above (#270).
Instead, all of a participant's devices share one NoteToSelf key, which does not ratchet.
The key lives in each device's device-local database; a new device receives it in the signed welcome bundle when it joins.

- **Writes.** The Hub seals each NoteToSelf sync payload with AES-GCM under the current key.
  The envelope exposes the format (`small-sea/epoch-publication/2`, laid out in the same three parts), key ID and publication context (team ID, berth ID and exact object path).
  The Hub authenticates all three as associated data.
  If the device lacks the key, the Hub returns 409 `epoch_key_unavailable` before writing the object.
- **Passthrough writes are refused.** The Hub returns 403 `note_to_self_requires_encryption` before a passthrough NoteToSelf upload reaches storage.
- **Reads.** An encrypted session's read opens the envelope with the key it names. Bytes that are not such an envelope, were made for another object, or fail decryption are refused with 502 `publication_not_authentic`, not handed back as plaintext. A key this device never received gives 409 `epoch_key_unavailable`.
- **What a read proves.** A successful encrypted read shows that a holder of the shared key sealed those bytes for that team, berth and path.
  An older envelope for the same object can still pass that check; freshness is a separate concern (#265).
  Signed Git history identifies the author of a change.

Signals and runtime artifacts are still outside this encryption.
Runtime artifacts live in the team's Core berth, whichever of the team's sessions uploads or reads them, so a teammate knows where to look and a recorded delivery is true of Core.
Uploading one bumps Core's signal, so the peer watcher also reads each teammate's Core signal for sessions on other berths; when it changes, the watcher checks that teammate's runtime inbox without waking or notifying the watched berth.
Deliveries from this participant's other devices land in the same shared Core, so the watcher follows its own Core signal too, whichever berth the session watches.
If an inbox read fails for a reason other than absence, the watcher keeps the signal change pending and checks the inbox again on the next pass.
`signals.yaml` shows the provider the berth ID and an update counter, so the provider can see when the berth changes.

## HTTP API

All app-facing endpoints except `/sessions/request` and `/sessions/confirm`
require a Bearer token:

```
Authorization: Bearer <session_token_hex>
```

### Session endpoints

**`POST /sessions/request`**

```json
{ "participant": "<nickname>", "app": "<app_name>", "team": "<team_name>", "client": "<client_name>" }
```

Response:
```json
{ "pending_id": "<hex>" }
```
(In sandbox mode, for `client = "Smoke Tests"`, also includes `"pin": "<3-digit string>"` for test automation.)

After too many wrong PINs for this team and app, the Hub returns `429` `too_many_wrong_pins`.

If the participant or team is unknown, the Hub returns `404`.

If the request is well-formed but Manager action is required before the app can
open a berth session, the Hub returns:

```json
{
  "error": "app_bootstrap_required",
  "reason": "app_unknown",
  "app": "SmallSeaCollectiveFiles",
  "team": "ProjectX"
}
```

The HTTP status is `409 Conflict`. `reason` is one of:

| Reason | Meaning |
|---|---|
| `app_unknown` | No app row matching the requested friendly name exists in either the participant's NoteToSelf registration scope or the requested team's activation scope. |
| `participant_berth_missing` | The app is activated for the requested team, but the participant has no NoteToSelf registration berth for it. |
| `team_berth_missing` | The participant has registered the app, but the requested team has not activated it. |
| `app_friendly_name_ambiguous` | More than one app row matches the requested friendly name in the relevant resolution scope; the Hub refuses to pick by row order. |

For v1, app IDs are locally generated and do not align across NoteToSelf and
team scopes. The Hub therefore bridges the two scopes by friendly-name match
only when each side has exactly one candidate. Friendly names are not global
identity; ambiguity is preserved for Manager repair.

---

**`POST /sessions/confirm`**

```json
{ "pending_id": "<hex>", "pin": "<3-digit string>" }
```

Response: `"<session_token_hex>"` (bare string).

Errors: `400` `wrong_pin`, after which the request still waits for the right one; `404` `pin_used_up` if that was the fifth wrong try, so the app needs a new one; `429` `too_many_wrong_pins` if this berth has had too many lately; `404` `pin_expired` if the request expired, was already confirmed, or never existed, so the app needs a new one.

---

**`GET /sightings`**

Returns the Hub's local observations of app-bootstrap failures for Manager
review. Sightings are observations, not decisions: Manager owns registration,
activation, and any local disposition rules for suppressing repeated prompts.

Requires a Bearer token for a `SmallSeaCollectiveCore` session. The Hub returns
only sightings for that session's participant. Other app sessions receive `403`,
and unauthenticated callers receive `401`.

Each row includes `participant_hex`, `app_name`, `team_name`, `client_name`,
`first_seen_at`, `last_seen_at`, `seen_count`, and the latest `reason`.
The `last_seen_at` value is returned byte-identical to the stored column so
Manager can use it as a precondition on `POST /sightings/clear`.

Repeated requests from the same participant/app/team/client tuple update the
existing sighting atomically rather than appending unbounded rows.

`GET /sightings` is read-only.
It does not prune stale rows or otherwise mutate Hub state.

---

#### Sighting lifecycle

Sightings are **active local observations**, not durable audit history.

- A sighting is recorded when an app-bootstrap request fails on `_resolve_berth`.
- Once participant registration and team activation exist for the same tuple,
  Hub `_resolve_berth` opens the session and `request_session` does not record
  a fresh sighting.
- Resolved sightings are cleared by Manager refresh through
  `POST /sightings/clear`, after Manager re-evaluates the row against current
  local state and decides no prompt remains.
- Sightings that have not been bumped within the configured stale window
  (default 30 days) age out through `POST /sightings/prune-stale`.
- A future retry recreates the row, so cleanup is not a durable rejection.

Sightings remain local Hub state and are never synced to peers.
Apps cannot list, clear, or otherwise mutate them — only Manager/Core sessions
can.

Hub-written timestamps (`first_seen_at`, `last_seen_at`, and the stale-window
cutoff used for pruning) are canonical UTC ISO-8601 strings with exactly six
fractional digits and a `+00:00` offset, e.g. `2026-05-01T12:00:00.000000+00:00`.
That makes lexicographic SQL comparison match chronological order.

---

**`POST /sightings/clear`**

Deletes a single sighting whose `(app_name, team_name, client_name)` matches
the request body, scoped to the participant derived from the session token.
The body must also include a `last_seen_at` precondition: the Hub deletes only
when the row's stored `last_seen_at` is byte-identical to the supplied value.

```json
{
  "app_name": "SmallSeaCollectiveFiles",
  "team_name": "ProjectX",
  "client_name": "ssc-files:default",
  "last_seen_at": "2026-05-01T12:00:00.000000+00:00"
}
```

All four fields are required. Empty strings are literal values; there is no
wildcard delete. Manager must echo `last_seen_at` from `GET /sightings`
without parsing or reformatting.

Response: `{ "deleted_count": 0 | 1 }`. The endpoint is idempotent: if no row
matches (already cleared, or `last_seen_at` was bumped by a concurrent retry),
the response is `200` with `deleted_count = 0`.

Authorization is identical to `GET /sightings`: a Bearer token for a
`SmallSeaCollectiveCore` session. Other app sessions receive `403`;
unauthenticated callers receive `401`.

---

**`POST /sightings/prune-stale`**

Deletes sightings for the session's participant whose `last_seen_at` is
strictly older than the stale-window cutoff (default 30 days). Rows exactly
at the cutoff survive until a later prune pass.

The request body is empty. `{}` is also accepted because some clients post
JSON bodies by default.

Response: `{ "pruned_count": <int> }`.

Authorization matches `GET /sightings` and `POST /sightings/clear`. Pruning
is participant-scoped: a session for participant A cannot prune participant
B's rows.

---

### Cloud storage endpoints

**`POST /cloud/setup`** — Materialize the provisioned cloud location for the current session's berth.
Safe to call multiple times.

Success response:
```json
{ "status": "materialized", "location": "<provider-facing locator>" }
```

or:
```json
{ "status": "materialized_with_locator", "location": "<provider-issued locator>" }
```

Errors:

- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_location_missing" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_credentials_missing" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_user_action_required" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_materialization_failed" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_allocation_conflict" }`

---

**`POST /manager/cloud_storage/{cloud_storage_id}/drive_ids`** — Manager sessions only.
Two IDs from Google Drive's `files.generateIds`, for an allocation the Manager is about to write on that account; the Hub writes nothing.

```json
{ "folder_id": "<id>", "index_file_id": "<id>" }
```

Errors:

- `400` if the account isn't on Google Drive
- `404` if the session's participant has no such account
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_credentials_missing" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_sign_in_required" }` or `"cloud_sign_in_unavailable"` if the token refresh failed
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_materialization_failed" }` when Drive refuses or can't be reached

---

**`POST /manager/cloud_sign_in`** — Manager sessions only.
Swaps the code from a browser sign-in for credentials that the Manager will store (OAuth 2 with PKCE). Only Dropbox and Google Drive so far.

```json
{ "protocol": "dropbox" | "gdrive", "client_id": "<our app>", "client_secret": "<only for Google>", "code": "<code>",
  "code_verifier": "<verifier>", "redirect_uri": "<the address the browser came back to>" }
```

Response:
```json
{ "refresh_token": "<token>", "access_token": "<token>", "token_expiry": "<ISO 8601>", "account_id": "<the provider's ID>" }
```

For Google Drive, the account's ID is the `permissionId` that Drive gives for its owner, so the Hub needn't ask for an email address.

Errors: `400` for another provider; `409` with `cloud_sign_in_required` if the provider refuses the code or the person didn't allow access to Drive, or `cloud_sign_in_unavailable` if it can't be asked.

---

**`POST /manager/cloud_storage/{cloud_storage_id}/check`** — Manager sessions only.
Finds out whether an account works for sharing: in a new folder, the Hub writes a file, reads it back, and reads it without credentials as a teammate would, then deletes the folder. Only Dropbox and Google Drive so far.

```json
{ "failed": null }
```

or `{ "failed": "write" | "read" | "teammate_read", "detail": "<what the provider said>" }`.

Errors: `400` for another provider; `404` if the participant has no such account; `409` with `cloud_credentials_missing`, `cloud_sign_in_required` or `cloud_sign_in_unavailable`.

---

**`POST /cloud_file`** — Upload a file.

```json
{
  "path": "<remote path>",
  "data": "<base64>",
  "expected_etag": "<etag or null>",
  "notify": false
}
```

`notify` (default `false`): when `true` and the upload succeeds, the Hub atomically increments
`signals.yaml` in the session's cloud bucket and pulses the berth event so other sessions on
the same berth are notified without waiting for the next watcher round.
Cod Sync sets `notify=true` when uploading `latest-link.yaml`.

Response:
```json
{ "ok": true, "etag": "<etag>", "message": "" }
```

Errors:

- `409` on CAS conflict
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_location_missing" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_credentials_missing" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_user_action_required" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_materialization_failed" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_allocation_conflict" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "announcement_missing" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_setup_incomplete" }` for an indexed berth (Dropbox, Google Drive) whose index explicit setup hasn't created yet
- `409` with `{ "error": "epoch_key_unavailable" }` for an encrypted NoteToSelf session on a device with no NoteToSelf key
- `403` with `{ "error": "note_to_self_requires_encryption" }` for a passthrough NoteToSelf session

---

**`GET /cloud_file?path=<remote path>`** — Download a file.

Response: the object bytes as `application/octet-stream`, with the object's
etag in the `ETag` header.

Errors:

- `404` if not found
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_location_missing" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_credentials_missing" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_user_action_required" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_materialization_failed" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_allocation_conflict" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "announcement_missing" }`
- `409` with `{ "error": "cloud_storage_required", "reason": "cloud_setup_incomplete" }`

---

**`GET /peer_cloud_file?teammate_id=<hex>&path=<remote path>[&expect_present=true]`** — Download a file from a peer's
cloud location via the Hub proxy. The Hub resolves the target
teammate's readable location solely through the newest valid
`teammate_berth_storage_announcement` for `(teammate_id, session.berth_id)`.
There is no `team_device` transport fallback.
`expect_present` says the caller has evidence the object exists, such as a link or bundle that a head names; it changes only how an indexed berth's reader treats a path its cached index lacks (see Dropbox above).
Cod Sync sets it for links and bundles. `GET /cloud_proxy` takes it too.

Response: the object bytes as `application/octet-stream`, with the object's
etag in the `ETag` header.

Errors: `404` if peer not found or file not found.

---

**`POST /manager/invitation_snapshot`** — Manager sessions only.
Body: `{ "proposal_id": "<hex>", "data": "<base64>" }`.
Store the copy of Core that an invitation points to, at `invitations/<proposal_id>` in the team's Core storage.
The invitee holds no team key, so the Manager locks this copy itself, with a key that only the invitation carries.
The Hub accepts only an object in the `small-sea/invitation-snapshot/1` format, and can't check more than that.
It raises no signal, because no teammate is waiting for it.

Errors: `400` for a malformed ID or object; `502` if storage refused it.

---

**`GET /manager/upload_key_delivery?teammate_id=<hex>&sender_device_key_id=<hex>`** —
Manager sessions only.
Return `{ "delivery": "<base64>" }`, the upload keys that the named device of the teammate left for this session's own device, read from the teammate's Core storage.
The Hub builds the path itself; it does not judge the delivery.
The Manager uses this after a read fails for lack of a key or an owner, to receive a delivery that may introduce a device it does not yet trust.

Errors: `404` if no delivery is stored; `409` `peer_storage_unknown` if the teammate has no known Core route.

---

**`GET /peer_signal?teammate_id=<hex>`** — Return the parsed signal file for a peer.

Response:
```json
{ "version": 1, "berths": { "<berth_id_hex>": <count>, ... }, "etag": "<etag>" }
```

Returns `304` if `If-None-Match` header matches current etag.
Errors: `404` if the peer's `signals.yaml` does not exist yet.

---

### Sync notification endpoints

**`POST /notifications/watch`** — Wait until something this session can see changes.

```json
{ "since": "<marker>", "timeout": 30 }
```

Response:
```json
{ "marker": "<opaque>", "peers": { "<teammate_id_hex>": <push count>, ... }, "own_count": <push count>, "keep_open": ["manager"] }
```

The marker stands for the state the reply describes.
The Hub answers once that state differs from `since`, or after `timeout` seconds with the same marker.
Without `since`, or with a timeout of 0, it answers at once.
A change between two calls is not missed, because the next call compares states instead of waiting for an event.

The state covers:

- `peers`: how often each teammate has pushed to this berth.
- `own_count`: how often this participant has pushed to it, from any of their devices, including this one.
- What this device knows of the team: its team database and which upload keys it has.
  The reply doesn't say what changed there.
  An app that was refused for lack of a permission or a key tries again.
- `keep_open`: what must keep running on this computer before the participant's other devices can use what this app uploads.
  It lists `"manager"` while another device of theirs can't get this device's permission to sign for the app, and `"hub"` while one has yet to be sent the keys that open this device's uploads.
  A device that this one linked got both as they stood then.
  Empty means that the other devices can finish without this one, not that they have.
  It names both if the Hub can't tell, and is always empty for someone with one device.
- How many times apps were due to look anyway.
  The marker changes every `SMALL_SEA_LOOK_INTERVAL` seconds (300 by default) even without news, in case news went missing.
  For example, an upload whose push count never rose is in storage, but no Hub can report it.
  Other news neither delays nor replaces this, and 0 turns it off.

A new marker means that something may have changed, so an app must be able to act on it twice without harm.
The Hub checks the state when it hears of a push from any device, when it signs for an app, at the end of each watcher pass, and at each call.

**`POST /manager/team_changed`** — Run a watcher pass now.
Manager sessions only.
The Manager calls this after it combines Core from another of the participant's devices.
New team facts can make an earlier push readable, and without this call the Hub would not look until its next pass.
Returns `{ "ok": true }` before the pass has finished.

---

## Local Data

The Hub maintains its own local SQLite database at `{root_dir}/small_sea_collective_local.db`,
separate from Small Sea Manager's databases. It uses schema version (`PRAGMA user_version`) for
migrations.

**`session` table** — Active sessions:

| Column | Type | Notes |
|---|---|---|
| `id` | BLOB | UUID7, primary key |
| `token` | BLOB | 32 random bytes; used as Bearer credential |
| `created_at` | DATETIME | |
| `duration_sec` | INTEGER | NULL = no expiry (current default) |
| `participant_id` | BLOB | Matches `Participants/{hex}` directory name |
| `team_id`, `team_name` | BLOB / TEXT | From Manager's `team` table |
| `app_id`, `app_name` | BLOB / TEXT | From Manager's `app` table |
| `berth_id` | BLOB | Resolves Manager-provisioned berth cloud allocation |
| `client` | TEXT | Human name of the requesting client |

The `notification_service` table lives in the participant's NoteToSelf DB (managed by Small Sea
Manager), not the Hub's local DB. See §Notifications above.

**`pending_session` table** — In-flight approval requests (deleted on confirm or expiry):

| Column | Type | Notes |
|---|---|---|
| `id` | BLOB | UUID7, primary key |
| `participant_hex` | TEXT | |
| `team_name`, `app_name`, `client_name` | TEXT | |
| `pin` | TEXT | 3-digit zero-padded string |
| `created_at`, `expires_at` | TEXT | ISO 8601; TTL is 5 minutes |

**`unknown_app_sighting` table** — Hub-local app-bootstrap observations:

| Column | Type | Notes |
|---|---|---|
| `participant_hex` | TEXT | Participant whose Hub observed the request |
| `app_name` | TEXT | Friendly app name claimed by the client |
| `team_name` | TEXT | Requested team name |
| `client_name` | TEXT | Stable app-chosen client installation label |
| `first_seen_at`, `last_seen_at` | TEXT | ISO 8601 timestamps |
| `seen_count` | INTEGER | Incremented on repeated sightings |
| `reason` | TEXT | Latest structured bootstrap rejection reason |

Unique key: `(participant_hex, app_name, team_name, client_name)`.
Sightings are local to this Hub and are not synced.
`first_seen_at` and `last_seen_at` are written through a single canonical
helper that uses `isoformat(timespec="microseconds")` with `+00:00`, so that
lexicographic comparison of the column matches chronological order.

**`known_commit` table** — Commits that need no decision if their signer is later removed:

| Column | Type | Notes |
|---|---|---|
| `participant_id`, `berth_id` | BLOB | Whose session asked, and for which berth |
| `commit_id` | TEXT | The Hub judged it authorized while its signer was on the team, or the user accepted it |

If this table is lost, the Hub asks again about old work by removed teammates.

## Open Questions

- Can a single Hub instance serve multiple users on the same device?
- How will credential storage evolve when the encryption layer is implemented?
