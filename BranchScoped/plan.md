# When can Alice close her laptop?

Alice edits the garden plan at home and wants to use it on her phone at the garden.
Can she tell when the laptop has done its part, even if the phone is still offline?

**“Uploaded” meant the same thing on the laptop both times.**
On the first edit, the phone still needed two more steps from the newly linked laptop.
On the next edit, the phone could finish on its own.
Can we help Alice decide when to leave without interrupting her on every save?

For [issue 322](https://github.com/benjaminy/small-sea-collective/issues/322), build a two-device Files demo and try the same task with automatic and manual exchange.
Use a small team's private Git forge as a second design case.
It gives us a reason to ask when people want work to **stay put** even though both devices can exchange it.

## Next Files handoff — automatic sync for one folder

**First run complete on 2026-12-21.**
The [run sheet](files-auto-sync.md) has the command, the observations and the smallest change worth trying next.
The handoff as written follows.

**Implementation teammate, start here.**
Alice edits a file in an ordinary editor on her laptop.
The edit appears in a second directory representing her other computer.
She edits it there and the change comes back.
After starting the demo she never touches a sync control.

The [participant sessions](files-handoff-comparison.md) simulate scheduling, supply the edits and ask Alice to apply each update.
They leave two questions open.
Can Files notice an external save and carry it all the way into another checkout?
Can it stop safely when an automatic update would put someone’s work at risk?

### What Alice opts into

Treat outgoing and incoming changes as separate choices.
A team might suggest defaults and Alice might choose differently for each niche on each device.

| Folder | When I save | When a change arrives |
| --- | --- | --- |
| Personal notes | Send automatically | Apply automatically |
| Club accounts | Send automatically | Fetch for review |
| Newsletter draft | Wait for Send | Apply automatically when safe |
| Archive | Wait for Send | Wait for Fetch |

Build only the first row for this handoff.
Starting the demo opts in both disposable checkouts of one niche for this run.
Leave other folders and the existing manual commands alone.
Defer preferences, team defaults and the question of which teammates to follow.
The [forge](forge-positions.md) gives us a reason to keep these choices in Files.

### First working run

1. Add a separate runnable demo in this directory.
   Reuse the local MinIO setup, two installations, Hub clients, provider spy and teardown from the [handoff driver](files_handoff_driver.py).
   Use one participant’s two devices and the existing `plans` niche.
   Keep the participant sessions available for comparison.
2. Start with the ordinary second-edit case.
   During setup, complete a signed handoff from B to A and a reply from A to B.
   Check that each can read and verify the other’s work and both start from the same commit.
   Record which watcher and Manager steps setup drove explicitly.
   Print both checkout paths and tell the demonstrator that the directories are temporary and their contents will be shared automatically.
3. Run a real polling loop while the demonstrator edits files outside the demo.
   A single process can alternate between A and B.
   The current driver switches process-wide Files configuration and signer in `act_as`, so finish one device’s work before switching.
   Each device must discover work from its own checkout and through its Hub.
   Keep the other device’s paths, commit IDs and the provider spy out of scheduling decisions.
4. Use [local status and signed commits](../packages/ssc-files/ssc_files/files.py) and the [existing sync operations](../packages/ssc-files/ssc_files/sync.py).
   Poll for local edits, allow a save to settle, then commit locally with `files.publish` even if storage is unavailable.
   Use `push_via_hub` to send pending commits.
   Remember an upload still needs retrying even when the checkout is clean after the commit.
   Treat `NothingToPushError` as an ordinary outcome.
5. Poll for incoming changes with `fetch_self_via_hub`.
   For this first run, use `merge_self` to advance a clean checkout when its history can move straight to the verified incoming head.
   Check the registry as well as the niche.
   Leave the existing checkout and verification guards in place.
   Applying a remote edit must not start a cycle of new commits and uploads.
6. Show a short activity log per device with the local save, upload, fetch, application, retry or reason for pausing.
   Keep technical checks separate from claims Alice could see.
   An upload alone still cannot tell her that another computer opened the file.

Files owns the polling and integration decisions.
The Hub handles network traffic and signing services.
The Manager owns management decisions.
Keep setup and any simulated outages in the demo harness.
Files must never run the Hub watcher, push Core or read Core databases to make the demo pass.

### How to tell whether it works

Give another teammate one command to start the demo and these checks to repeat.
Use disposable data and local MinIO throughout.

| Try this | Check this |
| --- | --- |
| Edit `beds.txt` on B with an external editor, wait for A, then edit it on A. | Both directions work without a prompt. Compare the actual bytes and commit IDs after each transfer. |
| Leave both directories alone for several polls. | The heads stay put. Record idle provider traffic and the time from each save to the other checkout changing. |
| Withhold B’s storage access, save on B and restore access without touching the file again. | B commits locally. A gets that same commit after reconnect. Label any simulated outage and check the provider trace. |
| Keep both devices offline until each has committed a different edit to the same line, then reconnect. | Preserve both commits and show where to find them. Pause automatic integration and explain the choice that needs a person. |
| Stop the demo. | Both polling and the demo’s MinIO process stop. |

If a local edit appears during a fetch, leave the checkout alone until Files has saved that work.
If the histories diverge, keep the fetched head and pause before merging.
A later poll must never commit conflict markers or treat a failed verification as permission to apply a change.
A clean check alone cannot rule out an editor writing during checkout replacement.
Record that limit before trying this on anyone’s working files.

**Hand back** the runnable demo and a short run sheet here with observations for each check, the first place the existing APIs got in the way, and the smallest change worth trying next.
A reproducible failure with both versions preserved is a useful result.
Do not build a conflict editor, a production daemon or a new framework scheduler to finish this handoff.

### What to try after the first run

- Let two teammates edit different files offline.
  Can Files combine their work without asking them to intervene?
- Try simultaneous spreadsheet edits, deletion of a directory while someone adds a file, and an editor saving an old buffer over an incoming change.
  Where should Files pause, and what does a person need to recover either version?
- Put the laptop to sleep during upload and restart the process.
  Can Files rediscover unfinished work from disk?
- Repeat on a newly linked device without preparing the first handoff.
  Which steps still need someone to drive the Hub or Manager, and when can Alice close the laptop?

## First Files handoff complete — what we learned

The [terminal driver](files_handoff_driver.py) reuses the [signed Files micro test](../tests/test_files_two_device_capstone.py).
The [demo notes](files-handoff-demo.md) record three scripted runs and one interactive run against local MinIO on 2026-12-21.

| Where laptop B stopped on its first edit | What phone A observed |
| --- | --- |
| `upload` — Files uploaded the folder and registry | A fetched the registry, then the folder fetch failed with `Missing sender key`. |
| `watcher` — B's Hub also uploaded the sender key distribution for A | A's Hub collected the key, but Files refused the exact commit with `missing_authority`. |
| `core` — B's Manager also pushed the signing delegation in Core | A fetched, verified and applied the exact commit. |

Both failed fetches preserved A's folder refs and checkout.
After B completed its remaining steps, A retried and applied the original edit.
Alice never had to redo it.

**On the second edit, the Files upload alone sufficed in every run.**
A already had the key and delegation.
Neither device ran another watcher pass or exchanged Core for this edit.
This tells us what A could do with the same sender chain, signing key and recipient.
It leaves open how B could know that in advance, or what happens after rotation or when a new device joins.

The driver delayed B's first watcher pass with `b_watches_before_edit=False`.
The key can also go out before the first edit, so counting edits cannot tell Files when to show a warning.

Both Hubs stayed running so B could sign locally.
The driver simulated going offline by withholding storage operations.
The in-process Hub clients never started a background watch loop.
The provider spy saw no MinIO traffic during either commit and only A's Hub contacted MinIO while A fetched.
The micro test separately covers restarting B and putting its stores out of reach.

## Second Files handoff — implementation teammate

Extend [the driver](files_handoff_driver.py) and [its instructions](files-handoff-demo.md).
Give Alice two ways to do the same task in a terminal.
Find out whether choosing **Send** gives her a better idea of when she can leave, and whether **Continue on my phone** helps when exchange already runs automatically.

### 1. Give Alice a view of one device at a time

Show the plan she can edit now, a one-line status beside it and a **History** action.
Let her open the history before deciding whether to close the laptop or apply a change.
List this device's observations for this folder in order, including failed attempts and retries.
Start a new status for each local edit so yesterday's successful upload cannot describe today's change.

Keep the demonstrator's controls and diagnostics off Alice's screen.
For example, choose the stop before the session and print the technical trace afterwards.
Keep the trace available for checking commit IDs, errors, provider traffic and which simulated step ran.
In particular, `a_try_fetch` receives B's expected commit from the driver.
Only the demonstrator can use that comparison unless A independently learned which commit to expect.

Use these as draft messages to try with someone.

| What this device observed | Candidate wording |
| --- | --- |
| B committed the edit locally while offline | “Saved on this laptop. Waiting for a connection.” In manual mode, say “Saved on this laptop. Choose Send when online.” |
| B's Files upload succeeded | “Uploaded.” If Alice asks about the phone, try “I can’t tell yet whether your phone can open this edit.” |
| A shows its previous checkout before checking storage | “Showing the copy on this phone. Haven’t checked for changes this session.” |
| A tried to fetch the folder and failed | “Couldn’t open the update. You can still edit this copy.” Offer a retry and put the specific reason in History if Files knows it. |
| A fetched and verified the change | “Update ready to review. Your copy hasn’t changed.” |
| A applied the change | “Updated on this phone.” Show the new contents. |

In manual mode, remind Alice to choose **Send** once B reconnects.
Use the actual last check for this folder when one exists.
A registry fetch alone cannot establish that the folder is current.
If two stops look identical to Files, let Alice see the same message and record the missing evidence.
Keep the Hub's private records, Manager results and the other device's observations out of Files messages.
Files still uses the Hub for identity and storage and opens no Core database.

### 2. Change who starts the exchange

Keep one sequence of real operations for both modes.
Reuse `b_commit`, `b_step`, `a_try_fetch` and `a_apply`.
The driver controls connectivity, advances the Hub watcher and asks the Manager to push or integrate Core.
Label simulated scheduling and connectivity in the demo instructions and trace.

| Moment | Automatic | Manual |
| --- | --- | --- |
| Alice saves offline | Commit locally. | Commit locally. |
| B reconnects | Start the upload without a prompt. | Wait for **Send** before uploading. |
| A reconnects | Start the folder check automatically. | Keep showing the previous copy until Alice chooses **Fetch**. |
| B finishes after an early stop and A reconnects | Retry automatically. | Let Alice choose **Fetch** again. |
| A verifies the change | Wait for **Apply**. | Wait for **Apply**. |

Keep review the same in both modes so we can isolate the effect of automatic transfer.
Pause the demonstration before automatic work starts to collect predictions.
Resuming the demonstration should require no sync decision from Alice.

In automatic mode, let Alice choose **Continue on my phone** while the edit is pending.
Have the driver prioritize the next permitted step and show what Files knows about the handoff.
If offline, keep the edit queued until reconnect.
Respect the selected stop and keep the phone offline until its turn.
The action must never manufacture a receipt or announce readiness from the driver's knowledge.
Also run the whole exchange without this action.

### 3. Run the comparison

Use the same first-edit stop and second edit in both modes.
Start with `upload` so Alice sees the same laptop status precede two different outcomes.
Use `watcher` and `core` to check the wording against the other outcomes.
Keep the second edit's upload-only path with `refresh=False` on A.

1. After the offline save and again at the chosen stop, ask “If you close the laptop now, where is your edit safe? Can you use it at the garden? What still needs to happen?”
   Record the prediction before showing the phone or revealing any diagnostics.
2. Show A's previous copy before the folder check.
   Ask what Alice can edit and when the phone last checked the plan.
   Show a clearly simulated notification about another folder and ask again.
   Leave the plan's status and last check unchanged.
3. After an early failure, ask what Alice would try next.
   Let B finish its remaining steps, disconnect B and let A retry without another edit or Files upload.
   Pause before **Apply** and ask which copy Alice is editing.
4. Repeat the prediction on the second edit.
   Ask when Alice wanted an interruption, whether she opened History and what she expected **Send** or **Continue on my phone** to guarantee.

### 4. Verify and hand back

Keep the existing interactive diagnostic run and all three prompt-free commands working.
Use a separate mode selector for participant sessions so choosing a stop there still lets Alice interact.
From the repository root with local MinIO available, rerun these before handing back the comparison.

```sh
for stop in upload watcher core; do
  GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 .venv/bin/python BranchScoped/files_handoff_driver.py --stop "$stop" || break
done
```

- Check the outcomes above, including unchanged refs and checkout on failure, exact commits and contents after applying, provider traffic and MinIO teardown.
- Document how to replay both modes and choose each stop.
  Exercise both modes at all three stops, including the automatic path with and without **Continue on my phone**.
  Check that manual reconnect alone leaves the Files transfer pending.
- Save a short comparison in this directory.
  For each message, record the device, edit, intended reader, evidence and what could make it stale.
  Include the exact wording, the person's prediction, the outcome and any misunderstanding.
  Identify the smallest missing fact that would have changed a message.
- If no participant is available, hand back the runnable demo, the session script and clearly labeled implementer predictions.
  Leave the human comparison open until someone has tried both modes.

Defer a separate driver micro test while the interaction is changing.
Revisit adding the second edit to the existing micro test once the experiment settles.
Leave production scheduling, new framework APIs, rotation and new-device runs for later.

## Forge exploration — three walkthroughs

The [walkthrough](forge-review.md) follows Alice’s draft through Bob’s merge and Carol’s independent check.
The [second walkthrough](forge-positions.md) follows three developers for a week as their avatars move through the project history.
Try Wednesday’s screen with and without the comments to see whether people can tell a deliberate choice from a missed update.

One separate question for code is whether Bob can still fetch the exact revision he was asked to review after Alice replaces her branch tip and goes offline.
Cod Sync only moves a published branch forward, so it cannot carry that replacement directly.
The [embedding sketch](forge-embedding.md) puts the code repository inside a synced record, and its [first experiment](forge-embedding.md#first-experiment) tests the question with local stores.

The [local run](forge-embedding-results.md) recovered the original revision with Alice offline and her storage still available.

The [third walkthrough](forge-availability.md) takes Alice’s storage away too.
It asks who keeps a release available after she leaves and compares the proposed controls with Haxy, Radicle, Gitea and GitLab.
A [local run](forge-restore-results.md) restored a release from a teammate's copy, without the Hub or encryption.

**Forge restore.**
[Restore 1.1 through the Hub with local MinIO](forge-hub-restore.md).
Compare losing Alice’s storage with removing her from the team on Carol’s existing device.
Leave replacement-device setup for a separate run.
The [restore results](forge-hub-restore-results.md) also exposed a dependence on Carol, who invited both writers.

**Independent peers.**
[Can Alice and Bob keep working after Carol disappears?](forge-independent-peers.md)
Test automatic signed receipts in both directions and a new Manager change after Carol’s device and storage go away.
Compare losing her before and after she passes on both teammates’ Core updates.
The [first runs](forge-independent-peers-results.md) exposed an ordering problem that stopped Core changes.
Both invitees can now activate apps locally, but activation still does not travel through Core.

**History without the inviter.**
[Can teammates read history without relying on the inviter?](forge-history-handoff.md)
First test whether carrying a public prekey with each acceptance lets two new teammates read Core directly.
Then admit Bob after Alice has published and test whether a keeper can supply the history Bob needs to continue directly from Alice.
[Early keys](forge-early-keys-results.md): the two can read each other without Carol if their acceptances carry prekeys and their Hubs send keys before either first publishes Core.
[Late arrival](forge-late-join-results.md): Bob can continue from Alice once Carol has given him the exact history her next change builds on.
Bob already held all five signed events in Alice’s earlier Core but lacked the exact Git commit he needed.
The experimental Manager can now supply the missing commit from a parked copy.

### Recovering history and late keys

Both ran on 2026-12-22 with local MinIO.

1. [Can Bob clone without choosing a keeper?](forge-history-recovery.md)
   Discover the missing commit through Bob’s Hub, find a teammate’s copy and resume directly from Alice.
   Try the same recovery in the Manager with a parked Core head.
   [Results](forge-history-recovery-results.md): yes, for both the forge and Core, once a teammate has made Bob an offer.
2. [Can Alice publish before Bob’s key distribution gets through?](forge-delayed-delivery.md)
   Separate preparation, upload and collection.
   Try a failed upload and a restart before deciding whether publication needs to wait.
   [Results](forge-delayed-delivery-results.md): she can publish once her Hub has prepared the distribution.
   The watcher used to give up after a failed upload until Core changed or the Hub restarted; it now retries on its next round.
   The Hub now saves where each current recipient’s key must start before an encrypted team upload, even when the forge publishes before Core.
   The acceptance now carries the invitee's prekey, and the inviter's Core passes it on.
   With both, Alice and Bob keep reading each other's Core changes after Carol is gone, even if she never read either of their Cores.

### Next forge experiment

[Can one copy serve the team?](forge-reusable-copies.md)
Give Alice and Bob two possible keepers, Carol and Dave.
Start with an ordinary fresh publication from Alice and try one reusable snapshot before adding discovery or per-reader offers.
Measure who has to be online, how much they upload and where a person has to step in.

### Original handoff

Imagine a small team that wants private repositories, issues and reviews using storage it already has, without running a forge server.
Start with [Small Sea's independent histories](../architecture.md#no-team-server) and the [Radicle comparison](../Documentation/related-work.md#3-radicle).
Radicle gives us a precedent for distributed code review.
Small Sea leaves each participant free to choose which histories to integrate, so we need to say whose branch a merge changed.

Write a short walkthrough in [this directory](.) using paper screens or a transcript.
Use three people so we can see what a third teammate can infer.

1. Alice commits revision A and wants it on her other device.
   Can she do that without publishing it to the team?
   Identify what would keep it private and mark any missing capability.
2. Alice asks Bob to review A and closes her laptop.
   Bob discovers the request automatically, fetches A on demand and reviews it without changing his checkout.
3. Bob merges A into his local `main` while Alice is offline.
   Carol checks the request before and after Bob publishes his branch.
   What can each screen say about “merged”, and what would make Carol call Bob's branch the project's `main`?
4. Replay the review with Alice publishing revision B before Bob publishes his approval of A.
   Show which revision the approval covers and what still needs a decision.

For each step, give the exact words the app could show, the evidence available to that person and one thing they still cannot infer.
Include one issue comment that arrives automatically while source changes wait for explicit action.
This tests whether a single app can choose different schedules for discussion, publication, fetch and integration.

**Exploration complete when** the walkthrough identifies a Files assumption that breaks in the forge, or explains why the same evidence suffices.
Name one question worth testing in code, if any.
Defer choosing between adapting Gitea or GitLab and writing a new app.
If we need a working slice, limit it to publishing a branch, reviewing an exact revision and merging with the author offline.

## What can the framework tell an app?

For every message in either app, record which device knows it, which version and recipient it concerns, what evidence supports it and what could make it stale.

The hardest claim to test is “This laptop has uploaded everything your phone needs for this edit.”
Files can report “Uploaded” after `push_via_hub` succeeds.
Can the framework also connect that commit to the published keys covering its objects for this phone and the published delegation authorizing the signature?
For the next edit, ask what B can tell about whether the earlier uploads still cover this commit and this phone.
A successful second fetch tells us what worked in that run.
What could B already justify saying while A was offline?
Storage must still serve the objects and the phone must accept the evidence.
Only the phone can confirm what it fetched, verified, applied or opened.

One candidate for a small framework change is to let Files ask the Hub whether it uploaded a distribution for a particular sender chain and recipient device.
The [Hub watcher](../packages/small-sea-hub/small_sea_hub/server.py) records that upload in `redistribution_delivery` when storage reports success.
The record alone cannot tell B whether A collected the key.
Use the driver's observations to check whether B can connect the second edit's objects to the recorded chain and A's device key.
Keep the signing delegation check separate and leave the database private to the framework.

The [Manager](../packages/small-sea-manager/small_sea_manager/provisioning.py) rotates the sender key when it removes a teammate or learns of a removal during reconciliation.
An earlier upload for B's old chain or a different recipient would answer the wrong question.
Leave rotation and a newly added recipient as follow-up cases if the unchanged-chain run supports this idea.

Compare the laptop’s claim with “Bob published a branch containing A.”
What evidence can both apps use, and which conclusions depend on what the app means by “ready” or “merged”?

## Where to stop

Leave a repeatable Files demo, the forge walkthrough, examples of wording people understood or misread, and a short list of facts the apps needed but could not obtain.
Recommend the smallest useful framework change and show which message it would support.
Keep shared helpers optional.
Leave sync schedules, protocols and vocabulary to the apps, and defer redesigning key distribution.
