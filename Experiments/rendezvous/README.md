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
We had planned to send a sequence number and an age.
An age goes wrong when a message waits in a sleeping computer: half an hour later it would still say "5 seconds ago".
If someone corrects either computer's clock during the trip, the ages are wrong until the next reconnection.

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

**Rough edges.**
Bob's laptop goes on listing the invitation that his phone answered, until sharing ends.
It learns otherwise only by trying.

## What we simulated

Freezing a Hub's process stood in for a computer that is asleep or out of range.
We first tried a fake network that could drop packets.
Iroh found another path around it within about two seconds, which is good for Bob and no use for a test.

We haven't tried different computers, a real radio, a computer that really sleeps, a phone or GPS.
