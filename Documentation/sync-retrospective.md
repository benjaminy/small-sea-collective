# Can Alice save the file and leave?

[Issue 322](https://github.com/benjaminy/small-sea-collective/issues/322) · 2026-12-25

**For an ordinary edit, Alice could close the laptop as soon as Files said “Uploaded.”**
The garden computer already knew how to read and verify her changes.
On a newly linked laptop the same upload could leave the garden computer waiting indefinitely.
Files now warns Alice on the laptop when it still has something to send.
We have yet to see whether she notices in time.

## What worked

Alice can opt in by running `ssc-files watch TEAM FOLDER` on each computer.
While it runs she edits normally.
Files saves and uploads changes and applies incoming changes it can verify and merge.
It pauses for her to resolve overlapping edits.
An edit to a second, unwatched folder stayed local, though the shared registry can reveal the folder name.
Alice can still fetch, review and send changes manually.
The [forge exploration](forge-retrospective.md) gave us a good reason to keep that choice.
Bob may want to hear about a new revision immediately and finish reviewing the old one.

The [handoff demo](../Experiments/files_sync/files-handoff-demo.md) separated three questions.

| What Alice wants to know | What we observed |
| --- | --- |
| Is my edit in storage? | After the first upload the garden computer could fetch the registry but lacked the key to open the folder. |
| Can the laptop go to sleep? | After collecting the key the garden computer still refused the commit. Once the Manager also sent the laptop's signing permission, the garden computer could finish alone. On the next edit the upload sufficed. |
| Is the edit on the garden computer? | Only that computer could confirm it had applied the edit. We checked there. Files sends no receipt. |

The [sibling Core experiment](../Experiments/sibling_core_divergence/README.md) shows why the order also matters for teammates.
Bob's acceptance now carries the prekey Alice needs to send him a key.
When she admits him, her Hub leaves him [every key it has used](crypto/keys-for-kept-work.md), so he can open her older uploads too.
Until December 29, 2026, the Manager had to upload full history again for him.

The Hub now [tells Files](../Experiments/files_sync/files-uploaded-warning.md) whether the Hub or Manager still has work to do for Alice's other devices.
Files uses that answer to warn her after an upload and clear the warning when the work finishes.
It covers this app in this berth across her devices.
An unused device can prolong a warning, and an all-clear says nothing about a particular recipient's connectivity, conflicts or acceptance of a particular commit.

Timing alone was a poor guide.
Even the laptop's first fetch can create the signing permission.
In the [first-use reruns](../Experiments/files_sync/files-first-use.md), the edit reached the other computer in 48 seconds with both Managers open and 41 seconds with the laptop's Manager closed after setup.
We didn't measure when it sent the permission.
Closing it after setup couldn't reliably reproduce the problem.

## Two architectural questions to keep open

### How much Core should move for one edit?

Alice already linked the laptop.
Why should her other computer have to wait to verify a Files edit while she decides whether to send an invitation?
Her devices publish one Core history.
The [Manager](../packages/small-sea-manager/small_sea_manager/own_devices.py) compares database rows, distinguishes device facts from other changes and tracks which tables integration carries.
It can take the stored versions of the remaining tables when it can show that doing so preserves local changes.
That makes each schema change a question about sync policy.

The [micro tests](../tests/test_core_between_own_devices.py) already show that the Manager can take in an invitation without losing local keys and can refuse to combine incompatible decisions.
The harder question is whether these changes should travel together at all.
Could the Manager publish just the facts that follow from linking and signing while an invitation waits locally?
Or could it simply pause when both histories have changed and let the person decide?
Try a first signature while both computers have different pending invitations.
Check whether the other computer can verify the edit, whether both decisions survive and whether either was shared early.
Find out how often waiting actually blocks someone before adding more rules.

### How many ways do we need to hear about an edit?

Live ntfy messages shorten the wait.
Polling can recover a missed message and the sender can retry a failed announcement while it is awake.
But if the sender stored the edit and disappeared before raising the count, polling that unchanged count gave the receiver no reason to look for the edit.

Now the Hub changes its watch marker every five minutes even in silence.
Files and the Manager respond by checking storage.
In [local trials](../Experiments/files_sync/files-missed-notifications.md) with a ten-second interval, the receiver found the exact commit with the sender gone and the count still unchanged.
One idle check for one folder and one team cost six requests and about 20 KB per computer.
The interval sets no upper bound on delivery time.

Could we keep fast hints and occasional independent checks and drop some polling or retries?
Compare request counts and time to the last edit with each mechanism disabled in turn.
Include two senders reporting the same count and a missed announcement of a key delivery.
A folder check alone won't make a Hub collect a missing key.
[Tide Table](../packages/tide-table/tide_table/sync_agent.py) checks a teammate's storage only when their count changes, even if the marker changed.
Decide what the Hub promises before asking every app to handle those cases.

## Where we stop

Keep automatic exchange opt-in.
The [demos](../Experiments/files_sync/README.md) used local services and two simulated computers on one host.
We haven't tested a phone, real sleep, provider delays or anyone's understanding of the messages.
The warning runs used the command line.

The next useful evidence is [one person deciding when to leave](../Experiments/files_sync/files-lid-session.md).
Record the last message they saw, what they expected and what arrived with the laptop suspended.
If they miss the warning, change where it appears.
If they see it but can't act on it, examine the Manager step.
If they need proof that a particular edit arrived, revisit receipts.
Until then we have a working demo and no basis for choosing a default or a common sync interface for every app.
