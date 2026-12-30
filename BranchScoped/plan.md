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

The testbed is [Rendezvous](../Experiments/rendezvous/README.md), between two real laptops.
One stays at home, and the other is away and reaches it over Tailscale.

## 1. Two laptops, with what we have

The home laptop is Alice, and stays open.
The one that's away is Bob.

- **Over Tailscale.**
  `try_it.py start --away bob --address <the home laptop's Tailscale address>` should already work, with storage and notifications also going over Tailscale.
  This shows what Tailscale gives a team that has it.
- **Without Tailscale carrying the session.**
  Tailscale has to stay on, because it's how we reach the home laptop.
  So add a trial setting that keeps live sessions off its addresses.
  Leaving them out of the invitation may not be enough, because Iroh can switch to a better path after it connects.
  Check the Hub's log for the path it really used.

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
- **A network that blocks UDP.**
  See if the relay still works over TLS on port 443, which is what a strict office or hotel might allow.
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
- If two of Bob's computers answer, her Hub takes the first that it sees and tells the other, as it does now.
- Whoever can read the storage learns that someone replied, and when. Write that down with the other known gaps.

Each Hub may write only the results listed in [its spec](../packages/small-sea-hub/spec.md), so add this one.

Our guess: with storage alone, this adds up to another minute, because now both Hubs wait for news.
With notifications it adds less than a second.

## 4. WebRTC as a second way

- Put it beside [`link.py`](../packages/small-sea-live/small_sea_live/link.py), with the same few operations.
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
  Alice's Hub uses it to make a password that expires, and seals that for Bob only if step 2 shows that he needs one.
  For this pilot the key comes from a file outside the repository.
  A real one belongs in the Manager.

Micro tests: a stranger who has the relay's password still can't join; a swapped fingerprint is refused; a removed teammate's reply is ignored; Rendezvous passes its story either way, with no change to the app.

Then run it between the two laptops, with and without the relay.

## 5. Write down what the two had in common

- What every way must do.
  A first guess: prove which teammate's computer is there, keep messages unreadable to whoever carries them, say when the connection is lost, and say what kind of path it uses.
- What differed, and which of those differences an app has to know about.
- For Cloudflare: what improved, what it cost, and what it learns about the people using it.
- Whether the abstraction is worth building now, and which third way would test it best.

Put the results in the experiment READMEs, the [Small Sea Live](../packages/small-sea-live/README.md) documents and the Hub spec, update #331, and delete this file.

## What we need from a person

- On the laptop that's away: this repository, `uv` and Git, and somebody to type and close the lid.
- Which network each laptop is on. If both are on the same one, step 1 tells us much less.
- For step 2: a Cloudflare TURN key, kept in a file outside the repository, and leave to send test traffic through it.

Cloudflare gives 1,000 GB a month free and then charges $0.05 per GB, so these tests should cost nothing.

## Leave for later

Cloudflare's service for group calls, audio and video, browsers and phones as their own peers, other relay providers, Iroh's relays, choosing between ways automatically by speed, and a Manager screen for adding a relay.
