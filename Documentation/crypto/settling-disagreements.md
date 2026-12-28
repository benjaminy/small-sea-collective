# How does a person settle a disagreement about the team?

*Sketch for discussion, 2026-12-27. None of the screens exist.*

Two computers can each change the team before hearing of the other's change.
Most such changes fit together, and the software combines them.
When they don't fit, someone has to decide.
This sketch tells four stories about what that person sees, what they can do, and what happens to everyone else.

The sections marked **today** describe what the [spine](../../packages/small-sea-manager/small_sea_manager/spine/README.md) does.
We played each story on its demo devices to check.
The Manager doesn't use this part of the spine yet: it refuses any Constitution that contains a settlement.
The sections marked **proposed** are open to change.

A **settlement** here is what the code calls a reconciliation: one teammate's signed record of which conflicting decisions to keep and which to reject.

## What is a person taking responsibility for?

**Proposed: only the decisions they were shown and chose between.**

Suppose Carol settles a disagreement about a tablet.
Her settlement builds on a history that includes Bob's new laptop, but nobody asked her about the laptop.
If Alice later rejects the laptop, Carol's settlement should not count as a vote for it.

This has three consequences.

- **The screen shows every decision the settlement keeps, rejects or undoes.**
  If rejecting Bob's laptop also undoes a tablet that Carol linked afterwards, the person sees the tablet before they sign.
- **The screen shows every open item at once.**
  A person who has made their choice should not find the team still paused over something they weren't shown.
- **A settlement does not protect what lies beneath it.**
  If something underneath is rejected, the settlement falls with it, and the questions it answered are open again.

The current rule breaks the third point in one case.
If Bob's laptop signs a settlement built directly on its own admission, rejecting the laptop cancels that settlement.
If an automatic join lies between the two, the settlement survives and blocks the team.
Nobody chose that difference.
A join appears whenever two compatible changes happen to cross.

We tried the other rule in a throwaway copy of the code.
There, a rejection cancels settlements built on the join too, unless the rejection itself builds on a join that crossed with it.
Both cases then came out the same, and the spine's micro tests passed.
We have not shown that the rule always finishes when many settlements reject one another's foundations.
It also has a price: Carol has to answer her unrelated question again.

## Story 1: Two decisions that don't fit

Alice removes Bob from the team.
Before Bob hears about it, he links a new laptop.

**Who sees it.**
Everyone who has received both decisions.
Until then, each person's computer follows the decision it has.

**What they see (proposed).**

> **The team has two changes that don't fit together.**
>
> - Alice removed Bob.
> - Bob linked a new laptop.
>
> Until someone settles this, nobody can link a computer or accept an invitation.
> Your apps keep working.
>
> You may want to talk to Alice and Bob first.
>
> **Remove Bob.** Bob and all his computers leave the team.
> ☐ I don't think Bob linked this laptop himself. Reject it.
> **Keep Bob.** Bob stays, with his new laptop. Alice's removal is rejected.
> **Not now.**

Each choice shows the list of people and computers that would result.

**Who can settle it.**
Any one teammate, including Alice or Bob.
The spine asks only that the signing computer belonged to the team just before the two decisions.
There is no vote.

**What changes, and for whom (today).**
Suppose Carol chooses "Remove Bob" and also rejects the laptop.
Her settlement travels with the team's shared record and carries both original decisions as evidence.

| Person | What their computer does when the settlement arrives |
|---|---|
| Alice | Follows it. It keeps the decision she had already followed. |
| Bob | Asks him. It rejects the laptop his computer had already accepted. |
| Carol | Follows it as soon as she signs. |

If Carol had chosen "Keep Bob", Alice would be the one asked.

**Removing Bob and rejecting his laptop are different judgements.**
Carol can also remove Bob by keeping both decisions, with the laptop first and the removal second.
Bob and all his computers leave either way, but the two records say different things about the past.

- Keeping both says the laptop was really Bob's until he left.
  The team may want this if it keeps work the laptop signed.
- Rejecting the laptop says it should never have been added.

We suggest that "Remove Bob" keeps both, and that rejecting the laptop is a choice of its own.

The spine asks Bob only when a settlement rejects something his computer had accepted.
If Carol keeps both, his computer follows his removal without a word.
It should tell him, whichever record she wrote:

> **Carol settled a disagreement, and you are no longer in this team.**
> She kept the record of your new laptop.

An earlier version of this sketch suggested rejecting the laptop so that Bob would be asked.
That would have put a judgement about his laptop on the record only to send him a notice.

**What stays blocked.**
Links and invitations, for each person until their own computer has one history to follow.
Someone who waits holds up only themselves.

## Story 2: Someone already relied on it

Bob links a laptop.
Carol's computer accepts it, and she then links a tablet of her own.
Alice doesn't recognize the laptop and rejects it.
She hasn't heard about the tablet.

**What Carol sees (proposed).**

> **Alice rejected Bob's laptop.**
> Your computer had already accepted it.
>
> If you go along with this, the team also loses **your tablet**, because you linked it after the laptop.
> You can link the tablet again.
>
> **Accept.** Bob's laptop and your tablet leave the team.
> **Refuse.** Your computer keeps both. You and Alice will be following different versions of the team.
> **Not now.**

**What Carol can keep (today).**

- If she **accepts**, the tablet goes, though it had nothing wrong with it.
  Carol can link it again at once, and Alice's computer follows.
  The spine can't keep the tablet and reject the laptop beneath it.
- If she **refuses**, her computer keeps the laptop and tablet and carries on.
  Alice's computer carries on without them.
  Carol's refusal stays on her own computer, so nothing tells Alice.
- In both cases the signed records of the laptop and tablet remain as evidence.

**What about work from the laptop?**
Documents that Bob's laptop signed are a separate question.
A Hub already asks before taking in unfamiliar work signed by [a removed teammate](../removed-teammate-work.md).
We haven't worked out whether a rejected computer should be treated the same way ([#304](https://github.com/benjaminy/small-sea-collective/issues/304)).

**What Alice should see (proposed).**
Today her computer marks the tablet invalid when it arrives and says nothing.
It should say:

> Rejecting Bob's laptop also undid a tablet that Carol linked. Carol may need to link it again.

If the tablet had arrived first, Alice should see it on the screen where she rejects the laptop.

**A gentler choice.**
If the laptop is Bob's but he no longer wants it, he can retire it from another computer.
That undoes nothing built on it, and Carol keeps her tablet.
The spine allows this today, but the Manager has no button for it.
The screen should suggest asking Bob before offering to reject.

## Story 3: Two settlements

Start again from Story 1.
Alice settles it by removing Bob.
Bob, before hearing of that, settles it by keeping himself in.

**What everyone sees (proposed).**

> **Alice and Bob each settled this, in different ways.**
>
> - Alice's version: Bob leaves.
> - Bob's version: Bob stays, with his new laptop.
>
> The software can't pick one. Talk to each other, then choose.

**What gets the team going again (today).**
People agree on a version outside the software.
After that, there are two ways to finish.

1. **The signer of the other version withdraws it.**
   The withdrawal is signed and travels to everyone.
   When Alice withdrew, her computer and Bob's agreed at once.
   Carol had followed the removal, so her computer still asked her once.
2. **Each person refuses the other version on their own computer.**
   This works without the signer, but everyone has to do it, and no record of it travels.

A third teammate can't settle it for everyone.
A settlement can cover ordinary decisions, but not another settlement.

**Bob can agree to leave (today).**
Suppose the team agrees that Bob leaves, and Bob agrees too.
He can withdraw his version even though the other one removes him, and everyone else carries on without having to dismiss his version by hand.
He had the right to sign it, and withdrawing only takes back his own word.
It lets him do nothing else in the team.

His withdrawal still has to reach the others.
A Hub refuses to read a removed teammate's storage, so once people follow the removal, they won't fetch anything from Bob.
We haven't worked out how his last word should travel.
Bob could send it to one teammate, who passes it on, since anyone can check his signature.

He can withdraw only while both versions are the latest entries in their histories.
If Alice has since added a computer on top of hers, the spine refuses his withdrawal.

**When politeness crosses.**
Alice might withdraw for Bob's version while Bob withdraws for hers.
Then both versions still stand, with the names swapped, and each person has to accept one and refuse the other.

That works only if Alice's version also rejects the laptop.
If it keeps the laptop's record, as we suggest in Story 1, it rejects nothing.
The spine offers a choice only about a settlement that rejects something, so Alice can neither accept nor refuse either version.

**Stuck without a withdrawal.**
The same gap can catch Bob.
If Alice removes him, keeps the laptop's record, and then adds a computer, Bob can't accept her version, refuse it, or withdraw his own.
We have left these cases unfixed while we look for a simpler design.

**Leftovers.**
Choosing a version may not finish the job.
If the refused side also held an unrelated change, such as a tablet nobody objected to, that change is still waiting, and the team stays paused.
The screen should carry straight on:

> You chose Alice's version. One more change needs an answer: **Carol linked a tablet.** Keep it?

## Story 4: Two people settle it the same way

Start again from Story 1.
Alice and Carol both see the question, and both press "Remove Bob" before hearing from each other.
They agree completely.

**What people see.**
Nothing.
Two settlements count as one if they settle the same split, keep and reject the same decisions, and lead to the same team.

**How it works (today).**
The spine gives each settlement an identity made from what it decided, and compares those identities when it compares histories.
Both signed settlements stay on record.
A withdrawal changes nothing about the team, so it counts as the settlement it switches to.

- If Alice and Carol each add a tablet before their settlements meet, both tablets survive.
- If their later changes conflict, only those need a person, and Bob stays out meanwhile.
- If one of them withdraws, the other's settlement still stands.
- If Alice removes Bob and rejects his laptop while Carol removes him and keeps its record, those are two different decisions, and someone has to choose.

**Why it matters.**
This is not a rare accident.
Every teammate is shown the same question, so two of them will answer it at about the same time.
Before we built this, the spine called two identical settlements a conflict, and we found no way to get the team going again.
A computer in a conflict also goes back to the team as it was before the split, so two people who agreed to remove Bob put him back.

**One gap.**
Suppose Alice adds a tablet, and then withdraws the settlement it was built on.
Someone can still keep the tablet, but only by building on Alice's own withdrawal, because only that one carries her earlier settlement as evidence.
The screen would have to pick the right one for them.

## If people never agree

Nobody is forced to follow anyone.
Alice and Carol can go on without Bob, and Bob can go on without them.
Their computers then follow different versions of the team, each complete and signed.
The screen has to make this plain.
Someone who believes they share a team with Carol should not find out weeks later that they don't.

Today a refusal is private, so the others may never know.
We suggest telling the other side by default, and letting the person choose not to.

## What to build first

**Build the screen for Story 1.**
The Manager records only new computers in the spine so far; removals still use the older records.
New computers almost always fit together, so Story 1 can't happen in the Manager until removals move into the spine ([#303](https://github.com/benjaminy/small-sea-collective/issues/303)).
Its screen should exist by then.

An earlier version of this sketch suggested starting with a screen for "too many changes to check".
That screen would have asked people to approve changes that don't affect one another, which is no decision at all.
The software now checks such changes separately and combines them without asking.

## Questions to decide

1. **Is a person responsible only for what they were shown?**
   We suggest yes.
   The rule about joins should then change, once we know that it always finishes.
2. **Should "Remove Bob" also reject the laptop he had just linked?**
   We suggest no.
   Rejecting it is a separate choice, and Bob is told either way.
3. **Should refusing tell the others?**
   We suggest yes, by default.
