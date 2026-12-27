# Where is everybody?

On Wednesday morning, Alice sees two faces beside her change and one beside a different change.
By lunch, she has combined both changes and the disagreement is still there.

This is a second paper walkthrough of the [garden club forge](forge-review.md).
Alice, Bob and Carol have until Saturday to get a printable list of garden beds into the hands of the volunteers.
Each developer has a clone.
The forge opens on a conversation beside their [independent histories](../../architecture.md#no-team-server).

## What moves a face?

Tap a face to read the claim behind it.

> **Bob · Garden report**\
> “I’m using this version.”\
> Your laptop received Bob’s update on Tuesday at 09:12.\
> **Compare with mine** · **Show Bob’s earlier choices**

For this experiment each person shares one position for this project.
**Use this version** changes my local working copy.
**Share my position** publishes the commit I chose and my statement about it.
I can also publish a proposal for discussion without moving my face.

The forge automatically retrieves comments, commit summaries and signed position updates through the Hub.
My screen moves Bob's face when it verifies his next statement.
Bob can do that without waiting for me to be online.
I choose when to fetch source and when to change my copy.
Before fetching source, I can see who named a revision and the history they reported.
I need to fetch and verify the commits to check that history myself.

In the screens below, circles with initials stand for faces.
The arrow marks the checkout on the device in front of me.
Letters beside dots stand for commits.
Read the history from the bottom up.

## Monday · A small improvement

Alice spends the morning answering questions like “Who’s looking after the asparagus bed?”
She sorts the printed report alphabetically, tries it at the front desk and shares her position.

```text
Alice’s laptop                                      Mon 11:20

→ ● N   Sort beds by name                     Ⓐ
  │     Alice   I can find Asparagus on page one now.
  │             Bob, would you try this at the desk?
  │
  ● H   Print beds in walking order           Ⓑ Ⓒ

        Last update from Carol received Friday
```

Bob's laptop picks up the invitation while he's working on something else.

> **Alice is using N · Sort beds by name**\
> You haven’t fetched N. Your copy is H.\
> **Fetch and compare** · **Reply**

Bob fetches N, reads the diff and clicks **Use this version**.
He hasn't tried printing yet.

```text
Bob’s laptop                                        Mon 16:05

→ ● N   Sort beds by name                     Ⓐ
  │     You’re trying N. You last shared H.
  ● H   Print beds in walking order           Ⓑ Ⓒ

        [Share my position]   [Go back to H]
```

Alice still sees Bob at H.
If she asks “Has Bob looked at my change?”, the forge has no answer.
Even Bob's own face and arrow can sit on different rows.

## Tuesday · Two people move in different directions

Bob prints the list at the desk and shares N.
Alice's laptop picks up his update at 09:12.
Carol, who spent Monday in the garden, tries N in a temporary checkout on Tuesday morning.
She opens the thread over lunch.

> **Carol on N** · I tried this with the watering crew. We walked past the same shed four times. Please keep the beds in the order we visit them.\
> **Alice** · We spent half of Saturday looking up names. I want the alphabetical one at the desk.\
> **Bob** · Me too. Could you send a photo of the sheet you carry?

She keeps H for the crew.
She fixes a separate problem with the printout, repeats the column headings on every page and shares P.
Bob receives P before closing his laptop for the week’s field visits.
Alice has already gone home with her laptop closed.

```text
Carol’s laptop                                      Tue 17:40

  ● N     Sort beds by name                   Ⓐ Ⓑ
  │
  │   ● P Repeat headings on every page       Ⓒ ←
  │  ╱    Carol   Page two finally has labels.
  ● H     Print beds in walking order
```

The thread tells Carol why Bob chose N.
Two faces alone wouldn't tell her that.
She can keep printing P for the crew without getting anyone's permission or blocking Alice's work.

## Wednesday · Alice wants Carol’s change

Alice reconnects.
For a moment she sees Carol's comment but still sees Carol at H.
Then Carol's position arrives and Alice sees the fork above, with her own arrow at N.
She taps Carol's face.

> **Carol shared P · Received just now**\
> You have N. Carol has shared a different line of work.\
> **Fetch and compare** · **Ask Carol**

After fetching P, Alice sees what each side changed.

```text
Since H                       Your N       Carol’s P
Order                         Name         Walking route
Headings                      First page   Every page

[Try Carol’s version]   [Combine changes]   [Keep mine]
```

Alice chooses **Combine changes**.
Git merges the two changes cleanly.
She prints the result and shares M.

```text
Alice’s laptop                                      Wed 12:15

→ ● M     Name order with repeated headings   Ⓐ
  │╲      Alice   Carol, I took your page fix. Thanks!
  │ ╲
  ●  │ N  Sort beds by name                   Ⓑ
  │  │
  │  ● P  Repeat headings on every page       Ⓒ
  │ ╱
  ● H     Print beds in walking order
```

Carol fetches M, prints a test copy and compares it with P.
Her forge can move her branch straight to M because M includes P.
She chooses **Keep mine**.

> **Carol on M** · The headings look good. I still can’t use this order for watering.

This is the most revealing screen of the week.
Carol has read the conversation, inspected the source and tried the printout.
She is exactly where she wants to be.
A badge saying “one change behind” would send her to fix the wrong problem.

## Thursday · What do we print on Saturday?

Bob is away from his laptop.
Alice and Carol meet at the printer and discover that the desk and the watering crew each take a different stack of copies.
Carol starts from M and adds two print actions, **Desk list** and **Walking list**.
She posts D for Alice to try while keeping P for the afternoon watering round.

```text
Alice’s laptop                                      Thu 14:10

  ◇ D     Choose a list when printing         Proposal from Carol
  │       Carol   Can you check the desk copy?
→ ● M     Name order with repeated headings   Ⓐ
  │╲
  ● │ N   Sort beds by name                   Ⓑ
  │ ● P   Repeat headings on every page       Ⓒ
  │╱
  ● H     Print beds in walking order
```

Carol wrote D.
Her face is still at P.
Alice sees why it matters that the forge names the author separately.

Alice fetches D, prints the desk list, adopts D and shares her position.
Carol finishes the watering round, checks the walking list and does the same.
Neither has heard from Bob since Tuesday.

## Friday · Two honest views of the same project

Bob opens his laptop on the train before he has a connection.
Alice is at the desk.

```text
Bob · offline                         Alice · online
Last checked Tuesday                  Last checked Friday 08:30

                                      → ● D   Ⓐ Ⓒ
                                        │
                                        ● M
                                        │╲
→ ● N   Ⓐ Ⓑ                             ● │ N   Ⓑ
  │ ● P   Ⓒ                             │ ● P
  │╱                                    │╱
  ● H                                   ● H
```

Bob reconnects.
The conversation and position updates arrive first.

> **Alice and Carol shared D**\
> Your copy is N. You haven’t fetched D.\
> **Fetch and compare** · **Reply**

Bob fetches D, tries both lists and shares D.
Carol sees his face move first.
Alice's laptop is asleep again.
When she wakes it, the forge shows the new position beside the conversation.

```text
Alice’s laptop                                      Fri 10:25

→ ● D   Choose a list when printing           Ⓐ Ⓑ Ⓒ
  │     Bob     Both lists work here.
  │     Alice   Shall I print fifty of each from D?
  │     Carol   Yes. I’ll pick them up at four.
  │     Bob     Please do.
```

All three last shared D.
The conversation answers a separate question about spending paper and ink.
Alice prints from the named revision even if someone shares another change before four.

## What I would put in front of people

Start with Wednesday's screen and hide the comments.
Ask “Whose work is in Alice's copy? Who has tried it? Does Carol need to do anything?”
Then reveal Carol's reply.
If people read her face as a read receipt or a vote, try the label **Last shared version** beside the portraits and ask again.

Next show Thursday's proposal and ask “Which version did Carol write? Which one is she using for the watering round?”
Finally show Friday's two screens side by side and ask which revision Alice should print.

The three developers got through the week without choosing an authoritative clone.
They did need to name an exact revision for a shared decision.
The open question is whether people can tell those two things apart from the screen.

For a first prototype, use one publishing device per person.
If Bob’s Tuesday update arrives again on Friday, his face should stay at D.
If Bob deliberately switches back to N and shares that choice, his face should move back to N.
Order each person's statements by which earlier statement they replace, independently of Git ancestry.
If two devices announce incompatible choices from the same starting point, show both and ask their owner which to share next.
