# Small Sea Collective Files - Spec

## Purpose

A decentralized shared folder app built on Small Sea. Each shared folder
(a **niche**) belongs to a Small Sea team. Teammates of the team can
independently publish changes to a niche and pull changes from teammates,
without any central file-sync service.

Conceptually similar to Dropbox or Nextcloud Files, but the storage and
sync infrastructure is whatever each user already has through Small Sea
(their hub, their cloud remotes).

---

## Concepts

### Niche

A niche is a shared file tree scoped to a team. It is backed by a git
repository; Cod Sync carries it between participants via bundle chains.

### Niche registry

The set of niches that exist for a team is shared state. It is stored as
an SQLite database committed into a git repository and carried by its own
Cod Sync chain, one per team. Any team teammate can add a niche to the
registry; all teammates see it on their next pull.

Using git to carry an SQLite file means the merge story for the registry
is the same as for niche content: concurrent additions by different
participants converge automatically as long as the binary SQLite file
doesn't produce unresolvable conflicts. (Open question: whether to store
the registry as SQLite binary, as SQL text files git can diff/merge, or
to derive a local SQLite from a text-based canonical form.)

### Checkout

A checkout is a link between a niche and a directory on the local
filesystem where the user actually reads and writes files. The git metadata
lives inside the Files root (via `--separate-git-dir`); the checkout directory
contains only the user's files.

Checkouts are **purely local state** — they are not shared with teammates.
**Each niche has at most one checkout on a given device.** A niche is either
not materialized locally (no checkout), or it is materialized at exactly one
path. To move a checkout to a different path, remove the existing one and
attach a new one.

**Merge operations require a clean checkout.** Before integrating changes
from a teammate (`merge_niche`, `pull_niche` when a checkout is attached),
the checkout must have no uncommitted tracked changes and no untracked files.
The user must publish or discard all local changes first. Untracked files are
treated the same as tracked changes — the rule is simply "the folder must be
clean", with no tracked/untracked distinction exposed to the user.

### Niche residency

A niche can be in one of three **residency modes** on a given device:

| Mode | Condition |
|------|-----------|
| **Remote only** | No niche git dir exists locally. The niche is known via the registry but has never been fetched. |
| **Cached** | The niche git dir exists locally — possibly with fetched peer refs or committed history — but no checkout is registered. |
| **Checked out** | The niche git dir exists locally and a checkout is registered in `checkouts.db`. |

Residency is about local materialization, not sync freshness. A niche can be
cached or checked out and still be behind a teammate.

Stale checkout registrations (registered path no longer exists on disk) are
reported as `StaleCheckoutError` and are not a distinct residency mode.

**State transitions:**

- *Remote only → Cached*: `create_niche`, `fetch_niche`, `pull_niche` (which
  creates the git dir before checking for a checkout).
- *Cached → Checked out*: `add_checkout`.
- *Checked out → Cached*: `remove_checkout`.
- *Checked out → Checked out*: `publish`, `push_niche`, `merge_niche`,
  `pull_niche`.
- *Cached → Cached*: repeated `fetch_niche` or other sync activity that
  updates refs without attaching a checkout.

No automatic transition back to *Remote only* exists; a local deletion flow
has not been implemented.

### Files Root

The Files root is the local storage root for all Small Sea Files data on a
device (or a user account on a device). It holds:
- The niche registry git repo per team (shared via Cod Sync)
- One git repo per niche (each shared via its own Cod Sync chain)
- Local checkout registrations

The Files root is scoped first to a **participant** — the Small Sea identity used
on this device.
One participant per local user account is the overwhelming common case, but
the storage layout preserves a participant layer so that switching
participants (or having multiple) remains possible without a re-architecture.

Within a participant, session-backed Files state is scoped by an opaque Files
`berth_id`.
That `berth_id` is sourced from Hub `/session/info["berth_id"]`, where the Hub
and Manager still use berth language because they model app/team bindings.
Friendly names such as `team_name` remain display and selection labels.
They are not local materialization coordinates once Files has a Hub session.

---

## Shared state (Cod Sync chains)

```
team "Photos"
  ├── niche-registry chain     ← which niches exist; each niche's metadata
  ├── niche "holiday-2025" chain
  ├── niche "receipts" chain
  └── ...
```

Each chain is an independent Cod Sync bundle sequence. Participants push
their local git repo to their cloud remote; teammates pull from it and
merge. The niche registry chain is merged the same way as niche content —
git handles convergence.

---

## Local storage layout

The Files root is expected to live in the platform-appropriate user data
directory (e.g. `~/Library/Application Support/SmallSea/Files` on
macOS, `%APPDATA%\SmallSea\Files` on Windows).

```
{files_root}/
  participants/
    {participant_hex}/
      checkouts.db            ← purely local: checkout path registrations
      teams/
        {berth_id}/
          metadata.json       ← local display metadata for this team
          registry/
            git/              ← niche registry bare git repo (shared)
            checkout/         ← local registry working tree
          niches/
            {niche_name}/
              git/            ← niche bare git repo (shared)
```

The absence of a `checkout/` directory under `niches/{niche_name}/` is
intentional.
Niche user files live in the user-selected checkout directory recorded in
`checkouts.db`.

### checkouts.db schema

```sql
CREATE TABLE schema_version (
    version INTEGER NOT NULL
);
CREATE TABLE checkout (
    id            BLOB PRIMARY KEY,   -- UUIDv7
    team_id       TEXT NOT NULL,
    niche_name    TEXT NOT NULL,
    checkout_path TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    UNIQUE (team_id, niche_name)      -- at most one checkout per niche
);
CREATE TABLE peer_sync (
    team_id          TEXT NOT NULL,
    repo_kind        TEXT NOT NULL,
    niche_name       TEXT NOT NULL,
    teammate_id        TEXT NOT NULL,
    last_fetched_sha TEXT,
    last_merged_sha  TEXT,
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (team_id, repo_kind, niche_name, teammate_id)
);
CREATE TABLE peer_signal_watermark (
    team_id    TEXT NOT NULL,
    teammate_id  TEXT NOT NULL,
    count      INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (team_id, teammate_id)
);
CREATE TABLE last_upload (              -- niche_name is '' for the registry
    berth_id       TEXT NOT NULL,
    niche_name     TEXT NOT NULL,
    head           TEXT NOT NULL,
    link_uid       TEXT,                -- the link this device stored
    readers_marker TEXT,                -- from our last upload of full history
    PRIMARY KEY (berth_id, niche_name)
);
```

The `schema_version` table holds a single row. On version mismatch the
entire database is recreated from scratch (it is device-local and
reconstructable). No migration SQL is written.

Hub-backed cloud object keys are paths within the Hub-provided storage boundary
for the current session.
Files currently uses `registry/` for the registry chain and
`niches/{niche_name}/` for each niche chain.
Those keys intentionally omit both friendly `team_name` and opaque Files
`berth_id`; the Hub session supplies the storage boundary.

### When someone may be unable to open earlier uploads

A push normally uploads only what is new.
If someone has joined since the last push, or the sender key was replaced before a teammate collected it, they can't open the earlier uploads that it builds on.
The Hub's [readers marker](../small-sea-hub/spec.md) changes in both cases, and Files keeps the marker under which it last uploaded each niche and the registry in full.

When the marker has changed, `push_via_hub` uploads the niche and the registry with their full history, even if neither has changed.
For unchanged work, Cod Sync checks that the current stored link is the one this device last wrote.
Another device can publish the very same Git commit under a different key.
Files leaves that publication alone, even if this device uploaded the folder in the past.
Older local records without a link ID cannot establish who wrote the current link.
Files then checks the other niches this device has pushed.
Files skips a niche with newer local commits because the user hasn't asked to push them.
When the user pushes that niche, Files sends its full history if the marker has changed.
Cod Sync checks the selected head again before publishing and uses that exact commit throughout the upload.
Files also skips a niche whose stored copy has to be merged first.
If a write loses its response, observing the attempted link in storage counts as a successful upload.

A full upload can be slow for a large team folder.
A reader still needs the sending device's key and signing authority.

---

## Operations

### Niche lifecycle

| Operation | Description |
|-----------|-------------|
| `create_niche` | Add a niche to the local registry repo and commit. Propagates to teammates on next push. |
| `list_niches` | Read the niche registry. Shows all niches the team has created, whether or not they are checked out locally. |

### Checkout management (local only)

| Operation | Description |
|-----------|-------------|
| `add_checkout` | Attach the single checkout of a niche to a local directory. Raises `DuplicateCheckoutError` if one already exists. |
| `remove_checkout` | Detach the checkout (does not delete files). |
| `get_checkout` | Return the checkout path or `None`. |

### Day-to-day

| Operation | Description |
|-----------|-------------|
| `publish` | Stage changes in a checkout and commit to the niche repo. |
| `status` | List uncommitted changes in a checkout. |
| `log` | Show recent commits for a niche. |

### Sync

| Operation | Description |
|-----------|-------------|
| `push_niche` | Publish a niche to a cloud store via Cod Sync. Returns the `PublishResult`; disposition `already_present` means the store already held this head or a descendant of it and nothing was uploaded. A publication that needs attention raises its typed Cod Sync error, and a divergent stored head is parked locally first. |
| `pull_niche` | Fetch from a cloud remote and merge into the local niche repo. Requires a clean checkout if one is attached; refreshes it after merge. |
| `fetch_niche` | Fetch from a peer and park the ref locally without merging. No checkout required. If the peer's storage offers an older version than the one already parked, the newer one stays, and the CLI and web page warn the user, even if a later step then fails. If it offers a version that split from the parked one, the fetch fails with `SplitVersionError`: the parked version stays, the other is kept under `refs/peers/<teammate>/split/`, and the error names both. If that upload reuses the ID of a different version already kept there, Files keeps the earlier one and the error says so. |
| `merge_niche` | Merge a previously parked peer ref. Requires a clean attached checkout. |
| `fetch_self` | Fetch this participant's own registry, then one named niche, and park both heads for `merge_self_niche`; CLI: `fetch --from-self`. Without a niche name, it fetches only the registry, and the CLI lists the names in it without merging. A listed niche may not have been uploaded yet. The two fetches are not atomic: if the niche fails, the registry head stays parked and the error says so. If the store has no registry head (push publishes the niche first, so an interrupted push can leave one), the niche is still fetched and the CLI reports the missing registry; if neither has a head, the fetch fails and parks nothing. A malformed registry chain is an error, not an absence. Publications are unsigned, so a parked head shows what the store held, not which device wrote it. |
| `merge_self_niche` | Merge every outstanding head Cod Sync parked from this participant's own niche chain, published by another of their devices. Purely local, and requires a clean attached checkout. With `refuse_conflicts`, a merge that would conflict, or that has several unrelated heads to combine, raises `MergeWouldConflictError` and changes nothing, so automatic sync can combine changes that do not overlap and leave the rest to a person. |
| `repair_niche` (target) | Append a forward restoration commit containing a selected earlier tree, then optionally replay chosen intervening work as new commits without resetting the shared branch. Files must describe what provenance, if any, supports the replay. |
| `push_registry` | Publish the niche registry to a cloud store. Returns the `PublishResult`, on the same terms as `push_niche`. |
| `pull_registry` | Pull the niche registry from a cloud remote and merge. |
| `merge_self_registry` | The registry counterpart of `merge_self_niche`. |
| `self_conflict_status` | Report the parked self-store heads a self merge would integrate now, read from the refs rather than from a publication result. |

### Automatic sync of one folder

`ssc-files watch TEAM NICHE` keeps one checkout in step with the same participant's other devices until Ctrl-C.
Starting it is the only way to opt in, and nothing is remembered after it stops.
It says which folder it will sync and what is waiting there before it exchanges anything.

- It commits an edit once the folder has been still for a second, even if storage is unavailable.
  Without the Hub it can't sign, so the edit stays in the folder until the Hub returns.
- It looks for changes from the participant's other devices when the Hub reports a push or a change in the team, and straight after each save.
  It applies or combines them only if the checkout is clean and Git finds no overlap.
- After a failure that only time may fix, such as unreachable storage, it tries again every `--retry` seconds.
  It never looks in the store on a schedule, so how soon it hears of a change depends on [how the Hub learns of pushes](../small-sea-hub/spec.md#learning-of-a-teammates-push-without-polling).
- It pushes only this folder and the registry.
  Other folders stay as they are, even if the readers marker has changed; their own next push uploads them in full.
- If the readers marker changes while the folder is unchanged, the device that last uploaded it uploads it again in full, once.
  The registry is handled the same way.
- After being stopped partway, it works out what remains from local history, its own upload records and the store.
  If Git still has a merge open, Files cannot tell who started it.
  Even a clean result may be waiting for a person's review.
- After its first upload, it warns the user not to shut the computer down while their other devices still need something from this one to use its uploads.
  It gives full instructions when the action changes and adds a short reminder to each later upload while the warning still applies.
  If team changes are pending, Files asks the user to review them in the Manager.
  Once the Hub reports no further dependency, the watcher waits for a successful exchange and checks for an open merge, unsaved changes and unsent commits before clearing the warning.
  `ssc-files push` checks once after pushing and gives the same initial warning.
- It never fetches or merges a teammate's publications.

It pauses, and keeps every version, in these cases.

| Case | What resumes it |
| --- | --- |
| Two devices edited the same lines. | A person runs `merge --from-self`, resolves the marked places and publishes. |
| A folder or registry merge is in progress. | A person reviews it and finishes or aborts it, using the commands the watcher prints. |
| Every saved file has disappeared and nothing has replaced them, as when a drive is disconnected. | The files return, or a person publishes the deletion. |
| The Hub can't verify an update. | The Hub gets the missing evidence, or the user decides about a removed teammate's commit. |

Files records an absolute path when someone attaches a checkout.
The watcher refuses an older relative path until the person registers the folder again.
It checks that the same directory is still attached after fetching and before applying changes.
It stops if the directory disappears, another directory replaces it or someone changes the attachment.

Only the watcher skips untracked editor scratch files such as `*.swp` and `.DS_Store`.
It saves changes to tracked files with those names and leaves Git's exclude file alone.

---

## Open questions / known gaps

- **Participant identity**: `participant_hex` is a required parameter
  throughout the current API. Given that one participant per device is the
  common case, a higher-level API might wrap a default participant so
  callers don't have to pass it every time. The low-level files functions
  should keep it explicit.

- **Joining a niche**: a new team teammate pulls the registry to discover which niches exist, then pulls each niche they want.
  No special "invitation" flow is needed at the files level.
  Team admission and cryptographic readability come from Core, while each participant's local integration mode determines whose Files publications enter their clone.

- **Conflict resolution**: `pull_niche` merges via git. Auto-merge works
  for non-overlapping changes. Conflicts raise an untyped exception today;
  a typed `MergeConflictError` is aspirational.

- **Incident repair and replay**: when local policy later stops accepting a teammate's changes, Files should be able to restore a selected clean tree in a new descendant commit and calculate the intervening changes that restoration overwrote.
  Clearly desirable changes can be replayed as new commits under user judgment.
  Files does not currently have cryptographic provenance that can reliably attribute Git changes to a teammate, so it must not present teammate-attributed, independent, or mixed classifications as proven facts.
  The old commits stay in the DAG, and any published repair manifest identifies the clean base, pre-repair head, replay sources, omissions, conflicts, and the provenance level supporting those descriptions.
  The generic manifest belongs to Cod Sync; Files owns path- and content-level replay UX.

- **Team membership validation**: nothing currently checks that the local participant has standing under the Manager/Hub membership extension for the relevant team.
  Cryptographic readability requires Cuttlefish integration (issue 0017), but it cannot create a centrally enforced team-membership boundary.
