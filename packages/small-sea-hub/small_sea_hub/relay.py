"""A relay that this person brings to live sessions: Cloudflare's, or one they run.

A relay (TURN) passes messages between two computers that can't reach each
other. It asks for a password. The key that makes passwords stays here, and a
teammate only ever gets a password, which expires.

For now the key comes from a file outside the repository, which holds one of
these. A real one belongs in the Manager.

    [cloudflare_turn]
    key_id = "..."     # the Turn Token ID
    api_token = "..."

    [turn]             # such as coturn, with --use-auth-secret
    urls = ["stun:relay.example:3478", "turn:relay.example:3478?transport=udp"]
    secret = "..."
"""

import base64
import hashlib
import hmac
import time
import tomllib
from pathlib import Path

import httpx
from small_sea_live.webrtc import is_lookup

# Cloudflare allows no more. A longer session gets a new password when it's cut off and reconnects.
MOST_SECONDS = 48 * 60 * 60

# Of the ways that Cloudflare lists to reach its relay, these, in this order.
# UDP is best, and a strict network is likeliest to allow the other two.
_CLOUDFLARE_PORTS = [("turn:", ":3478?transport=udp"), ("turns:", ":443?transport=tcp"), ("turn:", ":80?transport=tcp")]


def configured(path: str, logger) -> "Relay | None":
    """The relay that this file describes. Without a usable one, say so and carry on, because everything else works."""
    try:
        return Relay(path) if path else None
    except (OSError, ValueError) as exn:
        logger.warning("Live sessions won't use a relay, because its file can't be used: %s", exn)
        return None


def configured_lookup(url: str, logger) -> list[dict]:
    """The server that tells us our public address, in the form that small_sea_live.webrtc takes. Empty if there's none."""
    if url and not is_lookup(url):
        logger.warning("Live sessions won't look up our public address, because this isn't a STUN server's URL: %s", url)
        return []
    return [{"urls": [url]}] if url else []


class Relay:
    def __init__(self, path: str):
        """Raises ValueError or OSError if the file doesn't hold what we need."""
        found = {k: v for k, v in tomllib.loads(Path(path).expanduser().read_text()).items()
                 if k in ("cloudflare_turn", "turn")}
        if len(found) != 1:
            raise ValueError("The file for a relay needs either [cloudflare_turn] or [turn]")
        ((kind, self._key),) = found.items()
        if not isinstance(self._key, dict):
            raise ValueError(f"{kind} in the file for a relay isn't a section")
        needs = ("key_id", "api_token") if kind == "cloudflare_turn" else ("urls", "secret")
        if missing := [name for name in needs if not self._key.get(name)]:
            raise ValueError(f"[{kind}] in the file for a relay needs {' and '.join(missing)}")
        if kind == "turn" and not isinstance(self._key["urls"], list):
            raise ValueError("[turn] in the file for a relay needs a list of urls")
        self._make = self._cloudflare if kind == "cloudflare_turn" else self._own

    async def with_password(self, seconds: int) -> list[dict]:
        """How to use the relay for this long, in the form that small_sea_live.webrtc takes."""
        return await self._make(min(seconds, MOST_SECONDS))

    async def _cloudflare(self, seconds):
        async with httpx.AsyncClient(timeout=10) as http:
            response = await http.post(
                f"https://rtc.live.cloudflare.com/v1/turn/keys/{self._key['key_id']}/credentials/generate-ice-servers",
                headers={"Authorization": f"Bearer {self._key['api_token']}"}, json={"ttl": seconds})
        response.raise_for_status()
        servers = []
        for server in response.json()["iceServers"]:
            if "username" in server:
                server["urls"] = [url for start, end in _CLOUDFLARE_PORTS
                                  for url in server["urls"] if url.startswith(start) and url.endswith(end)]
            servers.append({k: server[k] for k in ("urls", "username", "credential") if k in server})
        return servers

    async def _own(self, seconds):
        """The relay shares our secret, so it can check this password without having heard of it."""
        username = f"{int(time.time()) + seconds}:live"
        password = base64.b64encode(
            hmac.digest(self._key["secret"].encode(), username.encode(), hashlib.sha1)).decode()
        stun = [url for url in self._key["urls"] if url.startswith("stun")]
        turn = [url for url in self._key["urls"] if url not in stun]
        return ([{"urls": stun}] if stun else []) + [{"urls": turn, "username": username, "credential": password}]
