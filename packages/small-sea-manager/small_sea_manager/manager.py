import contextlib
import logging
import pathlib
import sqlite3
from dataclasses import dataclass
from typing import Literal, Optional

import anyio
import httpx

from cod_sync.protocol import CodSync as _AsyncCodSync
from cod_sync.async_repo import Repo as _AsyncRepo
from cod_sync.store import (
    BootstrapProxyStore as AsyncBootstrapProxyStore,
    CandidateInspectionStore as AsyncCandidateInspectionStore,
    LocalFolderStore as AsyncLocalFolderStore,
    ExplicitProxyStore as AsyncExplicitProxyStore,
    PeerSmallSeaStore as AsyncPeerSmallSeaStore,
    SmallSeaStore as AsyncSmallSeaStore,
)
from cod_sync.verify import VerificationError as _VerificationError
from cod_sync.repo import (
    Repo as _Repo,
    RepoError as _RepoError,
    RefDivergedError as _RefDivergedError,
)
from cod_sync.format import (
    LinkFormatError as _LinkFormatError,
    UnsupportedLinkVersionError as _UnsupportedLinkVersionError,
)
from cod_sync.protocol import (
    PARKED_REF_PREFIX as _PARKED_REF_PREFIX,
    ChainError as _ChainError,
    NoPublishedHeadError as _NoPublishedHeadError,
    PinIntegrationRequiredError as _PinIntegrationRequiredError,
)
from cod_sync.store import (
    ObjectNotFoundError as _ObjectNotFoundError,
    PeerStorageUnknownError as _StorePeerStorageUnknownError,
    PublicationNotAuthenticError as _StorePublicationNotAuthenticError,
    PublicationPendingError as _StorePublicationPendingError,
    StoreError as _StoreError,
)
from small_sea_client import client as _hub_client
from small_sea_client.client import (
    SmallSeaCloudStorageRequired,
    SmallSeaError,
    SmallSeaHubUnavailable,
)
from small_sea_manager.git_verification import core_history_verifier
from small_sea_manager import admission_events
from small_sea_manager import berth_source_decision
from small_sea_manager import git_signing
from small_sea_manager import invitation_snapshot
from small_sea_manager import note_to_self_sync
from small_sea_manager import own_devices
from small_sea_manager import provisioning
from small_sea_manager import storage_sign_in
from small_sea_manager import teammate_news
from small_sea_manager import upload_key_delivery
from small_sea_note_to_self.db import attached_note_to_self_connection

_CORE_APP = "SmallSeaCollectiveCore"
#: Providers a joining device can read NoteToSelf from; it has no credentials.
_BOOTSTRAP_PROTOCOLS = ("s3", "r2", "dropbox", "gdrive")
#: Of those, the ones it reads through the berth's recorded read URL.
_READ_URL_BOOTSTRAP_PROTOCOLS = ("r2", "dropbox", "gdrive")

#: The mode of every NoteToSelf Hub session the Manager opens (#270).
#: "encrypted" makes the Hub encrypt NoteToSelf with the participant's shared
#: key, and makes identity bootstrap read through a decrypting Hub session.
#: Encrypted mode refuses localfolder, the local testing backend, because the
#: Hub never handles it; tests that bootstrap over localfolder switch this to
#: "passthrough".
NOTE_TO_SELF_SESSION_MODE = "encrypted"

#: Timeouts for the Manager's async Hub calls. Generous on reads and writes,
#: because the Hub answers an upload or download only after the cloud
#: provider behind it does.
_HUB_TIMEOUT = httpx.Timeout(300.0, connect=5.0)
_LOG = logging.getLogger(__name__)

#: Hub `cloud_storage_required` reasons, mapped to the route reasons the
#: Manager speaks. Every one of them is retryable, but they do not share a
#: repair, so the two storage preconditions stay distinct: a missing location
#: is created by reconciling the route, while missing credentials have to be
#: supplied on the account itself. Neither is `storage_not_configured`, which
#: means no local storage account is registered at all.
ROUTE_REASON_BY_CLOUD_REASON = {
    "cloud_location_missing": "location_missing",
    "cloud_credentials_missing": "credentials_missing",
    "cloud_user_action_required": "user_action_required",
    "cloud_sign_in_required": "sign_in_required",
    "cloud_sign_in_unavailable": "sign_in_unavailable",
    "cloud_materialization_failed": "materialization_failed",
    "cloud_allocation_conflict": "allocation_conflict",
    # Neither is retryable. Both say the berth's placement is an open question
    # only a person can close, so they stay distinct from the preconditions
    # above rather than collapsing into `location_missing`.
    "berth_source_paused": "berth_source_paused",
    "berth_source_ambiguous": "berth_source_ambiguous",
}


#: Namespace for the durable device-local record of what was fetched from a
#: teammate's Core chain. Refs are the only truth here: no sidecar database,
#: watermark, or status column mirrors them.
CORE_PEER_REF_PREFIX = "refs/small-sea/core-peer"


def core_peer_latest_ref(teammate_id_hex: str) -> str:
    """The forward-only convenience ref for one teammate's Core chain.

    Named after the teammate, not a storage route: the chain belongs to the
    teammate and survives any replacement of the route it was read through.
    """
    return f"{CORE_PEER_REF_PREFIX}/{teammate_id_hex}/latest"


def core_peer_observation_ref(teammate_id_hex: str, link_uid: str) -> str:
    """The immutable ref recording one divergent observation of a teammate."""
    return f"{CORE_PEER_REF_PREFIX}/{teammate_id_hex}/observations/{link_uid}"


#: Namespace for what this device has fetched from a named placement
#: candidate of its own berth. Separate from the Core peer refs: a candidate is
#: a location of this participant's own berth, not a teammate's chain.
BERTH_SOURCE_REF_PREFIX = "refs/small-sea/berth-source"


def berth_source_candidate_ref(candidate_key: str) -> str:
    """The forward-only convenience ref for one inspected candidate."""
    return f"{BERTH_SOURCE_REF_PREFIX}/{candidate_key}/latest"


def berth_source_observation_ref(candidate_key: str, link_uid: str) -> str:
    """The immutable ref recording one verified observation of a candidate.

    Keyed by candidate as well as link, so two locations that publish the same
    head stay two observations rather than one.
    """
    return f"{BERTH_SOURCE_REF_PREFIX}/{candidate_key}/observations/{link_uid}"


class InvitationNotUploadedError(RuntimeError):
    """The inviter's storage doesn't hold the copy of Core that the invitation names."""


class CoreFetchError(Exception):
    """Base class for every failure of a teammate Core fetch."""


class TeammateNotFoundError(CoreFetchError):
    """This team's Core DB holds no such teammate."""


class CorePublicationMissingError(CoreFetchError):
    """The teammate's store publishes no Core chain yet."""


class PeerStorageUnknownError(CoreFetchError):
    """The Hub resolved no storage route for the teammate."""


class CorePublicationPendingError(CoreFetchError):
    """Local publication evidence needs resolution before this fetch can proceed.

    `missing_commit`, when known, is the Core commit this device needs from
    elsewhere. It is the publisher's claim, so only a hint about what to look for.
    So are `writer_device_key_id` and `key_label`, the computer that signed an
    upload that we can't open and the key that opens it.
    """

    def __init__(self, reason: str, detail: str, missing_commit: str | None = None,
                 unreadable_latest_head: str | None = None,
                 writer_device_key_id: str | None = None, key_label: str | None = None):
        self.reason = reason
        self.writer_device_key_id = writer_device_key_id
        self.key_label = key_label
        self.missing_commit = missing_commit
        self.unreadable_latest_head = unreadable_latest_head
        super().__init__(detail)


class CoreFetchRemoteError(CoreFetchError):
    """The Hub or the cloud provider behind it failed the read."""


class InvalidCoreChainError(CoreFetchError):
    """The fetched bytes are not a structurally valid Cod Sync chain."""


class CoreRefPersistenceError(CoreFetchError):
    """The local Git repository could not durably preserve the fetched source."""


@dataclass(frozen=True)
class TeammateCoreFetchResult:
    """What one explicit fetch of one teammate's Core chain observed.

    disposition is the convenience ref's outcome — "created", "advanced",
    "unchanged", or "stale" — or "divergent", where the ref was left alone and
    observation_ref_name durably names observed_head_sha instead.
    current_head_sha always names whatever latest_ref_name now holds.
    """

    disposition: str
    observed_head_sha: str
    current_head_sha: str
    latest_ref_name: str
    observation_ref_name: Optional[str] = None


@dataclass(frozen=True)
class CoreSourceHead:
    """One live parked head, derived from refs and ancestry at read time.

    Nothing here is stored state. Supersession is judged only within one
    logical source — one teammate, or this participant's own publications —
    so a head contained in a different teammate's history stays visible.
    contained_in_main says the local checkout already holds these commits; it
    does not say the state was integrated, and no field claims the fetched
    history is authored, admissible, or safe to adopt.
    """

    source_kind: Literal["teammate", "self_publication"]
    teammate_id: Optional[str]
    ref_name: str
    head_sha: str
    is_maximal: bool
    superseded_by_refs: tuple[str, ...]
    contained_in_main: bool


class AppSightingsRefresh(list):
    """List of current app-bootstrap prompts, with an optional cleanup warning.

    Behaves as a normal list so existing callers can iterate and index. The
    ``cleanup_warning`` attribute is non-None when any per-row clear or the
    stale prune call failed during the refresh. Web/UI layers should render
    the prompts and surface the warning together.
    """

    def __init__(self, prompts, *, cleanup_warning=None):
        super().__init__(prompts)
        self.cleanup_warning = cleanup_warning


def create_identity_join_request(root_dir, *, device_label=None):
    """Create a public join-request artifact for a blank installation."""
    return provisioning.create_identity_join_request(root_dir, device_label=device_label)


async def bootstrap_existing_identity(root_dir, welcome_bundle_b64, hub_port=11437, _http_client=None):
    """Bootstrap a blank installation into an existing identity."""
    prepared = provisioning.prepare_identity_bootstrap(root_dir, welcome_bundle_b64)
    bundle = prepared["bundle"]
    try:
        return await _fetch_and_finalize_identity_bootstrap(
            root_dir, prepared, hub_port=hub_port, _http_client=_http_client
        )
    finally:
        # Whatever the outcome, this attempt is over; a retry prepares again.
        provisioning.end_pending_identity_bootstrap(
            root_dir, bundle.participant_hex, prepared["attempt_secret"]
        )


async def _fetch_and_finalize_identity_bootstrap(root_dir, prepared, *, hub_port, _http_client):
    bundle = prepared["bundle"]
    sync_dir = pathlib.Path(prepared["sync_dir"])
    fetch_repo = _AsyncRepo(sync_dir / ".git", sync_dir)
    remote = bundle.remote_descriptor
    encrypted = NOTE_TO_SELF_SESSION_MODE == "encrypted"
    if remote["protocol"] == "localfolder" and encrypted:
        # The localfolder route reads the store directly, without the Hub,
        # which is where decryption happens.
        raise ValueError("Encrypted NoteToSelf bootstrap does not support localfolder remotes yet")
    if remote["protocol"] == "localfolder":
        try:
            store = AsyncLocalFolderStore(remote["url"])
        except _StoreError as exc:
            raise ValueError(f"Invalid localfolder remote path: {remote['url']}") from exc
        result = await _AsyncCodSync(fetch_repo, store).fetch()
    else:
        # Reach the same Hub a TeamManager built from these arguments would.
        base_url = (
            str(getattr(_http_client, "base_url", "") or "")
            or f"http://127.0.0.1:{hub_port}"
        )
        transport = _hub_client.async_transport_for(_http_client, base_url)
        async with httpx.AsyncClient(
            base_url=base_url, transport=transport, timeout=_HUB_TIMEOUT
        ) as http:
            if encrypted:
                # The Hub takes the remote, publication context and expiry
                # from the pending join prepare_identity_bootstrap recorded,
                # and requires this attempt's secret.
                bootstrap_token = await _hub_client.create_bootstrap_session(
                    http,
                    participant_hex=bundle.participant_hex,
                    attempt_secret_hex=prepared["attempt_secret"].hex(),
                )
            else:
                bootstrap_token = await _hub_client.create_bootstrap_session(
                    http,
                    protocol=remote["protocol"],
                    url=remote["url"],
                    bucket=remote["bucket"],
                    expires_at=bundle.expires_at,
                )
            store = AsyncBootstrapProxyStore(bootstrap_token, http)
            result = await _AsyncCodSync(fetch_repo, store).fetch()

    outcome = note_to_self_sync.adopt_fetched_source(
        root_dir,
        bundle.participant_hex,
        _Repo(sync_dir / ".git", sync_dir),
        result.observed_head,
        result.link_uid,
    )
    if outcome.outcome != "integrated":
        raise ValueError(outcome.detail or "the fetched NoteToSelf source was refused")
    return provisioning.finalize_identity_bootstrap(root_dir, prepared)


class TeamManager:
    """Business logic for team management operations.

    Reads team/teammate/invitation data directly from the local SQLite DB.
    Hub sessions are used only for cloud sync operations.
    """

    def __init__(self, root_dir, participant_hex, hub_port=11437, _http_client=None, new_team_apps=()):
        """new_team_apps names the apps to turn on in a team made here, and to register when joining one."""
        self.new_team_apps = tuple(new_team_apps)
        self.root_dir = pathlib.Path(root_dir)
        self.participant_hex = participant_hex
        provisioning.assert_identity_bootstrap_trusted(self.root_dir, self.participant_hex)
        provisioning.migrate_participant_team_dbs(self.root_dir, self.participant_hex)
        # An injected client may point at a Hub on another port; the async
        # methods must reach the same Hub.
        injected_url = str(getattr(_http_client, "base_url", "") or "")
        self._hub_base_url = injected_url or f"http://127.0.0.1:{hub_port}"
        # A test that injects a client for the Hub gets the same Hub for the
        # async methods: a TestClient's app, called in-process on the
        # caller's loop, or a transport that also serves async requests.
        self._async_transport = _hub_client.async_transport_for(_http_client, self._hub_base_url)
        # One push or route change at a time per team; see _team_lock.
        self._team_locks: dict[str, anyio.Lock] = {}
        # NoteToSelf push and refresh run one at a time: each reads the adopted
        # signal count before awaiting the Hub and writes it afterwards, so an
        # overlapping call could move it backwards.
        self._note_to_self_lock = anyio.Lock()
        # Tokens of confirmed sessions, keyed by (team, mode).
        self._sessions: dict[tuple[str, str], str] = {}
        # Set, and replaced by a new one, each time a session is confirmed.
        self.session_confirmed = anyio.Event()
        # Pending PIN requests awaiting confirmation, keyed by (team, mode).
        self._pending: dict[tuple[str, str], str] = {}
        self._sign_ins = storage_sign_in.SignIns()
        # How many session requests have started for (team, mode). A Hub
        # response changes the cached state only if no newer request started
        # while it was awaited.
        self._session_requests: dict[tuple[str, str], int] = {}

    # ------------------------------------------------------------------ #
    # Session state management
    # ------------------------------------------------------------------ #

    def set_session(self, team: str, token: str, mode: str = "encrypted") -> None:
        """Store a confirmed session token for (team, mode)."""
        key = (team, mode)
        self._sessions[key] = token
        self._pending.pop(key, None)
        self.session_confirmed.set()
        self.session_confirmed = anyio.Event()

    def clear_session(self, team: str, mode: str = "encrypted") -> None:
        """Remove the confirmed session for (team, mode)."""
        self._sessions.pop((team, mode), None)

    def set_pending(self, team: str, pending_id: str, mode: str = "encrypted") -> None:
        """Record a pending PIN request for (team, mode)."""
        self._pending[(team, mode)] = pending_id

    def clear_pending(self, team: str, mode: str = "encrypted") -> None:
        self._pending.pop((team, mode), None)

    def session_state(self, team: str, mode: str = "encrypted") -> str:
        """Return 'active', 'pending', or 'none' for the given (team, mode)."""
        key = (team, mode)
        if key in self._sessions:
            return "active"
        if key in self._pending:
            return "pending"
        return "none"

    def get_pending_id(self, team: str, mode: str = "encrypted") -> str | None:
        return self._pending.get((team, mode))

    def connected_teams(self) -> list[str]:
        """Teams with a confirmed session, which background work may use without asking for a PIN."""
        return [team for team, mode in self._sessions if mode == "encrypted" and team != "NoteToSelf"]

    def note_to_self_token_if_active(self) -> str | None:
        """Return the confirmed NoteToSelf session token, or None.

        Listing and deleting this participant's Hub sessions requires this
        session, per the Hub's #282 shortcut.
        """
        return self._sessions.get(("NoteToSelf", NOTE_TO_SELF_SESSION_MODE))

    async def request_session(self, team: str, mode: str, client_name: str) -> None:
        """Ask the Hub for a session for (team, mode).

        In auto-approve mode the session is confirmed at once. Otherwise the
        Hub shows the person a PIN, and the request waits for confirm_session.
        If a newer request for (team, mode) starts before the Hub answers,
        this answer is not recorded.

        Starting a request drops any older pending PIN request, so if this
        one fails, nothing is pending and the person can request again.
        """
        key = (team, mode)
        started = self._session_requests.get(key, 0) + 1
        self._session_requests[key] = started
        self.clear_pending(team, mode)
        async with self._hub_http() as http:
            session, pending_id = await _hub_client.start_session(
                http, self.participant_hex, _CORE_APP, team, client_name, mode=mode
            )
        if self._session_requests[key] != started:
            return
        if session is not None:
            self.set_session(team, session.token, mode=mode)
        else:
            self.set_pending(team, pending_id, mode=mode)

    async def confirm_session(self, team: str, pin: str, mode: str = "encrypted") -> None:
        """Confirm the pending session for (team, mode) with the PIN the Hub showed.

        Only the newest request's PIN can be confirmed. Starting a request
        drops the older pending ID, so while nothing is pending this does
        nothing. If a newer request starts while the Hub is confirming, the
        newer request stays current and this confirmation is not recorded.
        """
        key = (team, mode)
        started = self._session_requests.get(key, 0)
        pending_id = self.get_pending_id(team, mode)
        if pending_id is None:
            return
        async with self._hub_http() as http:
            session = await _hub_client.confirm_session(http, pending_id, pin)
        if (
            self._session_requests.get(key, 0) == started
            and self.get_pending_id(team, mode) == pending_id
        ):
            self.set_session(team, session.token, mode=mode)

    async def resend_notification(self, team: str, mode: str = "encrypted") -> None:
        """Ask the Hub to show the PIN for (team, mode) again, if one is pending, or a new PIN if it expired."""
        pending_id = self.get_pending_id(team, mode)
        if pending_id:
            try:
                async with self._hub_http() as http:
                    await _hub_client.resend_notification(http, pending_id)
            except _hub_client.SmallSeaNotFound:
                await self.request_session(team, mode, "ManagerUI")

    async def other_hub_sessions(self) -> list[dict] | None:
        """List this participant's confirmed Hub sessions other than this Manager's.

        None means there is no active NoteToSelf session to ask with.
        """
        token = self.note_to_self_token_if_active()
        if token is None:
            return None
        async with self._hub_http() as http:
            session = _hub_client.SmallSeaSession(http, token)
            own_id = (await session.session_info())["session_id"]
            sessions = await session.list_sessions()
        # Hide only this Manager's current session. Older Manager sessions
        # stay listed: confirmed sessions never expire, so they pile up.
        return [s for s in sessions if s["id"] != own_id]

    async def delete_hub_session(self, session_id: str) -> None:
        """Delete one of this participant's confirmed Hub sessions.

        Needs an active NoteToSelf session; without one this does nothing.
        """
        token = self.note_to_self_token_if_active()
        if token is None:
            return
        async with self._hub_http() as http:
            await _hub_client.SmallSeaSession(http, token).delete_session(session_id)

    def _team_lock(self, team_name: str) -> anyio.Lock:
        """The lock that lets one push or route change run at a time per team.

        Each of them commits core.db in the team repo, and two Git commits
        at once would collide on index.lock.
        """
        return self._team_locks.setdefault(team_name, anyio.Lock())

    def _hub_http(self, timeout: httpx.Timeout = _HUB_TIMEOUT) -> httpx.AsyncClient:
        """A new async HTTP client for the Hub.

        Each async method opens its own and closes it before returning, so
        no connection outlives the call or the event loop that made it.
        """
        return httpx.AsyncClient(
            base_url=self._hub_base_url,
            transport=self._async_transport,
            timeout=timeout,
        )

    async def _hub_session(
        self, http: httpx.AsyncClient, team: str, mode: str = "encrypted"
    ) -> _hub_client.SmallSeaSession:
        """A session for (team, mode) on http.

        Uses the confirmed session if there is one, such as from the PIN flow.
        Otherwise asks the Hub for one. If the Hub wants a PIN, the request
        stays pending, so that the page can take the PIN, and this raises
        SmallSeaError. While a PIN is awaited, it asks for no other.
        """
        key = (team, mode)
        cached = self._sessions.get(key)
        if cached is not None:
            return _hub_client.SmallSeaSession(http, cached)
        if key not in self._pending:
            started = self._session_requests.get(key, 0) + 1
            self._session_requests[key] = started
            session, pending_id = await _hub_client.start_session(
                http, self.participant_hex, _CORE_APP, team, "TeamManager", mode=mode
            )
            if session is not None:
                return session
            if self._session_requests[key] == started:
                self.set_pending(team, pending_id, mode=mode)
        raise SmallSeaError(f"Connecting to {team} needs the PIN that the Hub showed")

    def get_nickname(self):
        """Return the participant's first nickname, or a short hex fallback."""
        return provisioning.get_nickname(self.root_dir, self.participant_hex)

    def _cloud(self):
        """Return the participant's primary cloud storage config dict."""
        return provisioning.get_cloud_storage(self.root_dir, self.participant_hex)

    def _note_to_self_repo_dir(self) -> pathlib.Path:
        return self.root_dir / "Participants" / self.participant_hex / "NoteToSelf" / "Sync"

    def _note_to_self_repo(self) -> _Repo:
        repo_dir = self._note_to_self_repo_dir()
        return _Repo(repo_dir / ".git", repo_dir)

    async def _note_to_self_remote_descriptor(self) -> dict:
        cloud = self._cloud()
        if cloud["protocol"] == "localfolder":
            return {
                "protocol": "localfolder",
                "url": cloud["url"],
            }
        async with self._hub_http() as http:
            nts_session = await self._hub_session(http, "NoteToSelf", mode=NOTE_TO_SELF_SESSION_MODE)
            session_info = await nts_session.session_info()
            berth_id = session_info["berth_id"]
            allocation = provisioning.get_berth_cloud_allocation_for_berth(
                self.root_dir,
                self.participant_hex,
                berth_id,
            )
            if allocation is None:
                try:
                    allocation = provisioning.add_berth_cloud_allocation_by_berth_id(
                        self.root_dir,
                        self.participant_hex,
                        berth_id,
                        cloud["id"],
                    )
                except provisioning.DriveIdsRequired as exn:
                    drive_ids = await nts_session.drive_ids(exn.cloud_storage_id_hex)
                    allocation = provisioning.add_berth_cloud_allocation_by_berth_id(
                        self.root_dir, self.participant_hex, berth_id, cloud["id"],
                        drive_ids={"cloud_storage_id": exn.cloud_storage_id_hex, **drive_ids},
                    )
            # The allocation, not the first registered account, says which
            # provider holds NoteToSelf; every descriptor field comes from it.
            if allocation["protocol"] not in _BOOTSTRAP_PROTOCOLS:
                raise ValueError(
                    f"Unsupported identity bootstrap provider: {allocation['protocol']}"
                )
            if allocation["protocol"] in _READ_URL_BOOTSTRAP_PROTOCOLS:
                # The joining device has no credentials yet. R2 refuses
                # anonymous reads through its S3 API, and Dropbox and Drive
                # serve objects anonymously only through the berth's index.
                # Storage setup records the read URL (R2's public domain, or
                # the index's URL) on the allocation. NoteToSelf objects are
                # encrypted, so the URL exposes which objects exist and when
                # they change, not their contents.
                await nts_session.ensure_cloud_ready()
                allocation = provisioning.get_berth_cloud_allocation_for_berth(
                    self.root_dir, self.participant_hex, berth_id,
                )
        descriptor = {
            "protocol": allocation["protocol"],
            "url": allocation["url"],
            "bucket": allocation["location"],
        }
        if allocation["protocol"] in _READ_URL_BOOTSTRAP_PROTOCOLS:
            if not allocation.get("read_url"):
                raise ValueError("Storage setup recorded no read URL for the NoteToSelf berth")
            descriptor["read_url"] = allocation["read_url"]
        return descriptor

    async def _ensure_note_to_self_adopted_count(self, session) -> tuple[bytes, int]:
        berth_id = bytes.fromhex((await session.session_info())["berth_id"])
        adopted = provisioning.get_note_to_self_adopted_signal_count(
            self.root_dir, self.participant_hex, berth_id
        )
        if adopted is None:
            adopted = (await session.watch_notifications(timeout=0))["own_count"]
            provisioning.set_note_to_self_adopted_signal_count(
                self.root_dir, self.participant_hex, berth_id, adopted
            )
        return berth_id, adopted

    async def push_note_to_self(self):
        """Push the NoteToSelf Sync repo to the participant's cloud bucket.

        Commits any outstanding changes to core.db before pushing so that
        NoteToSelf mutations (e.g. new team rows from create_team) are included
        in the push without requiring callers to commit explicitly.

        "Outstanding" is a row difference, not a byte difference: adoption
        applies rows to the live database instead of checking out a blob, so a
        logically clean database can differ from HEAD byte-wise, and committing
        that would publish a head holding no change. The comparison and the
        commit run under one writer reservation, which is released before any
        Hub I/O, so the committed bytes are one stable SQLite state and no Hub
        write can land inside Git's read of the file.
        """
        async with self._note_to_self_lock:
            await self._push_note_to_self_locked()

    async def _push_note_to_self_locked(self):
        async with self._hub_http() as http:
            session = await self._hub_session(http, "NoteToSelf", mode=NOTE_TO_SELF_SESSION_MODE)
            berth_id, adopted = await self._ensure_note_to_self_adopted_count(session)
            try:
                provisioning._auto_allocate_berth_cloud_if_available(
                    self.root_dir, self.participant_hex, berth_id
                )
            except provisioning.DriveIdsRequired as exn:
                drive_ids = await session.drive_ids(exn.cloud_storage_id_hex)
                provisioning._auto_allocate_berth_cloud_if_available(
                    self.root_dir, self.participant_hex, berth_id,
                    drive_ids={"cloud_storage_id": exn.cloud_storage_id_hex, **drive_ids},
                )
            await session.ensure_cloud_ready()
            repo_dir = self._note_to_self_repo_dir()
            nts_repo = git_signing.nts_signed_repo(
                self.root_dir, self.participant_hex, _Repo(repo_dir / ".git", repo_dir)
            )
            # The commit stays synchronous: nothing may await while the
            # reservation is held, or another task's SQLite write would block
            # the event loop until the reservation's timeout.
            with note_to_self_sync.write_reservation(
                self.root_dir, self.participant_hex
            ) as conn:
                if note_to_self_sync.live_differs_from_head(nts_repo, conn):
                    nts_repo.commit_paths(["core.db"], "Update NoteToSelf")
            store = AsyncSmallSeaStore(session.token, http)
            result = await _AsyncCodSync(_AsyncRepo(repo_dir / ".git", repo_dir), store).publish()
        if result.disposition != "published":
            # already_present sends no Hub notification, so there is no new
            # self-signal for the adopted baseline to catch up to. That holds
            # whether the stored head equals this one or already descends from
            # it: the incoming gap is refresh_note_to_self's business.
            return
        provisioning.set_note_to_self_adopted_signal_count(
            self.root_dir,
            self.participant_hex,
            berth_id,
            adopted + 1,
        )

    async def refresh_note_to_self(self):
        """Fetch and adopt shared NoteToSelf updates through the Hub transport.

        Adoption runs on the same path as explicit integration, so no refresh
        can leave a conflicted core.db in the work tree, and a refusal reports
        itself instead of stranding a half-merged database.

        The fetched head is preserved under its immutable parked ref before the
        live database is touched. Dying before that ref exists has changed
        nothing and a later refresh refetches; once it exists, recovery is
        entirely local.
        """
        async with self._note_to_self_lock:
            return await self._refresh_note_to_self_locked()

    async def _refresh_note_to_self_locked(self):
        repo_dir = self._note_to_self_repo_dir()
        repo = _Repo(repo_dir / ".git", repo_dir)
        async with self._hub_http() as http:
            session = await self._hub_session(http, "NoteToSelf", mode=NOTE_TO_SELF_SESSION_MODE)
            berth_id, adopted = await self._ensure_note_to_self_adopted_count(session)
            store = AsyncSmallSeaStore(session.token, http)
            # Snapshot the berth counter BEFORE the fetch so the adopted baseline
            # only advances to state we've actually incorporated. Reading the
            # counter after the merge could observe a later push (counter N+1 or
            # N+2) that this device has not yet fetched, causing that push to be
            # silently skipped on the next watch/refresh cycle.
            pre_fetch_count = max(adopted, (await session.watch_notifications(timeout=0))["own_count"])
            result = await _AsyncCodSync(_AsyncRepo(repo_dir / ".git", repo_dir), store).fetch()
        outcome = note_to_self_sync.adopt_fetched_source(
            self.root_dir,
            self.participant_hex,
            repo,
            result.observed_head,
            result.link_uid,
        )
        if outcome.outcome in ("integrated", "already_contained"):
            # Only state this device actually incorporated moves the baseline.
            provisioning.set_note_to_self_adopted_signal_count(
                self.root_dir,
                self.participant_hex,
                berth_id,
                pre_fetch_count,
            )
        return {
            "berth_id": berth_id.hex(),
            "adopted_count": provisioning.get_note_to_self_adopted_signal_count(
                self.root_dir, self.participant_hex, berth_id
            ),
            "integration": outcome,
            "teams": self.list_known_teams(),
        }

    def note_to_self_conflict_status(self) -> list:
        """Every outstanding stored NoteToSelf head, read from refs only.

        Makes no Hub contact, so a freshly started Manager can offer the
        integration without a session and without remembering anything.
        """
        return note_to_self_sync.outstanding_sources(self._note_to_self_repo())

    def integrate_note_to_self(self):
        """Combine outstanding stored NoteToSelf heads into local state."""
        return note_to_self_sync.integrate(
            self.root_dir, self.participant_hex, self._note_to_self_repo()
        )

    def list_cloud_storage(self):
        """Return all cloud storage configs as a list of dicts."""
        return provisioning.list_cloud_storage(self.root_dir, self.participant_hex)

    def add_cloud_storage(self, protocol, url, access_key=None, secret_key=None,
                          client_id=None, client_secret=None,
                          refresh_token=None, access_token=None, token_expiry=None):
        """Add a cloud storage configuration."""
        provisioning.add_cloud_storage(
            self.root_dir, self.participant_hex,
            protocol=protocol, url=url,
            access_key=access_key, secret_key=secret_key,
            client_id=client_id, client_secret=client_secret,
            refresh_token=refresh_token, access_token=access_token,
            token_expiry=token_expiry,
        )

    def remove_cloud_storage(self, storage_id_hex):
        """Remove a cloud storage config by its hex ID."""
        provisioning.remove_cloud_storage(self.root_dir, self.participant_hex, storage_id_hex)

    def connect_cloud_storage_credentials(
        self, storage_id_hex, access_key=None, secret_key=None,
        client_secret=None, refresh_token=None, access_token=None,
        token_expiry=None,
    ):
        """Save this device's credentials for an already registered account.

        Device-local only: the account, its berth allocations, and its
        announcements are unchanged, and nothing is published. The supplied
        credentials replace any existing ones completely.
        """
        provisioning.connect_cloud_storage_credentials(
            self.root_dir, self.participant_hex, storage_id_hex,
            access_key=access_key, secret_key=secret_key,
            client_secret=client_secret, refresh_token=refresh_token,
            access_token=access_token, token_expiry=token_expiry,
        )

    def begin_sign_in(self, protocol: str, port: int, storage_id_hex: str | None = None) -> str:
        """The address where the person's browser signs in to a provider, before coming back to this port.

        storage_id_hex names an account that is already registered, such as
        one from another of this person's devices. Without it, the sign-in
        registers an account, unless that one is registered already.
        """
        provider = storage_sign_in.PROVIDERS[protocol]
        # Finishing needs the Hub, so find out now, not after the person has signed in.
        if self.note_to_self_token_if_active() is None:
            raise ValueError("Connect to the Hub first, with the button at the top left.")
        app = provider.app()
        if storage_id_hex is not None:
            account = self._account(provider, storage_id_hex)
            if account["account_id"] is None:
                raise ValueError(
                    f"Small Sea doesn't know which {provider.name} this account was. "
                    f"Use Connect {provider.name} to add it as a new one.")
            if account["client_id"] and (app is None or account["client_id"] != app.client_id):
                # A secret belongs to one app, so an app that needs one can't be used without its own.
                app = None if app is None or app.client_secret else storage_sign_in.App(account["client_id"])
        if app is None:
            raise ValueError(f"This copy of Small Sea can't sign in to {provider.name}, because it lacks the app's ID.")
        return self._sign_ins.begin(storage_sign_in.SignIn(
            provider, app, f"http://localhost:{port}{provider.return_path}", storage_id_hex))

    async def finish_sign_in(self, protocol: str, state: str, code: str) -> str:
        """Store the credentials for a sign-in that the browser has come back from. Returns the account's ID.

        Raises ValueError, and stores nothing, if this Manager didn't begin it
        or if the person signed in to a different account than the one it was for.
        """
        sign_in = self._sign_ins.take(state)
        provider, app = sign_in.provider, sign_in.app
        if provider.protocol != protocol:
            raise ValueError("That sign-in was for another provider. Start it again.")
        async with self._hub_http() as http:
            session = await self._hub_session(http, "NoteToSelf", mode=NOTE_TO_SELF_SESSION_MODE)
            got = await session.finish_sign_in(
                protocol, app.client_id, app.client_secret, code, sign_in.verifier, sign_in.redirect_uri)
        account_id = got.pop("account_id")
        got["client_secret"] = app.client_secret
        if sign_in.storage_id is not None:
            account = self._account(provider, sign_in.storage_id)
            if account["account_id"] != account_id:
                raise ValueError(
                    f"You signed in to a different {provider.name} account than the one that holds your files. "
                    f"Nothing was changed. {provider.use_another}")
        else:
            account = next((a for a in self.list_cloud_storage() if a["account_id"] == account_id
                            and a["protocol"] == protocol and a["client_id"] == app.client_id), None)
        if account is not None:
            self.connect_cloud_storage_credentials(account["id"], **got)
            return account["id"]
        return provisioning.add_cloud_storage(
            self.root_dir, self.participant_hex, protocol=protocol, url=provider.url,
            client_id=app.client_id, account_id=account_id, **got)

    def _account(self, provider, storage_id_hex: str) -> dict:
        for account in self.list_cloud_storage():
            if account["id"] == storage_id_hex and account["protocol"] == provider.protocol:
                return account
        raise ValueError(f"That {provider.name} account isn't registered any more.")

    async def check_cloud_storage(self, storage_id_hex: str) -> dict:
        """Have the Hub try writing and reading on an account, as its owner and as a teammate.

        Returns {"failed": None}, or the step that failed and a "detail".
        """
        async with self._hub_http() as http:
            session = await self._hub_session(http, "NoteToSelf", mode=NOTE_TO_SELF_SESSION_MODE)
            return await session.check_cloud_storage(storage_id_hex)

    def disconnect_cloud_storage_credentials(self, storage_id_hex):
        """Delete this device's credentials for a registered account.

        The participant's account stays registered and allocated; only this
        device stops being able to reach it.
        """
        provisioning.disconnect_cloud_storage_credentials(
            self.root_dir, self.participant_hex, storage_id_hex
        )

    # --- Team CRUD ---

    def create_team(self, team_name):
        """Create a new team, with this Manager's new_team_apps turned on.

        Turning an app on now, before anyone is invited, matters: a teammate
        gets signed permission for each app only when they join.
        """
        result = provisioning.create_team(self.root_dir, self.participant_hex, team_name)
        for app_name in self.new_team_apps:
            self.register_app_for_participant(app_name)
            self.activate_app_for_team(team_name, app_name)
        return result

    def list_teams(self):
        """List all teams the current participant belongs to."""
        return self.list_known_teams()

    def list_known_teams(self):
        """List teams known from shared NoteToSelf, whether or not joined locally."""
        teams = provisioning.list_teams(self.root_dir, self.participant_hex)
        for team in teams:
            team["joined_locally"] = provisioning.has_local_team_clone(
                self.root_dir,
                self.participant_hex,
                team["name"],
            )
        return teams

    def get_team(self, team_name):
        """Get details for a specific team."""
        joined_locally = provisioning.has_local_team_clone(
            self.root_dir, self.participant_hex, team_name
        )
        if not joined_locally:
            return {
                "name": team_name,
                "joined_locally": False,
                "teammates": [],
                "invitations": [],
                "admission_events": [],
                "viewer_is_steward": False,
                "self_in_team": None,
            }
        teammates = provisioning.list_teammates(self.root_dir, self.participant_hex, team_name)
        invitations = provisioning.list_invitations(self.root_dir, self.participant_hex, team_name)
        self_in_team = provisioning.get_self_in_team(
            self.root_dir,
            self.participant_hex,
            team_name,
        )
        viewer_is_steward = False
        if self_in_team is not None:
            for teammate in teammates:
                if teammate["id"] != self_in_team:
                    continue
                roles = teammate.get("berth_roles", [])
                viewer_is_steward = any(role["role"] == "read-write" for role in roles)
                break
        return {
            "name": team_name,
            "joined_locally": True,
            "teammates": teammates,
            "invitations": invitations,
            "admission_events": admission_events.list_admission_events(
                self.root_dir,
                self.participant_hex,
                team_name,
                self_teammate_id_hex=self_in_team,
                viewer_is_steward=viewer_is_steward,
            ),
            "viewer_is_steward": viewer_is_steward,
            "self_in_team": self_in_team,
        }

    async def known_apps(self, team_name):
        """Return Core registered apps and names ever granted by this Hub.

        Asks the Hub only when a NoteToSelf session is already confirmed.
        """
        core_path = (
            self.root_dir / "Participants" / self.participant_hex
            / team_name / "Sync" / "core.db"
        )
        with contextlib.closing(sqlite3.connect(str(core_path))) as conn:
            registered_names = {
                row[0] for row in conn.execute("SELECT name FROM app")
            }

        names = {name: {"app_name": name, "sources": ["registered"]}
                 for name in registered_names}
        grants = []
        if self.note_to_self_token_if_active() is not None:
            async with self._hub_http() as http:
                session = await self._hub_session(http, "NoteToSelf", mode=NOTE_TO_SELF_SESSION_MODE)
                grants = await session.list_granted_apps()
        for grant in grants:
            if grant["team_name"] != team_name:
                continue
            entry = names.setdefault(
                grant["app_name"],
                {"app_name": grant["app_name"], "sources": []},
            )
            if "granted" not in entry["sources"]:
                entry["sources"].append("granted")
        return sorted(names.values(), key=lambda item: item["app_name"])

    def delete_team(self, team_name):
        """Delete a team. Must be a steward."""
        raise NotImplementedError("delete_team")

    # --- Teammates ---

    def list_teammates(self, team_name):
        """List teammates of a team."""
        return provisioning.list_teammates(self.root_dir, self.participant_hex, team_name)

    def remove_teammate(self, team_name, teammate):
        """Remove a teammate from a team. Must be a steward."""
        return provisioning.remove_teammate(
            self.root_dir,
            self.participant_hex,
            team_name,
            teammate,
        )

    def publish_teammate_berth_storage_announcement(self, team_name, berth_id, allocation):
        """Publish this teammate's storage location for one berth."""
        team = provisioning._team_row(self.root_dir, self.participant_hex, team_name)
        return provisioning.publish_teammate_berth_storage_announcement(
            self.root_dir,
            self.participant_hex,
            team_name,
            team[1],
            berth_id,
            allocation,
        )

    def set_teammate_role(self, team_name, teammate, role):
        """Set a teammate's role (steward or contributor)."""
        if role not in ("steward", "contributor"):
            raise ValueError(f"Unknown role: {role}. Must be 'steward' or 'contributor'.")
        raise NotImplementedError("set_teammate_role")

    # --- Invitations ---

    def create_invitation(self, team_name, invitee_label=None, role="steward"):
        """Create an invitation token for someone to join a team.

        `role` is the UI preset (steward/contributor); it is translated to the
        per-berth mode-plan expansion rule at this boundary.
        """
        cloud = provisioning.get_cloud_storage(self.root_dir, self.participant_hex)
        return provisioning.create_invitation(
            self.root_dir, self.participant_hex, team_name, cloud,
            invitee_label=invitee_label,
            mode_plan=provisioning.mode_plan_for_preset(role),
        )

    async def upload_invitation_snapshots(self, team_name) -> None:
        """Upload the locked copy of Core for each open invitation that is still waiting for it.

        If the invitation was revoked, has expired or can't be used for another
        reason, delete the waiting copy instead.
        """
        folder = provisioning.invitation_snapshots_to_upload(
            self.root_dir, self.participant_hex, team_name)
        waiting = sorted(folder.iterdir()) if folder.exists() else []
        if not waiting:
            return
        still_open = {
            invitation["id"]
            for invitation in provisioning.list_invitations(self.root_dir, self.participant_hex, team_name)
            if invitation["status"] in ("awaiting_invitee", "awaiting_quorum")
        }
        for path in waiting:
            if path.name not in still_open:
                path.unlink(missing_ok=True)
        waiting = [path for path in waiting if path.name in still_open]
        if not waiting:
            return
        async with self._hub_http() as http:
            session = await self._hub_session(http, team_name)
            await session.ensure_cloud_ready()
            for path in waiting:
                await session.upload_invitation_snapshot(path.name, path.read_bytes())
                path.unlink(missing_ok=True)

    def identity_join_auth_string(self, join_request_artifact_b64):
        """The auth string to show the person before they authorize a join request."""
        return provisioning.identity_join_auth_string(join_request_artifact_b64)

    async def authorize_identity_join(
        self, join_request_artifact_b64, confirmed_auth_string, *, expires_in_seconds=600
    ):
        """Admit a new device into this participant's NoteToSelf identity.

        `confirmed_auth_string` is the string the person confirmed matches the
        one the joining device shows. Nothing is recorded, published or issued
        unless it is this request's own auth string.
        """
        provisioning.require_confirmed_identity_join(
            join_request_artifact_b64, confirmed_auth_string
        )
        # Checked here because the bundle is issued only after the admission
        # is recorded and published.
        if expires_in_seconds <= 0:
            raise ValueError("expires_in_seconds must be positive")
        remote_descriptor = await self._note_to_self_remote_descriptor()
        if remote_descriptor["protocol"] == "localfolder" and NOTE_TO_SELF_SESSION_MODE == "encrypted":
            # Refused before admission changes anything: the localfolder
            # admission push and the joining device's first fetch both go
            # around the Hub, which is where NoteToSelf is encrypted.
            raise ValueError("Encrypted NoteToSelf bootstrap does not support localfolder remotes yet")
        await provisioning.admit_identity_join_device(
            self.root_dir,
            self.participant_hex,
            join_request_artifact_b64,
            remote_descriptor=remote_descriptor,
        )
        if remote_descriptor["protocol"] != "localfolder":
            # Every call publishes, not only the one that admitted the device:
            # an earlier call may still be publishing, or may have failed, and
            # the joining device fetches the stored history, which must already
            # hold its admission. When it does, this returns already_present.
            await self.push_note_to_self()
        # Sign after publishing, so waiting on the push does not use up the
        # bundle's lifetime.
        return provisioning.issue_welcome_bundle(
            self.root_dir,
            self.participant_hex,
            join_request_artifact_b64,
            remote_descriptor=remote_descriptor,
            expires_in_seconds=expires_in_seconds,
        )

    def prepare_linked_device_team_join(self, team_name):
        """Prepare the joining-device side of same-teammate encrypted team bootstrap."""
        return provisioning.prepare_linked_device_team_join(
            self.root_dir,
            self.participant_hex,
            team_name,
        )

    def create_linked_device_bootstrap(self, team_name, join_request_bundle):
        """Authorize a linked-device encrypted team bootstrap."""
        return provisioning.create_linked_device_bootstrap(
            self.root_dir,
            self.participant_hex,
            team_name,
            join_request_bundle,
        )

    def finalize_linked_device_bootstrap(self, team_name, bootstrap_bundle):
        """Finalize the joining-device side of encrypted team bootstrap."""
        return provisioning.finalize_linked_device_bootstrap(
            self.root_dir,
            self.participant_hex,
            team_name,
            bootstrap_bundle,
        )

    def list_invitations(self, team_name):
        """List invitations for a team."""
        return provisioning.list_invitations(self.root_dir, self.participant_hex, team_name)

    def revoke_invitation(self, team_name, invitation_id):
        """Revoke a pending invitation."""
        provisioning.revoke_invitation(
            self.root_dir, self.participant_hex, team_name, invitation_id
        )

    def dismiss_admission_event(self, team_name, event_type, artifact_id_hex):
        """Dismiss an admission event locally for this team clone."""
        admission_events.AdmissionEventType(event_type)
        bytes.fromhex(artifact_id_hex)
        provisioning.dismiss_admission_event(
            self.root_dir,
            self.participant_hex,
            team_name,
            event_type,
            artifact_id_hex,
        )

    async def refresh_app_sightings(self):
        """Read Hub app-bootstrap sightings, clear resolved rows, prune stale.

        For each sighting in the listed snapshot:
          - evaluate ``current_app_sighting_prompt`` first (before disposition)
          - if the prompt is ``None``, ask the Hub to clear the row
          - otherwise, drop the prompt iff Manager-local disposition dismissed it

        After the per-row loop, ask the Hub to prune the participant's stale
        rows once. Prompts are computed from the pre-prune snapshot, so a
        long-absent Manager sees stale observations once before they age out.

        Returns a :class:`AppSightingsRefresh` that behaves as a list of
        prompts and also carries a ``cleanup_warning`` string when any
        per-row clear or the prune call failed.
        """
        async with self._hub_http() as http:
            session = await self._hub_session(http, "NoteToSelf", mode=NOTE_TO_SELF_SESSION_MODE)
            snapshot = await session.app_sightings()
            prompts = []
            cleanup_failures = 0
            for sighting in snapshot:
                prompt = provisioning.current_app_sighting_prompt(
                    self.root_dir,
                    self.participant_hex,
                    sighting,
                )
                if prompt is None:
                    try:
                        await session.clear_app_sighting(
                            app_name=sighting["app_name"],
                            team_name=sighting["team_name"],
                            client_name=sighting["client_name"],
                            last_seen_at=sighting["last_seen_at"],
                        )
                    except Exception as exc:
                        cleanup_failures += 1
                        _LOG.warning(
                            "clear_app_sighting failed for %s/%s/%s: %s",
                            sighting["team_name"],
                            sighting["app_name"],
                            sighting["client_name"],
                            exc,
                        )
                    continue
                if provisioning.app_sighting_dismissed(
                    self.root_dir,
                    self.participant_hex,
                    sighting,
                ):
                    continue
                prompts.append(prompt)

            prune_failed = False
            try:
                await session.prune_stale_app_sightings()
            except Exception as exc:
                prune_failed = True
                _LOG.warning("prune_stale_app_sightings failed: %s", exc)

        warning = None
        if cleanup_failures or prune_failed:
            parts = []
            if cleanup_failures:
                parts.append(
                    f"could not clear {cleanup_failures} resolved sighting"
                    + ("s" if cleanup_failures != 1 else "")
                )
            if prune_failed:
                parts.append("could not prune stale sightings")
            warning = (
                "Hub cleanup did not finish: "
                + " and ".join(parts)
                + ". Reconnect to Hub and Refresh."
            )
        return AppSightingsRefresh(prompts, cleanup_warning=warning)

    def register_app_for_participant(self, app_name):
        """Register an app for this participant via NoteToSelf."""
        return provisioning.register_app_for_participant(
            self.root_dir,
            self.participant_hex,
            app_name,
        )

    def activate_app_for_team(self, team_name, app_name):
        """Activate an app berth for a team."""
        return provisioning.activate_app_for_team(
            self.root_dir,
            self.participant_hex,
            team_name,
            app_name,
        )

    def dismiss_participant_app_sighting(self, app_name):
        """Suppress participant-level app-bootstrap prompts on this device."""
        provisioning.dismiss_participant_app_sighting(
            self.root_dir,
            self.participant_hex,
            app_name,
        )

    def dismiss_team_app_sighting(self, team_name, app_name):
        """Suppress team-scoped app-bootstrap prompts on this device."""
        provisioning.dismiss_team_app_sighting(
            self.root_dir,
            self.participant_hex,
            team_name,
            app_name,
        )

    async def accept_invitation(self, token_b64):
        """Accept an invitation token (acceptor side). Returns a join-state report.

        Opens a NoteToSelf Hub session to proxy the inviter's cloud for cloning,
        then attempts route preparation. Joining is a two-phase local ceremony:
        all the local work lands here, and the route may stay pending until the
        Hub and the provider are available. Call prepare_team_route() to retry
        and export_admission_acceptance() to get the courier token once the
        route is ready.
        The Hub is never bypassed — all cloud I/O goes through it.
        """
        import base64 as _b64
        import json as _json

        token = _json.loads(_b64.b64decode(token_b64))
        inviter_cloud = token["inviter_cloud"]
        inviter_bucket = token["inviter_bucket"]
        if token["payload_version"] != provisioning.INVITATION_VERSION:
            raise ValueError("Unsupported invitation payload version")
        proposal_id = bytes.fromhex(token["proposal_id"])

        # NoteToSelf session to access /cloud_proxy for the inviter's bucket.
        # The acceptor doesn't have a team session yet — NoteToSelf provides auth.
        async with self._hub_http() as http:
            nts_session = await self._hub_session(http, "NoteToSelf", mode=NOTE_TO_SELF_SESSION_MODE)
            proxy_store = AsyncExplicitProxyStore(
                nts_session.token,
                inviter_cloud["protocol"],
                inviter_cloud["url"],
                inviter_bucket,
                http,
                read_url=inviter_cloud["read_url"],
            )
            try:
                sealed = await proxy_store.get_object(
                    provisioning.invitation_snapshot_path(proposal_id))
            except _ObjectNotFoundError as exc:
                raise InvitationNotUploadedError(
                    f"The copy of '{token['team_name']}' for this invitation isn't in "
                    f"{token['inviter_display_name'] or 'the inviter'}'s storage. "
                    "Ask them to push the team from their Manager, then accept again."
                ) from exc
            snapshot = token["snapshot"]
            bundle = invitation_snapshot.open_sealed(snapshot, sealed, proposal_id)

            # Clone + local DB writes. No cloud push and no route publication
            # happen here; the low-level token return is deliberately discarded
            # so only the export gate can produce a courier token.
            await provisioning.accept_invitation(
                self.root_dir, self.participant_hex, token_b64,
                inviter_store=invitation_snapshot.SnapshotStore(snapshot["head"], bundle),
            )
        for app_name in self.new_team_apps:
            self.register_app_for_participant(app_name)
        return await self.prepare_team_route(token["team_name"])

    # ------------------------------------------------------------------ #
    # Route preparation and acceptance export
    # ------------------------------------------------------------------ #

    def _route_report(
        self, state, *, route_reason, route_reason_cloud_storage_id=None
    ) -> dict:
        """Build the route-only report: what happened to the storage route.

        `route_reason_cloud_storage_id` names the account a `credentials_missing`
        reason is about, so guidance can say which one; it is `None` whenever
        that account is not known at this point.

        The established-teammate operation uses this directly. The invitation
        path extends it with join, admission, and acceptance fields.
        """
        route = state["route"]
        report = {
            "route": route,
            "route_reason": None if route == "ready" else route_reason,
        }
        if route != "ready" and route_reason_cloud_storage_id is not None:
            report["route_reason_cloud_storage_id"] = route_reason_cloud_storage_id
        return report

    def _report(
        self, state, *, route_reason, route_reason_cloud_storage_id=None
    ) -> dict:
        """Build the join-state report over derived state.

        Route and acceptance reasons stay independent: a route may be ready
        while the local acceptance artifact is absent or stale, and an artifact
        may be valid while provider setup is still pending.
        """
        _artifact, artifact_reason = provisioning.eligible_acceptance_artifact(
            self.root_dir, self.participant_hex, state
        )
        route = state["route"]
        if artifact_reason is not None:
            acceptance_reason = artifact_reason
        elif route != "ready":
            acceptance_reason = "route_pending"
        else:
            acceptance_reason = None
        return {
            "join": "complete" if state["join"] == "complete" else "absent",
            "admission": state["admission"],
            **self._route_report(
                state,
                route_reason=route_reason,
                route_reason_cloud_storage_id=route_reason_cloud_storage_id,
            ),
            "acceptance": "withheld" if acceptance_reason else "exportable",
            "acceptance_reason": acceptance_reason,
        }

    def _commit_prepared_route(self, team_name) -> bool:
        """Commit a ready route. False means the caller should report a retry."""
        try:
            self._signing_team_repo(team_name).commit_paths(
                ["core.db"], "Announce berth storage"
            )
        except Exception:
            _LOG.exception("Committing a team storage route failed")
            return False
        return True

    @staticmethod
    def _pending_route(state) -> dict:
        pending_state = dict(state)
        pending_state["route"] = "pending"
        return pending_state

    @staticmethod
    def _same_allocation(expected, observed) -> bool:
        """Is `observed` the allocation generation and account `expected` names?

        Location is deliberately excluded: a provider-issued locator writeback
        changes it within one generation, and that is the value we came back
        to reread.
        """
        return (
            observed is not None
            and observed["id"] == expected["id"]
            and observed["cloud_storage_id"] == expected["cloud_storage_id"]
        )

    async def _drive_ids(self, team_name, cloud_storage_id_hex):
        """IDs from Google Drive for a new allocation on that account.

        Returns `(drive_ids, None)`, or `(None, route_reason)` when the Hub or
        Drive can't provide them; the berth then stays as it was.
        """
        async with self._hub_http() as http:
            try:
                session = await self._hub_session(http, team_name)
                ids = await session.drive_ids(cloud_storage_id_hex)
            except SmallSeaCloudStorageRequired as exc:
                return None, ROUTE_REASON_BY_CLOUD_REASON.get(
                    exc.reason, "route_preparation_error"
                )
            except (SmallSeaHubUnavailable, SmallSeaError):
                return None, "hub_session_unavailable"
        return {"cloud_storage_id": cloud_storage_id_hex, **ids}, None

    async def _publish_berth_route(
        self, team_name, state, allocation, app_name=_CORE_APP
    ) -> tuple[dict, str | None]:
        """Session, materialize, reread, publish, read back, commit.

        The shared spine of both route paths. It consumes an already-resolved
        allocation -- choosing one is the caller's policy -- and reads no
        acceptance artifact. `allocation` is also the expected generation: only
        a reread of that same allocation and account may be signed, so a
        replacement that landed mid-flight is reported rather than announced.

        `app_name` picks the berth. Every berth is materialized through this
        Manager's Core session; an app berth uses the Hub's Manager-only
        per-berth setup, so the Manager never opens a session as that app.

        Returns `(state, route_reason)`; a `None` reason means ready.
        """
        berth_id = state["berth_id"]
        async with self._hub_http() as http:
            try:
                session = await self._hub_session(http, team_name)
            except (SmallSeaHubUnavailable, SmallSeaError):
                return state, "hub_session_unavailable"

            try:
                if app_name == _CORE_APP:
                    await session.ensure_cloud_ready()
                else:
                    await session.ensure_berth_cloud_ready(berth_id.hex())
            except SmallSeaCloudStorageRequired as exc:
                return state, ROUTE_REASON_BY_CLOUD_REASON.get(
                    exc.reason, "route_preparation_error"
                )
            except SmallSeaHubUnavailable:
                return state, "hub_session_unavailable"
            except Exception:
                _LOG.exception("Cloud setup failed while preparing a team route")
                return state, "route_preparation_error"

        try:
            # Reread after materialization: the provider may have written back
            # a final locator, and only that one may be signed.
            reread = provisioning.get_berth_cloud_allocation_for_berth(
                self.root_dir, self.participant_hex, berth_id
            )
            if reread is None:
                return state, "storage_not_configured"
            if not self._same_allocation(allocation, reread):
                return state, "allocation_conflict"
            published = provisioning.publish_teammate_berth_storage_announcement(
                self.root_dir,
                self.participant_hex,
                team_name,
                state["self_in_team"],
                berth_id,
                reread,
            )
            announcement = provisioning.read_teammate_berth_storage_announcement(
                self.root_dir,
                self.participant_hex,
                team_name,
                bytes.fromhex(published["announcement_id_hex"]),
                bytes.fromhex(published["signature_hex"]),
                state["device_public_key"],
            )
        except Exception:
            _LOG.exception("Publishing a team storage route failed")
            return state, "route_preparation_error"

        if announcement is None or announcement.signer_key_id != state["device_key_id"]:
            # The selected row may be an older one signed by another device.
            # Attaching it would reach the inviter and fail their signer check.
            _LOG.error(
                "Read-back storage announcement is missing or signed by another device"
            )
            return state, "route_preparation_error"

        if not self._commit_prepared_route(team_name):
            return self._pending_route(state), "route_preparation_error"

        state = provisioning.derive_team_join_state(
            self.root_dir, self.participant_hex, team_name, app_name
        )
        if not self._same_allocation(allocation, state["allocation"]):
            # A replacement became visible after publication. This route is
            # published, but it is no longer the allocation in force.
            return self._pending_route(state), "allocation_conflict"
        return state, None

    async def prepare_team_route(self, team_name) -> dict:
        """Publish this participant's Core storage route, and report join state.

        Retryable: every failure below leaves the completed local join intact
        and names a reason the caller can act on and try again. Provider I/O is
        skipped entirely unless this exact join has an eligible acceptance
        artifact to export once the route lands.
        """
        async with self._team_lock(team_name):
            return await self._prepare_team_route_locked(team_name)

    async def _prepare_team_route_locked(self, team_name) -> dict:
        state = provisioning.derive_team_join_state(
            self.root_dir, self.participant_hex, team_name
        )
        if state["join"] != "complete":
            raise ValueError(f"Team '{team_name}' has no local join to prepare")

        artifact, _artifact_reason = provisioning.eligible_acceptance_artifact(
            self.root_dir, self.participant_hex, state
        )
        if artifact is None:
            # An acceptance-state failure, not a route failure: nothing to
            # export after success, so no provider is contacted.
            return self._report(state, route_reason=None)

        if state["route"] == "ready":
            if not self._commit_prepared_route(team_name):
                return self._report(
                    self._pending_route(state), route_reason="route_preparation_error"
                )
            return self._report(state, route_reason=None)

        if state["core_berth_id"] is None:
            return self._report(state, route_reason="storage_not_configured")

        # Allocate rather than only reading what acceptance left behind, so an
        # invitee who adds cloud storage afterwards retries into a route. The
        # silent first-account pick belongs to this path alone: an invitee is
        # racing to publish a first route, not choosing where their data lives.
        try:
            allocation = provisioning._auto_allocate_berth_cloud_if_available(
                self.root_dir, self.participant_hex, state["core_berth_id"]
            )
        except provisioning.DriveIdsRequired as exn:
            drive_ids, reason = await self._drive_ids(team_name, exn.cloud_storage_id_hex)
            if drive_ids is None:
                return self._report(state, route_reason=reason)
            allocation = provisioning._auto_allocate_berth_cloud_if_available(
                self.root_dir, self.participant_hex, state["core_berth_id"],
                drive_ids=drive_ids,
            )
        if allocation is None:
            return self._report(state, route_reason="storage_not_configured")

        state, route_reason = await self._publish_berth_route(team_name, state, allocation)
        return self._report(
            state,
            route_reason=route_reason,
            route_reason_cloud_storage_id=(
                allocation["cloud_storage_id"]
                if route_reason == "credentials_missing"
                else None
            ),
        )

    async def reconcile_team_route(
        self, team_name, cloud_storage_id=None, new_location=False, app_name=_CORE_APP
    ) -> dict:
        """Reconcile and publish an established teammate's storage route for one berth.

        `app_name` names the berth; the default is Core. Any other app must
        already be activated for the team. Its allocation, placement pause and
        route follow the same rules as Core's.

        Repairs a missing or unusable route, and carries out an intentional
        provider, account, or location change. No acceptance artifact is
        involved: this is the operation for a teammate who is already admitted.

        A change request is one-shot. Once the replacement allocation is
        durable, retry with no change arguments; repeating `new_location` asks
        for another rotation. Between replacement and successful publication
        this device's own Hub cloud reads and writes for the team fail with
        `announcement_missing` until a retry converges.

        `cloud_storage_id` names a registered account; a malformed or
        unregistered one raises `ValueError` before anything is mutated. There
        is deliberately no raw location parameter.
        """
        async with self._team_lock(team_name):
            return await self._reconcile_team_route_locked(
                team_name, cloud_storage_id, new_location, app_name
            )

    async def _reconcile_team_route_locked(
        self, team_name, cloud_storage_id, new_location, app_name
    ) -> dict:
        state = provisioning.derive_team_join_state(
            self.root_dir, self.participant_hex, team_name, app_name
        )
        if state["join"] != "complete":
            raise ValueError(f"Team '{team_name}' has no local join to reconcile")

        if cloud_storage_id is not None:
            provisioning.validate_cloud_storage_id(
                self.root_dir, self.participant_hex, cloud_storage_id
            )

        if state["admission"] != "finalized":
            # Peers skip announcements from keys they no longer trust, so a row
            # signed by this key could not repair their selection anyway. A
            # locally valid announcement is not a usable route here, so this
            # reports pending however the local state derives.
            return self._route_report(
                self._pending_route(state), route_reason="current_device_untrusted"
            )

        if state["berth_id"] is None:
            return self._route_report(state, route_reason="storage_not_configured")

        def resolve(drive_ids=None):
            return provisioning.resolve_berth_cloud_allocation_intent(
                self.root_dir,
                self.participant_hex,
                state["berth_id"],
                cloud_storage_id_hex=cloud_storage_id,
                new_location=new_location,
                drive_ids=drive_ids,
            )

        try:
            allocation, reason = resolve()
        except provisioning.DriveIdsRequired as exn:
            drive_ids, reason = await self._drive_ids(team_name, exn.cloud_storage_id_hex)
            allocation = None
            if drive_ids is not None:
                allocation, reason = resolve(drive_ids)
        if allocation is None:
            return self._route_report(state, route_reason=reason)

        # Re-derived after the intent, so an already-ready old route cannot
        # suppress a requested provider or location change.
        state = provisioning.derive_team_join_state(
            self.root_dir, self.participant_hex, team_name, app_name
        )
        if not self._same_allocation(allocation, state["allocation"]):
            return self._route_report(
                self._pending_route(state), route_reason="allocation_conflict"
            )
        if state["route"] == "ready":
            if not self._commit_prepared_route(team_name):
                return self._route_report(
                    self._pending_route(state), route_reason="route_preparation_error"
                )
            return self._route_report(state, route_reason=None)

        state, route_reason = await self._publish_berth_route(
            team_name, state, allocation, app_name
        )
        return self._route_report(
            state,
            route_reason=route_reason,
            route_reason_cloud_storage_id=(
                allocation["cloud_storage_id"]
                if route_reason == "credentials_missing"
                else None
            ),
        )

    async def set_up_team_storage(self, team_name) -> dict:
        """Give the team, and each app this participant uses in it, any storage they lack, and announce it.

        Changes nothing that is already set up, so call it whenever something
        may be missing. It needs a session for the team. Then publishes Core,
        so that teammates learn where the storage is, unless this device
        already had something the person hadn't pushed.

        Returns {app name: route report}, ending at the first app if the Hub
        can't be reached or this device hasn't been admitted yet.
        """
        async with self._team_lock(team_name):
            nothing_waiting = self._nothing_waits_for_push(team_name)
            reports = {}
            for app_name in (_CORE_APP, *provisioning.apps_in_use(
                    self.root_dir, self.participant_hex, team_name)):
                report = await self._reconcile_team_route_locked(team_name, None, False, app_name)
                reports[app_name] = report
                if report["route_reason"] in ("hub_session_unavailable", "current_device_untrusted"):
                    return reports
            if nothing_waiting and reports[_CORE_APP]["route"] == "ready":
                await self._publish_what_needs_nobody(team_name)
        return reports

    def _nothing_waits_for_push(self, team_name) -> bool:
        """Whether nothing unpublished here is the person's to push.

        A linked device, a prekey or a signing key isn't: see own_devices.
        """
        published = self._last_published_head(team_name)
        if published is None:
            return True
        self._signing_team_repo(team_name).commit_paths(["core.db"], "Update team Core")
        repo = self._team_repo(team_name)
        anything, only_device_facts = own_devices.unpublished(repo, repo.head(), published)
        return not anything or only_device_facts

    @contextlib.asynccontextmanager
    async def publishing(self, team_name):
        """Publish what the person decides inside this block, such as completing an invitation.

        Their click is the decision to share it. If they already had something
        else to push, all of it waits for them instead. Never asks for a PIN:
        in a team that isn't connected, nothing is published.
        """
        if team_name not in self.connected_teams():
            yield
            return
        async with self._team_lock(team_name):
            nothing_waiting = self._nothing_waits_for_push(team_name)
            yield
            if nothing_waiting:
                await self._publish_what_needs_nobody(team_name)

    async def _publish_what_needs_nobody(self, team_name):
        """Publish Core. A failure is only logged: the team page then shows that there is something to push."""
        try:
            await self._push_team_locked(team_name)
        except Exception as exc:
            _LOG.warning("Could not publish %s automatically: %s: %s", team_name, type(exc).__name__, exc)

    def core_storage_allocation(self, team_name) -> dict:
        """Report this device's current Core storage decision for one team.

        Read-only and local: it names the account and location this device
        would publish, not whether peers can reach it.

        `placement` is "settled", "paused" or "ambiguous". It is here so an
        existing caller notices an open placement question without having to
        learn `berth_source_status`; a paused or ambiguous berth reports no
        allocation, because there is none this device chose.
        """
        state = provisioning.derive_team_join_state(
            self.root_dir, self.participant_hex, team_name
        )
        return {
            "allocation": state["allocation"],
            "route": state["route"],
            "admission": state["admission"],
            "placement": state["placement"],
        }

    # ------------------------------------------------------------------ #
    # A berth's source-use question: report it, investigate it, decide it
    # ------------------------------------------------------------------ #

    def berth_source_status(self, team_name) -> dict:
        """Report the placement question this device holds for a team's Core berth.

        Refreshes device-local evidence and makes no provider request, so it
        can be read while every ordinary operation on the berth is refused.
        Refreshing can change the report -- a candidate a sibling deleted is
        retained here, and a newly arrived competing row opens a pause -- so
        this is not read-only, and the digest it returns is what a decision
        made now would be checked against.
        """
        state = provisioning.derive_team_join_state(
            self.root_dir, self.participant_hex, team_name
        )
        berth_id = state["core_berth_id"]
        if berth_id is None:
            return {
                "berth_id": None,
                "paused": False,
                "placement": state["placement"],
                "candidates": [],
                "blocked": [],
            }
        repo = self._note_to_self_repo()
        refreshed = berth_source_decision.refresh_report(
            self.root_dir,
            self.participant_hex,
            berth_id,
            retained_sources_fn=lambda: note_to_self_sync.stored_head_berth_routes(
                repo, berth_id
            ),
            retained_observations_fn=lambda: self._stored_berth_source_observations(team_name),
        )
        report = refreshed["report"]
        pause = refreshed["pause"]
        choice = refreshed["choice"]
        live = [c for c in report["candidates"] if c["live"]]

        blocked = []
        if pause is not None:
            # Every own-berth provider operation resolves through the Hub's one
            # allocation lookup, so the pause covers uploads, downloads,
            # materialization, runtime artifacts and signals for this berth.
            blocked.append("berth_source_paused")
        elif len(live) > 1:
            blocked.append("berth_source_ambiguous")
        outstanding = note_to_self_sync.outstanding_sources(repo)
        if outstanding:
            # Channel-wide, not berth-scoped: a source that has not been
            # adopted holds up every row travelling with it.
            blocked.append("note_to_self_sources_outstanding")

        return {
            "berth_id": berth_id.hex(),
            "paused": pause is not None,
            "detected_at": pause["detected_at"] if pause is not None else None,
            "placement": "paused"
            if pause is not None
            else ("ambiguous" if len(live) > 1 else "settled"),
            "evidence_digest": refreshed["evidence_digest"].hex(),
            "candidates": report["candidates"],
            "unavailable": report["unavailable"],
            "blocked": blocked,
            "outstanding_note_to_self_sources": [s.ref_name for s in outstanding],
            "decided": None
            if choice is None
            else {
                "allocation_id": choice["allocation_id"],
                "decided_at": choice["decided_at"],
                "evidence_digest": choice["evidence_digest"].hex(),
            },
        }

    async def inspect_berth_source_candidate(self, team_name, candidate_key) -> dict:
        """Fetch one retained candidate's Core chain without integrating it.

        The whole walk is bound to the named candidate: every object request
        carries the same key, and the Hub refuses account routing that differs
        from the saved snapshot. A newer announcement cannot switch sources.

        Objects are imported and the observed head is preserved under a ref of
        this candidate's own; `main` never moves and nothing is integrated. The
        outcome is published under the reservation used by resolution, which
        invalidates an earlier review. If resolution finished before the fetch,
        the later evidence stays inspectable without rewriting that decision.

        Whether a trusted device of this participant announced the candidate's
        route is recorded alongside the outcome rather than gating the read.
        The sibling's announcement usually travels in a team chain published to
        the very location this device cannot reach, so requiring it would make
        the disputed location unreadable exactly when someone needs to look.
        Investigation never writes, so nothing depends on the route being one
        teammates would look at.
        """
        state = provisioning.derive_team_join_state(
            self.root_dir, self.participant_hex, team_name
        )
        berth_id = state["core_berth_id"]
        if berth_id is None:
            raise ValueError(f"Team '{team_name}' has no Core berth to inspect")

        repo = self._team_repo(team_name)
        observation = {
            "reached": True,
            "announcement": self._candidate_announcement_status(
                team_name, state, berth_id, candidate_key
            ),
        }
        result = None
        try:
            verifier = core_history_verifier(
                self.root_dir, self.participant_hex, team_name
            )
            async with self._hub_http() as http:
                session = await self._hub_session(http, team_name)
                store = AsyncCandidateInspectionStore(session.token, candidate_key, http)
                # Import and verify outside the writer reservation. Publishing
                # a ref makes this evidence visible and belongs with the report.
                result = await _AsyncCodSync(
                    _AsyncRepo(repo.git_dir, repo.work_tree), store, verifier=verifier
                ).fetch()
        except _NoPublishedHeadError as exc:
            observation.update(disposition="empty", detail=str(exc))
        except (
            _ChainError,
            _LinkFormatError,
            _UnsupportedLinkVersionError,
            _VerificationError,
            _StoreError,
            SmallSeaHubUnavailable,
            SmallSeaError,
            _RepoError,
        ) as exc:
            # Recorded rather than raised: a candidate that cannot be read is
            # missing evidence a person may still decide without, and saying
            # so is more useful than failing the investigation.
            observation.update(
                reached=False, failure=type(exc).__name__, detail=str(exc)
            )
        retained = berth_source_decision.record_observation(
            self.root_dir, self.participant_hex, berth_id, candidate_key, observation,
            publish_observation_fn=(
                lambda: self._publish_berth_source_observation(repo, candidate_key, result)
            ) if result is not None else None,
        )
        return {
            "candidate_key": candidate_key,
            "observation": observation,
            "retained": retained,
        }

    @staticmethod
    def _publish_berth_source_observation(repo, candidate_key, result) -> dict:
        """Publish verified evidence while the NoteToSelf writer lock is held."""
        ref_name = berth_source_observation_ref(candidate_key, result.link_uid)
        # Preserve every observation before moving the convenience ref, so a
        # later fetch cannot erase evidence left by an interrupted report write.
        repo.create_ref_immutable(ref_name, result.observed_head)
        try:
            advance = repo.advance_ref(
                berth_source_candidate_ref(candidate_key), result.observed_head
            )
            disposition = advance.disposition
        except _RefDivergedError:
            disposition = "divergent"
        return {
            "disposition": disposition,
            "observed_head": result.observed_head,
            "ref_name": ref_name,
        }

    def _stored_berth_source_observations(self, team_name) -> list:
        """Read source-associated heads under the caller's writer reservation."""
        observations = []
        for ref_name, head in sorted(
            self._team_repo(team_name).list_refs(BERTH_SOURCE_REF_PREFIX).items()
        ):
            parts = ref_name[len(BERTH_SOURCE_REF_PREFIX) + 1:].split("/")
            if (len(parts) == 2 and parts[1] == "latest") or (
                len(parts) == 3 and parts[1] == "observations"
            ):
                observations.append((parts[0], ref_name, head))
        # Recover an immutable ref in preference to a convenience ref naming
        # the same head; the latter may advance on the next inspection.
        return sorted(observations, key=lambda entry: entry[1].endswith("/latest"))

    def _candidate_announcement_status(
        self, team_name, state, berth_id, candidate_key
    ) -> str:
        """Announcement evidence for one candidate, or why there is none."""
        with contextlib.closing(
            attached_note_to_self_connection(self.root_dir, self.participant_hex)
        ) as conn:
            route = berth_source_decision.saved_route_for_candidate(
                conn, berth_id, candidate_key
            )
        if route is None:
            return "unknown"
        return provisioning.candidate_announcement_status(
            self.root_dir, self.participant_hex, team_name, state, route
        )

    def resolve_berth_source(self, team_name, candidate_key, evidence_digest) -> dict:
        """Apply the human's choice of which location this Core berth keeps.

        `evidence_digest` is the hex digest from the status report the person
        actually read. If the question moved since -- a new candidate, a
        locator writeback, another observation -- the choice is refused and the
        updated report comes back instead of a silent decision over stale
        evidence.

        Resolution does not by itself resume publication: this device's own
        signed announcement may still name the location it gave up, so an
        argument-free `reconcile_team_route` is the second half of choosing a
        sibling's location.
        """
        state = provisioning.derive_team_join_state(
            self.root_dir, self.participant_hex, team_name
        )
        berth_id = state["core_berth_id"]
        if berth_id is None:
            raise ValueError(f"Team '{team_name}' has no Core berth to resolve")
        repo = self._note_to_self_repo()
        try:
            berth_source_decision.resolve_berth_source(
                self.root_dir,
                self.participant_hex,
                berth_id,
                candidate_key,
                bytes.fromhex(evidence_digest),
                retained_sources_fn=lambda: note_to_self_sync.stored_head_berth_routes(
                    repo, berth_id
                ),
                retained_observations_fn=lambda: self._stored_berth_source_observations(team_name),
            )
        except berth_source_decision.EvidenceChangedError:
            status = self.berth_source_status(team_name)
            return {"resolved": False, "reason": "evidence_changed", "status": status}
        except berth_source_decision.CandidateNotRestorableError as exc:
            status = self.berth_source_status(team_name)
            return {
                "resolved": False,
                "reason": "candidate_not_restorable",
                "detail": str(exc),
                "status": status,
            }
        return {"resolved": True, "status": self.berth_source_status(team_name)}

    def unfinished_acceptance(self, team_name) -> dict | None:
        """The acceptance report of a team that this device joined but hasn't been admitted to.

        Contacts nobody. None if there is no such join.
        """
        state = provisioning.derive_team_join_state(self.root_dir, self.participant_hex, team_name)
        if state["join"] != "complete" or state["admission"] == "finalized":
            return None
        artifact, _reason = provisioning.eligible_acceptance_artifact(
            self.root_dir, self.participant_hex, state)
        return {
            **self.export_admission_acceptance(team_name),
            "proposal_id": artifact and artifact["proposal_id"].hex(),
        }

    def export_admission_acceptance(self, team_name) -> dict:
        """Return the courier token for a prepared join, or say why it is withheld.

        The gate has no exception: an acceptance with no route is never handed
        out, so the invitee never spends the proposal on a token the inviter
        cannot route back to.
        """
        state = provisioning.derive_team_join_state(
            self.root_dir, self.participant_hex, team_name
        )
        report = self._report(state, route_reason=None)
        report["acceptance_token"] = None
        if report["acceptance"] != "exportable":
            return report

        if not self._commit_prepared_route(team_name):
            failure = self._report(
                self._pending_route(state), route_reason="route_preparation_error"
            )
            failure["acceptance_token"] = None
            return failure

        artifact, _reason = provisioning.eligible_acceptance_artifact(
            self.root_dir, self.participant_hex, state
        )
        announcement = provisioning.selected_own_berth_storage_announcement(
            self.root_dir,
            self.participant_hex,
            team_name,
            state,
        )
        acceptance_token = provisioning.export_admission_acceptance(
            self.root_dir, self.participant_hex, artifact
        )
        report["acceptance_token"] = provisioning.build_acceptance_courier_token(
            acceptance_token,
            provisioning.serialize_berth_storage_announcement(announcement),
            provisioning.acceptance_prekey_bundle(self.root_dir, self.participant_hex, team_name),
        )
        return report

    def _team_repo_dir(self, team_name: str) -> pathlib.Path:
        return self.root_dir / "Participants" / self.participant_hex / team_name / "Sync"

    def _team_repo(self, team_name: str) -> _Repo:
        repo_dir = self._team_repo_dir(team_name)
        return _Repo(repo_dir / ".git", repo_dir)

    def _signing_team_repo(self, team_name: str) -> _Repo:
        return git_signing.core_signed_repo(
            self.root_dir, self.participant_hex, team_name, self._team_repo(team_name)
        )

    def _push_status_file(self, team_name: str) -> pathlib.Path:
        return provisioning.last_stored_core_file(self.root_dir, self.participant_hex, team_name)

    def _last_published_head(self, team_name: str) -> Optional[str]:
        status_file = self._push_status_file(team_name)
        if not status_file.exists():
            return None
        return status_file.read_text().strip() or None

    def _full_core_file(self, team_name: str) -> pathlib.Path:
        return self._push_status_file(team_name).with_name(".ss_core_removals_without_effect")

    def _full_core_due(self, team_name: str) -> Optional[str]:
        """Return what to save once our next Core publication, which needs full history, is stored.

        It needs that if someone we had shut out may read our Core again: they
        lack a key that earlier uploads used. Otherwise returns None.
        """
        current = upload_key_delivery.removals_without_effect(self.root_dir, self.participant_hex, team_name)
        path = self._full_core_file(team_name)
        return None if current == (path.read_text() if path.exists() else "") else current

    def get_team_sync_status(self, team_name: str) -> str:
        """Return 'synced', 'needs_push', or 'never_pushed'.

        Reports Manager-owned outgoing state only. Incoming state (hinted,
        fetched, parked, conflicted) is tracked separately.

        'never_pushed' means this installation has no successful-publication
        marker, including after a failed first attempt. After a successful
        publication, 'needs_push' covers both an unpublished commit and
        completed but uncommitted Manager-owned Core state. Anything else under
        Sync/ — staged, modified, or untracked — is not Manager-owned
        publication state and does not affect the answer.
        """
        repo = self._team_repo(team_name)
        # Must precede any HEAD-relative check: `git diff HEAD` is fatal in a
        # repo with no commits.
        if repo.head() is None:
            return "never_pushed"
        last_pushed = self._last_published_head(team_name)
        if last_pushed is None:
            return "never_pushed"
        if repo.head() != last_pushed:
            return "needs_push"
        # Same read-only check the publication commit uses, so status and
        # publication can never disagree about what is outstanding.
        if repo.work_tree_paths_differ_from_head(["core.db"]):
            return "needs_push"
        return "synced"

    async def push_team(self, team_name) -> str:
        """Publish the team's completed Core state to the participant's cloud.

        Commits outstanding `core.db` work first, so a Manager mutation that
        commits nothing itself cannot stay outside the published chain. Uses a
        path-scoped commit rather than push_note_to_self's whole-index
        stage+commit, which would also publish whatever else already sits in
        the index. Unifying the two idioms is follow-up work.

        Sends only what is new, or the full history if a removal has stopped
        having effect since we last did. Uploads any invitation snapshots that
        are still waiting, too.

        Returns Cod Sync's disposition, 'published' or 'already_present'; the
        latter also covers this installation's marker already confirming the
        current HEAD. Opens a Hub session internally — works in auto-approve
        mode without a PIN provider. The three publication states that need
        attention propagate as their typed Cod Sync errors.
        """
        await self.upload_invitation_snapshots(team_name)
        async with self._team_lock(team_name):
            return await self._push_team_locked(team_name)

    async def _push_team_locked(self, team_name, expected_head=None) -> str:
        """Publish Core, or only expected_head if given.

        With expected_head, nothing is committed first, and Cod Sync raises
        LocalHeadChangedError if main has moved, so later work can't go along.
        """
        repo_dir = self._team_repo_dir(team_name)
        repo = _AsyncRepo(repo_dir / ".git", repo_dir)
        if expected_head is None:
            signing = self._signing_team_repo(team_name)
            await _AsyncRepo(repo_dir / ".git", repo_dir, env=signing.env).commit_paths(
                ["core.db"], "Update team Core"
            )
        intended_head = await repo.head()

        # Preparing core.db is purely local, so decide this before opening a
        # session: a no-op publication must not prompt for a PIN. A missing
        # marker does not prove the remote lacks this head, so publication is
        # still attempted in that case.
        if intended_head is not None and self._last_published_head(team_name) == intended_head:
            return "already_present"

        full_due = self._full_core_due(team_name)
        verifier = core_history_verifier(self.root_dir, self.participant_hex, team_name)
        async with self._hub_http() as http:
            session = await self._hub_session(http, team_name)
            await session.ensure_cloud_ready()
            store = AsyncSmallSeaStore(session.token, http)
            result = await _AsyncCodSync(repo, store, verifier=verifier).publish(
                full_history=full_due is not None, expected_head=expected_head
            )
        # Another writer's increment may be the one stored. Then they still
        # can't read our Core, and the next publication tries again.
        if full_due is not None and result.observed_link_uid == result.attempted_link_uid:
            self._full_core_file(team_name).write_text(full_due)
        # Both ordinary dispositions mean the cloud holds the head Cod Sync
        # attempted — under already_present it may hold a descendant of it — so
        # the marker is written for both. That head is the one Cod Sync read
        # when publication started, which can be newer than intended_head if
        # another Manager action moved main during session setup. Every other
        # disposition raised before this point and left the marker alone.
        self._push_status_file(team_name).write_text(result.attempted_head)
        await self.tell_hub_team_changed(team_name)  # apps may be waiting for this device's keys to be stored
        return result.disposition

    async def tell_hub_team_changed(self, team_name):
        """Let the Hub, and apps waiting on it, use new team facts at once instead of at its next check."""
        try:
            async with self._hub_http() as http:
                await (await self._hub_session(http, team_name)).team_changed()
        except (SmallSeaHubUnavailable, SmallSeaError) as exc:
            _LOG.warning("Could not tell the Hub that %s changed: %s", team_name, exc)

    async def exchange_core_with_own_devices(self, team_name) -> str:
        """Take in what our other devices published, and publish this device's own link and signing keys.

        Needs nobody's decision, so the web Manager runs it in the background.
        Anything else outstanding here, such as an invitation or a removal,
        waits for the person to push. Returns one of:

        - 'no_other_device': this participant has one device in the team.
        - 'nothing_stored': no device has published this team yet.
        - 'refused': the stored Core failed a check; nothing was combined.
        - 'cannot_combine': both devices changed something integration doesn't
          carry, such as invitations, so a push from here is still refused.
        - 'waiting_for_push': combined; the person has changes to push.
        - 'published' or 'up_to_date'.
        """
        teammate = provisioning.self_teammate_with_other_devices(
            self.root_dir, self.participant_hex, team_name
        )
        if teammate is None:
            return "no_other_device"
        async with self._team_lock(team_name):
            try:
                stored = (await self.fetch_teammate_core(team_name, teammate)).observed_head_sha
            except CorePublicationMissingError:
                return "nothing_stored"

            repo = self._team_repo(team_name)
            signing = self._signing_team_repo(team_name)
            signing.commit_paths(["core.db"], "Update team Core")
            if not repo.is_ancestor(stored, "HEAD"):
                take_rest = own_devices.only_carried_changes(repo, repo.head(), stored)
                result = provisioning.integrate_core_events(
                    self.root_dir, self.participant_hex, team_name, stored
                )
                if result["code"] is not None:
                    _LOG.warning("Core from our other device was not combined for %s: %s", team_name, result["code"])
                    return "refused"
                if take_rest and own_devices.take_stored_tables(
                    self._team_repo_dir(team_name) / "core.db", repo, repo.head(), stored
                ):
                    signing.commit_paths(["core.db"], "Took invitations and names from our other device")
                await self.tell_hub_team_changed(team_name)
                lost = own_devices.lost_by_combining(repo, repo.head(), stored)
                if lost:
                    _LOG.warning("Core from our other device has rows this device can't combine for %s: %s",
                                 team_name, ", ".join(lost))
                    return "cannot_combine"
                own_devices.record_combined(
                    self.root_dir, self.participant_hex, team_name, repo, repo.head(), stored
                )
            head = repo.head()
            anything, only_device_facts = own_devices.unpublished(repo, head, stored)
            if not anything:
                # The store already holds everything in this head.
                if self._last_published_head(team_name) != head:
                    self._push_status_file(team_name).write_text(head)
                    await self.tell_hub_team_changed(team_name)
                return "up_to_date"
            if not only_device_facts:
                return "waiting_for_push"
            await self._push_team_locked(team_name, expected_head=head)
            return "published"

    # ------------------------------------------------------------------ #
    # Incoming Core state: fetch and park, never integrate
    # ------------------------------------------------------------------ #

    async def fetch_teammate_core(self, team_name, teammate_id) -> TeammateCoreFetchResult:
        """Fetch one teammate's Core chain and preserve the head it published.

        Explicit and unconditional: no notification state is read, and nothing
        about the local repository decides whether the fetch happens. Objects
        are imported without a checkout, local `main` never moves, and the only
        refs written are this teammate's own.

        A head that diverges from what was fetched before is an observation,
        not a failure. The convenience ref keeps its head and the newly seen
        one is recorded under its own immutable ref, so a later fetch of the
        same link finds that record rather than wedging.

        The result says what this device fetched from the store the Hub
        selected. It is not evidence that the teammate authored the
        publication, that the chain may extend local history, or that any of
        it may be integrated.
        """
        # A well-formed id that names no teammate is worth distinguishing here,
        # before any peer transport. Route selection stays the Hub's: this
        # lookup reads no route data, so it cannot disagree with the Hub about
        # where the teammate's chain lives.
        if not provisioning.teammate_exists(
            self.root_dir, self.participant_hex, team_name, teammate_id
        ):
            raise TeammateNotFoundError(
                f"team {team_name!r} has no teammate {teammate_id}"
            )
        try:
            return await self._fetch_teammate_core_once(team_name, teammate_id)
        except CorePublicationPendingError as exc:
            # One attempt per fetch: if nothing new turns up, the fetch stays pending.
            if not await self._collect_missing_keys(team_name, teammate_id, exc):
                raise
        return await self._fetch_teammate_core_once(team_name, teammate_id)

    async def _collect_missing_keys(self, team_name, teammate_id, exc) -> bool:
        """Look for what opens an upload that we couldn't read. True if we took in anything new.

        Tries the computer that made the upload, then the teammate's others,
        since any of them may hold the key and the first may be gone. If we
        haven't heard of the first, any of these deliveries may introduce it,
        and we accept that only if our anchored view then makes it this
        teammate's.
        """
        if exc.key_label is None or exc.reason not in (
            "upload_key_unavailable", "device_ownership_unavailable"
        ):
            return False
        label, teammate = bytes.fromhex(exc.key_label), bytes.fromhex(teammate_id)
        team = (self.root_dir, self.participant_hex, team_name)
        _private_key, this_device = provisioning.get_current_team_device_key(*team)
        devices = [exc.writer_device_key_id] + [
            provisioning.key_id_from_public(key).hex()
            for key in provisioning.get_current_recipient_device_keys_by_teammate(*team).get(teammate, ())
            if key != this_device
        ]
        writer = bytes.fromhex(exc.writer_device_key_id) if exc.writer_device_key_id else None
        progress = False
        for device_hex in dict.fromkeys(devices):
            try:
                async with self._hub_http() as http:
                    session = await self._hub_session(http, team_name)
                    delivery = await session.upload_key_delivery(teammate_id, device_hex)
            except (SmallSeaHubUnavailable, SmallSeaError):
                continue
            if delivery is None:
                continue
            try:
                progress |= upload_key_delivery.receive_delivery(
                    *team, delivery, expected_teammate_id=teammate, accept_introduction=True,
                    looking_for=writer)
            except ValueError as err:
                _LOG.warning("Did not accept the upload keys from %s: %s", device_hex[:8], err)
                continue
            if upload_key_delivery.holds_key(*team, label) and (
                    writer is None or provisioning.has_heard_of_device(*team, writer)):
                break
        return progress

    async def _fetch_teammate_core_once(self, team_name, teammate_id) -> TeammateCoreFetchResult:
        repo_dir = self._team_repo_dir(team_name)
        repo = _AsyncRepo(repo_dir / ".git", repo_dir)
        latest_ref = core_peer_latest_ref(teammate_id)
        try:
            verifier = core_history_verifier(self.root_dir, self.participant_hex, team_name)
            async with self._hub_http() as http:
                session = await self._hub_session(http, team_name)
                store = AsyncPeerSmallSeaStore(session.token, teammate_id, http)
                result = await _AsyncCodSync(repo, store, verifier=verifier).fetch(
                    pin_to_ref=latest_ref
                )
        except _PinIntegrationRequiredError as exc:
            return await self._record_core_divergence(repo, teammate_id, latest_ref, exc)
        except _NoPublishedHeadError as exc:
            raise CorePublicationMissingError(
                f"teammate {teammate_id} publishes no Core chain"
            ) from exc
        except (
            _ChainError,
            _LinkFormatError,
            _UnsupportedLinkVersionError,
            _VerificationError,
            _StorePublicationNotAuthenticError,
        ) as exc:
            # Cod Sync raises its link-decoding errors outside CodSyncError, so
            # they are named here rather than reached through a base class.
            raise InvalidCoreChainError(str(exc)) from exc
        except _StorePeerStorageUnknownError as exc:
            raise PeerStorageUnknownError(str(exc)) from exc
        except _StorePublicationPendingError as exc:
            raise CorePublicationPendingError(
                exc.reason, str(exc), exc.missing_commit, exc.unreadable_latest_head,
                exc.writer_device_key_id, exc.key_label,
            ) from exc
        except _StoreError as exc:
            raise CoreFetchRemoteError(str(exc)) from exc
        except (SmallSeaHubUnavailable, SmallSeaError) as exc:
            raise CoreFetchRemoteError(str(exc)) from exc
        except _RepoError as exc:
            # Cod Sync converts failures while inspecting or importing fetched
            # bundle bytes into ChainError. What remains here is ref contention
            # or a hard ref-write failure, neither of which leaves a newly
            # fetched source durably claimed.
            raise CoreRefPersistenceError(str(exc)) from exc

        return TeammateCoreFetchResult(
            disposition=result.pin_disposition,
            observed_head_sha=result.observed_head,
            current_head_sha=result.pinned_head,
            latest_ref_name=latest_ref,
        )

    async def _record_core_divergence(
        self, repo, teammate_id, latest_ref, exc
    ) -> TeammateCoreFetchResult:
        """Preserve a divergent teammate head under its own immutable ref.

        The objects are already imported by the time the pin refuses to move,
        so the only thing at risk is the record of which head was seen. One ref
        per observed link means a repeated fetch of the same link verifies the
        record it already wrote instead of failing.
        """
        observation_ref = core_peer_observation_ref(teammate_id, exc.link_uid)
        try:
            await repo.create_ref_immutable(observation_ref, exc.observed_head)
        except _RepoError as err:
            raise CoreRefPersistenceError(
                f"could not preserve {observation_ref} at {exc.observed_head}: {err}"
            ) from err
        return TeammateCoreFetchResult(
            disposition="divergent",
            observed_head_sha=exc.observed_head,
            current_head_sha=exc.current_sha,
            latest_ref_name=latest_ref,
            observation_ref_name=observation_ref,
        )

    @staticmethod
    def _core_peer_teammate_id(ref_name: str) -> Optional[str]:
        """Return the teammate a Core peer ref belongs to, or None if unreadable."""
        remainder = ref_name[len(CORE_PEER_REF_PREFIX) + 1 :]
        parts = remainder.split("/")
        if len(parts) == 2 and parts[1] == "latest":
            return parts[0]
        if len(parts) == 3 and parts[1] == "observations":
            return parts[0]
        return None

    def list_core_source_heads(self, team_name) -> list[CoreSourceHead]:
        """Report every parked Core head this device currently holds.

        Derived entirely from live refs and Git ancestry, so a fresh
        TeamManager sees exactly what the previous one left on disk. Teammate
        sources come from this operation's own refs; self-publication sources
        are the refs Cod Sync's publication settlement already parked, read
        here and otherwise left alone.

        Supersession is decided within one logical source only, and only by
        strict descent: two refs at the same SHA both stay maximal, and
        ordinary divergence keeps both heads rather than picking a winner.
        """
        repo = self._team_repo(team_name)
        main_sha = repo.resolve_ref("refs/heads/main")

        entries = []
        for ref_name, sha in repo.list_refs(CORE_PEER_REF_PREFIX).items():
            teammate_id = self._core_peer_teammate_id(ref_name)
            if teammate_id is None:
                _LOG.warning("ignoring unrecognized Core peer ref %s", ref_name)
                continue
            entries.append((("teammate", teammate_id), "teammate", teammate_id, ref_name, sha))
        for ref_name, sha in repo.list_refs(_PARKED_REF_PREFIX).items():
            # Cod Sync parks a competing head this participant's own
            # publication lost to. Which device wrote it is not recorded, so
            # the source is not attributed to one.
            entries.append((("self_publication", None), "self_publication", None, ref_name, sha))

        heads = []
        for source, kind, teammate_id, ref_name, sha in entries:
            superseded_by = tuple(sorted(
                other_ref
                for other_source, _kind, _id, other_ref, other_sha in entries
                if other_source == source
                and other_sha != sha
                and repo.is_ancestor(sha, other_sha)
            ))
            heads.append(
                CoreSourceHead(
                    source_kind=kind,
                    teammate_id=teammate_id,
                    ref_name=ref_name,
                    head_sha=sha,
                    is_maximal=not superseded_by,
                    superseded_by_refs=superseded_by,
                    contained_in_main=(
                        main_sha is not None and repo.is_ancestor(sha, main_sha)
                    ),
                )
            )
        return sorted(heads, key=lambda head: head.ref_name)

    def integrate_core_sources(self, team_name) -> list[dict]:
        """Integrate each maximal teammate Core source independently."""
        results = []
        for head in self.list_core_source_heads(team_name):
            if not head.is_maximal:
                continue
            result = provisioning.integrate_core_events(
                self.root_dir, self.participant_hex, team_name, head.head_sha
            )
            results.append({
                **result,
                "ref_name": head.ref_name,
                "teammate_id": head.teammate_id,
            })
        return results

    def _teammate_core_heads(self, team_name) -> list[tuple[CoreSourceHead, list]]:
        """Each newest Core fetched from a current teammate, with what in it waits for a person."""
        current = {t["id"] for t in provisioning.list_teammates(
            self.root_dir, self.participant_hex, team_name)}
        _team_id, own = provisioning._team_row(self.root_dir, self.participant_hex, team_name)
        heads = {
            head.head_sha: head for head in self.list_core_source_heads(team_name)
            if head.source_kind == "teammate" and head.is_maximal and not head.contained_in_main
            and head.teammate_id in current - {own.hex()}
        }
        found = provisioning.core_changes_waiting_for_person(
            self.root_dir, self.participant_hex, team_name, list(heads))
        return [(heads[sha], waiting) for sha, waiting in found.items()]

    def teammate_news_waiting(self, team_name) -> list[dict]:
        """What teammates decided that this device won't take in until its person agrees.

        Worked out afresh from what was fetched, so it survives a restart.
        "from" is whose copy it came in. Each change says who signed it.
        """
        names = {t["id"]: t["display_name"] for t in provisioning.list_teammates(
            self.root_dir, self.participant_hex, team_name, include_removed=True)}
        apps = provisioning.berth_app_names(self.root_dir, self.participant_hex, team_name)

        def name(teammate):
            return teammate and (names.get(teammate.hex()) or "a teammate")

        def show(change):
            return {
                "kind": change.kind, "by": name(change.by), "about": name(change.about),
                "app": change.berth and apps.get(change.berth, "an app"), "detail": change.detail,
                "takes_effect": change.takes_effect, "choices": [show(choice) for choice in change.choices],
            }

        return [
            {
                "from": names.get(head.teammate_id) or "a teammate",
                "head_sha": head.head_sha,
                "can_accept": teammate_news.can_accept(waiting),
                "changes": [show(change) for change in waiting],
            }
            for head, waiting in self._teammate_core_heads(team_name) if waiting
        ]

    async def accept_teammate_news(self, team_name, head_sha):
        """Take in one fetched Core because the person agreed to what it changes.

        head_sha names exactly what they were shown. Raises ValueError if
        nothing with that name is waiting any more, if it fails a check, or if
        it holds something that accepting can't settle.
        """
        async with self._team_lock(team_name):
            [waiting] = [w for head, w in self._teammate_core_heads(team_name)
                         if head.head_sha == head_sha and w] or [None]
            if waiting is None:
                raise ValueError("That change is no longer waiting. Look at the list again.")
            if not teammate_news.can_accept(waiting):
                raise ValueError("Accepting can't settle this. Look at the list again.")
            result = provisioning.integrate_core_events(
                self.root_dir, self.participant_hex, team_name, head_sha,
                accepted_roles=[(c.about, c.berth) for c in waiting if c.kind == "role" and c.takes_effect])
            if result["outcome"] == "refused":
                raise ValueError(f"That change failed a check ({result['code']}), so nothing was taken in.")
            await self.tell_hub_team_changed(team_name)

    async def take_in_teammates_core(self, team_name) -> str:
        """Fetch each teammate's Core, and take in what needs nobody's decision.

        A Core with anything a person should decide waits whole; see
        teammate_news. Uses the team's open session. If this device had nothing
        else to push, publishes the result, so that the next person invited by
        anyone here gets all of it. That includes this device's new signing
        keys, without which teammates refuse what its apps send.

        Returns a line for the log. Raises CoreFetchRemoteError, after trying
        everyone, if someone's storage or the Hub couldn't be reached.
        """
        _team_id, own = provisioning._team_row(self.root_dir, self.participant_hex, team_name)
        teammates = [t["id"] for t in provisioning.list_teammates(
            self.root_dir, self.participant_hex, team_name) if t["id"] != own.hex()]
        unreachable = None
        async with self._team_lock(team_name):
            for teammate in teammates:
                try:
                    await self.fetch_teammate_core(team_name, teammate)
                except (CorePublicationMissingError, PeerStorageUnknownError):
                    pass  # they haven't pushed yet, or we have yet to hear where
                except CoreFetchRemoteError as exc:
                    unreachable = exc
                except (CorePublicationPendingError, InvalidCoreChainError, CoreRefPersistenceError) as exc:
                    _LOG.warning("Could not take in the Core of %s: %s", teammate[:8], exc)
            nothing_waiting = self._nothing_waits_for_push(team_name)
            taken, held = 0, 0
            for head, waiting in self._teammate_core_heads(team_name):
                # Taking in the others may have changed what this one would do.
                if waiting or provisioning.core_changes_waiting_for_person(
                        self.root_dir, self.participant_hex, team_name, [head.head_sha]).get(head.head_sha, True):
                    held += 1
                    continue
                result = provisioning.integrate_core_events(
                    self.root_dir, self.participant_hex, team_name, head.head_sha)
                if result["code"] is not None:
                    _LOG.warning("The Core of %s was not taken in cleanly: %s", head.teammate_id[:8], result["code"])
                taken += result["outcome"] == "integrated"
            # Besides news, this may be the key that an app here has just started signing with.
            if nothing_waiting and self.get_team_sync_status(team_name) == "needs_push":
                await self._publish_what_needs_nobody(team_name)
            if taken:
                await self.tell_hub_team_changed(team_name)
        if unreachable is not None:
            raise unreachable
        return f"took in {taken}, {held} waiting for the person"

    def complete_invitation_acceptance(self, team_name, acceptance_b64) -> dict:
        """Record invitee acceptance and finalize when quorum is met.

        Returns provisioning's route-delivery and admission report so callers
        can tell the inviter whether a route arrived with the acceptance.
        """
        return provisioning.complete_invitation_acceptance(
            self.root_dir, self.participant_hex, team_name, acceptance_b64
        )

    def import_admission_package(self, team_name, package_token) -> bool:
        """Store the admission package token the inviter delivered after finalizing.

        Returns True when new records were stored, False when it was a no-op.
        """
        package_bytes = provisioning.decode_admission_package_token(package_token)
        return provisioning.import_admission_package(
            self.root_dir, self.participant_hex, team_name, package_bytes
        )

    def endorse_admission(self, team_name, proposal_id):
        """Record this teammate's endorsement of an admission proposal."""
        provisioning.endorse_admission(
            self.root_dir,
            self.participant_hex,
            team_name,
            proposal_id,
        )

    def finalize_admission(self, team_name, proposal_id) -> dict:
        """Finalize a quorum-met admission proposal as the inviter.

        Returns provisioning's `{"admission_package"}`, a token for the
        inviter to deliver to the invitee.
        """
        return provisioning.finalize_admission(
            self.root_dir,
            self.participant_hex,
            team_name,
            proposal_id,
        )

    async def wait_for_team_news(self, team_name: str, since: str | None, timeout: int) -> str:
        """Wait until the Hub's marker for the team differs from since, or until timeout, and return it.

        Without since, or with a timeout of 0, returns the present marker at once.
        """
        # The Hub holds the watch open for timeout seconds. A stalled Hub
        # should cost the caller little more than that, not the long read
        # timeout that cloud transfers need.
        async with self._hub_http(httpx.Timeout(timeout + 10, connect=5.0)) as http:
            session = await self._hub_session(http, team_name)
            return (await session.watch_notifications(since, timeout=timeout))["marker"]

    async def wait_for_team_admission_signal(self, team_name: str, timeout: int = 15) -> bool:
        """Wait for news of the team, which may include fresh admission events.

        Returns whether the Hub answered.
        """
        if (team_name, "encrypted") not in self._sessions:
            return False
        try:
            now = await self.wait_for_team_news(team_name, None, 0)
            await self.wait_for_team_news(team_name, now, timeout)
        except SmallSeaHubUnavailable:
            return False
        except Exception:
            _LOG.exception("Admission-event watch failed for team %s", team_name)
            return False
        return True

    # --- Notification services ---

    def set_notification_service(self, protocol, url, access_key=None, access_token=None):
        """Upsert a notification service in this participant's NoteToSelf DB.

        Replaces any existing row with the same protocol, so safe to call
        repeatedly (e.g. to update the URL of an existing ntfy server).
        Returns the new notification service ID hex.
        """
        return provisioning.set_notification_service(
            self.root_dir, self.participant_hex, protocol, url,
            access_key=access_key, access_token=access_token,
        )
