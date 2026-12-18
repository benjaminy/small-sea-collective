import json
import sqlite3
from pathlib import Path

from cuttlefish.group import (
    SenderKeyDistributionMessage,
    SenderKeyRecord,
    process_sender_key_distribution,
)


def distribution_message_from_record(record: SenderKeyRecord) -> SenderKeyDistributionMessage:
    return SenderKeyDistributionMessage(
        group_id=record.group_id,
        sender_device_key_id=record.sender_device_key_id,
        sender_chain_id=record.chain_id,
        iteration=record.iteration,
        chain_key=record.chain_key,
        signing_public_key=record.signing_public_key,
    )


def serialize_distribution_message(msg: SenderKeyDistributionMessage) -> dict:
    return {
        "group_id": msg.group_id.hex(),
        "sender_device_key_id": msg.sender_device_key_id.hex(),
        "sender_chain_id": msg.sender_chain_id.hex(),
        "iteration": msg.iteration,
        "chain_key": msg.chain_key.hex(),
        "signing_public_key": msg.signing_public_key.hex(),
    }


def serialize_sender_key_record(record: SenderKeyRecord) -> dict:
    return {
        "group_id": record.group_id.hex(),
        "sender_device_key_id": record.sender_device_key_id.hex(),
        "sender_chain_id": record.chain_id.hex(),
        "iteration": record.iteration,
        "chain_key": record.chain_key.hex(),
        "signing_public_key": record.signing_public_key.hex(),
        "skipped_message_keys": {
            str(iteration): key.hex()
            for iteration, key in record.skipped_message_keys.items()
        },
    }


def deserialize_distribution_message(data: dict) -> SenderKeyDistributionMessage:
    """Read a distribution that came from another device, refusing malformed fields."""
    group_id, sender_device_key_id, chain_id, iteration, chain_key, signing_public_key = (
        _chain_fields("Distribution", data))
    return SenderKeyDistributionMessage(
        group_id=group_id,
        sender_device_key_id=sender_device_key_id,
        sender_chain_id=chain_id,
        iteration=iteration,
        chain_key=chain_key,
        signing_public_key=signing_public_key,
    )


def deserialize_sender_key_record(data: dict) -> SenderKeyRecord:
    """Read a receiver record that came from another device, refusing malformed fields."""
    group_id, sender_device_key_id, chain_id, iteration, chain_key, signing_public_key = (
        _chain_fields("Receiver record", data))
    skipped = data.get("skipped_message_keys", {})
    if not isinstance(skipped, dict):
        raise ValueError("Receiver record skipped_message_keys is not an object")
    skipped_message_keys = {}
    for skipped_iteration, key_hex in skipped.items():
        if not (skipped_iteration.isascii() and skipped_iteration.isdigit()
                and int(skipped_iteration) < iteration):
            raise ValueError("Receiver record keeps a key for an iteration it hasn't passed")
        skipped_message_keys[int(skipped_iteration)] = _hex_field(
            "Receiver record", "skipped message key", key_hex, length=32)
    return SenderKeyRecord(
        group_id=group_id,
        sender_device_key_id=sender_device_key_id,
        chain_id=chain_id,
        chain_key=chain_key,
        iteration=iteration,
        signing_public_key=signing_public_key,
        signing_private_key=None,
        skipped_message_keys=skipped_message_keys,
    )


def _chain_fields(what: str, data: dict) -> tuple:
    if not isinstance(data, dict):
        raise ValueError(f"{what} is not an object")
    iteration = data.get("iteration")
    # SQLite stores the iteration as a signed 64-bit integer.
    if type(iteration) is not int or not 0 <= iteration < 2**63:
        raise ValueError(f"{what} iteration is not a non-negative 64-bit integer")
    return (
        _hex_field(what, "group_id", data.get("group_id")),
        _hex_field(what, "sender_device_key_id", data.get("sender_device_key_id")),
        _hex_field(what, "sender_chain_id", data.get("sender_chain_id"), length=32),
        iteration,
        _hex_field(what, "chain_key", data.get("chain_key"), length=32),
        _hex_field(what, "signing_public_key", data.get("signing_public_key"), length=32),
    )


def _hex_field(what: str, field: str, value, *, length: int | None = None) -> bytes:
    if not isinstance(value, str):
        raise ValueError(f"{what} {field} is not a hex string")
    try:
        raw = bytes.fromhex(value)
    except ValueError:
        raise ValueError(f"{what} {field} is not a hex string") from None
    if not raw or (length is not None and len(raw) != length):
        raise ValueError(f"{what} {field} has the wrong length")
    return raw


def receiver_record_from_distribution(msg: SenderKeyDistributionMessage) -> SenderKeyRecord:
    return process_sender_key_distribution(msg)


def _serialize_skipped(skipped_message_keys: dict[int, bytes]) -> str:
    return json.dumps(
        {str(iteration): key.hex() for iteration, key in skipped_message_keys.items()},
        sort_keys=True,
    )


def _deserialize_skipped(raw_value: str | None) -> dict[int, bytes]:
    if not raw_value:
        return {}
    raw_dict = json.loads(raw_value)
    return {int(iteration): bytes.fromhex(key_hex) for iteration, key_hex in raw_dict.items()}


def _record_from_row(row) -> SenderKeyRecord | None:
    if row is None:
        return None
    return SenderKeyRecord(
        group_id=row["group_id"],
        sender_device_key_id=row["sender_device_key_id"],
        chain_id=row["chain_id"],
        chain_key=row["chain_key"],
        iteration=row["iteration"],
        signing_public_key=row["signing_public_key"],
        signing_private_key=row["signing_private_key"],
        skipped_message_keys=_deserialize_skipped(row["skipped_message_keys"]),
    )


def _save_record(
    db_path: str | Path,
    table_name: str,
    team_id: bytes,
    record: SenderKeyRecord,
    *,
    connection: sqlite3.Connection | None = None,
) -> None:
    conn = connection if connection is not None else sqlite3.connect(str(db_path))
    try:
        conn.execute(
            f"""
            INSERT OR REPLACE INTO {table_name} (
                team_id,
                group_id,
                sender_device_key_id,
                chain_id,
                chain_key,
                iteration,
                signing_public_key,
                signing_private_key,
                skipped_message_keys
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                team_id,
                record.group_id,
                record.sender_device_key_id,
                record.chain_id,
                record.chain_key,
                record.iteration,
                record.signing_public_key,
                record.signing_private_key,
                _serialize_skipped(record.skipped_message_keys),
            ),
        )
        if connection is None:
            conn.commit()
    finally:
        if connection is None:
            conn.close()


def save_team_sender_key(db_path: str | Path, team_id: bytes, record: SenderKeyRecord) -> None:
    _save_record(db_path, "team_sender_key", team_id, record)


def save_peer_sender_key(
    db_path: str | Path,
    team_id: bytes,
    record: SenderKeyRecord,
    *,
    connection: sqlite3.Connection | None = None,
) -> None:
    """Update an installed chain after decryption without creating another chain."""
    conn = connection if connection is not None else sqlite3.connect(str(db_path))
    try:
        updated = conn.execute(
            """
            UPDATE peer_sender_key
            SET chain_key = ?, iteration = ?, skipped_message_keys = ?
            WHERE team_id = ? AND sender_device_key_id = ? AND chain_id = ?
            """,
            (record.chain_key, record.iteration, _serialize_skipped(record.skipped_message_keys),
             team_id, record.sender_device_key_id, record.chain_id),
        )
        if updated.rowcount != 1:
            raise ValueError("Cannot update a receiver chain that is not installed")
        if connection is None:
            conn.commit()
    finally:
        if connection is None:
            conn.close()


def install_peer_sender_key(
    db_path: str | Path,
    team_id: bytes,
    record: SenderKeyRecord,
    *,
    connection: sqlite3.Connection | None = None,
) -> None:
    """Install a distribution without replacing a chain already held locally.

    Repeated or delayed distributions must not discard retained message keys
    or rewind a receiver. Chain IDs identify chains; they do not order them.
    A supplied connection owns its transaction.
    """
    conn = connection if connection is not None else sqlite3.connect(str(db_path))
    try:
        conn.execute(
            """
            INSERT INTO peer_sender_key (
                team_id, group_id, sender_device_key_id, chain_id, chain_key,
                iteration, signing_public_key, signing_private_key, skipped_message_keys
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (team_id, sender_device_key_id, chain_id) DO NOTHING
            """,
            (team_id, record.group_id, record.sender_device_key_id, record.chain_id,
             record.chain_key, record.iteration, record.signing_public_key,
             record.signing_private_key, _serialize_skipped(record.skipped_message_keys)),
        )
        if connection is None:
            conn.commit()
    finally:
        if connection is None:
            conn.close()


def load_team_sender_key(db_path: str | Path, team_id: bytes) -> SenderKeyRecord | None:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            """
            SELECT group_id, sender_device_key_id, chain_id, chain_key, iteration,
                   signing_public_key, signing_private_key, skipped_message_keys
            FROM team_sender_key
            WHERE team_id = ?
            """,
            (team_id,),
        ).fetchone()
    finally:
        conn.close()
    return _record_from_row(row)


def load_peer_sender_key(
    db_path: str | Path, team_id: bytes, sender_device_key_id: bytes, chain_id: bytes,
    *, connection: sqlite3.Connection | None = None,
) -> SenderKeyRecord | None:
    conn = connection if connection is not None else sqlite3.connect(str(db_path))
    try:
        cursor = conn.cursor()
        cursor.row_factory = sqlite3.Row
        row = cursor.execute(
            """
            SELECT group_id, sender_device_key_id, chain_id, chain_key, iteration,
                   signing_public_key, signing_private_key, skipped_message_keys
            FROM peer_sender_key
            WHERE team_id = ? AND sender_device_key_id = ? AND chain_id = ?
            """,
            (team_id, sender_device_key_id, chain_id),
        ).fetchone()
    finally:
        if connection is None:
            conn.close()
    return _record_from_row(row)


def update_peer_sender_key(
    db_path: str | Path, team_id: bytes, sender_device_key_id: bytes, chain_id: bytes, update,
):
    """Load a receiver chain, change it, and save it in one write transaction.

    Every change to a receiver chain that starts from what is stored must go
    through here, so two changes can't each load the same record and have the
    later save discard the earlier one. update(record) gets the stored record,
    or None, and returns (record to save, result); this returns the result.
    If update raises, nothing is saved.
    """
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        record = load_peer_sender_key(
            db_path, team_id, sender_device_key_id, chain_id, connection=conn)
        changed, result = update(record)
        save_peer_sender_key(db_path, team_id, changed, connection=conn)
        conn.execute("COMMIT")
        return result
    finally:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        conn.close()


def load_all_peer_sender_keys(db_path: str | Path, team_id: bytes) -> list[SenderKeyRecord]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT group_id, sender_device_key_id, chain_id, chain_key, iteration,
                   signing_public_key, signing_private_key, skipped_message_keys
            FROM peer_sender_key
            WHERE team_id = ?
            ORDER BY sender_device_key_id ASC, chain_id ASC
            """,
            (team_id,),
        ).fetchall()
    finally:
        conn.close()
    records = []
    for row in rows:
        record = _record_from_row(row)
        if record is not None:
            records.append(record)
    return records
