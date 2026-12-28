# What is the simplest Constitution a cooperative team can use?

*Recommendation for [issue 328](https://github.com/benjaminy/small-sea-collective/issues/328), accepted on 2026-12-28 as the direction for the next experiment.
Nothing here has been built into the Manager.*

**Let each computer keep its own answer about whom it accepts, and stop trying to work out one answer for the whole team.**
Keep the parts of the [spine](../../packages/small-sea-manager/small_sea_manager/spine/README.md) that make and check signed evidence.
Replace the parts that combine histories and settle conflicts.

This is the direction for the next experiment.
Its rules aren't settled, and [a later section](#what-could-change-our-minds) says what would change our minds.

Statements marked **(t)** were tested in a [throwaway model](../../Experiments/simple_constitution/model.py) or on the spine.
Those marked **(r)** are reasoned.
Those marked **(c)** come from reading today's code, which we didn't run.
The model pretends to sign and encrypts nothing.
It can show whether the rules make sense, not whether they are secure.

## How it works

Carol's phone is stolen.
She calls Alice, who tells her desktop to stop accepting the phone.
Her desktop stops at once: it takes no more changes from the phone, and changes its key so the phone can't read what it sends next.
It also signs a statement saying so.

Bob's computer hears the statement and asks him whether to do the same.
Until he answers, it carries on as before.
Meanwhile the phone can still read what Bob sends, including any of Alice's work that he passes along.
If he says no, his computer and Alice's differ, both keep working, and Alice's shows her the difference.

Four rules cover most of it:

1. **A computer acts only on changes signed by computers it accepts.**
   It keeps the others as evidence.
2. **Linking your own computer needs nobody's permission.**
   Teammates who accept the computer that linked it accept the new one too.
3. **Everything else asks.**
   When a teammate stops accepting someone, accepts them again, or vouches for someone new, each hearer's computer asks its owner.
   The one exception is that your own computers follow each other's stops at once, and then ask you to confirm.
4. **A computer shows where teammates have reported a different answer.**
   This list never interrupts anyone, and [it can't show what they haven't reported](#what-a-computer-can-know-about-another).

Each rule is applied by the computer that hears the news.
None of them needs another computer to go along.

## Why not the other options

| Option | Why we don't recommend it |
|---|---|
| **A. Today's spine** | It asks the fewest questions, because it follows removals without asking. So one mistake, or one stolen phone, drops someone from every computer before anyone is asked. A thief can reopen a settled question as often as they like, by building on an old point in the history. (t) It can't yet replace someone's only computer or add a member. |
| **B and C. Signed lists that replace earlier lists** | This is the closest rival. Recovering a lost computer in a team of six took 9 answers, against 10. But when two of Carol's computers each link another, two lists cross, and every computer asks. (t) |
| **D. One maintainer** | It is the cheapest from day to day. But everyone waits for that person, and a thief with their computer controls the whole record. (r) |

Most of the spine's hard cases disappear when no change builds on another person's change.
Competing settlements, withdrawals and larger joins have nothing left to apply to.
We looked for a case that needs a rule for a conflict about a conflict, and didn't find one.

The price is repeated answers.

## Which decisions people repeat

These counts are for a team of six with two computers each. (t)

| What happened | Answers, over the whole team |
|---|---|
| **Someone links a computer** | None |
| **Someone loses a computer, and still has another** | 5, one from each teammate |
| **Someone replaces their only computer** | 10 |
| **Someone is removed by mistake** | One if it is corrected before anyone answers, or 13 if everyone went along first |

One answer can cover all of a person's computers.
If this turns out to be too much, a person could tell their computer to follow Carol's answers.
That gives them what a maintainer offers, and they can stop at any time. (r)

## What each computer keeps and shares

**It keeps, and passes on to everyone it accepts:**

- every signed change it has heard, including those it didn't act on;
- so also the change that introduced each computer, and everyone's latest answers.

**It keeps to itself:**

- its owner's current answers, and the change behind each one;
- which news its owner has already dealt with;
- who could read each copy it published, and who signed each piece of work it holds;
- the latest copy from each teammate, to tell "hasn't heard" from "has heard and hasn't answered".

**It never needs to know what the whole team looked like when a change was signed.**
The spine works that out for every change, and that is where most of its rules come from.

## What a computer can know about another

Alice's computer must keep three things apart, because each is weaker than it looks.

**What Bob's computer said.**
Bob says that he accepts Carol.
Carol then links a tablet, and Alice hears of it and stops it.
The model tells Alice that Bob includes the tablet, though Bob has never heard of it. (t)
The real list should give his words, "Bob's desktop accepted Carol", and say separately what Alice's computer concludes from them.

**Who could read what Bob sent.**
Bob may never answer Alice's warning about the phone, yet go on sending the phone his key.
When his computer sends its key to another one, it leaves a signed file in Bob's storage that openly identifies the recipient and which key it carries.
The key itself is encrypted. (c)

- If there is a file for the phone, and Bob's new work uses that key, Alice has good evidence that the phone can read the work. (r)
- If there is no file, that proves nothing.
  The key may have travelled another way, such as in an invitation, or someone may have passed it on. (r)

So Alice may learn that the phone can read something, but never that it can't.
The Hub has no call that would tell her, because today it fetches only the keys meant for the computer that asks. (c)

**What Alice doesn't know.**
Bob may not have heard, or may have heard and not answered.
Her computer should say so, and not fill the gap with a guess.

## How much of the spine's evidence this needs

The model is 423 lines, but it has no real signatures, encryption or storage.
Three more problems need real evidence, so they decide how simple this will really be.
The answers below are reasoned, except where marked.

### A newcomer

Bob invites Frank, and Frank starts from Bob's answers.
In the model, Bob's computer can tell Frank that the thief's laptop is Alice's, and Frank can't tell. (t)

Frank needs the team's origin, which the invitation already carries, and the signed changes that lead from the founders to every computer he is told to accept.
His computer checks that each one is there, and names any that aren't.
This is a short walk: who introduced this computer, who introduced that one, back to a founder.
It needs signatures and the origin, but no shared history, joins or settlements.

**The walk shows who vouched for whom, not whom to trust.**
Frank gets the team's origin from Bob's invitation, so his trust starts with Bob, whom he knows, and not with a founder he has never met.
Every signature can be good and the walk still pass through a stolen phone: a founder's computer accepted Carol's phone, the phone linked a laptop, the laptop introduced Bob, and Bob introduced Frank.
The software can point at the step in doubt.
Frank decides how much it matters.

**The warning may never reach Frank, even if nobody holds it back.**
We ran that story in the model, with Carol as one of the founders. (t)
Carol's other laptop had stopped the phone, so it never accepted the computers that followed from it, and never sent them keys.
Neither Bob nor Frank could read its warning.
If Frank hears some other way and stops the thief's laptop, his computer lists what rests on it, including Bob and Frank himself.

So Frank should compare answers with a second person, and his screen should say that he hasn't until he does.
He can't read that person's copies until they accept him, so they may have to compare in person or by phone.
The spine has a similar limit: its verifier says that it can't tell whether other branches exist.

### Two owners claimed for one computer

Carol's stolen phone says that Bob's new laptop is Carol's.
If Alice hears that first, she loses Bob's laptop when she stops Carol. (t)

**A new computer should sign the statement that links it, naming its person.**
Then nobody can claim it without its agreement.
The spine already has such a signature for a new computer's encryption address (`delivery_binding`), and it names the person, so this extends something we have.
A computer that agrees to two owners has contradicted itself, so Alice's screen shows both claims and accepts neither.

### A restored backup

Carol restores her laptop from a backup and signs a warning about the phone.
Her laptop has already used that number for another change, so Alice's computer drops the warning. (t)

Two things fix this:

- **Identify a change by its whole content**, as the spine does.
  Then Alice's computer keeps both.
- **Have each change name the same computer's previous change.**
  Two changes that name the same previous one show that something was restored or copied.
  A name that leads nowhere shows that something is missing.

This is a chain for each computer, not for the team, so nobody else's changes can cross it.
We still have to decide which of two crossing changes is that computer's latest answer.
The safe choice is to show both and ask, as with any other disagreement.

### What that adds up to

It needs the spine's encoding, IDs, signatures and origin, one chain for each computer, one extra signature on each link, and a short walk back to a founder.
It doesn't need the machinery for judging each change against the whole team's state.

## What to do with the spine

| Module | Lines | Recommendation |
|---|---:|---|
| `encoding.py` | 385 | **Keep.** Drop joins, reconciliations and withdrawals. Add changes that say "I accept" and "I've stopped accepting", the previous change, and the new computer's signature. |
| `verify.py` | 139 | **Replace** with the walk back to a founder. Keep its promise to say what it couldn't check. |
| `explain.py` | 102 | **Replace**, and reuse its wording for naming people and computers. |
| `bootstrap.py` | 115 | **Replace.** Merging becomes storing valid changes that we lack. The Manager uses this module today, so replace it first. |
| `device.py` | 372 | **Replace** with a store for the changes and this computer's answers. |
| `history.py` | 72 | **Delete.** There is no shared history to follow. |
| `policy.py` | 218 | **Delete.** Nothing has to be replayed or merged. |
| `reconcile.py` | 410 | **Delete.** |
| `view.py` | 296 | **Delete.** |
| `scenario.py`, `demo.py` | 205 | **Delete**, once the next experiment tells its own story. |

Keep the micro tests for encoding and keys.
The rest test rules that would no longer exist, but read them once more before deleting them.
[The settlement sketch](settling-disagreements.md) would then describe a design we didn't choose, so it should say so or go.

**The spine stays as a working reference until its replacement works, which means two things:**

1. The next experiment shows that real signatures can carry the evidence this design needs.
2. The Manager uses that evidence to decide whom this computer accepts, and to recover from a lost computer.
   The Hub uses those decisions to deliver keys and judge incoming work.

For work signed before or after a removal (#304), working means that micro tests cover these cases:

- Alice tells her computer to stop accepting Bob, who then signs more work, and Carol merges it.
  Alice's computer pauses and shows why.
- Work that Alice's computer accepted before that stays usable.
- When Alice decides to take one piece of paused work, that covers only the history she named.

## What this means for the cutover (#303)

The gaps that #303 lists still need closing.
Some of its questions change:

- **Its first gap mostly goes away.**
  The Manager still has to store signed changes for the Hub to deliver, but two valid sets of them can always be combined, so linking never stops because of a split.
- **"Who is on the team?" becomes "whom does this computer accept?"**
  The Hub answers apps from this computer's own answers.
  Two teammates' apps can show different teams, so apps need to be able to say so.
  Shared work that depends on a list of people should record that list ([below](#what-we-decided)).
- **Each shared Core table needs one of two answers**: work it out from this computer's answers, or keep it to this computer.
- **The admission quorum may become something each person chooses.**
  Nobody can stop Bob from sharing with Frank, so under E a quorum could only be a reason for Alice's computer to wait before it asks her.
  That is a proposal, and it needs its own decision.
- **Removing one computer comes with the design**, where the Manager can remove only a whole teammate today.
- **Judging work by when it was signed (#304) needs another look.**
  There is no team state for a commit to name.
  What remains is each computer's record of what it had accepted before its owner's answer changed.

## What the real design must do

These come from holes we found in the model, whether or not we fixed them there.

1. Apply an owner's whole decision before acting on anything it allows.
   The model once let in a thief's laptop between two halves of one answer. (t)
2. When accepting a computer again, show what it linked in the meantime, and let the same answer cover that.
3. Say "Dave's desktop last reported", not "Dave thinks", and keep the report apart from what this computer concludes.
   Show when someone hasn't answered, because silence looks like agreement.
4. Tell Alice that refusing Frank doesn't keep her work from him.
   Bob can still pass it on, and her answer decides only what she sends Frank and takes from him. (t)
5. Give a newcomer the signed changes behind every computer, and suggest a second person to check with, outside the software if need be.
6. Have a new computer sign its own link.
7. Notice when one computer signs two changes that cross, and when a change is missing.
8. Let a person say which owner is right, or neither, when two are claimed.
9. Show a stopped computer's protest quietly, next to the replacement it disputes ([below](#what-we-decided)).

We haven't looked at how a computer replaces its own encryption key, how teammates agree on settings that aren't about people, or what a person sees after a long gap in shared work.

## The next experiment

**Tell three stories with real signatures.**
Use the spine's encoding, and stay outside the Manager.
Start afresh, and add nothing more to the model.

1. **The disputed introduction.**
   Frank receives the chain above, which runs through a stolen phone, and the evidence against it.
   What does his computer show him, and what does he need from other people?
   The phone also claims Bob's new laptop as Carol's, to test the new computer's signature on its own link.
2. **The restored backup.**
   Carol restores a laptop, and it signs a second history.
   Alice has already relied on one history, and Bob on the other.
   What do they see, and what must a person decide?
3. **The silent teammate.**
   Bob keeps publishing after Alice warns him about the phone.
   What exactly can Alice establish about who could read each copy?

Judge the result by three things:

- how much evidence each computer needs;
- how much of it people have to understand;
- whether checking it makes us rebuild a shared history of the team.

Show the questions and the list to a few people who haven't followed this work, since nobody has seen them yet.

## What could change our minds

- **The evidence grows into another spine.**
  If newcomers, owners and backups need a shared history after all, much of the simplicity is gone.
- **People can't tell the questions apart**, or answer them without thinking.
- **Apps need one agreed list of the team**, and recording who took part in each piece of work isn't enough.
- **The repeated answers annoy people**, and following a teammate's answers doesn't help.

## What we decided

A human accepted these on 2026-12-28.

1. **Option E is the direction for the next experiment.**
2. **Alice's computer shows a protest from a computer she has stopped, as a quiet notice.**
   Say Carol's old laptop claims that her new computer isn't hers.
   A thief may be talking, or Alice may have been fooled, and the computer can't tell which.
   So it keeps the protest, and shows it beside the new computer when Alice reviews Carol's computers.
   The protest never interrupts her, reopens her decision or holds up her work, and repeats of it make one notice.
   A stopped computer's opinions about other people don't get this treatment.
3. **An app may show two teammates different teams.**
   Shared work that depends on a list of people records the list.
   If Alice thinks the team has four members and Bob thinks five, they can still split a dinner bill among the four people named on it.
   The app doesn't divide the bill again when someone's view of the team changes.
   The Hub supplies this computer's view of the team, and the app uses it to help write the list.
