# Cloning without choosing a keeper: results

*Rerun on 2026-12-23 with local MinIO after adding the unreadable latest bundle case and simplifying Core copies.*

This answers [Can Bob clone without choosing a keeper?](forge-history-recovery.md)

**Yes. Bob's forge worked out which commit it lacked, found Carol's copy, checked it and finished the clone.**
Bob chose Alice and the repository, and nothing else.
He then fetched Alice's next change with Carol's computer and storage gone, and Alice read his signed receipt for it.

**The Manager can do the same with Core**, using two operations we wrote beside the driver.
The Hub needed no change.

**When no good copy was on offer, Bob's own work and his pins stayed as they were**, and his forge could say why it stopped.

## What happened

To repeat all ten cases side by side, run this from the repository root:

    .venv/bin/python BranchScoped/forge_history_recovery_experiment.py

To repeat one, append its name: `direct`, `missing`, `stale`, `recover`, `latest-bundle`, `two-links`, `interrupted`, `wrong-signer`, `short-copy` or `core`.

Alice published A1 and A2 before Bob joined, and A3 on top of them afterwards.
In Two links she also published A4 before Bob tried.

| Case | Missing commit found | Offers tried | From Carol's storage | From Alice's storage | Bob's pin for Alice | Next change |
| --- | --- | --- | --- | --- | --- | --- |
| Direct | Not needed | Carol: taken | 4 objects, 8 KB | 2 objects, 4 KB | A3 | A4, and a receipt |
| Missing | A2 | Carol: no offer | Nothing | 3 objects, 5 KB | Not set | |
| Stale | A2 | Carol: copy too short | 4 objects, 7 KB | 3 objects, 5 KB | Not set | |
| Recover | A2 | Carol: taken | 4 objects, 8 KB | 5 objects, 9 KB | A3 | A4, and a receipt |
| Latest bundle | A3 | Carol: taken | 4 objects, 9 KB | 1 object, 1 KB | Not set | A4, and a receipt |
| Two links | A2, after two links | Carol: taken | 4 objects, 8 KB | 9 objects, 17 KB | A4 | A5, and a receipt |
| Interrupted | A2 | Carol: unreachable, then taken | 6 objects, 12 KB | 8 objects, 14 KB | A3 | A4, and a receipt |
| Wrong signer | A2 | Carol: refused, she did not sign the offer | 2 objects, 4 KB | 3 objects, 5 KB | Not set | |
| Short copy | A2 | Carol: refused, copy ends before the promised head | 8 objects, 16 KB | 3 objects, 5 KB | Not set | |
| Core | Alice's earlier Core | Carol: taken | 2 objects, 33 KB | 5 objects, 35 KB | Alice's new Core | Her next signed record |

The harness compared everything Bob accepted with Alice's originals: commit IDs, file bytes and signer.
In Direct, his forge fetched A3 without asking any keeper.
In Latest bundle, the harness simulated a refusal before Bob downloaded Alice’s A3 bundle.
He could open and reopen Carol’s verified A3 without advancing his pin for Alice.
He fetched A4 directly from Alice once she published it.
In Recover, Carol's computer went away once she had published her offer, and her storage stopped as soon as Bob had the copy, before he asked Alice again.

## What Bob sees

When it works:

> Getting Alice's planting notes...
>
> This computer can’t open some of Alice’s work. Looking for another copy…
>
> Verified a copy from Carol. Asking Alice for the rest…
>
> Fetched the rest from Alice’s storage.

If Bob can use the copy but cannot verify Alice’s latest upload:

> You can open Carol’s verified copy. This computer can’t verify Alice’s latest upload.

When a store is unreachable:

> I couldn’t finish checking Carol’s storage. Try again later.

The forge cannot infer when Bob joined from a missing key or whether an unreachable teammate has a copy.
It reports what it could check.
The commit IDs appear only in diagnostics.

## How the forge finds the gap

[Cod Sync](../packages/cod-sync/cod_sync/protocol.py) follows links until it finds local history or reaches an object the device cannot open.
Originally the driver repeated that walk and matched words in an error message.
The Hub now reports `published_before_sender_key`, and Cod Sync includes `missing_commit` when a readable link identifies an absent commit.
In Recover this removed a second search.
Bob still reads two objects twice because he retries Alice after getting the copy.

If the latest bundle itself cannot be opened, `unreadable_latest_head` identifies the commit advertised by its link.
Having that commit does not validate Alice’s upload.
If even the latest link is unreadable, there is no advertised commit to look up.

## How a teammate offers a copy

Carol's forge publishes the history it has pinned for Alice, under a new prefix in her own storage.
Then it publishes a small signed offer: whose history, which repository, which head and where.

Bob's forge goes through the teammates his Hub lists.
For each it checks that the teammate whose storage held the offer also signed it.
Bob fetches each candidate into a temporary repository.
He checks the history, the promised head and the missing commit’s ancestry before importing it under a keeper ref.
In Stale and Short copy, Bob retained neither a keeper ref nor any of the rejected history in his repository.

**A shared list of offers would have the same problem as Alice's notes.**
It would be a chain too, and a newcomer could not open the older part of it.
So a keeper starts a separate list for each reader, at a place both can work out from the reader's teammate ID.
This means that someone has to offer a copy after Bob joins; an offer made earlier can't help him.
A keeper's forge could do it for each new teammate without being asked, but we have not built that.

## Core

Bob held every signed event in the Core that Alice published before he joined, but not its commit, so he could not read her new Core.

| Operation | What it did | What it left alone |
| --- | --- | --- |
| Offer a teammate's Core | Published the head Carol's Manager had parked for Alice, under a path that names the reader, original writer and exact commit | Carol's main, her parked refs and her publication marker |
| Take a copy | Checked the offer and the history, and parked the copy under a ref naming both Carol and Alice | Bob's main, adopted anchor, signed events, teammates, roles and list of Core sources |

With Carol and her storage gone, Bob's Manager then read Alice's Core from Alice with the ordinary `fetch_teammate_core`.
After `integrate_core_sources` it held her exact new record, and later her next one.

The first experiment created a new signed offer history every time it used the same reader’s location.
A second offer could diverge from the first.
The new version drops the Core offer list and its special verifier.
Bob asks each keeper for the exact commit his Manager lacks.
His Hub checks the publisher, and his Manager applies the usual Core history verifier and checks the head before storing it outside the refs integration reads.

Carol published the same snapshot twice and then published a newer one.
Bob could still retrieve the earlier one.
This trades flexibility for simplicity.
A keeper who has only published a later snapshot will not answer a request for the earlier ID, even if that snapshot contains it.

## What the harness knew

The forge and the Manager learned the missing commit, the offers and their signers, and whether each copy passed.
Only the harness saw the byte counts, which storage was asked, and Alice's list of commits, which it used to check the answers.
The unreachable storage in Interrupted was simulated, by failing Bob's reads from it.
In Recover and Core the server really stopped.

The driver told Carol's side when to make an offer, and which reader and repository it was for.

## Not tested

- More than one possible keeper. With three people, Carol was the only candidate, so we have not seen the forge pass over a bad offer and take a good one.
- A Core copy from someone other than the team’s founder.
- Offers for a second repository, or a second round of offers after the reader's key for the keeper changes.
- A wrong Core snapshot at the expected path. We tried invalid copies only in the forge.
- A link that opens although its bundle does not, with real keys. That could happen if a key started partway through a publication. Cod Sync's micro tests cover it with a simulated refusal.
- What a large repository costs. Each copy is the whole history, once per reader.

## What to do next

[Try four people, two keepers and a shared snapshot](forge-reusable-copies.md).
Measure whether one publication can serve multiple readers and where a person still needs to help.
