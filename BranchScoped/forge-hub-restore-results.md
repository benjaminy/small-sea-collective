# Restoring 1.1 through the Hub: results

*Run on 2026-12-22 with local MinIO, on branch `sync-ux-patterns`.*

This covers steps 1 to 4 of the [experiment](forge-hub-restore.md), except the follow-up with a replacement computer.
**Carol recovered the exact source and installer from Bob's encrypted storage, with Alice's storage gone and both writers' computers out of reach.**
It also worked after Carol removed Alice from the team.
Her forge started empty, but her computer already belonged to the team and held its keys.

To repeat it, run this from the repository root:

    .venv/bin/python BranchScoped/forge_hub_restore_experiment.py

It runs all four cases side by side, each with its own team, in about 40 seconds.

| Case | Result | Checks |
| --- | --- | --- |
| Storage outage: Alice is still a teammate | Passed | 32 |
| Removal: Carol removes Alice, then restores | Passed | 35 |
| Missing installer: Bob keeps only the source | Passed | 32 |
| Copied ciphertext: Bob's storage serves Alice's encrypted record | Passed | 23 |

The removal case makes the same 32 checks as the outage case and adds three about the removal.
The missing installer case replaces the check on the installer's bytes with one that the forge names what is missing.
The copied ciphertext case stops before the release, so its count covers the setup, the small records and the copy.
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

**Bob's storage served Alice's encrypted record in place of his.**
Carol's Hub refused it with a 502 error and the reason `unexpected_publisher`, and her forge received none of the record.
When she asked for Alice's record, her Hub accepted the same bytes at the same path, so the name she asked for made the difference.
She could still read Bob's genuine record afterwards.
The driver simulated the copy by replacing the storage server's response to Carol's Hub; nothing in the Hub was changed.

## What Carol's forge can honestly say

| Sentence | Can it say so? |
| --- | --- |
| "Bob offered a copy" | Yes, in this sense: the offer was in Bob's storage, encrypted by one of his devices. The Hub refuses a copy of someone else's |
| "I recovered the source" | Yes. The commit ID matches the release record |
| "I verified the installer" | Yes. The checksum matches the release record |
| "Alice published 1.1" | **No.** It can say only that someone authorized in the team signed the record |

The harness knows whose signing permission is whose, and confirmed that Alice did sign it.
That stayed true after the removal: Carol's Hub still accepted Alice's earlier commit.
We did not test whether it would also accept something Alice signed after being removed; [from the code](forge-restore-results.md#when-something-is-wrong), we expect that it would.

## What we learned

**Carol's app cannot tell who signed a commit.**
Her Hub says that a commit is authorized and gives the ID of the signing permission it relied on.
The IDs for Alice and Bob differ, but nothing in the session or its list of peers says which person an ID belongs to.
The session does not say which teammate Carol herself is, either, so the forge has to ask her to type her name.

**After Carol removes Alice, the Hub still lists Alice to apps.**
The Manager's list of teammates leaves her out, but `/session/peers` does not check for removals.
In the restore this cost one failed attempt to reach her storage.
In a real app, Alice would still appear as a teammate.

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
We have not tested that.

## What it costs

These are the bytes that crossed between the Hubs and storage in the outage case.
The [folder-based run](forge-restore-results.md#what-it-costs) moved the same files without encryption.

| What | Through the Hub | In folders |
| --- | --- | --- |
| Bob downloads to keep 1.1 | 7,365,315 | 3,677,715 |
| Carol downloads: records | 11,004 | 3,656 |
| Carol downloads: Bob's source | 6,298,847 | 3,148,437 |

**Encryption doubles the size of every large file.**
The Hub writes encrypted bytes as hexadecimal text, which takes two characters for each byte.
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

- **The smallest change a failed sentence calls for is to have `/session/verify` name the teammate behind each authorized commit.**
  That would let Carol's forge say "Alice published 1.1".
- **`/session/peers` should leave out removed teammates, or mark them.**
  An app may still want to show who wrote old work, so marking them may be the better choice.
- **Sending an invitee's prekey along with their acceptance might avoid both key problems.**
  Carol could then pass it on before the invitee publishes any Core.
  We have not tried it.
- **Try a replacement computer.**
  This run says nothing about one, because Carol's Hub already held Bob's key when he stored his copy.
