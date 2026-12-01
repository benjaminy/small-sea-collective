"""Keep incomplete identity bootstraps outside normal application access."""
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path


class IdentityBootstrapBlockedError(ValueError):
    """The local installation has not completed identity verification."""


def identity_bootstrap_status_path(root_dir, participant_hex: str) -> Path:
    return (
        Path(root_dir) / 'Participants' / participant_hex / 'NoteToSelf'
        / 'Local' / 'identity_bootstrap_status.json'
    )


def assert_identity_bootstrap_trusted(root_dir, participant_hex: str) -> None:
    path = identity_bootstrap_status_path(root_dir, participant_hex)
    if path.exists():
        try:
            status = json.loads(path.read_text())
        except (OSError, ValueError):
            status = {}
        reason = status.get('reason', 'unknown reason') if isinstance(status, dict) else 'unknown reason'
        raise IdentityBootstrapBlockedError(
            'Installation is blocked because identity bootstrap did not verify cleanly: '
            f"{reason}"
        )


def attempt_secret_hash(attempt_secret: bytes) -> bytes:
    """What the pending row and the Hub keep instead of an attempt's secret."""
    return hashlib.sha256(attempt_secret).digest()


def save_pending_identity_bootstrap(
    local_db_path, *, attempt_secret: bytes, remote_descriptor: dict,
    note_to_self_team_id: bytes, note_to_self_berth_id: bytes, expires_at: str,
) -> None:
    """Record the identity join attempt this installation is preparing.

    Replaces any earlier attempt, so a retry takes over and the earlier
    attempt's secret stops working.
    """
    with closing(sqlite3.connect(local_db_path)) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO pending_identity_bootstrap (
                id, attempt_secret_hash, remote_protocol, remote_url, remote_bucket,
                remote_read_url, note_to_self_team_id, note_to_self_berth_id, expires_at
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                attempt_secret_hash(attempt_secret),
                remote_descriptor['protocol'], remote_descriptor['url'],
                remote_descriptor.get('bucket'), remote_descriptor.get('read_url'),
                note_to_self_team_id,
                note_to_self_berth_id, expires_at,
            ),
        )
        conn.commit()


def load_pending_identity_bootstrap(local_db_path) -> dict | None:
    """The identity join attempt this installation is preparing, or None.

    Never creates the database: an installation without one has no pending join.
    """
    if not Path(local_db_path).exists():
        return None
    with closing(sqlite3.connect(local_db_path)) as conn:
        try:
            row = conn.execute(
                """
                SELECT attempt_secret_hash, remote_protocol, remote_url, remote_bucket,
                       remote_read_url, note_to_self_team_id, note_to_self_berth_id, expires_at
                FROM pending_identity_bootstrap
                """
            ).fetchone()
        except sqlite3.OperationalError:
            # A database from before this table existed has no pending join.
            return None
    if row is None:
        return None
    keys = ('attempt_secret_hash', 'remote_protocol', 'remote_url', 'remote_bucket',
            'remote_read_url', 'note_to_self_team_id', 'note_to_self_berth_id', 'expires_at')
    return dict(zip(keys, row))


def clear_pending_identity_bootstrap(local_db_path, attempt_secret: bytes) -> None:
    """End this attempt, leaving any later attempt that replaced it in place."""
    if not Path(local_db_path).exists():
        return
    with closing(sqlite3.connect(local_db_path)) as conn:
        conn.execute(
            'DELETE FROM pending_identity_bootstrap WHERE attempt_secret_hash = ?',
            (attempt_secret_hash(attempt_secret),),
        )
        conn.commit()
