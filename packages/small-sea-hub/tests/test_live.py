"""Two real Hub processes hold a live session for a test app.

Alice, Bob and Carol each have their own installation, and share a local MinIO
as their storage. The Hubs connect to each other over loopback.
"""

import json
import os
import time

import anyio
import httpx
import pytest
from small_sea_live import link
from small_sea_manager import live_offers, provisioning

from live_test_support import TEAM, connected, festival, hubs, state, until


@pytest.fixture(scope="module")
def team(minio_server_gen):
    with festival(minio_server_gen()) as people:
        yield people


@pytest.fixture(scope="module")
def running(team):
    with hubs(team.alice, team.bob, team.carol) as running:
        yield running


def test_bytes_pass_until_the_sender_stops(team, running):
    alice_hub, bob_hub, carol_hub = running
    alice, bob = connected(alice_hub, bob_hub, team.bob)
    assert carol_hub.live() == []
    alice.send(b"by the main gate")
    assert bob.recv(timeout=5) == b"by the main gate"

    bob.send(b"here I am")
    assert json.loads(bob.recv(timeout=5)) == {"not_sent": "receiving_only"}
    alice.send(b"x" * 1001)
    assert json.loads(alice.recv(timeout=5)) == {"not_sent": "too_big"}

    alice.close()
    assert state(bob, "ended")["ended_because"] == "stopped_there"
    until(lambda: alice_hub.live() == bob_hub.live() == [], "both lists are empty")


def test_an_app_that_dies_ends_its_session(team, running):
    alice_hub, bob_hub, _carol_hub = running
    alice, bob = connected(alice_hub, bob_hub, team.bob)
    alice.socket.close()  # as when its process is killed
    assert state(bob, "ended")["ended_because"] == "stopped_there"
    alice, bob = connected(alice_hub, bob_hub, team.bob)
    bob.socket.close()
    assert state(alice, "ended")["ended_because"] == "stopped_there"


def test_a_withdrawn_offer_disappears(team, running):
    alice_hub, bob_hub, _carol_hub = running
    alice = alice_hub.offer(team.bob, 60)
    offer = bob_hub.offered()
    alice.close()
    until(lambda: bob_hub.live() == [], "the offer went away")
    assert state(bob_hub.open({"accept": offer["id"]}), "ended")["ended_because"] == "no_such_offer"


def test_offers_to_people_outside_the_team_are_refused(team, running):
    alice_hub, _bob_hub, _carol_hub = running
    for to in ("00" * 16, team.alice.teammate_id):
        socket = alice_hub.open({"to": to, "until": time.time() + 60})
        assert state(socket, "ended")["ended_because"] == "not_a_teammate"
    assert state(alice_hub.offer(team.bob, -1), "ended")["ended_because"] == "time_ran_out"


def _stored_offers(hub):
    """This person's file of offers and replies, as anybody who can read her storage sees it."""
    alice = hub.person
    allocation = provisioning.derive_team_join_state(alice.root, alice.hex, TEAM)["allocation"]
    path = live_offers.live_path(provisioning.key_id_from_public(alice.key))
    return httpx.get(f"{allocation['url']}/{allocation['location']}/{path}").raise_for_status().content


def _dial_as(secret, offer, alice_key, session_id=None):
    """Answer an offer without a Hub, holding this device key. Return the code we're refused with,
    or None if nobody lets us in within a few seconds."""
    async def main():
        endpoint = await link.open_endpoint(secret, ["127.0.0.1:0", "[::1]:0"])
        try:
            with anyio.move_on_after(3):
                await link.dial(endpoint, alice_key, offer.addresses, session_id or bytes.fromhex(offer.id))
                return "let in"
        except link.Closed as closed:
            return closed.code
        finally:
            await endpoint.close()

    return anyio.run(main)


def _open_as(person, alice, payload):
    offers, _replies = live_offers.unseal(person.root, person.hex, TEAM, payload,
                                          sender=alice.key, sender_teammate_id=bytes.fromhex(alice.teammate_id))
    return offers


def test_only_the_invited_teammate_can_read_or_answer_an_offer(team, running):
    alice_hub, _bob_hub, carol_hub = running
    alice = alice_hub.offer(team.carol, 60)
    carol_hub.offered()
    payload = _stored_offers(alice_hub)
    # The file names Alice's computer, but not the people or the recipient's computer.
    carol = team.carol
    for secret in (carol.teammate_id, carol.key.hex(), provisioning.key_id_from_public(carol.key).hex(),
                   team.alice.teammate_id):
        assert secret.encode() not in payload
    assert _open_as(team.bob, team.alice, payload) == []

    # Suppose that Carol shows the offer to Bob and to a stranger.
    (offer,) = _open_as(carol, team.alice, payload)
    assert _dial_as(team.bob.secret, offer, team.alice.key) == link.REFUSED
    assert _dial_as(os.urandom(32), offer, team.alice.key) == link.REFUSED
    assert alice_hub.live()[0]["state"] == "offered"

    # An answer to one session doesn't work for another.
    assert _dial_as(carol.secret, offer, team.alice.key, session_id=os.urandom(32)) == link.REFUSED
    second = alice_hub.offer(team.carol, 60)
    until(lambda: len(carol_hub.live()) == 2, "the second offer arrived")
    other = next(o for o in _open_as(carol, team.alice, _stored_offers(alice_hub)) if o.id != offer.id)
    assert _dial_as(carol.secret, other, team.alice.key, bytes.fromhex(offer.id)) == link.REFUSED
    alice.close()
    second.close()


def test_the_computer_that_answered_may_come_back(team, running):
    alice_hub, bob_hub, _carol_hub = running
    alice, _bob = connected(alice_hub, bob_hub, team.bob)
    (offer,) = _open_as(team.bob, team.alice, _stored_offers(alice_hub))
    assert _dial_as(team.bob.secret, offer, team.alice.key) == "let in"
    alice.close()
    until(lambda: alice_hub.live() == [], "the session ended")
    assert _dial_as(team.bob.secret, offer, team.alice.key) != "let in"


def test_the_stored_file_keeps_nothing_of_an_ended_session(team, running):
    alice_hub, bob_hub, _carol_hub = running
    alice, _bob = connected(alice_hub, bob_hub, team.bob)
    assert json.loads(_stored_offers(alice_hub))["body"]["envelopes"]
    alice.close()
    until(lambda: not json.loads(_stored_offers(alice_hub))["body"]["envelopes"], "the envelopes are gone")


@pytest.mark.parametrize("bob_clock", [-300, 300])
def test_both_stop_on_time_when_their_clocks_disagree(team, bob_clock):
    with hubs(team.alice, team.bob, bob_clock=bob_clock) as (alice_hub, bob_hub):
        alice, bob = connected(alice_hub, bob_hub, team.bob, seconds=4)
        started = time.monotonic()
        alice.send(b"by the main gate")
        assert bob.recv(timeout=5) == b"by the main gate"
        for socket in (alice, bob):
            assert state(socket, "ended")["ended_because"] == "time_ran_out"
        assert time.monotonic() - started < 6


def test_bob_stops_on_time_even_if_he_is_cut_off(team):
    with hubs(team.alice, team.bob, bob_clock=-300) as (alice_hub, bob_hub):
        _alice, bob = connected(alice_hub, bob_hub, team.bob, seconds=4)
        alice_hub.process.kill()  # says nothing to Bob
        assert state(bob, "ended", timeout=6)["ended_because"] == "time_ran_out"


def _files_holding(root, *needles):
    return {str(f.relative_to(root)) for f in root.rglob("*") if f.is_file()
            for data in [f.read_bytes()] if any(n in data for n in needles)}


def test_what_is_left_afterwards(team, running):
    """Bob's computer and Alice's storage after a session, and what a saved copy of the offer tells a thief."""
    alice_hub, bob_hub, _carol_hub = running
    alice, bob = connected(alice_hub, bob_hub, team.bob)
    kept_by_storage = _stored_offers(alice_hub)
    alice.send(b"by the main gate")
    assert bob.recv(timeout=5) == b"by the main gate"
    (offer,) = _open_as(team.bob, team.alice, kept_by_storage)
    alice.close()
    until(lambda: bob_hub.live() == [], "the session ended")
    traces = (b"by the main gate", offer.id.encode(), bytes.fromhex(offer.id), offer.addresses[0].encode())
    assert _files_holding(team.bob.root, *traces) == set()
    assert _files_holding(team.alice.root, *traces) == set()
    # Somebody who saved the file, and takes Bob's disk later, reads the offer. It holds no position.
    assert _open_as(team.bob, team.alice, kept_by_storage) == [offer]


def test_a_removal_ends_sessions_and_hides_offers(team):
    """Last, because it changes the team."""
    with hubs(team.alice, team.bob) as (alice_hub, bob_hub):
        alice, bob = connected(alice_hub, bob_hub, team.bob)
        unanswered = alice_hub.offer(team.bob, 60)
        until(lambda: len(bob_hub.live()) == 2, "the second offer arrived")
        second = next(o for o in _open_as(team.bob, team.alice, _stored_offers(alice_hub))
                      if o.id == next(s["id"] for s in bob_hub.live() if s["state"] == "offered"))
        from_bob = bob_hub.offer(team.alice, 60)
        state(from_bob, "offered")
        bobs_offer = alice_hub.offered()

        provisioning.remove_teammate(team.alice.root, team.alice.hex, TEAM, team.bob.teammate_id)
        assert _dial_as(team.bob.secret, second, team.alice.key) != "let in"
        for socket in (alice, unanswered):
            assert state(socket, "ended")["ended_because"] == "removed"
        assert alice_hub.live() == []
        answer = alice_hub.open({"accept": bobs_offer["id"]})
        assert state(answer, "ended")["ended_because"] == "no_such_offer"
        assert state(bob, "ended")["ended_because"] == "stopped_there"
        assert state(alice_hub.offer(team.bob, 60), "ended")["ended_because"] == "not_a_teammate"
