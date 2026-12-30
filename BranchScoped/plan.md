# Can Alice and Bob find each other when their computers are really apart?

This is the plan for [#331](https://github.com/benjaminy/small-sea-collective/issues/331).
[Rendezvous](../Experiments/rendezvous/README.md) lets Alice share her position with Bob until an end time.
So far both Hubs have run on one computer, and we froze one to stand in for sleep and lost signal.
Now we put it on two laptops, with made-up positions.

**We want to know three things.**

1. Do two laptops connect, and how long does it take?
2. When one drops out, moves or sleeps, does each screen tell the truth?
3. How far do we get before we need a relay?

## What we found while planning

We tried a few things on one Mac.

- **Iroh connects over the network address, not just inside the computer.**
  Two endpoints on this Mac connected in about 0.01 seconds through its Wi-Fi address.
  That doesn't show that another laptop can do it.
- **If Alice changes networks, today's code would let Bob down.**
  Her invitation keeps her old addresses.
  If we only rewrote it with the new ones, a Bob who was trying to reconnect would take it for a different invitation and end the session as `offer_gone`.
- **Iroh may open a door in the home router.**
  Within 0.2 seconds it listed a public address with a different port, though we had turned off every outside service.
  Presumably it asked the router for one.
  If so, some laptops on different networks could connect with no relay.
  It also means that sharing opens a port in somebody's router, and the Python package has no switch for that.
- **Tailscale would spoil the result.**
  This Mac runs it, and Iroh lists its address too.
  If both laptops had it, they would connect through it and we'd think we had crossed networks unaided.
  Turn it off on both.

## 1. Rehearse on one laptop

Build only what the trip needs.

- **A Hub setting to listen on the network.**
  It's off unless a person turns it on.
  It affects only live sessions: apps still reach the Hub only from the same computer.
- **An invitation that follows Alice.**
  When her addresses change, her Hub rewrites the invitation.
  Bob's Hub knows it by its ID, and dials the newest addresses.
- **A terminal screen for Rendezvous**, with a made-up walk for each person.
  It shows what the app already says, and writes every change to a log with the time.
  The Hub's log adds whether the connection ran over the local network, the internet or a relay.
  Logs hold no real addresses, only what kind each was.
- **A way to set up two laptops.**
  Make both people on one laptop, as the micro tests do, then move Bob's folder to the other and delete the first copy.
  That's a shortcut: a real Bob would join from his own laptop.
  Check first that his folder works from a new place.

Storage has to outlive a closed lid, so it can't run on either laptop.
Use Cloudflare R2 with the test account, and keep the credentials out of the repository.
This would be the first time that invitations and the new encryption meet a real provider.
Rehearse with MinIO first and then with R2, both on one laptop, so that a storage surprise doesn't look like a network one.

Micro tests: the setting is off by default; the Hub's own API can't be reached from the network even when it's on; a stranger who dials gets nothing; Bob rejoins after Alice's addresses change; an invitation with new addresses is still the same one.

## 2. Try it on one home network

Run each trial three times.
Write down a guess first.

| Trial | Our guess |
| --- | --- |
| Alice shares, Bob accepts | Connects in under a second. The invitation itself could take a minute to arrive, because without a notification service the Hub looks every 60 seconds |
| Turn off Bob's Wi-Fi for 10 seconds | Positions age, then catch up. No "trying to reconnect" |
| Turn it off for 2 minutes | "Trying to reconnect" after about 30 seconds, then back within a few seconds of Wi-Fi returning |
| Close Bob's lid for 5 minutes | The same as above, from the moment it opens |
| Close Alice's lid for 5 minutes | Bob's screen shows her last position getting older |
| Close Bob's lid, and open it after the end time | Within about 5 seconds, his screen says that sharing is over. It never shows the old position as live |
| Close Alice's lid past the end time | Bob's screen ends on time. She sends nothing when she wakes |
| Alice stops while Bob's lid is closed | He learns that the invitation is gone, and not why |

A sleeping Mac may wake briefly by itself.
Look in the logs for positions sent while Alice's lid was closed.
She might reasonably think that a closed laptop shares nothing.

## 3. Cross networks without a relay

Put one laptop on home Wi-Fi and the other on a phone's hotspot.
Tailscale stays off.

1. Alice at home, Bob on the hotspot.
2. Alice on the hotspot, Bob at home.
3. Start both at home, then move Bob to the hotspot.
4. Start both at home, then move Alice.

Alice listens and Bob dials, so the first two may well differ.
Our guess is that Bob reaches Alice at home if her router opens a port, and can't reach her on the hotspot.
Write down which kind of address worked.
Two networks can't tell us how often this works for people in general.

## 4. Decide about a relay

Come here with the results of step 3, and stop for a person to decide.

A relay helps two computers find a direct path, and passes their encrypted messages along if there isn't one.
[Iroh's makers](https://docs.iroh.computer/concepts/relays) say that about 9 in 10 "networking conditions" allow a direct path, without saying how they know.
They run free public relays that they call suitable for development and testing.
Anyone [can run their own](https://docs.iroh.computer/iroh-services/relays/self-hosted), which takes a server with a public name.

**A relay can't read positions, but it can recognize a computer.**
It learns the key that each computer connects with, and must see their addresses and when they talk.
We dial each computer by its lasting key for the team, so it could follow Alice from one trip to the next.

| Choice | What it costs |
| --- | --- |
| No relay | Some people can't connect, and the app says so |
| The makers' public relays | One company sees who connects to whom, and may slow or stop it |
| One that a teammate runs | Somebody has to set it up and pay for it. We've [looked at this before](../Experiments/RealTimeTransport/README.md) |

[Tailscale](https://tailscale.com/docs/reference/derp-servers) made similar choices: its relays know each computer by its public key, can't read the traffic, and can be replaced by your own.

**If step 3 needs a relay, we suggest one run through the public ones**, with throwaway people and made-up positions, to see whether it fixes what failed.
That sends the test computers' keys and addresses to the relay's operator, so ask first.
It wouldn't settle what Small Sea should use.

**Sketch the fix for being recognized, and don't build it yet.**
Alice's invitation is already sealed and signed, so it could carry a new key for that one session.
Bob's side is harder: he would connect with a new key too, then prove inside the connection which computer he is.
WebRTC [vouches for temporary keys](https://www.rfc-editor.org/rfc/rfc8827) this way, and a [later attack](https://www.rfc-editor.org/rfc/rfc8844) shows what such a proof must name.

## 5. Write down what happened

- Put the results in the Rendezvous README, with the guesses beside them, including the wrong ones.
- Update [what we haven't proved](../Documentation/crypto/live-and-carried.md#what-we-havent-proved) and the Hub spec.
- Say what a person should be told before sharing over a network: what opens in their router, and who can see that they connected.
- Open issues for whatever is left, and delete this file.

## What we need from a person

- A second laptop.
  It needs this repository, its Python packages and Git.
- About two hours with both laptops and a phone.
  The trials need lids closed and Wi-Fi switched by hand.
- Three answers: may a session open a port in your router, may we use the R2 test account, and, only if step 3 needs it, may we use the public relays?

## Leave for later

Phones, GPS, maps, battery use, café and office networks, moving a session to another of Bob's computers, and joining a team from two laptops.
