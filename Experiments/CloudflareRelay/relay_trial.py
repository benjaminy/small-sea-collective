"""Send small messages between two WebRTC peers through a TURN relay, and time them.

    .venv/bin/python Experiments/CloudflareRelay/relay_trial.py

needs Docker. It runs the peers and a relay (coturn) in a Docker network that
can't reach anything else. Nothing here touches the Hub.

    uv run Experiments/CloudflareRelay/relay_trial.py --cloudflare KEY_FILE

runs the peers on this computer instead, and sends their traffic through
Cloudflare. KEY_FILE lives outside the repository and holds
{"key_id": "...", "api_token": "..."}. Don't print it or commit it.
"""

# /// script
# requires-python = ">=3.12"
# dependencies = ["aiortc==1.18.0"]
# ///

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import pathlib
import secrets
import statistics
import subprocess
import tempfile
import time
import urllib.request

PINGS = 100
MESSAGE = b"x" * 100  # about the size of a position
IMAGE = "small-sea-relay-trial"
UDP, TCP, TLS = "turn:{}:3478?transport=udp", "turn:{}:{}?transport=tcp", "turns:{}:{}?transport=tcp"


# Two peers


class NoConnection(Exception):
    pass


async def connect(alice_relay, bob_relay):
    """Two connected peers in one process, and a channel from each.

    A peer that has a relay uses nothing else. So whenever either has one,
    every message goes through it.
    """
    from aiortc import RTCConfiguration, RTCIceServer, RTCIceTransportPolicy, RTCPeerConnection

    def peer(relay):
        if relay is None:
            return RTCPeerConnection(RTCConfiguration(iceServers=[]))
        return RTCPeerConnection(RTCConfiguration(
            iceServers=[RTCIceServer(**relay)], iceTransportPolicy=RTCIceTransportPolicy.RELAY))

    alice, bob = peer(alice_relay), peer(bob_relay)
    ours, theirs = alice.createDataChannel("trial"), asyncio.get_running_loop().create_future()
    opened = asyncio.Event()
    ours.on("open", opened.set)
    bob.on("datachannel", theirs.set_result)
    try:
        async with asyncio.timeout(20):
            await alice.setLocalDescription(await alice.createOffer())
            await bob.setRemoteDescription(alice.localDescription)
            await bob.setLocalDescription(await bob.createAnswer())
            await alice.setRemoteDescription(bob.localDescription)
            await opened.wait()
            return alice, bob, ours, await theirs
    except Exception as exn:
        await asyncio.gather(alice.close(), bob.close())
        raise NoConnection(repr(exn)) from exn


def path_of(peer) -> str:
    """How this peer reaches the other: the kinds of address at its own end and at the far end."""
    ice = peer.sctp.transport.transport._connection  # aiortc has no public way to ask
    pair = ice._nominated[1]
    return f"{pair.local_candidate.type} → {pair.remote_candidate.type}"


async def trial(name, alice_relay, bob_relay):
    started = time.perf_counter()
    try:
        alice, bob, ours, theirs = await connect(alice_relay, bob_relay)
    except NoConnection as exn:
        print(f"{name:44} didn't connect: {exn}")
        return
    took = time.perf_counter() - started
    answers = asyncio.Queue()
    theirs.on("message", theirs.send)
    ours.on("message", answers.put_nowait)
    times = []
    try:
        async with asyncio.timeout(60):
            for _ in range(PINGS):
                sent = time.perf_counter()
                ours.send(MESSAGE)
                assert await answers.get() == MESSAGE
                times.append(1000 * (time.perf_counter() - sent))
        times.sort()
        print(f"{name:44} connected in {took:4.1f} s, there and back {statistics.median(times):6.1f} ms "
              f"(slowest {times[-1]:.0f}), alice {path_of(alice)}, bob {path_of(bob)}")
    finally:
        await asyncio.gather(alice.close(), bob.close())


async def expiry(name, relay, seconds):
    """Send a message each second, and say when they stop arriving."""
    try:
        alice, bob, ours, theirs = await connect(relay, relay)
    except NoConnection as exn:
        print(f"{name:44} didn't connect: {exn}")
        return
    started, last, states = time.monotonic(), 0.0, []

    def arrived(_message):
        nonlocal last
        last = time.monotonic() - started

    theirs.on("message", arrived)
    alice.on("connectionstatechange", lambda: states.append(
        f"{alice.connectionState} at {time.monotonic() - started:.0f} s"))
    while time.monotonic() - started < seconds and ours.readyState == "open":
        ours.send(MESSAGE)
        await asyncio.sleep(1)
    print(f"{name:44} last message arrived at {last:.0f} s of {time.monotonic() - started:.0f}. "
          f"Alice's side: {', '.join(states) or 'still connected'}")
    await asyncio.gather(alice.close(), bob.close())


async def all_trials(relay_at, short_lived, watch_seconds):
    """`relay_at(url)` gives a relay reached that way."""
    print(f"{PINGS} messages of {len(MESSAGE)} bytes in each trial")
    watching = asyncio.create_task(expiry("the password expires", short_lived, watch_seconds))
    await trial("no relay", None, None)
    await trial("both have one", relay_at(UDP), relay_at(UDP))
    await trial("only alice has one", relay_at(UDP), None)
    await trial("only bob has one", None, relay_at(UDP))
    await trial("both, over TCP", relay_at(TCP), relay_at(TCP))
    await trial("both, over TLS", relay_at(TLS), relay_at(TLS))
    await watching


# A relay on this computer


def _password(secret, seconds):
    """What coturn calls a time-limited credential. Cloudflare makes ours for us."""
    username = f"{int(time.time()) + seconds}:trial"
    return username, base64.b64encode(hmac.digest(secret.encode(), username.encode(), hashlib.sha1)).decode()


def _local_relay(host, secret, seconds):
    def relay_at(url):
        username, credential = _password(secret, seconds)
        return {"urls": url.format(host, 5349 if url is TLS else 3478), "username": username, "credential": credential}
    return relay_at


async def in_the_container():
    secret = pathlib.Path("/trial/secret").read_text()
    await all_trials(_local_relay("relay", secret, 600), _local_relay("short-relay", secret, 10)(UDP), 45)


def local():
    def docker(*args, **more):
        return subprocess.run(["docker", *args], check=True, text=True, **more)

    dockerfile = "FROM python:3.12-slim\nRUN pip install -q --root-user-action=ignore aiortc==1.18.0\n"
    docker("build", "-q", "-t", IMAGE, "-", input=dockerfile, stdout=subprocess.DEVNULL)
    tag = f"relay-trial-{secrets.token_hex(4)}"
    with tempfile.TemporaryDirectory() as folder:
        secret = secrets.token_hex(16)
        (pathlib.Path(folder) / "secret").write_text(secret)
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=relay",
                        "-addext", "subjectAltName=DNS:relay", "-keyout", f"{folder}/key.pem",
                        "-out", f"{folder}/cert.pem"], check=True, capture_output=True)
        (pathlib.Path(folder) / "key.pem").chmod(0o644)  # coturn runs as nobody; this key is for one trial
        docker("network", "create", "--internal", tag, stdout=subprocess.DEVNULL)
        try:
            for name, more in (("relay", []), ("short-relay", ["--max-allocate-lifetime=12"])):
                docker("run", "-d", "--rm", "--name", f"{tag}-{name}", "--network", tag, "--network-alias", name,
                       "-v", f"{folder}:/trial:ro", "coturn/coturn:latest", "-n", "--log-file=stdout", "--no-cli",
                       "--use-auth-secret", f"--static-auth-secret={secret}", "--realm=trial",
                       "--cert=/trial/cert.pem", "--pkey=/trial/key.pem", *more, stdout=subprocess.DEVNULL)
            time.sleep(2)
            docker("run", "--rm", "--network", tag, "-v", f"{folder}:/trial:ro", "-e", "SSL_CERT_FILE=/trial/cert.pem",
                   "-v", f"{pathlib.Path(__file__).resolve()}:/relay_trial.py:ro", IMAGE,
                   "python", "-u", "/relay_trial.py", "--in-the-container")
        finally:
            subprocess.run(["docker", "rm", "-f", f"{tag}-relay", f"{tag}-short-relay"], capture_output=True)
            subprocess.run(["docker", "network", "rm", tag], capture_output=True)


# Cloudflare's relay


def _cloudflare_password(key, seconds):
    request = urllib.request.Request(
        f"https://rtc.live.cloudflare.com/v1/turn/keys/{key['key_id']}/credentials/generate-ice-servers",
        data=json.dumps({"ttl": seconds}).encode(),
        headers={"Authorization": f"Bearer {key['api_token']}", "Content-Type": "application/json",
                 "User-Agent": "relay-trial"})
    with urllib.request.urlopen(request, timeout=20) as response:
        servers = json.load(response)["iceServers"]
    return next(s for s in servers if "username" in s)


async def cloudflare(key_file):
    key = json.loads(pathlib.Path(key_file).read_text())

    def relay_at(url, seconds=600):
        found = _cloudflare_password(key, seconds)
        # Ports 80 and 443 are the ones that a strict network is likeliest to allow.
        return {"urls": url.format("turn.cloudflare.com", 443 if url is TLS else 80),
                "username": found["username"], "credential": found["credential"]}

    await all_trials(relay_at, relay_at(UDP, 30), 75)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cloudflare", metavar="KEY_FILE")
    parser.add_argument("--in-the-container", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.in_the_container:
        asyncio.run(in_the_container())
    elif args.cloudflare:
        asyncio.run(cloudflare(args.cloudflare))
    else:
        local()
