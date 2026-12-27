# Can Alice publish before Bob’s key distribution gets through?

Alice and Bob have just joined.
Alice can upload Core, but the upload carrying her sender key for Bob fails.
Can she publish now, close her laptop and let her Hub finish the handoff when she comes back?
What can Bob read while she is away?

[Before and After](forge-early-keys-results.md) changed three things together.
Alice’s Hub prepared a distribution, uploaded it and Bob’s Hub collected it either before or after the first Core push.
Find the earliest step Alice actually needs to complete before publishing.
A device that has yet to join is a [different experiment](forge-history-recovery.md).

## Build one local driver

Put `forge_delayed_delivery_experiment.py` and dated `forge-delayed-delivery-results.md` in this directory.
Give a command for the whole matrix and for each case.
Reuse [the early-key driver](forge_early_keys_experiment.py) with fresh homes, Hubs and MinIO endpoints per case.
Keep the current drivers runnable and production behavior unchanged.

Carol admits both invitees with the experimental prekey courier.
Both take Carol’s Core, set up forge sessions and learn each other’s Core route and public prekey.
Remove Carol’s computer and storage before either invitee publishes.
Run Bob’s watcher first so he can upload his distribution for Alice before she sends anything to him.
Have Bob publish his first Core after that upload.
Keep his distribution to Alice working normally as a control.
Vary only Alice’s distribution to Bob.
Use one device per person and keep the sender chain and membership unchanged.

## What the existing code suggests

- [Manager provisioning](../packages/small-sea-manager/small_sea_manager/provisioning.py) calls `_distribution_start` inside `redistribute_sender_key` after finding a usable prekey.
  It saves the earliest iteration for this team, sending device, sender chain and receiving device before any upload.
  A later attempt can include retained message keys from that point.
- [The Hub’s encrypted upload](../packages/small-sea-hub/small_sea_hub/crypto.py) retains message keys as the writer advances.
  Check which iteration numbers remain available.
  Keep the keys themselves out of the report.
- [The Hub watcher](../packages/small-sea-hub/small_sea_hub/server.py) calls `reconcile_runtime_state` and uploads the resulting artifacts.
  It records delivery on successful upload.
  That says nothing about whether Bob collected it.
  The watcher also records the Core database revision it saw.
  A failed upload might leave no reason for the next watcher pass to try again.

These are separate questions.
Can a newly prepared distribution still cover the first messages?
Will the ordinary watcher actually send it?

## Control the order

Use the harness to intercept only Alice’s `upload_runtime_artifact` for the path returned by `runtime_redistribution_artifact_path` for Bob’s device and Alice’s device.
For the failure cases return the ordinary unsuccessful upload result before any provider write.
Leave the rest of Alice’s storage reachable.
Hold the failure across all her sessions until the specified release point.
Count attempts and check that no other session delivered a copy.
Do not save the original payload for replay.

| Case | Before Alice’s first push | After that push |
| --- | --- | --- |
| Delivered | Prepare, upload and let Bob collect | Verify the working control |
| Uncollected | Prepare and upload successfully, keep Bob’s watcher and fetches idle | Let Bob collect while Alice’s computer is unavailable but her store remains up |
| Failed | Prepare and fail the upload to Bob | Restore upload access and run ordinary watcher passes without a restart |
| Restart | Prepare and fail the same upload | Close Alice’s Hub and reopen it on the same home before allowing another attempt |
| Late | Do not prepare a distribution to Bob | First prepare, upload and collect after publication |

1. Before Alice’s first push, record Alice’s next message number, the saved start for Bob if any, whether an upload succeeded and whether Bob actually has Alice’s key.
   Read these observations from the devices and traffic log independently of the case name.
   Verify that no earlier encrypted app write has advanced the chain.
   If Bob already collected a key in a delayed case, stop and fix the setup.
2. Have Alice push Core once while the chosen condition still holds.
   Record her published head and the iterations for its bundle, link and latest link.
   In Failed and Restart let Bob try a direct Core fetch while the artifact is still unavailable.
   Check his pin and whether he obtained a key during that attempt.
   A fetch may itself try to collect a missing distribution.
3. Release the failure.
   In Restart use the [two-device fixture’s Hub restart](../tests/test_files_two_device_capstone.py) and reconnect the Manager and forge to the new client.
   Preserve the original databases and sessions.
   Check the saved start before the restarted watcher runs.
   In Uncollected keep Alice’s device out of reach through Bob’s first fetch, then bring it back for the follow-up.
4. Allow two normal watcher rounds without unrelated Core edits.
   Record preparation attempts, upload outcomes, receipt and the earliest message Bob can now open.
   Retry the original Core fetch without having Alice republish.
   Record fetch and integration separately and check the exact original head and Alice’s forge route.
5. If no retry occurs, preserve that result.
   As a separate diagnostic, run one explicit reconciliation through the same provisioning and Hub upload path, then let Bob collect and retry.
   Require a newly generated distribution from the advanced sender state.
   Record whether it included the earlier iterations and which step triggered delivery.
   Do not count a forced retry as automatic recovery.
   Never edit delivery rows, insert keys or reset the sender chain to make it work.
6. Once Bob can read the first Core, have Alice publish a second Core change with a fresh signed mode record.
   Verify its exact ID after integration.
   Exchange a signed forge note and a device receipt naming the fetched commit.
   Check the reverse direction too and confirm Carol never acted or supplied any bytes.

If the watcher succeeds only after a restart, compare the per-session revision and delivery records before proposing a retry change.
If a fresh distribution arrives but Bob still cannot open the first Core, identify the first missing iteration and whether Alice retained it.
A device without a usable prekey may have no recorded start.
Leave that condition explicit in the conclusion.

## Hand back the decision

Give one row per case with preparation start, upload before push, receipt before push, first unreadable object, natural retry, forced retry, original Core result and follow-up.
Show a short trace of the first case that distinguishes preparing from uploading.
Include how many distribution bytes crossed storage and which failures were simulated.
Fail on bad signatures, wrong commits, unexpected exceptions or accidental early delivery.
Close fixtures on failure and never print tokens, payloads or key material.

Answer separately when Alice may publish, when she may close the laptop **and expect Bob to proceed without her**, and what depends on her next session.
Recommend the smallest change supported by the evidence.
If preparation alone suffices for eventual recovery, say what must survive a crash and what wakes the retry.
Do not build a new publication gate or retry policy in this experiment.
