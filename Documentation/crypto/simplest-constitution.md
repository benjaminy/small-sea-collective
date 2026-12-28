# What is the simplest Constitution a cooperative team can use?

*Draft recommendation for [issue 328](https://github.com/benjaminy/small-sea-collective/issues/328), 2026-12-28.
A human still has to decide, and nothing here has been built into the Manager.*

**Let each computer keep its own answer about whom it accepts, and stop trying to work out one answer for the whole team.**
Keep the parts of the [spine](../../packages/small-sea-manager/small_sea_manager/spine/README.md) that make and check signed evidence.
Replace the parts that combine histories and settle conflicts.

We recommend this as the direction for the next experiment.
Its rules aren't settled, and the [last section](#what-could-change-our-minds) says what would change our minds.

Statements marked **(t)** were tested in a [throwaway model](../../Experiments/simple_constitution/model.py) or on the spine.
Those marked **(r)** are reasoned.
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
4. **A computer always shows where teammates have reported a different answer.**
   This list never interrupts anyone.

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

## How much of the spine's evidence this needs

The model is 423 lines, but it has no real signatures, encryption or storage.
Three problems it doesn't solve need real evidence, so they decide how simple this will really be.
All the answers below are reasoned.

### A newcomer

Bob invites Frank, and Frank starts from Bob's answers.
In the model, Bob's computer can tell Frank that the thief's laptop is Alice's, and Frank can't tell. (t)

Frank needs the team's origin, which the invitation already carries, and the signed changes that lead from the founders to every computer he is told to accept.
His computer checks that each one is there, and names any that aren't.
This is a short walk: who introduced this computer, who introduced that one, back to a founder.
It needs signatures and the origin, but no shared history, joins or settlements.

This proves who said what, not that Bob told Frank everything.
Bob's computer could leave out Carol's warning about the phone.
So Frank should compare answers with a second person, and his screen should say that he hasn't until he does.
The spine has the same limit: its verifier says that it can't tell whether other branches exist.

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

Nothing should be deleted until its replacement works.

## What this means for the cutover (#303)

The gaps that #303 lists still need closing.
Some of its questions change:

- **Its first gap mostly goes away.**
  The Manager still has to carry signed changes to teammates, but two valid sets of them can always be combined, so linking never stops because of a split.
- **"Who is on the team?" becomes "whom does this computer accept?"**
  The Hub answers apps from this computer's own answers.
  Two teammates' apps can show different teams, so apps need to be able to say so.
- **Each shared Core table needs one of two answers**: work it out from this computer's answers, or keep it to this computer.
- **The admission quorum becomes something each person chooses.**
  Nobody can stop Bob from sharing with Frank, so a quorum can only be a reason for Alice's computer to wait before it asks her.
- **Removing one computer comes with the design**, where the Manager can remove only a whole teammate today.
- **Judging work by when it was signed (#304) needs another look.**
  There is no team state for a commit to name.
  What remains is each computer's record of what it had accepted before its owner's answer changed.

## What the real design must do

These come from holes we found in the model, whether or not we fixed them there.

1. Apply an owner's whole decision before acting on anything it allows.
   The model once let in a thief's laptop between two halves of one answer. (t)
2. When accepting a computer again, show what it linked in the meantime, and let the same answer cover that.
3. Say "Dave's desktop last reported", not "Dave thinks".
   Show when someone hasn't answered, because silence looks like agreement.
4. Tell Alice that refusing Frank doesn't keep her work from him.
   Bob can still pass it on, and her answer decides only what she sends Frank and takes from him. (t)
5. Give a newcomer the signed changes behind every computer, and suggest a second person to check with.
6. Have a new computer sign its own link.
7. Notice when one computer signs two changes that cross, and when a change is missing.
8. Let a person say which owner is right, or neither, when two are claimed.

We haven't looked at how a computer replaces its own encryption key, how teammates agree on settings that aren't about people, or what a person sees after a long gap in shared work.

## The next experiment

**Tell Carol's story again with real signatures.**
Keep the model's rules as they are.
Use the spine's encoding, and include a newcomer, a disputed owner and a restored backup.
Keep it outside the Manager.

It answers the question we know least about: whether the evidence stays as small as this document says.
Show its questions and its list to a few people who haven't followed this work, since nobody has seen them yet.

## What could change our minds

- **The evidence grows into another spine.**
  If newcomers, owners and backups need a shared history after all, much of the simplicity is gone.
- **People can't tell the questions apart**, or answer them without thinking.
- **Teams need one agreed list of people.**
  An app that divides a bill, say, may not work if two teammates have different teams.
- **The repeated answers annoy people**, and following a teammate's answers doesn't help.

## Questions for a human

1. Is this the direction for the next experiment?
2. Alice stopped Carol's old laptop, and it now says that Carol's new computer isn't hers.
   Should Alice's computer show her that?
   A thief may be talking, or Bob may have been fooled, and the computer can't tell which.
   We suggest a quiet note on the list, never a question.
3. May an app show two teammates different teams, as long as it can say why?
