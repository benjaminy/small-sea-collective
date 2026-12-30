"""Connect two Hubs directly, using Iroh, and pass small messages one way.

Iroh does the cryptography: it dials a computer by its Ed25519 public key over
QUIC, whose TLS 1.3 handshake proves who holds that key and makes fresh keys
for each connection. We add one exchange. The computer that dials says which
session it came for. The other either lets it in and says how much time is
left, or closes the connection.

Nothing here knows about teams. The caller decides whom to let in.
"""

import asyncio
import ipaddress
import re
from typing import Callable

import iroh
from iroh import iroh_ffi

ALPN = b"small-sea-live/1"
SESSION_ID_BYTES = 32
MAX_MESSAGE_BYTES = 1000  # Iroh fitted 1162 on loopback
HANDSHAKE_SECONDS = 10

# What one side can tell the other by closing. A stranger learns only REFUSED.
STOPPED, TIME_RAN_OUT, REFUSED, ANSWERED_ELSEWHERE = 1, 2, 3, 4


class Closed(Exception):
    """The other side closed the connection with this code, or None if it was simply lost."""

    def __init__(self, code: int | None):
        super().__init__(f"closed with code {code}")
        self.code = code


# Tailscale gives each computer an address in both.
_TAILSCALE = [ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48")]
TAILSCALE = "Tailscale, or an internet provider's shared addresses"


class _BindTo(iroh.Preset):
    """Listen at exactly these addresses. With only an IPv4 one, Iroh also opens a port on every IPv6 address."""

    def __init__(self, addresses):
        self.addresses = addresses

    def apply(self, builder):
        builder.apply_minimal()  # nothing that contacts Iroh's makers
        for address in self.addresses:
            builder.bind_addr(address)


async def open_endpoint(private_key: bytes, bind_to: list[str]) -> iroh.Endpoint:
    return await iroh.Endpoint.bind(iroh.EndpointOptions(
        preset=_BindTo(bind_to), secret_key=private_key, alpns=[ALPN],
        relay_mode=iroh.RelayMode.disabled()))


def addresses_of(endpoint: iroh.Endpoint, tailscale: bool = True) -> list[str]:
    """Where this computer can be reached, with or without its Tailscale addresses."""
    return [a for a in endpoint.addr().direct_addresses() if tailscale or not is_tailscale(a)]


class _OnChange(iroh.AddrChangeCallback):
    def __init__(self, changed):
        self.changed = changed

    async def on_change(self, addr):
        self.changed.set()


async def new_addresses(endpoint: iroh.Endpoint, known: list[str], tailscale: bool = True) -> list[str]:
    """Wait until this computer can be reached at other addresses than these, as when it changes networks."""
    changed = asyncio.Event()
    # Iroh calls back from its own thread, and has to be told which event loop is ours.
    iroh_ffi.uniffi_set_default_event_loop(asyncio.get_running_loop())
    watch = endpoint.watch_addr(_OnChange(changed))
    try:
        while True:
            addresses = addresses_of(endpoint, tailscale)
            if addresses and set(addresses) != set(known):
                return addresses
            await changed.wait()
            changed.clear()
    finally:
        await asyncio.shield(watch.stop())  # finishes even if we're being cancelled


class _OnPath(iroh.PathEventCallback):
    def __init__(self, loop, heard, missed):
        self.loop, self.heard, self.missed = loop, heard, missed

    async def on_event(self, event):
        if event.is_lagged():
            self.loop.call_soon_threadsafe(self.missed, event.missed)
        if event.is_opened() or event.is_selected():
            self.loop.call_soon_threadsafe(self.heard, _kind(event.remote_addr), event.is_selected())


async def watch_routes(connection: iroh.Connection, heard: Callable[[str, bool], None],
                       missed: Callable[[int], None]) -> None:
    """Until cancelled, say what kind of path each one is as it opens, and whether messages now go over it.

    The same one may be reported twice. If Iroh drops some of its reports, `missed` hears how many.
    A path that opened and closed before we were called is never reported.
    """
    loop = asyncio.get_running_loop()
    iroh_ffi.uniffi_set_default_event_loop(loop)
    watch = connection.watch_path_events(_OnPath(loop, heard, missed))
    try:
        for path in connection.paths():  # those that opened before we were listening
            heard(_kind(path.remote_addr), path.is_selected)
        await asyncio.Event().wait()
    finally:
        await asyncio.shield(watch.stop())


def _ip(address: str):
    ip = ipaddress.ip_address(address.rsplit(":", 1)[0].strip("[]").split("%")[0])
    return getattr(ip, "ipv4_mapped", None) or ip


def is_tailscale(address: str) -> bool:
    """It may also be an internet provider's, which uses the same IPv4 range."""
    return any(_ip(address) in network for network in _TAILSCALE)


def _kind(address: str) -> str:
    try:
        ip = _ip(address)
    except ValueError:
        return "a relay"  # it has a URL instead
    if ip.is_loopback:
        return "this computer"
    if is_tailscale(address):
        return TAILSCALE
    return "the local network" if ip.is_private or ip.is_link_local else "the internet"


def close(connection: iroh.Connection, code: int) -> None:
    connection.close(code, b"")


def _why_closed(connection) -> Closed:
    # Iroh gives the code only inside text: "closed by peer: 3", or "closed by peer: why (code 3)".
    match = re.search(r"^closed by peer: (?:.*\(code )?(\d+)\)?$", connection.close_reason() or "", re.DOTALL)
    return Closed(int(match[1]) if match else None)


async def let_in(
    incoming: iroh.Incoming, admit: Callable[[bytes, bytes], int | None], seconds_left: Callable[[], float]
) -> iroh.Connection | None:
    """Finish one incoming connection, or refuse it and return None.

    `admit` gets the caller's public key, which the handshake has proved, and
    the session that it asked for. It returns None to let the caller in, or the
    code to close with.
    """
    connection = None
    try:
        async with asyncio.timeout(HANDSHAKE_SECONDS):
            connection = await (await incoming.accept()).connect()
            stream = await connection.accept_bi()
            session_id = await stream.recv().read_to_end(SESSION_ID_BYTES)
            code = admit(connection.remote_id().to_bytes(), session_id)
            if code is not None:
                close(connection, code)
                return None
            milliseconds = max(0, int(seconds_left() * 1000))
            await stream.send().write_all(milliseconds.to_bytes(8, "big"))
            await stream.send().finish()
            return connection
    except (iroh.IrohError, TimeoutError):
        if connection is not None:
            close(connection, REFUSED)
        return None


async def dial(
    endpoint: iroh.Endpoint, public_key: bytes, addresses: list[str], session_id: bytes
) -> tuple[iroh.Connection, float]:
    """Connect to the computer that holds this key, and return the seconds left as its clock has it.

    Raises Closed if it can't be reached or won't let us in.
    """
    connection = None
    try:
        async with asyncio.timeout(HANDSHAKE_SECONDS):
            target = iroh.EndpointAddr(iroh.EndpointId.from_bytes(public_key), None, addresses)
            connection = await endpoint.connect(target, ALPN)
            stream = await connection.open_bi()
            await stream.send().write_all(session_id)
            await stream.send().finish()
            left = await stream.recv().read_exact(8)
            return connection, int.from_bytes(left, "big") / 1000
    except (iroh.IrohError, TimeoutError) as exn:
        if connection is None:
            raise Closed(None) from exn
        why = _why_closed(connection)
        close(connection, STOPPED)
        raise why from exn


def send(connection: iroh.Connection, message: bytes) -> bool:
    """Send without waiting. It may be lost or overtaken. Return False if the connection has closed."""
    if len(message) > MAX_MESSAGE_BYTES:
        raise ValueError(f"A live message can be at most {MAX_MESSAGE_BYTES} bytes, not {len(message)}")
    try:
        connection.send_datagram(message)
        return True
    except iroh.IrohError:
        return False


async def receive(connection: iroh.Connection) -> bytes:
    """Wait for the next message. Raises Closed when there won't be one."""
    try:
        return await connection.read_datagram()
    except iroh.IrohError as exn:
        raise _why_closed(connection) from exn


async def wait_closed(connection: iroh.Connection) -> int | None:
    """Wait for the connection to end, and return the other side's code, or None if it was lost."""
    await connection.closed()
    return _why_closed(connection).code
