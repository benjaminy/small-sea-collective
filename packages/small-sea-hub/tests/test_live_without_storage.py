"""What happens to a live session when nobody can reach storage.

Freezing MinIO stands in for a provider that has stopped answering. Two of
these tests wait 30 seconds for Iroh to give up on a silent connection.
"""

import pytest

from live_test_support import connected, festival, frozen, hubs, state, until


@pytest.fixture(scope="module")
def storage(minio_server_gen):
    return minio_server_gen()


@pytest.fixture(scope="module")
def team(storage):
    with festival(storage) as people:
        yield people


def test_sharing_goes_on_and_bob_can_come_back(team, storage):
    with hubs(team.alice, team.bob) as (alice_hub, bob_hub):
        alice, bob = connected(alice_hub, bob_hub, team.bob, seconds=90)
        with frozen(storage["process"]):
            alice.send(b"by the main gate")
            assert bob.recv(timeout=5) == b"by the main gate"
            with bob_hub.asleep():
                state(alice, "interrupted", timeout=40)
            state(bob, "connected")
            state(alice, "connected")
            alice.send(b"by the stage")
            assert bob.recv(timeout=5) == b"by the stage"
            alice.close()
            assert state(bob, "ended", timeout=2)["ended_because"] == "stopped_there"


def test_alice_hears_at_once_that_bob_stopped(team, storage):
    with hubs(team.alice, team.bob) as (alice_hub, bob_hub):
        alice, bob = connected(alice_hub, bob_hub, team.bob)
        with frozen(storage["process"]):
            bob.close()
            assert state(alice, "ended", timeout=2)["ended_because"] == "stopped_there"


def test_an_invitation_is_cleared_once_storage_is_back(team, storage):
    with hubs(team.alice, team.bob) as (alice_hub, bob_hub):
        alice, bob = connected(alice_hub, bob_hub, team.bob, seconds=200)
        with frozen(storage["process"]):
            with bob_hub.asleep():
                state(alice, "interrupted", timeout=40)
                alice.close()
                until(lambda: alice_hub.live() == [], "Alice's Hub stopped")
        # Iroh sometimes starts its 30-second wait for a silent computer again when Bob's wakes.
        assert state(bob, "ended", timeout=90)["ended_because"] == "offer_gone"
