"""Storage for the symmetric keys that encrypt a participant's NoteToSelf.

Every device of one participant holds the same keys, in its device-local
database (never in the synced NoteToSelf database, which these keys encrypt).
The newest key encrypts new publications; older keys stay readable.
Rotation does not exist yet.
"""

import hashlib
import secrets
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

EPOCH_KEY_BYTES = 32
EPOCH_KEY_ID_BYTES = 16
_KEY_ID_PURPOSE = b"small-sea/note-to-self-epoch-key/1"


def generate_epoch_key() -> bytes:
    return secrets.token_bytes(EPOCH_KEY_BYTES)


def epoch_key_id(key: bytes) -> bytes:
    """A public name for a key, so a reader can pick the right one."""
    return hashlib.sha256(_KEY_ID_PURPOSE + key).digest()[:EPOCH_KEY_ID_BYTES]


def save_epoch_key(local_db_path: str | Path, key: bytes) -> bytes:
    """Store a key, keeping the first copy if the same key arrives again."""
    if len(key) != EPOCH_KEY_BYTES:
        raise ValueError(f"A NoteToSelf epoch key is {EPOCH_KEY_BYTES} bytes")
    key_id = epoch_key_id(key)
    with sqlite3.connect(str(local_db_path)) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO note_to_self_epoch_key (key_id, key, created_at) VALUES (?, ?, ?)",
            (key_id, key, datetime.now(UTC).isoformat()),
        )
    return key_id


def load_current_epoch_key(local_db_path: str | Path) -> tuple[bytes, bytes] | None:
    """Return (key_id, key) for new publications, or None if this device has none."""
    with sqlite3.connect(str(local_db_path)) as conn:
        row = conn.execute(
            "SELECT key_id, key FROM note_to_self_epoch_key ORDER BY created_at DESC, key_id DESC LIMIT 1"
        ).fetchone()
    return (row[0], row[1]) if row is not None else None


def load_epoch_key(local_db_path: str | Path, key_id: bytes) -> bytes | None:
    with sqlite3.connect(str(local_db_path)) as conn:
        row = conn.execute(
            "SELECT key FROM note_to_self_epoch_key WHERE key_id = ?", (key_id,)
        ).fetchone()
    return row[0] if row is not None else None
