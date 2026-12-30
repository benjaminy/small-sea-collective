# Can Alice and Bob find each other when their computers are really apart?

This is the plan for [#331](https://github.com/benjaminy/small-sea-collective/issues/331).
[Rendezvous](../Experiments/rendezvous/README.md) lets Alice share her position with Bob until an end time.
So far both Hubs have run on one computer.
Now we put it on two laptops, with made-up positions.

Small Sea should [start with cloud storage and use whatever else people have](../architecture.md#start-small-and-use-whatever-people-have).
So we want to know two things.

1. **What is it like for people who bring only storage, and what does each extra improve?**
   They may still get a direct connection, if the two laptops can find one by themselves.
   The extras here are notifications and a relay.
2. **When a laptop sleeps, moves or drops out, does each screen tell the truth?**

## 1. Rehearse on one laptop

**Done, on this Mac with local storage.**
The [Rendezvous README](../Experiments/rendezvous/README.md#findings-on-one-laptop-before-trying-two) has the results.

- With storage alone, Bob waited 41 to 58 seconds to see Alice's invitation.
  With notifications he waited about a quarter of a second.
  After that, connecting took under 0.2 seconds either way.
- Losing storage doesn't stop a session that has already started.
- Alice's invitation follows her to a new address. Tested with a pretend network, and with real Iroh only as far as hearing about the new address.
- `try_it.py` makes throwaway people, opens the app in a terminal, and logs each change with its time.

## 2. Two laptops on one home network

### Build (done)

- **A Hub setting to listen on the network.**
  It's off unless a person turns it on.
  It affects only live sessions: apps still reach the Hub only from the same computer.
- **A way to move Bob to the other laptop.**
  Make both people on one laptop, copy his folder across, and delete the first copy.
  A real Bob would join from his own laptop, so this is a shortcut.
- **An honest wait.**
  Alice's screen says "Waiting for Bob to answer" when he may not have been told yet.
  It should say that this can take a minute.
- **The kind of connection, in the Hub's log**: local network, internet or relay, and no addresses.

Micro tests: the setting is off by default; the Hub's own API can't be reached from the network even when it's on; a stranger who dials gets nothing.

Storage and the notification server run on Alice's laptop, so hers stays open in this step.
Turn Tailscale off on both laptops, or it will carry the connection and hide what we want to see.

### Try

Write down a guess before each trial, and run it three times.

| Trial | Our guess |
| --- | --- |
| Alice shares and Bob accepts, with storage alone | Up to a minute to see the invitation, then under a second |
| The same, with notifications | About a second in all |
| Turn off Bob's Wi-Fi for 10 seconds | Her position gets older, then catches up |
| Turn it off for 2 minutes | "Trying to reconnect" after about 30 seconds, then back within a few seconds of Wi-Fi returning |
| Close Bob's lid for 5 minutes | The same, from the moment it opens |
| Close Bob's lid, and open it after the end time | Within about 5 seconds, his screen says that sharing is over. It never shows the old position as live |
| Alice stops while Bob's lid is closed | He learns that the invitation is gone, and not why |

The laptops' clocks differ a little, so note by how much.

## 3. Two different networks

Put one laptop on home Wi-Fi and the other on a phone's hotspot.
Storage has to be somewhere both can reach, so use the R2 test account.
First repeat the rehearsal on R2 from one laptop, so that a storage surprise doesn't look like a network one.
R2 also lets us close Alice's lid.
Her Mac may wake briefly by itself, so check the log for positions sent while it was closed.

Try each of these with Alice at home and then with Bob at home, because she listens and he dials.
Then move each of them from one network to the other during a session.

| What they have | What to look for |
| --- | --- |
| Storage alone | Whether the laptops find a direct connection. If they don't, nothing live works today, so note what each screen says |
| Storage and a relay | Whether that fixes what failed, and whether it's quicker after a move |

For the relay, use [the free public ones from Iroh's makers](https://docs.iroh.computer/concepts/relays), which they call suitable for development and testing.
They would see the test computers' keys and addresses, so ask the project owner first.
Two networks can't tell us how often any of this works for people in general.

## 4. Write down what happened

- Put the results in the Rendezvous README, beside the guesses, including the wrong ones.
- For each extra, say what it improved and what it asked of the person who brought it.
- Say what we learned about relays.
  They can't read positions, but they see the same key each time a computer connects.
  A new key for each session, vouched for inside the sealed invitation, might fix that.
  Sketch it only if we mean to go on with relays.
- Recommend one next step.
  One open question is what Rendezvous should do when it can't connect.
  Sending positions through storage would weaken their protection, so the app and the people using it would have to choose that.
- Update [what we haven't proved](../Documentation/crypto/live-and-carried.md#what-we-havent-proved) and the Hub spec, open issues for what's left, and delete this file.

## What we need from a person

- A second laptop with this repository, its Python packages and Git.
- About an hour for step 2, to close lids and switch Wi-Fi by hand, and another with a phone for step 3.
- For step 3: may we use the R2 test account and the public relays?

## Leave for later

Phones, GPS, maps, battery use, café and office networks, configuring routers, a relay that a teammate runs, moving a session to another of Bob's computers, and joining a team from two laptops.
