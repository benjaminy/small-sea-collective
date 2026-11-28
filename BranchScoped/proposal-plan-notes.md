# NoteToSelf encryption with one shared key (#270)

Working notes for this branch.
Messy on purpose; delete before merging to main.

## Goal

Can Alice's NoteToSelf objects reach the provider only as ciphertext, with a newly linked device B able to read them, using one shared key per epoch instead of per-device sender keys?

This is #270, run as the first experiment with epoch keys.
The answer should inform #264 and #280: whether team berths should switch from per-device Sender Keys to shared epoch keys.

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
- **The welcome bundle is already an authenticated channel from A to B.**
  `issue_welcome_bundle` (`packages/small-sea-manager/small_sea_manager/provisioning.py`) signs the bundle with A's device signing key and seals it to B's encryption public key from the join request, with associated data binding B's device ID and the bundle version.
  It carries no secrets today: participant, B's device ID and public key, label, remote descriptor, issue and expiry times, A's device label (`WelcomeBundle` in `packages/small-sea-note-to-self/small_sea_note_to_self/bootstrap.py`).
  B opens it before its first NoteToSelf fetch, so a key in the bundle arrives in time.
- **The Hub encrypts and decrypts, not the Manager.**
  Team berth uploads go through `prepare_encrypted_upload` in the Hub's `upload_to_cloud` (`packages/small-sea-hub/small_sea_hub/backend.py`).
  So the Hub must be able to read the NoteToSelf key.
- **The key cannot live in NoteToSelf's synced database.**
  That database is what the key encrypts.
  It belongs in device-local storage, beside the other device secrets.
- **Device secrets are raw files today.**
  `FakeEnclave` / `_write_local_secret` writes key files unencrypted, although `spec.md` describes password-derived encryption.
  A new key stored the same way is no worse than what exists, but should be named as the same cheat.

## Sketch (not decided)

1. When a participant is created, generate a random NoteToSelf epoch key and store it in device-local storage.
2. The Hub encrypts NoteToSelf uploads with that key, bound to the publication context the way #261 binds team berths (berth, path).
3. `issue_welcome_bundle` adds the key to the bundle; B stores it when it opens the bundle.
4. B's first NoteToSelf fetch decrypts the whole chain with that one key.
5. Passthrough for NoteToSelf becomes an error.
   Existing passthrough objects: start clean (no installed base), and say so.

## Validation (from #270)

- A fresh NoteToSelf berth publishes an object and reads it back through the ordinary encrypted path, with #261's publication-context binding.
- A second device of the same participant reads that object after linking, and a device outside the participant does not.
- Cross-path and cross-berth substitution within NoteToSelf are refused, each with a passing control.
- The Files capstone's step 8 (B refreshes NoteToSelf) works with encryption on, and the provider never sees plaintext.
  Open: how to check "never sees plaintext" cheaply. Maybe grep the MinIO bucket for a known string such as the team name.

## Open questions

- **Envelope format.**
  Reuse Cuttlefish's envelope with a different key type, or a separate, simpler AEAD envelope for epoch keys?
  What goes in the associated data, and does it need a key or epoch identifier so a later rotation can work?
- **Who rotates, and when.**
  Removing a lost device should rotate (the device keeps what it already read).
  Rotation is out of scope for the first experiment, but the format should leave room for an epoch number.
- **Forward secrecy.**
  We give it up for NoteToSelf, as every shared-store project does.
  It matters mainly for deleted or overwritten data whose old ciphertext stays at the provider.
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
