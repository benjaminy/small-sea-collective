"""The setting that lets teammates' computers reach this one.

On a Mac these Hubs run in a sandbox that keeps them off the real network, but
they can still be reached at this computer's own address there.
"""

import contextlib
import ipaddress
import socket
from dataclasses import replace
from urllib.parse import urlparse

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from small_sea_live import link

from live_test_support import Hub, connected, festival
from test_live import _dial_as, _open_as, _stored_offers


@pytest.fixture(scope="module")
def team(minio_server_gen):
    with festival(minio_server_gen()) as people:
        yield people


@contextlib.contextmanager
def _hubs(team, on_network):
    with contextlib.ExitStack() as stack:
        running = []
        for person in (team.alice, team.bob):
            running.append(Hub(person, on_network=on_network))
            stack.callback(running[-1].stop)
        yield running


def _offered_addresses(team, alice_hub):
    (offer,) = _open_as(team.bob, team.alice, _stored_offers(alice_hub))
    return offer, {ipaddress.ip_address(a.rsplit(":", 1)[0].strip("[]")) for a in offer.addresses}


def test_other_computers_cannot_reach_us_unless_we_say_so(team):
    with _hubs(team, on_network=False) as (alice_hub, bob_hub):
        alice, _bob = connected(alice_hub, bob_hub, team.bob)
        _offer, addresses = _offered_addresses(team, alice_hub)
        assert addresses and all(a.is_loopback for a in addresses)
        alice.close()


def test_on_the_network_strangers_get_nothing_and_the_hub_itself_stays_private(team):
    with _hubs(team, on_network=True) as (alice_hub, bob_hub):
        alice, bob = connected(alice_hub, bob_hub, team.bob)
        alice.send(b"by the main gate")
        assert bob.recv(timeout=5) == b"by the main gate"
        offer, addresses = _offered_addresses(team, alice_hub)
        if not addresses:
            pytest.skip("this computer isn't on a network")
        assert not any(a.is_loopback for a in addresses)
        own = next(str(a) for a in addresses if a.version == 4)

        # Somebody on the same Wi-Fi knows her address and key, and even the session's ID.
        port = next(address.rsplit(":", 1)[1] for address in offer.addresses if address.startswith(own))
        stranger = Ed25519PrivateKey.generate().private_bytes_raw()
        here = replace(offer, addresses=[f"127.0.0.1:{port}"])
        assert _dial_as(stranger, here, team.alice.key) == link.REFUSED
        # Where the app talks to the Hub, nobody else on the network gets an answer.
        with pytest.raises(OSError):
            socket.create_connection((own, urlparse(str(alice_hub.http.base_url)).port), timeout=2)
        alice.send(b"by the stage")
        assert bob.recv(timeout=5) == b"by the stage"
        log = (team.alice.root / "Logging" / "small_sea_hub.log").read_text()
        assert f"Live session {offer.id[:8]} goes over " in log and own not in log
