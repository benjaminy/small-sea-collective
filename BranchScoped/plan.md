# What is the simplest Constitution a cooperative team can use?

This branch works on [issue 328](https://github.com/benjaminy/small-sea-collective/issues/328).
We want to know how little the software must do when teammates mostly agree, can call each other, and don't mind stopping now and then to sort something out.
In particular, how much shared history does each computer need to keep so its owner can understand and safely revise earlier decisions?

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

Each computer records whose changes it accepts and who it sends keys to.
Two computers belonging to the same person may have different answers.
A teammate's signed change is news, and the computer follows routine news by itself.
When the news would remove someone, or contradicts something already accepted, the computer asks its owner.
When teammates' answers differ, the software shows the difference, and people talk.

Take the stolen phone.
Carol calls Alice, and Alice tells her desktop to stop trusting the phone.
Nothing the phone signs later changes that decision on the desktop, even if the phone builds on an old point in the history.
Alice's sleeping laptop hasn't heard her decision yet.

Suppose the last list Alice's desktop received from Bob includes the phone.
Bob may have missed the warning, already excluded the phone, or deliberately kept it.
What would Bob's computer have to publish for Alice's desktop to tell those cases apart?

This looks simple, but it has costs we need to examine:

- Everyone answers for themselves, so removing one computer from a team of six could mean five people each confirming it.
- Until Bob acts, the phone can read whatever he sends, including anything of Alice's that he passes along.
- A newcomer has to start from somebody's answer, probably the inviter's.
- Lasting differences may confuse people even when nobody is really disagreeing.

Call this option E.
Use it as the baseline.
Ask what each extra rule buys people, including how often it saves them from answering the same question.
Option C, where each member signs a list of their own computers, may fit inside it.

## The work

### 1. Start with three cases for E

Start `BranchScoped/constitution-options.md` with E in ordinary offline use, a mistaken removal, and the theft in story 3 below.
The first two should tell us how often people have to step in.
The third asks what happens when someone has already relied on the stolen phone.

Answer the issue's five questions for each, and add one more:
**which computer applies each rule, and what happens when another computer doesn't?**

Keep each answer to a sentence or two, and mark it as tested, reasoned or unknown.
Put a disagreement that needs a person in the table as a normal result, not as a gap to fix.

### 2. Model E before finishing the comparison

Build a throwaway model in `Experiments/simple_constitution/`.
Use plain Python objects, pretend signatures and in-memory delivery.
Each computer has its own state, and the test decides what it hears and when.

Start with the three cases from step 1, then try the rest.

1. Alice and Bob each link a laptop while offline.
2. Alice removes Bob by mistake.
3. A thief uses Carol's stolen phone to link a laptop.
   Alice's desktop accepts the addition automatically before Carol calls.
   When Alice stops trusting the phone, how does she find out which laptop it added?
   Can her desktop show her which changes it accepted from that laptop and which keys it sent there?
   What happens to the laptop's access and earlier work?
4. Alice stops trusting the phone on her desktop while her laptop sleeps.
   The laptop wakes up and hears from the phone first.
   How does the laptop learn Alice's decision?
   Which changes can it accept and which keys can it send in the meantime?
5. Carol replaces a lost phone.
6. Alice removes Bob while Bob links a laptop.
7. Carol's stolen phone and her laptop retire each other.
   The phone keeps signing.
8. Bob links a laptop just before he hears that Carol has replaced her list of devices.
9. Dave returns after a month and hears the thief's version first.
10. The team really does split.

For each story, record what each person is asked, how often, whose work waits, and what harm waiting could do.
Record what the phone and any computer the thief added could read.
Note which records each computer needed to explain or revisit an earlier decision.

Where computers still differ, distinguish what the test knows from what each computer can show its owner.
Try all three explanations for Bob's list above.
Record what evidence distinguishes them and when Alice's desktop has to say it doesn't know.

### 3. Finish the comparison and test the alternatives

Use what the model taught us to revisit the first three cases.
Answer the six questions from step 1 for all five options in all seven situations from the issue.
Mark which answers still depend on behavior we haven't tried.

Run the same stories through the most promising alternative.
Start with a combination of B and C unless the comparison points elsewhere.
Each member signs a separate list of computers, and a signed "start again from here" tells recipients to ignore later changes built on the old list.
Try any other cases where an experiment could change the recommendation.

### 4. Attack the simpler designs with what the spine taught us

Go through the spine's micro tests and the [known stuck cases](../Documentation/crypto/settling-disagreements.md).
Sort each case into one of three groups:

- it can't happen in the simpler design;
- it can happen, and a person can sort it out;
- it can happen, and the design hides it or does harm before anyone can act.

For the second group, count how many people must act and how often.
Check whether a thief can keep asking for their attention after they've answered.
For the third group, describe what people might miss or lose before they can act.

### 5. Recommend and decide

Write a short recommendation in `Documentation/crypto/simplest-constitution.md`.
Explain which history each computer needs to keep, what it must share, and which decisions people have to repeat.
Go through the spine's modules and say whether to keep, replace or delete each one, and what that means for #303.
A human makes the decision.
Changing the spine and the Manager is work for a later branch.

## When to stop and ask

- **The model needs a rule for a conflict about a conflict.**
  Record what led there and bring it to a human before adding the rule.
- **The model grows past about 300 lines, not counting its stories.**
  Something in the design is probably not simple.
- **The comparison already makes the answer clear.**
  Skip further experiments that wouldn't change the recommendation.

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

E has been through all ten stories, with predictions and results in [the comparison](constitution-options.md).
Before step 3, change its model in two rounds, so we can see what each one adds.
Both are done, and the results are in the comparison ([round 1](constitution-options.md#telling-people-what-their-computer-already-knows), [round 2](constitution-options.md#vouching-for-a-new-computer)).

**Round 1: tell people what their computer already knows.**

1. Add two stories that E gets wrong: a new computer that ignores Carol's warning, and Dave's story when Alice stops the phone first.
2. Pass a computer's unconfirmed stops on to any new computer it links.
3. Ask about a reply when it answers someone whom this computer doesn't accept.
4. When a computer stops accepting another, show its owner which earlier decisions relied on it.
   Try the cases where the list misses something, and where it points at the wrong computers.

**Round 2: let a teammate vouch for a new computer.**

The model has reached 300 lines, so vouching gets an allowance of about 40 more.
Any design needs a way to recover a lost computer and admit a new person, but count what E spends on it as part of E's cost.

1. Recovery: Carol loses her only computer, and Bob introduces a replacement.
   Alice must decide whether its owner can speak for the Carol she knows.
2. Admission: Bob introduces a new person.
   Alice must decide whether to share the team's work with them.
3. Carol's lost computer comes back and disputes the replacement.
   If that needs a rule for a conflict about a conflict, stop and ask.
4. Ordinary replacement: Carol's lost phone had linked her tablet, and every teammate's computer lists it for review.
   Can Carol's word clear it without helping a thief who holds another of her computers?

Vouching took the model to 365 lines, past its allowance.
Two questions need a human before we go on:

- When someone Alice has already stopped protests against their replacement, should her computer show her?
  It can't tell a fooled teammate from a thief, so this is close to a conflict about a conflict.
- Is E still simple enough to be the baseline?
  Most of what grew is deciding whose word may raise a question.

**Step 3 is done.**
The stories have been through B and C together, and [the results](constitution-options.md#b-and-c-together-lists-that-replace-earlier-lists) favor keeping E.
We then [tried two ideas from the lists in E](constitution-options.md#e-again-with-two-ideas-from-the-lists), and kept one: an answer that covers all of a person's computers.
[The comparison of all five options](constitution-options.md#all-five-options-in-all-seven-situations) also favors E.

**Step 4 is done.**
[Attacking E](constitution-options.md#attacking-e) found nothing that needs a rule for a conflict about a conflict.
It did find that E hid some disagreements, which broke one of the things that must stay true.
A list of differences now shows them.
Its first version compared what people had said, not whom their computers include, so [we corrected it](constitution-options.md#checking-the-list) and kept the random histories that check it.

The model is now 423 lines.
We've stopped adding to E.
The holes that remain are requirements for the real design.

**Step 5 is done.**
On 2026-12-28 a human accepted [the recommendation](../Documentation/crypto/simplest-constitution.md) of E for the next experiment, and [answered its questions](../Documentation/crypto/simplest-constitution.md#what-we-decided).
The spine stays as a working reference until the Manager and the Hub can use what replaces it.

What's left on this branch is to tell #328 and #303 what was decided.

## The next experiment

Tell three stories with real signatures, in a new directory under `Experiments/`: the disputed introduction, the restored backup and the silent teammate.
[The recommendation](../Documentation/crypto/simplest-constitution.md#the-next-experiment) says what each one asks and how to judge the result.

Some things to settle or find out along the way:

- **Start with the disputed introduction.**
  It is the likeliest to force a shared history on us, so it could end the experiment early.
- **Write down what each story should show before running it**, as we did for the model.
- **Check the silent teammate against today's delivery code.**
  We have only read that Bob's computer leaves a signed file naming each recipient of its key.
  Run it with local storage, and look for ways the phone could have the key without a file, or a file without the key.
- **Stop and ask a human** if a story needs a rule for a conflict about a conflict, or needs to know what the whole team looked like when a change was signed.
