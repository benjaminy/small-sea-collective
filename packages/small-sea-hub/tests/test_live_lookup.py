"""Two Hubs that can only connect by asking a server for their public addresses, as behind home routers.

The server here is a few lines of Python. Real routers differ, and only a
trial between real networks can say how often this is enough.
"""

import contextlib
import logging
import socket
import threading

import pytest
from aioice import stun
from live_test_support import festival, hubs, state
from small_sea_hub.relay import configured_lookup


@contextlib.contextmanager
def lookup_running():
    """Tell whoever asks which address they asked from. Yields the server's URL."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server:
        server.bind(("127.0.0.1", 0))
        server.settimeout(0.2)
        done = threading.Event()

        def serve():
            while not done.is_set():
                with contextlib.suppress(TimeoutError):
                    data, asker = server.recvfrom(2000)
                    question = stun.parse_message(data)
                    if question.message_class == stun.Class.REQUEST:
                        answer = stun.Message(message_method=stun.Method.BINDING, message_class=stun.Class.RESPONSE,
                                              transaction_id=question.transaction_id)
                        answer.attributes["XOR-MAPPED-ADDRESS"] = asker
                        server.sendto(bytes(answer), asker)

        thread = threading.Thread(target=serve)
        thread.start()
        try:
            yield f"stun:127.0.0.1:{server.getsockname()[1]}"
        finally:
            done.set()
            thread.join()


def _log(person):
    return (person.root / "Logging" / "small_sea_hub.log").read_text()


# How many invitations Alice's Hub should need. If only Bob has a lookup, it learns of his from the reply.
@pytest.mark.parametrize("who, invitations", [(("alice",), 1), (("bob",), 2), (("alice", "bob"), 1)])
def test_an_address_lookup_is_enough_without_a_relay(minio_server_gen, who, invitations):
    with festival(minio_server_gen()) as team, lookup_running() as url, hubs(
            team.alice, team.bob, on_network=True, must_ask=True, lookups=dict.fromkeys(who, url)) as (alice_hub, bob_hub):
        alice = alice_hub.offer(team.bob, 90)
        bob = bob_hub.open({"accept": bob_hub.offered()["id"]})
        state(bob, "connected", timeout=60)
        state(alice, "connected")
        before = _log(team.alice).split("goes over")[0]
        assert before.count("is ready for WebRTC") == invitations
        assert "without a relay, and knows our public address" in before
        alice.close()


def test_without_a_lookup_those_two_cannot_connect(minio_server_gen):
    """Otherwise the test above would show nothing."""
    with festival(minio_server_gen()) as team, hubs(
            team.alice, team.bob, on_network=True, must_ask=True) as (alice_hub, bob_hub):
        alice = alice_hub.offer(team.bob, 90)
        bob = bob_hub.open({"accept": bob_hub.offered()["id"]})
        with pytest.raises(TimeoutError):
            state(bob, "connected", timeout=25)
        assert "and doesn't know our public address" in _log(team.bob)
        alice.close()


def test_a_lookup_that_is_not_a_url_is_left_out(caplog):
    log = logging.getLogger("test")
    assert configured_lookup("", log) == [] and not caplog.records
    assert configured_lookup("stun:s.example:3478", log) == [{"urls": ["stun:s.example:3478"]}]
    assert configured_lookup("turn:s.example:3478", log) == configured_lookup("s.example", log) == []
    assert len(caplog.records) == 2
