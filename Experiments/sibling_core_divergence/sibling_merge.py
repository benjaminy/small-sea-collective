"""Research code: join a sibling device's published Core history with this device's.

Not the Manager's integration path. It follows the design in
Experiments/sibling_core_divergence/design.md so the experiment can test that
design before any of it moves into the Manager.

The steps:

1. Commit the live core.db if its rows differ from HEAD's, so they count as
   local work. Rows, not bytes: a database can hold exactly HEAD's rows in
   different bytes.
2. Require every commit the sibling added after the merge base to be signed by
   a device of this member. The fetch-time verifier only asks for some team
   member's device.
3. Merge rows three ways (base = merge base), table by table, under one
   SQLite transaction. A table with no rule refuses the merge.
4. Record a fast-forward when this device had nothing new, and otherwise a
   two-parent merge commit signed by this device. A fast-forward also replaces
   the live file with the sibling's bytes, once the merged rows are known to
   equal the sibling's. The Manager's push commits core.db whenever its bytes
   differ from HEAD, so without this an idle device would publish a commit
   with no change in it.
"""

import contextlib
import os
import pathlib
import sqlite3
import tempfile

from cod_sync.protocol import MAIN_REF
from cod_sync.repo import Repo
from cod_sync.verify import SignatureEvidenceKind, SshCommitVerifier
from small_sea_manager import provisioning
from small_sea_manager.constitution_projection import store_and_project
from small_sea_manager.git_signing import core_signed_repo
from small_sea_manager.git_verification import _ssh_key
from small_sea_manager.note_to_self_sync import live_differs_from_head
from splice_merge.core import apply_delta, compute_delta, reconcile_deltas, sqlite_to_json
from wrasse_trust.events import decode_event
from wrasse_trust.keys import key_id_from_public

# Signed records: a sibling may only add them, and the same ID must hold the same bytes.
SIGNED = "signed"
# Rows this device builds from Constitution events; rebuilt here, never copied.
DERIVED = "derived"
# The member's own unsigned decisions: take whichever side changed; both changing differently is a conflict.
DECISION = "decision"
# One special rule each.
EVENTS, PREKEYS, IGNORED = "events", "prekeys", "ignored"

TABLE_CLASS = {
    "admission_proposal": SIGNED,
    "admission_acceptance": SIGNED,
    "endorsement": SIGNED,
    "finalization": SIGNED,
    "spine_object": SIGNED,
    "teammate_berth_storage_announcement": SIGNED,
    "constitution_event": EVENTS,
    "key_certificate": DERIVED,
    "team_device": DERIVED,
    "integration_mode_change": DERIVED,
    "workhorse_delegation": DERIVED,
    "device_prekey_bundle": PREKEYS,
    "teammate": DECISION,
    "team_setting": DECISION,
    "admission_revocation": DECISION,
    "berth_role": DECISION,
    "app": DECISION,
    "team_app_berth": DECISION,
    "constitution_event_pending": IGNORED,
    "invitation": IGNORED,  # nothing writes it
}


class SiblingMergeRefused(Exception):
    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def merge_sibling_head(root_dir, participant_hex, team_name, source_sha) -> str:
    """Join source_sha into this device's main. Returns how: "already_contained", "fast_forward" or "merged".

    Raises SiblingMergeRefused. A refusal leaves the sibling's rows out of the
    live database and main short of the sibling's head; but step 1 may already
    have committed this device's own uncommitted rows.
    """
    root_dir = pathlib.Path(root_dir)
    sync_dir = provisioning._team_sync_dir(root_dir, participant_hex, team_name)
    repo = core_signed_repo(root_dir, participant_hex, team_name, Repo(sync_dir / ".git", sync_dir))

    live_path = sync_dir / "core.db"
    with contextlib.closing(sqlite3.connect(live_path)) as live:
        has_local_rows = live_differs_from_head(repo, live)
    if has_local_rows:
        repo.stage(["core.db"])
        repo.commit("Update team Core")
    local_head = repo.head()
    if repo.is_ancestor(source_sha, local_head):
        return "already_contained"
    base = repo.merge_base(local_head, source_sha)
    if base is None:
        raise SiblingMergeRefused("no_common_history")

    team_id, member_id = provisioning._team_row(root_dir, participant_hex, team_name)
    _require_member_signatures(root_dir, participant_hex, team_id, member_id, live_path, repo, base, source_sha)

    with tempfile.TemporaryDirectory(prefix="sibling-merge-") as work:
        work = pathlib.Path(work)
        repo.blob_at(base, "core.db", work / "base.db")
        repo.blob_at(source_sha, "core.db", work / "source.db")
        base_json = sqlite_to_json(str(work / "base.db"))
        source_json = sqlite_to_json(str(work / "source.db"))
        with sqlite3.connect(f"file:{work / 'source.db'}?mode=ro", uri=True) as source:
            source_shape = _shape(source)
            source_events = [decode_event(r[0]) for r in source.execute("SELECT encoded FROM constitution_event")]
        fast_forward = repo.is_ancestor(local_head, source_sha)
        _merge_rows(root_dir, participant_hex, team_id, live_path, base_json, source_json, source_shape,
                    source_events, fast_forward)

        if fast_forward:
            # The merge checked that the live rows equal the sibling's, so
            # its bytes may replace them.
            os.replace(work / "source.db", live_path)
            repo.read_tree(source_sha)
            repo.advance_ref(MAIN_REF, source_sha)
            return "fast_forward"
    repo.stage(["core.db"])
    tree = repo.write_tree()
    commit = repo.commit_tree(tree, [local_head, source_sha], "Merge Core history from a sibling device")
    repo.advance_ref(MAIN_REF, commit)
    return "merged"


def _require_member_signatures(root_dir, participant_hex, team_id, member_id, live_path, repo, base, source_sha):
    """Every commit in base..source must be signed by one of this member's devices."""
    engine = provisioning._sqlite_engine(live_path)
    try:
        with engine.begin() as conn:
            trusted = provisioning._anchored_trusted_keys(conn, root_dir, participant_hex, team_id)
    finally:
        engine.dispose()
    member_keys = trusted.get(member_id, frozenset())
    if not member_keys:
        raise SiblingMergeRefused("no_member_keys")
    evidence = SshCommitVerifier(_ssh_key(k) for k in member_keys).signature_evidence(repo, source_sha)
    added = repo._run(["rev-list", f"{base}..{source_sha}"]).stdout.split()
    for commit in added:
        if evidence[commit].kind is not SignatureEvidenceKind.KNOWN_KEY:
            raise SiblingMergeRefused("not_this_members_device", commit)


def _shape(conn):
    """{table: [(column, type, pk position)]} for every table."""
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    return {n: [(c[1], c[2], c[5]) for c in conn.execute(f"PRAGMA table_info('{n}')")] for n in names}


def _merge_rows(root_dir, participant_hex, team_id, live_path, base_json, source_json, source_shape,
                source_events, fast_forward):
    engine = provisioning._sqlite_engine(live_path)
    try:
        with engine.connect() as conn:
            raw = conn.connection.driver_connection
            conn.exec_driver_sql("PRAGMA foreign_keys = OFF")
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                live_shape = _shape(raw)
                unknown = sorted((set(live_shape) | set(source_shape)) - set(TABLE_CLASS))
                if unknown:
                    raise SiblingMergeRefused("unknown_table", ", ".join(unknown))
                if source_shape != live_shape:
                    raise SiblingMergeRefused("schema_differs")
                live_json = sqlite_to_json(raw)

                ours = compute_delta(base_json, live_json)
                theirs = compute_delta(base_json, source_json)
                for table, ops in theirs.items():
                    if TABLE_CLASS[table] == SIGNED and (ops["updates"] or ops["deletes"]):
                        raise SiblingMergeRefused("signed_row_rewritten", table)
                rowwise = {t: ops for t, ops in theirs.items() if TABLE_CLASS[t] in (SIGNED, DECISION)}
                cleaned, conflicts = reconcile_deltas(ours, rowwise)
                if conflicts:
                    raise SiblingMergeRefused(
                        "conflict", "; ".join(f"{c.table}:{c.kind}" for c in conflicts))
                try:
                    apply_delta(raw, cleaned)
                except sqlite3.IntegrityError as exn:
                    raise SiblingMergeRefused("constraint", str(exn)) from exn

                # Events go through the same checks a teammate's would, and
                # rebuild the derived rows on this device.
                for event in source_events:
                    store_and_project(conn, event)
                _merge_prekeys(conn, root_dir, participant_hex, team_id, theirs.get("device_prekey_bundle"))

                if raw.execute("PRAGMA foreign_key_check").fetchall():
                    raise SiblingMergeRefused("foreign_keys")
                # A fast-forward makes main the sibling's head, so the rows
                # must be exactly the sibling's; otherwise nothing is kept.
                if fast_forward and compute_delta(source_json, sqlite_to_json(raw)):
                    raise SiblingMergeRefused("fast_forward_rows_differ")
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.exec_driver_sql("PRAGMA foreign_keys = ON")
    finally:
        engine.dispose()


def _merge_prekeys(conn, root_dir, participant_hex, team_id, ops):
    if not ops:
        return
    trusted = {
        key_id_from_public(k): k
        for keys in provisioning._anchored_trusted_keys(conn, root_dir, participant_hex, team_id).values()
        for k in keys
    }
    for row in list(ops["inserts"].values()) + list(ops["updates"].values()):
        key_id = bytes.fromhex(row["device_key_id"]["__blob__"])
        if key_id in trusted:
            provisioning._merge_device_prekey_bundle(
                conn, key_id, row["prekey_bundle_json"],
                team_id=team_id, trusted_public_key=trusted[key_id])
