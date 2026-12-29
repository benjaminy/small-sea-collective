# What do The Hedgerow and Rendezvous need from Small Sea?

Can an app author build both of these features without having to work out for themselves which keys belong to whom?

- In The Hedgerow, Jo carries a post into Gardeners.
  A reader who has never belonged to either of the earlier teams wants to know who brought it, and who else is willing to be named.
- In Rendezvous, Alice shares her location with Bob until they find each other.
  Next week Bob sets up a new computer.
  It should recover the team's files without also recovering Alice's movements.

Build the smallest working example of each that tells us what Small Sea needs to provide.
Rendezvous needs two Hubs to talk directly, so this branch also builds a thin slice of [Small Sea Live](../packages/small-sea-live/README.md).
Use the [existing way of sharing kept work](../Documentation/crypto/keys-for-kept-work.md) as a third example.
We already have that one.

[Different kinds of data need different protections](../Documentation/crypto/README.md#d7-different-kinds-of-data-need-different-cryptographic-protections), even within one app.
For each example, write down what the app asks the Hub to do and what a person can conclude from the answer.
If the answer falls short, show where and why.

The three examples ask different things of the same identities:

| Example | What the Hub needs to establish |
| --- | --- |
| Kept work | This device produced this work, and here is what I know about its authority. |
| Rendezvous | I am talking to that device now, and until this time. |
| The Hedgerow | Someone I can identify says this, and everything earlier is their word. |

This is a big branch.
Each numbered step ends with something worth merging, so we can stop after any of them.

## Invent as little as we can

Before we design a format, a handshake or a rule, find someone who has already shipped one for the same job.
Use it whole if it fits.
If it doesn't, write one sentence naming the assumption that breaks here.
Step 5 collects those sentences; they are the list of things we invented.
Stop reading about a question once we can choose what to try.

This table is a starting point from a first search on December 29, 2026.
Except where it says otherwise, we've read a description of the work, not studied it.

| Question | Start from | What it suggests | Where it may not fit |
| --- | --- | --- | --- |
| How do two devices connect and encrypt? | [Iroh](https://github.com/n0-computer/iroh-ffi), which dials a device by its public key | Don't write a handshake or a cipher. | One small company makes it, and its usual settings use that company's public relays. |
| How do two devices find each other? | [Delta Chat's realtime channels](https://webxdc.org/docs/spec/joinRealtimeChannel.html), built on Iroh | Send the address in an ordinary encrypted message. Late arrivals get nothing that was sent earlier. | Everyone in the chat may join. Alice chooses one person. |
| Bob has two devices. Which one answers? | [Signal's calls](https://signal.org/blog/ice-forking/) | Offer to every device, and talk to the one that accepts. | Signal connects to all of them early to save time. We can wait. |
| How does a live connection prove whose it is? | [WebRTC's security architecture](https://www.rfc-editor.org/rfc/rfc8827) and [an attack on that kind of proof](https://www.rfc-editor.org/rfc/rfc8844) | Sign the connection's key with an identity key, and name both people and the session in what is signed. | |
| Which live data should be kept? | Matrix's two location proposals, [kept](https://git.sudo.is/matrix/matrix-doc/src/branch/matthew/location-streaming/proposals/3489-location-streaming.md) and [not kept](https://git.sudo.is/matrix/matrix-doc/src/branch/stefan/ephemeral-location-streaming/proposals/3672-ephemeral-location-streaming.md) | They wrote separate designs for the two. | Both rely on a server. |
| Do three people need a group protocol? | [WhatsApp's live location](https://www.whatsapp.com/security/WhatsApp-Security-Whitepaper.pdf) (that section read) | It encrypts each position once for the whole group, and needed a special fast ratchet to cope with lost updates. | Its groups are large. Two or three separate connections may do for us. |
| What can a reader learn from a chain of carriers? | Email's [ARC](https://www.rfc-editor.org/rfc/rfc8617) and the [draft that retires it](https://www.ietf.org/archive/id/draft-ietf-dmarc-arc-to-historic-01.html) (analysis read) | Each handler signs what it checked. A valid chain still leaves the reader to decide whether to trust each signer. | See below. |
| How does a carrier say where a post is going? | The [DKIM2 proposal](https://datatracker.ietf.org/doc/html/draft-ietf-dkim-dkim2-motivation) | Sign the source and the destination, so nobody can redirect the same signature. | A draft, and about mail servers. |
| How does Dee show that she is in both teams? (Not needed yet) | [OpenPGP's rule for signing subkeys](https://www.rfc-editor.org/rfc/rfc9580) | Each key signs for the other. With one signature, someone could claim a key that isn't theirs. | It links keys inside one public identity. Ours are in two teams that may not know of each other. |

ARC is the closest thing to a Hedgerow path, and it failed on the open Internet.
Receivers had to decide which of countless forwarders to trust, and few built a way to.
It did work between parties who already trusted each other.
Jo and the Gardeners reader do know each other.
We're betting that this is enough, and step 4 tries it.

Put what we learn in the [prior art notes](../Documentation/instructive-protocol-analysis.md), because this file will be deleted.

## 1. Walk through both stories before changing the framework

Start with [one post reaching the book club twice](../packages/the-hedgerow/two-arrivals.md).
Write a companion story for Rendezvous that spells out what each person sees, especially who can see their location and when sharing ends.
Try both stories with paper or a terminal.
Settle only the choices that change what a device must send, check or keep.

Trace each story through the Hub as it stands.
We already know of these gaps:

- **Jo can't check Dee's work in School Parents.**
  Jo was never there, so Jo's Hub has no records of who belonged.
  The Gardeners reader is in the same position one hop later.
- **Nothing shows that Dee is the same person in both teams.**
  Each person's ID and keys are separate for each team.
  `identity_link` is a name in the code that nothing issues.
- **The Hub signs only Git commits, for the session's own team and app.**
  A carry concerns two teams.
- **Hubs can't talk to each other live.**
  Small Sea Live is two documents and an empty package.

Use real Small Sea identities and real signatures and encryption in the working examples.
Run separate devices locally with disposable data.
Have each app talk only to its local Hub.
The Manager decides team membership.
Each Hub applies its own device's view and checks the evidence for the app.
Neither app opens Core or handles team keys.

Then sketch the calls each app would make to its Hub and the answers it would get, in about a page for each app.
Revisit both sketches after each working example, so that neither app's needs get settled by the other's code.

**Done when** both sketches exist and a person has answered these.

About The Hedgerow's cards:

- Would you read a post on Jo's word?
  We're assuming yes.
- Would you put your own name on carrying it further?
  We're assuming yes, if the card says plainly whose word each part rests on.
- Gardeners has its own Alice.
  Is she the Alice on the card?
  A reader will probably assume so, and nothing we have can tell them.

The first two are working assumptions.
The project owner agreed to our guesses in general on December 29, 2026, but hasn't answered these two directly.
Nobody outside the project has seen the cards yet.

About Rendezvous, with answers the owner agreed to that day:

- Does accepting an invitation mean sharing back?
  No, that's a separate choice.
- Can I see who receives my positions?
  Yes, always, by person.
  Our records don't name computers, so she sees only that it's one of his.
- Can I add someone without starting again?
  Yes.
- What happens if the connection drops and returns?
  Sharing resumes by itself until the end time.
  Once someone stops or the time runs out, it takes a new invitation.
- Can Carol see that Alice invited Bob?
  No.
  If she looks through Alice's storage she can tell that Alice invited somebody; [step 2](#2-let-two-hubs-talk) says more.
- Is Bob told when Alice adds Carol?
  No, it's Alice's position to share.
- If Alice's app crashes, does her Hub keep sharing?
  No, because nobody is left to press Stop.

## 2. Let two Hubs talk

Alice's Hub offers a live session to one teammate.
One of that teammate's devices accepts, and the two Hubs pass the app's bytes until either side stops or the time runs out.
That is the whole slice.

These must be true, however we do it:

- Each Hub knows which device of which teammate it is talking to, by its own view of the team, before it sends anything.
- Both sides agree on the team, the app, the two people and the end time.
- The invitation goes through storage and a notification, and only Bob can read it.
  No position ever goes that way.
- Someone who records the traffic between the Hubs, and later takes everything a device kept, can't open a position.
  Invitations may get less protection than that; see below.

First find out how much of this Iroh does for us.
It names each device by an Ed25519 key, the kind our devices already have for each team.
So try the version with nothing new in it:
Bob's Hub connects with its existing team-device key, Alice's Hub looks that key up in its view of the team, and the invitation is sealed to each of Bob's computers, the way we already deliver upload keys.
(An ordinary upload would let the whole team read it, and people who join later.)

Copying that delivery exactly would protect what the invitation says, but not that it exists.
Its address in storage is made from the two device IDs, which every teammate knows, and teammates can read the storage.
Its header names its purpose, the sender and the recipient in the clear, and nothing deletes it.
So Carol couldn't read the invitation or come across it through ordinary syncing, but she could go and look for it.
Accept that for now unless there's a cheap fix, and say exactly what shows.

An invitation also differs from an upload key in what a stolen phone gives away.
The phone keeps its upload keys, so [opening an old delivery of them reveals little more](../Documentation/crypto/pairwise-key-delivery.md#forward-secrecy-protects-little-here-d4).
It can forget an invitation, but the keys that open the stored copy may last for years.
List what a thief would learn from one, and decide whether we can tolerate it.

Two things could rule that out.
A relay would see the same device key every time, and one key would sign both our records and the connection.
If either matters, make a fresh key for each session and sign it with the device's key.

A Hub that learns of a removal checks its open sessions and ends any with that person.
Nobody can make Bob's Hub forget what it received.

If each Hub ends the session by its own clock, they can disagree about whether it's over.
Try three cases, and find out what the app needs from its Hub to explain each one:

- Bob's clock is five minutes behind and he is still connected.
  Alice's Hub stops first and can tell his.
- Bob's clock is five minutes behind and he is cut off.
  His app believes that sharing is active for five minutes after it ended.
- Bob's clock is five minutes ahead.
  He could refuse a short invitation that is still good.

In a probe on December 29, 2026, two endpoints in one Python process connected over loopback with relays switched off and exchanged datagrams.
Each saw the other's correct key, including when we supplied ordinary Ed25519 keys made outside Iroh.
A connection attempt that expected a different key failed.
That was version 2.0.0, released eight days earlier.
Version 1.0 is six months old, so expect the interface to move, and keep it behind the Hub.
The endpoint also opened a port on every IPv6 address although we asked for loopback only; find out how to stop that.
If Iroh fails us, try [aiortc](https://pypi.org/project/aiortc/), a Python version of WebRTC, before writing anything of our own.

Leave out relays, crossing home routers, falling back to storage, group sessions, scopes, presence and byte streams.
Micro tests use loopback only.

**Done when** two Hubs in separate processes pass bytes for a test app, and refuse:

- an invitation or a connection from a stranger or a removed teammate
- a real answer to one session, replayed in another
- an invitation meant for Carol, answered by Bob

### What we found

We built this on December 29, 2026, and it does what the list above asks.
The [Hub spec](../packages/small-sea-hub/spec.md#real-time-connectivity) describes it.
[Two Hub processes](../packages/small-sea-hub/tests/test_live.py) pass a test app's bytes over loopback, with MinIO as storage.
We removed three of the checks one at a time (whose computer it is, removal, and time left), and each time a test failed.

- **The version with nothing new in it was enough.**
  Bob's Hub connects with its existing device key.
  Nothing that key signs elsewhere could pass for a connection's signature, or the reverse: a TLS 1.3 handshake signs bytes that start with 64 spaces, and ours start with JSON, a length or a named prefix.
  A relay would still see the same key each time, so ask again when we add relays.
- **The cheap fix for invitations worked.**
  Each computer keeps one file of sealed envelopes that don't say whom they are for, and Bob's Hub tries them all.
  The file is rewritten when a session ends.
  Someone who looks at the right moment learns that Alice's computer is offering something, and to how many computers, which may hint at whom.
- **An invitation gets less protection than a position.**
  Someone who saved Alice's file, and later takes Bob's disk, can read who invited whom, for which app, until when, and Alice's network addresses.
  We checked that this works.
  The project owner accepted this on December 29, 2026.
- **Positions rest on TLS 1.3.**
  It makes fresh keys for each connection, and Iroh keeps them in memory.
  We found no trace of a message, an offer or an address on either disk afterwards.
  We did not try to break a recording.
- **Clocks needn't agree.**
  Alice's Hub says how many seconds are left when Bob's connects, and both count down.
  That settled all three cases, so the app has nothing to explain.
  A computer that sleeps, or a clock that is corrected during a session, could still make them differ.
- **The app's open WebSocket is the session.**
  If the app dies, the operating system closes it and the Hub stops.
  A busy app stays connected.
  A frozen one does too, but then it has no new positions to send.
- **Iroh listens only locally if we give it both loopback addresses.**
  It also opens another port for a moment at the start, which is probably its code for asking a home router to open ports.
  The port was gone a second later and we saw no traffic.
  The Python package offers no way to turn it off.

Still missing:

- Two Hubs on different computers can't connect, because each listens only on loopback.
- If Alice's Hub crashes, its last offers stay in storage until she next shares something with that team.
- A disputed removal doesn't end a session.
  That matches how the team treats disputes, but Alice may want to be told.

## 3. Find each other at a festival

Use three teammates, two devices for Bob and simulated positions.
A list of names, coordinates and the age of each observation is enough.

Alice invites Bob by name.
Bob answers on his phone while his laptop is asleep.
Show which device Alice's Hub actually sends to.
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
  Neither a late invitation nor a reconnect may restart sharing that has ended.
- Drop Bob's connection for a minute and bring it back before the end time.
  Sharing should resume without asking anyone.
- Cut Bob off until after the end time.
  His app should say that sharing has ended, and stop presenting the old position as live.
- Remove Bob from the team while Alice is sharing.
  When her Hub learns of it, it should stop.
  Until then it keeps sending, and we should say so.
- Bring Bob's laptop online and introduce a new computer through ordinary team recovery.
  Check what each receives and whether anything in kept work lets either reconstruct the trip.
  Record what remains: probably that Alice invited Bob, and when.
- Give an attacker everything that crossed between the Hubs, and then everything Bob's phone still has on disk after the session.
  They shouldn't be able to open a position.
  Record what Bob's phone could still have saved.

Leave Android and iOS Hub packaging, background execution, GPS permissions and battery use open.
These runs won't tell us whether a phone can sustain the experience.
Defer maps and real relay services too.

### What we found

We built this on December 29, 2026.
[The experiment](../Experiments/rendezvous/README.md) has the app, the story and the findings.
Everything on the list above works, except as noted here.

- **The Hub needed one more state and one more rule.**
  A session can be `interrupted`, and the computer that answered may come back until the end time.
  If Alice stops while Bob is away, her offer goes from her storage, and his Hub stops trying.
- **Separate sessions were enough for three people.**
  We found no need for a group protocol.
- **The shared countdown also dates the positions.**
  Each says how much time was left when it was taken, so we dropped the planned sequence number and age.
- **We didn't break into a recording, but we looked at how it is locked.**
  A one-off probe recorded three connections in a row between the same two computers.
  The first made its key with X25519 and ML-KEM-768 together, which is meant to hold up against quantum computers too.
  The next two offered to resume the first, but only in the mode that also exchanges fresh keys.
  They offered to send data early too, before that exchange, which would be weaker.
  Our code sends nothing until the handshake is over.
  We couldn't see Alice's replies to the last two, because Iroh sent them by a path we weren't recording.
- **What Bob's phone could still have saved:** every position it received, if someone changed the app or the Hub.
  Ours keep only the latest, in memory.

Still missing:

- Alice's laptop can't show her that her phone is sharing.
- Bob can't move a session to his laptop.
  If his phone dies, Alice has to invite him again.
- Bob's laptop lists an invitation that his phone has already answered.
  Alice's Hub could mark it in her storage, but a looker would then learn when Bob answered.
- Freezing a process stood in for sleep and lost signal.

## 4. Carry one post across three teams

Alice writes in School Parents.
Bob and Dee independently carry her post into Book Club with different notes.
Jo chooses Dee's path and carries it into Gardeners.
Each of them has said whether to [leave their name out](../packages/the-hedgerow/two-arrivals.md#leave-my-name-out) beyond the team they said it in.
Take School Parents and Book Club offline before a Gardeners reader opens the copy.

[Walking through the cards](../packages/the-hedgerow/two-arrivals.md#whose-word-is-it) showed that, on a single card, signatures on the earlier steps prove nothing to a reader who knows only Jo, because Jo could have made them.
So build it on Jo's word, and label the unproven steps without pausing anything.

Jo's copy quotes Alice's post and Dee's note inside an ordinary signed Gardeners commit.
Today's Hub can already check that commit.
The card says whose word each line rests on.

- Try every combination of Alice and Dee taking credit or leaving their names out.
  Gardeners always sees Jo.
  Search everything that Jo's app publishes there for the name, team, key and IDs of anyone who asked to be left out.
- Let Jo leave out more than was asked, including Dee's note.
- Bring two copies with the same post ID and different words.
  Jo's app should show both.
- Let Alice take credit, and let Dee leave her out anyway while Bob names her.
  Jo may see the two arrivals together, but carrying Dee's must not add Alice's name from Bob's.
- Deliver Dee's carry twice.
  Jo should still see two choices, Bob's and Dee's.
  Only Dee's note should travel with Jo's copy.
- Have Dee invent an Alice who doesn't exist, and a post that she takes credit for.
  No reader outside School Parents can tell.
- Put a different Alice in Gardeners.
  Nothing connects her to the Alice on the card, and the card shouldn't let anyone think so.

Show the card to someone who hasn't followed this work, and ask what they think it proves.

**We've put off letting the original signatures travel.**
A signature names its author, so none can travel for someone who asked to be left out.
For someone who took credit, it helps only readers who share a team with them, and most of those could look for the original.
It would still catch Dee putting false words under Alice's name.
If the first version shows that this matters, the Hub needs [two new calls](hub-calls.md#the-hedgerow), to sign a small statement and to say whose signature one is.

Leave out proof for strangers, and proof that Dee is one person in both teams.

### What we found

We built this on December 29, 2026.
[The experiment](../Experiments/hedgerow/README.md) has the app, the story and the findings.
Everything on the list above works, except that nobody outside the project has seen the cards.

- **The Hub needed nothing new.**
  An ordinary signed commit carries each card, and the reader's Hub says who signed it.
- **Nobody who asked to be left out could be found in what Jo published.**
  The post's random ID, the number of steps and the time of Jo's commit still travel.
- **Nothing here called for the original signatures.**
  They would catch Dee putting false words under Alice's name, and only for a reader who shares a team with Alice.
- **One check is easy to miss.**
  The Hub accepts a commit that any teammate signed, so the app must also check that it was the teammate whose storage it read.
  Step 5 should ask whether the Hub or a shared library can do that.
- **A third app needed the code that gets commits signed.**
  Files and Tide Table each had a copy.

## 5. Decide what earns a place in the framework

Leave a repeatable local command for each story and micro tests for the decisions the examples depend on.
Record what ran, what we simulated and which claims remain unproved.

Compare the calls the two apps made with those for kept work.
Which decisions did the app author have to make twice?
Which checks would be easy to get wrong if every app had to repeat them?
Move a responsibility into the framework when we can show what that buys the next app author.
Leave similar code in both experiments if sharing it would make either app harder to understand.

Set out the three kinds of protection side by side.
Kept work is meant to be recovered later.
An invitation is sealed to particular computers, but someone who later takes one can read a saved copy.
Live positions are meant to be gone afterwards.
Say plainly that we haven't proved the last one: we searched disks and looked at handshakes, and the rest is TLS 1.3's reputation.

List what we borrowed whole, what we changed, and what we invented, with the reason for each.
A specialist should be able to start from that list.

Finish with the smallest changes the examples justify and a recommendation for the next experiment.
If a missing trust decision blocks one story, bring the concrete choice to a person and continue the other.
We can finish this branch without a general protocol interface or two finished apps.

### What we decided

We wrote the conclusions in [Live sessions and carried posts](../Documentation/crypto/live-and-carried.md), because this file will be deleted.
It holds the comparison, what we haven't proved, and what we borrowed, changed and invented.
The prior art is in [Part III of the protocol notes](../Documentation/instructive-protocol-analysis.md).

- **One thing moved:** the code that gets an app's commits signed.
  Tide Table and The Hedgerow now share it.
- **Three things stayed out:** the check that one particular person signed, signatures on small statements, and a group protocol.
- **Next, try two real computers.**
  Put Rendezvous on two laptops, first on one home network and then on different ones.
  Close a lid during a session.
  That tests most of what we simulated, and forces the decision about relays, including whether they may recognize a computer by its key.
  Before that, show the Hedgerow cards to someone who has never heard of this.
  It costs an evening, and could change the design more than any code.

The repeatable commands:

```
.venv/bin/python -m pytest -q -s Experiments/rendezvous
.venv/bin/python -m pytest -q -s Experiments/hedgerow
.venv/bin/python -m pytest -q packages/small-sea-hub/tests/test_live.py packages/small-sea-hub/tests/test_live_interruptions.py
```
