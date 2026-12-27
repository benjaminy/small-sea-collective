# Can I close this laptop yet?

**Built on 2026-12-25 for `ssc-files watch` and `ssc-files push`; see [what happened](#what-happened).**
Alice sets up her new laptop B, edits the garden plan and sees “Uploaded.”
She closes the lid.
Usually that is fine, because computer A can now [find the edit without B](files-missed-notifications.md).
Just after setup it may not be: B can still hold something that A needs before it can open or trust the edit.
Before this change only A's screen showed that, and Alice was looking at B.

## Ask what B still owes, not whether A is ready

Alice's question is whether B has done its part.
B can answer that from its own records, with no message from A.

| What B may still owe | Who sends it | How B knows it has gone |
| --- | --- | --- |
| Its permission to sign for Files | B's Manager, with the team's Core | The permission is in the last version of Core that the Manager knows is stored. |
| Its sender key, which opens its uploads | B's Hub | The Hub records each delivery to each device. |

Once both are stored, A can collect them whenever it likes, and B can stay shut.
Until then, A cannot use the edit however long it waits.

The other way is for A to send a receipt once it has applied an edit.
That would answer a different question, “does A have it?”
It needs A to be on, costs an upload for each edit, and tells anyone who can see the storage when Alice's computers are in use.
Leave it until someone needs that answer.

## What Alice sees

When B still needs its Manager after an upload, Alice sees the full instructions.

> Uploaded. (c7ca2d2c2631)\
> Don't shut this computer down yet. Your other computers can't use its uploads until it has sent them something more.\
> Open the Manager here, request a session for 'Garden', and leave it open.
> Review any pending team changes in the Manager.
> Until you decide what to share, your other computers may be unable to verify this upload.

If the Manager has done its part and the Hub has not, the instructions change.

> Leave this computer on. If this doesn't clear in a few minutes, turn on your other computers too.

On subsequent uploads while the advice is unchanged, Files adds a short reminder.

> Uploaded. (c9b4ba417902) Keep this computer on. Your other computers still need it.

When the Hub says B has done its part, Files waits for a successful exchange and checks for an open merge, unsaved files and unsent commits in the watched folder.
Only then does it say the following.

> Your other computers can now use this computer's uploads without it.

A person with one computer never sees any of it.
The last message still doesn't say that A has the edit.
If A's Manager is closed, A shows its own message, as it does now.

## How Files finds out

Files must not look at keys or permissions itself, so the Hub gives it an answer it can act on.
The reply of `POST /notifications/watch` has one more field:

```json
{ "marker": "…", "peers": {}, "own_count": 7, "keep_open": ["manager"] }
```

`keep_open` names what must keep running on this computer before the person's other devices can use what this app uploads: `"manager"`, `"hub"`, both or neither.
It counts toward the marker, so `ssc-files watch` hears when it changes and needs no timer.
`ssc-files push` asks once, after it has pushed.

- The Manager already records the last version of Core that it knows is stored.
  A provisioning function looks for the permission in the database as it was in that commit.
  After it publishes Core, the Manager tells the Hub.
- The Hub adds its own records of key deliveries to the person's other devices.
  A delivery now counts only once Core's upload count has risen, because otherwise no other Hub would collect the key.
  Working out the answer takes about 50 ms, so the Hub does it again only when one of the files it depends on changes.

The Files web page doesn't show the warning yet.

## Where this could mislead her

- **An old computer she no longer uses.**
  B cannot deliver a key to a device that has never published the means to receive one, so the warning would stay until she removes that device from the team.
  Naming the device in the message would help, but few devices have a label today, so the message doesn't try.
- **The computer that did the linking.**
  Linking gives B a copy of A's Core and A's sender key.
  A records which ones it gave, so it doesn't warn Alice about what B already has.
  If its key is replaced later, or it gets permission to sign for another app, it owes B those.
  Devices linked before we added that record may still see a needless warning, until A has sent both the usual way.
- **A replaced key.**
  When someone is removed from the team, B gets a new sender key and owes deliveries again.
  The warning should come back for a moment, and that is correct.
- **Teammates.**
  They depend on the same two things.
  Start with Alice's own computers, because `watch` syncs only those.
- **Wrong in the safe direction.**
  If the Hub can't tell, it should name the part it is unsure of.
  An extra minute with the lid open costs less than a lost afternoon.

## Can we make it rare?

B creates its permission the first time it uses Files, which is often after Alice has closed the Manager.
If the Manager created permissions for every app the team uses while it links B, they would leave with the same upload.
That would remove the most common cause, but not an app the team adds later.
The warning covers the remaining cases, and can show how often the gap still happens.

## What happened

**Each time B said it was done, we killed it at once, and A could always finish.**
We used the [two-computer harness](files_watch_run.py) with B freshly linked, two real Hubs and local MinIO.

| Trial | What B said | After B was killed |
| --- | --- | --- |
| B's Manager closed for the first edit, then opened | Warned once and named the Manager. | A had the edit 0.9 to 5.1 seconds later, in six runs. |
| B's sender key replaced, and its Hub unable to deliver the new one for a while | Warned, and said to leave the computer on. | A had the edit 0.9 and 5.3 seconds later, in two runs. |
| A edits just after linking B, with no Manager open | Only that A saved and uploaded. | We killed A right after its second upload. B had the edit 1.6 and 2.0 seconds later, in two runs. |
| Everything already sent | Only that it saved and uploaded. | |

In every run counted here, the killed computer was gone before the other had its last edit.
In one more key run A already had the edit when B was killed, so that run shows nothing about finishing alone.
While B was warning, A could not use the edit.
Two of the runs with the Manager used ntfy with polling off.
A micro test checks that a participant with one device gets no warning.

With polling off, the key trial never cleared, because the Hub retries a failed delivery only on a later polling pass.
B kept warning, which was right.

We repeated the Manager trial with a second edit while B still needed the Manager.
B showed the full instructions once and the short reminder with the second upload.
We stopped B at the all-clear and A applied the second edit 1.5 seconds later.
In a repeat of the replaced-key trial, A applied the edit 0.9 seconds after B stopped.
Each timing comes from one local run.

These runs don't show whether a person would understand the messages.
The [next session](files-lid-session.md) asks when they would leave.

```sh
.venv/bin/python Experiments/files_sync/files_watch_run.py --check warning
.venv/bin/python Experiments/files_sync/files_watch_run.py --check warning --ntfy
.venv/bin/python Experiments/files_sync/files_watch_run.py --check warning_key
.venv/bin/python Experiments/files_sync/files_watch_run.py --check linked_from
```
