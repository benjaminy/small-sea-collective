# Can Carol restore 1.1 through her Hub?

The first question is whether Carol’s existing device can recover the garden club’s release from encrypted storage with Alice’s account unavailable and both Alice and Bob offline.
Start with no change to membership.
Then repeat after Carol’s Manager removes Alice.
Find the first step that depends on the absent person, their storage or a decision only the test harness can make.

The [local experiment](forge-restore-results.md) gave Carol public keys, storage paths and readable Git bundles.
It established that Bob can repack the code and preserve its identity.
The [walkthrough](forge-availability.md) makes a stronger claim.
Carol can click **Download** even though Alice has left, Bob is asleep and Carol has never downloaded the source.
This handoff tests that claim on a device that already belonged to the team when Bob made his copy.
A replacement device comes later.

All four cases in step 4 ran on 2026-12-22 and passed; see the [results](forge-hub-restore-results.md).
The replacement device has not been tried.

## Build one local experiment

Put the driver and dated results in this directory.
Keep [the folder-based experiment](forge_restore_experiment.py) runnable as a control.
Reuse its project fixture, release description, copy records and checks where practical.
Use a separate temporary home, Hub and MinIO endpoint for each of three **teammates**.
They belong to one team and use one forge berth.
Separate endpoints let the driver stop Alice’s storage while leaving Bob’s and Carol’s available.

| Person | What they do before the outage | What remains accessible during restore |
| --- | --- | --- |
| Alice | Publishes 1.1 and an unrelated simulator | Nothing from her installation or account |
| Bob | Verifies Alice’s release, repacks its source and keeps the installer | His cloud records and source chains, including the installer |
| Carol | Keeps signed records and prepares her existing device to read Bob’s publications | Her Hub, local framework state and cloud storage. Start the forge with empty local repositories. |

Use the [independent homes experiment](../Experiments/files_two_homes/test_two_homes.py) for separate roots and invitations.
The [signed Files demo](../tests/test_files_two_device_capstone.py) shows how to isolate in-process Hubs, step watchers and attribute provider calls.
Its two devices share one identity, so reuse the mechanics only.
Use local MinIO throughout and stop every temporary service even if a check fails.
Run the two release restores first, then the missing installer and ciphertext controls.
Leave the replacement device for a separate handoff.

## 1. Prove the route before moving a release

1. Have Carol create the team and invite Alice and Bob through the Manager.
   This leaves Carol able to exercise removal without depending on Alice as founder.
   Register the forge for each participant, activate it for the team and allocate each person’s Core and forge storage through the Manager.
   Use the same app name and team berth on all three installations.
2. Open encrypted forge sessions.
   The forge learns identity and berth information through the Hub and discovers peers through the session.
   Let the Manager publish and integrate Core, including admissions, routes and signing delegations.
   Run the Hub watchers explicitly where needed.
   Record which setup calls are harness actions that an ordinary forge could not perform.
3. Before uploading the test payloads, arrange sender key delivery for the intended readers.
   In particular Carol needs to read Bob’s earliest required publication.
   A distribution made too late can leave earlier links unreadable.
   See the [encrypted peer fetch checks](../packages/small-sea-manager/tests/test_core_peer_fetch_encrypted.py).
4. Have Bob publish one small signed record through his Hub.
   Have Carol fetch it through hers, check the exact bytes and require an authorized commit verdict.
   Use a separate probe prefix so the release chains start empty.
   Repeat for Alice to Bob and Alice to Carol.

If the probe fails, identify the first missing route, key, delegation or authorization before adding more data.
Try the normal Manager and Hub operations first.
The [older removal micro test](../packages/ssc-files/tests/test_removed_teammate_history.py) hands over keys and copies announcement rows directly.
Do not carry those shortcuts into the measured path.
If a prerequisite cannot be met, preserve the failing run and label any separately assisted control with exactly what the harness supplied.

## 2. Publish and keep 1.1

Use [Cod Sync’s Hub stores](../packages/cod-sync/cod_sync/store.py) with separate `records/` and `source/` prefixes.
Use `SmallSeaStore` for the participant’s own storage and `PeerSmallSeaStore` for a named teammate.
All provider traffic goes through the appropriate Hub.
Keep Git operations on local repositories.
The forge opens no Core database and receives no other participant’s credentials.

Sign outer commits with the session’s workhorse key and [work context](../packages/cod-sync/cod_sync/work_context.py) for the forge app.
Use the Hub verifier on publish and fetch, following the [Files signer](../packages/ssc-files/ssc_files/files.py).
Keep the project commits unsigned as in the control.
Record which component established each of these facts separately.

- A device belonging to Bob published the copy Carol retrieved.
- The outer commits passed the Hub’s authorization checks for this team, berth and purpose.
- Alice signed the particular release record and Bob signed the offer to keep it.

The [Hub’s verification response](../packages/small-sea-hub/small_sea_hub/server.py) includes verdicts and delegation IDs.
Check whether the forge can connect those to the named teammate using app-visible evidence.
A filename beginning with `alice/` and a verdict of `authorized` alone cannot establish that Alice signed it.
If the harness can check the attribution but the app cannot, report that gap and keep testing recovery.
Do not replace Hub verification with the control’s list of trusted test keys.

1. Alice publishes the base, the unrelated simulator, the release change and the installer.
   Her signed release record identifies the project, version, full Git commit and installer checksum.
   Each offer names the exact objects the keeper claims to hold.
   Publish the bytes before announcing a copy.
2. Bob fetches Alice’s records and source, checks the release and builds a self-contained bundle of its history.
   He publishes the bundle and installer through his own encrypted session, then his offer.
   Preserve Alice’s original signed record when republishing it.
   Check that Bob’s copy leaves out the simulator.
3. Carol fetches and republishes the original signed release record.
   Leave Bob’s offer for Carol to discover during restore.
   Carol must make no reads from any forge source chain during setup.
   Confirm she can obtain Bob’s route, key material and signing evidence while both teammates are still around.

## 3. Pull the plug

Stop Alice’s Hub and MinIO.
Stop Bob’s Hub and put both writers’ device homes out of reach.
Leave Bob’s MinIO running.
Start Carol’s forge in a fresh app directory with no Git objects, cached records, installer or copied bundle.
Keep her existing Manager and Hub state.
Use fixture values only to check results after the forge makes its choices.

1. Fetch Carol’s records from her storage.
   Locate release 1.1 by project and version.
   Discover Bob’s offer from teammate records without giving the restore code his name, store URL, bundle path or the expected commit.
   An unreachable peer must not prevent trying the remaining peers.
2. Fetch the advertised objects through Carol’s Hub.
   Verify the Git commit and its reachable history against the original fixture, run `git fsck` and compare the installer bytes and digest.
   Check that the unrelated simulator is absent.
3. Record which Hubs and endpoints served the restore.
   Attempted reads of Alice’s unavailable storage may fail.
   No successful read may depend on Alice or either writer’s device.
   Confirm that the forge payloads took the encrypted route.
   Keep provider diagnostics separate from the evidence Carol’s app can show.

## 4. Change one condition at a time

Run each case from a clean setup or an independent copy of the same pre-outage state.
Keep Carol’s forge cache empty at the start of every restore.

| Run | One change from the outage run | Question |
| --- | --- | --- |
| Storage outage | None. Alice remains a teammate. | Can Carol recover both items from the surviving accounts? |
| Removal | With Alice’s storage gone and Bob offline, Carol calls `TeamManager.remove_teammate` for Alice before restoring. | Can Carol still read Bob’s earlier copy and verify Alice’s earlier record under Carol’s updated view? |
| Missing installer | Bob offers and keeps only the source. | Can Carol identify the missing installer by name and still recover the exact source? |
| Copied ciphertext | Return Alice’s encrypted probe object when Carol requests Bob’s probe at the same path. | Does Carol’s Hub accept that object when she asks for Bob’s publication? |

For removal, record the Manager outcome, Carol’s view of membership and any sender key rotation.
Do not silently refresh Bob’s copy after the change.
This is Carol’s local removal decision.
It does not establish that Bob has integrated the removal or that all devices agree when Alice left.
The Hub’s historical verification path alone cannot date a signature relative to removal.

For the ciphertext control, use only disposable local fixture data.
Simulate the copy at the provider boundary by replaying the captured ciphertext in a test double for the MinIO response to Carol’s request for Bob’s object.
Keep the normal Hub decryption and publisher checks in place.
Use the probe prefix from step 1 through Carol’s normal peer route, with the same logical path, team and berth.
First confirm Carol can read it from Alice before the outage and can read a genuine Bob publication from Bob.
Record the actual refusal or success against the [Hub’s publication contract](../packages/small-sea-hub/spec.md#the-publication-claim).
Expect the Hub to reject the mismatched publisher.
A missing route or key leaves the publisher check inconclusive.
Keep this control out of the restore byte counts.

### Follow-up once the existing device works

Repeat with a replacement device linked to Carol **after** Bob stored 1.1.
Separate the device join from the restore.
Record which existing device had to be online to authorize the join and which history the replacement received.
Take that device offline before restoring.
Do not preload the new device with the old one’s sender keys or release files.
If the old device is already lost, record whether the join itself is possible as a separate question.
See the [linked-device bootstrap](../packages/small-sea-manager/spec.md#linked-device-team-bootstrap-into-an-existing-team) and [history-sharing notes](../Documentation/crypto/sharing-history.md).

## Hand back

Leave a command another teammate can run from the repository root, the driver and a dated results table.
Report each case as passed, failed or blocked, with the first failing operation and actual error.
Unexpected acceptance, mismatched content or a hidden dependency on a writer must fail the run.
Keep the control’s existing checks intact.

- Count provider bytes Carol reads for records and source separately.
  List Core and key delivery traffic separately from forge data.
  Compare with the [folder-based measurements](forge-restore-results.md#what-it-costs) and identify any setup costs excluded.
- For each case, write the strongest sentence Carol’s forge can support.
  Distinguish “Bob offered a copy”, “I recovered the source”, “I verified the installer” and “Alice published 1.1”.
- Recommend the smallest next change justified by a failed check.
  Leave production UI, automatic replication and changes to key distribution outside this experiment.
