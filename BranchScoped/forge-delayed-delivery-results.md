# Publishing before Bob's key gets through: results

*Run four times on 2026-12-22 with local MinIO, on branch `sync-ux-patterns`. All four gave the same table.*

**Update, later the same day: the Hub now retries a failed upload on its next watcher round.**
With that change, a fifth run of all six cases gave the same table, except that Failed and Later work recovered on the first ordinary round.

**Update, later the same day: the Manager now saves where each teammate's sender key must start before it publishes Core.**
With both changes, a sixth run gave a working result in all six cases, including Late.
**Update, 2026-12-23.**
The [app-first run](forge-early-keys-results.md) exposed a gap before the first Core push.
The Hub now saves the start for current recipients before encrypting any team upload, including an app’s first note.
The original measurements below describe the code before these changes.

This answers [Can Alice publish before Bob's key distribution gets through?](forge-delayed-delivery.md)

**Alice may publish as soon as her Hub has prepared the distribution, even if the upload fails.**
Preparing it saves the message number that Bob's key must start from.
Every later attempt went back to that number, so Bob could read her first Core once an attempt got through.

**She may close her laptop, and expect Bob to proceed without her, once the upload has succeeded.**
Bob need not have collected it.

**If the upload fails, Bob waits for her next session, and today that session may not be enough.**
The Hub's watcher did not try again until Core changed or the Hub restarted.

**Publishing before anything is prepared for Bob cost him that Core and the one after it.**

## What happened

To repeat all six cases side by side, in about half a minute, run this from the repository root:

    .venv/bin/python BranchScoped/forge_delayed_delivery_experiment.py

To repeat one, append its name: `delivered`, `uncollected`, `failed`, `later-work`, `restart` or `late`.

Carol's computer and storage were gone before either invitee published.
Alice's first Core push took messages 0, 1 and 2 in every case.

| Case | Start saved before push | Uploaded before push | Collected before push | First thing Bob can't open | Ordinary retry | Forced retry | Her first Core | Afterwards |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Delivered | Message 0 | Yes | Yes | Nothing | Not needed | Not needed | Read | All worked |
| Uncollected | Message 0 | Yes | No | Nothing | Not needed | Not needed | Read while her computer was away | All worked |
| Failed | Message 0 | No | No | Nothing, after the forced retry | **None in two rounds** | Sent | Read after the forced retry | All worked |
| Later work | Message 0 | No | No | Nothing, after the retry | None in two rounds, then sent once her Manager took in Bob's Core | Not needed | Read | All worked |
| Restart | Message 0 | No | No | Nothing, after the retry | Sent on the first round | Not needed | Read | All worked |
| Late | None | No | No | The first bundle, message 0 | Sent, starting at message 3 | Not needed | Never read | Bob read nothing of hers |

"Afterwards" means that Bob integrated her next signed Core record by its exact ID, and read a signed forge note.
Alice then read his device's signed receipt, which named the commit he had fetched.
Bob's distribution to Alice went out normally in every case, and Alice read his Core, record and note in all six.

"Later work" is a case we added, because the watcher did not retry in Failed and we wanted to know what ordinary event would wake it.

In the failure cases, Bob tried to read Alice's Core while the upload was failing.
His Manager looked for the distribution, found none, set no pin and got no key.

## Preparing is not uploading

Here is Alice's device in the Failed case:

    before publishing Core   next message 0, keys kept for none,     start saved for Bob: 0, not marked delivered
    after publishing Core    next message 3, keys kept for 0, 1, 2,  start saved for Bob: 0, not marked delivered
    two watcher rounds       no attempt
    forced retry             next message 3, keys kept for 0, 1, 2,  start saved for Bob: 0, uploaded
    Bob                      his key opens from message 0

And in the Late case:

    after publishing Core    next message 3, keys kept for 0, 1, 2,  start saved for Bob: none
    first distribution       next message 3, keys kept for 0, 1, 2,  start saved for Bob: 3, uploaded
    Bob                      his key opens from message 3

Alice's device had the same old message keys in both.
Only the saved start differed.

The forced retry was the harness making the Hub reconcile once through its usual code.
It inserted no keys, changed no delivery records and did not reset the sender key.

## Why the watcher gave up

Each session's watcher remembers the version of the Core database it last handled.
[It records that version](../packages/small-sea-hub/small_sea_hub/server.py) even when an upload failed, so it sees nothing to do on the next round.
The database rightly said that the distribution was undelivered, but nothing looked.

Publishing Core did not wake it, because publishing did not change the database file.
Integrating Bob's Core did, and so did a restart, which forgets the remembered versions.

## What must survive a crash

- The saved start for Bob, in `redistribution_start`.
- Alice's sender key and the old message keys she kept, in `team_sender_key`.

Both are in the device's own database.
They were identical before and after we closed the Hub and opened it again on the same home.
We closed it in an orderly way, and did not kill it in the middle of a write.

## The smallest change

1. **Let a failed upload be retried.**
   *Done.*
   `_run_runtime_reconciliation_for_session` keeps a separate note that an upload failed, so a retry does not wake the app as a Core change would.
   A provider that stays down is asked on every round, once for each session, so this may want a delay between attempts.
2. **Have the Manager save the starts before it publishes.**
   *Done*, in `save_distribution_starts`.
   Before, the start was saved only if the watcher happened to run first.
   This is a local write and does not wait for the network.

**Publication then need not wait for an upload.**

Saving a start takes only the ID of the receiving device, not its prekey.
So the Manager also saves one for a teammate whose prekey has not arrived, and their key covers that publication when it does.
A Manager micro test checks this.
It would do nothing for someone who [joins later](forge-history-recovery-results.md).

## What the harness did

The upload failures were simulated.
The harness answered for the one path that carries Alice's sender key for Bob, with the Hub's ordinary unsuccessful result, and no request left for her storage.
It held the failure across all her sessions: five tried before she published, and none delivered a copy.
The rest of her storage worked throughout.

Each Manager kept one Core session, as the real one does after the PIN.
A test Manager normally opens a session for every call.
From the code, a new session also makes the watcher look at Core again, which would have hidden the missing retry.

One distribution was between 66,784 and 72,596 bytes, and crossed into storage once in each case.
Bob's Hub downloaded it four to eight times, because each of his sessions fetches it before checking whether another already has.
The harness had left some extra sessions open, so an ordinary device would download it fewer times.

## Not tested

- A real provider's failures, a partial upload, or a crash in the middle of one.
- Several devices for one person, or a membership change that replaces the sender key between the failure and the retry.
- How long Alice's device keeps old message keys once she has published a great deal.
