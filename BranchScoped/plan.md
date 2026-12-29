# What do The Hedgerow and Rendezvous need from Small Sea?

Can an app author build both of these features without having to work out for themselves which keys belong to whom?

- In The Hedgerow, Jo carries a post into Gardeners.
  A reader who has never belonged to either of the earlier teams wants to know who said what.
- In Rendezvous, Alice shares her location with Bob until they find each other.
  Next week Bob sets up a new computer.
  It should recover the team's files without also recovering Alice's movements.

Build the smallest working example of each that tells us what Small Sea needs to provide.
Use the [existing way of sharing kept work](../Documentation/crypto/keys-for-kept-work.md) as a third example.
We already have that one.

[Different kinds of data need different protections](../Documentation/crypto/README.md#d7-different-kinds-of-data-need-different-cryptographic-protections), even within one app.
For each example, write down what the app asks the Hub to do and what a person can conclude from the answer.
If the answer falls short, show where and why.

## 1. Walk through both stories before changing the framework

Start with [one post reaching the book club twice](../packages/the-hedgerow/two-arrivals.md).
Write a companion story for Rendezvous that spells out what each person sees, especially who can see their location and when sharing ends.
Try both stories with paper or a terminal.
Settle only the choices that change what a device must send, check or keep.

Trace each story through the Hub as it stands.
For each missing operation, look for an existing implementation or established protocol that does the job.
Start with the [prior art notes](../Documentation/instructive-protocol-analysis.md) and [Small Sea Live](../packages/small-sea-live/README.md).
Record the assumption that matters if an approach doesn't fit, such as everyone trusting the same service to say who belongs to a group.
Stop reading when we can choose what to try.

Use real Small Sea identities and real signatures and encryption in the working examples.
Run separate devices locally with disposable data.
A script can move messages between Hubs, delay them or deliver them twice.
Have each app talk only to its local Hub.
The Manager decides team membership.
Each Hub applies its own device's view and checks the evidence for the app.
Neither app opens Core or handles team keys.

## 2. Carry one post across three teams

Alice writes in School Parents.
Bob and Dee independently carry her post into Book Club with different notes.
Jo chooses Dee's path and carries it into Gardeners.
Take School Parents and Book Club offline before a Gardeners reader opens the copy.

Show the reader separately what their Hub can establish about Jo's Gardeners commit, the words each person signed, and each carrier's standing in both teams at the crossing.
For each claim, name what the reader's device already had reason to trust.
A signature on a reference to a Constitution tells us which view the signer named.
How much of that view can the reader check without learning about uninvolved people?

- Deliver Dee's carry twice.
  Jo should still see two choices, Bob's and Dee's.
  Only Dee's note should travel with Jo's copy.
- Substitute Bob's path under Jo's signature.
  The reader's Hub should reject the altered path even if the enclosing commit checks out.
- Leave the signatures intact but give the reader no basis for trusting Dee's standing in School Parents.
  Show exactly what remains uncertain.
  Pause onward carrying while the reader decides what to do.
  They may miss the chance to act on the offer.

If we can verify less than the story calls for, show that result to a reader before building more machinery.
Would they read the post on Jo's word?
Would they carry it?

## 3. Find each other at a festival

Use three teammates, two devices for Bob and simulated positions.
A list of names, coordinates and the age of each observation is enough.

Alice invites Bob by name.
Bob answers on his phone while his laptop is asleep.
Show how the two Hubs establish live communication and which device Alice's Hub actually sends to.
Let Bob choose whether to share back.

- Carol joins.
  Alice chooses to share with her and Bob doesn't.
  Check that Carol can read Alice's positions and that Bob's Hub sends Carol none of his.
  See how far independent exchanges between pairs take us before considering a group protocol.
- Interrupt Bob's connection and deliver an older position after a newer one.
  Bob's app should show when Alice's device took the last reading and never replace it with an older one.
- Let Alice stop sharing while Bob is offline.
  Her Hub should stop sending immediately, even if Bob's phone still shows the last position.
  Repeat with Alice's whole installation asleep through the agreed end time.
  On waking, her Hub must check expiry before sending another position.
  A late invitation or a reconnect mustn't restart sharing.
- Bring Bob's laptop online and introduce a new computer through ordinary team recovery.
  Check what each receives and whether anything in kept work lets either reconstruct the trip.
  Record what Bob's phone could still have saved.

Leave Android and iOS Hub packaging, background execution, GPS permissions and battery use open.
These runs won't tell us whether a phone can sustain the experience.
Defer maps and real relay services too.

## 4. Decide what earns a place in the framework

Leave a repeatable local command for each story and micro tests for the decisions the examples depend on.
Record what ran, what we simulated and which claims remain unproved.

Compare the calls the two apps made with those for kept work.
Which decisions did the app author have to make twice?
Which checks would be easy to get wrong if every app had to repeat them?
Move a responsibility into the framework when we can show what that buys the next app author.
Leave similar code in both experiments if sharing it would make either app harder to understand.

Finish with the smallest changes the examples justify and a recommendation for the next experiment.
If a missing trust decision blocks one story, bring the concrete choice to a person and continue the other.
We can finish this branch without a general protocol interface or two finished apps.
