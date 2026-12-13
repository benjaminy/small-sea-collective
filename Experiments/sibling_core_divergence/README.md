# Two devices, one Core chain

Can two of a participant's devices both keep changing a team's Core when they share one berth?

The [Drive two-device experiment](../drive_two_devices/README.md) found that after a storage dispute is resolved, the device whose folder lost can't publish again.
Its Core chain had diverged from its sibling's, and nothing joined them.
This experiment asks whether that needs a storage dispute at all.

## How it runs

`test_sibling_core_divergence.py` gives Alice two devices, A and B, each with its own installation root and in-process Hub.
Both use one MinIO account and share one Core allocation, so there is no storage dispute and no Drive.
B joins as a linked device and gets the team's Core through the linked-device bootstrap.
The test hands B's sender key to A directly; in a running Hub, the watcher's sender-key distribution would do that.

```
uv run pytest -q Experiments/sibling_core_divergence
```

It needs MinIO and no real accounts.

## Findings (December 12, 2026)

**Taking turns isn't enough.**
B announced its route and published while A was idle.
A then created an invitation and pushed, and Cod Sync refused: the berth's head was B's, and A's main didn't contain it.
Integrating B's head reported `integrated` but left A's main where it was, and the next push was refused the same way.
No step moves a device's main to the head its sibling published.
That alone wouldn't have saved this run: A made its change before fetching B's head, so the chains had already diverged.

**Changing Core at the same time is worse.**
A and B each created an invitation before hearing from the other.
A's push published; B's was refused.
Integrating A's head on B reported `no_change`: integration copies Constitution events, storage announcements and prekey bundles, and A's invitation is none of those.
B never learned of A's invitation, and B's push stayed refused.
A's invitation is still in A's published history; nothing was deleted, but B has no way to take it in.

**A linked device writes to Core before it can do anything.**
B's route starts as `pending`, and B must announce it (a Core commit) before it can create an invitation.
So two devices that both do anything with a team will both have written to Core.

**Why the two-person experiment didn't hit this.**
`Experiments/real_providers/test_two_people.py` orders its steps so Alice's first device never publishes Core after her second device does.

Together: once both of a person's devices have written to Core, whichever publishes second can't publish Core again.
NoteToSelf has the same shape of problem and solves it: `note_to_self_sync` merges the rows and records a merge commit whose parents are both heads.
Core's integration copies some rows and records no merge.

## Second round: a research merge (December 12, 2026)

`sibling_merge.py` tries the design in [`.IN_PROGRESS/sibling-core-sync/design.md`](../../.IN_PROGRESS/sibling-core-sync/design.md), outside the Manager's integration path.
A device fetches the head in its own Core berth and joins it with its main:

1. It commits its live `core.db` if the rows differ from those at HEAD, so they count as local work.
2. It requires every commit the sibling added after the merge base to be signed by a device of this member.
3. It merges rows three ways, with the merge base as base, under one SQLite transaction.
   A list gives each table a class: signed records are only added; Constitution events go through the checks a teammate's would, and the rows derived from them are rebuilt rather than copied; prekey bundles keep the newer verified one; the member's unsigned decisions take whichever side changed.
   A table not on the list refuses the merge.
4. It fast-forwards when it had no local work, and otherwise records a two-parent merge commit signed by this device.
   A fast-forward checks that the merged rows equal the sibling's, then replaces the live file with the sibling's bytes.

The runs in the first round are unchanged; the tests after them use the merge.

**Fast-forward works.**
B published; A fetched and fast-forwarded, invited Bob, and published.
B fast-forwarded, listed Bob's invitation, and had nothing to publish (`already_present`).

**Divergence merges, in both directions.**
A and B each invited someone before syncing. A published, B was refused, and B merged.
Both original heads were ancestors of the merge, B listed both invitations, and B published.
A fast-forwarded to B's merge.
In a second round the other way, B published first, A merged and published, and B fast-forwarded to A's merge; both devices then listed all four invitations.
Giving the merge commit only one parent fails the test, and so does leaving `admission_proposal` off the table list.

**Uncommitted rows are local work.**
The linked-device bootstrap left B's own prekey bundle in its live `core.db` without committing it.
A probe compared rows, not bytes: the bundle is a row HEAD lacks.
So B's first catch-up is a merge, not a fast-forward.

**Idle devices settle (December 13, 2026).**
After one fast-forward, both devices synced and pushed three more times each.
Every sync reported `already_contained`, every push `already_present`, and neither main nor the berth's head moved.
This needed the byte copy in step 4.
Without it, the live file after a fast-forward holds the sibling's rows in different bytes, and the Manager's `push_team` commits `core.db` whenever its bytes differ from HEAD.
So an idle device published a commit with no change in it, and the idle and fast-forward tests fail.
NoteToSelf avoids this by comparing rows before it commits (`live_differs_from_head`); a sibling merge in the Manager would need `push_team` to do the same, rather than copying files.
Copying is an experiment shortcut for two more reasons: equal rows and columns don't show that the sibling's file has the expected constraints, triggers and other schema definitions, and another process may still have the old file open.

**A refused fast-forward keeps none of the sibling's rows (December 13, 2026).**
A reviewer found that the fast-forward's row comparison ran after the merge had committed its transaction.
B published an invitation together with a row in `invitation`, a table the merge ignores, so the merged rows couldn't equal B's.
A's merge refused (`fast_forward_rows_differ`) and left main alone, but B's invitation stayed in A's live database, where a later commit would have taken it as A's own work.
The comparison now runs inside the transaction; after the refusal, A's live rows equal its HEAD's, and the test fails without the fix.

**The member check is what stops another member's commit.**
After Bob was admitted, B published a commit signed by Bob's team device key that changed an unsigned setting.
A's Hub accepted the publication, because B's device published it, and the fetch-time verifier accepted the history, because Bob's key is a trusted team key.
Only the merge's member check refused it (`not_this_members_device`); without that check, the merge goes through.

**Hazards that need decisions, as the code behaves today:**
- *Concurrent app activation* merges silently into two Files apps, each with its own berth, because each activation makes random IDs.
- *A setting changed differently on each device* (proposal expiry 3600 and 7200) is a conflict; B keeps its own value and its main.
- *Both devices completing Bob's acceptance* is refused: `endorsement` allows one row per member and proposal.
- *One device revokes while the other finalizes:* the merge keeps both rows, and the invitation shows `finalized`, because the status calculation checks finalization first.

**New: an invitee can't read a chain a sibling has published to.**
After B published to Alice's Core berth, Bob's acceptance failed with `InvalidSignature`.
The invitation carries the inviting device's sender key, and the chain Bob must read holds a link that B encrypted with its own.
In the other tests Bob accepts before B publishes anything.

## Third round: inviting from a snapshot (December 13, 2026)

`invitation_snapshot.py` tries a reviewer's proposal for the invitation problem above, outside the Manager's invitation path.
The inviting device bundles its committed Core history up to one head and uploads that bundle through its own Hub into its Core berth.
The Hub encrypts it with that device's sender key, as it does every publication.
The device then adds the bundle's ID, its head, and the SHA-256 of its plaintext to the invitation token.
The invitee downloads that one object with the sender key the token already carries, checks the digest, and clones from it,
by handing `provisioning.accept_invitation` a one-link chain made from the token; the rest of acceptance is unchanged.

**The invitee joins without the sibling's key.**
B published, A fast-forwarded and invited Bob from a snapshot, and Bob accepted.
Bob's main contains the snapshot's head, Bob holds A's sender key and not B's, and A finalized his admission.
Without the snapshot, the same order fails with `InvalidSignature` (the test above).

**A snapshot whose bytes don't match the digest is refused** before anything is cloned.
This is check B2 of [bootstrap trust](../../Documentation/bootstrap-trust.md#b2--bind-the-delivered-snapshot-to-the-exchange).
The token isn't signed, so the digest is only as trustworthy as the channel that carried the token.

**Later publications by the sibling: readable only if the sibling learned Bob's prekeys first.**
Bob imports his admission from the package A gives him, not from Alice's chain, as in the two-person experiment.
For B to give Bob its sender key, B needs Bob's prekey bundle, and B gets that only by fetching Bob's Core after Bob publishes it.
The tests do by hand what a Hub's watcher does: each device leaves its sender key for each teammate device it has prekeys for.
- If Bob publishes, B takes in his Core, B leaves its key, and only then publishes, Bob reads B's link: his fetch asks for B's key and goes on.
- If B publishes first (it has taken in Bob's admission, but not his prekeys), Bob can never read that link.
  The key B gives him later starts at B's current position in its sender-key chain, after the link (`No skipped key for iteration ...`).
  B publishing again doesn't help: Bob's fetch walks back through the old link.
- A reviewer found a worse order: B publishes while the invitation is still outstanding, before Bob is admitted at all.
  Bob's snapshot predates that link, and no device can give Bob a key until he is admitted, so the link is unreadable however quickly B learns his prekeys.
  An invitation may stay open for days.

The same ordering mattered for Bob's own key while I was probing: a key he gave A and B after publishing couldn't open what he had published.
A running Hub's watcher gives out keys when the Core database changes, which usually comes before the push, but nothing makes it come first.

A doesn't hit this, because the token gives Bob A's key from before A published anything after the invitation.
Neither the acceptance nor the finalization carries Bob's prekey bundle.
Carrying it in the finalization, which I suggested, would not help with the reviewer's order: the link B published before the admission stays behind Bob's key.

## Fourth round: resuming from a snapshot (December 13, 2026)

`invitation_snapshot.py` also tries the reviewer's next proposal: a teammate who meets a link they can't read resumes from a newer snapshot.
Any of Alice's devices that has given Bob its sender key does this:
1. It bundles the commits from the one Bob's invitation was anchored to (`anchor_commit` on his proposal, which his first snapshot contains) up to the berth's head.
2. It uploads the bundle through its Hub, encrypted with its current sender key.
3. It leaves Bob's device a pointer to the bundle, also encrypted.

Bob reads the pointer and the bundle through his Hub, whose check on Alice's publications decrypts only what Alice's devices published.
He fetches the bundle as a one-link chain whose predecessor he already holds, with the verifier he uses for teammate chains, so every new commit must be signed by a team device.
That pins the berth's head as Alice's latest; Bob's own main doesn't move.

**The reviewer's order, then recovery without A.**
B published Carol's invitation while Bob's invitation was outstanding; A then admitted Bob.
Bob and B traded keys and prekeys, and Bob's fetch of Alice's chain still failed with `No skipped key`; on the way, it picked up B's current key.
B then left a resume snapshot, and only B and Bob acted.
(Bob runs on A's installation and Hub, a shortcut of this experiment; A's Manager did nothing.)
Bob's next ordinary fetch reported `unchanged`, and his main hadn't moved.
After that, B published and then A published, and Bob's ordinary fetch read each head.
Integration reported `no_change`: Alice had only added invitations, which teammate integration doesn't copy.

**Without an earlier publication by B, B and Bob can't trade keys at all.**
If B publishes nothing before the invitation, A's Core, and so Bob's snapshot, has no prekey bundle for B.
Bob can then leave his key for A only; B can't read Bob's Core, so it never learns Bob's prekeys and can leave its key for A only.
Bob's fetch fails on B's link for want of any key from B.
A resume snapshot from B can't help, because Bob can't open anything B encrypts.
I expect A could break the circle, by taking in Bob's Core and publishing his prekeys where B reads them, or by leaving Bob a resume snapshot itself; neither was tried.

## Open questions

- Deterministic app and berth IDs, and keeping both endorsements, are the reviewer's decisions; both are Manager schema changes this round did not make.
- Should a revocation and a finalization made concurrently by one member's devices end `finalized`, or go to the person?
- How does Bob find out that a resume snapshot is waiting, and which of Alice's devices should leave one?
  The tests have B leave one when told to.
- How do B and Bob first trade prekeys when B published nothing before the invitation?
- Does joining a team entitle a newcomer to Core's history?
  The first snapshot is a full Git history, including versions of records no longer in the current database; the resume snapshot carries only commits after the invitation's anchor.
- Should the token, or something it carries, be signed, so the snapshot digest doesn't depend on the channel?

## Not tested

- A running Hub's watcher delivering sender keys between the devices or to Bob; the tests do its work by hand.
- Whether a teammate who isn't Alice or Bob hits the same unreadable link in their own chain.
- A resume snapshot containing a commit signed by a team device of someone other than Alice.
  The verifier accepts any team device, as it does for every teammate chain; nothing checks that the commits are Alice's.
- A resume snapshot whose base Bob doesn't hold.
- How large a snapshot gets for a team with a long Core history.
- Any provider other than MinIO.
- Two devices endorsing *different* acceptances of one proposal.
- Concurrent activation followed by independent storage allocation, which needs deterministic IDs first.
- Signatures on individual records the sibling authored; the member check covers the commits, not the rows inside them.
  This must be done before the merge moves into the Manager.
- A live `core.db` whose bytes differ from HEAD while its rows match, at step 1.
  Step 1 compares rows, but every run passes with a byte comparison too.
