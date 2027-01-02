"""FastAPI + Jinja2 + htmx web UI for the Small Sea Manager."""

import base64
import contextlib
import json
import logging
import pathlib
from typing import Any

import anyio
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from cod_sync.protocol import (
    PublicationIntegrationRequiredError,
    PublicationOutcomeUnresolvedError,
    PublicationRetryableError,
)
from small_sea_client.client import SmallSeaCloudStorageRequired
from small_sea_manager import storage_sign_in
import small_sea_manager.manager as manager_module
from small_sea_manager.manager import (
    ROUTE_REASON_BY_CLOUD_REASON,
    TeamManager,
)
from small_sea_manager.upload_key_delivery import HistoryForgotten, has_forgotten_a_removal
from small_sea_manager.provisioning import (
    AdmissionPackageRejectedError,
    AdmissionPackageTokenError,
    self_teammate_with_other_devices,
)

_template_dir = pathlib.Path(__file__).parent / "templates"
_static_dir = pathlib.Path(__file__).parent / "static"
templates = Jinja2Templates(directory=_template_dir)

_NOTETOSELF = "NoteToSelf"
_LOG = logging.getLogger(__name__)

#: How many seconds the Hub may hold a request for news of a team before answering that there is none.
_HUB_WAIT = 60

#: What the user should do about a pending route. Every reason is retryable.
_ROUTE_HELP = {
    "storage_not_configured": "Add cloud storage below, then retry.",
    "location_missing": (
        "This device has no cloud location for the team's Core berth yet. "
        "Reconcile the Core route to create one."
    ),
    "credentials_missing": (
        "The selected cloud account has no credentials saved on this device. "
        "Connect it under Cloud Storage below, then retry."
    ),
    "hub_session_unavailable": "Enter this team's PIN at the top of its page. To see the PIN again, or get one, use the button there.",
    "sign_in_required": "Your storage provider no longer accepts this device's sign-in. Sign in again under Cloud storage.",
    "sign_in_unavailable": "Your storage provider's sign-in service didn't answer. Try again in a few minutes.",
    "user_action_required": "Your storage provider needs your attention, then retry.",
    "materialization_failed": "Setting up your cloud storage failed. Retry.",
    "allocation_conflict": "Your cloud location changed underneath. Retry.",
    "route_preparation_error": "Route preparation failed. Retry.",
    "storage_choice_required": "Choose which storage account to publish on.",
    "current_device_untrusted": (
        "This device's team key is not trusted, so a route it signs cannot help "
        "your teammates. Finish admission, or use a trusted device."
    ),
    "berth_source_paused": (
        "Two of your devices chose different cloud locations for this team, so "
        "this device has stopped using either one. Review both and choose which "
        "to keep; retrying will not clear it."
    ),
    "berth_source_ambiguous": (
        "This team's Core berth has more than one cloud location on this device "
        "and none of them was chosen. Review the placement question and choose."
    ),
}

#: Route reasons the existing Core-route reconciliation repairs. The two that
#: are missing from it need the user to change something first: registering a
#: storage account, or connecting the selected account's credentials on this
#: device.
_RECONCILABLE_ROUTE_REASONS = frozenset(
    {
        "location_missing",
        "user_action_required",
        "materialization_failed",
        "allocation_conflict",
        "route_preparation_error",
        "sign_in_unavailable",
    }
)

#: NoteToSelf push and refresh both need the NoteToSelf session; integration
#: does not, because it reads only local refs and the local database.
_CONNECT_TO_HUB_FIRST = "Connect to Hub above before pushing or refreshing NoteToSelf."


_LOG = logging.getLogger(__name__)


def _check_result(result: dict) -> str:
    """What a storage check found, in words, or "ok"."""
    if result["failed"] is None:
        return "ok"
    if "insufficient_space" in result["detail"] or "storageQuotaExceeded" in result["detail"]:
        return "It's full. Free some space there, then check again."
    what = {
        "write": "Small Sea couldn't save a file there",
        "read": "Small Sea saved a file there but couldn't read it back",
        "teammate_read": "You can use it, but teammates couldn't read your files there",
    }[result["failed"]]
    return f"{what}. Check again in a few minutes. If it goes on, sign in again. ({result['detail']})"


def _route_reason_guidance(route_reason, route_reason_cloud_storage_id, providers) -> str:
    """The help text for one route reason, naming the account when known.

    `credentials_missing` names the account that needs credentials, in the
    same protocol/URL form the Cloud Storage panel uses for its rows, and
    links to that row's connect form. If the account is not among `providers`
    (already removed, or the reason came from a path with no account list),
    this falls back to the generic guidance.
    """
    if route_reason == "credentials_missing" and route_reason_cloud_storage_id is not None:
        account = next(
            (p for p in providers if p["id"] == route_reason_cloud_storage_id), None
        )
        if account is not None:
            return Markup(
                f"The account {escape(account['protocol'])} — {escape(account['url'])} "
                "has no credentials saved on this device. Connect it under "
                f'<a href="#cloud-storage-{escape(account["id"])}">Cloud Storage below</a>, '
                "then retry."
            )
    return _ROUTE_HELP.get(route_reason, "Retry.")


def _conflict_key_text(key) -> str:
    """Render one normalised row key as something a person can match a row on."""

    def part(element):
        if isinstance(element, tuple) and len(element) == 2:
            head, value = element
            if head == "blob":
                return value
            if head == "val":
                return "NULL" if value is None else str(value)
            return f"{head}={part(value)}"
        return str(element)

    return ", ".join(part(element) for element in key)


def _source_outcome_text(outcome) -> tuple[str | None, str | None]:
    """(notice, error) describing what adopting one stored head did."""
    short = outcome.head_sha[:12]
    if outcome.outcome == "integrated":
        return f"Integrated {short} into this device's NoteToSelf history.", None
    if outcome.outcome == "already_contained":
        return f"{short} was already part of this device's history.", None
    if outcome.outcome == "recording_pending":
        return (
            None,
            f"The rows from {short} are adopted and committed to the database, but "
            f"recording the new history in Git did not finish ({outcome.detail}). "
            "Run this again to record it; nothing will be adopted twice.",
        )
    if outcome.outcome == "semantic_conflict":
        return (
            None,
            f"Refused {short}: {outcome.detail}. Nothing was changed, and the "
            "stored history stays available.",
        )
    if outcome.outcome == "constraint_refused":
        return (
            None,
            f"Refused {short}: {outcome.detail} Nothing was changed, and the "
            "stored history stays available.",
        )
    # Cod Sync proves structure, bundle contents and ancestry, not authorship
    # (#190), so a refusal says what this Manager could not read -- never that a
    # sibling device wrote the source.
    return (
        None,
        f"Refused {short}: this Manager cannot read it as NoteToSelf history -- "
        f"{outcome.detail}. Nothing was changed.",
    )


def _conflict_rows(outcome) -> list:
    """The D9 conflicts of one outcome, in the shape the card renders."""
    return [
        {
            "table": conflict.table,
            "key": _conflict_key_text(conflict.key),
            "kind": conflict.kind,
        }
        for conflict in outcome.conflicts
    ]


def _integration_report(result):
    """(notice, error, conflicts) for one run of the integration operation."""
    if result.blocked:
        return None, result.blocked, []
    if not result.outcomes:
        return "No stored NoteToSelf history is waiting to be integrated.", None, []
    notices, errors, conflicts = [], [], []
    for outcome in result.outcomes:
        notice, error = _source_outcome_text(outcome)
        if notice:
            notices.append(notice)
        if error:
            errors.append(error)
        conflicts.extend(_conflict_rows(outcome))
    return (
        " ".join(notices) or None,
        " ".join(errors) or None,
        conflicts,
    )


#: What the inviter is told about the couriered route. These describe local
#: processing only -- none of them claims the teammate's storage is reachable.
_ROUTE_DELIVERY_NOTICE = {
    "imported": "A Core route claim came with it; the route passed setup before it was sent.",
    "missing": "No route claim came with it, so this teammate is not routable yet.",
    "invalid": "The attached route claim did not verify and was discarded.",
}


async def _exchange_with_own_devices(manager: TeamManager, retry: float):
    """Keep each connected team's Core in step with this participant's other devices and with teammates.

    Uses only sessions the person has already opened, so it never asks for a PIN.
    """
    following = set()
    async with anyio.create_task_group() as teams:
        while True:
            confirmed = manager.session_confirmed
            for name in set(manager.connected_teams()) - following:
                following.add(name)
                teams.start_soon(_exchange_on_news, manager, name, retry, following)
            await confirmed.wait()


async def _exchange_on_news(manager: TeamManager, name: str, retry: float, following: set):
    """Exchange one team's Core each time the Hub reports news of it, until the person disconnects it.

    After a failure, tries again after retry seconds, or sooner if there is news.
    """
    seen, failed, last_outcome = None, False, None
    while name in manager.connected_teams():
        try:
            news = await manager.wait_for_team_news(name, seen, retry if failed else _HUB_WAIT)
        except Exception as exc:
            outcome, news = f"failed: {type(exc).__name__}: {exc}", None
        else:
            # The person may have closed the session while the Hub held the request.
            if name not in manager.connected_teams():
                break
            if news == seen and not failed:
                continue
            # From before the exchange, so that what changes during it is news.
            seen = news
            try:
                outcome = await manager.exchange_core_with_own_devices(name)
                outcome = f"{outcome}; from teammates: {await manager.take_in_teammates_core(name)}"
                failed = False
            except Exception as exc:
                outcome, failed = f"failed: {type(exc).__name__}: {exc}", True
        if outcome != last_outcome:
            _LOG.info("Core exchange, team %s: %s", name, outcome)
        last_outcome = outcome
        if news is None:
            await anyio.sleep(retry)
    following.discard(name)


def create_app(
    root_dir: str, participant_hex: str, hub_port: int = 11437, *, exchange_retry: int = 15,
    new_team_apps: tuple[str, ...] = (),
) -> FastAPI:
    """Create a configured FastAPI application."""
    @contextlib.asynccontextmanager
    async def lifespan(app):
        async with anyio.create_task_group() as background:
            background.start_soon(_exchange_with_own_devices, app.state.manager, exchange_retry)
            yield
            background.cancel_scope.cancel()

    app = FastAPI(title="Small Sea Manager", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=_static_dir))
    app.state.manager = TeamManager(
        root_dir, participant_hex, hub_port, new_team_apps=new_team_apps)

    _NTS_TEAM = "NoteToSelf"
    _ENCRYPTED = "encrypted"
    # Read when the app is created, so a test that switches the mode first
    # gets a UI that opens the same NoteToSelf session as the Manager.
    _NTS_MODE = manager_module.NOTE_TO_SELF_SESSION_MODE

    async def _set_up_connected(mgr: TeamManager, team_name: str = None):
        """Set up missing storage in one connected team, or all of them, without asking for a PIN.

        A team that isn't connected is set up when its session is confirmed.
        For an invitation that isn't finished, this readies the acceptance token.
        """
        for name in mgr.connected_teams():
            if team_name in (None, name):
                try:
                    if mgr.unfinished_acceptance(name):
                        await mgr.prepare_team_route(name)
                    else:
                        await mgr.set_up_team_storage(name)
                except Exception:
                    _LOG.exception("Setting up storage for team %s failed", name)

    async def _tell_hub(mgr: TeamManager, team_name: str):
        """If the team is connected, have the Hub act on a new teammate now: they are waiting for our keys."""
        if team_name in mgr.connected_teams():
            await mgr.tell_hub_team_changed(team_name)

    def _mode_badge(mode: str) -> str | None:
        return "[unsafe]" if mode == "passthrough" else None

    def _pin_wanted(mgr: TeamManager, team_name: str) -> bool:
        """Whether the Hub has shown a PIN for the team that nobody has typed in yet."""
        return bool(team_name) and mgr.session_state(team_name, _ENCRYPTED) == "pending"

    def _mgr(request: Request) -> TeamManager:
        return request.app.state.manager

    async def _other_hub_sessions(mgr: TeamManager):
        """List this participant's other confirmed Hub sessions, or None.

        None means either there is no active NoteToSelf session to ask with,
        or the Hub could not be asked; either way the card shows nothing new.
        """
        try:
            return await mgr.other_hub_sessions()
        except Exception:
            return None

    async def _hub_connection_ctx(request: Request, error: str = None):
        mgr = _mgr(request)
        return templates.TemplateResponse(
            "fragments/hub_connection.html",
            {
                "request": request,
                "session_status": mgr.session_state(_NTS_TEAM, _NTS_MODE),
                "session_error": error,
                "session_mode_badge": _mode_badge(_NTS_MODE),
                "other_sessions": await _other_hub_sessions(mgr),
            },
        )

    def _team_session_ctx(request: Request, team_name: str, error: str = None, reload_team: bool = False):
        mgr = _mgr(request)
        return templates.TemplateResponse(
            "fragments/team_session.html",
            {
                "request": request,
                "team_name": team_name,
                "team_session_status": mgr.session_state(team_name, _ENCRYPTED),
                "session_error": error,
                "team_session_mode_badge": _mode_badge(_ENCRYPTED),
                "reload_team": reload_team,
            },
        )

    def _watch_delay(active: bool, *, hub_available: bool = True) -> str:
        if not active:
            return "5s"
        return "0.2s" if hub_available else "5s"

    def _mark_teammate_fields(team: dict[str, Any]) -> list[dict[str, Any]]:
        self_in_team = team.get("self_in_team")
        teammates: list[dict[str, Any]] = []
        for raw_teammate in team["teammates"]:
            teammate = dict(raw_teammate)
            teammate["is_self"] = teammate["id"] == self_in_team
            roles = teammate.get("berth_roles", [])
            teammate["core_role"] = roles[0]["role"] if roles else None
            teammate["can_remove"] = team.get("viewer_is_steward", False) and not teammate["is_self"]
            teammates.append(teammate)
        return teammates

    async def _team_detail_context(
        mgr: TeamManager, team_name: str, *,
        notice: str = None, error: str = None, admission_package_token: str = None,
    ):
        team = mgr.get_team(team_name)
        if not team.get("joined_locally"):
            return {
                "team_name": team_name,
                "joined_locally": False,
                "teammates": [],
                "invitations": [],
                "admission_events": [],
                "viewer_is_steward": False,
                "sync_status": None,
                "team_session_status": "none",
                "team_session_mode_badge": None,
                "team_notice": notice,
                "team_error": error,
                "admission_package_token": admission_package_token,
                "teammate_news": [],
                "known_apps": [],
                "known_apps_need_hub": False,
            }
        report = mgr.unfinished_acceptance(team_name)
        return {
            "team_name": team_name,
            "joined_locally": True,
            **_acceptance_context(mgr, report),
            "teammate_news": mgr.teammate_news_waiting(team_name),
            "teammates": _mark_teammate_fields(team),
            "invitations": team["invitations"],
            "admission_events": team["admission_events"],
            "viewer_is_steward": team["viewer_is_steward"],
            "sync_status": mgr.get_team_sync_status(team_name),
            "team_session_status": mgr.session_state(team_name, _ENCRYPTED),
            "team_session_mode_badge": _mode_badge(_ENCRYPTED),
            "admission_watch_delay": _watch_delay(
                mgr.session_state(team_name, _ENCRYPTED) == "active"
            ),
            "core_storage": mgr.core_storage_allocation(team_name),
            "cloud_providers": mgr.list_cloud_storage(),
            "core_route": None,
            "core_route_error": None,
            "offer_reconcile": False,
            "team_notice": notice,
            "team_error": error,
            "admission_package_token": admission_package_token,
            "known_apps": await mgr.known_apps(team_name),
            "known_apps_need_hub": (
                mgr.note_to_self_token_if_active() is None
            ),
        }

    async def _render_team_detail(
        request: Request, team_name: str, *,
        notice: str = None, error: str = None, admission_package_token: str = None,
    ):
        mgr = _mgr(request)
        return templates.TemplateResponse(
            "fragments/team_detail.html",
            {
                "request": request,
                **await _team_detail_context(
                    mgr, team_name, notice=notice, error=error,
                    admission_package_token=admission_package_token,
                ),
            },
        )

    def _render_admission_events(request: Request, team_name: str, *, notice: str = None, error: str = None):
        mgr = _mgr(request)
        team = mgr.get_team(team_name)
        return templates.TemplateResponse(
            "fragments/admission_events.html",
            {
                "request": request,
                "team_name": team_name,
                "admission_events": team.get("admission_events", []),
                "viewer_is_steward": team.get("viewer_is_steward", False),
                "notice": notice,
                "error": error,
            },
        )

    def _render_app_sightings(
        request: Request,
        *,
        sightings: list[dict[str, Any]] | None = None,
        notice: str = None,
        error: str = None,
    ):
        mgr = _mgr(request)
        return templates.TemplateResponse(
            "fragments/app_sightings.html",
            {
                "request": request,
                "sightings": sightings,
                "notice": notice,
                "error": error,
                "session_status": mgr.session_state(_NTS_TEAM, _NTS_MODE),
            },
        )

    def _render_note_to_self_sync(
        request: Request,
        *,
        notice: str = None,
        error: str = None,
        conflicts: list[dict[str, Any]] | None = None,
        sidebar_oob: bool = False,
    ):
        mgr = _mgr(request)
        return templates.TemplateResponse(
            "fragments/note_to_self_sync.html",
            {
                "request": request,
                "session_status": mgr.session_state(_NTS_TEAM, _NTS_MODE),
                # Read from refs on every render, so the offer survives a
                # Manager restart and never depends on remembered state.
                "nts_sources": mgr.note_to_self_conflict_status(),
                "nts_notice": notice,
                "nts_error": error,
                "nts_conflicts": conflicts or [],
                "sidebar_oob": sidebar_oob,
                "teams": _teams_with_status(mgr) if sidebar_oob else [],
            },
        )

    async def _refresh_app_sightings_after_action(request: Request, notice: str):
        mgr = _mgr(request)
        try:
            sightings = await mgr.refresh_app_sightings()
        except Exception as e:
            return _render_app_sightings(
                request,
                notice=notice,
                error=(
                    "Saved locally, but could not refresh sightings. "
                    f"Reconnect to Hub and Refresh. ({e})"
                ),
            )
        return _render_app_sightings(
            request,
            sightings=sightings,
            notice=notice,
            error=getattr(sightings, "cleanup_warning", None),
        )

    # ------------------------------------------------------------------ #
    # Full pages
    # ------------------------------------------------------------------ #

    def _teams_with_status(mgr):
        teams = [t for t in mgr.list_teams() if t["name"] != _NOTETOSELF]
        for t in teams:
            if t.get("joined_locally"):
                t["sync_status"] = mgr.get_team_sync_status(t["name"])
                t["session_status"] = mgr.session_state(t["name"], _ENCRYPTED)
            else:
                t["sync_status"] = None
                t["session_status"] = "none"
        return teams

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        mgr = _mgr(request)
        return templates.TemplateResponse(
            "index.html",
            {
                "request": request,
                "nickname": mgr.get_nickname(),
                "participant_short": mgr.participant_hex[:8],
                "participant_hex": mgr.participant_hex,
                "teams": _teams_with_status(mgr),
                "session_status": mgr.session_state(_NTS_TEAM, _NTS_MODE),
                "session_error": None,
                "other_sessions": await _other_hub_sessions(mgr),
                "sightings": None,
                "nts_sources": mgr.note_to_self_conflict_status(),
                "nts_notice": None,
                "nts_error": None,
                "nts_conflicts": [],
                "notice": None,
                "error": None,
            },
        )

    # ------------------------------------------------------------------ #
    # Hub connection (NoteToSelf PIN flow)
    # ------------------------------------------------------------------ #

    @app.post("/session/request", response_class=HTMLResponse)
    async def session_request(request: Request):
        mgr = _mgr(request)
        try:
            await mgr.request_session(_NTS_TEAM, _NTS_MODE, "ManagerUI")
        except Exception as e:
            return await _hub_connection_ctx(request, error=str(e))
        return await _hub_connection_ctx(request)

    @app.post("/session/confirm", response_class=HTMLResponse)
    async def session_confirm(request: Request, pin: str = Form(...)):
        mgr = _mgr(request)
        try:
            await mgr.confirm_session(_NTS_TEAM, pin.strip(), mode=_NTS_MODE)
        except Exception as e:
            return await _hub_connection_ctx(request, error=str(e))
        return await _hub_connection_ctx(request)

    @app.post("/session/resend-notification", response_class=HTMLResponse)
    async def session_resend_notification(request: Request):
        mgr = _mgr(request)
        try:
            await mgr.resend_notification(_NTS_TEAM, mode=_NTS_MODE)
        except Exception as e:
            return await _hub_connection_ctx(request, error=str(e))
        return await _hub_connection_ctx(request)

    @app.post("/session/close", response_class=HTMLResponse)
    async def session_close(request: Request):
        mgr = _mgr(request)
        mgr.clear_session(_NTS_TEAM, mode=_NTS_MODE)
        return await _hub_connection_ctx(request)

    @app.post("/session/other/{session_id}/delete", response_class=HTMLResponse)
    async def session_delete_other(request: Request, session_id: str):
        mgr = _mgr(request)
        try:
            await mgr.delete_hub_session(session_id)
        except Exception as e:
            return await _hub_connection_ctx(request, error=str(e))
        return await _hub_connection_ctx(request)

    # ------------------------------------------------------------------ #
    # NoteToSelf sync
    # ------------------------------------------------------------------ #

    @app.post("/note-to-self/push", response_class=HTMLResponse)
    async def note_to_self_push(request: Request):
        mgr = _mgr(request)
        # Enforced here as well as hidden in the card: a stale page must not be
        # able to open a transport this installation has no session for.
        if mgr.session_state(_NTS_TEAM, _NTS_MODE) != "active":
            return _render_note_to_self_sync(request, error=_CONNECT_TO_HUB_FIRST)
        try:
            await mgr.push_note_to_self()
        except PublicationIntegrationRequiredError:
            return _render_note_to_self_sync(
                request,
                error=(
                    "Push refused: your stored NoteToSelf history holds changes this "
                    "device does not have. Both are kept locally. Integrate the "
                    "stored history, then push again."
                ),
            )
        except PublicationOutcomeUnresolvedError:
            return _render_note_to_self_sync(
                request,
                error=(
                    "Push outcome unknown: the stored head may or may not have moved. "
                    "Local state is preserved. A later push observes the stored state "
                    "afresh before attempting another write."
                ),
            )
        except PublicationRetryableError:
            return _render_note_to_self_sync(
                request,
                error=(
                    "Push did not finish, but this attempt can no longer change the "
                    "stored head. Push again."
                ),
            )
        except Exception as e:
            return _render_note_to_self_sync(request, error=str(e))
        return _render_note_to_self_sync(request, notice="Pushed NoteToSelf to cloud.")

    @app.post("/note-to-self/refresh", response_class=HTMLResponse)
    async def note_to_self_refresh(request: Request):
        mgr = _mgr(request)
        if mgr.session_state(_NTS_TEAM, _NTS_MODE) != "active":
            return _render_note_to_self_sync(request, error=_CONNECT_TO_HUB_FIRST)
        try:
            result = await mgr.refresh_note_to_self()
        except Exception as e:
            return _render_note_to_self_sync(request, error=str(e))
        outcome = result["integration"]
        notice, error = _source_outcome_text(outcome)
        return _render_note_to_self_sync(
            request,
            notice=notice,
            error=error,
            conflicts=_conflict_rows(outcome),
            sidebar_oob=True,
        )

    @app.post("/note-to-self/integrate", response_class=HTMLResponse)
    async def note_to_self_integrate(request: Request):
        # Deliberately available with no Hub session: integration reads only
        # local refs and the local database.
        mgr = _mgr(request)
        try:
            result = mgr.integrate_note_to_self()
        except Exception as e:
            return _render_note_to_self_sync(request, error=str(e))
        notice, error, conflicts = _integration_report(result)
        return _render_note_to_self_sync(
            request,
            notice=notice,
            error=error,
            conflicts=conflicts,
            sidebar_oob=result.adopted_anything,
        )

    # ------------------------------------------------------------------ #
    # App-bootstrap sightings
    # ------------------------------------------------------------------ #

    @app.post("/app-sightings/refresh", response_class=HTMLResponse)
    async def app_sightings_refresh(request: Request):
        mgr = _mgr(request)
        if mgr.session_state(_NTS_TEAM, _NTS_MODE) != "active":
            return _render_app_sightings(
                request,
                error="Connect to Hub to refresh sightings.",
            )
        try:
            sightings = await mgr.refresh_app_sightings()
        except Exception as e:
            return _render_app_sightings(request, error=str(e))
        return _render_app_sightings(
            request,
            sightings=sightings,
            error=getattr(sightings, "cleanup_warning", None),
        )

    @app.post("/app-sightings/register", response_class=HTMLResponse)
    async def app_sightings_register(request: Request, app_name: str = Form(...)):
        mgr = _mgr(request)
        try:
            mgr.register_app_for_participant(app_name)
        except Exception as e:
            return _render_app_sightings(request, error=str(e))
        await _set_up_connected(mgr)
        return await _refresh_app_sightings_after_action(
            request,
            f"Registered {app_name} for this participant.",
        )

    @app.post("/app-sightings/activate", response_class=HTMLResponse)
    async def app_sightings_activate(
        request: Request,
        team_name: str = Form(...),
        app_name: str = Form(...),
    ):
        mgr = _mgr(request)
        try:
            mgr.activate_app_for_team(team_name, app_name)
        except Exception as e:
            return _render_app_sightings(request, error=str(e))
        await _set_up_connected(mgr, team_name)
        return await _refresh_app_sightings_after_action(
            request,
            f"Activated {app_name} for {team_name}.",
        )

    @app.post("/app-sightings/dismiss-participant", response_class=HTMLResponse)
    async def app_sightings_dismiss_participant(
        request: Request,
        app_name: str = Form(...),
    ):
        mgr = _mgr(request)
        try:
            mgr.dismiss_participant_app_sighting(app_name)
        except Exception as e:
            return _render_app_sightings(request, error=str(e))
        return await _refresh_app_sightings_after_action(
            request,
            f"Dismissed participant prompt for {app_name}.",
        )

    @app.post("/app-sightings/dismiss-team", response_class=HTMLResponse)
    async def app_sightings_dismiss_team(
        request: Request,
        team_name: str = Form(...),
        app_name: str = Form(...),
    ):
        mgr = _mgr(request)
        try:
            mgr.dismiss_team_app_sighting(team_name, app_name)
        except Exception as e:
            return _render_app_sightings(request, error=str(e))
        return await _refresh_app_sightings_after_action(
            request,
            f"Dismissed {team_name} prompt for {app_name}.",
        )

    # ------------------------------------------------------------------ #
    # Teams
    # ------------------------------------------------------------------ #

    @app.post("/teams", response_class=HTMLResponse)
    async def create_team(request: Request, team_name: str = Form(...)):
        mgr = _mgr(request)
        try:
            mgr.create_team(team_name)
            error = None
        except Exception as e:
            error = str(e)
        if error is None:
            # Setup, then the first announcement. A route left pending shows
            # on the team page, where it can be retried.
            try:
                await mgr.set_up_team_storage(team_name)
            except Exception:
                _LOG.exception("Preparing the new team's storage route failed")
        return templates.TemplateResponse(
            "fragments/sidebar_teams.html",
            {"request": request, "teams": _teams_with_status(mgr), "error": error,
             "team_name": team_name, "pin_wanted": _pin_wanted(mgr, team_name)},
        )

    # ------------------------------------------------------------------ #
    # Team detail
    # ------------------------------------------------------------------ #

    @app.get("/teams/{team_name}", response_class=HTMLResponse)
    async def team_detail(request: Request, team_name: str):
        return await _render_team_detail(request, team_name)

    # ------------------------------------------------------------------ #
    # Team sessions (PIN flow per team)
    # ------------------------------------------------------------------ #

    @app.post("/teams/{team_name}/session/request", response_class=HTMLResponse)
    async def team_session_request(request: Request, team_name: str):
        mgr = _mgr(request)
        try:
            await mgr.request_session(team_name, _ENCRYPTED, "ManagerUI")
        except Exception as e:
            return _team_session_ctx(request, team_name, error=str(e))
        await _set_up_connected(mgr, team_name)
        return _team_session_ctx(request, team_name, reload_team=mgr.session_state(team_name) == "active")

    @app.post("/teams/{team_name}/session/confirm", response_class=HTMLResponse)
    async def team_session_confirm(
        request: Request, team_name: str, pin: str = Form(...)
    ):
        mgr = _mgr(request)
        try:
            await mgr.confirm_session(team_name, pin.strip(), mode=_ENCRYPTED)
        except Exception as e:
            return _team_session_ctx(request, team_name, error=str(e))
        await _set_up_connected(mgr, team_name)
        return _team_session_ctx(request, team_name, reload_team=mgr.session_state(team_name) == "active")

    @app.post("/teams/{team_name}/session/resend-notification", response_class=HTMLResponse)
    async def team_session_resend(request: Request, team_name: str):
        mgr = _mgr(request)
        try:
            await mgr.resend_notification(team_name, mode=_ENCRYPTED)
        except Exception as e:
            return _team_session_ctx(request, team_name, error=str(e))
        return _team_session_ctx(request, team_name)

    @app.post("/teams/{team_name}/session/close", response_class=HTMLResponse)
    async def team_session_close(request: Request, team_name: str):
        mgr = _mgr(request)
        mgr.clear_session(team_name, mode=_ENCRYPTED)
        return _team_session_ctx(request, team_name)

    # ------------------------------------------------------------------ #
    # Sync
    # ------------------------------------------------------------------ #

    @app.get("/teams/{team_name}/sync-status", response_class=HTMLResponse)
    async def team_sync_status(request: Request, team_name: str):
        mgr = _mgr(request)
        return templates.TemplateResponse(
            "fragments/sync_badge.html",
            {"request": request, "team_name": team_name,
             "status": mgr.get_team_sync_status(team_name)},
        )

    @app.post("/teams/{team_name}/push", response_class=HTMLResponse)
    async def push_team(request: Request, team_name: str):
        mgr = _mgr(request)
        storage_reason = None
        try:
            outcome = await mgr.push_team(team_name)
            notice = (
                "Already published."
                if outcome == "already_present"
                else "Pushed to cloud."
            )
            error = None
        except SmallSeaCloudStorageRequired as exc:
            # A live session says nothing about current-route state, and the
            # Hub's 409 body carries no `detail`, so its raw JSON envelope is
            # all `str(exc)` would show. Speak the same route reasons the
            # Core-storage section does, and hand the repair to it.
            notice = None
            storage_reason = ROUTE_REASON_BY_CLOUD_REASON.get(
                exc.reason, "route_preparation_error"
            )
            error = (
                f"Push blocked: this team's Core storage is not ready "
                f"({storage_reason}). {_ROUTE_HELP[storage_reason]}"
            )
        except PublicationIntegrationRequiredError:
            # The competing head is parked, so nothing is lost by waiting.
            notice = None
            team = mgr.root_dir, mgr.participant_hex, team_name
            error = (
                "Push refused: your cloud Core chain holds changes this installation "
                "does not have. Both histories are kept locally, and the local commit "
                "remains unpublished. "
            )
            if has_forgotten_a_removal(*team):
                error = f"The push was stopped. {HistoryForgotten.MEANING}"
            elif self_teammate_with_other_devices(*team) is None:
                error += (
                    "This computer knows of no other computer of yours that could have "
                    "made them, so it may have been restored from a backup, or a copy of "
                    "it may be running. The Manager can't combine the two yet."
                )
            else:
                # The background exchange combines what it can (#185, #48).
                error += (
                    "While this team is connected, the Manager tries "
                    "to combine them every minute; push again after that."
                )
        except PublicationOutcomeUnresolvedError:
            notice = None
            error = (
                "Push outcome unknown: the cloud head may or may not have moved. "
                "The local commit is preserved. A later push will observe the cloud "
                "state afresh before attempting another write."
            )
        except PublicationRetryableError as exc:
            notice = None
            error = (
                "Push did not finish, but this attempt can no longer change the "
                "cloud head. Push again."
            )
            if exc.store_reason == "history_forgotten":
                error = f"The push was stopped. {HistoryForgotten.MEANING}"
        except Exception as e:
            notice = None
            error = str(e)
        return templates.TemplateResponse(
            "fragments/sync_result.html",
            {
                "request": request,
                "team_name": team_name,
                "notice": notice,
                "error": error,
                "offer_reconcile": storage_reason in _RECONCILABLE_ROUTE_REASONS,
                "pin_wanted": _pin_wanted(mgr, team_name),
            },
        )

    # ------------------------------------------------------------------ #
    # Invitations
    # ------------------------------------------------------------------ #

    @app.post("/teams/{team_name}/invitations", response_class=HTMLResponse)
    async def create_invitation(
        request: Request,
        team_name: str,
        invitee_label: str = Form(""),
        role: str = Form("steward"),
    ):
        mgr = _mgr(request)
        try:
            async with mgr.publishing(team_name):
                token = mgr.create_invitation(
                    team_name,
                    invitee_label=invitee_label or None,
                    role=role,
                )
            error = None
        except Exception as e:
            token = None
            error = str(e)
        if token is not None:
            try:
                await mgr.upload_invitation_snapshots(team_name)
            except Exception as e:
                error = f"This invitation won't work until you push the team. Uploading it now failed: {str(e) or 'the Hub did not answer'}"
        return templates.TemplateResponse(
            "fragments/invitation_token.html",
            {
                "request": request,
                "team_name": team_name,
                "token": token,
                "error": error,
                "team": _mgr(request).get_team(team_name),
                "pin_wanted": _pin_wanted(mgr, team_name),
            },
        )

    @app.post(
        "/teams/{team_name}/invitations/{inv_id}/revoke", response_class=HTMLResponse
    )
    async def revoke_invitation(request: Request, team_name: str, inv_id: str):
        mgr = _mgr(request)
        try:
            async with mgr.publishing(team_name):
                mgr.revoke_invitation(team_name, inv_id)
            notice = "Invitation revoked."
            error = None
        except Exception as e:
            notice = None
            error = str(e)
        return await _render_team_detail(request, team_name, notice=notice, error=error)

    @app.post(
        "/teams/{team_name}/invitations/{inv_id}/approve", response_class=HTMLResponse
    )
    async def approve_invitation(request: Request, team_name: str, inv_id: str):
        mgr = _mgr(request)
        try:
            async with mgr.publishing(team_name):
                mgr.endorse_admission(team_name, inv_id)
            notice = "Endorsement recorded."
            error = None
        except Exception as e:
            notice = None
            error = str(e)
        return await _render_team_detail(request, team_name, notice=notice, error=error)

    @app.post(
        "/teams/{team_name}/invitations/{inv_id}/finalize", response_class=HTMLResponse
    )
    async def finalize_invitation(request: Request, team_name: str, inv_id: str):
        mgr = _mgr(request)
        try:
            async with mgr.publishing(team_name):
                mgr.finalize_admission(team_name, inv_id)
            notice = "Admission finalized."
            error = None
        except Exception as e:
            notice = None
            error = str(e)
        else:
            await _tell_hub(mgr, team_name)
        return await _render_team_detail(request, team_name, notice=notice, error=error)

    # ------------------------------------------------------------------ #
    # Cloud storage
    # ------------------------------------------------------------------ #

    # What this Manager has found out since it started: account ID -> "now" while a
    # check is wanted, "ok", or what went wrong.
    storage_checks: dict[str, str] = {}
    sign_in_problem: list[str] = []  # shown once, when the page comes back from the provider

    def _cloud_storage_fragment(request, error=None):
        providers = [{**p, "check": storage_checks.get(p["id"])} for p in _mgr(request).list_cloud_storage()]
        return templates.TemplateResponse(
            "fragments/cloud_storage.html",
            {"request": request, "providers": providers, "error": error,
             "sign_ins": storage_sign_in.PROVIDERS,
             "ready": [p for p in storage_sign_in.PROVIDERS.values() if p.app()]},
        )

    def _storage_problem(exc: Exception) -> str:
        reason = ROUTE_REASON_BY_CLOUD_REASON.get(getattr(exc, "reason", None))
        return _ROUTE_HELP.get(reason) or str(exc) or "The Hub couldn't be reached."

    @app.get("/cloud-storage", response_class=HTMLResponse)
    async def cloud_storage(request: Request):
        return _cloud_storage_fragment(request, error=sign_in_problem.pop() if sign_in_problem else None)

    @app.post("/cloud-storage/{protocol}/sign-in", response_class=HTMLResponse)
    async def sign_in_to_storage(request: Request, protocol: str, storage_id: str = Form("")):
        if protocol not in storage_sign_in.PROVIDERS:
            return HTMLResponse(status_code=404)
        try:
            address = _mgr(request).begin_sign_in(protocol, request.scope["server"][1], storage_id or None)
        except ValueError as exc:
            return _cloud_storage_fragment(request, error=str(exc))
        return HTMLResponse(headers={"HX-Redirect": address})

    @app.get("/cloud-storage/{protocol}/done")  # Provider.return_path
    async def back_from_storage(request: Request, protocol: str, state: str = "", code: str = "", error: str = ""):
        provider = storage_sign_in.PROVIDERS.get(protocol)
        if provider is None:
            return HTMLResponse(status_code=404)
        sign_in_problem.clear()
        if error or not code:
            sign_in_problem.append(
                f"{provider.name} didn't connect, because the sign-in wasn't finished. Nothing was changed.")
        else:
            try:
                storage_checks[await _mgr(request).finish_sign_in(protocol, state, code)] = "now"
            except Exception as exc:
                _LOG.warning("A %s sign-in failed: %s", provider.name, type(exc).__name__)
                sign_in_problem.append(_storage_problem(exc))
        # Also takes the used code out of the address bar.
        return RedirectResponse("/#cloud-storage", status_code=303)

    @app.post("/cloud-storage/{storage_id}/check", response_class=HTMLResponse)
    async def check_cloud_storage(request: Request, storage_id: str):
        storage_checks.pop(storage_id, None)
        try:
            result = await _mgr(request).check_cloud_storage(storage_id)
        except Exception as exc:
            storage_checks[storage_id] = f"Not checked. {_storage_problem(exc)}"
        else:
            storage_checks[storage_id] = _check_result(result)
        return _cloud_storage_fragment(request)

    @app.post("/cloud-storage", response_class=HTMLResponse)
    async def add_cloud_storage(
        request: Request,
        protocol: str = Form(...),
        url: str = Form(...),
        access_key: str = Form(""),
        secret_key: str = Form(""),
    ):
        mgr = _mgr(request)
        try:
            mgr.add_cloud_storage(
                protocol=protocol,
                url=url.strip(),
                access_key=access_key.strip() or None,
                secret_key=secret_key.strip() or None,
            )
            error = None
        except Exception as e:
            error = str(e)
        return _cloud_storage_fragment(request, error=error)

    @app.post("/cloud-storage/{storage_id}/remove", response_class=HTMLResponse)
    async def remove_cloud_storage(request: Request, storage_id: str):
        mgr = _mgr(request)
        try:
            mgr.remove_cloud_storage(storage_id)
            storage_checks.pop(storage_id, None)
            error = None
        except Exception as e:
            error = str(e)
        return _cloud_storage_fragment(request, error=error)

    @app.post("/cloud-storage/{storage_id}/connect", response_class=HTMLResponse)
    async def connect_cloud_storage(
        request: Request,
        storage_id: str,
        access_key: str = Form(""),
        secret_key: str = Form(""),
    ):
        # First connection and replacement are the same operation: whatever is
        # submitted becomes this device's credentials for that account.
        mgr = _mgr(request)
        try:
            mgr.connect_cloud_storage_credentials(
                storage_id,
                access_key=access_key.strip() or None,
                secret_key=secret_key.strip() or None,
            )
            error = None
        except Exception as e:
            error = str(e)
        return _cloud_storage_fragment(request, error=error)

    @app.post("/cloud-storage/{storage_id}/disconnect", response_class=HTMLResponse)
    async def disconnect_cloud_storage(request: Request, storage_id: str):
        mgr = _mgr(request)
        try:
            mgr.disconnect_cloud_storage_credentials(storage_id)
            storage_checks.pop(storage_id, None)
            error = None
        except Exception as e:
            error = str(e)
        return _cloud_storage_fragment(request, error=error)

    # ------------------------------------------------------------------ #
    # Accept invitation (invitee side)
    # ------------------------------------------------------------------ #

    def _acceptance_context(mgr, report):
        """What acceptance_box.html shows of an acceptance report."""
        route_reason_guidance = None
        if report and report.get("route_reason"):
            route_reason_guidance = _route_reason_guidance(
                report["route_reason"],
                report.get("route_reason_cloud_storage_id"),
                mgr.list_cloud_storage(),
            )
        return {
            "report": report,
            "acceptance_token": (report or {}).get("acceptance_token"),
            "route_reason_guidance": route_reason_guidance,
        }

    def _acceptance_fragment(request, mgr, team_name, report, error=None):
        if report is None and team_name:
            # Whatever went wrong, an acceptance that is already on this
            # device must stay reachable.
            report = mgr.unfinished_acceptance(team_name)
        # Pass updated teams list so acceptance_token.html can OOB-update #sidebar-teams
        return templates.TemplateResponse(
            "fragments/acceptance_token.html",
            {
                "request": request,
                "team_name": team_name,
                **_acceptance_context(mgr, report),
                "error": error,
                "teams": _teams_with_status(mgr) if report else [],
                "pin_wanted": _pin_wanted(mgr, team_name),
            },
        )

    @app.post("/accept-invitation", response_class=HTMLResponse)
    async def accept_invitation(request: Request, invitation_token: str = Form(...)):
        mgr = _mgr(request)
        team_name = None
        try:
            token = invitation_token.strip()
            invitation = json.loads(base64.b64decode(token))
            team_name = invitation["team_name"]
            accepted = mgr.unfinished_acceptance(team_name)
            if accepted and accepted["proposal_id"] == invitation["proposal_id"]:
                return _acceptance_fragment(request, mgr, team_name, accepted)
            report = await mgr.accept_invitation(token)
            if report["acceptance"] == "exportable":
                report = mgr.export_admission_acceptance(team_name)
            error = None
        except Exception as e:
            report = None
            error = str(e)
        return _acceptance_fragment(request, mgr, team_name, report, error=error)

    @app.post("/teams/{team_name}/prepare-route", response_class=HTMLResponse)
    async def prepare_route(request: Request, team_name: str):
        mgr = _mgr(request)
        try:
            report = await mgr.prepare_team_route(team_name)
            if report["acceptance"] == "exportable":
                report = mgr.export_admission_acceptance(team_name)
            error = None
        except Exception as e:
            report = None
            error = str(e)
        return _acceptance_fragment(request, mgr, team_name, report, error=error)

    def _core_storage_fragment(request, team_name, *, report=None, error=None):
        mgr = _mgr(request)
        cloud_providers = mgr.list_cloud_storage()
        route_reason_guidance = None
        if report and report.get("route_reason"):
            route_reason_guidance = _route_reason_guidance(
                report["route_reason"],
                report.get("route_reason_cloud_storage_id"),
                cloud_providers,
            )
        return templates.TemplateResponse(
            "fragments/core_storage.html",
            {
                "request": request,
                "team_name": team_name,
                "core_storage": mgr.core_storage_allocation(team_name),
                "cloud_providers": cloud_providers,
                "route_reason_guidance": route_reason_guidance,
                "core_route": report,
                "core_route_error": error,
                "offer_reconcile": (
                    report is not None
                    and report.get("route_reason") in _RECONCILABLE_ROUTE_REASONS
                ),
                "pin_wanted": _pin_wanted(mgr, team_name),
            },
        )

    @app.post("/teams/{team_name}/reconcile-route", response_class=HTMLResponse)
    async def reconcile_route(
        request: Request,
        team_name: str,
        cloud_storage_id: str = Form(""),
        new_location: bool = Form(False),
    ):
        """Reconcile this device's Core storage route for one team.

        Only a registered account ID and a boolean intent come from the form.
        A caller-supplied location is deliberately not accepted here.
        """
        mgr = _mgr(request)
        try:
            report = await mgr.reconcile_team_route(
                team_name,
                cloud_storage_id=cloud_storage_id.strip() or None,
                new_location=new_location,
            )
            error = None
        except ValueError as e:
            report = None
            error = str(e)
        return _core_storage_fragment(request, team_name, report=report, error=error)

    @app.post("/teams/{team_name}/complete-acceptance", response_class=HTMLResponse)
    async def complete_acceptance(
        request: Request, team_name: str, acceptance_token: str = Form(...)
    ):
        mgr = _mgr(request)
        admission_package_token = None
        try:
            async with mgr.publishing(team_name):
                result = mgr.complete_invitation_acceptance(team_name, acceptance_token)
            notice = "Acceptance recorded. " + _ROUTE_DELIVERY_NOTICE[
                result["route_delivery"]
            ]
            admission_package_token = result.get("admission_package")
            error = None
        except Exception as e:
            notice = None
            error = str(e)
        else:
            await _tell_hub(mgr, team_name)
        return await _render_team_detail(
            request, team_name, notice=notice, error=error,
            admission_package_token=admission_package_token,
        )

    @app.post("/teams/{team_name}/teammate-news/accept", response_class=HTMLResponse)
    async def accept_teammate_news(request: Request, team_name: str, head_sha: str = Form(...)):
        try:
            await _mgr(request).accept_teammate_news(team_name, head_sha)
            notice, error = "Accepted. Push to cloud to pass it on.", None
        except Exception as e:
            notice, error = None, str(e)
        return await _render_team_detail(request, team_name, notice=notice, error=error)

    @app.post("/teams/{team_name}/import-admission-package", response_class=HTMLResponse)
    async def import_admission_package(
        request: Request, team_name: str, package_token: str = Form(...)
    ):
        mgr = _mgr(request)
        try:
            mgr.import_admission_package(team_name, package_token.strip())
            await _set_up_connected(mgr, team_name)
            notice = "Admission package imported."
            error = None
        except (AdmissionPackageRejectedError, AdmissionPackageTokenError) as e:
            notice = None
            error = f"Package rejected: {e}"
        except Exception as e:
            notice = None
            error = str(e)
        return templates.TemplateResponse(
            "fragments/admission_package_import_result.html",
            {"request": request, "notice": notice, "error": error},
        )

    @app.post("/teams/{team_name}/teammates/{teammate_id}/remove", response_class=HTMLResponse)
    async def remove_teammate(request: Request, team_name: str, teammate_id: str):
        mgr = _mgr(request)
        try:
            mgr.remove_teammate(team_name, teammate_id)
            notice = "Teammate excluded. This computer will use a new key for its next upload."
            error = None
        except Exception as e:
            notice = None
            error = str(e)
        return await _render_team_detail(request, team_name, notice=notice, error=error)

    @app.post("/teams/{team_name}/admission-events/{event_type}/{artifact_id}/dismiss", response_class=HTMLResponse)
    async def dismiss_admission_event(
        request: Request, team_name: str, event_type: str, artifact_id: str
    ):
        mgr = _mgr(request)
        try:
            mgr.dismiss_admission_event(team_name, event_type, artifact_id)
            notice = "Admission prompt dismissed."
            error = None
        except ValueError as e:
            notice = None
            error = f"Invalid admission event identity: {e}"
        except Exception as e:
            notice = None
            error = str(e)
        return _render_admission_events(request, team_name, notice=notice, error=error)

    @app.get("/teams/{team_name}/admission-events/watch", response_class=HTMLResponse)
    async def watch_admission_events(request: Request, team_name: str):
        mgr = _mgr(request)
        active = mgr.session_state(team_name, _ENCRYPTED) == "active"
        hub_available = True
        if active:
            hub_available = await mgr.wait_for_team_admission_signal(team_name, 15)
        team = mgr.get_team(team_name)
        return templates.TemplateResponse(
            "fragments/admission_events_watch.html",
            {
                "request": request,
                "team_name": team_name,
                "admission_events": team.get("admission_events", []),
                "viewer_is_steward": team.get("viewer_is_steward", False),
                "watch_delay": _watch_delay(active, hub_available=hub_available),
            },
        )

    return app
