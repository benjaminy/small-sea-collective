"""Connect two Hubs using WebRTC, and pass small messages one way.

This is the second way. link.py, with Iroh, is the first. WebRTC can also go
through a relay (TURN), which helps when neither computer can reach the other.

The two sides must swap descriptions before they connect: the host makes one,
and the guest answers with another. A description holds addresses, a password
for this one connection, and the fingerprint of a certificate made for it.
Whoever carries the descriptions must keep them secret and prove who wrote
them. Then only those two computers can connect to each other, and a relay
sees where they are but not what they say (RFC 8827).

Nothing here knows about teams, or whose relay it is.
"""

import asyncio
import json
import socket
import time
from typing import Callable

from aioice import stun
from aiortc import (
    RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription)
from aiortc.exceptions import InvalidStateError
from aiortc.rtcicetransport import parse_stun_turn_uri

from small_sea_live.link import GAVE_UP, MAX_MESSAGE_BYTES, RELAY, Closed, is_tailscale, kind_of

# aiortc's checks took 97 seconds to notice that a relay had cut us off. These are ours.
CHECK_SECONDS = 5
LOST_SECONDS = 20

# aioice waits longer and longer between tries, up to 32 seconds, so that's how
# long it can take after the host has the answer.
CONNECT_SECONDS = 40

# A router or relay forgets an address that nobody uses, and an answer may take
# hours to come. aioice sends nothing until then. RFC 8445 says 15 seconds.
KEEP_SECONDS = 15

MOST_WAYS = 6  # to reach a relay, because each that doesn't answer takes 5 seconds

_NO_MORE_ADDRESSES = "a=end-of-candidates\r\n"

_tasks = set()  # or Python may forget those still running


class Connection:
    """One side of a connection, from before the two have found each other until it closes."""

    def __init__(self, relays: list[dict]):
        """`relays` are like a browser's RTCIceServer: a list of "urls", and to use a relay, "username" and "credential"."""
        # None would mean Google's server.
        self._peer = RTCPeerConnection(RTCConfiguration(iceServers=[RTCIceServer(**r) for r in relays]))
        # Both sides know that there are two channels, so neither has to announce them.
        self._control = self._peer.createDataChannel("control", negotiated=True, id=0)
        self._messages = self._peer.createDataChannel(
            "messages", negotiated=True, id=1, ordered=False, maxRetransmits=0)
        self._open, self._closed, self._let_in = asyncio.Event(), asyncio.Event(), asyncio.Event()
        self._code, self._seconds_left, self._last_heard = None, None, time.monotonic()
        self._arrived = asyncio.Queue()
        self._closing = None
        self._control.on("open", self._open.set)
        self._control.on("message", self._heard)
        self._messages.on("message", self._message)
        self._peer.on("connectionstatechange", self._state_changed)

    @property
    def description(self) -> str:
        return self._peer.localDescription.sdp

    @property
    def has_relay(self) -> bool:
        """Did a relay give us an address?"""
        return " typ relay" in self.description

    @property
    def knows_public_address(self) -> bool:
        """Did a server tell us how we look from the internet? It could be wrong for everyone but that server."""
        return " typ srflx" in self.description

    def _state_changed(self):
        if self._peer.connectionState in ("failed", "closed"):
            self._end(None)

    def _message(self, message):
        self._last_heard = time.monotonic()
        # The other side is a teammate's computer, but it may be broken.
        if isinstance(message, bytes) and len(message) <= MAX_MESSAGE_BYTES:
            self._arrived.put_nowait(message)

    def _heard(self, message):
        self._last_heard = time.monotonic()
        try:
            said = json.loads(message)
            if "closed" in said:
                code = int(said["closed"])
                self._end(None if code == GAVE_UP else code)
            elif "seconds_left" in said:
                self._seconds_left = float(said["seconds_left"])
                self._let_in.set()
        except (TypeError, ValueError):
            self._end(None)

    def _say(self, **what) -> bool:
        try:
            self._control.send(json.dumps(what))
            return True
        except InvalidStateError:
            return False

    def _end(self, code):
        if not self._closed.is_set():
            self._code = code
            self._closed.set()
            self._arrived.put_nowait(None)
            self._start(self._peer.close())

    def _start(self, work):
        task = asyncio.ensure_future(work)
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
        return task

    async def _keep_checking(self):
        """Notice when we've lost each other. An app may be quiet for as long as it likes."""
        while not self._closed.is_set():
            self._say()
            await asyncio.sleep(CHECK_SECONDS)
            if time.monotonic() - self._last_heard > LOST_SECONDS:
                self._end(None)

    async def _keep_addresses(self):
        """Until we connect, send something from each address that a server gave us."""
        ice = self._peer.sctp.transport.transport._connection  # aiortc has no public way to do this
        nothing = bytes(stun.Message(message_method=stun.Method.BINDING, message_class=stun.Class.INDICATION))
        while not self._open.is_set() and not self._closed.is_set():
            helper = None
            if ice.stun_server:
                try:
                    found = await asyncio.get_running_loop().getaddrinfo(
                        *ice.stun_server, family=socket.AF_INET, type=socket.SOCK_DGRAM)
                    helper = found[0][4]
                except OSError:
                    pass  # we may be between networks
            for protocol in list(ice._protocols):
                if protocol.local_candidate.type == "relay":
                    to_relay = protocol.transport._TurnTransport__inner_protocol
                    if not to_relay.transport.is_closing():
                        to_relay._send(nothing)
                elif helper and "." in protocol.local_candidate.host and not protocol.transport.is_closing():
                    protocol.transport.sendto(nothing, helper)
            await asyncio.sleep(KEEP_SECONDS)

    async def _until(self, event: asyncio.Event):
        """Wait for this, or raise Closed if the connection closes first."""
        waiting = [asyncio.ensure_future(e.wait()) for e in (event, self._closed)]
        try:
            await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in waiting:
                task.cancel()
        if self._closed.is_set():
            raise Closed(self._code)


# Once connected. These match link.py's.


def send(connection: Connection, message: bytes) -> bool:
    """Send without waiting. It may be lost or overtaken. Return False if the connection has closed."""
    if len(message) > MAX_MESSAGE_BYTES:
        raise ValueError(f"A live message can be at most {MAX_MESSAGE_BYTES} bytes, not {len(message)}")
    if connection._closing or connection._closed.is_set():
        return False
    try:
        connection._messages.send(message)
        return True
    except InvalidStateError:
        return False


async def receive(connection: Connection) -> bytes:
    """Wait for the next message. Raises Closed when there won't be one."""
    message = None if connection._closed.is_set() else await connection._arrived.get()
    if message is None:
        raise Closed(connection._code)
    return message


async def wait_closed(connection: Connection) -> int | None:
    """Wait for the connection to end, and return the other side's code, or None if it was lost."""
    await connection._closed.wait()
    return connection._code


def close(connection: Connection, code: int) -> None:
    """Start telling the other side why, if we can still reach it, and let go. Only the first call counts."""
    if connection._closing is None:
        connection._closing = connection._start(_close(connection, code))


async def _close(connection, code):
    if not connection._closed.is_set() and connection._say(closed=code):
        try:
            async with asyncio.timeout(1):
                await connection._closed.wait()  # it closes as soon as it hears
        except TimeoutError:
            pass
    connection._end(None)
    await connection._peer.close()


async def finished(connection: Connection) -> None:
    """After `close`, wait until the other side has been told, or can't be."""
    await asyncio.shield(connection._closing)


async def watch_routes(connection: Connection, heard: Callable[[str, bool], None], missed) -> None:
    """Until cancelled, say what kind of path messages go over. None of these reports is ever missed."""
    while True:
        # aiortc has no public way to ask.
        pair = connection._peer.sctp.transport.transport._connection._nominated.get(1)
        if pair is not None:
            here, there = pair.local_candidate, pair.remote_candidate
            relayed = "relay" in (here.type, there.type)
            heard(RELAY if relayed else kind_of(f"{there.host}:{there.port}"), True)
        await asyncio.sleep(CHECK_SECONDS)


def without_tailscale(description: str) -> str:
    """Leave Tailscale's addresses out of a description."""
    def keep(line):
        words = line.split()
        if not line.startswith("a=candidate:") or len(words) < 6:
            return True
        try:
            return not is_tailscale(f"{words[4]}:{words[5]}")
        except ValueError:
            return True  # a name

    return "".join(line for line in description.splitlines(keepends=True) if keep(line))


def is_lookup(url: str) -> bool:
    """Is this a server that only tells us our public address (STUN), and doesn't pass messages on?"""
    return url.startswith("stun:") and _readable(url)


def _readable(url: str) -> bool:
    try:
        parse_stun_turn_uri(url)
        return True
    except ValueError:
        return False


async def _describe(relays, describe) -> Connection:
    """Make our description, trying each relay address in turn until one works.

    A network may block some of them. aiortc looks at only the first of each kind.
    We skip any that it can't read, because some may be from a teammate.
    """
    each = [{**r, "urls": [url]} for r in relays for url in r["urls"] if _readable(url)]
    helpers = [r for r in each if "username" not in r]
    ways = [r for r in each if "username" in r][:MOST_WAYS]
    for i, way in enumerate(ways or [None]):
        connection = Connection(helpers + ([way] if way else []))
        try:
            await describe(connection._peer)
        except BaseException:
            close(connection, GAVE_UP)
            raise
        if way is None or i == len(ways) - 1 or connection.has_relay:
            connection._start(connection._keep_addresses())
            return connection
        close(connection, GAVE_UP)


# The host's side


async def invite(relays: list[dict]) -> Connection:
    """Make the first description. Only one computer can answer it. Networks that block UDP can add 5 seconds or more."""
    async def describe(peer):
        await peer.setLocalDescription(await peer.createOffer())

    return await _describe(relays, describe)


async def let_in(connection: Connection, answer: str, admit: Callable[[], int | None],
                 seconds_left: Callable[[], float]) -> bool:
    """Connect to the guest that wrote this answer, or refuse it and return False.

    `admit` returns None to let it in, or the code to close with. We call it once
    the guest has proved that the answer is its own.

    Raises Closed if we can't connect.
    """
    try:
        async with asyncio.timeout(CONNECT_SECONDS):
            await connection._peer.setRemoteDescription(RTCSessionDescription(answer, "answer"))
            await connection._until(connection._open)
    except (TimeoutError, ValueError, InvalidStateError) as exn:
        close(connection, GAVE_UP)
        raise Closed(None) from exn
    except BaseException:
        close(connection, GAVE_UP)
        raise
    code = admit()
    if code is not None:
        close(connection, code)
        return False
    connection._say(seconds_left=max(0, seconds_left()))
    connection._last_heard = time.monotonic()
    connection._start(connection._keep_checking())
    return True


# The guest's side


async def answer(invitation: str, relays: list[dict]) -> Connection:
    """Answer the host's description with our own, and start trying to connect.

    Raises ValueError if we can't understand the invitation.
    """
    # The host may not get our answer for a minute. aioice gives up sooner,
    # unless it thinks that the host may still send more addresses.
    offer = RTCSessionDescription(invitation.replace(_NO_MORE_ADDRESSES, ""), "offer")

    async def describe(peer):
        await peer.setRemoteDescription(offer)
        await peer.setLocalDescription(await peer.createAnswer())

    return await _describe(relays, describe)


async def wait_to_be_let_in(connection: Connection) -> float:
    """Wait until the host lets us in, and return the seconds left as its clock has it.

    Raises Closed if it won't, or if the connection fails. It may never happen, so the caller sets a limit.
    """
    await connection._until(connection._let_in)
    connection._last_heard = time.monotonic()
    connection._start(connection._keep_checking())
    return connection._seconds_left
