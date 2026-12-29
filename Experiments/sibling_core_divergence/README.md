# Two devices, one Core chain

Can two of a participant's devices both keep changing a team's Core when they share one berth?

**Paused (December 18, 2026).**
Work on sender-key recovery and sibling Core integration stopped after the eleventh round, so work could return to Dropbox and Drive.
[#319](https://github.com/benjaminy/small-sea-collective/issues/319) tracks diverging Core histories and [#320](https://github.com/benjaminy/small-sea-collective/issues/320) tracks conflicting records during bootstrap.
See also [#280](https://github.com/benjaminy/small-sea-collective/issues/280) for newcomer access to retained history and [#264](https://github.com/benjaminy/small-sea-collective/issues/264) for the sender-key design.
The reviewer's next steps were a run with three installations and real Hub watchers (delayed delivery, a recipient that rotates its prekey, a sender that rotates before collection, overlapping reads), and then a distribution path for each chain.

The [Drive two-device experiment](../drive_two_devices/README.md) found that after a storage dispute is resolved, the device whose folder lost can't publish again.
Its Core chain had diverged from its sibling's, and nothing joined them.
This experiment asks whether that needs a storage dispute at all.

**The code is gone; run it at `4cfd113`.**
All 41 tests pass there.
Later changes to Core exchange broke 12 of them.
On December 28, 2026, the Manager adopted the third round's idea of inviting from a snapshot, and invitations stopped carrying the inviter's sender key, which 25 tests read.

**Setup update, December 25, 2026.**
Bob's Manager now sends his signed prekey bundle alongside his acceptance.
Alice can pass it to her other device through Core before Bob publishes.
To reproduce the original late-delivery cases below, `_admit_without_prekey` sends the signed acceptance and route without that optional bundle.
This still tests what happens when the bundle is missing.

Two other changes affect the results below.
The Hub now records where to start a recipient's key before uploading, even when it cannot yet deliver the key.
When Alice admits Bob, the Manager publishes a full copy of Core so Bob can start there.
The old recovery tests need the gaps those changes prevent.
Only the tests marked `incremental_publications` recreate the original conditions.
They extend the chain on each push and record the starting position when preparing delivery.
We also ran the current Hub and Manager with the same missing prekey.
Bob fetched Alice's exact head after admission even though B had published while the invitation was open.
For an upload after admission, Bob could read B's commit whether B delivered the key before or after the upload.
In the late case Bob's first fetch failed, then succeeded after delivery without another upload of the commit.
Read the dated failures below as observations about the earlier design.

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

`sibling_merge.py` tries the design in [design notes](design.md), outside the Manager's integration path.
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
At the time of these runs neither the acceptance nor the finalization carried Bob's prekey bundle.
Carrying it in the finalization, which I suggested, would not help with the reviewer's order: the link B published before the admission stays behind Bob's key.

## Fourth round: resuming from a snapshot (December 13, 2026)

`invitation_snapshot.py` also tries the reviewer's next proposal: a teammate who meets a link they can't read resumes from a newer snapshot.
Any of Alice's devices that has given Bob its sender key does this:
1. It bundles the commits from a base Bob holds up to a head.
2. It uploads the bundle through its Hub, encrypted with its current sender key.
3. It leaves Bob's device a pointer to the bundle, also encrypted.

Bob reads the pointer and the bundle through his Hub, whose check on Alice's publications decrypts only what Alice's devices published.
He fetches the bundle as a one-link chain whose predecessor he already holds, with the verifier he uses for teammate chains, so every new commit must be signed by a team device.

Two things changed after review (December 13, 2026); the runs below are described as they behave now.
- **The base.** It was the commit Bob's invitation was anchored to, which fails for a reader who was never invited, such as a team's founder.
  Now the reader offers commits it holds, newest first: the member's head it last pinned, then up to 64 commits of its main, like the "have" lines of Git's fetch negotiation.
  The publisher takes the first one it holds, and the bundle's base is the merge base of that commit and its head.
- **Which head counts as published.** Resuming used to pin the snapshot's head as Alice's latest, so a device could hand Bob a commit Alice's berth never published.
  A reviewer showed it: B put an unpublished invitation in a snapshot, and Bob pinned it.
  Now resuming only imports the commits, under a ref of their own, and Bob's ordinary fetch decides Alice's latest; it stops at the first link whose predecessor Bob holds.
  In the test of that case, Bob holds B's unpublished commit but pins the head the berth published; it fails if resuming pins.

**The reviewer's order, then recovery without A.**
B published Carol's invitation while Bob's invitation was outstanding; A then admitted Bob.
Bob and B traded keys and prekeys, and Bob's fetch of Alice's chain still failed with `No skipped key`; on the way, it picked up B's current key.
B then left a resume snapshot, and only B and Bob acted.
(Bob runs on A's installation and Hub, a shortcut of this experiment; A's Manager did nothing.)
Bob's next ordinary fetch pinned the head the snapshot carried, and his main hadn't moved.
After that, B published and then A published, and Bob's ordinary fetch read each head.
Integration reported `no_change`: Alice had only added invitations, which teammate integration doesn't copy.

**Without an earlier publication by B, B and Bob can't trade keys at all.**
If B publishes nothing before the invitation, A's Core, and so Bob's snapshot, has no prekey bundle for B.
Bob can then leave his key for A only; B can't read Bob's Core, so it never learns Bob's prekeys and can leave its key for A only.
Bob's fetch fails on B's link for want of any key from B.
A resume snapshot from B can't help, because Bob can't open anything B encrypts.

**A can start a recovery, after which B and Bob finish it in both directions.**
A reviewer tried this first, with a temporary change to the base; the test now does it with offered commits.
1. A leaves Bob a resume snapshot of Alice's chain, which Bob opens with A's key; Bob takes in Alice's Core and so learns B's prekey bundle.
2. Bob's key now reaches B, but B still can't read Bob's chain, because Bob published before B had his key (`No skipped key`).
3. Bob leaves B a snapshot of his own chain, and B takes in his Core, learns his prekeys, and gives Bob its key. A does nothing from step 2 on.
4. B publishes and Bob reads it; Bob publishes and B reads it, with ordinary fetches.

## Fifth round: prekey bundles outside Core (December 13, 2026)

Two problems had become tangled: a device that can't give another its sender key, because it lacks that device's prekey bundle, and a reader that can't decrypt links published before it held a key.
Snapshots answer the second; `prekey_artifacts.py` tries an answer to the first that doesn't need A.
Each device leaves its own signed prekey bundle, as its Core holds it, unencrypted at a fixed path in its member's berth, the way a Hub leaves sender-key distributions.
A reader fetches the bundle through its Hub and stores it only if it verifies against the device key the reader already trusts from Core.
The bundle holds public keys only, but it is not only keys; see the metadata inventory in the sixth round.
The calls go straight to the Hub backend's methods, as the tests' stand-in for the watcher does; the Hub has no endpoint for this.

**From the deadlock above, B and Bob recover without A.**
A's Manager did nothing after the deadlock (Bob still runs on A's installation and Hub).
1. B and Bob each left their bundle, took the other's, and gave the other their sender key.
2. Each still failed to read the other's earlier publications (`No skipped key`).
3. B left Bob a snapshot of Alice's chain, and Bob's ordinary fetch pinned its head.
4. Bob took in Alice's Core and published, then left B a snapshot of his chain, and B's ordinary fetch pinned its head.
5. B published and Bob read it; Bob published and B read it.

**A resume needs a readable latest link.**
Without Bob's publication in step 4, B's ordinary fetch failed on Bob's `latest-link.yaml`, which Bob had encrypted before B had his key.
Since the ordinary fetch now decides the published head, it must read the latest link; a publisher who gives out a key must publish again before a reader can resume.
In these runs each publisher had something new to publish; nothing makes that so.
The sixth round handles an idle publisher.

**A bundle stored under another device's name, or malformed, is refused.**
B's bundle, left at the path for A's device, doesn't verify against A's key, and Bob doesn't store it.
A reviewer found that bytes that aren't UTF-8 raised `UnicodeDecodeError` before verification; they are now refused, as are bytes that aren't JSON or aren't a bundle.

## Sixth round: refreshing a publication, and stale prekeys (December 13, 2026)

**Republishing the latest link alone doesn't help an idle publisher.**
A reviewer showed this, and the test records it.
B, resumed from a snapshot of Bob's head, still couldn't read Bob's `latest-link.yaml`.
After Bob re-uploaded that same link under his current key, B's fetch failed on the link's bundle instead:
Cod Sync downloads and validates the latest bundle even when the reader holds its head (`_already_satisfied` in `cod_sync/protocol.py`).

**A refresh without a new commit works.**
`refresh_publication.py` writes a new bundle and a new link for the head the berth already publishes, naming the same head and the same predecessor, so Git history is unchanged.
As in an ordinary publication, it writes the bundle and the archived link first and the latest link last, conditional on the etag it read; if that write loses, it stops.
After Bob refreshed, B's ordinary fetch pinned Bob's head, which hadn't changed, and B read Bob's next ordinary publication.
The tests trigger the refresh by hand, when a reader needs it; nothing triggers it when a key is given out, which would have every device republish whenever someone is admitted.

**A refresh for one reader can strand another (found in review, now a test).**
A's snapshot got Bob reading Alice's head, under A's key; Bob didn't hold B's key.
B then refreshed that same head under B's key, and Bob's next fetch failed with `PeerSenderKeyUnavailableError`.
So losing a refresh race isn't harmless because the winner used "a current key": current for whom depends on the reader.
The seventh round tries recovery that leaves shared objects alone.

**A refresh skips checks an ordinary publication makes.**
`observe_latest` decodes the latest link and keeps its etag, but doesn't compare it with the archived copy, validate the bundle, fetch missing history, check signatures, or guard against an older Cod Sync version.
A reviewer had a sibling that hadn't fetched the latest head refresh it; it failed with `RepoError` while building the bundle.

**Races: no refresh rolls back a publication.**
- *A refresh overtaken by a real publication:* B read the latest link, A published a new head, and B's refresh lost its conditional write; the berth kept A's head.
- *Two refreshes of one head:* both read the same link; B's refresh won and A's lost.
  The berth's head was unchanged, under B's new link, and A's next push was `already_present`.
- *A publication overtaken by a refresh:* B refreshed between A's observation and A's head write.
  A's write failed its condition, settlement saw the head it had built on under a new etag, and Cod Sync reported it retryable, as for any lost race; A's next push published on top of the refreshed link.

Replacing the conditional write with an unconditional one fails the first two tests; the third doesn't depend on it, since it's A's own write that loses there.

**How a refresh fits Cod Sync's guarantees, from reading the code.**
- Every object it writes is new: bundle and archived link get fresh IDs, and only `latest-link.yaml` is replaced, under the same condition an ordinary publication uses.
- Its bundle builds on the declared predecessor, so the fetch checks hold as for any link.
- The archived history gains a second link with the same head and predecessor as the one replaced.
  Readers walk back from the latest link only, so they never meet the replaced one.
- What other devices keep names heads, not links: push markers, and the teammate pin, which stays `unchanged`.
  Parked refs and teammate observation refs are named by link ID, so a device that parked or observed the replaced link keeps a ref to the same head under the old link's ID; nothing I read compares those to the latest link.
- A device must be able to publish to the berth to refresh it, so only the member's own devices can.

**What a public prekey bundle exposes, beside what is already exposed.**
A reviewer pointed out that the bundle's signed payload carries the team ID, which ties together the berths of every member who publishes one.
The sender-key artifacts the Hub already leaves in each berth (`runtime/redistribution/<target>/<sender>.json`) are base64 JSON, not encrypted, apart from the ratchet message inside.

| In the clear | Sender-key artifact (today) | Prekey bundle (this experiment) |
|---|---|---|
| Team ID | yes | yes |
| Publishing device's key ID | yes, also in the path | yes, also in the path |
| Publishing device's public team key | yes | no |
| Another device's key ID | the target's, also in the path | no |
| Sender-key chain ID | yes | no |
| X3DH public keys | the sender's identity and ephemeral keys | the device's identity and signed prekey |
| Prekey generation and publication time | no | yes |

So the link between members' berths through the team ID, and between devices through key IDs, exists today.
The bundle adds when a device last rotated its prekeys.
Which of this Small Sea means to expose, and to whom (the provider; anyone who can read a berth), is a decision for the owner; I made none.

**A stale prekey bundle on first contact.**
B rotated its prekeys to generation 2 and left the new bundle; a late write then put generation 1 back at the path, and Bob, meeting B for the first time, stored generation 1.
- While B still kept the retired signed prekey (30 days after rotation, today), B received the key Bob sent against it.
- Once B had pruned it, B could not open Bob's key, and the fetch stayed `PeerSenderKeyUnavailableError`.

I first reported that Bob recovered once he took generation 2.
That came from a shortcut in the tests' stand-in for the Hub watcher: it uploaded distributions without recording them, as the real Hub does.
A reviewer ran the Hub's own steps: Bob's first delivery was recorded, so after he took generation 2 his next pass sent nothing, and B stayed unable to read him.
The seventh round fixes both the stand-in and the Hub.

## Seventh round: deliveries that track prekeys, and keys for one reader (December 13, 2026)

**The tests' watcher now records deliveries as the Hub does.**
After each upload it records the delivery (`mark_redistribution_delivery`, called from the Hub's `server.py`), so a later pass sends only what is new.

**The Manager now resends a sender key after the target rotates its signed prekey.**
A delivery record named the sender, its chain, and the target device, but not the target's signed prekey the delivery was encrypted to.
So once the target rotated and pruned that prekey, nothing would send again.
The record now names that signed prekey too, and `reconcile_runtime_state` counts a delivery as done only while the target's current verified bundle still publishes it.
The device-local schema moved from version 20 to 21; the migration drops and recreates the delivery table, which only means each current key is sent once more.
A Manager micro test covers a target that rotates; the experiment's pruned-prekey test, run against the Manager without the fix, fails as the reviewer saw (no second delivery), and passes with it.

**Prekey bundles are now written conditionally.**
`publish_own_prekeys` reads the bundle at its path first, keeps it if it holds the same or a newer generation (checked against the device's own key, so a forged high generation counts as none), and otherwise writes conditional on the etag it read.
A write that stalled after reading, while B rotated and wrote generation 2, lost its condition; trying again found generation 2 and kept it.
Making the write unconditional fails that test.
The earlier stale-prekey tests still make their late write by hand, unconditionally, to show what it would cost.

**What a device keeps of its own past keys.**
The sender-key ratchet throws a chain key away as it moves on, so a device can't hand out its chain from an earlier position.
But when a device's Hub encrypts an upload, it also keeps that iteration's message key in the device's own sender-key record (`prepare_encrypted_upload` in the Hub's `crypto.py`), so readers can be given them later.
So a device still holds the message key of every link it published on its current chain; keys from its earlier chains are not in that record.
(The eighth round found them in another record.)

**Message keys for one reader (`recovery_keys.py`).**
The device sends one reader every message key it keeps, in an artifact addressed to that reader alone: encrypted over X3DH to the reader's current signed prekey, as a sender-key distribution is, and signed with the device's team key.
The reader checks that a device of the member it expects signed it, decrypts it, and adds the keys it lacks to its record of that chain.
Sending every key, not just the ones asked for, follows `architecture.md`: "Joining grants access to whatever the team currently shares, including history retained as part of an application's data model."
- *The reviewer's order:* B published while Bob was invited, and Bob's fetch failed (`No skipped key`).
  B sent Bob its keys; Bob's ordinary fetch then read Carol's link and pinned the berth's head, with no snapshot, and the berth's latest link was the same link as before.
  B's next publication read as usual.
- *An idle publisher:* B, holding Bob's key only from after Bob's last publication, couldn't read him.
  Bob published nothing and sent B his keys; B's ordinary fetch then pinned Bob's head, Bob's latest link was unchanged, and A still read Bob's chain.
- *An altered artifact* naming a different target is refused.

| Recovery | Changes what others read | Needs the reader to hold | Strands a reader without the helper's key |
|---|---|---|---|
| Resume snapshot | no, but the reader still has to read the latest link | a commit it shares with the helper | no |
| Refresh | yes: the berth's latest link and bundle | the refresher's key | yes (tested) |
| Message keys for one reader | no | the sender's current chain, and a current signed prekey | no: nothing shared changes |

In these runs, message keys did what a snapshot plus a refresh did, without touching the berth.
They don't help a reader that lacks the sender's current chain altogether, or links from the sender's earlier chains (but see the eighth round).

**Decisions (December 13, 2026).**
The owner accepted four of the reviewer's recommendations:
- A reader's request, not handing out a key, triggers any republication of a shared head.
- Public, signed prekey bundles are acceptable during R&D, served through the Hub; correlation across berths through the team ID and the membership graph are known limitations, and the metadata of the whole publication and redistribution protocol gets reviewed before production.
- Prekey bundles are written conditionally and compared by generation.
- A newcomer receives the team's retained shared history, including Core's, per `architecture.md`; admission sets no cutoff.

## Eighth round: resends that keep earlier access, and keys asked for (December 13, 2026)

A reviewer found two regressions in the seventh round's Manager fix, and a record the experiment had missed.

**A resend could make readable links unreadable.**
A resend is built from the sender's current position and overwrites the earlier distribution at the same path.
If the target hadn't collected the earlier one yet, it lost the links published in between: `No skipped key for iteration 2 (current iteration: 3)` in the reviewer's run.
The delivery record now also stores `first_iteration`, where the first distribution of that chain to that target started, and a resend carries the message keys the sender kept from there on.
The target gets exactly what the overwritten distribution gave it, no more.
A Manager micro test takes the reviewer's order (deliver, publish, the target rotates, resend, the target collects only the resend); without the carried keys it fails with `No skipped key for iteration 0`.
Device-local schema 22 adds the column; records from schema 21 are kept with `first_iteration` unknown, and a resend for them carries no earlier keys.
(The ninth round moves the start out of the delivery record.)

**The upgrade to schema 21 dropped pending identity joins.**
It reused an older step that drops the pending-join table on every upgrade.
That table last changed in version 20, so only older versions drop it now; a micro test upgrades a version 20 database with a pending join and keeps it.

**A device's own receiver record outlives a rotation.**
Whenever a device starts a chain, it also installs a receiver record for it, so it can read its own publications; a rotation leaves that record in place.
Whether it still holds the chain's start depends on what the device has read since.
After A published three times through the Hub, its receiver record had moved along with its sender record (both at iteration 12, with keys kept for 0–11), because the device reads its own uploads.
After B rotated in the test below, its old chain's receiver record was behind the iteration Bob needed, so B derived that key from the record's chain key.
Either way, the record can supply the chain's earlier iterations, unless something removes kept keys; this round tested only the derived case.
Deriving is capped (see below), so a long unread stretch of a rotated chain is out of reach.

**Message keys, asked for (`recovery_keys.py`).**
The reader now names the chain and the iterations its failed read lacked, and the device sends only those.
On its current chain the device sends nothing at or past its sender position, since nothing was encrypted there.
On an earlier chain it uses that chain's receiver record and derives at most 1000 iterations past it, since it no longer knows where the chain ended.
- *The two earlier cases* (the reviewer's order, and an idle publisher) recover as before, one requested key at a time.
- *A rotated chain:* B published while Bob was invited, then rotated its sender key; Bob asked B for the old chain's keys and read Alice's chain.
  Answering from the sender record alone sends nothing and fails.
- *One key asked for, one sent*, alongside a request for B's current position and beyond, which are refused.

The chain ID comes from the test: the Hub's error names only the iteration, though the reader would find the chain in the envelope it failed to read.
There is still no channel for the request.

**What the kept keys cover.**
The device keeps a key for every upload its Hub encrypted, and each publication encrypts several objects (A's chain moved 12 iterations over setup and three publications).
Some of those uploads never become part of the published history: a bundle and link whose latest-link write lost its race, for instance.
The device has no record of which iteration went to which object, so it can't tell those apart.
Asking for keys limits what a reader gets to what its reads needed, but nothing stops a reader from asking for an abandoned upload's iteration.
This round did not measure how many such iterations a chain accumulates.

**Errors the prekey experiment lumps together.**
`prekey_artifacts.py` treats every failed download as "nothing there" and every failed upload as a lost race.
That shows the intended behavior under concurrency, but not a provider outage, a failed authentication, or an upload whose outcome is unknown.
A Hub version has to tell those apart.

| Missing | Recovery |
|---|---|
| Joining the team | Invitation snapshot |
| Earlier iterations of a chain the reader holds, current or rotated | Message keys, asked for |
| The sender's chain altogether | An authenticated distribution first |
| History objects, or the publisher is gone while a sibling holds the Git history | Resume snapshot |
| The latest link or bundle, with no device able to give its keys | Explicit repair of the publication (refresh is a research fallback) |

## Ninth round: a start that outlives a lost record, and checks before Core changes (December 16, 2026)

A reviewer found that the eighth round's fix still failed in three orders, all with `No skipped key for iteration 0 (current iteration: 1)`.

**A resend lost earlier access if the first delivery was never recorded.**
The Hub uploads a distribution and only then records the delivery, so a Hub that stops in between, or an upload reported as failed that did reach storage, leaves a distribution in the berth and no record of where it started.
The start now has a table of its own (`redistribution_start`), written by the Manager when it builds the first distribution to a target, before anything is uploaded; a retry or a resend reads it back.
The delivery record again means only that an upload succeeded.
The resend micro test now runs twice: once as before, and once with the first delivery never recorded; recording no start makes both fail.
Device-local schema 23 moves schema 22's known starts into the new table and drops the column.

Two orders still fail, and stay that way:
- *A database upgraded from schema 20:* its delivery records are dropped, so each sender key is sent again from the chain's current position.
- *A database upgraded from schema 21, whose target then rotates:* its records are kept, but where they started is unknown.

Both affect only research workspaces that already existed; message keys (`recovery_keys.py`) can recover a reader by hand.

**A malformed distribution could change Core and then be refused.**
The receiver checked the carried message keys after accepting a device introduction, which writes Constitution events to Core, and assumed the keys arrived as an object; a list raised `AttributeError`, which the Manager's receive path doesn't catch.
Everything decrypted is now checked before the introduction: the contents, the carried keys (an object, digit-string iterations below the distribution's own, 32-byte keys), and the Constitution events (a list of strings).
Micro tests send Alice a correctly signed introduction with each kind of malformed contents; each is refused with Alice's Core unchanged, and each fails against the eighth round's code.
The distribution's own fields still went unchecked; see the tenth round.

**Two answers to one reader overwrote each other.**
A recovery artifact's path named only the reader and the sender, so a second answer replaced a first the reader hadn't collected.
Each request now carries an ID the reader chooses, and the path, the signed body and the associated data include it.
B answered two of Bob's requests before Bob collected either, and Bob got both keys; with the ID left out of the path, collecting the first finds the second and is refused.

**A sender that rotates before the reader collects strands the old chain.**
B delivered its sender key to Bob, then rotated and delivered the new chain to the same path before Bob collected the first.
Bob's fetch of Alice's chain needed B's old chain and failed (`PeerSenderKeyUnavailableError`); Bob held neither chain, because the Manager takes a waiting distribution only if it is for the chain the read needs.
Message keys can't help: there is no chain to add them to.
So this case needs the old chain itself: a distribution of it, from the receiver record B keeps, or a resume snapshot.

## Tenth round: checking the distribution, and overlapping writers (December 16, 2026)

A reviewer found one more way for malformed contents to change Core, and two orders in which overlapping work loses something.

**The distribution's own fields weren't checked.**
Correctly signed introductions whose distribution had iteration -1, 1.5 or 2⁶³, a one-byte signing public key, or an empty chain key all changed Alice's Core.
The iteration 2⁶³ then failed when SQLite stored the receiver record; the others installed a record that couldn't decrypt anything, and a later valid distribution of the same chain leaves an installed record alone.
NoteToSelf's `deserialize_distribution_message` now refuses a distribution unless its iteration is an integer from 0 to 2⁶³ − 1 and its chain ID, chain key and signing public key are 32 bytes each.
It serves all three places that read a distribution from another device: device introductions, the authorizer's distribution, and an invitation token's inviter key.
The reviewer's five cases are in the malformed-introduction micro tests; each fails without the check.

**An overlapping reconciliation could record a later start.**
The Manager read the sender's position, then recorded it as the start only if no start was recorded yet.
If a second reconciliation read the position after Alice published, and recorded its start first, the first one's distribution started earlier than the recorded start, and a resend dropped the keys in between.
The Manager now keeps the earlier of the two.
The resend micro test gained a third case that records the later start first; without the fix it fails with `No skipped key for iteration 0 (current iteration: 1)`.
Like the reviewer, the test forces this order; neither of us has seen today's single Hub watcher produce it.

**Two collections could lose a key.**
Collecting recovery keys read the receiver record, added keys, and saved the whole record.
A collection that ran start to finish between another's read and its save was overwritten, though both reported success.
Collection now reads, merges and saves in one write transaction.
A new test starts the second collection when the first is about to save; without the transaction Bob ends with one of the two keys.
The Hub's ordinary read (`decrypt_group_payload`) still loaded, advanced and saved the record in separate steps, so a read that loaded before a collection could save over it; see the eleventh round.

## Eleventh round: one transaction for every receiver update, and checked imports (December 16, 2026)

A reviewer found the tenth round's remaining race in the running code, and a second path around the distribution checks.

**A Hub read could discard a recovered key.**
Against MinIO, with the Hub's own `decrypt_group_payload`, the reviewer had Bob collect a recovery answer while a read was between loading his receiver record and saving it; the read saved its earlier copy and the recovered key disappeared.
NoteToSelf now has one way to change a stored receiver chain, `update_peer_sender_key`: it loads, changes and saves the record inside one `BEGIN IMMEDIATE` transaction, and saves nothing if the change raises.
The Hub's read and the experiment's collection both use it, so neither can save over the other; the same should hold for two Hub reads of one chain, which no test covers.
A Hub micro test has a recovery arrive in the middle of a read; afterwards Bob can still read the message whose key was recovered.
Without the transaction that test fails with `No skipped key for iteration 0 (current iteration: 2)`, and the experiment's two-collection test loses a key again.

**Imported receiver records weren't checked.**
A linked device's bootstrap brings the authorizer's distribution and its receiver records, and installs a record in preference to the distribution of the same chain.
The records went through the old, unchecked deserializer, so a malformed record defeated the distribution's checks; and both were read only after the bootstrap had written the Core clone and the authority anchor.
`deserialize_sender_key_record` now applies the distribution's field checks, and checks the kept message keys: digit-string iterations below the record's own, and 32-byte keys.
The bootstrap checks the distribution and every record before it writes anything.
A micro test has A add a record for its own chain with a one-byte kept key; B refuses the bootstrap with no clone, origin, anchor or receiver record written.
It fails both with the old order (the clone exists) and without the kept-key check (nothing is refused).

**Overlapping distribution builders can't happen inside one Hub.**
The reviewer forced an order in which two reconciliations each built a distribution and the less useful one was uploaded last.
In the Hub, the watcher is the only thing that uploads distributions, and every watcher pass holds `watcher_lock`, so two passes never interleave.
The Manager's other builders, teammate removal and `Manager.reconcile_runtime_state`, return artifacts that nothing uploads; the watcher builds and delivers them again on its next pass.
The order needs two Hubs running on one installation, or a second uploader; nothing here checks whether two Hubs can run on one installation.
No safeguard was built.

## Open questions

- Deterministic app and berth IDs, and keeping both endorsements, are the reviewer's decisions; both are Manager schema changes this round did not make.
- Should a revocation and a finalization made concurrently by one member's devices end `finalized`, or go to the person?
- How does a reader ask for a resume snapshot, and how does it learn one is waiting?
  The tests pass the offered commits and call the publisher directly.
- Is a refresh still needed once readers can be sent message keys, and if so, how does a reader ask for it?
- How does a reader ask for message keys, and from which device, when the device that published the link it can't read is offline?
- Should a device send keys for iterations it can't tie to a published object?
- How does a reader get a sender's earlier chain once a newer chain's distribution has replaced it?
  A reviewer suggests giving each chain its own distribution path, so a newer chain no longer replaces an older one.
- Can two Hubs run on one installation? If so, two watchers can build distributions for one target at once, and the less useful one can arrive last.
- What should a linked device's bootstrap do when an imported receiver record and the authorizer's distribution describe the same chain differently?
  It installs the record and ignores the distribution without comparing them, so a record with another chain key, signing key or later iteration wins silently.
  The same holds for two imported records of one chain, and for a record of a chain the device already holds: the first installed is kept.
  Both are now checked for well-formed fields, but nothing checks that they agree.
- A Hub endpoint for prekey bundles, and whether they should also stay in Core.
- Should the token, or something it carries, be signed, so the snapshot digest doesn't depend on the channel?

## Not tested

- A running Hub's watcher delivering sender keys between the devices or to Bob; the tests do its work by hand, now recording deliveries as the Hub does.
- Message keys for a rotated chain whose receiver record the device had already read past.
- Whether a teammate who isn't Alice or Bob hits the same unreadable link in their own chain.
- A resume snapshot containing a commit signed by a team device of someone other than Alice.
  The verifier accepts any team device, as it does for every teammate chain; nothing checks that the commits are Alice's.
- A resume snapshot whose base Bob doesn't hold.
- A reader whose shared history with the publisher lies more than 64 commits back.
- A reader that already holds generation 2 meeting generation 1 again; a reviewer saw the downgrade refused.
- A refresh while a reader is halfway through fetching the replaced link.
- Parked or observation refs that name a replaced link, in any later step.
- How large a snapshot gets for a team with a long Core history.
- Any provider other than MinIO.
- Two devices endorsing *different* acceptances of one proposal.
- Concurrent activation followed by independent storage allocation, which needs deterministic IDs first.
- Signatures on individual records the sibling authored; the member check covers the commits, not the rows inside them.
  This must be done before the merge moves into the Manager.
- A live `core.db` whose bytes differ from HEAD while its rows match, at step 1.
  Step 1 compares rows, but every run passes with a byte comparison too.
