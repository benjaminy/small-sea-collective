"""Micro tests for POST /notifications/watch.

They use httpx.AsyncClient with ASGITransport (in-process, no subprocess) and a
stub backend, so they need no MinIO or real provisioning. Each wraps its async
body in asyncio.run() to get a fresh event loop.
"""

import asyncio
import logging
import time

import httpx
import pytest

from small_sea_hub.server import app, _pulse_berth_event

BERTH_A   = "aa" * 16
BERTH_B   = "bb" * 16
SESSION_1 = "11" * 16
SESSION_2 = "22" * 16
SESSION_3 = "33" * 16
ALICE     = "a1" * 16
CAROL     = "ca" * 16
PEER_BOB  = "b0" * 16


class _StubSession:
    def __init__(self, berth_id_hex, participant_hex):
        self.berth_id = bytes.fromhex(berth_id_hex)
        self.participant_id = bytes.fromhex(participant_hex)


class _StubBackend:
    logger = logging.getLogger("stub_backend")
    unsent_pushes = {}
    unraised_counts = {}

    def __init__(self):
        self._sessions = {}
        self.facts = "one member"
        self.uploads = 0

    def register(self, token_hex, berth_id_hex, participant_hex=ALICE):
        self._sessions[token_hex] = _StubSession(berth_id_hex, participant_hex)

    def _lookup_session(self, session_hex):
        return self._sessions[session_hex]

    def team_facts(self, _ss_session):
        return self.facts

    def keep_open(self, _ss_session):
        return []

    def list_peers(self, _session_hex):
        return [{"teammate_id": PEER_BOB}]

    def upload_to_cloud(self, session_hex, path, data, expected_etag=None):
        return True, "fake-etag", "ok"

    def _bump_berth_signal(self, _ss_session, _session_hex):
        self.uploads += 1
        return self.uploads


@pytest.fixture()
def hub():
    """The Hub's app with fresh watcher state and a stub backend."""
    fresh = {
        "backend": _StubBackend(), "watched_sessions": {}, "watched_peers": {}, "peer_counts": {},
        "own_counts": {}, "peer_signal_events": {}, "logger": logging.getLogger("test"),
    }
    for name, value in fresh.items():
        setattr(app.state, name, value)
    app.state.backend.register(SESSION_1, BERTH_A)
    yield app.state
    for name in fresh:
        delattr(app.state, name)


def _run(scenario):
    async def body():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            await scenario(http)
    asyncio.run(asyncio.wait_for(body(), 20))


async def _watch(http, since=None, timeout=10, session=SESSION_1):
    reply = await http.post("/notifications/watch", json={"since": since, "timeout": timeout},
                            headers={"Authorization": f"Bearer {session}"})
    assert reply.status_code == 200, reply.text
    return reply.json()


async def _start_waiting(http, since, **options):
    waiter = asyncio.create_task(_watch(http, since, **options))
    await asyncio.sleep(0.05)
    assert not waiter.done()
    return waiter


def test_a_waiter_is_told_to_look_even_without_news(hub, monkeypatch):
    """Otherwise a push whose count never rose would stay hidden for good."""
    monkeypatch.setattr(hub, "look_interval", 0.6, raising=False)
    monkeypatch.setattr(hub, "started_at", time.time(), raising=False)

    async def scenario(http):
        since = (await _watch(http))["marker"]
        waiter = await _start_waiting(http, since)
        await asyncio.sleep(0.2)
        hub.peer_counts[(BERTH_A, PEER_BOB)] = 1
        _pulse_berth_event(app, BERTH_A)
        pushed = await asyncio.wait_for(waiter, 0.2)  # news doesn't wait for the look
        assert pushed["marker"] != since
        looked = await _watch(http, pushed["marker"])
        assert looked["marker"] != pushed["marker"] and looked["peers"] == pushed["peers"]
        assert 0.6 <= time.time() - hub.started_at < 1.1  # and doesn't postpone it
        # Nobody was waiting when the next one fell due.
        await asyncio.sleep(0.7)
        assert (await asyncio.wait_for(_watch(http, looked["marker"]), 0.2))["marker"] != looked["marker"]

    _run(scenario)


def test_a_first_call_answers_at_once(hub):
    hub.peer_counts[(BERTH_A, PEER_BOB)] = 5
    hub.own_counts[(ALICE, BERTH_A)] = 2

    async def scenario(http):
        news = await _watch(http)
        assert news["peers"] == {PEER_BOB: 5}
        assert news["own_count"] == 2

    _run(scenario)


def test_a_teammates_push_wakes_every_session_on_the_berth(hub):
    hub.backend.register(SESSION_2, BERTH_A)

    async def scenario(http):
        since = (await _watch(http))["marker"]
        waiters = [await _start_waiting(http, since, session=s) for s in (SESSION_1, SESSION_2)]
        hub.peer_counts[(BERTH_A, PEER_BOB)] = 1
        _pulse_berth_event(app, BERTH_A)
        for news in await asyncio.gather(*waiters):
            assert news["peers"] == {PEER_BOB: 1}
            assert news["marker"] != since

    _run(scenario)


def test_a_push_between_two_calls_is_not_missed(hub):
    async def scenario(http):
        since = (await _watch(http))["marker"]
        hub.peer_counts[(BERTH_A, PEER_BOB)] = 1
        _pulse_berth_event(app, BERTH_A)  # nobody is waiting
        assert (await _watch(http, since))["peers"] == {PEER_BOB: 1}

    _run(scenario)


def test_a_change_in_team_facts_wakes_a_waiter(hub):
    async def scenario(http):
        since = (await _watch(http))["marker"]
        waiter = await _start_waiting(http, since)
        hub.backend.facts = "two members"
        _pulse_berth_event(app, BERTH_A)
        assert (await waiter)["marker"] != since

    _run(scenario)


def test_a_first_signature_here_wakes_a_waiter(hub, monkeypatch):
    """The Manager waits to publish the signing key that the Hub then adds to the team."""
    def sign_commit(_session, _purpose, _payload):
        hub.backend.facts = "with a new signing key"
        return "signature", "public key"

    monkeypatch.setattr(hub.backend, "sign_commit", sign_commit, raising=False)

    async def scenario(http):
        first = await _watch(http)
        waiter = await _start_waiting(http, first["marker"])
        signed = await http.post("/session/sign", json={"purpose": "files", "payload": ""},
                                 headers={"Authorization": f"Bearer {SESSION_1}"})
        assert signed.status_code == 200, signed.text
        assert (await waiter)["marker"] != first["marker"]

    _run(scenario)


def test_an_upload_here_wakes_this_persons_other_sessions(hub):
    hub.backend.register(SESSION_2, BERTH_A)

    async def scenario(http):
        waiter = await _start_waiting(http, (await _watch(http))["marker"], session=SESSION_2)
        upload = await http.post(
            "/cloud_file", json={"path": "latest-link.yaml", "data": "dGVzdA==", "notify": True},
            headers={"Authorization": f"Bearer {SESSION_1}"})
        assert upload.status_code == 200
        assert (await waiter)["own_count"] == 1

    _run(scenario)


def test_an_upload_counted_late_does_not_lower_the_count(hub, monkeypatch):
    """The first upload is counted in storage before the second, but hears back after it."""
    second_is_done = asyncio.Event()

    async def count(raise_count, *args):
        mine = raise_count(*args)
        if mine == 1:
            await second_is_done.wait()
        return mine

    async def without_blocking(call, *args, **kwargs):
        return await count(call, *args) if call == hub.backend._bump_berth_signal else call(*args, **kwargs)

    monkeypatch.setattr("small_sea_hub.server.without_blocking", without_blocking)

    async def scenario(http):
        def upload():
            return http.post(
                "/cloud_file", json={"path": "latest-link.yaml", "data": "dGVzdA==", "notify": True},
                headers={"Authorization": f"Bearer {SESSION_1}"})

        first = asyncio.create_task(upload())
        while hub.backend.uploads < 1:
            await asyncio.sleep(0.01)
        assert (await upload()).status_code == 200
        assert (await _watch(http))["own_count"] == 2
        second_is_done.set()
        assert (await first).status_code == 200
        assert (await _watch(http))["own_count"] == 2

    _run(scenario)


def test_other_berths_other_people_and_empty_pulses_do_not_end_a_wait(hub):
    hub.backend.register(SESSION_2, BERTH_B)
    hub.backend.register(SESSION_3, BERTH_A, CAROL)

    async def scenario(http):
        since = (await _watch(http))["marker"]
        waiter = await _start_waiting(http, since, timeout=1)
        _pulse_berth_event(app, BERTH_A)
        hub.peer_counts[(BERTH_B, PEER_BOB)] = 1
        hub.own_counts[(ALICE, BERTH_B)] = 1
        hub.own_counts[(CAROL, BERTH_A)] = 1
        _pulse_berth_event(app, BERTH_A)
        _pulse_berth_event(app, BERTH_B)
        await asyncio.sleep(0.05)
        assert not waiter.done()
        assert (await waiter)["marker"] == since  # timed out
        assert (await _watch(http, session=SESSION_3))["own_count"] == 1

    _run(scenario)
