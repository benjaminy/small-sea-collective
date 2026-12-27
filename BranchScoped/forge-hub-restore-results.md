# Restoring 1.1 through the Hub: results

*Run on 2026-12-22 with local MinIO, on branch `sync-ux-patterns`.*

This covers steps 1 to 4 of the [experiment](forge-hub-restore.md), except the follow-up with a replacement computer.
It also covers work Alice signs after removal and a restore that needs two keepers.
**Carol recovered the exact source and installer from Bob's encrypted storage, with Alice's storage gone and both writers' computers out of reach.**
It also worked after Carol removed Alice from the team.
Her forge started empty, but her computer already belonged to the team and held its keys.

To repeat it, run this from the repository root:

    .venv/bin/python BranchScoped/forge_hub_restore_experiment.py

It runs six cases side by side, each with its own team.
Append `keepers` to run just the split restore.

| Case | Result | Checks |
| --- | --- | --- |
| Storage outage: Alice is still a teammate | Passed | 34 |
| Removal: Carol removes Alice, then restores | Passed | 37 |
| Missing installer: Bob keeps only the source | Passed | 34 |
| Copied ciphertext: Bob's storage serves Alice's encrypted record | Passed | 24 |
| Late work: Alice publishes after Carol removes her | Passed | 29 |
| Split restore from Alice and Bob | Passed | 30 |

The removal case makes the same 34 checks as the outage case and adds three about the removal.
The missing installer case replaces the check on the installer's bytes with one that the forge names what is missing.
The copied ciphertext and late work cases stop before the release, so their counts cover the setup, the small records and what each adds.
The checks labeled "known gap" pass because something is broken; they will fail when it is fixed.

## What Carol's forge did

1. It read her own storage and found the record of 1.1 by project and version.
2. It asked the Hub for her teammates and tried each one's records.
   Alice's storage did not answer, so it went on to Bob.
3. It found Bob's offer there, fetched his source, and checked the commit and the installer against the release record.

We gave it no name, address, path or expected commit.
The commit, its whole history and the installer matched Alice's originals, and her unrelated simulator did not come along.
Only Carol's Hub made requests, and only her storage and Bob's answered.

## When something is wrong

**Bob kept only the source.**
Carol's forge recovered the exact source and its history, and reported the installer missing by name.
The name and checksum come from the release record, so she knows what to ask others for.

**Two keepers supplied different parts.**
Bob kept the source and Alice still had the installer, but her latest source tree lacked a bundle she had offered.
The harness gave both peers the display name Sam and tried each order in a fresh forge.
Carol recovered both parts in either order and could tell which teammate supplied each.
When Alice deleted the installer too, Carol recovered Bob’s source and saw the missing installer.
When Alice’s server stopped after Carol read the offer, Carol could still get Bob’s source.
An installer with the wrong checksum stopped the restore.

Carol rejected both a release record and a copy offer Bob signed under Alice’s ID.
For these checks the harness changed the peer labels returned to the forge, leaving the Hub’s identities and signature checks intact.

**Bob's storage served Alice's encrypted record in place of his.**
Carol's Hub refused it with a 502 error and the reason `unexpected_publisher`, and her forge received none of the record.
When she asked for Alice's record, her Hub accepted the same bytes at the same path, so the teammate ID she asked for made the difference.
She could still read Bob's genuine record afterwards.
The driver simulated the copy by replacing the storage server's response to Carol's Hub; nothing in the Hub was changed.

## When a removed teammate keeps working

Carol removes Alice, whose storage and computer still work.
Alice then signs and publishes a new record.

| Where Carol looks | What she gets |
| --- | --- |
| Alice's storage, for the new record | Nothing: her Hub has no key for it |
| Alice's storage, for a record from before the removal | Nothing, for the same reason |
| Bob's storage, after he copies the new record | A question: her Hub says the record needs a decision |

**At first, removing Alice blocked her storage but not her signature.**
Bob had not heard of the removal, so his forge copied Alice's new record as usual.
Carol's Hub accepted it exactly as it accepts Alice's old work, and nothing in the answer hinted that it was new.

**Now Carol's Hub asks about work by Alice that it had not seen before the removal.**
Alice's release from before still needs no question.
Bob's work on top of the new record waits with it, until Carol accepts that one commit.
The next record Alice signs needs its own answer.
The [design note](../Documentation/removed-teammate-work.md) compares this with other choices.

**The key deletion also cuts off honest old work.**
If Carol had not already fetched something from Alice, she now needs a teammate's copy of it.
Files therefore no longer offers "Check For Updates" for a removed teammate, and says why.

We did not test what happens once Bob's Manager takes in the removal.

## What Carol's forge can honestly say

| Sentence | Can it say so? |
| --- | --- |
| "Bob offered a copy" | Yes. The Hub attributed the original offer commit to Bob, and his teammate ID matched both the record path and the peer Carol fetched it from. |
| "I recovered the source" | Yes. The commit ID matches the release record |
| "I verified the installer" | Yes. The checksum matches the release record |
| "Alice published 1.1" | Yes, since `/session/verify` began naming signers. It means that one of Alice's devices vouched for the key that signed the record |

At first the forge could not say the last one: the Hub told it only that someone authorized in the team had signed.
Now the Hub gives the forge a teammate ID when it can identify one signer.
The forge refuses a release or offer unless the ID matches the owner of the record path.
The harness, which knows everyone's teammate ID, confirmed that the Hub named Alice.
All of this stayed true after the removal: Carol's Hub still accepted Alice's earlier commit and named her.
Something Alice signs after being removed [needs Carol's decision](#when-a-removed-teammate-keeps-working) first.

## What we learned

**A teammate could still claim someone else's signing key.**
A device can vouch for any signing key without proving that it holds the private half.
If two teammates vouch for the same key, the Hub names no one, even if one of them has since been removed.
But if Bob vouched for Alice's key and Carol's Hub had never seen Alice's own record for it, it would name Bob.
Requiring the signing key to sign its own delegation would close this.
We found it by reading the code; the driver does not try it.

**The session did not say which teammate Carol herself is.**
Now `/session/info` gives her teammate ID.
The forge uses that ID for her records and needs no typed name.

**After Carol removed Alice, the Hub listed Alice to apps as if nothing had changed.**
Now `/session/peers` marks her as removed.
A UI can still use that list to display Alice’s name beside her ID.

**Alice and Bob can exchange keys only through Carol.**
To send Bob her sender key, Alice's Hub needs Bob's prekey, which is in Bob's Core.
Alice cannot read Bob's Core until she has his sender key.
Carol invited them both, so she can read both Cores.
Her Manager takes them in and publishes the combined Core, and then Alice and Bob can send each other keys.
Until Carol does this, two people she invited cannot read each other's work.

**Even then, Alice and Bob cannot read each other's Core.**
Each had to publish Core once so that Carol could pass on their prekeys.
That first piece was encrypted before the other had a key, and the rest of the chain cannot be read without it.
Both reads fail with `No skipped key for iteration 1`.
The forge still works, because storage locations and signing permissions also reach them through Carol's Core.
We expect that a later change to Bob's Core, such as a new storage location, would reach Alice only after Carol passes it on.
The [next experiment](forge-independent-peers-results.md) confirmed that new Core changes do not get through without her, though new forge work does.

## What it costs

These are the bytes that crossed between the Hubs and storage in the outage case.
The [folder-based run](forge-restore-results.md#what-it-costs) moved the same files without encryption.

| What | Through the Hub | In folders |
| --- | --- | --- |
| Bob downloads to keep 1.1 | 7,365,447 | 3,677,715 |
| Carol downloads: records | 11,284 | 3,656 |
| Carol downloads: Bob's source | 6,298,839 | 3,148,437 |

**Encryption doubles the size of every large file.**
The Hub writes encrypted bytes as hexadecimal text, which takes two characters for each byte.
**Update, 2026-12-23: fixed.** It now stores them as they are; the sizes here are from before that change.
The records grow more, because each small object also carries its own signature and headers.

Setting up the team moved another 2.1 MB down and 0.5 MB up, for everyone's Core, keys and signals.
The table leaves that out.

## What the harness did for the forge

An ordinary forge could not do any of these:

- Play each person's Manager: create the team, invite, set up storage, and publish and take in Core.
- Carry the invitation, acceptance and admission messages between people.
- Run each Hub's watcher by hand, in an order that sent sender keys before the records were published.
- Approve every session automatically.
- Export each session's signing key to a file for `ssh-keygen`, because the Hub's own signing program needs a Hub on a real port.

No key or storage route was copied from one home to another directly.

## What to do next

- **Sending an invitee's prekey along with their acceptance might avoid both key problems.**
  Carol could then pass it on before the invitee publishes any Core.
  We have not tried it.
- **Try a replacement computer.**
  This run says nothing about one, because Carol's Hub already held Bob's key when he stored his copy.
