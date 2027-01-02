"""An invitation follows its sender to another network. No Hub or network runs here.

Loopback has no second network to move to, so a pretend link stands in for Iroh.
"""

import logging
import types
from dataclasses import replace

import anyio
import pytest
from small_sea_hub import live
from small_sea_live import link
from small_sea_manager.live_offers import Offer, Reply

pytestmark = pytest.mark.anyio
HOME, CAFE = ["192.0.2.1:1000"], ["198.51.100.1:2000"]
BERTH, ALICE, BOB, ALICES_KEY = b"\x01" * 16, b"\x02" * 16, b"\x03" * 16, b"\x04" * 32
OFFER = Offer("ab" * 32, BERTH.hex(), ALICE.hex(), BOB.hex(), 9e12, HOME)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def sessions(monkeypatch):
    person = types.SimpleNamespace(participant_id=b"p", team_id=b"t", team_name="Festival", berth_id=BERTH)
    backend = types.SimpleNamespace(
        root_dir=None, _lookup_session=lambda _hex: person, team_facts=lambda _session: "unchanged",
        require_may_share=lambda _session: None)
    monkeypatch.setattr(live.live_offers, "trusted_devices", lambda *team: {ALICE: {ALICES_KEY}, BOB: {b"bob"}})
    monkeypatch.setattr(live, "get_current_team_device_key", lambda *team: (b"private", ALICES_KEY))
    monkeypatch.setattr(live, "RETRY_SECONDS", 0.01)
    monkeypatch.setattr(live, "CHECK_SECONDS", 0.01)

    async def watch_routes(connection, heard, missed):
        await anyio.sleep_forever()

    monkeypatch.setattr(link, "watch_routes", watch_routes)
    found = live.LiveSessions(backend, lambda berth: None)
    found.person = person

    async def open_endpoint(private_key, bind_to):
        return types.SimpleNamespace(accept_next=anyio.sleep_forever, close=lambda: anyio.sleep(0))

    monkeypatch.setattr(link, "open_endpoint", open_endpoint)
    return found


async def test_bob_rejoins_at_alices_new_address(sessions, monkeypatch):
    dialed, lost = [], anyio.Event()
    alice_is_at = HOME

    async def dial(endpoint, key, addresses, session_id):
        dialed.append(addresses)
        if addresses != alice_is_at:
            raise link.Closed(None)
        return addresses, 60.0

    async def receive(connection):
        await (lost.wait() if connection == HOME else anyio.sleep_forever())
        raise link.Closed(None)

    monkeypatch.setattr(link, "dial", dial)
    monkeypatch.setattr(link, "receive", receive)
    monkeypatch.setattr(link, "close", lambda connection, code: None)
    sessions.took_in(sessions.person, ALICES_KEY, [OFFER])

    async def attach(session, incoming):
        async def reach(state):
            while session.state != state:
                assert session.ended_because is None
                await session.changed.wait()

        with anyio.fail_after(5):
            await reach("connected")
            alice_is_at_cafe()
            lost.set()
            await reach("interrupted")
            sessions.took_in(sessions.person, ALICES_KEY, [replace(OFFER, addresses=CAFE)])
            await reach("connected")
        session.end("stopped_here")

    def alice_is_at_cafe():
        nonlocal alice_is_at
        alice_is_at = CAFE

    assert (await sessions.accept("session", OFFER.id, attach))["ended_because"] == "stopped_here"
    assert dialed[0] == HOME and dialed[-1] == CAFE


async def test_alice_calls_again_when_bobs_reply_goes_and_another_comes(sessions, monkeypatch):
    called = []

    async def call_back(endpoint, key, addresses, admit, seconds_left):
        called.append(addresses)
        raise link.Closed(None)

    async def write(session):
        return set()

    monkeypatch.setattr(link, "addresses_of", lambda endpoint, tailscale: HOME)
    monkeypatch.setattr(link, "new_addresses", lambda *args: anyio.sleep_forever())
    monkeypatch.setattr(link, "call_back", call_back)
    monkeypatch.setattr(sessions, "_write", write)

    async def attach(session):
        def bob_says(*addresses):
            sessions.took_in(sessions.person, b"bob", [], [
                Reply(session.offer.id, BOB.hex(), ALICE.hex(), ALICES_KEY.hex(), a) for a in addresses])

        with anyio.fail_after(5):
            bob_says(HOME)
            while not called:
                await anyio.sleep(0.01)
            bob_says()
            await anyio.sleep(0.1)  # long enough for her to notice
            bob_says(CAFE)
            while CAFE not in called:
                await anyio.sleep(0.01)
        session.end("stopped_here")

    await sessions.offer("session", BOB.hex(), 9e12, attach)
    assert called[0] == HOME and called[-1] == CAFE


async def test_bob_stays_when_alices_call_replaces_his_own_unfinished_attempt(sessions, monkeypatch):
    replaced, attempts = anyio.Event(), []

    async def dial(endpoint, key, addresses, session_id):
        attempts.append(addresses)
        if len(attempts) == 1:
            raise link.Closed(None)  # so he leaves a reply
        await replaced.wait()
        raise link.Closed(link.REPLACED)

    async def take_call(incoming, key, session_id):
        while len(attempts) < 2:
            await anyio.sleep(0.01)
        return "her call", 60.0

    async def write(session):
        return set()

    calls = ["ring"]

    async def accept_next():
        return calls.pop() if calls else await anyio.sleep_forever()

    async def open_endpoint(private_key, bind_to):
        return types.SimpleNamespace(accept_next=accept_next, close=lambda: anyio.sleep(0))

    monkeypatch.setattr(link, "open_endpoint", open_endpoint)
    monkeypatch.setattr(link, "addresses_of", lambda endpoint, tailscale: HOME)
    monkeypatch.setattr(link, "new_addresses", lambda *args: anyio.sleep_forever())
    monkeypatch.setattr(link, "dial", dial)
    monkeypatch.setattr(link, "take_call", take_call)
    monkeypatch.setattr(link, "receive", lambda connection: anyio.sleep_forever())
    monkeypatch.setattr(link, "close", lambda connection, code: None)
    monkeypatch.setattr(sessions, "_write", write)
    sessions.took_in(sessions.person, ALICES_KEY, [OFFER])

    async def attach(session, incoming):
        with anyio.fail_after(5):
            while session.state != "connected":
                await session.changed.wait()
        replaced.set()
        await anyio.sleep(0.1)
        assert session.state == "connected"
        session.end("stopped_here")

    assert (await sessions.accept("session", OFFER.id, attach))["ended_because"] == "stopped_here"


async def test_alice_rewrites_her_invitation_even_if_storage_is_away_at_first(sessions, monkeypatch):
    moved, stored, failures = anyio.Event(), [], [OSError("no network yet")] * 2
    monkeypatch.setattr(link, "addresses_of", lambda endpoint, tailscale: HOME)

    async def new_addresses(endpoint, known, tailscale):
        await (moved.wait() if known == HOME else anyio.sleep_forever())
        return CAFE

    async def write(session):
        if moved.is_set() and failures:
            raise failures.pop()
        stored.append((session.offer.id, session.offer.addresses))
        return set()

    monkeypatch.setattr(link, "new_addresses", new_addresses)
    monkeypatch.setattr(sessions, "_write", write)

    async def attach(session):
        moved.set()
        with anyio.fail_after(5):
            while len(stored) < 2:
                await anyio.sleep(0.01)
        session.end("stopped_here")

    await sessions.offer("session", BOB.hex(), 9e12, attach)
    (first, at_home), (second, at_cafe) = stored[:2]
    assert (first, at_home, at_cafe) == (second, HOME, CAFE)


async def test_told_to_avoid_tailscale_we_neither_offer_nor_dial_it_and_warn_if_it_is_used(sessions, monkeypatch, caplog):
    tailscale = ["100.101.102.103:1", "[fd7a:115c:a1e0::1]:1"]
    dialed, told = [], anyio.Event()
    sessions.tailscale = False
    sessions.backend.logger = logging.getLogger("hub")

    async def dial(endpoint, key, addresses, session_id):
        dialed.append(addresses)
        return "connection", 60.0

    async def watch_routes(connection, heard, missed):
        heard(link.TAILSCALE, True)  # as if Iroh had found its own way there
        missed(3)
        told.set()
        await anyio.sleep_forever()

    monkeypatch.setattr(link, "dial", dial)
    monkeypatch.setattr(link, "receive", lambda connection: anyio.sleep_forever())
    monkeypatch.setattr(link, "close", lambda connection, code: None)
    monkeypatch.setattr(link, "watch_routes", watch_routes)
    sessions.took_in(sessions.person, ALICES_KEY, [replace(OFFER, addresses=[*tailscale, *HOME])])

    async def attach(session, incoming):
        with anyio.fail_after(5):
            await told.wait()
        session.end("stopped_here")

    await sessions.accept("session", OFFER.id, attach)
    assert dialed == [HOME]
    assert "told to avoid" in caplog.text
    assert "3 reports about its paths were lost" in caplog.text

    endpoint = types.SimpleNamespace(
        addr=lambda: types.SimpleNamespace(direct_addresses=lambda: [*tailscale, *HOME]))
    assert link.addresses_of(endpoint, tailscale=False) == HOME


async def test_only_the_invited_persons_computers_get_a_call(sessions, monkeypatch):
    """Alice's Hub ignores a reply from Carol, and calls each of Bob's computers once it says where it is."""
    phone, laptop, carol = b"\x05" * 32, b"\x06" * 32, b"\x07" * 32
    monkeypatch.setattr(live.live_offers, "trusted_devices",
                        lambda *team: {ALICE: {ALICES_KEY}, BOB: {phone, laptop}, b"c" * 16: {carol}})
    called, answers = [], {phone: "phone's connection", laptop: None}

    async def call_back(endpoint, key, addresses, admit, seconds_left):
        refused_with = admit(key, bytes.fromhex(session_id))
        called.append((key, addresses, refused_with))
        return answers[key]

    async def new_addresses(*known):
        await anyio.sleep_forever()

    async def write(session):
        return set()

    monkeypatch.setattr(link, "addresses_of", lambda endpoint, tailscale: HOME)
    monkeypatch.setattr(link, "new_addresses", new_addresses)
    monkeypatch.setattr(link, "call_back", call_back)
    monkeypatch.setattr(link, "wait_closed", lambda connection: anyio.sleep_forever())
    monkeypatch.setattr(link, "close", lambda connection, code: None)
    monkeypatch.setattr(sessions, "_write", write)
    session_id = None

    async def attach(session):
        nonlocal session_id
        session_id = session.offer.id

        def replies(key, offer_id=session_id):
            sessions.took_in(sessions.person, key, [], [
                Reply(offer_id, BOB.hex(), ALICE.hex(), ALICES_KEY.hex(), CAFE)])

        replies(carol)
        replies(phone, "cd" * 32)  # to some older offer
        await anyio.sleep(0.05)
        assert called == [] and session.state == "offered"
        replies(phone)
        with anyio.fail_after(5):
            while session.state != "connected":
                await session.changed.wait()
            replies(laptop)
            while len(called) < 2:
                await anyio.sleep(0.01)
        await anyio.sleep(0.05)
        session.end("stopped_here")

    await sessions.offer("session", BOB.hex(), 9e12, attach)
    assert called == [(phone, CAFE, None), (laptop, CAFE, link.ANSWERED_ELSEWHERE)]


async def test_bob_gives_up_if_nobody_calls_back(sessions, monkeypatch):
    stored = []

    async def dial(endpoint, key, addresses, session_id):
        raise link.Closed(None)

    async def new_addresses(*known):
        await anyio.sleep_forever()

    async def write(session):
        stored.append(session.reply)

    monkeypatch.setattr(live, "UNREACHABLE_SECONDS", 0.1)
    monkeypatch.setattr(link, "dial", dial)
    monkeypatch.setattr(link, "addresses_of", lambda endpoint, tailscale: CAFE)
    monkeypatch.setattr(link, "new_addresses", new_addresses)
    monkeypatch.setattr(sessions, "_write", write)
    sessions.took_in(sessions.person, ALICES_KEY, [OFFER])
    with anyio.fail_after(5):
        ended = await sessions.accept("session", OFFER.id, lambda session, incoming: anyio.sleep_forever())
    assert ended["ended_because"] == "unreachable"
    assert stored == [Reply(OFFER.id, BOB.hex(), ALICE.hex(), ALICES_KEY.hex(), CAFE)]


async def test_once_one_computer_is_in_the_others_invitation_closes_until_it_answers(sessions, monkeypatch):
    phone, laptop, invited, closed = b"phone", b"laptop", [], []
    monkeypatch.setattr(live.live_offers, "trusted_devices", lambda *team: {ALICE: {ALICES_KEY}, BOB: {phone, laptop}})
    told = []

    class Connection:
        has_relay = True
        knows_public_address = False

        def __init__(self):
            invited.append(self)
            self.description = f"invitation {len(invited)}"

    async def invite(relays):
        return Connection()

    async def let_in(connection, answer, admit, seconds_left):
        if (code := admit()) is not None:
            told.append(code)
            return False
        return True

    async def write(session):
        return set()

    monkeypatch.setattr(live.webrtc, "Connection", Connection)
    monkeypatch.setattr(live.webrtc, "invite", invite)
    monkeypatch.setattr(live.webrtc, "let_in", let_in)
    monkeypatch.setattr(live.webrtc, "wait_closed", lambda connection: anyio.sleep_forever())
    monkeypatch.setattr(live.webrtc, "finished", lambda connection: anyio.sleep(0))
    monkeypatch.setattr(live.webrtc, "watch_routes", lambda *args: anyio.sleep_forever())
    monkeypatch.setattr(live.webrtc, "close", lambda connection, code: closed.append(connection.description))
    monkeypatch.setattr(link, "addresses_of", lambda endpoint, tailscale: HOME)
    monkeypatch.setattr(link, "new_addresses", lambda *args: anyio.sleep_forever())
    monkeypatch.setattr(link, "call_back", lambda *args: anyio.sleep_forever())
    monkeypatch.setattr(sessions, "_write", write)
    monkeypatch.setattr(sessions, "webrtc", True)
    sessions.backend.logger = logging.getLogger("test")

    async def attach(session):
        def answers(key):
            sessions.took_in(sessions.person, key, [], [Reply(
                session.offer.id, BOB.hex(), ALICE.hex(), ALICES_KEY.hex(), CAFE,
                webrtc_invitation=session.offer.webrtc[key.hex()], webrtc_answer="answer")])

        async def until(so):
            while not so():
                await anyio.sleep(0.01)

        with anyio.fail_after(5):
            await until(lambda: len(session.offer.webrtc) == 2)
            for_laptop = session.offer.webrtc[laptop.hex()]
            answers(phone)
            await until(lambda: closed == [for_laptop])
            await anyio.sleep(0.1)
            assert session.state == "connected" and len(invited) == 2
            answers(laptop)  # with the invitation that we've closed
            await until(lambda: len(invited) == 3 and session.offer.webrtc[laptop.hex()] != for_laptop)
            assert told == []
            answers(laptop)
            await until(lambda: told == [link.ANSWERED_ELSEWHERE])
            await anyio.sleep(0.1)
            assert len(invited) == 3
        session.end("stopped_here")

    await sessions.offer("session", BOB.hex(), 9e12, attach)
