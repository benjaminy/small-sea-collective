"""Live sessions: one app's bytes, from one person to one teammate's computer, until an end time.

The sender's Hub leaves a sealed offer in storage and listens. One of the
teammate's computers connects straight to it. If it can't, it leaves a sealed
reply that says where it is, and the sender's Hub calls back. Each Hub looks
the other up in its own view of the team, by the key that the connection proved.

There are two ways to connect. Iroh (link.py) comes first. WebRTC (webrtc.py)
joins in once Iroh hasn't worked for a while. It needs the offer and the reply
to carry a description each, and what proves who's there is that they were
sealed and signed. The app isn't told which one is in use.

A session lasts as long as the app holds its WebSocket open, so an app that
stops or crashes ends it. If the connection is lost, the computer that answered
keeps dialing until the end time. Offers, replies and messages stay in memory.
"""

import secrets
import time
from dataclasses import dataclass, field, replace

import anyio
from small_sea_hub.backend import SmallSeaSessionNotFoundExn
from small_sea_hub.relay import MOST_SECONDS
from small_sea_live import link, webrtc
from small_sea_manager import live_offers
from small_sea_manager.live_offers import Offer, Reply
from small_sea_manager.provisioning import get_current_team_device_key
from small_sea_manager.upload_key_delivery import HistoryForgotten

CHECK_SECONDS = 5  # an ordinary timer may stop while a computer sleeps, so look at the clock this often

THIS_COMPUTER, ANY_NETWORK = ["127.0.0.1:0", "[::1]:0"], ["0.0.0.0:0", "[::]:0"]

# How long to try when we've never reached them. A teammate's Hub may look for
# our reply only once a minute, and may have to look twice if storage is slow.
UNREACHABLE_SECONDS = 150

# How much longer if we have a relay or an address lookup. If they don't, their Hub first learns of
# ours from our reply, and then we need another invitation and reply.
RELAY_SECONDS = 120

# A relay may cut us off when its password expires, so it lasts this much longer than the session.
SPARE_SECONDS = 60

DESCRIBE_SECONDS = 5  # how long a reply waits for its WebRTC part

RETRY_SECONDS = 1  # between attempts to reconnect; each attempt also waits for an answer

# An attempt with WebRTC can fail at once, and each one costs both Hubs a write to
# storage. So the wait after a failure doubles each time, up to this.
MOST_RETRY_SECONDS = 30

# What the other side's code means here. A lost connection has none.
_ENDED_BY_CODE = {link.STOPPED: "stopped_there", link.TIME_RAN_OUT: "time_ran_out",
                  link.ANSWERED_ELSEWHERE: "answered_elsewhere", link.REFUSED: "refused"}


def _way(connection):
    """The module that made this connection. Both have the same functions for using one."""
    return webrtc if isinstance(connection, webrtc.Connection) else link


def _not_shared(some: list[Offer], others: list[Offer]) -> list[Offer]:
    """The offers that are in one list and not the other."""
    return [o for o in some if o not in others] + [o for o in others if o not in some]


def _more(theirs: list[dict], ours: list[dict]) -> list[dict]:
    """What a teammate's relays add to ours. One address lookup is enough, so if we have any, theirs adds nothing."""
    return [r for r in theirs if "username" in r or not ours]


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
    reply: Reply | None = None  # what we left for the sender, if we couldn't reach them
    relays: list = field(default_factory=list)  # our own, with a password for this session
    relays_until: float = 0
    peer_key: bytes | None = None
    team_facts: object = None
    changed: anyio.Event = field(default_factory=anyio.Event)
    news: anyio.Event = field(default_factory=anyio.Event)  # set when any of this may have changed, or their file has
    ended: anyio.Event = field(default_factory=anyio.Event)

    @property
    def teammate_id(self) -> bytes:
        return bytes.fromhex(self.offer.to_teammate_id if self.outgoing else self.offer.from_teammate_id)

    def set_state(self, state):
        self.state = state
        self.changed.set()
        self.changed = anyio.Event()
        self.has_news()

    def has_news(self):
        self.news.set()
        self.news = anyio.Event()  # so take hold of one before looking, and wait for it afterward

    def end(self, because: str):
        if self.ended_because is None:
            self.ended_because = because
            self.set_state("ended")
            self.ended.set()


class LiveSessions:
    def __init__(self, backend, wake_berth, on_network=False, tailscale=True, relay=None, lookup=()):
        self.backend = backend
        self.wake_berth = wake_berth  # called with a berth ID whose list of sessions changed
        self.now = time.time
        self.bind_to = ANY_NETWORK if on_network else THIS_COMPUTER
        self.webrtc = on_network  # aiortc can't listen on this computer alone
        self.tailscale = tailscale  # may live sessions use its addresses?
        self.relay = relay  # this person's own, if they have one (see relay.py)
        self.lookup = list(lookup)  # likewise, a server that tells us our public address
        self.open: list[LiveSession] = []
        self.offers: dict[tuple, list[Offer]] = {}  # (participant, team ID, sender's device key) → offers
        self.replies: dict[tuple, list[Reply]] = {}  # likewise, from computers that couldn't reach us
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

    # Offers and replies in storage

    def took_in(self, ss_session, sender: bytes, offers: list[Offer], replies: list[Reply] = ()):
        """Replace what we know of one computer's offers and replies with what its file says now."""
        key = (ss_session.participant_id, ss_session.team_id, sender)
        before = self.offers.get(key, [])
        self.offers[key] = offers
        if offers != before or list(replies) != self.replies.get(key, []):
            self.replies[key] = list(replies)
            for session in self.open:
                session.has_news()
        for berth in {o.berth_id for o in _not_shared(before, offers)}:
            self.wake_berth(berth)

    async def _write(self, session: LiveSession):
        """Bring this computer's file of offers and replies up to date. Return the offers that nobody could be sent."""
        ss = session.ss_session
        team = (ss.participant_id, ss.team_id)
        async with self._writing.setdefault(team, anyio.Lock()):
            going_on = [s for s in self.open if s.ended_because is None
                        and (s.ss_session.participant_id, s.ss_session.team_id) == team]
            path, payload, unsent = live_offers.seal(
                *self._team(ss), [s.offer for s in going_on if s.outgoing], [s.reply for s in going_on if s.reply])
            try:
                ok, _etag, message = await anyio.to_thread.run_sync(
                    self.backend.upload_runtime_artifact, session.session_hex, path, payload)
            except HistoryForgotten:
                raise LiveRefused("history_forgotten")
        if not ok:
            self.backend.logger.warning("Could not store our live offers and replies: %s", message)
            raise LiveRefused("offer_not_stored")
        return unsent

    async def _write_until_stored(self, session: LiveSession):
        while True:
            try:
                return await self._write(session)
            except Exception:  # we may have lost storage along with the old network
                await anyio.sleep(CHECK_SECONDS)

    def _clear_later(self, session: LiveSession):
        self._to_clear[session.ss_session.participant_id, session.ss_session.team_id] = session
        self._some_to_clear.set()

    async def clear_ended(self):
        """Take ended sessions' offers and replies out of storage, for as long as the Hub runs.

        Nobody waits for this, because storage may be slow or out of reach.
        """
        try:
            while True:
                await self._some_to_clear.wait()
                self._some_to_clear = anyio.Event()
                while self._to_clear:
                    await self._clear()
                    if self._to_clear:
                        await anyio.sleep(CHECK_SECONDS)
        finally:
            with anyio.CancelScope(shield=True):
                await self._clear()  # one last try as the Hub stops

    async def _clear(self):
        for team, session in list(self._to_clear.items()):
            try:
                await self._write(session)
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
        elif not session.outgoing and session.state != "connected" and self._latest_offer(session) is None:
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

    def _replies(self, session) -> dict[bytes, Reply]:
        """Replies to this offer from computers of the person it was for, by our view of the team now."""
        ss = session.ss_session
        return {key: reply for key in self._devices(ss).get(session.teammate_id, ())
                for reply in self.replies.get((ss.participant_id, ss.team_id, key), ())
                if reply.offer_id == session.offer.id}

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
                  seconds_left=until - self.now(), addresses=link.addresses_of(endpoint, self.tailscale)),
            outgoing=True, ss_session=ss, session_hex=session_hex, ends_at=until, state="offered")

        async def network():
            async with anyio.create_task_group() as callers:
                while (incoming := await endpoint.accept_next()) is not None:
                    callers.start_soon(greet, incoming)

        async def greet(incoming):
            connection = await link.let_in(incoming, admit, seconds_left)
            if connection is not None:
                await hold(connection)

        async def hold(connection):
            before, session.connection = session.connection, connection
            if before is not None:
                _way(before).close(before, link.REPLACED)
            self._now(session, "connected")
            code = await _way(connection).wait_closed(connection)
            if session.connection is connection:
                if code is None:
                    self._now(session, "interrupted")
                else:
                    session.end(_ENDED_BY_CODE.get(code, "stopped_there"))

        def admit(caller, session_id):
            return self._admit(session, caller, session_id)

        def seconds_left():
            return session.ends_at - self.now()

        calling, told = set(), set()

        async def call_back():
            """Dial the computers that say they couldn't reach us."""
            async with anyio.create_task_group() as calls:
                while True:
                    news = session.news
                    replies = self._replies(session).keys()
                    told.intersection_update(replies)
                    for sender in replies - calling - told:
                        calling.add(sender)
                        calls.start_soon(call, sender)
                    await news.wait()

        async def call(sender):
            try:
                await call_until_reply_goes(sender)
            finally:
                calling.discard(sender)  # it may leave another reply

        async def call_until_reply_goes(sender):
            while (reply := self._replies(session).get(sender)) is not None:
                if session.state == "connected" and session.peer_key == sender:
                    await session.changed.wait()
                    continue
                try:
                    connection = await link.call_back(
                        endpoint, sender, self._usable(reply.addresses), admit, seconds_left)
                    if connection is None:
                        told.add(sender)  # that another computer answered first
                        return
                    await hold(connection)
                except link.Closed:
                    pass  # it may be reachable later, or have reached us meanwhile
                await anyio.sleep(RETRY_SECONDS)

        async def use_webrtc():
            if self.webrtc:
                async with anyio.create_task_group() as invitations:
                    for key in devices[session.teammate_id]:
                        invitations.start_soon(invite, key)

        async def invite(key):
            """Keep a WebRTC invitation open for this computer, and make another whenever one is used up."""
            pause = RETRY_SECONDS
            while True:
                while not wanted(key):
                    await session.news.wait()
                addresses = session.offer.addresses  # first, in case we move meanwhile
                ours = await self._own_relays(session)
                reply = self._replies(session).get(key)
                theirs = reply.relays if reply else []
                connection = await webrtc.invite(ours + theirs)
                try:
                    description = self._usable_description(connection.description)
                    session.offer = replace(
                        session.offer, relays=ours, seconds_left=max(0, seconds_left()), webrtc={**session.offer.webrtc, key.hex(): description})
                    await self._write_until_stored(session)
                    self._log_prepared(session, connection)
                    answer = await answer_to(description, key, addresses, ours, None if connection.has_relay else theirs)
                    if answer:
                        if await webrtc.let_in(connection, self._usable_description(answer),
                                               lambda: admit_by_webrtc(key), seconds_left):
                            await hold(connection)
                        elif session.peer_key not in (None, key):
                            return  # we told it that another computer answered first
                    pause = RETRY_SECONDS
                except link.Closed:
                    pause = min(2 * pause, MOST_RETRY_SECONDS)  # we could each have moved since
                finally:
                    self._hang_up(session, connection)
                with anyio.move_on_after(pause):
                    while session.offer.addresses == addresses:
                        await session.news.wait()

        def wanted(key):
            """Does this computer need an invitation? Once another is let in, only if it answers too, so that we can tell it."""
            return session.peer_key in (None, key) or key in self._replies(session)

        async def answer_to(description, key, addresses, ours, tried):
            """Wait for that computer's answer. Return None if we need a new invitation first.

            That's when we've moved, or have no relay and it now offers something other than what we `tried`.
            Return None too if it no longer needs one.
            """
            while session.offer.addresses == addresses and wanted(key):
                news = session.news
                reply = self._replies(session).get(key)
                if reply is not None and tried is not None and _more(reply.relays, ours) != _more(tried, ours):
                    return None
                if reply is not None and reply.webrtc_invitation == description:
                    return reply.webrtc_answer
                await news.wait()

        def admit_by_webrtc(key):
            if session.state == "connected" and session.peer_key == key and _way(session.connection) is link:
                return link.REPLACED  # Iroh got there first
            return self._admit(session, key, bytes.fromhex(session.offer.id))

        async def announce():
            if session.offer.id in await self._write(session):
                raise LiveRefused("no_computer_to_offer_to")

        async def follow_addresses():
            while True:
                addresses = await link.new_addresses(endpoint, session.offer.addresses, self.tailscale)
                session.offer = replace(session.offer, addresses=addresses)
                session.has_news()
                await self._write_until_stored(session)

        try:
            await self._run(session, endpoint, [network, call_back, follow_addresses], attach, announce, use_webrtc)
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
        try:
            # Nothing else here needs our own storage, so without this we'd let in someone we forgot removing.
            failure = await anyio.to_thread.run_sync(self.backend.require_may_share, ss)
        except HistoryForgotten:
            raise LiveRefused("history_forgotten")
        if failure is not None:
            self.backend.logger.warning("Could not accept a live session: %s", failure)
            raise LiveRefused("storage_not_checked")
        endpoint = await self._open_endpoint(ss)
        # The offer's end time is by the sender's clock, which may not agree with
        # ours. We learn how much time is left when we connect.
        session = LiveSession(offer, outgoing=False, ss_session=ss, session_hex=session_hex,
                              ends_at=float("inf"), peer_key=sender)
        queue_in, queue_out = anyio.create_memory_object_stream(0)

        live = []  # usually one, but we may reach them just as they reach us
        unreached, started = anyio.Event(), self.now()
        patience = UNREACHABLE_SECONDS + (RELAY_SECONDS if self.relay or self.lookup else 0)
        _private_key, own_key = get_current_team_device_key(*self._team(ss))

        async def dial():
            while True:
                if live:
                    await session.changed.wait()
                    continue
                latest = self._latest_offer(session) or offer
                try:
                    connection, left = await link.dial(
                        endpoint, sender, self._usable(latest.addresses), bytes.fromhex(offer.id))
                    await hold(connection, left)
                except link.Closed as closed:
                    refused(closed)
                    if closed.code is None:
                        unreached.set()
                    if session.state == "connecting" and self.now() - started > patience:
                        session.end("unreachable")
                await anyio.sleep(RETRY_SECONDS)

        async def hold(connection, left):
            session.connection = connection
            session.ends_at = self.now() + left
            live.append(connection)
            self.finished.add(offer.id)
            if self.check(session):
                self._now(session, "connected")
            try:
                while True:
                    await queue_in.send(await _way(connection).receive(connection))
            except link.Closed as closed:
                live.remove(connection)
                refused(closed)
                if not live and session.ended_because is None:
                    self._now(session, "interrupted")
            finally:
                self._hang_up(session, connection)

        def refused(closed):
            if closed.code not in (None, link.REPLACED):
                session.end(_ENDED_BY_CODE.get(closed.code, "stopped_there"))

        async def reply():
            """If we can't reach them, say where we are, and take their call."""
            await unreached.wait()
            addresses = link.addresses_of(endpoint, self.tailscale)
            session.reply = Reply(
                offer_id=offer.id, from_teammate_id=offer.to_teammate_id,
                to_teammate_id=offer.from_teammate_id, to_device_key=sender.hex(), addresses=addresses)
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(listen, tasks)
                if self.webrtc:
                    tasks.start_soon(answer_by_webrtc)
                    with anyio.move_on_after(DESCRIBE_SECONDS):  # so that one reply can hold both
                        while not session.reply.webrtc_answer and invitation():
                            await anyio.sleep(0.05)
                while True:
                    session.reply = replace(session.reply, addresses=addresses)
                    await self._write_until_stored(session)
                    addresses = await link.new_addresses(endpoint, addresses, self.tailscale)

        def invitation():
            """The WebRTC invitation for this computer, as the sender's file has it now, or None."""
            latest = self._latest_offer(session)
            return latest and latest.webrtc.get(own_key.hex())

        async def answer_by_webrtc():
            """Answer each invitation once, unless we're connected."""
            answered = None
            while True:
                news = session.news
                latest = invitation()
                if live or latest in (None, answered):
                    await news.wait()
                    continue
                answered, theirs = latest, self._latest_offer(session).relays
                ours = await self._own_relays(session)
                try:
                    connection = await webrtc.answer(self._usable_description(latest), ours + theirs)
                except ValueError:
                    self.backend.logger.warning("Could not read a WebRTC invitation")
                    continue
                try:
                    session.reply = replace(
                        session.reply, relays=ours, webrtc_invitation=latest,
                        webrtc_answer=self._usable_description(connection.description))
                    await self._write_until_stored(session)
                    self._log_prepared(session, connection)
                    left = await let_in(connection, latest)
                    if left is None:
                        webrtc.close(connection, link.GAVE_UP)
                    else:
                        await hold(connection, left)
                except link.Closed as closed:
                    refused(closed)
                finally:
                    self._hang_up(session, connection)

        async def let_in(connection, answered):
            """Wait until they let us in, or return None if they've made another invitation."""
            left = None

            async def wait():
                nonlocal left
                try:
                    left = await webrtc.wait_to_be_let_in(connection)
                except link.Closed as closed:
                    refused(closed)
                waiting.cancel_scope.cancel()

            async with anyio.create_task_group() as waiting:
                waiting.start_soon(wait)
                while invitation() in (None, answered):
                    await session.news.wait()
                waiting.cancel_scope.cancel()
            return left

        async def listen(callers):
            while (incoming := await endpoint.accept_next()) is not None:
                callers.start_soon(take, incoming)

        async def take(incoming):
            try:
                taken = await link.take_call(incoming, sender, bytes.fromhex(offer.id))
            except link.Closed as closed:
                refused(closed)
            else:
                if taken is not None:
                    await hold(*taken)

        try:
            await self._run(session, endpoint, [dial, reply], lambda s: attach(s, queue_out))
        finally:
            if session.reply is not None:
                self._clear_later(session)
        return self.describe(session)

    def _usable(self, addresses: list[str]) -> list[str]:
        return [a for a in addresses if self.tailscale or not link.is_tailscale(a)]

    def _usable_description(self, description: str) -> str:
        return description if self.tailscale else webrtc.without_tailscale(description)

    async def _own_relays(self, session) -> list[dict]:
        """This person's address lookup and relay, as far as they have them and they work. The password outlasts the session."""
        if self.relay is not None and session.relays_until - self.now() < SPARE_SECONDS:
            # Until we connect to the sender, only they know when it ends.
            left = session.offer.seconds_left if session.ends_at == float("inf") else session.ends_at - self.now()
            seconds = int(min(max(left, 0) + SPARE_SECONDS + 1, MOST_SECONDS))
            try:
                session.relays = await self.relay.with_password(seconds)
                session.relays_until = self.now() + seconds
            except Exception as exn:  # we may still connect without it
                self.backend.logger.warning("Could not get a password for our relay: %s", type(exn).__name__)
                return self.lookup
        return self.lookup + session.relays

    def _log_prepared(self, session, connection):
        self.backend.logger.info("Live session %s is ready for WebRTC, %s, %s", session.offer.id[:8],
                                 "and a relay has heard from us" if connection.has_relay else "without a relay",
                                 "and knows our public address" if connection.knows_public_address
                                 else "and doesn't know our public address")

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
                self.backend.logger.info("Live session %s goes over %s, by %s", session.offer.id[:8], kind,
                                         "WebRTC" if _way(connection) is webrtc else "Iroh")

        def missed(count):
            self.backend.logger.warning(
                "Live session %s: %d reports about its paths were lost, so this log may leave some out",
                session.offer.id[:8], count)

        while True:
            connection, in_use = session.connection, None
            async with anyio.create_task_group() as tasks:
                if connection is not None:
                    tasks.start_soon(_way(connection).watch_routes, connection, heard, missed)
                while session.connection is connection:
                    await session.changed.wait()
                tasks.cancel_scope.cancel()

    def _hang_up(self, session, connection):
        _way(connection).close(connection, link.TIME_RAN_OUT if session.ended_because == "time_ran_out" else link.STOPPED)

    def _now(self, session, state):
        session.set_state(state)
        self.wake_berth(session.offer.berth_id)

    async def _open_endpoint(self, ss_session):
        private_key, _public_key = get_current_team_device_key(*self._team(ss_session))
        return await link.open_endpoint(private_key, self.bind_to)

    async def _run(self, session, endpoint, network, attach, announce=None, afterward=None):
        """Run the session until it ends, with these network tasks.

        `announce()` must succeed first, and `afterward()` starts only then.
        """
        async def watch_clock():
            while self.check(session):
                await anyio.sleep(max(0.01, min(session.ends_at - self.now(), CHECK_SECONDS)))

        self.open.append(session)
        refusal = None
        try:
            async with anyio.create_task_group() as tasks:
                for task in network:
                    tasks.start_soon(task)
                if announce is not None:
                    try:
                        await announce()
                    except Exception as exn:
                        refusal = exn  # raised below, outside the group, which would wrap it
                        session.end("not_offered")
                if refusal is None:
                    if afterward is not None:
                        tasks.start_soon(afterward)
                    tasks.start_soon(watch_clock)
                    tasks.start_soon(self._log_routes, session)
                    tasks.start_soon(attach, session)
                    self.wake_berth(session.offer.berth_id)
                    await session.ended.wait()
                tasks.cancel_scope.cancel()
        finally:
            session.end("stopped_here")
            with anyio.CancelScope(shield=True):
                if session.connection is not None:
                    self._hang_up(session, session.connection)
                    if _way(session.connection) is webrtc:
                        await webrtc.finished(session.connection)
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
        return None if _way(session.connection).send(session.connection, message) else "not_connected"
