# Can Bob clone without choosing a keeper?

Bob joins the garden club, chooses Alice’s planting notes and clicks **Clone**.
His forge can open her latest update, but it needs older work that predates his membership.
Can it find the missing history, check it and carry on without asking Bob who kept a copy?

[The late-join experiment](forge-late-join-results.md) succeeded when the driver told Carol to supply A2.
A separate probe showed that Bob could learn A2’s ID through his own Hub.
This time the harness must keep the answer to itself.
Try the forge first, then find out whether the Manager can do the same with Core.

## Build and run

Put `forge_history_recovery_experiment.py` and dated `forge-history-recovery-results.md` in this directory.
Provide a command for all cases and one for each case.
Reuse [LateJoin](forge_late_join_experiment.py), its fresh-chain control and the [Hub restore driver](forge_hub_restore_experiment.py).
Use separate temporary homes, Hubs and local MinIO servers.
Keep the existing drivers runnable.
Keep experimental helpers here and leave the default protocols unchanged.

### 1. Let the reader find the gap

1. Carol admits Alice, who publishes A1 and A2 before Bob joins.
   Have Carol keep what she actually fetched, with Alice’s original commit IDs and signatures.
   Bob joins, exchanges keys and verifies a fresh chain from Alice.
   Confirm he lacks A1 and A2 before supplying any copy.
2. Alice publishes A3 on top of A2.
   Let Bob choose Alice and the repository.
   Give his forge no expected commit, keeper ID, keeper prefix or filesystem path.
   Only the harness may use `run.heads` to judge the answer.
3. Try a normal fetch.
   In Bob’s forge use the same Hub session and [`PeerSmallSeaStore`](../packages/cod-sync/cod_sync/store.py) for Alice’s chain.
   Read `get_latest_link()` and use `decode_link` to inspect `previous.head`.
   Follow readable links while the predecessor is absent locally.
   If the next link cannot be opened, record the exact commit the last readable link requires.
   A3 names A2.
   If A4 is already latest, follow A4 to A3 before deciding what is missing.
4. Keep [Cod Sync](../packages/cod-sync/cod_sync/protocol.py) responsible for validation and advancing refs.
   Treat the discovered ID as a search hint.
   Bound the diagnostic walk and stop on a loop, inconsistent link or unexpected error.
   If the latest link itself cannot be opened, report that no predecessor was identified.
   Record redundant reads and whether the head changed between attempts.
   Identify where Cod Sync could expose the missing ID from its original walk if this works.

### 2. Let a keeper offer what it has

Use a small signed offer in the forge berth.
Start with the [restore experiment’s copy records](forge_hub_restore_experiment.py).
Each keeper offers the head it has pinned for Alice, under its own teammate ID.
Include the original writer and repository, the head and a way to fetch the copy.
Publish the complete history through the keeper’s Hub under a fresh prefix before advertising it.
Make the offer itself readable by Bob after key exchange.
A shared convention for locating offers is fine.
The harness must not tell Bob whose offer will work.

Bob asks his Hub for peers, checks the original offer signer against the keeper’s ID and looks for a copy covering the missing commit.
Fetch candidates into the same Git object database using separate keeper refs.
Check the required commit is reachable from the offered head and verify the original history through the Hub.
An offer alone proves neither point.
Never move Alice’s pin on the strength of a keeper’s claim.
Retry the ordinary fetch from Alice and verify her exact head, history, bytes and signer.
Record who supplied each part.

| Case | Setup | What to check |
| --- | --- | --- |
| Direct | After joining, Bob fetches Carol’s verified copy through A2 before looking at Alice’s chain | He fetches A3 without contacting keepers |
| Missing | No one offers a copy | Explain the gap, preserve the existing checkout and pins, and stop |
| Stale | Carol only fetched A1 | Her offer cannot satisfy A2, even if the files look similar |
| Recover | Carol kept A2 and publishes an offer after Bob joins | Bob discovers the offer, imports A2 and fetches A3 from Alice |
| Two links | Alice publishes A3 and A4 before Bob tries, Carol offers A2 | Bob identifies A2 despite A4 naming A3 |
| Interrupted | Carol’s store disappears after Bob reads the offer | Keep Bob’s work intact and let him retry when the copy is available again |

In Recover, stop driving Carol’s computer after she publishes the offer.
Leave her storage up until Bob gets the copy.
Then stop it too, before Bob retries Alice.
Have Alice publish one more change and verify a signed device receipt for that exact commit.
Check the traffic log at each cutoff.
As a negative control, repeat Recover with a mismatched offer signer or a copy missing the promised commit and require refusal.
Keep failed verification distinct from an unavailable store.

### 3. Try the same operation for Core

Use the late-join fixture in a fresh team.
Alice publishes Core before Bob joins and Carol parks her head.
After Bob joins, have Alice publish a fresh signed mode record.
Show that Bob has the older signed events, lacks the predecessor commit and cannot yet fetch the new record.
Do not use app activation as evidence of delivery.

Prototype two Manager operations beside the driver.
[TeamManager](../packages/small-sea-manager/small_sea_manager/manager.py) currently publishes its own main and fetches a peer’s main.

1. Carol selects Alice’s parked head from `list_core_source_heads` and offers a full publication through her Core session under a separate prefix.
   Use an isolated temporary ref or repository if publication requires a main branch.
   Leave Carol’s main, normal publication marker and Alice’s parked ref unchanged.
2. Bob’s Manager discovers and fetches the offer through his Hub.
   Park it under a ref identifying both keeper and original source.
   Use the normal Core history verifier.
   Check the predecessor is now present before retrying Alice directly.
   Receiving the copy alone must leave Bob’s main, adopted anchor and membership decisions unchanged.

Take Carol and her storage away.
Fetch Alice’s new Core through `fetch_teammate_core`, then run `integrate_core_sources` and check the exact new record ID.
Repeat with another signed record to establish continuing exchange.
If the Manager or Hub cannot perform a step, preserve the first refusal and name the smallest missing operation.
Do not pass Core through the forge, bypass verification or transplant a database or Git objects between homes.

## Report

Give commands, a table of missing IDs, offers tried, objects and bytes fetched per store, final pins and continued exchange.
Include a short transcript for successful Clone and for a missing copy.
Keep commit IDs in diagnostics.
Tell Bob what he can use now and whether he needs help.
Distinguish what the app learned from what only the harness observed.
Fail on wrong bytes, signer, history or unexpected exceptions.
Close all fixtures on failure and keep secrets out of traces.
