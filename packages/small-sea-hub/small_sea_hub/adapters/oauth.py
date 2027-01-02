import logging
from datetime import datetime, timedelta, timezone

import httpx

from small_sea_hub.adapters import gdrive
from small_sea_hub.cloud_errors import CloudSignInRequiredExn, CloudSignInUnavailableExn
from small_sea_hub.waiting import send

_LOG = logging.getLogger(__name__)

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
DROPBOX_TOKEN_URL = "https://api.dropbox.com/oauth2/token"

#: The only thing we ask Google for: to use the files that our app makes.
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"


def is_token_expired(token_expiry: str | None) -> bool:
    """Return True if the token is expired or will expire within 5 minutes."""
    if token_expiry is None:
        return True
    expiry = datetime.fromisoformat(token_expiry)
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) >= expiry - timedelta(minutes=5)


def _ask_for_tokens(url: str, form: dict) -> dict:
    """Ask a provider's token service for tokens, and return what it sent plus "expiry", an ISO 8601 time.

    Raises CloudSignInRequiredExn if the provider refused, so that only the
    person signing in again can help, and CloudSignInUnavailableExn if it
    couldn't be asked and a later try may work. Neither carries a token.
    """
    asked_at = datetime.now(timezone.utc)
    try:
        resp = send("POST", url, data=form, timeout=30)
    except httpx.HTTPError as exn:
        raise CloudSignInUnavailableExn(type(exn).__name__) from exn
    try:
        body = resp.json()
    except ValueError:
        body = None
    if resp.status_code in (400, 401, 403):
        code = str(body.get("error")) if isinstance(body, dict) else f"HTTP {resp.status_code}"
        _LOG.warning("%s refused to give tokens: %s", url, code)
        raise CloudSignInRequiredExn(code)
    if resp.status_code != 200:
        raise CloudSignInUnavailableExn(f"HTTP {resp.status_code}")
    try:
        if not body["access_token"]:
            raise ValueError
        return {**body, "expiry": (asked_at + timedelta(seconds=int(body["expires_in"]))).isoformat()}
    except (KeyError, TypeError, ValueError):
        raise CloudSignInUnavailableExn("malformed reply") from None


def _refresh(url, client_id, client_secret, refresh_token) -> tuple[str, str]:
    form = {"client_id": client_id, "refresh_token": refresh_token, "grant_type": "refresh_token"}
    if client_secret:
        form["client_secret"] = client_secret
    body = _ask_for_tokens(url, form)
    return body["access_token"], body["expiry"]


def refresh_google_token(client_id: str, client_secret: str, refresh_token: str) -> tuple[str, str]:
    """Get a new Google access token. Returns (access_token, expiry)."""
    return _refresh(GOOGLE_TOKEN_URL, client_id, client_secret, refresh_token)


def refresh_dropbox_token(client_id: str, client_secret: str | None, refresh_token: str) -> tuple[str, str]:
    """Get a new Dropbox access token. Returns (access_token, expiry).

    A sign-in made with PKCE, as the Manager's are, has no client secret.
    One made with a secret can't be refreshed without it.
    """
    return _refresh(DROPBOX_TOKEN_URL, client_id, client_secret, refresh_token)


def _swap_code(url, client_id, client_secret, code, code_verifier, redirect_uri) -> dict:
    """Swap the code that a provider gave a signed-in person's browser for tokens (RFC 7636)."""
    form = {
        "grant_type": "authorization_code", "client_id": client_id, "code": code,
        "code_verifier": code_verifier, "redirect_uri": redirect_uri,
    }
    if client_secret:
        form["client_secret"] = client_secret
    body = _ask_for_tokens(url, form)
    if not body.get("refresh_token"):
        raise CloudSignInUnavailableExn("malformed reply")
    return body


def _credentials(body: dict, account_id: str) -> dict:
    return {
        "access_token": body["access_token"], "token_expiry": body["expiry"],
        "refresh_token": body["refresh_token"], "account_id": account_id,
    }


def finish_dropbox_sign_in(client_id, client_secret, code, code_verifier, redirect_uri) -> dict:
    """This device's credentials for the Dropbox that the person signed in to."""
    body = _swap_code(DROPBOX_TOKEN_URL, client_id, client_secret, code, code_verifier, redirect_uri)
    if not body.get("account_id"):
        raise CloudSignInUnavailableExn("malformed reply")
    return _credentials(body, body["account_id"])


def finish_google_sign_in(client_id, client_secret, code, code_verifier, redirect_uri) -> dict:
    """This device's credentials for the Google Drive that the person signed in to."""
    body = _swap_code(GOOGLE_TOKEN_URL, client_id, client_secret, code, code_verifier, redirect_uri)
    if DRIVE_SCOPE not in str(body.get("scope")).split():
        raise CloudSignInRequiredExn("the person didn't allow access to Drive")
    return _credentials(body, gdrive.account_id(body["access_token"]))
