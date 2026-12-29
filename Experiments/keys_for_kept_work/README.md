# Which keys should protect work that people keep?

Giving each computer one lasting key handled the lost-phone story most simply.
A newcomer can receive the *list* of a computer's old keys, so we don't need to lock each old key inside the next one.

This is part of the evidence behind [our recommendation](../../Documentation/crypto/keys-for-kept-work.md) for [issue 264](https://github.com/benjaminy/small-sea-collective/issues/264).
It ran on December 28, 2026.
The model uses real encryption and signatures, but it has no Hub, network or Git.
It shows what each design lets people read, not that any design is secure.

## The designs

- **B, one key each.**
  A computer encrypts all its uploads with one key.
  When it stops accepting someone, it makes a new key and locks the old one inside it.
  A newcomer gets the newest key and unlocks the rest.
- **B without locks.**
  The same, but a newcomer gets the whole list of old keys in one sealed message.
  [p2panda](../../Documentation/history-access-prior-art.md#p2panda-where-is-the-line-between-data-and-messages-and-must-everyone-agree) hands over a group's keys this way.
  I added this while building the model.
- **E, a snapshot.**
  A newcomer gets a signed copy of the history, encrypted with a fresh key.
  Everyday uploads use [the Sender Keys code](sender_keys.py) that the project used until December 29, 2026.

In both forms of B, a computer hands over its own keys and those of the same person's other computers.
That is how Alice's laptop can supply the lost phone's key.

## What happened

| | B | B without locks | E |
|---|---|---|---|
| Bob gets the lost phone's work | yes | yes | yes |
| Bob can check that Alice wrote it, without the laptop's word | yes | yes | yes |
| Bob can open the newest stored upload before anyone uploads again | yes | yes | **no** |
| Bob can follow the laptop's next update | yes | yes | yes |
| Bob can open the upload that lost the race | **yes** | **yes** | no |
| Carol has work that Alice never merged. Once Carol's computer accepts Bob, he can use her next update | yes | yes | **only if her computer sends a snapshot too** |
| Stored uploads that a thief with the laptop can open | 30 of 30 | 30 of 30 | 28 of 30 |
| Uploads that the phone's newest key opens by itself | 8 of 8 | 6 of 8 | 0 of 8 |
| Bytes the laptop sends to admit Bob, after 10 edits | 794 | 1,066 | 15,706 |
| The same, after 400 edits | 794 | 1,066 | 309,586 |
| Bytes the laptop sends to drop Bob | 2,190 | 1,793 | 2,519 |
| Keys the laptop keeps after 400 edits | 11 | 11 | 825 |

The byte counts are for tiny files in a wasteful format, so only the pattern matters.
They include a field for the newest commits, added for [the attacks](ATTACKS.md) and left empty in both forms of B here.
E's cost grows with the history, and B's doesn't.
The list in B without locks grows by one short key each time that computer drops someone.

Only the inviter had to be online for Bob to get Alice's folders.
In every design he had to wait for Carol's computer before he could read what she uploads.

## What was the same in every design

- **A computer that hasn't heard keeps sharing.**
  Bob could open what Carol's tablet uploaded until the tablet heard that he was out.
  The laptop's thief could do the same.
- **A late computer also leaks its teammates' new work.**
  Carol's laptop had stopped sending Bob its keys.
  But the late tablet merged that work and uploaded the result, and Bob could open it.
  No choice of encryption fixes this.
- **The laptop couldn't pass off its own words as the phone's.**
  It tried a forged commit and a swapped signing key, and Bob rejected both.
  This rests on signed commits and signed team records, not on the encryption.

## What I learned from building it

- **The locks buy very little here.**
  They save sending a few dozen bytes for each old key.
  In return they need extra stored objects that a provider could withhold, and they let one newest key open everything that its computer ever uploaded.
  They also create a new thing to forge.
- **E needs an extra promise that we hadn't planned.**
  A newcomer can't open the newest stored upload, so the snapshot has to say which history that upload holds.
  Without that, Alice's laptop couldn't publish on top of the phone's work.
  The newcomer has to take the sender's word for it.
- **E's advantage is small.**
  It keeps the losing upload closed to Bob.
  The thief lost only two old uploads, and still had that work in the laptop's own files.
- **E's snapshot must be chosen with care.**
  The model sends whatever the laptop is working on, even work that it hasn't published.

## Predictions

I wrote 12 predictions before the first run.
All held, but E needed the extra promise above before it could finish the story.
I had also expected a bigger gap in what the thief could open.

## What this doesn't show

- What a hostile storage provider or teammate can do.
  [The attacks](ATTACKS.md) try that.
- Whether a person's computers should hand over each other's keys while both are in use.
  In B, the laptop can let Bob read what the phone uploads *next*, before the phone has heard of him.
- What a newcomer should do when two people name different newest commits.
  The model keeps the first report, which [the attacks](ATTACKS.md) show is a mistake.
  [A later experiment](REPORTS.md) tries better rules.
- When a computer should make a new key.
  Here a person tells each computer directly, and [a later experiment](REMOVALS.md) lets the news arrive late.
- What happens when a dropped person comes back.
  In B, they would get the keys for the time they were away.
- E paired with B's everyday keys instead of Sender Keys.

## Run it

It takes about 45 seconds, attacks and reports included, and needs no other programs.

```sh
.venv/bin/python -m pytest -q -s Experiments/keys_for_kept_work
```
