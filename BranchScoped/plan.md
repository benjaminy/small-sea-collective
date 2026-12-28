# Replace Sender Keys for stored work

This branch builds [the recommendation](../Documentation/crypto/keys-for-kept-work.md) for [issue 264](https://github.com/benjaminy/small-sea-collective/issues/264).

Alice's phone is at the bottom of a lake.
Her laptop invites Bob, and today he can't open a folder that the phone uploaded last until the laptop edits it.
**When this branch is done, he opens it at once, and nobody edits or uploads anything again for his sake.**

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

That check drops people who have been removed.
If we want to read their old uploads (finding 3), the Hub needs a slightly different question: "was this ever one of Bob's computers?"

### 2. Comparing lists of members can miss a removal

Today a computer notices a removal by comparing the members it accepted last time with those it accepts now.
Suppose the laptop accepts Bob and gives him the phone's key, then removes him, all while the phone is off.
The phone learns both facts at once.
Bob was never on its list, so it sees no removal and keeps using a key that he has.

**So each key should record which people and computers were already removed when it was made.**
Before each upload, the Hub compares that with what Core says now.
If someone else has been removed since, it makes a new key first.
Checking at the upload also covers an upload that starts before the Hub's next background pass.

### 3. Removing someone deletes the keys to their old uploads, but only on one computer

When Alice removes Bob, `remove_teammate` deletes his keys from the computer she used.
That computer can no longer open anything in Bob's own storage, old or new.
A computer that only hears about the removal keeps the keys, so it still can.

[An earlier note](../Documentation/removed-teammate-work.md) knew about the first half and chose to leave it alone.
But it conflicts with our promise that nobody loses access because someone else left, and two computers shouldn't differ by accident.

I'd keep the keys everywhere.
The Hub already checks each commit, and asks a person about any that a removed teammate signed and this computer hadn't seen.
So Bob's late work would raise a question, not slip in.
This is question 1 below.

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

### 4. Switch over

The upload format, the stored keys and the deliveries have to change together, so this is one large change.

- **Storage:** one table of keys, found by team and label, and a note of which one this computer uses now.
  Reading never changes it.
- **Hub:** encrypt and open with the new code, trace the uploader as in finding 1, and check for removals before each upload as in finding 2.
- **Deliveries:** each one carries the whole list, so a later delivery can safely replace one that hasn't been collected.
  Send again when the list grows, not only when this computer's own key changes.
  Otherwise the laptop could learn the phone's newest key and never pass it on.
- **Finding a missing key:** today the Manager looks only for a delivery from the computer that made the upload.
  It should try each of that person's computers, since the phone may be gone.
- **Linking a new computer:** give it every key that its sibling holds.
- **Removing someone:** make a new key.
  Whether to keep theirs depends on question 1.

Then delete the chain, its saved keys, the record of where each reader starts, the "published before your key" error, and the Manager's copy of the key code.

### 5. Test the endings

- **The lost phone:** the story passes as step 3 says.
- **Bob is removed.**
  He can't open what Alice's computers upload next, including in the case from finding 2.
  If we keep his keys, Alice can still open what he uploaded before, and anything he uploads later raises a question.
- **Carol hasn't heard.**
  Bob can still open what her computer uploads, until it learns of the removal.
  This is expected, and the test records it.
- **A false row in Core** doesn't let Carol sign as Alice.
- **A removal arrives during an upload.**
  Whichever happens first, the next upload uses the new key.

### 6. Stop uploading everything again when someone joins

The Manager and Files upload full history again so that newcomers can read it.
Once step 5 passes, remove that, along with the Hub's `readers_marker` and the Files records that depend on it.
Run the lost-phone story and the Files and Manager tests again.

**If the story fails without it, put it back and find out why.**

### 7. Bring the documents up to date

Correct the recommendation with what we learned, and mark which parts now exist.
Mark the [Sender Keys account](../Documentation/crypto/sender-keys.md) as history.
Update the Hub and Manager specs, the Cuttlefish README, and issue 264.

## What must stay true

- A computer rejects forged, altered or misplaced uploads.
- Whoever supplies a key can't change who the work appears to be from.
- Any computer can stop sharing new work without waiting for the others.
- Nobody loses access to work because someone else joined or left, if the answer to question 1 is yes.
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

## Questions for a human

None of these holds up steps 1 to 3.

1. **After Alice removes Bob, may her computers still open his old uploads?**
   I'd say yes, for the reasons in finding 3.
   The cost is that her Hub would also open his new uploads and rely on the commit check to stop them, where the missing key stops them today.
2. **What should we do about one stolen computer?**
   Today's records can remove a person, but not one of their computers.
   I'd make the new-key rule work for a single computer, test it with a made-up removal, and leave the real button to [the Constitution work](https://github.com/benjaminy/small-sea-collective/issues/329).
   The alternative is a button that only stops *sending* keys to that computer.
   It's quick to build, but a thief could still publish as Alice, so people might think they were safer than they are.
   Until we have the real one, the promise about new work covers removed people, not stolen computers.
3. **Is there any team whose uploads you want to keep?**
   After step 4, the new code can't open anything uploaded with the old code.
   Each computer keeps its own unencrypted copies, but the simplest path is to make test teams again.
4. **May I delete old experiment code that only works with Sender Keys?**
   Several experiments use the chain directly, such as the recovery helpers in `Experiments/sibling_core_divergence`.
   I'd keep every write-up, note the last commit where its code runs, and delete the parts that no longer can.
   The small model in `Experiments/keys_for_kept_work` compares designs against Sender Keys, so I'd move the old chain code there.
