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
        for column in ("core_head", "sender_chain_id"):
            conn.execute(f"ALTER TABLE pending_linked_team_bootstrap DROP COLUMN {column}")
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


def test_schema_13_upgrade_preserves_keys_credentials_and_other_tables(tmp_path):
    from dataclasses import replace

    from cuttlefish.group import create_sender_key
    from small_sea_note_to_self.sender_keys import (
        install_peer_sender_key,
        load_all_peer_sender_keys,
        receiver_record_from_distribution,
    )

    db_path = tmp_path / "device_local.db"
    initialize_device_local_db(db_path)
    tables_before = _table_names(db_path)
    _, distribution = create_sender_key(b"team", b"device")
    record = replace(
        receiver_record_from_distribution(distribution),
        skipped_message_keys={0: b"retained-message-key"},
    )
    install_peer_sender_key(db_path, b"team", record)
    with sqlite3.connect(db_path) as conn:
        # Reproduce the old primary key while preserving the full row.
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'peer_sender_key'"
        ).fetchone()[0]
        conn.execute("ALTER TABLE peer_sender_key RENAME TO old_peer")
        conn.execute(sql.replace(
            "PRIMARY KEY (team_id, sender_device_key_id, chain_id)",
            "PRIMARY KEY (team_id, sender_device_key_id)",
        ))
        conn.execute("INSERT INTO peer_sender_key SELECT * FROM old_peer")
        conn.execute("DROP TABLE old_peer")
        conn.execute("INSERT INTO cloud_storage_credential (cloud_storage_id, secret_key) VALUES (?, ?)",
                     (b"cloud", "keep-this-secret"))
        _mark_as_version(conn, 13)

    initialize_device_local_db(db_path)
    initialize_device_local_db(db_path)

    assert load_all_peer_sender_keys(db_path, b"team") == [record]
    assert _table_names(db_path) == tables_before
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == LOCAL_SCHEMA_VERSION
        assert conn.execute("SELECT secret_key FROM cloud_storage_credential").fetchone() == ("keep-this-secret",)
    _, next_distribution = create_sender_key(b"team", b"device")
    install_peer_sender_key(db_path, b"team", receiver_record_from_distribution(next_distribution))
    assert len(load_all_peer_sender_keys(db_path, b"team")) == 2


def test_failed_schema_13_upgrade_rolls_back_the_table_rename(tmp_path):
    db_path = tmp_path / "device_local.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE peer_sender_key (evidence TEXT)")
        conn.execute("INSERT INTO peer_sender_key VALUES ('preserve me')")
        conn.execute("PRAGMA user_version = 13")

    with pytest.raises(sqlite3.OperationalError):
        initialize_device_local_db(db_path)

    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 13
        assert conn.execute("SELECT * FROM peer_sender_key").fetchall() == [("preserve me",)]
    assert _table_names(db_path) == {"peer_sender_key"}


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


@pytest.mark.parametrize("version", [21, 22])
def test_schema_21_and_22_upgrades_keep_delivery_records_and_any_known_start(tmp_path, version):
    """Schema 22 kept a distribution's start in the delivery record; schema 21 didn't know it."""
    db_path = tmp_path / "device_local.db"
    initialize_device_local_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP TABLE redistribution_delivery")
        conn.execute("DROP TABLE redistribution_start")
        conn.execute(
            "CREATE TABLE redistribution_delivery (team_id BLOB NOT NULL, "
            "sender_device_key_id BLOB NOT NULL, sender_chain_id BLOB NOT NULL, "
            "target_device_key_id BLOB NOT NULL, target_signed_prekey_id BLOB NOT NULL, "
            "delivered_at TEXT NOT NULL, PRIMARY KEY (team_id, sender_device_key_id, "
            "sender_chain_id, target_device_key_id))"
        )
        row = (b"team", b"sender", b"chain", b"target", b"prekey")
        if version == 22:
            conn.execute("ALTER TABLE redistribution_delivery ADD COLUMN first_iteration INTEGER")
            conn.execute("INSERT INTO redistribution_delivery VALUES (?, ?, ?, ?, ?, 'then', 3)", row)
        else:
            conn.execute("INSERT INTO redistribution_delivery VALUES (?, ?, ?, ?, ?, 'then')", row)
        _mark_as_version(conn, version)

    initialize_device_local_db(db_path)

    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == LOCAL_SCHEMA_VERSION
        assert conn.execute(
            "SELECT target_signed_prekey_id FROM redistribution_delivery").fetchall() == [(b"prekey",)]
        assert conn.execute("SELECT * FROM redistribution_start").fetchall() == (
            [(b"team", b"sender", b"chain", b"target", 3)] if version == 22 else [])
    assert "first_iteration" not in _columns(db_path, "redistribution_delivery")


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
            "SELECT bootstrap_bundle, core_head, sender_chain_id FROM pending_linked_team_bootstrap"
        ).fetchall() == [("bundle", None, None)]


def test_schema_24_upgrade_adds_upload_keys_and_keeps_everything_else(tmp_path):
    fresh, db_path = tmp_path / "fresh.db", tmp_path / "device_local.db"
    initialize_device_local_db(fresh)
    initialize_device_local_db(db_path)
    link = (b"link", b"team", b"device", b"key", "bundle", "then", "head", b"chain")
    with sqlite3.connect(db_path) as conn:
        conn.execute("INSERT INTO pending_linked_team_bootstrap VALUES (?, ?, ?, ?, ?, ?, ?, ?)", link)
        _mark_as_version(conn, 24)
    assert "upload_key" not in _table_names(db_path)

    initialize_device_local_db(db_path)

    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == LOCAL_SCHEMA_VERSION
        assert conn.execute("SELECT * FROM pending_linked_team_bootstrap").fetchall() == [link]
    for table in _table_names(fresh):
        assert _columns(db_path, table) == _columns(fresh, table)
