# One copy for the whole team: results

*Run on 2026-12-23 with local MinIO, on branch `sync-ux-patterns`.*

This answers [Can one copy serve the team?](forge-reusable-copies.md)

**Yes, for everyone who is on the team when the copy is made.**
Carol clicked **Share a copy** once and closed her laptop.
Bob and Dave both recovered from the same two stored objects, and Carol uploaded nothing more.
The signed offers and the separate copy for each reader were not needed.

**The copy does not serve the next person to join.**
Someone has to share again after each admission if the newcomer needs older work.
One person who has the history can do that with one click.

**Leave the commit ID out of the location.**
With the ID in it, Bob missed a copy that held everything he needed, because Carol had gone on to a newer version before she shared.

## What I would keep

1. A keeper publishes the original history to `copies/{writer}/{repository}/{number}` in their own storage, with the next free number.
2. A reader who is stuck looks there in each teammate's storage and takes the newest copy their device can open.
3. The reader checks the copy in a scratch repository, then asks the writer's storage for the rest.

This needs no offer list, no new Hub endpoint and no database.
From the earlier design, remove the signed offers, the list of offers for each reader, and the reader's ID.

The human rule is: **after someone joins, any teammate who has the older work shares it once.**
Until then only the newcomer is blocked, and only from histories that began before they joined.
They can work on their own notes and read anything started since.
I would not automate this yet.

## What happened

To repeat all ten cases, in under two minutes, run this from the repository root:

    .venv/bin/python BranchScoped/forge_reusable_copies_experiment.py

To repeat one, append its name: `control`, `author`, `stale-first`, `good-first`, `two-readers`, `already-stored`, `no-head`, `store-gone`, `other-keeper` or `wrong-history`.

A1 includes a 2 MB photo.
Carol kept A2 and Dave kept A1 unless the table says otherwise.
Bob joined after A2, and Alice published A3 and closed her laptop before he tried.
In every case Bob ended with A3 verified from Alice's own storage, then fetched A4 from Alice alone and sent her a signed receipt.

| Case | How Bob got there | Uploaded to share | Each further reader costs the keeper | People who acted | Storage Bob needed |
| --- | --- | --- | --- | --- | --- |
| Control: one offer per reader | Carol's copy | 6 objects, 4.0 MB | 6 objects, 4.0 MB | Carol | Alice's and Carol's |
| Author | Alice's own copy | 3 objects, 4.0 MB | Not tried | Alice | Alice's |
| Stale first | Nothing at Dave's, then Carol's copy | 3 objects, 4.0 MB, from each of Carol and Dave | Not tried | Carol, Dave | Alice's and Carol's |
| Good first | Carol's copy | The same | Not tried | Carol, Dave | Alice's and Carol's |
| Two readers | Carol's copy | 3 objects, 4.0 MB | Nothing | Carol, who also told Dave an ID | Alice's and Carol's |
| Already stored | Could not open Carol's first copy, then took her second | 3 objects, 4.0 MB, twice | Nothing | Carol, twice | Alice's and Carol's |
| Location without the head | Missed Carol's copy of A3, then found it at the other location | 3 objects, 4.0 MB, at each location | Nothing | Carol, once at each location | Alice's and Carol's |
| Store gone | Asked Dave, who fetched A3 and shared up to A2 | 3 objects, 4.0 MB, from Dave | Not tried | Bob, Dave | Alice's and Dave's |
| Other keeper, with A2 | Carol's storage gone, then Dave's copy | 3 objects, 4.0 MB, from Dave | Not tried | Dave | Alice's and Dave's |
| Wrong history | Refused Dave's, then took Carol's | 3 objects, 4.0 MB | Not tried | Carol | Alice's, Carol's and Dave's |

Object counts leave out the 47-byte marker that the Hub rewrites after every publication.
In Store gone and Other keeper, Carol had also shared a copy before her storage stopped.
In Store gone, Dave had shared A1, which was no help.

Bob downloaded about 4.0 MB for the copy and 9 KB from Alice's chain.
In Wrong history he downloaded a second 4.0 MB, because he has to fetch a copy to check it.
Looking in a teammate's storage and finding nothing costs one request.

After a keeper shared, the keeper's computer was out of reach.
The harness checked that only Bob's Hub made storage calls each time he clicked Clone.
It also checked that his half-written draft, checkout and refs were as he left them after every refusal.

## What we learned

**Sharing the same version again needs a new location.**
Carol shared A2 before Bob joined, at a location made only of the repository, writer and commit.
Sharing it again after he joined uploaded nothing, because Cod Sync found A2 already there.
Bob still could not open it.
The number at the end of the location fixes that: her next share went to `/2`, which both Bob and Dave could open.

**The commit ID in the location causes two problems.**

- *A newer copy is missed.*
  Carol had A3 when she shared, and Bob asked for A2.
  Her copy contained A2, but it was filed under A3.
- *Some readers don't know what to ask for.*
  Dave had A1, and Alice's storage was down.
  Only her storage could have told his forge which commit came next, so Carol had to send him the ID by hand.

At the location without the ID, one upload from Carol served both of them.
Bob kept only the history up to A2, whose ID he had from Alice's chain, and got A3 from Alice.
Dave had no ID to compare, so his forge checked that the copy built on what he had and that Alice had signed every commit.
It kept the copy under Carol's name, and did not move its record of what Alice herself had published.

**The author can solve the ordinary case alone.**
Alice shared once after Bob joined, then closed her laptop.
Bob needed no one else's storage.

**An established teammate can help even without the history.**
With Carol's storage gone, Dave fetched the missing work from Alice's storage while her laptop was closed.
He had been on the team when she published it, so he had the keys.
Then he shared it.

**Encrypted uploads are twice the size of the data.**
The 2 MB photo became a 4 MB object, because [the Hub writes the encrypted bytes as hexadecimal text](../packages/small-sea-hub/small_sea_hub/crypto.py).
That applies to every encrypted upload, not only to copies.
Fixing it would save as much as avoiding one full copy.

**Update, later the same day: fixed.**
The Hub now stores the encrypted bytes as they are.
The sizes on this page are from before that change.

## What Bob sees

A normal clone, when a teammate has shared since he joined:

> Getting Alice's planting notes...
>
> This computer can't open some of Alice's older notes. Looking for a shared copy...
>
> Found Carol's copy and checked it. Getting the rest from Alice...
>
> Done. You have Alice's latest notes.

When he needs help, here with Carol's storage gone:

> Getting Alice's planting notes...
>
> This computer can't open some of Alice's older notes. Looking for a shared copy...
>
> I couldn't reach Carol's storage, so I don't know whether there is a copy there.
>
> I found no copy to use. Ask Alice, or anyone who has these notes, to click Share a copy.
>
> Your own notes are as you left them, and you can keep working on them.

A failed check reads differently: "Dave's copy failed a check. I left it out."
So does a copy made too soon: "Carol shared a copy that this computer can't open. Carol can share it again."
Commit IDs appear only in diagnostics.

## What the harness did

The harness played each person's Manager, ran the watchers by hand and decided when each person clicked.
It simulated Alice's storage outage in Two readers and Location without the head.
Carol's storage server really stopped in Store gone and Other keeper.
Bob's forge got only Alice's teammate ID and the repository's name.
In Two readers the harness passed the commit ID from Carol to Dave, and in Store gone from Bob to Dave.
Both stand for a message between people, and neither would be needed at the location without the ID.

## Not tested

- The recommended location in every case. Only Location without the head used it; the others used the plan's location with the ID in it.
- Several copies at the recommended location, where the newest one that opens is bad or too short. The reader tries only that one before it moves on to the next teammate.
- A third admission after a copy was shared. Bob's own admission shows the effect, since he could not open Carol's earlier copy.
- Bob's forge reopening a copy when Alice's latest upload can't be checked. The [previous experiment](forge-history-recovery-results.md) covers that with one keeper.
- Two devices of one person sharing at the same moment, which could pick the same number.
- Removing old copies. Every share adds a full copy to the keeper's storage, and nothing deletes one.
- A chain with several writers. The check that one person signed everything fits a chain per writer, as here.

## What to do next

If we repeat one case for the Manager's Core copies, repeat Location without the head.
Core's copy location still names both the reader and the exact commit.
Have Carol share Alice's Core once, after Alice has published a newer one, and see whether Bob and Dave can both use it.

**Update, later the same day: done.**
The next section has the results.

## The same location for the Manager's Core

*Run on 2026-12-23 with local MinIO, after the upload-size fix.*

**It works: Carol shared Alice's Core once, and both Bob and Dave used that copy.**
It went to `copies/{writer}/{number}`, which names neither the reader nor the commit.
To repeat the four cases, in about a minute:

    .venv/bin/python BranchScoped/forge_core_copies_experiment.py

Alice published C1, which Carol and Dave fetched, then C2, which nobody fetched.
Bob joined, and Alice published C3 on top of C2.
C2 and C3 each added one signed record.

| Case | What Carol did | Bob | Dave, with Alice's storage down |
| --- | --- | --- | --- |
| `copy` | Fetched C3 and shared it once: 3 objects, 33 KB | Kept the copy up to C2, then read C3 and C4 from Alice | Took C3 from the same two stored objects and applied both records |
| `wrong` | Her storage first held two wrong histories at that place | Left both out, then used her third copy | Refused both, then used her third copy |
| `reversed` | Shared C3 first, then the two wrong histories in reverse order | Missed the good first copy, recovered after Carol shared again | Also missed the first copy and used the fourth |
| `relay` | Shared nothing. Took C3 into her own Core and published that: 3 objects, 5 KB | Got both records, but could not read C4 from Alice | Got both records, and later read C4 from Alice |

Taking a copy did not change the reader's main, adopted anchor, signed events, teammates, roles or list of Core sources.
Carol's computer was away once she had shared or published.

**The check on who signed must differ from the forge's.**
The forge accepts a copy only if the writer signed every commit.
Alice's Core starts with commits that Carol signed as founder, so that rule would refuse every copy of it.
A Manager that knows which commit it lacks keeps the history up to exactly that commit.
A Manager that doesn't know checks two things: the copy builds on the Core it already has from that teammate, and that teammate signed everything after it.

**The usual Core verifier is not enough by itself.**
It accepts a commit that Carol signed on top of Alice's C1, because Carol is a teammate too.
Dave's Manager refused that copy only because of the second check.

**A newer bad copy can hide an older good one.**
The reader checks the newest copy whose link it can open at each keeper.
In `reversed`, both readers could still verify copy 1 when the harness named it explicitly in a scratch repository.
Neither found it through normal lookup.
Carol shared C3 again (3 objects, 32,657 bytes), then closed her laptop.
Both readers used copy 4 and fetched C4 directly from Alice.
The driver's table counts the final sharing and recovery attempt separately from the earlier trials.
Sharing again requires someone with a good copy to be available.
We have not tried searching older copies automatically.

**Nobody needs a Core copy to get the records.**
Carol's own Core already passes on every signed event she has taken in.
What Bob lacks without a copy is the ability to read Alice's Core directly, so he keeps depending on someone to relay it.
That matters if the relaying teammate leaves, as in [Independent peers](forge-independent-peers-results.md).

### Not tested for Core

- A Manager that has no Core from the writer and can't reach the writer's storage. It has nothing to compare a copy with, so the experimental code refuses. The teammate's relayed Core still brings the records.
- A keeper other than the founder.

Alice can also start a fresh chain at the usual location, which needs no keeper.
[It works for Core](forge-fresh-chain-results.md).
