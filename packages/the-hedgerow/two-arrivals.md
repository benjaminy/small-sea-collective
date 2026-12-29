# One post reaches the book club twice

Can a reader tell whose advice they are passing along?
Try this with three teams, one text post and two people who disagree.
The first experiment can use paper cards and a person playing the Hub.

The cards in the first two sections name everyone, as if they had all taken credit.
[Leave my name out](#leave-my-name-out) then tries the usual case, where some haven't.

## What Jo sees

Alice posts in School Parents.
Bob and Dee both belong to School Parents and Book Club.
Each independently carries Alice's post into Book Club.
Jo belongs to Book Club and Gardeners, and has never been in School Parents.

> **Alice · School Parents**\
> Free apple trees at the school gate on Saturday.
> Bring a bag!
>
> **Brought to Book Club from School Parents**\
> **Bob · Opportunity** — We could plant these outside the library.\
> **Dee · Question** — Does the school mean families only?
> I'll ask.

Give Jo a task before explaining the controls.
“Ask Gardeners for help with Dee's question.
Show me what they'll see.”

Try putting **Carry** beside each note, including beside the stance when someone leaves no note.
A single button on Alice's post would force the app to choose a path or ask Jo to choose one later.
Once Jo picks Dee, show the outgoing copy with a single destination and let Jo add a stance and note.

> **To Gardeners**\
> **Alice · School Parents**\
> Free apple trees at the school gate on Saturday.
> Bring a bag!
>
> **Dee · School Parents → Book Club · Question**\
> Does the school mean families only?
> I'll ask.
>
> **Jo · Book Club → Gardeners · Question**\
> Does anyone here know the organiser?
>
> **Carry to Gardeners**

Gardeners can carry all three contributions onward.
Bob's note stays behind.
So does anything Book Club wrote as a local annotation, even an answer to Dee's question.
If Jo wants that answer to travel, Jo has to decide what to say in their own name.

Now reverse the task.
Ask Jo to pass on Bob's planting idea.
Can Jo see that doing so leaves out Dee's warning?
The path tells Gardeners how this copy got here.
It cannot tell them whether everyone who saw the post agreed.
If people expect the warning to travel too, try showing the omitted notes beside the preview before considering a relay with multiple parents.

## What the app keeps

For this trial, give each authored post and each deliberate carry its own stable identity.
Use letters on the cards.
Two authors pasting the same words make two posts.

| Record | What it says | Where the app first writes it |
| --- | --- | --- |
| P | Alice's text and origin context | School Parents |
| B | Bob's carry of P from School Parents to Book Club, with his stance and note | Book Club |
| D | Dee's carry of P from School Parents to Book Club, with her stance and note | Book Club |
| J | Jo's carry of P along path P → D from Book Club to Gardeners, with Jo's stance and note | Gardeners |

Jo's app copies P and D into Gardeners along with J, leaving out any names it was asked to.
Jo's signed commit there covers all three.
A Gardeners reader can open the post while School Parents and Book Club are offline.
The reader needs no session in either team.
Jo writes nothing back into Book Club to announce the destination.

Within each receiving team, decide which paths the reader may see **before** grouping them by post.
Keep the receiving team on each group in the mixed feed.
A reader in both Book Club and Gardeners could see two groups for P.
Try that duplication before trying to combine groups with different rules about what to show.

Run these variations with the same cards.

- Deliver D, B, then D again.
  Book Club shows two carries.
  Dee appears once in the history of who brought things into Book Club.
  A retry sends the same signed act even if the Hub packages it in a fresh upload.
- Hold B for review and deliver D.
  Jo sees Dee alone, with no hint of a second arrival in the feed.
  Releasing B later leaves J unchanged.
- Hide P in Book Club.
  Both Book Club carries disappear there.
  Gardeners still has P → D → J.
- Replace D with B under J by mistake, leaving the signed bytes of J alone.
  Jo's commit covers the whole copy, so a swap made after Jo signed shows up as a bad signature.
  A swap that Jo's own app made before signing doesn't, and only somebody from Book Club could notice.

## Leave my name out

People can answer to their teammates without being named to everyone else.
So whoever writes or carries a post also [chooses](README.md#credit-beyond-your-own-team) what the next team is told: **leave my name out**, which is the default, or **give me credit**.

Say that Alice leaves her name out, Bob takes credit and Dee leaves hers out.
Book Club sees this.

> **Someone, in another team**\
> Free apple trees at the school gate on Saturday.
> Bring a bag!
>
> **Bob · Opportunity** — We could plant these outside the library.\
> **Dee · Question** — Does the school mean families only?
> I'll ask.

Everyone here knows Bob and Dee, so both are named whatever they chose.
Their choices take effect when Jo carries one of them onward.
Gardeners gets one of these.

> **Someone, in another team**\
> Free apple trees at the school gate on Saturday.
> Bring a bag!
>
> **Bob · Book Club · Opportunity**\
> We could plant these outside the library.
>
> **Jo · Question** — Does anyone here know the organiser?

> **Someone, in another team**\
> Free apple trees at the school gate on Saturday.
> Bring a bag!
>
> **Someone, in another team · Question**\
> Does the school mean families only?
> I'll ask.
>
> **Jo · Question** — Does anyone here know the organiser?\
> *To find out more, ask Jo.*

What this turned up:

- **A person and the team they spoke in go together.**
  "Dee · School Parents → Book Club" would have told Gardeners which team Alice is in, after she asked to be left out.
  So each line names one person and the team where they said it, or neither.
- **One person's credit can say something about another.**
  "Bob · Book Club" tells Gardeners that Jo is in Book Club.
  Jo sees the outgoing card, and may leave out more than Bob asked.
- **Notes can give people away, or stop making sense.**
  "I'll ask" means little when nobody knows who said it.
  Jo should be able to drop Dee's note, or say it in Jo's own words.
- **Jo's app still has to see that Bob and Dee brought the same post.**
  The post's ID does that.
  It should be random, because one made from Alice's name or key would let someone test a guess.
  Nothing proves that two copies with one ID match, so if the words differ, the app shows both.
  The ID has a cost: anyone who sees two copies can tell that they're the same post, even if nobody is named.
  The same words would usually show that anyway.
- **Group arrivals for reading, but carry only one.**
  Say that Alice takes credit, Bob names her, and Dee leaves her out.
  Jo sees both arrivals together, and that's fine, because Alice agreed to be named.
  If Jo carries Dee's, it goes on as it arrived.
  The app adds nothing from Bob's, or it would undo Dee's discretion.
- **Everyone in School Parents still recognizes the post.**
  A Gardeners reader who is also there knows that Alice wrote it.
  That's fine, because Alice told that team herself.

Ask someone playing Jo to predict each outgoing card before turning it over.
Then ask a Gardeners reader whom they would go to with a question.

## Whose word is it?

These cards name everyone again, because a name raises the harder question of whether to believe it.

Jo was never in School Parents.
Jo's Hub knows Dee, because Dee is in Book Club.
It has no records of School Parents, so it can't check that Dee belongs there, or that Alice exists.
The Gardeners reader is one step further away: their Hub knows Jo, and nobody else on the card.

That's how word of mouth works.
So the card should say whose word each line rests on.

> **Jo brought this to Gardeners**\
> *You know Jo. Your computer checked that Jo sent this.*
>
> **Dee · School Parents → Book Club · Question**\
> Does the school mean families only?
> I'll ask.\
> *Jo says Dee wrote this.*
>
> **Alice · School Parents**\
> Free apple trees at the school gate on Saturday.
> Bring a bag!\
> *Jo says that Dee says Alice wrote this.*

[Hub sessions](../small-sea-hub/spec.md#sessions) cover one berth each.
Jo's app reads through the Book Club session and publishes through the Gardeners session.
It checks both with `GET /session/info` before offering the carry.
If the participant IDs differ, the app must not use one person's access to read and another's to carry.

### Three amounts of evidence

**Jo's word.**
Jo's copy quotes the earlier lines inside an ordinary signed Gardeners commit.
Today's Hub already checks that commit with `POST /session/verify`, so this needs nothing new.
The path is Jo's claim.

**The original signatures come too.**
This is only possible for people who take credit, because a signature identifies its author.
Alice's post and Dee's carry each keep their author's signature.
That doesn't help a reader who knows only Jo.
On this one card they would see good signatures by two keys that mean nothing to them, and a dishonest Jo could have made both.
Over months, the same key arriving through carriers who don't know each other would suggest one author.
It would also let readers link that author's posts, so we aren't building on it yet.
It helps a reader who also belongs to School Parents or Book Club, because their Hub can say whose key it is.
It also catches an honest mistake, such as one path's note landing on another, provided the reader's app checks.
The Hub can't do this yet: it signs only whole Git commits, and checks them only for the session's own team and berth.
Signing the source and the destination together would stop someone lifting Dee's carry into a third team, but would also name both teams.
We've put this off until the first version shows a need for it.

**Evidence for strangers.**
Something would have to convince a Gardeners reader that Dee belonged to School Parents, without Jo's word for it.
A [Constitution basis](../../architecture.md#constitution-bases) names the view a signer claimed, not whether that view recognized them.
Sending the records behind it would expose everyone else in the team.
We leave this alone until someone needs it.

The same limit applies to showing that Dee is one person in two teams.
If she signs with her keys from both, Jo still has only her word that the School Parents key is hers there.
Only a School Parents reader learns more.

### Try to fool a reader

Give the same card to different people and ask what they think it proves.

- **Dee made Alice up.**
  Neither Jo nor the reader can tell.
- **Alice is real, and Dee made up her words.**
  One reader also belongs to School Parents, which Jo doesn't know.
  With only quotes, that reader can look for the post there and not find it, which might only mean that it hasn't arrived.
  With the original signatures, their Hub can say that the signature isn't Alice's.
  Their app should ask through its School Parents session, so that each session answers only for its own team.
- **Gardeners has its own Alice.**
  Her card would show the same name.
  Nothing we have connects the two, or says that they're different people.
  Does "Alice · School Parents" stop a reader from assuming?
- **Jo changed Dee's note.**
  Only someone from Book Club can tell.

### Two questions

1. Would you read this on Jo's word?
2. Would you put your own name on carrying it further?

We're going ahead on yes to both, so the card labels an unproven earlier step and nothing pauses.
That is a working assumption: the project owner hasn't answered these two directly.
Ask people who haven't heard any of this.
If they say no to the second, every card like this one would have to stop for a decision, because no reader in this story can check the earlier steps.
Then stronger evidence might be worth its cost.

## What to learn before building sync

Have Jo predict what Gardeners will receive, then give another person only the outgoing card.
Ask who wrote the offer, who questioned it, who brought it here, and whether they know if anyone else carried it.
Record the first answer each person gives and which part of the card they point to.

If Jo sends the wrong note, change where the carry starts.
If the recipient thinks Book Club endorsed the offer, change how the card names the people and teams.
If both people understand the path but the missing evidence routinely stops them, the next experiment needs to answer what evidence a stranger can actually obtain.
A working upload between two berths would leave that question open.
