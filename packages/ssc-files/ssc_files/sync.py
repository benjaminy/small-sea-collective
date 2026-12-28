"""Hub-backed sync helpers for Small Sea Collective Files."""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import tomllib
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional

import httpx
from cod_sync.format import LinkFormatError, UnsupportedLinkVersionError
from cod_sync.repo import RepoError
from cod_sync.store import PeerSmallSeaStore, SmallSeaStore, StoreError
from cod_sync.protocol import (
    CodSyncError,
    LocalHeadChangedError,
    NoPublishedHeadError,
    PublicationFailedError,
    PublicationIntegrationRequiredError,
    PublicationOutcomeUnresolvedError,
    PublicationRetryableError,
)
from small_sea_client import client as hub_client
from small_sea_client.client import SmallSeaError, SmallSeaHubUnavailable, SmallSeaSession

from ssc_files import files

_CONFIG_PATH = pathlib.Path.home() / ".config" / "small-sea" / "files.toml"
HUB_APP_NAME = "SmallSeaCollectiveFiles"
_CLI_CLIENT_NAME = "SmallSeaCollectiveFilesCLI"
# Generous on reads and writes, which carry whole bundles; short on connect,
# so an absent Hub is reported at once.
_HUB_TIMEOUT = httpx.Timeout(300.0, connect=5.0)
# What the Hub, the storage behind it, or a damaged upload can raise during a fetch.
FETCH_ERRORS = (StoreError, CodSyncError, LinkFormatError, UnsupportedLinkVersionError, RepoError,
                SmallSeaError, SmallSeaHubUnavailable, httpx.HTTPError)


class FilesSyncError(Exception):
    """Base class for Small Sea Collective Files sync failures."""

    # Set when a fetch found an older copy of one thing before failing on another.
    older_copy_warning: str | None = None


class MissingConfigError(FilesSyncError):
    """Required Files configuration is absent."""


class LoginRequiredError(FilesSyncError):
    """A valid cached team session is not available."""


class TeamNotMaterializedError(FilesSyncError):
    """Files has no local materialization for the named team yet.

    Run `ssc-files login <team_name>` once to establish the team's
    local materialization. After that, offline operations can resolve the
    friendly name without contacting the Hub.
    """


class AmbiguousTeamNameError(FilesSyncError):
    """Multiple materialized teams share the same friendly name.

    Disambiguation by friendly name is no longer sufficient; the caller must
    select among the candidate team_ids. (#113/#115 territory.)
    """


class PublicationError(FilesSyncError):
    """A Cod Sync publication that did not finish unattended.

    ``publication`` is the typed Cod Sync error, which carries the heads,
    etags, and write phase that describe what actually happened. Callers and
    surfaces read those fields; nothing here parses a store message.
    """

    def __init__(self, message: str, scope: str, publication: PublicationFailedError):
        self.scope = scope
        self.publication = publication
        # The sentence a surface shows a person, without the Cod Sync
        # diagnostics that belong in a terminal or a log.
        self.user_message = f"{scope} push: {message}"
        super().__init__(f"{scope} push: {message} ({publication})")


class PushRetryableError(PublicationError):
    """The attempt is closed, so a new push may be attempted.

    Nothing is retried here. A later push observes the stored chain afresh.
    """

    def __init__(self, scope: str, publication: PublicationFailedError):
        super().__init__(
            "this attempt can no longer change the cloud head; push again",
            scope,
            publication,
        )


class PushConflictError(PublicationError):
    """The cloud holds commits this device's history does not contain.

    The competing state is parked locally, so the fix is a self-store
    integration, not a teammate pull.
    """

    def __init__(self, scope: str, publication: PublicationFailedError, hint: str):
        super().__init__(
            f"the cloud holds commits this device does not have; run {hint}",
            scope,
            publication,
        )


class PushOutcomeUnresolvedError(PublicationError):
    """The push may or may not have moved the cloud head."""

    def __init__(self, scope: str, publication: PublicationFailedError):
        super().__init__(
            f"the cloud state could not be proven; check the {scope} before pushing again",
            scope,
            publication,
        )


class NothingToPushError(FilesSyncError):
    """A push was requested but there are no new commits."""


class PullConflictError(FilesSyncError):
    """A pull completed with unresolved merge conflicts."""

    def __init__(self, scope: str, paths: list[str]):
        self.scope = scope
        self.paths = paths
        path_text = ", ".join(paths) if paths else "unknown files"
        super().__init__(f"{scope} merge conflict: {path_text}")


class WouldConflictError(FilesSyncError):
    """A merge told to refuse conflicts might have one, and changed nothing.

    paths is empty when several unrelated versions are waiting, because then
    the merge is refused without working out which files conflict.
    """

    def __init__(self, scope: str, paths: list[str]):
        self.scope = scope
        self.paths = paths
        super().__init__(
            f"Merging would conflict in: {', '.join(paths)}" if paths
            else "Several unrelated versions are waiting to be merged"
        )


class UnauthorizedHistoryError(FilesSyncError):
    """A fetched head contains commits the Hub did not authorize.

    waiting describes the commits when every one of them needs only the user's
    decision, because a removed teammate signed it. Otherwise it is empty.
    """

    def __init__(self, refusal):
        self.refusal = refusal
        self.refusals = refusal.refusals
        self.waiting = []
        if all(r["result"] == "needs_decision" for r in self.refusals):
            self.waiting = [
                {"commit": r["commit"], "teammate_id": r["teammate_id"],
                 **files.describe_commit(refusal.git_dir, r["commit"])}
                for r in self.refusals
            ]
            super().__init__(
                f"{len(self.waiting)} commit(s) signed by a removed teammate need your decision. "
                "Check for updates or merge on the Files web page to see and accept them."
            )
            return
        first = self.refusals[0]
        super().__init__(
            f"Fetched history refused for {len(self.refusals)} commit(s): "
            f"{first['result']}: {first.get('reason', '')}"
        )


@contextlib.asynccontextmanager
async def _surfacing_refusals():
    try:
        yield
    except files.UnauthorizedHistoryError as exc:
        raise UnauthorizedHistoryError(exc) from exc


class SplitVersionError(FilesSyncError):
    """A teammate's storage shows a version that conflicts with the one already fetched."""

    def __init__(self, teammate_id: str, what: str, cause: files.SplitVersionError):
        parked, shown = cause.parked_sha[:12], cause.shown_sha[:12]
        message = (
            f"The storage for {teammate_id} shows a version of {what} that conflicts with the one "
            "you already fetched from them. Neither builds on the other. "
        )
        if cause.reused_id_of is None:
            message += (
                "Files changed nothing in your folder and kept both versions. "
                f"Ask your teammate which one is right: {parked} (fetched earlier) or {shown} (shown now)."
            )
        else:
            message += (
                f"Files changed nothing in your folder and kept {parked} (fetched earlier), "
                f"but it did not keep {shown} (shown now). That upload has the same ID as another "
                f"conflicting version, {cause.reused_id_of[:12]}, which Files did keep. "
                "Two uploads should never share an ID, so ask your teammate to check the computer "
                "that uploaded them."
            )
        super().__init__(message)


class FetchFailedError(FilesSyncError):
    """A fetch from a teammate stopped. The original error is the ``__cause__``."""

    def __init__(self, teammate_id: str, what: str, cause: Exception):
        super().__init__(
            f"Couldn't fetch {what} from {teammate_id}: {cause}. Nothing in your folder changed."
        )


@contextlib.contextmanager
def _explaining_fetch(teammate_id: str, what: str):
    """Turn the ways that a fetch from a teammate can fail into errors the user can read."""
    try:
        yield
    except files.SplitVersionError as exc:
        raise SplitVersionError(teammate_id, what, exc) from exc
    except files.UnauthorizedHistoryError as exc:
        raise UnauthorizedHistoryError(exc) from exc
    except FETCH_ERRORS as exc:
        raise FetchFailedError(teammate_id, what, exc) from exc


class DirtyCheckoutError(FilesSyncError):
    """Merge rejected because the checkout has uncommitted changes.

    Publish or manually discard all changes (including untracked files)
    before integrating changes from teammates.
    """

    def __init__(self, paths: list[str]):
        self.paths = paths
        path_text = ", ".join(paths) if paths else "unknown files"
        super().__init__(f"Checkout is not clean: {path_text}")


class NoCheckoutError(FilesSyncError):
    """Merge rejected because no checkout is attached to this niche.

    The ``residency`` field mirrors files.NicheResidency and tells the caller
    why there is no checkout:
    - NicheResidency.REMOTE_ONLY: fetch the niche first, then attach a checkout.
    - NicheResidency.CACHED: the niche is local; attach a checkout directly.
    """

    def __init__(self, team_name: str, niche_name: str, residency=None):
        self.team_name = team_name
        self.niche_name = niche_name
        self.residency = residency
        super().__init__(
            f"Niche '{niche_name}' in team '{team_name}' has no local checkout. "
            + (
                "The niche has no local data yet. Run fetch first, then attach a checkout."
                if residency is not None and residency.value == "remote_only"
                else "Attach a checkout before merging."
            )
        )


class StaleCheckoutError(FilesSyncError):
    """Merge rejected because the registered checkout directory no longer exists.

    Remove the stale registration and re-attach at the correct path.
    """

    def __init__(self, team_name: str, niche_name: str, checkout_path: str):
        self.team_name = team_name
        self.niche_name = niche_name
        self.checkout_path = checkout_path
        super().__init__(
            f"Registered checkout '{checkout_path}' for niche '{niche_name}' no longer "
            "exists on disk. Remove the stale registration and re-attach."
        )


def _older_copy_warning(teammate_id: str, older: list[str]) -> str:
    return (
        f"The storage for {teammate_id} returned an older copy of {' and '.join(older)} "
        "than this computer already has. The newer copy is still here. "
        "Storage can be slow to show a recent upload, so check again in a few minutes. "
        "If this keeps happening, ask your teammate whether they have uploaded anything newer."
    )


@dataclass
class FetchResult:
    teammate_id: str
    registry_sha: str | None
    niche_sha: str | None
    # The teammate's storage offered an older copy than the one already here.
    older_registry: bool = False
    older_niche: bool = False

    @property
    def older_copy_warning(self) -> str | None:
        """What to tell the user if the teammate's storage went backwards, else None."""
        older = [what for what, is_older in (("this folder", self.older_niche),
                                             ("the list of folders", self.older_registry)) if is_older]
        return _older_copy_warning(self.teammate_id, older) if older else None


@dataclass
class MergeResult:
    teammate_id: str
    registry_sha: str | None
    niche_sha: str | None


@dataclass
class SelfMergeResult:
    """Parked self-store heads integrated by one `merge --from-self` run.

    Empty lists mean nothing was outstanding — either no publication ever
    observed a competing head, or an earlier run already integrated them.
    """
    registry_shas: list[str]
    niche_shas: list[str]

    @property
    def merged_anything(self) -> bool:
        return bool(self.registry_shas or self.niche_shas)


@dataclass
class SelfConflictStatus:
    """Parked self-store heads a `merge --from-self` run would integrate now.

    Read from the parked refs rather than from a publication result, so a
    surface still offers the integration in a later process.
    """
    registry_shas: list[str]
    niche_shas: list[str]

    @property
    def outstanding(self) -> bool:
        return bool(self.registry_shas or self.niche_shas)


@dataclass
class PeerUpdateStatus:
    teammate_id: str
    parked_sha: str | None
    ready_to_merge: bool
    already_merged: bool
    registry_sha: str | None
    niche_sha: str | None
    last_fetched_sha: str | None
    last_merged_sha: str | None
    current_signal_count: int = 0
    last_seen_signal_count: int = 0

    @property
    def has_unfetched_hint(self) -> bool:
        """True when the peer's signal count has advanced past the local watermark."""
        return self.current_signal_count > self.last_seen_signal_count


@dataclass
class LoginResult:
    session_token: str
    session_info: dict
    auto_approved: bool


def config_path() -> pathlib.Path:
    """Return the Files config path, honoring a test override env var."""
    override = os.environ.get("SMALL_SEA_FILES_CONFIG")
    if override:
        return pathlib.Path(override)
    return _CONFIG_PATH


def load_config() -> dict:
    """Load Files config if present, otherwise return an empty config dict."""
    path = config_path()
    if not path.exists():
        return {}
    with open(path, "rb") as f:
        config = tomllib.load(f)
    config.setdefault("team_sessions", {})
    return config


def save_config(config: dict) -> None:
    """Persist Files config as a small TOML file."""
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_dump_toml(config))


def _dump_toml(config: dict) -> str:
    lines = []
    for key in ("files_root", "participant_hex"):
        value = config.get(key)
        if value:
            lines.append(f"{key} = {json.dumps(str(value))}")

    hub_port = config.get("hub_port")
    if hub_port is not None:
        lines.append(f"hub_port = {int(hub_port)}")

    team_sessions = config.get("team_sessions") or {}
    for team_name in sorted(team_sessions):
        entry = team_sessions[team_name] or {}
        token = entry.get("session_token")
        if not token:
            continue
        if lines:
            lines.append("")
        lines.append(f"[team_sessions.{json.dumps(team_name)}]")
        lines.append(f"session_token = {json.dumps(str(token))}")

    return "\n".join(lines) + ("\n" if lines else "")


def store_session_token(team_name: str, session_token: str) -> None:
    """Persist a confirmed Hub session token for a team."""
    config = load_config()
    team_sessions = config.setdefault("team_sessions", {})
    team_sessions.setdefault(team_name, {})
    team_sessions[team_name]["session_token"] = session_token
    save_config(config)


def clear_session_token(team_name: str) -> None:
    """Remove any cached Hub session token for a team."""
    config = load_config()
    team_sessions = config.setdefault("team_sessions", {})
    if team_name in team_sessions:
        team_sessions.pop(team_name, None)
        save_config(config)


def get_signal_watermark(
    files_root: str,
    participant_hex: str,
    context,
    teammate_id: str,
) -> int:
    """Return the last-seen signal count for a peer, defaulting to 0."""
    return files.get_peer_signal_watermark(
        files_root, participant_hex, context, teammate_id
    )


def set_signal_watermark(
    files_root: str,
    participant_hex: str,
    context,
    teammate_id: str,
    count: int,
) -> None:
    """Persist a signal-count watermark for a peer."""
    files.set_peer_signal_watermark(
        files_root, participant_hex, context, teammate_id, count
    )


def clear_signal_watermark(
    files_root: str,
    participant_hex: str,
    context,
    teammate_id: str,
) -> None:
    """Remove any persisted signal-count watermark for a peer."""
    files.clear_peer_signal_watermark(
        files_root, participant_hex, context, teammate_id
    )


def registry_path_prefix() -> str:
    return "registry/"


def niche_path_prefix(niche_name: str) -> str:
    return f"niches/{niche_name}/"


async def finalize_login(
    files_root: str,
    team_name: str,
    participant_hex: str,
    session: SmallSeaSession,
) -> dict:
    """Validate a freshly-obtained Hub session, materialize the team locally,
    and persist the session token.

    Shared between the CLI login flow (`login_team`) and the web session
    request/confirm endpoints. Returns the session_info dict for the caller's
    convenience.
    """
    info = await session.session_info()
    if info.get("team_name") != team_name:
        raise FilesSyncError(
            f"Hub returned session for team {info.get('team_name')!r}, expected {team_name!r}"
        )
    if info.get("app_name") != HUB_APP_NAME:
        raise FilesSyncError(
            f"Hub returned app {info.get('app_name')!r}, expected {HUB_APP_NAME!r}"
        )

    context = files.materialization_context_from_session_info(info)
    if context.participant_hex != participant_hex:
        raise FilesSyncError(
            f"Hub session for {team_name!r} belongs to participant "
            f"{context.participant_hex!r}, not {participant_hex!r}."
        )
    files.init_files(files_root, participant_hex)
    files.materialize_team(files_root, context)
    store_session_token(team_name, session.token)
    return info


async def login_team(
    files_root: str,
    team_name: str,
    participant_hex: str,
    hub_port: int = hub_client.DEFAULT_PORT,
    *,
    pin_reader: Optional[Callable[[str], str]] = None,
    _http_client=None,
) -> LoginResult:
    """Open or request a team-scoped Hub session, materialize the team locally,
    and persist the session token.

    This is the single Files entry point that legitimately needs the Hub to
    discover team_id for a friendly team_name. After login, the team's
    metadata.json holds team_id; offline operations resolve from there.
    """
    async with hub_http(hub_port, _http_client) as http:
        session, pending_id = await hub_client.start_session(
            http, participant_hex, HUB_APP_NAME, team_name, _CLI_CLIENT_NAME
        )

        auto_approved = session is not None
        if session is None:
            if pin_reader is None:
                raise LoginRequiredError("A PIN is required to complete Files login.")
            session = await hub_client.confirm_session(
                http, pending_id, pin_reader(pending_id).strip()
            )

        info = await finalize_login(files_root, team_name, participant_hex, session)
    return LoginResult(
        session_token=session.token,
        session_info=info,
        auto_approved=auto_approved,
    )


@contextlib.asynccontextmanager
async def hub_http(hub_port: int = hub_client.DEFAULT_PORT, _http_client=None):
    """A new async HTTP client for the Hub, closed when the block ends.

    Each Hub-facing function opens its own, so no connection outlives the
    call or the event loop that made it. A test that injects a sync client
    gets the Hub that client reaches.
    """
    hub_url = (
        str(getattr(_http_client, "base_url", "") or "")
        or f"http://127.0.0.1:{hub_port}"
    )
    async with httpx.AsyncClient(
        base_url=hub_url,
        transport=hub_client.async_transport_for(_http_client, hub_url),
        timeout=_HUB_TIMEOUT,
    ) as http:
        yield http


def get_team_session(team_name: str, http: httpx.AsyncClient) -> SmallSeaSession:
    """Construct an async Hub session on http from the cached token for this team.

    Does NOT contact the Hub. Token staleness or revocation surfaces at the
    moment of actual use, when the Hub rejects the request. The caller should
    suggest re-running `ssc-files login <team_name>` in that case.
    """
    return SmallSeaSession(http, cached_session_token(team_name))


def cached_session_token(team_name: str) -> str:
    """The cached Hub session token for this team, read from the config file."""
    config = load_config()
    token = (
        (config.get("team_sessions") or {})
        .get(team_name, {})
        .get("session_token")
    )
    if not token:
        raise LoginRequiredError(
            f"No cached Hub session for {team_name!r}. Run `ssc-files login {team_name}`."
        )
    return token


def hub_verifier(
    session_token: str, hub_port: int = hub_client.DEFAULT_PORT, *, _http_client=None
) -> Callable[[pathlib.Path | str, str], Awaitable[dict]]:
    """An async history check for a CommitSigner, under one Hub session.

    Each check opens its own Hub connection, so the signer can outlive the
    connection it was built on.
    """
    async def verify(git_dir, head):
        async with hub_http(hub_port, _http_client) as http:
            return await SmallSeaSession(http, session_token).verify_history(git_dir, head)

    return verify


async def commit_signer(team_name, hub_port=hub_client.DEFAULT_PORT, *, _http_client=None):
    """A signer bound to the team's cached session as it stands now."""
    token = cached_session_token(team_name)
    async with hub_http(hub_port, _http_client) as http:
        return await files.CommitSigner.from_session(
            SmallSeaSession(http, token),
            f"http://127.0.0.1:{hub_port}",
            hub_verifier(token, hub_port, _http_client=_http_client),
        )


async def accept_commits(
    team_name: str, commits: list[str], hub_port: int = hub_client.DEFAULT_PORT, *, _http_client=None
) -> None:
    """Tell the Hub that the user accepts exactly these commits by a removed teammate."""
    async with hub_http(hub_port, _http_client) as http:
        await get_team_session(team_name, http).accept_commits(commits)


async def list_team_peers(
    team_name: str,
    hub_port: int = hub_client.DEFAULT_PORT,
    *,
    _http_client=None,
) -> list[dict]:
    """Return best-effort peer info for a cached team session."""
    async with hub_http(hub_port, _http_client) as http:
        return await get_team_session(team_name, http).session_peers()


def resolve_team_context(files_root: str, participant_hex: str, team_name: str):
    """Resolve a Files team context for a friendly team_name from local state only.

    Scans the participant's materialized teams (metadata.json files) and
    returns the unique matching FilesMaterializationContext. Never contacts
    the Hub: once a team has been logged into, its team_id is durable on
    disk. Raises TeamNotMaterializedError if no match, AmbiguousTeamNameError
    if two materialized teams share the same friendly name.
    """
    matches = [
        ctx for ctx in files.iter_materialized_teams(files_root, participant_hex)
        if ctx.team_name == team_name
    ]
    if not matches:
        raise TeamNotMaterializedError(
            f"No materialized team named {team_name!r} for this participant. "
            f"Run `ssc-files login {team_name}` first."
        )
    if len(matches) > 1:
        raise AmbiguousTeamNameError(
            f"Multiple materialized teams named {team_name!r}: "
            + ", ".join(ctx.berth_id for ctx in matches)
        )
    return matches[0]


def make_registry_remote(session: SmallSeaSession) -> SmallSeaStore:
    return SmallSeaStore(session.token, session._http, path_prefix=registry_path_prefix())


def make_niche_remote(niche_name: str, session: SmallSeaSession) -> SmallSeaStore:
    return SmallSeaStore(session.token, session._http, path_prefix=niche_path_prefix(niche_name))


def make_peer_registry_remote(teammate_id: str, session: SmallSeaSession) -> PeerSmallSeaStore:
    return PeerSmallSeaStore(
        session.token, teammate_id, session._http, path_prefix=registry_path_prefix()
    )


def make_peer_niche_remote(
    niche_name: str,
    teammate_id: str,
    session: SmallSeaSession,
) -> PeerSmallSeaStore:
    return PeerSmallSeaStore(
        session.token, teammate_id, session._http, path_prefix=niche_path_prefix(niche_name)
    )


async def push_via_hub(
    files_root: str,
    participant_hex: str,
    team_name: str,
    niche_name: str,
    *,
    hub_port: int = hub_client.DEFAULT_PORT,
    _http_client=None,
    only_this_niche: bool = False,
) -> None:
    """Push a niche and its registry through the Hub using a cached session.

    Success confirms publication of the niche and registry. Another device
    may still need this device to upload a sender key distribution or publish
    the signing delegation in Core before it can read and verify the edit.

    These are two independent publications. An already-present niche does not
    prove the registry is published — an earlier push could have moved the
    niche and then failed on the registry — so the registry is published
    whenever the niche publication finished, and "nothing to push" is decided
    afterwards from every result.

    When the Hub's readers marker has changed, someone may be unable to open
    what this device uploaded before. The push then sends full history, and
    also uploads again the other niches this device pushed, unless they have
    changes nobody has asked to push. With only_this_niche it leaves the other
    niches alone; their own next push still uploads them in full.
    """
    context = resolve_team_context(files_root, participant_hex, team_name)
    signer = await commit_signer(team_name, hub_port, _http_client=_http_client)
    async with hub_http(hub_port, _http_client) as http:
        session = SmallSeaSession(http, signer.session_token)
        await session.ensure_cloud_ready()
        # Read before any upload: if it changes meanwhile, we record the older
        # value, and the next push sends full history again.
        marker = await session.readers_marker()

        async def push(scope, name, hint_niche, selected=None):
            """Publish one niche, or the registry if name is None. Return whether anything was uploaded."""
            last = selected or files.last_upload(files_root, participant_hex, context, name)
            last_marker = last["readers_marker"] if last else None
            full = marker is not None and marker != last_marker
            # Unchanged work that another device uploaded is for it to upload
            # again. Doing it here would lock out anyone without our key.
            options = dict(signer=signer, full_history=full, refresh_link_uid=last["link_uid"] if last else None)
            if selected is not None:
                options["expected_head"] = selected["head"]
            if name is None:
                publishing = files.push_registry(
                    files_root, participant_hex, context, make_registry_remote(session), **options)
            else:
                publishing = files.push_niche(
                    files_root, participant_hex, context, name, make_niche_remote(name, session),
                    **options)
            result = await _publish(
                scope, f"`ssc-files merge --from-self {team_name} {hint_niche}`", publishing)
            # Another device's upload may be the one stored. Then we still owe
            # a full one, if this device has uploaded before.
            ours = result.observed_link_uid == result.attempted_link_uid
            if ours:
                files.record_upload(
                    files_root, participant_hex, context, name, result.attempted_head,
                    result.observed_link_uid, marker)
            return ours

        uploaded = [
            await push("niche", niche_name, niche_name),
            await push("registry", None, niche_name),
        ]
        if marker is not None and not only_this_niche:
            for selected in files.niches_to_upload_again(files_root, participant_hex, context, marker):
                name = selected["niche_name"]
                if name == niche_name:
                    continue
                try:
                    uploaded.append(await push(f"niche {name!r}", name, name, selected))
                except LocalHeadChangedError:
                    # Someone committed a draft while another folder was uploading.
                    continue
                except PushConflictError:
                    # Another device's work has to be merged first, as pushing
                    # this niche itself will say.
                    pass
    if not any(uploaded):
        raise NothingToPushError(
            f"No new commits to push for niche {niche_name!r}."
        )


async def unreadable_marker(files_root, participant_hex, team_name, niche_name, *, hub_port, _http_client=None):
    """Return the Hub's readers marker if someone may be unable to open what this device last uploaded.

    Looks at this niche and the registry, and only while the last upload is
    still the current version; otherwise another device's upload, or the next
    push, covers it. Returns None if nothing needs uploading again.
    """
    context = resolve_team_context(files_root, participant_hex, team_name)
    async with hub_http(hub_port, _http_client) as http:
        marker = await get_team_session(team_name, http).readers_marker()
    if marker is None:
        return None
    for name, git_dir in ((niche_name, files._niche_git_dir(files_root, context, niche_name)),
                          (None, files._registry_git_dir(files_root, context))):
        last = files.last_upload(files_root, participant_hex, context, name)
        if last and last["readers_marker"] != marker and last["head"] == files._resolve_ref(git_dir, "HEAD"):
            return marker
    return None


async def _publish(scope: str, merge_hint: str, publish: Awaitable):
    """Run one Cod Sync publication and translate its three attention states.

    Cod Sync makes at most one head write and observes at most twice; a failed
    publication is never retried here.
    """
    try:
        async with _surfacing_refusals():
            return await publish
    except PublicationIntegrationRequiredError as exc:
        raise PushConflictError(scope, exc, merge_hint) from exc
    except PublicationOutcomeUnresolvedError as exc:
        raise PushOutcomeUnresolvedError(scope, exc) from exc
    except PublicationRetryableError as exc:
        raise PushRetryableError(scope, exc) from exc


async def pull_via_hub(
    files_root: str,
    participant_hex: str,
    team_name: str,
    niche_name: str,
    from_teammate_id: str,
    *,
    hub_port: int = hub_client.DEFAULT_PORT,
    _http_client=None,
) -> None:
    """Pull a registry and niche from a peer through the Hub."""
    await fetch_via_hub(
        files_root,
        participant_hex,
        team_name,
        niche_name,
        from_teammate_id,
        hub_port=hub_port,
        _http_client=_http_client,
    )
    await merge_via_hub(
        files_root,
        participant_hex,
        team_name,
        niche_name,
        from_teammate_id,
        hub_port=hub_port,
        _http_client=_http_client,
    )


async def fetch_via_hub(
    files_root: str,
    participant_hex: str,
    team_name: str,
    niche_name: str,
    from_teammate_id: str,
    *,
    hub_port: int = hub_client.DEFAULT_PORT,
    _http_client=None,
) -> FetchResult:
    """Fetch a registry and niche from a peer through the Hub without merging."""
    context = resolve_team_context(files_root, participant_hex, team_name)
    with _explaining_fetch(from_teammate_id, "anything"):
        signer = await commit_signer(team_name, hub_port, _http_client=_http_client)
    async with hub_http(hub_port, _http_client) as http:
        session = SmallSeaSession(http, signer.session_token)

        # Observe signal_count BEFORE fetching. If the peer pushes again during
        # the fetch, we intentionally record the pre-second-push count so the
        # next poll shows a hint (phantom-hint trade-off: one extra no-op fetch
        # beats silently dropping a signal). Non-fatal if peers cannot be listed.
        observed_signal_count = 0
        try:
            for peer in await session.session_peers():
                if peer["teammate_id"] == from_teammate_id:
                    observed_signal_count = int(peer.get("signal_count", 0))
                    break
        except Exception:
            pass

        with _explaining_fetch(from_teammate_id, "the list of folders"):
            registry = await files.fetch_registry(
                files_root,
                participant_hex,
                context,
                from_teammate_id,
                make_peer_registry_remote(from_teammate_id, session),
                signer=signer,
            )
        try:
            with _explaining_fetch(from_teammate_id, "this folder"):
                niche = await files.fetch_niche(
                    files_root,
                    participant_hex,
                    context,
                    niche_name,
                    from_teammate_id,
                    make_peer_niche_remote(niche_name, from_teammate_id, session),
                    signer=signer,
                )
        except FilesSyncError as exc:
            # No FetchResult will carry this warning, so the error has to.
            if registry.offered_older:
                exc.older_copy_warning = _older_copy_warning(from_teammate_id, ["the list of folders"])
            raise

    # An older copy can't be what the signal announced, so keep the hint that
    # something new is waiting.
    if not (registry.offered_older or niche.offered_older):
        set_signal_watermark(
            files_root, participant_hex, context, from_teammate_id, observed_signal_count
        )

    return FetchResult(
        teammate_id=from_teammate_id,
        registry_sha=registry.sha,
        niche_sha=niche.sha,
        older_registry=registry.offered_older,
        older_niche=niche.offered_older,
    )


async def merge_via_hub(
    files_root: str,
    participant_hex: str,
    team_name: str,
    niche_name: str,
    from_teammate_id: str,
    *,
    hub_port: int = hub_client.DEFAULT_PORT,
    _http_client=None,
) -> MergeResult:
    """Merge already-fetched peer refs for a registry and niche.

    Preflights the niche checkout before touching the registry, so a
    dirty-checkout or no-checkout condition never leaves the registry
    merged while the niche merge is still pending.
    """
    context = resolve_team_context(files_root, participant_hex, team_name)

    # Preflight: verify niche checkout exists and is clean before merging
    # anything. Without this, a failed niche merge would leave the registry
    # already integrated — a partially-merged state the user cannot easily undo.
    checkout = files.get_checkout(files_root, participant_hex, context, niche_name)
    if checkout is None:
        residency = files.niche_residency(files_root, participant_hex, context, niche_name)
        raise NoCheckoutError(context.team_name, niche_name, residency)
    if not pathlib.Path(checkout).exists():
        raise StaleCheckoutError(context.team_name, niche_name, checkout)
    dirty_entries = files.status(files_root, participant_hex, context, niche_name, checkout)
    if dirty_entries:
        raise DirtyCheckoutError([e["path"] for e in dirty_entries])

    signer = await commit_signer(team_name, hub_port, _http_client=_http_client)

    try:
        registry_sha = await files.merge_registry(
            files_root,
            participant_hex,
            context,
            from_teammate_id,
            signer=signer,
        )
    except files.MergeConflictError as exc:
        raise PullConflictError("registry", exc.paths) from exc
    except files.UnauthorizedHistoryError as exc:
        raise UnauthorizedHistoryError(exc) from exc

    try:
        niche_sha = await files.merge_niche(
            files_root,
            participant_hex,
            context,
            niche_name,
            from_teammate_id,
            signer=signer,
        )
    except files.MergeConflictError as exc:
        raise PullConflictError("niche", exc.paths) from exc
    except files.UnauthorizedHistoryError as exc:
        raise UnauthorizedHistoryError(exc) from exc
    except files.DirtyCheckoutError as exc:
        raise DirtyCheckoutError(exc.paths) from exc
    except files.NoCheckoutError as exc:
        raise NoCheckoutError(exc.team_name, exc.niche_name, exc.residency) from exc
    except files.StaleCheckoutError as exc:
        raise StaleCheckoutError(exc.team_name, exc.niche_name, exc.checkout_path) from exc

    return MergeResult(
        teammate_id=from_teammate_id,
        registry_sha=registry_sha,
        niche_sha=niche_sha,
    )


class SelfFetchPartialError(FilesSyncError):
    """The registry fetch finished but the niche fetch did not.

    The registry head stays parked; the two fetches are not atomic.
    """

    def __init__(self, registry_sha: str, niche_error: Exception):
        super().__init__(
            f"Fetched registry {registry_sha[:12]} but the niche fetch failed: {niche_error}"
        )
        self.registry_sha = registry_sha
        self.niche_error = niche_error


def keep_open_advice(keep_open, team_name):
    """What to do before leaving a computer whose uploads the user's other computers can't use yet."""
    if "manager" in keep_open:
        action = (f"Open the Manager here, request a session for '{team_name}', and leave it open. "
                  "Review any pending team changes in the Manager. Until you decide what to share, "
                  "your other computers may be unable to verify this upload.")
    else:
        action = "Leave this computer on. If this doesn't clear in a few minutes, turn on your other computers too."
    return ("Don't shut this computer down yet. Your other computers can't use its uploads "
            f"until it has sent them something more.\n{action}")


async def keep_open(team_name, *, hub_port, _http_client=None) -> list:
    """What must keep running here before the user's other computers can use what this one uploads."""
    async with hub_http(hub_port, _http_client) as http:
        return (await get_team_session(team_name, http).watch_notifications(timeout=0))["keep_open"]


def advice_for_own_update(exc, team_name, then):
    """What to do if this computer lacks the records that show who signed the user's own upload, else None.

    The user's other computer sends those records through its Manager. A key
    nobody vouches for gets the same verdict, so the advice can't promise to work.
    """
    if isinstance(exc, SelfFetchPartialError):
        exc = exc.niche_error
    if not isinstance(exc, (UnauthorizedHistoryError, files.UnauthorizedHistoryError)):
        return None
    if {row["result"] for row in exc.refusals} != {"missing_authority"}:
        return None
    return (
        "This computer doesn't know yet who signed it, which is normal just after setting up a computer.\n"
        f"On both computers, open the Manager and request a session for '{team_name}'. Keep both open for a few minutes.\n"
        f"{then}\n"
        "If that doesn't help, the cause is something else (missing_authority)."
    )


class SelfFetchNoHeadError(FilesSyncError):
    """Neither the registry nor the niche has a published head in the own store."""

    def __init__(self, niche_name: str):
        super().__init__(
            f"Your own store has no published registry and no published niche "
            f"'{niche_name}'. Nothing was fetched."
        )
        self.niche_name = niche_name


@dataclass
class SelfFetchResult:
    # None when the store has no registry head, e.g. after a push that
    # published the niche and stopped before the registry.
    registry_sha: Optional[str]
    niche_sha: str | None


async def fetch_self_via_hub(
    files_root: str,
    participant_hex: str,
    team_name: str,
    niche_name: str | None = None,
    *,
    hub_port: int = hub_client.DEFAULT_PORT,
    _http_client=None,
) -> SelfFetchResult:
    """Fetch this participant's own registry and, optionally, one niche through the Hub.

    Parks each observed head so `merge --from-self` can integrate it. Nothing
    is published and the checkout does not move. The Hub verifies the fetched
    history before Files parks its head.

    A registry with no published head is not fatal: push publishes the niche
    first, so an interrupted push can leave a niche without a registry. The
    niche is still fetched and the result reports `registry_sha=None`. Any other
    registry failure, including a malformed chain, stops the fetch.
    """
    context = resolve_team_context(files_root, participant_hex, team_name)
    signer = await commit_signer(team_name, hub_port, _http_client=_http_client)
    async with _surfacing_refusals(), hub_http(hub_port, _http_client) as http:
        session = SmallSeaSession(http, signer.session_token)
        try:
            registry_sha = await files.fetch_self_registry(
                files_root, participant_hex, context, make_registry_remote(session),
                signer=signer,
            )
        except NoPublishedHeadError:
            registry_sha = None
        if niche_name is None:
            return SelfFetchResult(registry_sha=registry_sha, niche_sha=None)
        niche_remote = make_niche_remote(niche_name, session)
        if registry_sha is None:
            try:
                niche_sha = await files.fetch_self_niche(
                    files_root, participant_hex, context, niche_name, niche_remote,
                    signer=signer,
                )
            except NoPublishedHeadError as exc:
                raise SelfFetchNoHeadError(niche_name) from exc
            return SelfFetchResult(registry_sha=None, niche_sha=niche_sha)
        try:
            niche_sha = await files.fetch_self_niche(
                files_root, participant_hex, context, niche_name, niche_remote,
                signer=signer,
            )
        except Exception as exc:
            raise SelfFetchPartialError(registry_sha, exc) from exc
    return SelfFetchResult(registry_sha=registry_sha, niche_sha=niche_sha)


async def merge_self(
    files_root: str,
    participant_hex: str,
    team_name: str,
    niche_name: str,
    *,
    hub_port: int = hub_client.DEFAULT_PORT,
    _http_client=None,
    refuse_conflicts: bool = False,
    recheck=None,
) -> SelfMergeResult:
    """Integrate parked heads from this participant's own cloud chains.

    Cod Sync parks a competing self-store head during publication, so this
    operation merges what is already validated and stored. It asks the Hub for
    signing context before merging. The person publishes again afterwards.

    Preflights the niche checkout before merging anything, for the same reason
    merge_via_hub does: a blocked niche merge must not leave the registry
    already integrated.

    A conflicting merge normally leaves conflict markers in the checkout and
    raises PullConflictError. With refuse_conflicts it raises
    WouldConflictError instead and changes neither the registry nor the niche,
    so a caller can run this unattended. It also refuses when several unrelated
    heads are parked in either one, even if they would combine. "No conflict" is Git's judgment about
    the text; the combined file may still not say what anyone meant.
    """
    context = resolve_team_context(files_root, participant_hex, team_name)

    try:
        recheck = recheck or files._rechecker(files_root, participant_hex, context, niche_name)
        checkout = recheck()
        if refuse_conflicts:
            files.require_self_merge_without_conflicts(files_root, participant_hex, context, niche_name, checkout)
    except files.MergeWouldConflictError as exc:
        raise WouldConflictError(exc.scope, exc.paths) from exc
    except files.DirtyCheckoutError as exc:
        raise DirtyCheckoutError(exc.paths) from exc
    except files.NoCheckoutError as exc:
        raise NoCheckoutError(exc.team_name, exc.niche_name, exc.residency) from exc
    except files.StaleCheckoutError as exc:
        raise StaleCheckoutError(exc.team_name, exc.niche_name, exc.checkout_path) from exc

    signer = await commit_signer(team_name, hub_port, _http_client=_http_client)

    try:
        registry_shas = await files.merge_self_registry(files_root, participant_hex, context,
                                                  signer=signer, refuse_conflicts=refuse_conflicts)
    except files.MergeWouldConflictError as exc:
        raise WouldConflictError(exc.scope, exc.paths) from exc
    except files.MergeConflictError as exc:
        raise PullConflictError("registry", exc.paths) from exc
    except files.UnauthorizedHistoryError as exc:
        raise UnauthorizedHistoryError(exc) from exc

    try:
        niche_shas = await files.merge_self_niche(
            files_root, participant_hex, context, niche_name, signer=signer,
            refuse_conflicts=refuse_conflicts, recheck=recheck,
        )
    except files.MergeWouldConflictError as exc:
        raise WouldConflictError(exc.scope, exc.paths) from exc
    except files.MergeConflictError as exc:
        raise PullConflictError("niche", exc.paths) from exc
    except files.UnauthorizedHistoryError as exc:
        raise UnauthorizedHistoryError(exc) from exc
    except files.DirtyCheckoutError as exc:
        raise DirtyCheckoutError(exc.paths) from exc
    except files.NoCheckoutError as exc:
        raise NoCheckoutError(exc.team_name, exc.niche_name, exc.residency) from exc
    except files.StaleCheckoutError as exc:
        raise StaleCheckoutError(exc.team_name, exc.niche_name, exc.checkout_path) from exc

    return SelfMergeResult(registry_shas=registry_shas, niche_shas=niche_shas)


def self_conflict_status(
    files_root: str,
    participant_hex: str,
    context,
    niche_name: str,
) -> SelfConflictStatus:
    """Report whether this niche has a competing self-store head to integrate.

    Purely local: parked refs are what a refused publication left behind, so
    this asks the repositories, not the Hub.
    """
    status = files.self_conflict_status(
        files_root, participant_hex, context, niche_name
    )
    return SelfConflictStatus(
        registry_shas=status["registry_shas"],
        niche_shas=status["niche_shas"],
    )


def peer_update_status(
    files_root: str,
    participant_hex: str,
    context,
    niche_name: str,
    teammate_id: str,
    *,
    current_signal_count: int = 0,
) -> PeerUpdateStatus:
    """Return combined registry+niche parked-update state for one peer.

    current_signal_count should be supplied from the most recent
    GET /session/peers response so that has_unfetched_hint can compare
    it against the locally persisted watermark.
    """
    registry_status = files.peer_update_status(
        files_root, participant_hex, context, "registry", None, teammate_id
    )
    niche_status = files.peer_update_status(
        files_root, participant_hex, context, "niche", niche_name, teammate_id
    )
    parked_sha = niche_status["parked_sha"] or registry_status["parked_sha"]
    ready_to_merge = (
        registry_status["ready_to_merge"] or niche_status["ready_to_merge"]
    )
    already_merged = bool(parked_sha) and not ready_to_merge
    return PeerUpdateStatus(
        teammate_id=teammate_id,
        parked_sha=parked_sha,
        ready_to_merge=ready_to_merge,
        already_merged=already_merged,
        registry_sha=registry_status["parked_sha"],
        niche_sha=niche_status["parked_sha"],
        last_fetched_sha=niche_status["last_fetched_sha"] or registry_status["last_fetched_sha"],
        last_merged_sha=niche_status["last_merged_sha"] or registry_status["last_merged_sha"],
        current_signal_count=current_signal_count,
        last_seen_signal_count=get_signal_watermark(
            files_root, participant_hex, context, teammate_id
        ),
    )


def require_value(value, name: str) -> str:
    """Return a required config/CLI value or raise a helpful error."""
    if value:
        return value
    raise MissingConfigError(
        f"{name} is required. Set it in {config_path()} or pass it explicitly."
    )
