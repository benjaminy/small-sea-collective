"""Time a Files change going from Alice to Bob and back, with no polling anywhere.

Alice edits a file, commits, and pushes. Bob's Hub hears of it through ntfy and
wakes Bob, who fetches, merges, edits the same file, and pushes. One round trip
ends when Alice has merged Bob's edit.

Alice and Bob each have their own Hub, storage (a local MinIO) and Files process,
and share a local ntfy server in Docker. The Hubs never poll, so a lost message
shows up as a failure: a wait that runs out. Each person's process stands in for
an app that acts as soon as its Hub wakes it; Files itself has no such command yet.

Run from the repository root, with Docker running and MinIO installed:

    PATH="$PWD/.venv/bin:$PATH" .venv/bin/python Experiments/files_sync/ping_pong.py [--rounds 10]

Runs on 2026-12-24, on a 10-core Mac, 10 round trips each, median ms one way:

                       commit  announced  wake  fetch  merge  one way  first 5  last 5
    checking all history  249       1030   102    759    505     2650     2082    3166
    checking new commits  247        460   101    441    178     1424     1413    1415

In the first run, the Hub's /session/verify checked every signature in the folder's
history on each call. In the second, it remembered the signatures it had checked.
"""
import argparse
import collections
import contextlib
import functools
import json
import os
import pathlib
import statistics
import subprocess
import sys
import tempfile
import threading
import time

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "Experiments" / "real_providers")]
os.environ.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")

import anyio  # noqa: E402
import httpx  # noqa: E402

from ssc_files import files, sync  # noqa: E402

TEAM, NICHE = "ProjectX", "docs"
BALL = "ball.txt"
PATIENCE = 30  # seconds to wait for a teammate's push before calling it lost
STAGES = ["commit", "announced", "wake", "fetch", "merge"]


# ---- One person, in a process of their own ----

async def play(me, first, rounds):
    """Take turns with the teammate, printing the time at the end of each stage."""
    ball = pathlib.Path(me["checkout"]) / BALL
    root, participant, them, port = me["files_root"], me["participant"], me["teammate"], me["port"]

    def mark(leg, stage):
        print(json.dumps({"leg": leg, "stage": stage, "at": time.time()}), flush=True)

    async with sync.hub_http(port) as http:
        session = sync.get_team_session(TEAM, http)
        news = await session.watch_notifications()
        print("ready", flush=True)
        sys.stdin.readline()
        for leg in range(2 * rounds):
            if (leg % 2 == 0) == first:
                mark(leg, "start")
                ball.write_text(f"hit {leg}\n")
                signer = await sync.commit_signer(TEAM, port)
                files.publish(root, participant, me["context"], NICHE, ball.parent, message="hit", signer=signer)
                mark(leg, "commit")
                await sync.push_via_hub(root, participant, TEAM, NICHE, hub_port=port)
                mark(leg, "push")
                continue
            known = news["peers"][them]
            with anyio.move_on_after(PATIENCE):
                while news["peers"][them] == known:  # the Hub also wakes us for other changes
                    news = await session.watch_notifications(news["marker"], timeout=PATIENCE)
            if news["peers"][them] == known:
                sys.exit(f"nothing said that leg {leg} had been pushed")
            mark(leg, "wake")
            await sync.fetch_via_hub(root, participant, TEAM, NICHE, them, hub_port=port)
            mark(leg, "fetch")
            await sync.merge_via_hub(root, participant, TEAM, NICHE, them, hub_port=port)
            mark(leg, "merge")
            if ball.read_text() != f"hit {leg}\n":
                sys.exit(f"after leg {leg}, the ball says {ball.read_text()!r}")


def worker(path, first, rounds):
    me = json.loads(pathlib.Path(path).read_text())
    me["context"] = sync.resolve_team_context(me["files_root"], me["participant"], TEAM)
    anyio.run(play, me, first, rounds)


@contextlib.contextmanager
def announcements(ntfy_url, topic):
    """Collect the times at which ntfy delivers push messages, as each Hub's own listener sees them."""
    from small_sea_hub.server import _is_push

    times, listening = [], threading.Event()

    def listen():
        with contextlib.suppress(httpx.HTTPError), \
                httpx.stream("GET", f"{ntfy_url}/{topic}/json", timeout=PATIENCE) as events:
            for line in events.iter_lines():
                event = json.loads(line)
                kind = event["event"]
                if kind == "open":
                    listening.set()
                elif kind == "message" and _is_push(event):
                    times.append(time.time())

    threading.Thread(target=listen, daemon=True).start()
    assert listening.wait(10)
    yield times


def run_match(people, rounds):
    """Return {leg: {stage: time}} from both players."""
    players = [subprocess.Popen(
        [sys.executable, __file__, "--worker", str(p.home / "player.json"), "--rounds", str(rounds)]
        + (["--first"] if p.name == "Alice" else []),
        env={**os.environ, **p.env}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for p in people]
    try:
        for player in players:
            assert player.stdout.readline() == "ready\n", "a player did not start"
        for player in reversed(players):  # Bob is waiting before Alice serves
            player.stdin.write("\n")
            player.stdin.flush()
        legs = collections.defaultdict(dict)
        for player in players:
            for line in player.communicate(timeout=60 + 10 * rounds)[0].splitlines():
                event = json.loads(line)
                legs[event["leg"]][event["stage"]] = event["at"]
        if any(p.returncode for p in players):
            sys.exit(f"the match stopped at leg {max(legs, default=0)}: {legs[max(legs, default=0)]}")
        return legs
    finally:
        for player in players:
            player.kill()


# ---- Setting up ----

class Person:
    def __init__(self, name, tmp, ntfy_url, storage, git_dir):
        self.name, self.home, self.storage = name, tmp / name.lower(), storage
        self.root, self.files_root, self.checkout = (self.home / d for d in ("small-sea", "files", "docs"))
        self.home.mkdir()
        self.sessions = {}
        self.id = provisioning.create_new_participant(self.root, name)
        provisioning.register_app_for_participant(self.root, self.id, sync.HUB_APP_NAME)
        provisioning.add_notification_service(self.root, self.id, "ntfy", ntfy_url)
        (self.port,) = reserve_ports([None])
        self.env = {"PATH": f"{git_dir}:{os.environ['PATH']}", "GIT_CALLER": f"{name} app",
                    "SMALL_SEA_FILES_CONFIG": str(self.home / "files.toml")}
        self.hub = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "small_sea_hub.server:app", "--host", "127.0.0.1", "--port", str(self.port)],
            env={**os.environ, **self.env, "GIT_CALLER": f"{name} Hub", "SMALL_SEA_ROOT_DIR": str(self.root),
                 "SMALL_SEA_AUTO_APPROVE_SESSIONS": "true", "SMALL_SEA_WATCHER_INTERVAL": "0"},
            stdout=subprocess.DEVNULL, stderr=open(self.home / "hub-stderr.log", "w"))
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{self.port}", timeout=60)
        self.manager = TeamManager(self.root, self.id, _http_client=self.http)

    def wait_for_hub(self):
        def answers():
            try:
                return self.http.get("/").status_code == 200
            except httpx.HTTPError:
                return False
        assert setup._wait_until(answers, 15), f"{self.name}'s Hub did not start; see {self.home}"

    def session(self, app=sync.HUB_APP_NAME, team=TEAM, mode="encrypted"):
        # One session per app, as an app keeps its own; each one adds to every watcher pass.
        key = app, team
        if key not in self.sessions:
            self.sessions[key] = setup._session(self.http, self.name, team, app, mode)
        return self.sessions[key]

    def files(self, func, *args, **kwargs):
        os.environ["SMALL_SEA_FILES_CONFIG"] = self.env["SMALL_SEA_FILES_CONFIG"]
        return anyio.run(functools.partial(func, *args, **kwargs, _http_client=self.http))

    def start_files(self):
        files.init_files(self.files_root, self.id)
        self.context = files.materialization_context_from_session_info(self.files(
            sync.login_team, self.files_root, TEAM, self.id, pin_reader=lambda _: "").session_info)

    def send_core(self):
        setup._push_core(self.http, self.root, self.session(CORE_APP), self.id)

    def take_core(self, teammate):
        anyio.run(self.manager.fetch_teammate_core, TEAM, teammate)
        outcomes = self.manager.integrate_core_sources(TEAM)
        assert outcomes and all(o["outcome"] == "integrated" for o in outcomes), outcomes

    def hit(self, line):
        signer = self.files(sync.commit_signer, TEAM, self.port)
        (self.checkout / BALL).write_text(line)
        files.publish(self.files_root, self.id, self.context, NICHE, self.checkout, message="hit", signer=signer)
        self.files(sync.push_via_hub, self.files_root, self.id, TEAM, NICHE)

    def ready_player(self, teammate):
        (self.home / "player.json").write_text(json.dumps({
            "files_root": str(self.files_root), "participant": self.id, "teammate": teammate,
            "checkout": str(self.checkout), "port": self.port}))

    def storage_calls(self):
        return setup._provider_calls(self.root)

    def close(self):
        self.http.close()
        _shut_down(self.hub)


def make_team(alice, bob):
    """Bring both people to where each can read and verify the other's folder."""
    for person in (alice, bob):
        person.wait_for_hub()
        person.session(team="NoteToSelf", mode="passthrough")
        person.cloud = setup._setup_cloud(person.root, person.id, person.storage)

    alice_teammate = provisioning.create_team(alice.root, alice.id, TEAM)["teammate_id_hex"]
    provisioning.activate_app_for_team(alice.root, alice.id, TEAM, sync.HUB_APP_NAME)
    setup._allocate_berth(alice.root, alice.id, "Alice", alice.http, alice.session(), alice.cloud, {})
    for app in ({}, {"app_name": sync.HUB_APP_NAME}):
        anyio.run(functools.partial(alice.manager.reconcile_team_route, TEAM, **app))
    alice.send_core()
    invitation = provisioning.create_invitation(
        alice.root, alice.id, TEAM, {"protocol": "s3", "url": alice.storage["endpoint"]}, invitee_label="Bob")
    alice.send_core()
    anyio.run(alice.manager.upload_invitation_snapshots, TEAM)

    acceptance = accept_and_export(bob.manager, invitation)
    bob_teammate = acceptance_record_from_courier(acceptance)["author_teammate_id"]
    setup._allocate_berth(bob.root, bob.id, "Bob", bob.http, bob.session(), bob.cloud, {})
    completion = provisioning.complete_invitation_acceptance(alice.root, alice.id, TEAM, acceptance)
    assert bob.manager.import_admission_package(TEAM, completion["admission_package"])
    anyio.run(functools.partial(bob.manager.reconcile_team_route, TEAM, app_name=sync.HUB_APP_NAME))

    alice.start_files()
    signer = alice.files(sync.commit_signer, TEAM, alice.port)
    files.create_niche(alice.files_root, alice.id, alice.context, NICHE, signer=signer)
    files.add_checkout(alice.files_root, alice.id, alice.context, NICHE, alice.checkout)
    alice.hit("warm-up from Alice\n")
    alice.send_core()

    bob.start_files()
    bob.files(sync.commit_signer, TEAM, bob.port)
    bob.send_core()
    alice.take_core(bob_teammate)
    bob.take_core(alice_teammate)
    take_push(bob, alice_teammate, first=True)
    bob.hit("warm-up from Bob\n")
    take_push(alice, bob_teammate)
    alice.ready_player(bob_teammate)
    bob.ready_player(alice_teammate)


def take_push(person, teammate, first=False):
    """Fetch and merge, waiting for the teammate's sender key if it is still on its way."""
    args = person.files_root, person.id, TEAM, NICHE, teammate
    started = time.monotonic()
    while True:
        try:
            person.files(sync.fetch_via_hub, *args, hub_port=person.port)
            break
        except Exception as exc:
            if time.monotonic() - started > PATIENCE:
                raise
            print(f"  {person.name} can't read it yet: {type(exc).__name__}: {str(exc)[:150]}")
            time.sleep(1)
    if first:
        files.add_checkout(person.files_root, person.id, person.context, NICHE, person.checkout)
    person.files(sync.merge_via_hub, *args, hub_port=person.port)


# ---- Reporting ----

def report(legs):
    ms = collections.defaultdict(list)
    for times in legs.values():
        previous = times["start"]
        for stage in STAGES:
            ms[stage].append(1000 * (times[stage] - previous))
            previous = times[stage]
        ms["one way"].append(1000 * (times["merge"] - times["start"]))
    for leg in range(0, len(legs), 2):
        ms["round trip"].append(1000 * (legs[leg + 1]["merge"] - legs[leg]["start"]))
        finished = legs[leg]["push"], legs[leg + 1]["push"]
        ms["(push ends)"] += [1000 * (end - legs[leg + i]["announced"]) for i, end in enumerate(finished)]
    print(f"\n{'':12}{'median':>8}{'fastest':>9}{'slowest':>9}  ms")
    for stage, values in ms.items():
        print(f"{stage:12}{statistics.median(values):8.0f}{min(values):9.0f}{max(values):9.0f}")
    print("'announced' ends when ntfy delivers the push message; the sender's push goes on for '(push ends)' more.")
    quarter = max(1, len(legs) // 4)
    early, late = (statistics.median(part) for part in (ms["one way"][:quarter], ms["one way"][-quarter:]))
    print(f"median one way in the first {quarter} trips: {early:.0f} ms; in the last {quarter}: {late:.0f} ms")


def per_leg(title, counts, legs):
    print(f"\n{title}, per one-way trip: {sum(counts.values()) / legs:.1f}")
    for what, count in counts.most_common():
        print(f"  {count / legs:5.1f}  {what}")


def main(rounds):
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="ping-pong-"))
    print(f"working in {tmp}")
    # Empty while we time things. Putting a wrapper here later makes every process count its Git calls.
    git_dir, git_log = tmp / "bin", tmp / "git.log"
    git_dir.mkdir()
    real_git = subprocess.run(["which", "git"], capture_output=True, text=True, check=True).stdout.strip()

    minio, ntfy = contextmanager_of(minio_server_gen), contextmanager_of(ntfy_server)
    people = []
    with minio as start_minio, ntfy as ntfy_url:
        try:
            for name in ("Alice", "Bob"):
                people.append(Person(name, tmp, ntfy_url["url"], start_minio(), git_dir))
            started = time.monotonic()
            make_team(*people)
            print(f"set up in {time.monotonic() - started:.1f} s; playing {rounds} round trips")

            run_match(people, 1)  # warm-up, not reported
            before = {p.name: len(p.storage_calls()) for p in people}
            topic = "ss-" + setup._berth(people[0].http, people[0].session())
            with announcements(ntfy_url["url"], topic) as heard:
                legs = run_match(people, rounds)
            assert len(heard) == len(legs), f"{len(heard)} push messages for {len(legs)} trips"
            for leg, at in enumerate(heard):
                legs[leg]["announced"] = at
            report(legs)
            time.sleep(1)  # let each Hub finish its last pass
            calls = collections.Counter(
                f"{p.name}'s Hub: {op.split()[-1]} {kind}"
                for p in people for _at, op, kind, *_ in p.storage_calls()[before[p.name]:])
            per_leg("Storage requests", calls, 2 * rounds)

            wrapper = git_dir / "git"
            wrapper.write_text(f'#!/bin/sh\necho "$GIT_CALLER: $*" >> {git_log}\nexec {real_git} "$@"\n')
            wrapper.chmod(0o755)
            run_match(people, 2)
            gits = collections.Counter(caller_and_command(line) for line in git_log.read_text().splitlines()
                                       if line.startswith(("Alice ", "Bob ")))  # a commit message has more lines
            per_leg("Git processes", gits, 4)
        finally:
            for person in people:
                person.close()


def caller_and_command(line):
    """'Bob app: --git-dir X fetch y' → 'Bob app: fetch'."""
    caller, _, rest = line.partition(": ")
    words = iter(rest.split())
    for word in words:
        if word in ("--git-dir", "--work-tree", "-C", "-c"):
            next(words, None)
        elif not word.startswith("-"):
            return f"{caller}: {word}"
    return f"{caller}: {rest[:40]}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rounds", type=int, default=10)
    parser.add_argument("--worker", help=argparse.SUPPRESS)
    parser.add_argument("--first", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker, args.first, args.rounds)
    else:
        import small_sea_manager.provisioning as provisioning
        from small_sea_manager.manager import TeamManager, _CORE_APP as CORE_APP
        import test_two_people as setup
        from test_support import (
            _shut_down, accept_and_export, acceptance_record_from_courier, minio_server_gen, ntfy_server, reserve_ports)

        @contextlib.contextmanager
        def contextmanager_of(fixture):
            running = fixture.__wrapped__()
            try:
                yield next(running)
            finally:
                next(running, None)  # these fixtures clean up only when resumed

        main(args.rounds)
