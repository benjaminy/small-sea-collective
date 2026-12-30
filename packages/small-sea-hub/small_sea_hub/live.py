"""Live sessions: one app's bytes, from one person to one teammate's computer, until an end time.

The sender's Hub leaves a sealed offer in storage and listens. One of the
teammate's computers connects straight to it. Each Hub looks the other up in
its own view of the team, by the key that the connection proved.

A session lasts as long as the app holds its WebSocket open, so an app that
stops or crashes ends it. If the connection is lost, the computer that answered
keeps dialing until the end time. Offers and messages stay in memory.
"""

import secrets
import time
from dataclasses import dataclass, field, replace

import anyio
from small_sea_hub.backend import SmallSeaSessionNotFoundExn
from small_sea_live import link
from small_sea_manager import live_offers
from small_sea_manager.live_offers import Offer
from small_sea_manager.provisioning import get_current_team_device_key

CHECK_SECONDS = 5  # an ordinary timer may stop while a computer sleeps, so look at the clock this often

THIS_COMPUTER, ANY_NETWORK = ["127.0.0.1:0", "[::1]:0"], ["0.0.0.0:0", "[::]:0"]

RETRY_SECONDS = 1  # between attempts to reconnect; each attempt also waits for an answer

# What the other side's code means here. A lost connection has none.
_ENDED_BY_CODE = {link.STOPPED: "stopped_there", link.TIME_RAN_OUT: "time_ran_out",
                  link.ANSWERED_ELSEWHERE: "answered_elsewhere", link.REFUSED: "refused"}


def _not_shared(some: list[Offer], others: list[Offer]) -> list[Offer]:
    """The offers that are in one list and not the other."""
    return [o for o in some if o not in others] + [o for o in others if o not in some]


class LiveRefused(Exception):
    """The session couldn't start. The text is the reason that the app gets."""


@dataclass(eq=False)
class LiveSession:
    offer: Offer
    outgoing: bool
    ss_session: object
    session_hex: str
    ends_at: float  # by this computer's clock
    state: str = "connecting"
    ended_because: str | None = None
    connection: object = None
    peer_key: bytes | None = None
    team_facts: object = None
    changed: anyio.Event = field(default_factory=anyio.Event)
    ended: anyio.Event = field(default_factory=anyio.Event)

    @property
    def teammate_id(self) -> bytes:
        return bytes.fromhex(self.offer.to_teammate_id if self.outgoing else self.offer.from_teammate_id)

    def set_state(self, state):
        self.state = state
        self.changed.set()
        self.changed = anyio.Event()

    def end(self, because: str):
        if self.ended_because is None:
            self.ended_because = because
            self.set_state("ended")
            self.ended.set()


class LiveSessions:
    def __init__(self, backend, wake_berth, on_network=False, tailscale=True):
        self.backend = backend
        self.wake_berth = wake_berth  # called with a berth ID whose list of sessions changed
        self.now = time.time
        self.bind_to = ANY_NETWORK if on_network else THIS_COMPUTER
        self.tailscale = tailscale  # may live sessions use its addresses?
        self.open: list[LiveSession] = []
        self.offers: dict[tuple, list[Offer]] = {}  # (participant, team ID, sender's device key) → offers
        self.finished: set[str] = set()  # incoming offers that this computer already used
        self._writing: dict[tuple, anyio.Lock] = {}
        self._to_clear: dict[tuple, LiveSession] = {}  # by participant and team, the last session that ended there
        self._some_to_clear = anyio.Event()

    # What the app sees

    def listing(self, ss_session) -> list[dict]:
        """This berth's open sessions, and offers waiting for an answer."""
        berth, participant = ss_session.berth_id.hex(), ss_session.participant_id
        mine = [s for s in self.open
                if s.offer.berth_id == berth and s.ss_session.participant_id == participant]
        entries = [self.describe(s) for s in mine]
        answered = {s.offer.id for s in mine} | self.finished
        for _sender, offer in self._current_offers(ss_session):
            if offer.id not in answered:
                entries.append({"id": offer.id, "with": offer.from_teammate_id, "direction": "incoming",
                                "state": "offered", "until": offer.until})
        return sorted(entries, key=lambda e: e["id"])

    def describe(self, session) -> dict:
        entry = {"id": session.offer.id, "with": session.teammate_id.hex(),
                 "direction": "outgoing" if session.outgoing else "incoming",
                 "state": session.state, "until": session.offer.until}
        if session.ended_because:
            entry["ended_because"] = session.ended_because
        elif session.outgoing or session.state != "connecting":
            entry["seconds_left"] = max(0, session.ends_at - self.now())
        return entry

    def _current_offers(self, ss_session):
        """Offers to this berth whose sender is still a teammate, with the sender's device key."""
        ours = [(sender, offer) for (participant, team_id, sender), offers in self.offers.items()
                if (participant, team_id) == (ss_session.participant_id, ss_session.team_id)
                for offer in offers if offer.berth_id == ss_session.berth_id.hex()]
        if not ours:
            return []
        devices = self._devices(ss_session)
        return [(sender, offer) for sender, offer in ours
                if sender in devices.get(bytes.fromhex(offer.from_teammate_id), ())]

    # Offers in storage

    def took_in(self, ss_session, sender: bytes, offers: list[Offer]):
        """Replace what we know of one computer's offers with what its file says now."""
        key = (ss_session.participant_id, ss_session.team_id, sender)
        before = self.offers.get(key, [])
        self.offers[key] = offers
        for berth in {o.berth_id for o in _not_shared(before, offers)}:
            self.wake_berth(berth)

    async def _write_offers(self, session: LiveSession):
        """Bring this computer's file of offers up to date. Return those that nobody could be sent."""
        ss = session.ss_session
        team = (ss.participant_id, ss.team_id)
        async with self._writing.setdefault(team, anyio.Lock()):
            offers = [s.offer for s in self.open if s.outgoing and s.ended_because is None
                      and (s.ss_session.participant_id, s.ss_session.team_id) == team]
            path, payload, unsent = live_offers.seal_offers(*self._team(ss), offers)
            ok, _etag, message = await anyio.to_thread.run_sync(
                self.backend.upload_runtime_artifact, session.session_hex, path, payload)
        if not ok:
            self.backend.logger.warning("Could not store our live offers: %s", message)
            raise LiveRefused("offer_not_stored")
        return unsent

    def _clear_later(self, session: LiveSession):
        self._to_clear[session.ss_session.participant_id, session.ss_session.team_id] = session
        self._some_to_clear.set()

    async def clear_ended_offers(self):
        """Take ended sessions' offers out of storage, for as long as the Hub runs.

        Nobody waits for this, because storage may be slow or out of reach.
        """
        try:
            while True:
                await self._some_to_clear.wait()
                self._some_to_clear = anyio.Event()
                while self._to_clear:
                    await self._clear_offers()
                    if self._to_clear:
                        await anyio.sleep(CHECK_SECONDS)
        finally:
            with anyio.CancelScope(shield=True):
                await self._clear_offers()  # one last try as the Hub stops

    async def _clear_offers(self):
        for team, session in list(self._to_clear.items()):
            try:
                await self._write_offers(session)
            except SmallSeaSessionNotFoundExn:
                pass  # the app's session with the Hub is gone, so we can't write for it any more
            except Exception:
                continue
            if self._to_clear.get(team) is session:
                del self._to_clear[team]

    # Checks

    def _team(self, ss_session):
        return self.backend.root_dir, ss_session.participant_id.hex(), ss_session.team_name

    def _devices(self, ss_session):
        return live_offers.trusted_devices(*self._team(ss_session))

    def check(self, session: LiveSession) -> bool:
        """End the session if its time is up, or its offer has gone, or we've stopped recognizing the other side."""
        if self.now() >= session.ends_at:
            session.end("time_ran_out")
        elif not session.outgoing and session.state == "interrupted" and self._latest_offer(session) is None:
            session.end("offer_gone")  # they may have stopped, but we couldn't reach them to be told
        else:
            facts = self.backend.team_facts(session.ss_session)
            if facts != session.team_facts:
                theirs = self._devices(session.ss_session).get(session.teammate_id, ())
                if not theirs or (session.peer_key is not None and session.peer_key not in theirs):
                    session.end("removed")
                session.team_facts = facts
        return session.ended_because is None

    def _latest_offer(self, session) -> Offer | None:
        """The offer that we accepted, as its sender's file has it now. Its addresses may have changed."""
        ss = session.ss_session
        return next((o for o in self.offers.get((ss.participant_id, ss.team_id, session.peer_key), ())
                     if o.id == session.offer.id), None)

    def check_all(self):
        for session in list(self.open):
            self.check(session)

    def _admit(self, session, caller: bytes, session_id: bytes) -> int | None:
        """Decide whether a computer that connected is the one we invited."""
        if not self.check(session) or session_id.hex() != session.offer.id:
            return link.REFUSED
        if caller not in self._devices(session.ss_session).get(session.teammate_id, ()):
            return link.REFUSED
        if session.peer_key not in (None, caller):
            return link.ANSWERED_ELSEWHERE
        session.peer_key = caller  # the same computer may come back
        return None

    # Running a session

    async def offer(self, session_hex, to: str, until: float, attach):
        """Offer a session and run it. `attach(session)` moves bytes and states to and from the app."""
        ss = self.backend._lookup_session(session_hex)
        if ss.team_name == "NoteToSelf":
            raise LiveRefused("not_a_team")
        devices = self._devices(ss)
        _private_key, own_key = get_current_team_device_key(*self._team(ss))
        from_id = next((t for t, keys in devices.items() if own_key in keys), None)
        if from_id is None or bytes.fromhex(to) == from_id or not devices.get(bytes.fromhex(to)):
            raise LiveRefused("not_a_teammate")
        if until <= self.now():
            raise LiveRefused("time_ran_out")
        endpoint = await self._open_endpoint(ss)
        session = LiveSession(
            Offer(id=secrets.token_hex(link.SESSION_ID_BYTES), berth_id=ss.berth_id.hex(),
                  from_teammate_id=from_id.hex(), to_teammate_id=to, until=until,
                  addresses=link.addresses_of(endpoint, self.tailscale)),
            outgoing=True, ss_session=ss, session_hex=session_hex, ends_at=until, state="offered")

        async def network():
            async with anyio.create_task_group() as callers:
                while (incoming := await endpoint.accept_next()) is not None:
                    callers.start_soon(greet, incoming)

        async def greet(incoming):
            connection = await link.let_in(
                incoming, lambda caller, session_id: self._admit(session, caller, session_id),
                lambda: session.ends_at - self.now())
            if connection is None:
                return
            if session.connection is not None:
                link.close(session.connection, link.STOPPED)  # they gave up on it before we did
            session.connection = connection
            self._now(session, "connected")
            code = await link.wait_closed(connection)
            if session.connection is connection:
                if code is None:
                    self._now(session, "interrupted")
                else:
                    session.end(_ENDED_BY_CODE.get(code, "stopped_there"))

        async def announce():
            if session.offer.id in await self._write_offers(session):
                raise LiveRefused("no_computer_to_offer_to")

        async def follow_addresses():
            while True:
                addresses = await link.new_addresses(endpoint, session.offer.addresses, self.tailscale)
                session.offer = replace(session.offer, addresses=addresses)
                while True:
                    try:
                        await self._write_offers(session)
                        break
                    except Exception:  # we may have lost storage along with the old network
                        await anyio.sleep(CHECK_SECONDS)

        try:
            await self._run(session, endpoint, network, attach, announce, follow_addresses)
        finally:
            self._clear_later(session)
        return self.describe(session)

    async def accept(self, session_hex, offer_id: str, attach):
        """Answer an offer and run the session."""
        ss = self.backend._lookup_session(session_hex)
        found = [(sender, offer) for sender, offer in self._current_offers(ss)
                 if offer.id == offer_id and offer.id not in self.finished]
        if not found or any(s.offer.id == offer_id and s.ss_session.participant_id == ss.participant_id
                            for s in self.open):
            raise LiveRefused("no_such_offer")
        sender, offer = found[0]
        endpoint = await self._open_endpoint(ss)
        # The offer's end time is by the sender's clock, which may not agree with
        # ours. We learn how much time is left when we connect.
        session = LiveSession(offer, outgoing=False, ss_session=ss, session_hex=session_hex,
                              ends_at=float("inf"), peer_key=sender)
        queue_in, queue_out = anyio.create_memory_object_stream(0)

        async def network():
            while True:
                latest = self._latest_offer(session) or offer
                addresses = [a for a in latest.addresses if self.tailscale or not link.is_tailscale(a)]
                try:
                    session.connection, left = await link.dial(
                        endpoint, sender, addresses, bytes.fromhex(offer.id))
                    session.ends_at = self.now() + left
                    self.finished.add(offer.id)
                    if not self.check(session):
                        return
                    self._now(session, "connected")
                    while True:
                        await queue_in.send(await link.receive(session.connection))
                except link.Closed as closed:
                    if closed.code is not None:
                        session.end(_ENDED_BY_CODE.get(closed.code, "stopped_there"))
                        return
                    if session.state == "connecting":
                        session.end("unreachable")
                        return
                if session.state != "interrupted":
                    self._now(session, "interrupted")
                await anyio.sleep(RETRY_SECONDS)

        await self._run(session, endpoint, network, lambda s: attach(s, queue_out), None)
        return self.describe(session)

    async def _log_routes(self, session):
        """Log each kind of path the session has, and whenever it moves to another. Leave out the addresses."""
        opened, in_use = set(), None

        def heard(kind, selected):
            nonlocal in_use
            if kind not in opened:
                opened.add(kind)
                self.backend.logger.info("Live session %s can go over %s", session.offer.id[:8], kind)
                if kind == link.TAILSCALE and not self.tailscale:
                    self.backend.logger.warning(
                        "Live session %s has a path that we were told to avoid", session.offer.id[:8])
            if selected and kind != in_use:
                in_use = kind
                self.backend.logger.info("Live session %s goes over %s", session.offer.id[:8], kind)

        def missed(count):
            self.backend.logger.warning(
                "Live session %s: %d reports about its paths were lost, so this log may leave some out",
                session.offer.id[:8], count)

        while True:
            connection, in_use = session.connection, None
            async with anyio.create_task_group() as tasks:
                if connection is not None:
                    tasks.start_soon(link.watch_routes, connection, heard, missed)
                while session.connection is connection:
                    await session.changed.wait()
                tasks.cancel_scope.cancel()

    def _now(self, session, state):
        session.set_state(state)
        self.wake_berth(session.offer.berth_id)

    async def _open_endpoint(self, ss_session):
        private_key, _public_key = get_current_team_device_key(*self._team(ss_session))
        return await link.open_endpoint(private_key, self.bind_to)

    async def _run(self, session, endpoint, network, attach, announce, follow_addresses=None):
        async def watch_clock():
            while self.check(session):
                await anyio.sleep(max(0.01, min(session.ends_at - self.now(), CHECK_SECONDS)))

        self.open.append(session)
        refusal = None
        try:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(network)
                if announce is not None:
                    try:
                        await announce()
                    except Exception as exn:
                        refusal = exn  # raised below, outside the group, which would wrap it
                        session.end("not_offered")
                if refusal is None:
                    tasks.start_soon(watch_clock)
                    tasks.start_soon(self._log_routes, session)
                    if follow_addresses is not None:
                        tasks.start_soon(follow_addresses)
                    tasks.start_soon(attach, session)
                    self.wake_berth(session.offer.berth_id)
                    await session.ended.wait()
                tasks.cancel_scope.cancel()
        finally:
            session.end("stopped_here")
            with anyio.CancelScope(shield=True):
                if session.connection is not None:
                    link.close(session.connection, link.TIME_RAN_OUT
                               if session.ended_because == "time_ran_out" else link.STOPPED)
                await endpoint.close()
            self.open.remove(session)
            self.wake_berth(session.offer.berth_id)
        if refusal is not None:
            raise refusal

    def send(self, session, message: bytes) -> str | None:
        """Send one message, after checking that we still should. Return why it wasn't sent, or None."""
        if len(message) > link.MAX_MESSAGE_BYTES:
            return "too_big"
        if not self.check(session) or session.state != "connected":
            return "not_connected"
        return None if link.send(session.connection, message) else "not_connected"
