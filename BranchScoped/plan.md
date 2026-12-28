# What is the simplest Constitution a cooperative team can use?

This branch works on [issue 328](https://github.com/benjaminy/small-sea-collective/issues/328).
We want to know how little the software must do when teammates mostly agree, can call each other, and don't mind stopping now and then to sort something out.

The branch ends with a decision about which parts of the [Constitution spine](../packages/small-sea-manager/small_sea_manager/spine/README.md) to keep, replace or delete.
It doesn't build the replacement.

## Where we are

- The issue lists four options and seven situations.
- We have compared the options for one situation, [the stolen phone](https://github.com/benjaminy/small-sea-collective/issues/328#issuecomment-8157685482).
  Only the spine was tested; the rest was reasoning.
- That comparison found that a thief can reopen a settled question in the spine as often as they like.
  The spine accepts a change if its signer was a member at the point the change builds on, and the phone can keep building on an old point.

## A fifth option: each person keeps their own answer

The four options all ask how the team gets back to one shared answer.
But nobody can make a teammate accept that answer, so we should first see how far we get without it.

Each person's computers record whose changes they accept and who they send keys to.
A teammate's signed change is news, and the computer follows routine news by itself.
When the news would remove someone, or contradicts something already accepted, the computer asks its owner.
When teammates' answers differ, the software shows the difference, and people talk.

Take the stolen phone.
Carol calls Alice, and Alice tells her computer to stop trusting the phone.
Nothing the phone signs later changes that, because Alice's answer doesn't depend on where the phone's change sits in the history.
Bob makes the same choice on his computer.
Until he does, Alice can see that Bob still includes the phone.

This looks simple, but it has costs we need to examine:

- Everyone answers for themselves, so removing one computer from a team of six could mean five people each confirming it.
- Until Bob acts, the phone can read whatever he sends, including anything of Alice's that he passes along.
- A newcomer has to start from somebody's answer, probably the inviter's.
- Lasting differences may confuse people even when nobody is really disagreeing.

Call this option E.
It is the baseline: another option should earn its extra rules by doing something for people that E can't.
Option C, where each member signs a list of their own computers, may fit inside it.

## The work

### 1. Fill in the comparison

Write `BranchScoped/constitution-options.md`, covering all five options in all seven situations.
Start with E and with everyday use, because the stolen phone tells us little about an ordinary week.

Answer the issue's five questions for each, and add one more:
**which computer applies each rule, and what happens when another computer doesn't?**

Keep each answer to a sentence or two, and mark it as tested, reasoned or unknown.
Put a disagreement that needs a person in the table as a normal result, not as a gap to fix.

### 2. Try the promising ones in a small model

Build a throwaway model in `Experiments/simple_constitution/`.
Use plain Python objects, pretend signatures and in-memory delivery.
Each computer has its own state, and the test decides what it hears and when.

Compare E with a combination of B and C: separate lists of computers, plus a signed "start again from here" that ignores later changes built on the old list.
Change that choice if step 1 points elsewhere.

Run the same stories through both:

1. Alice and Bob each link a laptop while offline.
2. Carol replaces a lost phone.
3. Alice removes Bob while Bob links a laptop.
4. Carol's phone is stolen, and it and her laptop retire each other. The phone keeps signing.
5. Bob links a laptop just before he hears that Carol's list has started again.
6. Dave returns after a month and hears the thief's version first.
7. Alice removes Bob by mistake.
8. The team really does split.

For each story, record how often each person is asked, what they are asked, whose work waits, and whose answers still differ at the end.
Also record what the stolen phone could still read.

### 3. Attack the simpler designs with what the spine taught us

Go through the spine's micro tests and the [known stuck cases](../Documentation/crypto/settling-disagreements.md).
Sort each case into one of three groups:

- it can't happen in the simpler design;
- it can happen, and a person can sort it out;
- it can happen, and the design hides it or does harm before anyone can act.

Only the third group counts against a design.

### 4. Recommend and decide

Write a short recommendation in `Documentation/crypto/simplest-constitution.md`.
Go through the spine's modules and say whether to keep, replace or delete each one, and what that means for #303.
A human makes the decision.
Changing the spine and the Manager is work for a later branch.

## When to stop and ask

- **The model needs a rule for a conflict about a conflict.**
  Record what led there and bring it to a human before adding the rule.
- **The model grows past about 300 lines, not counting its stories.**
  Something in the design is probably not simple.
- **Step 1 already makes the answer clear.**
  Skip whatever the later steps wouldn't change.

## What must stay true

Trusting teammates doesn't mean trusting every computer or message.
In any design we recommend, each computer still:

- rejects changes with forged signatures;
- shows a disagreement it knows about, and never silently picks a winner;
- keeps signed evidence of who changed what;
- lets its owner stop sending keys to a stolen computer at once, without waiting for anyone else.

The last one is missing today, because the Manager can only remove a whole teammate.
Note what each option needs for it, but don't build it here.

## Left out

- Changes to the spine, the Manager or the Hub.
- Real signatures, encryption and Hub delivery in the model.
  The model can show that a design makes sense, not that it is secure.
- Admission rules such as requiring two approvals, unless an option depends on them.
- Interface design beyond the wording of the questions people are asked.

## Next

Start step 1 with option E in the "ordinary offline use" and "mistaken removal" situations.
The first is where E should do well, and the second is where asking everyone separately may cost the most.
