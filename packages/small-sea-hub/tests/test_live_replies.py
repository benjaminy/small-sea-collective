"""Bob's Hub can't reach Alice's, so it leaves a reply in storage and hers calls back.

Her Hub gives out an address where nobody listens, as if a router kept everyone out.
"""

import contextlib
import json

import httpx
import pytest

from live_test_support import Hub, connected, festival, hubs, new_computer, state, until
from test_live import _stored_offers


@pytest.fixture(scope="module")
def team(minio_server_gen):
    with festival(minio_server_gen()) as people:
        yield people


@contextlib.contextmanager
def _alice_hidden(team):
    hub = Hub(team.alice, hidden=True)
    try:
        yield hub
    finally:
        hub.stop()


def _envelopes(hub):
    return json.loads(_stored_offers(hub))["body"]["envelopes"]


def test_alice_calls_bob_back(team):
    with _alice_hidden(team) as alice_hub, hubs(team.bob) as (bob_hub,):
        alice = alice_hub.offer(team.bob, 60)
        bob = bob_hub.open({"accept": bob_hub.offered()["id"]})
        assert 0 < state(bob, "connected", timeout=25)["seconds_left"] < 60
        state(alice, "connected")
        assert len(_envelopes(bob_hub)) == 1  # for the one computer that asked
        alice.send(b"by the main gate")
        assert bob.recv(timeout=5) == b"by the main gate"
        alice.close()
        assert state(bob, "ended")["ended_because"] == "stopped_there"
        until(lambda: _envelopes(bob_hub) == [], "Bob's reply is gone from his storage")


def test_no_reply_is_left_if_none_is_needed(team):
    with hubs(team.alice, team.bob) as (alice_hub, bob_hub):
        before = _stored_offers(bob_hub) if _has_file(bob_hub) else None
        alice, _bob = connected(alice_hub, bob_hub, team.bob)
        alice.close()
        assert (_stored_offers(bob_hub) if _has_file(bob_hub) else None) == before


def _has_file(hub):
    try:
        return bool(_stored_offers(hub))
    except httpx.HTTPStatusError:
        return False


def test_the_first_of_bobs_computers_is_taken_and_the_other_is_told(team, tmp_path):
    with _alice_hidden(team) as alice_hub, hubs(team.bob) as (bob_hub,):
        laptop = new_computer([alice_hub, bob_hub], bob_hub, tmp_path / "laptop")
        with hubs(laptop) as (laptop_hub,):
            alice = alice_hub.offer(team.bob, 90)
            on_phone = bob_hub.open({"accept": bob_hub.offered()["id"]})
            state(on_phone, "connected", timeout=25)
            on_laptop = laptop_hub.open({"accept": laptop_hub.offered()["id"]})
            assert state(on_laptop, "ended", timeout=25)["ended_because"] == "answered_elsewhere"
            alice.send(b"by the main gate")
            while (got := on_phone.recv(timeout=5)) != b"by the main gate":
                assert json.loads(got)["state"] == "connected"
