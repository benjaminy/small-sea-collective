# Alice and Bob without Carol: results

*Rerun on 2026-12-22 with local MinIO after fixing missing roles and checking signed receipts against the original notes.*

**Update, later the same day: the Manager now saves where each teammate's sender key must start before it publishes Core.**
With that change, in the Control, Laptop and Gone runs each Manager fetched the other's Core directly and got its new signed record.
The new app still does not arrive.

**Update: the acceptance now carries the invitee's prekey, and Early works too.**
Carol can disappear before she reads either Core, provided both have taken her Core after both admissions.
Each then fetched the other's Core directly and read the second note.
The first note still failed, because the reader learns where a teammate's forge stores its data from that teammate's Core, and had not fetched it yet.
The rest of this page describes the Manager before the change.

This answers [Can Alice and Bob keep working after Carol disappears?](forge-independent-peers.md)

**Once Carol has passed on both Cores, Alice and Bob can keep working in the forge without her computer or her storage.**
Their devices exchanged signed notes, automatic receipts and then a second round of notes.

**Neither Manager could fetch the other’s Core directly.**
A fresh signed record reached each Manager only when Carol relayed it.
We have yet to try a storage move or a new admission.

**When Carol disappeared before passing on their Cores, neither device could fetch the other’s notes or Core.**

**The new app was a poor test, because Carol cannot pass it on either.**
Both writers can now activate an app locally, but even Carol’s Manager never learns about it.

## What arrived

To repeat all four runs side by side, in about a minute, run this from the repository root:

    .venv/bin/python BranchScoped/forge_independent_peers_experiment.py

To repeat one, append its name: `control`, `early`, `laptop` or `gone`.

| Run | Direction | First note | Signed receipt | Direct Core fetch | Signed record seen | New app seen | Second note |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Control | Alice reads Bob | Yes | Yes | No | No | No | Yes |
| Control | Bob reads Alice | Yes | Yes | No | No | No | Yes |
| Early | Alice reads Bob | No | Not sent | No | No | No | No |
| Early | Bob reads Alice | No | Not sent | No | No | No | No |
| Laptop | Alice reads Bob | Yes | Yes | No | No | No | Yes |
| Laptop | Bob reads Alice | Yes | Yes | No | No | No | Yes |
| Gone | Alice reads Bob | Yes | Yes | No | No | No | Yes |
| Gone | Bob reads Alice | Yes | Yes | No | No | No | Yes |

Each receiving device signed a receipt naming the commit it fetched and verified.
The author’s device checked the signer and compared the receipt against the commit it originally published.
No direct Core fetch succeeded, so neither invitee reached direct integration.
The driver retried failed note and Core fetches once.
The first note and the Core fetch also got another watcher round before the retry; no retry helped.

After the direct attempts in the control, Carol relayed both Cores:

| Direction | Signed record arrived | New app arrived |
| --- | --- | --- |
| Alice learns from Bob, through Carol | Yes | No |
| Bob learns from Alice, through Carol | Yes | No |

The handoff asked only for the new app.
We added the signed record, in which each writer restates their own role in the forge, because integration copies those.
Without it, the control could not have shown that anything in Core arrives.

## Where each thing stopped

**Late cutoff: the third piece of Core cannot be opened.**
These are the objects Alice's Hub read from Bob's storage.
Each number counts the messages Bob's device had encrypted before that one.

    latest-link.yaml       message 11   opened
    B-….bundle             message 9    opened
    L-….yaml               message 1    No skipped key for iteration 1 (current iteration: 12)

Alice's key for Bob opens messages from 3 onward.
Bob's first Core took messages 0 to 2, before he could send her a key.
So Alice can open Bob's newest Core change, but a reader with none of the chain needs all of it.
Message 1 stops her first; message 0, the bundle it describes, would stop her next.
Bob's read of Alice's Core fails in the same place.

**Early cutoff: they lack a route to each other's forge and a key to look for one.**
Each stop leads to the next:

1. Alice's Hub has no storage route for Bob's forge (`PeerStorageUnknownError`).
   That route is in Bob's Core.
2. She knows where Bob's Core is, because it came with his acceptance, but she has no sender key for him (`PeerSenderKeyUnavailableError`).
3. Bob's Hub never sent her one, because it has no prekey for her.
4. Her prekey is in her own Core, which only Carol can open.

**So the first missing input is the prekey, and admission could probably have carried it.**
The acceptance already goes from the invitee to Carol, signed by the same device, and already brings the route to the invitee's Core.
Today a device publishes its prekey only after it imports Carol's admission package.

**New app: integration does not copy it.**
Turning on an app writes unsigned rows to the team database.
Integration takes signed Constitution events, storage announcements and prekeys.
Carol fetched and integrated both Cores without error, and her Manager still listed neither new app.

**The earlier invitee can now activate an app.**
In the original three runs Alice’s Manager refused with `Cannot activate app for teammate without Core berth role`.
It had integrated Bob’s signed role record through Carol but left his role missing from the table used by activation.
The Manager now fills missing roles for known berths when its authority view supports an unambiguous grant.
It leaves existing roles alone.
Both Managers activated their own app in all four scenarios on the rerun.

## Who used Carol's storage

| Run | Requests after the cutoff | Answered with data |
| --- | --- | --- |
| Early | 38 | 0 |
| Laptop | 38 | 34 |
| Gone | 34 | 0 |

All of these came from Alice's and Bob's watchers, checking for signals and for sender keys addressed to them.
No forge or direct Core read went there.
Carol's Hub made no storage calls after the cutoff in any outage run.

**A dead server makes the watcher slow.**
With the Hub's normal retries, Alice’s first watcher pass took 42.6 seconds in Early and 30.8 seconds in Gone, and 0.2 seconds when Carol's storage was up.
Each open session waits for its own retries, one after another.
Four runs shared the computer, so treat the times as rough.
The pass still finished and still read the other teammate's storage.
After that one pass the driver turns retries off, to keep the run short.

## What Alice could honestly see

Alice gets a receipt from Bob’s device, but her Manager never learns about his new app.

| Sentence | Can the forge say so? |
| --- | --- |
| "Bob’s device confirmed receipt" | Yes. The receipt names the exact commit, and the Hub attributes the signature to Bob |
| "Bob read your note" | No. His device sent the receipt automatically |
| "Bob agrees with your change" | No. Even a deliberate acknowledgement would leave agreement open |
| "You have everything Bob published in this forge" | No. She has what his storage served when she last looked |
| "You are up to date with the team" | No. Bob's Core has changes her Manager could not read, and the forge is not told |

The forge can move a device marker to the commit in the receipt.
Reserve Bob’s personal acknowledgement for an action he takes himself.
Show approval only when he explicitly approves the change.
Alice's Manager knows that it failed to read Bob's Core.
Until she hears that, a working forge could make her think that everything from Bob is getting through.

## What to do next

[Test earlier key exchange and a late arrival](forge-history-handoff.md).
The first experiment asks whether the invitees can read each other’s first Core publication if their acceptances already carry their public prekeys.
The second asks how Bob gets existing history when Alice published before he joined.

App activations still need a design decision.
Copying unsigned rows would let any teammate’s Core add apps.

## What the harness did

- It played each person's Manager, carried the invitation messages and ran each Hub's watcher by hand.
- It approved every session automatically, and exported each forge's signing key to a file for `ssh-keygen`.
- It wrote the signed role record through the Manager's provisioning code, because `TeamManager` has no working method for it.
- It read databases to report which prekeys, routes and message numbers each device held.
- Carol's Hub ran in the same process.
  "Her computer went away" means that her home was renamed and nothing called her Hub again.

It copied no key, route, database or Git object between homes.
It changed no production code.
It split the restore driver's setup in two so both drivers can use it, and all six restore cases still pass with the same number of checks.

We did not try a replacement computer, a removal or a third teammate who joins late.
