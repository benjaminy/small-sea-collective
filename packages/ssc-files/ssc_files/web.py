"""FastAPI + Jinja2 + htmx web UI for Small Sea Files."""

import pathlib
import secrets

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from small_sea_client import client as hub_client

from ssc_files import sync, files
from ssc_files.preview import merge_preview, open_merge
from ssc_files.watch import display_path

_template_dir = pathlib.Path(__file__).parent / "templates"
_static_dir = pathlib.Path(__file__).parent / "static"
templates = Jinja2Templates(directory=_template_dir)
templates.env.filters["filename"] = display_path


def create_app(
    files_root: str,
    participant_hex: str,
    hub_port: int = 11437,
    _http_client=None,
) -> FastAPI:
    """Create a configured FastAPI application."""
    app = FastAPI(title="Small Sea Files")
    app.mount("/static", StaticFiles(directory=_static_dir))
    app.state.files_root = files_root
    app.state.participant_hex = participant_hex
    app.state.hub_port = hub_port
    app.state.http_client = _http_client
    app.state.pending_sessions = {}
    # Only the latest review for this folder and session can be submitted.
    reviews = {}

    def _vr(request: Request) -> str:
        return request.app.state.files_root

    def _ph(request: Request) -> str:
        return request.app.state.participant_hex

    def _hub_port(request: Request) -> int:
        return request.app.state.hub_port

    def _http_client(request: Request):
        return request.app.state.http_client

    def _hub(request: Request):
        return sync.hub_http(_hub_port(request), _http_client(request))

    def _pending(request: Request) -> dict[str, str]:
        return request.app.state.pending_sessions

    def _session_state(request: Request, team_name: str) -> str:
        """Return one of "active", "pending", "none" based on local state only.

        Indicates whether we have a cached token (active), an in-flight PIN
        approval (pending), or nothing (none). Does not contact the Hub:
        token staleness is surfaced when an actual Hub call is made.
        """
        config = sync.load_config()
        token = (
            (config.get("team_sessions") or {})
            .get(team_name, {})
            .get("session_token")
        )
        if token:
            return "active"
        return "pending" if team_name in _pending(request) else "none"

    def _team_context(request: Request, team_name: str):
        try:
            return sync.resolve_team_context(_vr(request), _ph(request), team_name)
        except sync.FilesSyncError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    def _niche_id(request: Request, team_name: str, niche: str) -> str:
        """The folder that a page's address means, by ID or by an unambiguous name."""
        try:
            return sync.resolve_niche(_vr(request), _team_context(request, team_name), niche)
        except sync.NicheNameError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    def _label(request: Request, team_name: str, niche_id: str) -> str:
        return files.niche_label(_vr(request), _team_context(request, team_name), niche_id)

    def _session_fragment(request: Request, team_name: str, error: str | None = None):
        return templates.TemplateResponse(
            "fragments/team_session.html",
            {
                "request": request,
                "team_name": team_name,
                "team_session_status": _session_state(request, team_name),
                "session_error": error,
            },
        )

    async def _build_peers(request: Request, team_name: str, niche_id: str) -> list[dict]:
        """Return peer list annotated with update status, or [] if no active session."""
        vr, ph = _vr(request), _ph(request)
        if _session_state(request, team_name) != "active":
            return []
        try:
            peers = await sync.list_team_peers(
                team_name,
                hub_port=_hub_port(request),
                _http_client=_http_client(request),
            )
            for peer in peers:
                peer["update_status"] = sync.peer_update_status(
                    vr,
                    ph,
                    _team_context(request, team_name),
                    niche_id,
                    peer["teammate_id"],
                    current_signal_count=int(peer.get("signal_count", 0)),
                )
                if peer["update_status"].ready_to_merge:
                    peer["preview"] = merge_preview(
                        vr, ph, _team_context(request, team_name), niche_id, peer["teammate_id"])
        except sync.FilesSyncError:
            peers = []
        return peers

    async def _peer_panel_response(request: Request, team_name: str, niche_id: str):
        return templates.TemplateResponse(
            "fragments/peer_panel.html",
            {
                "request": request,
                "team_name": team_name,
                "niche_id": niche_id,
                "niche_name": _label(request, team_name, niche_id),
                "team_session_status": _session_state(request, team_name),
                "peers": await _build_peers(request, team_name, niche_id),
                "open_merge": open_merge(_vr(request), _ph(request), _team_context(request, team_name), niche_id),
            },
        )

    def _merge_error_message(exc: "sync.FilesSyncError") -> str:
        """One phrasing for the preflight both merge sources share.

        `merge --from-teammate` and `merge --from-self` differ only in which
        parked ref they integrate, so a blocked checkout or an unresolved
        conflict reads the same either way.
        """
        if isinstance(exc, sync.DirtyCheckoutError):
            path_list = ", ".join(exc.paths) if exc.paths else "unknown files"
            return (
                f"Merge blocked: checkout has uncommitted changes ({path_list}). "
                "Publish or discard them before merging."
            )
        if isinstance(exc, sync.StaleCheckoutError):
            return (
                f"Merge blocked: registered checkout '{exc.checkout_path}' no longer exists. "
                "Remove the stale registration and re-attach at the correct path."
            )
        if isinstance(exc, sync.NoCheckoutError):
            from ssc_files.files import NicheResidency
            if exc.residency is NicheResidency.REMOTE_ONLY:
                return (
                    "Merge blocked: the niche has no local data yet. "
                    "Fetch from a teammate first, then attach a checkout."
                )
            return "Merge blocked: no checkout is attached. Attach a checkout location first."
        if isinstance(exc, sync.PullConflictError):
            if exc.paths:
                return (
                    f"Merge left unresolved conflicts in the {exc.scope}: "
                    + ", ".join(exc.paths)
                )
            return f"Merge left unresolved conflicts in the {exc.scope}."
        return str(exc)

    async def _niche_detail_response(
        request: Request,
        team_name: str,
        niche_id: str,
        *,
        sync_notice: str | None = None,
        sync_error: str | None = None,
        from_teammate_id: str = "",
        load_peers: bool = True,
        waiting: list[dict] = (),
        review_source: str = "",
    ):
        vr, ph = _vr(request), _ph(request)
        context = _team_context(request, team_name)
        team_session_status = _session_state(request, team_name)
        load_peers = load_peers or bool(waiting)
        peers = await _build_peers(request, team_name, niche_id) if load_peers else None
        labels = {peer["teammate_id"]: peer["label"] for peer in peers or []}
        review_id = None
        if waiting:
            review_id = secrets.token_urlsafe()
            reviews[team_name, niche_id] = (
                review_id, sync.cached_session_token(team_name), [row["commit"] for row in waiting]
            )
            if from_teammate_id:
                label = labels.get(from_teammate_id, "Teammate")
                review_source = f"Changes received from {label} ({from_teammate_id[:12]})"
        checkout = files.get_checkout(vr, ph, context, niche_id)
        checkout_status = (
            files.status(vr, ph, context, niche_id, checkout)
            if checkout is not None
            else []
        )
        commits = files.log(vr, ph, context, niche_id)
        try:
            self_conflict = sync.self_conflict_status(vr, ph, context, niche_id)
        except sync.FilesSyncError:
            self_conflict = None
        return templates.TemplateResponse(
            "fragments/niche_detail.html",
            {
                "request": request,
                "team_name": team_name,
                "niche_id": niche_id,
                "niche_name": _label(request, team_name, niche_id),
                "checkout": checkout,
                "checkout_status": checkout_status,
                "commits": commits,
                "self_conflict": self_conflict,
                "sync_notice": sync_notice,
                # The prompt says what is wrong, so the error would only repeat it.
                "sync_error": None if waiting else sync_error,
                "review_id": review_id,
                "review_source": review_source,
                "waiting": [
                    {**commit, "signer": labels.get(commit["teammate_id"], "A removed teammate")}
                    for commit in waiting
                ],
                "from_teammate_id": from_teammate_id,
                "team_session_status": team_session_status,
                "peers": peers,
                "open_merge": open_merge(vr, ph, context, niche_id),
            },
        )

    def _index_response(request: Request, login_error: str | None = None):
        vr, ph = _vr(request), _ph(request)
        contexts = list(files.iter_materialized_teams(vr, ph))
        team_data = [
            {
                "name": ctx.team_name,
                "niches": _niches_with_info(vr, ph, ctx),
            }
            for ctx in contexts
        ]
        materialized = {ctx.team_name for ctx in contexts}
        pending_teams = [name for name in _pending(request) if name not in materialized]
        return templates.TemplateResponse(
            "index.html",
            {
                "request": request,
                "teams": team_data,
                "pending_teams": pending_teams,
                "login_error": login_error,
                "participant_short": ph[:8],
            },
        )

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        return _index_response(request)

    @app.post("/teams/login", response_class=HTMLResponse)
    async def team_login(request: Request, team_name: str = Form(...)):
        """Start the first session for a team that is not yet materialized.

        An auto-approved session materializes the team at once.
        Otherwise the team is listed as pending on the index, where the
        PIN form appears.
        """
        team_name = team_name.strip()
        if not team_name:
            return _index_response(request, login_error="Enter a team name.")
        error = await _start_login(request, team_name)
        if error:
            return _index_response(request, login_error=error)
        return RedirectResponse("/", status_code=303)

    def _team_section(request: Request, team_name: str, *, error=None, notice=None):
        vr, ph = _vr(request), _ph(request)
        context = _team_context(request, team_name)
        return templates.TemplateResponse(
            "fragments/team_section.html",
            {
                "request": request,
                "team": {"name": team_name, "niches": _niches_with_info(vr, ph, context)},
                "error": error,
                "notice": notice,
            },
        )

    @app.post("/teams/{team_name}/shared", response_class=HTMLResponse)
    async def look_for_shared(request: Request, team_name: str):
        """List the folders teammates have shared that this device doesn't have yet."""
        folders, problems, unheard = [], [], []
        status = _session_state(request, team_name)
        if status == "active":
            try:
                folders, problems, unheard = await sync.look_for_shared_folders(
                    _vr(request), _ph(request), team_name,
                    hub_port=_hub_port(request), _http_client=_http_client(request),
                )
            except (sync.FilesSyncError, *sync.FETCH_ERRORS) as exc:
                problems = [str(exc)]
        return templates.TemplateResponse(
            "fragments/shared_folders.html",
            {
                "request": request,
                "team_name": team_name,
                "team_session_status": status,
                "session_error": None,
                "folders": folders,
                "problems": problems,
                "unheard": unheard,
            },
        )

    @app.post("/teams/{team_name}/shared/{niche}/open", response_class=HTMLResponse)
    async def open_shared(
        request: Request, team_name: str, niche_id: str = Depends(_niche_id),
        from_teammate_id: str = Form(...), dest_path: str = Form(...),
    ):
        try:
            dest = await sync.open_shared_folder(
                _vr(request), _ph(request), team_name, niche_id, from_teammate_id, dest_path,
                hub_port=_hub_port(request), _http_client=_http_client(request),
            )
        except (sync.FilesSyncError, *sync.FETCH_ERRORS, OSError) as exc:
            return _team_section(request, team_name, error=str(exc))
        return _team_section(request, team_name, notice=f"Your copy of {_label(request, team_name, niche_id)} is in {dest}")

    @app.post("/teams/{team_name}/niches", response_class=HTMLResponse)
    async def create_niche(
        request: Request, team_name: str, niche_name: str = Form(...)
    ):
        vr, ph = _vr(request), _ph(request)
        context = _team_context(request, team_name)
        try:
            signer = await sync.commit_signer(
                team_name, _hub_port(request), _http_client=_http_client(request)
            )
            files.create_niche(vr, ph, context, niche_name, signer=signer)
            error = None
        except (ValueError, sync.FilesSyncError) as e:
            error = str(e)
        return _team_section(request, team_name, error=error)

    @app.get("/teams/{team_name}/niches/{niche}", response_class=HTMLResponse)
    async def niche_detail(request: Request, team_name: str, niche_id: str = Depends(_niche_id)):
        return await _niche_detail_response(request, team_name, niche_id)

    @app.get(
        "/teams/{team_name}/niches/{niche}/peer_panel", response_class=HTMLResponse
    )
    async def peer_panel(request: Request, team_name: str, niche_id: str = Depends(_niche_id)):
        """Lightweight fragment endpoint for background peer-panel polling."""
        return await _peer_panel_response(request, team_name, niche_id)

    async def _start_login(request: Request, team_name: str) -> str | None:
        """Request a Hub session; return an error message, or None on success."""
        try:
            async with _hub(request) as http:
                session, pending_id = await hub_client.start_session(
                    http, _ph(request), sync.HUB_APP_NAME, team_name,
                    "SmallSeaCollectiveFilesWeb",
                )
                if session is not None:
                    await sync.finalize_login(_vr(request), team_name, _ph(request), session)
            if session is not None:
                _pending(request).pop(team_name, None)
            else:
                _pending(request)[team_name] = pending_id
        except Exception as exc:
            return str(exc)
        return None

    @app.post("/teams/{team_name}/session/request", response_class=HTMLResponse)
    async def team_session_request(request: Request, team_name: str):
        error = await _start_login(request, team_name)
        return _session_fragment(request, team_name, error=error)

    @app.post("/teams/{team_name}/session/confirm", response_class=HTMLResponse)
    async def team_session_confirm(
        request: Request, team_name: str, pin: str = Form(...)
    ):
        pending_id = _pending(request).get(team_name)
        if not pending_id:
            return _session_fragment(
                request, team_name, error="No pending session request for this team."
            )
        was_materialized = any(
            ctx.team_name == team_name
            for ctx in files.iter_materialized_teams(_vr(request), _ph(request))
        )
        try:
            async with _hub(request) as http:
                session = await hub_client.confirm_session(http, pending_id, pin.strip())
                await sync.finalize_login(_vr(request), team_name, _ph(request), session)
            _pending(request).pop(team_name, None)
        except Exception as exc:
            return _session_fragment(request, team_name, error=str(exc))
        response = _session_fragment(request, team_name)
        if not was_materialized:
            # The team just appeared; reload so the index lists it with its niches.
            response.headers["HX-Refresh"] = "true"
        response.headers["HX-Trigger"] = "team-connected"
        return response

    @app.post(
        "/teams/{team_name}/session/resend-notification", response_class=HTMLResponse
    )
    async def team_session_resend(request: Request, team_name: str):
        pending_id = _pending(request).get(team_name)
        try:
            if pending_id:
                async with _hub(request) as http:
                    await hub_client.resend_notification(http, pending_id)
        except hub_client.SmallSeaNotFound:  # it expired, so ask for a new PIN
            return _session_fragment(request, team_name, error=await _start_login(request, team_name))
        except Exception as exc:
            return _session_fragment(request, team_name, error=str(exc))
        return _session_fragment(request, team_name)

    @app.post("/teams/{team_name}/session/close", response_class=HTMLResponse)
    async def team_session_close(request: Request, team_name: str):
        _pending(request).pop(team_name, None)
        sync.clear_session_token(team_name)
        return _session_fragment(request, team_name)

    @app.post(
        "/teams/{team_name}/niches/{niche}/checkouts", response_class=HTMLResponse
    )
    async def add_checkout(
        request: Request,
        team_name: str,
        niche_id: str = Depends(_niche_id),
        dest_path: str = Form(...),
        share_existing: bool = Form(False),
    ):
        vr, ph = _vr(request), _ph(request)
        context = _team_context(request, team_name)
        error = not_empty = None
        try:
            files.add_checkout(vr, ph, context, niche_id, sync.whole_path(dest_path),
                               share_existing=share_existing)
        except files.FolderNotEmptyError as e:
            not_empty = e
        except (ValueError, sync.FilesSyncError, files.LocalFilesInTheWayError) as e:
            error = str(e)
        checkout = files.get_checkout(vr, ph, context, niche_id)
        return templates.TemplateResponse(
            "fragments/checkouts.html",
            {
                "request": request,
                "team_name": team_name,
                "niche_id": niche_id,
                "niche_name": _label(request, team_name, niche_id),
                "checkout": checkout,
                "error": error,
                "not_empty": not_empty,
            },
        )

    @app.post(
        "/teams/{team_name}/niches/{niche}/checkouts/remove",
        response_class=HTMLResponse,
    )
    async def remove_checkout(
        request: Request,
        team_name: str,
        niche_id: str = Depends(_niche_id),
        checkout_path: str = Form(...),
    ):
        vr, ph = _vr(request), _ph(request)
        context = _team_context(request, team_name)
        files.remove_checkout(vr, ph, context, niche_id, checkout_path)
        checkout = files.get_checkout(vr, ph, context, niche_id)
        return templates.TemplateResponse(
            "fragments/checkouts.html",
            {
                "request": request,
                "team_name": team_name,
                "niche_id": niche_id,
                "niche_name": _label(request, team_name, niche_id),
                "checkout": checkout,
                "error": None,
            },
        )

    @app.post(
        "/teams/{team_name}/niches/{niche}/publish", response_class=HTMLResponse
    )
    async def publish(
        request: Request,
        team_name: str,
        niche_id: str = Depends(_niche_id),
        checkout_path: str = Form(...),
        message: str = Form(None),
    ):
        vr, ph = _vr(request), _ph(request)
        context = _team_context(request, team_name)
        try:
            signer = await sync.commit_signer(
                team_name, _hub_port(request), _http_client=_http_client(request)
            )
            commit_hash = files.publish(
                vr, ph, context, niche_id, checkout_path, message=message, signer=signer,
            )
            notice = f"Published {commit_hash[:8]}"
            error = None
        except Exception as e:
            notice = None
            error = str(e)
        entries = files.status(vr, ph, context, niche_id, checkout_path)
        commits = files.log(vr, ph, context, niche_id)
        return templates.TemplateResponse(
            "fragments/status_panel.html",
            {
                "request": request,
                "team_name": team_name,
                "niche_id": niche_id,
                "niche_name": _label(request, team_name, niche_id),
                "checkout_path": checkout_path,
                "entries": entries,
                "commits": commits,
                "notice": notice,
                "error": error,
            },
        )

    @app.post(
        "/teams/{team_name}/niches/{niche}/push", response_class=HTMLResponse
    )
    async def push_sync(request: Request, team_name: str, niche_id: str = Depends(_niche_id)):
        vr, ph, hub_port, http_client = (
            _vr(request),
            _ph(request),
            _hub_port(request),
            _http_client(request),
        )
        waiting = []
        try:
            await sync.push_via_hub(
                vr, ph, team_name, niche_id, hub_port=hub_port, _http_client=http_client
            )
            notice = "Pushed niche and registry through the Hub."
            error = None
        except sync.PushConflictError as exc:
            notice = None
            error = (
                f"Push refused: the cloud {exc.scope} holds commits this device does "
                "not have. Use Merge Changes below to integrate them, then push again."
            )
        except sync.PublicationError as exc:
            notice = None
            error = exc.user_message
        except sync.FilesSyncError as exc:
            notice = None
            error = str(exc)
            waiting = getattr(exc, "waiting", [])
        return await _niche_detail_response(
            request,
            team_name,
            niche_id,
            sync_notice=notice,
            sync_error=error,
            waiting=waiting,
            review_source="Local history checked during push",
        )

    @app.post(
        "/teams/{team_name}/niches/{niche}/fetch", response_class=HTMLResponse
    )
    async def fetch_sync(
        request: Request,
        team_name: str,
        niche_id: str = Depends(_niche_id),
        from_teammate_id: str = Form(...),
    ):
        vr, ph, hub_port, http_client = (
            _vr(request),
            _ph(request),
            _hub_port(request),
            _http_client(request),
        )
        teammate_id = from_teammate_id.strip()
        waiting = []
        try:
            fetched = await sync.fetch_via_hub(
                vr,
                ph,
                team_name,
                niche_id,
                teammate_id,
                hub_port=hub_port,
                _http_client=http_client,
            )
            status = sync.peer_update_status(
                vr,
                ph,
                _team_context(request, team_name),
                niche_id,
                teammate_id,
            )
            error = fetched.older_copy_warning
            if fetched.older_niche:
                notice = None
            elif status.ready_to_merge:
                notice = f"Fetched changes from {teammate_id}. They are ready to merge."
            elif status.already_merged:
                notice = f"Fetched the latest changes from {teammate_id}. They are already merged."
            else:
                notice = f"Checked {teammate_id} for updates."
        except sync.FilesSyncError as exc:
            notice = None
            error = " ".join(filter(None, [exc.older_copy_warning, str(exc)]))
            waiting = getattr(exc, "waiting", [])
        return await _niche_detail_response(
            request,
            team_name,
            niche_id,
            sync_notice=notice,
            sync_error=error,
            waiting=waiting,
            from_teammate_id=teammate_id,
        )

    @app.post(
        "/teams/{team_name}/niches/{niche}/accept", response_class=HTMLResponse
    )
    async def accept_waiting(
        request: Request,
        team_name: str,
        niche_id: str = Depends(_niche_id),
        review_id: str = Form(...),
    ):
        """Accept exactly the commits that the person was shown."""
        try:
            review = reviews.get((team_name, niche_id))
            if not review or review[:2] != (review_id, sync.cached_session_token(team_name)):
                raise sync.FilesSyncError("This review is no longer current. Repeat the step to review again.")
            _, _, commits = reviews.pop((team_name, niche_id))
            await sync.accept_commits(
                team_name, commits, _hub_port(request), _http_client=_http_client(request)
            )
            notice = f"Accepted {len(commits)} commit(s). Now repeat the step that stopped."
            error = None
        except (sync.FilesSyncError, hub_client.SmallSeaError) as exc:
            notice, error = None, str(exc)
        return await _niche_detail_response(
            request, team_name, niche_id, sync_notice=notice, sync_error=error
        )

    @app.post(
        "/teams/{team_name}/niches/{niche}/merge-self", response_class=HTMLResponse
    )
    async def merge_self_sync(request: Request, team_name: str, niche_id: str = Depends(_niche_id)):
        """Integrate a competing head published by another of this user's devices.

        The head was already fetched and parked by the refused push, so this
        downloads nothing and contacts no teammate. It still asks the Hub to
        judge the history and sign the merge. The person pushes again
        afterwards.
        """
        vr, ph = _vr(request), _ph(request)
        waiting = []
        try:
            result = await sync.merge_self(
                vr, ph, team_name, niche_id,
                hub_port=_hub_port(request), _http_client=_http_client(request),
            )
            merged = len(result.registry_shas) + len(result.niche_shas)
            notice = (
                f"Merged {merged} parked change(s) from your own cloud chain. "
                "Push again to publish the result."
                if result.merged_anything
                else "No parked changes from your own cloud chain remain."
            )
            error = None
        except sync.FilesSyncError as exc:
            notice = None
            error = _merge_error_message(exc)
            waiting = getattr(exc, "waiting", [])
        return await _niche_detail_response(
            request,
            team_name,
            niche_id,
            sync_notice=notice,
            sync_error=error,
            waiting=waiting,
            review_source="Changes from your own storage",
            load_peers=False,
        )

    @app.post(
        "/teams/{team_name}/niches/{niche}/merge", response_class=HTMLResponse
    )
    async def merge_sync(
        request: Request,
        team_name: str,
        niche_id: str = Depends(_niche_id),
        from_teammate_id: str = Form(...),
        shown: str | None = Form(None),
    ):
        vr, ph, hub_port, http_client = (
            _vr(request),
            _ph(request),
            _hub_port(request),
            _http_client(request),
        )
        teammate_id = from_teammate_id.strip()
        waiting = []
        try:
            await sync.merge_via_hub(
                vr,
                ph,
                team_name,
                niche_id,
                teammate_id,
                shown=shown,
                hub_port=hub_port,
                _http_client=http_client,
            )
            notice = f"Merged parked changes from {teammate_id}."
            error = None
        except sync.FilesSyncError as exc:
            notice = None
            error = _merge_error_message(exc)
            waiting = getattr(exc, "waiting", [])
        return await _niche_detail_response(
            request,
            team_name,
            niche_id,
            sync_notice=notice,
            sync_error=error,
            waiting=waiting,
            from_teammate_id=teammate_id,
        )

    return app


def _niches_with_info(files_root, participant_hex, context):
    """Return niches annotated with whether a checkout is attached."""
    niches = files.list_niches(files_root, participant_hex, context)
    result = []
    for n in niches:
        checkout = files.get_checkout(files_root, participant_hex, context, n["id"])
        result.append({**n, "has_checkout": checkout is not None})
    return result
