"""Try Rendezvous by hand, with throwaway people on this computer.

    PATH="$PWD/.venv/bin:$PATH" python Experiments/rendezvous/try_it.py start

makes Alice, Bob and Carol, starts their Hubs and a local MinIO, and says how to
open each person's app in another terminal. Ctrl-C deletes all of it.

To put Bob on another laptop, on the same home network:

    start --away bob          here, which writes Scratch/rendezvous/bob.tar.gz
    join bob.tar.gz           there, after copying that file across
    open alice, open bob      each on their own laptop

That file holds Bob's private keys. He's made up, but don't use it for anything
else. This laptop then serves storage to the network, so do it only at home.

`time` instead measures how long Bob waits to see Alice, with nobody at the
keyboard. Add --ntfy to either for a local notification server, in Docker.
"""

import argparse
import asyncio
import contextlib
import json
import math
import pathlib
import shutil
import socket
import statistics
import sys
import tarfile
import tempfile
import time
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(pathlib.Path(__file__).parent)]

from rendezvous import AlreadyOpen, Rendezvous  # noqa: E402

FOLDER = ROOT / "Scratch" / "rendezvous"
WHERE = {"alice": (51.15011, -2.58611), "bob": (51.15122, -2.58722), "carol": (51.15233, -2.58833)}
HELP = "share NAME [minutes]   see NAME   stop NAME (stop sharing)   leave NAME (stop looking)   quit"


@contextlib.contextmanager
def _services(ntfy, host="127.0.0.1"):
    from test_support import minio_server_gen, ntfy_running
    with contextlib.contextmanager(minio_server_gen.__wrapped__)() as start_minio:
        with ntfy_running(host) if ntfy else contextlib.nullcontext({"url": None}) as server:
            yield lambda: start_minio(host=host), server["url"]


@contextlib.contextmanager
def _festival(start_minio, ntfy_url, names=tuple(WHERE), away=None, **reach):
    """People, and a Hub for each that looks for news as often as it would in real use."""
    from live_test_support import Hub, festival
    running = {}
    with festival(start_minio(), ntfy_url) as people:
        try:
            if away:
                pack(getattr(people, away), FOLDER / f"{away}.tar.gz")
                shutil.rmtree(getattr(people, away).root)  # one computer must not run in two places
            for name in names:
                if name != away:
                    running[name] = Hub(getattr(people, name), look_every=60, **_reach(bool(away), **reach))
            yield people, running
        finally:
            for hub in running.values():
                hub.stop()


def _reach(network, **reach):
    return {"on_network": network, "local_only": not network, **reach}


def pack(person, path):
    """Put a person's whole installation in one file, for another laptop."""
    about = {k: getattr(person, k) for k in ("name", "hex", "teammate_id")}
    (person.root / "person.json").write_text(json.dumps(about))
    path.touch(mode=0o600)
    with tarfile.open(path, "w:gz") as tar:
        tar.add(person.root, arcname="person")


def unpack(path, folder):
    with tarfile.open(path) as tar:
        tar.extractall(folder, filter="data")
    root = pathlib.Path(folder) / "person"
    return SimpleNamespace(root=root, **json.loads((root / "person.json").read_text()))


def _my_address():
    """This computer's address on the home network. Nothing is sent to find out."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))
        return probe.getsockname()[0]


def _opened(hub):
    return str(hub.http.base_url).rstrip("/"), hub.app["Authorization"].removeprefix("Bearer ")


def start(ntfy, away, address, relay, lookup, **reach):
    FOLDER.mkdir(parents=True, exist_ok=True)
    try:
        with (_services(ntfy, (address or _my_address()) if away else "127.0.0.1") as services,
              _festival(*services, away=away, relay=relay, lookup=lookup, **reach) as (_people, running)):
            if away:
                print(f"\nCopy {FOLDER / away}.tar.gz to the other laptop, and there run:\n")
                print(f"  PATH=\"$PWD/.venv/bin:$PATH\" python Experiments/rendezvous/try_it.py join {away}.tar.gz"
                      + "".join(f" --{name.replace('_', '-')}" for name, on in reach.items() if on))
            _wait_for_apps(running)
    finally:
        if away:
            (FOLDER / f"{away}.tar.gz").unlink(missing_ok=True)


def join(path, **reach):
    """Run the Hub of somebody who was made on another laptop."""
    from live_test_support import Hub
    FOLDER.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        person = unpack(path, folder)
        hub = Hub(person, look_every=60, **_reach(True, **reach))
        try:
            _wait_for_apps({person.name: hub})
        finally:
            hub.stop()


def _wait_for_apps(running):
    for name, hub in running.items():
        (FOLDER / f"{name}.json").write_text(json.dumps(_opened(hub)))
    print("\nReady. In another terminal for each person:\n")
    for name, hub in running.items():
        print(f"  .venv/bin/python Experiments/rendezvous/try_it.py open {name}")
        print(f"    (their Hub's log is {hub.person.root}/Logging/small_sea_hub.log)")
    print("\nCtrl-C here deletes these people.", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for name, hub in running.items():
            (FOLDER / f"{name}.json").unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                shutil.copy(hub.person.root / "Logging" / "small_sea_hub.log", FOLDER / f"{name}-hub.log")
        print(f"\nThe logs are in {FOLDER}.")


class Log:
    """What changed on one person's screen, and when. It holds no positions."""

    def __init__(self, path=None):
        self.path, self.seen, self.events = path, {}, []

    def add(self, event):
        self.events.append((time.time(), event))
        if self.path:
            with self.path.open("a") as file:
                file.write(json.dumps({"at": round(time.time(), 2), "what": event}) + "\n")

    def notice(self, what, now):
        if self.seen.get(what) != now:
            self.seen[what] = now
            self.add(f"{what}: {now}")

    def look(self, app, names, invitations):
        for teammate_id in {i["with"] for i in invitations}:
            self.notice(f"invitation from {names[teammate_id]}", "on screen")
        for sharing in app.sharing.values():
            self.notice(f"sharing with {sharing.name}", sharing.ended_because or sharing.state)
        for following in app.following.values():
            self.notice(f"seeing {following.name}", following.ended_because or following.state)
            if following.place is not None:
                self.notice(f"position of {following.name}", "first one on screen")

    def when(self, event):
        return next((at for at, what in self.events if what == event), None)


async def _command(app, log, names, line):
    """Do one thing, and return what to tell the person."""
    word, *rest = line.split() or [""]
    who = next((i for i, name in names.items() if rest and name == rest[0]), None)
    if word not in ("share", "see", "stop", "leave") or who is None:
        return HELP
    log.add(line)
    try:
        if word == "share":
            await app.share_with(who, 60 * float(rest[1] if len(rest) > 1 else 10))
        elif word == "see":
            invitation = next((i for i in await app.invitations() if i["with"] == who), None)
            if invitation is None:
                return f"{names[who]} hasn't invited you."
            await app.follow(invitation)
        else:
            session = (app.sharing if word == "stop" else app.following).get(who)
            if session is None or session.over():
                return "There is nothing to stop."
            app.stop(session)
    except (AlreadyOpen, ValueError) as exn:
        return str(exn)
    return ""


async def open_app(name):
    """A screen that redraws itself above a line to type on."""
    url, token = json.loads((FOLDER / f"{name}.json").read_text())
    log, message = Log(FOLDER / f"{name}.log"), HELP
    typed = asyncio.Queue()
    asyncio.get_running_loop().add_reader(sys.stdin, lambda: typed.put_nowait(sys.stdin.readline()))
    print("\x1b[2J\x1b[14;1H> ", end="", flush=True)
    async with Rendezvous(url, token) as app:
        names = await app.teammates()
        while True:
            angle, (latitude, longitude) = time.time() / 20, WHERE[name]  # a slow walk in a circle
            app.moved(latitude + 0.001 * math.sin(angle), longitude + 0.001 * math.cos(angle))
            screen, invitations = await app.screen(), await app.invitations()
            log.look(app, names, invitations)
            lines = [f"Rendezvous: {name}", "", *screen.split("\n"), "", message]
            rows = [f"\x1b[{i + 1};1H\x1b[2K{line}" for i, line in enumerate((lines + [""] * 13)[:13])]
            print("\x1b7" + "".join(rows) + "\x1b8", end="", flush=True)
            with contextlib.suppress(TimeoutError):
                line = (await asyncio.wait_for(typed.get(), 0.25)).strip()
                if line == "quit":
                    break
                message = await _command(app, log, names, line)
                print("\x1b[14;1H\x1b[J> ", end="", flush=True)
    print()


async def _wait_for_a_meeting(people, running):
    """Alice shares, and Bob accepts as soon as he can. Return the three waits, in seconds."""
    alice_log, bob_log, bob_id = Log(), Log(), people.bob.teammate_id
    async with Rendezvous(*_opened(running["alice"])) as alice, Rendezvous(*_opened(running["bob"])) as bob:
        names = {**await alice.teammates(), **await bob.teammates()}
        alice.moved(*WHERE["alice"])
        # Bob has had the app open for a while, so the moment within his Hub's 60 seconds is arbitrary.
        await asyncio.sleep(1 + time.time() % 7)
        shared, accepted = time.time(), None
        await alice.share_with(bob_id, 300)
        async with asyncio.timeout(100):
            while bob_log.when("position of alice: first one on screen") is None or \
                    alice_log.when("sharing with bob: connected") is None:
                invitations = await bob.invitations()
                bob_log.look(bob, names, invitations)
                alice_log.look(alice, names, [])
                if invitations and accepted is None:
                    accepted = time.time()
                    await bob.follow(invitations[0])
                await asyncio.sleep(0.01)
        return (bob_log.when("invitation from alice: on screen") - shared,
                bob_log.when("position of alice: first one on screen") - accepted,
                alice_log.when("sharing with bob: connected") - accepted)


async def _time_all(pairs):
    return await asyncio.gather(*(_wait_for_a_meeting(*pair) for pair in pairs))


def time_it(ntfy, times):
    with _services(ntfy) as services, contextlib.ExitStack() as stack:
        pairs = [stack.enter_context(_festival(*services, names=("alice", "bob"))) for _ in range(times)]
        waits = asyncio.run(_time_all(pairs))
    print("\nSeconds, for each pair of people" + (", with a notification server" if ntfy else "") + ":")
    for name, column in zip(("Alice shares → Bob sees the invitation", "Bob accepts → Bob sees Alice's position",
                             "Bob accepts → Alice sees that he's connected"), zip(*waits)):
        print(f"  {name:46} {'  '.join(f'{s:5.2f}' for s in sorted(column))}   middle {statistics.median(column):.2f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["start", "open", "time", "join"])
    parser.add_argument("name", nargs="?", help="whose app to open, or the file to join from")
    parser.add_argument("--away", choices=list(WHERE), help="who will be on another laptop")
    parser.add_argument("--address", help="with --away: this laptop's address on the home network, if we guess wrong")
    parser.add_argument("--avoid-tailscale", action="store_true",
                        help="with --away or join: keep live sessions off Tailscale. Storage may still use it")
    parser.add_argument("--relay", metavar="FILE",
                        help="with --away or join: a file with the key to a relay for the people here (see relay.py in the Hub)")
    parser.add_argument("--lookup", metavar="URL",
                        help="with --away or join: a server that tells the people here their public address, such as stun:stun.cloudflare.com:3478")
    parser.add_argument("--relay-only", action="store_true",
                        help="with --away or join: hide this computer's own addresses, so that only a relay can connect them")
    parser.add_argument("--ntfy", action="store_true", help="use a local notification server, in Docker")
    parser.add_argument("--times", type=int, default=5, help="how many pairs of people to time at once")
    args = parser.parse_args()
    reach = {"avoid_tailscale": args.avoid_tailscale, "relay_only": args.relay_only}
    if args.what == "start":
        start(args.ntfy, args.away, args.address, args.relay, args.lookup, **reach)
    elif args.what == "time":
        time_it(args.ntfy, args.times)
    elif args.what == "join" and args.name:
        join(args.name, relay=args.relay, lookup=args.lookup, **reach)
    elif args.name not in WHERE:
        parser.error("say whose app to open, such as: open alice")
    else:
        asyncio.run(open_app(args.name))
