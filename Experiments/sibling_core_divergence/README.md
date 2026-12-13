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

## Open questions

- Deterministic app and berth IDs, and keeping both endorsements, are the reviewer's decisions; both are Manager schema changes this round did not make.
- Should a revocation and a finalization made concurrently by one member's devices end `finalized`, or go to the person?
- How should an invitee get the sender keys of every device that published to the inviter's chain?
  The invitation could carry them all, or the invitee could read only from links the inviting device published.

## Not tested

- A running Hub's watcher delivering sender keys between the devices.
- Any provider other than MinIO.
- Two devices endorsing *different* acceptances of one proposal.
- Concurrent activation followed by independent storage allocation, which needs deterministic IDs first.
- Signatures on individual records the sibling authored; the member check covers the commits, not the rows inside them.
  This must be done before the merge moves into the Manager.
- A live `core.db` whose bytes differ from HEAD while its rows match, at step 1.
  Step 1 compares rows, but every run passes with a byte comparison too.
