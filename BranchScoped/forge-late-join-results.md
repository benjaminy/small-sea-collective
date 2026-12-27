# Bob arrives after Alice has published: results

*Run three times on 2026-12-22 with local MinIO, on branch `sync-ux-patterns`. All three gave the same table.*

This answers part 2 of [Can teammates read history without relying on the inviter?](forge-history-handoff.md)

**Bob cannot read Alice's old chain by himself, and cannot follow it either.**
He could open her newest publication, but it builds on one he cannot open, so his forge got nothing from that chain.

**If Carol first gives him an exact copy of the history that Alice's next change builds on, he can carry on without Carol.**
He then fetched two further changes straight from Alice and sent a signed receipt, with Carol's computer and storage gone.

**A copy that stops one step short did not help.**

**Core has the same problem, and the Manager has no way to hand over such a copy.**

## What Bob could read

To repeat all four runs side by side, in about half a minute, run this from the repository root:

    .venv/bin/python BranchScoped/forge_late_join_experiment.py

To repeat one, append its name: `empty`, `courier`, `partial` or `exact`.

Alice published A1 and A2 before Bob joined.
He got her sender key, and then she published A3 on the same chain.
Carol left before he asked for it.

| Run | What Bob had | A new chain from Alice | A3 | A4 | Receipt for A4 |
| --- | --- | --- | --- | --- | --- |
| Empty | Nothing | Yes | No | Not reached | Not reached |
| Courier | Nothing, but [his acceptance carried his prekey](forge-early-keys-results.md) | Yes | No | Not reached | Not reached |
| Partial | Carol's copy, up to A1 | Yes | No | Not reached | Not reached |
| Exact | Carol's copy, up to A2 | Yes | Yes | Yes | Yes |

The new chain is the control.
It shows that Bob had Alice's storage route, her key and the authority to check her signature.
What he lacked was history.

When A3 failed, one more watcher round and a second try did not help.
His forge still had no commit of Alice's on that chain, apart from Carol's copy, which was intact.

## Where the chain stopped

Bob's key for Alice opened messages from 9 onward.

**Empty, Courier and Partial** all read the same three objects:

    latest-link.yaml       message 11   opened: A3, which builds on A2
    B-….bundle             message 9    opened, but needs A2
    L-….yaml               message 7    No skipped key for iteration 7

Cod Sync looks for A2 in Bob's repository before it asks Alice for the older link.
In Partial he had A1 but not A2, so it still had to ask.

**Exact** read only two:

    latest-link.yaml       message 11   opened: A3, which builds on A2
    B-….bundle             message 9    opened and imported

A4 took two reads as well.

## What Carol's copy was

Carol published Alice's original commits as a chain of their own, under a new prefix in Carol's storage.
Bob fetched it into the repository that would receive Alice's chain, and recorded it under Carol's name, not Alice's.
The commit IDs, bytes and signatures were Alice's, and his Hub named Alice as the signer of each one.

So Carol supplied the bytes, but Bob did not have to trust her about who wrote them.
He did rely on her for how far the copy went.
Nothing told him that A2 was Alice's latest at the time.

## Core

Alice signed a new record after Bob joined and published Core.

| Question | Answer |
| --- | --- |
| Which head does her publication build on? | The Core she published before Bob joined |
| Did Bob have the signed Constitution events from that Core? | Yes, all 5 of 5, byte for byte |
| Did Bob's Manager have that commit? | No. It had 5 of the 9 commits behind it |
| Could his Manager fetch her Core? | No. It stopped at message 1, the older link |
| Did he get the new record? | No |
| Did Carol have the missing head? | Yes, parked as Alice's, outside Carol's own main history |

On a further run of all four cases, the driver read `core.db` from Alice’s last published commit before Bob joined.
Immediately after Bob took Carol’s Core, before his direct key exchange with Alice, it compared each event ID and its encoded bytes with Carol’s and Bob’s committed databases.
All five events were present in both, including their signatures.
The check allows additional events from Bob’s admission.
Bob still lacked four of the nine Git commits, including the predecessor Cod Sync needed.

We stopped there, because the Manager cannot offer Carol's parked copy.
`push_team` publishes only Carol's own main history, at one fixed place, and `fetch_teammate_core` reads only that place.
This is from reading the code, not from a failed call.

**The smallest thing to try next** is a pair of Manager operations.
One publishes a parked teammate head, whole, under its own prefix.
The other fetches such a copy into a ref that names both the teammate it came from and the teammate it is a copy of.
Checking and integrating it would stay as they are.
We have not tested whether Core then continues the way the forge did.

## Joining was easier than we expected

No run needed Carol to pass on Bob's Core.
Alice's Manager read it straight from Bob, then her Hub sent him her sender key.
This worked even without the extra prekey, because Carol's Core already carried Alice's prekey when Bob joined.
His Hub could send Alice his key before he first published.

So a newcomer whose teammates are settled can be read from the start.
The trouble is the other way round, with what those teammates published earlier.
Two people who join together have [the trouble in both directions](forge-early-keys-results.md).

## What the forge can tell Bob

| Sentence | Can the forge say so? |
| --- | --- |
| "Alice has older notes that you can't open" | Something close. It knows a chain is there and that fetching it failed, and the Hub now gives the reason as `published_before_sender_key` |
| "Carol has a copy up to A2, signed by Alice" | Yes, once he has fetched it |
| "That is everything Alice had written" | No |
| "You can now get Alice's changes without Carol" | Yes, once a fetch from Alice has worked |
| "Bob's device received A4" | Yes. The receipt was automatic, so it does not say that Bob read it |

**Who must keep what until then:** someone Bob can reach has to keep the exact head that Alice's first readable change builds on, or a later one.
They have to keep it until Bob has fetched it.
In these runs that was A2, and Carol.
Once Bob had A2, he needed nobody but Alice, as long as he kept it.

We have not tested a copy that is out of date because Alice published again before sending Bob her key.
From the way the chain is read, it should fail like Partial.

## What the harness did

The forge has no command to offer or take a copy; the driver called Cod Sync through each person's own Hub.
The driver chose A2 for Carol.
Only the harness inspected the message numbers and traced which storage each Hub asked.

## What Bob’s forge can discover

In a separate Empty run, Bob’s forge asked his own Hub for Alice’s latest link using [`PeerSmallSeaStore.get_latest_link`](../packages/cod-sync/cod_sync/store.py).
Before each attempt to fetch A3, `decode_link(data).previous.head` gave the exact ID of A2.
Both fetches then stopped at message 7.
The harness checked that ID against Alice’s history.

So Bob’s forge can identify the missing commit in this case.
It could ask who has that commit without asking Bob to choose a version.
The [Cod Sync fetch](../packages/cod-sync/cod_sync/protocol.py) already reads this link, but the error Bob’s forge gets does not include the missing commit ID.
If Alice publishes A4 before Bob looks, its predecessor is A3.
The forge may have to follow several readable links to find where Bob needs help.
If even the latest link is unreadable, this method gives him no ID.

## What to do next

[Have Bob’s forge find a copy and resume the fetch](forge-history-recovery.md).
Try the two Manager operations for Core separately.

Another possibility is for Alice to help Bob herself, by publishing her history again whole, or by sending him her older message keys.
Her device was online in every run.
That would not help if she were the one who had gone, and sending old keys would change what a newcomer is allowed to open, so it needs a decision first.
