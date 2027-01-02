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
**Files offers Bob the new folder, and he can open it.**

The removal lives in Alice's copy of the team's records, and restoring the backup replaced that copy.
Her Hub encrypts for whoever her computer accepts, and it accepts Bob again.
Nobody warns her.

[Micro tests](../../tests/test_restored_computer.py) run this with real Hubs and local storage.
Alice then shares a folder, and Bob looks for it in Files:

| What came back from the backup | Can Bob open the new folder? |
| --- | --- |
| Nothing (her computer only restarted) | No |
| Only her keys | No. Her computer still knows about the removal, and makes a new key. |
| Only the team's records | **Yes** |
| Everything | **Yes** |

The last two are marked as expected failures until we fix them.

## What the computer could notice

We tried two signs on January 1, 2027. The Hub uses neither yet.

**Its own storage holds an upload that it signed with a key it doesn't have.**
A Hub makes a new key before its first upload after a removal, and every upload names its key and its signer.
An ordinary computer always has the keys that it signed with.
After restoring everything, or only the keys, the newest upload of the team's records showed this sign.
The computer could check the signature although it couldn't open the upload.

**Its key lists a removal that its records don't mention.**
Each key lists the removals that its computer knew about when it made the key.
After restoring only the team's records, this showed on the laptop itself, without asking storage.
The first sign didn't show in that case, so neither is enough alone.

Neither sign shows when a restored computer forgot something that changed no key.
An invitation is one example.
That doesn't show Bob anything new, but it can still stop Alice from publishing ([below](#what-happens-to-alice)).

## What we could promise

Each answer assumes that we build a check on both signs, and that Alice did remove Bob.
"Argued" means that we reasoned it out and ran nothing.

### If storage is reachable and up to date

| The computer | What it can find out | What it should do | Evidence |
| --- | --- | --- | --- |
| Was off for a long time | Anything new was signed by Alice's other computers, whose news it can take in | Carry on, after taking in that news | Argued |
| Was restored | It signed an upload with a key that it lacks, if it uploaded anything after the removal | Stop sharing, and ask Alice | We saw the sign |
| Was partly restored | One sign or the other, depending on what came back | The same | We saw the signs, for the two cases above |
| Is one of two running copies | The same sign, once the other copy has made a new key and uploaded something | The same | Argued |

Until two copies differ, there is nothing to notice.
Both could also look before either uploads, so we promise nothing about how soon they notice each other.

### If storage shows an old copy

Storage may show an old copy by mistake or on purpose, and the computer can't tell.

- **A computer that was only off still has its own memory.**
  If it removed Bob itself, it knows.
  If Alice's phone removed him, it may not hear.
- **A restored computer finds nothing wrong if the copy is as old as the backup.**
  Everything agrees, and nothing in it says that time has passed except the clock.
  Only Alice, or a teammate's computer, can tell her.
- **A partly restored computer** can still notice that its keys and records disagree.

All of this is argued.

### If storage can't be reached

Nothing can be uploaded, so nothing new reaches Bob that way.
A live connection doesn't need storage, and a restored computer would accept Bob's.
Whether it should refuse until it has looked at storage is **not decided**.
Refusing would also stop two people who are together without the internet. (Argued.)

## What nothing can promise

- **If Alice never uploaded anything after removing Bob, no evidence exists anywhere but on the computer she lost.**
  Honest storage doesn't help.
- **Finding no sign doesn't mean that she is up to date.**
  The software should never say so.
- **A sign doesn't say what was forgotten.**
  It may be a removal, and the computer should ask Alice and not guess.
- **Only Alice's own Hub can apply this.**
  If hers doesn't, nobody else can stop it from sharing with Bob.
- **What Bob opened before the check can't be taken back.**

## What happens to Alice

On January 1 we also saw that the restored laptop was stuck:

- It couldn't upload to an existing folder or to the team's records, because it couldn't open the newest uploads there.
- It couldn't open Carol's news, though Carol had heard about Bob.
- With no removal at all, it could open its own storage and still couldn't publish the team's records.
  The two had gone separate ways, and we found no way to settle that.

So a check that only stops the sharing would leave her safer and still stuck.

## What we haven't looked at

- Alice's private notes between her own computers.
  They are encrypted but not signed by each computer, so the first sign can't appear there.
- A phone and a laptop that share one storage account, where the phone's upload may hide the laptop's forgotten one.
- A restore that happens while the Hub is running.
- Whether people would understand the question.
