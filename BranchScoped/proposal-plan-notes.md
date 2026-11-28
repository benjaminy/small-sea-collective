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
- **Nobody on A confirms the join request before A issues the bundle.**
  B computes and shows the auth string when it creates the join request (`create_identity_join_request`).
  A computes it only inside `issue_welcome_bundle`, after `authorize_identity_join` has already admitted B, and admission and issuance happen in one call.
  Outside tests, only `provisioning.py` and the `small_sea_note_to_self` package touch the auth string; no Manager UI shows it to A.
  Today a wrongly issued bundle reveals nothing secret.
  With the epoch key inside, whoever wrote the admitted join request could read all of Alice's NoteToSelf history.
  Step 3's check does not close this: the admitted row came from the same request.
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
3. After A publishes B's admission, have the Manager check B's device ID and both public keys against the admitted row before issuing the bundle.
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
- **Confirm the auth string before issuing the bundle?**
  A real fix splits authorization in two: A shows the auth string, and issues the bundle only after the person confirms it matches what B shows.
  The experiment can auto-confirm in tests, as `open_session` already does, provided these notes name that as a cheat.
  Is building the confirmation step in scope for this branch?
- **Does the welcome bundle's lifetime matter?**
  The bundle expires after 10 minutes by default; the key inside it does not.
  Anyone who captures the sealed bundle still needs B's private key.
- **What about the Hub's other NoteToSelf traffic** (signals, runtime artifacts)?
  Are any of them plaintext at the provider today, and are they in scope?
- **Does anything already rely on NoteToSelf being passthrough?**
  Tests, the demo, sandbox mode.

## Decisions

(none yet)

## Log

- 2026-11-27: notes started. Read `issue_welcome_bundle` and `WelcomeBundle`; no code changed.
