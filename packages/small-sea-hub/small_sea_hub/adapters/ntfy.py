import json

import httpx

from small_sea_hub.waiting import send

# ntfy sends a keepalive every 45 seconds by default, so a longer silence means
# the connection is dead, as after a laptop sleeps.
SILENCE_LIMIT = 100  # seconds


class SmallSeaNtfyAdapter:
    """Adapter for publishing and subscribing to notifications via an ntfy server."""

    def __init__(self, base_url, topic):
        self.base_url = base_url.rstrip("/")
        self.topic = topic

    def publish(self, message, title=None):
        """POST JSON to {base_url}/{topic}. Returns (ok, message_id, error_msg)."""
        url = f"{self.base_url}/{self.topic}"
        headers = {}
        if title:
            headers["Title"] = title
        try:
            resp = send("POST", url, content=message, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            return (True, data.get("id"), None)
        except Exception as e:
            return (False, None, str(e))

    async def subscribe(self):
        """Async generator: yield event dicts from the ntfy SSE stream.

        Connects to {base_url}/{topic}/sse and yields ntfy's "open" event, which
        it sends once the subscription is in place, then each "message" event.
        Raises httpx.ReadTimeout if the server falls silent.
        The caller is responsible for reconnect logic.
        """
        url = f"{self.base_url}/{self.topic}/sse"
        async with httpx.AsyncClient(timeout=httpx.Timeout(10, read=SILENCE_LIMIT)) as client:
            async with client.stream("GET", url) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw:
                        continue
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if msg.get("event") in ("open", "message"):
                        yield msg
