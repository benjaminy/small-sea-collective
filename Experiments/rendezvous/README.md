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

## What we simulated

Freezing a Hub's process stood in for a computer that is asleep or out of range.
We first tried a fake network that could drop packets.
Iroh found another path around it within about two seconds, which is good for Bob and no use for a test.

We haven't tried different computers, a real radio, a computer that really sleeps, a phone or GPS.
