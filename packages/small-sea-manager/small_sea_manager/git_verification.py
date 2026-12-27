"""Verify Core history using this device's adopted authority anchor."""

import pathlib
import sqlite3
import tempfile
from contextlib import closing

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from cod_sync.async_verify import SshCommitVerifier as AsyncSshCommitVerifier
from cod_sync.repo import RepoError
from cod_sync.verify import SshCommitVerifier, UnknownSignerError
from sqlalchemy.exc import SQLAlchemyError
from wrasse_trust.events import EventInvalidError, decode_event

from small_sea_manager.constitution_projection import ProjectionError, store_and_project
from small_sea_manager.constitution_store import EventConflictError


def _ssh_key(raw):
    return Ed25519PublicKey.from_public_bytes(raw).public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH,
    ).decode("ascii")


class CoreHistoryVerifier:
    """Require recognized device signatures and an anchor-signed root.

    A signer this device has not yet learned of may have been linked by a
    device it does know. The history's own Core then holds the signed records
    that prove it. `keys_with_core(core_db_path)` checks those records and
    returns every device key trusted with them, or None if they are unusable.
    Nothing is stored here; Core integration stores the records later.

    For the async Cod Sync, which passes an async Repo.
    """

    def __init__(self, anchor, trusted_keys, keys_with_core=None):
        self.signatures = AsyncSshCommitVerifier(_ssh_key(key) for key in trusted_keys)
        self.anchor_fingerprint = _fingerprint(anchor)
        self.keys_with_core = keys_with_core

    async def verify_history(self, repo, head):
        try:
            verified = await self.signatures.verify_history(repo, head)
        except UnknownSignerError:
            keys = await self._keys_with_core_at(repo, head)
            if keys is None:
                raise
            # The whole history again: only the first refusal was reported.
            verified = await AsyncSshCommitVerifier(
                _ssh_key(key) for key in keys
            ).verify_history(repo, head)
        for commit, fingerprint in verified.items():
            commit_object = (await repo._run_binary(_ORIGINAL_COMMIT + [commit])).stdout
            _check_root(self.anchor_fingerprint, commit, fingerprint, commit_object)
        return verified

    async def _keys_with_core_at(self, repo, head):
        if self.keys_with_core is None:
            return None
        with tempfile.TemporaryDirectory(prefix="core-introduction-") as work_dir:
            core_db = pathlib.Path(work_dir) / "core.db"
            try:
                await repo.blob_at(head, "core.db", core_db)
            except RepoError:
                return None
            return self.keys_with_core(core_db)


def _fingerprint(raw_key):
    return next(iter(SshCommitVerifier([_ssh_key(raw_key)]).fingerprints))


def _check_root(anchor_fingerprint, commit, fingerprint, commit_object):
    """Refuse a root commit that the authority anchor did not sign."""
    headers = commit_object.split(b"\n\n", 1)[0].splitlines()
    if not any(line.startswith(b"parent ") for line in headers):
        if fingerprint != anchor_fingerprint:
            raise UnknownSignerError(
                "Core history must start with an authority-anchor signature",
                commit=commit, fingerprint=fingerprint,
            )


# Reads a commit's original parent headers, without replacement objects or grafts.
_ORIGINAL_COMMIT = ["--no-replace-objects", "cat-file", "commit"]


def core_history_verifier(root_dir, participant_hex, team_name):
    """Use accepted local certificates, including historical member keys."""
    from small_sea_manager import provisioning as p

    team_id, _ = p._team_row(root_dir, participant_hex, team_name)
    anchor = p._adopted_anchor_or_pause(root_dir, participant_hex, team_id)
    local_db = p._team_sync_dir(root_dir, participant_hex, team_name) / "core.db"
    return CoreHistoryVerifier(
        anchor,
        _device_keys(local_db, team_id, anchor),
        lambda core_db: _device_keys_with_core(local_db, core_db, team_id, anchor),
    )


def _device_keys(db_path, team_id, anchor, events=()):
    """The device keys that a Core database's certificates tie to the anchor.

    `events` are first checked and projected into that database.
    """
    from small_sea_manager import berth_authority, provisioning as p

    engine = p._sqlite_engine(db_path)
    try:
        with engine.begin() as conn:
            for event in events:
                store_and_project(conn, event)
            # This view supplies signature evidence only. Removals affect current
            # authority, but do not erase earlier device signatures.
            view = berth_authority.build_view(
                team_id=team_id, anchor_public_key=anchor,
                certs=p._load_team_certificates(conn, team_id),
                mode_changes=[], delegations=[], berth_ids=[],
            )
    finally:
        engine.dispose()
    return {key for keys in view.trusted_keys.values() for key in keys}


def _device_keys_with_core(local_db, core_db, team_id, anchor):
    """The device keys trusted once another Core's Constitution events join this device's.

    The events are checked and projected as Core integration would, but in a
    copy of this device's database. Returns None if any of them is refused.
    """
    with tempfile.TemporaryDirectory(prefix="core-introduction-") as work_dir:
        copy = pathlib.Path(work_dir) / "core.db"
        with closing(sqlite3.connect(local_db)) as source, closing(sqlite3.connect(copy)) as target:
            source.backup(target)
        try:
            with closing(sqlite3.connect(f"file:{core_db}?mode=ro", uri=True)) as conn:
                rows = conn.execute("SELECT encoded FROM constitution_event").fetchall()
            events = [decode_event(encoded) for (encoded,) in rows]
            return _device_keys(copy, team_id, anchor, events)
        except (sqlite3.Error, SQLAlchemyError, EventInvalidError, EventConflictError,
                ProjectionError, ValueError, TypeError):
            return None
