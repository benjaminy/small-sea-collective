# Live sessions and carried posts

**What two small apps needed from the framework, tried on December 29, 2026.**
In [Rendezvous](../../Experiments/rendezvous/README.md), Alice shares her position with Bob until they find each other.
In [The Hedgerow](../../Experiments/hedgerow/README.md), people pass a post from team to team by hand.
We compared both with [work that people keep](keys-for-kept-work.md), such as a team's files.

We are amateurs at this.
A specialist should review it before real people depend on it, and [the lists below](#what-we-borrowed-changed-and-invented) are a place to start.

## They ask one question and need different protection

All three ask the Hub the same thing: which teammate does this key belong to, as far as you know?
All three want a person for an answer, never a key.
What happens to the data afterwards is where they differ.

| | Work people keep | An invitation to a live session | A live position | A carried post |
| --- | --- | --- | --- | --- |
| Meant for | The whole team, for years | One person's computers, until the end time | One of those computers, now | The next team, as kept work |
| Protected by | Lasting keys that newcomers also get | A sealed envelope for each computer | Fresh keys for each connection | The next team's lasting keys |
| Someone copies it, and takes Bob's computer later | They can read it | They can read it, while the computer still has that prekey | They shouldn't be able to | They can read it |
| Bob's new computer next week | Gets it | Gets nothing | Gets nothing | Gets it |
| What a signature shows | A teammate's computer uploaded this | One of Alice's computers sealed this | One of Alice's computers is on the line | Jo brought this. The rest is Jo's word |

An invitation gets weaker protection than a position.
It tells a thief who invited whom, for which app, until when, and Alice's network addresses.
The project owner accepted that.

## What we haven't proved

- **That a recorded position stays unreadable.**
  We searched disks and storage for positions and found none.
  In one recording, the first connection offered and chose X25519 with ML-KEM-768 to make its key.
  When the same two computers reconnected, the caller offered only the mode that makes fresh keys again.
  We couldn't see the replies.
  The rest is the reputation of TLS 1.3 and of the library.
- **That it survives real sleep and real loss of signal.**
  [Two laptops have connected](../../Experiments/rendezvous/README.md#findings-between-two-laptops), but freezing a Hub still stands in for a closed lid.
- **That people understand the cards.**
  Nobody outside the project has seen "Someone, in another team" or "ask Jo".
- **That a relay learns little.**
  With WebRTC, a relay sees both people's internet addresses, and when and how much they send.
  Each connection has a new certificate, so it should see no lasting key, but we haven't recorded the traffic to check.
  We don't use Iroh's relays, which would see the same key each time.

## Known gaps

- Alice's laptop can't show her that her phone is sharing.
- Bob can't move a session from his phone to his laptop.
  If the phone dies, Alice has to invite him again.
- Bob's laptop lists an invitation that his phone has already answered.
- If Alice's Hub crashes, its last invitations stay in her storage until she next shares with that team.
- If Bob's removal is disputed, sharing with him continues, and nothing tells Alice.
- Iroh looks for a home router when it starts, and asks it to open a port.
  It does this even if it listens only inside the computer, and the Python package can't turn it off.
- The time of each carry goes along to the second, and the number of people who passed a post on is visible.
- Two computers that belong to one person can't both post in The Hedgerow yet.

## Who decides what

| The Hub | The app |
| --- | --- |
| Which computers are Bob's, and which one answered | Whether to share back |
| Whether he is still a teammate | What a position is, and which of two is newer |
| When time is up, and when to reconnect | What a card says, and whose word each line rests on |
| Who signed a commit | Whether that is the person it means to credit |

Neither app sees a key, a certificate or an address.
Each is about 200 to 250 lines.

Three lessons for the next app author:

- **Holding a connection open can carry meaning.**
  A live session lasts as long as the app's WebSocket.
  If the app crashes, sharing stops, and nobody had to design a heartbeat.
- **Ask the Hub what is open.**
  Rendezvous first kept its own list of who could see Alice, lost track of one, and told her that Bob couldn't see her while he could.
- **"A teammate signed this" doesn't mean "Bob signed this".**
  The Hub accepts work signed by any teammate, because in apps like Files people merge each other's work.
  An app that credits one person has to compare the names.

## What moved into the framework

- **Live sessions**, as one WebSocket on the Hub.
  The [Hub spec](../../packages/small-sea-hub/spec.md#real-time-connectivity) describes it.
- **The code that gets an app's commits signed**, now in [`small_sea_client/signing.py`](../../packages/small-sea-client/small_sea_client/signing.py).
  Tide Table had it, and The Hedgerow needed the same.
  Files still has its own version, shaped around its own operations.
  Changing Files would touch many tests and gain little today.

We left three things out.

- **Checking that one particular person signed** is a few lines in The Hedgerow, and no other app wants it yet.
- **Letting an app sign a small statement**, apart from a commit.
  The Hedgerow would need it to pass on original signatures.
  A signature names its author, so it can't travel for someone who asked to be left out, and it tells a stranger nothing about who that author is.
- **A group protocol for live sessions.**
  Separate sessions served three people.

## What we borrowed, changed and invented

**Borrowed whole**

| What | From | Why |
| --- | --- | --- |
| The connection and its encryption | [Iroh](https://github.com/n0-computer/iroh-ffi): QUIC with TLS 1.3, dialing a computer by its key | We shouldn't write a handshake |
| Sending the address in an encrypted message | [Delta Chat](https://webxdc.org/docs/spec/joinRealtimeChannel.html) | Two computers need some other way to find each other first |
| Offering to every computer and talking to one | [Signal's calls](https://signal.org/blog/ice-forking/) | Bob may have his phone or his laptop at hand |
| Sealing something for one computer | Our own [delivery of upload keys](pairwise-key-delivery.md), adapted from Signal | We already had it |
| Leaving out a speaker's name and team together | The [Chatham House Rule](https://www.chathamhouse.org/about-us/chatham-house-rule) | A team's name can give a person away |

**Changed**

| What | How | Why |
| --- | --- | --- |
| The key that Iroh dials | It is the computer's existing key for the team, instead of one made for the purpose | The Hub already knows whose it is. Nothing it signs elsewhere can pass for a connection's signature: TLS 1.3 signs bytes that start with 64 spaces, and ours start with JSON, a length or a named prefix. But a relay could link connections |
| Iroh's defaults | We turned off its makers' relays and address lookup | We don't want to depend on one company's servers |
| Sealed messages | The envelope doesn't say whom it is for, so each computer tries them all | Carol can look through Alice's storage |

**Invented**

| What | Why nothing we found fit |
| --- | --- |
| Leaving the invitation in the sender's storage and clearing it afterwards | Others have a server that delivers messages and deletes them |
| Saying how many seconds are left instead of what time it ends | Others trust a server's clock. Here each clock may be wrong |
| Stopping when the other side's invitation has gone | Nobody is there to pass on "she stopped" |
| Dating each position by the time left | It reuses the countdown. A message that waited in a sleeping computer still shows its true age, give or take the delay in the first reply |
| Asking the next carrier's app to leave a name out | Others leave names in, or have a server remove them. Here a teammate's app does it, and could fail to |

The invented parts deserve the hardest look.
