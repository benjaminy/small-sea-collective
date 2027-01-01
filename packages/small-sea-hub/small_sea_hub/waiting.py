"""Let the Hub answer other requests while one waits for a slow service.

The code that talks to storage is ordinary blocking code, and some of it runs
in worker threads. A request handler runs it with without_blocking, which
pauses it at each send until the reply comes, and lets other handlers run
meanwhile. There is no thread. SQLAlchemy does the same to offer one library
to blocking and async programs, and these are its functions.

So each send is a place where anything else in the Hub may change. Code that
uses send must not hold a database transaction open across it, or trust what
it looked up before.
"""

import httpx
from sqlalchemy.util.concurrency import await_only, greenlet_spawn, in_greenlet

without_blocking = greenlet_spawn


def send(method: str, url: str, **kwargs) -> httpx.Response:
    """httpx.request, except that inside without_blocking others run while it waits."""
    if in_greenlet():
        return await_only(_send(method, url, **kwargs))
    return httpx.request(method, url, **kwargs)


async def _send(method, url, **kwargs):
    async with httpx.AsyncClient() as client:
        return await client.request(method, url, **kwargs)
