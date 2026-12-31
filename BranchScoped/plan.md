# Can the Hub connect two teammates in more than one way?

Small Sea should [use whatever services people have](../architecture.md#start-small-and-use-whatever-people-have).
The Hub is where that happens: an app says whom to reach, and the Hub finds a way with what the two people have.
So far it knows one way, a direct connection made by Iroh.

This branch adds a second that is quite different: WebRTC, helped by a relay from Cloudflare.
Then we can see what the two have in common, instead of guessing at an abstraction from one example.

Three questions:

1. What does Cloudflare's relay improve, and what does it ask of the person who brings it?
2. What must every way of connecting do, so that apps needn't care which one is in use?
3. When two teammates have different services, who chooses, and what does each of them see?

A way to connect (Iroh, WebRTC) isn't the same thing as a service that helps it (a relay, Tailscale).
We won't model that yet, but we'll keep the two apart: an invitation lists addresses and ways to connect, and never says "Alice has Cloudflare".

What one person brings should help the other, whoever started the session.
So keep these in view when deciding what goes into an invitation and a reply:

| Alice brings | Bob brings | In this branch |
| --- | --- | --- |
| Nothing extra | Nothing extra | Try it |
| A relay | Nothing extra | Try it |
| Nothing extra | A relay | Try it |
| A relay | A different relay | Keep in mind |
| A computer that the internet can reach | Nothing extra, or the other way round | Keep in mind |

The testbed is [Rendezvous](../Experiments/rendezvous/README.md), between two real laptops.
One stays at home, and the other is away and reaches it over Tailscale.

## 1. Two laptops, with what we have

The home laptop is Alice, and stays open.
The one that's away is Bob.

- **Over Tailscale.**
  `try_it.py start --away bob --ntfy --address <the home laptop's Tailscale address>` should already work, with storage and notifications also going over Tailscale.
  This shows what Tailscale gives a team that has it.
- **Without Tailscale carrying the session.**
  Tailscale has to stay on, because it's how we reach the home laptop.
  So add a trial setting that keeps live sessions off its addresses.
  Leaving them out of the invitation may not be enough, because Iroh can switch to a better path after it connects.
- **First, prove that we'd notice.**
  Tailscale gives each computer an IPv4 and an IPv6 address, and the Hub's log calls the IPv6 one "the local network".
  Fix that, and log every path that a session uses.
  Run once with Tailscale allowed, to see the log catch it.
  Check too that neither laptop sends its ordinary traffic through Tailscale (an exit node or a subnet route).
  Until all that holds, we can't say anything about direct connections.

Write down a guess first, and run each case three times.
Then do the trials in [#331](https://github.com/benjaminy/small-sea-collective/issues/331) that need only Bob's lid and Wi-Fi.
Our guess: Tailscale works every time, and a direct connection without it may well fail.
A failure is useful, because it gives Cloudflare something to fix.

## 2. Try Cloudflare's relay with a script

This finishes the test that [the notes from May](../Experiments/CloudflareRelay/NOTES.md) left undone.
Nothing here touches the Hub.

- **WebRTC through the relay.**
  Send small messages both ways, with direct paths turned off so that we know the relay carried them.
  Measure the delay, and what happens when the relay's short-lived password expires.
- **One account or two?**
  Give only Alice the relay's password, and see if Bob can still connect.
  Then give it only to Bob.
- **A network that blocks UDP,** as a strict office or hotel might.
  See if the relay still works over TLS on port 443.
  Block it for the person who brought the relay, for the other, and for both.
  Our guess is that whoever can't send UDP needs a password, even if the relay isn't theirs.
  [That was right](../Experiments/CloudflareRelay/NOTES.md#cloudflare-results-december-30-2026), with a local relay and with Cloudflare's.
- **Which Python package?**
  `aiortc` is the obvious one.
  We haven't confirmed that it supports TLS to a relay, so check that first.
- **A side test, for an hour at most: Iroh through the same relay.**
  Alice borrows a public address from Cloudflare, and Bob's Iroh dials it like any other.
  If it works, Bob needs nothing new.

The script runs against a local relay by default, and against Cloudflare only when asked.

**Stop here** if WebRTC doesn't work well enough from Python, and talk about what else could be the second way.

## 3. Let Bob answer before they connect

Today Alice's Hub writes a sealed invitation, and Bob's Hub dials her.
WebRTC needs a step between: Bob's Hub must first tell hers how to reach him.

- Bob's Hub writes a sealed reply to his own storage, as Alice's does with invitations.
- Alice's Hub opens it only if one of Bob's computers signed it, for an invitation that's still open.
  By her own view of the team, he must still be a member.
- If two of Bob's computers answer, her Hub takes the first that it connects to and tells the other, as it does now.
- Whoever can read the storage learns that someone replied, and when. Write that down with the other known gaps.

Each Hub may write only the results listed in [its spec](../packages/small-sea-hub/spec.md), so add this one.

The reply isn't only for WebRTC.
It can carry the address that a relay gave Bob.
If only his computer can be reached from the internet, it tells Alice's Hub where to dial.

Our guess: with storage alone, this adds up to another minute, because now both Hubs wait for news.
With notifications it adds less than a second.

**Done, for Iroh.**
If Bob's Hub can't reach Alice's within 10 seconds, it leaves a reply, and hers calls back.
So a session needs only one of the two to be reachable.
Both guesses were right: [0.2 seconds, and 30 to 48](../Experiments/rendezvous/README.md).
The 10 seconds are now the longest part when notifications work, so in step 4 Bob's Hub might reply sooner.

## 4. WebRTC as a second way

- Build it separately from [`link.py`](../packages/small-sea-live/small_sea_live/link.py), and don't force it into the same shape.
  That shape came from Iroh, where Alice listens and Bob dials.
  What the two share may sit higher up, and include the exchange of invitation and reply.
  Accept some duplication until we've seen both.
- **Prove who is there.**
  Iroh checks each computer's team key itself, and WebRTC doesn't.
  Each side makes a new certificate for the session, and puts its fingerprint in the sealed invitation or reply.
  This is how WebRTC is meant to be used, so follow [RFC 8827](https://www.rfc-editor.org/rfc/rfc8827.html) and don't invent anything.
  A useful side effect: the relay sees no lasting key.
- **Choose a way.**
  Alice's invitation lists the ways she can be reached.
  Bob's Hub tries those it knows, Iroh first.
  If they have none in common, or none works, both screens say so.
- **The relay's key stays out of apps and out of the invitation.**
  Alice's Hub uses it to make a password that expires, and seals that for Bob in every invitation.
  He needs it if his network blocks UDP, and her Hub can't know that in advance.
  If the relay is Bob's, his Hub does the same in his reply.
  He could use her allowance until the password expires, which is fine between teammates.
  It must last as long as the session, because Cloudflare cuts the connection off soon after it expires.
  For this pilot the key comes from a file outside the repository.
  A real one belongs in the Manager.
- **Notice a lost connection sooner, without mistaking a quiet app for one.**
  The Python package checks the connection by itself, but took [97 seconds](../Experiments/CloudflareRelay/NOTES.md#cloudflare-results-december-30-2026) to notice that a relay had cut it off.
  If that's too slow, the two Hubs send each other small checks of their own, which apps never see.
  Only missing checks count as a lost connection.
  An app may have nothing to say for ten minutes, and its session is still fine.

Micro tests: a stranger who has the relay's password still can't join; a swapped fingerprint is refused; a removed teammate's reply is ignored; a session whose app sends nothing stays connected; Rendezvous passes its story either way, with no change to the app.

Then run it between the two laptops, with no relay, with Alice's, and with Bob's.

**The Hub now uses WebRTC when Iroh can't connect.**
The connection is in [`webrtc.py`](../packages/small-sea-live/small_sea_live/webrtc.py), and [the Hub spec](../packages/small-sea-hub/spec.md#real-time-connectivity) says how the Hub uses it.
Rendezvous passes its story either way, with [the same app](../Experiments/rendezvous/README.md#findings-on-one-laptop-before-trying-two).
What we learned:

- With our own checks, both sides noticed a stopped relay within 25 seconds.
- If a relay's UDP address doesn't answer, it tries the next, such as TLS. That takes 5 seconds.
- By default, `aiortc` asks Google's server for our public address. We turn that off.
- `aiortc` gives up on a late answer after about a minute, so we make it keep waiting.
- Only one computer can answer each WebRTC invitation, so each of Bob's computers needs its own.
- It adds about 45 MB of video code that we don't use.
- While connected over WebRTC, neither Hub keeps trying Iroh.
  A session on a relay stays there even if a direct path becomes possible.

**One person's relay now helps both, whoever brings it.**
We tried it on one Mac with [a local relay and with Cloudflare's](../Experiments/rendezvous/README.md#findings-on-one-laptop-before-trying-two).
What we learned:

- If only Bob has a relay, that costs one more trip through storage. With storage alone he waited nearly two minutes.
- `aioice` lets an unanswered invitation's address go stale, so we now send a small packet every 15 seconds.
- Each failed attempt costs both Hubs a write to storage, so the wait between them now grows.
- `aioice` logs internet addresses, and the Hub's log now leaves those out.

**While preparing, both Hubs contact the relay.**
Even when Iroh connects directly, Alice's Hub goes on sending the relay 4 small packets a minute, to keep one invitation ready for the computer that's connected.
Her invitations to Bob's other computers now close.

**Between the two laptops, a relay was enough every time.** (December 31, 2026)
We followed [this script](two-laptops.md), and [the README has the times](../Experiments/rendezvous/README.md#findings-between-two-laptops).

- Over Tailscale, all three tries connected. With neither Tailscale nor a relay, our one try failed, as we guessed it might.
- With Alice's relay they connected directly, in 17 to 20 seconds. The relay helped them find each other, and carried nothing.
- With only the relay allowed, they connected through it, in 12 to 14 seconds with Alice's and 16 to 24 with Bob's.

Still to do:

- The longer session: Wi-Fi off, the lid closed, and a move to another network.
- A session that Iroh connects while Alice has a relay, to see what the relay hears when it isn't needed.
  We meant round C to show that, but there Iroh couldn't connect.

### To decide: when may a Hub contact the relay?

Connecting sooner means telling the relay's company more.
Whenever a Hub contacts the relay, the company learns that computer's internet address, and that it's preparing a session.
If both Hubs do, it can probably tell who is meeting whom.

Today Alice's Hub contacts her relay as soon as she shares.
Bob's Hub gives Iroh 10 seconds to itself first, and those 10 seconds are most of the wait.
Over Tailscale, Iroh needed at most 1.3 seconds.

The times are for Alice's relay, with notifications.
Except in the row for today, they are estimates from the two-laptop times, and nobody has built or timed those choices.

| Choice | Bob waits, when Iroh can't connect | What the company learns, when Iroh can |
| --- | --- | --- |
| 1. As now | 12 to 20 seconds | Alice's address |
| 2. Bob's Hub starts WebRTC along with Iroh | 2 to 10 | Both addresses, every time |
| 3. Bob's Hub gives Iroh 2 seconds first | 4 to 12 | Alice's address, and Bob's only if Iroh is slow |
| 4. Neither contacts it until Iroh has failed | Longer than now, because Alice's invitation has to be written again. With storage alone, a minute or more longer | Nothing |

**Claude recommends 3.**
It saves about 8 of the 10 seconds, and when Iroh connects quickly the company learns no more than it does today.
Two seconds is a guess: the only real network we've timed Iroh on is Tailscale's.

What 3 doesn't settle is that Alice's Hub contacts the relay whenever she shares.
We could accept that, because she chose to set up the relay, and have the Manager say so when she does.
Bob didn't choose it, and nothing tells him that his Hub may contact her relay's company.

Decide this before the Manager gets a screen for relays.

**Whatever we choose, one fix costs no privacy.**
WebRTC seems to wait 5 seconds for a public address from a network that never answers, perhaps Tailscale's.
**Confirmed on the home laptop:** Cloudflare's server answers over the home network in 0.01 seconds, and never answers a question sent from Tailscale's address.
So stop asking from there.

### A hard case to think through, and not build

Alice and Bob are connected directly by Iroh, and Alice also has a relay.
Bob moves to a network where the direct connection stops working.

We expect that this is still the same session, with the same ID and end time.
The computer that answered may already come back without asking anyone, so Bob shouldn't have to accept again.
Two things are open:

- WebRTC may need another invitation and reply through storage, which could take minutes without notifications.
- The relay's company would now see both people's internet addresses. Should that happen without telling them?

## A team without a relay

Most teams will start without one, so what can they have? Two experiments, in this order.

### First: ask for our public address

A relay did two jobs in round C. It told each laptop its public address, and it stood by to carry messages, which it never had to do.
The first job alone needs only an address lookup (STUN), a tiny service that some companies give away.
[Cloudflare's](https://developers.cloudflare.com/realtime/turn/faq/) is "free and unlimited", and on December 31, 2026 it answered us without an account.

**Built.** A setting names the server, and one person's is enough for both.
In micro tests, two Hubs that must ask for their addresses connect with it and don't without it.
**Next:** round B again, as B2 in [the script](two-laptops.md).
Our guess is that it connects directly.

Some routers use a different public port for each destination, and then a lookup doesn't help.
Two laptops can't tell us how common that is. [Tailscale's essay](https://tailscale.com/blog/how-nat-traversal-works) explains the cases.

### Second: carry messages through storage

If no direct path exists, Alice's Hub can overwrite one small sealed file every 2 seconds, and Bob's can check it every second.
That's good enough for positions, turn-based games or slow chat, and not for voice or live cursors.

- **Start slow, then speed up.** Tailscale starts on its own relays and moves to a direct path when it finds one.
  Bob could see Alice's position in a few seconds through storage while the Hubs go on looking for something faster.
  The Hub can't move a live session between ways yet.
- **Make temporary keys for each session.** Each Hub puts the public half of a new key in its offer or reply, and deletes the private half afterwards.
  Then a laptop's lasting keys, stolen later, don't open what the storage company kept.
  Use an existing design, such as [Noise](https://noiseprotocol.org/noise.html). Don't invent one.
  Offers and replies are sealed with keys that last longer, so check that nothing in them is enough to open the messages.
- **Number and date each message.** The storage company can't forge one, but it can hold some back or repeat old ones. The screen shows how old a position is.
- **What encryption doesn't hide:** that Alice writes a small file every 2 seconds, from where, and when she stops, and which addresses read it.
  Cloudflare sees much the same when it runs a relay, so this can be an ordinary path that the screen names.
  A team that minds could send its Hub's traffic through something like Tor, which is a different experiment.
- **ntfy only announces that a session has started.** [ntfy.sh allows 250 messages a day](https://docs.ntfy.sh/publish/#limitations) from one address, or about 8 minutes at this rate. A team's own ntfy server could carry everything.
- **Be a modest guest.** We found no limit or rule that this breaks, read December 31, 2026.
  But Cloudflare's terms forbid an "undue burden", and Backblaze's forbid use "outside its intended design", as it judges.
  So the Hub slows down when it's told to, and stops when the session ends.

Measure first, before building any of it into the Hub: 10 minutes each on R2, Drive and Dropbox, with made-up positions and the test accounts.
How old is each position when Bob reads it, how often is a request refused, and what does it cost?
Our guess: 1 to 2 seconds old on R2, and 2 to 3 on Drive and Dropbox.

## 5. Write down what the two had in common

We're done when we can fill this in with what we saw, and not with what we expect.

| Question | Iroh | WebRTC |
| --- | --- | --- |
| What must the inviting Hub know? | | |
| What must the answering Hub know? | | |
| What must pass through storage? | | |
| What can either teammate contribute? | | |
| What survives a change of network? | | |
| How does each Hub know whom it's talking to? | | |
| What does someone in the middle learn? | | |
| What does an app's author have to know? | | |

Then say:

- For Cloudflare: what improved, what it cost, and what it asked of the person who brought it.
- Whether the abstraction is worth building now, and which third way would test it best.

Put the results in the experiment READMEs, the [Small Sea Live](../packages/small-sea-live/README.md) documents and the Hub spec, update #331, and delete this file.

## What we need from a person

- On the laptop that's away: this repository, `uv` and Git, and somebody to type and close the lid.
- Which network each laptop is on. If both are on the same one, step 1 tells us much less.
- For step 2: a Cloudflare TURN key, kept in a file outside the repository, and leave to send test traffic through it.

Cloudflare gives 1,000 GB a month free and then charges $0.05 per GB, so these tests should cost nothing.

## Leave for later

Cloudflare's service for group calls, audio and video, browsers and phones as their own peers, other relay providers, Iroh's relays, choosing between ways automatically by speed, and a Manager screen for adding a relay.
