"""Async Hub client: the session calls an app makes, and the errors they raise.

The functions and SmallSeaSession take an httpx.AsyncClient whose base_url is
the Hub. The caller owns the client and closes it. Its timeout must outlast the
longest watch the caller asks for, because the Hub holds a watch open until
something changes.
"""

import base64
from typing import Optional

import httpx

#: The port a Hub listens on unless told otherwise.
DEFAULT_PORT = 11437


class SmallSeaError(Exception):
    """Unexpected error response from the Hub."""


class SmallSeaHubUnavailable(Exception):
    """Could not connect to the Hub."""


class SmallSeaNotFound(SmallSeaError):
    """Requested file does not exist."""


class SmallSeaPinRefused(SmallSeaError):
    """The Hub refused a PIN. The message is for the person who typed it."""


class SmallSeaConflict(SmallSeaError):
    """Conditional upload failed: file was modified concurrently (CAS conflict)."""


class SmallSeaCloudStorageRequired(SmallSeaConflict):
    """The Hub refused a cloud operation and named which precondition failed.

    Callers that only care that the operation conflicted keep working through
    the `SmallSeaConflict` base; callers that must tell "no storage configured"
    from "the provider needs the user" read `reason`.
    """

    def __init__(self, reason: str, detail: str):
        self.reason = reason
        super().__init__(detail)


class SmallSeaAppBootstrapRequired(SmallSeaError):
    """Manager action is required before this app can open a Hub session."""

    def __init__(self, reason: str, app: str, team: str | None):
        self.reason = reason
        self.app = app
        self.team = team
        super().__init__(self.user_message)

    @property
    def user_message(self) -> str:
        if self.team is None:
            return f"{self.app} isn't set up yet. Open Manager to register it."
        return (
            f"{self.app} isn't set up yet. "
            f"Open Manager to register it for team {self.team}."
        )


_PIN_MESSAGES = {
    "wrong_pin": "That isn't the right PIN. Check it and try again.",
    "pin_expired": "That PIN has expired. Ask for a new one.",
    "pin_used_up": "That isn't the right PIN, and it was the last try for this one. Ask for a new one.",
    "too_many_wrong_pins": "There have been too many wrong PINs for this team and app. Wait ten minutes, then ask for a new one.",
}


def _check_response(resp: httpx.Response) -> None:
    if resp.status_code < 400:
        return
    try:
        body = resp.json()
    except Exception:
        body = None
        detail = resp.text
    else:
        detail = body.get("detail", resp.text) if isinstance(body, dict) else resp.text
    if (
        resp.status_code == 409
        and isinstance(body, dict)
        and body.get("error") == "app_bootstrap_required"
    ):
        raise SmallSeaAppBootstrapRequired(
            str(body.get("reason", "app_bootstrap_required")),
            str(body.get("app", "This app")),
            body.get("team"),
        )
    refused_pin = _PIN_MESSAGES.get(body.get("error")) if isinstance(body, dict) else None
    if refused_pin:
        raise SmallSeaPinRefused(refused_pin)
    if resp.status_code == 404:
        raise SmallSeaNotFound(detail)
    if (
        resp.status_code == 409
        and isinstance(body, dict)
        and body.get("error") == "cloud_storage_required"
    ):
        raise SmallSeaCloudStorageRequired(
            str(body.get("reason", "cloud_storage_required")), detail
        )
    if resp.status_code == 409:
        raise SmallSeaConflict(detail)
    raise SmallSeaError(f"HTTP {resp.status_code}: {detail}")


class _BorrowedTransport(httpx.AsyncBaseTransport):
    """Forwards requests to a transport that the injecting client owns.

    Closing the async client that uses it leaves the owner's transport open.
    """

    def __init__(self, transport: httpx.AsyncBaseTransport):
        self._transport = transport

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._transport.handle_async_request(request)

    async def aclose(self) -> None:
        pass


def async_transport_for(http_client, hub_url: str) -> httpx.AsyncBaseTransport | None:
    """The async transport that reaches the Hub an injected sync client reaches.

    Tests inject a sync client for the Hub; async calls must reach the same
    Hub. hub_url is the Hub's base URL, which picks the client's transport
    the way the client itself would, including a transport mounted for that
    URL. None means the async client opens its own network connections.
    """
    hub_app = getattr(http_client, "app", None)
    if hub_app is not None:
        # A Starlette TestClient: call the same app in-process.
        return httpx.ASGITransport(app=hub_app)
    if not isinstance(http_client, httpx.Client):
        return None
    transport = http_client._transport_for_url(httpx.URL(hub_url))
    if isinstance(transport, httpx.AsyncBaseTransport):
        # A transport that also serves async requests, such as MockTransport.
        return _BorrowedTransport(transport)
    return None


async def _hub_post(http: httpx.AsyncClient, path: str, payload: dict):
    try:
        resp = await http.post(path, json=payload)
    except httpx.ConnectError:
        raise SmallSeaHubUnavailable()
    _check_response(resp)
    return resp.json()


async def start_session(
    http: httpx.AsyncClient,
    participant: str,
    app: str,
    team: str,
    client_name: str,
    mode: str = "encrypted",
) -> "tuple[SmallSeaSession | None, str | None]":
    """Begin a session, in auto-approve or PIN mode.

    In auto-approve mode the Hub returns a token at once: (session, None).
    Otherwise it shows the person a PIN and returns (None, pending_id); pass
    both to confirm_session.
    """
    result = await _hub_post(http, "/sessions/request", {
        "participant": participant,
        "app": app,
        "team": team,
        "client": client_name,
        "mode": mode,
    })
    if "token" in result:
        return SmallSeaSession(http, result["token"]), None
    return None, result["pending_id"]


async def open_session(
    http: httpx.AsyncClient,
    participant: str,
    app: str,
    team: str,
    client_name: str,
    mode: str = "encrypted",
) -> "SmallSeaSession":
    """Open a session when the Hub is running in auto-approve mode.

    Raises SmallSeaError if the Hub is not in auto-approve mode.
    """
    session, _pending_id = await start_session(http, participant, app, team, client_name, mode)
    if session is None:
        raise SmallSeaError(
            "Hub is not in auto-approve mode; use start_session/confirm_session"
        )
    return session


async def confirm_session(http: httpx.AsyncClient, pending_id: str, pin: str) -> "SmallSeaSession":
    """Complete a PIN-mode session with the PIN the Hub showed the person.

    Raises SmallSeaPinRefused if the PIN is wrong, has expired or had too many wrong tries.
    """
    token = await _hub_post(http, "/sessions/confirm", {"pending_id": pending_id, "pin": pin})
    return SmallSeaSession(http, token)


async def resend_notification(http: httpx.AsyncClient, pending_id: str) -> None:
    """Ask the Hub to show the PIN for a pending session again.

    Raises SmallSeaNotFound if the pending session has expired or does not
    exist.
    """
    await _hub_post(http, f"/sessions/{pending_id}/resend-notification", {})


async def create_bootstrap_session(
    http: httpx.AsyncClient,
    *,
    protocol: str | None = None,
    url: str | None = None,
    bucket: str | None = None,
    expires_at: str | None = None,
    participant_hex: str | None = None,
    attempt_secret_hex: str | None = None,
) -> str:
    """Ask the Hub for a token that reads one cloud location during bootstrap.

    Give either the location (`protocol`, `url`, `bucket`), whose bytes the
    Hub returns as stored, or `participant_hex` with the secret of the
    identity join attempt this installation is preparing for that
    participant. With the participant, the Hub takes the location,
    publication context and expiry from that attempt, and decrypts each read
    with the NoteToSelf key staged for it.
    """
    if participant_hex is not None:
        payload = {"participant_hex": participant_hex, "attempt_secret": attempt_secret_hex}
    else:
        payload = {"protocol": protocol, "url": url, "bucket": bucket}
        if expires_at is not None:
            payload["expires_at"] = expires_at
    return (await _hub_post(http, "/bootstrap/sessions", payload))["token"]


class SmallSeaSession:
    """An authenticated session with the Hub, scoped to one berth."""

    def __init__(self, http: httpx.AsyncClient, token: str):
        self._http = http
        self._token = token

    @property
    def token(self) -> str:
        return self._token

    async def verify_history(self, git_dir, head: str) -> dict:
        """Ask the Hub to judge every commit reachable from head, and name who signed each authorized one.

        Any teammate's signature passes, so compare `teammate_id` before saying whose work it is.
        """
        result = await self._post("/session/verify", {"git_dir": str(git_dir), "head": head})
        token = result["view_identifier"]
        result["view_identifier"] = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        return result

    async def accept_commits(self, commits: list[str]) -> None:
        """Record that the user accepted exactly these `needs_decision` commits."""
        await self._post("/session/accept_commits", {"commits": commits})

    async def ensure_cloud_ready(self) -> None:
        """Create and publish the cloud bucket for this session (S3 only).

        Must be called before the first push. Safe to call multiple times.
        """
        await self._post("/cloud/setup", {})

    async def drive_ids(self, cloud_storage_id_hex: str) -> dict:
        """Manager sessions only: a folder ID and an index ID from Google Drive.

        Returns {"folder_id": ..., "index_file_id": ...} for a new allocation
        on that account.
        """
        return await self._post(f"/manager/cloud_storage/{cloud_storage_id_hex}/drive_ids", {})

    async def finish_sign_in(self, protocol: str, client_id: str, client_secret: str | None, code: str,
                             code_verifier: str, redirect_uri: str) -> dict:
        """Manager sessions only: swap a provider's sign-in code for credentials to store.

        Returns {"refresh_token", "access_token", "token_expiry", "account_id"}.
        """
        return await self._post("/manager/cloud_sign_in", {
            "protocol": protocol, "client_id": client_id, "client_secret": client_secret, "code": code,
            "code_verifier": code_verifier, "redirect_uri": redirect_uri,
        })

    async def check_cloud_storage(self, cloud_storage_id_hex: str) -> dict:
        """Manager sessions only: try writing and reading on an account, in a folder that is then deleted.

        Returns {"failed": None}, or the step that failed and a "detail".
        """
        return await self._post(f"/manager/cloud_storage/{cloud_storage_id_hex}/check", {})

    async def ensure_berth_cloud_ready(self, berth_id_hex: str) -> None:
        """Manager sessions only: set up storage for another berth of this team."""
        await self._post(f"/manager/berths/{berth_id_hex}/cloud/setup", {})

    async def upload_key_delivery(
        self, teammate_id_hex: str, sender_device_key_id_hex: str
    ) -> bytes | None:
        """Manager sessions only: the upload keys a teammate device left for this device, or None."""
        try:
            result = await self._send(
                "GET",
                "/manager/upload_key_delivery",
                params={
                    "teammate_id": teammate_id_hex,
                    "sender_device_key_id": sender_device_key_id_hex,
                },
            )
        except SmallSeaNotFound:
            return None
        return base64.b64decode(result["delivery"])

    async def upload_invitation_snapshot(self, proposal_id_hex: str, sealed: bytes) -> None:
        """Manager sessions only: store the locked copy of Core that an invitation points to."""
        await self._post("/manager/invitation_snapshot", {
            "proposal_id": proposal_id_hex, "data": base64.b64encode(sealed).decode("ascii")})

    async def session_info(self) -> dict:
        """Return metadata for this session, such as team_name, berth_id and the user's own teammate_id."""
        return await self._get("/session/info")

    async def signing_public_key(self) -> str:
        """Return this session berth's workhorse public key."""
        return (await self._get("/session/signing_key"))["public_key"]

    async def authority_view(self) -> bytes:
        """Return the identifier of this session team's adopted authority view."""
        token = (await self._get("/session/authority_view"))["authority_view"]
        return base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))

    async def session_peers(self) -> list[dict]:
        """Return the other teammates, with best-effort labels. Removed ones have status "removed"."""
        result = await self._get("/session/peers")
        return result.get("peers", [])

    async def list_sessions(self) -> list[dict]:
        """List this participant's confirmed Hub sessions, without tokens.

        Only a caller whose own session is on NoteToSelf may call this;
        other sessions raise SmallSeaError with code "session_admin_not_allowed".
        """
        return await self._get("/sessions/confirmed")

    async def delete_session(self, session_id: str) -> None:
        """Delete one of this participant's confirmed Hub sessions by id.

        Raises SmallSeaNotFound if the id names no session belonging to this
        participant. Only a caller whose own session is on NoteToSelf may
        call this.
        """
        await self._send("DELETE", f"/sessions/confirmed/{session_id}")

    async def list_granted_apps(self) -> list[dict]:
        """List app names that have ever received a confirmed session.

        Only a caller whose own session is on NoteToSelf may call this.
        """
        return await self._get("/apps/granted")

    async def app_sightings(self) -> list[dict]:
        """Return app-bootstrap sightings visible to this Manager/Core session."""
        return await self._get("/sightings")

    async def clear_app_sighting(
        self,
        *,
        app_name: str,
        team_name: str,
        client_name: str,
        last_seen_at: str,
    ) -> int:
        """Delete one Hub sighting whose tuple and last_seen_at still match.

        Pass the values from app_sightings() unchanged: the Hub compares
        last_seen_at as a string, so a reformatted timestamp misses the row.
        Returns the number of rows deleted, 0 or 1.
        """
        result = await self._post(
            "/sightings/clear",
            {
                "app_name": app_name,
                "team_name": team_name,
                "client_name": client_name,
                "last_seen_at": last_seen_at,
            },
        )
        return int(result["deleted_count"])

    async def prune_stale_app_sightings(self) -> int:
        """Delete this participant's Hub sightings older than the stale window.

        Returns the number of pruned rows.
        """
        return int((await self._post("/sightings/prune-stale", {}))["pruned_count"])

    async def watch_notifications(
        self,
        since: Optional[str] = None,
        timeout: int = 30,
    ) -> dict:
        """Wait up to timeout seconds for news: a push, or a change in what the Hub knows of the team.

        Returns {"marker", "peers": {teammate_id_hex: pushes}, "own_count": pushes,
        "keep_open": [...]}. keep_open names what must keep running here, "manager"
        or "hub", before your other devices can use what this app uploads.
        Pass the marker back as `since` once everything in the reply is dealt
        with. The reply holds the same marker if nothing changed. Without
        `since`, returns at once. Your own pushes from this device count as news.
        """
        return await self._post("/notifications/watch", {"since": since, "timeout": timeout})

    async def team_changed(self) -> None:
        """Manager only: say that this device now knows more about the team."""
        await self._post("/manager/team_changed", {})

    async def _post(self, path: str, json_data: dict):
        return await self._send("POST", path, json=json_data)

    async def _get(self, path: str):
        return await self._send("GET", path)

    async def _send(self, method: str, path: str, **kwargs):
        headers = {"Authorization": f"Bearer {self._token}"}
        try:
            resp = await self._http.request(method, path, headers=headers, **kwargs)
        except httpx.ConnectError:
            raise SmallSeaHubUnavailable()
        _check_response(resp)
        return resp.json()
