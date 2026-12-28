# How should Small Sea encrypt work that people keep?

This branch works on [issue 264](https://github.com/benjaminy/small-sea-collective/issues/264).

Alice's phone wrote much of the team's history, and now it's at the bottom of a lake.
Her laptop can still read everything.
**Can she invite Bob from the laptop, and can he read the old work and check who wrote it?**

That test leads to a bigger question.
We encrypt stored work with Sender Keys, which Signal uses for messages that each phone opens once and then forgets how to open.
Our Hub saves the very keys that design throws away.
What should we use instead, if anything?

The branch ends with a recommendation and the experiments behind it.
It doesn't change the Hub or the Manager.

## How we'll work

We are amateurs at protocol design, so the method matters as much as the answer.

- **Borrow before inventing.**
  For each part of a design, name the system it comes from, what we changed, and what that change could break.
- **Start from what an app needs**, not from what a protocol offers.
- **Predict, then run.**
  Write down what each design should do before trying it.
- **Attack every design ourselves**, using mistakes that other projects have already made and published.
- **Explain each design in a page that a non-specialist can follow.**
  If we can't, we don't understand it well enough to choose it.
- **Expect to be wrong, and make that cheap.**
  Passing our own tests doesn't show that a design is secure.
  Before real people depend on one, someone who does this for a living should review it.

## What we already know

- **Three earlier documents cover most of the background.**
  They are [how we use Sender Keys](../Documentation/crypto/sender-keys.md), [how other systems share old work](../Documentation/history-access-prior-art.md), and [what Alice shares when she invites Bob](../Documentation/crypto/sharing-history.md).
- **Systems built for stored work chose differently.**
  Keybase, Secure Scuttlebutt's private groups, p2panda's data scheme and Keyhive all let a newcomer open old work, and none uses a new ratchet step for each piece.
- **We have already decided who may read what.**
  [The architecture](../architecture.md#security-under-radical-decentralization) says that a newcomer may read everything the team still shares, and that a group wanting other limits should start a separate team.
  So the main thing a one-way ratchet offers us, access only from some point onward, is something we decided not to promise.
- **The problem has shrunk since the issue was written.**
  When someone joins, the Manager now uploads the whole Core history again, encrypted so that the newcomer can open it.
  Files does the same for the folders this computer uploaded last.
  Alice's laptop may therefore be able to help Bob already.
  Nobody has tried it with the original computer gone and a newcomer who holds no keys.

## Three jobs to keep apart

One mechanism does all three today, which makes it hard to see what we need.

1. **Opening old work.**
   Which keys does Bob need, and who can still give them to him?
2. **Knowing who wrote it.**
   Each chain has its own signing key.
   If only the laptop can tell Bob that a signing key belonged to the phone, he is taking the laptop's word for it.
   Signed Git commits may already do this job well enough.
3. **Keeping new work from someone.**
   After Alice stops accepting a stolen phone, what she uploads next must be closed to it.

## The designs to compare

| | Design | Borrowed from | What to find out |
|---|---|---|---|
| **A** | Keep Sender Keys and upload everything again when a reader joins. This is today's behavior. | Signal, plus our own additions | Where does it fail when the writer is gone, and what does it cost as history grows? |
| **B** | Each computer has one key for everything it uploads. It makes a new key when it stops accepting someone, and locks the old key inside the new one. | Keybase's team keys, but one set for each computer | What does one stolen key open? |
| **C** | Each upload has its own random key, listed in an encrypted index. | Tahoe-LAFS and similar stores | Does choosing what to share upload by upload earn the cost of keeping the index? |
| **D** | Each upload carries the key to the one before it. | Keyhive | Is walking back through Cod Sync's links enough, and what does a missing link do? |

**I'd bet on B, which is mostly what we have with the ratchet removed.**
Our NoteToSelf encryption already works much like it.
The bet should be easy to lose: C or D wins if B exposes something we care about.

**No design may assume that the team agrees on its members.**
Keybase changes one key for the whole team, and a server puts those changes in order.
We have no server, and [the Constitution work](../Documentation/crypto/simplest-constitution.md) is heading toward each computer deciding for itself whom it accepts.
That is why B gives each computer its own keys.
The cost is more keys, and we should count them.

## The work

### 1. See what happens today when the writer is gone

Use local MinIO, real Hubs and real Managers.
Write the predictions first.

1. Alice's phone and laptop both publish to Core and to two Files folders.
   The phone uploads one folder last, and the laptop the other.
   A sender key is replaced partway through, and one upload loses the race to publish.
2. The phone goes away for good.
3. The laptop admits Bob, who starts with nothing.
4. For Core and for each folder, record whether Bob can **fetch** the bytes, **open** them, **check who wrote them**, and **use** them.
5. Bob publishes, and the laptop reads it.
6. Carol, who could read everything before, still can.

**Prediction:** Core works, and so does the folder the laptop uploaded last.
The phone's folder fails, because each computer uploads again only what it uploaded itself.
I read that in the code and haven't run it.

If everything works, the question becomes whether today's design is worth its complexity, and step 3 can be smaller.

### 2. Read a few things closely

We have a survey already.
What's missing is depth on a few sources, each read to answer one question.
Add what we learn to the [prior-art note](../Documentation/history-access-prior-art.md), about half a page for each.

| Source | Our question |
|---|---|
| [Keybase team keys](https://book.keybase.io/docs/teams/crypto) | Exactly how is the old key locked inside the new one, and what does their server do that we'd have to replace? |
| [Key Regression](https://eprint.iacr.org/2005/303) (Fu, Kamara and Kohno, 2006) | They showed that an obvious way to link old keys to new ones can be unsafe. What is the mistake, and would B make it? |
| [p2panda-encryption](https://docs.rs/p2panda-encryption) | They offer one scheme for stored data and another for messages. How did they draw the line, and do they rely on everyone agreeing who belongs? |
| [Keyhive](https://www.inkandswitch.com/keyhive/notebook/) and [BeeKEM](https://eprint.iacr.org/2026/1434) | What do they do when two people change the group at once, and does a small team need any of it? |
| [End-to-End Encrypted Cloud Storage in the Wild](https://eprint.iacr.org/2024/1616) (Hofmann and Truong, 2024) | They broke four of the five products they studied. Which of those attacks would work on us? |
| [A Formal Treatment of End-to-End Encrypted Cloud Storage](https://eprint.iacr.org/2024/989) (Backendal and others, 2024) | How do specialists state what such a system should guarantee, and can we say our version in plain words? |

So far I have read only search summaries of the last two and of Key Regression.

### 3. Run the same story through B, C and D

Build a small throwaway model in a new directory under `Experiments/`, with real encryption from a standard library and no Hub or network.
Give every design the same story as step 1.
Then Alice stops accepting Bob, one of Carol's computers doesn't hear about it for a while, and someone steals the laptop.

For each design, record:

- what each person can open, including uploads that were never published;
- what the thief can open, both old work and new;
- whether Bob can check who wrote the phone's work without taking the laptop's word for it;
- how many keys each computer keeps, and how much it uploads when someone joins or leaves;
- who must be online;
- how long the explanation is.

### 4. Attack what's left

Make a list of attacks from the papers in step 2 and try each one on the designs still standing.
Assume that the storage provider is hostile and can read, replace, reorder, delete or replay anything it holds.
At least try to:

- swap one file or key for another;
- remove or reorder pieces;
- add work that no teammate wrote;
- offer an old copy as the newest ([issue 265](https://github.com/benjaminy/small-sea-collective/issues/265));
- have a teammate pass off a key or an old file as someone else's.

Some of these will work today.
Record them without fixing them here.

### 5. Recommend

Write the recommendation in `Documentation/crypto/`.
Give the design, what it promises and doesn't, and what would change our minds.
List what to keep, replace and delete in the Hub, the Manager and Cuttlefish.
Then update #264.

## Different kinds of data

This branch is about work people keep: Core, Files and calendars.
[Other data may need other protection](../Documentation/crypto/README.md#d7-different-kinds-of-data-need-different-cryptographic-protections).
A chat that disappears is a good use for a ratchet, and a live call needs keys that nobody keeps.
We may end up with two or three small protocols, each with a clear job.
If a design here would get in the way of that, write it down.

## What must stay true

- Each computer rejects forged or altered work.
- Someone who supplies a key can't change who the work appears to be from.
- Anyone can stop sharing new work with a computer without waiting for others.
- Nobody who could read something loses access because someone else joined or left.
- We say plainly what a stolen computer exposes.

## When to stop and ask

- A design needs the team to agree on its members, or on an order of events.
- We are about to invent a cryptographic step that we can't trace to a source.
- Step 1 shows that today's design is good enough.

## Left out

- Changes to the Hub, the Manager, Files or Cod Sync.
- How a key reaches one computer, now done with [X3DH](../Documentation/crypto/pairwise-key-delivery.md).
- MLS, unless the reading in step 2 gives us a reason.
- Detecting an old copy offered as new, beyond recording what happens.

## Questions for a human

Neither holds up step 1.

1. **If a computer is stolen, is it acceptable that the thief can open all the old work it could read?**
   I think it has to be, since the computer holds that work anyway.
   But the thief could also open old copies that the storage provider kept.
2. **May a newcomer be able to open an upload that lost the race to publish?**
   It was meant for the team, but its author may have reworded it since.
   B would allow this, and C could prevent it.
