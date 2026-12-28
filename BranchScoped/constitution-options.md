# Comparing the Constitution options

This file holds steps 1 and 3 of [the plan](plan.md).
So far it covers option E, where each computer keeps its own answer, and options B and C together, in all ten of the plan's stories.

Each answer is marked:

- **tested**: we ran it, in the throwaway model unless it says otherwise;
- **reasoned**: we worked it out but haven't tried it;
- **unknown**: we don't know yet.

## The rules we gave E

The plan describes E in a paragraph.
To predict anything we had to be more exact.

1. A computer keeps every signed change it hears, whoever passed it along, and rejects forged ones.
2. It acts only on changes signed by computers it accepts.
3. If a computer it accepts links another for the same person, it accepts the new one without asking.
4. If someone says they've stopped accepting a person or computer, or have started again, and that differs from its own answer, it asks its owner.
   Until the owner answers, it carries on as before.
5. Each decision is published as news.
   A reply names the change it answers, and replies never raise new questions.
6. Two computers with the same owner treat each other like anyone else's.
7. A computer sends its work, with a copy of everything it holds, only to the computers it accepts.
   To stop accepting one, it changes its key and leaves that computer out.

Each rule is applied by the computer that hears the news.
None of them needs another computer to go along.

## Predictions for E

We wrote these before the model existed.

### Story 1: Alice and Bob each link a laptop while offline

1. Nobody is asked anything, and nobody's work waits.
2. The order in which the news arrives makes no difference.

### Story 2: Alice removes Bob by mistake

Take a team of six with two computers each.
Alice removes Bob on her desktop.

3. If everyone looks at their computers before Alice corrects it, nine computers ask: Alice's laptop, and two each for four teammates.
   Those who followed her are asked again after the correction, so the worst case is eighteen questions.
4. If Alice corrects it before anyone looks, nobody is asked.
   Being slow to answer helps.
5. Bob loses no work.
   Alice's desktop picks up what he did in the meantime once it accepts him again.
6. Bob's computers can't read Alice's announcement, because she has stopped sending to them.
   He learns of it from a teammate who still includes him.

### Story 3: a thief links a laptop with Carol's stolen phone

7. Stopping the phone alone doesn't stop the thief.
   Alice's desktop keeps sending to the thief's laptop until she stops that too.
8. Her desktop can list what the phone linked, if it kept the change that introduced each computer.
   It can't tell the thief's laptop from one Carol linked honestly before the theft.
   Only Carol can say.
9. Her desktop can show which of her copies the laptop could read and which work it signed.
   Taking that work back out is a job for people and the app.
10. After Alice stops both, the thief still reads her new work through Bob until he stops both too.
11. If Bob's last copy doesn't mention Alice's warning, her desktop can't tell "he hasn't heard" from "he has since excluded the phone".
    It can tell when he has deliberately kept the phone, because his reply names her warning.

## What the model showed

These results use "ask" between a person's own computers, as rule 6 says.
Commit `fa10260` has the model that produced them.

The [model](../Experiments/simple_constitution/model.py) was 226 lines at this point, and its [stories](../Experiments/simple_constitution/test_stories.py) check all eleven predictions.
They all held, under the rules we chose.
That says the rules do what we thought, not that people would like them or that they are secure.

It also showed us four things we hadn't predicted.

**Stopping a computer doesn't stop its work.**
After Alice stopped the thief's laptop, Bob still accepted it.
Its next edit reached Alice's desktop inside Bob's copy.
Alice's desktop knows who signed the edit, so it can show her.
But if the copy is a Git history, she can't take Bob's later work and leave out a commit it builds on.
She has to refuse Bob's copy until he acts, or take it and undo the edit.
We should decide which, and what she is told.

**Two people who link laptops at the same time need a second round.**
When Alice published, she didn't know about Bob's laptop, so her copy left it out, and his left out hers.
Nobody has to do anything, but the laptops can't read those first copies.

**Until Bob stops the phone, the thief can keep asking him.**
Each time the phone signs a new "stop accepting Alice", Bob is asked again, even though he said no the last time.
Once he stops the phone, the questions end.

**Someone who is removed can tell without being told.**
Bob's desktop can't read Alice's announcement, but it sees that she published something it can't open.
It could say so at once, rather than wait for Carol to pass on the news.

## Option E in three cases

| | Ordinary offline use (story 1) | Mistaken removal (story 2) | Theft (story 3) |
|---|---|---|---|
| **What does a person do?** | Nothing. (tested) | Alice accepts Bob again. In a team of six with two computers each, others answer up to 18 questions, or none if she is quick. (tested) | Alice stops the phone, asks Carol about each computer it linked, and stops the thief's. Bob answers once for each. (tested) |
| **Whose work is blocked?** | Nobody's, though new laptops may wait a round to read each other. (tested) | Nobody's own work stops, but Bob and those who stopped him don't get each other's until both sides accept again. (tested) | Nobody's, unless Alice decides to refuse Bob's copies. (reasoned) |
| **What could be lost or disclosed?** | Nothing. (tested) | Nothing is lost; Bob's work waits. (tested) Edits made meanwhile may conflict. (reasoned) | The thief reads everything sent to either computer, and everything Bob passes on until he acts. (tested) |
| **What must the software establish?** | That a computer it accepts signed the link. (tested) | Which of Alice's changes is her latest, and whether this computer has already answered it. (tested) | Which computer linked which, who signed each piece of work, and which copies each computer could read. (tested) |
| **Could people handle more of it?** | No. This should stay automatic. (reasoned) | Yes. If Alice phones around before anyone answers, nobody needs to. (reasoned) | No program can pick out the thief's laptop; Carol has to. (reasoned) |
| **Which computer applies each rule, and what if another doesn't?** | Each hearer accepts the link itself. One that doesn't just leaves the new laptop out of its copies. (tested) | Each computer decides about Bob itself. Those that differ keep working. At this point a reply could hide the difference; [the list](#one-idea-covers-the-hidden-differences) came later. (tested) | Alice's desktop applies her decision to what she sends and accepts directly. Bob's computer can still pass her work out and the thief's work in. (tested) |

## Which history each computer needed

So far, E's decisions used only these records:

- **Every signed change it heard, including those it didn't act on.**
  When Alice accepted Bob again, her desktop found the laptop he had linked meanwhile among them.
- **The change that introduced each computer**, even after stopping that computer.
  Without it, Alice couldn't find the thief's laptop.
- **Each signer's changes in the order they signed them.**
  Otherwise old news could undo a correction.
- **What its owner has already answered.**
- **A list of who could read each copy it published**, and who signed each piece of work it holds.
- **The latest copy from each teammate**, to explain where that teammate's answer differs.

It never needed to know what the whole team looked like when a change was signed.
The spine uses that to judge every change, and it is what lets the thief reopen a settled question.

## What we still don't know

- **Should a person's own computers follow each other?**
  [Story 4](#story-4-alices-sleeping-laptop) tries it [three ways](#the-third-way-follow-stops-ask-about-the-rest).
- **How does a computer return to work it refused?**
  The model just waits and merges; a real app would have to merge a long gap.
- **What if one computer signs two different changes with the same number?**
  A thief could tell Alice and Bob different things this way, and a restored backup could do it by accident.
  The model keeps whichever it hears first and says nothing, which breaks our rule about showing disagreements.
- **Would people understand the questions?**
  Nobody has seen them.

## Story 4: Alice's sleeping laptop

Alice stops Carol's stolen phone on her desktop while her laptop sleeps.
The laptop wakes up and hears from the phone first.

We tried it two ways.

- **Ask:** the laptop treats the desktop's decision like anyone else's news and asks Alice. This is rule 6 above.
- **Follow:** the laptop takes on what Alice decided on the desktop, including her answers to other people's news.
  It asks only when Alice's own computers disagree with each other.
  It keeps a list of what it followed.

### Predictions

We wrote these before changing the model.

12. Either way, whatever the laptop publishes before it hears from the desktop goes to the phone.
    The laptop has no way to know that it's behind.
13. With "ask", the laptop sends the desktop's newer work to the phone too, until Alice answers on the laptop.
    With "follow", it doesn't.
14. With "follow", the laptop can go on accepting a computer that the phone linked after the desktop's decision.
    The desktop never accepted that computer, so Alice was never shown it there.
15. If the laptop reads everyone's waiting copies before it acts on any, "follow" sends the thief nothing.
    "Ask" still does.
16. With "follow", the mistaken removal in story 2 costs one question per person each time, so eight instead of eighteen.
17. With "follow", a thief who has Alice's laptop can make her desktop drop Bob without asking.
    The thief can also answer Carol's warning in Alice's name, so that the desktop never asks about the stolen phone.
18. Stopping the stolen laptop doesn't undo what the desktop already followed.
    Alice has to go through the list.
19. "Follow" doesn't let the thief reverse a decision that Alice made on the desktop itself.
    The desktop asks her.

### Results

All eight predictions held. (tested)
Commit `64423d0` has the model that ran both ways.

| | Ask | Follow |
|---|---|---|
| **The thief reads what the laptop sends before it hears from the desktop** | Yes | Yes |
| **The laptop sends the desktop's new work to the phone** | Yes, until Alice answers | No |
| **The laptop sends it to a computer the phone linked later** | Yes | Yes, if it accepted that computer before hearing from the desktop |
| **The laptop reads all waiting copies before acting** | The thief still gets everything until Alice answers | The thief gets nothing |
| **Questions after a mistaken removal in a team of six** | 18 | 8 |
| **A thief with Alice's laptop drops Bob from her desktop** | Alice is asked | It happens without a question |
| **That thief answers Carol's warning for Alice** | Alice is asked anyway | Alice isn't asked, and her desktop keeps sending to the stolen phone |

**With "ask", Alice's own laptop undoes her decision.**
It is Bob's problem from story 3 again, but inside her own house:
she stops the phone on her desktop, and her laptop hands the phone the desktop's new work.

**Following the phone's removal isn't enough.**
If the laptop had already accepted something the phone linked, it goes on accepting it, and the desktop has never heard of that computer.
The laptop can list what the phone linked, and the desktop can notice an unfamiliar reader on the laptop's copy.
Someone still has to ask Alice about it.

**Reading everything first helps more than we expected.**
With "follow", a laptop that reads its waiting copies before publishing leaks nothing in this story.
This works only if the desktop's copy is there to read.
A laptop that can't reach it doesn't know what it missed, and shouldn't claim to be up to date.

**We hadn't predicted one cost of "follow".**
If Alice removes Bob on her desktop and corrects it on her laptop, the desktop asks her again.
Nothing in the laptop's change says that it had already taken the desktop's into account.
Changes could name the ones they replace, but then a thief with her laptop could replace the desktop's decision without a question.

### A third way to try

"Follow" causes harm when a thief uses it to start trusting something, or to answer for Alice.
"Ask" causes harm when the laptop goes on sending to something she has stopped trusting.
So a laptop could follow its owner's other computers when they **stop** trusting someone, and ask about everything else. (reasoned)

A thief with Alice's laptop could still make her desktop stop sending to Bob.
But that gives nothing away, it's easy to reverse, and the desktop can tell her what it did.
A mistaken removal would cost more questions than "follow", because each computer would ask about the correction.

## The third way: follow stops, ask about the rest

A computer follows its owner's other computers when they stop accepting someone, and adds that to a list it can show her.
It asks about everything else.
If any of her computers has said to accept that person or computer, it asks instead of following.

### Predictions

We wrote these before changing the model.

20. It protects Alice's work in story 4 as well as "follow" does, with the same gap for a computer the phone linked later.
21. The mistaken removal costs thirteen questions: four for the removal and nine for the correction.
22. If Alice corrects the mistake before anyone answers, her own laptop may still ask once, because it has already followed the removal.
23. A thief with Alice's laptop can't answer Carol's warning for her, or make her desktop start accepting anything.
24. That thief can make her desktop stop accepting everyone else, one by one.
    Nothing is disclosed, but her desktop goes quiet until she looks at the list.
25. We said that following a stop "gives nothing away".
    That's wrong if the thief also has Carol's phone.
    The thief can make Alice's desktop stop accepting Carol's laptop, and then it ignores Carol's warning.
26. Whatever a stolen laptop says, it can't make Alice's desktop stop accepting Alice or itself.

### Results

All seven predictions held. (tested)

| | Ask | Follow | Follow stops only |
|---|---|---|---|
| **The laptop sends the desktop's new work to the phone** | Until Alice answers | No | No |
| **It sends it to a computer it accepted from the phone** | Yes | Yes | Yes |
| **Questions after a mistaken removal** | 18 | 8 | 13 |
| **Questions if Alice corrects it before anyone answers** | 0 | 0 (reasoned) | 1, on her laptop |
| **A thief with Alice's laptop answers Carol's warning for her** | No | Yes | No |
| **That thief makes the desktop accept someone again** | No | Only if the desktop had stopped them by following (reasoned) | No |
| **That thief makes the desktop drop people** | No | Yes | Yes |

Everything not marked "reasoned" was tested.

We recommend the third way for E, and the model now does only that.
It stops the laptop from handing the phone Alice's new work, and a thief gains less than with "follow".
It costs more questions after a mistake than "follow" does, but mistakes should be rare.

**The thief can still use it to silence a warning.**
If the thief has both Alice's laptop and Carol's phone, the laptop can say "stop accepting Carol's laptop".
Alice's desktop follows, and then ignores Carol's laptop when it warns about the phone.
The desktop holds the warning but doesn't show it.

Two small changes might help, and we have tried neither:

- When a computer follows a stop, it tells its owner right away, instead of only keeping a list.
- When it holds a warning from a computer that it stopped by following, rather than by its owner's own choice, it still asks about that warning.

The first also helps a desktop that has gone quiet because a thief made it drop everyone.

## Stories 5–10, with two more changes

First we make the two changes suggested above.
When a computer follows a stop, it tells its owner, and keeps telling them until they confirm it or undo it.
Until then it still asks about warnings from the computer it stopped.

### Predictions

We wrote these before changing the model.

**The two changes**

27. A thief with Alice's laptop and Carol's phone can no longer silence Carol's warning.
28. There's a price.
    If Alice's laptop follows an honest stop of the stolen phone, the thief can go on asking the laptop questions until Alice confirms the stop there.

**Story 5: Carol replaces a lost phone.**

29. Nobody is asked about the new phone.
    Everyone else is asked once about the old one, so five questions in a team of six.

**Story 6: Alice removes Bob while Bob links a laptop.**

30. The two changes don't conflict.
    Removing Bob covers the laptop, in either order, even on a computer that has never heard of it.
    Nobody is asked anything beyond the removal.

**Story 7: Carol's phone and laptop retire each other.**

31. Each teammate gets two questions.
    If they stop the phone first, the other question goes away.
32. Carol's tablet follows whichever of the two it hears first, then asks about the other.
33. Once a teammate stops the phone, nothing it signs reaches them as a question.

**Story 8: Bob links a laptop just before he hears that Carol has replaced her list.**

34. Nothing happens to Bob's laptop, because nothing in E ties it to Carol's computers.

**Story 9: Dave returns after a month and hears the thief first.**

35. If Dave believes the phone and stops Carol's laptop, hearing the truth later doesn't fully repair it.
    Alice's warning makes him ask about the phone, but nothing asks him to accept Carol's laptop again.
    His computer can show that Alice chose to keep it.
36. If he reads everyone's copies before answering, he sees both claims together.

**Story 10: the team really does split.**

37. Each side ends up with its own team and all the work from before, and no questions are left.
38. Someone who stays with both sides carries each side's new work to the other.

### Results

Eleven of the twelve predictions held, and 35 was wrong in the bad direction. (tested)

**Dave gets stuck, and nobody asks him anything.**
He believed the phone and stopped Carol's laptop.
We expected Alice's warning to make him ask about the phone.
But Alice hadn't raised a warning of her own.
She had answered Carol's laptop, and replies raise no questions.
Dave's computer ignores Carol's laptop because he told it to.
So it holds the warning and two answers from Alice that disagree with him, and it asks him nothing.
It goes on sending to the phone and the thief's laptop.
It can show the difference if he goes looking, but this comes too close to hiding a disagreement.

A small change fixes most of it.
A reply should raise a question when it answers someone whom this computer doesn't accept, because its owner may never have seen what was being answered.
On a scratch copy, Dave was then asked about the phone, and after that about accepting Carol's laptop again.
All the other stories still passed.
He still accepted the thief's laptop, until someone asks Carol what the phone had linked.
We added the change to the model [in the next round](#telling-people-what-their-computer-already-knows).

**Carol's tablet can drop both of her computers.**
Prediction 32 holds when the two stops arrive one after the other.
If they arrive together, the tablet follows both and tells her so, but asks nothing.
That is safe, and she can undo either one, but the message should say that the two computers stopped each other.

| Story | Who is asked, and how often | Whose work waits | Harm while waiting, and what the thief reads |
|---|---|---|---|
| 5. Lost phone | Each of five teammates, once | Nobody's | If the phone was only lost, none. If someone found it, everything sent until each teammate answers. |
| 6. Removal and link | Each teammate, once, about Bob | Bob's, for those who stopped him | Bob goes on reading what undecided teammates send. |
| 7. Mutual retirement | Each teammate, once or twice | Nobody's until they answer; then one computer's | The phone reads what undecided teammates send. If they believe the phone, Carol's laptop is cut off. |
| 8. Bob links during Carol's change | Nobody, about Bob's laptop | Nobody's | None |
| 9. Dave returns | Dave once, if he hears the thief first; about both computers, if he reads everything first | Carol's, if he believes the thief | The phone and the thief's laptop read all that Dave sends, with no end in sight. |
| 10. Real split | Eve, four times; the other followers, twice each | Nobody's | No thief. Eve passes each side's new work to the other. |

The counts, and who accepts whom, were tested. The harms were reasoned, except that Eve passes work on, which was tested.

## What E looks like after ten stories

**What went well.** (tested)
We never needed a rule for a conflict about a conflict.
Changes by different people don't collide, because no change depends on the state of the team.
Once Alice decides about the phone on a computer, nothing the phone signs changes that or asks her about it there.
(A later round found, and fixed, [a way around this](#vouching-for-a-new-computer) using newly linked computers.)
A split is just people accepting different computers.

**What it costs.**

- Every removal, however ordinary, asks one question of every person. (tested)
  Replacing a lost phone may be the most common case, and it asks five people in a team of six.
  Option C might save them those questions, but a thief with the phone could then drop Carol's laptop without anyone being asked. (reasoned)
- Protection is only as good as the slowest teammate.
  Until Bob acts, he passes work in both directions. (tested)
- Most of the harm came from what a computer *didn't* say:
  Bob's copies still reaching the thief, a phone's link still accepted, Dave's ignored warnings. (tested)
  E may depend more on what each computer shows its owner than on its rules.

**What E couldn't do at this point.** (reasoned)
[Vouching](#vouching-for-a-new-computer) adds it.
If the lost phone was Carol's only computer, nothing she still has can sign for the new one.
A teammate would have to vouch for it, and E has no rule for that.
Inviting a new person has the same shape, so one rule might serve both.

## Telling people what their computer already knows

In several stories a computer held something its owner needed and didn't say so.
This round makes three changes:

- A new computer inherits the stops that its owner hasn't confirmed yet, still marked as unconfirmed.
- A reply raises a question if it answers only computers that the hearer doesn't accept.
- When a computer has stopped accepting someone, it lists what still rests on them:
  the computers they linked, and the owner's decisions that followed their news.
  An item leaves the list when the owner decides about it.
  The list is a notice, and nothing changes unless the owner acts.

### Predictions

We had already tried 39–41 on a scratch copy, so they only confirm what we saw.
We wrote the others before changing the model.

39. Alice's new computer asks about Carol's warning, as the desktop that linked it does.
    Stops she had confirmed don't come back as unconfirmed.
40. Dave is asked about the phone, whichever order Alice answered in.
    He is asked about accepting Carol's laptop again only if Alice answered about it before she stopped the phone.
41. In both orders, once he stops the phone, his list shows the thief's laptop and his stop of Carol's laptop.
42. In story 4, Alice's laptop lists the thief's laptop as soon as it follows the desktop's stop.
43. A new computer shows the same list as the computer that linked it.
44. The list has a price when nothing is wrong.
    If Carol's lost phone had linked her tablet, every teammate's computers list the tablet, and deciding on one computer doesn't clear the other.
45. If Dave stops Carol's laptop after a phone call, rather than by answering a question, the list can't connect that to the phone.
46. If the thief persuades Dave to stop Carol's laptop, his list points at the good tablet that the laptop linked.
47. If Alice removes Bob, her list includes decisions she made on his honest warnings.
48. The model stays under 300 lines.

### Results

Nine of the ten predictions held. (tested)
The other, 48, missed by a line.

**A new computer needs reasons as well as answers.**
Before this round, Alice's new computer ignored Carol's warning and went on sending to the stolen phone, while the desktop that linked it asked her.
It had inherited the stop but not the fact that Alice had never confirmed it.
So each computer now keeps the change behind each of its answers, and hands those to any computer it links.
That record replaced the separate set of stopped computers, which we could work out from it.

**The list repairs Dave in either order.**
The reply rule gets him asked about the phone.
His list then shows the thief's laptop and his stop of Carol's laptop, even when Alice never said anything about that laptop.
He needs both changes: without the reply rule nothing prompts him to stop the phone, and until he does, the list is empty.

**The list also closes the gap in story 4.**
Alice's laptop used to go on sending to the thief's laptop without a word.
Now it lists that laptop as soon as it follows the desktop's stop, though it still sends there until she acts.

**The list costs the most when nothing is wrong.**
Suppose Carol's lost phone had linked her tablet, in a team of six with two computers each.
Eleven computers then list a tablet that is perfectly good.
Alice's decision on one computer doesn't clear her other one, and Carol saying "I accept my tablet" clears nobody's list but her own.
This is story 5 again, where E already asks the most.
The obvious thing to try is to show Carol's word next to the item, or let it clear the item.
But a thief holding another of Carol's computers could then vouch for his own. (reasoned)
This is close to the vouching question, so we leave it for the next round.

**The list only knows what a computer recorded.**

- If Dave stops Carol's laptop because of a phone call, his list can't connect that to the stolen phone.
- If he believes the thief, his list points at Carol's good tablet, and says nothing about the thief's laptop until he stops the phone.
- If Alice removes Bob, her list includes what he was right about.

So the list should say "you may want to look at these again", and never suggest that they are bad.

**Letting replies raise questions opens one small door.**
The phone still can't reach Alice directly after she stops it.
But if Bob believes something it says and acts on it, Alice is asked about what Bob did.
We think she should be, since it is Bob's decision by then.

We also checked whether replies could keep people answering each other forever.
In the worst case we thought of, two pairs had stopped each other and neighbours disagreed about Eve.
Three people answered once each, and then it stopped.
An answer names every differing opinion its owner has heard, so it soon names someone the next person accepts.
That is one arrangement of people, not a proof.

**Size.**
The model is exactly 300 lines, which is the point where the plan says to stop and look.
The round added 30 lines, most of them for the list.

## Vouching for a new computer

If Carol loses her only computer, nothing she still has can sign for a new one.
Someone else has to say "this is Carol's".
A new person needs the same help.

We think E can manage this without a new kind of change:

- "I accept this computer" now also says whose computer it is.
  If the hearer has never accepted that computer, it asks its owner whether to, and waits for the answer.
- The new computer starts from the voucher's answer.
  It marks every stop it takes from the voucher as unconfirmed, because its owner didn't choose them.
- A question also shows who has said the opposite, even if this computer doesn't accept them.

We also try letting Carol clear her own tablet from everyone's review list.
An item goes away while some accepted computer of the same person, one that doesn't itself rest on the stopped computer, says it accepts the item.

### Predictions

We wrote these before changing the model.

**Recovery and admission**

49. One rule serves both.
    The question says whose computer it is, and the hearer's computer knows whether that person is already in the team.
50. Recovery asks each teammate twice, once about the new computer and once about the lost one.
    With two computers each, the first question comes up on both.
51. Nobody's work waits except Carol's, and only with those who haven't answered.
52. If Alice says no to Frank, he still reads her work, because Bob gave him everything Bob holds and goes on passing hers along.
53. If Bob had stopped accepting Dave, Frank's computer starts without Dave, and says so.
54. If Alice later stops Bob, her list shows everyone he vouched for, with no new code.

**The lost computer comes back**

55. Carol's old laptop asks her about the replacement, because Bob's vouching is news to it too.
56. If she says no, that is a reply to Bob, so Alice isn't asked about it.
    That would hide a disagreement about who Carol is, and we'd have to change the rule.
57. If Alice has already stopped the old laptop, its protest reaches her computer and she isn't told.
58. Alice's computer sees the same thing whether Bob was fooled by an impostor or a thief has the old laptop.
    So no rule can choose for her, and she has to call Carol.

**Clearing the list**

59. One decision by Carol clears the tablet from all eleven computers.
60. A thief with another of Carol's computers can clear his own laptop this way, which contradicts nothing he couldn't do already by linking it from there.
    When that computer is stopped too, his laptop comes back on the list.

61. All this fits in 40 lines.

### Results

Eleven of the thirteen predictions held. (tested, except 58)
Prediction 58 follows from how the model is built: a computer sees only signed changes, and the two cases contain the same ones.
Prediction 50 was partly wrong, and 61 was wrong.

**One rule covers recovery and admission.**
Bob says "I accept this computer, and it's Carol's" or "and it's Frank's".
Each hearer's computer asks its owner, and Carol's or Frank's work waits there until they answer.
After that, the new computer can link others like anyone else's.
If two teammates say the same computer belongs to different people, the hearer shows both claims and accepts neither.

**Recovery asks for more answers than we predicted.**
In a team of six, where the others have two computers each, nine computers ask about Carol's new one.
At least five more ask about the lost phone, one for each teammate.
If a person's second computer hears about the phone before it hears their first computer's answer, it asks too.
In the run where everything arrived at once, there were 18 answers in all.

**Refusing Frank doesn't keep Alice's work from him.**
Bob gave him a copy of everything Bob held, and goes on passing Alice's new work along.
Her answer decides only what she sends him directly, and whether she takes his work directly.
The question should say so.

**Carol's old laptop can protest, but only until people stop it.**

| When Carol's old laptop says "that isn't mine" | What Alice sees |
|---|---|
| Before Alice answers Bob | The question about the new computer, with Carol's old laptop shown as saying the opposite |
| After she accepts the new computer | A question about each of the two |
| After she also stops the old laptop | Nothing, though her computer holds the protest |

The second row needed a rule we hadn't planned.
The protest is a reply to Bob, so at first nobody was asked about it, not even Bob.
Now a reply always counts when a person is speaking about their own computer.

We didn't need a rule for a conflict about a conflict to get this far.
The two computers' claims reach Alice as two ordinary questions, and she calls Carol.
The last row is where such a rule would be tempting.
If Bob was fooled, Alice should hear that protest.
If a thief has the old laptop, hearing it lets the thief go on bothering people who have already answered.
Her computer can't tell which, so we added no rule and leave the choice to a human.

**One decision by Carol now clears her tablet from all eleven computers' lists.**
We worried that this would help a thief who holds another of her computers.
It gives him little: he could already link his laptop from that computer, with no question asked.
When Alice stops that computer too, his laptop comes back on her list.

**We found an older mistake.**
Since stories 5–10, a warning from a computer that Alice had never accepted could still ask her a question.
So a thief could link one new laptop after another from the phone she had stopped, and have each of them ask her something through Bob.
We had said that nothing the phone does could reach her as a question, and that was wrong.
It's fixed, and a test covers it.

**Vouching went past its allowance.**
The model grew by 65 lines, to 365, where we had allowed about 40.
Clearing the list takes 13 of them, and the rest goes to vouching, showing who disagrees, and deciding when a reply counts.
`questions()` now has three exceptions about whose word counts, and two of the mistakes we made this round were in rules of that kind.
That is the part of E that is no longer simple.

**A quiet note might be enough for Carol's old laptop.**
We suggest showing its protest beside Alice's earlier decision, and never raising it as a new question.
That way a real Carol leaves a trace, and a thief gets no way to interrupt.
We haven't built it.

**Still unknown.**

- Bob refused Eve's removal of Dave long ago, so Frank starts with Dave accepted and isn't told that Eve disagrees. (reasoned)
- Can Bob be fooled in practice?
  Everything here rests on him checking with Carol some other way, and the software can only ask him whether he did.

## B and C together: lists that replace earlier lists

Here the team is a list of people, and each person has a list of their own computers.
Every version of a list is signed, says exactly who is on it, and names the versions it replaces.
Each computer follows one version of each list, and tells the others which.

### The rules we gave it

1. A computer accepts another if it's on the list it follows for someone who is on the team list it follows.
2. It follows a new version of a person's list without asking if one of that person's computers signed it, it adds computers and drops none, and it replaces nothing that this computer hasn't followed.
3. Otherwise, if a computer it accepts follows a version that differs from its own, it asks its owner.
   It doesn't ask about versions older than its own, or ones its owner has already answered.
4. A computer follows a shorter list without asking if another computer of the same owner does.
   This matches the rule we settled on for E.
5. A person can sign a new version of any list, including someone else's.
   It replaces every version their computer holds.

There is no rule about replies.
A computer that follows Alice's version says so, rather than signing a version of its own.

The aim is to see whether these rules stay simpler than E's, which grew three exceptions about whose word may raise a question.

### Predictions

We wrote these before building the model.

**Where it should do better than E**

62. Stopping the thief takes one question, not two.
    Carol's new list leaves out the phone and everything it linked, so there's no separate laptop to find.
63. Recovering Carol takes one question per computer, because the new list drops the lost phone and adds its replacement at once.
64. Dave gets unstuck.
    Alice follows Carol's list, he accepts Alice, and that differs from his.
65. If one computer signs two different versions at once, both show up as versions, so the difference can't be hidden.

**Where it should do the same**

66. Two people linking laptops offline need nobody.
67. Removing Bob while he links a laptop needs only the question about Bob.
68. Replacing a lost phone asks each teammate once.
69. A mistaken removal that everyone follows takes 13 answers, as in E.
70. Bob's new laptop is unaffected when Carol's list changes.
71. Once Alice drops the phone, nothing it signs reaches her as a question. Bob can be asked without end until he drops it.

**Where it should do worse**

72. If two of Carol's own computers each link another while offline, the versions cross and every teammate is asked.
    In E nobody is.
73. If Alice invites Frank while Bob invites Grace, someone has to sign a third list, and everyone is asked again.
74. Once Alice accepts Carol's replacement, the old laptop has no way to protest to her.
    In E it could, until she stopped it separately.
75. A thief with Alice's laptop can silence Carol's warning, as in E before we added an exception.

**Size**

76. The model comes in under 250 lines, against E's 365.

### Two rules we corrected

The first run showed that two of the rules above were wrong, so the results use these instead.

- **Rule 2** said a computer asks if the new version replaces anything it hasn't followed.
  Then missing one version in the middle raised a question about ordinary links.
  Now it asks only if one of the versions in between dropped somebody.
- **Rule 4** didn't apply if this computer had already followed a later version.
  Then Alice's sleeping laptop didn't follow her desktop once it had accepted something from the phone.
  Now it follows any shorter list that isn't older than its own, unless that list drops the computer itself.

### Results

Thirteen of the fifteen predictions held. (tested)
71 was wrong in the bad direction, and 76 missed: the [model](../Experiments/simple_constitution/lists.py) is 263 lines.

| | E: each computer's own answer | B and C: lists that replace lists |
|---|---|---|
| **Dropping the phone and the laptop it linked** | Two questions, or one and a review list | One question |
| **Alice's sleeping laptop, after the phone linked another** | Drops the phone, and lists the other for review | Drops both |
| **Recovering Carol, team of six** | At least 14 answers | 9 answers |
| **Replacing a lost phone, team of six** | 5 answers | 5 answers |
| **A mistaken removal that everyone followed** | 13 answers | 13 answers |
| **A real split, two against two with one between** | 8 answers | 4 answers |
| **One computer signs two different things** | Keeps the first it hears and says nothing | Shows both |
| **Two of Carol's computers each link another** | No questions | Every computer in the team asks, unless Carol signs a third list first |
| **Alice says no to dropping the phone, then Carol links more** | No more questions | A question for every later change |
| **The phone keeps linking while Bob is undecided** | Alice isn't asked | Alice is asked each time |
| **Carol's phone and laptop drop each other, and her tablet hears one first** | Follows the first, asks about the second | Follows the first and says nothing |
| **Carol's old laptop protests after Alice accepts its replacement** | Alice is asked, until she stops the old laptop | Alice isn't asked |

**Naming the whole list helps people.**
"Carol's computers are now just this laptop" settles the phone and everything it linked in one answer.
In E, Alice had to go and find the thief's laptop, and we built the review list to help her.

**It hurts when changes cross.**
Two links in E are separate facts, and both can be true.
Two lists can't both be followed, so people get asked about links that never conflicted.
It hurts for the same reason when Alice disagrees with Carol about one computer:
every later list includes the part Alice refused.

**Alice can be asked without end about a phone she dropped.**
Bob hasn't answered yet, so his computer goes on following the phone's routine additions.
Each one gives Bob a new list, which Alice's computer sees as Bob's opinion, though Bob did nothing.
This is the spine's reopening problem again, in a milder form: she is asked, but nothing changes unless she says yes.

**The simpler rule wasn't enough.**
We hoped that "ask when someone I accept follows a different list" would replace E's rules about whose word counts.
It does free Dave without any special rule.
But three cases still need exceptions like the ones E has:

- Bob's computer following something isn't the same as Bob choosing it.
- A list followed only because another of the owner's computers did shouldn't hide what the dropped computer says.
- Carol's own word about her computers should be heard, even in reply to Bob.

So the hard part seems to belong to the problem, not to E.
Any design in which people decide separately has to choose whose word is worth interrupting someone for.
E took several rounds to find its exceptions, and this model has had one, so 263 lines against 365 isn't a fair comparison.

### What this suggests

**Keep E as the baseline, and borrow two things from the lists.** (reasoned)

- **Ask about the whole list.**
  When Alice drops Carol's phone, show her all of Carol's computers and who linked each one, and let one answer cover them.
  Underneath, it can still record a separate answer for each computer, so links don't cross.
- **Point at a change instead of signing a new one.**
  In the lists model, agreeing with Alice means following her version, so nobody has to work out what a reply answers.
  E's rules about replies might get shorter this way.

We tried both [in the next section](#e-again-with-two-ideas-from-the-lists).
The first helped and the second didn't.

## E again, with two ideas from the lists

**Pointing.**
When Alice agrees with Carol's warning, her computer no longer signs a stop of its own.
It publishes its owner's answers, and each one points at the changes it answered, for or against.
A computer asks its owner when a computer it accepts agrees with a change that differs from its own answer, and its owner hasn't dealt with that change yet.
Only answers the owner gave on that computer are published, so an undecided Bob says nothing.
If someone refuses news about their own computers, their computer signs a change saying so, because nobody else can speak for them.

**One answer per person.**
When Alice is asked about any of Carol's computers, she sees all of them: which she accepts, who introduced each one, and who says to stop or accept it.
She says which ones to keep, and her computer records a separate answer for each.

### Predictions

We wrote these before changing the model.

77. Every story comes out as before, with the same number of answers.
78. The rules about replies disappear, and the model with pointing alone is shorter than 365 lines.
79. People can't keep answering each other, because an answer isn't news.
    One change asks each computer at most once.
80. If one computer links two others under the same number, both links are kept, because a change is now known by its whole content.
81. The list of what to review loses something.
    It knows whose change an answer agreed with, but not which teammate passed it on.
82. Stopping the phone and the laptop it linked takes Bob one answer.
83. Recovering Carol in a team of six takes 9 answers, as with the lists.
84. The cases where the lists did badly stay good:
    crossing links ask nobody, and one "no" doesn't bring more questions.
85. With both ideas the model is still under 365 lines.

### Results

Five of the nine predictions held.
77, 78, 83 and 85 were wrong.
The model now has the second idea, one answer per person.
We tried pointing on a scratch copy and left it out.

**Pointing made E longer, and moved its exceptions instead of removing them.**

- The model grew from 365 lines to 407.
  Each computer now had to publish its owner's answers separately from the changes they pointed at.
- The rule about replies went away, but a refusal about your own computers then needed a rule of its own.
- Dave lost a question.
  When Alice says "no, I'm keeping Carol's laptop", there is no change to point at, so his computer doesn't ask him about it.
  His review list still shows it.
- It had two real benefits.
  An answer isn't news, so one change asks each computer at most once, and people can't keep answering each other.
  And when a restored backup linked a second computer under a number already used, both links were kept.
  E could have the second benefit without pointing, by telling changes apart by their whole content; we haven't added that.

**One answer per person did what we hoped.** (tested)

| | E before | E now | The lists |
|---|---|---|---|
| **Stopping the phone and the laptop it linked** | 2 answers, or 1 and a review list | 1 | 1 |
| **Recovering Carol, team of six** | At least 14 | 10 | 9 |
| **A lost phone that had linked a good tablet, team of six** | 5, then the tablet on eleven review lists | 5, and no review lists | Not tried |
| **Two of Carol's computers each link another** | None | None | Every computer asks |
| **After Alice says no once, Carol links three more** | None | None | 3 |
| **The phone keeps linking while Bob is undecided** | Alice isn't asked | Alice isn't asked | Alice is asked each time |

Recovery takes 10 rather than 9 because Bob vouched for the new computer without stopping the old phone, so his computer asks him about it later.

E gets the benefit of whole lists without their cost, because the list exists only on the screen.
What each computer signs is still one fact about one computer.

**But the model is now 400 lines.**
The plan said to stop and look at about 300.
This is how the last 100 were spent, roughly:

- vouching, clearing the review list, and showing who disagrees: 65;
- one answer per person: 35.

Most of that is about asking people well, not about working out who is on the team.
Still, we should stop adding to E until the comparison is finished.

## All five options in all seven situations

These tables finish step 3.
The issue asks five questions, and the plan adds one.
The first four depend on the situation, so each situation has a table for them.
The other two depend mostly on the option, and come [after the tables](#could-people-handle-more-of-it).

Where the answers come from:

- **A** was run on the spine's demo devices, or is covered by its micro tests.
  The Manager doesn't use most of it.
- **B and C together** and **E** were run in the throwaway models.
- **B alone**, **C alone** and **D** have no model, so everything about them is reasoned, except where marked.
- "Answers" counts how often a person must answer, in a team of six with two computers each, unless it says otherwise.

(t) means tested and (r) means reasoned.

### 1. Ordinary offline use

Two people change the team before hearing from each other.

| | What a person does | Whose work waits | What could be lost or disclosed | What the software must establish |
|---|---|---|---|---|
| **A** | Nothing, if the changes fit. Otherwise one person settles it, and whoever followed the rejected side answers. (t) | All further team changes, until someone settles it. Apps carry on. (t) | Work built on the rejected side. (t) | That the changes fit in any order, and that each signer belonged where they built. (t) |
| **B** | Any two changes cross, so someone signs a third agreement. (r) | Team changes. (r) | A change the third agreement forgets to name. (r) | Which agreement replaces which. (r) |
| **C** | Nothing, if they concern different people's computers. (r) | Nobody's. (r) | Nothing. (r) | Which list is each person's latest. (r) |
| **B and C** | Nothing for links by different people. Two invitations cross, and need a third list. (t) | Only the new people's. (r) | Nothing. (r) | Which version each computer follows. (t) |
| **D** | The maintainer records both. (r) | Both people's, until the maintainer acts. (r) | Nothing. (r) | That the maintainer signed. (r) |
| **E** | Nothing for links. One answer for each removal or new person. (t) | Only a new person's. (t) | Nothing. (t) | Whether an accepted computer signed it. (t) |

### 2. A lost computer

First, Carol loses her phone and still has her laptop.
Then she loses her only computer.

| | What a person does | Whose work waits | What could be lost or disclosed | What the software must establish |
|---|---|---|---|---|
| **A** | Phone: Carol retires it, and nobody else answers. (t) Only computer: nothing works, because nobody may add a computer for someone else or add a member. (t, from the policy) | Only computer: Carol's, for good. (r) | Whoever has the phone can retire her laptop just as quietly. (t) | That one of Carol's computers signed. (t) |
| **B** | One answer from each computer. (r) | Carol's, with those who haven't answered. (r) | What the phone receives until each person answers. (r) | Which agreement is followed. (r) |
| **C** | Phone: nobody, if teammates follow her list unasked, but then the phone can drop her laptop. Only computer: C alone has no answer. (r) | Only computer: Carol's, for good. (r) | As in A. (r) | Which list is Carol's. (r) |
| **B and C** | Phone: 5 answers. Only computer: 9. (t) | Carol's, with those who haven't answered. (t) | As in B. (r) | Who says the new list is Carol's. (t) |
| **D** | Carol calls the maintainer. Nobody else answers. (r) | Carol's, until the maintainer acts. (r) | What the phone receives until then. (r) | That the maintainer signed. (r) |
| **E** | Phone: 5 answers. Only computer: 10. (t) | Carol's, with those who haven't answered. (t) | As in B. (r) | Who vouches for the new computer, and for whom. (t) |

### 3. Simultaneous linking

Two people each link a computer, or one person's two computers each link another.

| | What a person does | Whose work waits | What could be lost or disclosed | What the software must establish |
|---|---|---|---|---|
| **A** | Nothing, either way. (t) | Nobody's. (t) | Nothing. (t) | That the two links fit together. (t) |
| **B** | Someone signs a third agreement, either way. (r) | The new computers'. (r) | A computer it forgets. (r) | Which agreement replaces which. (r) |
| **C** | Two people: nothing. One person: they sort out their own list. (r) | One of the person's new computers. (r) | Nothing. (r) | Which list is latest. (r) |
| **B and C** | Two people: nothing. One person: they sign a third list, or every computer asks. (t) | One of the person's new computers. (t) | Nothing. (r) | As in C. (t) |
| **D** | The maintainer approves both, unless routine links are automatic. (r) | The new computers', until then. (r) | Nothing. (r) | That the maintainer signed. (r) |
| **E** | Nothing, either way. (t) | Nobody's, though new computers may need a second round. (t) | Nothing. (t) | Whether an accepted computer signed each link. (t) |

### 4. A mistaken removal

Alice removes Bob, and then everyone wants him back.

| | What a person does | Whose work waits | What could be lost or disclosed | What the software must establish |
|---|---|---|---|---|
| **A** | Nobody is asked about the removal. Anyone, even Bob, can undo it, and then every computer that followed it asks. (t) That would be 11 answers. (r) | Bob's, with everyone who has followed. (r) | Bob drops off every computer before anyone is asked. (t) | That the undoer belonged just before the removal. (t) |
| **B** | About as in B and C. (r) | Bob's, with those who agreed. (r) | Nothing. (r) | Which agreement is followed. (r) |
| **C** | Depends on how the list of people works, which C doesn't say. (r) | Unknown. | Unknown. | Unknown. |
| **B and C** | 13 answers if everyone followed. If Alice corrects it before anyone answers, one. (t) | Bob's, with those who agreed. (t) | Nothing. (r) | Whether an old version has been replaced. (t) |
| **D** | The maintainer reverses it. Nobody else answers. (r) | Bob's, until then. (r) | Bob drops off every computer before anyone is asked. (r) | That the maintainer signed. (r) |
| **E** | 13 answers if everyone followed. If Alice corrects it before anyone answers, one. (t) | Bob's, with those who agreed. (t) | Nothing. Bob's work waits. (t) | Which of Alice's answers is her latest. (t) |

### 5. An unreachable teammate

Dave is away for a month while the others make changes.

| | What a person does | Whose work waits | What could be lost or disclosed | What the software must establish |
|---|---|---|---|---|
| **A** | Nobody waits for Dave. When he returns, his computer catches up, and asks him if it had followed something since rejected. (t) | Nobody's. (t) | Work he built on something since rejected. (t) | Every change since he left, in order. (t) |
| **B** | Nobody waits. He answers if the new agreement drops someone. (r) | Nobody's. (r) | Changes he made that the agreement doesn't name. (r) | That the agreement replaces his. (r) |
| **C** | As in B, for each list. (r) | Nobody's. (r) | Nothing. (r) | Each person's latest list. (r) |
| **B and C** | As in B. If he hears the thief first, he answers twice and ends up right. (t) | Nobody's. (t) | What he sends the thief meanwhile. (r) | Which version each teammate follows. (t) |
| **D** | Nothing, unless Dave is the maintainer. Then nobody can change the team until he returns or is replaced. (r) | If he is the maintainer, everyone's team changes. (r) | Nothing. (r) | That the maintainer signed. (r) |
| **E** | As in B and C. (t) | Nobody's. (t) | What he sends the thief meanwhile. (r) | Who his teammates accept now, and why. (t) |

### 6. A compromised device

A thief has Carol's phone, and the phone and her laptop each drop the other.
In every option someone has to call Carol, and whatever the phone already received is disclosed.

| | What a person does | Whose work waits | What could be lost or disclosed | What the software must establish |
|---|---|---|---|---|
| **A** | One person settles it, and those who followed the phone answer. Then again each time the phone signs something new from an old point. (t) | Everyone's team changes, each time. (t) | If only the phone's change arrives, every computer drops Carol's laptop without asking. (t) | That each signer belonged at the point they built on. This is what lets the thief back in. (t) |
| **B** | One answer from each computer, once it has an agreement signed after the call. (r) | Team changes, until then. (r) | What the phone receives from those who haven't answered. (r) | Who may sign the agreement. (r) |
| **C** | Carol's own computers disagree, so C needs a teammate's word. (r) | Changes to Carol's list. (r) | As in B. (r) | Which list is Carol's. (r) |
| **B and C** | One answer each. The phone can go on asking Alice through an undecided Bob. (t) | Nobody's. (t) | As in B, including what Bob passes on. (r) | Which version each teammate chose, and not just which their computer followed. (t) |
| **D** | The maintainer records Carol's answer. If the thief has the maintainer's computer, the others need another option to recover. (r) | Changes to Carol's computers. (r) | If it's the maintainer's computer, the whole record. (r) | That the maintainer signed, and is still the maintainer. (r) |
| **E** | One answer each. The phone can go on asking Bob until he answers about it, but not Alice. (t) | Nobody's. (t) | What the phone receives from those who haven't answered, including what Bob passes on. (t) | Whose word may raise a question. (t) |

### 7. A genuine split

Alice and Bob part from Carol and Dave.
Eve would like to stay with both.

| | What a person does | Whose work waits | What could be lost or disclosed | What the software must establish |
|---|---|---|---|---|
| **A** | Each side settles it its own way and refuses the other's. (t) Eve has to pick a side, or stay paused. (t for picking) | Eve's team changes, until she picks. (t) | Nothing tells the other side. (t) | Which settlement this computer follows. (t) |
| **B** | As in B and C. (r) | Nobody's. (r) | As in B and C. (r) | Which agreement is followed. (r) |
| **C** | Depends on the list of people, as in 4. | Unknown. | Unknown. | Unknown. |
| **B and C** | 4 answers in a team of five. Eve can stay with both. (t) | Nobody's. (t) | Eve carries each side's work to the other. (r) | Which version each computer follows. (t) |
| **D** | The side without the maintainer needs a new one. (r) | That side's team changes. (r) | As in B and C, if Eve stays with both. (r) | Who the maintainer is, which is what they disagree about. (r) |
| **E** | 8 answers in a team of five. Eve can stay with both. (t) | Nobody's. (t) | Eve carries each side's work to the other. (t) | Whom each computer accepts. (t) |

We measured E's 8 before one answer could cover several of a person's computers.
That wouldn't change it, since the answers are about different people.

### Could people handle more of it?

| Situation | |
|---|---|
| **1 and 3. Offline changes and links** | No. Links should need nobody, and an option that asks about them is asking too much. |
| **2. A lost computer** | Only people can say whether the person asking is Carol. The software can make that one question instead of several. |
| **4. A mistaken removal** | Yes. If people talk before they answer, almost nobody has to. That works only if computers ask before they act on a removal, which A doesn't. |
| **5. An unreachable teammate** | Yes, as long as nobody has to wait for them. |
| **6. A compromised device** | They must. No option can tell the thief from Carol. |
| **7. A split** | They must. The software only has to keep both sides working. |

All of this is reasoned.

### Which computer applies each rule, and what if another doesn't?

| | |
|---|---|
| **A** | Every computer works out the same team from the same history. One that refuses a settlement parts from the others, and nothing tells them. (t) |
| **B** | Every computer chooses which agreement to follow. One that follows another is outside the team as the others see it. (r) |
| **C** | Each person's computers keep their list, and teammates choose whether to follow it. One that doesn't goes on sending to the old list. (r) |
| **B and C** | Each computer chooses a version of each list, and tells the others. (t) |
| **D** | Everyone's computer accepts only the maintainer's changes. One that stops doing so has left the team as the others see it. (r) |
| **E** | Each computer applies its own owner's answers to what it accepts and sends. One that differs carries on. Once its owner's answer reaches you, your computer lists the difference; until then it can only say that they haven't answered. (t) |

### What the comparison says

**A asks the fewest questions, for a bad reason.**
It follows removals and retirements without asking.
So one mistake, or one stolen phone, drops someone from every computer before anybody is asked, and the questions come afterwards.
It also has no way to recover someone's only computer or bring in a new member, so A would have to grow to match what E does now.

**B alone is worse than B and C together everywhere we looked.** (r)
C alone doesn't say how the list of people works, or how someone recovers.

**D is the cheapest in ordinary use, and the worst when it fails.** (r)
Removals, recoveries and mistakes cost one person's attention.
But everyone waits for that person, and a thief with their computer controls the whole record.

**E handles every situation, and its cost is in answers.**
A removal or a lost computer asks every person once, and some people on both of their computers.

**E could borrow D's advantage.** (r)
A person could tell their computer "follow Carol's answers about who is on the team".
That would be their own choice, on their own computer, and they could end it at any time.
Nobody would need Carol to be there, since anyone could still answer for themselves.
But a thief with Carol's computer could then act for everyone who follows it, so it needs the same care as following your own computers' stops.
E already has most of what this would need.
We haven't tried it, and it can wait until people complain about the questions.

**The comparison favors E.**
Step 4 then looked for cases in the spine's micro tests that E hides or gets wrong, and [found some](#attacking-e).
The tables above describe E with the list of differences that came out of that work.

## Attacking E

This is step 4 of the plan.
We went through the spine's 194 micro tests and the stuck cases in [the settlement sketch](../Documentation/crypto/settling-disagreements.md), and asked what each one becomes in E.
We also ran 3,000 short random histories, looking for one thing:
a teammate's current answer that differs from yours, where your computer never showed you.
We have since replaced that check with [a better one](#checking-the-list).

The [attacks](../Experiments/simple_constitution/test_attacks.py) are micro tests, and most of them pin something E gets wrong today.

### Group 1: it can't happen in E

E has no settlements, no joins, and no change that builds on another person's change.
So these have nothing to become:

- two settlements that compete, match, overlap, or reject what the other rests on;
- withdrawing a settlement, and getting stuck because you can't;
- a team paused until someone settles something, or paused again by a leftover;
- too many combinations to check, and late changes that need a bigger join;
- a thief reopening a settled question by building on an old point;
- losing Carol's tablet because it was linked after a laptop that Alice rejected. (t)

Most of the spine's tests about views, settlements and identical settlements are here.

### Group 2: it can happen, and a person can sort it out

| Case | Who must act | Can a thief keep asking? |
|---|---|---|
| **Alice removes Bob while he links a laptop** | Each teammate, once (t) | No thief here |
| **The phone and the laptop drop each other** | Each teammate, once (t) | Only people who haven't answered about the phone (t) |
| **A warning arrives before the link it warns about** | Each teammate, once, but the thief's laptop is accepted meanwhile (t) | As above |
| **Someone returns after a long time** | That person, once or twice (t) | As above |
| **Two people independently make the same decision** | Nobody (t) | No |
| **Everyone has stopped Bob, and he has a last word** | Bob, who has to phone someone (r) | No |

### Group 3: E hides it, or does harm before anyone can act

**Differences that raise no question.** (t)

When we ran these attacks, nobody was shown any of them.
[The list](#one-idea-covers-the-hidden-differences) now shows all four.

- **Carol's laptop isn't told that her phone has stopped it.**
  The laptop holds the news and says nothing.
  Carol would be the first to know something was wrong, so this is the worst of them.
- **Alice isn't told that Dave refused her correction.**
  She thinks Bob is back, and Dave still leaves him out.
- **Alice isn't told that Carol still stops Bob**, if they had agreed and Alice then changed her mind.
- **Alice and Carol each give way to the other, and swap places.**
  Neither is told.
  The spine has the same problem, but it stops and asks.

In all four, E asked nothing because the news was a reply, or was about the person holding it, or had already been marked as dealt with.
E stays quiet so that people aren't asked too often, and without the list it was too quiet.
The software may keep a question to itself, but it must not hide a disagreement.

**Things taken in or dropped without a word.** (t)

- **A restored backup loses Carol's warning.**
  Her restored laptop signs a warning under a number it had already used, and Alice's computer drops it.
- **The phone claims Bob's new laptop.**
  If Alice hears the phone's claim first, she records the laptop as Carol's, and Bob's own link is ignored.
  When she stops Carol's computers, she cuts off Bob's laptop.
- **Accepting the phone again brings in everything it linked meanwhile.**
  The same rule usefully brings back Bob's laptop after a mistaken removal.
- **A newcomer believes whatever the voucher says.**
  Bob's computer can tell Frank that the thief's laptop is Alice's, and nothing signed backs that up.
  The spine is better here, because Frank could check the signed history.
- **If two teammates name different owners for a computer, Alice can't answer the question.**
  In the model, answering fails.
  Accepting it does nothing.

### Three plain mistakes, now fixed

Keeping one of Carol's computers did nothing if Alice had stopped Carol as a person.
And a warning from a computer known only from a stop could crash the model.
The random histories found both.

A teammate found the third, which came from our fix to the first.
Alice stops Carol as a person, and Carol's stolen phone links the thief's laptop.
Alice then decides to keep only Carol's own laptop.
Her computer accepted Carol first and stopped the phone second, and in between it accepted the thief's laptop, which it had never shown her.
It also took in the work the phone had sent her.
Now it stops the phone first.

The random histories missed this one: 10,177 random decisions came out the same with and without the fix.
**So the real design needs this rule: a computer applies its owner's whole decision before it acts on anything that decision allows.**

### One idea covers the hidden differences

**Always show where people you accept differ from you, without asking.**
It is one list, worked out from what the computer already holds.
Questions stay as rare as they are now.
A thief can put things on the list only through a computer that you still accept, and nothing on it interrupts anyone.

The list is now in the model.
Each entry says who will be left out or included, and then why:

> Dave's desktop last reported that it was excluding Bob's laptop, because Dave stopped accepting Bob.
> Your computer includes it.

"Last reported" matters.
Alice's computer knows what Dave's computer last told it.
It doesn't know what Dave thinks now, or whether his other computers agree.

Our first version compared what people had said, and that was wrong in both directions.
If Alice had stopped Carol, and Dave had stopped only Carol's laptop, it listed a difference, though both exclude the laptop.
If Dave then accepted the laptop again, it listed nothing, though they now differ.
We had reported that it caught all 522 hidden differences in the random histories.
But that check used the list's own idea of a difference, so it couldn't find this mistake.

### Checking the list

The [random histories](../Experiments/simple_constitution/random_histories.py) are now kept with the model, and the same command always runs the same ones.
They compare each list with whom the other computer really accepted just after the last change of its that had arrived.
The list doesn't use that information, so the check can disagree with it.

In 3,000 histories, among computers that had signed something: (t)

| | |
|---|---|
| Real differences on the list | 4,853 |
| Of those, never raised as a question | 962 |
| Not listed: the other computer hadn't heard of the one in question | 15,357 |
| Not listed: this computer stopped someone, and the other hasn't said anything about it | 8,495 |
| Not listed: the other took a stop from its owner's other computer, and signed nothing itself | 149 |
| Listed wrongly, because the other hadn't heard of the computer in question, or took a stop as above | 39 |
| Wrong for any other reason | 0 |

The counts depend on how the random histories are made, so they don't say how common any of this would be.
They do show what the list can promise: **it shows every difference that people have reported, and it can't show what they haven't.**

That leaves 8,495 cases that matter to someone about to share work.
Alice has stopped the phone, and Bob hasn't said whether he has.
Her computer mustn't leave that blank, since silence looks like agreement.
It can already tell "hasn't heard" from "has heard and hasn't answered", if it has Bob's latest copy, so the screen should say which.

The second group needs other fixes, none tried:

| Hole | A likely fix |
|---|---|
| Restored backup | Tell changes apart by their whole content, and show it when one computer signs two under the same number. |
| Claiming someone's computer | The new computer signs its own link too, so nobody can claim it without its agreement. |
| Accepting the phone again | Show what it linked meanwhile, and let the person choose in the same answer. |
| Newcomer | Give the newcomer the signed changes behind each computer, and have them check the founding list with a second person. |
| Two owners | Ask which one, or neither. |

None of these needs a rule for a conflict about a conflict.

### What we didn't cover

- **Replacing a computer's own encryption key.**
  The spine has rules for it, and two replacements that cross pause delivery.
  E's model has no keys.
- **A teammate who leaves changes out of what they pass on.**
  Alice's computer could notice a missing number, but doesn't look.
- **The spine tests about signatures, encoding, storage and explaining a history.**
  Any design still needs those checks.

The random histories start with four people and six computers, and have 30 steps each.
They look for differences that aren't listed, and for computers that one answer lets in without the owner choosing them.
They don't look for every kind of harm.
