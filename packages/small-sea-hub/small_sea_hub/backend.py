# Top Matter

import contextlib
import hmac
import json
import logging
import os
import pathlib
import secrets
import sqlite3
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from typing import Optional, Tuple

import yaml

import plyer
from sqlalchemy import (Column, DateTime, Integer, LargeBinary, String,
                        create_engine, text)
from sqlalchemy.orm import Session, declarative_base

Base = declarative_base()

from botocore.exceptions import ClientError
from small_sea_hub.adapters import (SmallSeaDropboxAdapter,
                                    SmallSeaGDriveAdapter, SmallSeaGotifyAdapter,
                                    SmallSeaNtfyAdapter, SmallSeaS3Adapter,
                                    SmallSeaStorageAdapter)
from small_sea_hub.adapters.gdrive import generate_ids as generate_drive_ids
from small_sea_hub.adapters.base import timed_provider_call
from small_sea_hub.adapters.indexed import (INDEX_READ_HOSTS, IndexedStorageAdapter,
                                            IndexConflict, IndexProviderError, IndexReader,
                                            IndexTransportError, read_route_kind)
from small_sea_hub.adapters.oauth import (finish_dropbox_sign_in,
                                          finish_google_sign_in,
                                          is_token_expired,
                                          refresh_dropbox_token,
                                          refresh_google_token)
from small_sea_hub.cloud_errors import (
    never_applied,
    CloudAllocationConflictExn,
    CloudAnnouncementMissingExn,
    CloudBerthSourceAmbiguousExn,
    CloudBerthSourcePausedExn,
    CloudCredentialsMissingExn,
    CloudLocationMissingExn,
    CloudMaterializationFailedExn,
    CloudSetupIncompleteExn,
    CloudStorageRequiredExn,
    CloudUserActionRequiredExn,
    MaterializationOutcome,
    absent,
    provider_failure,
)
from small_sea_hub.crypto import (ExpectedPublisherUnavailableExn,
                                  OwnershipProjectionAbsentExn,
                                  UploadKeyUnavailableExn,
                                  decrypt_epoch_payload,
                                  encrypt_epoch_payload,
                                  open_upload,
                                  publication_context)
from cuttlefish import uploads
from small_sea_note_to_self import upload_keys
from small_sea_note_to_self.bootstrap_status import (
    IdentityBootstrapBlockedError,
    assert_identity_bootstrap_trusted,
    attempt_secret_hash,
    load_pending_identity_bootstrap,
)
from small_sea_note_to_self.berth_source import saved_route_for_candidate
from small_sea_note_to_self.db import attached_note_to_self_connection, device_local_db_path
from small_sea_manager.provisioning import (
    ensure_signing_is_set_up, get_current_team_device_key, get_uploader_owners,
    last_stored_core_file, list_teammates, needed_by_own_devices,
)
from small_sea_manager.upload_key_delivery import (
    HistoryForgotten, current_key, in_use_path, require_remembered, sign_in_use,
)
from cod_sync.work_context import (
    FRAMEWORK_PURPOSES, WorkContextError, context_from_commit_bytes, purpose_app,
)
from cod_sync.sshsig import sign_git_commit
from small_sea_note_to_self.ids import uuid7
from wrasse_trust.keys import key_id_from_public
from wrasse_trust.transport import (
    TeammateBerthStorageAnnouncement,
    key_certificate_from_team_db_record,
    select_effective_teammate_berth_storage,
    verify_teammate_berth_storage_announcement_signature,
)


#: S3 error codes that mean this exact key is not there, as opposed to a read
#: that failed for some other reason and leaves existence unknown.
_S3_ABSENT_CODES = ("NoSuchKey", "404", "NotFound")


def _classify_s3_download_error(code: str, detail: str):
    if code in _S3_ABSENT_CODES:
        return absent(detail)
    return provider_failure(detail)


#: A newly turned-on read URL can refuse reads with 401 for a while: in one
#: probe of Cloudflare's r2.dev (December 1), about a third of reads were
#: refused, at random, until 63 seconds after the domain was turned on.
#: Readers retry a 401 once a second for up to this long.
READ_URL_REFUSAL_RETRY_SECONDS = 90
_read_url_sleep = time.sleep
_read_url_now = time.monotonic


def _download_from_read_url(read_url: str, path: str, label: str):
    """Fetch one object anonymously from an announced HTTPS read URL."""
    import httpx
    from urllib.parse import quote

    if not read_url.startswith("https://"):
        return False, None, provider_failure(f"{label} failed: read URL is not HTTPS")
    # Encode the key as a path so characters like `#` and `?` stay part of it.
    url = f"{read_url.rstrip('/')}/{quote(path, safe='/')}"
    deadline = _read_url_now() + READ_URL_REFUSAL_RETRY_SECONDS
    while True:
        try:
            response = httpx.get(url, timeout=30)
        except httpx.HTTPError as exn:
            return False, None, provider_failure(f"{label} failed: {type(exn).__name__}")
        if response.status_code != 401 or _read_url_now() >= deadline:
            break
        _read_url_sleep(1)
    if response.status_code == 404:
        return False, None, absent(f"{label} failed: 404")
    if response.status_code != 200:
        return False, None, provider_failure(f"{label} failed: HTTP {response.status_code}")
    etag = (response.headers.get("etag") or "").strip('"')
    if not etag:
        return False, None, provider_failure(f"{label} failed: no ETag")
    return True, response.content, etag


class SmallSeaBackendExn(Exception):
    pass


class FutureHubDatabaseVersionError(SmallSeaBackendExn):
    def __init__(self, db_path, actual_version: int, supported_version: int):
        self.db_path = pathlib.Path(db_path)
        self.actual_version = actual_version
        self.supported_version = supported_version
        super().__init__(
            "Hub database "
            f"{self.db_path} has schema version {actual_version}, "
            f"but this Hub supports up to {supported_version}. "
            "Upgrade Small Sea before opening this database."
        )


class SmallSeaNotFoundExn(SmallSeaBackendExn):
    pass


class WrongPinExn(SmallSeaBackendExn):
    """The PIN isn't the one shown for this request, which is still waiting."""


class PinUsedUpExn(SmallSeaNotFoundExn):
    """This was the last wrong try that the request allows, so its PIN is no use."""


class TooManyWrongPinsExn(SmallSeaBackendExn):
    """Requests for this team and app have had so many wrong PINs that the Hub takes no more for a while."""


class PinExpiredExn(SmallSeaNotFoundExn):
    """The request for a session has expired, or was already confirmed, so its PIN is no use."""


class SmallSeaSessionNotFoundExn(SmallSeaNotFoundExn):
    """The bearer token names no session.

    Its own class because it is an authentication failure wherever it happens.
    Reporting it as a missing resource would let a client that reads 404 as
    "this object does not exist" mistake an expired session for empty storage.
    """


class SigningPurposeNotAllowedError(SmallSeaBackendExn):
    """The session's app cannot sign for the requested purpose."""


class NoteToSelfPlaintextWriteExn(SmallSeaBackendExn):
    """A passthrough session tried to write NoteToSelf bytes (#270).

    NoteToSelf reaches the provider only as ciphertext, so the Hub refuses the
    write before it touches storage.
    """


class SmallSeaAppBootstrapRequiredExn(SmallSeaBackendExn):
    def __init__(self, reason: str, app_name: str, team_name: str):
        self.reason = reason
        self.app_name = app_name
        self.team_name = team_name
        super().__init__(reason)


# Default stale window for Hub app-bootstrap sightings. Sightings whose
# last_seen_at is strictly older than (now - SIGHTING_STALE_WINDOW) are
# eligible for pruning by POST /sightings/prune-stale. The constructor
# accepts an override for tests.
SIGHTING_STALE_WINDOW = timedelta(days=30)

#: How a line that the Hub prints with a PIN starts, so a launcher can keep it out of logs.
PIN_LINE = "PIN:"
_CORE_APP_NAME = "SmallSeaCollectiveCore"
#: For anyone reading an ntfy topic on a phone; the message itself is for Hubs.
PUSH_TITLE = "A teammate has pushed new data"


def _format_sighting_timestamp(dt: datetime) -> str:
    """Canonical UTC ISO-8601 string for sighting timestamps.

    Always 6 fractional digits and a +00:00 offset so lexicographic SQL
    comparison matches chronological order. Naive datetimes are rejected so
    an injected test clock cannot silently bypass the canonical format.
    """
    if dt.tzinfo is None:
        raise ValueError("naive datetime not allowed for sighting timestamp")
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


# ---- SQLAlchemy models ----
# Hub-local session table


class SmallSeaSession(Base):
    __tablename__ = "session"

    id = Column(LargeBinary, primary_key=True)
    token = Column(LargeBinary, nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    duration_sec = Column(Integer)
    participant_id = Column(LargeBinary, nullable=False)
    team_id = Column(LargeBinary, nullable=False)
    team_name = Column(String, nullable=False)
    app_id = Column(LargeBinary, nullable=False)
    app_name = Column(String, nullable=False)
    berth_id = Column(LargeBinary, nullable=False)
    mode = Column(String, nullable=False)
    client = Column(String, nullable=False)

    def __repr__(self):
        return f"<Session(id='{self.id.hex()}', token='{self.token.hex()}')>"


class PendingSession(Base):
    __tablename__ = "pending_session"

    id = Column(LargeBinary, primary_key=True)
    participant_hex = Column(String, nullable=False)
    team_name = Column(String, nullable=False)
    app_name = Column(String, nullable=False)
    client_name = Column(String, nullable=False)
    mode = Column(String, nullable=False)
    pin = Column(String, nullable=False)
    created_at = Column(String, nullable=False)
    expires_at = Column(String, nullable=False)


class BootstrapSession(Base):
    __tablename__ = "bootstrap_session"

    id = Column(LargeBinary, primary_key=True)
    token = Column(LargeBinary, nullable=False)
    protocol = Column(String, nullable=True)
    url = Column(String, nullable=True)
    bucket = Column(String, nullable=True)
    participant_hex = Column(String, nullable=True)
    attempt_secret_hash = Column(LargeBinary, nullable=True)
    created_at = Column(String, nullable=False)
    expires_at = Column(String, nullable=False)


class GrantedApp(Base):
    __tablename__ = "granted_app"

    participant_id = Column(LargeBinary, primary_key=True)
    team_name = Column(String, primary_key=True)
    app_name = Column(String, primary_key=True)
    first_granted_at = Column(String, nullable=False)


@dataclass
class CloudStorageRecord:
    id: bytes
    protocol: str
    url: str
    access_key: str | None
    secret_key: str | None
    client_id: str | None
    client_secret: str | None
    refresh_token: str | None
    access_token: str | None
    token_expiry: str | None
    path_metadata: str | None


@dataclass
class BerthCloudRecord:
    allocation_id: bytes
    berth_id: bytes
    location: str
    cloud_storage_id: bytes
    protocol: str
    url: str
    access_key: str | None
    secret_key: str | None
    client_id: str | None
    client_secret: str | None
    refresh_token: str | None
    access_token: str | None
    token_expiry: str | None
    path_metadata: str | None
    read_url: str | None = None
    index_file_id: str | None = None


@dataclass
class NotificationServiceRecord:
    id: bytes
    protocol: str
    url: str
    access_key: str | None
    access_token: str | None


#: A person who mistypes gets a few tries. A program that guesses gets few
#: enough, out of 1,000 PINs, that the person sees many requests first.
WRONG_TRIES_PER_PIN = 5
WRONG_TRIES_PER_BERTH = 15
WRONG_TRIES_WINDOW = timedelta(minutes=10)


class SmallSeaBackend:
    """
    Hub backend — session management, cloud storage, sync.

    Participant/user/team provisioning has moved to the
    small-sea-manager package (provisioning.py).
    """

    hub_schema_version: int = 56

    def __init__(self, root_dir, auto_approve_sessions: bool = False,
                 sandbox_mode: bool = False, print_pins: bool = False, log_level: str = "INFO",
                 sighting_stale_window: Optional[timedelta] = None,
                 now_fn=None):
        self.root_dir = pathlib.Path(root_dir)
        self.auto_approve_sessions = auto_approve_sessions
        self.sandbox_mode = sandbox_mode
        self.print_pins = print_pins
        self._sighting_stale_window = (
            sighting_stale_window
            if sighting_stale_window is not None
            else SIGHTING_STALE_WINDOW
        )
        self._now_fn = now_fn if now_fn is not None else (
            lambda: datetime.now(timezone.utc)
        )
        os.makedirs(self.root_dir, exist_ok=True)
        self.path_local_db = self.root_dir / "small_sea_collective_local.db"
        os.makedirs(self.root_dir / "Logging", exist_ok=True)
        log_path = self.root_dir / "Logging" / "small_sea_hub.log"
        console_level = getattr(logging, log_level.upper(), logging.INFO)
        self.logger = setup_logging(log_file=log_path, console_level=console_level)
        self._initialize_small_sea_db()
        #: Wrong PINs, in memory because only the person restarts the Hub:
        #: how many for each waiting request, and when for each berth.
        self._wrong_tries: dict[bytes, int] = {}
        self._wrong_pins: dict[bytes, list[datetime]] = {}
        # After a restart the app must verify again before asking for acceptance.
        self.pending_commits: dict[bytes, set[str]] = {}
        #: Commits whose signature checked out: commit ID → (key fingerprint,
        #: signed context, or None if malformed). A commit ID fixes both, so
        #: they never go stale. Whether that key has authority can change, so
        #: it is not kept here.
        self.signed_commits: dict[str, tuple] = {}
        #: Push messages ntfy has yet to accept, for the server to retry:
        #: (server, topic) → (adapter, message). A later push replaces an earlier one.
        self.unsent_pushes: dict[tuple[str, str], tuple] = {}
        #: Berths whose push count this Hub has yet to raise after an upload, for
        #: the server to retry: (participant, berth) → (session, its token).
        self.unraised_counts: dict[tuple[bytes, bytes], tuple] = {}
        #: The last answer keep_open worked out for each session's berth, and the
        #: state of the files it came from.
        self._keep_open: dict[tuple, tuple] = {}
        self._owners_of_keys: dict[tuple, tuple] = {}
        #: For each (participant, team name), the key that our note in storage names
        #: and when we last looked.
        self._keys_noted: dict[tuple, tuple] = {}
        #: The last index this Hub read for each indexed berth it writes,
        #: keyed by allocation, account and location, so a replaced
        #: allocation never sees the old one's entries.
        self._owner_index_caches: dict[tuple, dict] = {}
        #: Allocations whose storage this process has set up, so that ordinary
        #: reads and writes needn't ask the provider to do it again.
        self._materialized: set[tuple] = set()
        #: One reader per teammate index URL; a new route starts empty.
        self._index_readers: dict[str, IndexReader] = {}

    def _now(self) -> datetime:
        return self._now_fn()

    def _initialize_small_sea_db(self):
        try:
            conn = None
            conn = sqlite3.connect(self.path_local_db)
            cursor = conn.cursor()
            self._initialize_small_sea_schema(cursor)
            conn.commit()

        except sqlite3.Error as e:
            print(f"SQLite error occurred: '{e}'")

        finally:
            if conn is not None:
                conn.close()

    def _initialize_small_sea_schema(self, cursor):
        cursor.execute("PRAGMA user_version")
        user_version = cursor.fetchone()[0]

        if user_version == SmallSeaBackend.hub_schema_version:
            print("SmallSea local DB already initialized")
            return

        if user_version != 0 and user_version < SmallSeaBackend.hub_schema_version:
            if user_version <= 44:
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS pending_session (
                        id BLOB PRIMARY KEY,
                        participant_hex TEXT NOT NULL,
                        team_name TEXT NOT NULL,
                        app_name TEXT NOT NULL,
                        client_name TEXT NOT NULL,
                        pin TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        expires_at TEXT NOT NULL
                    )
                """)
                user_version = 45
                print("Hub DB migrated to v45.")

            if user_version == 45:
                cursor.execute(
                    "ALTER TABLE session ADD COLUMN team_name TEXT NOT NULL DEFAULT ''"
                )
                cursor.execute(
                    "ALTER TABLE session ADD COLUMN app_name TEXT NOT NULL DEFAULT ''"
                )
                user_version = 46
                print("Hub DB migrated to v46.")

            if user_version == 46:
                # team_signing_key table added to NoteToSelf schema;
                # Hub doesn't read it, just needs to accept the version bump.
                user_version = 47
                print("Hub DB migrated to v47.")

            if user_version == 47:
                cursor.execute(
                    "ALTER TABLE session ADD COLUMN mode TEXT NOT NULL DEFAULT 'passthrough'"
                )
                user_version = 48
                print("Hub DB migrated to v48.")

            if user_version == 48:
                cursor.execute(
                    "ALTER TABLE pending_session ADD COLUMN mode TEXT NOT NULL DEFAULT 'encrypted'"
                )
                user_version = 49
                print("Hub DB migrated to v49.")

            if user_version == 49:
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS bootstrap_session (
                        id BLOB PRIMARY KEY,
                        token BLOB NOT NULL,
                        protocol TEXT NOT NULL,
                        url TEXT NOT NULL,
                        bucket TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        expires_at TEXT NOT NULL
                    )
                """)
                user_version = 50
                print("Hub DB migrated to v50.")

            if user_version == 50:
                self._create_unknown_app_sighting_table(cursor)
                user_version = 51
                print("Hub DB migrated to v51.")

            if user_version == 51:
                self._create_granted_app_table(cursor)
                user_version = 52
                print("Hub DB migrated to v52.")

            if user_version == 52:
                for column in (
                    "participant_hex TEXT",
                    "note_to_self_team_id BLOB",
                    "note_to_self_berth_id BLOB",
                ):
                    cursor.execute(f"ALTER TABLE bootstrap_session ADD COLUMN {column}")
                user_version = 53
                print("Hub DB migrated to v53.")

            if user_version == 53:
                # Bootstrap sessions last minutes, so replace the table
                # rather than migrate its rows.
                cursor.execute("DROP TABLE bootstrap_session")
                schema = (
                    pathlib.Path(__file__).parent / "sql" / "hub_local_schema.sql"
                ).read_text()
                start = schema.index("CREATE TABLE IF NOT EXISTS bootstrap_session (")
                cursor.execute(schema[start:schema.index(";", start) + 1])
                user_version = 54
                print("Hub DB migrated to v54.")

            if user_version == 54:
                # As for v54: replace the table of minutes-long sessions.
                cursor.execute("DROP TABLE bootstrap_session")
                schema = (
                    pathlib.Path(__file__).parent / "sql" / "hub_local_schema.sql"
                ).read_text()
                start = schema.index("CREATE TABLE IF NOT EXISTS bootstrap_session (")
                cursor.execute(schema[start:schema.index(";", start) + 1])
                user_version = 55
                print("Hub DB migrated to v55.")

            if user_version == 55:
                schema = (
                    pathlib.Path(__file__).parent / "sql" / "hub_local_schema.sql"
                ).read_text()
                start = schema.index("CREATE TABLE IF NOT EXISTS known_commit (")
                cursor.execute(schema[start:schema.index(";", start) + 1])
                user_version = 56
                print("Hub DB migrated to v56.")

            cursor.execute(
                f"PRAGMA user_version = {SmallSeaBackend.hub_schema_version}"
            )
            return

        if user_version > SmallSeaBackend.hub_schema_version:
            raise FutureHubDatabaseVersionError(
                self.path_local_db,
                user_version,
                SmallSeaBackend.hub_schema_version,
            )

        schema_path = pathlib.Path(__file__).parent
        schema_path = schema_path / "sql" / "hub_local_schema.sql"

        with open(schema_path, "r") as f:
            schema_script = f.read()
        cursor.executescript(schema_script)

        cursor.execute(f"PRAGMA user_version = {SmallSeaBackend.hub_schema_version}")
        print("Hub DB schema initialized successfully.")

    # ---- Session management ----

    @staticmethod
    def _create_unknown_app_sighting_table(cursor):
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS unknown_app_sighting (
                participant_hex TEXT NOT NULL,
                app_name TEXT NOT NULL,
                team_name TEXT NOT NULL,
                client_name TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                seen_count INTEGER NOT NULL,
                reason TEXT NOT NULL,
                UNIQUE(participant_hex, app_name, team_name, client_name)
            )
        """)

    @staticmethod
    def _create_granted_app_table(cursor):
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS granted_app (
                participant_id BLOB NOT NULL,
                team_name TEXT NOT NULL,
                app_name TEXT NOT NULL,
                first_granted_at TEXT NOT NULL,
                PRIMARY KEY(participant_id, team_name, app_name)
            )
        """)

    def _find_participant(self, nickname):
        """Return the participant directories matching nickname.

        Accepts either a human-readable nickname ("Alice") or the participant's
        hex directory name. Matching by directory name is an exact match and
        skips the DB query, so callers that have the hex (e.g. TeamManager) do
        not need to know the human-readable name.
        """
        matching = []
        participants_dir = self.root_dir / "Participants"
        for d in participants_dir.iterdir():
            if not d.is_dir():
                continue
            # Direct match by participant directory name (hex ID).
            if d.name == nickname:
                matching.append(d)
                continue
            try:
                assert_identity_bootstrap_trusted(self.root_dir, d.name)
            except IdentityBootstrapBlockedError:
                continue
            conn = sqlite3.connect(str(d / "NoteToSelf" / "Sync" / "core.db"))
            try:
                row = conn.execute(
                    "SELECT 1 FROM nickname WHERE name = ?", (nickname,)
                ).fetchone()
            finally:
                conn.close()
            if row is not None:
                matching.append(d)
        return matching

    def _resolve_berth(self, participant_dir, team_name, app_name):
        """Return (team_id, app_id, berth_id) as bytes.

        The team row is always read from the participant's NoteToSelf DB.
        For NoteToSelf, app and berth are also in that DB.
        For all other teams, app and berth are in the team DB at
        Participants/{hex}/{team_name}/Sync/core.db.

        Uses raw SQL for the app/berth lookup to stay compatible with both
        the NoteToSelf schema (team_app_berth has team_id) and the team DB
        schema (team_app_berth intentionally omits team_id).
        """
        assert_identity_bootstrap_trusted(self.root_dir, participant_dir.name)
        note_to_self_db = str(participant_dir / "NoteToSelf" / "Sync" / "core.db")
        conn = sqlite3.connect(note_to_self_db)
        try:
            row = conn.execute(
                "SELECT id FROM team WHERE name = ?", (team_name,)
            ).fetchone()
        finally:
            conn.close()

        if row is None:
            raise SmallSeaNotFoundExn(f"Team '{team_name}' not found")
        team_id = row[0]

        participant_app_rows = self._app_rows_for_name(note_to_self_db, app_name)
        if len(participant_app_rows) > 1:
            raise SmallSeaAppBootstrapRequiredExn(
                "app_friendly_name_ambiguous", app_name, team_name
            )

        if team_name == "NoteToSelf":
            if not participant_app_rows:
                raise SmallSeaAppBootstrapRequiredExn(
                    "app_unknown", app_name, team_name
                )
            app_id = participant_app_rows[0]
            berth_id = self._single_berth_id_for_app(
                note_to_self_db, app_id, app_name, team_name, team_id=team_id
            )
            return team_id, app_id, berth_id

        berth_db = str(participant_dir / team_name / "Sync" / "core.db")
        team_app_rows = self._app_rows_for_name(berth_db, app_name)
        if len(team_app_rows) > 1:
            raise SmallSeaAppBootstrapRequiredExn(
                "app_friendly_name_ambiguous", app_name, team_name
            )

        if not participant_app_rows and not team_app_rows:
            raise SmallSeaAppBootstrapRequiredExn("app_unknown", app_name, team_name)

        if not participant_app_rows:
            raise SmallSeaAppBootstrapRequiredExn(
                "participant_berth_missing", app_name, team_name
            )

        if not team_app_rows:
            raise SmallSeaAppBootstrapRequiredExn(
                "team_berth_missing", app_name, team_name
            )

        try:
            self._single_berth_id_for_app(
                note_to_self_db,
                participant_app_rows[0],
                app_name,
                team_name,
            )
        except SmallSeaNotFoundExn:
            raise SmallSeaAppBootstrapRequiredExn(
                "participant_berth_missing", app_name, team_name
            )

        app_id = team_app_rows[0]
        berth_id = self._single_berth_id_for_app(berth_db, app_id, app_name, team_name)

        return team_id, app_id, berth_id

    @staticmethod
    def _app_rows_for_name(db_path, app_name):
        conn = sqlite3.connect(db_path)
        try:
            rows = conn.execute(
                "SELECT id FROM app WHERE name = ?",
                (app_name,),
            ).fetchall()
        finally:
            conn.close()
        return [row[0] for row in rows]

    @staticmethod
    def _single_berth_id_for_app(db_path, app_id, app_name, team_name, team_id=None):
        conn = sqlite3.connect(db_path)
        try:
            if team_id is None:
                rows = conn.execute(
                    "SELECT id FROM team_app_berth WHERE app_id = ?",
                    (app_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id FROM team_app_berth WHERE app_id = ? AND team_id = ?",
                    (app_id, team_id),
                ).fetchall()
        finally:
            conn.close()

        if not rows:
            raise SmallSeaNotFoundExn(
                f"No berth for app '{app_name}' in team '{team_name}'"
            )
        if len(rows) > 1:
            raise SmallSeaAppBootstrapRequiredExn(
                "app_friendly_name_ambiguous", app_name, team_name
            )
        return rows[0][0]

    def record_unknown_app_sighting(
        self, participant_hex, app_name, team_name, client_name, reason
    ):
        now = _format_sighting_timestamp(self._now())
        conn = sqlite3.connect(self.path_local_db)
        try:
            conn.execute(
                """
                INSERT INTO unknown_app_sighting (
                    participant_hex,
                    app_name,
                    team_name,
                    client_name,
                    first_seen_at,
                    last_seen_at,
                    seen_count,
                    reason
                )
                VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(participant_hex, app_name, team_name, client_name)
                DO UPDATE SET
                    last_seen_at = excluded.last_seen_at,
                    seen_count = seen_count + 1,
                    reason = excluded.reason
                """,
                (
                    participant_hex,
                    app_name,
                    team_name,
                    client_name,
                    now,
                    now,
                    reason,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def list_unknown_app_sightings(self, participant_hex=None):
        conn = sqlite3.connect(self.path_local_db)
        conn.row_factory = sqlite3.Row
        try:
            where_clause = ""
            params = ()
            if participant_hex is not None:
                where_clause = "WHERE participant_hex = ?"
                params = (participant_hex,)
            rows = conn.execute(
                f"""
                SELECT
                    participant_hex,
                    app_name,
                    team_name,
                    client_name,
                    first_seen_at,
                    last_seen_at,
                    seen_count,
                    reason
                FROM unknown_app_sighting
                {where_clause}
                ORDER BY last_seen_at DESC, first_seen_at DESC
                """,
                params,
            ).fetchall()
        finally:
            conn.close()
        return [dict(row) for row in rows]

    def delete_unknown_app_sighting(
        self,
        participant_hex,
        app_name,
        team_name,
        client_name,
        last_seen_at,
    ) -> int:
        """Delete a single sighting if its stored last_seen_at still matches.

        Returns the number of rows deleted (0 or 1). Idempotent: a missing row
        or a row whose last_seen_at has been bumped by a concurrent retry
        returns 0 rather than raising. Empty strings are literal values; there
        is no wildcard delete.
        """
        conn = sqlite3.connect(self.path_local_db)
        try:
            cursor = conn.execute(
                """
                DELETE FROM unknown_app_sighting
                WHERE participant_hex = ? AND app_name = ?
                  AND team_name = ? AND client_name = ?
                  AND last_seen_at = ?
                """,
                (
                    participant_hex,
                    app_name,
                    team_name,
                    client_name,
                    last_seen_at,
                ),
            )
            conn.commit()
            return cursor.rowcount
        finally:
            conn.close()

    def prune_stale_unknown_app_sightings(self, participant_hex) -> int:
        """Delete the participant's sightings whose last_seen_at is strictly
        older than (now - sighting_stale_window).

        Rows whose last_seen_at equals the cutoff survive until a later prune
        pass. Returns the number of pruned rows.
        """
        cutoff = _format_sighting_timestamp(
            self._now() - self._sighting_stale_window
        )
        conn = sqlite3.connect(self.path_local_db)
        try:
            cursor = conn.execute(
                """
                DELETE FROM unknown_app_sighting
                WHERE participant_hex = ? AND last_seen_at < ?
                """,
                (participant_hex, cutoff),
            )
            conn.commit()
            return cursor.rowcount
        finally:
            conn.close()

    @staticmethod
    def _normalize_mode(mode: Optional[str]) -> str:
        if mode is None:
            return "encrypted"
        if mode not in ("encrypted", "passthrough"):
            raise SmallSeaBackendExn(f"Unknown session mode: {mode}")
        return mode

    @staticmethod
    def _mode_warning_marker(mode: str) -> str:
        return "[unsafe] " if mode == "passthrough" else ""

    def request_session(self, nickname, app, team, client, mode: Optional[str] = None, *, notify: bool = True):
        """Step 1 of session approval: generate PIN, write pending row, send OS notification.

        Returns (pending_id_hex, pin). The PIN must not reach the requester,
        except from a Hub started for tests: it arrives via OS notification.
        Raises TooManyWrongPinsExn after too many wrong PINs for this berth.
        """
        matching = self._find_participant(nickname)
        if not matching:
            raise SmallSeaNotFoundExn()
        mode = self._normalize_mode(mode)

        participant_dir = matching[0]
        participant_hex = participant_dir.absolute().name
        try:
            _, _, berth_id = self._resolve_berth(participant_dir, team, app)
        except SmallSeaAppBootstrapRequiredExn as exc:
            self.record_unknown_app_sighting(
                participant_hex, app, team, client, exc.reason
            )
            raise
        self._refuse_after_too_many_wrong_pins(berth_id)

        pin = str(secrets.randbelow(1000)).zfill(3)

        if notify and not (self.auto_approve_sessions or self.returns_pin_to(client)):
            self._send_os_notification(client, pin, team, app, mode)

        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(minutes=5)
        pending_id = uuid7()

        engine_local = create_engine(f"sqlite:///{self.path_local_db}")
        with Session(engine_local) as sess:
            pending = PendingSession(
                id=pending_id,
                participant_hex=participant_hex,
                team_name=team,
                app_name=app,
                client_name=client,
                mode=mode,
                pin=pin,
                created_at=now.isoformat(),
                expires_at=expires_at.isoformat(),
            )
            sess.add(pending)
            sess.commit()

        return pending_id.hex(), pin

    def returns_pin_to(self, client: str) -> bool:
        """Whether a client gets its PIN in the reply, with no notification.

        Any program can call itself "Smoke Tests", so the name counts only
        where whoever started the Hub chose sandbox mode.
        """
        return self.sandbox_mode and client == "Smoke Tests"

    def _refuse_after_too_many_wrong_pins(self, berth_id: bytes) -> None:
        recent = [at for at in self._wrong_pins.get(berth_id, ()) if self._now() - at < WRONG_TRIES_WINDOW]
        self._wrong_pins[berth_id] = recent
        if len(recent) >= WRONG_TRIES_PER_BERTH:
            raise TooManyWrongPinsExn("Too many wrong PINs for this team and app")

    def confirm_session(self, pending_id_hex, pin) -> bytes:
        """Step 2 of session approval: validate PIN and TTL, create real session.

        Returns the session token (bytes) on success.
        Raises WrongPinExn, PinUsedUpExn, PinExpiredExn or TooManyWrongPinsExn
        if the PIN is refused.
        """
        pending_id = bytes.fromhex(pending_id_hex)
        engine_local = create_engine(f"sqlite:///{self.path_local_db}")

        with Session(engine_local) as sess:
            pending = (
                sess.query(PendingSession)
                .filter(PendingSession.id == pending_id)
                .first()
            )
            if pending is None:
                raise PinExpiredExn("No pending session found")

            now = datetime.now(timezone.utc)
            expires_at = datetime.fromisoformat(pending.expires_at)
            if now > expires_at:
                sess.delete(pending)
                sess.commit()
                self._wrong_tries.pop(pending_id, None)
                raise PinExpiredExn("PIN expired")

            participant_dir = (
                self.root_dir / "Participants" / pending.participant_hex
            )
            team_id, app_id, berth_id = self._resolve_berth(
                participant_dir, pending.team_name, pending.app_name
            )

            # Counted for the berth too, and checked before the PIN, so that
            # many requests at once don't get a program more guesses.
            self._refuse_after_too_many_wrong_pins(berth_id)
            if pending.pin != pin:
                self._wrong_pins[berth_id].append(self._now())
                tries = self._wrong_tries[pending_id] = self._wrong_tries.get(pending_id, 0) + 1
                if tries < WRONG_TRIES_PER_PIN:
                    raise WrongPinExn("Invalid PIN")
                sess.delete(pending)
                sess.commit()
                del self._wrong_tries[pending_id]
                raise PinUsedUpExn("Too many wrong tries for this PIN")
            self._wrong_tries.pop(pending_id, None)

            token = secrets.token_bytes(32)
            ss_session = SmallSeaSession(
                id=uuid7(),
                token=token,
                duration_sec=None,
                participant_id=bytes.fromhex(pending.participant_hex),
                team_id=team_id,
                team_name=pending.team_name,
                app_id=app_id,
                app_name=pending.app_name,
                berth_id=berth_id,
                mode=pending.mode,
                client=pending.client_name,
            )
            sess.add(ss_session)
            sess.execute(
                text("""
                    INSERT OR IGNORE INTO granted_app
                    (participant_id, team_name, app_name, first_granted_at)
                    VALUES (:participant_id, :team_name, :app_name, :first_granted_at)
                """),
                {
                    "participant_id": ss_session.participant_id,
                    "team_name": ss_session.team_name,
                    "app_name": ss_session.app_name,
                    "first_granted_at": now.isoformat(),
                },
            )
            sess.delete(pending)
            sess.commit()

        return token

    def _send_os_notification(
        self, client: str, pin: str, team: str, app: str, mode: str
    ) -> None:
        """Fire an OS notification carrying the session PIN.

        Tries plyer first (cross-platform), then osascript (macOS fallback).
        Logs a warning if both fail.

        A desktop can also drop a notification without telling us, so with
        print_pins the Hub prints the PIN too, and never logs it.

        The PIN must travel out-of-band from the requesting client. This method
        must never return or log the PIN in a way that the requesting process
        could intercept.
        """
        title = "Small Sea Access Request"
        marker = self._mode_warning_marker(mode)
        message = f'PIN: {pin} — {marker}"{client}" requesting access to {team} → {app}'
        if self.print_pins:
            line = f'{PIN_LINE} {pin}  {marker}"{client}" requesting access to {team} → {app}'
            print(" ".join(line.split()), flush=True)  # a client may put line breaks in its name
        try:
            plyer.notification.notify(
                title=title,
                message=message,
                app_name="Small Sea Hub",
                timeout=10,
            )
            return
        except Exception:
            pass
        # plyer failed (common on macOS when the process lacks notification
        # permission). Try osascript directly.
        try:
            import subprocess as _sp
            _msg = (
                f'PIN: {pin} — {marker}\\"{client}\\" requesting access to {team} → {app}'
            )
            _sp.run(
                ["osascript", "-e",
                 f'display notification "{_msg}" with title "{title}"'],
                check=True, timeout=3,
            )
            return
        except Exception:
            pass
        if self.print_pins:
            self.logger.warning("OS notification failed for '%s' session request", client)
            return
        self.logger.warning(
            "OS notification failed — PIN for '%s' session request: %s", client, pin
        )

    def resend_notification(self, pending_id_hex: str) -> None:
        """Re-fire the OS notification for a pending session request.

        Safe to expose over unauthenticated HTTP because the PIN is never
        returned in the response — it only travels via the OS notification.
        The worst a caller can do is annoy the user with repeat notifications.

        Raises SmallSeaNotFoundExn if the pending session does not exist or
        has already expired.
        """
        pending_id = bytes.fromhex(pending_id_hex)
        engine_local = create_engine(f"sqlite:///{self.path_local_db}")
        with Session(engine_local) as sess:
            pending = (
                sess.query(PendingSession)
                .filter(PendingSession.id == pending_id)
                .first()
            )
            if pending is None:
                raise SmallSeaNotFoundExn("No pending session found")
            now = datetime.now(timezone.utc)
            if now > datetime.fromisoformat(pending.expires_at):
                sess.delete(pending)
                sess.commit()
                raise SmallSeaNotFoundExn("Pending session has expired")
            self._send_os_notification(
                pending.client_name,
                pending.pin,
                pending.team_name,
                pending.app_name,
                pending.mode,
            )

    def list_pending_sessions_safe(self) -> list[dict]:
        """Return pending sessions WITHOUT PINs, for the Hub status UI.

        Safe to expose over unauthenticated HTTP. The PIN field is intentionally
        absent — it must only travel via OS notification, never via HTTP response.
        Team and app names are also excluded: they are private to participants
        and must not be readable by any process that can reach localhost.
        """
        engine_local = create_engine(f"sqlite:///{self.path_local_db}")
        with Session(engine_local) as sess:
            rows = sess.query(PendingSession).all()
            return [
                {
                    "pending_id": r.id.hex(),
                    "client_name": r.client_name,
                    "mode": r.mode,
                    "mode_warning": self._mode_warning_marker(r.mode).strip(),
                    "expires_at": r.expires_at,
                }
                for r in rows
            ]

    def count_active_sessions(self) -> int:
        """Return the number of currently active (confirmed) sessions."""
        engine_local = create_engine(f"sqlite:///{self.path_local_db}")
        with Session(engine_local) as sess:
            return sess.query(SmallSeaSession).count()

    def list_pending_sessions(self) -> list[dict]:
        """Return all pending sessions with their PINs.

        Only for sandbox use. Do not expose in production — pins are secrets.
        """
        engine_local = create_engine(f"sqlite:///{self.path_local_db}")
        with Session(engine_local) as sess:
            rows = sess.query(PendingSession).all()
            return [
                {
                    "pending_id": r.id.hex(),
                    "participant_hex": r.participant_hex,
                    "team_name": r.team_name,
                    "app_name": r.app_name,
                    "client_name": r.client_name,
                    "mode": r.mode,
                    "mode_warning": self._mode_warning_marker(r.mode).strip(),
                    "pin": r.pin,
                    "expires_at": r.expires_at,
                }
                for r in rows
            ]

    def list_confirmed_sessions(self, participant_id: bytes) -> list[dict]:
        """List this participant's confirmed sessions, without tokens.

        The id field lets a caller name one session to delete; it never
        reveals the token, so returning this list cannot let anyone use a
        session.
        """
        engine_local = create_engine(f"sqlite:///{self.path_local_db}")
        with Session(engine_local) as sess:
            rows = (
                sess.query(SmallSeaSession)
                .filter(SmallSeaSession.participant_id == participant_id)
                .all()
            )
            return [
                {
                    "id": r.id.hex(),
                    "team_name": r.team_name,
                    "app_name": r.app_name,
                    "client": r.client,
                    "mode": r.mode,
                    "created_at": r.created_at.isoformat(),
                    "duration_sec": r.duration_sec,
                }
                for r in rows
            ]

    def list_granted_apps(self, participant_id: bytes) -> list[dict]:
        """List app names this participant has ever received a session for."""
        engine_local = create_engine(f"sqlite:///{self.path_local_db}")
        with Session(engine_local) as sess:
            rows = (
                sess.query(GrantedApp)
                .filter(GrantedApp.participant_id == participant_id)
                .order_by(GrantedApp.team_name, GrantedApp.app_name)
                .all()
            )
            return [
                {
                    "team_name": row.team_name,
                    "app_name": row.app_name,
                    "first_granted_at": row.first_granted_at,
                }
                for row in rows
            ]

    def delete_confirmed_session(self, participant_id: bytes, session_id_hex: str) -> bool:
        """Delete a confirmed session belonging to this participant.

        Returns True if a session was deleted, False if the id names no
        session belonging to this participant (whether the id is unknown or
        belongs to someone else).
        """
        try:
            session_id = bytes.fromhex(session_id_hex)
        except ValueError:
            return False
        engine_local = create_engine(f"sqlite:///{self.path_local_db}")
        with Session(engine_local) as sess:
            row = (
                sess.query(SmallSeaSession)
                .filter(
                    SmallSeaSession.id == session_id,
                    SmallSeaSession.participant_id == participant_id,
                )
                .first()
            )
            if row is None:
                return False
            sess.delete(row)
            sess.commit()
            return True

    def open_session(
        self, nickname, app, team, client, mode: Optional[str] = None
    ) -> bytes:
        """Smoke-test shortcut: request + auto-confirm in one call.

        Only for use with client='Smoke Tests', and never over HTTP. Real
        clients use the request_session / confirm_session two-step flow.
        """
        assert client == "Smoke Tests", "open_session is only for smoke tests"
        pending_id_hex, pin = self.request_session(nickname, app, team, client, mode=mode, notify=False)
        return self.confirm_session(pending_id_hex, pin)

    def _lookup_session(self, session_hex):
        try:
            session_token = bytes.fromhex(session_hex)
        except ValueError as exc:
            raise SmallSeaSessionNotFoundExn("Session not found") from exc
        engine_local = create_engine(f"sqlite:///{self.path_local_db}")
        with Session(engine_local) as session:
            ss_session = (
                session.query(SmallSeaSession)
                .filter(SmallSeaSession.token == session_token)
                .first()
            )
        if ss_session is None:
            raise SmallSeaSessionNotFoundExn(f"Session not found: {session_hex[:8]}")
        if ss_session.duration_sec is not None:
            created_at = ss_session.created_at
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            if created_at + timedelta(seconds=ss_session.duration_sec) < datetime.now(timezone.utc):
                raise SmallSeaSessionNotFoundExn(f"Session not found: {session_hex[:8]}")
        assert_identity_bootstrap_trusted(self.root_dir, ss_session.participant_id.hex())
        ss_session.participant_path = (
            self.root_dir / "Participants" / ss_session.participant_id.hex()
        )
        return ss_session

    def signing_key(self, session_hex):
        ss_session = self._lookup_session(session_hex)
        private_bytes = ensure_signing_is_set_up(
            self.root_dir, ss_session.participant_id.hex(), ss_session.team_name,
            ss_session.berth_id,
        )
        return private_bytes

    def sign_commit(self, session_hex, purpose, payload):
        ss_session = self._lookup_session(session_hex)
        if not self.session_allows_purpose(ss_session, purpose):
            raise SigningPurposeNotAllowedError("purpose_not_allowed")
        context = context_from_commit_bytes(payload, unsigned=True)
        if (context.origin != "commit" or context.team_id != ss_session.team_id.hex()
                or context.berth_id != ss_session.berth_id.hex() or context.purpose != purpose):
            raise WorkContextError("work context does not match session")
        return sign_git_commit(payload, self.signing_key(session_hex))

    # ---- Commits this device knows ----
    # If a teammate is later removed, these are the commits of theirs that need
    # no decision: the Hub judged each one authorized while they were on the
    # team, or its user accepted it since.

    def remember_commits(self, ss_session, commit_ids):
        conn = sqlite3.connect(self.path_local_db)
        try:
            with conn:
                conn.executemany(
                    "INSERT OR IGNORE INTO known_commit (participant_id, berth_id, commit_id) "
                    "VALUES (?, ?, ?)",
                    [(ss_session.participant_id, ss_session.berth_id, c) for c in commit_ids],
                )
        finally:
            conn.close()

    def knows_commit(self, ss_session, commit_id):
        conn = sqlite3.connect(self.path_local_db)
        try:
            return conn.execute(
                "SELECT 1 FROM known_commit "
                "WHERE participant_id = ? AND berth_id = ? AND commit_id = ?",
                (ss_session.participant_id, ss_session.berth_id, commit_id),
            ).fetchone() is not None
        finally:
            conn.close()

    @staticmethod
    def session_allows_purpose(ss_session, purpose):
        framework_purpose = "note-to-self" if ss_session.team_name == "NoteToSelf" else "core"
        return (purpose_app(purpose) == ss_session.app_name
                or (ss_session.app_name == "SmallSeaCollectiveCore"
                    and purpose == framework_purpose and purpose in FRAMEWORK_PURPOSES))

    def create_bootstrap_session(
        self,
        *,
        protocol: str | None = None,
        url: str | None = None,
        bucket: str | None = None,
        expires_at_iso: str | None = None,
        participant_hex: str | None = None,
        attempt_secret: bytes | None = None,
    ) -> bytes:
        """Create a token that reads one cloud location during identity bootstrap.

        Give either a location, whose bytes every read returns as stored, or
        `participant_hex` with `attempt_secret`. A participant session works
        only while this installation is preparing an identity join attempt for
        that participant, and only for a caller holding that attempt's secret,
        which the Manager keeps in memory. The participant ID is public, so it
        alone gets nothing. On every read, the Hub takes the location,
        publication context and expiry from that attempt, refuses once another
        attempt has replaced it, and decrypts with the key staged for it. An
        installation that already holds the participant has no pending join,
        so it cannot read NoteToSelf in plaintext this way.
        """
        now = datetime.now(timezone.utc)
        secret_hash = None
        if participant_hex is not None:
            if (protocol, url, bucket, expires_at_iso) != (None, None, None, None):
                raise SmallSeaBackendExn(
                    "A decrypting bootstrap session takes its location and expiry from the pending join"
                )
            if attempt_secret is None:
                raise SmallSeaBackendExn("A decrypting bootstrap session needs the join attempt's secret")
            secret_hash = attempt_secret_hash(attempt_secret)
            pending = self._pending_identity_bootstrap(participant_hex, secret_hash)
            if pending["remote_protocol"] not in ("s3", "r2", *INDEX_READ_HOSTS):
                raise SmallSeaBackendExn(
                    f"Unsupported bootstrap protocol: {pending['remote_protocol']}"
                )
            expires_at = datetime.fromisoformat(pending["expires_at"])
        else:
            if attempt_secret is not None:
                raise SmallSeaBackendExn("Only a decrypting bootstrap session takes an attempt secret")
            if protocol != "s3":
                raise SmallSeaBackendExn(
                    f"Unsupported bootstrap protocol: {protocol}"
                )
            if url is None or bucket is None:
                raise SmallSeaBackendExn("A bootstrap session needs a url and bucket")
            if expires_at_iso is None:
                expires_at = now + timedelta(minutes=5)
            else:
                expires_at = datetime.fromisoformat(expires_at_iso)
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= now:
            raise SmallSeaBackendExn("Bootstrap session expiry must be in the future")

        token = secrets.token_bytes(32)
        engine_local = create_engine(f"sqlite:///{self.path_local_db}")
        with Session(engine_local) as sess:
            sess.add(
                BootstrapSession(
                    id=uuid7(),
                    token=token,
                    protocol=protocol,
                    url=url,
                    bucket=bucket,
                    created_at=now.isoformat(),
                    expires_at=expires_at.isoformat(),
                    participant_hex=participant_hex,
                    attempt_secret_hash=secret_hash,
                )
            )
            sess.commit()
        return token

    def _lookup_bootstrap_session(self, token_hex: str) -> BootstrapSession:
        session_token = bytes.fromhex(token_hex)
        engine_local = create_engine(f"sqlite:///{self.path_local_db}")
        with Session(engine_local) as session:
            bootstrap = (
                session.query(BootstrapSession)
                .filter(BootstrapSession.token == session_token)
                .first()
            )
            if bootstrap is None:
                raise SmallSeaNotFoundExn(f"Bootstrap session not found: {token_hex[:8]}")
            now = datetime.now(timezone.utc)
            expires_at = datetime.fromisoformat(bootstrap.expires_at)
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if now > expires_at:
                session.delete(bootstrap)
                session.commit()
                raise SmallSeaBackendExn("Bootstrap session expired")
            session.expunge(bootstrap)
        return bootstrap

    def _pending_identity_bootstrap(self, participant_hex: str, secret_hash: bytes) -> dict:
        """The identity join attempt this installation is preparing for this participant.

        Raises SmallSeaNotFoundExn if there is none, if it is not the attempt
        whose secret hashes to `secret_hash`, or if it has expired.
        """
        # The participant directory name comes from the request; refuse
        # anything that is not a plain participant ID.
        try:
            if len(bytes.fromhex(participant_hex)) != 16:
                raise ValueError
        except ValueError:
            raise SmallSeaBackendExn("participant_hex must be 32 hex digits") from None
        pending = load_pending_identity_bootstrap(
            device_local_db_path(self.root_dir, participant_hex)
        )
        # Not finding the join and finding another attempt's join give the
        # same answer, so a caller without the secret learns nothing.
        if pending is None or not hmac.compare_digest(pending["attempt_secret_hash"], secret_hash):
            raise SmallSeaNotFoundExn("No identity join attempt is pending for this secret")
        expires_at = datetime.fromisoformat(pending["expires_at"])
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise SmallSeaNotFoundExn("The pending identity join has expired")
        return pending

    def all_session_tokens(self) -> list[str]:
        """Return hex tokens for all confirmed sessions."""
        engine_local = create_engine(f"sqlite:///{self.path_local_db}")
        with Session(engine_local) as session:
            rows = session.query(SmallSeaSession.token).all()
        return [row.token.hex() for row in rows]

    # ---- Cloud storage ----

    #: Every own-berth provider operation resolves its location here --
    #: uploads, downloads, materialization, runtime artifacts and signals --
    #: which is why the Manager's pause is enforced at this one point rather
    #: than at each caller. The Hub decides nothing about placement: it reads
    #: the state the Manager committed and refuses what that state does not
    #: authorize. Both writes to the pause tables stay with the Manager.
    def _resolve_berth_cloud_or_raise(self, ss_session: SmallSeaSession):
        with attached_note_to_self_connection(
            self.root_dir, ss_session.participant_id.hex()
        ) as conn:
            # One read transaction, so the pause and the allocations describe
            # the same committed state. Reading them separately could see a
            # resolution land in between and miss both the pause and the row
            # it removed.
            conn.execute("BEGIN")
            try:
                paused = conn.execute(
                    "SELECT 1 FROM local.berth_source_pause WHERE berth_id = ?",
                    (ss_session.berth_id,),
                ).fetchone()
                rows = conn.execute(
                    """
                    SELECT
                        bca.id,
                        bca.berth_id,
                        bca.location,
                        cs.id,
                        cs.protocol,
                        cs.url,
                        csc.access_key,
                        csc.secret_key,
                        cs.client_id,
                        csc.client_secret,
                        csc.refresh_token,
                        csc.access_token,
                        csc.token_expiry,
                        cs.path_metadata,
                        bca.read_url,
                        bca.index_file_id
                    FROM berth_cloud_allocation bca
                    JOIN cloud_storage cs ON cs.id = bca.cloud_storage_id
                    LEFT JOIN local.cloud_storage_credential csc
                      ON csc.cloud_storage_id = cs.id
                    WHERE bca.berth_id = ?
                    ORDER BY bca.id
                    """,
                    (ss_session.berth_id,),
                ).fetchall()
            finally:
                conn.rollback()
        if paused is not None:
            raise CloudBerthSourcePausedExn()
        if not rows:
            raise CloudLocationMissingExn()
        if len(rows) > 1:
            # Reached whenever the shared rows are ambiguous, including by a
            # path that never went through the Manager's detection, and never
            # relieved by an earlier recorded choice.
            raise CloudBerthSourceAmbiguousExn()
        cloud = BerthCloudRecord(*rows[0])
        if self._cloud_credentials_missing(cloud):
            raise CloudCredentialsMissingExn()
        return cloud

    def _cloud_credentials_missing(self, cloud) -> bool:
        if cloud.protocol == "s3":
            return not cloud.access_key or not cloud.secret_key
        if cloud.protocol == "r2":
            return not cloud.access_token
        if cloud.protocol in ("dropbox", "gdrive"):
            if cloud.access_token and not is_token_expired(cloud.token_expiry):
                return False
            # A Dropbox sign-in made with PKCE has no secret. Google still wants one.
            secret = cloud.client_secret or cloud.protocol == "dropbox"
            return not (cloud.client_id and secret and cloud.refresh_token)
        return False

    def _make_storage_adapter(self, ss_session: SmallSeaSession):
        cloud = self._resolve_berth_cloud_or_raise(ss_session)
        return self._make_materialized_storage_adapter(ss_session, cloud)

    def _make_materialized_storage_adapter(self, ss_session: SmallSeaSession, cloud):
        adapter = self._make_storage_adapter_from_record(ss_session, cloud)
        if isinstance(adapter, IndexedStorageAdapter) and not cloud.read_url:
            # Only explicit setup creates the index (see _materialize).
            raise CloudSetupIncompleteExn()
        if self._materialization_key(cloud) in self._materialized:
            return adapter
        outcome = adapter.materialize()
        return self._handle_materialization_outcome(ss_session, cloud, adapter, outcome)

    def _make_storage_adapter_from_record(self, ss_session, cloud):
        if cloud.protocol == "s3":
            return self._make_s3_adapter(ss_session, cloud)
        elif cloud.protocol == "r2":
            return self._make_r2_adapter(ss_session, cloud)
        elif cloud.protocol == "gdrive":
            return self._make_gdrive_adapter(ss_session, cloud)
        elif cloud.protocol == "dropbox":
            return self._make_dropbox_adapter(ss_session, cloud)
        else:
            raise SmallSeaBackendExn(f"Unsupported protocol: {cloud.protocol}")

    @staticmethod
    def _materialization_key(cloud) -> tuple:
        return (cloud.allocation_id, cloud.cloud_storage_id, cloud.url, cloud.location)

    def _handle_materialization_outcome(self, ss_session, cloud, adapter, outcome):
        if outcome.status == "materialized":
            # Success still has to prove it belongs to the generation it
            # materialized: the Manager may have replaced the allocation while
            # the provider call was in flight.
            self._same_allocation_generation(
                cloud, self._resolve_berth_cloud_or_raise(ss_session)
            )
            self._materialized.add(self._materialization_key(cloud))
            return adapter
        if outcome.status == "needs_user_action":
            raise CloudUserActionRequiredExn()
        if outcome.status == "failed":
            logging.getLogger(__name__).warning(
                "Storage setup failed: %s refused with %s",
                outcome.failed_operation, outcome.provider_code,
            )
            raise CloudMaterializationFailedExn(outcome.failed_operation, outcome.provider_code)
        if outcome.status != "materialized_with_locator":
            raise CloudMaterializationFailedExn()

        final_location = outcome.final_location
        if not final_location:
            raise CloudMaterializationFailedExn()
        if not self._writeback_locator(
            ss_session.participant_id.hex(),
            cloud.allocation_id,
            cloud.location,
            final_location,
            cloud_storage_id=cloud.cloud_storage_id,
        ):
            # Lost-race recovery: the stored row may already carry this
            # locator, but only the same allocation generation and account may
            # be treated as the one that was materialized. Two providers can
            # issue the same location string.
            latest = self._resolve_berth_cloud_or_raise(ss_session)
            self._same_allocation_generation(cloud, latest)
            if latest.location == final_location:
                return self._make_storage_adapter_from_record(ss_session, latest)
            raise CloudAllocationConflictExn()
        latest = self._resolve_berth_cloud_or_raise(ss_session)
        self._same_allocation_generation(cloud, latest)
        return self._make_storage_adapter_from_record(ss_session, latest)

    def _same_allocation_generation(self, cloud, latest) -> None:
        """Raise unless `latest` is the allocation generation `cloud` names."""
        if (
            latest.allocation_id != cloud.allocation_id
            or latest.cloud_storage_id != cloud.cloud_storage_id
        ):
            raise CloudAllocationConflictExn()

    def materialize_for_session(self, session_hex):
        return self._materialize(self._lookup_session(session_hex))

    def _cloud_account(self, ss_session, cloud_storage_id_hex):
        """One of the participant's storage accounts, with this device's credentials for it."""
        with attached_note_to_self_connection(
            self.root_dir, ss_session.participant_id.hex()
        ) as conn:
            account = conn.execute(
                """
                SELECT
                    cs.id,
                    cs.protocol,
                    cs.url,
                    csc.access_key,
                    csc.secret_key,
                    cs.client_id,
                    csc.client_secret,
                    csc.refresh_token,
                    csc.access_token,
                    csc.token_expiry,
                    cs.path_metadata
                FROM cloud_storage cs
                LEFT JOIN local.cloud_storage_credential csc
                  ON csc.cloud_storage_id = cs.id
                WHERE cs.id = ?
                """,
                (bytes.fromhex(cloud_storage_id_hex),),
            ).fetchone()
        if account is None:
            raise SmallSeaNotFoundExn(f"No cloud storage account {cloud_storage_id_hex}")
        return CloudStorageRecord(*account)

    def generate_drive_ids(self, session_hex, cloud_storage_id_hex):
        """Ask Drive for a folder ID and an index ID, for an allocation the Manager is about to write.

        The Manager records both in the allocation, so every device's setup
        creates the same folder and index. The Hub writes nothing here.
        """
        ss_session = self._lookup_session(session_hex)
        account = self._cloud_account(ss_session, cloud_storage_id_hex)
        if account.protocol != "gdrive":
            raise SmallSeaBackendExn(f"Generated IDs are for Google Drive, not {account.protocol}")
        if self._cloud_credentials_missing(account):
            raise CloudCredentialsMissingExn()
        access_token = self._refresh_token_if_needed(ss_session, account)
        folder_id, index_file_id = generate_drive_ids(access_token)
        return {"folder_id": folder_id, "index_file_id": index_file_id}

    def check_cloud_storage(self, session_hex, cloud_storage_id_hex):
        """Try what sharing needs on one account: write a file, read it back, and read it as a teammate.

        It works in a new folder, and deletes that afterward. Returns
        {"failed": None}, or the step that failed ("write", "read" or
        "teammate_read") and what went wrong, in the provider's words if it
        gave any. Only Dropbox and Google Drive so far.
        """
        ss_session = self._lookup_session(session_hex)
        account = self._cloud_account(ss_session, cloud_storage_id_hex)
        if account.protocol not in ("dropbox", "gdrive"):
            raise SmallSeaBackendExn(f"Checking {account.protocol} storage isn't supported yet")
        if self._cloud_credentials_missing(account):
            raise CloudCredentialsMissingExn()
        name = secrets.token_hex(8)
        access_token = self._refresh_token_if_needed(ss_session, account)
        if account.protocol == "dropbox":
            raw = SmallSeaDropboxAdapter(access_token, folder_prefix=f"connection-check-{name}")
        else:
            try:
                raw = SmallSeaGDriveAdapter(access_token, *generate_drive_ids(access_token))
            except CloudMaterializationFailedExn as exn:
                return {"failed": "write", "detail": str(exn.details["provider_code"])}
        adapter = IndexedStorageAdapter(raw, {})
        sent = f"Small Sea connection check {name}".encode()

        def teammate_reads():
            return IndexReader(index_url, INDEX_READ_HOSTS[account.protocol], evidence_wait=30).download(
                "check.txt", expect_present=True)

        try:
            try:
                raw.try_writing()
            except (IndexConflict, IndexProviderError, IndexTransportError) as exn:
                return {"failed": "write", "detail": str(exn)}
            try:
                index_url = adapter.enable_public_reads()
            except CloudMaterializationFailedExn as exn:
                return {"failed": "teammate_read", "detail": str(exn.__cause__)}
            for step, call in (
                ("write", lambda: adapter.upload_fresh("check.txt", sent)),
                ("read", lambda: adapter.download("check.txt")),
                ("teammate_read", teammate_reads),
            ):
                ok, got, said = call()
                if not ok:
                    return {"failed": step, "detail": str(said)}
                if step != "write" and got != sent:
                    return {"failed": step, "detail": "it returned something else"}
            return {"failed": None}
        finally:
            try:
                raw.delete_folder()
            except (IndexProviderError, IndexTransportError) as exn:
                logging.getLogger(__name__).warning("A connection check left a small folder behind: %s", exn)

    def finish_sign_in(self, session_hex, protocol, client_id, client_secret, code, code_verifier, redirect_uri):
        """Finish a sign-in that the Manager began, and return credentials for the Manager to store.

        The Hub keeps and logs none of them.
        """
        self._lookup_session(session_hex)
        finish = {"dropbox": finish_dropbox_sign_in, "gdrive": finish_google_sign_in}.get(protocol)
        if finish is None:
            raise SmallSeaBackendExn(f"Signing in to {protocol} isn't supported yet")
        return finish(client_id, client_secret, code, code_verifier, redirect_uri)

    def materialize_berth_for_manager(self, session_hex, berth_id_hex):
        """Materialize another berth of the Manager session's own team.

        The Manager decides allocation for every berth; this lets it ask for
        provider setup of an app berth without opening a session as that app.
        Participant and team come from the session. The berth must belong to
        that team, and its app must be registered for the participant,
        activated for the team, and unambiguous by name -- the same checks a
        session request for the app makes. The caller supplies no location.
        """
        ss_session = self._lookup_session(session_hex)
        berth_id = bytes.fromhex(berth_id_hex)
        if ss_session.team_name == "NoteToSelf":
            raise SmallSeaNotFoundExn("No app berths to set up in NoteToSelf")
        team_db = str(ss_session.participant_path / ss_session.team_name / "Sync" / "core.db")
        conn = sqlite3.connect(team_db)
        try:
            row = conn.execute(
                "SELECT a.name FROM team_app_berth tab "
                "JOIN app a ON a.id = tab.app_id WHERE tab.id = ?",
                (berth_id,),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            raise SmallSeaNotFoundExn(
                f"Berth {berth_id_hex[:8]} not found in team '{ss_session.team_name}'"
            )
        app_name = row[0]
        _team_id, app_id, resolved_berth_id = self._resolve_berth(
            ss_session.participant_path, ss_session.team_name, app_name
        )
        if resolved_berth_id != berth_id:
            raise SmallSeaAppBootstrapRequiredExn(
                "app_friendly_name_ambiguous", app_name, ss_session.team_name
            )
        # A transient, unsaved view of the session scoped to the target berth,
        # so materialization runs exactly as it does for that app's own session.
        berth_view = SmallSeaSession(
            id=ss_session.id,
            token=ss_session.token,
            participant_id=ss_session.participant_id,
            team_id=ss_session.team_id,
            team_name=ss_session.team_name,
            app_id=app_id,
            app_name=app_name,
            berth_id=berth_id,
            mode=ss_session.mode,
            client=ss_session.client,
        )
        berth_view.participant_path = ss_session.participant_path
        return self._materialize(berth_view)

    def _materialize(self, ss_session):
        cloud = self._resolve_berth_cloud_or_raise(ss_session)
        adapter = self._make_storage_adapter_from_record(ss_session, cloud)
        outcome = adapter.materialize()
        adapter = self._handle_materialization_outcome(ss_session, cloud, adapter, outcome)
        # Only explicit setup turns on public reads: ordinary object I/O also
        # materializes, and must not call the provider's management API.
        read_url = adapter.enable_public_reads()
        if read_url is not None and read_url != cloud.read_url:
            if not self._writeback_read_url(ss_session.participant_id.hex(), cloud, read_url):
                raise CloudAllocationConflictExn()
        return MaterializationOutcome(outcome.status, outcome.final_location or cloud.location)

    def _writeback_read_url(self, participant_hex: str, cloud, read_url: str) -> bool:
        """Record the read URL setup produced, for the allocation it set up."""
        with attached_note_to_self_connection(self.root_dir, participant_hex) as conn:
            cur = conn.execute(
                """
                UPDATE berth_cloud_allocation
                SET read_url = ?
                WHERE id = ? AND cloud_storage_id = ?
                """,
                (read_url, cloud.allocation_id, cloud.cloud_storage_id),
            )
            conn.commit()
        return cur.rowcount == 1

    def _writeback_locator(
        self,
        participant_hex: str,
        allocation_id: bytes,
        expected_location: str,
        new_location: str,
        *,
        cloud_storage_id: bytes | None = None,
    ) -> bool:
        with attached_note_to_self_connection(self.root_dir, participant_hex) as conn:
            cur = conn.execute(
                """
                UPDATE berth_cloud_allocation
                SET location = ?
                WHERE id = ? AND location = ?
                  AND (? IS NULL OR cloud_storage_id = ?)
                """,
                (
                    new_location,
                    allocation_id,
                    expected_location,
                    cloud_storage_id,
                    cloud_storage_id,
                ),
            )
            conn.commit()
        return cur.rowcount == 1

    def _refresh_token_if_needed(self, ss_session, cloud):
        """Refresh OAuth token if expired, persisting the new token to the DB.

        If the Manager has replaced or removed the credentials meanwhile, the
        new token isn't stored: it belongs to the sign-in that was replaced.
        """
        if not is_token_expired(cloud.token_expiry):
            return cloud.access_token

        if cloud.protocol == "gdrive":
            access_token, expiry = refresh_google_token(
                cloud.client_id, cloud.client_secret, cloud.refresh_token
            )
        elif cloud.protocol == "dropbox":
            access_token, expiry = refresh_dropbox_token(
                cloud.client_id, cloud.client_secret, cloud.refresh_token
            )
        else:
            raise SmallSeaBackendExn(f"No token refresh for protocol: {cloud.protocol}")

        with attached_note_to_self_connection(
            self.root_dir, ss_session.participant_id.hex()
        ) as conn:
            cloud_storage_id = getattr(cloud, "id", None) or cloud.cloud_storage_id
            conn.execute(
                """
                UPDATE local.cloud_storage_credential
                SET access_token = ?, token_expiry = ?
                WHERE cloud_storage_id = ? AND refresh_token IS ?
                """,
                (access_token, expiry, cloud_storage_id, cloud.refresh_token),
            )
            conn.commit()

        return access_token

    def _make_s3_adapter(self, ss_session, cloud):
        import boto3
        from botocore.config import Config as BotoConfig

        s3_client = boto3.client(
            "s3",
            endpoint_url=cloud.url,
            aws_access_key_id=cloud.access_key,
            aws_secret_access_key=cloud.secret_key,
            config=BotoConfig(signature_version="s3v4"),
            region_name="us-east-1",
        )

        return SmallSeaS3Adapter(s3_client, cloud.location)

    def _make_r2_adapter(self, ss_session, cloud):
        import boto3
        import httpx
        from botocore.config import Config as BotoConfig

        from small_sea_hub.adapters.r2 import (
            SmallSeaR2Adapter,
            parse_r2_endpoint,
            r2_s3_credentials,
        )

        account_id, jurisdiction = parse_r2_endpoint(cloud.url)
        # One client per backend: adapters are built for every object operation.
        http = getattr(self, "_cloudflare_http", None)
        if http is None:
            http = self._cloudflare_http = httpx.Client(timeout=30)
        access_key, secret_key = r2_s3_credentials(cloud.access_token, account_id, http)
        s3_client = boto3.client(
            "s3",
            endpoint_url=cloud.url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            config=BotoConfig(signature_version="s3v4"),
            region_name="us-east-1",
        )
        return SmallSeaR2Adapter(
            s3_client,
            cloud.location,
            api_token=cloud.access_token,
            account_id=account_id,
            jurisdiction=jurisdiction,
            http=http,
        )

    def _make_gdrive_adapter(self, ss_session, cloud):
        access_token = self._refresh_token_if_needed(ss_session, cloud)
        return IndexedStorageAdapter(
            SmallSeaGDriveAdapter(access_token, cloud.location, cloud.index_file_id),
            self._owner_index_cache(cloud),
        )

    def _make_dropbox_adapter(self, ss_session, cloud):
        access_token = self._refresh_token_if_needed(ss_session, cloud)
        return IndexedStorageAdapter(
            SmallSeaDropboxAdapter(access_token, folder_prefix=cloud.location),
            self._owner_index_cache(cloud),
        )

    def _owner_index_cache(self, cloud) -> dict:
        """This Hub's cached copy of one allocation's index; a replaced allocation starts empty."""
        return self._owner_index_caches.setdefault(
            (cloud.allocation_id, cloud.cloud_storage_id, cloud.location, cloud.index_file_id), {}
        )

    def _download_through_index(self, protocol, index_url, path, label, expect_present=False):
        """Read one object from a teammate's indexed berth, anonymously."""
        if not index_url.startswith("https://"):
            return False, None, provider_failure(f"{label} failed: index URL is not HTTPS")
        reader = self._index_readers.get(index_url)
        if reader is None:
            reader = self._index_readers.setdefault(
                index_url, IndexReader(index_url, INDEX_READ_HOSTS[protocol])
            )
        return reader.download(path, expect_present=expect_present)

    def _download_from_route(self, protocol, read_url, path, label, expect_present=False):
        """Read one object through an announced read URL, whichever kind the protocol implies."""
        if read_route_kind(protocol) == "index":
            return self._download_through_index(protocol, read_url, path, label, expect_present)
        return _download_from_read_url(read_url, path, label)

    def ensure_cloud_ready(self, session_hex):
        return self.materialize_for_session(session_hex)

    def accept_peer_download(self, session_hex, teammate_id_hex, path, data):
        """Return the plaintext of an object fetched from a peer's cloud location.

        Fetch the object with _download_peer_file first.
        """
        ss_session = self._lookup_session(session_hex)
        if ss_session.mode != "encrypted":
            return data
        # The teammate the request named is the expected publisher. Which
        # of that teammate's devices wrote the object is not this read's
        # business, and a key that decrypts does not get to choose either.
        return self._accept_publication(
            ss_session, data, path, bytes.fromhex(teammate_id_hex)
        )

    def team_facts(self, ss_session):
        """A value that changes whenever what this device knows of the session's team may have.

        Covers the team database, which holds members, devices and permission to
        sign, and which upload keys this device has. Null for NoteToSelf.
        """
        if ss_session.team_name == "NoteToSelf":
            return None
        database = (ss_session.participant_path / ss_session.team_name / "Sync" / "core.db").stat()
        with contextlib.closing(sqlite3.connect(
            device_local_db_path(self.root_dir, ss_session.participant_id.hex())
        )) as conn:
            keys = [label.hex() for label in upload_keys.labels(conn, ss_session.team_id)]
        return [database.st_mtime_ns, database.st_size, keys]

    def keep_open(self, ss_session):
        """What must keep running here before the participant's other devices can use this app's uploads.

        A list of "manager" and "hub". Empty for NoteToSelf and for a session
        that doesn't encrypt for a team.
        """
        if ss_session.team_name == "NoteToSelf" or ss_session.mode != "encrypted":
            return []
        participant_hex = ss_session.participant_id.hex()
        berth = (participant_hex, ss_session.team_name, ss_session.berth_id)
        files = (
            ss_session.participant_path / ss_session.team_name / "Sync" / "core.db",
            device_local_db_path(self.root_dir, participant_hex),
            last_stored_core_file(self.root_dir, participant_hex, ss_session.team_name),
        )
        # Every waiting app asks this at every change, and working it out takes tens of milliseconds.
        stats = [path.stat() if path.exists() else None for path in map(pathlib.Path, files)]
        state = [stat and (stat.st_mtime_ns, stat.st_size) for stat in stats]
        if self._keep_open.get(berth, (None,))[0] == state:
            return self._keep_open[berth][1]
        try:
            needed = needed_by_own_devices(self.root_dir, *berth)
            self._keep_open[berth] = (state, needed)
            return needed
        except Exception as exc:
            self.logger.warning(f"cannot tell what our other devices still need from here: {exc!r}")
            return ["manager", "hub"]

    def list_peers(self, session_hex):
        """Return peer details visible to the current team session.

        Removed teammates stay in the list so an app can still name the author of
        old work. `status` is the Manager's: active, removed, or disputed.
        Prefers the team DB's teammate.display_name when present. Falls back to
        accepted invitation labels for older team DBs.
        """
        ss_session = self._lookup_session(session_hex)

        if ss_session.team_name == "NoteToSelf":
            return []

        with attached_note_to_self_connection(
            self.root_dir, ss_session.participant_id.hex()
        ) as nts_conn:
            self_row = nts_conn.execute(
                "SELECT self_in_team FROM team WHERE name = ?",
                (ss_session.team_name,),
            ).fetchone()
        self_in_team = self_row[0] if self_row is not None else None

        team_db_path = str(ss_session.participant_path / ss_session.team_name / "Sync" / "core.db")
        conn = sqlite3.connect(team_db_path)
        try:
            rows = conn.execute(
                "SELECT id, display_name FROM teammate WHERE id != ? ORDER BY id",
                (self_in_team,),
            ).fetchall()
            name_rows = conn.execute(
                "SELECT accepted_by, invitee_label "
                "FROM invitation "
                "WHERE accepted_by IS NOT NULL AND invitee_label IS NOT NULL"
            ).fetchall()
        finally:
            conn.close()

        statuses = {
            teammate["id"]: teammate["status"]
            for teammate in list_teammates(
                self.root_dir, ss_session.participant_id.hex(), ss_session.team_name,
                include_removed=True,
            )
        }
        names_by_teammate = {}
        for teammate_id, invitee_label in name_rows:
            if teammate_id is None or not invitee_label:
                continue
            names_by_teammate[teammate_id.hex()] = invitee_label

        result = []
        for row in rows:
            teammate_id_hex = row[0].hex()
            display_name = row[1]
            result.append(
                {
                    "teammate_id": teammate_id_hex,
                    "name": display_name or names_by_teammate.get(teammate_id_hex),
                    "status": statuses[teammate_id_hex],
                }
            )
        return result

    def upload_to_cloud(self, session_hex, path, data, expected_etag=None):
        ss_session = self._lookup_session(session_hex)
        if ss_session.team_name == "NoteToSelf" and ss_session.mode != "encrypted":
            raise NoteToSelfPlaintextWriteExn(
                "NoteToSelf objects are written only through an encrypted session"
            )
        cloud = self._resolve_berth_cloud_or_raise(ss_session)
        self._require_own_storage_announcement(ss_session, cloud)
        adapter = self._make_materialized_storage_adapter(ss_session, cloud)
        if ss_session.mode == "encrypted" and ss_session.team_name == "NoteToSelf":
            data = encrypt_epoch_payload(
                self._device_local_db_path(ss_session),
                data,
                publication_context(ss_session.team_id, ss_session.berth_id, path),
            )
        elif ss_session.mode == "encrypted":
            team = (self.root_dir, ss_session.participant_id.hex(), ss_session.team_name)
            key, failure = self._key_to_share_with(ss_session)
            if failure is not None:
                return False, None, failure
            signing_private_key, _public_key = get_current_team_device_key(*team)
            data = uploads.seal(
                key.secret, signing_private_key, team_id=ss_session.team_id,
                context=publication_context(ss_session.team_id, ss_session.berth_id, path),
                plaintext=data,
            )
        if expected_etag is not None:
            return adapter.upload_if_match(path, data, expected_etag)
        return adapter.upload_overwrite(path, data)

    # How long one look in storage lasts. A second copy of this computer may
    # start at any time, so one look at startup isn't enough.
    _REMEMBERED_SECONDS = 300

    def _key_to_share_with(self, ss_session):
        """Return (key, None) if this computer may share with the team, or (None, failure) if storage can't say.

        Everything that the Hub shares with a team comes through here first.
        Makes a new key if we have heard that someone is out. Before a key is
        first used, a signed note naming it goes into this person's own storage,
        so a computer that finds a key there that it doesn't have knows that it
        has forgotten something, and raises HistoryForgotten.

        The note is the same one for all the team's apps, since a new folder has
        nothing of its own that could show what was forgotten.
        """
        team = (self.root_dir, ss_session.participant_id.hex(), ss_session.team_name)
        for attempt in range(self._SIGNAL_MAX_RETRIES + 1):
            # Again after each look at storage, because the Manager may have recorded a removal meanwhile.
            key = current_key(*team)
            # Nothing waits between here and the caller's use of the key.
            label, looked_at = self._keys_noted.get(team[1:], (None, 0))
            if label == key.label and 0 <= time.time() - looked_at < self._REMEMBERED_SECONDS:
                return key, None
            if attempt == self._SIGNAL_MAX_RETRIES:
                break
            _private_key, public_key = get_current_team_device_key(*team)
            core_view = self._core_berth_view(ss_session)
            adapter = self._make_materialized_storage_adapter(
                core_view, self._resolve_berth_cloud_or_raise(core_view))
            path = in_use_path(key_id_from_public(public_key))
            ok, data, etag = adapter.download(path)
            if not ok and not etag.absent:
                return None, never_applied(f"could not check what this computer shared before: {etag}")
            if ok:
                try:
                    noted = require_remembered(*team, data)
                except ValueError as exn:
                    return None, never_applied(str(exn))
            if not ok or noted != key.label:
                path, note = sign_in_use(*team, key.label)
                stored, _etag, message = adapter.upload_if_match(path, note, etag if ok else "*")
                if not stored:
                    if getattr(message, "cas_conflict", False) or getattr(message, "outcome_unknown", False):
                        continue  # look again: another request, or another copy of this computer, was first
                    return None, never_applied(f"could not note which key this computer uses: {message}")
            self._keys_noted[team[1:]] = key.label, time.time()
        return None, never_applied("could not note which key this computer uses")

    def require_may_share(self, ss_session):
        """Return a failure if storage can't say whether this computer may share with its team, or None.

        Raise HistoryForgotten if it may not.
        """
        if ss_session.team_name == "NoteToSelf" or ss_session.mode != "encrypted":
            return None
        return self._key_to_share_with(ss_session)[1]

    def download_from_cloud(self, session_hex, path):
        ss_session = self._lookup_session(session_hex)
        cloud = self._resolve_berth_cloud_or_raise(ss_session)
        self._require_own_storage_announcement(ss_session, cloud)
        adapter = self._make_materialized_storage_adapter(ss_session, cloud)
        ok, data, etag = adapter.download(path)
        if ok and ss_session.mode == "encrypted":
            data = self._accept_publication(
                ss_session, data, path, self._own_expected_publisher(ss_session)
            )
        return ok, data, etag

    # ---- Investigation of a paused berth's retained candidates ----

    def inspect_berth_source_candidate(self, session_hex, candidate_key, path):
        """Read one object from a named retained candidate of this berth.

        The exception to the pause, and deliberately the only one on the read
        side. A person deciding which of two locations to keep has to be able
        to look at both, including one whose allocation row a sibling's
        resolution already deleted, so this path bypasses `berth_source_pause`
        and the live-row cardinality check.

        Nothing else is relaxed. The route comes from this device's own
        retained evidence rather than from the caller, so no arbitrary location
        can be reached through it, and the account must still be registered
        with usable credentials on this device. It reads only: no
        materialization, no locator writeback, no signal, and nothing is
        integrated by getting the bytes back.

        Deliberately not gated on a storage announcement, unlike every
        ordinary own-berth operation. That gate keeps a device from *writing*
        where teammates will not look, and the candidate most worth inspecting
        is the sibling's, whose announcement travels in a team chain published
        to the very location this device cannot reach yet. Requiring it would
        make the disputed location unreadable exactly when a person needs to
        look at it. Whether an admissible announcement backs a candidate is
        evidence the Manager records in the report instead.
        """
        ss_session = self._lookup_session(session_hex)
        with attached_note_to_self_connection(
            self.root_dir, ss_session.participant_id.hex()
        ) as conn:
            route = saved_route_for_candidate(
                conn, ss_session.berth_id, candidate_key
            )
            if route is None:
                raise SmallSeaNotFoundExn(
                    f"No retained candidate {candidate_key} for this berth"
                )
            account = conn.execute(
                """
                SELECT
                    cs.id,
                    cs.protocol,
                    cs.url,
                    csc.access_key,
                    csc.secret_key,
                    cs.client_id,
                    csc.client_secret,
                    csc.refresh_token,
                    csc.access_token,
                    csc.token_expiry,
                    cs.path_metadata
                FROM cloud_storage cs
                LEFT JOIN local.cloud_storage_credential csc
                  ON csc.cloud_storage_id = cs.id
                WHERE cs.id = ?
                """,
                (bytes.fromhex(route["cloud_storage_id"]),),
            ).fetchone()
        if account is None:
            raise CloudLocationMissingExn()
        # Credentials may be refreshed, but account edits must not redirect
        # a walk already bound to a retained candidate's complete route.
        current_account = CloudStorageRecord(*account)
        if any(
            getattr(current_account, field) != route[field]
            for field in ("protocol", "url", "client_id", "path_metadata")
        ):
            raise CloudAllocationConflictExn()
        cloud = BerthCloudRecord(
            bytes.fromhex(route["allocation_id"]),
            ss_session.berth_id,
            route["location"],
            *account,
            index_file_id=route.get("index_file_id"),
        )
        if self._cloud_credentials_missing(cloud):
            raise CloudCredentialsMissingExn()
        adapter = self._make_storage_adapter_from_record(ss_session, cloud)
        ok, data, etag = adapter.download(path)
        if ok and ss_session.mode == "encrypted":
            # An old physical location, but the same logical object: a
            # candidate gets exactly the own-berth publication checks, and
            # reading one still integrates and endorses nothing.
            data = self._accept_publication(
                ss_session, data, path, self._own_expected_publisher(ss_session)
            )
        return ok, data, etag

    # Runtime-control artifacts live in the team's Core berth, whichever of
    # the team's sessions handles them, so readers know where to look and a
    # delivery recorded through one session is a delivery to Core.

    def _core_berth_view(self, ss_session):
        """A transient, unsaved view of a session scoped to its team's Core berth."""
        if ss_session.app_name == _CORE_APP_NAME:
            return ss_session
        _team_id, app_id, berth_id = self._resolve_berth(
            ss_session.participant_path, ss_session.team_name, _CORE_APP_NAME
        )
        core_view = SmallSeaSession(
            id=ss_session.id,
            token=ss_session.token,
            participant_id=ss_session.participant_id,
            team_id=ss_session.team_id,
            team_name=ss_session.team_name,
            app_id=app_id,
            app_name=_CORE_APP_NAME,
            berth_id=berth_id,
            mode=ss_session.mode,
            client=ss_session.client,
        )
        core_view.participant_path = ss_session.participant_path
        return core_view

    def upload_runtime_artifact(self, session_hex, path, data, expected_etag=None):
        """Upload a runtime-control artifact to Core without group-layer encryption."""
        core_view = self._core_berth_view(self._lookup_session(session_hex))
        failure = self.require_may_share(core_view)
        if failure is not None:
            return False, None, failure
        adapter = self._make_storage_adapter(core_view)
        if expected_etag is not None:
            result = adapter.upload_if_match(path, data, expected_etag)
        else:
            result = adapter.upload_overwrite(path, data)
        if result[0] and self._bump_berth_signal(core_view, session_hex) is None:
            # Nobody will look for it, so it must be delivered again, even after a restart.
            return False, None, "stored, but its push count could not be raised"
        return result

    def upload_invitation_snapshot(self, session_hex, path, data):
        """Store a copy of Core that the Manager locked for one invitation.

        No teammate is waiting for it, so it raises no signal.
        """
        core_view = self._core_berth_view(self._lookup_session(session_hex))
        failure = self.require_may_share(core_view)
        if failure is not None:
            return False, None, failure
        return self._make_storage_adapter(core_view).upload_overwrite(path, data)

    def download_runtime_artifact_from_cloud(self, session_hex, path):
        """Download a raw runtime-control artifact from this team's own Core location."""
        core_view = self._core_berth_view(self._lookup_session(session_hex))
        adapter = self._make_storage_adapter(core_view)
        return adapter.download(path)

    def download_runtime_artifact_from_peer(self, session_hex, teammate_id_hex, path):
        """Download a raw runtime-control artifact from a teammate's Core location."""
        core_view = self._core_berth_view(self._lookup_session(session_hex))
        return self._download_peer_file_for(core_view, teammate_id_hex, path)

    def get_peer_core_signal_etag(self, session_hex, teammate_id_hex):
        """Return the etag of a teammate's Core signals.yaml, or None.

        Runtime deliveries bump Core's signal, so a session on another berth
        reads this to learn of them. A Core session gets None, because its own
        peer signal read already covers Core; so does a missing file.
        """
        ss_session = self._lookup_session(session_hex)
        if ss_session.app_name == _CORE_APP_NAME:
            return None
        ok, _data, etag = self._download_peer_file_for(
            self._core_berth_view(ss_session), teammate_id_hex, self._SIGNAL_PATH
        )
        return etag if ok else None

    def get_own_core_signal_etag(self, session_hex):
        """Return the etag of this team's own Core signals.yaml, or None.

        Our other devices bump it when they deliver to us, so a session on
        any berth reads this to learn of those deliveries.
        """
        core_view = self._core_berth_view(self._lookup_session(session_hex))
        ok, _data, etag = self._make_storage_adapter(core_view).download(self._SIGNAL_PATH)
        return etag if ok else None

    def get_local_signal(self, session_hex):
        """Return (signals_dict, etag) from this session's own signals.yaml."""
        ss_session = self._lookup_session(session_hex)
        adapter = self._make_storage_adapter(ss_session)
        ok, data, etag = adapter.download(self._SIGNAL_PATH)
        if not ok:
            return None, None
        signals = yaml.safe_load(data.decode("utf-8")) or {}
        if not isinstance(signals, dict):
            signals = {}
        return signals, etag

    # ---- Signal file ----

    _SIGNAL_PATH = "signals.yaml"
    _SIGNAL_MAX_RETRIES = 5

    def _bump_berth_signal(self, ss_session, session_hex):
        """Atomically increment the berth counter in this session's signals.yaml.

        Uses a CAS retry loop. If every try fails, logs a warning, leaves the
        berth in unraised_counts and returns None.
        Over-counting (from concurrent device pushes) is acceptable.
        """
        key = (ss_session.participant_id, ss_session.berth_id)
        count = None
        try:
            count = self._raise_count(ss_session, session_hex)
        finally:
            if count is None:
                self.unraised_counts[key] = (ss_session, session_hex)
            else:
                self.unraised_counts.pop(key, None)
        return count

    def _raise_count(self, ss_session, session_hex):
        berth_id_hex = ss_session.berth_id.hex()
        adapter = self._make_storage_adapter(ss_session)

        for attempt in range(self._SIGNAL_MAX_RETRIES):
            ok, data, etag = adapter.download(self._SIGNAL_PATH)
            if ok:
                signals = yaml.safe_load(data.decode("utf-8")) or {}
                if not isinstance(signals, dict):
                    signals = {}
            elif etag.absent:
                signals = {}
                etag = None
            else:
                continue  # the read failed; writing now could reset the counts

            signals.setdefault("version", 1)
            signals[berth_id_hex] = signals.get(berth_id_hex, 0) + 1

            payload = yaml.dump(signals, default_flow_style=False).encode("utf-8")
            if etag is not None:
                upload_ok, _, msg = adapter.upload_if_match(self._SIGNAL_PATH, payload, etag)
            else:
                # Create only: another writer may create the file first.
                upload_ok, _, msg = adapter.upload_fresh(self._SIGNAL_PATH, payload)

            if upload_ok:
                self._ntfy_publish_signal(ss_session, signals[berth_id_hex])
                return signals[berth_id_hex]
            # CAS conflict — re-read and retry

        self.logger.warning(
            f"_bump_berth_signal: gave up after {self._SIGNAL_MAX_RETRIES} retries "
            f"(session {session_hex[:8]})"
        )
        return None

    def _ntfy_publish_signal(self, ss_session, count):
        """Tell teammates' Hubs about a successful signal bump, through ntfy.

        A message that fails to send waits in unsent_pushes.
        """
        try:
            adapter = self._make_notification_adapter(ss_session)
        except SmallSeaNotFoundExn:
            return  # No notification service configured
        except Exception as exc:
            self.logger.debug(f"ntfy: no adapter ({exc})")
            return
        if not isinstance(adapter, SmallSeaNtfyAdapter):
            return  # a Gotify server is the person's own; no teammate's Hub reads it
        msg = json.dumps({"event": "push", "count": count})
        destination = (adapter.base_url, adapter.topic)
        ok, _, err = adapter.publish(msg, title=PUSH_TITLE)
        if ok:
            self.unsent_pushes.pop(destination, None)
        else:
            self.logger.warning(f"ntfy publish failed, will retry: {err}")
            self.unsent_pushes[destination] = (adapter, msg)

    def get_peer_signal(self, session_hex, teammate_id_hex):
        """Return (signals_dict, etag) from a peer's public signals.yaml.

        Reads through the same peer route as object downloads.
        Returns (None, None) if the file does not exist yet.
        """
        ok, data, etag = self._download_peer_file(
            session_hex, teammate_id_hex, self._SIGNAL_PATH
        )
        if not ok:
            return None, None
        signals = yaml.safe_load(data.decode("utf-8")) or {}
        if not isinstance(signals, dict):
            signals = {}
        return signals, etag

    def proxy_cloud_file(self, session_hex, protocol, url, bucket, path, read_url="",
                         expect_present=False):
        return timed_provider_call(f"proxy {protocol}", "read", path, lambda: self._proxy_cloud_file(
            session_hex, protocol, url, bucket, path, read_url, expect_present))

    def _proxy_cloud_file(self, session_hex, protocol, url, bucket, path, read_url="",
                          expect_present=False):
        """Download a file from an arbitrary cloud location, anonymously.

        Requires a NoteToSelf session. Used during invitation acceptance so Bob's
        Manager can clone Alice's team repo before any peer relationship exists.

        With a read URL: through it, as the protocol implies (an index for
        Dropbox and Drive, a base URL otherwise).
        For S3 without one: anonymous read (public bucket).
        """
        ss_session = self._lookup_session(session_hex)
        if ss_session.team_name != "NoteToSelf":
            raise SmallSeaBackendExn("proxy_cloud_file requires a NoteToSelf session")

        if read_url:
            return self._download_from_route(
                protocol, read_url, path, "Proxy download", expect_present
            )
        if protocol == "s3":
            import boto3
            from botocore import UNSIGNED
            from botocore.config import Config as BotoConfig

            s3_client = boto3.client(
                "s3",
                endpoint_url=url,
                config=BotoConfig(signature_version=UNSIGNED),
                region_name="us-east-1",
            )
            try:
                response = s3_client.get_object(Bucket=bucket, Key=path)
                data_bytes = response["Body"].read()
                etag = response["ETag"].strip('"')
                return True, data_bytes, etag
            except ClientError as e:
                code = e.response["Error"]["Code"]
                return False, None, _classify_s3_download_error(
                    code, f"Proxy download failed: {code}"
                )

        else:
            raise SmallSeaBackendExn(
                f"Unsupported proxy protocol without a read URL: {protocol}"
            )

    def bootstrap_cloud_file(self, token_hex: str, path: str, expect_present: bool = False):
        return timed_provider_call("bootstrap", "read", path, lambda: self._bootstrap_cloud_file(
            token_hex, path, expect_present))

    def _bootstrap_cloud_file(self, token_hex: str, path: str, expect_present: bool = False):
        """Download a bootstrap file from a descriptor-scoped cloud location.

        `expect_present` means what it does for peer reads: a link or bundle
        that a head names, which an indexed berth's reader keeps looking for.
        """
        bootstrap = self._lookup_bootstrap_session(token_hex)
        pending = None
        if bootstrap.participant_hex is not None:
            # Checked on every read, so access ends when the join does.
            pending = self._pending_identity_bootstrap(
                bootstrap.participant_hex, bootstrap.attempt_secret_hash
            )
            protocol = pending["remote_protocol"]
            url, bucket = pending["remote_url"], pending["remote_bucket"]
        else:
            protocol, url, bucket = bootstrap.protocol, bootstrap.url, bootstrap.bucket
        if pending is not None and protocol in ("r2", *INDEX_READ_HOSTS):
            # R2 refuses anonymous reads through its S3 API, and Dropbox and
            # Drive serve objects anonymously only through the berth's index,
            # so the joining device reads through the recorded read URL.
            if not pending["remote_read_url"]:
                raise SmallSeaBackendExn(f"A {protocol} bootstrap needs the berth's read URL")
            ok, data_bytes, etag = self._download_from_route(
                protocol, pending["remote_read_url"], path, "Bootstrap download", expect_present
            )
            if not ok:
                return False, None, etag
        elif protocol == "s3":
            import boto3
            from botocore import UNSIGNED
            from botocore.config import Config as BotoConfig

            s3_client = boto3.client(
                "s3",
                endpoint_url=url,
                config=BotoConfig(signature_version=UNSIGNED),
                region_name="us-east-1",
            )
            try:
                response = s3_client.get_object(Bucket=bucket, Key=path)
                data_bytes = response["Body"].read()
                etag = response["ETag"].strip('"')
            except ClientError as e:
                code = e.response["Error"]["Code"]
                return False, None, _classify_s3_download_error(
                    code, f"Bootstrap download failed: {code}"
                )
        else:
            raise SmallSeaBackendExn(
                f"Unsupported bootstrap protocol: {protocol}"
            )
        if pending is not None:
            data_bytes = decrypt_epoch_payload(
                device_local_db_path(self.root_dir, bootstrap.participant_hex),
                data_bytes,
                expected_context=publication_context(
                    pending["note_to_self_team_id"], pending["note_to_self_berth_id"], path
                ),
            )
        return True, data_bytes, etag

    def _download_peer_file(self, session_hex, teammate_id_hex, path, expect_present=False):
        """Fetch an object from a teammate's announced location for this berth, without decrypting it.

        `expect_present` says the caller has evidence the object exists (a
        head names it), which matters for indexed berths; see IndexReader.
        """
        return self._download_peer_file_for(
            self._lookup_session(session_hex), teammate_id_hex, path, expect_present
        )

    def _download_peer_file_for(self, ss_session, teammate_id_hex, path, expect_present=False):
        return timed_provider_call("peer", "read", path, lambda: self._download_peer_file_untimed(
            ss_session, teammate_id_hex, path, expect_present))

    def _download_peer_file_untimed(self, ss_session, teammate_id_hex, path, expect_present=False):
        teammate_id = bytes.fromhex(teammate_id_hex)
        conn = sqlite3.connect(self._team_db_path_for_session(ss_session))
        try:
            selection = self._select_teammate_berth_storage(
                conn,
                ss_session.team_id,
                teammate_id,
                ss_session.berth_id,
            )
        finally:
            conn.close()

        transport = selection.transport
        if transport is None:
            raise SmallSeaNotFoundExn(f"No peer found for teammate {teammate_id_hex}")

        protocol = transport.protocol
        url = transport.url
        location = transport.location

        if transport.read_url:
            return self._download_from_route(
                protocol, transport.read_url, path, "Peer download", expect_present
            )
        if protocol == "s3":
            import boto3
            from botocore import UNSIGNED
            from botocore.config import Config as BotoConfig

            s3_client = boto3.client(
                "s3",
                endpoint_url=url,
                config=BotoConfig(signature_version=UNSIGNED),
                region_name="us-east-1",
            )
            try:
                response = s3_client.get_object(Bucket=location, Key=path)
                data_bytes = response["Body"].read()
                etag = response["ETag"].strip('"')
                return True, data_bytes, etag
            except ClientError as e:
                code = e.response["Error"]["Code"]
                return False, None, _classify_s3_download_error(
                    code, f"Peer download failed: {code}"
                )

        else:
            raise SmallSeaBackendExn(
                f"Unsupported peer protocol without a read URL: {protocol}"
            )

    def _table_exists(self, conn, table_name: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        return row is not None

    def _load_team_certificates(self, conn, team_id: bytes):
        if not self._table_exists(conn, "key_certificate"):
            return []
        rows = conn.execute(
            """
            SELECT cert_id, cert_type, subject_key_id, subject_public_key,
                   issuer_key_id, issuer_teammate_id, issued_at, claims, signature
            FROM key_certificate ORDER BY issued_at ASC
            """
        ).fetchall()
        return [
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
            for row in rows
        ]

    def _load_teammate_berth_storage_announcements(
        self,
        conn,
        teammate_id: bytes,
        berth_id: bytes,
    ):
        if not self._table_exists(conn, "teammate_berth_storage_announcement"):
            return []
        rows = conn.execute(
            """
            SELECT announcement_id, teammate_id, berth_id, protocol, url, location,
                   announced_at, signer_key_id, signature, read_url
            FROM teammate_berth_storage_announcement
            WHERE teammate_id = ? AND berth_id = ?
            ORDER BY announcement_id DESC
            """,
            (teammate_id, berth_id),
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

    def _accept_publication(self, ss_session, data, path, expected_publisher):
        """Open one downloaded object under this session's publication contract.

        NoteToSelf objects use the participant's shared key, which names no
        publishing device, so `expected_publisher` does not apply to them.
        """
        if ss_session.team_name == "NoteToSelf":
            return decrypt_epoch_payload(
                self._device_local_db_path(ss_session),
                data,
                expected_context=publication_context(
                    ss_session.team_id, ss_session.berth_id, path
                ),
            )
        team = (self.root_dir, ss_session.participant_id.hex(), ss_session.team_name)
        try:
            with contextlib.closing(sqlite3.connect(self._device_local_db_path(ss_session))) as conn:
                return open_upload(
                    data,
                    team_id=ss_session.team_id,
                    expected_context=publication_context(
                        ss_session.team_id, ss_session.berth_id, path
                    ),
                    expected_publisher=expected_publisher,
                    owners_of=lambda key: self._uploader_owners(team, key),
                    find_secret=lambda label: upload_keys.find_secret(conn, ss_session.team_id, label),
                )
        except UploadKeyUnavailableExn as exn:
            _private_key, public_key = get_current_team_device_key(*team)
            if exn.writer_device_key_id == key_id_from_public(public_key):
                raise HistoryForgotten("its storage holds an upload that it signed and can't open") from exn
            raise

    def _uploader_owners(self, team, public_key) -> set[bytes]:
        """Whose computer signs with this key. Remembered until this team's records change here.

        Working it out takes longer the bigger the team, and a fetch reads many uploads.
        """
        _root, participant_hex, team_name = team
        files = (
            pathlib.Path(self.root_dir) / "Participants" / participant_hex / team_name / "Sync" / "core.db",
            pathlib.Path(device_local_db_path(self.root_dir, participant_hex)),
        )
        # Read before the answer, so a change during it makes the next read look again.
        state = [(stat.st_mtime_ns, stat.st_size) for stat in (path.stat() for path in files)]
        remembered = self._owners_of_keys.get(team[1:])
        if remembered is None or remembered[0] != state:
            remembered = self._owners_of_keys[team[1:]] = (state, {})
        owners = remembered[1]
        if public_key not in owners:
            owners[public_key] = get_uploader_owners(*team, public_key)
        return owners[public_key]

    def _device_local_db_path(self, ss_session: SmallSeaSession):
        return device_local_db_path(self.root_dir, ss_session.participant_id.hex())

    def _own_expected_publisher(self, ss_session: SmallSeaSession) -> bytes:
        teammate_id = self._self_teammate_id_for_session(ss_session)
        if teammate_id is None:
            raise ExpectedPublisherUnavailableExn(
                f"No local teammate identity for team {ss_session.team_name!r}"
            )
        return teammate_id

    def _device_public_keys_by_key_id(self, conn) -> dict[bytes, bytes]:
        if not self._table_exists(conn, "team_device"):
            raise OwnershipProjectionAbsentExn(
                "No accepted device-ownership projection for this session"
            )
        rows = conn.execute("SELECT device_key_id, public_key FROM team_device").fetchall()
        return {row[0]: row[1] for row in rows}

    def _team_db_path_for_session(self, ss_session: SmallSeaSession) -> str:
        if ss_session.team_name == "NoteToSelf":
            return str(ss_session.participant_path / "NoteToSelf" / "Sync" / "core.db")
        return str(
            ss_session.participant_path / ss_session.team_name / "Sync" / "core.db"
        )

    def _self_teammate_id_for_session(self, ss_session: SmallSeaSession) -> bytes | None:
        with attached_note_to_self_connection(
            self.root_dir,
            ss_session.participant_id.hex(),
        ) as conn:
            row = conn.execute(
                "SELECT self_in_team FROM team WHERE name = ?",
                (ss_session.team_name,),
            ).fetchone()
        return row[0] if row is not None else None

    def _current_team_device_public_key(
        self,
        ss_session: SmallSeaSession,
    ) -> bytes | None:
        with attached_note_to_self_connection(
            self.root_dir,
            ss_session.participant_id.hex(),
        ) as conn:
            row = conn.execute(
                """
                SELECT public_key
                FROM team_device_key
                WHERE team_id = ?
                ORDER BY created_at DESC, device_id DESC
                LIMIT 1
                """,
                (ss_session.team_id,),
            ).fetchone()
        return row[0] if row is not None else None

    def _select_teammate_berth_storage(
        self,
        conn,
        team_id: bytes,
        teammate_id: bytes,
        berth_id: bytes,
    ):
        return select_effective_teammate_berth_storage(
            teammate_id=teammate_id,
            berth_id=berth_id,
            announcements=self._load_teammate_berth_storage_announcements(
                conn,
                teammate_id,
                berth_id,
            ),
            certs=self._load_team_certificates(conn, team_id),
            team_id=team_id,
            device_public_keys_by_key_id=self._device_public_keys_by_key_id(conn),
        )

    def _require_own_storage_announcement(
        self,
        ss_session: SmallSeaSession,
        cloud: BerthCloudRecord,
    ) -> None:
        if ss_session.team_name == "NoteToSelf":
            return
        teammate_id = self._self_teammate_id_for_session(ss_session)
        if teammate_id is None:
            raise CloudAnnouncementMissingExn()
        conn = sqlite3.connect(self._team_db_path_for_session(ss_session))
        try:
            selection = self._select_teammate_berth_storage(
                conn,
                ss_session.team_id,
                teammate_id,
                ss_session.berth_id,
            )
        finally:
            conn.close()
        transport = selection.transport
        if (
            selection.status == "announced"
            and transport is not None
            and transport.protocol == cloud.protocol
            and transport.url == cloud.url
            and transport.location == cloud.location
            and transport.read_url == (cloud.read_url or "")
        ):
            return
        if self._has_current_device_storage_announcement(
            ss_session,
            teammate_id,
            cloud,
        ):
            return
        raise CloudAnnouncementMissingExn()

    def _has_current_device_storage_announcement(
        self,
        ss_session: SmallSeaSession,
        teammate_id: bytes,
        cloud: BerthCloudRecord,
    ) -> bool:
        signer_public_key = self._current_team_device_public_key(ss_session)
        if signer_public_key is None:
            return False
        signer_key_id = key_id_from_public(signer_public_key)
        conn = sqlite3.connect(self._team_db_path_for_session(ss_session))
        try:
            announcements = self._load_teammate_berth_storage_announcements(
                conn,
                teammate_id,
                ss_session.berth_id,
            )
        finally:
            conn.close()
        for announcement in announcements:
            if (
                announcement.protocol != cloud.protocol
                or announcement.url != cloud.url
                or announcement.location != cloud.location
                or announcement.read_url != (cloud.read_url or "")
                or announcement.signer_key_id != signer_key_id
            ):
                continue
            if verify_teammate_berth_storage_announcement_signature(
                announcement,
                signer_public_key,
            ):
                return True
        return False

    # ---- Notifications ----

    def _get_notification_service(self, ss_session):
        with attached_note_to_self_connection(
            self.root_dir, ss_session.participant_id.hex()
        ) as conn:
            row = conn.execute(
                """
                SELECT
                    ns.id,
                    ns.protocol,
                    ns.url,
                    nsc.access_key,
                    nsc.access_token
                FROM notification_service ns
                LEFT JOIN local.notification_service_credential nsc
                  ON nsc.notification_service_id = ns.id
                LIMIT 1
                """
            ).fetchone()
        if row is None:
            raise SmallSeaNotFoundExn("No notification service configured")
        return NotificationServiceRecord(*row)

    def _make_notification_adapter(self, ss_session):
        import hashlib

        ns = self._get_notification_service(ss_session)
        if ns.protocol == "ntfy":
            topic = "ss-" + ss_session.berth_id.hex()
            return SmallSeaNtfyAdapter(ns.url, topic)
        elif ns.protocol == "gotify":
            return SmallSeaGotifyAdapter(
                ns.url, ns.access_key, client_token=ns.access_token
            )
        else:
            raise SmallSeaBackendExn(f"Unsupported notification protocol: {ns.protocol}")

    def send_notification(self, session_hex, message, title=None):
        ss_session = self._lookup_session(session_hex)
        adapter = self._make_notification_adapter(ss_session)
        return adapter.publish(message, title)


def setup_logging(
    log_file="app.log",
    console_level=logging.INFO,
    file_level=logging.DEBUG,
    max_bytes=5 * 1024 * 1024,
    backup_count=3,
):
    # Create a root logger
    logger = logging.getLogger()
    logger.setLevel(logging.DEBUG)  # Capture everything, handlers will filter

    # Clear existing handlers (important for e.g. pytest or re-imports)
    if logger.hasHandlers():
        logger.handlers.clear()

    # Formatters
    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Console handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(console_level)
    console_handler.setFormatter(formatter)

    # File handler with rotation
    file_handler = RotatingFileHandler(
        log_file, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    file_handler.setLevel(file_level)
    file_handler.setFormatter(formatter)

    # Attach handlers
    logger.addHandler(console_handler)
    logger.addHandler(file_handler)

    # botocore's debug output includes request headers, and the Authorization
    # header names the account's access key ID.
    logging.getLogger("botocore").setLevel(logging.INFO)

    # These would log the internet addresses of teammates' computers, and httpx
    # the ID of a relay's key.
    for name in ("aioice", "aiortc", "httpx"):
        logging.getLogger(name).setLevel(logging.WARNING)

    return logger
