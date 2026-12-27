# Can Alice make her next update readable by everyone?

**The Core part is done.** [Results](forge-fresh-chain-results.md).
The forge comparison has not been run.

Bob has joined the garden club.
Carol's Core brings him Alice's signed records, but he still can't fetch Alice's next update directly.
[The last experiment](forge-reusable-copies-results.md#the-same-location-for-the-managers-core) got him unstuck by having Carol store another copy of Alice's history.

Try giving Alice one choice when she next publishes.

> **Include full history this time**
>
> Teammates who joined recently can catch up.
> This upload will be larger.

Can Bob click **Fetch** as usual, even if Carol and her storage have disappeared?
What will Dave, who already has most of that history, have to download?

## Change just one publication

Start a fresh **Cod Sync chain** at the usual location.
Keep the same Git history, sender key distribution rules, team, berth, writer and reader refs.
Alice's C3 is still a signed child of C2.
Only the way Alice sends it changes.

| What Alice publishes | Ordinary run | Fresh run |
| --- | --- | --- |
| C1, C2 before Bob joins | Ordinary updates | Same |
| C3 after Bob joins | Changes since C2, with a link back to C2 | Full history through C3, with no previous link |
| C4 | Changes since C3 | Changes since C3 |

Use the existing latest link so that everyone already knows where to look.
Leave the old archived links and bundles alone.
No numbered locations, separate offers, key changes or list of readers.
Keep sending and verifying all the original commits, including the founder's.
A new Git root made from today's files would answer a different question.

## Build the smallest working comparison

Put `forge_fresh_chain_experiment.py` and dated `forge-fresh-chain-results.md` in this directory.
Give commands for individual cases and the whole run.
Reuse the local MinIO servers, temporary homes, Hubs, traffic log and checks from [the Core driver](forge_core_copies_experiment.py).
Keep the old driver runnable as a control.
Use a fresh team per case.
All storage traffic goes through the Hub.
Only the Manager handles Core, membership and key distribution.

1. Follow `set_up` through Bob's admission and normal key exchange.
   Stop **before** Alice signs and publishes C3.
   Carol and Dave fetched C1, nobody fetched C2, and Bob has neither Git commit.
   Record which signed events Bob already received during admission.
2. Have Alice add the same kind of signed record to C3 in both runs.
   Set the publication choice for this push only.
   Check the uploaded link and bundle, including the bundle prerequisites.
   Record bytes, requests and the number of people who had to act.
3. Take Carol's computer and storage out of reach and close Alice's laptop, leaving Alice's storage up.
   Bob and Dave each run the ordinary `fetch_teammate_core` against Alice.
   Check the observed head, current ref and disposition separately.
   Fetch alone must leave their main and accepted team state alone.
   Integrate through the usual Manager operation and compare C2 and C3's record IDs, roles and anchor.
4. Bring Alice back for an ordinary C4.
   Check that it depends on C3 and sends only the increment.
   Have Bob and Dave fetch and integrate it directly.
   Check which older objects each reader requested.
   No keeper lookup, private transfer of Git objects or harness-supplied commit ID may help a reader.
5. Repeat the fresh run with Dave skipping C3 and returning only at C4.
   Can he get from C1 to C4 without downloading C2 separately?
   Measure the extra bytes he pays compared with ordinary incremental updates.

Two costs come from Cod Sync downloading the latest bundle on every fetch and before every publication, even when the commits are already there.
Measure both, because a large latest bundle makes them larger until the next ordinary publication:

- Dave fetches C3 a second time, with nothing new to get.
- Alice publishes C4, which first downloads the C3 bundle she uploaded herself.

Add a run in which Alice sends full history **every** time.
Alice's Core was only about 33 KB in the last experiment, so Core might not need the choice at all.
Publish more records in that run and in the ordinary one, to see how the uploads grow.

In the ordinary run expect Bob to stop at missing C2.
Check the actual reason and commit and preserve his existing refs.
The fresh run succeeds only if both readers verify the exact history and continue directly.
A refused signature, an outage and missing history are different outcomes.
Unexpected failures should fail the run.

## Where to try it

[CodSync.publish](../packages/cod-sync/cod_sync/protocol.py) already builds a full bundle for an empty store.
Try that bundle shape for **one strict fast-forward** in an occupied store.
Use `previous=None` on the new link and `predecessor_head=None` when creating its bundle.
Keep the real observation of C2, its ETag, and the existing conditional latest-link write and settlement logic.
The absence of a predecessor in the new link says nothing about whether the store was empty.
Keep ordinary verification, divergence handling and the Manager's publication marker intact.

Prefer a small explicit option for the experiment if it avoids duplicating the publisher.
Keep the default unchanged.
If package code changes, add focused Cod Sync micro tests for a full fast-forward followed by an increment and for a competing writer winning the conditional write.
A lost race must leave the winner intact.
Report whether the winning publication actually contains a full bundle.
Seeing the desired Git commit alone cannot establish that a newcomer can read it.

[The Manager](../packages/small-sea-manager/small_sea_manager/manager.py) skips a push when its local marker already matches main.
Cod Sync also skips a head the store already contains.
Start with a real new commit to keep those shortcuts out of the comparison.
As a separate check, try the choice **after** an ordinary C3 has already gone up, with nothing new to send.
Record what happens and whether waiting for C4 would be acceptable.
Do not manufacture an empty commit or clear the marker to make the button work.

## Decide what we can leave out

If Core works, repeat just the ordinary and fresh comparisons in the forge with the [2 MB photo](forge_reusable_copies_experiment.py).
Use the usual forge verifier, check the original bytes, and send a signed receipt for A4.
Show how much Dave downloads if he already had the photo.
Stop there if the cost rules this out for routine forge updates.

Return a table of upload and download bytes per person, requests, actions and exact results.
Separate the cost of catching up from the next ordinary exchange.
Compare with the existing relay and keeper results, marking any measurements taken before the envelope size change.
Show the shortest user transcript for success and for waiting on Alice.

Recommend when to do this, if ever.
Could Core include full history on the first change after an admission while a large forge waits for someone to ask?
If Alice never comes back, say what the team can still do with relayed records or a teammate's copy.
Leave automatic scheduling, cleanup of old objects, new cryptography and general copy discovery for a result that calls for them.
