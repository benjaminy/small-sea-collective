"""What the fake providers share: a person's browser signing in, and the service that gives out tokens (OAuth 2)."""

import base64
import hashlib
import itertools
from urllib.parse import parse_qsl, urlsplit

import httpx


class FakeSignIn:
    """A provider that knows one app. Subclasses say what each provider asks for and returns."""

    account_id = None  # whoever is signed in to the browser
    client_secret = None  # what this app must send, if anything
    expires_in = 14400

    def __init__(self):
        self.ids = itertools.count(1)
        self.sign_ins = {}  # refresh token -> account ID
        self.token_requests = []
        self.tokens_down = False

    def check_asked(self, asked):
        raise NotImplementedError

    def signed_in(self):
        """What the reply to a sign-in has beyond the tokens."""
        raise NotImplementedError

    def approve(self, address):
        """What the person's browser does with the Manager's address: sign in, allow, come back with a code."""
        asked = dict(parse_qsl(urlsplit(address).query))
        assert asked["response_type"] == "code" and asked["code_challenge_method"] == "S256"
        assert "client_secret" not in asked
        self.check_asked(asked)
        self.asked = asked
        self.code = f"code{next(self.ids)}"
        return asked["redirect_uri"], {"code": self.code, "state": asked["state"]}

    def token(self, request):
        """Dropbox's answers are as its real token service gave them on January 1, 2027."""
        form = dict(parse_qsl(request.content.decode()))
        self.token_requests.append(form)

        def refuse(error):
            return httpx.Response(400, json={"error": error, "error_description": "no"})

        if self.tokens_down:
            return httpx.Response(503, text="try later")
        if form.get("client_secret") != self.client_secret:
            return refuse("invalid_client")
        reply = {"access_token": f"access{next(self.ids)}", "token_type": "bearer", "expires_in": self.expires_in}
        if form["grant_type"] == "refresh_token":
            return httpx.Response(200, json=reply) if form["refresh_token"] in self.sign_ins else refuse("invalid_grant")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=")
        if form["code"] != self.code or any(
            form[name] != self.asked[name] for name in ("client_id", "redirect_uri")
        ) or challenge.decode() != self.asked["code_challenge"]:
            return refuse("invalid_grant")
        self.code = None
        refresh = f"refresh{next(self.ids)}"
        self.sign_ins[refresh] = self.account_id
        return httpx.Response(200, json={**reply, "refresh_token": refresh, **self.signed_in()})
