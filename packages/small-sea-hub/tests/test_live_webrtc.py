"""Two Hubs that can't reach each other with Iroh at all use WebRTC, and the app can't tell.

Each gives out an address where nobody listens, so neither can call the other.
"""

import json

import pytest

from live_test_support import festival, hubs, new_computer, state


@pytest.fixture(scope="module")
def team(minio_server_gen):
    with festival(minio_server_gen()) as people:
        yield people


def _hidden(*people):
    return hubs(*people, on_network=True, hidden=True)


def _next_message(socket):
    """Skip what the Hub says about the session itself."""
    while isinstance(got := socket.recv(timeout=10), str):
        assert json.loads(got)["state"] == "connected"
    return got


def test_they_connect_and_come_back_after_a_loss(team):
    with _hidden(team.alice, team.bob) as (alice_hub, bob_hub):
        alice = alice_hub.offer(team.bob, 90)
        bob = bob_hub.open({"accept": bob_hub.offered()["id"]})
        assert 0 < state(bob, "connected", timeout=25)["seconds_left"] < 90
        state(alice, "connected")
        alice.send(b"by the main gate")
        assert _next_message(bob) == b"by the main gate"

        with bob_hub.asleep():
            state(alice, "interrupted")
        state(alice, "connected", timeout=30)  # Bob did nothing
        state(bob, "interrupted")
        state(bob, "connected", timeout=30)
        alice.send(b"behind the stage")
        assert _next_message(bob) == b"behind the stage"

        alice.close()
        assert state(bob, "ended")["ended_because"] == "stopped_there"


def test_only_one_of_bobs_computers_is_let_in(team, tmp_path):
    with _hidden(team.alice, team.bob) as (alice_hub, bob_hub):
        laptop = new_computer([alice_hub, bob_hub], bob_hub, tmp_path / "laptop")
        with _hidden(laptop) as (laptop_hub,):
            alice = alice_hub.offer(team.bob, 90)
            on_phone = bob_hub.open({"accept": bob_hub.offered()["id"]})
            state(on_phone, "connected", timeout=25)
            on_laptop = laptop_hub.open({"accept": laptop_hub.offered()["id"]})
            assert state(on_laptop, "ended", timeout=25)["ended_because"] == "answered_elsewhere"
            alice.send(b"by the main gate")
            assert _next_message(on_phone) == b"by the main gate"
