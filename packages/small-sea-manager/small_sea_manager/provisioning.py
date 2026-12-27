# Participant/user/team/app provisioning for small-sea-manager.
#
# Handles creating participants, initializing per-user databases, and managing
# teams/apps via direct SQLite and filesystem operations. No network I/O.
# Called by TeamManager (manager.py) for all local DB reads and writes.
#
# The SQLAlchemy models here are duplicated from the hub — the SQLite DB
# schema is the shared contract between the two packages.

import base64
import contextlib
import fcntl
import functools
import hashlib
import hmac
import json
import os
import pathlib
import secrets
import sqlite3
import sys
import tempfile
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives import serialization
from sqlalchemy import create_engine, event, text
from wrasse_trust.events import EventInvalidError, decode_event, verify_event
from small_sea_manager.constitution_store import EventConflictError
from small_sea_manager.constitution_projection import ProjectionError, check_event, store_and_project

import shutil


def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys = ON")
    finally:
        cursor.close()


def _sqlite_engine(db_path) -> object:
    engine = create_engine(f"sqlite:///{db_path}")
    event.listen(engine, "connect", _enable_sqlite_foreign_keys)
    return engine

from small_sea_note_to_self.bootstrap_status import (
    assert_identity_bootstrap_trusted,
    clear_pending_identity_bootstrap,
    identity_bootstrap_status_path as _identity_bootstrap_status_path,
    save_pending_identity_bootstrap,
)

from cod_sync.protocol import CodSync as _AsyncCodSync
from cod_sync.async_repo import Repo as _AsyncRepo
from cod_sync.store import LocalFolderStore as _AsyncLocalFolderStore
from cod_sync.protocol import NoPublishedHeadError as _NoPublishedHeadError
from cod_sync.store import StoreError as _StoreError
from cod_sync.repo import Repo as _Repo
from cuttlefish import (
    generate_bootstrap_keypair,
    generate_bootstrap_signing_keypair,
    open_welcome_bundle,
    seal_welcome_bundle,
    sign_welcome_bundle,
    verify_welcome_bundle_signature,
)
from cuttlefish.envelope import deserialize_group_message
from cuttlefish.group import (
    GroupMessage,
    _advance_chain_key,
    _derive_message_key,
    create_sender_key,
    group_decrypt,
)
from cuttlefish.prekeys import (
    IdentityKeyPair,
    OneTimePrekey,
    PrekeyBundle,
    SignedPrekey,
    build_prekey_bundle,
    generate_identity_key_pair,
    generate_one_time_prekeys,
    generate_signed_prekey,
)
from cuttlefish.ratchet import (
    EncryptedMessage,
    RatchetState,
    decrypt as ratchet_decrypt,
    encrypt as ratchet_encrypt,
    initialize_as_receiver,
    initialize_as_sender,
)
from cuttlefish.x3dh import PrekeyExhaustionPolicy, X3DHInitialMessage, x3dh_receive, x3dh_send
from small_sea_note_to_self.db import (
    attached_note_to_self_connection,
    device_local_db_path,
    get_note_to_self_adopted_count,
    initialize_bootstrap_local_state,
    initialize_shared_db,
    list_admission_acceptance_artifacts,
    mark_admission_acceptance_artifact_exported,
    note_to_self_sync_db_path,
    save_admission_acceptance_artifact,
    set_note_to_self_adopted_count,
)
from small_sea_note_to_self.bootstrap import (
    JOIN_REQUEST_ARTIFACT_VERSION,
    JoinRequestArtifact,
    SIGNED_WELCOME_BUNDLE_VERSION,
    SignedWelcomeBundle,
    WELCOME_BUNDLE_VERSION,
    WelcomeBundle,
    deserialize_signed_welcome_bundle_plaintext,
    deserialize_join_request_artifact,
    deserialize_welcome_bundle_plaintext,
    join_request_auth_string,
    serialize_join_request_artifact,
    serialize_signed_welcome_bundle_plaintext,
    serialize_welcome_bundle_plaintext,
    welcome_bundle_confirmation_string,
    welcome_bundle_aad,
)
from small_sea_manager import berth_authority, berth_source_decision
from small_sea_manager.spine import bootstrap as spine_bootstrap
from small_sea_manager.spine import encoding as spine_encoding
from small_sea_manager import note_to_self_sync
from small_sea_manager.git_signing import core_signed_repo, nts_signed_repo
from small_sea_manager.constitution_projection import (
    record_integration_mode_change,
    record_key_certificate,
    record_workhorse_delegation,
    record_teammate_removal,
)
from small_sea_note_to_self.epoch_keys import (
    generate_epoch_key,
    load_current_epoch_key,
    save_epoch_key,
)
from small_sea_note_to_self.ids import uuid7
from small_sea_note_to_self.sender_keys import (
    deserialize_distribution_message,
    deserialize_sender_key_record,
    distribution_message_from_record,
    load_all_peer_sender_keys,
    load_peer_sender_key,
    load_team_sender_key,
    receiver_record_from_distribution,
    install_peer_sender_key,
    save_team_sender_key,
    serialize_sender_key_record,
    serialize_distribution_message,
)
from wrasse_trust.constitution import (
    canonical_constitution_bytes,
    derive_record_id,
    sign_constitution_record,
    verify_constitution_record,
)
from wrasse_trust.identity import (
    CertType,
    KeyCertificate,
    issue_device_link_cert,
    issue_membership_cert,
    parse_cert_type,
    trusted_device_keys_by_teammate as resolve_trusted_device_keys_by_teammate,
    trusted_device_keys_for_teammate as resolve_trusted_device_keys_for_teammate,
    verify_device_link_cert,
    verify_membership_cert,
)
from wrasse_trust.keys import (
    ParticipantKey,
    ProtectionLevel,
    generate_key_pair,
    key_id_from_public,
)
from wrasse_trust.transport import (
    EffectiveTransportSelection,
    TeammateBerthStorageAnnouncement,
    canonical_teammate_berth_storage_announcement_bytes,
    is_uuid7,
    key_certificate_from_team_db_record,
    select_effective_teammate_berth_storage,
    verify_teammate_berth_storage_announcement_signature,
)


#: Storage protocols account registration accepts. `localfolder` is the local
#: testing backend; the rest are the providers the Hub can execute against.
SUPPORTED_CLOUD_PROTOCOLS = ("s3", "r2", "webdav", "gdrive", "dropbox", "localfolder")


class CloudStorageRequiredError(ValueError):
    reason = "cloud_storage_required"

    def __init__(self, message: str | None = None):
        super().__init__(message or self.reason)


class FutureTeamDatabaseVersionError(Exception):
    def __init__(self, db_path, actual_version: int, supported_version: int):
        self.db_path = pathlib.Path(db_path)
        self.actual_version = actual_version
        self.supported_version = supported_version
        super().__init__(
            "Team database "
            f"{self.db_path} has schema version {actual_version}, "
            f"but this Manager supports up to {supported_version}. "
            "Upgrade Small Sea before opening this database."
        )


class CloudLocationMissingError(CloudStorageRequiredError):
    reason = "cloud_location_missing"


class CoreRouteNotReadyError(CloudStorageRequiredError):
    """This device has not announced the team's current Core allocation.

    An invitation copies the route into its token, and no later setup can
    change a token someone already holds.
    """

    reason = "core_route_not_ready"


class BerthSourceAmbiguousError(CloudStorageRequiredError):
    """More than one live allocation names this berth.

    Raised instead of picking one. Which row a provider operation would have
    used is exactly what nothing local is entitled to decide.
    """

    reason = "berth_source_ambiguous"


class UnknownCloudProtocolError(ValueError):
    """Account registration named a protocol this build does not support."""

    def __init__(self, protocol: str):
        self.protocol = protocol
        super().__init__(
            f"Unknown protocol: {protocol}. "
            f"Supported: {', '.join(SUPPORTED_CLOUD_PROTOCOLS)}"
        )


def _serialize_cert(cert: KeyCertificate) -> dict:
    return {
        "cert_id": cert.cert_id.hex(),
        "cert_type": cert.cert_type.value,
        "team_id": cert.team_id.hex() if cert.team_id is not None else None,
        "subject_key_id": cert.subject_key_id.hex(),
        "subject_public_key": cert.subject_public_key.hex(),
        "issuer_key_id": cert.issuer_key_id.hex(),
        "issuer_participant_id": cert.issuer_participant_id.hex(),
        "issued_at_iso": cert.issued_at_iso,
        "claims": cert.claims,
        "signature": cert.signature.hex(),
    }


def _deserialize_cert(data: dict) -> KeyCertificate:
    return KeyCertificate(
        cert_id=bytes.fromhex(data["cert_id"]),
        cert_type=parse_cert_type(data["cert_type"]),
        team_id=bytes.fromhex(data["team_id"]) if data.get("team_id") else None,
        subject_key_id=bytes.fromhex(data["subject_key_id"]),
        subject_public_key=bytes.fromhex(data["subject_public_key"]),
        issuer_key_id=bytes.fromhex(data["issuer_key_id"]),
        issuer_participant_id=bytes.fromhex(data["issuer_participant_id"]),
        issued_at_iso=data["issued_at_iso"],
        claims=data["claims"],
        signature=bytes.fromhex(data["signature"]),
    )


def _fake_enclave_dir(root_dir, participant_hex) -> pathlib.Path:
    return pathlib.Path(root_dir) / "Participants" / participant_hex / "FakeEnclave"


def _bootstrap_state_dir(root_dir) -> pathlib.Path:
    return pathlib.Path(root_dir) / ".small-sea-manager"


def _bootstrap_fake_enclave_dir(root_dir) -> pathlib.Path:
    return _bootstrap_state_dir(root_dir) / "FakeEnclave"


def _bootstrap_state_path(root_dir) -> pathlib.Path:
    return _bootstrap_state_dir(root_dir) / "pending_identity_join.json"


def _team_device_key_path(root_dir, participant_hex, team_id: bytes, device_id: bytes) -> pathlib.Path:
    return _fake_enclave_dir(root_dir, participant_hex) / (
        f"team-device-{team_id.hex()}-{device_id.hex()}.key"
    )


def _workhorse_signing_key_path(
    root_dir, participant_hex, device_id: bytes, berth_id: bytes
) -> pathlib.Path:
    return _fake_enclave_dir(root_dir, participant_hex) / (
        f"workhorse-{device_id.hex()}-{berth_id.hex()}.key"
    )


def _note_to_self_device_encryption_key_path(root_dir, participant_hex, device_id: bytes) -> pathlib.Path:
    return _fake_enclave_dir(root_dir, participant_hex) / f"device-{device_id.hex()}-enc.key"


def _note_to_self_device_signing_key_path(root_dir, participant_hex, device_id: bytes) -> pathlib.Path:
    return _fake_enclave_dir(root_dir, participant_hex) / f"device-{device_id.hex()}-sign.key"


def _bootstrap_pending_device_encryption_key_path(root_dir, device_id: bytes) -> pathlib.Path:
    return _bootstrap_fake_enclave_dir(root_dir) / f"pending-device-{device_id.hex()}-enc.key"


def _bootstrap_pending_device_signing_key_path(root_dir, device_id: bytes) -> pathlib.Path:
    return _bootstrap_fake_enclave_dir(root_dir) / f"pending-device-{device_id.hex()}-sign.key"


def _current_device_row(conn):
    row = conn.execute(
        """
        SELECT
            ud.id,
            ud.bootstrap_encryption_key,
            ud.signing_key,
            ndks.encryption_private_key_ref,
            ndks.signing_private_key_ref,
            ud.label
        FROM user_device ud
        JOIN local.note_to_self_device_key_secret ndks
          ON ndks.device_id = ud.id
        ORDER BY ud.id
        LIMIT 1
        """
    ).fetchone()
    if row is None:
        raise ValueError("No local device registered in user_device")
    return row


def _write_local_secret(path: pathlib.Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value)


def _read_local_secret(path: pathlib.Path) -> bytes:
    return path.read_bytes()


def _participant_key_from_public(public_key: bytes) -> ParticipantKey:
    key_id = key_id_from_public(public_key)
    return ParticipantKey(
        key_id=key_id,
        public_key=public_key,
        protection_level=ProtectionLevel.DAILY,
        created_at_iso=datetime.now(timezone.utc).isoformat(),
    )


def _linked_team_bootstrap_session_row(root_dir, participant_hex: str, bootstrap_id: bytes):
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            """
            SELECT bootstrap_id, team_id, device_id, team_device_public_key,
                   team_device_private_key, x3dh_identity_dh_public_key,
                   x3dh_identity_dh_private_key, x3dh_identity_signing_public_key,
                   x3dh_identity_signing_private_key, signed_prekey_id,
                   signed_prekey_public_key, signed_prekey_private_key,
                   one_time_prekey_id, one_time_prekey_public_key,
                   one_time_prekey_private_key, ratchet_state_json, finalized_at,
                   response_payload_json, created_at
            FROM linked_team_bootstrap_session
            WHERE bootstrap_id = ?
            """,
            (bootstrap_id,),
        ).fetchone()


def _open_linked_team_bootstrap_session_for_team(root_dir, participant_hex: str, team_id: bytes):
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            """
            SELECT bootstrap_id, team_id, device_id, team_device_public_key,
                   team_device_private_key, x3dh_identity_dh_public_key,
                   x3dh_identity_dh_private_key, x3dh_identity_signing_public_key,
                   x3dh_identity_signing_private_key, signed_prekey_id,
                   signed_prekey_public_key, signed_prekey_private_key,
                   one_time_prekey_id, one_time_prekey_public_key,
                   one_time_prekey_private_key, ratchet_state_json, finalized_at,
                   response_payload_json, created_at
            FROM linked_team_bootstrap_session
            WHERE team_id = ? AND finalized_at IS NULL
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (team_id,),
        ).fetchone()


def _store_linked_team_bootstrap_session(
    root_dir,
    participant_hex: str,
    *,
    bootstrap_id: bytes,
    team_id: bytes,
    device_id: bytes,
    team_device_public_key: bytes,
    team_device_private_key: bytes | None,
    x3dh_identity: IdentityKeyPair,
    signed_prekey: SignedPrekey,
    signed_prekey_private_key: bytes,
    one_time_prekey: OneTimePrekey | None,
    one_time_prekey_private_key: bytes | None,
    ratchet_state: RatchetState | None = None,
    finalized_at: str | None = None,
    response_payload_json: str | None = None,
) -> None:
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO linked_team_bootstrap_session (
                bootstrap_id,
                team_id,
                device_id,
                team_device_public_key,
                team_device_private_key,
                x3dh_identity_dh_public_key,
                x3dh_identity_dh_private_key,
                x3dh_identity_signing_public_key,
                x3dh_identity_signing_private_key,
                signed_prekey_id,
                signed_prekey_public_key,
                signed_prekey_private_key,
                one_time_prekey_id,
                one_time_prekey_public_key,
                one_time_prekey_private_key,
                ratchet_state_json,
                finalized_at,
                response_payload_json,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                bootstrap_id,
                team_id,
                device_id,
                team_device_public_key,
                team_device_private_key,
                x3dh_identity.dh_public_key,
                x3dh_identity.dh_private_key,
                x3dh_identity.signing_public_key,
                x3dh_identity.signing_private_key,
                signed_prekey.prekey_id,
                signed_prekey.public_key,
                signed_prekey_private_key,
                one_time_prekey.prekey_id if one_time_prekey is not None else None,
                one_time_prekey.public_key if one_time_prekey is not None else None,
                one_time_prekey_private_key,
                _serialize_ratchet_state(ratchet_state) if ratchet_state is not None else None,
                finalized_at,
                response_payload_json,
                _now_iso(),
            ),
        )
        conn.commit()


def _update_linked_team_bootstrap_session(
    root_dir,
    participant_hex: str,
    bootstrap_id: bytes,
    *,
    ratchet_state: RatchetState | None = None,
    one_time_prekey_private_key: bytes | None | object = ...,
    finalized_at: str | None | object = ...,
    response_payload_json: str | None | object = ...,
) -> None:
    assignments = []
    values: list[object] = []
    if ratchet_state is not None:
        assignments.append("ratchet_state_json = ?")
        values.append(_serialize_ratchet_state(ratchet_state))
    if one_time_prekey_private_key is not ...:
        assignments.append("one_time_prekey_private_key = ?")
        values.append(one_time_prekey_private_key)
    if finalized_at is not ...:
        assignments.append("finalized_at = ?")
        values.append(finalized_at)
    if response_payload_json is not ...:
        assignments.append("response_payload_json = ?")
        values.append(response_payload_json)
    if not assignments:
        return
    values.append(bootstrap_id)
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        conn.execute(
            f"UPDATE linked_team_bootstrap_session SET {', '.join(assignments)} "
            "WHERE bootstrap_id = ?",
            values,
        )
        conn.commit()


def _store_pending_linked_team_bootstrap(
    root_dir,
    participant_hex: str,
    *,
    bootstrap_id: bytes,
    team_id: bytes,
    peer_device_id: bytes,
    peer_team_device_public_key: bytes,
    bootstrap_bundle: str,
    core_head: str,
    sender_chain_id: bytes,
) -> None:
    # Intentionally retained after finalize for create-side store-and-replay.
    # Cleanup of completed breadcrumbs is deferred for now.
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO pending_linked_team_bootstrap (
                bootstrap_id, team_id, peer_device_id, peer_team_device_public_key,
                bootstrap_bundle, created_at, core_head, sender_chain_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                bootstrap_id,
                team_id,
                peer_device_id,
                peer_team_device_public_key,
                bootstrap_bundle,
                _now_iso(),
                core_head,
                sender_chain_id,
            ),
        )
        conn.commit()


def _load_pending_linked_team_bootstrap(root_dir, participant_hex: str, bootstrap_id: bytes):
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            """
            SELECT bootstrap_id, team_id, peer_device_id, peer_team_device_public_key,
                   bootstrap_bundle, created_at
            FROM pending_linked_team_bootstrap
            WHERE bootstrap_id = ?
            """,
            (bootstrap_id,),
        ).fetchone()


def _clear_pending_linked_team_bootstrap(root_dir, participant_hex: str, bootstrap_id: bytes) -> None:
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        conn.execute(
            "DELETE FROM pending_linked_team_bootstrap WHERE bootstrap_id = ?",
            (bootstrap_id,),
        )
        conn.commit()


def _distribution_matches_record(distribution, record) -> bool:
    return (
        record.group_id == distribution.group_id
        and record.sender_device_key_id == distribution.sender_device_key_id
        and record.chain_id == distribution.sender_chain_id
        and record.iteration == distribution.iteration
        and record.chain_key == distribution.chain_key
        and record.signing_public_key == distribution.signing_public_key
    )


def _pending_bootstrap_matches_request(
    pending,
    *,
    team_id: bytes,
    peer_device_id: bytes,
    peer_team_device_public_key: bytes,
) -> bool:
    return (
        pending["team_id"] == team_id
        and pending["peer_device_id"] == peer_device_id
        and pending["peer_team_device_public_key"] == peer_team_device_public_key
    )


# Distributions use the signed prekey alone, so two senders can build them
# from one published bundle. After a rotation this device keeps the previous
# signed prekey's private key for this long, so distributions built from the
# older bundle still decrypt; then it deletes the key.
REDISTRIBUTION_SIGNED_PREKEY_GRACE = timedelta(days=30)


def _redistribution_prekey_state_row(root_dir, participant_hex: str, team_id: bytes):
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            """
            SELECT team_id,
                   identity_dh_public_key,
                   identity_dh_private_key,
                   identity_signing_public_key,
                   identity_signing_private_key,
                   signed_prekey_id,
                   signed_prekey_public_key,
                   signed_prekey_private_key,
                   signed_prekey_signature,
                   published_at,
                   updated_at
            FROM redistribution_prekey_state
            WHERE team_id = ?
            """,
            (team_id,),
        ).fetchone()


def _store_redistribution_prekey_state(
    root_dir,
    participant_hex: str,
    *,
    team_id: bytes,
    identity: IdentityKeyPair,
    signed_prekey: SignedPrekey,
    signed_prekey_private_key: bytes,
    published_at: str | None = None,
) -> None:
    now = _now_iso()
    published = published_at or now
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO redistribution_prekey_state (
                team_id,
                identity_dh_public_key,
                identity_dh_private_key,
                identity_signing_public_key,
                identity_signing_private_key,
                signed_prekey_id,
                signed_prekey_public_key,
                signed_prekey_private_key,
                signed_prekey_signature,
                published_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                team_id,
                identity.dh_public_key,
                identity.dh_private_key,
                identity.signing_public_key,
                identity.signing_private_key,
                signed_prekey.prekey_id,
                signed_prekey.public_key,
                signed_prekey_private_key,
                signed_prekey.signature,
                published,
                now,
            ),
        )
        conn.commit()


def _retire_redistribution_signed_prekey(conn, team_id: bytes, state_row) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO redistribution_retired_signed_prekey (
            team_id, signed_prekey_id, signed_prekey_public_key, signed_prekey_private_key, retired_at
        ) VALUES (?, ?, ?, ?, ?)
        """,
        (
            team_id,
            state_row["signed_prekey_id"],
            state_row["signed_prekey_public_key"],
            state_row["signed_prekey_private_key"],
            _now_iso(),
        ),
    )


def _prune_retired_redistribution_signed_prekeys(conn, team_id: bytes) -> None:
    """Delete retired signed prekeys whose grace period has passed."""
    cutoff = datetime.now(timezone.utc) - REDISTRIBUTION_SIGNED_PREKEY_GRACE
    expired = [
        (team_id, prekey_id)
        for prekey_id, retired_at in conn.execute(
            "SELECT signed_prekey_id, retired_at FROM redistribution_retired_signed_prekey WHERE team_id = ?",
            (team_id,),
        )
        if datetime.fromisoformat(retired_at) < cutoff
    ]
    conn.executemany(
        "DELETE FROM redistribution_retired_signed_prekey WHERE team_id = ? AND signed_prekey_id = ?",
        expired,
    )


def _redistribution_signed_prekey_pair(
    root_dir, participant_hex: str, team_id: bytes, prekey_id: bytes,
) -> tuple[bytes, bytes] | None:
    """This signed prekey's (public, private) keys, if it is current or retired within the grace period.

    Every lookup deletes expired retired keys, including lookups of the current key.
    """
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        _prune_retired_redistribution_signed_prekeys(conn, team_id)
        conn.commit()
    state_row = _redistribution_prekey_state_row(root_dir, participant_hex, team_id)
    if state_row is not None and state_row["signed_prekey_id"] == prekey_id:
        return state_row["signed_prekey_public_key"], state_row["signed_prekey_private_key"]
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        row = conn.execute(
            """
            SELECT signed_prekey_public_key, signed_prekey_private_key
            FROM redistribution_retired_signed_prekey
            WHERE team_id = ? AND signed_prekey_id = ?
            """,
            (team_id, prekey_id),
        ).fetchone()
    return None if row is None else (row[0], row[1])


def _ensure_redistribution_prekey_material(
    root_dir,
    participant_hex: str,
    *,
    team_id: bytes,
    refresh: bool = False,
) -> tuple[IdentityKeyPair, SignedPrekey, bytes]:
    state_row = _redistribution_prekey_state_row(root_dir, participant_hex, team_id)
    if state_row is None:
        identity = generate_identity_key_pair()
        signed_prekey, signed_prekey_private_key = generate_signed_prekey(
            identity.signing_private_key
        )
        _store_redistribution_prekey_state(
            root_dir,
            participant_hex,
            team_id=team_id,
            identity=identity,
            signed_prekey=signed_prekey,
            signed_prekey_private_key=signed_prekey_private_key,
        )
        return identity, signed_prekey, signed_prekey_private_key

    identity = IdentityKeyPair(
        dh_public_key=state_row["identity_dh_public_key"],
        dh_private_key=state_row["identity_dh_private_key"],
        signing_public_key=state_row["identity_signing_public_key"],
        signing_private_key=state_row["identity_signing_private_key"],
    )
    if refresh:
        signed_prekey, signed_prekey_private_key = generate_signed_prekey(
            identity.signing_private_key
        )
        with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
            _retire_redistribution_signed_prekey(conn, team_id, state_row)
            _prune_retired_redistribution_signed_prekeys(conn, team_id)
            conn.commit()
        _store_redistribution_prekey_state(
            root_dir,
            participant_hex,
            team_id=team_id,
            identity=identity,
            signed_prekey=signed_prekey,
            signed_prekey_private_key=signed_prekey_private_key,
        )
        return identity, signed_prekey, signed_prekey_private_key

    signed_prekey = SignedPrekey(
        prekey_id=state_row["signed_prekey_id"],
        public_key=state_row["signed_prekey_public_key"],
        signature=state_row["signed_prekey_signature"],
    )
    return identity, signed_prekey, state_row["signed_prekey_private_key"]


def _ensure_device_prekey_bundle_table(conn) -> None:
    conn.execute(
        text(
            "CREATE TABLE IF NOT EXISTS device_prekey_bundle ("
            "device_key_id BLOB PRIMARY KEY, "
            "prekey_bundle_json TEXT NOT NULL, "
            "published_at TEXT NOT NULL, "
            "FOREIGN KEY (device_key_id) REFERENCES team_device(device_key_id) ON DELETE CASCADE)"
        )
    )


def _signed_device_prekey_bundle(
    *,
    team_id: bytes,
    device_key_id: bytes,
    prekey_bundle: PrekeyBundle,
    private_key: bytes,
    published_at: str,
    generation: int,
) -> dict:
    # The device advances generation each time it replaces its bundle, so Core
    # integration can tell a newer bundle from a replayed older one without
    # trusting the publisher's clock.
    payload = {
        "version": 2,
        "team_id": team_id.hex(),
        "device_key_id": device_key_id.hex(),
        "generation": generation,
        "published_at": published_at,
        "prekey_bundle": _serialize_prekey_bundle(prekey_bundle),
    }
    return {
        "payload": payload,
        "signature": _sign_bytes(private_key, _device_prekey_bundle_bytes(payload)).hex(),
    }


def _first_device_prekey_bundle(
    root_dir, participant_hex, *, team_id: bytes, public_key: bytes, private_key: bytes,
) -> dict:
    """This device's first signed prekey bundle, for another device to publish for it.

    The bundle carries the prekey's stored date, so building it again gives the
    same bytes.
    """
    device_key_id = key_id_from_public(public_key)
    identity, signed_prekey, _signed_prekey_private_key = _ensure_redistribution_prekey_material(
        root_dir, participant_hex, team_id=team_id,
    )
    return _signed_device_prekey_bundle(
        team_id=team_id, device_key_id=device_key_id,
        # No one-time prekeys: distributions use the signed prekey alone.
        prekey_bundle=build_prekey_bundle(
            participant_id=device_key_id, identity=identity,
            signed_prekey=signed_prekey, one_time_prekeys=[],
        ),
        private_key=private_key,
        published_at=_redistribution_prekey_state_row(root_dir, participant_hex, team_id)["published_at"],
        generation=1,
    )


def _device_prekey_bundle_bytes(payload: dict) -> bytes:
    return b"SmallSea/device-prekey-bundle/v1\x00" + _json_bytes(payload)


def _upsert_device_prekey_bundle(
    conn,
    *,
    device_key_id: bytes,
    signed_bundle: dict,
    published_at: str,
) -> None:
    _ensure_device_prekey_bundle_table(conn)
    conn.execute(
        text(
            "INSERT OR REPLACE INTO device_prekey_bundle "
            "(device_key_id, prekey_bundle_json, published_at) "
            "VALUES (:device_key_id, :prekey_bundle_json, :published_at)"
        ),
        {
            "device_key_id": device_key_id,
            "prekey_bundle_json": json.dumps(
                signed_bundle,
                sort_keys=True,
            ),
            "published_at": published_at,
        },
    )


def _verified_device_prekey_bundle(
    bundle_json: str, device_key_id: bytes, *, team_id: bytes, trusted_public_key: bytes,
) -> tuple[PrekeyBundle, int]:
    """Check a stored bundle against its device's trusted key.

    Returns the bundle and its signed generation; raises ValueError for
    anything that does not verify.
    """
    try:
        wrapper = json.loads(bundle_json)
        payload = wrapper["payload"]
        if (
            type(payload["version"]) is not int
            or payload["version"] != 2
            or payload["team_id"] != team_id.hex()
            or payload["device_key_id"] != device_key_id.hex()
            or key_id_from_public(trusted_public_key) != device_key_id
            or not _verify_signature(
                trusted_public_key,
                _device_prekey_bundle_bytes(payload),
                bytes.fromhex(wrapper["signature"]),
            )
        ):
            raise ValueError("Invalid device prekey bundle binding")
        generation = payload["generation"]
        if type(generation) is not int or generation < 1:
            raise ValueError("Invalid device prekey bundle generation")
        if type(payload["published_at"]) is not str:
            raise ValueError("Invalid device prekey bundle time")
        bundle = _deserialize_prekey_bundle(payload["prekey_bundle"])
        if bundle.participant_id != device_key_id:
            raise ValueError("Invalid device prekey bundle participant")
        return bundle, generation
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid signed device prekey bundle") from exc


def _load_device_prekey_bundle(
    conn, device_key_id: bytes, *, team_id: bytes, trusted_public_key: bytes,
) -> PrekeyBundle | None:
    _ensure_device_prekey_bundle_table(conn)
    row = conn.execute(
        text(
            "SELECT prekey_bundle_json FROM device_prekey_bundle WHERE device_key_id = :device_key_id"
        ),
        {"device_key_id": device_key_id},
    ).fetchone()
    if row is None:
        return None
    bundle, _generation = _verified_device_prekey_bundle(
        row[0], device_key_id, team_id=team_id, trusted_public_key=trusted_public_key,
    )
    return bundle


def _next_device_prekey_generation(conn, device_key_id: bytes) -> int:
    """One past the generation of this device's current bundle row, or 1 if it has none."""
    _ensure_device_prekey_bundle_table(conn)
    row = conn.execute(
        text("SELECT prekey_bundle_json FROM device_prekey_bundle WHERE device_key_id = :device_key_id"),
        {"device_key_id": device_key_id},
    ).fetchone()
    if row is None:
        return 1
    try:
        generation = json.loads(row[0])["payload"]["generation"]
    except (KeyError, TypeError, ValueError):
        return 1
    return generation + 1 if type(generation) is int and generation >= 1 else 1


def _merge_device_prekey_bundle(
    conn, device_key_id: bytes, bundle_json: str, *, team_id: bytes, trusted_public_key: bytes,
) -> bool:
    """Store a teammate's bundle from another Core if it is the newest valid one.

    One row per device, so a copy that does not verify, or is not newer than a
    local row that does, is dropped rather than allowed to replace a usable
    bundle. Returns True when the incoming bundle was stored.
    """
    try:
        _bundle, incoming_generation = _verified_device_prekey_bundle(
            bundle_json, device_key_id, team_id=team_id, trusted_public_key=trusted_public_key,
        )
    except ValueError:
        return False
    _ensure_device_prekey_bundle_table(conn)
    row = conn.execute(
        text("SELECT prekey_bundle_json FROM device_prekey_bundle WHERE device_key_id = :device_key_id"),
        {"device_key_id": device_key_id},
    ).fetchone()
    if row is not None:
        try:
            _local, local_generation = _verified_device_prekey_bundle(
                row[0], device_key_id, team_id=team_id, trusted_public_key=trusted_public_key,
            )
        except ValueError:
            local_generation = None
        if local_generation is not None and incoming_generation <= local_generation:
            return False
    _upsert_device_prekey_bundle(
        conn,
        device_key_id=device_key_id,
        signed_bundle=json.loads(bundle_json),
        published_at=json.loads(bundle_json)["payload"]["published_at"],
    )
    return True


_DEFAULT_ADMISSION_QUORUM = 1
_DEFAULT_PROPOSAL_EXPIRY_SECONDS = 7 * 24 * 60 * 60


def _sha256_bytes(payload: bytes) -> bytes:
    return hashlib.sha256(payload).digest()


def _team_head_commit(team_sync_dir: pathlib.Path) -> str:
    head = _Repo(team_sync_dir / ".git", team_sync_dir).head()
    if head is None:
        raise ValueError("Team repo has no HEAD commit")
    return head


def _team_setting(conn, key: str, default: str) -> str:
    row = conn.execute(
        text("SELECT value FROM team_setting WHERE key = :key"),
        {"key": key},
    ).fetchone()
    return row[0] if row is not None else default


def set_team_admission_policy(
    root_dir,
    participant_hex,
    team_name,
    *,
    quorum: int | None = None,
    proposal_expiry_seconds: int | None = None,
) -> None:
    team_db_path = _team_db_path(root_dir, participant_hex, team_name)
    ensure_team_db_schema(team_db_path)
    engine = _sqlite_engine(team_db_path)
    try:
        with engine.begin() as conn:
            if quorum is not None:
                if quorum < 1:
                    raise ValueError("admission quorum must be at least 1")
                conn.execute(
                    text(
                        "INSERT OR REPLACE INTO team_setting (key, value) VALUES "
                        "('admission_quorum', :value)"
                    ),
                    {"value": str(quorum)},
                )
            if proposal_expiry_seconds is not None:
                if proposal_expiry_seconds <= 0:
                    raise ValueError("proposal expiry must be positive")
                conn.execute(
                    text(
                        "INSERT OR REPLACE INTO team_setting (key, value) VALUES "
                        "('proposal_expiry_seconds', :value)"
                    ),
                    {"value": str(proposal_expiry_seconds)},
                )
    finally:
        engine.dispose()


def _team_admission_policy(conn) -> tuple[int, int]:
    quorum = int(_team_setting(conn, "admission_quorum", str(_DEFAULT_ADMISSION_QUORUM)))
    expiry = int(
        _team_setting(
            conn,
            "proposal_expiry_seconds",
            str(_DEFAULT_PROPOSAL_EXPIRY_SECONDS),
        )
    )
    return quorum, expiry


def _proposal_expiry(now: datetime, expiry_seconds: int) -> str:
    return datetime.fromtimestamp(now.timestamp() + expiry_seconds, timezone.utc).isoformat()


# --- Admission preset <-> mode-plan translation -------------------------------
#
# Presets are presentation strings translated to the per-berth expansion rule
# at the UI boundary (see architecture.md: presets "are not protocol state").
# The rule stores `automatic`/`proposal-only` values, not preset names, and is
# indifferent to which berths exist at expansion time.
_PRESET_MODE_PLANS: dict[str, dict[str, str]] = {
    "steward": {"core_mode": "automatic", "other_mode": "automatic"},
    "contributor": {"core_mode": "proposal-only", "other_mode": "automatic"},
}


def mode_plan_for_preset(preset: str) -> dict[str, str]:
    try:
        return dict(_PRESET_MODE_PLANS[preset])
    except KeyError:
        raise ValueError(f"Unknown invitation preset: {preset!r}")


def preset_for_mode_plan(plan: dict[str, str] | None) -> str | None:
    for preset, expansion in _PRESET_MODE_PLANS.items():
        if plan == expansion:
            return preset
    return None


def _validate_mode_plan(plan) -> None:
    if (
        not isinstance(plan, dict)
        or set(plan) != {"core_mode", "other_mode"}
        or not all(mode in ("automatic", "proposal-only") for mode in plan.values())
    ):
        raise ValueError(f"Invalid mode plan: {plan!r}")


class AmbiguousCoreBerthError(ValueError):
    """More than one Core berth row exists in a team DB.

    Both sides of the invitation flow resolve the Core berth independently, so
    an ambiguous join lets them pick different rows and fail the route binding
    confusingly. Surface the ambiguity instead of choosing arbitrarily.
    """

    def __init__(self, count: int):
        self.count = count
        super().__init__(
            f"core_berth_ambiguous: {count} SmallSeaCollectiveCore berth rows in team DB"
        )


class MissingCoreBerthError(ValueError):
    """No SmallSeaCollectiveCore berth row exists in a team DB.

    The team view reports each teammate's route to that exact berth, so an
    unresolvable coordinate is a broken team DB, not a team in which every
    teammate happens to lack an announcement.
    """

    def __init__(self):
        super().__init__("core_berth_missing: no SmallSeaCollectiveCore berth row in team DB")


def _single_berth_id_for_app(conn, app_name) -> bytes | None:
    """Return the team berth of `app_name`, or None if the app has none.

    Uniqueness is decided on app rows, not berths: two same-named apps are
    ambiguous even when only one has a berth, which is how the Hub reads them.
    """
    app_rows = conn.execute(
        text("SELECT id FROM app WHERE name = :name"), {"name": app_name}
    ).fetchall()
    if len(app_rows) > 1:
        raise ValueError(f"App name '{app_name}' is ambiguous in this team")
    if not app_rows:
        return None
    rows = conn.execute(
        text("SELECT id FROM team_app_berth WHERE app_id = :app_id"),
        {"app_id": app_rows[0][0]},
    ).fetchall()
    if len(rows) > 1:
        raise ValueError(f"Multiple berths found for app '{app_name}'")
    return rows[0][0] if rows else None


def _core_berth_id(conn) -> bytes | None:
    rows = conn.execute(
        text(
            "SELECT tab.id FROM team_app_berth tab "
            "JOIN app a ON a.id = tab.app_id "
            "WHERE a.name = 'SmallSeaCollectiveCore'"
        )
    ).fetchall()
    if not rows:
        return None
    if len(rows) > 1:
        raise AmbiguousCoreBerthError(len(rows))
    return rows[0][0]


# --- Constitution record envelope + admission record builders -----------------
#
# All four admission record types (proposal/acceptance/endorsement/finalization)
# share this envelope prefix and go through wrasse_trust.constitution -- no
# admission-local canonical-bytes idiom. See Documentation/team-constitution.md.


def _record_envelope_fields(
    *,
    record_type: str,
    author_teammate_id: bytes,
    author_device_key_id: bytes,
    created_at: str,
    anchor_commit: str | None,
    constitution_digest: bytes | None,
    schema_version: int = 1,
) -> dict:
    return {
        "record_type": record_type,
        "author_teammate_id": author_teammate_id.hex(),
        "author_device_key_id": author_device_key_id.hex(),
        "created_at": created_at,
        "anchor_commit": anchor_commit,
        "constitution_digest": constitution_digest.hex() if constitution_digest is not None else None,
        "schema_version": schema_version,
    }


def _acceptance_signed_fields(
    *,
    envelope: dict,
    subject_record_id: bytes,
    nonce: bytes,
    invitee_device_public_key: bytes,
    invitee_bootstrap_key: bytes,
) -> dict:
    return {
        **envelope,
        "subject_record_id": subject_record_id.hex(),
        "nonce": nonce.hex(),
        "invitee_device_public_key": invitee_device_public_key.hex(),
        "invitee_bootstrap_key": invitee_bootstrap_key.hex(),
    }


def _load_proposal_row(conn, record_id: bytes):
    row = conn.execute(
        text(
            "SELECT record_id, author_teammate_id, author_device_key_id, created_at, "
            "anchor_commit, constitution_digest, constitution_snapshot_json, nonce, team_id, "
            "invitee_teammate_id, invitee_label_commitment, expires_at, signature, "
            "invitee_label_payload, mode_plan "
            "FROM admission_proposal WHERE record_id = :record_id"
        ),
        {"record_id": record_id},
    ).fetchone()
    if row is None:
        raise ValueError("Admission proposal not found")
    return row


def _load_acceptance_row(conn, subject_record_id: bytes):
    return conn.execute(
        text(
            "SELECT record_id, record_type, author_teammate_id, author_device_key_id, "
            "created_at, anchor_commit, constitution_digest, schema_version, subject_record_id, "
            "nonce, invitee_device_public_key, invitee_bootstrap_key, signature "
            "FROM admission_acceptance WHERE subject_record_id = :sid"
        ),
        {"sid": subject_record_id},
    ).fetchone()


def _acceptance_canonical_from_row(row) -> bytes:
    envelope = {
        "record_type": row[1],
        "author_teammate_id": row[2].hex(),
        "author_device_key_id": row[3].hex(),
        "created_at": row[4],
        "anchor_commit": row[5],
        "constitution_digest": row[6].hex() if row[6] is not None else None,
        "schema_version": row[7],
    }
    return canonical_constitution_bytes(
        _acceptance_signed_fields(
            envelope=envelope,
            subject_record_id=row[8],
            nonce=row[9],
            invitee_device_public_key=row[10],
            invitee_bootstrap_key=row[11],
        )
    )


def _endorsement_count(conn, subject_record_id: bytes) -> int:
    """Raw row count, for display (event feed) only. Quorum decisions must use
    _count_valid_endorsements: merged rows are unverified until then.
    """
    row = conn.execute(
        text("SELECT COUNT(*) FROM endorsement WHERE subject_record_id = :sid"),
        {"sid": subject_record_id},
    ).fetchone()
    return int(row[0]) if row is not None else 0


# --- Decision-point record verification ----------------------------------- #
#
# Admission rows arrive by git merge as well as by local INSERT, so every
# decision (endorse, finalize) re-verifies the rows it acts on instead of
# trusting the table. This is one-hop verification: each record is checked
# against the proposal's signed snapshot and the device keys it names, not
# chain-followed back to the team's genesis -- that is the anchor_frontier
# work (#166) and the projection rebuild (#167).


def _device_public_key_for(conn, device_key_id: bytes) -> bytes | None:
    row = conn.execute(
        text("SELECT public_key FROM team_device WHERE device_key_id = :id"),
        {"id": device_key_id},
    ).fetchone()
    return row[0] if row is not None else None


def _proposal_canonical_from_row(row) -> bytes:
    signed = {
        **_record_envelope_fields(
            record_type="admission_proposal",
            author_teammate_id=row[1],
            author_device_key_id=row[2],
            created_at=row[3],
            anchor_commit=row[4],
            constitution_digest=row[5],
        ),
        "nonce": row[7].hex(),
        "team_id": row[8].hex(),
        "invitee_teammate_id": row[9].hex(),
        "invitee_label_commitment": row[10].hex() if row[10] is not None else None,
        "expires_at": row[11],
        "mode_plan": json.loads(row[14]) if row[14] is not None else None,
    }
    return canonical_constitution_bytes(signed)


def _verify_proposal_row(conn, proposal_row) -> None:
    """Re-verify a (possibly merged) proposal row before acting on it.

    The author's public key comes from the team_device projection, but the
    binding is authenticated: the key must hash to the signed
    author_device_key_id, so a swapped projection row cannot substitute a key.
    The device must also belong to the claimed author teammate -- checked
    against team_device rather than the proposal's own snapshot, which is
    self-referential here (a forger signs whatever snapshot they like into
    their forged row) -- so an insider cannot attribute their own signature
    to another teammate.
    """
    canonical = _proposal_canonical_from_row(proposal_row)
    if derive_record_id(canonical) != proposal_row[0]:
        raise ValueError("Proposal record_id does not match its contents")
    device_row = conn.execute(
        text("SELECT public_key, teammate_id FROM team_device WHERE device_key_id = :id"),
        {"id": proposal_row[2]},
    ).fetchone()
    if device_row is None or key_id_from_public(device_row[0]) != proposal_row[2]:
        raise ValueError("Proposal author device is not a recognized team device")
    if device_row[1] != proposal_row[1]:
        raise ValueError("Proposal author device does not belong to the author teammate")
    if not verify_constitution_record(device_row[0], canonical, proposal_row[12]):
        raise ValueError("Proposal signature is invalid")


def _verified_proposal_snapshot(proposal_row) -> dict:
    """Parse constitution_snapshot_json only after it matches the signed digest."""
    snapshot = json.loads(proposal_row[6])
    if _constitution_digest(snapshot) != proposal_row[5]:
        raise ValueError("Proposal constitution snapshot does not match its signed digest")
    return snapshot


def _verify_acceptance_row(acceptance_row, proposal_row) -> None:
    """Self-certifying re-verify of a (possibly merged) acceptance row,
    mirroring the checks complete_invitation_acceptance ran on the token."""
    embedded_key = acceptance_row[10]
    if key_id_from_public(embedded_key) != acceptance_row[3]:
        raise ValueError("Acceptance author_device_key_id does not match its embedded device key")
    canonical = _acceptance_canonical_from_row(acceptance_row)
    if derive_record_id(canonical) != acceptance_row[0]:
        raise ValueError("Acceptance record_id does not match its contents")
    if not verify_constitution_record(embedded_key, canonical, acceptance_row[12]):
        raise ValueError("Acceptance signature is invalid")
    if acceptance_row[9] != proposal_row[7]:
        raise ValueError("Acceptance nonce does not match proposal")
    if acceptance_row[2] != proposal_row[9]:
        raise ValueError("Acceptance author does not match the proposal's invitee")


def _count_valid_endorsements(conn, proposal_row, acceptance_row) -> int:
    """Quorum input: only endorsements that verify end-to-end count.

    Per row: subject_digest must be the commitment over the recorded
    acceptance, the endorsement must anchor at the proposal's own
    constitution digest, the (teammate, device) pair must be an automatic
    Core integrator in the proposal's verified snapshot, and the signature
    must verify against the device key (bound by key id, as in
    _verify_proposal_row). Distinct teammates, matching the UNIQUE dedupe.
    """
    expected_subject_digest = _sha256_bytes(_acceptance_canonical_from_row(acceptance_row))
    snapshot = _verified_proposal_snapshot(proposal_row)
    integrators = _snapshot_core_integrator_devices(conn, snapshot)
    rows = conn.execute(
        text(
            "SELECT record_id, author_teammate_id, author_device_key_id, created_at, "
            "anchor_commit, constitution_digest, subject_record_id, subject_digest, signature "
            "FROM endorsement WHERE subject_record_id = :sid"
        ),
        {"sid": proposal_row[0]},
    ).fetchall()
    valid_endorsers: set[str] = set()
    for (
        record_id,
        author_teammate_id,
        author_device_key_id,
        created_at,
        anchor_commit,
        constitution_digest,
        subject_record_id,
        subject_digest,
        signature,
    ) in rows:
        if subject_digest != expected_subject_digest:
            continue
        if constitution_digest != proposal_row[5]:
            continue
        if author_device_key_id.hex() not in integrators.get(author_teammate_id.hex(), set()):
            continue
        public_key = _device_public_key_for(conn, author_device_key_id)
        if public_key is None or key_id_from_public(public_key) != author_device_key_id:
            continue
        signed = {
            **_record_envelope_fields(
                record_type="endorsement",
                author_teammate_id=author_teammate_id,
                author_device_key_id=author_device_key_id,
                created_at=created_at,
                anchor_commit=anchor_commit,
                constitution_digest=constitution_digest,
            ),
            "subject_record_id": subject_record_id.hex(),
            "subject_digest": subject_digest.hex(),
        }
        canonical = canonical_constitution_bytes(signed)
        if derive_record_id(canonical) != record_id:
            continue
        if not verify_constitution_record(public_key, canonical, signature):
            continue
        valid_endorsers.add(author_teammate_id.hex())
    return len(valid_endorsers)


def _valid_finalization_exists(conn, record_id: bytes) -> bool:
    """True iff some finalization row for this proposal verifies one-hop.

    Bare row presence must not be terminal: a forged merged finalization would
    otherwise freeze the proposal ("already finalized") and report success in
    the UI while no projections exist. There is no UNIQUE(subject_record_id)
    on `finalization`, so invalid rows are simply ignored and a legitimate
    finalization can be appended alongside them.

    Checked per row: recomputed record_id, signature via the key-id-bound
    device key, author == the proposal's author (the inviter-only finalization
    rule), the author device linked to that teammate in the proposal's
    digest-bound snapshot (an insider must not attribute their own signature
    to the inviter -- and a legitimate finalizer's device is always in the
    proposal snapshot, since any later device change drift-refuses the
    proposal), and subject_digest == the recorded acceptance's commitment.
    Deliberately NOT checked: constitution_digest equality with the proposal
    (a legitimate finalization anchors the post-projection snapshot, which
    always differs). For proposals with a signed quorum, count the distinct
    verified endorsements against that original threshold.
    """
    rows = conn.execute(
        text(
            "SELECT record_id, author_teammate_id, author_device_key_id, created_at, "
            "anchor_commit, constitution_digest, subject_record_id, subject_digest, "
            "endorsement_count, signature "
            "FROM finalization WHERE subject_record_id = :sid"
        ),
        {"sid": record_id},
    ).fetchall()
    if not rows:
        return False
    proposal_row = _load_proposal_row(conn, record_id)
    try:
        # The proposal row itself must verify before its author/snapshot can
        # vouch for anything: record_id is a *stored* column, so its binding
        # to the row's content only exists where this check runs. Without it,
        # an in-place UPDATE (same PK, swapped author, self-consistent crafted
        # digest+snapshot) re-roots the device binding at attacker-chosen data.
        # Degrade to False, never raise: status display must survive tampered
        # rows, and the fall-through (drift/awaiting) refuses conservatively.
        _verify_proposal_row(conn, proposal_row)
        snapshot = _verified_proposal_snapshot(proposal_row)
    except ValueError:
        return False
    author_teammate_id = proposal_row[1]
    author_devices = set(
        snapshot.get("teammate_devices", {}).get(author_teammate_id.hex(), [])
    )
    acceptance_row = _load_acceptance_row(conn, record_id)
    if acceptance_row is None:
        return False
    # Older finalized proposals have no signed quorum to replay.
    if "admission_quorum" in snapshot:
        quorum = snapshot["admission_quorum"]
        if type(quorum) is not int or quorum < 1:
            return False
        if _count_valid_endorsements(conn, proposal_row, acceptance_row) < quorum:
            return False
    expected_subject_digest = _sha256_bytes(_acceptance_canonical_from_row(acceptance_row))
    for (
        fin_record_id,
        fin_author_teammate_id,
        fin_author_device_key_id,
        created_at,
        anchor_commit,
        constitution_digest,
        subject_record_id,
        subject_digest,
        endorsement_count,
        signature,
    ) in rows:
        if fin_author_teammate_id != author_teammate_id:
            continue
        if fin_author_device_key_id.hex() not in author_devices:
            continue
        if subject_digest != expected_subject_digest:
            continue
        public_key = _device_public_key_for(conn, fin_author_device_key_id)
        if public_key is None or key_id_from_public(public_key) != fin_author_device_key_id:
            continue
        signed = {
            **_record_envelope_fields(
                record_type="finalization",
                author_teammate_id=fin_author_teammate_id,
                author_device_key_id=fin_author_device_key_id,
                created_at=created_at,
                anchor_commit=anchor_commit,
                constitution_digest=constitution_digest,
            ),
            "subject_record_id": subject_record_id.hex(),
            "subject_digest": subject_digest.hex(),
            "endorsement_count": endorsement_count,
        }
        canonical = canonical_constitution_bytes(signed)
        if derive_record_id(canonical) != fin_record_id:
            continue
        if not verify_constitution_record(public_key, canonical, signature):
            continue
        return True
    return False


def _admission_status(conn, *, record_id: bytes, constitution_digest: bytes, expires_at: str) -> str:
    """Compute a proposal's status purely from which records/projections exist.

    Never mutates: expiry and governance drift produce a computed status here,
    and a refusal (not an UPDATE) at endorsement/finalization time.
    """
    # Finalized must be decided before drift: a legitimate finalization changes
    # the constitution, so the live digest never matches the proposal's again.
    if _valid_finalization_exists(conn, record_id):
        return "finalized"
    if conn.execute(
        text("SELECT 1 FROM admission_revocation WHERE subject_record_id = :id"), {"id": record_id}
    ).fetchone() is not None:
        return "invalidated"
    if expires_at < _now_iso():
        return "expired"
    proposal = _load_proposal_row(conn, record_id)
    try:
        snapshot = _verified_proposal_snapshot(proposal)
    except ValueError:
        return "invalidated"
    current = _constitution_snapshot(conn)
    quorum = snapshot.get("admission_quorum")
    if type(quorum) is not int or quorum < 1:
        return "invalidated"
    current["admission_quorum"] = quorum
    if _constitution_digest(current) != constitution_digest:
        return "invalidated"
    if conn.execute(
        text("SELECT 1 FROM admission_acceptance WHERE subject_record_id = :id"), {"id": record_id}
    ).fetchone() is not None:
        return "awaiting_quorum"
    return "awaiting_invitee"


def _admission_action_block_reason(conn, proposal_row) -> str | None:
    """Reason a pending action (endorse/finalize/accept) must be refused, or None."""
    record_id, constitution_digest, expires_at = proposal_row[0], proposal_row[5], proposal_row[11]
    status = _admission_status(
        conn, record_id=record_id, constitution_digest=constitution_digest, expires_at=expires_at
    )
    if status == "finalized":
        return "Proposal is already finalized"
    if status == "expired":
        return "Proposal has expired"
    if status == "invalidated":
        if conn.execute(
            text("SELECT 1 FROM admission_revocation WHERE subject_record_id = :id"),
            {"id": record_id},
        ).fetchone() is not None:
            return "Proposal has been revoked"
        snapshot = _verified_proposal_snapshot(proposal_row)
        if "admission_quorum" not in snapshot:
            return "Proposal has no signed admission quorum; issue a new invitation"
        return "Proposal invalidated by governance drift"
    return None


def _snapshot_core_integrator_devices(conn, snapshot: dict) -> dict[str, set[str]]:
    """Teammates who are automatic (read-write) on Core in `snapshot`, mapped to
    their linked device key ids -- the current authority to endorse admission.
    """
    core_berth_id = _core_berth_id(conn)
    core_hex = core_berth_id.hex() if core_berth_id is not None else None
    devices = snapshot.get("teammate_devices", {})
    integrators: dict[str, set[str]] = {}
    for entry in snapshot.get("berth_roles", []):
        if entry.get("berth_id") == core_hex and entry.get("role") == "read-write":
            teammate_hex = entry.get("teammate_id")
            integrators[teammate_hex] = set(devices.get(teammate_hex, []))
    return integrators


def _append_endorsement(
    conn,
    *,
    proposal_row,
    endorser_teammate_id: bytes,
    author_private_key: bytes,
    author_public_key: bytes,
    anchor_commit: str | None,
) -> None:
    acceptance_row = _load_acceptance_row(conn, proposal_row[0])
    if acceptance_row is None:
        raise ValueError("Proposal does not have a recorded acceptance yet")
    subject_digest = _sha256_bytes(_acceptance_canonical_from_row(acceptance_row))
    author_device_key_id = key_id_from_public(author_public_key)
    snapshot = _verified_proposal_snapshot(proposal_row)
    digest = proposal_row[5]
    now = _now_iso()
    envelope = _record_envelope_fields(
        record_type="endorsement",
        author_teammate_id=endorser_teammate_id,
        author_device_key_id=author_device_key_id,
        created_at=now,
        anchor_commit=anchor_commit,
        constitution_digest=digest,
    )
    signed = {
        **envelope,
        "subject_record_id": proposal_row[0].hex(),
        "subject_digest": subject_digest.hex(),
    }
    canonical = canonical_constitution_bytes(signed)
    record_id = derive_record_id(canonical)
    signature = sign_constitution_record(author_private_key, canonical)
    # OR IGNORE enforces the per-endorsing-teammate UNIQUE constraint: a steward's
    # two linked devices, or a repeated endorsement, count once.
    conn.execute(
        text(
            "INSERT OR IGNORE INTO endorsement ("
            "record_id, record_type, author_teammate_id, author_device_key_id, created_at, "
            "anchor_commit, constitution_digest, constitution_snapshot_json, schema_version, "
            "subject_record_id, subject_digest, signature) VALUES ("
            ":record_id, 'endorsement', :author_teammate_id, :author_device_key_id, :created_at, "
            ":anchor_commit, :constitution_digest, :constitution_snapshot_json, 1, "
            ":subject_record_id, :subject_digest, :signature)"
        ),
        {
            "record_id": record_id,
            "author_teammate_id": endorser_teammate_id,
            "author_device_key_id": author_device_key_id,
            "created_at": now,
            "anchor_commit": anchor_commit,
            "constitution_digest": digest,
            "constitution_snapshot_json": _json_dumps_sorted(snapshot),
            "subject_record_id": proposal_row[0],
            "subject_digest": subject_digest,
            "signature": signature,
        },
    )


def _append_finalization(
    conn,
    *,
    proposal_row,
    finalizer_teammate_id: bytes,
    author_private_key: bytes,
    author_public_key: bytes,
    anchor_commit: str | None,
    endorsement_count: int,
) -> None:
    acceptance_row = _load_acceptance_row(conn, proposal_row[0])
    if acceptance_row is None:
        raise ValueError("Proposal does not have a recorded acceptance yet")
    subject_digest = _sha256_bytes(_acceptance_canonical_from_row(acceptance_row))
    author_device_key_id = key_id_from_public(author_public_key)
    snapshot = _constitution_snapshot(conn)
    digest = _constitution_digest(snapshot)
    now = _now_iso()
    envelope = _record_envelope_fields(
        record_type="finalization",
        author_teammate_id=finalizer_teammate_id,
        author_device_key_id=author_device_key_id,
        created_at=now,
        anchor_commit=anchor_commit,
        constitution_digest=digest,
    )
    signed = {
        **envelope,
        "subject_record_id": proposal_row[0].hex(),
        "subject_digest": subject_digest.hex(),
        "endorsement_count": endorsement_count,
    }
    canonical = canonical_constitution_bytes(signed)
    record_id = derive_record_id(canonical)
    signature = sign_constitution_record(author_private_key, canonical)
    conn.execute(
        text(
            "INSERT INTO finalization ("
            "record_id, record_type, author_teammate_id, author_device_key_id, created_at, "
            "anchor_commit, constitution_digest, constitution_snapshot_json, schema_version, "
            "subject_record_id, subject_digest, endorsement_count, signature) VALUES ("
            ":record_id, 'finalization', :author_teammate_id, :author_device_key_id, :created_at, "
            ":anchor_commit, :constitution_digest, :constitution_snapshot_json, 1, "
            ":subject_record_id, :subject_digest, :endorsement_count, :signature)"
        ),
        {
            "record_id": record_id,
            "author_teammate_id": finalizer_teammate_id,
            "author_device_key_id": author_device_key_id,
            "created_at": now,
            "anchor_commit": anchor_commit,
            "constitution_digest": digest,
            "constitution_snapshot_json": _json_dumps_sorted(snapshot),
            "subject_record_id": proposal_row[0],
            "subject_digest": subject_digest,
            "endorsement_count": endorsement_count,
            "signature": signature,
        },
    )


def _expand_mode_plan_at_finalization(
    conn,
    *,
    proposal_row,
    invitee_teammate_id: bytes,
    author_teammate_id: bytes,
    author_private_key: bytes,
    author_public_key: bytes,
    anchor_commit: str | None,
) -> None:
    """One signed integration_mode_change per berth for the invitee, expanding
    the proposal's signed mode_plan (core_mode for Core, other_mode elsewhere).
    Each record also writes its berth_role projection.

    No default plan: a missing or malformed plan refuses finalization rather
    than silently granting the steward (most privileged) expansion. Callers
    have already run _verify_proposal_row, so this only backstops it.
    """
    if not proposal_row[14]:
        raise ValueError("Proposal has no mode plan")
    plan = json.loads(proposal_row[14])
    _validate_mode_plan(plan)
    core_mode = plan["core_mode"]
    other_mode = plan["other_mode"]
    core_berth_id = _core_berth_id(conn)
    for (berth_id,) in conn.execute(text("SELECT id FROM team_app_berth")).fetchall():
        mode = core_mode if berth_id == core_berth_id else other_mode
        _append_integration_mode_change(
            conn,
            author_teammate_id=author_teammate_id,
            author_private_key=author_private_key,
            author_public_key=author_public_key,
            teammate_id=invitee_teammate_id,
            berth_id=berth_id,
            mode=mode,
            anchor_commit=anchor_commit,
        )


def _upsert_teammate_row(
    conn,
    teammate_id: bytes,
    *,
    display_name: str | None = None,
    identity_public_key: bytes | None = None,
) -> None:
    conn.execute(
        text(
            "INSERT OR IGNORE INTO teammate (id, display_name, identity_public_key) "
            "VALUES (:id, :display_name, :identity_public_key)"
        ),
        {
            "id": teammate_id,
            "display_name": display_name,
            "identity_public_key": identity_public_key,
        },
    )
    updates = []
    params: dict[str, object] = {"id": teammate_id}
    if display_name is not None:
        updates.append("display_name = :display_name")
        params["display_name"] = display_name
    if identity_public_key is not None:
        updates.append("identity_public_key = :identity_public_key")
        params["identity_public_key"] = identity_public_key
    if updates:
        conn.execute(
            text(f"UPDATE teammate SET {', '.join(updates)} WHERE id = :id"),
            params,
        )


def _upsert_team_device_row(
    conn,
    teammate_id: bytes,
    public_key: bytes,
    *,
    created_at: str | None = None,
) -> bytes:
    # team_device carries device identity only. Storage routing now lives in
    # signed teammate_berth_storage_announcement rows, so this row has no
    # protocol/url/bucket columns to write (see issue #138).
    device_key_id = key_id_from_public(public_key)
    if created_at is None:
        created_at = _now_iso()
    conn.execute(
        text(
            "INSERT OR IGNORE INTO team_device "
            "(device_key_id, teammate_id, public_key, created_at) "
            "VALUES (:device_key_id, :teammate_id, :public_key, :created_at)"
        ),
        {
            "device_key_id": device_key_id,
            "teammate_id": teammate_id,
            "public_key": public_key,
            "created_at": created_at,
        },
    )
    conn.execute(
        text(
            "UPDATE team_device "
            "SET teammate_id = :teammate_id, public_key = :public_key "
            "WHERE device_key_id = :device_key_id"
        ),
        {
            "device_key_id": device_key_id,
            "teammate_id": teammate_id,
            "public_key": public_key,
        },
    )
    return device_key_id


def _publish_local_device_prekey_bundle(
    root_dir,
    participant_hex: str,
    team_name: str,
    *,
    commit_message: str | None = None,
    refresh: bool = False,
    conn=None,
    team_id: bytes | None = None,
    team_device_public_key: bytes | None = None,
) -> dict:
    if team_id is None:
        team_id, _teammate_id = _team_row(root_dir, participant_hex, team_name)
    private_key, local_public_key = get_current_team_device_key(
        root_dir, participant_hex, team_name
    )
    if team_device_public_key is None:
        team_device_public_key = local_public_key
    elif team_device_public_key != local_public_key:
        raise ValueError("Cannot publish prekeys for another device")
    device_key_id = key_id_from_public(team_device_public_key)
    identity, signed_prekey, _signed_prekey_private_key = _ensure_redistribution_prekey_material(
        root_dir,
        participant_hex,
        team_id=team_id,
        refresh=refresh,
    )
    # No one-time prekeys: distributions use the signed prekey alone.
    bundle = build_prekey_bundle(
        participant_id=device_key_id,
        identity=identity,
        signed_prekey=signed_prekey,
        one_time_prekeys=[],
    )
    published_at = _now_iso()

    def store(store_conn) -> None:
        signed_bundle = _signed_device_prekey_bundle(
            team_id=team_id, device_key_id=device_key_id,
            prekey_bundle=bundle, private_key=private_key, published_at=published_at,
            generation=_next_device_prekey_generation(store_conn, device_key_id),
        )
        _upsert_device_prekey_bundle(
            store_conn,
            device_key_id=device_key_id,
            signed_bundle=signed_bundle,
            published_at=published_at,
        )

    if conn is not None:
        store(conn)
    else:
        team_sync_dir = pathlib.Path(root_dir) / "Participants" / participant_hex / team_name / "Sync"
        team_db_path = team_sync_dir / "core.db"
        ensure_team_db_schema(team_db_path)
        engine = _sqlite_engine(team_db_path)
        try:
            with engine.begin() as local_conn:
                store(local_conn)
        finally:
            engine.dispose()
        if commit_message is not None:
            repo = core_signed_repo(root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir))
            repo.stage(["core.db"])
            repo.commit(commit_message)

    return {
        "device_key_id": device_key_id,
        "prekey_bundle": bundle,
        "published_at": published_at,
    }


@contextlib.contextmanager
def _pending_join_state_lock(root_dir):
    """Hold the lock that reads, writes and removals of the pending join request share."""
    state_dir = _bootstrap_state_dir(root_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    with open(state_dir / "pending_identity_join.lock", "w") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


def _persist_pending_join_state(root_dir, state: dict) -> None:
    path = _bootstrap_state_path(root_dir)
    with _pending_join_state_lock(root_dir):
        path.write_text(json.dumps(state, sort_keys=True, indent=2))


def _load_pending_join_state(root_dir) -> dict:
    path = _bootstrap_state_path(root_dir)
    with _pending_join_state_lock(root_dir):
        if not path.exists():
            raise ValueError("No pending identity-join state found")
        return json.loads(path.read_text())


def _clear_pending_join_state(root_dir, device_id_hex: str) -> None:
    """Remove the pending join request, if it is still the one for device_id_hex.

    A newer join request made while this bootstrap fetched has replaced the
    record; its welcome bundle still needs it.
    """
    path = _bootstrap_state_path(root_dir)
    with _pending_join_state_lock(root_dir):
        if path.exists() and json.loads(path.read_text())["device_id_hex"] == device_id_hex:
            path.unlink()


def _mark_identity_bootstrap_untrusted(root_dir, participant_hex: str, *, reason: str) -> None:
    path = _identity_bootstrap_status_path(root_dir, participant_hex)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "status": "identity_bootstrap_untrusted",
                "reason": reason,
            },
            sort_keys=True,
            indent=2,
        )
    )


def _clear_identity_bootstrap_untrusted(root_dir, participant_hex: str) -> None:
    path = _identity_bootstrap_status_path(root_dir, participant_hex)
    if path.exists():
        path.unlink()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_bytes(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _tokenize(payload: dict) -> str:
    return base64.b64encode(_json_bytes(payload)).decode("ascii")


def _untokenize(token: str) -> dict:
    return json.loads(base64.b64decode(token.encode("ascii")).decode("utf-8"))


def _json_dumps_sorted(value) -> str:
    return json.dumps(value, sort_keys=True)


def _sign_bytes(private_key: bytes, payload: bytes) -> bytes:
    return Ed25519PrivateKey.from_private_bytes(private_key).sign(payload)


def _verify_signature(public_key: bytes, payload: bytes, signature: bytes) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, payload)
        return True
    except Exception:
        return False


def _serialize_signed_prekey(prekey: SignedPrekey) -> dict:
    return {
        "prekey_id": prekey.prekey_id.hex(),
        "public_key": prekey.public_key.hex(),
        "signature": prekey.signature.hex(),
    }


def _deserialize_signed_prekey(data: dict) -> SignedPrekey:
    return SignedPrekey(
        prekey_id=bytes.fromhex(data["prekey_id"]),
        public_key=bytes.fromhex(data["public_key"]),
        signature=bytes.fromhex(data["signature"]),
    )


def _serialize_one_time_prekey(prekey: OneTimePrekey) -> dict:
    return {
        "prekey_id": prekey.prekey_id.hex(),
        "public_key": prekey.public_key.hex(),
    }


def _deserialize_one_time_prekey(data: dict) -> OneTimePrekey:
    return OneTimePrekey(
        prekey_id=bytes.fromhex(data["prekey_id"]),
        public_key=bytes.fromhex(data["public_key"]),
    )


def _serialize_prekey_bundle(bundle: PrekeyBundle) -> dict:
    return {
        "participant_id": bundle.participant_id.hex(),
        "identity_dh_public_key": bundle.identity_dh_public_key.hex(),
        "identity_signing_public_key": bundle.identity_signing_public_key.hex(),
        "signed_prekey": _serialize_signed_prekey(bundle.signed_prekey),
        "one_time_prekeys": [
            _serialize_one_time_prekey(prekey) for prekey in bundle.one_time_prekeys
        ],
    }


def _deserialize_prekey_bundle(data: dict) -> PrekeyBundle:
    return PrekeyBundle(
        participant_id=bytes.fromhex(data["participant_id"]),
        identity_dh_public_key=bytes.fromhex(data["identity_dh_public_key"]),
        identity_signing_public_key=bytes.fromhex(data["identity_signing_public_key"]),
        signed_prekey=_deserialize_signed_prekey(data["signed_prekey"]),
        one_time_prekeys=[
            _deserialize_one_time_prekey(prekey)
            for prekey in data.get("one_time_prekeys", [])
        ],
    )


def _serialize_x3dh_initial_message(message: X3DHInitialMessage) -> dict:
    return {
        "sender_identity_dh_public_key": message.sender_identity_dh_public_key.hex(),
        "ephemeral_public_key": message.ephemeral_public_key.hex(),
        "used_one_time_prekey_id": (
            message.used_one_time_prekey_id.hex()
            if message.used_one_time_prekey_id is not None
            else None
        ),
    }


def _deserialize_x3dh_initial_message(data: dict) -> X3DHInitialMessage:
    return X3DHInitialMessage(
        sender_identity_dh_public_key=bytes.fromhex(data["sender_identity_dh_public_key"]),
        ephemeral_public_key=bytes.fromhex(data["ephemeral_public_key"]),
        used_one_time_prekey_id=(
            bytes.fromhex(data["used_one_time_prekey_id"])
            if data.get("used_one_time_prekey_id")
            else None
        ),
    )


def _serialize_encrypted_message(message: EncryptedMessage) -> dict:
    return {
        "ratchet_public_key": message.ratchet_public_key.hex(),
        "message_index": message.message_index,
        "previous_chain_length": message.previous_chain_length,
        "ciphertext": message.ciphertext.hex(),
        "iv": message.iv.hex(),
    }


def _deserialize_encrypted_message(data: dict) -> EncryptedMessage:
    return EncryptedMessage(
        ratchet_public_key=bytes.fromhex(data["ratchet_public_key"]),
        message_index=int(data["message_index"]),
        previous_chain_length=int(data["previous_chain_length"]),
        ciphertext=bytes.fromhex(data["ciphertext"]),
        iv=bytes.fromhex(data["iv"]),
    )


def _serialize_ratchet_state(state: RatchetState) -> str:
    return json.dumps(
        {
            "dh_public_key": state.dh_public_key.hex(),
            "dh_private_key": state.dh_private_key.hex(),
            "dh_remote_public_key": (
                state.dh_remote_public_key.hex()
                if state.dh_remote_public_key is not None
                else None
            ),
            "root_key": state.root_key.hex(),
            "sending_chain_key": (
                state.sending_chain_key.hex()
                if state.sending_chain_key is not None
                else None
            ),
            "receiving_chain_key": (
                state.receiving_chain_key.hex()
                if state.receiving_chain_key is not None
                else None
            ),
            "sending_message_index": state.sending_message_index,
            "receiving_message_index": state.receiving_message_index,
            "previous_sending_chain_length": state.previous_sending_chain_length,
            "skipped_keys": [
                {
                    "ratchet_public_key": ratchet_public_key.hex(),
                    "message_index": message_index,
                    "message_key": message_key.hex(),
                }
                for (ratchet_public_key, message_index), message_key in state.skipped_keys.items()
            ],
        },
        sort_keys=True,
    )


def _deserialize_ratchet_state(raw_value: str | None) -> RatchetState | None:
    if not raw_value:
        return None
    data = json.loads(raw_value)
    return RatchetState(
        dh_public_key=bytes.fromhex(data["dh_public_key"]),
        dh_private_key=bytes.fromhex(data["dh_private_key"]),
        dh_remote_public_key=(
            bytes.fromhex(data["dh_remote_public_key"])
            if data.get("dh_remote_public_key")
            else None
        ),
        root_key=bytes.fromhex(data["root_key"]),
        sending_chain_key=(
            bytes.fromhex(data["sending_chain_key"])
            if data.get("sending_chain_key")
            else None
        ),
        receiving_chain_key=(
            bytes.fromhex(data["receiving_chain_key"])
            if data.get("receiving_chain_key")
            else None
        ),
        sending_message_index=int(data["sending_message_index"]),
        receiving_message_index=int(data["receiving_message_index"]),
        previous_sending_chain_length=int(data["previous_sending_chain_length"]),
        skipped_keys={
            (
                bytes.fromhex(item["ratchet_public_key"]),
                int(item["message_index"]),
            ): bytes.fromhex(item["message_key"])
            for item in data.get("skipped_keys", [])
        },
    )


def _single_note_to_self_remote_descriptor(root_dir, participant_hex: str) -> dict:
    root_dir = pathlib.Path(root_dir)
    berth_id = _resolve_berth_id_for_allocation(
        root_dir, participant_hex, "NoteToSelf", "SmallSeaCollectiveCore"
    )
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        rows = conn.execute(
            """
            SELECT id, protocol, url, client_id, path_metadata
            FROM cloud_storage
            ORDER BY rowid
            """
        ).fetchall()
    if not rows:
        raise ValueError("No NoteToSelf remote configured for this participant")
    if len(rows) != 1:
        raise ValueError("Expected exactly one NoteToSelf remote configuration")
    row = rows[0]
    descriptor = {
        "storage_id_hex": row[0].hex(),
        "protocol": row[1],
        "url": row[2],
        "client_id": row[3],
        "path_metadata": row[4],
    }
    if descriptor["protocol"] != "localfolder":
        allocation = get_berth_cloud_allocation_for_berth(
            root_dir,
            participant_hex,
            berth_id,
        )
        if allocation is None:
            allocation = add_berth_cloud_allocation_by_berth_id(
                root_dir,
                participant_hex,
                berth_id,
                descriptor["storage_id_hex"],
            )
        descriptor["bucket"] = allocation["location"]
    return descriptor


async def _push_note_to_self_to_local_remote(root_dir, participant_hex: str, remote_descriptor: dict) -> None:
    protocol = remote_descriptor["protocol"]
    if protocol != "localfolder":
        raise NotImplementedError(
            "Identity bootstrap currently supports only localfolder NoteToSelf remotes"
        )
    remote_path = remote_descriptor["url"]
    repo_dir = pathlib.Path(root_dir) / "Participants" / participant_hex / "NoteToSelf" / "Sync"
    store = _store_from_descriptor(remote_descriptor)
    return await _AsyncCodSync(_AsyncRepo(repo_dir / ".git", repo_dir), store).publish()


def _store_from_descriptor(remote_descriptor: dict):
    protocol = remote_descriptor["protocol"]
    if protocol == "localfolder":
        try:
            return _AsyncLocalFolderStore(remote_descriptor["url"])
        except _StoreError as exc:
            raise ValueError(
                f"Invalid localfolder remote path: {remote_descriptor['url']}"
            ) from exc
    raise NotImplementedError(
        f"Unsupported NoteToSelf bootstrap remote protocol: {protocol}"
    )


# ---- Constants ----

TEAM_SCHEMA_VERSION = 73


# ---- Provisioning functions ----


def _validate_device_label(device_label):
    if device_label is not None and not isinstance(device_label, str):
        raise ValueError("device_label must be a string or null")


def create_new_participant(root_dir, nickname, device_label=None):
    """Create a new participant: directory layout, user DB, git repo.

    ``device_label`` is this participant's own name for the device being set up.
    It stays in shared NoteToSelf, is never shown to teammates, and is left NULL
    when omitted rather than guessed from the nickname or the host.
    """
    _validate_device_label(device_label)
    root_dir = pathlib.Path(root_dir)
    ident = uuid7()
    ident_dir = root_dir / "Participants" / ident.hex()

    try:
        os.makedirs(ident_dir / "NoteToSelf" / "Sync", exist_ok=False)
        os.makedirs(ident_dir / "NoteToSelf" / "Local", exist_ok=False)
        os.makedirs(ident_dir / "FakeEnclave", exist_ok=False)
    except Exception as exn:
        print(f"makedirs failed :( {ident_dir}")

    _initialize_user_db(root_dir, ident, nickname, device_label)
    return ident.hex()


def _initialize_user_db(root_dir, ident, nickname, device_label):
    root_dir = pathlib.Path(root_dir)
    shared_db_path = note_to_self_sync_db_path(root_dir, ident.hex())
    local_db_path = device_local_db_path(root_dir, ident.hex())
    initialize_shared_db(shared_db_path)
    device_id = uuid7()
    encryption_private_key_bytes, encryption_public_key_bytes = generate_bootstrap_keypair()
    signing_private_key_bytes, signing_public_key_bytes = generate_bootstrap_signing_keypair()
    try:
        with attached_note_to_self_connection(root_dir, ident.hex()) as conn:
            conn.execute(
                "INSERT INTO nickname (id, name) VALUES (?, ?)",
                (uuid7(), nickname),
            )
            conn.execute(
                """
                INSERT INTO user_device (id, bootstrap_encryption_key, signing_key, label)
                VALUES (?, ?, ?, ?)
                """,
                (device_id, encryption_public_key_bytes, signing_public_key_bytes, device_label),
            )
            team_id = uuid7()
            conn.execute(
                "INSERT INTO team (id, name, self_in_team) VALUES (?, ?, ?)",
                (team_id, "NoteToSelf", b"0"),
            )
            _app_id, _changed = _ensure_participant_app_registration(
                conn,
                team_id,
                "SmallSeaCollectiveCore",
            )
            encryption_key_path = _note_to_self_device_encryption_key_path(
                root_dir, ident.hex(), device_id
            )
            signing_key_path = _note_to_self_device_signing_key_path(
                root_dir, ident.hex(), device_id
            )
            conn.execute(
                """
                INSERT INTO local.note_to_self_device_key_secret (
                    device_id, encryption_private_key_ref, signing_private_key_ref
                ) VALUES (?, ?, ?)
                """,
                (device_id, str(encryption_key_path), str(signing_key_path)),
            )
            conn.commit()

    except sqlite3.Error as e:
        print("SQLite error occurred:", e)

    _write_local_secret(
        _note_to_self_device_encryption_key_path(root_dir, ident.hex(), device_id),
        encryption_private_key_bytes,
    )
    _write_local_secret(
        _note_to_self_device_signing_key_path(root_dir, ident.hex(), device_id),
        signing_private_key_bytes,
    )
    # Created before the first publication, so every NoteToSelf object can be
    # encrypted under it. Stored raw, like the device secrets above.
    save_epoch_key(local_db_path, generate_epoch_key())

    repo_dir = root_dir / "Participants" / ident.hex() / "NoteToSelf" / "Sync"
    nts_repo = _Repo.init(repo_dir / ".git").with_work_tree(repo_dir)
    note_to_self_sync.commit_core_db(
        root_dir, ident.hex(), nts_repo, "Welcome to Small Sea Collective"
    )


def create_identity_join_request(root_dir, *, device_label=None):
    """Create a persisted public join request artifact for a blank installation.

    ``device_label`` is this device's own label for itself. It travels in the
    public artifact so the authorizing device records the label the joiner chose
    rather than one picked on the joiner's behalf.
    """
    _validate_device_label(device_label)
    root_dir = pathlib.Path(root_dir)
    device_id = uuid7()
    encryption_private_key_bytes, encryption_public_key_bytes = generate_bootstrap_keypair()
    signing_private_key_bytes, signing_public_key_bytes = generate_bootstrap_signing_keypair()
    pending_encryption_key_path = _bootstrap_pending_device_encryption_key_path(root_dir, device_id)
    pending_signing_key_path = _bootstrap_pending_device_signing_key_path(root_dir, device_id)
    _write_local_secret(pending_encryption_key_path, encryption_private_key_bytes)
    _write_local_secret(pending_signing_key_path, signing_private_key_bytes)

    artifact = JoinRequestArtifact(
        version=JOIN_REQUEST_ARTIFACT_VERSION,
        device_id_hex=device_id.hex(),
        device_encryption_public_key_hex=encryption_public_key_bytes.hex(),
        device_signing_public_key_hex=signing_public_key_bytes.hex(),
        device_label=device_label,
    )
    auth_string = join_request_auth_string(artifact)
    _persist_pending_join_state(
        root_dir,
        {
            "device_id_hex": device_id.hex(),
            "device_encryption_public_key_hex": encryption_public_key_bytes.hex(),
            "device_signing_public_key_hex": signing_public_key_bytes.hex(),
            "encryption_private_key_ref": str(pending_encryption_key_path),
            "signing_private_key_ref": str(pending_signing_key_path),
            "join_request_artifact": serialize_join_request_artifact(artifact),
            "auth_string": auth_string,
        },
    )
    return {
        "join_request_artifact": serialize_join_request_artifact(artifact),
        "auth_string": auth_string,
    }


async def admit_identity_join_device(
    root_dir,
    participant_hex,
    join_request_artifact_b64,
    *,
    remote_descriptor: dict | None = None,
):
    """Admit a new device into shared NoteToSelf.

    A localfolder remote is published here. For any other remote, the caller
    publishes NoteToSelf, then calls issue_welcome_bundle.
    Admitting a device that is already admitted with the same keys and label
    adds no row, but still commits and publishes, so a retry finishes the
    work of an attempt that stopped partway.
    """
    root_dir = pathlib.Path(root_dir)
    artifact = deserialize_join_request_artifact(join_request_artifact_b64)
    device_id = bytes.fromhex(artifact.device_id_hex)
    encryption_public_key = bytes.fromhex(artifact.device_encryption_public_key_hex)
    signing_public_key = bytes.fromhex(artifact.device_signing_public_key_hex)
    # The welcome bundle carries the NoteToSelf key. Without one, no bundle can
    # follow, so admitting and publishing the device would leave Alice's device
    # list naming a device that can never join.
    if load_current_epoch_key(device_local_db_path(root_dir, participant_hex)) is None:
        raise ValueError("This device holds no NoteToSelf key to hand to the joining device")

    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        existing = conn.execute(
            "SELECT bootstrap_encryption_key, signing_key, label FROM user_device WHERE id = ?",
            (device_id,),
        ).fetchone()
        if existing is None:
            conn.execute(
                """
                INSERT INTO user_device (id, bootstrap_encryption_key, signing_key, label)
                VALUES (?, ?, ?, ?)
                """,
                (device_id, encryption_public_key, signing_public_key, artifact.device_label),
            )
            conn.commit()
        elif existing[0] != encryption_public_key or existing[1] != signing_public_key:
            raise ValueError("A device with that ID is already registered with different keys")
        elif existing[2] != artifact.device_label:
            # Reissuing a welcome bundle is idempotent; relabelling a device is a
            # separate operation and must not ride along on a bootstrap retry.
            raise ValueError("A device with that ID is already registered with a different label")

    if remote_descriptor is None:
        remote_descriptor = _single_note_to_self_remote_descriptor(root_dir, participant_hex)
    # A retry commits and publishes too: an earlier attempt may have stopped
    # after admitting the device but before its admission reached the remote.
    # The commit compares rows, not bytes, as push_note_to_self does: a VACUUM
    # or an adoption can leave core.db byte-different from HEAD with the same
    # rows, and committing that would give other devices an empty change to
    # integrate. Publishing an already-published head changes nothing.
    repo_dir = root_dir / "Participants" / participant_hex / "NoteToSelf" / "Sync"
    nts_repo = nts_signed_repo(root_dir, participant_hex, _Repo(repo_dir / ".git", repo_dir))
    with note_to_self_sync.write_reservation(root_dir, participant_hex) as conn:
        if note_to_self_sync.live_differs_from_head(nts_repo, conn):
            nts_repo.commit_paths(["core.db"], f"Admit device {artifact.device_id_hex[:8]}")
    if remote_descriptor.get("protocol") == "localfolder":
        await _push_note_to_self_to_local_remote(root_dir, participant_hex, remote_descriptor)


class IdentityJoinNotConfirmedError(ValueError):
    """The person did not confirm the auth string of this exact join request."""


def identity_join_auth_string(join_request_artifact_b64):
    """The auth string A shows, computed from the request A received.

    The person compares it with the string the joining device shows.
    """
    return join_request_auth_string(deserialize_join_request_artifact(join_request_artifact_b64))


def require_confirmed_identity_join(join_request_artifact_b64, confirmed_auth_string):
    """Refuse unless the confirmed string is this request's own auth string.

    Recomputing it from the request means a confirmation of one request cannot
    authorize another.
    """
    expected = identity_join_auth_string(join_request_artifact_b64)
    if not isinstance(confirmed_auth_string, str) or not hmac.compare_digest(
        expected.encode("utf-8"), confirmed_auth_string.encode("utf-8")
    ):
        raise IdentityJoinNotConfirmedError(
            "The confirmed auth string does not match this join request"
        )


def issue_welcome_bundle(
    root_dir,
    participant_hex,
    join_request_artifact_b64,
    *,
    remote_descriptor: dict,
    expires_in_seconds: int = 600,
):
    """Sign and seal a welcome bundle for an admitted device.

    The bundle's lifetime starts now, so call this only once the joining
    device can fetch its admission.
    """
    if expires_in_seconds <= 0:
        raise ValueError("expires_in_seconds must be positive")

    root_dir = pathlib.Path(root_dir)
    artifact = deserialize_join_request_artifact(join_request_artifact_b64)
    auth_string = join_request_auth_string(artifact)
    encryption_public_key = bytes.fromhex(artifact.device_encryption_public_key_hex)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        authorizing_device = _current_device_row(conn)
        admitted = conn.execute(
            "SELECT bootstrap_encryption_key, signing_key FROM user_device WHERE id = ?",
            (bytes.fromhex(artifact.device_id_hex),),
        ).fetchone()
        note_to_self_ids = conn.execute(
            """
            SELECT t.id, b.id
            FROM team t
            JOIN team_app_berth b ON b.team_id = t.id
            JOIN app a ON a.id = b.app_id
            WHERE t.name = 'NoteToSelf' AND a.name = 'SmallSeaCollectiveCore'
            """
        ).fetchall()
    # The bundle carries the participant's NoteToSelf key, so it goes only to
    # the device admitted under exactly these keys.
    if admitted is None or tuple(admitted) != (
        encryption_public_key, bytes.fromhex(artifact.device_signing_public_key_hex)
    ):
        raise ValueError("No device is admitted with this join request's ID and keys")
    if len(note_to_self_ids) != 1:
        raise ValueError(f"Expected one NoteToSelf Core berth, found {len(note_to_self_ids)}")
    note_to_self_team_id, note_to_self_berth_id = tuple(note_to_self_ids[0])
    epoch_key = load_current_epoch_key(device_local_db_path(root_dir, participant_hex))
    if epoch_key is None:
        raise ValueError("This device holds no NoteToSelf key to hand to the joining device")
    authorizing_device_id = authorizing_device[0]
    authorizing_signing_private_key = _read_local_secret(pathlib.Path(authorizing_device[4]))
    authorizing_device_label = authorizing_device[5]

    now = datetime.now(timezone.utc)
    expires = now.timestamp() + expires_in_seconds
    bundle = WelcomeBundle(
        version=WELCOME_BUNDLE_VERSION,
        participant_hex=participant_hex,
        joining_device_id_hex=artifact.device_id_hex,
        joining_device_public_key_hex=artifact.device_encryption_public_key_hex,
        identity_label=get_nickname(root_dir, participant_hex),
        remote_descriptor=remote_descriptor,
        issued_at=now.isoformat(),
        expires_at=datetime.fromtimestamp(expires, timezone.utc).isoformat(),
        authorizing_device_label=authorizing_device_label,
        note_to_self_team_id_hex=note_to_self_team_id.hex(),
        note_to_self_berth_id_hex=note_to_self_berth_id.hex(),
        note_to_self_epoch_key_hex=epoch_key[1].hex(),
    )
    bundle_plaintext = serialize_welcome_bundle_plaintext(bundle)
    signature = sign_welcome_bundle(authorizing_signing_private_key, bundle_plaintext)
    signed_bundle = SignedWelcomeBundle(
        version=SIGNED_WELCOME_BUNDLE_VERSION,
        bundle=bundle,
        authorizing_device_id_hex=authorizing_device_id.hex(),
        signature_hex=signature.hex(),
    )
    aad = welcome_bundle_aad(
        joining_device_id_hex=bundle.joining_device_id_hex,
        version=WELCOME_BUNDLE_VERSION,
    )
    sealed = seal_welcome_bundle(
        encryption_public_key,
        serialize_signed_welcome_bundle_plaintext(signed_bundle),
        associated_data=aad,
    )
    return {
        "welcome_bundle": base64.b64encode(sealed).decode("ascii"),
        "auth_string": auth_string,
        "second_confirmation_string": welcome_bundle_confirmation_string(
            artifact,
            bundle,
            signature,
        ),
    }


def prepare_identity_bootstrap(root_dir, welcome_bundle_b64):
    """Perform the local-only prepare step for identity bootstrap."""
    root_dir = pathlib.Path(root_dir)
    state = _load_pending_join_state(root_dir)
    pending_artifact = deserialize_join_request_artifact(state["join_request_artifact"])
    pending_encryption_private_key_bytes = _read_local_secret(
        pathlib.Path(state["encryption_private_key_ref"])
    )
    pending_signing_private_key_path = pathlib.Path(state["signing_private_key_ref"])

    sealed_bundle = base64.b64decode(welcome_bundle_b64.encode("ascii"))
    aad = welcome_bundle_aad(
        joining_device_id_hex=pending_artifact.device_id_hex,
        version=WELCOME_BUNDLE_VERSION,
    )
    plaintext = open_welcome_bundle(
        pending_encryption_private_key_bytes,
        sealed_bundle,
        associated_data=aad,
    )
    signed_bundle = deserialize_signed_welcome_bundle_plaintext(plaintext)
    bundle = signed_bundle.bundle
    if bundle.joining_device_id_hex != pending_artifact.device_id_hex:
        raise ValueError("Welcome bundle device_id does not match pending join request")
    if bundle.joining_device_public_key_hex != pending_artifact.device_encryption_public_key_hex:
        raise ValueError("Welcome bundle public key does not match pending join request")

    now = datetime.now(timezone.utc)
    expires_at = datetime.fromisoformat(bundle.expires_at)
    if expires_at <= now:
        raise ValueError("Welcome bundle has expired")

    participant_dir = root_dir / "Participants" / bundle.participant_hex
    if participant_dir.exists():
        shared_db = note_to_self_sync_db_path(root_dir, bundle.participant_hex)
        if shared_db.exists():
            raise ValueError(f"Participant {bundle.participant_hex} already exists locally")

    _mark_identity_bootstrap_untrusted(
        root_dir,
        bundle.participant_hex,
        reason="Identity bootstrap verification is pending",
    )
    initialize_bootstrap_local_state(root_dir, bundle.participant_hex)
    (participant_dir / "FakeEnclave").mkdir(parents=True, exist_ok=True)

    final_encryption_key_path = _note_to_self_device_encryption_key_path(
        root_dir,
        bundle.participant_hex,
        bytes.fromhex(bundle.joining_device_id_hex),
    )
    final_signing_key_path = _note_to_self_device_signing_key_path(
        root_dir,
        bundle.participant_hex,
        bytes.fromhex(bundle.joining_device_id_hex),
    )
    _write_local_secret(final_encryption_key_path, pending_encryption_private_key_bytes)
    _write_local_secret(final_signing_key_path, _read_local_secret(pending_signing_private_key_path))
    local_db_path = device_local_db_path(root_dir, bundle.participant_hex)
    with sqlite3.connect(local_db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO note_to_self_device_key_secret (
                device_id, encryption_private_key_ref, signing_private_key_ref
            ) VALUES (?, ?, ?)
            """,
            (
                bytes.fromhex(bundle.joining_device_id_hex),
                str(final_encryption_key_path),
                str(final_signing_key_path),
            ),
        )
        conn.commit()
    # Staged before the first fetch, which needs it. The participant stays
    # untrusted, so no ordinary session can use it, until
    # finalize_identity_bootstrap verifies the bundle signature.
    save_epoch_key(local_db_path, bytes.fromhex(bundle.note_to_self_epoch_key_hex))

    sync_dir = participant_dir / "NoteToSelf" / "Sync"
    repo = _Repo(sync_dir / ".git", sync_dir)
    if not repo.git_dir.exists():
        _Repo.init(repo.git_dir)

    # Recorded last, after every step that can fail, because the caller ends
    # the attempt only once this returns. The Hub decrypts bootstrap reads
    # only for this attempt, only for a caller holding its secret, and takes
    # the remote, publication context and expiry from this record. The secret
    # stays in memory.
    attempt_secret = secrets.token_bytes(32)
    save_pending_identity_bootstrap(
        local_db_path,
        attempt_secret=attempt_secret,
        remote_descriptor=bundle.remote_descriptor,
        note_to_self_team_id=bytes.fromhex(bundle.note_to_self_team_id_hex),
        note_to_self_berth_id=bytes.fromhex(bundle.note_to_self_berth_id_hex),
        expires_at=bundle.expires_at,
    )

    return {
        "participant_hex": bundle.participant_hex,
        "participant_dir": str(participant_dir),
        "sync_dir": str(sync_dir),
        "bundle": bundle,
        "signed_bundle": signed_bundle,
        "pending_artifact": pending_artifact,
        "pending_state": state,
        "attempt_secret": attempt_secret,
    }


def end_pending_identity_bootstrap(root_dir, participant_hex: str, attempt_secret: bytes) -> None:
    """Stop the Hub from decrypting bootstrap reads for this join attempt.

    A later attempt that already replaced this one stays pending.
    """
    clear_pending_identity_bootstrap(
        device_local_db_path(root_dir, participant_hex), attempt_secret
    )


def finalize_identity_bootstrap(root_dir, prepared: dict):
    """Verify fetched NoteToSelf state and finalize bootstrap cleanup."""
    root_dir = pathlib.Path(root_dir)
    bundle = prepared["bundle"]
    signed_bundle = prepared["signed_bundle"]
    pending_artifact = prepared["pending_artifact"]
    state = prepared["pending_state"]
    bundle_plaintext = serialize_welcome_bundle_plaintext(bundle)
    signature = bytes.fromhex(signed_bundle.signature_hex)
    with closing(sqlite3.connect(note_to_self_sync_db_path(root_dir, bundle.participant_hex))) as conn:
        signer_row = conn.execute(
            "SELECT signing_key FROM user_device WHERE id = ?",
            (bytes.fromhex(signed_bundle.authorizing_device_id_hex),),
        ).fetchone()
    if signer_row is None or not verify_welcome_bundle_signature(
        signer_row[0],
        bundle_plaintext,
        signature,
    ):
        _mark_identity_bootstrap_untrusted(
            root_dir,
            bundle.participant_hex,
            reason="Welcome bundle signature verification failed",
        )
        raise ValueError("Welcome bundle signature verification failed")
    with closing(sqlite3.connect(note_to_self_sync_db_path(root_dir, bundle.participant_hex))) as conn:
        joining_row = conn.execute(
            "SELECT bootstrap_encryption_key, signing_key FROM user_device WHERE id = ?",
            (bytes.fromhex(pending_artifact.device_id_hex),),
        ).fetchone()
    expected_joining_keys = (
        bytes.fromhex(pending_artifact.device_encryption_public_key_hex),
        bytes.fromhex(pending_artifact.device_signing_public_key_hex),
    )
    if joining_row != expected_joining_keys:
        _mark_identity_bootstrap_untrusted(
            root_dir,
            bundle.participant_hex,
            reason="Fetched joining device keys do not match the pending join request",
        )
        raise ValueError("Fetched joining device keys do not match the pending join request")
    _clear_identity_bootstrap_untrusted(root_dir, bundle.participant_hex)

    pending_encryption_key_path = pathlib.Path(state["encryption_private_key_ref"])
    pending_signing_private_key_path = pathlib.Path(state["signing_private_key_ref"])
    if pending_encryption_key_path.exists():
        pending_encryption_key_path.unlink()
    if pending_signing_private_key_path.exists():
        pending_signing_private_key_path.unlink()
    _clear_pending_join_state(root_dir, state["device_id_hex"])
    return {
        "participant_hex": bundle.participant_hex,
        "identity_label": bundle.identity_label,
        "joining_device_id_hex": bundle.joining_device_id_hex,
        "authorizing_device_label": bundle.authorizing_device_label,
        "second_confirmation_string": welcome_bundle_confirmation_string(
            pending_artifact,
            bundle,
            signature,
        ),
    }



def _migrate_team_db(conn, from_version):
    """Scaffold for future team DB migrations.

    The member->teammate rename is a pre-alpha schema reset boundary, so older
    team DB shapes are intentionally not migrated.
    """
    raise NotImplementedError(
        "Pre-alpha team DB migrations are not supported; "
        f"delete/recreate this DB (schema {from_version} -> {TEAM_SCHEMA_VERSION})."
    )


def ensure_team_db_schema(db_path):
    """Upgrade an existing team DB in place if needed."""
    engine = _sqlite_engine(db_path)
    try:
        with engine.begin() as conn:
            user_version = conn.execute(text("PRAGMA user_version")).scalar()
            if user_version == TEAM_SCHEMA_VERSION:
                return
            if user_version < TEAM_SCHEMA_VERSION:
                _migrate_team_db(conn, user_version)
                conn.execute(text(f"PRAGMA user_version = {TEAM_SCHEMA_VERSION}"))
                return
            if user_version > TEAM_SCHEMA_VERSION:
                raise FutureTeamDatabaseVersionError(
                    db_path,
                    user_version,
                    TEAM_SCHEMA_VERSION,
                )
    finally:
        engine.dispose()


def migrate_participant_team_dbs(root_dir, participant_hex):
    """Ensure all existing team DBs for a participant are on the current schema."""
    root_dir = pathlib.Path(root_dir)
    for team in list_teams(root_dir, participant_hex):
        team_name = team["name"]
        if team_name == "NoteToSelf":
            continue
        team_db_path = (
            root_dir / "Participants" / participant_hex / team_name / "Sync" / "core.db"
        )
        if team_db_path.exists():
            ensure_team_db_schema(team_db_path)


def make_device_link_invitation(session):
    # make keypair
    pass


def prepare_linked_device_team_join(root_dir, participant_hex, team_name):
    """Prepare a same-teammate encrypted team bootstrap request on the joining device."""
    root_dir = pathlib.Path(root_dir)
    team_id, _teammate_id = _team_row(root_dir, participant_hex, team_name)
    bootstrap_id = uuid7()

    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        device_row = _current_device_row(conn)
        device_id = device_row[0]
        note_to_self_signing_private_key = _read_local_secret(pathlib.Path(device_row[4]))

    existing_sender_key = load_team_sender_key(device_local_db_path(root_dir, participant_hex), team_id)
    if existing_sender_key is not None:
        raise ValueError(f"Device already has an active sender key for team '{team_name}'")
    existing_session = _open_linked_team_bootstrap_session_for_team(
        root_dir,
        participant_hex,
        team_id,
    )
    if existing_session is not None:
        raise ValueError(
            f"Linked-team bootstrap already in progress for team '{team_name}'"
        )

    team_device_key, team_device_private_key = generate_key_pair(ProtectionLevel.DAILY)
    x3dh_identity = generate_identity_key_pair()
    signed_prekey, signed_prekey_private_key = generate_signed_prekey(
        x3dh_identity.signing_private_key
    )
    one_time_prekey, one_time_prekey_private_key = generate_one_time_prekeys(1)[0]
    prekey_bundle = build_prekey_bundle(
        participant_id=device_id,
        identity=x3dh_identity,
        signed_prekey=signed_prekey,
        one_time_prekeys=[one_time_prekey],
    )

    _store_linked_team_bootstrap_session(
        root_dir,
        participant_hex,
        bootstrap_id=bootstrap_id,
        team_id=team_id,
        device_id=device_id,
        team_device_public_key=team_device_key.public_key,
        team_device_private_key=team_device_private_key,
        x3dh_identity=x3dh_identity,
        signed_prekey=signed_prekey,
        signed_prekey_private_key=signed_prekey_private_key,
        one_time_prekey=one_time_prekey,
        one_time_prekey_private_key=one_time_prekey_private_key,
    )

    request_body = {
        "bootstrap_id": bootstrap_id.hex(),
        "team_id": team_id.hex(),
        "device_id": device_id.hex(),
        "team_device_public_key": team_device_key.public_key.hex(),
        "x3dh_prekey_bundle": _serialize_prekey_bundle(prekey_bundle),
        # The bundle above protects only the response to this request. The
        # sibling publishes this one in Core with the link, so every device that
        # learns of the link can send this device its sender key. Otherwise this
        # device might need a key to publish the bundle that would bring it (#323).
        "device_prekey_bundle": _first_device_prekey_bundle(
            root_dir, participant_hex, team_id=team_id,
            public_key=team_device_key.public_key, private_key=team_device_private_key,
        ),
    }
    request_bytes = _json_bytes(request_body)
    request_body["note_to_self_signature"] = _sign_bytes(
        note_to_self_signing_private_key,
        request_bytes,
    ).hex()
    request_body["team_device_signature"] = _sign_bytes(
        team_device_private_key,
        request_bytes,
    ).hex()

    return {
        "bootstrap_id_hex": bootstrap_id.hex(),
        "join_request_bundle": _tokenize(request_body),
    }


# This versions the signed response JSON contract. The ratchet envelope has its
# own version, while any HKDF info label only separates derived key uses.
LINKED_TEAM_BOOTSTRAP_PAYLOAD_VERSION = 5


def _team_core_berth_id_from_db(team_db_path) -> bytes | None:
    engine = _sqlite_engine(team_db_path)
    try:
        with engine.begin() as conn:
            return _core_berth_id(conn)
    finally:
        engine.dispose()


def _nts_team_device_public_keys(root_dir, participant_hex: str, team_id: bytes) -> set[bytes]:
    """Team-device public keys this participant's devices recorded in NoteToSelf."""
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        rows = conn.execute(
            "SELECT public_key FROM team_device_key "
            "WHERE team_id = ? AND revoked_at IS NULL",
            (team_id,),
        ).fetchall()
    return {row[0] for row in rows}


def _materialize_team_baseline(team_sync_dir: pathlib.Path, bundle_bytes: bytes, core_head: str) -> None:
    """Create a fresh local team clone from a sibling's Core bundle.

    The caller has already authenticated the bundle and the head it must name.
    This raises if the bundle does not advertise exactly that head; the caller
    removes the partial clone.
    """
    os.makedirs(team_sync_dir, exist_ok=False)
    repo = _Repo.init(team_sync_dir / ".git").with_work_tree(team_sync_dir)
    bundle_path = team_sync_dir.parent / "linked-bootstrap-core.bundle"
    bundle_path.write_bytes(bundle_bytes)
    try:
        heads = repo.import_bundle(bundle_path)
    finally:
        bundle_path.unlink()
    if heads.get("refs/heads/main") != core_head:
        raise ValueError("Bootstrap Core bundle does not carry the signed Core head")
    repo.checkout_branch("main", start_point=core_head)
    if repo.head() != core_head:
        raise ValueError("Bootstrap Core baseline HEAD does not match the signed Core head")
    _install_sqlite_merge_driver(team_sync_dir)


def _team_spine_origin(root_dir, participant_hex, team_id):
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        row = conn.execute("SELECT origin FROM local.team_spine_origin WHERE team_id = ?",
                           (team_id,)).fetchone()
    return row[0] if row else None


def create_linked_device_bootstrap(root_dir, participant_hex, team_name, join_request_bundle):
    """Authorize a same-teammate bootstrap and return the encrypted bootstrap payload."""
    root_dir = pathlib.Path(root_dir)
    request = _untokenize(join_request_bundle)
    request_body = {
        "bootstrap_id": request["bootstrap_id"],
        "team_id": request["team_id"],
        "device_id": request["device_id"],
        "team_device_public_key": request["team_device_public_key"],
        "x3dh_prekey_bundle": request["x3dh_prekey_bundle"],
        "device_prekey_bundle": request["device_prekey_bundle"],
    }
    request_bytes = _json_bytes(request_body)
    bootstrap_id = bytes.fromhex(request["bootstrap_id"])
    requested_team_id = bytes.fromhex(request["team_id"])
    device_id = bytes.fromhex(request["device_id"])
    proposed_team_device_public_key = bytes.fromhex(request["team_device_public_key"])

    team_id, teammate_id = _team_row(root_dir, participant_hex, team_name)
    if requested_team_id != team_id:
        raise ValueError("Join request team_id does not match local team")

    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        note_to_self_row = conn.execute(
            "SELECT signing_key FROM user_device WHERE id = ?",
            (device_id,),
        ).fetchone()
    if note_to_self_row is None:
        raise ValueError("Join request device is not known in shared NoteToSelf state")
    if not _verify_signature(
        note_to_self_row[0],
        request_bytes,
        bytes.fromhex(request["note_to_self_signature"]),
    ):
        raise ValueError("Join request NoteToSelf signature is invalid")
    if not _verify_signature(
        proposed_team_device_public_key,
        request_bytes,
        bytes.fromhex(request["team_device_signature"]),
    ):
        raise ValueError("Join request Team X signature is invalid")
    _verified_device_prekey_bundle(
        json.dumps(request["device_prekey_bundle"]),
        key_id_from_public(proposed_team_device_public_key),
        team_id=team_id, trusted_public_key=proposed_team_device_public_key,
    )

    pending = _load_pending_linked_team_bootstrap(root_dir, participant_hex, bootstrap_id)
    if pending is not None:
        if not _pending_bootstrap_matches_request(
            pending,
            team_id=team_id,
            peer_device_id=device_id,
            peer_team_device_public_key=proposed_team_device_public_key,
        ):
            raise ValueError("Existing pending bootstrap does not match the replayed join request")
        if pending["bootstrap_bundle"] is None:
            raise ValueError(
                "Pending bootstrap exists without a stored bundle; manual cleanup is required"
            )
        return {
            "bootstrap_id_hex": bootstrap_id.hex(),
            "bootstrap_bundle": pending["bootstrap_bundle"],
        }

    origin = _team_spine_origin(root_dir, participant_hex, team_id)
    if origin is None:
        raise ValueError("This device has no adopted Constitution origin for team bootstrap")
    cert, spine_bundle = _issue_device_link(
        root_dir,
        participant_hex,
        team_name,
        proposed_team_device_public_key,
        origin=origin,
        prekey_bundle=request["device_prekey_bundle"],
    )

    # The joining device may have no local Core clone yet. The encrypted
    # payload carries this device's committed Core history, and the signed
    # response names the head and Core berth it must reproduce.
    team_sync_dir = _team_sync_dir(root_dir, participant_hex, team_name)
    core_head = _Repo(team_sync_dir / ".git", team_sync_dir).head()
    core_berth_id = _team_core_berth_id_from_db(team_sync_dir / "core.db")
    if core_head is None or core_berth_id is None:
        raise ValueError(f"Team '{team_name}' has no committed Core baseline to hand off")
    with tempfile.TemporaryDirectory(prefix="linked-bootstrap-") as temp_dir:
        bundle_path = pathlib.Path(temp_dir) / "core.bundle"
        _Repo(team_sync_dir / ".git", team_sync_dir).create_bundle_from_head(
            bundle_path, core_head
        )
        core_bundle_b64 = base64.b64encode(bundle_path.read_bytes()).decode("ascii")

    prekey_bundle = _deserialize_prekey_bundle(request["x3dh_prekey_bundle"])
    sender_identity = generate_identity_key_pair()
    x3dh_result = x3dh_send(sender_identity, prekey_bundle)
    ratchet_state = initialize_as_sender(
        x3dh_result.shared_secret,
        x3dh_result.signed_prekey_public,
    )

    sender_key_record = load_team_sender_key(device_local_db_path(root_dir, participant_hex), team_id)
    if sender_key_record is None:
        raise ValueError(f"No local sender key found for team '{team_name}'")
    sender_distribution = distribution_message_from_record(sender_key_record)
    peer_sender_records = load_all_peer_sender_keys(
        device_local_db_path(root_dir, participant_hex),
        team_id,
    )
    plaintext = _json_bytes(
        {
            "own_sender_distribution": serialize_distribution_message(sender_distribution),
            # Keep each chain's retained keys with that chain, including old chains.
            "peer_sender_records": [
                serialize_sender_key_record(record) for record in peer_sender_records
            ],
            "core_bundle": core_bundle_b64,
            "spine_bundle": spine_bundle.hex(),
        }
    )
    associated_data = _json_bytes(
        {"bootstrap_id": bootstrap_id.hex(), "team_id": team_id.hex()}
    )
    ratchet_state, encrypted_message = ratchet_encrypt(
        ratchet_state,
        plaintext,
        associated_data=associated_data,
    )

    _authorizer_private_key, authorizer_public_key = get_current_team_device_key(
        root_dir,
        participant_hex,
        team_name,
    )
    response_body = {
        "version": LINKED_TEAM_BOOTSTRAP_PAYLOAD_VERSION,
        "bootstrap_id": bootstrap_id.hex(),
        "team_id": team_id.hex(),
        "authorizing_team_device_public_key": authorizer_public_key.hex(),
        "active_sender_device_key_id": sender_distribution.sender_device_key_id.hex(),
        "core_berth_id": core_berth_id.hex(),
        "core_head": core_head,
        "spine_origin": origin,
        "x3dh_initial_message": _serialize_x3dh_initial_message(x3dh_result.initial_message),
        "ratchet_message": _serialize_encrypted_message(encrypted_message),
        "device_link_cert": _serialize_cert(cert),
        # The authorizing sibling's adopted anchor, or None if it has none.
        # The joining device adopts it only through this signed response.
        "authority_anchor": _authority_anchor_offer(root_dir, participant_hex, team_id),
    }
    response_bytes = _json_bytes(response_body)
    response_body["team_device_signature"] = _sign_bytes(
        _authorizer_private_key,
        response_bytes,
    ).hex()
    bootstrap_bundle = _tokenize(response_body)
    _store_pending_linked_team_bootstrap(
        root_dir,
        participant_hex,
        bootstrap_id=bootstrap_id,
        team_id=team_id,
        peer_device_id=device_id,
        peer_team_device_public_key=proposed_team_device_public_key,
        bootstrap_bundle=bootstrap_bundle,
        core_head=core_head,
        sender_chain_id=sender_distribution.sender_chain_id,
    )
    return {
        "bootstrap_id_hex": bootstrap_id.hex(),
        "bootstrap_bundle": bootstrap_bundle,
    }


def finalize_linked_device_bootstrap(root_dir, participant_hex, team_name, bootstrap_bundle):
    """Finish a same-teammate bootstrap on the joining device.

    If this device has no local Core clone, the bootstrap creates one from the
    Core bundle in the encrypted payload. This is a cold start, not Core
    integration: there is no local Core history to merge, so the device adopts
    exactly the head its sibling signed, or nothing. A device that already has
    a clone keeps it and imports nothing.

    This does not bypass #190, but it does not satisfy it either. #190's
    signed-history verification is not wired up yet. What the device checks
    here is narrower: the response is signed by a team device key that this
    participant's own devices recorded in NoteToSelf, the bundle arrived inside
    the authenticated ratchet message, its `main` equals the signed head, the
    clone's Core berth matches the signed berth, and the clone's own
    certificates trust the signer. The history behind that head is whatever the
    sibling had committed; nothing checks who authored its earlier commits.
    """
    root_dir = pathlib.Path(root_dir)
    response = _untokenize(bootstrap_bundle)
    if (
        type(response.get("version")) is not int
        or response["version"] != LINKED_TEAM_BOOTSTRAP_PAYLOAD_VERSION
    ):
        raise ValueError("Unsupported linked-team bootstrap payload version")
    response_body = {
        "version": response["version"],
        "bootstrap_id": response["bootstrap_id"],
        "team_id": response["team_id"],
        "authorizing_team_device_public_key": response["authorizing_team_device_public_key"],
        "active_sender_device_key_id": response["active_sender_device_key_id"],
        "core_berth_id": response["core_berth_id"],
        "core_head": response["core_head"],
        "spine_origin": response["spine_origin"],
        "x3dh_initial_message": response["x3dh_initial_message"],
        "ratchet_message": response["ratchet_message"],
        "device_link_cert": response["device_link_cert"],
        "authority_anchor": response["authority_anchor"],
    }
    response_bytes = _json_bytes(response_body)
    bootstrap_id = bytes.fromhex(response["bootstrap_id"])
    response_team_id = bytes.fromhex(response["team_id"])
    authorizing_team_device_public_key = bytes.fromhex(
        response["authorizing_team_device_public_key"]
    )

    team_id, teammate_id = _team_row(root_dir, participant_hex, team_name)
    if response_team_id != team_id:
        raise ValueError("Bootstrap bundle team_id does not match local team")

    team_sync_dir = _team_sync_dir(root_dir, participant_hex, team_name)
    has_clone = has_local_team_clone(root_dir, participant_hex, team_name)
    if has_clone:
        trusted_keys = get_trusted_device_keys_for_teammate(
            root_dir, participant_hex, team_name, teammate_id
        )
    else:
        # No Core yet: the signer must be a team device this participant's
        # own devices recorded in NoteToSelf, which identity bootstrap and
        # NoteToSelf refresh delivered.
        trusted_keys = _nts_team_device_public_keys(root_dir, participant_hex, team_id)
    if authorizing_team_device_public_key not in trusted_keys:
        raise ValueError("Bootstrap bundle signer is not trusted for this teammate")
    if not _verify_signature(
        authorizing_team_device_public_key,
        response_bytes,
        bytes.fromhex(response["team_device_signature"]),
    ):
        raise ValueError("Bootstrap bundle signature is invalid")

    session_row = _linked_team_bootstrap_session_row(root_dir, participant_hex, bootstrap_id)
    if session_row is None:
        raise ValueError("No pending linked-team bootstrap session found")
    cert = _deserialize_cert(response["device_link_cert"])
    if not verify_device_link_cert(
        cert,
        issuer_public_key=authorizing_team_device_public_key,
        team_id=team_id,
        teammate_id=teammate_id,
        subject_public_key=session_row["team_device_public_key"],
    ):
        raise ValueError("Bootstrap bundle device_link cert is invalid")
    origin = response["spine_origin"]
    pin = _team_spine_origin(root_dir, participant_hex, team_id)
    if pin is not None and pin != origin:
        raise ValueError("Bootstrap Constitution differs from the adopted origin")
    if session_row["finalized_at"] is not None and session_row["response_payload_json"]:
        response_payload = json.loads(session_row["response_payload_json"])
        return response_payload

    offered_anchor = response["authority_anchor"]
    if offered_anchor is not None and offered_anchor.get("view_policy") != berth_authority.VIEW_VERSION.decode():
        raise ValueError("Bootstrap bundle offers an unsupported authority view policy")

    identity = IdentityKeyPair(
        dh_public_key=session_row["x3dh_identity_dh_public_key"],
        dh_private_key=session_row["x3dh_identity_dh_private_key"],
        signing_public_key=session_row["x3dh_identity_signing_public_key"],
        signing_private_key=session_row["x3dh_identity_signing_private_key"],
    )
    initial_message = _deserialize_x3dh_initial_message(response["x3dh_initial_message"])
    otp_private_key = session_row["one_time_prekey_private_key"]
    used_otp_id = initial_message.used_one_time_prekey_id
    if used_otp_id is None:
        otp_private_key = None
    elif session_row["one_time_prekey_id"] != used_otp_id:
        raise ValueError("Bootstrap bundle consumed an unexpected one-time prekey")

    shared_secret = x3dh_receive(
        identity,
        session_row["signed_prekey_private_key"],
        otp_private_key,
        initial_message,
    )
    ratchet_state = _deserialize_ratchet_state(session_row["ratchet_state_json"])
    if ratchet_state is None:
        ratchet_state = initialize_as_receiver(
            shared_secret,
            (
                session_row["signed_prekey_public_key"],
                session_row["signed_prekey_private_key"],
            ),
        )

    associated_data = _json_bytes(
        {"bootstrap_id": bootstrap_id.hex(), "team_id": team_id.hex()}
    )
    ratchet_state, plaintext = ratchet_decrypt(
        ratchet_state,
        _deserialize_encrypted_message(response["ratchet_message"]),
        associated_data=associated_data,
    )
    decrypted_payload = json.loads(plaintext.decode("utf-8"))
    # Check the sender keys before the bootstrap writes anything: an imported
    # receiver record takes precedence over the distribution of the same chain.
    authorizer_distribution = deserialize_distribution_message(
        decrypted_payload["own_sender_distribution"]
    )
    if not isinstance(decrypted_payload["peer_sender_records"], list):
        raise ValueError("Bootstrap peer sender records are not a list")
    peer_records = [
        deserialize_sender_key_record(record_data)
        for record_data in decrypted_payload["peer_sender_records"]
    ]

    held = spine_bootstrap.check_bundle(
        bytes.fromhex(decrypted_payload["spine_bundle"]), origin, teammate_id.hex(),
        authorizing_team_device_public_key.hex(), session_row["team_device_public_key"].hex(),
    )
    try:
        if not has_clone:
            _materialize_team_baseline(
                team_sync_dir,
                base64.b64decode(decrypted_payload["core_bundle"], validate=True),
                response["core_head"],
            )
            cloned_berth_id = _team_core_berth_id_from_db(team_sync_dir / "core.db")
            if cloned_berth_id is None or cloned_berth_id.hex() != response["core_berth_id"]:
                raise ValueError("Bootstrap Core baseline names a different Core berth")
            if authorizing_team_device_public_key not in get_trusted_device_keys_for_teammate(
                root_dir, participant_hex, team_name, teammate_id
            ):
                raise ValueError(
                    "Bootstrap bundle signer is not trusted by the delivered Core baseline"
                )
        with sqlite3.connect(team_sync_dir / "core.db") as baseline:
            existing = dict(baseline.execute("SELECT object_id, encoded FROM spine_object"))
        if not has_clone and existing != held:
            raise ValueError("Bootstrap Constitution differs from the signed Core baseline")
        if has_clone and (origin not in existing or
                          any(held.get(key) != data for key, data in existing.items())):
            raise ValueError("Bootstrap Constitution does not extend this device's Core baseline")
        if offered_anchor is not None:
            _record_authority_anchor(
                root_dir,
                participant_hex,
                team_id,
                bytes.fromhex(offered_anchor["public_key"]),
                adopted_via="linked-device-bootstrap",
                evidence_ref=(
                    f"linked-bootstrap:{bootstrap_id.hex()}:"
                    f"{hashlib.sha256(response_bytes).hexdigest()}"
                ),
                enrollment_completed=False,
            )
        with attached_note_to_self_connection(root_dir, participant_hex) as conn:
            conn.execute("INSERT OR IGNORE INTO local.team_spine_origin VALUES (?, ?)", (team_id, origin))
            adopted, = conn.execute("SELECT origin FROM local.team_spine_origin WHERE team_id = ?",
                                    (team_id,)).fetchone()
            if adopted != origin:
                raise ValueError("Bootstrap Constitution differs from the adopted origin")
    except Exception:
        if not has_clone:
            shutil.rmtree(team_sync_dir, ignore_errors=True)
            try:
                team_sync_dir.parent.rmdir()
            except OSError:
                pass
        raise
    for peer_record in peer_records:
        install_peer_sender_key(
            device_local_db_path(root_dir, participant_hex),
            team_id,
            peer_record,
        )

    # Prefer the authorizer's receiver record, which can retain older keys.
    # Its current sender distribution is only a fallback if that row is absent.
    install_peer_sender_key(
        device_local_db_path(root_dir, participant_hex),
        team_id,
        receiver_record_from_distribution(authorizer_distribution),
    )

    team_device_private_key = session_row["team_device_private_key"]
    if team_device_private_key is None:
        raise ValueError("Bootstrap session is missing the local Team X private key")

    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        current_device = _current_device_row(conn)
        device_id = current_device[0]
        existing = conn.execute(
            "SELECT public_key FROM team_device_key WHERE team_id = ? AND device_id = ?",
            (team_id, device_id),
        ).fetchone()
        if existing is None:
            key_path = _team_device_key_path(root_dir, participant_hex, team_id, device_id)
            _write_local_secret(key_path, team_device_private_key)
            conn.execute(
                """
                INSERT INTO team_device_key (team_id, device_id, public_key, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (team_id, device_id, session_row["team_device_public_key"], _now_iso()),
            )
            conn.execute(
                """
                INSERT INTO local.team_device_key_secret (team_id, device_id, private_key_ref)
                VALUES (?, ?, ?)
                """,
                (team_id, device_id, str(key_path)),
            )
            conn.commit()

    existing_sender_record = load_team_sender_key(
        device_local_db_path(root_dir, participant_hex),
        team_id,
    )
    expected_sender_device_key_id = key_id_from_public(session_row["team_device_public_key"])
    if existing_sender_record is not None:
        if existing_sender_record.sender_device_key_id != expected_sender_device_key_id:
            raise ValueError("Existing team sender key does not belong to the bootstrapped device")
        sender_distribution = distribution_message_from_record(existing_sender_record)
    else:
        sender_distribution = _initialize_team_sender_key_state(
            device_local_db_path(root_dir, participant_hex),
            team_id,
            expected_sender_device_key_id,
        )

    participant_dir = root_dir / "Participants" / participant_hex
    team_sync_dir = participant_dir / team_name / "Sync"
    team_db_path = team_sync_dir / "core.db"
    engine = _sqlite_engine(team_db_path)
    try:
        with engine.begin() as conn:
            for key, data in held.items():
                conn.execute(text("INSERT OR IGNORE INTO spine_object VALUES (:id, :kind, :data)"),
                             {"id": key, "kind": spine_encoding.decode_object(data)["body"]["kind"],
                              "data": data})
            cert_inserted = _insert_team_certificate_if_missing(
                conn,
                cert,
                issuer_teammate_id=teammate_id,
            )
            # team_device no longer carries storage routing. A linked device
            # shares its teammate's already-announced berth storage, so this
            # bootstrap path records device identity only. Per-linked-device
            # storage announcements are deferred (see FOLLOW-UP.md / #138).
            _upsert_team_device_row(
                conn,
                teammate_id,
                session_row["team_device_public_key"],
            )
            # A Core cloned from the sibling already holds this device's bundle.
            _ensure_device_prekey_bundle_table(conn)
            if conn.execute(
                text("SELECT 1 FROM device_prekey_bundle WHERE device_key_id = :device_key_id"),
                {"device_key_id": expected_sender_device_key_id},
            ).fetchone() is None:
                signed_bundle = _first_device_prekey_bundle(
                    root_dir, participant_hex, team_id=team_id,
                    public_key=session_row["team_device_public_key"], private_key=team_device_private_key,
                )
                _upsert_device_prekey_bundle(
                    conn, device_key_id=expected_sender_device_key_id, signed_bundle=signed_bundle,
                    published_at=signed_bundle["payload"]["published_at"],
                )
    finally:
        engine.dispose()
    if cert_inserted:
        repo = core_signed_repo(root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir))
        repo.stage(["core.db"])
        repo.commit("Received device link cert from bootstrap")

    response_payload = {
        "bootstrap_id_hex": bootstrap_id.hex(),
    }
    _mark_authority_anchor_enrollment_completed(root_dir, participant_hex, team_id)

    # The authorizing sibling may read from the moment we link, even if
    # our Hub first prepares its distribution after we have already pushed.
    # Redistribution still checks that the sibling remains a recipient.
    _distribution_start(
        root_dir, participant_hex, team_id=team_id,
        sender_device_key_id=expected_sender_device_key_id,
        sender_chain_id=sender_distribution.sender_chain_id,
        target_device_key_id=key_id_from_public(authorizing_team_device_public_key),
        current_iteration=sender_distribution.iteration,
    )

    _update_linked_team_bootstrap_session(
        root_dir,
        participant_hex,
        bootstrap_id,
        ratchet_state=ratchet_state,
        one_time_prekey_private_key=None,
        finalized_at=_now_iso(),
        response_payload_json=json.dumps(response_payload, sort_keys=True),
    )

    return response_payload


def complete_linked_device_bootstrap(
    root_dir,
    participant_hex,
    team_name,
    sender_distribution_payload,
):
    raise NotImplementedError(
        "complete_linked_device_bootstrap is retired; finalize the bootstrap and "
        "then publish the new device sender key via redistribute_sender_key"
    )


def _init_team_db(db_path):
    """Initialize a team core.db with the team schema. Returns the engine."""
    engine = _sqlite_engine(db_path)
    with engine.begin() as conn:
        schema_path = pathlib.Path(__file__).parent / "sql" / "core_other_team.sql"
        with open(schema_path, "r") as f:
            schema_script = f.read()
        for statement in schema_script.split(";"):
            statement = statement.strip()
            if statement:
                conn.execute(text(statement))
        conn.execute(text(f"PRAGMA user_version = {TEAM_SCHEMA_VERSION}"))
    return engine


def _install_sqlite_merge_driver(team_sync_dir):
    """Install the splice-sqlite-merge git merge driver for core.db.

    Writes .gitattributes (tracked) and configures the merge driver
    command in .git/config (local only).
    """
    team_sync_dir = pathlib.Path(team_sync_dir)

    # .gitattributes — tracked by git, cloned automatically
    gitattributes = team_sync_dir / ".gitattributes"
    gitattributes.write_text("core.db merge=splice-sqlite\n")

    # Find the splice-sqlite-merge executable.  Git runs the driver through a
    # shell, so the recorded command has to resolve without relying on our own
    # PATH: a virtualenv's script directory is only on PATH when the venv was
    # activated, not when its interpreter is invoked by path.
    merge_bin = shutil.which("splice-sqlite-merge")
    if merge_bin is None:
        # Console scripts are installed next to the running interpreter.
        beside_python = pathlib.Path(sys.executable).parent / "splice-sqlite-merge"
        if not beside_python.is_file():
            raise RuntimeError(
                f"splice-sqlite-merge not found on PATH or at {beside_python}; "
                "core.db merges would fall back to a text merge and conflict"
            )
        merge_bin = str(beside_python)

    driver_cmd = f"{merge_bin} %O %A %B %L %P"
    _Repo(team_sync_dir / ".git", team_sync_dir).config(
        "merge.splice-sqlite.driver", driver_cmd
    )


def _initialize_team_sender_key_state(user_db_path, team_id, sender_device_key_id):
    sender_key, distribution = create_sender_key(team_id, sender_device_key_id)
    save_team_sender_key(user_db_path, team_id, sender_key)
    install_peer_sender_key(
        user_db_path,
        team_id,
        receiver_record_from_distribution(distribution),
    )
    return distribution

def _store_team_certificate(conn, cert: KeyCertificate, issuer_teammate_id: bytes) -> None:
    existing = conn.execute(
        text("SELECT cert_type, subject_key_id, subject_public_key, issuer_key_id, issuer_teammate_id, issued_at, claims, signature FROM key_certificate WHERE cert_id = :cert_id"),
        {"cert_id": cert.cert_id},
    ).first()
    if existing is not None:
        if not _same_team_certificate_row(existing, cert, issuer_teammate_id):
            raise ValueError("Certificate id already exists with different content")
        return
    conn.execute(
        text(
            "INSERT INTO key_certificate ("
            "cert_id, cert_type, subject_key_id, subject_public_key, "
            "issuer_key_id, issuer_teammate_id, issued_at, claims, signature"
            ") VALUES ("
            ":cert_id, :cert_type, :subject_key_id, :subject_public_key, "
            ":issuer_key_id, :issuer_teammate_id, :issued_at, :claims, :signature)"
        ),
        {
            "cert_id": cert.cert_id,
            "cert_type": cert.cert_type,
            "subject_key_id": cert.subject_key_id,
            "subject_public_key": cert.subject_public_key,
            "issuer_key_id": cert.issuer_key_id,
            "issuer_teammate_id": issuer_teammate_id,
            "issued_at": cert.issued_at_iso,
            "claims": json.dumps(cert.claims, sort_keys=True),
            "signature": cert.signature,
        },
    )


def _same_team_certificate_row(row, cert: KeyCertificate, issuer_teammate_id: bytes) -> bool:
    return (
        row[0] == cert.cert_type.value
        and row[1] == cert.subject_key_id
        and row[2] == cert.subject_public_key
        and row[3] == cert.issuer_key_id
        and row[4] == issuer_teammate_id
        and row[5] == cert.issued_at_iso
        and json.loads(row[6]) == cert.claims
        and row[7] == cert.signature
    )


def _insert_team_certificate_if_missing(
    conn,
    cert: KeyCertificate,
    issuer_teammate_id: bytes,
) -> bool:
    result = conn.execute(
        text(
            "INSERT OR IGNORE INTO key_certificate ("
            "cert_id, cert_type, subject_key_id, subject_public_key, "
            "issuer_key_id, issuer_teammate_id, issued_at, claims, signature"
            ") VALUES ("
            ":cert_id, :cert_type, :subject_key_id, :subject_public_key, "
            ":issuer_key_id, :issuer_teammate_id, :issued_at, :claims, :signature)"
        ),
        {
            "cert_id": cert.cert_id,
            "cert_type": cert.cert_type,
            "subject_key_id": cert.subject_key_id,
            "subject_public_key": cert.subject_public_key,
            "issuer_key_id": cert.issuer_key_id,
            "issuer_teammate_id": issuer_teammate_id,
            "issued_at": cert.issued_at_iso,
            "claims": json.dumps(cert.claims, sort_keys=True),
            "signature": cert.signature,
        },
    )
    if result.rowcount > 0:
        return True

    existing = conn.execute(
        text(
            "SELECT cert_type, subject_key_id, subject_public_key, issuer_key_id, "
            "issuer_teammate_id, issued_at, claims, signature "
            "FROM key_certificate WHERE cert_id = :cert_id"
        ),
        {"cert_id": cert.cert_id},
    ).fetchone()
    if existing is None or not _same_team_certificate_row(existing, cert, issuer_teammate_id):
        raise ValueError("Existing team certificate does not match bootstrap certificate")
    return False


def _load_team_certificates(conn, team_id: bytes) -> list[KeyCertificate]:
    rows = conn.execute(
        text(
            "SELECT cert_id, cert_type, subject_key_id, subject_public_key, "
            "issuer_key_id, issuer_teammate_id, issued_at, claims, signature "
            "FROM key_certificate ORDER BY issued_at ASC"
        )
    ).fetchall()
    certs = []
    for row in rows:
        certs.append(
            key_certificate_from_team_db_record(
                team_id=team_id,
                cert_id=row[0],
                cert_type=row[1],
                subject_key_id=row[2],
                subject_public_key=row[3],
                issuer_key_id=row[4],
                issuer_teammate_id=row[5],
                issued_at=row[6],
                claims_json=row[7],
                signature=row[8],
            )
        )
    return certs


def load_teammate_berth_storage_announcements(
    conn,
    teammate_id,
    berth_id,
) -> list[TeammateBerthStorageAnnouncement]:
    if isinstance(teammate_id, str):
        teammate_id = bytes.fromhex(teammate_id)
    if isinstance(berth_id, str):
        berth_id = bytes.fromhex(berth_id)
    rows = conn.execute(
        text(
            f"SELECT {_ANNOUNCEMENT_ROW_COLUMNS} "
            "FROM teammate_berth_storage_announcement "
            "WHERE teammate_id = :teammate_id AND berth_id = :berth_id "
            "ORDER BY announcement_id DESC"
        ),
        {"teammate_id": teammate_id, "berth_id": berth_id},
    ).fetchall()
    return [
        TeammateBerthStorageAnnouncement(
            announcement_id=row[0],
            teammate_id=row[1],
            berth_id=row[2],
            protocol=row[3],
            url=row[4],
            location=row[5],
            announced_at=row[6],
            signer_key_id=row[7],
            signature=row[8],
            read_url=row[9],
        )
        for row in rows
    ]


def selected_teammate_berth_storage_announcement(
    conn,
    teammate_id,
    berth_id,
    key_certificate_view=None,
    *,
    team_id: bytes | None = None,
) -> EffectiveTransportSelection:
    if isinstance(teammate_id, str):
        teammate_id = bytes.fromhex(teammate_id)
    if isinstance(berth_id, str):
        berth_id = bytes.fromhex(berth_id)
    if team_id is None:
        team_id = conn.execute(text("SELECT value FROM team_setting WHERE key = 'team_id'")).scalar()
    if team_id is None:
        raise ValueError("team_id is required for berth storage announcement selection")
    certs = (
        key_certificate_view
        if key_certificate_view is not None
        else _load_team_certificates(conn, team_id)
    )
    return select_effective_teammate_berth_storage(
        teammate_id=teammate_id,
        berth_id=berth_id,
        announcements=load_teammate_berth_storage_announcements(conn, teammate_id, berth_id),
        certs=certs,
        team_id=team_id,
        device_public_keys_by_key_id=_device_public_keys_by_key_id(conn),
    )


def _device_public_keys_by_key_id(conn) -> dict[bytes, bytes]:
    rows = conn.execute(
        text("SELECT device_key_id, public_key FROM team_device")
    ).fetchall()
    return {row[0]: row[1] for row in rows}


def _core_routes_by_teammate(
    conn,
    *,
    team_id: bytes,
    teammate_ids: list[bytes],
) -> dict[bytes, EffectiveTransportSelection]:
    """Select each teammate's effective Core berth storage route.

    Batched: one announcement query for the Core berth, one certificate load,
    one device-key load, and one trust resolution for the whole listing.
    """
    berth_id = _core_berth_id(conn)
    if berth_id is None:
        raise MissingCoreBerthError()
    rows = conn.execute(
        text(
            f"SELECT {_ANNOUNCEMENT_ROW_COLUMNS} "
            "FROM teammate_berth_storage_announcement "
            "WHERE berth_id = :berth_id ORDER BY announcement_id DESC"
        ),
        {"berth_id": berth_id},
    ).fetchall()
    announcements_by_teammate: dict[bytes, list[TeammateBerthStorageAnnouncement]] = {}
    for row in rows:
        announcements_by_teammate.setdefault(row[1], []).append(
            TeammateBerthStorageAnnouncement(
                announcement_id=row[0],
                teammate_id=row[1],
                berth_id=row[2],
                protocol=row[3],
                url=row[4],
                location=row[5],
                announced_at=row[6],
                signer_key_id=row[7],
                signature=row[8],
                read_url=row[9],
            )
        )
    certs = _load_team_certificates(conn, team_id)
    device_public_keys = _device_public_keys_by_key_id(conn)
    trusted_by_teammate = resolve_trusted_device_keys_by_teammate(certs, team_id)
    return {
        teammate_id: select_effective_teammate_berth_storage(
            teammate_id=teammate_id,
            berth_id=berth_id,
            announcements=announcements_by_teammate.get(teammate_id, []),
            team_id=team_id,
            device_public_keys_by_key_id=device_public_keys,
            trusted_public_keys=trusted_by_teammate.get(teammate_id, set()),
        )
        for teammate_id in teammate_ids
    }


def _team_row(root_dir, participant_hex, team_name):
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        row = conn.execute(
            "SELECT id, self_in_team FROM team WHERE name = ?",
            (team_name,),
        ).fetchone()
    if row is None:
        raise ValueError(f"Team '{team_name}' not found in NoteToSelf")
    return row


def get_trusted_device_keys_for_teammate_in_team_db(team_db_path, team_id, teammate_id):
    """Return trusted team-device public keys for one teammate from one team DB."""
    if isinstance(teammate_id, str):
        teammate_id = bytes.fromhex(teammate_id)
    engine = _sqlite_engine(team_db_path)
    try:
        with engine.begin() as conn:
            certs = _load_team_certificates(conn, team_id)
    finally:
        engine.dispose()
    return resolve_trusted_device_keys_for_teammate(certs, team_id, teammate_id)


def get_trusted_device_keys_for_teammate(root_dir, participant_hex, team_name, teammate_id):
    """Return trusted team-device public keys for one teammate from cert history."""
    if isinstance(teammate_id, str):
        teammate_id = bytes.fromhex(teammate_id)
    team_id, _self_in_team = _team_row(root_dir, participant_hex, team_name)
    team_db_path = (
        pathlib.Path(root_dir)
        / "Participants"
        / participant_hex
        / team_name
        / "Sync"
        / "core.db"
    )
    return get_trusted_device_keys_for_teammate_in_team_db(team_db_path, team_id, teammate_id)


def get_trusted_device_keys_by_teammate(root_dir, participant_hex, team_name):
    """Return trusted team-device public keys for every teammate from cert history."""
    team_id, _self_in_team = _team_row(root_dir, participant_hex, team_name)
    team_db_path = (
        pathlib.Path(root_dir)
        / "Participants"
        / participant_hex
        / team_name
        / "Sync"
        / "core.db"
    )
    engine = _sqlite_engine(team_db_path)
    try:
        with engine.begin() as conn:
            certs = _load_team_certificates(conn, team_id)
    finally:
        engine.dispose()
    return resolve_trusted_device_keys_by_teammate(certs, team_id)


def _removal_statuses(conn, root_dir, participant_hex, team_id):
    """Return removal outcomes by teammate; unavailable views leave members active."""
    try:
        anchor = _adopted_anchor_or_pause(root_dir, participant_hex, team_id)
    except berth_authority.MissingAuthorityAnchor:
        return {}
    try:
        if _core_berth_id(conn) is None:
            return {}
    except AmbiguousCoreBerthError:
        return {}
    view = _load_transitional_view(conn, team_id, anchor)
    effective = set(view.effective_removals)
    disputed = set(view.disputed_removals)
    statuses = {}
    for event_id, encoded in conn.execute(text(
        "SELECT event_id, encoded FROM constitution_event WHERE event_type = 'teammate_removed'"
    )):
        target = bytes.fromhex(decode_event(encoded).payload["teammate_id"])
        if event_id in effective:
            statuses[target] = "removed"
        elif event_id in disputed and statuses.get(target) != "removed":
            statuses[target] = "disputed"
    return statuses


def get_current_recipient_device_keys_by_teammate(root_dir, participant_hex, team_name):
    """Choose sender-key recipients: the devices in the anchored view, with effective removals applied."""
    team_id, _self_in_team = _team_row(root_dir, participant_hex, team_name)
    engine = _sqlite_engine(_team_db_path(root_dir, participant_hex, team_name))
    try:
        with engine.begin() as conn:
            return _anchored_trusted_keys(conn, root_dir, participant_hex, team_id)
    finally:
        engine.dispose()


def _team_sync_dir(root_dir, participant_hex, team_name) -> pathlib.Path:
    team_name = _validate_team_name(team_name)
    return pathlib.Path(root_dir) / "Participants" / participant_hex / team_name / "Sync"


def _uuid7_after(lower_bound: bytes | None) -> bytes:
    """Mint a UUIDv7 that sorts strictly after `lower_bound`.

    The generator is random within a millisecond, so a replacement row minted
    in the same millisecond as the row it supersedes is not guaranteed to sort
    last. Announcement selection orders by descending `announcement_id`, so a
    publisher replacing its own route must force the ordering rather than rely
    on insertion order.
    """
    candidate = uuid7()
    if lower_bound is None or candidate > lower_bound:
        return candidate
    if not is_uuid7(lower_bound):
        raise ValueError("Announcement ordering bound is not a UUIDv7")

    timestamp = int.from_bytes(lower_bound[:6], "big")
    rand_a = ((lower_bound[6] & 0x0F) << 8) | lower_bound[7]
    rand_b = ((lower_bound[8] & 0x3F) << 56) | int.from_bytes(
        lower_bound[9:], "big"
    )
    if rand_b < (1 << 62) - 1:
        rand_b += 1
    elif rand_a < (1 << 12) - 1:
        rand_a += 1
        rand_b = 0
    elif timestamp < (1 << 48) - 1:
        timestamp += 1
        rand_a = 0
        rand_b = 0
    else:
        raise ValueError("UUIDv7 announcement ordering space is exhausted")

    return (
        timestamp.to_bytes(6, "big")
        + bytes([0x70 | (rand_a >> 8), rand_a & 0xFF])
        + bytes([0x80 | (rand_b >> 56)])
        + (rand_b & ((1 << 56) - 1)).to_bytes(7, "big")
    )


def _insert_teammate_berth_storage_announcement(
    conn,
    *,
    team_id: bytes,
    teammate_id: bytes,
    berth_id: bytes,
    allocation_record,
    private_key,
    public_key: bytes,
) -> dict:
    """Sign and insert a teammate-berth storage announcement using an open conn.

    Transaction-safe core of `publish_teammate_berth_storage_announcement`.
    A flow that already holds a write transaction on the team `core.db` must
    call this with its live `conn` rather than the public helper, which opens
    its own engine and would deadlock (`database is locked`) against the
    caller's open transaction.
    """
    signer_key_id = key_id_from_public(public_key)
    protocol = allocation_record["protocol"]
    url = allocation_record["url"]
    location = allocation_record["location"]
    read_url = allocation_record.get("read_url") or ""

    selected = selected_teammate_berth_storage_announcement(
        conn,
        teammate_id,
        berth_id,
        team_id=team_id,
    )
    # Reuse only this device's own row: route readiness and the Hub's
    # own-storage check both need an announcement this device signed, so a
    # sibling device's row for the same storage does not count.
    if (
        selected.status == "announced"
        and selected.transport is not None
        and selected.signer_key_id == signer_key_id
        and selected.transport.protocol == protocol
        and selected.transport.url == url
        and selected.transport.location == location
        and selected.transport.read_url == read_url
    ):
        return {
            "wrote": False,
            "announcement_id_hex": (
                selected.announcement_id.hex()
                if selected.announcement_id is not None
                else None
            ),
            "teammate_id_hex": teammate_id.hex(),
            "berth_id_hex": berth_id.hex(),
            "signer_key_id_hex": (
                selected.signer_key_id.hex()
                if selected.signer_key_id is not None
                else signer_key_id.hex()
            ),
            "signature_hex": selected.signature.hex(),
            "protocol": protocol,
            "url": url,
            "location": location,
            "read_url": read_url,
            "team_id_hex": team_id.hex(),
        }

    # Minted here, immediately before signing. Never apply this where a row
    # arrives already signed: `announcement_id` is inside the canonical signed
    # bytes, so renumbering an imported peer or sidecar row would invalidate it.
    announcement = TeammateBerthStorageAnnouncement(
        announcement_id=_uuid7_after(selected.announcement_id),
        teammate_id=teammate_id,
        berth_id=berth_id,
        protocol=protocol,
        url=url,
        location=location,
        announced_at=_now_iso(),
        signer_key_id=signer_key_id,
        signature=b"",
        read_url=read_url,
    )
    signature = _sign_bytes(
        private_key,
        canonical_teammate_berth_storage_announcement_bytes(announcement),
    )
    signed_announcement = replace(announcement, signature=signature)
    conn.execute(
        text(
            "INSERT INTO teammate_berth_storage_announcement "
            f"({_ANNOUNCEMENT_ROW_COLUMNS}) "
            "VALUES (:announcement_id, :teammate_id, :berth_id, :protocol, "
            ":url, :location, :announced_at, :signer_key_id, :signature, :read_url)"
        ),
        {
            "announcement_id": signed_announcement.announcement_id,
            "teammate_id": signed_announcement.teammate_id,
            "berth_id": signed_announcement.berth_id,
            "protocol": signed_announcement.protocol,
            "url": signed_announcement.url,
            "location": signed_announcement.location,
            "announced_at": signed_announcement.announced_at,
            "signer_key_id": signed_announcement.signer_key_id,
            "signature": signed_announcement.signature,
            "read_url": signed_announcement.read_url,
        },
    )
    return {
        "wrote": True,
        "announcement_id_hex": signed_announcement.announcement_id.hex(),
        "teammate_id_hex": signed_announcement.teammate_id.hex(),
        "berth_id_hex": signed_announcement.berth_id.hex(),
        "signer_key_id_hex": signed_announcement.signer_key_id.hex(),
        "signature_hex": signed_announcement.signature.hex(),
        "protocol": signed_announcement.protocol,
        "url": signed_announcement.url,
        "location": signed_announcement.location,
        "read_url": signed_announcement.read_url,
        "announced_at": signed_announcement.announced_at,
        "team_id_hex": team_id.hex(),
    }


def publish_teammate_berth_storage_announcement(
    root_dir,
    participant_hex,
    team_name,
    teammate_id,
    berth_id,
    allocation_record,
    signer_key=None,
) -> dict:
    root_dir = pathlib.Path(root_dir)
    if isinstance(teammate_id, str):
        teammate_id = bytes.fromhex(teammate_id)
    if isinstance(berth_id, str):
        berth_id = bytes.fromhex(berth_id)

    team_id, _self_in_team = _team_row(root_dir, participant_hex, team_name)
    if signer_key is None:
        private_key, public_key = get_current_team_device_key(
            root_dir, participant_hex, team_name
        )
    else:
        private_key, public_key = signer_key

    team_db_path = _team_sync_dir(root_dir, participant_hex, team_name) / "core.db"
    ensure_team_db_schema(team_db_path)
    engine = _sqlite_engine(team_db_path)
    try:
        with engine.begin() as conn:
            return _insert_teammate_berth_storage_announcement(
                conn,
                team_id=team_id,
                teammate_id=teammate_id,
                berth_id=berth_id,
                allocation_record=allocation_record,
                private_key=private_key,
                public_key=public_key,
            )
    finally:
        engine.dispose()


def _team_db_path(root_dir, participant_hex, team_name) -> pathlib.Path:
    return _team_sync_dir(root_dir, participant_hex, team_name) / "core.db"


def _validate_team_name(team_name: str) -> str:
    if "/" in team_name or "\\" in team_name or ".." in team_name:
        raise ValueError("Invalid team name")
    return team_name


def has_local_team_clone(root_dir, participant_hex, team_name) -> bool:
    return _team_db_path(root_dir, participant_hex, team_name).exists()


def _own_device_storage_announcement(
    conn,
    *,
    teammate_id: bytes,
    berth_id: bytes,
    signer_public_key: bytes,
    allocation: dict,
) -> TeammateBerthStorageAnnouncement | None:
    """Return this device's own valid announcement for `allocation`, if present.

    Deliberately independent of membership-cert trust: an invitee whose
    admission has not finalized still holds their own route. This mirrors the
    Hub's `_has_current_device_storage_announcement` gate, so route readiness
    and the Hub's own-storage check cannot disagree.
    """
    signer_key_id = key_id_from_public(signer_public_key)
    for announcement in load_teammate_berth_storage_announcements(
        conn, teammate_id, berth_id
    ):
        if (
            announcement.signer_key_id != signer_key_id
            or announcement.protocol != allocation["protocol"]
            or announcement.url != allocation["url"]
            or announcement.location != allocation["location"]
            or announcement.read_url != (allocation.get("read_url") or "")
        ):
            continue
        if verify_teammate_berth_storage_announcement_signature(
            announcement, signer_public_key
        ):
            return announcement
    return None


def candidate_announcement_status(
    root_dir, participant_hex, team_name, state, route
) -> str:
    """Whether any trusted device of this participant announced exactly this route.

    Evidence about a placement candidate, not a permission. Broader than the
    Hub's own-storage gate, which takes the newest selection or this device's
    own: a sibling's candidate is announced by the sibling's key, and that is
    still a trusted device key of this teammate.

    Returns "announced", "missing", or "unknown" when there is no local team
    state to check it against.
    """
    if state["team_id"] is None or state["self_in_team"] is None:
        return "unknown"
    berth_id = state["core_berth_id"]
    if berth_id is None:
        return "unknown"
    engine = _sqlite_engine(_team_db_path(root_dir, participant_hex, team_name))
    try:
        with engine.begin() as conn:
            trusted = resolve_trusted_device_keys_for_teammate(
                _load_team_certificates(conn, state["team_id"]),
                state["team_id"],
                state["self_in_team"],
            )
            public_keys = _device_public_keys_by_key_id(conn)
            announcements = load_teammate_berth_storage_announcements(
                conn, state["self_in_team"], berth_id
            )
    finally:
        engine.dispose()
    for announcement in announcements:
        if (
            announcement.protocol != route["protocol"]
            or announcement.url != route["url"]
            or announcement.location != route["location"]
        ):
            continue
        signer_public_key = public_keys.get(announcement.signer_key_id)
        if signer_public_key is None or signer_public_key not in trusted:
            continue
        if verify_teammate_berth_storage_announcement_signature(
            announcement, signer_public_key
        ):
            return "announced"
    return "missing"


def berth_placement_state(root_dir, participant_hex, berth_id) -> str:
    """Say whether a berth's placement is settled, paused, or ambiguous.

    "paused" is the durable device-local record of a question a human holds;
    "ambiguous" is several live rows with no pause recorded, which the Hub
    also refuses on its own. Both mean no location here was chosen.
    """
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        if berth_source_decision.read_pause(conn, berth_id) is not None:
            return "paused"
        live = conn.execute(
            "SELECT COUNT(*) FROM berth_cloud_allocation WHERE berth_id = ?",
            (berth_id,),
        ).fetchone()[0]
    return "ambiguous" if live > 1 else "settled"


def derive_team_join_state(
    root_dir, participant_hex, team_name, app_name="SmallSeaCollectiveCore"
) -> dict:
    """Derive local join, admission, and route state for one team.

    Route, placement and allocation describe `app_name`'s berth, reported as
    `berth_id`. `core_berth_id` is set only when that berth is Core's.

    Everything here is read back from the clone, the NoteToSelf `team` row, the
    team device key, the membership-cert view, and the announcement query --
    no stored status column and no read of `admission_proposal`, which the
    inviter may never have pushed.
    """
    root_dir = pathlib.Path(root_dir)
    state = {
        "join": "absent",
        "admission": "pending",
        "route": "pending",
        "team_id": None,
        "self_in_team": None,
        "device_public_key": None,
        "device_key_id": None,
        "core_berth_id": None,
        "berth_id": None,
        "allocation": None,
        "placement": "settled",
    }
    if not has_local_team_clone(root_dir, participant_hex, team_name):
        return state
    try:
        team_id, self_in_team = _team_row(root_dir, participant_hex, team_name)
        _private_key, public_key = get_current_team_device_key(
            root_dir, participant_hex, team_name
        )
    except (ValueError, FileNotFoundError):
        return state

    state.update(
        join="complete",
        team_id=team_id,
        self_in_team=self_in_team,
        device_public_key=public_key,
        device_key_id=key_id_from_public(public_key),
    )

    engine = _sqlite_engine(_team_db_path(root_dir, participant_hex, team_name))
    try:
        with engine.begin() as conn:
            trusted = resolve_trusted_device_keys_for_teammate(
                _load_team_certificates(conn, team_id), team_id, self_in_team
            )
            if public_key in trusted:
                state["admission"] = "finalized"
            if app_name == "SmallSeaCollectiveCore":
                core_berth_id = _core_berth_id(conn)
                state["core_berth_id"] = core_berth_id
            else:
                with attached_note_to_self_connection(
                    root_dir, participant_hex
                ) as nts_conn:
                    registered = nts_conn.execute(
                        "SELECT COUNT(*) FROM app WHERE name = ?", (app_name,)
                    ).fetchone()[0]
                if registered > 1:
                    raise ValueError(
                        f"App name '{app_name}' is ambiguous for this participant"
                    )
                core_berth_id = _single_berth_id_for_app(conn, app_name)
            state["berth_id"] = core_berth_id
            if core_berth_id is None:
                return state
            state["placement"] = berth_placement_state(
                root_dir, participant_hex, core_berth_id
            )
            if state["placement"] != "settled":
                # Deriving a route from either of several disputed rows would
                # report a decision nobody made. The report says the placement
                # is open and leaves the allocation unset.
                return state
            allocation = get_berth_cloud_allocation_for_berth(
                root_dir, participant_hex, core_berth_id
            )
            state["allocation"] = allocation
            if allocation is not None and _own_device_storage_announcement(
                conn,
                teammate_id=self_in_team,
                berth_id=core_berth_id,
                signer_public_key=public_key,
                allocation=allocation,
            ) is not None:
                state["route"] = "ready"
    finally:
        engine.dispose()
    return state


def selected_own_berth_storage_announcement(
    root_dir, participant_hex, team_name, state
) -> TeammateBerthStorageAnnouncement | None:
    """Return the row this device published for its current Core allocation.

    This is the same row `derive_team_join_state` reads to call the route
    ready, so an exported sidecar is field-for-field the invitee's stored row
    rather than a reconstruction.
    """
    if state["core_berth_id"] is None or state["allocation"] is None:
        return None
    engine = _sqlite_engine(_team_db_path(root_dir, participant_hex, team_name))
    try:
        with engine.begin() as conn:
            return _own_device_storage_announcement(
                conn,
                teammate_id=state["self_in_team"],
                berth_id=state["core_berth_id"],
                signer_public_key=state["device_public_key"],
                allocation=state["allocation"],
            )
    finally:
        engine.dispose()


def eligible_acceptance_artifact(
    root_dir, participant_hex, state
) -> tuple[dict | None, str | None]:
    """Return the stored acceptance artifact for exactly this derived join.

    Eligibility is by the join's own fields -- team, author teammate, author
    device key -- never by team name or insertion order. `proposal_id` and
    `nonce` are the artifact's own stored copies, which is what binds the
    exported bytes to the record they were signed over.

    Returns `(artifact, None)` or `(None, reason)` with `artifact_missing` or
    `artifact_stale`.
    """
    if state["join"] != "complete":
        return None, "artifact_missing"
    stored = list_admission_acceptance_artifacts(
        root_dir, participant_hex, state["team_id"]
    )
    if not stored:
        return None, "artifact_missing"
    eligible = [
        artifact
        for artifact in stored
        if artifact["author_teammate_id"] == state["self_in_team"]
        and artifact["author_device_key_id"] == state["device_key_id"]
    ]
    if len(eligible) == 1:
        return eligible[0], None
    # Zero matches means the local join moved on past these bytes. More than
    # one means two signed acceptances describe this exact join and nothing in
    # the local state says which is current; refusing both is the only answer
    # that cannot circulate the wrong bytes.
    return None, "artifact_stale"


ACCEPTANCE_COURIER_ENVELOPE = "invitation_acceptance_courier"


def read_teammate_berth_storage_announcement(
    root_dir,
    participant_hex,
    team_name,
    announcement_id: bytes,
    signature: bytes,
    signer_public_key: bytes,
) -> TeammateBerthStorageAnnouncement | None:
    """Read one stored announcement row back by its ID and signature.

    The publish result is not a full row -- its no-op branch omits
    `announced_at` -- so the sidecar is always read back from the DB rather
    than reconstructed. A forged copy can share both the ID and the signature
    while changing other fields, so only a row that verifies under
    `signer_public_key` counts.
    """
    engine = _sqlite_engine(_team_db_path(root_dir, participant_hex, team_name))
    try:
        with engine.begin() as conn:
            rows = conn.execute(
                text(
                    f"SELECT {_ANNOUNCEMENT_ROW_COLUMNS} "
                    "FROM teammate_berth_storage_announcement "
                    "WHERE announcement_id = :announcement_id AND signature = :signature"
                ),
                {"announcement_id": announcement_id, "signature": signature},
            ).fetchall()
    finally:
        engine.dispose()
    for row in rows:
        announcement = TeammateBerthStorageAnnouncement(*row)
        if verify_teammate_berth_storage_announcement_signature(announcement, signer_public_key):
            return announcement
    return None


def serialize_berth_storage_announcement(
    announcement: TeammateBerthStorageAnnouncement,
) -> dict:
    return {
        "announcement_id": announcement.announcement_id.hex(),
        "teammate_id": announcement.teammate_id.hex(),
        "berth_id": announcement.berth_id.hex(),
        "protocol": announcement.protocol,
        "url": announcement.url,
        "location": announcement.location,
        "announced_at": announcement.announced_at,
        "signer_key_id": announcement.signer_key_id.hex(),
        "signature": announcement.signature.hex(),
        "read_url": announcement.read_url,
    }


def acceptance_prekey_bundle(root_dir, participant_hex, team_name) -> dict:
    """This device's signed prekey bundle, to courier beside its acceptance.

    With it, the devices of teammates who take the inviter's Core can send
    this device their sender keys before they have read its own Core. The
    device publishes the same prekey itself when it imports the admission
    package.
    """
    team_id, _teammate_id = _team_row(root_dir, participant_hex, team_name)
    private_key, public_key = get_current_team_device_key(root_dir, participant_hex, team_name)
    return _first_device_prekey_bundle(
        root_dir, participant_hex, team_id=team_id, public_key=public_key, private_key=private_key,
    )


def build_acceptance_courier_token(
    acceptance_token: str, route: dict | None, prekey_bundle: dict | None = None,
) -> str:
    """Wrap the stored base acceptance, attaching a signed route and prekey bundle beside it.

    The acceptance token is carried verbatim: neither sidecar is part of the
    admission record's signed fields, so attaching or changing one leaves the
    acceptance's canonical bytes and `record_id` untouched.
    """
    return _tokenize(
        {
            "envelope": ACCEPTANCE_COURIER_ENVELOPE,
            "admission_acceptance": acceptance_token,
            "route": route,
            "prekey_bundle": prekey_bundle,
        }
    )


def export_admission_acceptance(root_dir, participant_hex, artifact) -> str:
    """Mark the artifact exported and return its stored acceptance token."""
    mark_admission_acceptance_artifact_exported(
        root_dir,
        participant_hex,
        artifact["team_id"],
        artifact["proposal_id"],
    )
    return artifact["acceptance_token"]


def get_note_to_self_adopted_signal_count(root_dir, participant_hex, berth_id: bytes) -> int | None:
    return get_note_to_self_adopted_count(root_dir, participant_hex, berth_id)


def set_note_to_self_adopted_signal_count(
    root_dir, participant_hex, berth_id: bytes, count: int
) -> None:
    set_note_to_self_adopted_count(root_dir, participant_hex, berth_id, count)


def _core_berth_role(conn, teammate_id: bytes) -> str | None:
    row = conn.execute(
        text(
            "SELECT br.role "
            "FROM berth_role br "
            "JOIN team_app_berth tab ON tab.id = br.berth_id "
            "JOIN app a ON a.id = tab.app_id "
            "WHERE br.teammate_id = :teammate_id AND a.name = 'SmallSeaCollectiveCore' "
            "LIMIT 1"
        ),
        {"teammate_id": teammate_id},
    ).fetchone()
    return row[0] if row is not None else None


def _delete_peer_sender_key_rows(db_path: str | pathlib.Path, team_id: bytes, sender_device_key_ids: list[bytes]):
    if not sender_device_key_ids:
        return
    placeholders = ", ".join("?" for _ in sender_device_key_ids)
    params = [team_id, *sender_device_key_ids]
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            f"DELETE FROM peer_sender_key WHERE team_id = ? AND sender_device_key_id IN ({placeholders})",
            params,
        )
        conn.commit()


def _runtime_reconciliation_state_row(root_dir, participant_hex: str, team_id: bytes):
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            """
            SELECT team_id,
                   trusted_teammate_ids_json,
                   trusted_device_key_ids_json,
                   last_sender_device_key_id,
                   last_sender_chain_id,
                   updated_at
            FROM runtime_reconciliation_state
            WHERE team_id = ?
            """,
            (team_id,),
        ).fetchone()


def _store_runtime_reconciliation_state(
    root_dir,
    participant_hex: str,
    *,
    team_id: bytes,
    trusted_teammate_ids_hex: list[str],
    trusted_device_key_ids_hex: list[str],
    last_sender_device_key_id: bytes | None,
    last_sender_chain_id: bytes | None,
) -> None:
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO runtime_reconciliation_state (
                team_id,
                trusted_teammate_ids_json,
                trusted_device_key_ids_json,
                last_sender_device_key_id,
                last_sender_chain_id,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                team_id,
                _json_dumps_sorted(sorted(trusted_teammate_ids_hex)),
                _json_dumps_sorted(sorted(trusted_device_key_ids_hex)),
                last_sender_device_key_id,
                last_sender_chain_id,
                _now_iso(),
            ),
        )
        conn.commit()


def _delivery_exists(
    root_dir,
    participant_hex: str,
    *,
    team_id: bytes,
    sender_device_key_id: bytes,
    sender_chain_id: bytes,
    target_device_key_id: bytes,
    target_signed_prekey_id: bytes | None,
) -> bool:
    """True if this sender chain went to the target for the signed prekey it publishes now.

    A target that has rotated its signed prekey may already have pruned the one
    an earlier delivery used, so that delivery no longer counts.
    """
    if target_signed_prekey_id is None:
        return False
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        row = conn.execute(
            """
            SELECT 1
            FROM redistribution_delivery
            WHERE team_id = ?
              AND sender_device_key_id = ?
              AND sender_chain_id = ?
              AND target_device_key_id = ?
              AND target_signed_prekey_id = ?
            """,
            (team_id, sender_device_key_id, sender_chain_id, target_device_key_id,
             target_signed_prekey_id),
        ).fetchone()
    return row is not None


def mark_redistribution_delivery(
    root_dir,
    participant_hex: str,
    *,
    team_id: bytes,
    sender_device_key_id: bytes,
    sender_chain_id: bytes,
    target_device_key_id: bytes,
    target_signed_prekey_id: bytes,
) -> None:
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO redistribution_delivery (
                team_id,
                sender_device_key_id,
                sender_chain_id,
                target_device_key_id,
                target_signed_prekey_id,
                delivered_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                team_id,
                sender_device_key_id,
                sender_chain_id,
                target_device_key_id,
                target_signed_prekey_id,
                _now_iso(),
            ),
        )
        conn.commit()


def _distribution_start(
    root_dir, participant_hex: str, *, team_id: bytes, sender_device_key_id: bytes,
    sender_chain_id: bytes, target_device_key_id: bytes, current_iteration: int,
) -> int:
    """Earliest iteration a distribution to this target must cover.

    Record it at linking for the authorizing sibling, or for other recipients
    before an encrypted team upload or when preparing a distribution. Record before upload so the
    start survives an upload whose delivery record is lost. The earliest one
    wins: an overlapping call that read the sender later may record first.
    """
    key = (team_id, sender_device_key_id, sender_chain_id, target_device_key_id)
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        conn.execute(
            """
            INSERT INTO redistribution_start (
                team_id, sender_device_key_id, sender_chain_id, target_device_key_id,
                first_iteration
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT DO UPDATE
            SET first_iteration = excluded.first_iteration
            WHERE excluded.first_iteration < first_iteration
            """,
            (*key, current_iteration),
        )
        [first_iteration] = conn.execute(
            """
            SELECT first_iteration FROM redistribution_start
            WHERE team_id = ? AND sender_device_key_id = ?
              AND sender_chain_id = ? AND target_device_key_id = ?
            """,
            key,
        ).fetchone()
        conn.commit()
    return first_iteration


def save_distribution_starts(root_dir, participant_hex, team_name) -> None:
    """Save where each current recipient device's distribution must start, before we publish.

    A sender key prepared after the publication then still covers it. This
    needs no prekey, so it includes a device whose prekey has yet to reach us.
    """
    team_id, _self_in_team = _team_row(root_dir, participant_hex, team_name)
    sender = load_team_sender_key(device_local_db_path(root_dir, participant_hex), team_id)
    if sender is None:
        return
    recipients = get_current_recipient_device_keys_by_teammate(root_dir, participant_hex, team_name)
    for public_keys in recipients.values():
        for public_key in public_keys:
            device_key_id = key_id_from_public(public_key)
            if device_key_id != sender.sender_device_key_id:
                _distribution_start(
                    root_dir, participant_hex, team_id=team_id,
                    sender_device_key_id=sender.sender_device_key_id,
                    sender_chain_id=sender.chain_id,
                    target_device_key_id=device_key_id,
                    current_iteration=sender.iteration,
                )


def readers_marker(root_dir, participant_hex, team_name) -> str:
    """An opaque value that changes whenever someone may be unable to open what we have published.

    That happens when a device joins, since we encrypted earlier work before it
    had our key, and when our sender key is replaced, since any device may not
    have collected the old one.
    """
    team_id, _self_in_team = _team_row(root_dir, participant_hex, team_name)
    sender = load_team_sender_key(device_local_db_path(root_dir, participant_hex), team_id)
    recipients = get_current_recipient_device_keys_by_teammate(root_dir, participant_hex, team_name)
    return hashlib.sha256(_json_bytes([
        sender.chain_id.hex() if sender else None,
        sorted(key.hex() for keys in recipients.values() for key in keys),
    ])).hexdigest()


def last_stored_core_file(root_dir, participant_hex, team_name) -> pathlib.Path:
    """Where the Manager keeps the last head of the team's Core that it knows is in storage."""
    # Beside the Sync git repo, not inside it, to avoid polluting it.
    return _team_sync_dir(root_dir, participant_hex, team_name).with_name(".ss_last_push")


@functools.lru_cache(maxsize=64)
def _core_commit_delegates(git_dir, commit: str, berth_id: bytes, workhorse_public_key: str) -> bool:
    """Whether the Core in this commit gives the key permission to sign for the berth."""
    if not commit:  # Git would read :core.db from the local index.
        return False
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.deserialize(_Repo(git_dir)._run_binary(["--no-replace-objects", "cat-file", "blob", f"{commit}:core.db"]).stdout)
        return conn.execute(
            "SELECT 1 FROM workhorse_delegation WHERE berth_id = ? AND workhorse_public_key = ?",
            (berth_id, workhorse_public_key),
        ).fetchone() is not None


def _signing_permission_is_in(root_dir, participant_hex, team_name, berth_id: bytes, core_heads) -> bool:
    """Whether any of these versions of Core holds this device's permission to sign for the berth.

    True if this device has never signed for it, since then nothing needs one.
    """
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        device_id = _current_device_row(conn)[0]
    if not _workhorse_signing_key_path(root_dir, participant_hex, device_id, berth_id).exists():
        return True
    git_dir = _team_sync_dir(root_dir, participant_hex, team_name) / ".git"
    public_key = get_workhorse_signing_public_key(root_dir, participant_hex, berth_id)
    return any(_core_commit_delegates(git_dir, head, berth_id, public_key) for head in core_heads)


def _brought_by_link(root_dir, participant_hex, team_id: bytes, device_public_key: bytes) -> tuple[set, set]:
    """The versions of our Core and the sender chains that we gave a device when we linked it."""
    with closing(sqlite3.connect(device_local_db_path(root_dir, participant_hex))) as conn:
        rows = conn.execute(
            "SELECT core_head, sender_chain_id FROM pending_linked_team_bootstrap "
            "WHERE team_id = ? AND peer_team_device_public_key = ? AND core_head IS NOT NULL",
            (team_id, device_public_key),
        ).fetchall()
    return {head for head, _chain in rows}, {chain for _head, chain in rows}


def needed_by_own_devices(root_dir, participant_hex, team_name, berth_id: bytes) -> list[str]:
    """What must keep running here before our other devices can use what this device uploads to a berth.

    "manager" while a device of ours can't get this device's permission to sign,
    and "hub" while one has yet to be sent our sender key. A device that we
    linked got both as they stood then. Empty means that they can finish without
    this device, not that they have.
    """
    team_id, self_in_team = _team_row(root_dir, participant_hex, team_name)
    ours = get_current_recipient_device_keys_by_teammate(root_dir, participant_hex, team_name).get(self_in_team, [])
    _private_key, this_device = get_current_team_device_key(root_dir, participant_hex, team_name)
    others = [key for key in ours if key != this_device]
    if not others:
        return []
    links = {key: _brought_by_link(root_dir, participant_hex, team_id, key) for key in others}
    stored = last_stored_core_file(root_dir, participant_hex, team_name)
    stored_heads = {stored.read_text().strip()} if stored.exists() else set()
    needed = []
    if not all(
        _signing_permission_is_in(root_dir, participant_hex, team_name, berth_id, stored_heads | heads)
        for heads, _chains in links.values()
    ):
        needed.append("manager")
    sender = load_team_sender_key(device_local_db_path(root_dir, participant_hex), team_id)
    prekeys = _current_signed_prekey_ids(root_dir, participant_hex, team_name, team_id, {self_in_team: others})
    if sender is None or not all(
        sender.chain_id in chains or _delivery_exists(
            root_dir, participant_hex, team_id=team_id, sender_device_key_id=sender.sender_device_key_id,
            sender_chain_id=sender.chain_id, target_device_key_id=key_id_from_public(key),
            target_signed_prekey_id=prekeys.get(key_id_from_public(key)),
        )
        for key, (_heads, chains) in links.items()
    ):
        needed.append("hub")
    return needed


def _receipt_exists(
    root_dir,
    participant_hex: str,
    *,
    team_id: bytes,
    sender_device_key_id: bytes,
    sender_chain_id: bytes,
    target_device_key_id: bytes,
) -> bool:
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        row = conn.execute(
            """
            SELECT 1
            FROM redistribution_receipt
            WHERE team_id = ?
              AND sender_device_key_id = ?
              AND sender_chain_id = ?
              AND target_device_key_id = ?
            """,
            (team_id, sender_device_key_id, sender_chain_id, target_device_key_id),
        ).fetchone()
    return row is not None


def mark_redistribution_receipt(
    root_dir,
    participant_hex: str,
    *,
    team_id: bytes,
    sender_device_key_id: bytes,
    sender_chain_id: bytes,
    target_device_key_id: bytes,
) -> None:
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO redistribution_receipt (
                team_id,
                sender_device_key_id,
                sender_chain_id,
                target_device_key_id,
                received_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                team_id,
                sender_device_key_id,
                sender_chain_id,
                target_device_key_id,
                _now_iso(),
            ),
        )
        conn.commit()


def runtime_redistribution_artifact_path(target_device_key_id: bytes, sender_device_key_id: bytes) -> str:
    return (
        "runtime/redistribution/"
        f"{target_device_key_id.hex()}/{sender_device_key_id.hex()}.json"
    )


def peek_redistribution_payload_metadata(distribution_payload: str) -> dict:
    payload = _untokenize(distribution_payload)
    return {
        "team_id_hex": payload["team_id"],
        "sender_device_key_id_hex": payload["sender_device_key_id"],
        "sender_chain_id_hex": payload["sender_chain_id"],
        "target_device_key_id_hex": payload["target_device_key_id"],
    }


def rotate_team_sender_key(root_dir, participant_hex, team_name):
    root_dir = pathlib.Path(root_dir)
    team_id, _teammate_id = _team_row(root_dir, participant_hex, team_name)
    _team_device_private_key, team_device_public_key = get_current_team_device_key(
        root_dir, participant_hex, team_name
    )
    sender_device_key_id = key_id_from_public(team_device_public_key)
    sender_record, distribution = create_sender_key(team_id, sender_device_key_id)
    user_db_path = device_local_db_path(root_dir, participant_hex)
    save_team_sender_key(user_db_path, team_id, sender_record)
    install_peer_sender_key(user_db_path, team_id, receiver_record_from_distribution(distribution))
    return {
        "team_id_hex": team_id.hex(),
        "sender_device_key_id_hex": distribution.sender_device_key_id.hex(),
        "sender_distribution": serialize_distribution_message(distribution),
    }


def redistribute_sender_key(root_dir, participant_hex, team_name, target_device_key_ids=None):
    root_dir = pathlib.Path(root_dir)
    team_id, _self_in_team = _team_row(root_dir, participant_hex, team_name)
    team_db_path = _team_db_path(root_dir, participant_hex, team_name)
    user_db_path = device_local_db_path(root_dir, participant_hex)
    sender_record = load_team_sender_key(user_db_path, team_id)
    if sender_record is None:
        raise ValueError(f"No local sender key found for team '{team_name}'")

    sender_distribution = distribution_message_from_record(sender_record)
    _sender_private_key, sender_team_device_public_key = get_current_team_device_key(
        root_dir, participant_hex, team_name
    )
    sender_device_key_id = key_id_from_public(sender_team_device_public_key)
    requested_target_ids = None
    if target_device_key_ids is not None:
        requested_target_ids = {
            bytes.fromhex(target) if isinstance(target, str) else target
            for target in target_device_key_ids
        }

    trusted_public_keys_by_teammate = get_current_recipient_device_keys_by_teammate(
        root_dir, participant_hex, team_name
    )
    candidate_public_keys: dict[bytes, bytes] = {}
    for teammate_id, public_keys in trusted_public_keys_by_teammate.items():
        for public_key in public_keys:
            device_key_id = key_id_from_public(public_key)
            if device_key_id == sender_device_key_id:
                continue
            if requested_target_ids is not None and device_key_id not in requested_target_ids:
                continue
            candidate_public_keys[device_key_id] = public_key

    engine = _sqlite_engine(team_db_path)
    artifacts = []
    skipped = []
    try:
        with engine.begin() as conn:
            # Every Constitution event this device holds travels with the
            # sender key, so a recipient who has not yet learned of this device
            # can check the events that link it (a device introduction).
            constitution_events = [
                row[0].hex() for row in conn.execute(
                    text("SELECT encoded FROM constitution_event ORDER BY event_id")
                )
            ]
            for device_key_id, public_key in sorted(candidate_public_keys.items()):
                bundle = _load_device_prekey_bundle(
                    conn, device_key_id, team_id=team_id, trusted_public_key=public_key,
                )
                if bundle is None:
                    skipped.append(device_key_id.hex())
                    continue
                # A resend overwrites the earlier distribution, which the target
                # may not have collected yet. So it carries the message keys the
                # sender kept from where that one started, and the target can
                # still read what was published in between.
                first_iteration = _distribution_start(
                    root_dir, participant_hex, team_id=team_id,
                    sender_device_key_id=sender_device_key_id,
                    sender_chain_id=sender_record.chain_id,
                    target_device_key_id=device_key_id,
                    current_iteration=sender_record.iteration,
                )
                plaintext = _json_bytes({
                    "distribution": serialize_distribution_message(sender_distribution),
                    "message_keys": {
                        str(iteration): key.hex()
                        for iteration, key in sorted(sender_record.skipped_message_keys.items())
                        if first_iteration <= iteration < sender_record.iteration
                    },
                    "constitution_events": constitution_events,
                })
                sender_identity = generate_identity_key_pair()
                # The signed prekey alone, even if an older bundle still lists
                # one-time prekeys: another sender may already have used them.
                x3dh_result = x3dh_send(
                    sender_identity,
                    replace(bundle, one_time_prekeys=[]),
                    PrekeyExhaustionPolicy.DEGRADE,
                )
                ratchet_state = initialize_as_sender(
                    x3dh_result.shared_secret,
                    x3dh_result.signed_prekey_public,
                )
                associated_data = _json_bytes(
                    {
                        "team_id": team_id.hex(),
                        "sender_device_key_id": sender_device_key_id.hex(),
                        "target_device_key_id": device_key_id.hex(),
                    }
                )
                ratchet_state, encrypted_message = ratchet_encrypt(
                    ratchet_state,
                    plaintext,
                    associated_data=associated_data,
                )
                artifact_body = {
                    "team_id": team_id.hex(),
                    "sender_team_device_public_key": sender_team_device_public_key.hex(),
                    "sender_device_key_id": sender_device_key_id.hex(),
                    "sender_chain_id": sender_distribution.sender_chain_id.hex(),
                    "target_device_key_id": device_key_id.hex(),
                    "signed_prekey_id": bundle.signed_prekey.prekey_id.hex(),
                    "x3dh_initial_message": _serialize_x3dh_initial_message(
                        x3dh_result.initial_message
                    ),
                    "ratchet_message": _serialize_encrypted_message(encrypted_message),
                }
                artifact_bytes = _json_bytes(artifact_body)
                artifact_body["team_device_signature"] = _sign_bytes(
                    _sender_private_key,
                    artifact_bytes,
                ).hex()
                artifacts.append(
                    {
                        "target_device_key_id_hex": device_key_id.hex(),
                        "target_signed_prekey_id_hex": bundle.signed_prekey.prekey_id.hex(),
                        "sender_device_key_id_hex": sender_device_key_id.hex(),
                        "sender_chain_id_hex": sender_distribution.sender_chain_id.hex(),
                        "artifact_path": runtime_redistribution_artifact_path(
                            device_key_id,
                            sender_device_key_id,
                        ),
                        "distribution_payload": _tokenize(artifact_body),
                    }
                )
    finally:
        engine.dispose()

    return {
        "team_id_hex": team_id.hex(),
        "sender_device_key_id_hex": sender_device_key_id.hex(),
        "artifacts": artifacts,
        "skipped_device_key_ids_hex": skipped,
    }


def receive_sender_key_distribution(
    root_dir, participant_hex, team_name, distribution_payload, *,
    expected_teammate_id: bytes, accept_introduction=False,
):
    """Install the sender key in a distribution addressed to this device.

    Under the authority view rooted at this device's adopted anchor, with
    effective removals applied, the sender must be a device of
    `expected_teammate_id` and of no other teammate. With
    `accept_introduction`, a sender this device has not yet learned of is
    accepted if the Constitution events in the distribution make it one; the
    events are then stored in Core. Only the Manager passes it, since the Hub
    does not write Constitution events.
    """
    root_dir = pathlib.Path(root_dir)
    payload = _untokenize(distribution_payload)
    payload_body = {
        "team_id": payload["team_id"],
        "sender_team_device_public_key": payload["sender_team_device_public_key"],
        "sender_device_key_id": payload["sender_device_key_id"],
        "sender_chain_id": payload["sender_chain_id"],
        "target_device_key_id": payload["target_device_key_id"],
        "signed_prekey_id": payload["signed_prekey_id"],
        "x3dh_initial_message": payload["x3dh_initial_message"],
        "ratchet_message": payload["ratchet_message"],
    }
    payload_bytes = _json_bytes(payload_body)

    team_id, _teammate_id = _team_row(root_dir, participant_hex, team_name)
    if bytes.fromhex(payload["team_id"]) != team_id:
        raise ValueError("Distribution payload team_id does not match local team")

    _local_private_key, local_team_device_public_key = get_current_team_device_key(
        root_dir, participant_hex, team_name
    )
    local_device_key_id = key_id_from_public(local_team_device_public_key)
    target_device_key_id = bytes.fromhex(payload["target_device_key_id"])
    if target_device_key_id != local_device_key_id:
        raise ValueError("Distribution payload is not addressed to this device")

    sender_team_device_public_key = bytes.fromhex(payload["sender_team_device_public_key"])
    sender_device_key_id = bytes.fromhex(payload["sender_device_key_id"])
    if sender_device_key_id != key_id_from_public(sender_team_device_public_key):
        raise ValueError("Distribution payload sender key id does not match signer key")
    if not _verify_signature(
        sender_team_device_public_key,
        payload_bytes,
        bytes.fromhex(payload["team_device_signature"]),
    ):
        raise ValueError("Distribution payload signature is invalid")

    # Certificate history keeps a removed teammate's devices, and a retired
    # signed prekey can still decrypt a distribution sent before the removal,
    # so check the anchored view, which applies removals. A device this one
    # has not yet learned of is checked again below, after its introduction.
    engine = _sqlite_engine(_team_db_path(root_dir, participant_hex, team_name))
    try:
        with engine.connect() as conn:
            owners = _anchored_owners(
                conn, root_dir, participant_hex, team_id, sender_team_device_public_key,
            )
    finally:
        engine.dispose()
    if owners and owners != {expected_teammate_id}:
        raise _sender_not_expected_device()
    sender_is_known = bool(owners)

    prekey_state = _redistribution_prekey_state_row(root_dir, participant_hex, team_id)
    if prekey_state is None:
        raise ValueError(f"No redistribution prekey state found for team '{team_name}'")

    identity = IdentityKeyPair(
        dh_public_key=prekey_state["identity_dh_public_key"],
        dh_private_key=prekey_state["identity_dh_private_key"],
        signing_public_key=prekey_state["identity_signing_public_key"],
        signing_private_key=prekey_state["identity_signing_private_key"],
    )
    initial_message = _deserialize_x3dh_initial_message(payload["x3dh_initial_message"])
    if initial_message.used_one_time_prekey_id is not None:
        raise ValueError("Distribution payload uses a one-time prekey")
    signed_prekey_pair = _redistribution_signed_prekey_pair(
        root_dir, participant_hex, team_id, bytes.fromhex(payload["signed_prekey_id"]),
    )
    if signed_prekey_pair is None:
        raise ValueError("Distribution payload uses a signed prekey this device no longer holds")

    shared_secret = x3dh_receive(identity, signed_prekey_pair[1], None, initial_message)
    ratchet_state = initialize_as_receiver(shared_secret, signed_prekey_pair)
    associated_data = _json_bytes(
        {
            "team_id": team_id.hex(),
            "sender_device_key_id": sender_device_key_id.hex(),
            "target_device_key_id": target_device_key_id.hex(),
        }
    )
    _ratchet_state, plaintext = ratchet_decrypt(
        ratchet_state,
        _deserialize_encrypted_message(payload["ratchet_message"]),
        associated_data=associated_data,
    )
    # Everything decrypted is checked before an introduction can change Core.
    contents = json.loads(plaintext.decode("utf-8"))
    if not isinstance(contents, dict):
        raise ValueError("Distribution payload contents are not an object")
    distribution = deserialize_distribution_message(contents["distribution"])
    if distribution.sender_device_key_id != sender_device_key_id:
        raise ValueError("Distribution payload sender stream does not match decrypted sender key")
    if distribution.sender_chain_id.hex() != payload["sender_chain_id"]:
        raise ValueError("Distribution payload sender chain does not match decrypted sender key")
    if distribution.group_id != team_id:
        raise ValueError("Distribution payload group does not match local team")
    constitution_events = contents["constitution_events"]
    if not isinstance(constitution_events, list) or not all(
        isinstance(event, str) for event in constitution_events
    ):
        raise ValueError("Distribution payload Constitution events are not a list of strings")
    message_keys = _carried_message_keys(contents, distribution.iteration)
    if not sender_is_known:
        if not accept_introduction:
            raise _sender_not_expected_device()
        _accept_device_introduction(
            root_dir, participant_hex, team_name, team_id, expected_teammate_id,
            sender_team_device_public_key, constitution_events,
        )
    elif accept_introduction:
        # An earlier introduction may have stored its events but failed to
        # record them in Git; record them before installing the key.
        _record_uncommitted_core_database(root_dir, participant_hex, team_name)
    receiver_record = replace(
        receiver_record_from_distribution(distribution), skipped_message_keys=message_keys,
    )
    db_path = device_local_db_path(root_dir, participant_hex)
    conn = sqlite3.connect(db_path)
    try:
        with conn:
            # A replayed distribution installs nothing: a chain already held
            # keeps its position and retained keys.
            install_peer_sender_key(db_path, team_id, receiver_record, connection=conn)
    finally:
        conn.close()
    return {
        "team_id_hex": team_id.hex(),
        "sender_device_key_id_hex": sender_device_key_id.hex(),
        "sender_chain_id_hex": distribution.sender_chain_id.hex(),
        "target_device_key_id_hex": target_device_key_id.hex(),
    }


def _carried_message_keys(contents: dict, distribution_iteration: int) -> dict[int, bytes]:
    """The message keys a resend carries, for iterations before the distribution's.

    A resend carries the keys for what was published since the distribution it
    replaces; distributions written before schema 22 carry none.
    """
    carried = contents.get("message_keys", {})
    if not isinstance(carried, dict):
        raise ValueError("Distribution payload message keys are not an object")
    message_keys = {}
    for iteration, key_hex in carried.items():
        if not (iteration.isascii() and iteration.isdigit()) or not isinstance(key_hex, str):
            raise ValueError("Distribution payload carries a malformed message key")
        iteration, key = int(iteration), bytes.fromhex(key_hex)
        if not iteration < distribution_iteration or len(key) != 32:
            raise ValueError("Distribution payload carries a message key outside its chain's past")
        message_keys[iteration] = key
    return message_keys


def _sender_not_expected_device():
    return ValueError("Distribution payload signer is not a device of the expected current teammate")


def _anchored_view(conn, root_dir, participant_hex, team_id):
    """Return the authority view rooted at the adopted anchor.

    The view applies effective removals. Without an adopted anchor, or with an
    ambiguous Core berth, return None.
    """
    try:
        anchor = _adopted_anchor_or_pause(root_dir, participant_hex, team_id)
        return _load_transitional_view(conn, team_id, anchor)
    except (berth_authority.MissingAuthorityAnchor, AmbiguousCoreBerthError):
        return None


def _anchored_trusted_keys(conn, root_dir, participant_hex, team_id) -> dict[bytes, frozenset]:
    view = _anchored_view(conn, root_dir, participant_hex, team_id)
    return dict(view.trusted_keys) if view else {}


def _anchored_owners(conn, root_dir, participant_hex, team_id, public_key) -> set[bytes]:
    """The teammates whose devices include this key, in the anchored view."""
    return {
        teammate
        for teammate, keys in _anchored_trusted_keys(conn, root_dir, participant_hex, team_id).items()
        if public_key in keys
    }


def _record_uncommitted_core_database(root_dir, participant_hex, team_name) -> None:
    team_sync_dir = _team_sync_dir(root_dir, participant_hex, team_name)
    repo = core_signed_repo(
        root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir),
    )
    if repo.work_tree_paths_differ_from_head(["core.db"]):
        repo.stage(["core.db"])
        repo.commit("Record uncommitted Core database")


def _accept_device_introduction(
    root_dir, participant_hex, team_name, team_id, expected_teammate_id,
    sender_public_key, encoded_events,
):
    """Store a distribution's Constitution events if they make its sender a device of the expected teammate.

    The events are checked and projected exactly as Core integration would.
    Unless the anchored view then names the expected teammate, and only that
    teammate, as the sender's owner, nothing is stored.
    """
    refused = _sender_not_expected_device()
    try:
        events = [decode_event(bytes.fromhex(encoded)) for encoded in encoded_events]
        for event in events:
            verify_event(event)
            check_event(event)
    except (EventInvalidError, ProjectionError, ValueError, TypeError) as exc:
        raise refused from exc
    team_sync_dir = _team_sync_dir(root_dir, participant_hex, team_name)
    engine = _sqlite_engine(team_sync_dir / "core.db")
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                changed = False
                try:
                    for event in events:
                        status, _stored = store_and_project(conn, event)
                        changed = changed or status != "already_present"
                except (EventInvalidError, EventConflictError, ProjectionError) as exc:
                    raise refused from exc
                owners = _anchored_owners(conn, root_dir, participant_hex, team_id, sender_public_key)
                if owners != {expected_teammate_id}:
                    raise refused
                if not changed:
                    return
                conn.commit()
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                repo = core_signed_repo(
                    root_dir, participant_hex, team_name,
                    _Repo(team_sync_dir / ".git", team_sync_dir),
                )
                repo.stage(["core.db"])
                repo.commit(f"Accepted introduction of device {key_id_from_public(sender_public_key).hex()}")
            finally:
                conn.rollback()
    finally:
        engine.dispose()


def _current_signed_prekey_ids(root_dir, participant_hex, team_name, team_id, public_keys_by_teammate):
    """{device key ID: the signed prekey ID its verified bundle publishes} for devices that have one."""
    engine = _sqlite_engine(_team_db_path(root_dir, participant_hex, team_name))
    current = {}
    try:
        with engine.connect() as conn:
            for public_keys in public_keys_by_teammate.values():
                for public_key in public_keys:
                    device_key_id = key_id_from_public(public_key)
                    try:
                        bundle = _load_device_prekey_bundle(
                            conn, device_key_id, team_id=team_id, trusted_public_key=public_key,
                        )
                    except ValueError:
                        continue
                    if bundle is not None:
                        current[device_key_id] = bundle.signed_prekey.prekey_id
    finally:
        engine.dispose()
    return current


def reconcile_runtime_state(root_dir, participant_hex, team_name):
    root_dir = pathlib.Path(root_dir)
    team_id, self_in_team = _team_row(root_dir, participant_hex, team_name)
    local_db_path = device_local_db_path(root_dir, participant_hex)
    _local_private_key, local_team_device_public_key = get_current_team_device_key(
        root_dir, participant_hex, team_name
    )
    local_device_key_id = key_id_from_public(local_team_device_public_key)
    trusted_public_keys_by_teammate = get_current_recipient_device_keys_by_teammate(
        root_dir,
        participant_hex,
        team_name,
    )
    trusted_self_public_keys = trusted_public_keys_by_teammate.get(self_in_team, [])
    if local_team_device_public_key not in trusted_self_public_keys:
        return {
            "team_id_hex": team_id.hex(),
            "local_device_key_id_hex": local_device_key_id.hex(),
            "local_device_trusted": False,
            "rotated": False,
            "removed_teammate_ids_hex": [],
            "redistribution_artifacts": [],
            "skipped_device_key_ids_hex": [],
        }

    with sqlite3.connect(local_db_path) as conn:
        _prune_retired_redistribution_signed_prekeys(conn, team_id)
        conn.commit()

    current_trusted_teammate_ids_hex = sorted(
        teammate_id.hex() for teammate_id in trusted_public_keys_by_teammate
    )
    current_trusted_device_key_ids = sorted(
        {
            key_id_from_public(public_key)
            for public_keys in trusted_public_keys_by_teammate.values()
            for public_key in public_keys
        }
    )
    current_trusted_device_key_ids_hex = sorted(
        device_key_id.hex() for device_key_id in current_trusted_device_key_ids
    )

    state_row = _runtime_reconciliation_state_row(root_dir, participant_hex, team_id)
    previous_teammate_ids_hex = set()
    if state_row is not None:
        previous_teammate_ids_hex = set(json.loads(state_row["trusted_teammate_ids_json"]))

    removed_teammate_ids_hex = sorted(
        previous_teammate_ids_hex - set(current_trusted_teammate_ids_hex) - {self_in_team.hex()}
    )
    rotated = False
    if removed_teammate_ids_hex:
        rotate_team_sender_key(root_dir, participant_hex, team_name)
        rotated = True

    sender_record = load_team_sender_key(local_db_path, team_id)
    if sender_record is None:
        raise ValueError(f"No local sender key found for team '{team_name}'")
    current_signed_prekey_ids = _current_signed_prekey_ids(
        root_dir, participant_hex, team_name, team_id, trusted_public_keys_by_teammate,
    )
    pending_target_device_key_ids = []
    for device_key_id in current_trusted_device_key_ids:
        if device_key_id == sender_record.sender_device_key_id:
            continue
        if not _delivery_exists(
            root_dir,
            participant_hex,
            team_id=team_id,
            sender_device_key_id=sender_record.sender_device_key_id,
            sender_chain_id=sender_record.chain_id,
            target_device_key_id=device_key_id,
            target_signed_prekey_id=current_signed_prekey_ids.get(device_key_id),
        ):
            pending_target_device_key_ids.append(device_key_id)

    if pending_target_device_key_ids:
        redistribution = redistribute_sender_key(
            root_dir,
            participant_hex,
            team_name,
            target_device_key_ids=pending_target_device_key_ids,
        )
        artifacts = redistribution["artifacts"]
        skipped = redistribution["skipped_device_key_ids_hex"]
    else:
        artifacts = []
        skipped = []

    _store_runtime_reconciliation_state(
        root_dir,
        participant_hex,
        team_id=team_id,
        trusted_teammate_ids_hex=current_trusted_teammate_ids_hex,
        trusted_device_key_ids_hex=current_trusted_device_key_ids_hex,
        last_sender_device_key_id=sender_record.sender_device_key_id,
        last_sender_chain_id=sender_record.chain_id,
    )
    return {
        "team_id_hex": team_id.hex(),
        "local_device_key_id_hex": local_device_key_id.hex(),
        "local_device_trusted": True,
        "rotated": rotated,
        "removed_teammate_ids_hex": removed_teammate_ids_hex,
        "sender_device_key_id_hex": sender_record.sender_device_key_id.hex(),
        "sender_chain_id_hex": sender_record.chain_id.hex(),
        "redistribution_artifacts": artifacts,
        "skipped_device_key_ids_hex": skipped,
    }


def remove_teammate(root_dir, participant_hex, team_name, teammate):
    root_dir = pathlib.Path(root_dir)
    removed_teammate_id = bytes.fromhex(teammate) if isinstance(teammate, str) else teammate
    team_id, self_in_team = _team_row(root_dir, participant_hex, team_name)
    if removed_teammate_id == self_in_team:
        raise ValueError("remove_teammate cannot remove self in this branch")

    team_db_path = _team_db_path(root_dir, participant_hex, team_name)
    ensure_team_db_schema(team_db_path)
    engine = _sqlite_engine(team_db_path)
    removed_device_public_keys = get_trusted_device_keys_for_teammate(
        root_dir, participant_hex, team_name, removed_teammate_id
    )
    removed_device_key_ids = [key_id_from_public(public_key) for public_key in removed_device_public_keys]

    try:
        with engine.begin() as conn:
            teammate_exists = conn.execute(
                text("SELECT 1 FROM teammate WHERE id = :teammate_id"),
                {"teammate_id": removed_teammate_id},
            ).fetchone()
            if teammate_exists is None:
                raise ValueError(f"Teammate '{removed_teammate_id.hex()}' not found")
            anchor = _adopted_anchor_or_pause(root_dir, participant_hex, team_id)
            view = _load_transitional_view(conn, team_id, anchor)
            if view.holds(self_in_team, _core_berth_id(conn)) is not berth_authority.Standing.HELD:
                raise ValueError("Removing a teammate requires unambiguous standing on the Core berth")
            private_key, public_key = get_current_team_device_key(
                root_dir, participant_hex, team_name
            )
            if public_key not in view.trusted_keys.get(self_in_team, ()):
                raise ValueError("Removing a teammate requires a trusted team-device key")
            record_teammate_removal(
                conn, team_id, self_in_team, removed_teammate_id, private_key,
            )
            _publish_local_device_prekey_bundle(
                root_dir,
                participant_hex,
                team_name,
                conn=conn,
                team_id=team_id,
                refresh=True,
            )
    finally:
        engine.dispose()

    team_sync_dir = _team_sync_dir(root_dir, participant_hex, team_name)
    repo = core_signed_repo(root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir))
    repo.stage(["core.db"])
    repo.commit(f"Removed teammate {removed_teammate_id.hex()}")

    _delete_peer_sender_key_rows(
        device_local_db_path(root_dir, participant_hex),
        team_id,
        removed_device_key_ids,
    )
    rotated = rotate_team_sender_key(root_dir, participant_hex, team_name)
    # Otherwise the next reconciliation notices the removal and rotates again,
    # and no one ever gets the key for what we publish before that.
    state_row = _runtime_reconciliation_state_row(root_dir, participant_hex, team_id)
    if state_row is not None:
        _store_runtime_reconciliation_state(
            root_dir,
            participant_hex,
            team_id=team_id,
            trusted_teammate_ids_hex=[
                teammate_id for teammate_id in json.loads(state_row["trusted_teammate_ids_json"])
                if teammate_id != removed_teammate_id.hex()
            ],
            trusted_device_key_ids_hex=json.loads(state_row["trusted_device_key_ids_json"]),
            last_sender_device_key_id=state_row["last_sender_device_key_id"],
            last_sender_chain_id=state_row["last_sender_chain_id"],
        )
    redistribution = redistribute_sender_key(root_dir, participant_hex, team_name)
    return {
        "team_id_hex": team_id.hex(),
        "removed_teammate_id_hex": removed_teammate_id.hex(),
        "removed_device_key_ids_hex": [device_key_id.hex() for device_key_id in removed_device_key_ids],
        "rotated_sender_device_key_id_hex": rotated["sender_device_key_id_hex"],
        "redistribution_artifacts": redistribution["artifacts"],
        "skipped_device_key_ids_hex": redistribution["skipped_device_key_ids_hex"],
    }


def _berth_role(conn, teammate_id: bytes, berth_id: bytes) -> str | None:
    row = conn.execute(
        text(
            "SELECT role FROM berth_role WHERE teammate_id = :teammate_id AND berth_id = :berth_id"
        ),
        {"teammate_id": teammate_id, "berth_id": berth_id},
    ).fetchone()
    return row[0] if row is not None else None


def _role_value_for_mode(mode: str) -> str:
    if mode == "automatic":
        return "read-write"
    if mode == "proposal-only":
        return "read-only"
    raise ValueError(f"Unknown integration mode: {mode!r}")


def _constitution_snapshot(conn) -> dict[str, object]:
    """The interim anchor snapshot shared by every Constitution record type:
    the full membership/device/berth-role picture (teammates, their devices,
    and every berth role), not just the Core steward roster. Admission's Core
    integrator authority is derived from its `berth_roles` entries.
    """
    teammate_ids = [
        row[0].hex() for row in conn.execute(text("SELECT id FROM teammate ORDER BY id")).fetchall()
    ]
    teammate_devices: dict[str, list[str]] = {teammate_id_hex: [] for teammate_id_hex in teammate_ids}
    for teammate_id, device_key_id in conn.execute(
        text("SELECT teammate_id, device_key_id FROM team_device ORDER BY teammate_id, device_key_id")
    ).fetchall():
        teammate_devices.setdefault(teammate_id.hex(), []).append(device_key_id.hex())
    berth_roles = [
        {"teammate_id": row[0].hex(), "berth_id": row[1].hex(), "role": row[2]}
        for row in conn.execute(
            text("SELECT teammate_id, berth_id, role FROM berth_role ORDER BY teammate_id, berth_id")
        ).fetchall()
    ]
    return {
        "teammates": teammate_ids,
        "teammate_devices": teammate_devices,
        "berth_roles": berth_roles,
    }


def _constitution_digest(snapshot: dict[str, object]) -> bytes:
    return _sha256_bytes(_json_bytes(snapshot))


def set_teammate_integration_mode(
    root_dir,
    participant_hex,
    team_name,
    teammate_id,
    berth_id,
    mode: str,
) -> bytes:
    """Append a signed `integration_mode_change` Constitution record for
    `teammate_id` on `berth_id`, then update the `berth_role` projection to
    match. See Documentation/team-constitution.md for the record's schema.

    Requires the calling participant's own teammate identity in this team to
    currently hold `automatic` (`read-write`) standing on `berth_id` -- the
    same standing the record itself grants when adopted.

    Returns the new record's `record_id`.
    """
    if mode not in ("automatic", "proposal-only"):
        raise ValueError(f"Unknown integration mode: {mode!r}")
    teammate_id = bytes.fromhex(teammate_id) if isinstance(teammate_id, str) else teammate_id
    berth_id = bytes.fromhex(berth_id) if isinstance(berth_id, str) else berth_id

    team_id, self_in_team = _team_row(root_dir, participant_hex, team_name)
    author_private_key, author_public_key = get_current_team_device_key(
        root_dir, participant_hex, team_name
    )
    author_device_key_id = key_id_from_public(author_public_key)

    team_sync_dir = _team_sync_dir(root_dir, participant_hex, team_name)
    team_db_path = team_sync_dir / "core.db"
    ensure_team_db_schema(team_db_path)
    engine = _sqlite_engine(team_db_path)
    try:
        with engine.begin() as conn:
            certs = _load_team_certificates(conn, team_id)
            trusted_keys = resolve_trusted_device_keys_for_teammate(certs, team_id, self_in_team)
            if author_public_key not in trusted_keys:
                raise ValueError(
                    "Local team-device key is not certificate-trusted for this "
                    "teammate; peers would not be able to verify a record signed "
                    "by it"
                )

            if conn.execute(
                text("SELECT 1 FROM teammate WHERE id = :teammate_id"),
                {"teammate_id": teammate_id},
            ).fetchone() is None:
                raise ValueError(f"Teammate '{teammate_id.hex()}' not found")
            if conn.execute(
                text("SELECT 1 FROM team_app_berth WHERE id = :berth_id"),
                {"berth_id": berth_id},
            ).fetchone() is None:
                raise ValueError(f"Berth '{berth_id.hex()}' not found")

            author_role = _berth_role(conn, self_in_team, berth_id)
            if author_role != "read-write":
                raise ValueError(
                    "Setting a teammate's integration mode requires automatic "
                    "(read-write) standing on that berth"
                )

            anchor_commit = _team_head_commit(team_sync_dir)
            record_id = _append_integration_mode_change(
                conn,
                author_teammate_id=self_in_team,
                author_private_key=author_private_key,
                author_public_key=author_public_key,
                teammate_id=teammate_id,
                berth_id=berth_id,
                mode=mode,
                anchor_commit=anchor_commit,
            )
    finally:
        engine.dispose()

    repo = core_signed_repo(root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir))
    repo.stage(["core.db"])
    repo.commit(f"Set integration mode for teammate {teammate_id.hex()} on berth {berth_id.hex()}")

    return record_id


def _append_integration_mode_change(
    conn,
    *,
    author_teammate_id: bytes,
    author_private_key: bytes,
    author_public_key: bytes,
    teammate_id: bytes,
    berth_id: bytes,
    mode: str,
    anchor_commit: str | None,
) -> bytes:
    """Record-construction core shared by `set_teammate_integration_mode` and
    admission finalization: build/sign the record, insert it, and update the
    `berth_role` projection. Authorization (cert trust, author standing) is the
    caller's responsibility.
    """
    if mode not in ("automatic", "proposal-only"):
        raise ValueError(f"Unknown integration mode: {mode!r}")
    author_device_key_id = key_id_from_public(author_public_key)
    snapshot = _constitution_snapshot(conn)
    digest = _constitution_digest(snapshot)
    now = _now_iso()

    signed_fields = {
        "record_type": "integration_mode_change",
        "author_teammate_id": author_teammate_id.hex(),
        "author_device_key_id": author_device_key_id.hex(),
        "created_at": now,
        "anchor_commit": anchor_commit,
        "constitution_digest": digest.hex(),
        "schema_version": 1,
        "teammate_id": teammate_id.hex(),
        "berth_id": berth_id.hex(),
        "mode": mode,
    }
    canonical = canonical_constitution_bytes(signed_fields)
    record_id = derive_record_id(canonical)
    signature = sign_constitution_record(author_private_key, canonical)

    record_integration_mode_change(conn, {
            "record_id": record_id,
            "record_type": "integration_mode_change",
            "author_teammate_id": author_teammate_id,
            "author_device_key_id": author_device_key_id,
            "created_at": now,
            "anchor_commit": anchor_commit,
            "constitution_digest": digest,
            "constitution_snapshot_json": _json_dumps_sorted(snapshot),
            "schema_version": 1,
            "teammate_id": teammate_id,
            "berth_id": berth_id,
            "mode": mode,
            "signature": signature,
        }, author_private_key)

    _project_berth_role(conn, teammate_id, berth_id, mode)
    return record_id


def _project_berth_role(conn, teammate_id: bytes, berth_id: bytes, mode: str) -> None:
    """Set the `berth_role` projection row for one teammate and berth."""
    new_role = _role_value_for_mode(mode)
    existing_role_row = conn.execute(
        text(
            "SELECT id FROM berth_role WHERE teammate_id = :teammate_id AND berth_id = :berth_id"
        ),
        {"teammate_id": teammate_id, "berth_id": berth_id},
    ).fetchone()
    if existing_role_row is None:
        conn.execute(
            text(
                "INSERT INTO berth_role (id, teammate_id, berth_id, role) "
                "VALUES (:id, :teammate_id, :berth_id, :role)"
            ),
            {
                "id": uuid7(),
                "teammate_id": teammate_id,
                "berth_id": berth_id,
                "role": new_role,
            },
        )
    else:
        conn.execute(
            text("UPDATE berth_role SET role = :role WHERE id = :id"),
            {"role": new_role, "id": existing_role_row[0]},
        )


def _reproject_berth_roles(conn, touched_pairs) -> None:
    for teammate_id, berth_id in set(touched_pairs):
        row = conn.execute(text(
            "SELECT mode FROM integration_mode_change "
            "WHERE teammate_id = :teammate_id AND berth_id = :berth_id "
            "ORDER BY created_at DESC, record_id DESC LIMIT 1"
        ), {"teammate_id": teammate_id, "berth_id": berth_id}).fetchone()
        if row is not None:
            _project_berth_role(conn, teammate_id, berth_id, row[0])


def issue_device_link_for_teammate(root_dir, participant_hex, team_name, linked_device_public_key):
    """Issue and store a device_link cert for an externally generated public key."""
    team_id, _ = _team_row(root_dir, participant_hex, team_name)
    origin = _team_spine_origin(root_dir, participant_hex, team_id)
    if origin is None:
        raise ValueError("This device has no adopted Constitution origin for device linking")
    cert, _ = _issue_device_link(root_dir, participant_hex, team_name, linked_device_public_key,
                                 origin=origin)
    return cert


def _issue_device_link(root_dir, participant_hex, team_name, linked_device_public_key, *, origin,
                       prekey_bundle=None):
    if isinstance(linked_device_public_key, str):
        linked_device_public_key = bytes.fromhex(linked_device_public_key)

    root_dir = pathlib.Path(root_dir)
    participant_dir = root_dir / "Participants" / participant_hex
    team_id, teammate_id = _team_row(root_dir, participant_hex, team_name)
    issuer_private_key, issuer_public_key = get_current_team_device_key(
        root_dir, participant_hex, team_name
    )

    current_trusted_keys = get_trusted_device_keys_for_teammate(
        root_dir, participant_hex, team_name, teammate_id
    )
    if issuer_public_key not in current_trusted_keys:
        raise ValueError("Current team device key is not trusted for this teammate")

    issuer_key = _participant_key_from_public(issuer_public_key)
    subject_key = _participant_key_from_public(linked_device_public_key)
    cert = issue_device_link_cert(
        subject_key=subject_key,
        issuer_key=issuer_key,
        issuer_private_key=issuer_private_key,
        team_id=team_id,
        teammate_id=teammate_id,
    )
    if not verify_device_link_cert(
        cert,
        issuer_public_key=issuer_public_key,
        team_id=team_id,
        teammate_id=teammate_id,
        subject_public_key=linked_device_public_key,
    ):
        raise ValueError("Failed to issue a valid device_link cert")

    team_sync_dir = participant_dir / team_name / "Sync"
    team_db_path = team_sync_dir / "core.db"
    engine = _sqlite_engine(team_db_path)
    try:
        with engine.begin() as conn:
            bundle = spine_bootstrap.add_device(
                conn, origin, teammate_id.hex(), issuer_private_key, linked_device_public_key.hex()
            )
            record_key_certificate(conn, cert, teammate_id, issuer_private_key)
            _upsert_team_device_row(
                conn,
                teammate_id,
                linked_device_public_key,
            )
            if prekey_bundle is not None:
                # The request may be an old one that another of our devices already handled.
                _merge_device_prekey_bundle(
                    conn, key_id_from_public(linked_device_public_key), json.dumps(prekey_bundle),
                    team_id=team_id, trusted_public_key=linked_device_public_key,
                )
    finally:
        engine.dispose()

    repo = core_signed_repo(root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir))
    repo.stage(["core.db"])
    repo.commit("Linked additional team device")
    return cert, bundle


def _generate_initial_team_device_key(
    root_dir,
    participant_hex: str,
    team_id: bytes,
):
    """Create the local current team-device key for this team."""
    now = datetime.now(timezone.utc).isoformat()
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        device_row = _current_device_row(conn)
        device_id = device_row[0]

    device_key, device_private_key = generate_key_pair(ProtectionLevel.DAILY)
    device_key_path = _team_device_key_path(root_dir, participant_hex, team_id, device_id)
    _write_local_secret(device_key_path, device_private_key)

    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        conn.execute(
            """
            INSERT INTO team_device_key (
                team_id, device_id, public_key, created_at
            ) VALUES (?, ?, ?, ?)
            """,
            (team_id, device_id, device_key.public_key, now),
        )
        conn.execute(
            """
            INSERT INTO local.team_device_key_secret (
                team_id, device_id, private_key_ref
            ) VALUES (?, ?, ?)
            """,
            (team_id, device_id, str(device_key_path)),
        )
        conn.commit()

    return {
        "device_id": device_id,
        "device_key": device_key,
        "device_private_key": device_private_key,
        "device_key_path": device_key_path,
    }


def _message_key_for(message: GroupMessage, sender_key) -> bytes:
    target_iteration = message.iteration

    if target_iteration < sender_key.iteration:
        message_key = sender_key.skipped_message_keys.get(target_iteration)
        if message_key is None:
            raise ValueError(
                f"No skipped key for iteration {target_iteration} "
                f"(current iteration: {sender_key.iteration})"
            )
        return message_key

    if target_iteration == sender_key.iteration:
        return _derive_message_key(sender_key.chain_key)

    chain_key = sender_key.chain_key
    for _ in range(sender_key.iteration, target_iteration):
        chain_key = _advance_chain_key(chain_key)
    return _derive_message_key(chain_key)


def decrypt_invitation_bootstrap_payload(
    inviter_sender_key, payload: bytes
) -> tuple[object, bytes]:
    """Decrypt invitation bootstrap bytes when they were published in team mode.

    Some bootstrap artifacts may still be plaintext. In that case, return them
    unchanged so the invitation flow can consume either representation.
    """
    try:
        message = deserialize_group_message(payload)
    except Exception:
        return inviter_sender_key, payload

    # Known gap, not an oversight: this is the explicit /cloud_proxy raw
    # transport route. The acceptor has no team session, no Core, and so no
    # expected object context or accepted device ownership for the remote team
    # — bootstrap trust is #262's subject. The envelope's own context is used
    # so the AEAD binding still holds, which authenticates nothing about
    # *which* object these bytes are. The invitation token's sender key is the
    # only evidence here, and the acceptance flow is the consumer that has to
    # validate what it clones.
    expected_context = message.context
    next_sender_key, plaintext = group_decrypt(
        message, inviter_sender_key, expected_context
    )
    # Only after group_decrypt has verified the signature over the iteration,
    # so a forged iteration cannot make this walk the chain.
    replay_message_key = _message_key_for(message, inviter_sender_key)
    replayable_keys = dict(next_sender_key.skipped_message_keys)
    replayable_keys[message.iteration] = replay_message_key
    next_sender_key = next_sender_key.__class__(
        group_id=next_sender_key.group_id,
        sender_device_key_id=next_sender_key.sender_device_key_id,
        chain_id=next_sender_key.chain_id,
        chain_key=next_sender_key.chain_key,
        iteration=next_sender_key.iteration,
        signing_public_key=next_sender_key.signing_public_key,
        signing_private_key=next_sender_key.signing_private_key,
        skipped_message_keys=replayable_keys,
    )
    return next_sender_key, plaintext


def get_current_team_device_key(root_dir, participant_hex, team_name):
    """Return the current device team key as (private_key_bytes, public_key_bytes)."""
    root_dir = pathlib.Path(root_dir)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        row = conn.execute(
            """
            SELECT tdks.private_key_ref, tdk.public_key
            FROM team_device_key tdk
            JOIN team t ON tdk.team_id = t.id
            JOIN local.team_device_key_secret tdks
              ON tdks.team_id = tdk.team_id AND tdks.device_id = tdk.device_id
            WHERE t.name = ?
              AND tdk.revoked_at IS NULL
            ORDER BY tdk.created_at DESC
            LIMIT 1
            """,
            (team_name,),
        ).fetchone()
    if row is None:
        raise ValueError(f"No current device key found for team '{team_name}'")
    return _read_local_secret(pathlib.Path(row[0])), row[1]


def get_workhorse_signing_key(root_dir, participant_hex, berth_id: bytes) -> bytes:
    """Return this device's independent Ed25519 signing key for a berth."""
    if isinstance(berth_id, str):
        berth_id = bytes.fromhex(berth_id)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        device_id = _current_device_row(conn)[0]

    path = _workhorse_signing_key_path(
        root_dir, participant_hex, device_id, berth_id
    )
    if not path.exists():
        private_key = Ed25519PrivateKey.generate()
        private_bytes = private_key.private_bytes(
            serialization.Encoding.Raw,
            serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )
        _write_local_secret(path, private_bytes)
    return _read_local_secret(path)


class SigningSetupRefusedError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def ensure_signing_is_set_up(root_dir, participant_hex, team_name, berth_id) -> bytes:
    """Return this device's berth key after ensuring its Core delegation exists."""
    if isinstance(berth_id, str):
        berth_id = bytes.fromhex(berth_id)
    team_id, self_in_team = _team_row(root_dir, participant_hex, team_name)
    try:
        _adopted_anchor_or_pause(root_dir, participant_hex, team_id)
    except berth_authority.MissingAuthorityAnchor as exc:
        raise SigningSetupRefusedError("authority_anchor_absent") from exc
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        device_id = _current_device_row(conn)[0]
    path = _workhorse_signing_key_path(root_dir, participant_hex, device_id, berth_id)
    team_sync_dir = _team_sync_dir(root_dir, participant_hex, team_name)
    engine = _sqlite_engine(team_sync_dir / "core.db")
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                # Setup checks neither berth standing nor enrollment in the local view.
                # Integration mode governs what peers incorporate, not who may sign, and
                # every verifier judges the delegator's enrollment and standing under its
                # own view. An invitee's evidence may not have reached this device yet.
                private_key, device_public_key = get_current_team_device_key(
                    root_dir, participant_hex, team_name
                )
                if not path.exists():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    new_key = Ed25519PrivateKey.generate().private_bytes(
                        serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                        serialization.NoEncryption(),
                    )
                    try:
                        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    except FileExistsError:
                        pass
                    else:
                        with os.fdopen(fd, "wb") as key_file:
                            key_file.write(new_key)
                private_bytes = _read_local_secret(path)
                public_key = Ed25519PrivateKey.from_private_bytes(private_bytes).public_key().public_bytes(
                    serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH,
                ).decode("ascii")
                existing = conn.execute(text(
                    "SELECT 1 FROM workhorse_delegation WHERE berth_id = :berth_id "
                    "AND workhorse_public_key = :key LIMIT 1"
                ), {"berth_id": berth_id, "key": public_key}).first()
                if existing:
                    return private_bytes
                delegation = berth_authority.sign_workhorse_delegation(
                    team_id=team_id, berth_id=berth_id, workhorse_public_key=public_key,
                    delegator_teammate_id=self_in_team, delegator_private_key=private_key,
                )
                record_workhorse_delegation(conn, delegation, private_key)
                conn.commit()
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                repo = core_signed_repo(root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir))
                repo.stage(["core.db"])
                repo.commit(f"Delegate berth {berth_id.hex()} to workhorse key")
            finally:
                conn.rollback()
    finally:
        engine.dispose()
    return private_bytes


def get_workhorse_signing_public_key(
    root_dir, participant_hex, berth_id: bytes
) -> str:
    """Return this berth's workhorse public key in OpenSSH format."""
    private_bytes = get_workhorse_signing_key(root_dir, participant_hex, berth_id)
    private_key = Ed25519PrivateKey.from_private_bytes(private_bytes)
    return private_key.public_key().public_bytes(
        serialization.Encoding.OpenSSH,
        serialization.PublicFormat.OpenSSH,
    ).decode("ascii")


def _load_transitional_view(conn, team_id: bytes, anchor_public_key: bytes, *, ignore_removals=False):
    modes = [
        berth_authority.ModeChangeRecord(*row)
        for row in conn.execute(
            text(
                "SELECT author_teammate_id, author_device_key_id, created_at, anchor_commit, "
                "constitution_digest, schema_version, teammate_id, berth_id, mode, signature "
                "FROM integration_mode_change"
            )
        ).fetchall()
    ]
    delegations = []
    for row in conn.execute(
        text(
            "SELECT schema_version, berth_id, workhorse_public_key, "
            "delegator_teammate_id, delegator_public_key, signature FROM workhorse_delegation"
        )
    ).fetchall():
        if row[0] != berth_authority.DELEGATION_VERSION:
            continue
        delegations.append(
            berth_authority.WorkhorseDelegation(
                team_id=team_id,
                berth_id=row[1],
                workhorse_public_key=row[2],
                delegator_teammate_id=row[3],
                delegator_public_key=row[4],
                signature=row[5],
            )
        )
    removals = []
    for (encoded,) in conn.execute(text(
        "SELECT encoded FROM constitution_event WHERE event_type = 'teammate_removed'"
    )):
        event = decode_event(encoded)
        check_event(event)
        if bytes.fromhex(event.payload["team_id"]) == team_id:
            removals.append(berth_authority.TeammateRemoval(
                bytes.fromhex(event.payload["author_teammate_id"]),
                event.signer_public_key,
                bytes.fromhex(event.payload["teammate_id"]),
                event.event_id,
            ))
    return berth_authority.build_view(
        team_id=team_id,
        anchor_public_key=anchor_public_key,
        certs=_load_team_certificates(conn, team_id),
        mode_changes=modes,
        removals=[] if ignore_removals else removals,
        core_berth_id=_core_berth_id(conn),
        delegations=delegations,
        berth_ids=[row[0] for row in conn.execute(text("SELECT id FROM team_app_berth")).fetchall()],
    )


def _record_authority_anchor(
    root_dir, participant_hex, team_id, anchor_public_key, *,
    adopted_via, evidence_ref, enrollment_completed,
):
    """Record this device's adopted anchor for a team; refuse to silently change it."""
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        row = conn.execute(
            "SELECT anchor_public_key FROM local.team_authority_anchor WHERE team_id = ?",
            (team_id,),
        ).fetchone()
        if row is not None:
            if row[0] != anchor_public_key:
                raise ValueError("A different authority anchor is already adopted for this team")
            return
        now = _now_iso()
        conn.execute(
            "INSERT INTO local.team_authority_anchor (team_id, anchor_public_key, view_policy, "
            "adopted_via, evidence_ref, adopted_at, enrollment_completed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (team_id, anchor_public_key, berth_authority.VIEW_VERSION.decode(), adopted_via,
             evidence_ref, now, now if enrollment_completed else None),
        )
        conn.commit()


def _mark_authority_anchor_enrollment_completed(root_dir, participant_hex, team_id) -> None:
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        conn.execute(
            "UPDATE local.team_authority_anchor SET enrollment_completed_at = ? "
            "WHERE team_id = ? AND enrollment_completed_at IS NULL",
            (_now_iso(), team_id),
        )
        conn.commit()


def get_authority_anchor(root_dir, participant_hex, team_id: bytes):
    """Return this device's adopted anchor record for a team, or None."""
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        row = conn.execute(
            "SELECT anchor_public_key, view_policy, adopted_via, evidence_ref, adopted_at, "
            "enrollment_completed_at FROM local.team_authority_anchor WHERE team_id = ?",
            (team_id,),
        ).fetchone()
    if row is None:
        return None
    keys = ("anchor_public_key", "view_policy", "adopted_via", "evidence_ref",
            "adopted_at", "enrollment_completed_at")
    return dict(zip(keys, row))


def _authority_anchor_offer(root_dir, participant_hex, team_id):
    anchor = get_authority_anchor(root_dir, participant_hex, team_id)
    if anchor is None:
        return None
    return {"public_key": anchor["anchor_public_key"].hex(), "view_policy": anchor["view_policy"]}


def _adopted_anchor_or_pause(root_dir, participant_hex, team_id) -> bytes:
    anchor = get_authority_anchor(root_dir, participant_hex, team_id)
    if anchor is None:
        raise berth_authority.MissingAuthorityAnchor(
            "This device has adopted no authority anchor for the team"
        )
    if anchor["view_policy"] != berth_authority.VIEW_VERSION.decode():
        raise berth_authority.MissingAuthorityAnchor(
            f"Adopted anchor uses an unsupported view policy: {anchor['view_policy']}"
        )
    return anchor["anchor_public_key"]


def load_transitional_authority_view(root_dir, participant_hex, team_name, *, ignore_removals=False):
    """Compute the transitional berth-authority view from this team's Core records.

    With `ignore_removals`, the view is the historical one: removed teammates
    keep the delegations they made. It judges commits made before a removal,
    never who may act now.

    The view is rooted at this device's stored, adopted anchor; the records
    never choose it. Without an adopted anchor this raises
    `MissingAuthorityAnchor`, a pause rather than a default.
    """
    team_id, _self_in_team = _team_row(root_dir, participant_hex, team_name)
    anchor_public_key = _adopted_anchor_or_pause(root_dir, participant_hex, team_id)
    engine = _sqlite_engine(_team_sync_dir(root_dir, participant_hex, team_name) / "core.db")
    try:
        with engine.begin() as conn:
            return _load_transitional_view(
                conn, team_id, anchor_public_key, ignore_removals=ignore_removals,
            )
    finally:
        engine.dispose()


def delegate_workhorse_key(root_dir, participant_hex, team_name, berth_id) -> bytes:
    """Sign and store a delegation of `berth_id` to this device's workhorse key.

    This device's team-device key signs it, and only if this device's teammate
    holds the berth unambiguously under the view rooted at this device's
    adopted anchor. The record goes into the team Core DB, so ordinary Core
    sync publishes it. Returns the record ID.
    """
    if isinstance(berth_id, str):
        berth_id = bytes.fromhex(berth_id)
    team_id, self_in_team = _team_row(root_dir, participant_hex, team_name)
    anchor_public_key = _adopted_anchor_or_pause(root_dir, participant_hex, team_id)
    private_key, public_key = get_current_team_device_key(root_dir, participant_hex, team_name)
    delegation = berth_authority.sign_workhorse_delegation(
        team_id=team_id,
        berth_id=berth_id,
        workhorse_public_key=get_workhorse_signing_public_key(root_dir, participant_hex, berth_id),
        delegator_teammate_id=self_in_team,
        delegator_private_key=private_key,
    )
    team_sync_dir = _team_sync_dir(root_dir, participant_hex, team_name)
    engine = _sqlite_engine(team_sync_dir / "core.db")
    try:
        with engine.begin() as conn:
            view = _load_transitional_view(conn, team_id, anchor_public_key)
            if public_key not in view.trusted_keys.get(self_in_team, ()):
                raise ValueError("This device's team-device key is not trusted in the view")
            if view.holds(self_in_team, berth_id) is not berth_authority.Standing.HELD:
                raise ValueError("This device's teammate does not unambiguously hold the berth")
            record_workhorse_delegation(conn, delegation, private_key)
    finally:
        engine.dispose()
    repo = core_signed_repo(root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir))
    repo.stage(["core.db"])
    repo.commit(f"Delegate berth {berth_id.hex()} to workhorse key")
    return delegation.record_id


def create_team(root_dir, participant_hex, team_name):
    """Create a new team for an existing participant.

    Adds team + team_app_berth rows to the user's NoteToSelf/Sync/core.db,
    creates the team directory with its own core.db (teammate table),
    and initializes a git repo for the team sync directory.

    Local only: it allocates the creator's Core storage but does not announce
    it. Storage setup goes through the Hub and may produce a read URL that
    the announcement must carry, so the route is announced afterwards by
    `TeamManager.reconcile_team_route`, which sets up storage first.

    Returns {"team_id_hex": ..., "teammate_id_hex": ..., "berth_id_hex": ...}.
    """
    root_dir = pathlib.Path(root_dir)
    participant_dir = root_dir / "Participants" / participant_hex
    if (participant_dir / team_name).exists():
        raise ValueError(f"A directory for team '{team_name}' already exists")

    team_id = uuid7()
    teammate_id = uuid7()

    # --- Update the user's NoteToSelf core.db ---
    # Only a lightweight membership pointer goes here; structural team data
    # (App, TeamAppBerth, BerthRole) lives in the team's own DB.
    user_db_path = note_to_self_sync_db_path(root_dir, participant_hex)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        conn.execute(
            "INSERT INTO team (id, name, self_in_team) VALUES (?, ?, ?)",
            (team_id, team_name, teammate_id),
        )
        conn.commit()

    # --- Generate local current device key ---
    team_keys = _generate_initial_team_device_key(
        root_dir, participant_hex, team_id
    )
    membership_cert = issue_membership_cert(
        subject_key=team_keys["device_key"],
        issuer_key=team_keys["device_key"],
        issuer_private_key=team_keys["device_private_key"],
        team_id=team_id,
        issuer_teammate_id=teammate_id,
        admitted_teammate_id=teammate_id,
    )
    _initialize_team_sender_key_state(
        device_local_db_path(root_dir, participant_hex),
        team_id,
        key_id_from_public(team_keys["device_key"].public_key),
    )
    # The founder adopts its own genesis key before any authority is verified.
    _record_authority_anchor(
        root_dir,
        participant_hex,
        team_id,
        team_keys["device_key"].public_key,
        adopted_via="team-creation",
        evidence_ref="genesis-membership:" + membership_cert.cert_id.hex(),
        enrollment_completed=True,
    )

    # --- Create team directory and its core.db ---
    team_sync_dir = participant_dir / team_name / "Sync"
    os.makedirs(team_sync_dir, exist_ok=False)

    team_db_path = team_sync_dir / "core.db"
    team_engine = _init_team_db(team_db_path)

    # Populate the team DB: creator teammate, app, berth, and creator's role.
    creator_display_name = get_nickname(root_dir, participant_hex) or None
    with team_engine.begin() as conn:
        member = teammate_id.hex()
        genesis = spine_encoding.make_genesis(
            secrets.token_hex(32),
            [{"member_id": member, "name": creator_display_name or ""}],
            [{"member_id": member, "device_key": team_keys["device_key"].public_key.hex(),
              "label": ""}],
            int(datetime.now(timezone.utc).timestamp()),
            admission_quorum=_DEFAULT_ADMISSION_QUORUM,
        )
        conn.execute(
            text("INSERT INTO spine_object (object_id, kind, encoded) VALUES (:id, 'genesis', :encoded)"),
            {"id": spine_encoding.decode_genesis(genesis)["id"], "encoded": genesis},
        )
        _upsert_teammate_row(conn, teammate_id, display_name=creator_display_name)
        # The creator is the only teammate present while bootstrapping Core for a
        # new team, so every current teammate receives the initial Core role.
        _app_id, berth_id, _changed = _ensure_team_app_activation(
            conn,
            "SmallSeaCollectiveCore",
            lambda _teammate_id: "read-write",
        )
        _allocate_unless_drive(root_dir, participant_hex, berth_id)
        _upsert_team_device_row(
            conn,
            teammate_id,
            team_keys["device_key"].public_key,
        )
        record_key_certificate(conn, membership_cert, teammate_id, team_keys["device_private_key"])
        _publish_local_device_prekey_bundle(
            root_dir,
            participant_hex,
            team_name,
            conn=conn,
            team_id=team_id,
            team_device_public_key=team_keys["device_key"].public_key,
        )

    # --- Git init ---
    repo = core_signed_repo(
        root_dir, participant_hex, team_name,
        _Repo.init(team_sync_dir / ".git").with_work_tree(team_sync_dir),
    )
    _install_sqlite_merge_driver(team_sync_dir)
    repo.stage(["core.db", ".gitattributes"])
    repo.commit(f"New team: {team_name}")

    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        conn.execute("INSERT INTO local.team_spine_origin VALUES (?, ?)",
                     (team_id, spine_encoding.decode_genesis(genesis)["id"]))
        conn.commit()

    return {
        "team_id_hex": team_id.hex(),
        "teammate_id_hex": teammate_id.hex(),
        "berth_id_hex": berth_id.hex(),
    }


def _single_app_id_by_name(conn, app_name):
    rows = conn.execute(
        "SELECT id FROM app WHERE name = ?",
        (app_name,),
    ).fetchall()
    if len(rows) > 1:
        raise ValueError(f"Multiple app rows found for friendly name '{app_name}'")
    return rows[0][0] if rows else None


def _single_app_id_by_name_sa(conn, app_name):
    rows = conn.execute(
        text("SELECT id FROM app WHERE name = :name"),
        {"name": app_name},
    ).fetchall()
    if len(rows) > 1:
        raise ValueError(f"Multiple app rows found for friendly name '{app_name}'")
    return rows[0][0] if rows else None


def _ensure_participant_app_registration(conn, team_id, app_name):
    """Ensure NoteToSelf has an app row and berth for this participant app."""
    changed = False
    app_id = _single_app_id_by_name(conn, app_name)
    if app_id is None:
        app_id = uuid7()
        conn.execute(
            "INSERT INTO app (id, name) VALUES (?, ?)",
            (app_id, app_name),
        )
        changed = True

    berth_row = conn.execute(
        "SELECT id FROM team_app_berth WHERE team_id = ? AND app_id = ?",
        (team_id, app_id),
    ).fetchone()
    if berth_row is None:
        conn.execute(
            "INSERT INTO team_app_berth (id, team_id, app_id) VALUES (?, ?, ?)",
            (uuid7(), team_id, app_id),
        )
        changed = True

    return app_id, changed


def register_app_for_participant(root_dir, participant_hex, app_name):
    """Register an app for a participant's identity via NoteToSelf."""
    root_dir = pathlib.Path(root_dir)
    participant_dir = root_dir / "Participants" / participant_hex
    changed = False

    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        team_row = conn.execute(
            "SELECT id FROM team WHERE name = ?",
            ("NoteToSelf",),
        ).fetchone()
        if team_row is None:
            raise ValueError("NoteToSelf team row not found")
        team_id = team_row[0]

        app_id, changed = _ensure_participant_app_registration(
            conn, team_id, app_name
        )
        conn.commit()

    if changed:
        repo_dir = participant_dir / "NoteToSelf" / "Sync"
        nts_repo = _Repo(repo_dir / ".git", repo_dir)
        note_to_self_sync.commit_core_db(
            root_dir, participant_hex, nts_repo, f"Registered app {app_name}"
        )

    return app_id.hex()


def _ensure_team_app_activation(conn, app_name, role_for_teammate):
    """Ensure a team DB has an app berth and teammate roles for that app."""
    changed = False
    app_id = _single_app_id_by_name_sa(conn, app_name)
    if app_id is None:
        app_id = uuid7()
        conn.execute(
            text("INSERT INTO app (id, name) VALUES (:id, :name)"),
            {"id": app_id, "name": app_name},
        )
        changed = True

    berth_rows = conn.execute(
        text("SELECT id FROM team_app_berth WHERE app_id = :app_id"),
        {"app_id": app_id},
    ).fetchall()
    if len(berth_rows) > 1:
        raise ValueError(f"Multiple berths found for app '{app_name}'")
    if berth_rows:
        berth_id = berth_rows[0][0]
    else:
        berth_id = uuid7()
        conn.execute(
            text("INSERT INTO team_app_berth (id, app_id) VALUES (:id, :app_id)"),
            {"id": berth_id, "app_id": app_id},
        )
        changed = True

    teammate_rows = conn.execute(text("SELECT id FROM teammate")).fetchall()
    for (teammate_id,) in teammate_rows:
        role_row = conn.execute(
            text(
                "SELECT 1 FROM berth_role "
                "WHERE teammate_id = :teammate_id AND berth_id = :berth_id"
            ),
            {"teammate_id": teammate_id, "berth_id": berth_id},
        ).fetchone()
        if role_row is not None:
            continue
        role = role_for_teammate(teammate_id)
        if role is None:
            raise ValueError("Cannot activate app for teammate without Core berth role")
        conn.execute(
            text(
                "INSERT INTO berth_role (id, teammate_id, berth_id, role) "
                "VALUES (:id, :teammate_id, :berth_id, :role)"
            ),
            {
                "id": uuid7(),
                "teammate_id": teammate_id,
                "berth_id": berth_id,
                "role": role,
            },
        )
        changed = True

    return app_id, berth_id, changed


def activate_app_for_team(root_dir, participant_hex, team_name, app_name):
    """Activate an app berth for a team using generic Manager provisioning."""
    root_dir = pathlib.Path(root_dir)
    participant_dir = root_dir / "Participants" / participant_hex
    team_sync_dir = participant_dir / team_name / "Sync"
    team_db_path = team_sync_dir / "core.db"
    engine = _sqlite_engine(team_db_path)
    changed = False

    with engine.begin() as conn:
        app_id, _berth_id, changed = _ensure_team_app_activation(
            conn,
            app_name,
            lambda teammate_id: _core_berth_role(conn, teammate_id),
        )

    engine.dispose()

    if changed:
        repo = core_signed_repo(root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir))
        repo.stage(["core.db"])
        repo.commit(f"Activated app {app_name}")

    return app_id.hex()


def create_invitation(
    root_dir, participant_hex, team_name, inviter_cloud=None, invitee_label=None, mode_plan=None
):
    """Create a signed append-only `admission_proposal` record and its token.

    `mode_plan` is the per-berth starting-mode expansion rule
    ({"core_mode": ..., "other_mode": ...}); callers translate the UI's
    steward/contributor preset at the boundary. Defaults to the steward plan.
    The plan is signed into the proposal's canonical bytes: it determines the
    authority granted at finalization, so it must carry the inviter's signature.
    """
    if mode_plan is None:
        mode_plan = mode_plan_for_preset("steward")
    _validate_mode_plan(mode_plan)
    root_dir = pathlib.Path(root_dir)
    participant_dir = root_dir / "Participants" / participant_hex

    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        team_row = conn.execute(
            "SELECT id, self_in_team FROM team WHERE name = ?",
            (team_name,),
        ).fetchone()
    if team_row is None:
        raise ValueError(f"Team '{team_name}' not found in NoteToSelf")
    team_id = team_row[0]
    inviter_teammate_id = team_row[1]
    inviter_display_name = get_nickname(root_dir, participant_hex) or None

    team_db_path = participant_dir / team_name / "Sync" / "core.db"
    ensure_team_db_schema(team_db_path)
    team_engine = _sqlite_engine(team_db_path)
    team_sync_dir = participant_dir / team_name / "Sync"

    inviter_sender_key = load_team_sender_key(
        device_local_db_path(root_dir, participant_hex), team_id
    )
    if inviter_sender_key is None:
        raise ValueError(f"No sender key found for team '{team_name}'")
    inviter_private_key, inviter_device_public_key = get_current_team_device_key(
        root_dir, participant_hex, team_name
    )
    inviter_device_key_id = key_id_from_public(inviter_device_public_key)
    inviter_anchor = _adopted_anchor_or_pause(root_dir, participant_hex, team_id)

    inviter_core_cloud = _core_cloud_allocation_or_raise(
        root_dir, participant_hex, team_name
    )
    if derive_team_join_state(root_dir, participant_hex, team_name)["route"] != "ready":
        raise CoreRouteNotReadyError(
            f"Team '{team_name}' has no announced Core route yet. "
            f"Prepare it first (manager reconcile-route {team_name})."
        )
    if inviter_cloud is not None:
        if (
            inviter_cloud.get("protocol") != inviter_core_cloud["protocol"]
            or inviter_cloud.get("url") != inviter_core_cloud["url"]
        ):
            raise ValueError("inviter_cloud does not match the Core cloud allocation")

    origin = _team_spine_origin(root_dir, participant_hex, team_id)
    if origin is None:
        raise ValueError("This device has no adopted Constitution origin for invitations")

    invitee_teammate_id = uuid7()
    nonce = secrets.token_bytes(16)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()

    with team_engine.begin() as conn:
        quorum, expiry_seconds = _team_admission_policy(conn)
        if quorum < 1:
            raise ValueError("Admission quorum must be at least 1")
        anchor_commit = _team_head_commit(team_sync_dir)
        snapshot = _constitution_snapshot(conn)
        snapshot["admission_quorum"] = quorum
        digest = _constitution_digest(snapshot)
        expires_at = _proposal_expiry(now_dt, expiry_seconds)

        # The proposal record is signed at creation and so cannot embed the
        # invitee's device key (it does not exist until acceptance); the
        # separable label payload is excluded from the signed bytes (only the
        # -- here unpopulated -- label commitment would be signed).
        signed_fields = {
            **_record_envelope_fields(
                record_type="admission_proposal",
                author_teammate_id=inviter_teammate_id,
                author_device_key_id=inviter_device_key_id,
                created_at=now,
                anchor_commit=anchor_commit,
                constitution_digest=digest,
            ),
            "nonce": nonce.hex(),
            "team_id": team_id.hex(),
            "invitee_teammate_id": invitee_teammate_id.hex(),
            "invitee_label_commitment": None,
            "expires_at": expires_at,
            "mode_plan": mode_plan,
        }
        canonical = canonical_constitution_bytes(signed_fields)
        proposal_id = derive_record_id(canonical)
        signature = sign_constitution_record(inviter_private_key, canonical)

        conn.execute(
            text(
                "INSERT INTO admission_proposal ("
                "record_id, record_type, author_teammate_id, author_device_key_id, created_at, "
                "anchor_commit, constitution_digest, constitution_snapshot_json, schema_version, "
                "nonce, team_id, invitee_teammate_id, invitee_label_commitment, expires_at, "
                "signature, invitee_label_payload, mode_plan"
                ") VALUES ("
                ":record_id, 'admission_proposal', :author_teammate_id, :author_device_key_id, :created_at, "
                ":anchor_commit, :constitution_digest, :constitution_snapshot_json, 1, "
                ":nonce, :team_id, :invitee_teammate_id, NULL, :expires_at, "
                ":signature, :invitee_label_payload, :mode_plan)"
            ),
            {
                "record_id": proposal_id,
                "author_teammate_id": inviter_teammate_id,
                "author_device_key_id": inviter_device_key_id,
                "created_at": now,
                "anchor_commit": anchor_commit,
                "constitution_digest": digest,
                "constitution_snapshot_json": _json_dumps_sorted(snapshot),
                "nonce": nonce,
                "team_id": team_id,
                "invitee_teammate_id": invitee_teammate_id,
                "expires_at": expires_at,
                "signature": signature,
                "invitee_label_payload": invitee_label,
                "mode_plan": _json_dumps_sorted(mode_plan),
            },
        )

    # Build token with only the material the invitee needs to author acceptance.
    token_data = {
        "payload_version": 3,
        "spine_origin": origin,
        "proposal_id": proposal_id.hex(),
        "invitation_id": proposal_id.hex(),
        "nonce": nonce.hex(),
        "team_id": team_id.hex(),
        "team_name": team_name,
        "inviter_teammate_id": inviter_teammate_id.hex(),
        "invitee_teammate_id": invitee_teammate_id.hex(),
        "inviter_display_name": inviter_display_name,
        "invitee_label": invitee_label,
        "inviter_cloud": {
            "protocol": inviter_core_cloud["protocol"],
            "url": inviter_core_cloud["url"],
            "read_url": inviter_core_cloud["read_url"] or "",
        },
        "inviter_bucket": inviter_core_cloud["location"],
        "inviter_sender_key": serialize_sender_key_record(inviter_sender_key),
        "authority_anchor": inviter_anchor.hex(),
    }
    token_data["authority_anchor_signature"] = _sign_bytes(
        inviter_private_key,
        _json_bytes({
            "payload_version": token_data["payload_version"],
            "spine_origin": origin,
            "proposal_id": token_data["proposal_id"],
            "nonce": token_data["nonce"],
            "team_id": token_data["team_id"],
            "inviter_teammate_id": token_data["inviter_teammate_id"],
            "inviter_sender_key_id": inviter_sender_key.sender_device_key_id.hex(),
            "authority_anchor": token_data["authority_anchor"],
        }),
    ).hex()
    token_b64 = _tokenize(token_data)

    repo = core_signed_repo(root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir))
    repo.stage(["core.db"])
    repo.commit("Created admission proposal")

    return token_b64


async def accept_invitation(
    root_dir,
    acceptor_participant_hex,
    token_b64,
    inviter_store,
    acceptor_remote=None,
    acceptor_teammate_id=None,
):
    """Accept a transcript-bound team invitation token (invitee side).

    The invitee may clone the repo and prepare local keys, but does not write
    their own admission into the team DB, and publishes no storage route: that
    is `TeamManager`'s separate step, after Hub materialization settles the
    locator.

    inviter_store is an async Cod Sync store. Fetching from it is the only
    network step; the rest is local. The signed base acceptance is persisted to the
    device-local DB and also returned, but that return is a test-only escape
    hatch: it bypasses the export gate, so a direct caller can obtain a
    route-less acceptance without marking it exported. `TeamManager` is the
    only production producer of a courier token.
    """
    root_dir = pathlib.Path(root_dir)

    token = _untokenize(token_b64)
    team_name = token["team_name"]
    team_id = bytes.fromhex(token["team_id"])
    inviter_teammate_id = bytes.fromhex(token["inviter_teammate_id"])
    inviter_cloud = token["inviter_cloud"]  # protocol + url only, no credentials
    inviter_bucket = token["inviter_bucket"]
    inviter_display_name = token.get("inviter_display_name") or None
    inviter_sender_key = deserialize_distribution_message(token["inviter_sender_key"])
    proposal_id = bytes.fromhex(token["proposal_id"])
    nonce = bytes.fromhex(token["nonce"])
    invitee_teammate_id = bytes.fromhex(token["invitee_teammate_id"])
    if token.get("payload_version") != 3:
        raise ValueError("Unsupported invitation payload version")
    signed_anchor = bytes.fromhex(token["authority_anchor"])

    # Use pre-generated teammate ID if provided (required when acceptor_remote must
    # be constructed before this call, e.g. Dropbox folder-prefix naming).
    if acceptor_teammate_id is None:
        acceptor_teammate_id = invitee_teammate_id
    if acceptor_teammate_id != invitee_teammate_id:
        raise ValueError("Invitation token teammate binding mismatch")

    acceptor_dir = root_dir / "Participants" / acceptor_participant_hex

    with attached_note_to_self_connection(root_dir, acceptor_participant_hex) as conn:
        existing = conn.execute(
            "SELECT 1 FROM team WHERE name = ?",
            (team_name,),
        ).fetchone()
    if existing is not None:
        raise ValueError(f"Team '{team_name}' already exists in NoteToSelf")

    # --- Create acceptor's team directory ---
    team_sync_dir = acceptor_dir / team_name / "Sync"
    os.makedirs(team_sync_dir, exist_ok=False)

    # --- Clone the team repo from inviter's cloud ---
    # init + fetch + checkout: every path is named explicitly, so this works
    # when the workspace lives inside an existing git repo and needs no cwd.

    # Nothing outside the team directory is written until the clone and the
    # invitation checks below succeed. A failure removes the directory, so the
    # invitee can simply retry.
    try:
        repo = _Repo.init(team_sync_dir / ".git").with_work_tree(team_sync_dir)
        try:
            result = await _AsyncCodSync(
                _AsyncRepo(repo.git_dir, repo.work_tree), inviter_store
            ).fetch()
        except _NoPublishedHeadError as exc:
            inviter_url = (
                f"{inviter_cloud['protocol']}://{inviter_cloud['url']}/{inviter_bucket}"
            )
            raise RuntimeError(
                f"The inviter's cloud publishes no team repo ({inviter_url})"
            ) from exc
        repo.checkout_branch("main", start_point=result.observed_head)
        # --- Install sqlite merge driver ---
        _install_sqlite_merge_driver(team_sync_dir)
        team_db_path = team_sync_dir / "core.db"
        ensure_team_db_schema(team_db_path)
    except BaseException:
        shutil.rmtree(team_sync_dir)
        raise

    # The cloned Core is an untrusted snapshot. Adopt an anchor only when its
    # signed proposal author is reachable through a verified membership chain
    # from exactly one self-issued genesis certificate.
    core_engine = _sqlite_engine(team_db_path)
    try:
        with core_engine.begin() as core_conn:
            proposal_row = core_conn.execute(
                text(
                    "SELECT record_id, author_teammate_id, author_device_key_id, created_at, "
                    "anchor_commit, constitution_digest, constitution_snapshot_json, nonce, team_id, "
                    "invitee_teammate_id, invitee_label_commitment, expires_at, signature, "
                    "invitee_label_payload, mode_plan FROM admission_proposal WHERE record_id = :id"
                ),
                {"id": proposal_id},
            ).fetchone()
            if proposal_row is not None:
                _verify_proposal_row(core_conn, proposal_row)
                if (proposal_row[7], proposal_row[8], proposal_row[9], proposal_row[1]) != (
                    nonce, team_id, invitee_teammate_id, inviter_teammate_id
                ):
                    raise ValueError("Invitation proposal does not match the token")
            certs = _load_team_certificates(core_conn, team_id)
            candidates = []
            for cert in certs:
                if cert.cert_type != CertType.MEMBERSHIP:
                    continue
                try:
                    genesis_teammate_id = bytes.fromhex(cert.claims.get("teammate_id", ""))
                except (TypeError, ValueError):
                    continue
                if cert.issuer_participant_id == genesis_teammate_id:
                    candidates.append(cert)
            author_device = None
            if proposal_row is not None:
                author_device = core_conn.execute(
                    text("SELECT public_key, teammate_id FROM team_device WHERE device_key_id = :id"),
                    {"id": proposal_row[2]},
                ).fetchone()
                if author_device is None or author_device[1] != inviter_teammate_id:
                    raise ValueError("Invitation proposal is not signed by its named inviter")
                expected_inviter_key_id = proposal_row[2]
            else:
                # Some invite flows publish the signed proposal after acceptance.
                # The invitation still names the sender key used for its encrypted
                # bootstrap; require that key to be in the verified inviter chain.
                expected_inviter_key_id = inviter_sender_key.sender_device_key_id
            if expected_inviter_key_id != inviter_sender_key.sender_device_key_id:
                raise ValueError("Invitation proposal author does not match its signed sender key")
            matched = []
            for genesis in candidates:
                _anchor_teammate, trusted, _digests = berth_authority._anchored_trust(
                    certs, team_id, genesis.subject_public_key
                )
                inviter_keys = trusted.get(inviter_teammate_id, set())
                if any(key_id_from_public(key) == expected_inviter_key_id for key in inviter_keys):
                    matched.append(genesis)
            if len(matched) != 1:
                raise ValueError(
                    "Invitation Core does not authenticate one unique team genesis for its inviter"
                )
            adopted_genesis = matched[0]
            _anchor_teammate, adopted_trust, _digests = berth_authority._anchored_trust(
                certs, team_id, adopted_genesis.subject_public_key
            )
            inviter_key = next(
                key for key in adopted_trust.get(inviter_teammate_id, set())
                if key_id_from_public(key) == expected_inviter_key_id
            )
            signed_token_fields = {
                "payload_version": token["payload_version"],
                "spine_origin": token["spine_origin"],
                "proposal_id": token["proposal_id"],
                "nonce": token["nonce"],
                "team_id": token["team_id"],
                "inviter_teammate_id": token["inviter_teammate_id"],
                "inviter_sender_key_id": inviter_sender_key.sender_device_key_id.hex(),
                "authority_anchor": token["authority_anchor"],
            }
            if not _verify_signature(
                inviter_key, _json_bytes(signed_token_fields),
                bytes.fromhex(token["authority_anchor_signature"]),
            ):
                raise ValueError("Invitation authority anchor signature is invalid")
            spine_bootstrap.linked_view(spine_bootstrap.objects(core_conn), token["spine_origin"])
            if adopted_genesis.subject_public_key != signed_anchor:
                raise ValueError("Invitation Core authority anchor does not match inviter signature")
    except BaseException:
        core_engine.dispose()
        shutil.rmtree(team_sync_dir)
        raise
    finally:
        core_engine.dispose()

    try:
        with attached_note_to_self_connection(root_dir, acceptor_participant_hex) as conn:
            # A NoteToSelf refresh can import a team with this ID or this name
            # while the clone above is fetched. Only the ID is unique, so check
            # both while holding the write lock that the insert will use.
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM team WHERE id = ? OR name = ?", (team_id, team_name)
            ).fetchone() is not None:
                raise ValueError(f"Team '{team_name}' already exists in NoteToSelf")
            conn.execute(
                "INSERT INTO team (id, name, self_in_team) VALUES (?, ?, ?)",
                (team_id, team_name, acceptor_teammate_id),
            )
            conn.execute("INSERT INTO local.team_spine_origin VALUES (?, ?)", (team_id, token["spine_origin"]))
            # Core participant registration is identity-wide in NoteToSelf. Hub
            # berth resolution currently accepts any NoteToSelf Core berth for the
            # app, so accepting a team invitation does not add a per-team Core row.
            conn.commit()
    except BaseException:
        # Whatever stopped the insert (a team that arrived, a busy database),
        # remove this attempt's clone, or the device would look joined with no
        # team keys and no authority anchor, and a retry would find the
        # directory taken.
        shutil.rmtree(team_sync_dir)
        raise

    # --- Generate local current device key ---
    team_keys = _generate_initial_team_device_key(
        root_dir, acceptor_participant_hex, team_id
    )
    acceptor_device_key_id = key_id_from_public(team_keys["device_key"].public_key)

    _record_authority_anchor(
        root_dir,
        acceptor_participant_hex,
        team_id,
        adopted_genesis.subject_public_key,
        adopted_via="invitation-acceptance",
        evidence_ref=(
            f"invitation:{proposal_id.hex()}:genesis-membership:{adopted_genesis.cert_id.hex()}"
        ),
        enrollment_completed=False,
    )

    core_engine = _sqlite_engine(team_db_path)
    try:
        with core_engine.begin() as core_conn:
            core_berth_id = _core_berth_id(core_conn)
    finally:
        core_engine.dispose()
    if core_berth_id is not None:
        # Choose the acceptor's Core storage locally, but publish nothing here.
        # A signed announcement must name a locator the provider will not
        # rewrite, and only Hub materialization settles that. Route publication
        # is TeamManager's separate, retryable step.
        _allocate_unless_drive(root_dir, acceptor_participant_hex, core_berth_id)
    # Team sender state is local-only and does not publish admission.
    install_peer_sender_key(
        device_local_db_path(root_dir, acceptor_participant_hex),
        team_id,
        receiver_record_from_distribution(inviter_sender_key),
    )
    _initialize_team_sender_key_state(
        device_local_db_path(root_dir, acceptor_participant_hex),
        team_id,
        key_id_from_public(team_keys["device_key"].public_key),
    )

    with attached_note_to_self_connection(root_dir, acceptor_participant_hex) as conn:
        device_row = _current_device_row(conn)
        invitee_bootstrap_key = device_row[1]

    # Build the complete signed `admission_acceptance` record invitee-side. The
    # inviter transports and inserts it verbatim after a self-certifying verify.
    device_public_key = team_keys["device_key"].public_key
    now = _now_iso()
    acceptance_signed_fields = _acceptance_signed_fields(
        envelope=_record_envelope_fields(
            record_type="admission_acceptance",
            author_teammate_id=acceptor_teammate_id,
            author_device_key_id=acceptor_device_key_id,
            created_at=now,
            anchor_commit=None,
            constitution_digest=None,
        ),
        subject_record_id=proposal_id,
        nonce=nonce,
        invitee_device_public_key=device_public_key,
        invitee_bootstrap_key=invitee_bootstrap_key,
    )
    acceptance_canonical = canonical_constitution_bytes(acceptance_signed_fields)
    acceptance_record_id = derive_record_id(acceptance_canonical)
    acceptance_signature = sign_constitution_record(
        team_keys["device_private_key"], acceptance_canonical
    )

    acceptance_data = {
        "record_id": acceptance_record_id.hex(),
        "record_type": "admission_acceptance",
        "author_teammate_id": acceptor_teammate_id.hex(),
        "author_device_key_id": acceptor_device_key_id.hex(),
        "created_at": now,
        "subject_record_id": proposal_id.hex(),
        "nonce": nonce.hex(),
        "team_id": team_id.hex(),
        "invitee_device_public_key": device_public_key.hex(),
        "invitee_bootstrap_key": invitee_bootstrap_key.hex(),
        "signature": acceptance_signature.hex(),
    }
    acceptance_token = _tokenize(acceptance_data)

    # Persist the immutable signed acceptance before reporting local
    # preparation complete. `created_at` is inside the signature, so this is
    # the one part of the ceremony that cannot be re-derived later. This is not
    # atomic with the clone, Git, NoteToSelf, and key-file writes above: a
    # failure here is a local acceptance-preparation failure and exposes no
    # token.
    save_admission_acceptance_artifact(
        root_dir,
        acceptor_participant_hex,
        team_id=team_id,
        proposal_id=proposal_id,
        nonce=nonce,
        author_teammate_id=acceptor_teammate_id,
        author_device_key_id=acceptor_device_key_id,
        acceptance_record_id=acceptance_record_id,
        acceptance_token=acceptance_token,
    )
    _mark_authority_anchor_enrollment_completed(
        root_dir, acceptor_participant_hex, team_id
    )
    return acceptance_token


_ANNOUNCEMENT_ROW_COLUMNS = (
    "announcement_id, teammate_id, berth_id, protocol, url, location, "
    "announced_at, signer_key_id, signature, read_url"
)


def _import_acceptance_route_sidecar(
    conn,
    *,
    sidecar,
    invitee_device_public_key: bytes,
    invitee_teammate_id: bytes,
) -> tuple[str, str | None]:
    """Verify and insert the invitee's couriered Core route.

    Acceptance-scoped on purpose, and deliberately not a channel-neutral
    importer: the acceptable signer is the key the caller has just proved the
    invitee holds, bound to the inviter's proposal. A general route importer
    must instead derive acceptable keys from the local trust view, and keeping
    the two apart avoids creating an accidental routing trust path.

    Every failure is isolated. The admission record is independently
    self-certifying, so no sidecar problem may abort it -- including an
    ambiguous Core berth on the inviter's side, whose resolution raises.

    Returns `(route_delivery, reason)` where `route_delivery` is `imported`,
    `missing`, or `invalid`.
    """
    if sidecar is None:
        return "missing", "absent"

    try:
        core_berth_id = _core_berth_id(conn)
    except AmbiguousCoreBerthError:
        return "invalid", "core_berth_ambiguous"
    if core_berth_id is None:
        return "invalid", "core_berth_missing"

    try:
        announcement = TeammateBerthStorageAnnouncement(
            announcement_id=bytes.fromhex(sidecar["announcement_id"]),
            teammate_id=bytes.fromhex(sidecar["teammate_id"]),
            berth_id=bytes.fromhex(sidecar["berth_id"]),
            protocol=sidecar["protocol"],
            url=sidecar["url"],
            location=sidecar["location"],
            announced_at=sidecar["announced_at"],
            signer_key_id=bytes.fromhex(sidecar["signer_key_id"]),
            signature=bytes.fromhex(sidecar["signature"]),
            read_url=sidecar["read_url"],
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return "invalid", "malformed"
    text_values = (
        announcement.protocol,
        announcement.url,
        announcement.location,
        announcement.announced_at,
        announcement.read_url,
    )
    if not all(isinstance(value, str) for value in text_values):
        return "invalid", "malformed"
    try:
        for value in text_values:
            value.encode("utf-8")
    except UnicodeEncodeError:
        return "invalid", "malformed"

    if announcement.signer_key_id != key_id_from_public(invitee_device_public_key):
        return "invalid", "wrong_signer"
    if announcement.teammate_id != invitee_teammate_id:
        return "invalid", "wrong_teammate"
    # Requiring only that the berth exist could accept a correctly signed
    # non-Core route while leaving the first-contact cycle unresolved.
    if announcement.berth_id != core_berth_id:
        return "invalid", "wrong_berth"
    if not verify_teammate_berth_storage_announcement_signature(
        announcement, invitee_device_public_key
    ):
        return "invalid", "bad_signature"

    _store_announcement_row(conn, announcement)
    return "imported", None


def _store_announcement_row(conn, announcement) -> str:
    """Insert one signed announcement row exactly as signed.

    Returns `new`, or `present` for an identical existing row. A different
    row under the same ID is stored beside it; selection skips whichever does
    not verify.
    """
    result = conn.execute(
        text(
            "INSERT OR IGNORE INTO teammate_berth_storage_announcement "
            f"({_ANNOUNCEMENT_ROW_COLUMNS}) "
            "VALUES (:announcement_id, :teammate_id, :berth_id, :protocol, :url, "
            ":location, :announced_at, :signer_key_id, :signature, :read_url)"
        ),
        {
            "announcement_id": announcement.announcement_id,
            "teammate_id": announcement.teammate_id,
            "berth_id": announcement.berth_id,
            "protocol": announcement.protocol,
            "url": announcement.url,
            "location": announcement.location,
            "announced_at": announcement.announced_at,
            "signer_key_id": announcement.signer_key_id,
            "signature": announcement.signature,
            "read_url": announcement.read_url,
        },
    )
    return "new" if result.rowcount else "present"


def _import_acceptance_prekey_sidecar(
    conn, *, sidecar, team_id: bytes, invitee_device_public_key: bytes,
) -> str:
    """Store the invitee's couriered prekey bundle if the admitted device signed it.

    Call it once admission has added the device's row, which the bundle's row
    refers to. As with the route, no problem here may abort the admission.
    Returns `imported`, `missing`, or `invalid`.
    """
    if sidecar is None:
        return "missing"
    try:
        stored = _merge_device_prekey_bundle(
            conn, key_id_from_public(invitee_device_public_key), json.dumps(sidecar),
            team_id=team_id, trusted_public_key=invitee_device_public_key,
        )
    except UnicodeEncodeError:
        # A signed date that SQLite cannot store as text.
        return "invalid"
    return "imported" if stored else "invalid"


def complete_invitation_acceptance(
    root_dir, participant_hex, team_name, acceptance_b64
):
    """Insert the invitee's signed acceptance record, append the inviter's
    endorsement, and finalize inline when quorum is met.

    The inviter transports the invitee-authored `admission_acceptance` record
    and inserts it verbatim after a self-certifying verify -- the invitee is
    the author, the inviter is only the courier.

    A courier token may carry the invitee's signed Core storage route beside
    the acceptance. That route is optional and never fatal: the values below
    describe local processing only, and say nothing about whether the invitee's
    storage is reachable now.

    It may also carry the invitee device's signed prekey bundle, equally
    optional. The bundle is stored only if this call finalizes the admission.

    Returns `{"route_delivery", "route_reason", "prekey_delivery",
    "admission", "admission_package"}` where `route_delivery` is `imported`,
    `missing`, `invalid`, or `conflict`, `prekey_delivery` is `imported`,
    `missing`, `invalid`, or `not_stored` while admission is pending, and
    `admission` is `finalized` or `pending`.
    `admission_package` holds a copy-paste token wrapping the bytes from
    export_admission_package for the inviter to deliver to the invitee, or
    None while admission is pending.
    """
    root_dir = pathlib.Path(root_dir)
    participant_dir = root_dir / "Participants" / participant_hex

    courier = _untokenize(acceptance_b64)
    if courier.get("envelope") == ACCEPTANCE_COURIER_ENVELOPE:
        route_sidecar = courier.get("route")
        prekey_sidecar = courier.get("prekey_bundle")
        acceptance = _untokenize(courier["admission_acceptance"])
    else:
        # A bare acceptance record: the test-only low-level return path, and
        # any courier that stripped the envelope.
        route_sidecar = prekey_sidecar = None
        acceptance = courier
    acceptance_record_id = bytes.fromhex(acceptance["record_id"])
    invitee_teammate_id = bytes.fromhex(acceptance["author_teammate_id"])
    author_device_key_id = bytes.fromhex(acceptance["author_device_key_id"])
    created_at = acceptance["created_at"]
    proposal_id = bytes.fromhex(acceptance["subject_record_id"])
    nonce = bytes.fromhex(acceptance["nonce"])
    team_id = bytes.fromhex(acceptance["team_id"])
    invitee_device_public_key = bytes.fromhex(acceptance["invitee_device_public_key"])
    invitee_bootstrap_key = bytes.fromhex(acceptance["invitee_bootstrap_key"])
    acceptance_signature = bytes.fromhex(acceptance["signature"])

    # Self-certifying verify: recompute canonical bytes, verify the signature
    # against the *embedded* device key, and require author_device_key_id to be
    # that key's id and record_id to match the contents.
    acceptance_signed_fields = _acceptance_signed_fields(
        envelope=_record_envelope_fields(
            record_type=acceptance["record_type"],
            author_teammate_id=invitee_teammate_id,
            author_device_key_id=author_device_key_id,
            created_at=created_at,
            anchor_commit=None,
            constitution_digest=None,
        ),
        subject_record_id=proposal_id,
        nonce=nonce,
        invitee_device_public_key=invitee_device_public_key,
        invitee_bootstrap_key=invitee_bootstrap_key,
    )
    acceptance_canonical = canonical_constitution_bytes(acceptance_signed_fields)
    if key_id_from_public(invitee_device_public_key) != author_device_key_id:
        raise ValueError("Acceptance author_device_key_id does not match its embedded device key")
    if derive_record_id(acceptance_canonical) != acceptance_record_id:
        raise ValueError("Acceptance record_id does not match its contents")
    if not verify_constitution_record(
        invitee_device_public_key, acceptance_canonical, acceptance_signature
    ):
        raise ValueError("Acceptance signature is invalid")

    team_db_path = participant_dir / team_name / "Sync" / "core.db"
    ensure_team_db_schema(team_db_path)
    engine = _sqlite_engine(team_db_path)
    team_sync_dir = participant_dir / team_name / "Sync"
    inviter_private_key, inviter_public_key = get_current_team_device_key(
        root_dir, participant_hex, team_name
    )
    inviter_device_key = _participant_key_from_public(inviter_public_key)
    acceptor_device_key = _participant_key_from_public(invitee_device_public_key)

    user_db_path = participant_dir / "NoteToSelf" / "Sync" / "core.db"
    user_engine = _sqlite_engine(user_db_path)
    try:
        with user_engine.begin() as conn:
            inviter_team_row = conn.execute(
                text("SELECT id, self_in_team FROM team WHERE name = :team_name"),
                {"team_name": team_name},
            ).fetchone()
        if inviter_team_row is None:
            raise ValueError(f"Team '{team_name}' not found in NoteToSelf")
        if inviter_team_row[0] != team_id:
            raise ValueError("Acceptance team_id does not match local team")
        inviter_teammate_id = inviter_team_row[1]
    finally:
        user_engine.dispose()

    membership_cert = issue_membership_cert(
        subject_key=acceptor_device_key,
        issuer_key=inviter_device_key,
        issuer_private_key=inviter_private_key,
        team_id=team_id,
        issuer_teammate_id=inviter_teammate_id,
        admitted_teammate_id=invitee_teammate_id,
    )
    if not verify_membership_cert(
        membership_cert,
        issuer_public_key=inviter_public_key,
        team_id=team_id,
        issuer_teammate_id=inviter_teammate_id,
        admitted_teammate_id=invitee_teammate_id,
        subject_public_key=invitee_device_public_key,
    ):
        raise ValueError("Failed to issue a valid membership cert for the invitee")

    failure_reason = None
    route_delivery, route_reason = "missing", "absent"
    prekey_delivery = "missing" if prekey_sidecar is None else "not_stored"
    admission = "pending"
    with engine.begin() as conn:
        proposal_row = _load_proposal_row(conn, proposal_id)
        block_reason = _admission_action_block_reason(conn, proposal_row)
        if block_reason is not None:
            failure_reason = block_reason
        elif _load_acceptance_row(conn, proposal_id) is not None:
            raise ValueError("Proposal already has a recorded acceptance")
        elif proposal_row[7] != nonce:
            raise ValueError("Acceptance nonce does not match proposal")
        elif proposal_row[8] != team_id:
            raise ValueError("Acceptance team_id does not match proposal")
        elif proposal_row[9] != invitee_teammate_id:
            raise ValueError("Acceptance teammate_id does not match proposal")
        else:
            # The stored proposal may have been altered by a merge since
            # creation; re-verify it before endorsing/finalizing against it
            # (this is what binds the signed mode_plan).
            _verify_proposal_row(conn, proposal_row)
            anchor_commit = _team_head_commit(team_sync_dir)
            conn.execute(
                text(
                    "INSERT INTO admission_acceptance ("
                    "record_id, record_type, author_teammate_id, author_device_key_id, created_at, "
                    "anchor_commit, constitution_digest, constitution_snapshot_json, schema_version, "
                    "subject_record_id, nonce, invitee_device_public_key, invitee_bootstrap_key, signature"
                    ") VALUES ("
                    ":record_id, 'admission_acceptance', :author_teammate_id, :author_device_key_id, "
                    ":created_at, NULL, NULL, NULL, 1, "
                    ":subject_record_id, :nonce, :invitee_device_public_key, :invitee_bootstrap_key, :signature)"
                ),
                {
                    "record_id": acceptance_record_id,
                    "author_teammate_id": invitee_teammate_id,
                    "author_device_key_id": author_device_key_id,
                    "created_at": created_at,
                    "subject_record_id": proposal_id,
                    "nonce": nonce,
                    "invitee_device_public_key": invitee_device_public_key,
                    "invitee_bootstrap_key": invitee_bootstrap_key,
                    "signature": acceptance_signature,
                },
            )

            # Same transaction as the acceptance, and only in this branch: the
            # block_reason path writes nothing and raises afterwards, so a row
            # inserted there would persist against a refused admission. The
            # row is inert until a membership cert makes its signer trusted.
            route_delivery, route_reason = _import_acceptance_route_sidecar(
                conn,
                sidecar=route_sidecar,
                invitee_device_public_key=invitee_device_public_key,
                invitee_teammate_id=invitee_teammate_id,
            )

            # The inviter endorses the acceptance they just recorded -- but
            # only if they are an eligible endorser (automatic Core integrator
            # in the proposal's snapshot); an ineligible inviter must not
            # author an endorsement that _count_valid_endorsements would
            # rightly refuse to count.
            snapshot = _verified_proposal_snapshot(proposal_row)
            integrators = _snapshot_core_integrator_devices(conn, snapshot)
            inviter_device_key_id = key_id_from_public(inviter_public_key)
            if inviter_device_key_id.hex() in integrators.get(
                inviter_teammate_id.hex(), set()
            ):
                _append_endorsement(
                    conn,
                    proposal_row=proposal_row,
                    endorser_teammate_id=inviter_teammate_id,
                    author_private_key=inviter_private_key,
                    author_public_key=inviter_public_key,
                    anchor_commit=anchor_commit,
                )

            acceptance_row = _load_acceptance_row(conn, proposal_id)
            endorsement_count = _count_valid_endorsements(conn, proposal_row, acceptance_row)
            if endorsement_count >= snapshot["admission_quorum"]:
                _upsert_teammate_row(conn, invitee_teammate_id, display_name=proposal_row[13])
                record_key_certificate(conn, membership_cert, inviter_teammate_id, inviter_private_key)
                stored_device_key_id = _upsert_team_device_row(
                    conn, invitee_teammate_id, invitee_device_public_key
                )
                if stored_device_key_id != author_device_key_id:
                    raise ValueError("Acceptance device_key_id does not match invitee public key")
                prekey_delivery = _import_acceptance_prekey_sidecar(
                    conn, sidecar=prekey_sidecar, team_id=team_id,
                    invitee_device_public_key=invitee_device_public_key,
                )
                _append_finalization(
                    conn,
                    proposal_row=proposal_row,
                    finalizer_teammate_id=inviter_teammate_id,
                    author_private_key=inviter_private_key,
                    author_public_key=inviter_public_key,
                    anchor_commit=anchor_commit,
                    endorsement_count=endorsement_count,
                )
                _expand_mode_plan_at_finalization(
                    conn,
                    proposal_row=proposal_row,
                    invitee_teammate_id=invitee_teammate_id,
                    author_teammate_id=inviter_teammate_id,
                    author_private_key=inviter_private_key,
                    author_public_key=inviter_public_key,
                    anchor_commit=anchor_commit,
                )
                admission = "finalized"

    engine.dispose()
    if failure_reason is not None:
        raise ValueError(failure_reason)

    repo = core_signed_repo(root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir))
    repo.stage(["core.db"])
    repo.commit("Recorded admission acceptance")
    package_token = None
    if admission == "finalized":
        package = export_admission_package(
            root_dir, participant_hex, team_name, acceptance_record_id
        )
        package_token = encode_admission_package_token(package)
    return {
        "route_delivery": route_delivery,
        "route_reason": route_reason,
        "prekey_delivery": prekey_delivery,
        "admission": admission,
        "admission_package": package_token,
    }


ADMISSION_PACKAGE_VERSION = 1


class AdmissionPackageUnavailableError(ValueError):
    """The acceptance is unknown here, or its admission is not finalized yet."""


def export_admission_package(
    root_dir, participant_hex, team_name, acceptance_record_id: bytes
) -> bytes:
    """Return the signed records a finalized invitee needs to see their own admission.

    The package carries every Constitution event in the inviter's team Core.
    This gives the invitee the same signed history, including the invitee's
    membership certificate and grants.

    The inviter's current team-device key signs the envelope. That signature
    only says who delivered the package; it grants nothing.
    """
    root_dir = pathlib.Path(root_dir)
    team_db_path = _team_db_path(root_dir, participant_hex, team_name)
    engine = _sqlite_engine(team_db_path)
    try:
        with engine.connect() as conn:
            acceptance = conn.execute(
                text(
                    "SELECT subject_record_id, invitee_device_public_key "
                    "FROM admission_acceptance WHERE record_id = :rid"
                ),
                {"rid": acceptance_record_id},
            ).fetchone()
            if acceptance is None:
                raise AdmissionPackageUnavailableError("Unknown admission acceptance")
            proposal_id, invitee_device_public_key = acceptance
            finalized = conn.execute(
                text("SELECT 1 FROM finalization WHERE subject_record_id = :pid"),
                {"pid": proposal_id},
            ).fetchone()
            if finalized is None:
                raise AdmissionPackageUnavailableError("Admission is not finalized yet")
            team_id = _load_proposal_row(conn, proposal_id)[8]

            # Every event, not a selection: a selection could hide a record
            # (say, a later demotion) and leave the invitee with a view that
            # differs from the inviter's for no reason.
            events = [row[0] for row in conn.execute(
                text("SELECT encoded FROM constitution_event ORDER BY event_id")
            ).fetchall()]
    finally:
        engine.dispose()

    sender_private_key, sender_public_key = get_current_team_device_key(
        root_dir, participant_hex, team_name
    )
    body = {
        "package_version": ADMISSION_PACKAGE_VERSION,
        "team_id": team_id.hex(),
        "acceptance_record_id": acceptance_record_id.hex(),
        "invitee_device_public_key": invitee_device_public_key.hex(),
        "sender_device_public_key": sender_public_key.hex(),
        "constitution_events": [encoded.hex() for encoded in events],
    }
    signature = _sign_bytes(sender_private_key, _json_bytes(body))
    return _json_bytes({"body": body, "signature": signature.hex()})


ADMISSION_PACKAGE_TOKEN_ENVELOPE = "admission_package_token"


def encode_admission_package_token(package_bytes: bytes) -> str:
    """Wrap a package's exported bytes as a copy-paste token.

    Mirrors how an acceptance record travels as a token: the bytes and
    signature inside are carried verbatim, base64-encoded so the whole thing
    is one line of text.
    """
    return _tokenize(
        {
            "envelope": ADMISSION_PACKAGE_TOKEN_ENVELOPE,
            "package": base64.b64encode(package_bytes).decode("ascii"),
        }
    )


class AdmissionPackageTokenError(ValueError):
    """A pasted string is not a well-formed admission package token."""


def decode_admission_package_token(token: str) -> bytes:
    """Return the package bytes a token was built from.

    Raises `AdmissionPackageTokenError` for anything that is not a token in
    this envelope; it does not check the package itself, which
    `import_admission_package` verifies.
    """
    try:
        envelope = _untokenize(token)
        if envelope.get("envelope") != ADMISSION_PACKAGE_TOKEN_ENVELOPE:
            raise AdmissionPackageTokenError("Not an admission package token")
        return base64.b64decode(envelope["package"])
    except AdmissionPackageTokenError:
        raise
    except Exception as exc:
        raise AdmissionPackageTokenError(str(exc)) from exc


class AdmissionPackageRejectedError(ValueError):
    """An admission package failed a check; nothing was written."""

    def __init__(self, code: str, detail: str = ""):
        self.code = code
        super().__init__(f"{code}: {detail}" if detail else code)


def import_admission_package(root_dir, participant_hex, team_name, package_bytes: bytes) -> bool:
    """Store the events of an admission package in this device's team Core.

    The envelope must name this team, this device's own acceptance, and this
    device's current team-device key. Every event signature and projection is
    checked before the package writes to the database.
    Returns True when it committed new events, False for a no-op.
    """
    root_dir = pathlib.Path(root_dir)
    reject = AdmissionPackageRejectedError
    try:
        package = json.loads(package_bytes)
        body = package["body"]
        sender_public_key = bytes.fromhex(body["sender_device_public_key"])
        envelope_ok = _verify_signature(
            sender_public_key, _json_bytes(body), bytes.fromhex(package["signature"])
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise reject("bad_envelope", str(exc)) from exc
    if not envelope_ok:
        raise reject("bad_envelope", "envelope signature is invalid")
    if body.get("package_version") != ADMISSION_PACKAGE_VERSION:
        raise reject("bad_envelope", "unsupported package version")

    team_id, _self_in_team = _team_row(root_dir, participant_hex, team_name)
    if body["team_id"] != team_id.hex():
        raise reject("bad_envelope", "package names a different team")
    _, own_public_key = get_current_team_device_key(root_dir, participant_hex, team_name)
    own_acceptances = {
        a["acceptance_record_id"]
        for a in list_admission_acceptance_artifacts(root_dir, participant_hex, team_id)
        if a["author_device_key_id"] == key_id_from_public(own_public_key)
    }
    if bytes.fromhex(body["acceptance_record_id"]) not in own_acceptances:
        raise reject("wrong_acceptance")
    if body["invitee_device_public_key"] != own_public_key.hex():
        raise reject("wrong_device")

    try:
        events = [decode_event(bytes.fromhex(encoded)) for encoded in body["constitution_events"]]
    except (EventInvalidError, ValueError, KeyError, TypeError) as exc:
        raise reject("bad_record", str(exc)) from exc
    for event in events:
        try:
            verify_event(event)
            check_event(event)
        except (EventInvalidError, ProjectionError) as exc:
            raise reject("bad_record_signature", str(exc)) from exc
    package_event_ids = {event.event_id for event in events}

    team_sync_dir = _team_sync_dir(root_dir, participant_hex, team_name)
    engine = _sqlite_engine(team_sync_dir / "core.db")
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                changed = False
                newly_projected = []
                try:
                    for event in events:
                        status, stored = store_and_project(conn, event)
                        changed = changed or status != "already_present"
                        newly_projected.extend(stored)
                except EventConflictError as exc:
                    raise reject("conflicting_record", str(exc)) from exc
                except ProjectionError as exc:
                    raise reject("conflicting_record", str(exc)) from exc
                # Core integration may have delivered these events before the
                # package arrived, so the import is complete only once this
                # device's bundle is published too.
                _ensure_device_prekey_bundle_table(conn)
                has_bundle = conn.execute(
                    text("SELECT 1 FROM device_prekey_bundle WHERE device_key_id = :device_key_id"),
                    {"device_key_id": key_id_from_public(own_public_key)},
                ).fetchone() is not None
                if not changed and has_bundle:
                    conn.rollback()
                    return False
                touched_modes = [
                    event for event in newly_projected
                    if event.event_type == "integration_mode_change"
                    and event.event_id in package_event_ids
                ]
                # The projection follows the newest record per teammate and
                # berth, whichever device wrote it.
                _reproject_berth_roles(
                    conn,
                    {
                        (bytes.fromhex(event.payload["teammate_id"]), bytes.fromhex(event.payload["berth_id"]))
                        for event in touched_modes
                    },
                )
                # Now that the team trusts this device, publish its prekey
                # bundle, so teammates' devices can send it their sender keys.
                _publish_local_device_prekey_bundle(
                    root_dir, participant_hex, team_name, conn=conn, team_id=team_id,
                )
                conn.commit()
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                repo = core_signed_repo(root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir))
                repo.stage(["core.db"])
                repo.commit("Imported admission package")
            finally:
                conn.rollback()
    finally:
        engine.dispose()
    return True


def _announcement_row_well_formed(announcement) -> bool:
    """Check column types, so later signature checks can't crash on a row."""
    return all(
        isinstance(getattr(announcement, name), bytes)
        for name in ("announcement_id", "teammate_id", "berth_id", "signer_key_id", "signature")
    ) and all(
        isinstance(getattr(announcement, name), str)
        for name in ("protocol", "url", "location", "announced_at", "read_url")
    )


def _fill_missing_berth_roles(conn, view):
    """Learn later admissions without copying unsigned roles or replacing local decisions."""
    berths = {row[0] for row in conn.execute(text("SELECT id FROM team_app_berth"))}
    existing = set(conn.execute(text("SELECT teammate_id, berth_id FROM berth_role")))
    changed = False
    for (teammate, berth), mode in view.initial_modes.items():
        if berth in berths and (teammate, berth) not in existing:
            _project_berth_role(conn, teammate, berth, mode)
            changed = True
    return changed


def self_teammate_with_other_devices(root_dir, participant_hex, team_name) -> str | None:
    """Return our own teammate ID if we have more than one device in the team, and None otherwise."""
    _team_id, self_in_team = _team_row(root_dir, participant_hex, team_name)
    engine = _sqlite_engine(_team_db_path(root_dir, participant_hex, team_name))
    try:
        with engine.begin() as conn:
            devices = conn.execute(
                text("SELECT COUNT(*) FROM team_device WHERE teammate_id = :id"), {"id": self_in_team}
            ).scalar()
    finally:
        engine.dispose()
    return self_in_team.hex() if devices > 1 else None


def integrate_core_events(root_dir, participant_hex, team_name, head_sha) -> dict:
    """Union the signed Constitution events, spine objects and berth storage
    announcements stored in one parked Core commit, and take newer device
    prekey bundles.

    Spine objects must be valid under this device's adopted Constitution
    origin, or the whole source is refused. Concurrent ones may leave the
    Constitution with several heads.

    Announcement rows are copied exactly as signed, without checking the
    signature here: the route selector checks each signature and its signer's
    current authority whenever it chooses a route.

    Prekey bundles are one row per device, so they are checked here instead:
    a bundle is stored only if a trusted key of its device signed it and it is
    newer than the local bundle, if that one verifies.
    """
    root_dir = pathlib.Path(root_dir)
    team_sync_dir = _team_sync_dir(root_dir, participant_hex, team_name)
    repo = core_signed_repo(root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir))
    with tempfile.NamedTemporaryFile() as source_file:
        try:
            repo.blob_at(head_sha, "core.db", source_file.name)
            source = sqlite3.connect(f"file:{source_file.name}?mode=ro", uri=True)
            try:
                columns = {row[1] for row in source.execute("PRAGMA table_info(constitution_event)")}
                if not {"event_id", "event_type", "encoded"} <= columns:
                    return {"outcome": "refused", "code": "bad_source_db", "new_events": 0}
                encoded_rows = source.execute(
                    "SELECT encoded FROM constitution_event"
                ).fetchall()
                has_announcements = source.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' "
                    "AND name = 'teammate_berth_storage_announcement'"
                ).fetchone()
                announcement_rows = source.execute(
                    f"SELECT {_ANNOUNCEMENT_ROW_COLUMNS} "
                    "FROM teammate_berth_storage_announcement"
                ).fetchall() if has_announcements else []
                has_prekey_bundles = source.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' "
                    "AND name = 'device_prekey_bundle'"
                ).fetchone()
                prekey_bundle_rows = source.execute(
                    "SELECT device_key_id, prekey_bundle_json FROM device_prekey_bundle"
                ).fetchall() if has_prekey_bundles else []
                has_spine_objects = source.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'spine_object'"
                ).fetchone()
                spine_rows = source.execute(
                    "SELECT object_id, kind, encoded FROM spine_object"
                ).fetchall() if has_spine_objects else []
            finally:
                source.close()
        except Exception:
            # Repo errors and malformed SQLite files both make this source unusable.
            return {"outcome": "refused", "code": "bad_source_db", "new_events": 0}

        try:
            events = [decode_event(row[0]) for row in encoded_rows]
        except (EventInvalidError, TypeError, ValueError):
            return {"outcome": "refused", "code": "bad_event", "new_events": 0}

    announcements = [TeammateBerthStorageAnnouncement(*row) for row in announcement_rows]
    if not all(_announcement_row_well_formed(a) for a in announcements):
        return {"outcome": "refused", "code": "bad_announcement", "new_events": 0}

    team_id, _self_in_team = _team_row(root_dir, participant_hex, team_name)
    origin = _team_spine_origin(root_dir, participant_hex, team_id)
    engine = _sqlite_engine(team_sync_dir / "core.db")
    new_events = 0
    new_spine_objects = 0
    new_announcements = 0
    new_prekey_bundles = 0
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                for event in events:
                    try:
                        status, stored = store_and_project(conn, event)
                    except EventInvalidError:
                        conn.rollback()
                        return {"outcome": "refused", "code": "bad_event", "new_events": 0}
                    except EventConflictError:
                        conn.rollback()
                        return {"outcome": "refused", "code": "event_conflict", "new_events": 0}
                    except ProjectionError:
                        conn.rollback()
                        return {"outcome": "refused", "code": "bad_projection", "new_events": 0}
                    if status != "already_present":
                        new_events += 1
                try:
                    new_spine_objects = spine_bootstrap.merge_objects(conn, origin, spine_rows)
                except ValueError:
                    conn.rollback()
                    return {"outcome": "refused", "code": "bad_spine_object", "new_events": 0}
                for announcement in announcements:
                    if _store_announcement_row(conn, announcement) == "new":
                        new_announcements += 1
                # Checked against anchored trust as it stands after this
                # source's events, so a device admitted in this source counts.
                view = _anchored_view(conn, root_dir, participant_hex, team_id)
                roles_added = view is not None and _fill_missing_berth_roles(conn, view)
                trusted_keys_by_id = {
                    key_id_from_public(public_key): public_key
                    for public_keys in (view.trusted_keys.values() if view else ())
                    for public_key in public_keys
                }
                for device_key_id, bundle_json in prekey_bundle_rows:
                    trusted_public_key = trusted_keys_by_id.get(device_key_id)
                    if (
                        isinstance(device_key_id, bytes)
                        and isinstance(bundle_json, str)
                        and trusted_public_key is not None
                        and _merge_device_prekey_bundle(
                            conn, device_key_id, bundle_json,
                            team_id=team_id, trusted_public_key=trusted_public_key,
                        )
                    ):
                        new_prekey_bundles += 1
                if not (roles_added or new_events or new_spine_objects
                        or new_announcements or new_prekey_bundles):
                    conn.rollback()
                    if repo.work_tree_paths_differ_from_head(["core.db"]):
                        conn.exec_driver_sql("BEGIN IMMEDIATE")
                        try:
                            repo.stage(["core.db"])
                            repo.commit("Record uncommitted Core database")
                        except Exception:
                            return {"outcome": "no_change", "code": "git_record_failed", "new_events": 0}
                        finally:
                            conn.rollback()
                    return {"outcome": "no_change", "code": None, "new_events": 0}
                conn.commit()
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                try:
                    repo.stage(["core.db"])
                    repo.commit(f"Integrated Core changes from {head_sha[:12]}")
                except Exception:
                    return {"outcome": "integrated", "code": "git_record_failed", "new_events": new_events}
                finally:
                    conn.rollback()
            except Exception:
                conn.rollback()
                raise
    finally:
        engine.dispose()
    return {"outcome": "integrated", "code": None, "new_events": new_events}


def endorse_admission(root_dir, participant_hex, team_name, proposal_id_hex):
    """Append this teammate's `endorsement` of an admission proposal's acceptance.

    Authorized only for a current automatic Core integrator (UI "steward") whose
    signing device is linked, checked against the proposal's anchored snapshot.
    """
    root_dir = pathlib.Path(root_dir)
    proposal_id = bytes.fromhex(proposal_id_hex)
    team_db_path = _team_db_path(root_dir, participant_hex, team_name)
    ensure_team_db_schema(team_db_path)
    engine = _sqlite_engine(team_db_path)
    team_sync_dir = _team_sync_dir(root_dir, participant_hex, team_name)
    endorser_private_key, endorser_public_key = get_current_team_device_key(
        root_dir, participant_hex, team_name
    )
    endorser_device_key_id = key_id_from_public(endorser_public_key)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        row = conn.execute(
            "SELECT self_in_team FROM team WHERE name = ?",
            (team_name,),
        ).fetchone()
    if row is None:
        raise ValueError(f"Team '{team_name}' not found in NoteToSelf")
    endorser_teammate_id = row[0]
    failure_reason = None
    try:
        with engine.begin() as conn:
            proposal_row = _load_proposal_row(conn, proposal_id)
            block_reason = _admission_action_block_reason(conn, proposal_row)
            acceptance_row = _load_acceptance_row(conn, proposal_id)
            if block_reason is not None:
                failure_reason = block_reason
            elif acceptance_row is None:
                raise ValueError("Proposal does not have a recorded acceptance yet")
            else:
                # Re-verify the merged rows this endorsement vouches for before
                # signing a digest over their contents.
                _verify_proposal_row(conn, proposal_row)
                _verify_acceptance_row(acceptance_row, proposal_row)
                snapshot = _verified_proposal_snapshot(proposal_row)
                integrators = _snapshot_core_integrator_devices(conn, snapshot)
                if endorser_device_key_id.hex() not in integrators.get(
                    endorser_teammate_id.hex(), set()
                ):
                    raise ValueError(
                        "Endorsing device was not a current automatic Core integrator "
                        "at the proposal anchor"
                    )
                _append_endorsement(
                    conn,
                    proposal_row=proposal_row,
                    endorser_teammate_id=endorser_teammate_id,
                    author_private_key=endorser_private_key,
                    author_public_key=endorser_public_key,
                    anchor_commit=_team_head_commit(team_sync_dir),
                )
    finally:
        engine.dispose()
    if failure_reason is not None:
        raise ValueError(failure_reason)
    repo = core_signed_repo(root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir))
    repo.stage(["core.db"])
    repo.commit("Recorded admission endorsement")


def finalize_admission(root_dir, participant_hex, team_name, proposal_id_hex):
    """Finalize a quorum-met admission proposal as its inviter.

    Returns `{"admission_package"}`, a copy-paste token wrapping the signed
    records the invitee needs to see their own admission, for the inviter to
    deliver to them the same way `complete_invitation_acceptance` does.
    """
    root_dir = pathlib.Path(root_dir)
    proposal_id = bytes.fromhex(proposal_id_hex)
    team_db_path = _team_db_path(root_dir, participant_hex, team_name)
    ensure_team_db_schema(team_db_path)
    engine = _sqlite_engine(team_db_path)
    team_sync_dir = _team_sync_dir(root_dir, participant_hex, team_name)
    inviter_private_key, inviter_public_key = get_current_team_device_key(
        root_dir, participant_hex, team_name
    )
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        row = conn.execute(
            "SELECT self_in_team FROM team WHERE name = ?",
            (team_name,),
        ).fetchone()
    if row is None:
        raise ValueError(f"Team '{team_name}' not found in NoteToSelf")
    self_teammate_id = row[0]
    failure_reason = None
    try:
        with engine.begin() as conn:
            proposal_row = _load_proposal_row(conn, proposal_id)
            block_reason = _admission_action_block_reason(conn, proposal_row)
            acceptance_row = _load_acceptance_row(conn, proposal_id)
            if block_reason is not None:
                failure_reason = block_reason
            elif proposal_row[1] != self_teammate_id:
                raise ValueError("Only the inviter may finalize this proposal")
            elif acceptance_row is None:
                raise ValueError("Proposal does not have a recorded acceptance yet")
            else:
                # Re-verify the merged rows and count only endorsements that
                # verify end-to-end: the finalization record asserts this
                # count, so it must not be signed over unchecked rows.
                _verify_proposal_row(conn, proposal_row)
                _verify_acceptance_row(acceptance_row, proposal_row)
                endorsement_count = _count_valid_endorsements(conn, proposal_row, acceptance_row)
                if endorsement_count < _verified_proposal_snapshot(proposal_row)["admission_quorum"]:
                    raise ValueError("Proposal has not met quorum")
                invitee_teammate_id = proposal_row[9]
                invitee_device_public_key = acceptance_row[10]
                anchor_commit = _team_head_commit(team_sync_dir)
                membership_cert = issue_membership_cert(
                    subject_key=_participant_key_from_public(invitee_device_public_key),
                    issuer_key=_participant_key_from_public(inviter_public_key),
                    issuer_private_key=inviter_private_key,
                    team_id=proposal_row[8],
                    issuer_teammate_id=self_teammate_id,
                    admitted_teammate_id=invitee_teammate_id,
                )
                _upsert_teammate_row(conn, invitee_teammate_id, display_name=proposal_row[13])
                record_key_certificate(conn, membership_cert, self_teammate_id, inviter_private_key)
                _upsert_team_device_row(conn, invitee_teammate_id, invitee_device_public_key)
                _append_finalization(
                    conn,
                    proposal_row=proposal_row,
                    finalizer_teammate_id=self_teammate_id,
                    author_private_key=inviter_private_key,
                    author_public_key=inviter_public_key,
                    anchor_commit=anchor_commit,
                    endorsement_count=endorsement_count,
                )
                _expand_mode_plan_at_finalization(
                    conn,
                    proposal_row=proposal_row,
                    invitee_teammate_id=invitee_teammate_id,
                    author_teammate_id=self_teammate_id,
                    author_private_key=inviter_private_key,
                    author_public_key=inviter_public_key,
                    anchor_commit=anchor_commit,
                )
    finally:
        engine.dispose()
    if failure_reason is not None:
        raise ValueError(failure_reason)
    repo = core_signed_repo(root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir))
    repo.stage(["core.db"])
    repo.commit("Finalized admission proposal")
    acceptance_record_id = acceptance_row[0]
    package = export_admission_package(
        root_dir, participant_hex, team_name, acceptance_record_id
    )
    return {"admission_package": encode_admission_package_token(package)}


def add_notification_service(
    root_dir, participant_hex, protocol, url,
    access_key=None, access_token=None,
):
    """Register a notification service in a participant's NoteToSelf DB.

    protocol: "ntfy" or "gotify"
      ntfy:   url = ntfy server base URL; access_key = auth token if server requires it
      gotify: url = Gotify server base URL; access_key = app token (publish);
              access_token = client token (poll/subscribe)

    Returns the notification service ID hex.
    """
    known = {"ntfy", "gotify"}
    if protocol not in known:
        raise ValueError(f"Unknown notification protocol: {protocol}")

    root_dir = pathlib.Path(root_dir)
    ns_id = uuid7()
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        conn.execute(
            "INSERT INTO notification_service (id, protocol, url) VALUES (?, ?, ?)",
            (ns_id, protocol, url),
        )
        conn.execute(
            """
            INSERT INTO local.notification_service_credential (
                notification_service_id, access_key, access_token
            ) VALUES (?, ?, ?)
            """,
            (ns_id, access_key, access_token),
        )
        conn.commit()
    return ns_id.hex()


def set_notification_service(
    root_dir, participant_hex, protocol, url,
    access_key=None, access_token=None,
):
    """Upsert a notification service in a participant's NoteToSelf DB.

    Replaces any existing row with the same protocol before inserting, so this
    is safe to call multiple times (e.g. to update the URL).

    Returns the new notification service ID hex.
    """
    known = {"ntfy", "gotify"}
    if protocol not in known:
        raise ValueError(f"Unknown notification protocol: {protocol}")

    root_dir = pathlib.Path(root_dir)
    ns_id = uuid7()
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        old_ids = conn.execute(
            "SELECT id FROM notification_service WHERE protocol = ?",
            (protocol,),
        ).fetchall()
        for old_id, in old_ids:
            conn.execute(
                "DELETE FROM local.notification_service_credential WHERE notification_service_id = ?",
                (old_id,),
            )
        conn.execute(
            "DELETE FROM notification_service WHERE protocol = ?",
            (protocol,),
        )
        conn.execute(
            "INSERT INTO notification_service (id, protocol, url) VALUES (?, ?, ?)",
            (ns_id, protocol, url),
        )
        conn.execute(
            """
            INSERT INTO local.notification_service_credential (
                notification_service_id, access_key, access_token
            ) VALUES (?, ?, ?)
            """,
            (ns_id, access_key, access_token),
        )
        conn.commit()
    return ns_id.hex()


def _bucket_safe_generated_location(protocol: str) -> str:
    return f"ss-{uuid7().hex()}"


class DriveIdsRequired(Exception):
    """A new allocation on a Google Drive account needs IDs that only Drive can generate.

    The Manager asks the Hub for them (`SmallSeaSession.drive_ids`) and
    allocates again, passing them as `drive_ids`. Code that can't reach the
    Hub, such as team creation, leaves the berth unallocated instead.
    """

    def __init__(self, cloud_storage_id_hex: str):
        super().__init__(f"a Drive allocation on {cloud_storage_id_hex} needs generated IDs")
        self.cloud_storage_id_hex = cloud_storage_id_hex


def _new_allocation_placement(cloud_row, drive_ids=None, location=None):
    """(location, index_file_id) for a new allocation on this account.

    On Drive both are IDs Drive generated, so that every device's setup
    creates the same folder and index; `drive_ids` must name this account.
    """
    protocol = cloud_row[1]
    if protocol == "gdrive":
        if drive_ids is None or drive_ids.get("cloud_storage_id") != cloud_row[0].hex():
            raise DriveIdsRequired(cloud_row[0].hex())
        return drive_ids["folder_id"], drive_ids["index_file_id"]
    location = location or _bucket_safe_generated_location(protocol)
    if protocol in ("s3", "r2"):
        _validate_s3_location(location)
    return location, None


def _validate_s3_location(location: str) -> None:
    if not (3 <= len(location) <= 63):
        raise ValueError("S3 bucket name must be 3-63 characters")
    allowed = set("abcdefghijklmnopqrstuvwxyz0123456789-")
    if any(ch not in allowed for ch in location):
        raise ValueError("S3 bucket name must use lowercase letters, digits, and hyphens")
    if not (location[0].isalnum() and location[-1].isalnum()):
        raise ValueError("S3 bucket name must start and end with a letter or digit")


def _cloud_storage_row(conn, cloud_storage_id: bytes):
    row = conn.execute(
        """
        SELECT id, protocol, url, client_id, path_metadata
        FROM cloud_storage
        WHERE id = ?
        """,
        (cloud_storage_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Cloud storage row '{cloud_storage_id.hex()}' not found")
    return row


def _first_cloud_storage_row(conn):
    return conn.execute(
        """
        SELECT id, protocol, url, client_id, path_metadata
        FROM cloud_storage
        ORDER BY rowid
        LIMIT 1
        """
    ).fetchone()


def _resolve_berth_id_for_allocation(root_dir, participant_hex, team_name, app_name):
    root_dir = pathlib.Path(root_dir)
    participant_dir = root_dir / "Participants" / participant_hex
    note_to_self_db = note_to_self_sync_db_path(root_dir, participant_hex)

    with sqlite3.connect(str(note_to_self_db)) as conn:
        team_row = conn.execute(
            "SELECT id FROM team WHERE name = ?",
            (team_name,),
        ).fetchone()
        if team_row is None:
            raise ValueError(f"Team '{team_name}' not found in NoteToSelf")
        team_id = team_row[0]

        if team_name == "NoteToSelf":
            row = conn.execute(
                """
                SELECT tab.id
                FROM team_app_berth tab
                JOIN app a ON a.id = tab.app_id
                WHERE a.name = ? AND tab.team_id = ?
                """,
                (app_name, team_id),
            ).fetchone()
            if row is None:
                raise ValueError(f"No berth for app '{app_name}' in team '{team_name}'")
            return row[0]

    team_db_path = participant_dir / team_name / "Sync" / "core.db"
    with sqlite3.connect(str(team_db_path)) as conn:
        row = conn.execute(
            """
            SELECT tab.id
            FROM team_app_berth tab
            JOIN app a ON a.id = tab.app_id
            WHERE a.name = ?
            """,
            (app_name,),
        ).fetchone()
    if row is None:
        raise ValueError(f"No berth for app '{app_name}' in team '{team_name}'")
    return row[0]


def add_berth_cloud_allocation(
    root_dir,
    participant_hex,
    team_name,
    app_name,
    cloud_storage_id_hex,
    *,
    location=None,
):
    berth_id = _resolve_berth_id_for_allocation(
        root_dir, participant_hex, team_name, app_name
    )
    return add_berth_cloud_allocation_by_berth_id(
        root_dir,
        participant_hex,
        berth_id,
        cloud_storage_id_hex,
        location=location,
    )


def add_berth_cloud_allocation_by_berth_id(
    root_dir,
    participant_hex,
    berth_id,
    cloud_storage_id_hex,
    *,
    location=None,
    drive_ids=None,
):
    root_dir = pathlib.Path(root_dir)
    if isinstance(berth_id, str):
        berth_id = bytes.fromhex(berth_id)
    cloud_storage_id = bytes.fromhex(cloud_storage_id_hex)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        existing = conn.execute(
            "SELECT id FROM berth_cloud_allocation WHERE berth_id = ?",
            (berth_id,),
        ).fetchone()
        if existing is not None:
            raise ValueError("A cloud allocation already exists for this berth")

        cloud_row = _cloud_storage_row(conn, cloud_storage_id)
        protocol = cloud_row[1]
        final_location, index_file_id = _new_allocation_placement(cloud_row, drive_ids, location)
        allocation_id = uuid7()
        conn.execute(
            """
            INSERT INTO berth_cloud_allocation (
                id, berth_id, cloud_storage_id, location, index_file_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (allocation_id, berth_id, cloud_storage_id, final_location, index_file_id, _now_iso()),
        )
        conn.commit()
    return {
        "id": allocation_id.hex(),
        "berth_id": berth_id.hex(),
        "cloud_storage_id": cloud_storage_id.hex(),
        "location": final_location,
        "protocol": protocol,
        "url": cloud_row[2],
    }


def resolve_berth_cloud_allocation_intent(
    root_dir,
    participant_hex,
    berth_id,
    *,
    cloud_storage_id_hex=None,
    new_location=False,
    drive_ids=None,
):
    """Resolve the Core allocation an established teammate means to publish.

    Returns `(allocation, None)`, or `(None, reason)` with
    `storage_not_configured`, `storage_choice_required` or
    `berth_source_paused`. A requested account that is malformed or
    unregistered raises `ValueError` before anything is mutated: that is
    invalid input, not route state.

    Selecting a different account or asking for a new location atomically
    replaces the berth's single allocation row with a fresh allocation ID.
    That ID is the generation token the Hub and the publisher check, so a
    materialization started against the superseded row cannot claim the
    replacement. Selecting the current account without `new_location` is a
    no-op that preserves the allocation ID and location.

    Reports `berth_source_paused` while the berth's placement is a held
    question rather than rotating through it: an ordinary rotation is this
    device stating a preference, and only an explicit resolution may remove a
    competing candidate.

    A new allocation on a Drive account raises `DriveIdsRequired`, changing
    nothing, unless `drive_ids` carries IDs for that account.
    """
    root_dir = pathlib.Path(root_dir)
    if isinstance(berth_id, str):
        berth_id = bytes.fromhex(berth_id)
    needs_ids = None
    requested_id = (
        bytes.fromhex(cloud_storage_id_hex)
        if cloud_storage_id_hex is not None
        else None
    )
    conn = attached_note_to_self_connection(root_dir, participant_hex)
    try:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
        # Reads the pre-change rows into retained evidence, so a candidate this
        # rotation is about to replace survives a pause that is already held.
        berth_source_decision.project_pause(conn, berth_id)
        if berth_source_decision.read_pause(conn, berth_id) is not None:
            # Committed, not rolled back: the projection above may have
            # retained a candidate this refusal is protecting.
            conn.execute("COMMIT")
            return None, "berth_source_paused"
        rows = conn.execute(
            """
            SELECT
                bca.id,
                bca.cloud_storage_id,
                bca.location,
                cs.protocol,
                cs.url,
                cs.client_id,
                cs.path_metadata
            FROM berth_cloud_allocation bca
            JOIN cloud_storage cs ON cs.id = bca.cloud_storage_id
            WHERE bca.berth_id = ?
            ORDER BY bca.id
            """,
            (berth_id,),
        ).fetchall()
        current = rows[0] if rows else None
        # Validated inside the same transaction that would replace the row, so
        # a bad selection never costs the caller their current allocation.
        cloud_row = (
            _cloud_storage_row(conn, requested_id) if requested_id is not None else None
        )
        if current is not None:
            changing = new_location or (
                requested_id is not None and requested_id != current[1]
            )
            if not changing:
                reason = None
                replaced = False
            else:
                if cloud_row is None:
                    cloud_row = _cloud_storage_row(conn, current[1])
                reason = None
                replaced = True
        elif cloud_row is not None:
            reason = None
            replaced = True
        else:
            registered = conn.execute(
                "SELECT id FROM cloud_storage ORDER BY rowid"
            ).fetchall()
            if not registered:
                reason, replaced = "storage_not_configured", False
            elif len(registered) > 1:
                reason, replaced = "storage_choice_required", False
            else:
                cloud_row = _cloud_storage_row(conn, registered[0][0])
                reason, replaced = None, True

        if replaced:
            try:
                location, index_file_id = _new_allocation_placement(cloud_row, drive_ids)
            except DriveIdsRequired as exn:
                # Changes nothing; committed below like a refusal, so the
                # projection above is kept.
                needs_ids, replaced, reason = exn, False, "drive_ids_required"
        if replaced:
            if current is not None:
                # By id, not by berth: the pause check above proved this is
                # the only live row, and deleting by berth would make an
                # ordinary rotation a way to discard a competing candidate.
                conn.execute(
                    "DELETE FROM berth_cloud_allocation WHERE id = ?",
                    (current[0],),
                )
            allocation_id = uuid7()
            conn.execute(
                """
                INSERT INTO berth_cloud_allocation (
                    id, berth_id, cloud_storage_id, location, index_file_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (allocation_id, berth_id, cloud_row[0], location, index_file_id, _now_iso()),
            )
            resolved = {
                "id": allocation_id.hex(),
                "berth_id": berth_id.hex(),
                "cloud_storage_id": cloud_row[0].hex(),
                "location": location,
                "protocol": cloud_row[1],
                "url": cloud_row[2],
                "client_id": cloud_row[3],
                "path_metadata": cloud_row[4],
            }
        elif reason is None:
            resolved = {
                "id": current[0].hex(),
                "berth_id": berth_id.hex(),
                "cloud_storage_id": current[1].hex(),
                "location": current[2],
                "protocol": current[3],
                "url": current[4],
                "client_id": current[5],
                "path_metadata": current[6],
            }
        # Projected inside the same transaction as the row change, so no
        # reader can see the new placement without the pause it implies.
        berth_source_decision.project_pause(conn, berth_id)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

    if needs_ids is not None:
        raise needs_ids
    if reason is not None:
        return None, reason
    return resolved, None


def validate_cloud_storage_id(root_dir, participant_hex, cloud_storage_id_hex):
    """Raise ValueError unless an ID names a registered storage account."""
    cloud_storage_id = bytes.fromhex(cloud_storage_id_hex)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        _cloud_storage_row(conn, cloud_storage_id)


def get_berth_cloud_allocation_for_berth(root_dir, participant_hex, berth_id):
    """Return the berth's sole live allocation, or None if it has none.

    Several live rows is not a case this can serve: choosing among them is the
    human decision `berth_source_decision` exists for, and returning either one
    would hand a caller a location nobody selected.
    """
    root_dir = pathlib.Path(root_dir)
    if isinstance(berth_id, str):
        berth_id = bytes.fromhex(berth_id)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        rows = conn.execute(
            """
            SELECT
                bca.id,
                bca.berth_id,
                bca.cloud_storage_id,
                bca.location,
                cs.protocol,
                cs.url,
                cs.client_id,
                cs.path_metadata,
                bca.read_url
            FROM berth_cloud_allocation bca
            JOIN cloud_storage cs ON cs.id = bca.cloud_storage_id
            WHERE bca.berth_id = ?
            ORDER BY bca.id
            """,
            (berth_id,),
        ).fetchall()
    if len(rows) > 1:
        raise BerthSourceAmbiguousError(
            f"berth {berth_id.hex()} has {len(rows)} live cloud allocations; "
            "a human decision is required before one can be used"
        )
    if not rows:
        return None
    row = rows[0]
    return {
        "id": row[0].hex(),
        "berth_id": row[1].hex(),
        "cloud_storage_id": row[2].hex(),
        "location": row[3],
        "protocol": row[4],
        "url": row[5],
        "client_id": row[6],
        "path_metadata": row[7],
        "read_url": row[8],
    }


def _allocate_unless_drive(root_dir, participant_hex, berth_id):
    """Allocate offline where that's possible.

    A Drive allocation needs IDs from the Hub, so for team creation and
    acceptance, which must work offline, the berth stays unallocated; the
    next push or route preparation allocates it.
    """
    try:
        _auto_allocate_berth_cloud_if_available(root_dir, participant_hex, berth_id)
    except DriveIdsRequired:
        pass


def _auto_allocate_berth_cloud_if_available(root_dir, participant_hex, berth_id, drive_ids=None):
    """Allocate the berth on the first registered account, if it has no allocation.

    Raises `DriveIdsRequired` if that account is on Google Drive and
    `drive_ids` doesn't carry IDs for it.
    """
    root_dir = pathlib.Path(root_dir)
    if isinstance(berth_id, str):
        berth_id = bytes.fromhex(berth_id)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        existing = conn.execute(
            "SELECT id FROM berth_cloud_allocation WHERE berth_id = ?",
            (berth_id,),
        ).fetchone()
        if existing is not None:
            return get_berth_cloud_allocation_for_berth(root_dir, participant_hex, berth_id)

        cloud_row = _first_cloud_storage_row(conn)
        if cloud_row is None:
            return None
        protocol = cloud_row[1]
        location, index_file_id = _new_allocation_placement(cloud_row, drive_ids)
        allocation_id = uuid7()
        conn.execute(
            """
            INSERT INTO berth_cloud_allocation (
                id, berth_id, cloud_storage_id, location, index_file_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (allocation_id, berth_id, cloud_row[0], location, index_file_id, _now_iso()),
        )
        conn.commit()
    return {
        "id": allocation_id.hex(),
        "berth_id": berth_id.hex(),
        "cloud_storage_id": cloud_row[0].hex(),
        "location": location,
        "protocol": protocol,
        "url": cloud_row[2],
    }


def _core_cloud_allocation_or_raise(root_dir, participant_hex, team_name):
    berth_id = _resolve_berth_id_for_allocation(
        root_dir, participant_hex, team_name, "SmallSeaCollectiveCore"
    )
    allocation = get_berth_cloud_allocation_for_berth(
        root_dir, participant_hex, berth_id
    )
    if allocation is None:
        raise CloudLocationMissingError(
            f"No cloud allocation for Core berth in team '{team_name}'"
        )
    return allocation


def get_cloud_storage(root_dir, participant_hex):
    """Return the first cloud storage config from NoteToSelf DB as a dict.

    Raises ValueError if no cloud storage is configured.
    """
    root_dir = pathlib.Path(root_dir)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        row = conn.execute(
            """
            SELECT cs.id, cs.protocol, cs.url, csc.access_key, csc.secret_key
            FROM cloud_storage cs
            LEFT JOIN local.cloud_storage_credential csc
              ON csc.cloud_storage_id = cs.id
            LIMIT 1
            """
        ).fetchone()
    if row is None:
        raise ValueError("No cloud storage configured for this participant")
    return {
        "id": row[0].hex(),
        "protocol": row[1],
        "url": row[2],
        "access_key": row[3],
        "secret_key": row[4],
    }


def add_cloud_storage(
    root_dir,
    participant_hex,
    protocol,
    url,
    access_key=None,
    secret_key=None,
    client_id=None,
    client_secret=None,
    refresh_token=None,
    access_token=None,
    token_expiry=None,
):
    """Register a cloud storage account in a participant's NoteToSelf DB.

    Rejects an unsupported protocol before touching either database, so a bad
    protocol leaves no shared account row and no device-local credential row.
    """
    if protocol not in SUPPORTED_CLOUD_PROTOCOLS:
        raise UnknownCloudProtocolError(protocol)
    root_dir = pathlib.Path(root_dir)
    storage_id = uuid7()
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        conn.execute(
            """
            INSERT INTO cloud_storage (id, protocol, url, client_id, path_metadata)
            VALUES (?, ?, ?, ?, ?)
            """,
            (storage_id, protocol, url, client_id, None),
        )
        conn.execute(
            """
            INSERT INTO local.cloud_storage_credential (
                cloud_storage_id, access_key, secret_key, client_secret,
                refresh_token, access_token, token_expiry
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                storage_id,
                access_key,
                secret_key,
                client_secret,
                refresh_token,
                access_token,
                token_expiry,
            ),
        )
        conn.commit()
    return storage_id.hex()


#: Device-local credential columns that count as saved credential material.
#: `token_expiry` is deliberately absent: it describes material rather than
#: being any.
_CREDENTIAL_MATERIAL_COLUMNS = (
    "access_key",
    "secret_key",
    "client_secret",
    "refresh_token",
    "access_token",
)


def list_cloud_storage(root_dir, participant_hex):
    """Return all cloud storage configs as a list of dicts (credentials masked).

    `credentials_on_this_device` says only that a local credential row holds
    at least one nonempty field. It is not a claim that the provider accepts
    them: the Hub is the authority on whether an account is usable.
    """
    root_dir = pathlib.Path(root_dir)
    material = ", ".join(f"csc.{column}" for column in _CREDENTIAL_MATERIAL_COLUMNS)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        rows = conn.execute(
            f"""
            SELECT cs.id, cs.protocol, cs.url, csc.access_key, cs.client_id,
                   {material}
            FROM cloud_storage cs
            LEFT JOIN local.cloud_storage_credential csc
              ON csc.cloud_storage_id = cs.id
            ORDER BY cs.rowid
            """
        ).fetchall()
    result = []
    for row in rows:
        storage_id = row[0].hex() if isinstance(row[0], bytes) else row[0]
        result.append({
            "id": storage_id,
            "protocol": row[1],
            "url": row[2],
            "access_key": row[3],
            "client_id": row[4],
            "credentials_on_this_device": any(row[5:]),
        })
    return result


def connect_cloud_storage_credentials(
    root_dir,
    participant_hex,
    storage_id_hex,
    access_key=None,
    secret_key=None,
    client_secret=None,
    refresh_token=None,
    access_token=None,
    token_expiry=None,
):
    """Save this device's credentials for an already registered cloud account.

    The account is resolved by ID in the participant's shared NoteToSelf; a
    malformed or unregistered ID raises `ValueError` before anything is
    written. Only the device-local credential row changes: shared account
    metadata, berth allocations, and announcements are untouched, and no
    provider is contacted, so saving credentials is not a claim that they
    work.

    The supplied credentials replace the row completely. Omitted fields are
    cleared rather than retained, so a replacement cannot silently leave stale
    secrets or tokens behind. (OAuth token refresh needs a narrower in-place
    mutation; issue #10 owns that contract.)
    """
    root_dir = pathlib.Path(root_dir)
    storage_id = bytes.fromhex(storage_id_hex)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        cloud_row = _cloud_storage_row(conn, storage_id)
        if cloud_row[1] == "s3" and not (access_key and secret_key):
            raise ValueError("S3 credentials need both an access key and a secret key")
        if cloud_row[1] == "r2" and not access_token:
            raise ValueError("R2 credentials need an API token")
        conn.execute(
            """
            INSERT OR REPLACE INTO local.cloud_storage_credential (
                cloud_storage_id, access_key, secret_key, client_secret,
                refresh_token, access_token, token_expiry
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                storage_id,
                access_key,
                secret_key,
                client_secret,
                refresh_token,
                access_token,
                token_expiry,
            ),
        )
        conn.commit()


def disconnect_cloud_storage_credentials(root_dir, participant_hex, storage_id_hex):
    """Delete this device's credentials for a registered cloud account.

    The account itself, its berth allocations, and its announcements stay as
    they are: this is a device-local disconnection, not removal of the
    participant's account. Disconnecting an already disconnected account is
    harmless.
    """
    root_dir = pathlib.Path(root_dir)
    storage_id = bytes.fromhex(storage_id_hex)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        _cloud_storage_row(conn, storage_id)
        conn.execute(
            "DELETE FROM local.cloud_storage_credential WHERE cloud_storage_id = ?",
            (storage_id,),
        )
        conn.commit()


def remove_cloud_storage(root_dir, participant_hex, storage_id_hex):
    """Remove a cloud storage config by its hex ID."""
    root_dir = pathlib.Path(root_dir)
    storage_id = bytes.fromhex(storage_id_hex)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        conn.execute(
            "DELETE FROM local.cloud_storage_credential WHERE cloud_storage_id = ?",
            (storage_id,),
        )
        conn.execute(
            "DELETE FROM cloud_storage WHERE id = ?",
            (storage_id,),
        )
        conn.commit()


def revoke_invitation(root_dir, participant_hex, team_name, invitation_id_hex):
    """Record a revocation for an open admission proposal.

    Revocation is a local disposition/projection, not a mutation of the
    append-only proposal record: it inserts an `admission_revocation` row that
    `_admission_status` reports as `invalidated`. (A signed revocation record is
    future work -- see FOLLOW-UP.)
    """
    root_dir = pathlib.Path(root_dir)
    team_db_path = (
        root_dir / "Participants" / participant_hex / team_name / "Sync" / "core.db"
    )
    invitation_id = bytes.fromhex(invitation_id_hex)
    ensure_team_db_schema(team_db_path)
    engine = _sqlite_engine(team_db_path)
    with engine.begin() as conn:
        proposal_row = _load_proposal_row(conn, invitation_id)
        status = _admission_status(
            conn,
            record_id=invitation_id,
            constitution_digest=proposal_row[5],
            expires_at=proposal_row[11],
        )
        if status not in {"awaiting_invitee", "awaiting_quorum"}:
            raise ValueError(f"Proposal is not revocable (status: {status})")
        conn.execute(
            text(
                "INSERT OR IGNORE INTO admission_revocation (subject_record_id, revoked_at) "
                "VALUES (:id, :revoked_at)"
            ),
            {"id": invitation_id, "revoked_at": _now_iso()},
        )
    engine.dispose()
    team_sync_dir = root_dir / "Participants" / participant_hex / team_name / "Sync"
    repo = core_signed_repo(root_dir, participant_hex, team_name, _Repo(team_sync_dir / ".git", team_sync_dir))
    repo.stage(["core.db"])
    repo.commit("Revoked admission proposal")


def get_nickname(root_dir, participant_hex):
    """Return the participant's first nickname, or empty string if none."""
    root_dir = pathlib.Path(root_dir)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        row = conn.execute("SELECT name FROM nickname LIMIT 1").fetchone()
    return row[0] if row else ""


def list_teams(root_dir, participant_hex):
    """List teams from NoteToSelf DB. Returns list of dicts."""
    root_dir = pathlib.Path(root_dir)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        rows = conn.execute("SELECT id, name, self_in_team FROM team").fetchall()
    return [
        {"id": row[0].hex(), "name": row[1], "self_in_team": row[2].hex()}
        for row in rows
    ]


def get_self_in_team(root_dir, participant_hex, team_name):
    """Return this participant's teammate ID for one team, or None if absent."""
    root_dir = pathlib.Path(root_dir)
    with attached_note_to_self_connection(root_dir, participant_hex) as conn:
        row = conn.execute(
            "SELECT self_in_team FROM team WHERE name = ?",
            (team_name,),
        ).fetchone()
    return row[0].hex() if row is not None else None


def list_teammates(root_dir, participant_hex, team_name, *, include_removed=False):
    """List current members with removal status and berth roles.

    Set include_removed to inspect retained metadata for removed teammates too.
    Status describes removal outcomes only, not other authority disputes.
    """
    root_dir = pathlib.Path(root_dir)
    team_id, _self_in_team = _team_row(root_dir, participant_hex, team_name)
    team_db_path = _team_db_path(root_dir, participant_hex, team_name)
    engine = _sqlite_engine(team_db_path)

    with engine.begin() as conn:
        statuses = _removal_statuses(conn, root_dir, participant_hex, team_id)
        teammates = conn.execute(text("SELECT id, display_name FROM teammate")).fetchall()
        role_rows = conn.execute(
            text("SELECT teammate_id, berth_id, role FROM berth_role")
        ).fetchall()
        core_route_by_teammate = _core_routes_by_teammate(
            conn,
            team_id=team_id,
            teammate_ids=[row[0] for row in teammates],
        )

    engine.dispose()

    roles_by_teammate = {}
    for r in role_rows:
        key = r[0].hex()
        roles_by_teammate.setdefault(key, []).append(
            {"berth_id": r[1].hex(), "role": r[2]}
        )

    result = []
    for row in teammates:
        teammate_id = row[0]
        status = statuses.get(teammate_id, "active")
        if status == "removed" and not include_removed:
            continue
        route = core_route_by_teammate[teammate_id]
        route_dict = None
        if route.transport is not None:
            route_dict = {
                "protocol": route.transport.protocol,
                "url": route.transport.url,
                "location": route.transport.location,
            }
        result.append(
            {
                "id": teammate_id.hex(),
                "display_name": row[1],
                "status": status,
                "berth_roles": roles_by_teammate.get(teammate_id.hex(), []),
                "core_route_status": route.status,
                "effective_core_route": route_dict,
            }
        )
    return result


def teammate_exists(root_dir, participant_hex, team_name, teammate_id_hex) -> bool:
    """Return True if teammate_id_hex names a row in this team's Core DB.

    Deliberately selects no route data. A peer read's route is the Hub's to
    choose, so this must not grow into a second route view that could disagree
    with it. Callers that need routes use list_teammates instead.

    A teammate id that is not valid hex raises; normalizing malformed input is
    separate work.
    """
    root_dir = pathlib.Path(root_dir)
    teammate_id = bytes.fromhex(teammate_id_hex)
    team_db_path = _team_db_path(root_dir, participant_hex, team_name)
    engine = _sqlite_engine(team_db_path)
    try:
        with engine.begin() as conn:
            row = conn.execute(
                text("SELECT 1 FROM teammate WHERE id = :teammate_id"),
                {"teammate_id": teammate_id},
            ).fetchone()
    finally:
        engine.dispose()
    return row is not None


def list_invitations(root_dir, participant_hex, team_name):
    """List admission proposals for a team. Returns list of dicts."""
    root_dir = pathlib.Path(root_dir)
    team_db_path = _team_db_path(root_dir, participant_hex, team_name)
    ensure_team_db_schema(team_db_path)
    engine = _sqlite_engine(team_db_path)

    result = []
    with engine.begin() as conn:
        rows = conn.execute(
            text(
                "SELECT record_id, constitution_digest, expires_at, invitee_label_payload, "
                "mode_plan, created_at "
                "FROM admission_proposal ORDER BY created_at DESC, record_id DESC"
            )
        ).fetchall()
        for record_id, constitution_digest, expires_at, label_payload, mode_plan, created_at in rows:
            status = _admission_status(
                conn,
                record_id=record_id,
                constitution_digest=constitution_digest,
                expires_at=expires_at,
            )
            result.append(
                {
                    "id": record_id.hex(),
                    "status": status,
                    "invitee_label": label_payload,
                    "role": preset_for_mode_plan(json.loads(mode_plan)) if mode_plan else None,
                    "created_at": created_at,
                }
            )

    engine.dispose()
    return result


def _admission_event_store_path(root_dir, participant_hex, team_name):
    root_dir = pathlib.Path(root_dir)
    team_name = _validate_team_name(team_name)
    return root_dir / "Participants" / participant_hex / team_name / "admission-events-local.db"


def _team_db_path(root_dir, participant_hex, team_name):
    root_dir = pathlib.Path(root_dir)
    team_name = _validate_team_name(team_name)
    return root_dir / "Participants" / participant_hex / team_name / "Sync" / "core.db"


def _create_admission_event_disposition_table(conn) -> None:
    conn.execute(
        """
        CREATE TABLE admission_event_disposition (
            event_type TEXT NOT NULL,
            artifact_id BLOB NOT NULL,
            disposition TEXT NOT NULL CHECK(disposition IN ('dismissed', 'notified')),
            updated_at TEXT NOT NULL,
            PRIMARY KEY (event_type, artifact_id, disposition)
        )
        """
    )


def _ensure_admission_event_store_meta(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS admission_event_store_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )


def _admission_event_disposition_sql(conn) -> str | None:
    row = conn.execute(
        """
        SELECT sql
        FROM sqlite_master
        WHERE type = 'table' AND name = 'admission_event_disposition'
        """
    ).fetchone()
    if row is None:
        return None
    return row[0] or ""


def _admission_event_store_needs_rebuild(conn) -> bool:
    sql = _admission_event_disposition_sql(conn)
    if sql is None:
        return False
    normalized = " ".join(sql.split())
    return (
        "CHECK(disposition IN ('dismissed', 'notified'))" not in normalized
        or "PRIMARY KEY (event_type, artifact_id, disposition)" not in normalized
    )


def _rebuild_admission_event_disposition_table(conn) -> None:
    conn.execute("ALTER TABLE admission_event_disposition RENAME TO admission_event_disposition_old")
    _create_admission_event_disposition_table(conn)
    conn.execute(
        """
        INSERT OR IGNORE INTO admission_event_disposition
        (event_type, artifact_id, disposition, updated_at)
        SELECT event_type, artifact_id, disposition, updated_at
        FROM admission_event_disposition_old
        WHERE disposition IN ('dismissed', 'notified')
        """
    )
    conn.execute("DROP TABLE admission_event_disposition_old")


def _visible_linked_device_artifact_ids(conn, team_db_path) -> list[bytes]:
    if team_db_path is None:
        return []
    team_db_path = pathlib.Path(team_db_path)
    if not team_db_path.exists():
        return []
    conn.execute("ATTACH DATABASE ? AS teamdb", (str(team_db_path),))
    try:
        rows = conn.execute(
            """
            SELECT cert_id
            FROM teamdb.key_certificate
            WHERE cert_type = 'device_link'
            """
        ).fetchall()
    finally:
        conn.execute("DETACH DATABASE teamdb")
    return [row[0] for row in rows]


def _maybe_seed_linked_device_notification_backlog(conn, team_db_path) -> None:
    _ensure_admission_event_store_meta(conn)
    seed_key = "linked_device_notification_seeded_v1"
    row = conn.execute(
        "SELECT value FROM admission_event_store_meta WHERE key = ?",
        (seed_key,),
    ).fetchone()
    if row is not None:
        return

    artifact_ids = _visible_linked_device_artifact_ids(conn, team_db_path)
    now_iso = _now_iso()
    conn.executemany(
        """
        INSERT OR IGNORE INTO admission_event_disposition
        (event_type, artifact_id, disposition, updated_at)
        VALUES (?, ?, 'notified', ?)
        """,
        [
            ("linked_device", artifact_id, now_iso)
            for artifact_id in artifact_ids
        ],
    )
    conn.execute(
        """
        INSERT OR REPLACE INTO admission_event_store_meta (key, value)
        VALUES (?, ?)
        """,
        (seed_key, now_iso),
    )


def _ensure_admission_event_store(conn, *, team_db_path=None) -> None:
    # Callers are responsible for transaction scope / commit behavior.
    sql = _admission_event_disposition_sql(conn)
    if sql is None:
        _create_admission_event_disposition_table(conn)
    elif _admission_event_store_needs_rebuild(conn):
        _rebuild_admission_event_disposition_table(conn)
    _ensure_admission_event_store_meta(conn)
    _maybe_seed_linked_device_notification_backlog(conn, team_db_path)


def _list_admission_event_dispositions(
    root_dir,
    participant_hex,
    team_name,
    *,
    dispositions: tuple[str, ...],
):
    db_path = _admission_event_store_path(root_dir, participant_hex, team_name)
    team_db_path = _team_db_path(root_dir, participant_hex, team_name)
    with sqlite3.connect(db_path) as conn:
        _ensure_admission_event_store(conn, team_db_path=team_db_path)
        placeholders = ", ".join("?" for _ in dispositions)
        rows = conn.execute(
            f"""
            SELECT event_type, artifact_id
            FROM admission_event_disposition
            WHERE disposition IN ({placeholders})
            """,
            dispositions,
        ).fetchall()
    return {(row[0], row[1].hex()) for row in rows}


def list_dismissed_admission_events(root_dir, participant_hex, team_name):
    return _list_admission_event_dispositions(
        root_dir,
        participant_hex,
        team_name,
        dispositions=("dismissed",),
    )


def list_notified_admission_events(root_dir, participant_hex, team_name):
    return _list_admission_event_dispositions(
        root_dir,
        participant_hex,
        team_name,
        dispositions=("notified",),
    )


def dismiss_admission_event(root_dir, participant_hex, team_name, event_type, artifact_id_hex):
    """Persist a local dismissal for one admission event."""
    db_path = _admission_event_store_path(root_dir, participant_hex, team_name)
    team_db_path = _team_db_path(root_dir, participant_hex, team_name)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        _ensure_admission_event_store(conn, team_db_path=team_db_path)
        conn.execute(
            """
            INSERT OR REPLACE INTO admission_event_disposition
            (event_type, artifact_id, disposition, updated_at)
            VALUES (?, ?, 'dismissed', ?)
            """,
            (event_type, bytes.fromhex(artifact_id_hex), _now_iso()),
        )
        conn.commit()


def mark_admission_event_notified(root_dir, participant_hex, team_name, event_type, artifact_id_hex):
    """Persist a local "notified" mark for one admission event."""
    db_path = _admission_event_store_path(root_dir, participant_hex, team_name)
    team_db_path = _team_db_path(root_dir, participant_hex, team_name)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        _ensure_admission_event_store(conn, team_db_path=team_db_path)
        conn.execute(
            """
            INSERT OR IGNORE INTO admission_event_disposition
            (event_type, artifact_id, disposition, updated_at)
            VALUES (?, ?, 'notified', ?)
            """,
            (event_type, bytes.fromhex(artifact_id_hex), _now_iso()),
        )
        conn.commit()


def _ensure_participant_app_disposition_store(conn) -> None:
    # V1 dispositions key by friendly name. This intentionally follows the
    # current branch-plan risk posture: duplicate-name/unification semantics are
    # deferred until app_unification exists.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS participant_app_sighting_disposition (
            app_name TEXT PRIMARY KEY,
            disposition TEXT NOT NULL CHECK(disposition IN ('dismissed')),
            updated_at TEXT NOT NULL
        )
        """
    )


def _ensure_team_app_disposition_store(conn) -> None:
    # V1 dispositions key by friendly name. This intentionally follows the
    # current branch-plan risk posture: duplicate-name/unification semantics are
    # deferred until app_unification exists.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS team_app_sighting_disposition (
            app_name TEXT PRIMARY KEY,
            disposition TEXT NOT NULL CHECK(disposition IN ('dismissed')),
            updated_at TEXT NOT NULL
        )
        """
    )


def dismiss_participant_app_sighting(root_dir, participant_hex, app_name):
    """Suppress participant-level prompts for an app on this device."""
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        _ensure_participant_app_disposition_store(conn)
        conn.execute(
            """
            INSERT OR REPLACE INTO participant_app_sighting_disposition
            (app_name, disposition, updated_at)
            VALUES (?, 'dismissed', ?)
            """,
            (app_name, _now_iso()),
        )
        conn.commit()


def dismiss_team_app_sighting(root_dir, participant_hex, team_name, app_name):
    """Suppress team-scoped prompts for an app on this device."""
    with attached_note_to_self_connection(root_dir, participant_hex) as nts:
        team_row = nts.execute(
            "SELECT 1 FROM team WHERE name = ?",
            (team_name,),
        ).fetchone()
    if team_row is None:
        raise ValueError(f"Team '{team_name}' not found in NoteToSelf")

    db_path = _admission_event_store_path(root_dir, participant_hex, team_name)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        _ensure_team_app_disposition_store(conn)
        conn.execute(
            """
            INSERT OR REPLACE INTO team_app_sighting_disposition
            (app_name, disposition, updated_at)
            VALUES (?, 'dismissed', ?)
            """,
            (app_name, _now_iso()),
        )
        conn.commit()


def _app_ids_by_name(conn, app_name):
    return [
        row[0]
        for row in conn.execute(
            "SELECT id FROM app WHERE name = ?",
            (app_name,),
        ).fetchall()
    ]


def _berth_count_for_app(conn, app_id, team_id=None):
    if team_id is None:
        return conn.execute(
            "SELECT COUNT(*) FROM team_app_berth WHERE app_id = ?",
            (app_id,),
        ).fetchone()[0]
    return conn.execute(
        "SELECT COUNT(*) FROM team_app_berth WHERE team_id = ? AND app_id = ?",
        (team_id, app_id),
    ).fetchone()[0]


def _current_sighting(reason, sighting, *, team_available=True):
    current = dict(sighting)
    current["stored_reason"] = sighting.get("reason")
    current["reason"] = reason
    current["team_available"] = team_available
    return current


def _conservative_sighting(sighting):
    current = dict(sighting)
    current["stored_reason"] = sighting.get("reason")
    current["team_available"] = False
    current["team_unavailable"] = True
    return current


def current_app_sighting_prompt(root_dir, participant_hex, sighting):
    """Return the current actionable prompt for a Hub sighting, or None.

    This intentionally mirrors small_sea_hub/backend.py::_resolve_berth. Keep
    the Manager/Hub parity micro test green when changing either predicate set.
    """
    root_dir = pathlib.Path(root_dir)
    app_name = sighting["app_name"]
    team_name = sighting.get("team_name")

    with attached_note_to_self_connection(root_dir, participant_hex) as nts:
        nts_team_id = nts.execute(
            "SELECT id FROM team WHERE name = ?",
            ("NoteToSelf",),
        ).fetchone()[0]
        team_id = None
        if team_name:
            team_row = nts.execute(
                "SELECT id FROM team WHERE name = ?",
                (team_name,),
            ).fetchone()
            if team_row is None:
                return _conservative_sighting(sighting)
            team_id = team_row[0]

        participant_app_ids = _app_ids_by_name(nts, app_name)
        if len(participant_app_ids) > 1:
            return _current_sighting("app_friendly_name_ambiguous", sighting)

        participant_berth_count = None
        if participant_app_ids:
            participant_berth_count = _berth_count_for_app(nts, participant_app_ids[0])

        if not team_name:
            if not participant_app_ids:
                return _current_sighting("app_unknown", sighting, team_available=False)
            berth_count = _berth_count_for_app(nts, participant_app_ids[0], nts_team_id)
            if berth_count == 0:
                return _current_sighting(
                    "participant_berth_missing",
                    sighting,
                    team_available=False,
                )
            if berth_count > 1:
                return _current_sighting(
                    "app_friendly_name_ambiguous",
                    sighting,
                    team_available=False,
                )
            return None

        if team_name == "NoteToSelf":
            if not participant_app_ids:
                return _current_sighting("app_unknown", sighting)
            berth_count = _berth_count_for_app(nts, participant_app_ids[0], team_id)
            if berth_count == 0:
                return _current_sighting("participant_berth_missing", sighting)
            if berth_count > 1:
                return _current_sighting("app_friendly_name_ambiguous", sighting)
            return None

        if not has_local_team_clone(root_dir, participant_hex, team_name):
            return _conservative_sighting(sighting)

    team_db_path = root_dir / "Participants" / participant_hex / team_name / "Sync" / "core.db"
    with sqlite3.connect(team_db_path) as team:
        team_app_ids = _app_ids_by_name(team, app_name)
        if len(team_app_ids) > 1:
            return _current_sighting("app_friendly_name_ambiguous", sighting)

        if not participant_app_ids and not team_app_ids:
            return _current_sighting("app_unknown", sighting)
        if not participant_app_ids:
            return _current_sighting("participant_berth_missing", sighting)
        if not team_app_ids:
            return _current_sighting("team_berth_missing", sighting)

        if participant_berth_count == 0:
            return _current_sighting("participant_berth_missing", sighting)
        if participant_berth_count > 1:
            return _current_sighting("app_friendly_name_ambiguous", sighting)

        team_berth_count = _berth_count_for_app(team, team_app_ids[0])
        if team_berth_count == 0:
            return _current_sighting("team_berth_missing", sighting)
        if team_berth_count > 1:
            return _current_sighting("app_friendly_name_ambiguous", sighting)

    return None


def app_sighting_dismissed(root_dir, participant_hex, sighting):
    """Return True if Manager should suppress this sighting on this device."""
    app_name = sighting["app_name"]
    team_name = sighting.get("team_name")
    with sqlite3.connect(device_local_db_path(root_dir, participant_hex)) as conn:
        _ensure_participant_app_disposition_store(conn)
        row = conn.execute(
            """
            SELECT 1 FROM participant_app_sighting_disposition
            WHERE app_name = ? AND disposition = 'dismissed'
            """,
            (app_name,),
        ).fetchone()
        if row is not None:
            return True

    if team_name:
        db_path = _admission_event_store_path(root_dir, participant_hex, team_name)
        # Unknown/not-yet-adopted teams do not have a local sidecar yet. Treat
        # them as not dismissed instead of creating a DB or hiding the prompt.
        if not db_path.exists():
            return False
        with sqlite3.connect(db_path) as conn:
            _ensure_team_app_disposition_store(conn)
            row = conn.execute(
                """
                SELECT 1 FROM team_app_sighting_disposition
                WHERE app_name = ? AND disposition = 'dismissed'
                """,
                (app_name,),
            ).fetchone()
            if row is not None:
                return True
    return False
