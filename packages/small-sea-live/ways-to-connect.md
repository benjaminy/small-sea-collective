# Two ways to connect, and what they have in common

On December 30 and 31, 2026 we gave the Hub a second way to connect two teammates, to see what any way must do.
The first is Iroh, which connects two computers directly.
The second is WebRTC, which can also use a relay or an address lookup that one of the two people brings.

An app can't tell which one it got.
[Rendezvous](../../Experiments/rendezvous/README.md) passes its story over either, unchanged.
The [Hub spec](../small-sea-hub/spec.md#real-time-connectivity) says how the Hub uses them, and [the Rendezvous README](../../Experiments/rendezvous/README.md#findings-between-two-laptops) has the times.

## A way to connect isn't a service

Iroh and WebRTC are ways to connect.
Tailscale, a relay and an address lookup are services that help.
An invitation lists addresses, ways to connect and temporary passwords.
It never says "Alice has Cloudflare".
Keeping these apart is what lets one person's service help both people: Bob's Hub uses Alice's relay without knowing or caring whose it is.

## What we saw

| Question | Iroh | WebRTC |
| --- | --- | --- |
| What must the inviting Hub know? | The invited person's device keys, and its own addresses | The same, and its public address or a relay's if the two can't reach each other's own addresses |
| What must the answering Hub know? | The inviter's device key and addresses, from the invitation | One invitation made for this computer alone, which works once |
| What must pass through storage? | An invitation. A reply too, if the answering Hub can't reach the other | An invitation and a reply for every connection, and again after a loss |
| What can either teammate contribute? | A computer that the other can reach, or Tailscale | Those, a relay, or an address lookup. One person's is enough |
| What survives a change of network? | The session does, in micro tests: the invitation follows Alice, and Bob's Hub dials again | The session should, with a new invitation and reply. Not tried by moving a real computer |
| How does each Hub know whom it's talking to? | The connection proves the team-device key | The invitation and reply are sealed and signed, and each names the certificate its writer will use |
| What does someone in the middle learn? | Whoever carries the traffic sees two addresses, when and how much. The same key appears each time, though we haven't checked who could see it | The same. The company behind the relay or lookup also learns both addresses as the Hubs prepare, even if it then carries nothing. It sees no lasting key |
| What does an app's author have to know? | Nothing | Nothing |

What they share sits above both of them: a sealed invitation and reply, a check of who's there against each Hub's own view of the team, an end time, and going back to the start after a loss.

## What Cloudflare's relay gave us

- **It fixed the case that failed.**
  With neither Tailscale nor a relay, two laptops on different networks didn't connect in our one try.
  With a relay from either person, all nine tries connected.
  Three of those could go directly and did, so there the relay helped them find each other and carried nothing.
- **It should cost a small team nothing.**
  Cloudflare gives 1,000 GB a month free and then charges $0.05 per GB.
- **It asks a lot of the person who brings it:** an account, a TURN key made in a dashboard, and a file that holds the key.
  The Manager has no screen for this yet.
- **It learns** both people's internet addresses, and when and how much they send. It can't read what they send.
- **A password can't be taken back.**
  It works until it expires, at most 48 hours later, even for a teammate who has since been removed.

## Should we build an abstraction over services now?

Not yet.
Both of our ways open a connection and keep it.
The way that would test the idea best is the one that doesn't: carrying messages through storage, a few seconds late, for a team that brings nothing else.
It would also need the Hub to move a session from one way to another while it runs, which it can't do.
That might change the shape of everything above, so [try it first](https://github.com/benjaminy/small-sea-collective/issues/333).
