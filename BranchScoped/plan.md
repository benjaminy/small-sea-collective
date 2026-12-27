# Can Alice just save the file and leave?

**For [issue 322](https://github.com/benjaminy/small-sea-collective/issues/322), Files can now [find the last edit when its notification goes missing](#completed-handoff--find-the-last-edit-when-its-news-goes-missing).
B also [warns Alice while A can't use her edits without it](files-uploaded-warning.md).
Next, [prepare a session with someone who hasn't seen Files](#next-files-handoff).**
Alice saves in her usual editor.
When she opens the same folder on another computer, she expects her work to be there.
On a good day she never reaches for a sync control.
When something needs her attention, Files should tell her which work is waiting and what she can do.

Try automatic exchange as a candidate for the everyday default.
For this experiment Alice chooses it on each device.
Keep manual operation available for work she wants to send or review deliberately.

## When can Alice close her laptop?

Alice edits the garden plan at home and wants to use it on her phone at the garden.
Can she tell when the laptop has done its part, even if the phone is still offline?

**“Uploaded” meant the same thing on the laptop both times.**
On the first edit, the phone still needed two more steps from the newly linked laptop.
On the next edit, the phone could finish on its own.
Can we help Alice decide when to leave without interrupting her on every save?

We have two working Files demos.
The [handoff comparison](files-handoff-comparison.md) shows what Alice can see in automatic and manual modes.
The [automatic folder demo](files-auto-sync.md) moves real edits between checkouts and pauses on overlapping changes.
So far the comparison used scripted choices.
On 2026-12-23 we repeated the scripted `upload` stop.
The phone still lacked a sender key on the first edit and could apply the second edit after the upload alone.
We still don't know when a person would actually leave.

**The [forge exploration](forge-retrospective.md) is complete for now.**
It gave us a reason to separate receiving a change from applying it.
It also gave Files a way to notice when someone may need a fresh upload.
That readers marker cannot tell Alice whether her phone can use this edit.

## Next Files handoff

### Would Alice leave with the edit still on the laptop?

**The [facilitator script](files-lid-session.md) is ready and rehearsed.
A human still needs to recruit someone and run it.**
Start with one person who hasn't seen the warnings.
Give them a reason to leave, let them decide what to do and find out what they expect on the other computer.
The [two-computer runs](files-uploaded-warning.md#what-happened) tested what the machines could do.
We haven't seen whether a person notices the message, understands the next action or knows when to stop waiting.

Aim for about 15 minutes.
Hand back a script another teammate can run, a blank record sheet and notes from a rehearsal.
Leave recruiting and running the first participant session for a human.
Keep the current wording and behavior through the first session.

### What the participant sees

Use Alice's editor and the real `ssc-files watch Garden plans` output on laptop B.
A is the computer at the garden.
Hide A, the harness and the facilitator's notes until the participant decides to leave.
Use an ordinary terminal width, keep the scrollback and let the person choose whether to look at it.
Don't highlight a line, stop after “Uploaded” to ask a question or read a warning aloud.

Give the facilitator a short introduction along these lines.

> You're updating the planting plan at home.
> You need the new instructions on the computer at the garden, and you're leaving this laptop here.
> Finish the changes on this card and tell me when you're ready to go.
> Tell me what you'd like to do and I'll operate anything you don't want to drive yourself.

Explain that they can stop at any time and that we're trying out Files.
Use disposable data.
Keep “close the lid,” “warning,” “Manager,” and the intended failure out of the initial prompt.
If they ask what they should do, ask what they would do at home.
Record any help they need.

### Prepare two short tasks

Give each task different concrete changes to `plans/beds.txt`.
Write the task cards without the facilitator's labels below.
Make the final instruction easy to recognize on A.

| Facilitator's setup | What to watch for |
| --- | --- |
| An ordinary edit after both devices have exchanged everything they need. | Does Alice leave after the upload, wait for a message that never comes, or check A? |
| Several edits on a newly linked B with its Manager closed and its sender key already delivered. | Does Alice notice the instruction, know which computer to use, request a Garden session and recognize when B has finished? If she keeps editing, does the short reminder beside the last upload affect her decision? |

One warning task is enough for each person.
A second would mostly show what they learned from the first.
Give Alice the planting changes one at a time, with time for separate saves and uploads.
If she fixes the problem at once, let her.
Record that she never needed the reminder.
Don't manufacture a missed warning by withholding a requested action.

### Prepare the facilitator's controls

Use [the watcher harness](files_watch_run.py), which sets up a fresh pair for each task.

```sh
.venv/bin/python BranchScoped/files_watch_run.py --session ordinary
.venv/bin/python BranchScoped/files_watch_run.py --session warning
```

The facilitator can type `manager`, `close` and `open` to start B's Manager, close its lid and open it again.
Closing the lid suspends B's Hub, Manager and Files, so Alice can go home and open the laptop.
Use local ntfy and the ordinary intervals, so that the waits are close to real ones.
Keep the key replacement in `--check warning_key` as an optional debrief example.

Give exact steps to prepare, reset and clean up each task.
Opening the Manager once may permanently remove that condition for the pair.
Keep A's Manager connected and its watcher running.
On B, leave the Manager closed until Alice asks for it.
For the ordinary task, establish that an earlier edit reached A before starting.
Keep other team decisions out of the rehearsal data.

Run it live.
The [earlier session guide](files-handoff-demo.md#session-script) has useful neutral replies.
Its simulated controls and statuses differ from today's Files command.

### Record the decision before revealing A

When Alice says she's ready, ask “How are you leaving the laptop?”
The warning tells her to keep it on, so leaving it running may be the right decision.
Close B's lid only if she would.
Record whether A already had the last edit, could finish after B left or still needed B.
If the evidence is only a timeout, record the wait and leave the cause open.

Before revealing A, ask “What do you expect to find when you get there?” and “What made you decide?”
Record the final visible lines, actions, prompts, the person's own words and the observed outcome in separate columns.
Distinguish believing that A already has the edit from believing that A can collect it later.
After showing A, let the person try to recover before offering help, including going home to open the laptop.

Finish with the earliest moment their expectation differed from what happened.
Did they miss the line, misread it, struggle to act on it or need a fact Files couldn't tell them?
If their decision worked, record what helped.
Keep rehearsal results separate from participant observations.
Leave the [automatic versus manual comparison](#later--try-the-handoff-with-people) for another session.

## Completed handoff — find the last edit when its news goes missing

**Completed on 2026-12-25; see the [results](files-missed-notifications.md).**
Alice saves a change to the garden plan on laptop B.
Files says “Uploaded.”
She shuts the lid and leaves.
The change is in storage, but computer A never heard about it.
Can A find it on its own, and how much would that cost on days when Alice changes nothing?

Apps wait to be told of news, and polling is the backup for when that news goes missing.
The backup belongs in the Hub, where one can serve every app.

| What goes missing | What brings the edit to A |
| --- | --- |
| The ntfy message | A's Hub polls the upload count, every minute by default. |
| The count, while B stays on | B's Hub keeps trying to raise it. |
| The count, and B is gone | A's Hub tells waiting apps to look in storage every five minutes. |
| Core's count, for a newly linked B's permission to sign | The same look wakes A's Manager. |

The Hub's [wait call](../packages/small-sea-hub/spec.md#sync-notification-endpoints) changes its marker for the look, so neither Files nor the Manager has a timer of its own.
`SMALL_SEA_LOOK_INTERVAL` sets how often, and 0 turns it off.
A look costs about 6 requests for one folder and an open Manager.

Still open:

- We don't know whether a person understands [B's warning](files-uploaded-warning.md) or when they would close the lid.
- A Hub that stops forgets a count it had yet to raise.
- We have not measured a look with a long history, a large team or a real provider.

## Completed handoff — can Alice set this up herself?

**Both runs completed on 2026-12-24 and repeated on 2026-12-25.**
See the [instructions and results](files-first-use.md#rerun-on-2026-12-25).
The apps alone are enough, and `ssc-files fetch Garden --from-self` now shows Alice her folders' names on B.
Give someone two linked computers and a garden plan.
Can they get the first edit from the new laptop back to the original computer using only operations Alice can perform?
After that, can they leave both computers running and just edit files?

The [two-device run](files-watch-results.md) showed that two watchers, two Hubs and two connected Managers can do the work.
The [harness](files_watch_run.py) knew Alice's participant ID, wrote Files configuration and opened Manager sessions for her.
The following was the original assignment.

### Start at the same place twice

Use disposable directories, separate ports and local MinIO.
You may script the installation, link A and B to the same Alice and provision Garden, Files access and storage routes in advance.
Give both Managers working settings too, because `small-sea-manage serve` needs a participant ID and root folder before it shows a page.
Record exactly what this gives Alice, including which services are running.
Start with empty Files roots, no Files configuration or cached Files login and no folder on either device.
B must never have signed a Garden edit.
Keep a fresh starting point for the second run.

From here on use the shipped commands, web pages, documented settings and an editor.
A script may repeat those actions or collect timings.
Keep private observations separate from what Alice can see.
Don't inject a token, write application state, call Python helpers, run Git or trigger a background pass by hand.
Keep normal polling intervals and send all storage traffic through the Hubs.

### First run with the apps as they stand

1. Open the Manager on each computer and connect Garden.
   Set up Files and sign in on each.
   Record where Alice finds every required value.
   In particular, check how she tells Files its root, participant and Hub port.
   `ssc-files init ROOT PARTICIPANT` used to prepare storage without saving its settings, so `ssc-files login Garden` failed next.
   The Manager showed only the first 8 characters of the participant ID.
   Both fixes belong to this pass: `init` saves the settings, and the Manager shows the whole ID.
2. On A create `plans`, attach a directory, put a line in `beds.txt` and start `ssc-files watch Garden plans`.
   Leave another folder on manual sync and put a distinctive unsent change there.
   Record what Alice agrees to share, including who can read the upload.
3. On B try to find the folder using only information available there.
   If discovery fails, record that separately and let Alice read the name on A.
   With a known name the following sequence worked in the harness.
   Use B's own root, participant ID and empty destination directory.

   ```sh
   ssc-files fetch Garden plans --from-self
   ssc-files checkout ROOT PARTICIPANT Garden plans PATH
   ssc-files merge Garden plans --from-self
   ssc-files watch Garden plans
   ```

4. Confirm B has the original line.
   Edit it on B for the first time and leave both Managers alone.
   Record when B reports saving and uploading, any pause on A and when A's editor shows the exact change.
   Reply from A and confirm B receives it.
   Stop B's watcher, edit while it is stopped and restart it from another working directory.
   Check that A gets the edit and the manual folder's change stays local.

### Second run with B's Manager closed

We expected B's first edit to stall here.
In the latest run A could already verify B's edit with B's Manager closed.
The next experiment controls which counter update goes missing instead of relying on the timing of shutdown.
Find out what Alice sees and whether reopening the Manager is enough, and keep the run short.
Repeat from fresh state through B receiving the original line.
Close B's Manager before B's first edit, leaving its Hub and watcher running.
Save on B and wait through several normal rounds, recording elapsed time and both screens.
What would make Alice think she could shut the laptop?
Reopen the Manager and connect Garden through the UI.
Does the original edit arrive without another save, push or retry?
Record any intervention and distinguish a timeout from evidence that a required step cannot run.

### What to change and hand back

At the first step Alice cannot perform, capture the command or click, actual response and missing information.
Try the smallest change that lets her proceed through the responsible app.
Use instructions if the operation already exists.
For a code change add a focused micro test and repeat from fresh state.
If the next step needs a new management decision or framework capability, stop there and explain what Alice needs to do.
Keep identity linking, a permanent service, changes to defaults and new sync indicators out of this pass.

Write `BranchScoped/files-first-use.md` with copyable commands, clicks, prerequisites, timings, visible messages and results for both runs.
Omit secrets and explain how to obtain any machine-specific values.
Include teardown and the first place someone following the instructions still needs outside help.
The test of the handoff is whether a second person can repeat it without reading the harness.

## Completed handoff — put automatic sync in Files

The [results](files-watch-results.md) cover both halves.
Here is the original assignment.

Give Alice a way to turn on automatic sync for one existing folder on each of her two computers.
Let her use it for a while, interrupt it, and start it again.
Find out which parts of an ordinary day still force her to think about synchronization.

Start with a foreground command in the [Files CLI](../packages/ssc-files/ssc_files/cli.py).
For example, Alice could watch the garden plans with this command.

```sh
ssc-files watch TEAM plans
```

Run it independently on both devices, using the same configuration and overrides as `push`.
Starting the command opts this device into automatic saving, sending, fetching and applying for this checkout until Ctrl-C.
Stopping it leaves the folder, pending work and manual commands usable.
Starting Files normally, logging in or running the web app changes nothing about which folders sync.
Defer stored preferences, startup at login and a background service until we have used this version.

### What Alice is agreeing to

- Print the team, the resolved checkout path and what will happen before the first exchange.
  Include existing edits, pending commits, new files and deletions in the explanation.
  Use disposable folders and local MinIO for this first run.
- Sync this participant’s own history between devices.
  A push still publishes to team storage where teammates may read it.
  Explain that distinction at startup.
  Leave fetching and integrating other teammates’ histories manual.
- Keep other folders manual, including when the readers marker changes.
  [`push_via_hub`](../packages/ssc-files/ssc_files/sync.py) normally refreshes other previously uploaded folders too.
  Give the watcher a way to limit that push to the selected folder and the shared registry.
  Preserve normal manual push behavior and explain that the registry can reveal other folder names.
- Require an attached checkout and a valid Files session for that team and participant.
  Stop if the checkout disappears, is reassigned or points elsewhere.
  Never treat a missing directory as a request to delete its contents on the other computer.
- Pause if every file in the folder disappears at once.
  An unmounted drive can leave an empty directory behind, and Git reports that as every file deleted.
  Ask Alice to put the files back or commit the deletion herself.
- Leave editor scratch files, such as Vim's `.swp`, out of a watched folder's commits.
  The demo's harness already does this with a list of ignored names; move that list into Files.

### Do it in two halves

**First half: done on 2026-12-23.**
The [results](files-watch-results.md) have the commands, observations and limits.
The first edit on a newly linked laptop stalled because nothing published or collected Core.
The Manager now does both between a person's own computers while it is open and connected, and the edit arrives.
The original task follows.

Build the watch command and run it as two real processes.
Cover edits in both directions, the pauses for an emptied folder and for overlapping edits, a restart with unsent work, and a manual folder left alone.
Then try the first edit on a newly linked laptop.
We expect it to stall, because the phone needs a delegation that travels in Core and we have found nothing that publishes Core without a person asking the Manager to.
Learn that before polishing the rest, since it may decide what to build next.

**Second half.**
Cover an upload interrupted between folder and registry, an edit during a fetch, losing the Hub, a changed readers marker and idle traffic.
Until then, poll slowly enough that idle requests don't matter.
**Done on 2026-12-23; see the [results](files-watch-results.md#interruptions-and-changed-keys-2026-12-23).**
After a stop during a merge, Files now waits for a person to review and finish or abort it.
Two thirds of idle requests set up a bucket that already existed; the Hub now does that once.

### Move the working loop into the app

1. Start with [`AutoSync` in the demo](files_auto_sync_demo.py).
   Put the decisions for one device in [the Files package](../packages/ssc-files/ssc_files).
   Have the CLI and the old demo exercise the same code.
   Keep temporary homes, switching between A and B, injected signers, outage controls and provider measurements in the harness.
   A running Files process knows only its own checkout, local history and what its Hub tells it.
2. Poll and let a save settle before calling [`files.publish`](../packages/ssc-files/ssc_files/files.py) with the normal Files signer.
   This makes a signed local commit even when storage is down, provided the local Hub can sign.
   If the Hub itself is unavailable, leave the edit in the checkout and explain that Files has yet to commit it.
   Avoid a stream of commits while an editor writes or while a manual merge is in progress.
3. Use `fetch_self_via_hub` and `self_conflict_status` to compare the registry and folder with local history.
   Preserve parked heads and distinguish an absent head from a failed or refused read.
   Apply verified updates to a clean checkout with `merge_self(refuse_conflicts=True)`.
   If an edit arrived during the fetch, save it first and reconsider the incoming work.
   Send local advances and clean merges through the normal Hub push path.
4. On restart, work out what remains from durable local history, publication records and the store.
   A clean checkout can hold an unsent commit.
   The folder upload can also succeed before the registry upload fails.
   Check whether a changed readers marker calls for refreshing an unchanged publication.
   Avoid pushing every idle poll or repeating someone else’s publication.
5. Retry temporary storage failures without requiring another edit.
   If an upload loses a race, look again before deciding what to merge.
   Pause on conflicting edits, missing authority or a decision that needs a person.
   Preserve both histories and explain how to inspect them.
   Leave an in-progress manual merge alone and show how to resume after resolution.
   Never accept a signature on the user’s behalf.

Print a line when the state changes.
Useful examples include “Saved here. Waiting for a connection.”, “Uploaded.” and “Both computers edited beds.txt. Both versions are here.”
Keep commit IDs and provider traffic available for diagnostics.
Avoid “Ready on your phone” without evidence from the phone.
Check the [limits of the existing demo](files-auto-sync.md#limits) before drawing conclusions about editor races.

### Prove it works outside the demo

Start with the [two-device setup](../packages/ssc-files/Documentation/two-devices-one-participant.md) and an ordinary folder that both devices have already edited and verified.
Document every setup step that drove Core or key exchange by hand.
Give the next person repeatable commands to start two independent Files processes against their own Hubs, edit with an ordinary editor and shut everything down.
Use the real CLI, cached sessions and signing path for at least one end-to-end run.
The harness may start services and observe outcomes.
It must not make exchange decisions for either process.

| Try this | Evidence to bring back |
| --- | --- |
| Save on B, edit the result on A, then delete a test file. | Both directions work without a sync command. Check exact commits and bytes, time to arrival and absence of echo commits. |
| Stop B after a local commit while its storage is down. Restore storage and restart the command. | A gets that commit without another edit. Repeat after interrupting the push between folder and registry. |
| Leave another folder manual, then change the readers marker. | The watched folder refreshes when needed. No automatic commit, upload or checkout change in the manual folder. Check object paths as well as contents. |
| Edit different files offline, then edit the same line offline. | Compatible changes combine. Overlap preserves both versions without writing conflict markers. Show the manual resolution and restart. |
| Edit during a fetch, lose the local Hub, or detach the checkout. | Show which operations wait or stop and verify that local edits survive. |
| Empty the folder on one computer, then put the files back. | The watcher pauses without committing. The other computer keeps its files. Watching resumes once the files return. |
| Leave both computers alone, then stop the watchers. | Count requests and bytes per idle minute. Check that heads stay still and the commands exit cleanly. |

Before the second half, try the **first edit on a newly linked laptop** without the demo’s warm-up exchange.
Let the Hub and Manager do whatever they ordinarily do.
Record the first point where the handoff stalls, what each device says and what action gets it moving again.
A reproducible stall is a useful result.
Files must never drive the Hub watcher, open Core databases or push Core to make this pass.

**Hand back** the opt-in command, updated [Files spec](../packages/ssc-files/spec.md), focused micro tests and a short dated run sheet in BranchScoped.
Cover the decisions most likely to lose or share work unintentionally, including a dirty checkout during fetch, a restart with an unsent commit and a manual folder beside a watched one.
Include the commands, results, anything the harness simulated and the first moment Alice needed a sync control.
Recommend one change that would remove that interruption or explain why it should stay.
Leave a general framework scheduler, real-provider tuning and changing the default out of this handoff.

## Later — try the handoff with people

Use what happened in the actual app to choose the moment worth testing with people.
The original comparison is available for isolating the laptop decision.

**Run the existing comparison with people before adding another status or control.**
Give one person automatic exchange and another manual exchange.
Use the [facilitator script](files-handoff-demo.md#session-script) with local MinIO and the `upload` stop.
Keep the phone out of sight while the person decides what to do on the laptop.
If the same person tries both, record the order and treat the second run as practice with the failure already known.

| Moment | What to record before showing the outcome |
| --- | --- |
| Back online with a local edit | Does the person expect the laptop to send it? What do they do next? |
| First “Uploaded” | Would they close the laptop? What do they expect to find on the phone? |
| The phone cannot open the update | Which device do they turn to? Can they find a way to recover without a hint? |
| Second “Uploaded” | Has their prediction changed? What evidence did they use? |

Keep the person's words separate from what the driver observed.
Record any use of **History** or **Continue on my phone** and whether it changed the decision.
If they leave before sending, preserve that outcome.
Do not coach them into the planned failure.

Append the observations to [the comparison](files-handoff-comparison.md).
Pick one moment where a prediction mattered.
If wording alone might help, try it on paper first.
If people need a fact the laptop lacks, identify the device that could supply it and test the smallest useful claim against the [evidence below](#what-can-the-framework-tell-an-app).
If people can already make the decision, leave the controls alone.

Keep one separate follow-up for automatic exchange.
When one computer pauses on a conflict, can the person using the other computer tell that help is needed?
The [automatic run](files-auto-sync.md#the-smallest-change-worth-trying-next) explains how to reproduce that problem.

## Completed Files demo — automatic sync for one folder

**First run complete on 2026-12-21.**
The [run sheet](files-auto-sync.md) has the command, the observations and the smallest change worth trying next.
The handoff as written follows.

**Original task.**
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

## Completed Files demo — automatic and manual handoff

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

## Forge exploration — closed

Read the [retrospective](forge-retrospective.md) for the conclusions and limits.
The walkthroughs and handoffs below record how we got there.
There is no further forge implementation scheduled.

### Three walkthroughs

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

### Shared copies and full publications

[Can one copy serve the team?](forge-reusable-copies.md)
Give Alice and Bob two possible keepers, Carol and Dave.
Start with an ordinary fresh publication from Alice and try one reusable snapshot before adding discovery or per-reader offers.
Measure who has to be online, how much they upload and where a person has to step in.
[Results](forge-reusable-copies-results.md): one copy serves everyone on the team when it is made, but not the next person to join.
After someone joins, any teammate who has the older work can share it with one click.
The per-reader copies and signed offers can go, and the copy's location should not contain the commit ID.
The same location [works for the Manager's Core](forge-reusable-copies-results.md#the-same-location-for-the-managers-core), with a different check on who signed.
A teammate's own Core already relays the signed records.
The copy let Bob fetch future updates directly from Alice.
When a newer bad copy hid a good one, Carol had to share again for ordinary lookup to succeed.

[Can Alice make her next update readable by everyone?](forge-fresh-chain.md)
Try one full publication at Alice's usual location, then resume incremental updates.
Measure what Bob gains and how much extra Dave downloads before deciding whether to keep the copy search.
[Results for Core](forge-fresh-chain-results.md): yes, with an ordinary fetch and no help from a teammate, for about 24 KB more upload.
The Manager now does this by itself the first time it publishes after someone joins, or after its sender key is replaced.
Alice has to come back with something new to publish, so a copy is still the way out if she never does.
The forge comparison with the 2 MB photo has not been run.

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

A signed device receipt could tell Alice that her phone fetched the edit after it came online.
It would arrive too late to help her leave while the phone was offline.
Test whether the laptop can say something useful about its own remaining work in that case.

## Where to stop

Stop this handoff once a second facilitator has enough information to run the two tasks and record the decision without coaching.
Keep both demos runnable.
Use the results to decide what still stands in the way of making automatic sync the default.
The participant comparison can follow separately.
Identify any claim the app still cannot justify.
Leave scheduling and wording to the app, and defer a new framework API until we know which decision it would help someone make.
