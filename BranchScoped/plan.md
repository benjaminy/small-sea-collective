# Replace Sender Keys for stored work

This branch builds [the recommendation](../Documentation/crypto/keys-for-kept-work.md) for [issue 264](https://github.com/benjaminy/small-sea-collective/issues/264).

Alice's phone is at the bottom of a lake.
Her laptop invites Bob, and today he can't open a folder that the phone uploaded last until the laptop edits it.
**When this branch is done, he opens it at once, and nobody edits or uploads a folder again for his sake.**

Each computer gets one lasting key for everything it uploads, in place of a chain that steps forward with each upload.
When a computer accepts someone, it sends them all of its keys, and those it holds from the same person's other computers.
It makes a new key when it stops accepting someone.

What follows comes from reading the code on December 28, 2026.
None of it has been run.

## Three things that reading the code added

The recommendation didn't mention these, and each one changes the work.

### 1. The signature check needs a new source of truth

Today each chain has its own signing key, and it reaches Bob inside a delivery.
Before his computer installs one, it checks that the sender is Alice's computer, tracing the evidence back to the team's first member.
After that, opening an upload only looks up the uploader in Core's `team_device` table, without tracing anything.

In the new design a computer signs with its identity key, so no signing key gets delivered.
If the Hub then trusted that table alone, **whoever could get a false row into it could sign as Alice.**
I haven't checked whether anyone could.
We shouldn't depend on it: the Hub must trace the uploader's key the same way a delivery is checked now.

**Opening Bob's work and accepting it are different things**, and the Hub has to keep three questions apart:

| Question | What answers it | After Alice removes Bob |
|---|---|---|
| Did this key ever belong to one of Bob's computers? | Records traced back to the team's first member, including people since removed | Still yes, so his old uploads open |
| Does this computer accept Bob's work now? | The same records, with removals applied | No |
| Has this computer already accepted this commit? | The Hub's own list of commits it has seen | Yes for old work; for anything else, it asks a person |

Only the first decides whether an upload opens.
Holding someone's key never makes their work acceptable.

### 2. Comparing lists of members can miss a removal

Today a computer notices a removal by comparing the members it accepted last time with those it accepts now.
Suppose the laptop accepts Bob and gives him the phone's key, then removes him, all while the phone is off.
The phone learns both facts at once.
Bob was never on its list, so it sees no removal and keeps using a key that he has.

**A rule to try:** each key records which people and computers were already removed when it was made.
Before each upload, the Hub compares that with what Core says now.
If someone else has been removed since, it makes a new key first.
Checking at the upload should also cover one that starts before the Hub's next background pass.

We'll try this in [the small model](../Experiments/keys_for_kept_work/README.md) before step 4 depends on it.

**Tried on December 28, 2026, and it [works in the model](../Experiments/keys_for_kept_work/REMOVALS.md), with two changes:**

- Each key lists the *removals* its computer knew about, not the people.
- The list travels with the key.
  Otherwise Alice's phone could remove Bob and send its new key to her laptop, and the laptop, not having heard, would pass that key on to him.
  A computer keeps back a key that lists a removal it hasn't heard of.

No rule can make a computer act on a removal it hasn't heard about.
Until the phone hears, it goes on sharing with Bob, just as Carol's tablet does.

### 3. Removing someone deletes the keys to their old uploads, but only on one computer

When Alice removes Bob, `remove_teammate` deletes his keys from the computer she used.
That computer can no longer open anything in Bob's own storage, old or new.
A computer that only hears about the removal keeps the keys, so it still can.

[An earlier note](../Documentation/removed-teammate-work.md) knew about the first half and chose to leave it alone.
But it conflicts with our promise that nobody loses access because someone else left, and two computers shouldn't differ by accident.

I'd keep the keys everywhere.
The Hub already checks each commit, and asks a person about any that a removed teammate signed and this computer hadn't seen.
So Bob's late work should raise a question, not slip in, and step 5 checks that.

## The work

Each step is its own commit, or a few.
Write the predictions first, and stop for review after steps 1, 2 and 4.

### 1. Take the inviter's keys out of the invitation

Today's invitation token carries the inviter's keys in readable form.
A lasting key would make that much worse, since it opens everything uploaded under it, past and future.
So this comes first, while Sender Keys are still in place.

1. When Alice's laptop makes an invitation, it packs up its copy of Core, encrypts it with a key used only for this, and uploads it to Alice's storage.
2. The token carries that key, the object's name, and a digest of the contents.
3. Bob's computer downloads that one object, checks the digest, and starts from it.
4. He gets Alice's real keys the ordinary way, sealed to his computer, after she admits him.

[An earlier experiment](../Experiments/sibling_core_divergence/README.md) invited Bob from a snapshot like this, though it encrypted the snapshot with the sender key.

**What a leaked token still gives away:** Core as it stood at that moment, including names, members and storage locations, to anyone who can also download the object.
It gives away no folders and nothing later.

**Prediction:** Bob joins, and reads Core after he is admitted.
The part I'm least sure of is whether his Hub collects Alice's delivery without her key to start from.

**Before moving on, show all four of these:**

- Bob joins, and collects his first ordinary delivery.
- He can read Alice's later Core updates.
- Someone who has the token and can download everything in Alice's storage can open the snapshot and nothing else.
- The checks on the inviter still work.
  They use the name of Alice's computer, which the token's sender key carries today, so the token must name it separately.

**Done on December 28, 2026.**
All four hold in micro tests, in [test_core_peer_fetch_encrypted.py](../packages/small-sea-manager/tests/test_core_peer_fetch_encrypted.py) and [test_invitation.py](../packages/small-sea-manager/tests/test_invitation.py).

- Bob's Manager does collect Alice's delivery without her key to start from: his first read of her Core fails, names the missing key, and the Manager fetches it.
- He has to wait for that delivery, which Alice's Hub leaves after she admits him.
  Until then he can read only the copy he joined from.
- The weaker path is gone: Bob's computer now refuses a copy that doesn't hold Alice's signed proposal.
- Creating an invitation now needs an upload.
  If the Hub is away, the copy waits for the next push, and the Manager says so.
- Nothing deletes a copy afterwards, so a leaked invitation still opens it after the invitation is used or revoked.

### 2. Build the new encryption by itself

Add it to Cuttlefish with its own micro tests, used by nothing yet.

- **A key** is 32 random bytes.
  An encryption key and a public label are derived from it, separately.
- **An upload** names the team, the place it belongs, the uploading computer's public key and the key's label.
  The encryption and the signature both cover all of them.
- **The signature** starts with a purpose of its own, because the identity key already signs other things.
- **Opening one** checks the signature, then who owns that signing key, then decrypts.
  Cuttlefish does the first and last, and the Hub does the middle one.

The label comes from the key, so nobody can file a false key under a real one's label.
That should let a computer accept a list of keys without asking who made each one: **a key opens things, and only a signature says who wrote them.**
It should also remove the conflict in [issue 320](https://github.com/benjaminy/small-sea-collective/issues/320), since no signing key travels in a delivery.

Turn [our earlier attacks](../Experiments/keys_for_kept_work/ATTACKS.md) on the encryption into micro tests:
altered bytes, an upload moved to another path or team, a false key in the list, and a teammate signing as someone else.

**Predictions**, written before running anything:

- Every one of those attacks is refused, except that a false key in the list does nothing at all.
- The one I'm least sure of is altered bytes.
  The small fields are stored as text, and the same value can often be spelled two ways, such as `a` and `A` in hex.
  Unless the code refuses the second spelling, an altered upload will open with the right contents.

**Done on December 28, 2026**, in [uploads.py](../packages/cuttlefish/cuttlefish/uploads.py) and [its micro tests](../packages/cuttlefish/tests/test_uploads.py).

- Every attack is refused, and a false key in the list does nothing.
- The worry about spelling was right.
  Without a rule against it, an upload changed from `a` to `A` opens with the right contents.
  The code now accepts only one spelling, so any changed byte is refused.
- The label is 32 bytes, long enough that nobody can find two keys that share one.
  Otherwise Alice could show Bob and Carol different contents in the same upload.
- Reading and writing take about as long as today, and an upload is 26 bytes larger.
- I removed each safeguard in turn, and a micro test failed every time.
  At first none noticed the loss of the markers that separate the signed fields, so I added one that does.

### 3. Change the lost-phone story to say what should happen

Change the expectations in [the experiment](../Experiments/lost_writer/README.md) before changing the code, and check that it fails for the right reasons.

| | Today | After step 4 |
|---|---|---|
| Bob sees the list of folders | after the laptop pushes one | at once |
| `harvest`, uploaded last by the laptop | after the laptop pushes a folder | at once |
| `plans`, uploaded last by the phone | after the laptop edits it | at once |
| The losing uploads | can't be opened | can be opened, which [we accept](../Documentation/crypto/keys-for-kept-work.md#what-it-doesnt-promise) |
| Carol | reads everything | reads everything |

"At once" means after Bob's Hub collects the laptop's delivery.

**Done on December 28, 2026.**
Every new expectation fails on today's code, and for the reason I predicted: Bob has no key from the phone, and the laptop's key starts too late.
Nothing else in the story fails.

The test passes for now, because it [lists these failures](../Experiments/lost_writer/README.md#what-should-happen) and their messages.
It fails if anything else breaks, or if one of them starts to work.
An empty list is necessary for step 4, but it isn't enough: nobody in the story tries to cheat.
Step 4 also needs a test in which Carol, who holds Alice's key, fails to pass off an upload as Alice's, and it needs the full test suites to pass.

After a review, the story also checks that nobody's Core was refused, that the right person signed every commit, and that nobody uploaded any part of a folder for Bob's sake.

### 4. Switch over

The upload format, the stored keys and the deliveries have to change together.
We can still build most of it beforehand, so that **every commit passes its tests**:

1. Try the rule from finding 2 in the small model.
2. List the teams on this computer that hold old uploads, and ask before anything makes them unreadable.
3. Add the new storage, with nothing using it.
4. Add the new deliveries and the check on the uploader, tested by themselves.
   This is where Carol tries to pass as Alice.
5. Switch uploads and reads over in one small commit.
6. Show that the lost-phone story passes.
7. Delete the old code in a commit of its own.

**All seven pieces are done, so this is the place to stop for a review.**

**Bob now opens everything at once**, and nobody uploads a folder again for his sake.
The [lost-phone story](../Experiments/lost_writer/README.md) passes with nothing left on its list of failures.
So do checks with real, separate processes: two people with two computers each, a key delivery that is blocked and later gets through, and a computer that loses power just after linking another.

What we learned from the switch:

- **The Hub now remembers whose key signed an upload** until the team's records change, so a long fetch traces each key once.
- **An upload needs an adopted anchor.**
  Without one the Hub can't tell who has been removed, so it refuses and says why.
- **Linking counts as a delivery.**
  The new computer gets every key that its sibling holds, so the sibling's Hub owes it nothing until something changes.

What we chose while deleting the old code:

- **Old saved keys stay on disk.**
  They are the only keys to anything uploaded before the switch, though today's code can't use them.
  New databases don't have those tables.
- **The `readers_marker` now follows only the list of computers that get our keys.**
  Replacing a key no longer makes the Manager and Files upload everything again, because each delivery carries the older keys too.
  Someone joining or leaving still does, until step 6.
- **Some names still say "redistribution".**
  The code that looks after prekeys kept its old table and function names.
- **The old chain lives on in [the small model](../Experiments/keys_for_kept_work/README.md)**, which compares designs with it.
  Three experiments about the old system lost some or all of their code.
  Their write-ups say which commit still runs it.

**Piece 4 found a hole, now closed: any teammate could certify a key as someone else's.**
Carol made a fresh key, and signed a membership certificate saying that it belonged to Alice.
Alice's computer then treated the key as one of hers, so tracing a key to the team's first member didn't stop Carol from signing as Alice.
It reached further than uploads: a delegation signed with that key was accepted, and the key was listed among the computers to send Alice's keys to.

A person's ID in the team is now a fingerprint of their first key there.
Each computer ignores a membership certificate that gives a key any other ID, so there is no conflict to settle.
Their other computers are linked by their own computers, as before.
An invitation no longer names the newcomer's ID; their signed acceptance supplies it.
Teams made before this change can't be opened by the new code.

**A related hole was worse than this plan said, and is now closed: any teammate could make Alice's uploads unreadable.**
Carol had only to sign a certificate claiming Alice's computer as her own.
Its key then had two owners, so the Hub refused everything it had uploaded, old and new.
Nobody could repair that in the software, even by removing Carol, because the Hub traces uploads through people who have since left.

A computer that is being linked now signs the link too, and every computer ignores a link without that signature.
Carol can't make it, so there is nothing for people to settle.
Nor can she certify Alice's laptop as a new teammate: a computer ignores that when the laptop itself has signed that it is Alice's.
OpenPGP warns of the same attack on signing keys, and answers it with [a signature by the key being claimed](https://www.rfc-editor.org/rfc/rfc9580.html#section-10.1.5).

Teams with a second computer linked before this change have to link it again, in a new team.

The deliveries are in [upload_key_delivery.py](../packages/small-sea-manager/small_sea_manager/upload_key_delivery.py), and the check on the uploader is `open_upload` in the Hub's [crypto.py](../packages/small-sea-hub/small_sea_hub/crypto.py).

- Carol, holding Alice's key, fails to pass off an upload as Alice's when she signs it herself, with a stranger's key, or with a key that a false row or a false certificate in Core calls Alice's.
- Tracing a key took about 2 ms in a team with 2 computers, 8 ms with 10, and 63 ms with 30.
- The rule for making a new key is slightly stricter than in the small model.
  A computer makes one whenever the removals in force *differ* from its key's list, not only when there is a new one.
  While Bob's removal is disputed he is sent keys again, so if it is then upheld, the older key won't do.
- A delivery can introduce a laptop that Bob hasn't heard of, but he can't send to it until its records reach him.
  Today's deliveries have the same limit.

**A review found two more mistakes in the deliveries, both fixed:**

- **A dispute over Bob's removal kept a key from people it had nothing to do with.**
  Alice's computer held back the key it made when she removed him, even from Carol and from Alice's own laptop.
  Now it keeps such a key only from the people whose removals the key lists.
  A key that lists a removal we haven't heard of still goes to no one.
- **Linking could record a key as given when the laptop never got it.**
  The phone packed its list, and later recorded whatever it held by then.
  Now it records what it packed.

**What this leaves open:** if a disputed removal is settled in Bob's favor, he still can't open what Alice uploaded between removing him and the dispute.
Her computer won't send him that key by itself, since it can't be taken back.
Nothing in the software lets her choose to.

The storage is in [upload_keys.py](../packages/small-sea-note-to-self/small_sea_note_to_self/upload_keys.py).
It records one thing the plan hadn't mentioned: whether a key was made by one of this person's own computers.
Alice's laptop holds Carol's keys too, and must never pass those on.
A teammate's delivery can't change how the laptop treats a key of Alice's.

The rule is described [above](#2-comparing-lists-of-members-can-miss-a-removal).

I searched this computer for teams, without changing any.

- **One lasting team:** `Scratch/tide-table-demo`, from November 18, with Alice, Bob and a calendar.
  Its uploads use an older format that the code stopped reading on December 27, so the switch takes nothing more away.
  Its calendar events are also there as ordinary files.
- **About 180 copies left behind by tests**, in the system's temporary folder.
  All of them used local storage.
- I didn't look at the cloud accounts used for tests, or inside the private folders of other apps.

What has to change:

- **Storage:** one table of keys, found by team and label, each with the removals known when it was made, and a note of which one this computer uses now.
  Reading never changes it.
- **Hub:** encrypt and open with the new code, trace the uploader as in finding 1, and check for removals before each upload as in finding 2.
- **Deliveries:** each one carries the whole list, so a later delivery can safely replace one that hasn't been collected.
  Send again when the list grows, not only when this computer's own key changes.
  Otherwise the laptop could learn the phone's newest key and never pass it on.
  Each key goes with its list of removals.
  A computer keeps it from the people removed, and from everyone if the key is ahead of its own news.
- **Finding a missing key:** today the Manager looks only for a delivery from the computer that made the upload.
  It should try each of that person's computers, since the phone may be gone.
- **Linking a new computer:** give it every key that its sibling holds.
- **Removing someone:** make a new key, and keep theirs.

The last commit deletes the chain, the record of where each reader starts, the "published before your key" error, and the Manager's copy of the key code.

### 5. Test the endings

- **The lost phone:** the story passes as step 3 says.
- **Bob is removed.**
  - A computer of Alice's that knows makes a new key before its next upload, even if it never knew that Bob had joined.
  - A computer that doesn't know, hers or Carol's, goes on sharing with him until it hears.
    This is expected, and the test records it.
- **Bob's work after that.**
  Alice's computer can open his old uploads, and accepts the commits it had already seen.
  It can open his new ones too, but asks her before accepting anything in them.
- **A false row in Core** doesn't let Carol sign as Alice.
- **Carol claims Alice's laptop.**
  Alice's uploads still open, as hers.
- **Bob's removal is disputed when Carol joins.**
  She can open all of Alice's work, including what Alice uploaded after removing him.
- **The phone makes a new key while it is linking the laptop.**
  The laptop gets that key too.
- **A removal arrives during an upload.**
  Whichever happens first, the next upload uses the new key.

**All of these now have tests, and they pass.**
The removal cases are [a second story](../Experiments/lost_writer/README.md#what-happens-when-alice-removes-bob) with whole computers.

**One failed at first: Alice's laptop couldn't open Bob's old uploads.**
It first heard of Bob after he had been removed.
He had left his keys for it, but it refused anything from a removed person.
Now it takes keys from any computer that was ever his.
It still asks Alice before accepting work of his that it hasn't seen.

#### Should Alice's computers also share teammates' keys with each other?

**Not yet, because few cases are left that need it.**
A teammate already leaves their keys for each of Alice's computers, and linking gives a new computer every key that the old one holds.
Two cases remain, and both need the teammate to be gone too:

- Bob never heard of the laptop, so he left nothing for it.
- The laptop replaced its prekey and deleted the old one before it collected what Bob had left.

If Bob's storage is gone, his delivery is gone, but so are the uploads that it would open.

These are the choices if one of those cases turns out to matter.
The last column is what I expect, not something we tested.

| Choice | Who does something like it | Works if the phone is lost before the laptop asks? |
|---|---|---|
| **Send them automatically.** The phone gives the laptop every key it holds, marked as not Alice's to pass on. | [Apple's keychain](https://support.apple.com/en-ie/guide/security-pdf/sec0a319b35f/1/web/1) syncs chosen secrets among a person's devices, through Apple's servers | Yes, if they were already sent |
| **Ask for one.** The laptop asks Alice's other computers for the key that it lacks. | [Matrix](https://spec.matrix.org/latest/client-server-api/#key-requests), which warns that key sharing "can be a big attack vector" and limits it to one user's verified devices | No, unless another computer has it |
| **Keep a backup.** Alice's computers store the keys, encrypted, where any of them can get them. | [Matrix](https://spec.matrix.org/latest/client-server-api/#server-side-key-backups), where a device needs the backup's own key to read it | Yes, if they were already stored |

[Signal](https://signal.org/blog/a-synchronized-start-for-linked-devices/) sends a new device its history once, when it is linked, much as our linking does.

**I'd start with the first.**
It needs no new messages, and it survives a lost phone.
It adds little for a thief: a computer linked later gets the same keys anyway, and [we accept](../Documentation/crypto/keys-for-kept-work.md#what-it-doesnt-promise) that a thief can open what the stolen computer could read.

A backup answers a bigger question that this branch doesn't ask: what Alice can recover if she loses all her computers at once.

Whether her computers should share her decisions about Bob's work is [a separate question](../Documentation/removed-teammate-work.md#questions-this-leaves-open).

### 6. Stop uploading everything again when someone joins

**Done, with one exception that the plan didn't foresee.**
Files and the Manager used to upload full history again so that newcomers could read it.
Now they send only what is new, and both whole-computer stories still pass.
The Hub's `readers_marker` is gone, with the Files records that depended on it.

**The exception: when a removal stops having effect, the Manager still uploads all of Core once.**
Suppose Alice removes Bob, uploads, and then hears that he had removed her too.
Both removals are now disputed, and she sends him keys again, but never the one she used while he was out.
Every later upload builds on that one, so without a full upload he can never read her Core again.
In a team of two, that is the only way they can hear from each other.
[A micro test](../packages/small-sea-manager/tests/test_core_peer_fetch_encrypted.py) covers it.

**What this leaves open:**

- **Files doesn't do the same for folders.**
  By the same reasoning, someone whose removal is disputed can't read any folder that was uploaded while they were out, even if the team later sides with them.
  I haven't tested that with Files.
  The Manager has no way yet to settle such a dispute, so whoever builds that should include uploading the folders again.

**Fixed since: one of Alice's computers could get stuck if two were linked at the same time.**
Say her phone links a tablet while her laptop links a desktop.
The desktop uploads Core, and is gone for good before it hears of the tablet, so it leaves no keys for the tablet.
The tablet couldn't tell whose upload that was, or read anything that builds on it, and a full upload used to hide this.
Her other computers' deliveries already carried the records that say whose it was, and now the tablet uses them.
It checks those records from its own anchor, just as it does when a new computer introduces itself.
If none of her other computers knows the desktop either, the tablet still can't read past that upload.
A review found that if Git failed while the tablet was recording this, trying the same delivery again didn't record it.
Now it does; Core's next integration already did.

### 7. Bring the documents up to date

**Done, except that the update for issue 264 is a draft until someone approves it.**
Eight other documents also described Sender Keys as current, and now they don't.
The dated accounts of experiments still say what was true when they ran.

- The [recommendation](../Documentation/crypto/keys-for-kept-work.md) now says what is built, what isn't, and what building it taught us.
- The [Sender Keys account](../Documentation/crypto/sender-keys.md) is marked as history.
- The Hub and Manager specs now say that a stolen computer keeps its access.
- The two retrospectives, on [forges](../Documentation/forge-retrospective.md) and [sync](../Documentation/sync-retrospective.md), no longer say that everything is uploaded again when someone joins.

The recommendation now says near the top, not in a footnote:
**this branch builds only the list of keys, so a newcomer can still be shown old work as if it were current.**

## What must stay true

- A computer rejects forged, altered or misplaced uploads.
- Whoever supplies a key can't change who the work appears to be from.
- Any computer can stop sharing new work without waiting for the others.
- Nobody loses access to work because someone else joined or left.
- When a key is missing, the software says so, and never treats the upload as absent.

## When to stop and ask

- A step needs the team to agree on who belongs, or on an order of events.
- We need an encryption step that we can't trace to [a source](../Documentation/crypto/keys-for-kept-work.md#where-the-parts-come-from).
- Tracing the uploader's key makes ordinary reads noticeably slow.
  Measure this in step 4.
- Bob can't collect his first delivery without holding Alice's key.

## Left out

- **Telling newcomers the newest upload in each folder.**
  It needs new Hub calls, and gets its own plan next.
  Until then, Bob can be shown an old copy as if it were new, as he can today.
- **Accepting a different split version in Files.**
- **Replacing X3DH** or the rest of the key delivery.
- **Changing keys on a schedule** ([issue 73](https://github.com/benjaminy/small-sea-collective/issues/73)).
- **A specialist's review.**
  We still need one before real people depend on this.

## Answered on December 28, 2026

1. **After Alice removes Bob, her computers may still open his old uploads.**
   A person still decides about any of his work that they hadn't seen.
2. **Removing one stolen computer can wait.**
   Today's records can remove a person, but not one of their computers.
   The new-key rule should work for a single computer, tested with a made-up removal, but the real button belongs to [the Constitution work](https://github.com/benjaminy/small-sea-collective/issues/329).
   Until then, a stolen computer can open its team's new work and publish as its owner, and the documents must say so.
3. **Don't assume that test teams can be thrown away.**
   Step 4 starts with a list of them.
4. **Old experiment code may go, selectively.**
   Keep every write-up, name a commit where its code runs, and keep experiments that still answer a question.
   The old lost-phone story runs at `9fbf7e6`, so anyone can compare it with the new one.
   The small model compares designs with Sender Keys, so the old chain code moves there.
