# Sibling Core sync: design notes

Draft for the owner, December 12, 2026.
Recommendations are mine and are not decisions.

**Paused, December 18, 2026.**
The owner stopped work on sibling Core integration and sender-key recovery to return to Dropbox and Drive.
The experiment's [README](../../Experiments/sibling_core_divergence/README.md) records eleven rounds of findings and the open questions, including how a bootstrap should treat an imported receiver record that disagrees with the distribution of the same chain.

## Review, December 12, 2026

A reviewer agreed with most of this and changed four things; I agree with all four.

- **Decisions 1, 2, 3, 5 stand:** sibling authority with a narrower verifier for commits after the merge base; one table list that refuses unknown tables and columns; app and berth IDs derived from the team and a stable app identifier (not a display name), separately for apps and berths; merge commits, no rebase.
- **The Hub already stops a teammate's publication served from Alice's berth.**
  It decrypts an owner's publication only if the expected member's device published it (`_accept_publication` in the Hub's backend).
  So the case in section 1 is narrower: whether Alice's own device can publish a history that carries another member's commits, so that unsigned decisions in them are adopted as Alice's.
- **Keep both endorsements (replaces decision 4).**
  Quorum already counts distinct members (`_count_valid_endorsements`), so the UNIQUE constraint isn't needed for counting.
  An endorsement commits to one acceptance through `subject_digest`, so two devices may have endorsed different acceptances, and dropping one could lose evidence.
  Related: `_load_acceptance_row` takes whichever acceptance `fetchone()` returns, and `_admission_status` ranks a finalization above a revocation; whether that is right when one device revokes while its sibling finalizes is open.
- **A fast-forward gets the same checks as a merge,** and uncommitted rows in the live `core.db` count as local changes.
- **Fetching before a write is an optimization (replaces decision 6).**
  The merge must be correct without it; refresh when a team opens, a notification arrives, or the person syncs.
- **`berth_role` seeds** are member decisions for now; signing them waits for the spine cutover.

Identical berth IDs don't make storage allocations or roles identical; those keep their own conflict rules.

## Decisions, December 13, 2026

Later experiment rounds (see the experiment's README) raised four more questions; the owner accepted a reviewer's answers:

- A reader's request, not handing out a sender key, triggers any republication of a shared head.
- Public, signed prekey bundles are acceptable during R&D, served through the Hub; cross-berth correlation through the team ID is a known limitation, to review with the whole protocol's metadata before production.
- Prekey bundles are written conditionally and compared by generation.
- A newcomer receives the team's retained shared history, including Core's (`architecture.md`: "Joining grants access to whatever the team currently shares").
- A resend of a sender key carries the message keys from where the first distribution to that target started, so the target loses nothing the overwritten one gave it and gains nothing more.

## The problem

Each member has one Core berth per team, and every one of the member's devices publishes to it.
So the berth is one Cod Sync chain with several writers, like NoteToSelf.
[sibling_core_divergence](../../Experiments/sibling_core_divergence/README.md) showed what happens when two of Alice's devices both write:
the device that publishes second is refused (`integration_required`), and nothing it can do gets it publishing again.
Integration (`integrate_core_events`) copies some rows into its live `core.db` and makes a one-parent commit, so the sibling's head never becomes an ancestor of `main`.

Three questions, in the reviewer's order:

1. What may a device adopt from its sibling's publication?
2. What makes a merge of two `core.db` states complete?
3. How does Git record the result?

## What already exists

- **Teammate integration** (`provisioning.integrate_core_events`) unions signed Constitution events, storage announcements, and newer verified prekey bundles.
  It is written for teammates, and it treats a sibling's head the same way.
- **The fetch-time check.**
  `push_team` passes `core_history_verifier`, so Cod Sync verifies a sibling's head before parking it.
  The verifier accepts any device key of any team member, plus an anchor-signed root commit.
  It does not ask whether the signer is one of *this member's* devices.
- **NoteToSelf** solves the same shape of problem (`note_to_self_sync.py`):
  a three-way row merge (`splice_merge.reconcile_deltas`, with the merge base as base) applied to the live database in one SQLite transaction,
  then a fast-forward or a two-parent commit captured from the live file.
  It refuses with typed conflicts instead of picking a winner.
- **The spine cutover (#303)** will replace the Constitution tables.
  Today each device's `spine_object` rows stay on that device.
  Once spine objects are shared, the spine's own view handles splits between Alice's two devices; this design only has to carry the objects.
- **Related open issues:** #135 (rebase or merge for unpublished local changes), #196 (devices that lose the head race), #191's follow-ups.
  The decision drafts in `.IN_PROGRESS/issue-226-core-integration/` classify every Core table for *teammate* integration; I reuse their inventory here.

## 1. What a device may adopt from its sibling

A sibling is not a teammate.
It speaks for the same member, under the same authority, in the same berth.
Anything Alice may do on device A, she may do on device B, so B's own acts are Alice's acts.
But B's `core.db` also holds things B received from teammates: Bob's events, Carol's announcements, Dana's prekey bundle.
B being Alice's device makes none of those more trustworthy.

**Proposed rule:** a sibling's publication carries the member's own acts on the member's authority, and carries everything else as evidence that gets the checks a teammate's chain would get.

Concretely, a device adopts a sibling head only if:

- **Every commit after the merge base is signed by a device of this member.**
  Today's verifier accepts any team member's device.
  That is enough for teammate chains, but not for this rule:
  a store that served a copy of Bob's real Core chain from Alice's berth would pass, and Bob's rows would be adopted as Alice's own.
  (From reading the verifier; not run. Bob's chain starts from the team's anchor-signed history, so the root check would pass too.)
  This needs a narrower verifier for `self_publication` sources, built from the same certificates.
- **Rows the member authored are checked as the member's.**
  Signed records whose author is this member (proposals, endorsements, finalizations, mode changes, delegations, announcements) must verify against a device of this member.
  Unsigned member decisions (settings, revocations, app activations) have no signature to check; the commit signature is their only authentication, which is why the first bullet matters.
- **Everything else goes through teammate checks:** events through `store_and_project`, prekey bundles through `_merge_device_prekey_bundle`, and announcements stored unchecked, as today, because route selection checks them.

Open: what happens to a sibling whose key is later removed.
The spine has no single-device removal yet (#303 "Later"), so I'd defer this.

## 2. What a complete merge covers

`integrate_core_events` picks tables one at a time, and the experiment found one it misses: invitations, which are `admission_proposal` rows.
In fact none of the four admission tables move.
A table that no rule mentions should not be dropped silently.

**Proposed rule:** one list names every Core table and its merge class.
A source whose database has a table not on the list, or a column the list doesn't expect, is refused.
That turns "we forgot a table" into a visible refusal instead of quiet data loss on one device.

The classes, using the three-way merge NoteToSelf already uses (base = the merge base):

| Class | Tables today | Sibling merge rule |
|---|---|---|
| Signed, append-only | `spine_object`, `constitution_event`, `key_certificate`, `admission_proposal`, `admission_acceptance`, `endorsement`, `finalization`, `integration_mode_change`, `workhorse_delegation`, `teammate_berth_storage_announcement` | Union by ID. Same ID with different bytes refuses the source. |
| Derived from signed rows | `teammate` (existence), `team_device`, `berth_role` | Recompute after the union; never copy. |
| Signed, newest wins | `device_prekey_bundle` | As today: newer and verified. |
| Member's unsigned decisions | `team_setting`, `admission_revocation`, `teammate.display_name` | Three-way: take the side that changed; pause if both changed differently. Revocation is a union, since either device revoking means Alice revoked. |
| Activations with random IDs | `app`, `team_app_berth` | Pause if both sides activated the same app name (below). |
| Pending or unused | `constitution_event_pending`, `invitation` | Ignore. Nothing writes `invitation`. |

Three cases need a decision.

- **Concurrent app activation.**
  `_ensure_team_app_activation` makes a fresh `uuid7` for the app and its berth.
  If A and B each activate Files before syncing, the merge holds two berths for one app, and NoteToSelf allocations name one or the other.
  Options:
  (a) pause and ask the person to pick one, like the berth source pause;
  (b) derive the IDs from the app name and team, so both devices make the same row (the issue-226 inventory's recommendation).
  I lean to (b): it removes the case rather than handling it, and the inventory had already recommended it for teammates.
- **Two endorsements by one member.**
  `endorsement` is UNIQUE on (proposal, member), so A's and B's endorsements of the same proposal can't both be stored.
  They count once either way.
  Options: keep the one with the lower record ID, or pause.
  I lean to keeping one: it doesn't change any decision, and the other stays in B's published history.
- **`berth_role` seeds.**
  The inventory found initial `berth_role` rows with no signed record behind them, so "recompute" would lose them.
  Either sign the seed (the inventory's recommendation) or treat `berth_role` as a member decision for now.

Because the spine cutover will delete or replace several of these tables, the list should be short-lived code next to the schema.
The classes are what should outlast it.

## 3. How Git records the result

Three ways to join A's local history with B's published head:

- **Fast-forward**, when `main` is an ancestor of the sibling's head: move `main` and replace the live rows with the sibling's.
  This is missing today, and it is what a device that only reads should do.
- **Merge commit**, when the histories diverged: two parents, signed by this device, tree captured from the live database after the row merge (as NoteToSelf's `_record_merge` does).
  The parked head becomes an ancestor of `main`, so `contained_in_main` turns true and the next push goes forward.
- **Rebase** (#135): replay the local changes on the sibling's head as new one-parent commits, discarding the unpublished local commits.

**I recommend merge, not rebase, for Core.**
#135 argues that unpublished commits are safe to rewrite because nobody has seen them.
For Core that is false: signed admission records and mode changes put the local Core head into `anchor_commit` when they are created (`_team_head_commit`), whether or not that head has been published.
Rebasing would leave signed records naming commits that no longer exist.
A merge keeps every commit, and NoteToSelf already shows how to record it.

**Fetch before writing.**
The take-turns run diverged because A changed Core without first looking at its berth.
A fast-forward helps only a device that fetches before it writes.
Today a device reads its own Core berth only when a push is refused.
Checking the berth's head before a Core write is cheap (one `latest-link` read), and it removes the common case; it can't remove the race.
Whether a write should wait for that read when the device is offline is a question for the Manager's UX, and I'd say no: write locally, merge later.

**When a merge pauses.**
If the row merge reports a conflict (two different quorum changes, say), the device keeps its local state and its parked source, stops publishing Core, and shows the person both values.
That matches the berth source pause: one device of one person stays paused until they choose.
Teammates don't see this device's new Core changes in the meantime; nothing else is blocked.

## Not proposed: one chain per device

#196 raises the alternative: each device publishes its own Core chain, and readers merge them.
That removes the head race for siblings, but:

- teammates would read and merge every device's chain of every member;
- every device would need its own storage allocation per team (a Drive folder each), multiplying the setup that the Drive work just made reliable;
- siblings would still need to merge each other's chains to show one consistent view to their person.

So it moves the merge rather than avoiding it.
I'd keep one berth per member unless merges prove painful in practice.

## Decisions for the owner

1. Adopt the rule in section 1: the member's own acts on the member's authority, everything else as evidence, and a verifier that requires this member's devices for `self_publication` sources.
2. One table list with a merge class each, refusing unknown tables.
3. App and berth IDs derived from the app name, or a pause on concurrent activation.
4. Two endorsements by one member: keep one, or pause.
5. Merge commits, not rebase, for Core.
6. A Core berth read before Core writes, when online.

## A next experiment, if these hold

Extend `sibling_core_divergence` so both of its runs end with both devices publishing again:
a fast-forward for a device that hasn't written, and a two-parent merge of the signed tables for one that has.
Then add the two hazards that need decisions: concurrent app activation and two endorsements of one proposal.
This would be research code in the experiment, not the Manager's integration path, until the classes above are settled.
