# NoteToSelf encryption with one shared key (#270)

Working notes for this branch.
Messy on purpose; delete before merging to main.

## Goal

Can Alice's NoteToSelf objects reach the provider only as ciphertext, with a newly linked device B able to read them, using one shared key per epoch instead of per-device sender keys?

This is #270, run as the first experiment with epoch keys.
For #264 and #280, this tests whether Small Sea can give a new device access to earlier history.
Team berths still need a decision about which history a newly admitted teammate may read.

## Why NoteToSelf first

- NoteToSelf is the one place where nothing is encrypted at the provider.
  Alice's team list, devices and cloud accounts travel as passthrough bytes (#270).
- One participant, so no invitations, no membership changes, no other teammates' keys.
- If NoteToSelf used per-device Sender Keys, B would hit the failure pinned in the Files capstone: anything published before B holds the key stays unreadable (#280, comment of 2026-11-27).
  A shared key that does not ratchet avoids that by design.
- The validation is already written down in #270.

## What we know

- **Encrypted NoteToSelf uploads fail today.**
  A NoteToSelf session can open in encrypted mode, but NoteToSelf has no `team_device` table, no `team_device_key` row and no group sender key, so the Hub cannot prepare an encrypted upload (#270).
  #261 made the gap explicit: an encrypted-mode read of passthrough bytes is refused as an unreadable envelope.
- **B can open the welcome bundle before it can verify A's signature.**
  `issue_welcome_bundle` signs the bundle and seals it to the encryption public key in the join request.
  Today it looks up A's device record and relies on its caller to have admitted B.
  After the first fetch, `finalize_identity_bootstrap` reads A's signing key from NoteToSelf, checks the bundle signature and matches B's fetched device keys to its pending join request.
- **B's first fetch takes a different route from an ordinary refresh.**
  For MinIO, `bootstrap_existing_identity` opens a read-only Hub session before B has storage credentials.
  The Hub uses the remote and expiry from this session and returns the downloaded bytes directly.
  The localfolder bootstrap helpers publish and fetch directly through a local store.
  Changing ordinary Hub uploads and downloads alone would miss both bootstrap routes.
- **A admits the device before Alice has a chance to compare auth strings.**
  On B, `create_identity_join_request` computes and returns the auth string.
  The Manager has no UI for showing it on either device.
  On A, `authorize_identity_join` records and publishes the admission before `issue_welcome_bundle` computes the string.
  Today's bundle gives its recipient the participant label and storage location.
  Adding the epoch key would also let the recipient read any NoteToSelf history encrypted with that key.
  A request for the wrong device can still match the admitted row because A created the row from that request.
- **The key cannot live in NoteToSelf's synced database.**
  That database is what the key encrypts.
  It belongs in device-local storage, beside the other device secrets.
- **Device secrets are raw files today.**
  `FakeEnclave` / `_write_local_secret` writes key files unencrypted, although `spec.md` describes password-derived encryption.
  A new key stored the same way is no worse than what exists, but should be named as the same cheat.

## Sketch (not decided)

1. Create one random NoteToSelf key when A creates the participant, before the first publication.
   Keep it with the device secrets and reuse it across restarts and admission retries.
2. Have the Hub encrypt each NoteToSelf sync object and authenticate its publication context on read, including the participant's NoteToSelf berth and the exact object path.
   Preserve the existing signed-history checks so devices can still verify who signed a change.
3. Have A compute the auth string from the received request and ask Alice to compare it with B's string.
   Only after Alice confirms a match may the Manager record and publish the device named in that exact request.
   Before issuing the bundle, check its recipient's device ID and both public keys against the admitted row.
   Include the epoch key in the signed and sealed contents.
4. On B, stage the key locally while bootstrap is pending.
   Bind the read-only Hub bootstrap session to that pending participant so the Hub can find the key and reconstruct A's publication context for each requested path.
   Allow ordinary use only after bootstrap passes the existing signature and device-record checks.
5. Start with a fresh MinIO berth and reject passthrough for NoteToSelf.
   Before enabling this by default, route localfolder bootstrap through the same Hub encryption and decryption or return an explicit unsupported-mode error.
   Use fresh test data and leave existing developer berths intact.

## Validation

- **Make the first fetch the capstone.**
  In step 6 of `tests/test_files_two_device_capstone.py`, have B recover a specific NoteToSelf change A published before B requested admission, plus the later admission itself.
  This must work on a blank device before B enrolls storage credentials in step 7.
  Keep step 8 as a separate check of ordinary encrypted refresh.
- **Check what reaches MinIO.**
  Capture the NoteToSelf object bodies at the provider boundary during publication, including the admission push.
  For every expected sync write, authenticate and decrypt the captured body with the expected key and path and compare the result with the bytes submitted for that write.
  Account for any other observed writes before claiming coverage for signals or runtime artifacts.
- **Exercise the trust boundaries.**
  Simulate Alice cancelling after an auth string mismatch.
  Verify that A records no new device, publishes no admission and issues no bundle.
  Confirming one request must not authorize a different request.
  Issue a bundle for a matching admitted request.
  Refuse an unknown device and a request with a mismatched public key.
  A third device cannot open B's bundle.
  If B can decrypt the history but the bundle signature fails verification, the participant stays untrusted and ordinary use remains blocked.
- **Check publication context independently of key choice.**
  Read a valid object at its original location, then change only the path or only the berth while holding the key fixed.
  Require both substitutions and a passthrough object to fail.

## Open questions

- **Envelope format.**
  Reuse Cuttlefish's envelope with a different key type, or a separate, simpler AEAD envelope for epoch keys?
  What goes in the associated data, and does it need a key or epoch identifier so a later rotation can work?
- **Who rotates, and when.**
  Removing a lost device should rotate (the device keeps what it already read).
  Rotation is out of scope for the first experiment, but the format should leave room for an epoch number.
- **Forward secrecy.**
  Anyone who later obtains the epoch key can read any ciphertext retained from that epoch, including old versions of deleted or overwritten records.
- **Does the welcome bundle's lifetime matter?**
  The bundle expires after 10 minutes by default; the key inside it does not.
  Anyone who captures the sealed bundle still needs B's private key.
- **What about the Hub's other NoteToSelf traffic** (signals, runtime artifacts)?
  Are any of them plaintext at the provider today, and are they in scope?
- **Does anything already rely on NoteToSelf being passthrough?**
  Tests, the demo, sandbox mode.

## Decisions

This branch will require confirmation before admission and exercise both approval and cancellation.
The capstone can supply Alice's decision explicitly in the test while the Manager UI is deferred.

Localfolder stays outside the Hub, as a test-only backend that encrypted NoteToSelf refuses.
The Hub has never executed localfolder, and ordinary NoteToSelf sync over it already fails; only identity bootstrap uses it, reading and writing the folder directly.
Encrypting it would protect no real user setup.
When encryption becomes the default, localfolder bootstrap tests choose passthrough explicitly; MinIO tests and the capstone cover the encrypted path.
A Hub localfolder adapter, for Hub micro tests without MinIO, would be its own issue.

## Log

- 2026-11-27: notes started. Read `issue_welcome_bundle` and `WelcomeBundle`; no code changed.
- 2026-11-28: increment 1 (sketch steps 1 and 2, Hub side only).
  - Device-local table `note_to_self_epoch_key` (schema 15 -> 16, migration keeps data); helpers in `small_sea_note_to_self/epoch_keys.py`.
  - Envelope `small-sea/epoch-publication/1` in `small_sea_hub/crypto.py`: AES-GCM, random 12-byte nonce, associated data = format, key id, publication context.
    Answers the envelope question for now: a separate simple envelope, with a key id so rotation can add keys later.
    The context also sits in the envelope, only to name a `context_mismatch` refusal; the associated data enforces it.
  - Hub: an encrypted NoteToSelf session encrypts uploads and decrypts reads (`upload_to_cloud`, `_accept_publication`, so candidate inspection too) with the participant's current key.
    No publisher check: the key names no device; signed Git history carries authorship.
  - `create_new_participant` stores a key before the first publication.
  - Not yet: the Manager still opens NoteToSelf sessions as passthrough, so nothing uses this outside micro tests.
    Existing developer participants upgraded to schema 16 have no key; encrypted publishes refuse with `epoch_key_unavailable`.
  - Found: B's bootstrap reads use unsigned S3 requests (`bootstrap_cloud_file`), so the NoteToSelf bucket is publicly readable today.
- 2026-11-28: envelope fix from review: a nonce that is not 12 bytes or a key id that is not 16 bytes is an `unreadable_envelope` refusal (502), not an escaping ValueError or a pending 409.
- 2026-11-28: increment 2 (sketch steps 3-5, with S3 only).
  - Confirmation before admission: `TeamManager.authorize_identity_join(request, confirmed_auth_string)` recomputes the request's auth string and refuses on mismatch before recording, publishing or issuing anything (`provisioning.require_confirmed_identity_join`).
    `TeamManager.identity_join_auth_string(request)` gives A's side the string to show.
    Tests pass B's own string, standing in for Alice confirming a match (the UI is deferred).
    Retries: a retry passes the confirmation again; nothing remembers an earlier one.
  - Welcome bundle v3 carries the NoteToSelf team ID, berth ID and current key (the key is left out of the dataclass repr).
    `issue_welcome_bundle` refuses unless a device is admitted under the request's ID and both keys.
  - B stages the key in its device-local database in `prepare_identity_bootstrap`; the participant stays untrusted until `finalize_identity_bootstrap` verifies the signature.
  - Hub bootstrap sessions can carry the participant and the two IDs (Hub schema 52 -> 53); with them, `bootstrap_cloud_file` decrypts and authenticates each read.
  - Switch: `small_sea_manager.manager.NOTE_TO_SELF_SESSION_MODE`, still `"passthrough"` by default.
    Every Manager NoteToSelf session and the web UI use it; `"encrypted"` also makes bootstrap use the decrypting session.
  - Localfolder in encrypted mode: A refuses before admission changes anything; B refuses in `bootstrap_existing_identity` (after `prepare_identity_bootstrap` has staged local state, as any failed fetch does).
  - Capstone runs with the switch on: B's first fetch, before it has credentials, recovers the team A published before B asked to join.
    A provider-boundary check decrypts every NoteToSelf PutObject body with the expected key and path and compares it with the bytes the Hub was asked to write (6 writes, including the admission push).
    The bucket's only other object is `signals.yaml`, plaintext, outside this scope.
  - Not yet covered in encrypted mode: a bundle whose signature fails after B decrypts the history.
    The passthrough tests of that path still pass; an encrypted version needs MinIO.
- 2026-11-28: review fixes.
  - A participant with no NoteToSelf key (upgraded from device-local schema 15) is refused in `admit_identity_join_device`, before anything is recorded or published.
    The issue-time recipient check stays.
  - The Hub decrypts bootstrap reads only for a pending join.
    `prepare_identity_bootstrap` records the remote, the two NoteToSelf IDs and the bundle expiry in a device-local `pending_identity_bootstrap` row (schema 16 -> 17).
    A decrypting bootstrap session names only the participant; on every read the Hub takes location, context and expiry from that row and refuses if it is gone or expired.
    `bootstrap_existing_identity` removes the row when the attempt ends, whether it succeeds or fails; a retry prepares again.
    An installation that already holds the participant has no row, so it cannot read plaintext this way.
    Hub schema 53 -> 54 replaces the `bootstrap_session` table (the context columns are gone; a session has either a location or a participant).
  - Overlap: `identity_bootstrap_status.json` also marks the join as unfinished, but distinguishes pending from failed only by its free-text reason.
    Left as it is for now.
- 2026-11-28: localfolder decision (see Decisions), and two steps toward the default switch.
  - Encrypted signature failure, over MinIO: B decrypts A's history, the bundle signature fails, the installation stays blocked and the bootstrap token gets a 404 on its next read.
    Checked that the token assertion fails if the pending join is not ended.
  - Sandbox: B's first fetch in `sibling_devices.py` goes through B's own Hub backend instead of A's.
    `manager_b` there is still built on `http_a`, so its later calls reach A's backend; not changed.
  - Seen, not caused by this branch: `test_publication_retry_after_resolution_keeps_the_choice[*-a]` (3 sandbox scenarios) fails with `UnsignedCommitError` on 23824c4 too.
- 2026-11-28: review fixes to the pending join.
  - Each attempt has a random secret, created at the end of `prepare_identity_bootstrap` and kept in memory; the pending row stores its SHA-256 (device-local schema 17 -> 18, table replaced).
    A decrypting session needs the participant and the secret; the participant ID alone is refused even while a join is pending.
  - The token keeps the hash (Hub schema 54 -> 55, table replaced), and each read requires the pending row to still carry it, so an earlier attempt's token stays refused after a retry.
    Cleanup deletes only its own attempt's row, so an overlapping attempt's cleanup leaves the retry pending.
  - The row is now written after Git initialization, the last step that can fail before the caller's cleanup takes over.
- 2026-11-28: encrypted NoteToSelf is the default (`NOTE_TO_SELF_SESSION_MODE = "encrypted"`).
  - Localfolder bootstrap tests choose passthrough through a `note_to_self_passthrough` fixture in the Manager's `conftest.py`: per test, or file-wide in `test_linked_device_bootstrap.py`, which has no MinIO tests.
    The adversarial bootstrap experiment sets passthrough in its own fixture.
  - Tests that sent B's first fetch through A's Hub now use `test_support.bootstrap_on_own_hub`, which points the shared Hub app at B's backend for the bootstrap.
    These had passed only because A's Hub decrypted with A's own key; the pending-join binding now refuses that.
  - Tests that pinned a passthrough NoteToSelf session in the Manager's cache (UI, app sightings, known apps, Hub app bootstrap) pin an encrypted one.
  - Left in place: the explicit `"encrypted"` monkeypatches in the capstone and two identity bootstrap tests are now redundant with the default.
- 2026-11-28: review fixes after the default switch.
  - The Hub refuses a passthrough NoteToSelf upload with 403 `note_to_self_requires_encryption` before touching storage, so a session opened before the switch, or one asked for explicitly, cannot write plaintext.
    Runtime artifacts (`upload_runtime_artifact`) and signals are separate paths and are not affected.
    Five tests that wrote through passthrough NoteToSelf sessions now open encrypted ones: two in the Hub's `test_cloud_api.py`, Cod Sync's `test_smallsea_store.py`, the Manager's `test_cloud_roundtrip.py` and the root Hub smoke test.
  - Cod Sync maps 409 `epoch_key_unavailable` to `PublicationPendingError` with that reason, instead of a generic provider failure.
  - The capstone no longer forces encrypted mode, so its provider check also covers the default.
    The two identity bootstrap tests keep their explicit modes.
  - Hub spec: a NoteToSelf section under Encryption Layer, corrected raw-transport rows, and the two new `POST /cloud_file` errors.
  - Signals and runtime artifacts stay outside #270 (decided with the reviewer); the disclosure goes in the issue.
