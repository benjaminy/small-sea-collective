"""Signing in to a storage provider with the person's browser (OAuth 2 with PKCE, RFC 7636).

The Manager makes the address that the browser visits, and the provider sends
the browser back to the Manager with a one-time code. The Hub swaps that code
for credentials, since that is internet traffic, and the Manager stores them.

Our Dropbox app's ID ships with this code and is public. The one-time verifier,
which never leaves this computer until the swap, is what stops somebody else
from using a stolen code. Google also wants a client secret, and says itself
that a desktop program can't keep one, but its rules forbid putting one in a
public repository. So Google Drive needs the ID and secret in PROVIDERS_FILE.
"""

import base64
import hashlib
import logging
import os
import pathlib
import secrets
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlencode

#: The public ID of Small Sea's Dropbox app.
DROPBOX_APP_KEY = "1r5oscg4exw5z1j"

#: A developer's own accounts and apps, outside the repository. Its [gdrive]
#: section holds our Google app's client_id and client_secret.
PROVIDERS_FILE = pathlib.Path.home() / ".config" / "small-sea" / "providers.toml"

_MINUTES_TO_FINISH = 15

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class App:
    """Small Sea, as one provider knows it."""

    client_id: str
    client_secret: str | None = field(default=None, repr=False)


def _dropbox_app() -> App | None:
    """A developer can use their own through the environment."""
    client_id = os.environ.get("SMALL_SEA_DROPBOX_APP_KEY") or DROPBOX_APP_KEY
    return App(client_id) if client_id else None


def _google_app() -> App | None:
    """None unless both values are there, so that a mistake in the file costs only Google Drive."""
    try:
        section = tomllib.loads(PROVIDERS_FILE.read_text()).get("gdrive")
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exn:
        _LOG.warning("Couldn't read %s: %s", PROVIDERS_FILE, type(exn).__name__)
        return None
    if section is None:
        return None
    values = [section.get(name) for name in ("client_id", "client_secret")] if isinstance(section, dict) else []
    if not values or not all(isinstance(value, str) and value.strip() for value in values):
        _LOG.warning("[gdrive] in %s needs a client_id and a client_secret, both text", PROVIDERS_FILE)
        return None
    return App(*(value.strip() for value in values))


@dataclass(frozen=True)
class Provider:
    """What differs between the providers that a person can sign in to."""

    protocol: str
    name: str
    url: str  # for the account's row
    app: Callable[[], App | None]
    sign_in_page: str
    asks: dict  # what its sign-in page needs beyond the standard parameters
    about: str  # for the person, before they sign in
    use_another: str  # how to sign in to a different account

    @property
    def return_path(self) -> str:
        """Where the provider sends the browser afterward.

        Dropbox accepts only addresses registered for the app, so this must
        stay the same as the ones there. Google accepts any on this computer.
        """
        return f"/cloud-storage/{self.protocol}/done"


PROVIDERS = {p.protocol: p for p in (
    Provider(
        "dropbox", "Dropbox", "https://api.dropboxapi.com", _dropbox_app,
        "https://www.dropbox.com/oauth2/authorize", {"token_access_type": "offline"},
        "Small Sea can use only its own folder there. "
        "Dropbox is slow for this: sending one change usually takes 20 to 30 seconds, and sometimes a minute.",
        "Sign out at dropbox.com, then try again."),
    Provider(
        "gdrive", "Google Drive", "https://www.googleapis.com/drive/v3", _google_app,
        "https://accounts.google.com/o/oauth2/v2/auth",
        # Without "consent", Google may leave out the refresh token after the first time.
        {"scope": "https://www.googleapis.com/auth/drive.file", "access_type": "offline",
         "prompt": "select_account consent"},
        "Small Sea can use only the files that it makes there. "
        "Google Drive is slow for this: sending one change usually takes 20 to 30 seconds, and sometimes a minute.",
        "Try again, and choose the other account on Google's page."),
)}


@dataclass(frozen=True)
class SignIn:
    """A sign-in that has begun. storage_id is the account it is for, if the Manager already has one."""

    provider: Provider
    app: App
    redirect_uri: str
    storage_id: str | None
    verifier: str = field(default_factory=lambda: secrets.token_urlsafe(48), repr=False)
    began: float = field(default_factory=time.monotonic)

    def address(self, state: str) -> str:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=")
        return self.provider.sign_in_page + "?" + urlencode({
            "client_id": self.app.client_id,
            "response_type": "code",
            "redirect_uri": self.redirect_uri,
            "code_challenge": challenge.decode(),
            "code_challenge_method": "S256",
            "state": state,
            **self.provider.asks,
        })


class SignIns:
    """Sign-ins waiting for the browser to come back. Only in memory: after a restart, the person begins again."""

    def __init__(self):
        self._waiting: dict[str, SignIn] = {}

    def begin(self, sign_in: SignIn) -> str:
        """Returns the address to send the browser to."""
        state = secrets.token_urlsafe(32)
        self._waiting[state] = sign_in
        return sign_in.address(state)

    def take(self, state: str) -> SignIn:
        """The sign-in that the browser came back from, once. Raises ValueError if this Manager didn't begin it lately."""
        sign_in = self._waiting.pop(state, None)
        if sign_in is None or time.monotonic() - sign_in.began > _MINUTES_TO_FINISH * 60:
            raise ValueError("That sign-in is too old, or didn't start here. Start it again.")
        return sign_in
