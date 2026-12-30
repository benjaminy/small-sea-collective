"""Send small messages between two WebRTC peers through a TURN relay, and time them.

    python3 Experiments/CloudflareRelay/relay_trial.py

needs Docker. Alice, Bob and a relay (coturn) each get a container, in a Docker
network that can't reach anything else. In some trials a firewall blocks all
UDP to and from one of them. Nothing here touches the Hub.

    python3 Experiments/CloudflareRelay/relay_trial.py --cloudflare /path/to/providers.toml

lets the containers reach the internet, and uses Cloudflare's relay. The file
is the one that Experiments/real_providers uses, outside the repository. It
needs the two values that Cloudflare shows for a new TURN app:

    [cloudflare_turn]
    key_id = "..."     # the Turn Token ID
    api_token = "..."  # shown only once

Each run ends by watching what happens after a password expires. That can take
ten minutes with Cloudflare, so --only trials leaves it out, and --only expiry
does nothing else.
"""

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
import tomllib
import urllib.request
from typing import NamedTuple

PINGS = 100
MESSAGE = b"x" * 100  # about the size of a position
CONNECT_SECONDS = 12
QUIET_SECONDS = 150  # after a password expires, how long to wait for aiortc to notice that nothing arrives
IMAGE = "small-sea-relay-trial"
UDP, TCP, TLS = "turn:{}:{}?transport=udp", "turn:{}:{}?transport=tcp", "turns:{}:{}?transport=tcp"


class Trial(NamedTuple):
    name: str
    alice: str | None = None  # how Alice reaches the relay, if she has a password for it
    bob: str | None = None
    blocked: tuple = ()  # who can't send or receive UDP
    stun: bool = True  # may someone without a password ask for their public address?


TRIALS = [
    Trial("no relay"),
    Trial("both have a password", UDP, UDP),
    Trial("both, over TCP", TCP, TCP),
    Trial("both, over TLS", TLS, TLS),
    Trial("only alice", UDP, None),
    Trial("only bob", None, UDP),
    Trial("only alice, no STUN", UDP, None, stun=False),
    Trial("only bob, no STUN", None, UDP, stun=False),
    Trial("bob blocked: no relay", None, None, ("bob",)),
    Trial("alice blocked: only alice", TLS, None, ("alice",)),
    Trial("alice blocked: only bob", None, UDP, ("alice",)),
    Trial("alice blocked: both", TLS, UDP, ("alice",)),
    Trial("bob blocked: only alice", UDP, None, ("bob",)),
    Trial("bob blocked: only bob", None, TLS, ("bob",)),
    Trial("bob blocked: both", UDP, TLS, ("bob",)),
    Trial("both blocked: only alice", TLS, None, ("alice", "bob")),
    Trial("both blocked: both", TLS, TLS, ("alice", "bob")),
]


# Two peers. They swap their offer and answer over TCP, where the Hubs would use storage.


def peer(relay, stun):
    """Someone with a relay uses nothing else, so if either has one, every message goes through it.

    Someone without can still ask a server for their own public address, which takes no password.
    """
    from aiortc import RTCConfiguration, RTCIceServer, RTCIceTransportPolicy, RTCPeerConnection

    if relay is None:
        return RTCPeerConnection(RTCConfiguration(iceServers=[RTCIceServer(urls=stun)] if stun else []))
    return RTCPeerConnection(RTCConfiguration(
        iceServers=[RTCIceServer(**relay)], iceTransportPolicy=RTCIceTransportPolicy.RELAY))


def block_udp(blocked):
    for chain, where in (("INPUT", "-s"), ("OUTPUT", "-d")):
        subprocess.run(["iptables", "-F", chain], check=True)
        if blocked:  # Docker's name server is on loopback
            subprocess.run(["iptables", "-A", chain, "-p", "udp", "!", where, "127.0.0.0/8", "-j", "DROP"], check=True)


def path_of(peer) -> str:
    """How this peer reaches the other: the kinds of address at its own end and at the far end."""
    pair = peer.sctp.transport.transport._connection._nominated.get(1)  # aiortc has no public way to ask
    return f"{pair.local_candidate.type} → {pair.remote_candidate.type}" if pair else "none"


async def say(writer, what):
    writer.write(json.dumps(what).encode() + b"\n")
    await writer.drain()


async def hear(reader):
    return json.loads(await reader.readline())


def described(description):
    return {"type": description.type, "sdp": description.sdp}


async def bob():
    """Answer each of Alice's offers, and send back whatever arrives."""
    from aiortc import RTCSessionDescription

    while True:
        try:
            reader, writer = await asyncio.open_connection("alice", 9000, limit=2**20)
        except OSError:
            await asyncio.sleep(0.2)
            continue
        with_alice = await hear(reader)
        if with_alice is None:
            return
        block_udp(with_alice["blocked"])
        me = peer(with_alice["relay"], with_alice["stun"])
        me.on("datachannel", lambda channel: channel.on("message", channel.send))
        await me.setRemoteDescription(RTCSessionDescription(**with_alice["offer"]))
        await me.setLocalDescription(await me.createAnswer())
        await say(writer, described(me.localDescription))
        await hear(reader)  # she has finished
        await say(writer, path_of(me))
        await me.close()
        writer.close()


class Alice:
    """She runs the trials, so she makes the passwords, including any for Bob."""

    def __init__(self, stun):
        self.stun, self.callers = stun, asyncio.Queue()

    async def run(self, trial, relays, use):
        """Connect, and let `use(channel, her peer)` send messages.

        Return what it returned, or None if they never connected, and how each side says it reaches the other.
        """
        from aiortc import RTCSessionDescription

        block_udp("alice" in trial.blocked)
        reader, writer = await self.callers.get()
        stun = self.stun if trial.stun else None
        me = peer(relays[0], stun)
        channel, opened = me.createDataChannel("trial"), asyncio.Event()
        channel.on("open", opened.set)
        used = None
        try:
            async with asyncio.timeout(CONNECT_SECONDS):
                await me.setLocalDescription(await me.createOffer())
            await say(writer, {"offer": described(me.localDescription), "relay": relays[1], "stun": stun,
                               "blocked": "bob" in trial.blocked})
            answer = await hear(reader)
            async with asyncio.timeout(CONNECT_SECONDS):
                await me.setRemoteDescription(RTCSessionDescription(**answer))
                await opened.wait()
        except TimeoutError:
            pass
        else:
            used = await use(channel, me)
        await say(writer, "finished")
        bobs_path = await hear(reader)
        hers = path_of(me)
        await me.close()
        writer.close()
        return used, hers, bobs_path


async def pings(channel, _me):
    """Return how long each message took. There are fewer than PINGS if they stopped coming back."""
    answers, times = asyncio.Queue(), []
    channel.on("message", answers.put_nowait)
    try:
        async with asyncio.timeout(60):
            for _ in range(PINGS):
                sent = time.perf_counter()
                channel.send(MESSAGE)
                assert await answers.get() == MESSAGE
                times.append(1000 * (time.perf_counter() - sent))
    except TimeoutError:
        pass
    return times


async def all_trials(relay_at, short_lived, lasts, watch_seconds, stun, only):
    """`relay_at(url)` gives a relay reached that way, and `short_lived()` one whose password lasts `lasts` seconds."""
    alice = Alice(stun)

    async def called(reader, writer):
        alice.callers.put_nowait((reader, writer))

    async with await asyncio.start_server(called, "0.0.0.0", 9000, limit=2**20):
        print(f"{PINGS} messages of {len(MESSAGE)} bytes in each trial. The names say who has a password.")
        for trial in () if only == "expiry" else TRIALS:
            relays = [url and relay_at(url) for url in (trial.alice, trial.bob)]
            times, hers, bobs = await alice.run(trial, relays, pings)
            if times is None:
                print(f"{trial.name:28} didn't connect")
            elif len(times) < PINGS:
                print(f"{trial.name:28} connected, but only {len(times)} messages came back, alice {hers}, bob {bobs}")
            else:
                print(f"{trial.name:28} there and back {statistics.median(times):6.1f} ms "
                      f"(slowest {max(times):.0f}), alice {hers}, bob {bobs}")

        if only != "trials":
            await expiry(alice, short_lived, lasts, watch_seconds)
        _reader, writer = await alice.callers.get()
        await say(writer, None)
        writer.close()  # the server waits for this


async def expiry(alice, short_lived, lasts, watch_seconds):
    """By itself, so that nothing else can delay its messages."""
    issued = time.monotonic()
    relay = short_lived()
    last, states = 0.0, []

    async def until_it_stops(channel, me):
        def arrived(_message):
            nonlocal last
            last = time.monotonic() - issued

        channel.on("message", arrived)
        me.on("connectionstatechange", lambda: states.append(
            f"{me.connectionState} at {time.monotonic() - issued:.0f} s"))
        while (time.monotonic() - issued < watch_seconds and channel.readyState == "open"
               and time.monotonic() - issued - last < QUIET_SECONDS):
            channel.send(MESSAGE)
            await asyncio.sleep(1)
        return ', '.join(states) or 'still connected'

    ended, *_paths = await alice.run(Trial("expiry", UDP, UDP), [relay, relay], until_it_stops)
    print(f"{f'the password lasts {lasts} s':28} " + (
        f"last message came back at {last:.0f} s of {time.monotonic() - issued:.0f}. "
        f"Alice's side: {ended}" if ended else "didn't connect"))


# Relays


def _coturn(host, secret, seconds, url):
    """A password that says when it expires, which coturn checks. Cloudflare makes ours for us."""
    username = f"{int(time.time()) + seconds}:trial"
    return {"urls": url.format(host, 5349 if url is TLS else 3478), "username": username,
            "credential": base64.b64encode(hmac.digest(secret.encode(), username.encode(), hashlib.sha1)).decode()}


def _cloudflare(key, seconds, url):
    request = urllib.request.Request(
        f"https://rtc.live.cloudflare.com/v1/turn/keys/{key['key_id']}/credentials/generate-ice-servers",
        data=json.dumps({"ttl": seconds}).encode(),
        headers={"Authorization": f"Bearer {key['api_token']}", "Content-Type": "application/json",
                 "User-Agent": "relay-trial"})
    with urllib.request.urlopen(request, timeout=20) as response:
        servers = json.load(response)["iceServers"]
    found = next(s for s in servers if "username" in s)
    # Ports 80 and 443 are the ones that a strict network is likeliest to allow.
    port = {UDP: 3478, TCP: 80, TLS: 443}[url]
    return {"urls": url.format("turn.cloudflare.com", port), "username": found["username"],
            "credential": found["credential"]}


async def as_alice(only):
    secret = json.loads(pathlib.Path("/secret").read_text())
    if "api_token" in secret:
        await all_trials(lambda url: _cloudflare(secret, 600, url), lambda: _cloudflare(secret, 60, UDP), 60, 660,
                         "stun:stun.cloudflare.com:3478", only)  # they allow no less than 60 seconds
    else:
        await all_trials(lambda url: _coturn("relay", secret["coturn"], 600, url),
                         lambda: _coturn("short-relay", secret["coturn"], 10, UDP), 10, 30, "stun:relay:3478",
                         only)


# Containers


def docker(*args, **more):
    return subprocess.run(["docker", *args], check=True, text=True, **more)


def main(providers, only):
    key = tomllib.loads(pathlib.Path(providers).read_text())["cloudflare_turn"] if providers else None
    docker("build", "-q", "-t", IMAGE, "-", stdout=subprocess.DEVNULL, input=(
        "FROM python:3.12-slim\n"
        "RUN apt-get -qq update && apt-get -qq install -y iptables >/dev/null\n"
        "RUN pip install -q --root-user-action=ignore aiortc==1.18.0\n"))
    tag = f"relay-trial-{secrets.token_hex(4)}"
    started = []

    def run(name, *args, wait=False):
        started.append(f"{tag}-{name}")
        docker("run", *([] if wait else ["-d"]), "--rm", "--name", started[-1], "--network", tag, "--network-alias",
               name, *args, stdout=None if wait else subprocess.DEVNULL)

    with tempfile.TemporaryDirectory() as folder:
        folder = pathlib.Path(folder)
        mounts = ["-v", f"{pathlib.Path(__file__).resolve()}:/relay_trial.py:ro"]
        docker("network", "create", *([] if key else ["--internal"]), tag, stdout=subprocess.DEVNULL)
        try:
            if key is None:
                secret = secrets.token_hex(16)
                key = {"coturn": secret}
                subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
                                "-subj", "/CN=relay", "-addext", "subjectAltName=DNS:relay",
                                "-keyout", folder / "key.pem", "-out", folder / "cert.pem"],
                               check=True, capture_output=True)
                (folder / "key.pem").chmod(0o644)  # coturn runs as nobody; this key is for one trial
                certificate = ["-v", f"{folder}/cert.pem:/cert.pem:ro"]
                mounts += [*certificate, "-e", "SSL_CERT_FILE=/cert.pem"]
                for name, more in (("relay", []), ("short-relay", ["--max-allocate-lifetime=12"])):
                    run(name, *certificate, "-v", f"{folder}/key.pem:/key.pem:ro", "coturn/coturn:latest", "-n",
                        "--log-file=stdout", "--no-cli", "--use-auth-secret", f"--static-auth-secret={secret}",
                        "--realm=trial", "--cert=/cert.pem", "--pkey=/key.pem", *more)
                time.sleep(2)
            (folder / "secret").write_text(json.dumps(key))  # none of the other providers' keys
            peers = ["--cap-add", "NET_ADMIN", *mounts]  # for the firewall
            script = [IMAGE, "python", "-u", "/relay_trial.py", "--as"]
            run("bob", *peers, *script, "bob")
            run("alice", *peers, "-v", f"{folder}/secret:/secret:ro", *script, "alice",
                *(["--only", only] if only else []), wait=True)
        finally:
            subprocess.run(["docker", "rm", "-f", *started], capture_output=True)
            subprocess.run(["docker", "network", "rm", tag], capture_output=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cloudflare", metavar="PROVIDERS_TOML")
    parser.add_argument("--only", choices=("trials", "expiry"))
    parser.add_argument("--as", dest="who", choices=("alice", "bob"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.who:
        asyncio.run(as_alice(args.only) if args.who == "alice" else bob())
    else:
        main(args.cloudflare, args.only)
