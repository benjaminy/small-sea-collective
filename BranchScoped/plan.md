# What can a returning computer safely do?

Alice has one laptop. She backs it up, removes Bob from the team, keeps working, and later restores the backup.
On January 1, 2027 we tried this with real Hubs and local storage (MinIO). Afterwards:

- Her laptop listed Bob as a teammate again.
- She shared a new folder, and Bob's Hub could open it.
  Files offers it to him in the ordinary list.
- She couldn't upload to her existing folder or to the team's Core.
  The newest uploads there need a key that she made when she removed Bob, and the backup doesn't have it.
- Carol had heard about the removal, but Alice couldn't read Carol's news either.

Without a removal, her laptop still couldn't publish Core, and we found no way out.

**The first problem to fix is the silent sharing.** Being locked out is annoying, but it doesn't show anyone her work.

## The idea

**A restored laptop can find uploads in its own storage that it signed and doesn't remember making.**

- An ordinary laptop that was only offline finds nothing like that.
  Anything new in Alice's storage was signed by another of her computers.
- Two running copies of one laptop might find each other's uploads.
  We may not be able to tell that from a restore.
- The signature can be checked without the key that opens the upload, so this should work even when Alice is locked out.
  We tried that by hand on January 1, and it does.

**How does a laptop know what it has forgotten?** We have two candidates, and the work may turn up a better one:

- **A key it doesn't hold.**
  The Hub makes a new key before its first upload after a removal, and each upload names its key.
  So if the laptop signed an upload with a key that it doesn't have, it has forgotten something, and perhaps a removal.
  This needs no new record, and we saw it after a full restore. It misses a restore that lost no key, such as the one above without a removal.
- **A record of its own uploads**, or of just enough to notice a gap.
  This catches more, but it's more to store, and a crash at the wrong moment could look like a restore.

## What it can't do

If the storage shows an old copy, or Alice never uploaded anything after removing Bob, her laptop may have nothing to find.
Then only a person or a teammate's computer can tell her.
We should say so plainly, and never tell her that she is up to date because the check found nothing.

## Steps

### 1. Write down what we can promise (done)

See [the account](../Documentation/crypto/returning-computers.md).

Cover four kinds of computer (offline for a long time, restored, partly restored, and copied) with storage that is current, out of date or unreachable.
For each, say what the computer knows, what it can find out, and what it should do.
Most of this we can reason out. Mark what we tested and what we only argued.

This belongs in `Documentation/crypto/`, as the first entry in an account of what we have established about security, what we have only reasoned about, and what we haven't examined.

### 2. Keep the failure as a micro test (done)

See `tests/test_restored_computer.py`. It also covers getting back only the keys, or only the team's records.

Turn the January 1 probe into a micro test that fails today.
Let Bob look for the new folder through the ordinary list of folders, to settle whether he finds it.

### 3. Sketch how Alice gets going again (done)

See [the sketch](../Documentation/crypto/returning-computers.md#getting-alice-going-again).
With her own lost key put back by hand, the code we have restored the removal and let her publish again.

Do this before choosing the check, because what she needs to recover may be what we should record.
Write a short sketch and try the cheap parts. Don't build recovery yet.
If it drags on, go ahead with the check, since that is what stops the sharing.

**The main question: can Carol's computer remind Alice about Bob?**
We're betting that a few people who cooperate can settle what would otherwise take a trusted server, and this tests that.
Today Alice's laptop can't open Carol's news.
We checked why: Carol sent her keys to a public key that Alice's laptop published when it removed Bob, and the backup lacks its private half.
Carol's news is a reason to ask Alice, and doesn't decide for her.

Alice also has to look over whom she trusts, and publish again over uploads that she can't open:

- With a second computer, could she link the laptop again as a new one?
- Would publishing her full history afresh be safe, and what would her teammates see?
- What if the uploads she can't open hold work that nobody else took in?

### 4. Build the check (done)

The Hub keeps one signed note per computer in its owner's Core storage, naming the key it encrypts with, and also compares its key with Core.
See [how the Hub notices](../Documentation/crypto/returning-computers.md#how-the-hub-notices).

- Choose what shows that the laptop has forgotten something, using what steps 1 to 3 found.
  Prefer the simplest that stops the sharing with Bob.
- Before the Hub shares anything for a team, it looks for that in Alice's own storage.
- If it finds it, it stops sharing for that team and says why.
  Sharing includes uploads by any app, sending its keys to others, and live connections.
  Reading still works.
- Only Alice's own Hub applies this rule. A computer that doesn't run it can still share with Bob, and nobody else can stop it.

Decide while building:

- **Where to look.**
  A new folder has no earlier uploads, so looking there finds nothing.
  Core's newest upload would show a removal that was published.
  If Alice published a folder after the removal and not Core, only that folder shows it.
  See whether one small signed record that changes with every upload would be simpler than looking in several places.
- **How often.**
  Once after starting catches a restore. A second copy can appear at any time.
  Count the extra requests, since each costs about a second on Dropbox or Drive.
- **When storage can't be reached.**
  An upload can't happen then either, but a live connection can.
  Propose an answer and ask.
- **More than one computer.**
  If Alice's phone uploaded last, its upload may hide the laptop's forgotten one.
- **NoteToSelf** is encrypted but not signed by each computer, so this check doesn't cover it.
  Say what a restore does there before deciding whether that matters now.
- **If we keep a record**, existing installations have none yet, and their first look must not stop everyone.

### 5. Test it (done, except a phone beside the laptop)

See `tests/test_restored_computer.py` and `packages/small-sea-hub/tests/test_forgotten_history.py`.

- Restored, and it forgot a removal: it stops before anything reaches Bob, when her storage or her own records show the sign.
- Restored, and it forgot something else, such as an invitation: there may be no sign, and nothing new reaches Bob.
  The question is whether Alice can recover and publish again. Today she can't, and the Manager now says so.
- Restored, with no sign of it anywhere: we can't detect it, and we write that down.
  We won't add a full record of uploads to catch more.
- Offline for a long time while Alice's other computer worked: it doesn't stop.
- Partly restored, such as a Hub that remembers every upload beside a Manager that has forgotten the removal, and the reverse.
  Look at this before choosing the check: what it compares may live in different files from the decision about Bob.
  One case may show itself without storage: each key lists the removals known when it was made.
  If the keys are newer than Core, the key in use lists a removal that Core hasn't heard of.
  We saw this, and the new micro test shows that Bob can then open a new folder.
- Two copies of one laptop: find out when they notice each other, and how much gets out first.
  We promise nothing here, since both could look before either uploads.
- A crash before, during and after an upload, and a reply that never arrives: no false alarm.
- Storage that shows an old copy: the check finds nothing, as we said it would.

### 6. Write up Alice's way back (not built on this branch)

Step 3 found a way that works once Alice has her lost key.
Where that key should come from is a security decision of its own: keeping copies in her storage changes what someone with an old backup can open.
It also depends on letting a team drop one stolen computer, which we can't do yet.

So an issue records what we tried, the choice, and what it depends on.
Until then, a restored Alice is safe and stuck.

## Not on this branch

- Recovering when the only computer is lost. That needs its own design.
- Storage that lies on purpose, beyond saying what it can hide (#265).
- The simpler Constitution (#328) with real encryption, which comes next, and then starting a fresh team.
- Database migrations, older software meeting newer, and the slow first download of a long history.

## Done when

- A restored laptop with honest, reachable storage that shows its later uploads doesn't share with someone Alice removed.
- An ordinary laptop that was offline isn't stopped.
- The written promise matches the tests, and says what we can't detect.
- An issue says exactly what Alice still needs to carry on.
