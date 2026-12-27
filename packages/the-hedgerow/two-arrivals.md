# One post reaches the book club twice

Can a reader tell whose advice they are passing along?
Try this with three teams, one text post and two people who disagree.
The first experiment can use paper cards and a person playing the Hub.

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

| Record | What the person signs | Where the app first writes it |
| --- | --- | --- |
| P | Alice's text and origin context | School Parents |
| B | Bob's carry of P from School Parents to Book Club, with his stance and note | Book Club |
| D | Dee's carry of P from School Parents to Book Club, with her stance and note | Book Club |
| J | Jo's carry of P along path P → D from Book Club to Gardeners, with Jo's stance and note | Gardeners |

Each carry binds the whole preceding path, including the earlier notes.
Jo's app copies P and D into Gardeners along with J.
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
- Replace D with B under J.
  Even though the text and team names still match, the Hub should reject the altered path.
  Keep the original P → B available in Book Club.

## What the Hub can tell Jo

[Hub sessions](../small-sea-hub/spec.md#sessions) cover one berth each.
Jo's app reads through the Book Club session and publishes through the Gardeners session.
It checks both sessions with `GET /session/info` before offering the carry.
If the participant IDs differ, the app must not use one person's access to read and another's to carry.
Matching IDs help Jo choose accounts locally.
Gardeners needs evidence it can check independently.

Start with a Gardeners reader who receives J in a commit signed by Jo.
Ask two questions separately.

1. **Can I accept this Gardeners commit?**
   Today's Hub answers through `POST /session/verify`.
   If it returns `needs_decision`, the reader can decide about that exact commit.
   Accepting it says nothing about Dee.
2. **Can I check the story inside it?**
   The reader needs the Hub to check Alice's authorship, each signed link, and whether the same carrier had standing on both sides of each crossing under the relevant policies.
   Even a perfectly good Gardeners commit could contain a made-up story about Book Club.
   The Hub lacks this second operation.

A [Constitution basis](../../architecture.md#constitution-bases) names a view that may have several heads.
Signing a reference to that view tells us which view the signer claimed.
It cannot establish that the view recognized the signer as a carrier.
Sending the underlying team history to strangers would also expose bystanders.
Leave the evidence format open and keep the app out of Core.

For the trial, have the person playing the Hub give three different answers about the same otherwise accepted commit.
These are fixture choices, not claims about what the software verifies today.

| Hub's answer about the path | What the reader can do in this trial |
| --- | --- |
| All links and standing check out | Read the card and carry it onward. |
| Jo signed the carry, but I can't establish Dee's standing in School Parents | Inspect the copy in review with that explanation. Keep it out of the feed and pause onward carrying. |
| Jo signed a different path | Set the damaged copy aside. Show which link failed in review. |

Ask the reader what they would do in the middle case.
If they would read something Jo brought them on Jo's word alone, ask whether they would also put their name on the next crossing.
Those are separate decisions.
Neither decision supplies the missing evidence.

## What to learn before building sync

Have Jo predict what Gardeners will receive, then give another person only the outgoing card.
Ask who wrote the offer, who questioned it, who brought it here, and whether they know if anyone else carried it.
Record the first answer each person gives and which part of the card they point to.

If Jo sends the wrong note, change where the carry starts.
If the recipient thinks Book Club endorsed the offer, change how the card names the people and teams.
If both people understand the path but the missing evidence routinely stops them, the next experiment needs to answer what evidence a stranger can actually obtain.
A working upload between two berths would leave that question open.
