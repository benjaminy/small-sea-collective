# Can Kim follow a question back through The Hedgerow?

A week after Jo brings the apple tree offer to Gardeners, Kim is about to rent a truck.
“Jo, could you check whether the school will let us take the trees on Saturday?
I need to know by Thursday.”

**Can Jo find the right person to ask, and can Kim get an answer worth acting on, without routinely publishing the chain of evidence?**

The [first five steps](../Documentation/crypto/live-and-carried.md) are done.
Reopen just [the three-team experiment](../Experiments/hedgerow/README.md).
Keep its ordinary cards and the choice to [leave a name out](../packages/the-hedgerow/two-arrivals.md#leave-my-name-out).

## 6. Try asking first

Start with the cards each person actually has.
Use a conversation for the requests and replies.
Give each person only their own installation and what the others choose to tell them.

1. Kim sees “To find out more, ask Jo.”
   Ask Kim what would justify booking the truck and what Jo may repeat about Kim and Gardeners.
2. Jo can answer from memory, check the Book Club copy, ask Dee, or decline.
   Would Jo spend a favour with Dee on this question?
   What does Jo need to tell Dee to get a useful answer?
3. Dee makes the same choice about asking Alice.
   Alice can confirm, correct, decline, or offer a direct introduction.
   Ask what she is willing to have passed back, to whom and under what name.
4. Pass the answer back one person at a time.
   Ask Kim again about the truck.
   Record whose word Kim relied on and whether anyone learned more about another team than the speaker intended.

Try three variations.

- Alice and Dee both took credit.
  Alice confirms her original words but says the school has since changed its mind.
- Both asked to leave their names out.
  Jo also dropped Dee's note.
  Can Kim get an answer without learning either name?
  Can Alice agree to be named to Kim this once without changing the circulating post?
- Dee has left Book Club or declines to ask.
  Jo may still have the old card.
  Show what Jo can check and where the inquiry stops.
  Leave Kim to decide whether to risk the rental fee or miss the truck.
  Nobody automatically contacts Bob, identifies Alice or treats silence as a denial.

**Ready to run, and not run yet:** [Ask Jo](../Experiments/hedgerow/ask-jo.md) has the parts, the three variations and what to write down.
It also asks the questions for step 8.

## 7. Can Jo remember which arrival it was?

Bob and Dee brought the same post into Book Club.
[The app](../Experiments/hedgerow/hedgerow.py) keeps the post ID, gives Jo's carry a fresh ID and leaves out the incoming card ID.
With the earlier note removed, either arrival can produce the same outgoing words.
The existing [micro test](../Experiments/hedgerow/test_hedgerow.py) even checks that Dee's card ID stays out of Gardeners.

Restart Jo's app before Kim asks.
Try to find the exact arrival Jo chose using only Jo's saved work.
Repeat for Dee finding Alice's post.
If the evidence is ambiguous, say so and ask the carrier.
Never pick a path by matching the text, a display name or the shared post ID.

If the missing link matters to the conversation, try the smallest local record that helps.
For example, on Jo's device remember which Book Club arrival Jo chose for this Gardeners card.
Keep it outside both published repositories.
Consider what someone with access to Jo's device could now learn.
Leave recovery on a second device open.

Extend the local experiment only as far as needed to demonstrate the result.
Check that two otherwise indistinguishable carries lead back to the right arrivals after restart, or that the app admits when it can't tell.
Try losing the local record.
Check the published copies for any new identifying details, including a reference back to the other team.
A private reminder helps Jo find Dee.
It proves nothing to Kim.

**What we found:** Jo couldn't always tell, and now can.
Jo's computer keeps a private reminder of each arrival carried, down to the signed commit.
If the reminder is lost, the app says that it doesn't know.
The [README](../Experiments/hedgerow/README.md#can-kim-follow-a-question-back) has the details and the costs.

## 8. When would evidence change the answer?

Give Kim one reason to ask for more than Jo's word.
Try a disputed quotation alongside the question about permission.
For each, ask which of these would settle it.

- Jo checks the old signed Book Club commit and reports what Dee wrote.
- Dee checks the original signed School Parents commit and reports what Alice wrote.
- Alice makes a fresh statement for Kim today.
- Kim can independently check a particular earlier statement or handoff.

For the last two, sketch what the willing participants would have to disclose and how Kim's own Hub could know whose key it was.
A fresh confirmation doesn't establish the exact wording last week.
Even a fully verified chain of quotations doesn't establish that Alice speaks for the school.
If two accounts disagree, keep both and let Kim decide.

Record the smallest unanswered question in the experiment README, along with the cards used, who actually saw them and what changed their decision.
Distinguish what a device checked, what a person reported and what we only acted out.
If nobody needs additional proof, stop there.
If someone does, describe the specific claim worth checking and the evidence that would change their decision before proposing any new Hub operation.
Leave messaging, automatic requests and portable proof formats out of this trial.
