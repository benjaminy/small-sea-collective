"""Decide what one person's devices may exchange through their shared Core without asking.

All of a participant's devices publish one Core chain. A device that takes in
a sibling's Core records both histories in one commit, so that its own next
publication extends the stored chain.
"""

import contextlib
import sqlite3
import tempfile

from small_sea_manager.git_signing import core_signed_repo

# Rows that linking a device, or signing for an app on it, leaves in Core.
# Neither is a new decision: the person already linked the device.
_DEVICE_TABLES = {
    "constitution_event", "device_prekey_bundle", "key_certificate", "spine_object", "team_device",
    "workhorse_delegation",
}

# Tables whose new rows Core integration carries from one device to another.
_CARRIED_TABLES = _DEVICE_TABLES | {
    "constitution_event_pending", "integration_mode_change", "teammate_berth_storage_announcement",
}


@contextlib.contextmanager
def _database(repo, commit):
    """A read-only copy of the Core database stored in commit."""
    with tempfile.NamedTemporaryFile() as copy:
        repo.blob_at(commit, "core.db", copy.name)
        conn = sqlite3.connect(f"file:{copy.name}?mode=ro", uri=True)
        try:
            yield conn
        finally:
            conn.close()


def _tables(conn):
    return [name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]


# Columns to compare where a device fills in others for itself: the ID of a role
# it derived from an event, and the time it recorded another device.
_SHARED_COLUMNS = {
    "berth_role": "teammate_id, berth_id, role",
    "team_device": "device_key_id, teammate_id, public_key",
}


def _table_rows(conn, table):
    columns = _SHARED_COLUMNS.get(table, "*")
    return set(conn.execute(f'SELECT {columns} FROM "{table}"'))


def _rows(repo, commit):
    """Every row of the Core database stored in commit, as {table: {row}}."""
    with _database(repo, commit) as conn:
        return {table: _table_rows(conn, table) for table in _tables(conn)}


def _only_in(left, right):
    extra = {table: rows - right.get(table, set()) for table, rows in left.items()}
    return {table: rows for table, rows in extra.items() if rows}


def only_carried_changes(repo, local, stored):
    """Whether everything local has that stored lacks is something integration carries.

    Changes count from the history both share. If this holds, the stored
    version of every other table already includes ours.
    """
    base = repo.merge_base(local, stored)
    if base is None:
        return False
    before, here, there = _rows(repo, base), _rows(repo, local), _rows(repo, stored)
    for table in (before.keys() | here.keys() | there.keys()) - _CARRIED_TABLES:
        old, ours, theirs = (rows.get(table, set()) for rows in (before, here, there))
        if ours - old - theirs or (old - ours) & theirs:
            return False
    return True


def take_stored_tables(db_path, repo, local, stored):
    """Replace every table integration doesn't carry with the stored version.

    Changes nothing and returns False if the live database has moved on from
    local, the two schemas differ, or the result would have dangling references.
    """
    conn = sqlite3.connect(db_path, isolation_level=None, timeout=10)
    try:
        with _database(repo, stored) as source:
            conn.execute("BEGIN IMMEDIATE")
            try:
                replaced = [table for table in _tables(conn) if table not in _CARRIED_TABLES]
                committed = _rows(repo, local)
                unchanged = all(_table_rows(conn, table) == committed.get(table) for table in replaced)
                same_schema = _tables(conn) == _tables(source) and all(
                    list(conn.execute(f'PRAGMA table_info("{table}")'))
                    == list(source.execute(f'PRAGMA table_info("{table}")')) for table in replaced)
                if unchanged and same_schema:
                    for table in replaced:
                        rows = source.execute(f'SELECT * FROM "{table}"').fetchall()
                        conn.execute(f'DELETE FROM "{table}"')
                        if rows:
                            conn.executemany(
                                f'INSERT INTO "{table}" VALUES ({", ".join("?" * len(rows[0]))})', rows)
                    if not conn.execute("PRAGMA foreign_key_check").fetchone():
                        conn.execute("COMMIT")
                        return True
                conn.execute("ROLLBACK")
                return False
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
    finally:
        conn.close()


def lost_by_combining(repo, local, stored):
    """Name the tables where the stored Core has rows that local lacks after integrating it.

    That happens to rows integration doesn't carry, such as invitations, if
    both devices changed them. Recording the stored history as combined would
    then drop them from the next publication.
    """
    here, there = _rows(repo, local), _rows(repo, stored)
    lost = _only_in(there, here)
    # Integration keeps whichever bundle is newer, so only a missing device matters.
    devices = {row[0] for row in here.get("device_prekey_bundle", ())}
    if all(row[0] in devices for row in lost.get("device_prekey_bundle", ())):
        lost.pop("device_prekey_bundle", None)
    return sorted(lost)


def unpublished(repo, local, stored):
    """Return (whether local has rows the stored Core lacks, whether all of them are device facts)."""
    new = _only_in(_rows(repo, local), _rows(repo, stored))
    device_facts = (
        set(new) <= _DEVICE_TABLES
        and all(event_type in ("key_certificate", "workhorse_delegation")
                for _id, event_type, _encoded in new.get("constitution_event", ()))
        and all(cert_type == "device_link" for _id, cert_type, *_rest in new.get("key_certificate", ()))
    )
    return bool(new), device_facts


def record_combined(root_dir, participant_hex, team_name, repo, local, stored):
    """Commit local's Core with both histories as parents, and return the new head."""
    signed = core_signed_repo(root_dir, participant_hex, team_name, repo)
    commit = signed.commit_tree(f"{local}^{{tree}}", [local, stored], "Combined Core with another of our devices")
    return repo.advance_ref("refs/heads/main", commit).current_sha
