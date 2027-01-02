# Small Sea Manager — Spec

## Overview

Small Sea Manager is the essential built-in user application for Small Sea Collective. It manages:

- **Teams** — create, configure, and leave teams
- **Membership** — invite teammates, accept invitations, set berth integration modes, remove teammates from the local team view
- **Devices** — link new devices, revoke old ones, manage the participant's device identity
- **Apps** — register which apps are active for each team (berth management)
- **Service Subscriptions** — configure the cloud storage accounts, notification services, and other general-purpose services that the Hub needs to operate
- **Identity/Trust** — key management, device linking, participant unification

The Manager comes with two primary user interfaces built on a shared business logic layer:

- **Web UI** — local server, accessed via browser
- **CLI** — command-line interface

## Architecture

### Manager ↔ Hub relationship

The Manager has a special but well-defined relationship with the Hub:

1. **Direct DB writes** — The Manager is the sole writer of the participant's `core.db` files (NoteToSelf and per-team). The Hub reads these databases directly (file-watch + cache flush). There is no API between them for this data. The Manager never calls Hub endpoints to read or write team/membership/invitation data.

2. **Hub as app client** — The Manager also uses the Hub as a regular app client (via `small_sea_client.client`) to perform cloud operations: pushing and pulling berth data through Cod Sync. This is done via Hub sessions, one per berth, opened lazily as needed.

This means the Manager has *two distinct layers*:

- **Provisioning layer** (`provisioning.py`) — direct filesystem and SQLite operations: creating participants, initializing databases, running git, writing invitation records. No network I/O.
- **Session layer** (`manager.py`, `TeamManager`) — Hub client sessions used only for cloud sync and any Hub-mediated network operations. Reads team data from local DB, not from the Hub API.


### Single participant per installation

Each Manager/Hub installation serves exactly one participant. There is no multi-user Hub or shared Manager instance. `root_dir` (the participant's data directory) is fixed at install time and provided to the Manager process as config. For testing, `root_dir` is passed as a CLI argument or environment variable.

---

## File Layout

```
{root_dir}/
  Participants/
    {participant_hex}/           ← UUIDv7 hex, device-local participant ID
      NoteToSelf/
        Sync/                    ← git repo
          core.db                ← NoteToSelf DB (see schema below)
          .gitattributes         ← splice-sqlite merge driver config
      {TeamName}/
        Sync/                    ← git repo
          core.db                ← Team DB (see schema below)
          .gitattributes
      FakeEnclave/               ← password-derived encrypted key storage
                                    (used on devices without a hardware secure enclave)
```

All IDs are UUIDv7 (time-ordered, random), stored as 16-byte BLOBs, except teammate IDs.
A teammate ID is a fingerprint of the first device key that the person used in the team (`teammate_id_for` in `wrasse_trust/keys.py`).
So nobody can certify a key of their own as someone else's: a membership certificate that names any other ID is ignored.

---

## Data Model

There are two kinds of `core.db`:

### NoteToSelf storage

NoteToSelf is now split into:

- shared DB: `NoteToSelf/Sync/core.db`
- device-local DB: `NoteToSelf/Local/device_local.db`

The shared DB is safe to sync across a participant's devices. The local DB
holds credentials, private-key refs, and the keys for uploads that should
never leave the current device.

### Shared NoteToSelf DB (`NoteToSelf/Sync/core.db`)

Stores this participant's personal Small Sea metadata. The Hub reads it to know what teams, apps, cloud accounts, and devices exist.

| Table | Purpose |
|-------|---------|
| `participant` | The participant's own identity record (name, canonical ID) |
| `participant_unification` | Maps device-local participant IDs to a canonical person ID (see §Device Management) |
| `user_device` | Devices registered as belonging to this participant; each carries explicit bootstrap encryption and signing public keys |
| `nickname` | Human-readable names associated with this participant |
| `team` | Lightweight pointer to each team the participant belongs to; `self_in_team` is the teammate ID in that team's DB |
| `app` | Apps registered for the NoteToSelf team |
| `team_app_berth` | Berths for the NoteToSelf team (one per app; carries `team_id` since NoteToSelf DB may host multiple teams' personal berths) |
| `cloud_storage` | Shared cloud account locator metadata (`protocol`, `url`, `client_id`); `path_metadata` holds the provider's ID for the account, if a sign-in gave one |
| `berth_cloud_allocation` | Local participant's selected storage location for a berth |
| `notification_service` | Shared notification-service metadata (`protocol`, `url`) |
| `team_device_key` | Shared public metadata for this identity's team-device keys |

### Device-local NoteToSelf DB (`NoteToSelf/Local/device_local.db`)

| Table | Purpose |
|-------|---------|
| `cloud_storage_credential` | Per-device cloud auth material (S3 secrets, OAuth refresh/access tokens, etc.) |
| `notification_service_credential` | Per-device notification credentials |
| `team_device_key_secret` | Local private-key refs for this device's team keys |
| `upload_key`, `upload_key_in_use` | Lasting keys for uploads, and which one this device encrypts with |
| `upload_key_delivery`, `upload_key_receipt` | Which keys were sent to each device, and which deliveries arrived |

Schema versions are tracked independently via SQLite `PRAGMA user_version`.

### Team DB (`{TeamName}/Sync/core.db`)

Stores the shared state for one team. All teammates maintain their own copy; changes are merged via Cod Sync and the splice-sqlite merge driver.

| Table | Purpose |
|-------|---------|
| `teammate` | Current projection with one row per team teammate; the primary key is that teammate's team-local identity |
| `teammate_unification` | Maps multiple teammate IDs to the same person (for the oops-unification device flow; see §Device Management) |
| `app` | Apps active for this team |
| `team_app_berth` | Berths for this team (one per app; `team_id` omitted — implicit from which DB this is) |
| `berth_role` | Current projection of per-teammate, per-berth integration mode using the existing `read-only` or `read-write` values |
| `invitation` | Current mutable projection of invitation workflow state |
| `team_device` | One row per team device; carries device identity only (no storage-routing fields) |
| `teammate_berth_storage_announcement` | Signed peer-readable storage locations scoped to `(teammate_id, berth_id)` |

Manager-local admission prompt dismissals are stored in a per-team sidecar DB outside `Sync/`, keyed by `(event_type, artifact_id)`, so ignored prompts persist across restarts without becoming synced team state.

The current schema stores mutable teammate projections.
The target Core also stores signed **Team Constitution** events — see [`Documentation/team-constitution.md`](../../Documentation/team-constitution.md).
The core event DAG provides content integrity, signatures, technical-origin binding, and parent links.
Manager extensions interpret admission, device, integration-mode, and routing payloads and may maintain mutable tables for their local product policy.
Those tables are not Constitution-core consensus state.


---

## Per-Berth Integration Modes

The current Manager/Hub policy has two per-berth teammate modes:

- **automatic** — the local policy monitors this teammate's ordinary berth publications and integrates eligible changes by default
- **proposal-only** — the local policy does not monitor ordinary publications from this teammate; the teammate submits signed proposals

The distinction controls expected integration behavior rather than authorship or cryptographic capability.

The current `read-write` value approximates `automatic`, and the current `read-only` value approximates `proposal-only`.
The current Manager role names are convenience presets over those two values: `steward` selects automatic everywhere, and `contributor` selects proposal-only on Core and automatic on other berths.
They are product categories, not Constitution-core concepts.
The default invitation preset remains `steward` in the current implementation.

This is deliberately a shallow involvement model for medium-sized teams.
It lets a smaller inner group perform routine integration while an outer group mostly observes and proposes, reflecting the different levels of engagement and accountability a medium-sized team really has.
The target Manager model uses these two modes rather than a general group-governance toolkit; a team-configurable role scheme that maps richer roles onto integration expectations is a plausible future direction, not a current commitment.

The Manager-facing `steward` preset remains current UI shorthand for automatic Core integration.
The admission and integration extensions, rather than the Constitution core, define how that role is authorized.

> The intended Hub policy is to monitor and integrate ordinary changes only from teammates in automatic mode in its local Manager projection.
> The current watcher still discovers signals from every teammate.
> The Manager fetches every teammate's Core too, and decides [by who signed each thing](#taking-in-teammates-core-automatic) what it takes in by itself.
> Strict mode-aware replication depends on separating ordinary publication discovery from the merge-request discovery path explored in issue #162.

Different participants may make different local integration choices.
The Constitution core preserves concurrent heads and does not resolve those choices by identifier or arrival order.

---

## Operations

### First-Run Setup

**Create participant**

Creates the participant directory, initializes the shared and device-local
NoteToSelf DBs plus the NoteToSelf git repo, and generates a device key
(stored in the hardware secure enclave if available, otherwise in
`FakeEnclave/` with password-derived encryption). Should be the only operation
that creates a `participant_hex`.

Inputs: `root_dir`, `nickname`, optional `device` label.

`small-sea-manage --root-dir DIR setup` asks for the nickname on a web page, creates the participant, prints its `participant_hex` and exits.
The [`small-sea` command](../small-sea-start/README.md) runs it the first time, before it starts the Hub and the Manager.

After creation, the participant has a NoteToSelf berth but no cloud storage and no teams other than NoteToSelf.

---

### Device Management

A *participant* represents a person (or bot). A *device* is a specific hardware+software installation. One participant can have many devices.

#### Link new device — primary flow

The primary flow is now explicitly split into **identity join** and later
**team join**.

Identity join:

1. On the **new device**: the Manager generates a NoteToSelf device keypair,
   persists the private keys locally, and produces a small public join-request
   artifact (`device UUID + bootstrap-encryption public key + signing public key`)
   plus a short human-verifiable authentication string.
2. The join-request artifact is delivered out-of-band to an **existing
   device**.
3. On the **existing device**: the Manager compares the same short
   authentication string, adds the new device to shared `user_device`,
   commits NoteToSelf locally, publishes NoteToSelf through a normal
   NoteToSelf Hub session when the configured provider supports it,
   signs the welcome bundle plaintext with its NoteToSelf signing key,
   and returns a short-lived encrypted welcome bundle.
   For a Cloudflare R2 remote, it first asks its Hub to set up the NoteToSelf bucket, which turns on the bucket's public read URL, and puts that URL in the bundle's remote descriptor: the new device has no credentials, and R2 allows no anonymous reads through its S3 API.
   Anyone who learns the URL can see which NoteToSelf objects exist, their sizes, and when they change, but not their contents, which are encrypted.
4. On the **new device**: the Manager decrypts the welcome bundle, initializes
   only device-local NoteToSelf state, asks its own local Hub for a
   bootstrap-scoped fetch capability, pulls NoteToSelf from the shared
   remote through that Hub transport, verifies the welcome-bundle signature
   against the pulled `user_device` signer key, and blocks further use if
   that verification fails.

The two human comparisons have different jobs.
The first authentication string lets the existing device verify the public join request before admitting it.
The second confirmation string covers the join artifact, signed welcome-bundle plaintext, and signature;
comparing it with the existing device's value confirms that both devices hold the same join transcript.
The post-fetch signature alone proves only that the bundle was signed by a device key listed in the fetched
NoteToSelf database, because the bundle itself supplied the remote descriptor selecting that database.
The current API returns the second confirmation string after local setup, fetch, and signature verification;
it does not record whether the human comparison occurred or matched.
The comparison, or an equivalently authenticated bundle-delivery channel, supplies evidence that the fetched
identity is the one associated with the intended authorizing device rather than a self-consistent substitute.
That is device-local ceremony evidence, not team standing or a global trusted-installation verdict.
Manager should expose the evidence state separately from policy; the default handling of unconfirmed and mismatched
states is a local product decision.

The default Manager policy is conservative.
Before authorizer binding is confirmed, it may decrypt, create isolated local bootstrap state, fetch NoteToSelf,
verify the bundle, and display the identity and comparison evidence needed to finish the ceremony.
Ordinary use of that identity, remote mutations, team joins, and key distribution wait for a matching comparison or
an equivalently authenticated delivery result.
A mismatch remains visible and does not become a match through policy.

The research UI exposes one conspicuous, device-local dangerous override that permits ordinary actions despite an
unconfirmed or mismatched authorizer binding.
The override preserves and displays the underlying evidence state and does not bypass parsing, AEAD, signature, or
artifact-version verification.
It exists to make research and testing possible, not as a second trust mechanism.
The exact persisted status shape and mismatch cleanup remain implementation decisions.

The [target identity-authority policy](../../Documentation/bootstrap-trust.md#entry-path-sibling-device) uses retained signed delegation when it survives and permits an explicit, scoped local recognition decision when it does not.
The decision cites the exact exchange and prior evidence and preserves missing or disputed history; it does not manufacture a verified chain.
Other devices may decline that recognition, and it grants no team membership or enrollment power.
This target policy and its durable decision records are not implemented by the unsigned `user_device` projection.

After identity join, the new device knows about the participant's devices,
teams, and apps through NoteToSelf, but it does **not** automatically join
every team.

Per-team join remains a separate later flow:

1. The device generates a team-specific keypair.
2. The device requests or records team participation.
3. A device already participating in that team issues the necessary trust
   material (`membership` / `device_link`).

The [bootstrap trust transcript](../../Documentation/bootstrap-trust.md#entry-path-sibling-device) specifies the target evidence delivery from an empty team store.
After explicit team selection, a request signed by the newcomer's recognized identity-device key binds its fresh team-device key.
The recognized sibling signs a response committing to that request, an explicit team-authority anchor, the selected Constitution frontier and exact snapshot digest.
The newcomer retains that response before fetching through the Hub, then checks the sibling's team enrollment authority separately from the identity signature.
A fresh per-team human comparison remains an alternative delivery authentication route.
Neither an unsigned NoteToSelf team row nor identity recognition grants team authority.
This target sequence is not implemented by the current linked-device flow below.

#### Prepared recovery — target flow

Routine device linking always creates a fresh device key and never copies an existing device's operational private key.
A device therefore cannot impersonate a lost sibling, even when the same person controls both.

The target Manager allows a participant to prepare a separate per-team recovery key and the supporting recovery data in advance for storage outside routine Small Sea sync.
Using that material is a loud, separate ceremony that authorizes a fresh device key for the existing teammate ID and appends a signed recovery event to Core.
One of the person's own devices must have signed for the recovery key beforehand.
A teammate can't vouch for it later, because the ID comes from the person's first key.
The final protocol must bind the current Core state, expose replay or rollback attempts, and retire or rotate used recovery capability where appropriate.

If the participant has neither an enrolled sibling device nor usable prepared recovery material, Manager must not manufacture continuity.
It guides the person through tier-two recovery: create a new per-team teammate ID, seek fresh admission, and rebuild the relevant connections.
The backup format, storage UX, and signed recovery-event schema are not implemented yet.

#### Linked-device team bootstrap into an existing team

The current implemented slice is **per-team** and **same-teammate**: an already
linked device can be bootstrapped into one existing team by another device that
already belongs to the same participant in that team. This is not a blanket
"join every known team" operation. Each team is bootstrapped independently.

Protocol/product boundary:

- **Payload 0 prerequisite** — Before linked-team bootstrap begins, the joining
  device must already know the team exists in shared NoteToSelf, normally
  through NoteToSelf refresh.
  It does not need a local clone of the team's Core.
  The sibling's signed response names the Core berth and Core head, and its
  encrypted payload carries a Git bundle of the sibling's Core `main` at that
  head.
  A joining device without a clone verifies the signer against the team device
  keys in its NoteToSelf, imports the bundle into a fresh `Sync` dir, and
  deletes that dir if the head, the berth, or the clone's own certificates
  disagree with the signed response.
  This is a cold start, not Core integration (#226/#228): the device has no
  Core history to merge.
  It also is not #190's signed-history verification, which is not wired up
  yet; nothing checks who authored the commits behind the signed head.
  Evidence: `create_linked_device_bootstrap(...)` and
  `finalize_linked_device_bootstrap(...)` in
  `small_sea_manager/provisioning.py`.
- **Scope of the current slice** — The current flow bootstraps the new device
  into one team using a sibling device of the same teammate.
  The sibling hands over every upload key it holds, so the new device can open whatever the sibling can.
  Each team is bootstrapped independently; this is not a blanket "join every known team" operation.
  Evidence of bootstrap flow structure:
  `prepare_linked_device_team_join(...)`,
  `create_linked_device_bootstrap(...)`,
  and `finalize_linked_device_bootstrap(...)` in
  `small_sea_manager/provisioning.py`.
- **The new device's own key** — Each device encrypts its uploads with a key of its own.
  After the new device's first upload, its Hub delivers that key to the team's other devices like any other.
  Evidence: `prepare_deliveries(...)` and `receive_delivery(...)` in
  `small_sea_manager/upload_key_delivery.py`.

Current same-teammate flow:

1. The joining device calls `prepare_linked_device_team_join(...)`, generates a
   fresh team-device keypair plus X3DH prekeys, stores the bootstrap session in
   device-local NoteToSelf state, and emits a signed join-request bundle.
   The request also carries the device's first signed prekey bundle for the team (`device_prekey_bundle`).
   That is separate from the X3DH prekeys, which protect only the response to this request.
   It also carries the device's signature over the team and its owner's teammate ID (`device_link_signature`).
   The sibling puts that in the `device_link` cert, and every device ignores a link that its subject didn't sign.
   Otherwise a teammate could claim someone else's device.
   Evidence: `prepare_linked_device_team_join(...)` and the
   `linked_team_bootstrap_session` table in
   `small-sea-note-to-self/small_sea_note_to_self/sql/device_local_schema.sql`.
2. An already-live sibling device calls `create_linked_device_bootstrap(...)`,
   verifies the NoteToSelf signature and proposed team-device signature, issues
   the `device_link` cert, encrypts an X3DH + ratchet bootstrap envelope
   containing every upload key it holds for the team, and records a pending
   bootstrap breadcrumb.
   Its own person's keys are marked as such, since the new device may pass on
   those and never a teammate's.
   Payload version 7 signs the team origin and carries a Constitution bundle inside the encrypted response.
   The sibling publishes the new device's prekey bundle in the same Core commit as the link, after checking that the new device signed it.
   If the sibling already has a newer bundle for that device, it keeps the newer one.
   So any device that learns of the link can send the new device its keys.
   Without that, a new device that finds Core encrypted with a key it lacks could neither read it nor publish the bundle that would bring it the key.
   The founder's device signs the sibling's `add_device` event before exporting the Core baseline.
   The joining Manager checks both device keys against the verified founder membership and pins the origin locally.
   Invitations also carry the signed origin.
   Until admission events move to the spine, invited members link their own devices through the existing certificate ceremony.
   Earlier payload versions are rejected; recreate pending bootstrap bundles with the updated Manager.
   Evidence: `create_linked_device_bootstrap(...)` in
   `small_sea_manager/provisioning.py`.
3. The joining device calls `finalize_linked_device_bootstrap(...)`, verifies
   the cert and authorizing device signature, stores the upload keys locally,
   persists its own team-device key, stores its Team-X
   prekey bundle if its Core copy lacks it, stores the `device_link` cert in the local team DB, and
   returns success.
   Evidence: `finalize_linked_device_bootstrap(...)` in
   `small_sea_manager/provisioning.py`.
4. The joining device's Hub makes its own key before its first upload, and
   delivers it to the other devices.
   Evidence: `test_linked_device_bootstrap_round_trip_same_teammate`.

Retry/idempotency status in the current slice:

- Repeating `prepare_linked_device_team_join(...)` while an unfinalized bootstrap
  session already exists for the same team is rejected rather than silently
  orphaning the first session.
  Evidence: `prepare_linked_device_team_join(...)` and
  `test_linked_device_bootstrap_prepare_reentry_is_rejected`.
- Repeating `finalize_linked_device_bootstrap(...)` for the same bootstrap bundle
  is idempotent once the success result has been stored.
  Evidence: `finalize_linked_device_bootstrap(...)` and
  `test_linked_device_bootstrap_retry_after_interrupted_finalize_is_idempotent`.
- Repeating `create_linked_device_bootstrap(...)` with the exact same valid join
  request bundle is handled by **store-and-replay**: the authorizing device
  returns the originally stored bootstrap bundle from the pending bootstrap
  breadcrumb instead of minting a fresh encrypted response, and does not create
  another cert commit for the same logical create step.
  Evidence: `create_linked_device_bootstrap(...)` and
  `test_linked_device_bootstrap_create_replay_returns_stored_bundle_without_extra_commit`.
- Crash-mid-create is still a current limitation. If the authorizing device
  crashes after cert issuance but before the pending breadcrumb with stored
  bootstrap bundle is written, the team DB can contain the issued `device_link`
  cert while no replayable bootstrap bundle exists. In that state the joining
  device has nothing to finalize, retry cannot replay from stored state, and
  operator recovery requires manual cleanup or a new bootstrap attempt with
  fresh request material.
- Pending bootstrap breadcrumbs are currently retained after successful
  finalize so create-side store-and-replay continues to work. Cleanup of
  completed rows is deferred for a narrower follow-up rather than folded into
  this branch.

Storage boundary:

- Linked-team bootstrap session state is device-local NoteToSelf state, not
  shared NoteToSelf sync state. The `linked_team_bootstrap_session` table lives
  in `NoteToSelf/Local/device_local.db` and persists as normal local schema; it
  is not a shared `NoteToSelf/Sync/core.db` table.
  Evidence: `small-sea-note-to-self/small_sea_note_to_self/sql/device_local_schema.sql`
  and `test_linked_device_bootstrap_round_trip_same_teammate`.

#### Unify with existing identity — secondary (oops) flow

For the case where Small Sea was set up on a new device independently (creating a separate participant UUID) and the user wants to declare it the same person as an existing installation.

**Shallow unification (implemented):** Write a `participant_unification` row linking the two participant IDs. This tells the local Manager to treat them as the same person for display purposes. Team memberships on both sides remain separate.

**Deep unification (stub — not yet implemented):** Merging team memberships, reconciling teammate IDs across teams, and re-keying is deferred. The Manager should raise a clear `NotImplementedError` with an explanation if deep unification is attempted.

#### List devices

Returns all `user_device` rows for this participant.

#### Remove/revoke device

The target operation appends a signed device-revocation record and triggers key rotation so the removed device cannot decrypt future data.
The device and its historical standing remain inspectable.
The current implementation deletes the `user_device` projection row.
Teammates go on accepting the device: whoever has it can open the team's new work, and publish as its owner.
The signed revocation record is still to be designed (#329).
Once Core can record one, the Hub's rule for [choosing a key](../small-sea-hub/spec.md#choosing-the-key-for-an-upload) should cover it.

---

### Team Management

#### Create team

Creates `{TeamName}/Sync/` directory with a fresh team DB and git repo. Adds a
Team pointer to NoteToSelf DB.
The creator is added as the first teammate with `steward` role on all berths.
Peers who adopt that published view treat the creator as an integrator everywhere, including Core.

If a `cloud_storage` row exists for the participant, team creation auto-allocates
the Core berth against that account with a fresh Manager-generated location, so
the new team is syncable from first use.
If no `cloud_storage` row exists, no allocation is created.
The team remains locally valid but storage-missing until cloud is configured;
Hub storage operations against the Core berth surface `cloud_location_missing`
in that state.
`provisioning.create_team` never allocates app berths.
The web Manager then sets up storage for the apps that the team starts with; see [Setting up storage](#setting-up-storage).

#### List teams

Reads the `team` table from NoteToSelf DB. Does not query the Hub.

#### Get team details

Reads from the team's `core.db` directly: teammates, berths, pending invitations.

#### Reconcile Core storage route

`TeamManager.reconcile_team_route(team_name, cloud_storage_id=None, new_location=False)` is the established teammate's route operation.
It repairs a missing or unusable Core route, and carries out an intentional provider, account, or location change.
No acceptance artifact is involved: this is the counterpart to `prepare_team_route`, which belongs to a join in progress.

It shares one pipeline with `prepare_team_route` -- session, `/cloud/setup`, reread after any provider locator writeback, publish, read back, commit -- and differs in policy on both ends.
Selection is explicit: with more than one registered account and none chosen, it reports `storage_choice_required` rather than silently picking one, and no provider is contacted.
It reports only `route` and `route_reason`; the invitation report extends that with join, admission, and acceptance fields.

Reasons are the shared retryable set plus `storage_choice_required` and `current_device_untrusted`.
The shared set keeps the Hub's two storage preconditions apart, because their repairs differ.
`storage_not_configured` means no account is registered at all.
`location_missing` (Hub `cloud_location_missing`) means an account exists but the Core berth has no allocation, which reconciliation itself creates.
`credentials_missing` (Hub `cloud_credentials_missing`) means the selected account stores no usable credentials, which reconciliation cannot supply.
The repair is to connect that same account's credentials on this device and retry the original operation; the selected account, its allocation, and its announcements do not change.
The second is the trust precondition: peers skip announcements signed by keys they no longer trust, so if this device's own key is untrusted, a row it signs cannot repair peer selection.
That case reports without contacting the provider or publishing.

There is no caller-supplied location parameter on the Manager method or on either surface.
A malformed or unregistered `cloud_storage_id` is invalid input -- `ValueError`, raised before the current allocation is touched -- not a route outcome.

A change request is one-shot.
The replacement allocation becomes durable before provider materialization, so a later failure leaves the new generation in place and the previous announcement still selected by peers.
The retry is `reconcile_team_route(team_name)` with no change arguments; repeating `new_location` asks for another rotation.
Between the replacement and a successful publication, this device's own Hub cloud reads and writes for the team fail with `announcement_missing` -- materialization stays open, so the retry path itself is not blocked.

Ready ends at local publication and commit.
The operation does not copy existing Core history to a new location, deliver the announcement to peers, retire the old location, or claim external reachability.

#### Leave team

Removes the Team pointer from NoteToSelf DB. Deletes the `{TeamName}/Sync/` directory locally. Pushes the NoteToSelf change so other devices can pick it up and do the corresponding deletion. Other apps are responsible for cleaning up their own data in that team's berths.

> There is no "disband team" operation. Other teammates continue to exist. A teammate leaving is purely a local act.

---

### Membership

#### List teammates

Reads the current `teammate` + `berth_role` product projection.
Does not query the Hub.

#### Set teammate integration mode

`set_teammate_integration_mode` appends a signed `integration_mode_change` extension event and updates the local product projection.
The `berth_role` cache maps `automatic` to `read-write` and `proposal-only` to `read-only` in the current schema.
The current extension authorizes the operation through the Manager's existing teammate and berth-role projection.

The current record's anchor is a `constitution_digest` over a live teammate/device/berth-role query.
That is transitional implementation state.
The core event format will eventually replace this with parent event IDs, but the integration extension still owns its authorization semantics.

#### Remove teammate

The current implementation deletes mutable projection rows.
A future removal extension must define its own signed event, local containment, key rotation, concurrency, and repair policy.
The Constitution core will preserve the event and its ancestry but will not define when removal becomes effective.

#### Record teammate-clone staleness — candidate flow

Manager may eventually record or display that a teammate's berth clone has not advanced since a named state.
Checkpoint and pruning behavior belongs to the relevant storage policy.
It is not part of the Constitution core.

---

### Invitations

See §Invitation Protocol for the full step-by-step.

#### Create invitation

Initiates an invitation proposal: records the inviter's signed proposal in team DB, commits, and returns a token for out-of-band delivery to the invitee.
The proposal doesn't name the invitee's `teammate_id`, which comes from a key that they make when they accept.

The invitee has none of the team's keys yet, so provisioning also packs the committed Core into one bundle, the **snapshot**, and locks it with a new key that is used for nothing else.
The Manager asks the Hub to store it (`POST /manager/invitation_snapshot`) when the person creates the invitation.
If that fails, the locked copy waits in the team's `InvitationSnapshots` folder and goes with the next push, and the web page and command line say so.
Until then the invitation can't be accepted.
The current implementation uses a team-history commit hash plus a governance digest as a single-snapshot anchor.
The future core event envelope uses parent event IDs; the admission extension decides what those parents mean for proposal eligibility.

Current inputs: `team_name`, optional `invitee_label`, `role` (default: steward).

Token contents: proposal ID, nonce, team name, inviter teammate ID, inviter display
name, inviter cloud endpoint (protocol + URL only — no credentials), the
ID of the inviter's device key, the
invitee label, and the snapshot's key, head and SHA-256.
The inviter's device signs the IDs, the snapshot fields and the authority anchor.

The token holds none of the inviter's lasting keys.
Someone who sees it, and can download from the inviter's storage, can read the whole history of Core up to the invitation, and nothing the inviter uploads later.
Nothing deletes an uploaded snapshot yet, so that stays true after the invitation is accepted or revoked.
If the snapshot is still waiting to be uploaded when the invitation is revoked or expires, the Manager deletes it instead of uploading it.

The proposal shell can become visible to other participants as soon as it is pushed — before the invitee is contacted.

#### List invitations

Reads the invitation projection from team DB.
Does not query the Hub.

#### Revoke invitation

The current implementation mutates the proposal's state projection.
A future admission-extension event may represent withdrawal without making withdrawal a core event type.

#### Accept invitation (invitee side)

Joining is a two-phase local ceremony. The provisioning step is entirely local
and one-shot; route preparation is a separate, retryable Manager step.

Phase 1, `provisioning.accept_invitation(...)`. All cloud I/O goes through the
Hub:

1. Opens a NoteToSelf Hub session and calls `GET /cloud_proxy` to download the
   snapshot that the token names. The Hub proxies the bytes — the Manager never
   contacts cloud storage directly. The Manager unlocks it with the token's key
   and refuses it if its SHA-256 differs. It reads nothing else of the inviter's.
2. Clones the team repo from the snapshot, installs the splice-sqlite merge driver, and
   adds a Team pointer to NoteToSelf DB. (All local DB/git ops; no network.)
3. Generates a fresh team device keypair (bootstrap-encryption key + signing
   key).
4. Signs an acceptance blob binding to the inviter-allocated `teammate_id` and
   the proposal ID/nonce. Cloud endpoints are **not** included in the signed
   fields of the acceptance blob. A signed storage route may be carried
   *beside* it in the courier token; see "First-contact route delivery" below.
5. Persists the signed acceptance to the device-local
   `admission_acceptance_artifact` table.

The invitee does **not** write any rows to the shared team DB at this stage,
and publishes no storage announcement. The invitee never publishes their own
admission.

If the invitee has a `cloud_storage` row configured, acceptance also allocates
the invitee's own Core berth against the invitee's own cloud account, with a
fresh Manager-generated location.
The invitee does not inherit the inviter's naming or location — that would
collide on globally-namespaced providers and would re-introduce identity-
formula coupling.
If the invitee has no `cloud_storage` row, acceptance proceeds without an
allocation, leaving the team in the same repairable storage-missing state as
no-cloud team creation. Adding cloud storage afterwards and retrying route
preparation reaches a route without a second local join.

`provisioning.accept_invitation(...)` also returns the signed acceptance token.
That return is a **test-only escape hatch**: it bypasses the export gate, so a
direct caller can obtain a route-less acceptance without marking it exported,
leaving the stored artifact replaceable by a differently signed acceptance for
a proposal whose bytes may already be circulating. `TeamManager` is the only
production producer of a courier token.

Phase 2, `TeamManager.prepare_team_route(team_name)`. Over the completed local
join, Manager ensures a Core allocation exists, opens an encrypted team Hub
session, calls `/cloud/setup`, rereads the allocation after any provider
locator writeback, publishes a signed announcement over the final locator,
commits that row, and reads the full stored row back. Retryable: every expected
failure names its own reason and leaves the local join intact.

Manager performs no provider I/O unless the exact current join has an eligible
acceptance artifact to export after success.

`TeamManager.accept_invitation(...)` runs both phases and returns a join-state
report rather than a token:

| Field | Values |
|-------|--------|
| `join` | `complete` once the local work has landed, else `absent` |
| `admission` | `finalized` or `pending` |
| `route` | `ready` or `pending` |
| `route_reason` | when preparation was attempted but the route is not ready: `hub_session_unavailable`, `storage_not_configured`, `location_missing`, `credentials_missing`, `sign_in_required`, `sign_in_unavailable`, `user_action_required`, `materialization_failed`, `allocation_conflict`, or `route_preparation_error` — all retryable; `null` when preparation was skipped because the acceptance artifact is missing or stale |
| `acceptance` | `exportable` or `withheld` |
| `acceptance_reason` | when withheld: `route_pending`, `artifact_missing`, or `artifact_stale` |

Route and acceptance reasons are independent: a route may be ready while the
local acceptance artifact is absent or stale, and an artifact may be valid
while provider setup is pending. An artifact persistence failure or a forbidden
post-export replacement is a local workflow error, never
`route_preparation_error`.

None of these values describes external reachability.

##### Derived join state

Join, admission, and route state are derived, not stored. No status column is
added.

- clone, NoteToSelf `team` row, and team device key exist: local join complete
- no membership cert for this participant's `self_in_team` and current team
  device key: admission pending
- a Core allocation with no `teammate_berth_storage_announcement` signed by this
  device for the Core berth: route pending — the same query the Hub's
  `_require_own_storage_announcement` runs, so route readiness and the Hub's
  own-storage gate cannot disagree

The derivation doesn't read `admission_proposal`. Acceptance does: the snapshot is
made after the proposal is committed, so a copy of the team without the proposal
is not the one the invitation names, and acceptance refuses it.

##### The device-local acceptance artifact

`created_at` is covered by the acceptance signature, so re-signing would mint a
different `record_id` on every export and could put two valid acceptances for
one proposal into circulation. The signed bytes are therefore persisted once,
in the device-local DB, keyed by `(team_id, proposal_id)`: local-only,
non-syncing, the right scope for an installation-bound ceremony artifact. The
row stores `nonce`, `author_teammate_id`, `author_device_key_id`,
`acceptance_record_id`, the exact base acceptance token, and nullable
`first_exported_at`.

The row is not evidence that the join still exists. Eligibility requires the
artifact's team, author teammate, and author device key to match the derived
join exactly; `proposal_id` and `nonce` are the artifact's own stored copies,
which is what binds the exported bytes to the record they were signed over.
Lookup never falls back to another row by team name or insertion order, and
more than one match makes both ineligible.

Persisting the same artifact again is a no-op. A differently signed artifact may
replace a never-exported row — deliberate local cleanup makes a join retryable —
but never one that has been exported. Once exported it may be re-exported
indefinitely.

Physical deletion is not required for correctness: once the local state no
longer describes that pending join, the row is inert under the eligibility
checks. Retirement after finalization, expiry, or explicit abandonment is
follow-up work.

The clone, Git, NoteToSelf, key-file, and device-local writes are not one
transaction. An artifact persistence failure is a surfaced local
acceptance-preparation failure and is never reported as route-pending or
exportable.

##### The export gate

Until this device is admitted, the team page shows the unfinished invitation: the acceptance token or what it is waiting for, and the box for the inviter's admission package.
`TeamManager.unfinished_acceptance(team_name)` reads all of that from disk, so reloading the page or restarting the Manager loses nothing.
Pasting the same invitation again leads to the same place.

`TeamManager.export_admission_acceptance(team_name)` returns the courier token,
and withholds it whenever the route is not ready — no exception. Every pending
reason, including no Hub session, no cloud storage configured, provider down,
and user action required, withholds the token and is retried.

The invitee therefore never spends the proposal on a route-less token. What
remains unrepairable is only a sidecar stripped or corrupted in transit.

Export sets `first_exported_at` before returning the first token. The marker
prevents replacement, not recovery of the same bytes after an output failure.

Membership with no storage of one's own is a separate design question, not a
degraded case of this one: such a member could not push at all, because
`upload_to_cloud` gates on the own-storage announcement. The gate defers to that
question rather than inventing a warning-gated half-answer.

#### First-contact route delivery

A valid teammate-berth storage announcement is the sole source of peer storage
routing, which makes first contact circular: fetching the invitee's Core chain
to obtain their announcement requires already knowing the invitee's storage.
The acceptance courier breaks that cycle.

The courier token wraps the stored acceptance verbatim and attaches the
invitee's currently selected signed Core route beside it:

```
{ "envelope": "invitation_acceptance_courier",
  "admission_acceptance": "<the stored base acceptance token>",
  "route": { announcement_id, teammate_id, berth_id, protocol, url,
             location, announced_at, signer_key_id, signature, read_url } | null,
  "prekey_bundle": { payload, signature } | null }
```

The route is never part of the acceptance's signed fields. Admission is an
immutable membership fact; storage announcements are replaceable routing
claims. Keeping them separate leaves the acceptance's canonical bytes and
`record_id` untouched, so a later route change changes the sidecar only, and
repeated exports with no intervening route change are byte-identical.

The sidecar is read back from the invitee's own DB by the publish result's
`announcement_id` and never reconstructed or re-signed: the publish result is
not a full row (its no-op branch omits `announced_at`, and neither branch
returns `signature`), and its no-op branch can name another device's
`signer_key_id`. Manager asserts on read-back that the signer is the current
team device key, and refuses to export rather than attach a row the inviter
would reject.

A `teammate_berth_storage_announcement` is a signed **route selection**: it says
the teammate selected one locator for one berth. It does not promise the
provider object stays reachable or peer-readable, and `status == "announced"`
reports that the reader holds a selected valid announcement, not that the route
is available now. Every reader must handle every provider error when it
attempts I/O.

An announcement may carry a `read_url`: an HTTPS base URL under which teammates fetch an object by its key.
It is set when storage setup turned on public reads somewhere other than the protocol's own reader, such as Cloudflare R2's `r2.dev` domain, and is the empty string otherwise.
The signature covers it, and the route is ready only when this device's announcement carries the allocation's current `read_url`.
The invitation token carries the inviter's Core `read_url` in `inviter_cloud`, so the invitee's first read follows the same rule.
The Manager creates an invitation only when the inviter's Core route is ready.
Otherwise a failed setup would leave an empty `read_url` in a token that no later setup can change.

Because the sidecar is not bound to the acceptance, a courier can strip it, and
a courier holding several valid announcements from that key could replay an
older invitee-authored route. An optional signed manifest would add nothing: a
courier can strip the manifest and the sidecar together. Only a mandatory
association would prove whether the invitee sent a route, and that would make
route presence part of the acceptance protocol. For now, stripping and stale
valid replay are surfaced denial-of-service risks; the stronger association and
a repair path are follow-up work.

The courier also carries the invitee device's signed prekey bundle, as optional and as separate from the acceptance as the route is.
Teammates who take the inviter's Core get the bundle from it, so their devices can send the invitee their keys before they have read the invitee's own Core.
The inviter stores it only if the admitted device signed it for this team, and only if completing the acceptance also finalizes the admission.
If the admission still needs endorsements, `prekey_delivery` is `not_stored`, and teammates wait for the bundle in the invitee's own Core.
A courier that strips the bundle causes the same wait.

#### Complete invitation transcript (inviter side)

Takes the invitee's out-of-band acceptance blob. The inviter:

1. Verifies the acceptance blob (signature valid, binds to the correct
   `teammate_id` and proposal nonce).
2. Assembles the full admission transcript: exact team, proposal ID and nonce,
   signed proposal anchor, inviter `teammate_id`, pre-allocated invitee
   `teammate_id`, proposed initial effects, and the invitee's signed acceptance
   carrying the concrete device keys.
   The current implementation represents the anchor with a team-history commit
   and frozen-governance-state digest.
   Transport metadata is explicitly excluded from the transcript.
3. Signs and publishes the completed transcript and inviter endorsement.
4. Commits and pushes that evidence.
5. Allows other current Core integrators to endorse it under the configured admission policy.

The Manager records the required endorsement count in the snapshot whose digest the inviter signs when opening the proposal.
Changing the team quorum affects invitations opened afterward.
A steward can withdraw an outstanding invitation.
The Manager counts endorsements against the original threshold before publishing a `finalization` record.
That is Manager policy, not a Constitution-core membership decision.

For the spine cutover, the initial Manager policy requires the existing admission quorum of distinct eligible endorsers to change the quorum for future invitations.
The current settings setter does not collect those endorsements.
A device evaluating the change will need the old rule, the endorsers' standing at its parent, and their signatures over the proposed change.
Other policies may interpret the same evidence differently.

Correction can also change the effective quorum.
For example, if Alice and Carol raise it from one to two, a later reconciliation could reject that change and restore one.
The spine demo lets a single member sign such a reconciliation.
A device that followed the rejected event asks its owner to choose, while a device that never followed it can adopt the reconciliation automatically.
Which corrections the admission policy lets a Manager adopt automatically remains open.

When explaining a correction, the Manager should distinguish the proposed membership changes from actions a device already took.
An invitation carries a locked copy of Core and the key to that copy, but none of the inviter's upload keys.
Withdrawing the invitation cannot recall that copy.
A device can report its own recorded actions and any signed evidence it received from others.

The invitee's Core storage route is not set up by admission itself.
During the normal first-contact ceremony, Manager attempts to prepare the route and courier a signed `teammate_berth_storage_announcement` beside the acceptance (issue #183).
Route delivery is optional and never blocks admission: when preparation and import succeed, the inviter holds the announcement when admission finalizes; otherwise finalization may leave the teammate's Core route `missing`.
After the inviter publishes the completed transcript, the new teammate's Hub delivers their upload key to the team's other devices.
When the new teammate imports the admission package, their device also publishes its signed prekey bundle in their Core.
It does so even if Core integration delivered the admission events first; importing the package again changes nothing once both the events and the bundle are present.
It is the same prekey that the acceptance courier carried.
Without either, no teammate's device can send them its keys, and they could read nothing published after their invitation.
The general post-admission storage-configuration flow (B7) — a teammate adding storage later, or changing providers — is not implemented.
Whether a peer accepts those publications or distributes future key material depends on that peer's admission and encryption policy.

The current schema stores a mutable `admission_proposal` row plus append-only `steward_approval` rows.

##### Importing the couriered route

Completion returns `{"route_delivery", "route_reason", "admission"}`, where
`route_delivery` is `imported`, `missing`, or `invalid`, and
`admission` is `finalized` or `pending`.

Verification is acceptance-scoped, not a general importer. The acceptable
signer is the key the self-certifying acceptance has just proved the invitee
holds, bound to the inviter's proposal — not a caller-supplied key and not the
local trust view. The helper requires
`signer_key_id == key_id_from_public(invitee_device_public_key)`, binds
`teammate_id` to the acceptance's author, binds `berth_id` to the unique Core
berth, and verifies the signature. A future general route importer must instead
derive acceptable keys from the current local trust view; keeping the two apart
avoids creating an accidental routing trust path.

Only Core counts as first-contact evidence. Invitation acceptance allocates only
`SmallSeaCollectiveCore`, and Core routing is what unblocks later sync of
announcements for other berths, so merely requiring the berth to exist could
accept a correctly signed non-Core route while leaving the cycle unresolved.

**No route-sidecar failure aborts admission.** The admission record is
independently self-certifying, so a malformed, wrongly signed, wrong-teammate,
wrong-berth, or ambiguously resolved sidecar completes the otherwise
valid admission and inserts no row. That includes an ambiguous or absent
inviter-side Core berth, whose resolution raises. A malformed outer token or an
invalid base acceptance stays fatal, because there is no independently usable
admission record in that case.

The verified row is inserted in the same transaction that records the
acceptance, in the branch that records it — not merely inside the transaction:
the `block_reason` path writes nothing and raises afterwards, so a row inserted
there would persist against a refused admission.

Insertion happens even when quorum has not finalized admission. Selection
treats a row whose signer is not yet trusted as inert, so a pending row routes
nothing; finalization issues the membership cert that activates it, without
rewriting the row. The tradeoff is explicit: the pending invitee's locator
becomes visible to the existing team, and an abandoned proposal leaves one inert
row that may sync forever.

Idempotency spans the local insert and later Git merge. An existing
byte-identical row is a no-op. A different row under the same
`announcement_id` is stored beside it, because the primary key covers the
whole row; selection skips whichever one does not verify. The merge driver
likewise treats byte-identical inserts as redundant — after this flow every
routed invitation produces exactly that case — and keeps both of two rows
that differ.

If admission completes with no sidecar, the inviter cannot learn the route
through sync, because that is the first-contact cycle this mechanism exists to
break. The export gate removes every cause the invitee controls; a later
delivery artifact and a receiving path based on the current trusted-key view
remain follow-up work.

#### Teammate berth storage announcements

Mutable storage routing is published after admission.
It is not part of the immutable admission transcript.

Storage routing is scoped to `(teammate_id, berth_id)`.
Different teammates may store their clones of the same berth in different
providers or accounts, so teammate-only transport is not precise enough for berth
storage.

The team DB therefore carries a separate append-only signed table:

| Column | Meaning |
|-------|---------|
| `announcement_id` | UUIDv7; the ordering key for "newest wins" |
| `teammate_id` | Team-local identity whose storage location is being published |
| `berth_id` | Berth whose readable storage location is being published |
| `protocol` | Storage protocol (`s3`, `dropbox`, `gdrive`, etc.) |
| `url` | Provider endpoint or account locator URL |
| `location` | Provider-facing bucket, folder prefix, folder ID, or equivalent locator |
| `announced_at` | Display/audit timestamp only; not the ordering authority |
| `signer_key_id` | Device key that signed the announcement |
| `signature` | Signature over the canonical payload |

Canonical signed payload fields are:

- `announcement_id`
- `teammate_id`
- `berth_id`
- `protocol`
- `url`
- `location`
- `announced_at`
- `signer_key_id`

Canonical bytes follow the existing convention:
JSON object encoding with `sort_keys=True` and `separators=(",", ":")`.

Verification and selection rules:

1. Team DB sync may bring in any syntactically valid row.
   Core integration copies each such row from a fetched teammate's Core exactly as signed, without checking its signature.
   The primary key is the whole row, so a forged copy under someone else's `announcement_id` is stored beside the real row instead of displacing it.
2. Effective storage for `(teammate_id, berth_id)` is selected by descending
   UUIDv7 `announcement_id`, not by `announced_at`.
   Rows whose ID is not a UUIDv7 are skipped, because the publisher could never mint an ID that supersedes them.
   Two usable rows share an ID only if one trusted device signed both; descending `signature` breaks that tie, so every teammate selects the same row.
   Showing such a tie to a person is deferred.
3. This dependence on UUIDv7 ordering is intentional.
   If announcement IDs ever stop being time-ordered, the selection rule must
   change in the same branch.
4. A row is usable iff its signature verifies under `signer_key_id` and that
   signer resolves, at derivation time, to one of the teammate's currently
   trusted device keys via the team DB's `key_certificate` history.
5. Validity is structural.
   There is no max-age policy in v1.
6. Invalid or no-longer-trusted rows remain inert data; they do not become
   effective routing state.

Important implementation bridge:

- team DB `key_certificate` rows omit `team_id` because the team is implicit in
  the DB file
- when reconstructing `wrasse_trust.identity.KeyCertificate` objects from DB
  rows, callers must inject the enclosing team's `team_id`
- callers must also bridge DB field names to dataclass fields:
  `issuer_teammate_id -> issuer_participant_id`,
  `issued_at -> issued_at_iso`,
  and JSON-decode `claims TEXT -> claims dict`

Current trust-removal semantics are intentionally modest: in today's codebase,
"signer no longer trusted" means the relevant trust path is no longer present
in the adopted `key_certificate` view. B7 does not depend on a revocation-cert
issuance path.

Current runtime status exposed by Manager reads is:

- `announced` — a valid teammate-berth storage announcement is selected
- `missing` — no usable current announcement exists

A signed `teammate_berth_storage_announcement` is the only source of peer storage
routing. `team_device` carries device identity only and has no transport
columns; there is no legacy fallback. Admission, bootstrap, and route preparation
after team creation publish a teammate-berth storage announcement for the berth they allocate, so a
teammate with no valid signed announcement simply reports `missing`.

Storage setup always comes before a berth's first announcement, because setup may record a `read_url` the announcement must carry.
So `create_team` is local: it allocates the creator's Core storage and leaves the route pending.
The CLI and the web UI then run `reconcile_team_route`, which sets up storage through the Hub and then signs the announcement.
If the Hub is unavailable, the team exists with a pending route, and reconciling later finishes it.

---

### App Management

App management has two explicit levels:

- **Participant-level registration** records that an app exists for this
  participant's identity. Manager writes an `app` row and NoteToSelf
  `team_app_berth`, and commits NoteToSelf so the registration can sync across
  the participant's devices. It does not create an app data directory.
- **Team-level activation** records that an app may use a team's berth.
  Manager writes the team DB `app` row, `team_app_berth`, and `berth_role` rows
  for current teammates.

These are separate operations because "I use this app" and "this app may access
this team" are separate human decisions. Apps never write either table
themselves; they request Hub sessions and let the Hub surface structured
bootstrap failures for Manager to repair.

#### List apps for a team

Reads the `app` + `team_app_berth` tables from the team DB.

#### Register app for participant

`register_app_for_participant(root_dir, participant_hex, app_name)` writes the
participant's NoteToSelf registration state using a random local app ID. It does
not activate the app for any non-NoteToSelf team.

Participant-level registration is authorization and identity state, not app data
materialization. Manager does not create `NoteToSelf/{AppName}/` or any other
app-owned working tree. Apps own their local materialization under their own app
homes, using stable opaque Small Sea IDs from Hub session metadata for any
Small Sea-derived path components. Exact directory names are app-owned unless a
future helper deliberately standardizes them.

If multiple rows already claim the same friendly name, Manager must preserve the
ambiguity and require human repair rather than choosing one row implicitly.

Future repair is expected to use explicit unification records rather than
name-derived identity. Sketch only; this branch does not ship the live tables:

```sql
-- NoteToSelf and team DB variants follow the same idea.
CREATE TABLE app_unification (
    winner_app_id BLOB NOT NULL,
    loser_app_id BLOB NOT NULL,
    decided_at TEXT NOT NULL,
    reason TEXT,
    PRIMARY KEY (winner_app_id, loser_app_id)
);
```

#### Activate app for team

`activate_app_for_team(root_dir, participant_hex, team_name, app_name)` inserts
an `app` row and a `team_app_berth` row in the team DB using a random local app
ID. It grants `berth_role` rows for all current teammates using their existing Core
role where possible, then commits the team DB.

The Manager does not know about "blessed" bundled app names. Small Sea Collective Files
uses `SmallSeaCollectiveFiles` through the same generic operations as any other app.
Whoever starts the Manager can name apps to turn on in every team made there (`serve --new-team-app NAME`).
The same option registers those apps for the person when they accept an invitation, so they can open the apps at once.
The `small-sea` command names Files.

Turning an app on before inviting anyone matters.
A teammate gets signed permission for each app only when they join, and nothing yet gives it to them for an app turned on later.
Their Core doesn't learn of the app either, so their changes to it are refused.

#### Hub sightings

The Hub records local unknown-app sightings in its own database and exposes them
through `GET /sightings`. Manager treats that endpoint as an observation feed:
it may show the user a prompt, sync and re-evaluate local state, register the app
for the participant, activate it for a team, or suppress repeated prompts using
Manager-owned local disposition state.

`TeamManager.refresh_app_sightings()` reads the endpoint through a confirmed
Core NoteToSelf session and returns current prompts, not raw Hub rows. Hub
rows are active local observations rather than durable audit history; Manager
re-evaluates each sighting against local NoteToSelf/team DB state so an old
`app_unknown` row can become `team_berth_missing`, or be cleared once
participant registration and team activation both exist. If a sighting
references a team this device does not know yet, Manager keeps the row visible
with conservative actions rather than silently dropping it.

During refresh Manager evaluates each row from the listed snapshot before
applying local disposition. When `current_app_sighting_prompt(...)` returns
`None`, Manager calls `POST /sightings/clear` to delete the resolved row, even
if local disposition would have suppressed it from the UI. After all per-row
evaluation is finished, Manager calls `POST /sightings/prune-stale` exactly
once so rows whose apps have stopped retrying age out from the Hub. Prompts
returned by `refresh_app_sightings()` are computed from the pre-prune
snapshot, so a long-absent Manager sees stale observations once before they
disappear from the next refresh.

Cleanup failures (per-row clear or prune) are non-fatal: refresh still returns
the prompts it computed and surfaces a single summarized warning to the web
layer. Resolved rows whose clear call failed remain omitted from prompts
because their current prompt is `None`; the warning tells the user cleanup
did not complete.

Dismissals are local Manager state only:

- participant-app dismissals live in `NoteToSelf/Local/device_local.db`
- team-app dismissals live in the same per-team sidecar DB family used for
  admission prompt dismissals

The Hub does not consult these disposition tables; repeated app requests still
receive the same structured rejection and continue bumping the Hub sighting.

#### Web review flow

The Manager web UI exposes app-bootstrap sightings as a thin htmx surface on
top of `TeamManager`:

- `POST /app-sightings/refresh` renders the current prompt list.
- `POST /app-sightings/register` calls
  `TeamManager.register_app_for_participant(app_name)` and refreshes the list.
- `POST /app-sightings/activate` calls
  `TeamManager.activate_app_for_team(team_name, app_name)` and refreshes the
  list.
- `POST /app-sightings/dismiss-participant` records a participant-level local
  dismissal and refreshes the list.
- `POST /app-sightings/dismiss-team` records a team-scoped local dismissal and
  refreshes the list.

Reason-specific buttons are presentation only. The web layer does not import
`provisioning`, does not write registration/disposition state directly, and does
not call the Hub except through `TeamManager.refresh_app_sightings()`.

| Current reason | Web actions |
|---|---|
| `app_unknown` | Register participant app, Activate for team, Dismiss participant prompt, Dismiss team prompt |
| `participant_berth_missing` | Register participant app, Dismiss participant prompt, Dismiss team prompt |
| `team_berth_missing` | Activate for team, Dismiss participant prompt, Dismiss team prompt |
| `app_friendly_name_ambiguous` | Dismiss participant prompt, Dismiss team prompt |

If the sighting has no team or references a team not available on this device,
team-scoped actions are hidden and the row remains visible.

#### Remove app from team

Deletes the `team_app_berth` row (and cascades to `berth_role`). Commits. The app's data directory is not automatically deleted — that is the app's responsibility.

> *Service subscriptions:* In a future where apps have licensing or per-team billing arrangements, the Manager would also track app subscriptions here. Stubbed for now.

---

### Service Subscriptions

The Manager provides the UI for configuring the general-purpose services that
the Hub uses. The Hub reads shared locator metadata from
`NoteToSelf/Sync/core.db` and matching device-local credentials from
`NoteToSelf/Local/device_local.db`. The Hub never configures services itself.
The Manager owns the user's provisioning decisions; the Hub performs provider
I/O and reports provider reconciliation results back to Manager.

Small Sea can operate without cloud storage (sync simply won't work), but this is an unusual configuration.

#### Cloud storage accounts

Add, update, or remove entries in the shared `cloud_storage` table plus the
matching local `cloud_storage_credential` row. Shared fields are `protocol`,
`url`, `client_id`, and `path_metadata`; device-local fields include S3
credentials and OAuth refresh/access material.

These rows describe cloud accounts or endpoints, not where a particular berth
stores data. One participant may have multiple cloud accounts.

Registering and removing an account is participant-wide configuration: the
shared row reaches every device through NoteToSelf. Connecting credentials is
device-local. A device that inherits an account through NoteToSelf has no
credentials for it until someone supplies them there, so
`connect_cloud_storage_credentials(storage_id_hex, ...)` and
`disconnect_cloud_storage_credentials(storage_id_hex)` write and delete only
that device's `cloud_storage_credential` row. They resolve an existing account
by ID -- a malformed or unregistered ID is a `ValueError` raised before any
write -- and never touch shared account metadata, berth allocations,
announcements, or the NoteToSelf commit. Supplied credentials replace the row
completely rather than merging into it. Manager exposes S3 credential entry
and sign-in to Dropbox and Google Drive; other providers report that Manager cannot set them up yet.

Saving credentials contacts no provider, so it is not evidence that the
account is reachable. The Manager surface reports only whether credential
material is stored on this device; the Hub remains the authority on whether
the provider accepts it.

**Signing in to Dropbox or Google Drive** (`storage_sign_in.py`) uses OAuth 2 with PKCE, which is made for programs that can't keep a secret.
Our Dropbox app's ID ships with the code; `SMALL_SEA_DROPBOX_APP_KEY` overrides it.
Google also wants a client secret, though it says that a desktop program can't keep one.
Its [rules](https://developers.google.com/identity/protocols/oauth2/policies) forbid putting one in a public repository, so the Manager reads `client_id` and `client_secret` from the `[gdrive]` section of `~/.config/small-sea/providers.toml`, and offers Google Drive only if both are there.
On Google Drive it asks only for the files that Small Sea makes (`drive.file`).

1. The person clicks Connect Dropbox or Connect Google Drive. The Manager needs its NoteToSelf session with the Hub first, and says so before the person leaves the page.
2. The Manager remembers a random state and verifier, in memory, and sends the browser to the provider.
3. The provider sends the browser back to `http://localhost:{port}/cloud-storage/{protocol}/done` with a one-time code.
   Dropbox accepts only addresses registered for the app, and the port counts. Google accepts any on this computer.
   The Manager accepts each state once, within 15 minutes.
4. The Hub swaps the code and verifier for credentials, and the Manager stores them on this device.
5. The page asks the Hub to check the account, and says "Connected" only if writing, reading and a teammate's reading all worked.
   The result is kept until the Manager stops.

The provider's ID for the account goes in the shared `path_metadata`, which no teammate sees.
Signing in to an account that is already registered reconnects it, and doesn't add a second account.
On a device that inherited the account, signing in to a different account is refused, because that device would keep the person's data somewhere else.
For an account registered without the provider's ID, as early experiments did, the Manager can't tell which one is right.
So it offers no sign-in for that account, and says to connect it as a new one.
It also refuses to sign in to a Google account that was registered through a different app, because it lacks that app's secret.

"Disconnect" forgets the credentials on this device, but doesn't tell the provider to cancel them.

#### Berth cloud allocations

A berth cloud allocation is the Manager's local decision that this participant
stores one berth at one provider-facing location. It links a `berth_id` to a
`cloud_storage_id` and a `location`.

The allocation is for the local participant's own writes. It may live in shared
NoteToSelf because it references NoteToSelf cloud account rows. For team berths,
the `berth_id` is the team DB berth ID resolved by the same logic the Hub uses
for sessions. NoteToSelf cannot enforce a foreign key to that team DB row, so
the allocation treats `berth_id` as an opaque stable ID.

Provisioning is lazy for app berths and eager for Core.
`activate_app_for_team` does not allocate cloud locations, so an app berth can be
locally valid but not yet syncable.
The Core berth is auto-allocated at team creation and at invitation acceptance
when a `cloud_storage` row exists, so a freshly-created or freshly-joined team
is syncable from first use.
If no `cloud_storage` row exists at those points, no allocation is created and
the team is locally valid but storage-missing.
Missing storage is a repairable provisioning state.

For providers that accept caller-chosen names, Manager records the requested
location. For S3, Manager should generate a bucket-safe value such as
`ss-{uuid7_hex}`. For providers that return final locators during setup, the
Hub may write the provider-issued locator back into the allocation row as a
narrow "record provider reality" exception. The writeback must be conditional
on the allocation still matching the materialization request.

<a id="drive-allocation"></a>
**Google Drive allocations** carry two IDs that Drive generated before the Manager wrote the row: the berth folder's ID as `location`, and the berth index's ID as `index_file_id`.
Drive names aren't unique, so these IDs are what let every one of the participant's devices create the same folder and index at setup.
Only the Hub can ask Drive for them (`SmallSeaSession.drive_ids`), so a Drive allocation needs the Hub and a connection:
team creation and invitation acceptance, which must work offline, leave a Drive berth unallocated, and the next NoteToSelf push, route preparation or route reconciliation fetches the IDs and allocates it.
If the Hub or Drive can't provide them, route preparation and reconciliation report the Hub's reason (such as `materialization_failed` or `hub_session_unavailable`) and change nothing.
The Manager never regenerates the IDs of an existing allocation; a new pair comes only with a new allocation.
Two devices that each allocate the same berth before synchronizing still make two allocations, which the placement rule below catches.

V1 allows at most one *live* allocation per berth once its placement is settled.
The rule is no longer a unique index: two of a participant's devices can each rotate one berth while disconnected, and refusing the merged rows named a commit rather than a disagreement and rejected every unrelated row travelling with it.
More than one live allocation is instead an unresolved question, which the Manager projects as a device-local pause and the Hub enforces at its one allocation lookup.
Only an explicit human resolution deletes a competing row; ordinary rotation reports `berth_source_paused` rather than rotating through the question.
See [Berth placement disagreement](#berth-placement-disagreement).
It does not add provider-migration history columns; those can be added with migration tooling later.

Changing the selected account or asking for a new location replaces that single row atomically with a fresh allocation ID.
The ID is a generation token: the Hub must prove that any materialization it reports as success belongs to the same allocation ID and `cloud_storage_id` it started against, and Manager may sign only a reread of that same generation.
Reconciling without a requested change preserves the current row and ID.
Announcement history is unaffected by either: the allocation is replaced before anything is announced, so a failure in between leaves the previous route announcement standing.

#### Berth placement disagreement

Detection is a domain projection, not a classified error: **more than one live `berth_cloud_allocation` row for one berth**.
The Manager projects it inside the same SQLite transaction as the shared rows that produced it -- adoption, refresh, and its own allocation changes -- so no reader can see the merged rows without the pause they imply.
A held pause is durable device-local state in `berth_source_pause`.
It cannot be a predicate over current state: evidence that removes the apparent disagreement, such as a sibling adopting this device's row or deleting its own, must not release it, because none of that is a decision.

Restart durability assumes the device-local records are retained.
Restoring an older device-local database can lose the only record of a pause or decision, while restoring a snapshot containing a pause can reinstate it after a later resolution.
If competing live allocations remain, the Hub still refuses ambiguity and Manager status projects a pause again.
A sole live allocation and retained Git history alone do not reconstruct a lost human decision.

The Hub refuses every ordinary provider operation for a paused berth, and refuses an ambiguous berth even when a choice was recorded earlier.
NoteToSelf publication and integration are deliberately not paused; they are the channel the resolution travels over.

Retained evidence outlives the rows it describes.
Every candidate ever projected stays in the report, marked live or withdrawn, with complete route content, provenance and investigation outcomes.
A candidate is identified by a key over its whole route snapshot rather than its allocation id, because ids are reused across a delete-and-reinsert and can name different content on two devices.

Investigation reads one named candidate through a Manager-only Hub path.
It bypasses the pause and the live-row lookup, binds the whole chain walk to the candidate so a newer announcement cannot switch sources mid-walk, and never materializes, writes back a locator or integrates.
It is not gated on a storage announcement: that gate keeps a device from writing where teammates will not look, and the candidate most worth inspecting is the sibling's, whose announcement travels in a team chain published to the very location this device cannot reach.
Whether a trusted device of this participant announced a candidate is recorded as evidence instead.
Current credentials may be refreshed, but a change to the candidate account's protocol, URL, client ID or path metadata refuses inspection with `cloud_allocation_conflict` before provider I/O.
Each verified head is preserved under an immutable candidate observation ref, and ref publication shares the NoteToSelf writer reservation with resolution.
Fetching and verification run outside that reservation.
Status and resolution reconstruct observed heads from these refs if an interruption prevented the report update.
An inspection finishing after resolution retains its evidence without rewriting the earlier decision or reopening its pause.

Resolution compares the reviewed evidence digest and applies the choice under one writer reservation, so a change either invalidates the digest or lands after the decision commits.
It deletes the losing live rows, restores a withdrawn candidate only when its account still exists with matching route fields, and keeps the resolved report so the decision retains its own explanation.
Resolving where to publish does not decide what to publish: choosing a sibling's location leaves that location's Core chain divergent from local `main`, which is the ordinary integration path.

#### Teammate berth storage announcements

A teammate berth storage announcement is the team-visible signed statement that
tells peers where one teammate stores readable data for one berth. It is scoped
to `(teammate_id, berth_id)`.

It is the only storage-routing authority: Hub peer routing and Manager's team view both read it, and no teammate-scoped announcement table exists.
Different teammates may store their clones of the same berth in different
providers or accounts, so neither `teammate_id` alone nor `berth_id` alone is
sufficient.

The announcement belongs in the relevant team Core DB for team berths. For
NoteToSelf berths, the same concept may live in `NoteToSelf/Sync/core.db`.
A teammate berth storage announcement is a signed selection of a route for one
teammate and berth.
Manager signs only a final locator: one the provider will not rewrite.
As an issuer-side publication discipline, that means publishing only after Hub
has successfully materialized the selected location once and any
provider-issued final locator has been durably recorded.
That readiness check prevents publication of an unresolved route; it is not a
certificate of current or future reachability.
Readers must handle all provider failures when they attempt I/O.

Materialization is how a publisher learns the final locator today, not an
independent requirement. A signature over a provisional locator would hand peers
a stale route and stop matching the owner's own allocation, failing the Hub's
next own-storage check.

Publication is Manager's, after Hub materialization. Provisioning's acceptance
step performs no invitee-storage materialization and no pre-materialization
route publication.

Selection sorts `announcement_id` descending and chooses the first valid row for `(teammate_id, berth_id)`.
An invalid newer row does not hide an older valid one.
The ID is UUIDv7, so this is the time-ordering rule;
`announced_at` is display/audit data.
UUIDv7 is random within a millisecond, so insertion order does not imply sort order.
A publisher replacing its own route mints an ID strictly greater than the currently effective row for that teammate and berth.
Rows the selector rejects cannot bound publication because they cannot win selection.
This applies only where the ID is minted immediately before signing: `announcement_id` is inside the canonical signed bytes, so a row that arrives already signed -- an imported peer row or an acceptance sidecar -- is never renumbered.
Ordering across devices publishing concurrently is not settled by this rule.
Validity is structural: the signature
verifies and the signer key is currently trusted for `teammate_id`. There is no
max-age policy in v1.

The table intentionally does not enforce SQLite foreign keys on `teammate_id` or
`berth_id`. Invitation and linked-device bootstrap flows can temporarily know
the signed statement before every clone has adopted the corresponding teammate,
berth, or trust rows. Selection treats structurally invalid or untrusted rows
as inert.

A valid teammate-berth storage announcement is the sole source of peer storage
routing. `team_device` carries no transport columns, so there is no legacy
fallback to take precedence over.

#### Materialization feedback

Manager records desired service state. Hub reconciles that state with the
provider. Manager persists any durable outcome and decides the user-facing
repair path.

Hub materialization outcomes are:

- `materialized` — requested location is ready
- `materialized_with_locator` — provider returned a final locator that Manager
  must persist
- `needs_user_action` — provider requires OAuth, quota repair, account settings,
  or another human step
- `failed` — provider rejected setup or was unavailable

The `location` column is overwritten in place when materialization returns a
provider-issued final locator. There is no separate requested/final location
column in v1.

#### Notification services

Add or remove entries in the shared `notification_service` table plus the
matching local `notification_service_credential` row. Shared fields are
`protocol` and `url`; auth tokens stay local.

#### Admission-event notification disposition

The Manager owns admission-event interpretation for both the UI and Hub-triggered
push prompts. `list_admission_events(...)` remains the UI-facing event list.
For Hub delivery, the Manager exposes a narrower helper that returns only
notification-eligible teammate `LINKED_DEVICE` events, already filtered for the
observing teammate and local disposition state.

Admission-event disposition is device-local and per-team, stored beside the
team clone in `admission-events-local.db`. The table records independent
`dismissed` and `notified` rows keyed by `(event_type, artifact_id,
disposition)`. `dismissed` hides the UI card and suppresses push; `notified`
suppresses repeat push but keeps the UI card visible.

On first open after the notification-disposition schema is initialized or
upgraded, the store seeds `notified` rows for every currently visible
`LINKED_DEVICE` artifact in that local team view. This one-shot backlog
suppression is based on local observation, not certificate timestamps.

#### Other services (stub)

Future service types include VPN providers (e.g. Tailscale) and identity/authentication services (e.g. Auth0). The Manager will provide configuration UI for each. Details TBD.

---

### Sync

Sync is **user-initiated** by default, with the Hub providing reminders when action is needed.
The one exception is the exchange between a participant's own devices, described below.

The out-of-sync state is a two-part story:

1. **Incoming:** The Hub monitors teammates' cloud locations in the background. When new data arrives, the Hub places a notification in its mailbox for the Manager (and other apps) to consume. The Manager should surface this to the user.

2. **Outgoing:** The Manager tracks whether completed Manager-owned Core state has been published.
That covers both unpublished commits and completed mutations still sitting uncommitted in the team `core.db`; a mutation that has finished is outstanding whether or not anything committed it.
Other work-tree state under `Sync/` is not Manager-owned publication state and does not count.
If anything is outstanding, the Manager should surface increasingly noticeable reminders.
This outgoing state is tracked independently of the incoming state above; neither is derived from the other.

**Push (user-initiated):** Commits outstanding Manager-owned `core.db` state, opens a Hub session for the relevant berth (e.g. `{Team}/SmallSeaCollectiveCore`), then triggers a Cod Sync push via the Hub.
The Hub handles the actual cloud I/O.
A publication carries only what is new, even after someone joins, because each device sends newcomers every key it has used.
There is one exception.
If a removal stops having effect, usually because it is now disputed, the next publication carries the full Core history.
The person it named never gets the key used while it was in force, so they couldn't open anything that builds on those uploads, and they need this Core to settle the dispute.
The Manager keeps the list of such removals beside the local push status, and updates it only when it confirms that its own full publication reached storage.
Preparing `core.db` is purely local, so a publication with nothing new to send is reported as such without opening a session.
A Hub `cloud_storage_required` refusal is reported as the same route reason the Core storage section speaks, with the matching repair, rather than as the Hub's response body.
A valid session never implies a current published storage route: the Manager presents session authorization and current Core-route state as separate signals, and the per-team session indicator speaks only for the session.
Pending current-route state does not claim that peers have lost an earlier valid announcement.

#### Setting up storage

`TeamManager.set_up_team_storage(team_name)` gives Core, and each app that is both turned on for the team and registered for this participant, a storage allocation if it has none, and announces it.
It changes nothing that is already set up.
The web Manager calls it when the person makes a team, confirms a team's session, registers or turns on an app, or imports an admission package.
It needs the team's session. When the person creates a team, or accepts an invitation, the Hub shows a PIN for it, and the team's page opens with the box to type it in.
Any other team that isn't connected is set up when it next is, without asking for a PIN.
It then publishes Core, so that teammates learn where the storage is, unless this device already had something waiting for the person to push.

#### Taking in teammates' Core (automatic)

While a team is connected, the web Manager fetches every teammate's Core at first and whenever the Hub reports news of the team, on the same schedule as the exchange below.
It takes in ordinary news by itself:

- what teammates say about themselves, whatever their mode: where they keep an app's data, a linked device, a newer prekey, or a signing key;
- a new teammate with their first roles, if whoever signed that is in automatic mode on Core.

If nothing of the person's own was waiting to be pushed, it publishes the result, so that whoever is invited next gets all of it from anyone.
It publishes this device's new signing keys in the same way.
The same goes for what the person does about an invitation on the team page: creating, revoking, endorsing, finalizing or completing it.
Their click is the decision to share it, and a second click on "Push to cloud" would hold back the signing keys until then.
The commands for invitations still publish nothing; after them, the person pushes.
An app gets its key when it first signs something, and until teammates know the key they refuse what the app sends.

Anything a person should decide waits for them:

- the removal of a teammate or a device;
- a change to a role that someone already has;
- a new teammate or a role, signed by someone who is proposal-only on Core;
- decisions that conflict, whether this device holds one of them or has just fetched both;
- a kind of event that this version doesn't recognize.

Two people who set opposite roles for the same teammate also conflict, unless the one who signed last knew of the other decision.
Otherwise the later clock time would choose between them.
Finding both decisions in one Core doesn't show that, since a copy can take in the second after the first was signed.
Each signed role names the Core commit that its signer was working from, so this device looks for the other decision there.
If it isn't there, or this device lacks that commit, the two conflict.
If it is, the signer chose to change that role, and the person here can accept the change.

Each device applies this rule to itself, using only what it fetched and what it holds.
It goes by who signed a decision, not by whose Core it came in, since everyone passes on what others decided.
It compares everything it has fetched before taking any of it in, so which of two conflicting decisions arrives first doesn't matter.
A device whose owner altered its software could still take in anything; this rule protects only the device that applies it.

The team page says who signed the change, whom or which computer it affects, and what it does.
It offers one button, Accept, when accepting would do what the page says.
For a removal that this device can't act on, such as the founder's, the page says that accepting only keeps a record.
There is no button for decisions that conflict, for a role change that this device can't act on, or for a kind it doesn't recognize.
Accepting both sides of a conflict would stop this person from linking a device and anyone from accepting a new invitation, and the Manager has no way yet to settle it.
So the page shows the newest decision on each side and asks people to talk.
Nothing in the Manager changes a role after someone joins yet, though `set_teammate_integration_mode` can.
Before anything does, roles need a design of their own: once a teammate has signed records for both roles, the authority view calls their standing ambiguous, and no later record clears that.
Meanwhile everything new in that teammate's Core waits, including any ordinary news beside it.
So if Bob removes Carol and then moves his files, Alice doesn't learn the new place until she accepts the removal.
There is no button to refuse; a person who disagrees leaves it and talks to the others.

**Exchange between our own devices (automatic):** All of a participant's devices publish one Core chain.
While the web Manager is open and the team is connected, it checks that chain whenever the Hub reports [news of the team](../small-sea-hub/spec.md), if the participant has more than one device in the team.
News includes a push from another device and the first signature an app makes on this one.
After a failure it tries again within 15 seconds.
It uses only the session the person opened, so it never asks for a PIN.

- It integrates what a sibling device published, then commits with both histories as parents.
  Without that second parent, this device's next push would be refused.
- It publishes by itself only a linked device, its prekey and its signing keys.
  A new device's edits can't be verified elsewhere until its signing key is published, and that key is first made when an app on it signs something, which is after linking.
- Core integration carries signed events, storage routes and prekeys.
  For everything else, such as invitations, names and app activations, this device takes the stored version, provided it has changed none of those tables itself since the two last agreed.
- Two devices may each record a Constitution decision before hearing of the other's, such as two device links.
  If the decisions merge cleanly, integration stores the join that combines them, since the person has nothing to decide.
  Every device that holds the same decisions builds the same join, and this device publishes it like the links it combines.
  Two devices that approve the same join request agree: both approvals are kept, and the new device is added once.
  If the decisions conflict, or there are too many to check, integration keeps them all and stores no join.
  Until they are settled, the person can't link another device, and nobody can accept a new invitation; each refusal says which of the two it is.
  The Manager has no way yet to settle them.
- Anything else that is outstanding, such as a removal or a storage route, waits for the person to push, and holds back the device's own facts until then.
  A decision made while an automatic push is running is not sent with it.
- If two devices each changed one of those other tables, neither version is dropped.
  The second device's push is refused, and the Manager has no way yet for the person to choose.

> For testing, sync can be triggered immediately without user interaction via a config flag or test fixture.

### Incident repair — target flow

Manager never repairs a shared Cod Sync history with `git reset`, a backward ref move, or a rebase.
For an application berth, Manager may help coordinate a forward restoration commit whose parent is the current head and whose tree contains a selected earlier state.
The affected application owns semantic validation, attribution, and replay.

Applications may expose different repair levels: user-directed restoration only, replay based on author-asserted provenance, or replay backed by application-defined cryptographic provenance.
Manager presents only the certainty the application can support.
A published repair manifest may name the clean base, pre-repair head, source commits or operations for replayed work, omissions, conflicts, and external side effects that Git cannot reverse without claiming that Cod Sync itself proved authorship.

Core repair follows the same forward-only Git rule.
The Core storage implementation and each event extension define any stronger event-retention or projection-repair requirements.
The exact generic manifest schema and app-specific replay APIs remain open.

---

## Invitation Protocol (current implementation)

Invitation data is exchanged out-of-band. Hub API calls handle all cloud I/O.
The inviter orchestrates the entire flow; the invitee never writes to the
shared team DB.
This section records the implemented proposal/endorsement/finalization workflow so code and tests remain explainable during the research rewrite.
Its finalization and proposal-staleness rules belong to the current admission extension, not to the Constitution core.

```
Alice (inviter)                    Bob (invitee)         Other Core integrators
  |                                     |                      |
  | create_invitation()                 |                      |
  |  → allocates invitee teammate_id      |                      |
  |  → anchors to team-history commit   |                      |
  |    hash (freezes Core integrator/   |                      |
  |    teammate/device mapping)         |                      |
  |  → publishes proposal shell to      |                      |
  |    {TeamName}/Sync/core.db            |                      |
  |  → commits + pushes via Hub         |                      |
  |  → returns token_b64                |                      |
  |                                (proposal now visible)      |
  |                                     |                      |
  | ---- token_b64 (out of band) -----> |                      |
  |                                     |                      |
  |                     accept_invitation(token_b64)           |
  |                      → opens NoteToSelf Hub session        |
  |                      → Hub /cloud_proxy fetches Alice's    |
  |                        team bundle chain (anonymous read)  |
  |                      → clones {TeamName}/Sync locally        |
  |                      → generates fresh team device keypair |
  |                      → signs acceptance blob binding to    |
  |                        inviter-allocated teammate_id and     |
  |                        proposal nonce                      |
  |                        (NO cloud endpoint in blob)         |
  |                      → returns acceptance_b64              |
  |                                     |                      |
  | <--- acceptance_b64 (out of band) - |                      |
  |                                     |                      |
  | finalize_invitation(acceptance_b64) |                      |
  |  → verifies acceptance blob         |                      |
  |  → assembles admission transcript   |                      |
  |    (anchor, teammate_id, invitee keys;|                      |
  |     NO transport metadata)          |                      |
  |  → signs endorsement over transcript|                      |
  |  → publishes transcript + signed    |                      |
  |    endorsement records              |                      |
  |  → commits + pushes via Hub         |                      |
  |                                     |           (syncs; verifies transcript
  |                                     |            against anchor; signs
  |                                     |            endorsement if quorum > 1;
  |                                     |            pushes endorsement record)
  |                                     |                      |
  | [inviter observes quorum met]       |                      |
  |  → publishes finalization record    |                      |
  |  → commits + pushes via Hub         |                      |
  |                                     |                      |
  | ---- finalization notice (OOB) ---> |                      |
  |                                     |                      |
  |              [If Bob's Core route was couriered with his   |
  |               acceptance, Alice already holds it; with or  |
  |               without it, Bob delivers his upload key]     |
```

**Token contents:** proposal ID, nonce, team name, inviter teammate ID, inviter
display name, inviter cloud endpoint (protocol + URL only — no credentials),
inviter device key ID, and the key, head and
SHA-256 of the copy of Core to start from.

**Acceptance blob contents:** proposal ID, nonce, the invitee's concrete device
bootstrap-encryption key and signing key, and the `teammate_id`
that the signing key gives. No cloud endpoint — transport is not part of the admission
transcript.

**Security model:** Inviter's bucket is publicly readable (anonymous reads via
unsigned requests). Privacy is provided by E2E encryption (issue #0008), not
by access control. Credentials are never transmitted in tokens.

**Current quorum at default (`quorum = 1`):** Other-integrator endorsement is skipped.
The implementation proceeds directly from the inviter's endorsement to publishing `finalization`.
Other extensions and local policies are not required to interpret it as a global membership transition.

**Current proposal eligibility:** If the automatic Core integrator roster, membership roster, or teammate→device mapping changes relative to the anchor before finalization, the implementation makes the proposal ineligible.
The proposal records remain inspectable, and the inviter must start a new proposal from the updated state.
The admission extension may revisit this rule without changing the Constitution core.

**Teammate/device bridge for endorsements:** Each endorsement signature is validated against the teammate→device mapping frozen at the anchor.
An endorsement is valid iff the signing device key appears in a `device_link` cert at the anchor that maps to a teammate in automatic mode on Core.
Endorsements by post-anchor devices or proposal-only Core teammates are rejected; multiple device endorsements from the same teammate dedupe to one.

The current implementation represents most proposal lifecycle state by mutating `admission_proposal` and uses `steward_approval` for endorsement rows.
Future admission-extension versions may represent more of that lifecycle as signed events.

---

## Device Linking Protocol (detailed)

### Primary flow (clean new device)

```
Existing device                    New device
      |                                 |
      |                                 | generate NoteToSelf device key
      |                                 | + public join request artifact
      |                                 |
      | <- join request artifact -----  |
      | compare short auth string       |
      | write shared user_device row    |
      | commit + push NoteToSelf        |
      | seal short-lived welcome bundle |
      |                                 |
      | --- welcome bundle (OOB) -----> |
      |                                 |
      |              decrypts bundle
      |              initializes only local NoteToSelf state
      |              pulls NoteToSelf/Sync
      |              learns teams/apps/devices
      |              does not auto-clone team repos
```

The currently implemented proof path is S3/MinIO through Hub-owned transport,
with `LocalFolderStore` retained as a local-only fallback for tests and
simple setups. Real OAuth provider bootstrap remains follow-up work.

### Secondary flow (oops unification)

For when a device has already started operating as a separate participant and the user wants to declare it the same person.

**Shallow (implemented):** Write a `participant_unification` row. The two participant IDs are treated as the same person locally. Team memberships stay separate.

**Deep (stub):** Merging team membership records across the two identities is not yet designed. Raise `NotImplementedError("deep unification not yet implemented")` with a clear message.

---

## Secure Enclave and Key Storage

Each device generates its own key pair on first run.

- **Devices with a hardware secure enclave:** Keys are protected by the enclave. (Implementation TBD.)
- **Devices without a secure enclave:** Keys are stored in `FakeEnclave/` using password-derived encryption. The Manager should display a one-time warning that the device has no hardware enclave — but this warning should not be intrusive or repeat on every launch, since the user cannot change the hardware.

Operational device private keys are never transferred between devices.
Session-state handoff, OS-backed key storage, user-presence requirements, and separately prepared recovery capability remain distinct mechanisms whose details are pending Cuttlefish integration.

---

## SQL Schemas

### Shared NoteToSelf schema (`small_sea_note_to_self/sql/shared_schema.sql`)

```sql
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS user_device (
    id                        BLOB PRIMARY KEY,
    bootstrap_encryption_key  BLOB NOT NULL,
    signing_key               BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS nickname (
    id   BLOB PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team (
    id           BLOB PRIMARY KEY,
    name         TEXT NOT NULL,
    self_in_team BLOB NOT NULL   -- teammate ID in the team's own DB
);

CREATE TABLE IF NOT EXISTS app (
    id   BLOB PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_app_berth (
    id      BLOB PRIMARY KEY,
    app_id  BLOB NOT NULL,
    team_id BLOB NOT NULL,
    FOREIGN KEY (app_id)  REFERENCES app(id)  ON DELETE CASCADE,
    FOREIGN KEY (team_id) REFERENCES team(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS cloud_storage (
    id            BLOB PRIMARY KEY,
    protocol      TEXT NOT NULL,
    url           TEXT NOT NULL,
    client_id     TEXT,
    path_metadata TEXT
);

CREATE TABLE IF NOT EXISTS berth_cloud_allocation (
    id               BLOB PRIMARY KEY,
    berth_id         BLOB NOT NULL,
    cloud_storage_id BLOB NOT NULL,
    location         TEXT NOT NULL,
    created_at       TEXT NOT NULL,
    read_url         TEXT,  -- written by the Hub as a setup result
    index_file_id    TEXT,  -- Google Drive only; see Drive allocation
    FOREIGN KEY (cloud_storage_id) REFERENCES cloud_storage(id)
);

-- Deliberately not unique on berth_id; see Berth placement disagreement.
CREATE INDEX IF NOT EXISTS idx_berth_cloud_allocation_berth
    ON berth_cloud_allocation(berth_id);

CREATE TABLE IF NOT EXISTS notification_service (
    id       BLOB PRIMARY KEY,
    protocol TEXT NOT NULL,
    url      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_device_key (
    team_id     BLOB NOT NULL,
    device_id   BLOB NOT NULL,
    public_key  BLOB NOT NULL,
    created_at  TEXT NOT NULL,
    revoked_at  TEXT,
    PRIMARY KEY (team_id, device_id),
    FOREIGN KEY (team_id) REFERENCES team(id),
    FOREIGN KEY (device_id) REFERENCES user_device(id)
);
```

### Device-local NoteToSelf schema (`small_sea_note_to_self/sql/device_local_schema.sql`)

```sql
CREATE TABLE IF NOT EXISTS cloud_storage_credential (
    cloud_storage_id BLOB PRIMARY KEY,
    access_key TEXT,
    secret_key TEXT,
    client_secret TEXT,
    refresh_token TEXT,
    access_token TEXT,
    token_expiry TEXT
);

CREATE TABLE IF NOT EXISTS notification_service_credential (
    notification_service_id BLOB PRIMARY KEY,
    access_key TEXT,
    access_token TEXT
);

CREATE TABLE IF NOT EXISTS note_to_self_device_key_secret (
    device_id BLOB PRIMARY KEY,
    encryption_private_key_ref TEXT NOT NULL,
    signing_private_key_ref TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_device_key_secret (
    team_id BLOB NOT NULL,
    device_id BLOB NOT NULL,
    private_key_ref TEXT NOT NULL,
    PRIMARY KEY (team_id, device_id)
);
```

### Team schema (`sql/core_other_team.sql`)

The SQL below documents an abbreviated current mutable projection schema.
It does not yet express the target Constitution core event store described above.
Future schema work should add canonical signed event objects and parent links without baking Manager policy into the envelope.

```sql
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS teammate (
    id BLOB PRIMARY KEY,
    display_name TEXT,
    identity_public_key BLOB
);

CREATE TABLE IF NOT EXISTS app (
    id   BLOB PRIMARY KEY,
    name TEXT NOT NULL
);

-- team_id is intentionally absent: in a team DB the team is implicit.
CREATE TABLE IF NOT EXISTS team_app_berth (
    id     BLOB PRIMARY KEY,
    app_id BLOB NOT NULL,
    FOREIGN KEY (app_id) REFERENCES app(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS berth_role (
    id        BLOB PRIMARY KEY,
    teammate_id BLOB NOT NULL,
    berth_id  BLOB NOT NULL,
    role      TEXT NOT NULL CHECK(role IN ('read-only', 'read-write')),
    FOREIGN KEY (teammate_id) REFERENCES teammate(id)          ON DELETE CASCADE,
    FOREIGN KEY (berth_id)  REFERENCES team_app_berth(id)  ON DELETE CASCADE
);

-- [CONSTITUTION EVENT STORE TBD]
-- Admission remains an extension over canonical signed events.
-- Admission itself carries no transport metadata.
-- Per-berth storage routes are a separate concern held in `teammate_berth_storage_announcement`.
-- First contact may deliver one beside the acceptance (issue #183).

CREATE TABLE IF NOT EXISTS team_device (
    device_key_id BLOB PRIMARY KEY,
    teammate_id BLOB NOT NULL,
    public_key BLOB NOT NULL,
    created_at TEXT NOT NULL,
    -- device identity only: no protocol/url/bucket storage-routing columns.
    -- Peer storage routing lives in teammate_berth_storage_announcement.
    FOREIGN KEY (teammate_id) REFERENCES teammate(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS teammate_berth_storage_announcement (
    announcement_id BLOB PRIMARY KEY,
    teammate_id       BLOB NOT NULL,
    berth_id        BLOB NOT NULL,
    protocol        TEXT NOT NULL,
    url             TEXT NOT NULL,
    location        TEXT NOT NULL,
    announced_at    TEXT NOT NULL,
    signer_key_id   BLOB NOT NULL,
    signature       BLOB NOT NULL,
    read_url        TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS device_prekey_bundle (
    device_key_id BLOB PRIMARY KEY,
    prekey_bundle_json TEXT NOT NULL,
    published_at TEXT NOT NULL,
    FOREIGN KEY (device_key_id) REFERENCES team_device(device_key_id) ON DELETE CASCADE
);
```

A device prekey bundle is signed by its device's team-device key.
The signed payload carries a `generation`, which the device sets one past its current bundle's each time it replaces that bundle.
Core integration copies a teammate's bundle only if a currently trusted key of that device signed it and its generation is higher than the local bundle's.
Here "trusted" means trusted in the authority view rooted at this device's adopted anchor, with removals applied; a device whose self-issued genesis membership lies outside that view gets no stored bundle.
Ordering by generation rather than `published_at` keeps a replacement newer even if the device's clock has moved backward.
A device that loses its own bundle row starts again at generation 1, and peers keep its older bundle until it publishes past their copy's generation.
A local bundle that does not verify is replaced by any valid one.
There is one row per device, so an invalid or older copy must not displace a usable bundle; checking at use time would catch a bad signature only after the good row was gone.

A bundle carries no one-time prekeys.
Deliveries of upload keys use X3DH with the signed prekey alone, so any number of senders, including devices linked while the recipient was offline, can build deliveries from one published bundle, and the recipient accepts all of them in any order.
Each delivery names the signed prekey it used, and its sender's team-device signature covers that name.
When a device rotates its signed prekey, it keeps the previous private key for 30 days (`REDISTRIBUTION_SIGNED_PREKEY_GRACE`), so deliveries built from the older bundle still decrypt; after that it refuses them.
The device deletes expired keys whenever it receives a delivery, prepares one, or rotates; a device that does none of these keeps them until it next does.
The cost is weaker forward secrecy: a delivery can be decrypted by whoever later obtains both the recipient's X3DH identity private key and the signed prekey it used, until the device deletes that signed prekey.
A device compromise exposes both, so the deletion still matters.
A replayed delivery adds nothing, because the receiver already holds its keys.
The receiver accepts keys only from a device that its adopted anchor traces to the expected teammate, and to no other.
That teammate may have been removed since: a device that was offline may collect the delivery only then, and needs its keys to open their old work.
Those keys open uploads and do nothing else, so accepting them accepts none of that teammate's work.
The sender chooses recipients from that same anchored view, so a device outside it receives no delivery even if its membership and a valid bundle reached the sender's Core.
Without an adopted anchor, the sender sends its keys to no one.
A key that lists someone's removal never goes to them, even while the removal is disputed, but everyone else may have it.
If the sender hasn't heard of a removal that a key lists, it sends that key to no one yet.
The sender delivers again when its list of keys grows or the recipient publishes a new prekey, so a delivery that expires uncollected is replaced once either happens.

Inside its encryption, each delivery carries every Constitution event the sender holds, so it can introduce a device its recipient has not yet learned of, such as one linked while the recipient was offline.
The receiver uses those events only when called with `accept_introduction`, which only the Manager passes; the Hub does not write Constitution events.
If it can't already trace the sender, it checks and projects them as Core integration would, and accepts the delivery only if, in the authority view rooted at the receiver's adopted anchor with removals applied, the sender is a device of the expected teammate and of no other.
So a removed teammate cannot introduce another device.
Otherwise it stores none of the events, so an introduction cannot undo a removal the receiver already holds.
When the events are new, the receiver commits them to its Core; if that Git commit fails, the next Core integration or push records the uncommitted `core.db`, and so does the next receive with `accept_introduction` from a device it can trace.
`fetch_teammate_core` uses this when a read fails with `upload_key_unavailable` or `device_ownership_unavailable`.
The Hub's 409 names the device that signed the upload and the key that opens it.
The Manager fetches that device's delivery through `/manager/upload_key_delivery`, then those of the teammate's other devices, because the first device may be gone.
It stops once it holds the key and knows whose the first device is.
A device that the receiver already knows can introduce the first one in the same way, by the events in its own delivery.
If those events don't show whose the first device is, the receiver keeps the keys and stores none of the events.
If any of them brought something new, it reads once more.

A device can also meet an unfamiliar device without missing any key: a sibling or teammate it knows combines the unfamiliar device's commits into Core and publishes the result.
Decryption then succeeds, but the history has a signer the receiver doesn't recognize.
Before refusing, the receiver takes the Constitution events from the newest commit in that history, and checks and projects them as Core integration would, in a temporary copy of its own database.
It then verifies the whole history again with the device keys that its adopted anchor establishes in that copy.
This needs no other request, and nothing more from the unfamiliar device.
Verification stores no events and moves no ref; integration stores the events later.
Removals don't affect it, because a removed teammate's devices did sign earlier history; the events give those devices no current authority.
Bad signatures, unsigned commits, and a root the anchor did not sign are still refused.

---

## Open Questions and Known Issues

| # | Issue |
|---|-------|
| **E2E encryption** | Tokens and peer table carry only cloud endpoints (no credentials). Data privacy depends on E2E encryption (issue #0008), which is not yet implemented. |
| **Deep device unification** | Merging team memberships across two separate participant identities is not designed. Shallow unification (NoteToSelf-level only) is the current scope. |
| **Key transfer between devices** | How DAILY/GUARDED/BURIED keys are shared with a newly linked device is TBD, pending Cuttlefish integration. |
| **`make_device_link_invitation()`** | Currently a stub (`pass`). The primary device-linking flow is not yet implemented. |
| **`manager.py` sessions** | The Manager now tracks berth-scoped Hub sessions lazily via its `_sessions` cache and the web/UI PIN flow. What is still missing is the broader multi-device `NoteToSelf` sync and update-awareness story. |
| **`participant` / `participant_unification` tables** | Not yet in the SQL schema; needs to be designed and added to NoteToSelf DB. |
| **`app_unification` tables** | Not yet in the SQL schema. The accepted app identity model preserves duplicate friendly names with random local app IDs; a future branch should add explicit app-unification tables for typo, rebrand, collision, and same-app race repair. |
| **App-owned materialization** | Per-app personal or team-scoped local state belongs under each app's own storage. Manager records registration/activation state but does not create `NoteToSelf/{AppName}/` stubs. |
| **Sync mailbox API** | Hub needs a mailbox abstraction to notify the Manager (and other apps) when incoming changes arrive from the internet. Shape TBD. |
| **Constitution event store** | Manager and Hub need canonical event encoding, signature verification independent of membership policy, parent links, missing-parent handling, and extension dispatch. |
| **Admission policy** | The current quorum/finalization extension needs a separate threat model and may evolve without changing the core event format. |
| **Authentic-input resource safety** | Local storage and computation limits are needed for keys that produce many well-formed events; a valid signature must not imply unlimited retention or effect. |
| **Credential storage** | Credentials now live in the device-local NoteToSelf DB, but they are still plaintext SQLite fields. Future work should move them behind OS keychain / vault references. |
