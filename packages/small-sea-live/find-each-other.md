# Alice and Bob find each other at a festival

Can Alice tell who can see where she is, and when that stops?
Try this with three people, two cards for Bob's devices and somebody playing each Hub.
No phones, maps or GPS.

Alice, Bob and Carol are in a team called Festival.
Bob has a phone in his pocket and a laptop asleep in his tent.

## What each person sees

At 3:10 Alice opens Rendezvous, picks Bob, and picks an end time.

> **Share your location with Bob until 4:00?**\
> Bob can save what he receives.
>
> **Share** · Cancel

Bob's phone shows this.

> **Alice wants to share her location with you until 4:00**
>
> **See where Alice is** · Not now
>
> Alice won't see where you are.

Bob accepts, and each app shows the other side of the same fact.

> *Alice's phone*\
> **Bob can see where you are**, on one of his computers, until 4:00.\
> **Stop**

> *Bob's phone*\
> **Alice** · by the main gate · 5 seconds ago\
> Until 4:00\
> **Share yours back**

Bob taps **Share yours back**.
That makes a second offer, in the other direction, and Alice gets the same question he did.

Now try these.
Before turning each card over, ask the person what they expect to see.

- **Carol asks Alice where she is.**
  Alice shares with Carol too, without disturbing Bob.
  Alice's screen now lists two people.
  Bob's lists one, and Carol sees nothing of Bob.
  Does Bob expect to be told that Carol can see Alice?
- **Bob walks behind the stage and loses his connection.**
  His app keeps the last position and its age: "2 minutes ago, trying to reconnect."
  Alice's says "Bob isn't receiving right now."
  When he comes out, sharing resumes and nobody is asked anything.
- **Alice taps Stop while Bob is behind the stage.**
  Her phone sends nothing more.
  His still shows the old position, and can't know yet.
- **Bob is still cut off at 4:00.**
  His app says "Sharing ended at 4:00" and takes the position off the screen.
  His phone could do that by itself, because it knew the end time.
- **Alice's phone was asleep from 3:50 to 4:20.**
  When it wakes, it checks the time before it sends anything, and finds that sharing is over.
- **Bob's laptop wakes at 3:30.**
  It finds the invitation.
  Bob has already answered, so it should say "You're seeing this on another of your computers," and offer to move it here.
  (Today it says so only after he tries, and can't move it.)
- **Carol removes Bob from the team at 3:40.**
  Alice's phone keeps sending until it hears, and then stops if Alice's own view agrees.
  Alice should see why it stopped.
- **Next week Bob sets up a new computer.**
  The festival's files come back.
  Nothing says where Alice went.

## What a device sends, checks and keeps

| Moment | Sends | Checks | Keeps |
| --- | --- | --- | --- |
| Alice offers | One offer, through storage | That Bob is a teammate in her own view | The offer, until it ends |
| Bob accepts | A direct connection | That the offer came from one of Alice's computers, is for him, and hasn't ended | The same |
| Bob can't reach Alice | A reply that says where he is, through his own storage, and Alice's Hub calls back | That it's from one of Bob's computers, for an offer that is still open | The reply, until it ends |
| They connect | Nothing yet | Each looks up the other's key in its own view of the team | The connection's keys, in memory only |
| Alice moves | One position, directly, and again every two seconds in case it is lost | The end time, before every position | Nothing |
| A position arrives | Nothing | That it is newer than the last one | The latest position, in memory only |
| Either stops, or time runs out | "Stopped", if it can | Nothing | Nothing |

Alice's phone enforces Alice's stop and Alice's end time.
Bob's phone only cooperates: a changed app could keep every position.
The first screen says so.

When Bob's phone connects, Alice's says how many seconds are left, and each counts down for itself.
Each position says how many seconds were left when Alice took it.
Bob's phone subtracts, and gets the position's age even if their clocks disagree or the message waited in a sleeping phone.
The one with less time left is the newer.
Both stopped on time in our tests with Bob's clock five minutes slow and five minutes fast, and also when he was cut off.
Until he connects, his app knows only the end time by Alice's clock, so it shouldn't call an invitation expired.

Sharing runs one way.
If each direction is its own session, "who can see me?" is the list of sessions going out, and Alice can't share back by accident.

## Where today's Hub falls short

We read the Hub's code for these on December 29, 2026, and built the first two that day.

1. **Hubs couldn't talk to each other directly.**
   Now they can, by [two ways](ways-to-connect.md), and two laptops on different networks have.
2. **An ordinary upload is the wrong envelope for the offer.**
   The whole team can open it, and so can anyone who joins later and is given our old keys.
   So Carol could see that Alice invited Bob, and somebody who joins next year could too.
   The Hub has no call that deletes an upload.
   We already seal one kind of message to a single computer, the [delivery of upload keys](../../Documentation/crypto/pairwise-key-delivery.md).
   We seal the offer the same way, but leave Bob's name off the outside, and clear it from Alice's storage when sharing ends.
   Carol can't read it, and her app doesn't show it.
   If she looks through Alice's storage during the trip, she sees that Alice is offering something to somebody, and to how many computers.
   So does the storage provider, and either could keep a copy.
   If Bob has to reply through his storage, she can see that he left something for one computer just after Alice did, and guess the rest.
3. **Alice can't be told which of Bob's computers answered.**
   The team's records hold a key for each computer, but no name.
   "One of his computers" is all her Hub knows, though it can say whether it is the same one as last time.
4. **A stolen phone can answer as Bob.**
   The team can remove a person but not [a single computer](../../Documentation/crypto/keys-for-kept-work.md).
   Alice's screen should name the moment Bob accepted, so that she can ask him.
5. **The notification is vague.**
   It says "A teammate has pushed new data."
   Bob has to open the app to learn that Alice is waiting.
   Saying more would tell the notification service more.

## Questions to put to someone

Ask before showing the answers we expect.

1. Bob accepts. Can Alice see him now? *(No.)*
2. Can Alice always see who is receiving her position? *(Yes, by person. By which computer only as far as "one of his".)*
3. Carol wants in. Does Alice have to start again? *(No.)*
4. Bob's connection drops for a minute. Does anyone have to do anything? *(No, until the end time or until someone stops.)*
5. Should Carol be able to see that Alice invited Bob? *(No. By looking through Alice's storage she could tell that Alice invited somebody.)*
6. When Alice adds Carol, should Bob be told? *(No. It is Alice's position to share.)*
7. Alice's app crashes. Does her Hub keep sharing? *(No. Nobody is left to press Stop.)*
