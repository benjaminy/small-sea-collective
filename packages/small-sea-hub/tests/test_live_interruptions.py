"""What happens to a live session when one of the computers drops out.

Freezing a Hub's process stands in for a computer that is asleep or out of
range. Iroh takes 30 seconds to give up on a silent connection, so two of these
tests take longer than that.
"""

import time

import pytest

from live_test_support import connected, festival, hubs, new_computer, state, until


@pytest.fixture(scope="module")
def team(minio_server_gen):
    with festival(minio_server_gen()) as people:
        yield people


def test_sharing_resumes_when_the_sender_comes_back(team):
    with hubs(team.alice, team.bob) as (alice_hub, bob_hub):
        alice, bob = connected(alice_hub, bob_hub, team.bob, seconds=90)
        with alice_hub.asleep():
            report = state(bob, "interrupted", timeout=40)
            assert 0 < report["seconds_left"] < 65
        assert 0 < state(bob, "connected")["seconds_left"] < 65
        until(lambda: alice_hub.live()[0]["state"] == "connected", "Alice's Hub let Bob's back in")
        alice.send(b"by the main gate")
        assert bob.recv(timeout=5) == b"by the main gate"
        assert bob_hub.live()[0]["state"] == "connected"


def test_stopping_while_the_other_is_away(team, tmp_path):
    with hubs(team.alice, team.bob) as (alice_hub, bob_hub):
        laptop = new_computer([alice_hub, bob_hub], bob_hub, tmp_path / "laptop")
        with hubs(laptop) as (laptop_hub,):
            alice, bob = connected(alice_hub, bob_hub, team.bob, seconds=90)
            answer = laptop_hub.open({"accept": laptop_hub.offered()["id"]})
            assert state(answer, "ended")["ended_because"] == "answered_elsewhere"
            with bob_hub.asleep():
                state(alice, "interrupted", timeout=40)
                # The laptop can't take over: Bob's phone may come back.
                answer = laptop_hub.open({"accept": laptop_hub.offered()["id"]})
                assert state(answer, "ended")["ended_because"] == "answered_elsewhere"
                alice.close()
                until(lambda: alice_hub.live() == [], "Alice's Hub stopped")
            # Alice's offer has gone from her storage, which is how Bob's Hub finds out.
            assert state(bob, "ended", timeout=25)["ended_because"] == "stopped_there"


def test_a_sender_that_sleeps_past_the_end_sends_nothing_more(team):
    with hubs(team.alice, team.bob) as (alice_hub, bob_hub):
        alice, bob = connected(alice_hub, bob_hub, team.bob, seconds=4)
        with alice_hub.asleep():
            assert state(bob, "ended", timeout=6)["ended_because"] == "time_ran_out"
            alice.send(b"by the main gate")  # waits in the Hub's queue
            time.sleep(1)
        assert state(alice, "ended")["ended_because"] == "time_ran_out"
        assert alice_hub.live() == []
