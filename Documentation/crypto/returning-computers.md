# What can a returning computer safely do?

**A computer that has been away, or was restored from a backup, may have forgotten whom its owner stopped trusting.**
It can't always find that out, so we can't promise that it will.
This says what we can promise, and which parts we have tested.

We are amateurs at this.
A specialist should review it before real people depend on it.

## The problem

Alice has one laptop.
She backs it up, removes Bob from the team, and publishes that.
Then she restores the backup and shares a new folder.
**Until January 1, 2027, Files offered Bob the new folder, and he could open it.**

The removal lives in Alice's copy of the team's records, and restoring the backup replaced that copy.
Her Hub encrypts for whoever her computer accepts, and it accepted Bob again.
Nobody warned her.

**Now her Hub notices, and shares nothing with that team until this is settled.**
[Micro tests](../../tests/test_restored_computer.py) run this with real Hubs and local storage.
Alice then shares a folder, and Bob looks for it in Files.
He also asks for it by its ID, in case the folder got out and the list of folders didn't:

| What came back from the backup | Could Bob open the new folder before? | Now |
| --- | --- | --- |
| Nothing (her computer only restarted) | No | No |
| Only her keys | No. Her computer still knew about the removal, and made a new key. | No. Alice's Hub refuses to share it. |
| Only the team's records | **Yes** | No, likewise |
| Everything | **Yes** | No, likewise |

Alice can't get going again by herself yet ([below](#getting-alice-going-again)).

## How the Hub notices

It looks for two signs before it shares anything with a team: an upload by any app, its keys, an invitation, or a live connection.
The check doesn't stop reading, though a restored computer may lack the keys to read what teammates send.

**Its storage names a key that it used and doesn't have.**
Each computer keeps one small signed note in its owner's storage, which names the key that it encrypts with.
The Hub saves a new key on the computer first, then updates the note, and only then uses the key.
So an ordinary computer always has the key that its note names, even if it stopped partway.
One note serves all the team's apps, because a new folder has nothing of its own that could show what was forgotten.
Alice's phone has its own note, so it can't hide the laptop's.

**Its key lists a removal that its records don't mention.**
Each key lists the removals that its computer knew about when it made the key.
This shows on the laptop itself, without asking storage.
If only the team's records came back, the first sign doesn't show, so neither is enough alone.

**How often it looks.**
The Hub reads the note before it first shares after starting, and again if five minutes have passed since it last looked.
That costs one extra read each time.
A new key costs one extra write.

Neither sign shows when a restored computer forgot something that changed no key.
An invitation is one example.
That doesn't show Bob anything new, but it can still stop Alice from publishing ([below](#what-happens-to-alice)).

A teammate's computer may offer [a third sign](#can-carols-computer-remind-alice-about-bob), which the Hub doesn't use yet.

## What we can promise

Each answer assumes that Alice did remove Bob.
"Argued" means that we reasoned it out and ran nothing.
"Tested" means a micro test, [with real Hubs](../../tests/test_restored_computer.py) or [with pretend storage](../../packages/small-sea-hub/tests/test_forgotten_history.py).

### If storage is reachable and up to date

| The computer | What it can find out | What it does | Evidence |
| --- | --- | --- | --- |
| Was off for a long time | Anything new was signed by Alice's other computers, whose news it can take in | Carries on, and takes in that news as usual | Tested for one computer that was off for 200 days. Argued for the news. |
| Was restored | Its note names a key that it lacks, if it shared anything after the removal | Shares nothing, and says why | Tested |
| Was partly restored | One sign or the other, depending on what came back | The same | Tested, for the two cases above |
| Is one of two running copies | The same sign, once the other copy has made a new key and shared something | The same, the next time it looks | Tested |

Until two copies differ, there is nothing to notice.
After that, the other copy goes on sharing with Bob until its next look.
Its Hub trusts a look for five minutes, and then looks again before it starts to share anything else.
Five minutes isn't a limit on what Bob can get: an upload or a live connection that has already started may finish later.

### If storage shows an old copy

Storage may show an old copy by mistake or on purpose, and the computer can't tell.

- **A computer that was only off still has its own memory.**
  If it removed Bob itself, it knows.
  If Alice's phone removed him, it may not hear.
- **A restored computer finds nothing wrong if the copy is as old as the backup.**
  Everything agrees, and nothing in it says that time has passed except the clock.
  Only Alice, or a teammate's computer, can tell her.
- **A partly restored computer** can still notice that its keys and records disagree.

We tested that a restored computer finds nothing wrong there. The rest is argued.

### If storage can't be reached

Nothing can be uploaded, so nothing new reaches Bob that way.
A live connection doesn't need storage once it's running, and a restored computer would accept Bob's.
So the Hub doesn't accept one until it has looked at storage, unless it looked in the last five minutes.
This costs little today, because offering a live connection already means writing to storage.
If people can one day connect without the internet, this needs another look.

The check happens when a live connection starts.
One that is already running goes on.

## What nothing can promise

- **If Alice never shared anything after removing Bob, no evidence exists anywhere but on the computer she lost.**
  Honest storage doesn't help.
- **Finding no sign doesn't mean that she is up to date.**
  The software never says so.
- **A sign doesn't say what was forgotten.**
  It may be a removal, and the computer should ask Alice and not guess.
- **A person who can write to Alice's storage can delete the note,** and then her Hub writes a new one.
  They can't forge one. If the signature is wrong, the Hub stops sharing and says so.
- **Only Alice's own Hub can apply this.**
  If hers doesn't, nobody else can stop it from sharing with Bob.
- **What Bob opened before the check can't be taken back.**

## What happens to Alice

Before the check existed, we saw that the restored laptop was stuck:

- It couldn't upload to an existing folder or to the team's records, because it couldn't open the newest uploads there.
- It couldn't open Carol's news, though Carol had heard about Bob.
  When Alice removed Bob, her laptop also published a new public key for others to send it messages.
  Carol sent her keys to that one, and the backup doesn't have its private half.
- With no removal at all, it could open its own storage and still couldn't publish the team's records.
  The two had gone separate ways, and we found no way to settle that.

So the check leaves her safer and still stuck.
Without a removal, it doesn't stop her and she is as stuck as before.
The Manager says so when she pushes, and says that a restore may be the reason.

## Getting Alice going again

**Nearly everything she needs already exists. What she lacks is her own lost key.**
On January 1 we restored everything, as above, and then put that one key back by hand.
Nobody else did anything until the last step:

1. Her laptop opened the newest team records in her own storage.
2. It took them in with the code that combines the records of one person's several computers.
   We had to make the Manager believe that she had another computer.
3. **Her own signed removal of Bob came back.**
   He could no longer open what she shared next, and Carol could.
4. She could publish the team's records again.
5. Her laptop published a new key for receiving messages, and Carol's computer heard of it and sent its keys again.
   Then Alice could open Carol's news.

Step 5 has to follow step 2.
The laptop numbers these keys, and after a restore it would reuse a number that Carol has already seen.
Carol's computer would then ignore the new one. (Argued, from the code.)

**If Alice does new work before recovering, one case still gets stuck.**
We had her invite someone on the restored laptop, when the lost history held another invitation.
Bob was shut out all the same, but the Manager couldn't combine the two invitations.
Two working computers [have the same problem](https://github.com/benjaminy/small-sea-collective/issues/319).
Stopping early makes it less likely.

### Where could the lost key come from?

| Source | For | Against |
| --- | --- | --- |
| **Alice's own storage.** The Hub leaves each new key there, locked with the key that protects her private notes, which the backup has. | Needs nobody else, and no new kind of encryption. | Anyone with an old backup of hers could open her later keys too, and so her later work. The key for private notes never changes today. |
| **Carol.** Her computer holds Alice's key, since it opens Alice's uploads. | Works if Alice's storage has lost things too. | Carol must be reachable, must be sure that it's Alice asking, and needs a safe way to send it. |

**We haven't chosen.**
Keeping keys in Alice's storage looks simplest to build, but it changes what a stolen backup can open.

An old backup is already dangerous.
It holds her laptop's signing keys and the sign-in for her storage, so a thief could probably pose as her laptop and have teammates send it their new keys. (Argued, from the code.)
Stored keys would add a quieter way in: reading Alice's own later work without posing as anyone.

**The bigger gap is that a team can't yet stop trusting one stolen computer.**
[An experiment](https://github.com/benjaminy/small-sea-collective/issues/329) will try a design for that, and will also cover a laptop restored from a backup.
Design that first, or together with this, because the key that locks the stored copies would have to change at the same time.
Before choosing, read how others keep encrypted copies of keys with a service, starting with Matrix's key backup.

None of this helps if her computer is gone and she has no backup.

### Can Carol's computer remind Alice about Bob?

**It already leaves a hint, and nobody reads it.**
Carol's message to Alice's laptop is in Carol's storage, and it names the key that it was sealed to.
The restored laptop refuses it, because it "uses a prekey that this computer no longer holds".
This doesn't depend on Alice's storage, so it could help even when that shows an old copy.

It's only a hint:

- A computer that was off for a long time may also have thrown away an old key that Carol still uses.
- Carol could name a key that never existed. That would make Alice's laptop stop for nothing.
- It says nothing about Bob.
  For that, Alice needs Carol's copy of the records, where the removal carries Alice's own signature.

So it's a reason to ask Alice, and maybe to suggest that she call Carol.

## What we haven't looked at

- Alice's private notes between her own computers.
  The check doesn't cover them, and we haven't tried a restore there.
  They aren't shared with teammates.
- A phone and a laptop that share one storage account. Their notes are separate, but we haven't run it.
- A restore that happens while the Hub is running.
- Whether people would understand the question.
