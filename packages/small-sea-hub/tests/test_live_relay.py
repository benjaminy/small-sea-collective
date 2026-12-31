"""Two Hubs whose only way to connect is a relay, which one of the two people brings.

These use a local coturn, in Docker. To use Cloudflare's relay instead, point
SMALL_SEA_REAL_PROVIDERS at a file that holds [cloudflare_turn], as
small_sea_hub/relay.py describes.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import os
import time

import httpx
import pytest
from live_test_support import festival, hubs, state
from small_sea_hub import relay
from small_sea_hub.relay import MOST_SECONDS, Relay
from test_support import coturn_running


@pytest.fixture(scope="module")
def relay_file(tmp_path_factory):
    if "SMALL_SEA_REAL_PROVIDERS" in os.environ:
        yield os.environ["SMALL_SEA_REAL_PROVIDERS"]
        return
    path = tmp_path_factory.mktemp("relay") / "relay.toml"
    with coturn_running() as (port, secret):
        path.write_text(f'[turn]\nurls = ["stun:127.0.0.1:{port}", "turn:127.0.0.1:{port}?transport=udp"]\n'
                        f'secret = "{secret}"\n')
        yield path


@pytest.mark.parametrize("who", ["alice", "bob"])
def test_one_persons_relay_is_enough(minio_server_gen, relay_file, who):
    with festival(minio_server_gen()) as team, hubs(
            team.alice, team.bob, on_network=True, relay_only=True, relays={who: relay_file}) as (alice_hub, bob_hub):
        alice = alice_hub.offer(team.bob, 90)
        bob = bob_hub.open({"accept": bob_hub.offered()["id"]})
        started = time.monotonic()
        state(bob, "connected", timeout=60)
        print(f"{who}'s relay: connected {time.monotonic() - started:.1f} s after Bob accepted")
        state(alice, "connected")
        alice.send(b"by the main gate")
        while isinstance(got := bob.recv(timeout=10), str):
            assert json.loads(got)["state"] == "connected"
        assert got == b"by the main gate"
        for person in (team.alice, team.bob):
            log = (person.root / "Logging" / "small_sea_hub.log").read_text()
            assert "goes over a relay, by WebRTC" in log
            assert "aioice" not in log and "httpx" not in log  # they log addresses and key IDs
        alice.close()
        assert state(bob, "ended")["ended_because"] == "stopped_there"


def test_a_relay_that_does_not_answer_does_not_stop_a_direct_connection(minio_server_gen, tmp_path):
    path = tmp_path / "relay.toml"
    path.write_text('[turn]\nurls = ["turn:127.0.0.1:9?transport=udp"]\nsecret = "s"\n')
    with festival(minio_server_gen()) as team, hubs(
            team.alice, team.bob, on_network=True, hidden=True, relays={"alice": path}) as (alice_hub, bob_hub):
        alice = alice_hub.offer(team.bob, 90)
        state(bob_hub.open({"accept": bob_hub.offered()["id"]}), "connected", timeout=40)
        alice.close()


def _file(tmp_path, text):
    path = tmp_path / "relay.toml"
    path.write_text(text)
    return Relay(str(path))


def test_our_own_relays_password_says_when_it_expires(tmp_path):
    ours = _file(tmp_path, '[turn]\nurls = ["stun:r:1", "turn:r:1"]\nsecret = "s"\n')
    stun, turn = asyncio.run(ours.with_password(600))
    assert stun == {"urls": ["stun:r:1"]} and turn["urls"] == ["turn:r:1"]
    assert abs(int(turn["username"].split(":")[0]) - time.time() - 600) < 5
    assert base64.b64decode(turn["credential"]) == hmac.digest(b"s", turn["username"].encode(), hashlib.sha1)


def test_cloudflare_is_asked_for_no_more_than_it_allows(tmp_path, monkeypatch):
    asked = []

    def answer(request):
        asked.append(json.loads(request.content))
        return httpx.Response(201, json={"iceServers": [
            {"urls": ["stun:c:3478"]},
            {"urls": ["turn:c:3478?transport=udp", "turn:c:3478?transport=tcp", "turns:c:5349?transport=tcp",
                      "turn:c:80?transport=tcp", "turns:c:443?transport=tcp"], "username": "u", "credential": "p"}]})

    client = httpx.AsyncClient
    monkeypatch.setattr(relay.httpx, "AsyncClient",
                        lambda **more: client(transport=httpx.MockTransport(answer), **more))
    cloudflare = _file(tmp_path, '[cloudflare_turn]\nkey_id = "k"\napi_token = "t"\n')
    servers = asyncio.run(cloudflare.with_password(10 * MOST_SECONDS))
    assert asked == [{"ttl": MOST_SECONDS}]
    assert servers == [{"urls": ["stun:c:3478"]}, {
        "urls": ["turn:c:3478?transport=udp", "turns:c:443?transport=tcp", "turn:c:80?transport=tcp"],
        "username": "u", "credential": "p"}]


@pytest.mark.parametrize("text", ["", "[turn]\nurls = []\n", '[turn]\n[cloudflare_turn]\n'])
def test_a_file_without_one_whole_relay_is_refused(tmp_path, text):
    with pytest.raises(ValueError):
        _file(tmp_path, text)
