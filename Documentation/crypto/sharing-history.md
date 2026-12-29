# What does Alice share when she invites Bob?

**Update, December 28, 2026:** [a later recommendation](keys-for-kept-work.md) compared this idea with one lasting key for each computer, and prefers the lasting key.
That has since been built.
What follows was written while uploads used Sender Keys.

**Working recommendation for [#264](https://github.com/benjaminy/small-sea-collective/issues/264).**
Try separating the history Alice offers Bob from the keys her devices use to publish tomorrow.
Give Bob an authenticated copy of one agreed history and see whether he can follow the next publication after the original writer disappears.
Keep the current delivery mechanism for the comparison.
That lets us learn whether Bob needs the old publication keys at all.

There is a catch.
If Alice wants to share the result of a merge but keep one parent's contents private, ordinary Git history can defeat that intention even when Bob never receives that parent's encryption key.

This is a design comparison against `95015ed`.
The new executable results here concern Git and Cod Sync.
The proposed exchanges below have not run.

## Which history?

The [pairwise investigation](pairwise-key-delivery.md) found that our devices send a single encrypted message and never use the ratchet to converse.
The [Sender Keys investigation](sender-keys.md) found that the Hub saves the keys that the messaging protocol would normally discard.
Put those results together and ask what Alice actually wants Bob to get.

- **Work.** The application data the team retains, including earlier versions and the evidence needed to attribute them.
- **Publications.** The particular bundles, links, signatures, and storage locations through which a device learned about that work.
- **Future access.** The ability to open later publications from writers who still recognize Bob.

Bob might need to verify an old commit without needing to open the exact cloud object that delivered it to Alice.
If the team needs evidence that a particular device once published that commit at a particular location, the commit signature alone cannot supply it.
Identify which publication evidence the application needs before discarding the old envelopes.

### One edit, two histories

We ran [two local micro tests](../../Experiments/publication_history/test_publication_history.py) using the real [Cod Sync publication and fetch paths](../../packages/cod-sync/cod_sync/protocol.py).
Alice's laptop uploaded a bundle and archived link.
Her phone won the conditional head write before the laptop could finish.
Carol fetched at that point and got neither the losing commit nor the file contents unique to it.

The laptop then published a resolution.
Both runs kept exactly the phone's file tree.
Bob fetched from an empty repository through a store that refused any request for the losing link or bundle.

| Parents of the resolution | Bob's current file | Could Bob check out the discarded wording? |
| --- | --- | --- |
| Phone only | agreed text | No. His repository lacked both the commit and its file contents. |
| Phone and laptop | agreed text | Yes. The later bundle supplied both. |

Bob downloaded three bundles in each run.
The publication chain had one predecessor per link, while the merge commit had two parents.
The new bundle carried the Git history needed to bridge that difference.
An index of published links would miss this second route to the content.

### When can Bob resume from a snapshot?

In a third micro test, Bob imported a Git bundle containing the first commit.
We made the store report a missing sender key for the first publication's bundle while leaving the link readable.
This simulates one failure at the store boundary.
No keys changed hands.

| What the writer published | What the reader already held | Result of ordinary fetch |
| --- | --- | --- |
| First commit only | Bob had the first commit | Failed. Cod Sync still checked the latest bundle. |
| Second commit | Bob had the first commit | Succeeded with one download. The first bundle could stay unreadable. |
| Third commit | Carol had the first commit and lacked access to the second bundle | Failed at the second bundle even though the third was readable. |
| Same third commit | Carol imported the missing second commit from a separate incremental snapshot | Succeeded with one download. |

A snapshot can replace access to earlier publications once the reader holds the predecessor of a readable update.
It cannot make an unreadable latest publication pass the checks for that publication.
This gives us a concrete choice for an idle team.
Can Bob work from a verified snapshot while the Hub reports that it cannot check the remote head?
If he must immediately verify the original publication too, budget for a separate handoff of that evidence and its keys.

Even a successful fetch leaves freshness open.
The [existing replay micro test](../../packages/cod-sync/tests/test_fetch.py) still reports the expected failure for [#265](https://github.com/benjaminy/small-sea-collective/issues/265).
A store can present an older valid head as current.
In the next run, have the store offer a predecessor of the head Alice authenticated for Bob.
Bob can detect that discrepancy relative to Alice's offer even though neither participant can prove that nobody has published something newer.

### Reproduce both experiments

Run from the repository root with no accounts or services.

```sh
GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 .venv/bin/python -m pytest -q Experiments/publication_history
```

These runs used temporary repositories, unsigned commits, and LocalFolderStore.
They establish what bytes a reader of the successful publications receives.
They say nothing about what a reader with the team's keys could recover directly from provider archives.
The single-parent run is a control.
Dropping a parent in real use can lose the very evidence we want to preserve (D3).

**Proposed rule for the next experiment.**
Treat the complete Git ancestry of an explicitly offered head as shared, including superseded text.
Keep an upload outside that ancestry separate.
Ask a second question about whether the writer already disclosed it through an earlier key grant.
An application that needs narrower sharing must tell us which content and evidence to retain.
A clean checkout alone cannot answer that question.

## What we can borrow

These are comparisons, not claims of descent.
Each solves one part of Alice's problem under particular assumptions.

### Transfer history once, then start receiving updates

[Signal's linked-device transfer](https://signal.org/blog/a-synchronized-start-for-linked-devices/) sends a fresh archive key in the provisioning exchange.
[WhatsApp's 2021 multi-device design](https://engineering.fb.com/2021/07/14/security/whatsapp-multi-device/) also describes moving recent history in an encrypted package and delivering its key separately.
Both give a new device a starting point without replaying all the original message deliveries.

Try the same division of labor for a team (D4).
The difference is that Alice is vouching for a copy of work by several people, and Bob is a different person.
Alice can sign what she offers.
Bob still needs the original authors' signatures, evidence of their authority, and a reason to recognize Alice's device.
A replacement device belonging to Alice needs a different admission decision.

The [resume snapshot runs](../../Experiments/sibling_core_divergence/README.md#fourth-round-resuming-from-a-snapshot-december-13-2026) showed that importing commits could let an ordinary fetch stop early.
They also showed that a snapshot could contain an unpublished invitation.
Importing it under a separate reference kept it from becoming the accepted head.
Bob still received its contents.
Select the history **before** exporting it.

### Give a newcomer old keys

[Keybase teams](https://book.keybase.io/docs/teams/crypto) encrypt the preceding team seed under a key derived from the new seed.
A newcomer who receives the current seed can follow those links backward.
This is attractive if every generation covers precisely the work the team wants to share.
If one generation also opens unpublished uploads in the provider's archive, the same convenience extends to those uploads.
Separate device signatures still have to identify publishers.

[Matrix Megolm](https://spec.matrix.org/v1.19/olm-megolm/megolm/) lets a holder grant access from a particular point in a session.
[Matrix's forwarded room key](https://spec.matrix.org/v1.15/client-server-api/#mforwarded_room_key) distinguishes the claimed original signer from the forwarding path.
That distinction matters even if we never adopt Megolm.
When Alice's laptop supplies a key for the lost phone's publications, what independently binds that signing key to the phone?
If Bob has only the laptop's word, describe that trust decision explicitly (D2, D3).

### Let a publication carry the keys to its dependencies

[Keyhive's research design](https://www.inkandswitch.com/keyhive/notebook/01/) makes earlier content reachable through keys carried by later content.
Try a Cod Sync link that gives its reader access to its bundle and predecessor.
That could replace a separate index for a linear chain.
The two-parent result above tells us to inspect everything in the bundle as well.
This design also needs an entry point for every chain Bob should follow, including a chain whose writer is gone.

A further trap applies to both an index and a chain.
If Alice uploads an object key wrapped for all teammates **before** the conditional write, a provider can keep the wrapper even if the write loses.
Delaying the grant until after success introduces a different failure.
Alice can disappear after advancing the head but before anyone else can read it.
Test both orders and the case where the provider accepted the write but Alice lost the response.
A successful write is evidence about one store's state, never a team-wide agreement (D1, D5).

### Decide who receives the next key

[MLS architecture §5.2](https://www.rfc-editor.org/rfc/rfc9750.html#section-5.2) discusses both strongly and eventually consistent delivery.
A group still needs to agree which Commit ends an epoch.
D1 alone does not rule out MLS.
D5 matters because Alice and Carol may knowingly choose different successors forever.
We could use MLS within a group willing to settle on one sequence, but we would still need rules for separating groups and carrying retained work across a split.
Defer that machinery until the small-team case gives us a reason to need it.

For the experiment, have each writer's Manager decide which devices receive keys under its accepted view.
The Hub handles delivery.
Study [HPKE §9.7](https://www.rfc-editor.org/rfc/rfc9180.html#section-9.7) as a separate comparison for one-way delivery.
It supplies neither replay prevention nor forward secrecy against later compromise of the recipient's private key.
Changing that envelope would settle none of the choices about which history to send.

## Compare ways to supply history

Can Alice's laptop give Bob the history it still shares after her phone disappears?
Compare a signed snapshot of the selected Git history with three ways to let Bob read the original publications.

- **Retain Sender Keys.**
  Give Bob the message keys for selected publications and evidence tying the old chain's signing key to the phone.
  Compare that with handing over the whole receiver record.
  Check which other uploads the saved keys open and what the chain key lets Bob read later.
- **Give each object a fresh key.**
  List the retained objects and their keys in an authenticated index.
  Change the key protecting the index when the audience changes.
  Test what Bob can recover from old copies of the index and wrapped keys that the provider kept.
- **Use one shared key per membership period as a control.**
  Follow the example of [NoteToSelf's epoch encryption](../../packages/small-sea-hub/small_sea_hub/crypto.py).
  One key opens the whole period.
  Bob still needs separate evidence of who signed each publication.

Use the same history for every run.
Before the phone disappears, have Alice's laptop and Carol read publications from both sides of a sender key rotation.
Include an upload that loses the race to advance the head between two successful publications on the same chain.
Distinguish it from a private draft and from a later merge that deliberately shares it.
If the designs expose different versions to Bob, decide which ones the team meant to share before choosing a design.

## Next run — can the survivor get Bob past the first live update?

Use local MinIO and the [sibling Core harness](../../Experiments/sibling_core_divergence/README.md).
Run today's behavior first.
Record the first missing evidence or key before trying any manual handoff.
Start with Core and one writer who survives.
Keep Carol's copy offline as an independent check.

1. **Choose the cut.**
   Alice's laptop has verified the phone's published head H and also has a local, unpublished child U.
   Remove the phone permanently.
   Export from H by explicit commit ID.
   Use a unique test value in U and check Bob's entire imported repository for it.
   Repeat with U as a second parent of the offered head.
2. **Separate the offer from the grant.**
   Use the [bootstrap transcript](../bootstrap-trust.md#entry-path-invitation) as a proposed trust model.
   Bob supplies a fresh device key and the humans authenticate the exchange.
   Record exactly what Bob learns before the Manager authorizes release.
   Today's [invitation](pairwise-key-delivery.md#the-invitation-token) already contains a secret, the key to one copy of Core.
   A control using a manually authenticated, key-free offer must be labelled as such.
3. **Give Bob the selected history.**
   Bind the team, berth, recipient device, attempt, selected head, and archive digest to Alice's signed response.
   Give Bob the evidence needed to verify authorship from the agreed anchor, without trusting a roster merely because it came in the archive.
   Import separately from adopting a head.
   Check what Bob can still verify when the phone's old publication keys are withheld.
4. **Make the cut matter.**
   Before the laptop publishes again, have Bob try an ordinary fetch.
   [Cod Sync](../../packages/cod-sync/cod_sync/protocol.py) reads the latest link and downloads its bundle even when the commit is local.
   Record whether Bob can use the snapshot while that fetch waits.
   Then have the laptop publish a readable successor of H and give Bob the keys for that publication.
   Repeat with an intervening link Bob cannot read.
   Check whether he reaches the next edit without the phone and without republishing H under a different key.
5. **Reverse the direction.**
   Bob publishes before the laptop collects his distribution.
   Require the laptop to read Bob's first contribution.
   Bring Carol back and check that her earlier reads still work.
   If either side needs a snapshot for every missed delivery, the handoff has moved the original problem.
6. **Remove Bob.**
   Keep his old contribution and make a fresh reader on Alice's side recover it.
   Record when each remaining writer learns of removal and changes keys.
   Give Bob every later ciphertext and delayed grant.
   Distinguish a disconnected writer using its old view from a writer that already acted on the removal.
   If authority is disputed, preserve the competing evidence and pause the affected grant (D6).

For each reader and object, record separately whether the reader could fetch the bytes, decrypt them, verify authorship and accept the result.
Repeat with two history sizes and measure bytes transferred, retained key material, database writes and which devices had to be online.
For each variant compare the surviving laptop's installed state with what its recorded deliveries could additionally disclose, including grants it never installed.
Reject a design if it needs the lost phone, breaks Carol's existing reads, lets the device supplying a key silently change the claimed author, or gives Bob fresh keys from a writer that has acted on his removal.
A fresh archive helps only if we can identify the right history, authenticate it, and resume ordinary publication in both directions.
If the comparison leaves us with poor choices, keep the failing cases and defer the format decision.
