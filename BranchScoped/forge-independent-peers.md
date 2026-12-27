# Can Alice and Bob keep working after Carol disappears?

Carol started the garden club’s team and invited Alice and Bob.
On Friday her laptop dies.
On Saturday the club loses access to her storage too.
Alice fixes the planting list, Bob reviews her change and the two of them keep working.
On Monday Bob turns on another app for the club.
Which of those things can Alice and Bob do without Carol?

The [restore run](forge-hub-restore-results.md) left us with two different answers to try to reconcile.
Once Carol passed on both teammates’ prekeys, storage routes and signing permissions, Bob could read Alice’s new forge records.
Yet each Manager failed to read the other teammate’s Core directly with `No skipped key for iteration 1`.
A later sender key did not open the first link in the chain.
We have yet to test whether that prevents a real change from reaching the other person.

**Deliver a runnable local experiment and a short dated account of where each direction first stops.**
Put `forge_independent_peers_experiment.py` and `forge-independent-peers-results.md` beside this file.
Keep production code unchanged.
A reproducible stop with a working control is a useful result.

## Separate the two times Carol might disappear

Reuse `Person`, `Traffic`, `Forge` and the three local MinIO servers in [the restore driver](forge_hub_restore_experiment.py).
Split its `set_up_team` at the steps below so both drivers can use the same setup.
Leave its checks for known failures in the restore driver.
Here we want to observe whether a direct read succeeds.
Keep the restore cases runnable.

1. Carol admits both teammates and pushes Core.
   Alice and Bob take that version, prepare their forge routes, open sessions, run their watchers and each push Core once.
   Check that both can identify the other by teammate ID.
   **Early cutoff** occurs before Carol collects their sender keys or takes either of those pushes.
2. For the **late cutoff**, let Carol collect the keys, take both Cores and push the combined result.
   Alice and Bob take it and run two rounds of their watchers.
   Cut Carol off here, before any direct Core retry or forge probe.
   Record which keys each Hub has at both cutoffs as harness observations.

Run each row with a fresh team.
Keep all three people members throughout.
Carol’s disappearance involves no removal, rotation or new device.

| Run | Last help from Carol | During the measurements |
| --- | --- | --- |
| Control | Late | Carol remains available. Try each direct read first, then explicitly relay through her Manager. |
| Early | Early | Carol’s device and storage are gone. Give Alice and Bob two watcher rounds of their own. |
| Laptop | Late | Stop driving Carol’s device. Leave her MinIO server up and record any reads or writes there. |
| Gone | Late | As in Laptop, also close Carol’s storage stack before generating any new work. |

Use the same device shutdown in all three outage runs.
Make Carol’s home inaccessible and drop the harness references to her clients as in `pull_the_plug`.
Keep the endpoint identity for the traffic log.
If an in-process Hub is simply never called, say so.
Mark the traffic log at cutoff and fail the run if Carol’s Hub acts afterwards.
Distinguish an attempted request to her storage from a successful one.
Only Gone can establish that the late setup works without even a readable copy of Carol’s Core.

## Make new work in both directions

1. After cutoff, Alice and Bob each create and publish a distinct signed note on their own forge chain before fetching the other’s.
   Include a fresh run ID and a small change to the planting list.
   Use a fresh chain prefix so an old pin cannot satisfy the check.
   Use the Hub’s peer list to find the other person.
2. Have each fetch the other’s chain, compare the exact commit and bytes, and check that the Hub returns `authorized` and the expected signer ID.
   A successful upload alone tells us nothing about the recipient.
   Record the failing operation and error separately in each direction.
   If one side fails, still try the other.
3. On each successful read, have the reader sign a reply naming the exact commit they read, append it on their own chain and publish again.
   Have the original author fetch and verify that reply.
   This is the evidence the forge would need to move a teammate’s icon.
   The reply acknowledges receipt and says nothing about agreement.
4. Repeat the note exchange on the same chains after the Core trial below, even if that trial failed.
   This distinguishes continued work in a familiar berth from learning about a new one.

Keep the test’s expected bytes and IDs outside the receiving forge.
Record which Hub contacted which store for each step, including watcher traffic.
If a watcher stops on Carol’s unreachable endpoint, record that separately and still try the explicit peer fetches.
Limit retries to two more watcher rounds and one retry per failed operation.
Report a bounded failure as such.

## Give the Managers something new to learn

Use an app activation as a small, visible change to Core.
It leaves the forge’s working storage route alone.

1. Choose two fresh app names, one for each writer.
   Check with `TeamManager.known_apps(TEAM)` that neither appears on either device.
   After cutoff each writer uses their Manager to register their own app locally, call `activate_app_for_team` and `push_team`.
   Confirm the writer sees the new name with source `registered`.
   Never register that name on the receiving device.
2. In **both** directions, call `fetch_teammate_core` and then, if it succeeds, `integrate_core_sources`.
   Record fetch and integration separately instead of relying on `Person.take_core_from`’s combined assertion.
   Query `known_apps` again.
   Count delivery only when the receiver now lists the other writer’s name with source `registered`.
   A grant, a successful no-op or the writer’s own local registration does not count.
3. In Control, after measuring both direct attempts, have Carol collect keys, take both updates, check both names and push her Core.
   Have Alice and Bob take it and check the same names again.
   If the control cannot carry the change, diagnose that first before attributing any failure to Carol’s absence.
   If direct delivery succeeds, preserve the trace showing how the reader got past the first link.

## What to hand back

Include the command for each run, a table with one row per run and direction, and the shortest trace that explains each distinct stop.
Show the first note, signed reply, direct Core fetch, integration, observed app name, second note and any use of Carol’s storage.
Keep relay results separate.
Use temporary homes and local services only, close the fixtures on failure and keep credentials and key material out of the report.
Use the existing signing harness and identify its shortcuts.
Only the Manager manages Core and only the Hub talks to storage.
Do not copy a key, route, database or Git object between homes to make a run pass.

Finish with what Alice could honestly see in the forge when Bob’s reply arrives but his new app does not.
If Early stalls before key exchange, identify the first missing input and whether admission could have carried it.
If Gone exchanges replies but cannot read fresh Core, identify the earliest unreadable link and propose one follow-up that changes when the peers exchange keys relative to that link.
Leave protocol changes, replacement devices and permanent relay roles for later.
