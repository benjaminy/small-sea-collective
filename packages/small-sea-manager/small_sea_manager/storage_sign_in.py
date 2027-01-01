"""Signing in to a storage provider with the person's browser (OAuth 2 with PKCE, RFC 7636).

The Manager makes the address that the browser visits, and the provider sends
the browser back to the Manager with a one-time code. The Hub swaps that code
for credentials, since that is internet traffic, and the Manager stores them.

Our app's ID ships with this code and is public. Nothing here is a secret that
protects anyone: the one-time verifier, which never leaves this computer until
the swap, is what stops somebody else from using a stolen code.
"""

import base64
import hashlib
import os
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

#: The public ID of Small Sea's Dropbox app.
DROPBOX_APP_KEY = "1r5oscg4exw5z1j"

#: Where Dropbox sends the browser afterward. Dropbox accepts only addresses
#: registered for the app, so this must stay the same as the ones there.
DROPBOX_RETURN_PATH = "/cloud-storage/dropbox/done"

_MINUTES_TO_FINISH = 15


def dropbox_app_key() -> str:
    """The app to sign in with. A developer can use their own through the environment."""
    return os.environ.get("SMALL_SEA_DROPBOX_APP_KEY") or DROPBOX_APP_KEY


@dataclass(frozen=True)
class SignIn:
    """A sign-in that has begun. storage_id is the account it is for, if the Manager already has one."""

    client_id: str
    redirect_uri: str
    storage_id: str | None
    verifier: str = field(default_factory=lambda: secrets.token_urlsafe(48), repr=False)
    began: float = field(default_factory=time.monotonic)

    def address(self, state: str) -> str:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=")
        return "https://www.dropbox.com/oauth2/authorize?" + urlencode({
            "client_id": self.client_id,
            "response_type": "code",
            "redirect_uri": self.redirect_uri,
            "code_challenge": challenge.decode(),
            "code_challenge_method": "S256",
            "token_access_type": "offline",
            "state": state,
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
