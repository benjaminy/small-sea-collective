import sqlite3

import pytest

from small_sea_note_to_self.db import (
    FutureNoteToSelfDatabaseVersionError,
    LOCAL_SCHEMA_VERSION,
    SHARED_SCHEMA_VERSION,
    initialize_device_local_db,
    initialize_shared_db,
)


def _table_names(db_path):
    with sqlite3.connect(str(db_path)) as conn:
        return {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }


def _columns(db_path, table):
    with sqlite3.connect(str(db_path)) as conn:
        return {row[1]: row for row in conn.execute(f"PRAGMA table_info({table})")}


def _stamp_future_version(db_path, version):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(f"PRAGMA user_version = {version}")
        conn.commit()


def _mark_as_version(conn, version):
    """Make a device-local database pass for an older one: take out what later schemas added."""
    for table in ("upload_key", "upload_key_in_use", "upload_key_delivery", "upload_key_receipt"):
        conn.execute(f"DROP TABLE {table}")
    if version < 24:
        conn.execute("ALTER TABLE pending_linked_team_bootstrap DROP COLUMN core_head")
    conn.execute(f"PRAGMA user_version = {version}")


def test_fresh_shared_db_has_a_nullable_user_device_label(tmp_path):
    """The participant's own device labels live here, not in any team database."""
    db_path = tmp_path / "core.db"
    initialize_shared_db(db_path)

    label = _columns(db_path, "user_device").get("label")
    assert label is not None, "user_device.label is missing from the shared schema"
    _cid, _name, column_type, notnull, default, _pk = label
    assert column_type == "TEXT"
    assert notnull == 0
    assert default is None

    with sqlite3.connect(str(db_path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SHARED_SCHEMA_VERSION


def test_future_shared_note_to_self_db_version_fails_fast(tmp_path):
    db_path = tmp_path / "core.db"
    future_version = SHARED_SCHEMA_VERSION + 1
    _stamp_future_version(db_path, future_version)

    with pytest.raises(FutureNoteToSelfDatabaseVersionError) as exc_info:
        initialize_shared_db(db_path)

    message = str(exc_info.value)
    assert str(db_path) in message
    assert "shared" in message
    assert str(future_version) in message
    assert str(SHARED_SCHEMA_VERSION) in message

    with sqlite3.connect(str(db_path)) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert version == future_version
    assert "user_device" not in _table_names(db_path)


def test_future_device_local_note_to_self_db_version_fails_fast(tmp_path):
    db_path = tmp_path / "device_local.db"
    future_version = LOCAL_SCHEMA_VERSION + 1
    _stamp_future_version(db_path, future_version)

    with pytest.raises(FutureNoteToSelfDatabaseVersionError) as exc_info:
        initialize_device_local_db(db_path)

    message = str(exc_info.value)
    assert str(db_path) in message
    assert "device-local" in message
    assert str(future_version) in message
    assert str(LOCAL_SCHEMA_VERSION) in message

    with sqlite3.connect(str(db_path)) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert version == future_version
    assert "note_to_self_sync_state" not in _table_names(db_path)


def test_old_shared_note_to_self_db_version_requires_recreate(tmp_path):
    """Bumping the schema version has to reject stale workspaces, not silently adopt them."""
    db_path = tmp_path / "core.db"
    old_version = SHARED_SCHEMA_VERSION - 1
    _stamp_future_version(db_path, old_version)

    with pytest.raises(NotImplementedError) as exc_info:
        initialize_shared_db(db_path)

    assert "shared NoteToSelf DB migrations" in str(exc_info.value)

    with sqlite3.connect(str(db_path)) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert version == old_version
    assert "user_device" not in _table_names(db_path)


def test_unsupported_device_local_version_preserves_database(tmp_path):
    db_path = tmp_path / "device_local.db"
    old_version = 12
    _stamp_future_version(db_path, old_version)

    with pytest.raises(NotImplementedError) as exc_info:
        initialize_device_local_db(db_path)

    message = str(exc_info.value)
    assert "Pre-alpha NoteToSelf device-local DB migrations are not supported" in message
    assert str(old_version) in message
    assert str(LOCAL_SCHEMA_VERSION) in message

    with sqlite3.connect(str(db_path)) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert version == old_version
    assert "note_to_self_sync_state" not in _table_names(db_path)


@pytest.mark.parametrize("version", [13, 23, 26])
def test_an_upgrade_keeps_credentials_and_the_keys_to_old_uploads(tmp_path, version):
    """Nothing reads Sender Keys any more, but they are all that could open what was uploaded with them."""
    db_path = tmp_path / "device_local.db"
    initialize_device_local_db(db_path)
    with sqlite3.connect(db_path) as conn:
        _mark_as_version(conn, version)
        conn.execute("CREATE TABLE peer_sender_key (chain_key BLOB)")
        conn.execute("INSERT INTO peer_sender_key VALUES ('an old key')")
        conn.execute("INSERT INTO cloud_storage_credential (cloud_storage_id, secret_key) VALUES (?, ?)",
                     (b"cloud", "keep-this-secret"))

    initialize_device_local_db(db_path)

    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == LOCAL_SCHEMA_VERSION
        assert conn.execute("SELECT chain_key FROM peer_sender_key").fetchall() == [("an old key",)]
        assert conn.execute("SELECT secret_key FROM cloud_storage_credential").fetchone() == ("keep-this-secret",)
    assert "upload_key" in _table_names(db_path)


def test_a_failed_upgrade_changes_nothing(tmp_path):
    db_path = tmp_path / "device_local.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE evidence (note TEXT)")
        conn.execute("PRAGMA user_version = 23")  # but it lacks a table that version 23 had

    with pytest.raises(sqlite3.OperationalError):
        initialize_device_local_db(db_path)

    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 23
    assert _table_names(db_path) == {"evidence"}


def test_schema_20_upgrade_keeps_a_pending_join_and_the_epoch_key(tmp_path):
    db_path = tmp_path / "device_local.db"
    initialize_device_local_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO pending_identity_bootstrap (id, attempt_secret_hash, remote_protocol, "
            "remote_url, note_to_self_team_id, note_to_self_berth_id, expires_at) "
            "VALUES (1, ?, 's3', 'http://example', ?, ?, '2999-01-01T00:00:00Z')",
            (b"hash", b"team", b"berth"),
        )
        conn.execute(
            "INSERT INTO note_to_self_epoch_key (key_id, key, created_at) VALUES (?, ?, 'now')",
            (b"epoch", b"key"),
        )
        _mark_as_version(conn, 20)

    initialize_device_local_db(db_path)

    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == LOCAL_SCHEMA_VERSION
        assert conn.execute("SELECT attempt_secret_hash FROM pending_identity_bootstrap").fetchall() == [(b"hash",)]
        assert conn.execute("SELECT key FROM note_to_self_epoch_key").fetchall() == [(b"key",)]


def test_schema_23_upgrade_keeps_earlier_links_without_guessing_what_they_brought(tmp_path):
    db_path = tmp_path / "device_local.db"
    initialize_device_local_db(db_path)
    with sqlite3.connect(db_path) as conn:
        _mark_as_version(conn, 23)
        conn.execute(
            "INSERT INTO pending_linked_team_bootstrap VALUES (?, ?, ?, ?, 'bundle', 'then')",
            (b"link", b"team", b"device", b"key"),
        )

    initialize_device_local_db(db_path)

    with sqlite3.connect(db_path) as conn:
        assert conn.execute(
            "SELECT bootstrap_bundle, core_head FROM pending_linked_team_bootstrap"
        ).fetchall() == [("bundle", None)]


def test_schema_24_upgrade_adds_upload_keys_and_keeps_everything_else(tmp_path):
    fresh, db_path = tmp_path / "fresh.db", tmp_path / "device_local.db"
    initialize_device_local_db(fresh)
    initialize_device_local_db(db_path)
    link = (b"link", b"team", b"device", b"key", "bundle", "then", "head")
    with sqlite3.connect(db_path) as conn:
        conn.execute("INSERT INTO pending_linked_team_bootstrap VALUES (?, ?, ?, ?, ?, ?, ?)", link)
        _mark_as_version(conn, 24)
    assert "upload_key" not in _table_names(db_path)

    initialize_device_local_db(db_path)

    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == LOCAL_SCHEMA_VERSION
        assert conn.execute("SELECT * FROM pending_linked_team_bootstrap").fetchall() == [link]
    for table in _table_names(fresh):
        assert _columns(db_path, table) == _columns(fresh, table)
