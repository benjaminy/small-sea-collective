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
The one change to an app is that Files now warns when a teammate's storage returns an older copy than the one it holds.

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
  On the first push after someone joins, the Manager uploads the whole Core history again, encrypted so that the newcomer can open it.
  For unchanged work, Files checks who last uploaded each folder and the registry that lists the folders.
  It uploads full history again only where this computer wrote the current link.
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
| **A** | Keep Sender Keys and use today's rules for uploading full history on the next push. | Signal, plus our own additions | Where does it fail when the writer is gone, and what does it cost as history grows? |
| **B** | Each computer has one key for everything it uploads. It makes a new key when it stops accepting someone, and locks the old key inside the new one. | Keybase's team keys, but one set for each computer | What does one stolen key open? |
| **C** | Each upload has its own random key, listed in an encrypted index. | Tahoe-LAFS and similar stores | Does choosing what to share upload by upload earn the cost of keeping the index? |
| **D** | Each upload carries the key to the one before it. | Keyhive | Is walking back through Cod Sync's links enough, and what does a missing link do? |
| **E** | The laptop sends Bob a signed snapshot of the history it offers, encrypted with a fresh key. Bob gets that key and access to future updates. The laptop keeps the old publication keys private. | [Signal's linked-device transfer, adapted for teammates](../Documentation/crypto/sharing-history.md#transfer-history-once-then-start-receiving-updates) | Can Bob verify the original authors and follow the next update while the phone is gone? |

**I'd bet on B, which is mostly what we have with the ratchet removed.**
Our NoteToSelf encryption already works much like it.
If B exposes something we care about, see whether C, D or E avoids that exposure and at what cost.

**E covers only how Bob gets old work**, so it needs a partner to encrypt everyday uploads.
We'll pair it with today's Sender Keys first.
It could be paired with B instead.

**No design may assume that the team agrees on its members.**
Keybase changes one key for the whole team, and a server puts those changes in order.
We have no server, and [the Constitution work](../Documentation/crypto/simplest-constitution.md) is heading toward each computer deciding for itself whom it accepts.
That is why B gives each computer its own keys.
The cost is more keys, and we should count them.

## The work

### 1. See what happens today when the writer is gone

**Done.**
Every prediction below held.
[The results](../Experiments/lost_writer/README.md) say what worked, what didn't and what we haven't shown.

Use local MinIO, real Hubs and real Managers.
Write the predictions first.

1. Alice's phone and laptop both publish to Core and to two Files folders.
   Replace a sender key partway through and run the publication race below.
   Check the stored links before taking the phone offline.
   The phone must have uploaded one folder last, and the laptop the other folder and the registry.
   Check that the laptop and Carol can read both folders and the registry.
2. The phone goes away for good.
3. The laptop admits Bob, who starts with nothing.
4. From the laptop, push Core and explicitly push the laptop's folder without editing either folder or the registry.
   Record which stored links change.
5. For Core, the registry and each folder separately, record whether Bob can **fetch** the bytes, **open** them, **check who wrote them**, and **use** them.
   If Bob can't discover a folder through the registry, record that before trying its known path separately.
6. The laptop edits the phone's folder and pushes it.
   Record again what Bob can do with that folder.
7. Bob publishes, and the laptop reads it.
8. Carol, who could read everything before, still can.

**Prediction:** Core works, and Bob can read the registry, discover both folders and use the folder the laptop uploaded last.
The phone's folder fails, because each computer uploads again only what it uploaded itself.
It starts working once the laptop edits it, because the laptop's first upload to a folder carries the full history.
Then today's gap covers only folders that nobody has edited since the phone was lost.
I read that in the code and haven't run it.

If everything works, the question becomes whether today's design is worth its complexity, and step 3 can be smaller.

#### Run the publication race in two folders

Repeat the [earlier Git experiment](../Documentation/crypto/sharing-history.md#one-edit-two-histories) in two extra folders that the laptop publishes last.
In each, the laptop uploads a commit with unique wording, but the phone wins the race to publish.
The laptop then publishes a resolution with the phone's file tree.
One set of Hubs and Managers, and one Bob, can then answer both cases.

- In the control folder, the resolution names only the phone's commit as its parent.
- In the second folder, it names both commits as parents.

For each folder, ask two separate questions.
Can Bob recover the unique wording from the history he receives while the store withholds the losing bundle and link?
If the store then supplies those original objects, can Bob decrypt the losing bundle with the keys he received?

**Prediction:** If Bob receives the full Git history, he can recover the wording only in the two-parent folder, even if he can't decrypt the original bundle.
Record when the race happens relative to the key replacement.
Predict beforehand whether Bob can decrypt the losing bundle.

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

**Done.**
[The notes](../Documentation/history-access-prior-art.md#a-closer-reading-for-264) cover all six, including our own promises in plain words.

### 3. Run the same story through B and E

**Done.**
[The results](../Experiments/keys_for_kept_work/README.md) favor B, in a simpler form that we hadn't listed.
A newcomer gets the list of a computer's old keys, so nothing has to be locked inside anything else.

Step 1 showed that today's design nearly works for this story, so we'll compare it with only the two strongest replacements.
Add C or D if the reading gives us a reason.

Build a small throwaway model in a new directory under `Experiments/`, with real encryption from a standard library and no Hub or network.
Give both designs the story from step 1, and record whether Bob can decrypt the losing upload.
Step 1 already answers what Bob learns from Git history, which shouldn't depend on the encryption.
If a design changes which history Bob receives, ask that question again.
For E, include the complete ancestry of each offered Git commit, the original signatures and the evidence Bob needs to check each author's authority.
Record separately whether Bob can use the snapshot, whether he can verify the latest stored publication while the team is idle, and whether he can fetch the laptop's next update.
Have the laptop publish that update before Bob publishes, and keep the phone offline throughout.
Then Alice stops accepting Bob, one of Carol's computers doesn't hear about it for a while, and someone steals the laptop.
Alice now has no computer left, so each of Carol's computers must stop accepting the laptop for itself.
Record what the thief can read until each one does.

For each design, record:

- what each person can open, including uploads that were never published;
- what the thief can open, both old work and new;
- whether Bob can check who wrote the phone's work without taking the laptop's word for it;
- how many keys each computer keeps, and how much it uploads when someone joins or leaves;
- who must be online;
- how long the explanation is.

### 4. Attack what's left

**Done.**
[The results](../Experiments/keys_for_kept_work/ATTACKS.md) still favor the simpler B, if a newcomer is also told the newest commit in each folder.

Make a list of attacks from the papers in step 2 and try each one on the designs still standing.
Assume that the storage provider is hostile and can read, replace, reorder, delete or replay anything it holds.
At least try to:

- swap one file or key for another;
- remove or reorder pieces;
- add work that no teammate wrote;
- offer an old copy as the newest ([issue 265](https://github.com/benjaminy/small-sea-collective/issues/265));
- have a teammate pass off a key or an old file as someone else's;
- offer an upload that lost the race as the winner;
- in B, lock a false old key inside a real new one, or put one in the list.

Some of these will work today.
Record them without fixing them here.

### 5. Recommend

**Done.**
[The recommendation](../Documentation/crypto/keys-for-kept-work.md) is the simpler B, told the newest commits, with three questions to settle before building it.

We then took up the second question, and [compared rules for conflicting reports](../Experiments/keys_for_kept_work/REPORTS.md).
Keeping every report, with the signed upload that it's about, worked best.
For the third question, [reading today's code](../Documentation/crypto/keys-for-kept-work.md#3-who-gathers-the-newest-commits) suggests that the Hub can carry the reports and Cod Sync can compare them.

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

- Changes to the Hub, the Manager or Cod Sync, or to Files beyond that warning.
- How a key reaches one computer, now done with [X3DH](../Documentation/crypto/pairwise-key-delivery.md).
- MLS, unless the reading in step 2 gives us a reason.
- Detecting an old copy offered as new, beyond recording what happens.

## Questions for a human

Neither holds up step 1.

1. **If a computer is stolen, is it acceptable that the thief can open all the old work it could read?**
   I think it has to be, since the computer holds that work anyway.
   But the thief could also open old copies that the storage provider kept.
   **Answered December 28, 2026: yes, that's acceptable.**
2. **May a newcomer decrypt a losing upload even when the history we offer leaves out its commit?**
   It was meant for the team, but its author may have reworded it since.
   If we include that commit as a merge parent, sharing full Git history already shares the wording.
   **Answered December 28, 2026: yes, that's fine.**
