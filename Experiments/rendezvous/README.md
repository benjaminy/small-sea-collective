# Alice, Bob and Carol find each other

Does the thin slice of [Small Sea Live](../../packages/small-sea-live/README.md) give an app author enough to build [Rendezvous](../../packages/small-sea-live/find-each-other.md)?

`rendezvous.py` is the app, without a map: it lists who can see me, where the others are, and how old each position is.
It talks only to its own Hub.
`test_rendezvous.py` plays the story with a real Hub process for each computer, simulated positions, and MinIO as storage.

```
.venv/bin/python -m pytest -q -s Experiments/rendezvous
```

It needs MinIO and no accounts.
Run it with `-s` to read what each person sees.

To try it yourself, start some throwaway people, then open each one's app in another terminal.

```
PATH="$PWD/.venv/bin:$PATH" python Experiments/rendezvous/try_it.py start
.venv/bin/python Experiments/rendezvous/try_it.py open alice
.venv/bin/python Experiments/rendezvous/try_it.py open bob
```

Add `--ntfy` to the first command for a local notification server, in Docker.
Without one, an invitation can take a minute to arrive.

To put Bob on a second laptop on the same home network, make both people on the first and carry him across:

```
PATH="$PWD/.venv/bin:$PATH" python Experiments/rendezvous/try_it.py start --away bob    # first laptop
PATH="$PWD/.venv/bin:$PATH" python Experiments/rendezvous/try_it.py join bob.tar.gz     # second laptop
```

Then open each person's app on their own laptop.
The file holds Bob's private keys and the first laptop serves storage to the network, so use this only at home and only for these made-up people.
A real Bob would join from his own laptop and never move his keys.

If the laptops can reach each other over Tailscale, add `--avoid-tailscale` to both commands to see whether they connect without it.
Storage and notifications may still use it, as they do if `--address` is a Tailscale address.
Each Hub's log says every kind of path that a session could use or did use, and warns if one of them was Tailscale's.
If it warns that reports were lost, that run can't show whether Tailscale was avoided.
It also can't see a path that opened and closed in the moment before it began to listen.
If a laptop sends its ordinary traffic through Tailscale (an exit node or a subnet route), the log can't tell, so turn that off first.

With `--away` or `join`, `--relay FILE` gives the people on that laptop a relay, and `--relay-only` lets nothing but a relay connect them.
`--lookup URL` names a server that tells both laptops their public addresses.
[`relay.py`](../../packages/small-sea-hub/small_sea_hub/relay.py) says what the file holds.

When you stop, each Hub's log is copied to `Scratch/rendezvous/`.

## Findings (December 29, 2026)

**It is enough.**
The app never sees a key, a computer or an address.
It decides what a position is, which of two is newer, and what to say.

**One number does the work of three.**
Each reading says how many seconds of sharing were left when it was taken.
Both computers count down to the same moment, so the difference is the reading's age, and the reading with less time left is the newer one.
It is only as good as the first message: Bob's countdown runs late by however long Alice's reply took to reach him, so positions look that much newer than they are.
We had planned to send a sequence number and an age.
An age goes wrong when a message waits in a sleeping computer: half an hour later it would still say "5 seconds ago".
If someone corrects either computer's clock during the trip, the ages are wrong.
If Alice's clock moves back, Bob's app also takes her new positions for old ones, and ignores them until her countdown catches up.

**Three people needed no group protocol.**
Alice shares with Bob and Carol in two separate sessions.
Carol's app has nothing to show her about Bob, and stopping one leaves the other alone.

**A computer that drops out rejoins without asking anyone.**
Iroh takes about 30 seconds to notice.
Until then Bob sees the position getting older, and after that "trying to reconnect".

**Only the computer that answered can come back.**
Bob's laptop is told that another of his computers answered, even while his phone is out of range.
If the phone's battery dies, Alice has to invite him again.

**Next week's new computer gets the files and not the trip.**
It could read a file that Alice had kept in the team.
We searched its disk, Bob's phone's, Alice's and the storage for her coordinates and the session's ID, and found neither.
That search would miss anything encrypted or transformed.

**The list of who can see me has to come from the Hub.**
A reviewer found that Alice could invite Bob twice, stop the second session, and be told that Bob couldn't see her while the first went on.
The app kept its own list, and had lost track of one.
Now it refuses a second session with the same person, and asks the Hub what is open.
That also covers a second window on the same computer.
It doesn't cover Alice's other computers: her laptop can't tell her that her phone is sharing.
Perhaps an app should be able to ask its Hub to stop everything it sends to one person, but we haven't needed that yet.

**Bob often can't know why it ended.**
If he is away and Alice's invitation goes from her storage, she probably stopped, but a damaged file looks the same.
So his app says that the invitation is no longer available.

**Rough edges.**
Bob's laptop goes on listing the invitation that his phone answered, until sharing ends.
It learns otherwise only by trying.

## Findings on one laptop, before trying two

**If Bob can't reach Alice, she can reach him.** (December 30, 2026)
His Hub tries for 10 seconds, then leaves a sealed reply in his storage, and hers calls back.
With notifications they connected about 0.2 seconds after that, in all four tries.
With storage alone it took 30 to 48 seconds more, in four tries, because her Hub looks once a minute.
This was on one computer, with Alice's Hub giving out an address where nobody listens.

**If neither can reach the other with Iroh, WebRTC connects them, and the app doesn't change.** (December 30, 2026)
With notifications that took 10.2 to 10.3 seconds from when Bob accepted, in four tries.
With storage alone it took 45 to 57 seconds, in four tries.
Both Hubs gave out addresses where nobody listens, but WebRTC could connect directly, on the same computer.
So this says nothing yet about real routers, where a late answer could take up to 30 seconds more.

**If they can't connect directly at all, one person's relay is enough.** (December 30, 2026)
Both Hubs ran on one Mac and had no addresses except the relay's, so every message went through it.
These are the seconds from when Bob accepted until he was connected:

| Whose relay | With notifications, Cloudflare | Storage alone, Cloudflare | Storage alone, local coturn |
| --- | --- | --- | --- |
| Alice's | 10.7, 10.7 | 78 | 77, 78 |
| Bob's | 12.1, 12.1 | 111 | 107, 112, 116 |

Bob's takes longer because Alice's Hub first learns of it from his reply, and then has to write a new invitation.

At first, every try with storage alone failed.
The invitation had waited more than a minute without sending anything, and by then the way back from the relay was gone.
In a separate test with the local relay, tries after 90, 120 and 150 idle seconds all failed.
With a small packet every 15 seconds, as WebRTC's rules advise, all three worked.
Home routers forget idle connections too, so this isn't only about relays, but we haven't tested one.

**Finding the invitation takes far longer than connecting.**
We timed five pairs of people at once, with and without a notification server, all on one computer.

| Seconds | Without notifications | With them |
| --- | --- | --- |
| Alice shares → Bob sees the invitation | 41 to 58 | 0.23 to 0.27 |
| Bob accepts → he sees her position | 0.10 to 0.17 | 0.16 to 0.20 |
| Bob accepts → she sees that he's connected | 0.07 to 0.08 | 0.10 to 0.11 |

Without notifications, Bob's Hub looks once every 60 seconds, so the wait depends on when Alice happens to share.
In one trial her 30 seconds of sharing were over before Bob saw that she had invited him.
`try_it.py time` repeats this.

**Losing storage doesn't stop anyone who is already connected.**
We froze MinIO in the middle of a session.
Positions kept arriving, Bob dropped out and came back, and either of them could stop.
Alice couldn't start sharing with anybody new.
If storage doesn't answer at all, her app says only that it is inviting them, for longer than the minute we waited.

**Her screen was wrong when storage was slow, and now isn't.**
When Bob stopped, Alice's Hub cleared her invitation before telling her app.
With storage down, her screen said for 19 seconds or more that he could still see her.
The Hub now tells her at once, and clears the invitation in the background until it succeeds.

**A computer that wakes may take another 30 seconds to notice that it's alone.**
If Alice stops while Bob's computer sleeps, his Hub usually notices within 5 seconds of waking.
In about 1 run in 7 it still said "connected" long after that, and in the one that we timed it took 30 seconds.
It seems that Iroh sometimes starts its wait for a silent computer over again.
Two runs on a busy computer took more than 45 seconds, which we can't explain.
Meanwhile Bob sees Alice's position getting older, but not that sharing is over.
The Hub could notice that its own clock had jumped, and check the connection at once. We haven't built that.

**An invitation now follows Alice to another network.**
Her Hub rewrites it with her new addresses, and Bob's dials those.
We first tested this with a pretend network, and it passed while the real thing was broken: Iroh reports a new address from a thread of its own, and that report failed, so the Hub never heard.
A micro test with real Iroh now covers the report.
Nobody has yet carried a computer from one network to another.

**A person's folder couldn't be moved.**
The database held the full path of each private key, so Bob stopped working when his folder went somewhere else.
It now holds only the name of the key's file.

**Iroh asks the router for a port whenever it starts.**
It does so even when it listens only inside the computer, as in all of these tests.
We saw it look for a router (UPnP), and [its source](https://docs.rs/crate/portmapper/0.20.3) says it then asks for a mapping that can last two hours.
Rust programs can turn that off, and the Python package can't.
On a Mac, the Hubs in these tests now run in a [sandbox](../../devtools/local-only.sb) that lets them talk only to this computer.

## Findings between two laptops

On December 31, 2026 we followed [this script](../../BranchScoped/two-laptops.md) with real laptops on two networks.
The home one was on fiber, and the other on a slow Starlink connection.
Storage and notifications ran on the home laptop, and always went over Tailscale.
Alice was at home, except in the last row.

**With a relay to help, they connected in all nine tries.**
These are the seconds from when Bob accepted until he was connected:

| What the live session could use | Seconds | How it went |
| --- | --- | --- |
| Anything | 1.3, 0.4, 0.4 | Tailscale, by Iroh |
| Anything but Tailscale | gave up after 156, in one try | |
| The same, and Alice's relay | 17.1, 17.1, 20.0 | directly over the internet, by WebRTC |
| Only Alice's relay | 14.2, 12.1, 13.0 | Cloudflare's relay, by WebRTC |
| Only Bob's relay, with Bob at home | 21.0, 24.3, 16.1 | Cloudflare's relay, by WebRTC |

**A relay can help two computers connect directly.**
With Alice's relay configured, all three sessions went straight between the laptops, and the relay carried none of them.
Without it, our one try failed.
We think that's because our Hubs then have nobody to ask for their public addresses: we turned off Iroh's relays, and the server that WebRTC would ask.
We can now test that explanation, with `--lookup`. We haven't tried a pair of routers that blocks direct connections.

**The relay's company learns both laptops' addresses even when it carries nothing.**
Both Hubs contacted Cloudflare in every session that had a relay, including the three that then went directly.

**Connecting is slower than on one laptop, mostly because of fixed waits.**
Except where noted, this comes from reading the code and comparing the rounds, not from a test of its own.

- Bob's Hub gives Iroh 10 seconds to itself before it prepares WebRTC.
- To learn the laptop's public address, WebRTC asks from each of its network addresses, and waits up to 5 seconds for all the answers.
  On the home laptop, Cloudflare's server answered in 0.01 seconds over the home network, and a question sent from Tailscale's address got no answer in 5.
  With only the relay allowed it doesn't ask, and both Hubs were ready about 5 seconds sooner.
- If the relay is Bob's, Alice's Hub learns of it from his reply, and both Hubs prepare a second time.

**Two screens misled us when they couldn't connect.**
Alice's said "Waiting for bob to answer" the whole time, though he had accepted and his Hub was trying.
When his Hub gave up, his screen showed the same invitation again, as if it were new.
We haven't changed either.

We haven't yet turned off Wi-Fi, closed the lid, or changed networks in the middle of a session.

## What we simulated

Freezing a Hub's process stood in for a computer that is asleep or out of range.
We first tried a fake network that could drop packets.
Iroh found another path around it within about two seconds, which is good for Bob and no use for a test.

We haven't tried a computer that really sleeps, a phone or GPS.
