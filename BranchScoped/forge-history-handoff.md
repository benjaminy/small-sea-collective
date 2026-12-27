# Can teammates read history without relying on the inviter?

Carol invites Alice and Bob to the garden club.
If they both join on Friday, can Carol close her laptop before either publishes?
If Alice has been working for a year before Bob joins, can he read her existing work and keep fetching from her after Carol leaves?

Give both questions equal weight.
The [previous run](forge-independent-peers-results.md) found that a device can read a new bundle and still fail to import it because it cannot open an older link.
Changing the order of the first few messages may help on Friday.
It cannot move Bob’s arrival a year earlier.
[The team’s intended audience](../architecture.md#security-under-radical-decentralization) includes newcomers for as much history as the team still shares.

Build two local experiments.
They can run independently.
Keep the [independent peers driver](forge_independent_peers_experiment.py) and [restore driver](forge_hub_restore_experiment.py) runnable as controls.
Use a fresh team per case, a separate temporary home, Hub and MinIO endpoint per person, and the existing traffic recorder.
Keep the drivers, any experimental helpers and dated results in this directory.
Use the Manager for admission and Core, the forge for its own repositories and the Hub for storage.
Do not change the default admission or publication protocol for these runs.

## 1. Can Alice and Bob exchange keys before their first Core push?

Deliver `forge_early_keys_experiment.py` and `forge-early-keys-results.md`.
Compare the current acceptance with one that also carries the accepting device’s signed public prekey bundle.
Do not add a fourth invitation message.

### Change one input

1. Split `admit_team` at invitation and first publication so the experiment can choose the order.
   Reuse [the existing courier](../packages/small-sea-manager/small_sea_manager/provisioning.py) as the model.
   `build_acceptance_courier_token` already carries a separately signed route beside the signed acceptance.
   In the experimental Manager code, send a separately signed public bundle the same way.
   Keep the acceptance’s signed bytes and record ID intact.
2. Use the accepting device’s team identity and existing prekey generation and signing routines.
   Keep the private material on that device.
   Check that the later admission-package import still leaves the device able to receive a distribution sent to the advertised bundle.
3. Let Carol finish normal admission first.
   Check the bundle against the accepted device, team and locally trusted key before merging it into her Core.
   Reuse `_verified_device_prekey_bundle` and `_merge_device_prekey_bundle` and commit through the Manager.
   Test a bundle from the wrong device and a damaged signature.
   Neither may install a usable bundle or replace a good one.
   A missing bundle should reproduce the old path.
4. Carol pushes her Core after both admissions.
   Alice and Bob take it, prepare their forge routes and sessions, and verify that each knows the other’s Core route.
   Record which **public** bundles each has.
   Neither invitee may have pushed Core yet.
   If the existing path already encrypted something earlier, log the first such operation.

### Compare these runs

| Case | What Carol has passed on when her home and storage disappear | First action by Alice and Bob |
| --- | --- | --- |
| Baseline | Both admissions with the usual courier | Use the original Early order |
| Before | Both admissions with the extra bundles | Run both watchers twice before either first Core push |
| After | The same as Before | Both push Core before either watcher runs |

In every case Carol goes away before she takes either invitee’s Core.
Run two watcher rounds after both pushes in Baseline and After.
Log any earlier watcher activity during provisioning.
If After has already sent a key, report the actual order and isolate that send before interpreting the comparison.

After each first push and the watcher rounds, let each Manager fetch and integrate the other’s first Core directly.
Check that each learns the forge route and can verify a fresh signed note.
Then use the existing driver’s two-way note, automatic receipt and second-note checks.
Between notes publish a fresh signed mode record per writer and check that its exact ID reaches the other Manager.
Record fetch and integration separately.
An app activation alone cannot measure this because even the relay control could not carry it.

For each direction, record the first Core message number, the earliest message covered by the received key, the first unreadable object if any and which Hub contacted which store.
If Before succeeds, identify the last step Carol had to perform.
If it stalls, distinguish missing prekey, undelivered sender key, unreadable history, missing route and missing signing authority.
Do not make Carol read both Cores to rescue a measurement.

## 2. Bob arrives after Alice has published

Deliver `forge_late_join_experiment.py` and `forge-late-join-results.md`.
Use normal admission first.
If experiment 1 is ready, repeat the unassisted case with its courier.
The key comparison is between a newcomer with and without a readable copy of the exact predecessor.

### Make history before Bob exists on the team

1. Carol activates the forge and admits Alice alone.
   Exchange keys, routes and signing permissions as in the restore setup.
   Alice publishes Core and a signed forge history with two successive heads, A1 and A2, on one chain.
   Carol fetches and verifies A2, including A1.
   Have her keep the exact Git history, with Alice’s signatures intact.
   Record the two head IDs, the file bytes and the Core head Alice published.
2. Only now invite Bob.
   Let Carol’s Manager share the admission, routes, prekeys and signing permissions it normally can.
   Have Alice learn of Bob and let their Hubs distribute current sender keys.
   If a relay is needed for this setup, log it and stop it before measuring independence.
   Check that Bob’s **forge** has neither A1 nor A2.
   Separately check which of Alice’s original Core commits Bob’s Manager already has after admission.
   Knowing the same signed events does not establish possession of the same Git commit.
3. Alice publishes A3 on the original chain after key exchange.
   Its immediate predecessor must be A2.
   Also publish a small note on a brand-new chain as a control for Bob’s route, key and verification authority.
   Have Bob fetch that fresh chain first.
   If it fails, diagnose setup before attributing anything to missing history.

### Give Bob different starting points

| Case | What Bob gets before fetching A3 from Alice | What it tests |
| --- | --- | --- |
| Empty | Nothing from a keeper | Can Bob read Alice’s old chain unaided? |
| Partial | Carol’s copy ending at A1 | Can he cross a missing intermediate link? |
| Exact | Carol’s copy ending at A2 | Can he continue from a verified predecessor? |

For Partial and Exact, have Carol publish the selected original head as a full Git history under a fresh storage prefix after Bob has her current key.
Use Cod Sync through her Hub.
Keep the old publication intact.
Bob fetches Carol’s copy through his Hub into the **same Git object database** that will receive A3, pinned under Carol’s own ref.
Keep the storage prefix separate from the repository path if necessary.
Do not set Alice’s ref or copy a Git directory.
Verify the original author, commit IDs and bytes.
In Partial assert A2 is still absent.
A new commit with identical files would not satisfy this test.

Now take Carol’s home and storage away in every case.
Fetch A3 directly from Alice.
[Cod Sync’s backward walk](../packages/cod-sync/cod_sync/protocol.py) checks for the predecessor commit locally before asking for the older link.
Record which objects Bob actually requests and whether his Hub can open them.
Check the exact A3 head, reachable history and signatures, and that refusal leaves Alice’s pin unchanged.
Preserve Carol’s verified copy on failure.
If A3 succeeds, have Alice publish A4 and Bob return a signed device receipt for A4 with Carol still absent.
This distinguishes a one-time restore from ongoing exchange.

### Repeat the decisive check for Core

Take the same measurements for a new signed Core record Alice publishes after Bob joins.
First try the ordinary Manager path without help.
Record the previous head named by Alice’s new publication and whether Bob already holds that exact commit.
If Bob needs it and Carol has it parked, test whether her Manager can supply a fresh full publication of that head through the Hub.
Keep it separate from Carol’s own main and Bob’s adopted authority anchor.
Bob must fetch into a separate source ref and use normal Manager verification and integration.
Then take Carol away and retry Alice directly with a second fresh signed record.

If the Manager cannot offer or import that history through its current interfaces, stop the Core variant at the first missing operation.
Name the smallest capability to try next.
A working forge variant alone does not establish that Core can do it.
Do not export a Core database to the forge, grant access to old private keys or silently make the keeper authoritative.

## Evidence to hand back

- Include commands, a table per direction or starting point, and the shortest trace that explains each result.
  Identify which observations only the harness could make.
  Keep keys, tokens and credentials out of logs.
- Mark each cutoff and fail if Carol’s Hub acts afterwards or her stopped store supplies data.
  Distinguish attempts from successful reads.
  Use bounded retries and close all MinIO fixtures on failure.
- Treat expected transport refusals as measurements.
  A wrong commit, wrong signer, changed bytes, failed assertion or unexpected exception fails the run.
  Preserve the failed homes for diagnosis.
- End with what the forge can tell Bob about older history, what he can fetch next without Carol and who must keep which copy until then.
  An automatic receipt confirms what a device received.
  A person can acknowledge or approve a change separately.
