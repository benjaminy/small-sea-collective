"""Run `ssc-files watch` as two real processes against two real Hubs (issue 322).

Computers A and B belong to Alice. Each has its own Hub process, Manager data
and Files data, and one local MinIO stands in for her cloud provider.
B is newly linked: it has fetched the 'plans' folder but never edited it.

The harness starts services, edits files, stops and starts processes, and does
what a person would do in the Manager. It makes no exchange decisions.

Run from the repository root with local MinIO installed:

    .venv/bin/python Experiments/files_sync/files_watch_run.py --check first_edit
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check open_managers
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check everyday
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check pauses
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check interruptions
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check new_key
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check idle
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check leave_after_upload
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check missed_counter
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check missed_counter --look-every 10
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check missed_counter_and_storage --look-every 20
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check missed_announcement --ntfy --keep-polling
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check late_counter --ntfy
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check missed_core_count
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check missed_core_count --look-every 10
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check warning
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check warning_key
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check linked_from
    .venv/bin/python Experiments/files_sync/files_watch_run.py --check quiet_looks --look-every 10 --ntfy

Add --ntfy to turn off the Hubs' polling, so that only a local ntfy server in
Docker tells them of changes. Add --look-every to have the Hubs tell waiting
apps to look in storage that often without news, which is off here otherwise.

They can run at the same time. With no --check it sets everything up,
prints the commands for you to run in two terminals, and waits for 'core' or 'quit'.

For a session with a person, see Experiments/files_sync/files-lid-session.md:

    .venv/bin/python Experiments/files_sync/files_watch_run.py --session ordinary
    .venv/bin/python Experiments/files_sync/files_watch_run.py --session warning
"""
import argparse
import contextlib
import datetime
import functools
import os
import pathlib
import random
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO)]
os.environ.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
BIN = pathlib.Path(sys.executable).parent
# A shell starts background jobs with Ctrl-C ignored, and the watchers would inherit that.
signal.signal(signal.SIGINT, signal.default_int_handler)
os.environ["PATH"] = f"{BIN}{os.pathsep}{os.environ['PATH']}"

import anyio  # noqa: E402
import boto3  # noqa: E402

from cod_sync.store import LATEST_LINK_PATH  # noqa: E402
from small_sea_client.client import SmallSeaSession  # noqa: E402
from small_sea_manager import provisioning, upload_key_delivery  # noqa: E402
from small_sea_manager.manager import (  # noqa: E402
    TeamManager, bootstrap_existing_identity, create_identity_join_request)
from ssc_files import files, sync  # noqa: E402
from test_support import _shut_down, _wait_for_minio_ready, ntfy_server, replace_upload_key, reserve_ports  # noqa: E402

TEAM, NICHE, MANUAL = "Garden", "plans", "budget"

# A Hub that suffers a fault while the file named by its first argument exists.
# The file holds "count" or "announcement", and may name one berth after it.
# "count" makes writes of signals.yaml fail; "announcement" loses the message to
# ntfy, which seems to accept it; "key" makes deliveries of upload keys fail. Each loss adds a line to the same file plus
# ".log". Everything else works.
HUB_WITH_FAULT = """
import pathlib, sys, uvicorn
from small_sea_hub.adapters.ntfy import SmallSeaNtfyAdapter
from small_sea_hub.adapters.s3 import SmallSeaS3Adapter
fault = pathlib.Path(sys.argv[1])
upload, publish = SmallSeaS3Adapter._upload, SmallSeaNtfyAdapter.publish
def lost(kind, text):
    wanted = fault.read_text().split() if fault.exists() else []
    if wanted[:1] != [kind] or not all(berth in text for berth in wanted[1:]):
        return False
    with open(str(fault) + ".log", "a") as log:
        log.write(kind + chr(10))
    return True
def faulty_upload(self, path, data, *args, **kwargs):
    if path == "signals.yaml" and lost("count", data.decode()):
        return False, None, "held back by the harness"
    if path.startswith("runtime/upload-keys/") and lost("key", path):
        return False, None, "held back by the harness"
    return upload(self, path, data, *args, **kwargs)
def faulty_publish(self, message, title=None):
    return (True, "lost", None) if lost("announcement", self.topic) else publish(self, message, title)
SmallSeaS3Adapter._upload, SmallSeaNtfyAdapter.publish = faulty_upload, faulty_publish
uvicorn.run("small_sea_hub.server:app", host="127.0.0.1", port=int(sys.argv[2]))
"""


def say(text):
    print(f"{datetime.datetime.now():%H:%M:%S} [run] {text}", flush=True)


@contextlib.contextmanager
def local_ntfy():
    running = ntfy_server.__wrapped__()
    try:
        yield next(running)
    finally:
        next(running, None)  # the fixture cleans up only when resumed


class Storage:
    def __init__(self, tmp):
        self.data = tmp / "minio"
        self.data.mkdir()
        self.port, self.console = reserve_ports([None, None])
        self.endpoint = f"http://127.0.0.1:{self.port}"
        self.access_key, self.secret_key = secrets.token_hex(16), secrets.token_hex(32)
        self.log = open(tmp / "minio.log", "w")
        self.start()

    def start(self):
        self.proc = subprocess.Popen(
            ["minio", "server", str(self.data), "--address", f"127.0.0.1:{self.port}",
             "--console-address", f"127.0.0.1:{self.console}"],
            env={**os.environ, "MINIO_ROOT_USER": self.access_key, "MINIO_ROOT_PASSWORD": self.secret_key,
                 "MINIO_PROMETHEUS_AUTH_TYPE": "public"},
            stdout=self.log, stderr=self.log)
        _wait_for_minio_ready(self.proc, self.endpoint, self.access_key, self.secret_key)

    def stop(self):
        _shut_down(self.proc)

    def traffic(self):
        """MinIO's own totals: {operation: requests}, and bytes sent."""
        text = urllib.request.urlopen(f"{self.endpoint}/minio/v2/metrics/cluster", timeout=10).read().decode()
        requests = {name: int(float(count)) for name, count in
                    re.findall(r'^minio_s3_requests_total\{.*?api="(\w+)".*?\} (\S+)$', text, re.M)}
        sent = sum(float(n) for n in re.findall(r"^minio_s3_traffic_sent_bytes\{.*?\} (\S+)$", text, re.M))
        return requests, int(sent)

    def heads_and_counts(self):
        """What a Hub would read now: {(bucket, path): content} for every latest link and signals file."""
        s3 = boto3.client("s3", endpoint_url=self.endpoint, aws_access_key_id=self.access_key,
                          aws_secret_access_key=self.secret_key, region_name="us-east-1")
        return {(bucket["Name"], item["Key"]): s3.get_object(Bucket=bucket["Name"], Key=item["Key"])["Body"].read()
                for bucket in s3.list_buckets()["Buckets"]
                for item in s3.list_objects_v2(Bucket=bucket["Name"]).get("Contents", [])
                if item["Key"].endswith((LATEST_LINK_PATH, "signals.yaml"))}

    def objects(self, niche_id):
        """Every stored object of one folder, with its bytes and time, from MinIO's own directory."""
        return {str(p): (p.stat().st_mtime_ns, p.read_bytes())
                for p in self.data.rglob("*") if p.is_file() and f"/niches/{niche_id}/" in str(p)}


class Computer:
    look_interval = 0
    retry = 2  # seconds before trying again after a failure; the command's default is 15

    def __init__(self, name, tmp, watcher_interval):
        self.name = name
        self.home = tmp / name
        self.root = self.home / "small-sea"
        self.files_root = str(self.home / "files")
        self.folder = self.home / "plans"
        self.root.mkdir(parents=True)
        (self.port,) = reserve_ports([None])
        self.watcher_interval = watcher_interval
        self.hub_log = open(self.home / "hub.log", "w")
        self.fault = self.home / "fault"
        self.start_hub()
        self.env = {**os.environ, "SMALL_SEA_FILES_CONFIG": str(self.home / "files.toml")}
        self.watcher = self.manager = None
        self.lines = []

    def start_hub(self, faulty=False):
        command = (["-c", HUB_WITH_FAULT, str(self.fault), str(self.port)] if faulty else
                   ["-m", "uvicorn", "small_sea_hub.server:app", "--host", "127.0.0.1", "--port", str(self.port)])
        self.hub = subprocess.Popen(
            [sys.executable, *command],
            env={**os.environ, "SMALL_SEA_ROOT_DIR": str(self.root), "SMALL_SEA_AUTO_APPROVE_SESSIONS": "1",
                 "SMALL_SEA_WATCHER_INTERVAL": str(self.watcher_interval),
                 "SMALL_SEA_LOOK_INTERVAL": str(self.look_interval)},
            stdout=self.hub_log, stderr=self.hub_log, start_new_session=True)

    def wait_for_hub(self):
        for _ in range(150):
            with contextlib.suppress(urllib.error.URLError, ConnectionError):
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=2)
                return
            time.sleep(0.1)
        raise SystemExit(f"{self.name}'s Hub did not start; see {self.hub_log.name}")

    def set_up_files(self, alice):
        self.alice = alice
        with self.as_files_user():
            sync.save_config({"files_root": self.files_root, "participant_hex": alice, "hub_port": self.port})
        self.cli("login", TEAM)
        self.context = sync.resolve_team_context(self.files_root, alice, TEAM)

    @contextlib.contextmanager
    def as_files_user(self):
        os.environ["SMALL_SEA_FILES_CONFIG"] = self.env["SMALL_SEA_FILES_CONFIG"]
        try:
            yield
        finally:
            del os.environ["SMALL_SEA_FILES_CONFIG"]

    def cli(self, *args, check=True):
        done = subprocess.run([str(BIN / "ssc-files"), *map(str, args)], env=self.env, capture_output=True, text=True)
        if check and done.returncode:
            raise SystemExit(f"{self.name}: ssc-files {' '.join(map(str, args))} failed: {done.stdout}{done.stderr}")
        return done

    def losses(self):
        """How many times this computer's Hub has suffered its fault."""
        log = pathlib.Path(f"{self.fault}.log")
        return len(log.read_text().split()) if log.exists() else 0

    def watch_reply(self):
        """What this computer's Hub tells Files now."""
        async def ask():
            async with sync.hub_http(hub_port=self.port) as http:
                return await SmallSeaSession(http, sync.cached_session_token(TEAM)).watch_notifications(None, timeout=0)
        with self.as_files_user():
            return anyio.run(ask)

    def own_count(self):
        """How many uploads to this team's Files this computer's Hub knows of."""
        return self.watch_reply()["own_count"]

    def publish(self, niche, folder):
        self.cli("publish", self.files_root, self.alice, TEAM, niche, folder)

    def watch_command(self):
        return ["ssc-files", "watch", TEAM, NICHE, "--retry", str(self.retry)]

    def start_watch(self):
        command = self.watch_command()
        # Its own process group, so stop_watch can do what Ctrl-C in a terminal does.
        self.watcher = subprocess.Popen([str(BIN / command[0]), *command[1:]], env=self.env, text=True,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)

        def relay(stream):
            for line in stream:
                self.lines.append(line.rstrip("\n"))
                print(f"         [{self.name}] {line}", end="", flush=True)
        self.reader = threading.Thread(target=relay, args=(self.watcher.stdout,), daemon=True)
        self.reader.start()

    def stop_watch(self):
        """Press Ctrl-C and return the exit status."""
        os.killpg(self.watcher.pid, signal.SIGINT)
        status = self.watcher.wait(timeout=20)
        self.reader.join(timeout=5)
        self.watcher = None
        return status

    def open_manager(self, connect=True):
        """Start this computer's web Manager and connect the team, as a person would in the browser.

        Without connect, leave requesting the team's session to a person. Return the Manager's address.
        """
        (port,) = reserve_ports([None])
        log = open(self.home / "manager.log", "w")
        program = ("import sys, uvicorn; from small_sea_manager.web import create_app; "
                   "root, alice, hub, port = sys.argv[1:]; "
                   "uvicorn.run(create_app(root, alice, int(hub)), port=int(port))")
        self.manager = subprocess.Popen([sys.executable, "-c", program, str(self.root), self.alice, str(self.port), str(port)],
                                        stdout=log, stderr=log, start_new_session=True)
        address = f"http://127.0.0.1:{port}/"
        page = (urllib.request.Request(f"{address}teams/{TEAM}/session/request", method="POST") if connect else address)
        for _ in range(150):
            with contextlib.suppress(urllib.error.URLError, ConnectionError):
                urllib.request.urlopen(page, timeout=5)
                return address
            time.sleep(0.1)
        raise SystemExit(f"{self.name}'s Manager did not start; see {log.name}")

    def kill_watch(self):
        """Stop Files and any Git it is running at once, like a power cut."""
        os.killpg(self.watcher.pid, signal.SIGKILL)
        self.watcher.wait()
        self.watcher = None

    def close(self):
        if self.manager:
            _shut_down(self.manager)
        if self.watcher:
            os.killpg(self.watcher.pid, signal.SIGKILL)
        _shut_down(self.hub)

    def niche_id(self, niche=NICHE):
        return files.resolve_niche(self.files_root, self.context, niche)

    def head(self, niche=NICHE):
        return files._resolve_ref(files._niche_git_dir(self.files_root, self.context, niche), "HEAD")

    def contents(self):
        return {str(p.relative_to(self.folder)): p.read_bytes() for p in self.folder.rglob("*") if p.is_file()}

    def edit(self, line, file="beds.txt"):
        with open(self.folder / file, "a") as f:
            f.write(line + "\n")

    def said(self, text, since=0):
        return any(text in line for line in self.lines[since:])


class Run:
    def __init__(self, tmp, stack, watcher_interval, ntfy_url=None):
        self.failed = []
        self.ntfy_url = ntfy_url
        self.storage = Storage(tmp)
        stack.callback(self.storage.stop)
        self.a, self.b = Computer("A", tmp, watcher_interval), Computer("B", tmp, watcher_interval)
        for computer in (self.a, self.b):
            stack.callback(computer.close)
        for computer in (self.a, self.b):
            computer.wait_for_hub()
        self.link_two_computers()

    # -- setup, done by hand in the Manager and Files --------------------------

    def link_two_computers(self):
        a, b = self.a, self.b
        alice = self.provision_garden()
        self.start_folders_on_a(alice)
        self.link_b(alice)

        b.set_up_files(alice)
        b.cli("fetch", TEAM, NICHE, "--from-self")
        b.cli("checkout", b.files_root, alice, TEAM, NICHE, b.folder)
        b.cli("merge", TEAM, NICHE, "--from-self")
        assert a.head() == b.head()
        say(f"Two linked computers hold the same version of '{NICHE}'. B has never edited it.")

    def provision_garden(self):
        """Create Alice and her team on A, with storage and Files access."""
        a, storage = self.a, self.storage
        alice = provisioning.create_new_participant(a.root, "Alice")
        self.manager_a = manager_a = TeamManager(a.root, alice, a.port)
        self.keys = keys = {"access_key": storage.access_key, "secret_key": storage.secret_key}
        manager_a.add_cloud_storage(protocol="s3", url=storage.endpoint, **keys)
        if self.ntfy_url:
            manager_a.set_notification_service("ntfy", self.ntfy_url)
        manager_a.create_team(TEAM)
        manager_a.register_app_for_participant(sync.HUB_APP_NAME)
        manager_a.activate_app_for_team(TEAM, sync.HUB_APP_NAME)
        anyio.run(manager_a.reconcile_team_route, TEAM)
        anyio.run(functools.partial(manager_a.reconcile_team_route, TEAM, app_name=sync.HUB_APP_NAME))
        anyio.run(manager_a.push_team, TEAM)
        anyio.run(manager_a.push_note_to_self)
        return alice

    def start_folders_on_a(self, alice):
        a = self.a
        a.set_up_files(alice)
        for niche, folder, name, text in ((NICHE, a.folder, "beds.txt", "tomatoes by the fence\nbeans\nkale\n"),
                                          (MANUAL, a.home / MANUAL, "2026.txt", "seeds 10\n")):
            a.cli("create", a.files_root, alice, TEAM, niche)
            a.cli("checkout", a.files_root, alice, TEAM, niche, folder)
            (folder / name).write_text(text)
            a.publish(niche, folder)
            a.cli("push", TEAM, niche)

    def link_b(self, alice):
        """Make B another of Alice's devices, and a member device of the team."""
        b, manager_a = self.b, self.manager_a
        request = create_identity_join_request(b.root)
        welcome = anyio.run(manager_a.authorize_identity_join, request["join_request_artifact"], request["auth_string"])
        anyio.run(bootstrap_existing_identity, b.root, welcome["welcome_bundle"], b.port)
        self.manager_b = manager_b = TeamManager(b.root, alice, b.port)
        (account,) = manager_b.list_cloud_storage()
        manager_b.connect_cloud_storage_credentials(account["id"], **self.keys)
        anyio.run(manager_b.refresh_note_to_self)
        prepared = manager_b.prepare_linked_device_team_join(TEAM)
        created = manager_a.create_linked_device_bootstrap(TEAM, prepared["join_request_bundle"])
        manager_b.finalize_linked_device_bootstrap(TEAM, created["bootstrap_bundle"])

    def push_core_from_b(self):
        anyio.run(self.manager_b.push_team, TEAM)

    def bring_core_to_a(self):
        (participant,) = self.manager_a.list_teammates(TEAM)
        anyio.run(self.manager_a.fetch_teammate_core, TEAM, participant["id"])
        self.manager_a.integrate_core_sources(TEAM)
        anyio.run(self.manager_a._tell_hub_team_changed, TEAM)  # as the web Manager does

    # -- checks -----------------------------------------------------------------

    def expect(self, what, passed):
        say(f"{'PASS' if passed else 'FAIL'}: {what}")
        if not passed:
            self.failed.append(what)
        return passed

    def until(self, done, limit=30):
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            if done():
                return True
            time.sleep(0.2)
        return bool(done())

    def in_step(self):
        return self.a.head() == self.b.head() and self.a.contents() == self.b.contents()

    def settled_after(self, *old_heads):
        return lambda: self.in_step() and self.a.head() not in old_heads

    def warm_up(self):
        """Give A what it needs to read and verify B, as in first_edit."""
        self.a.start_watch(), self.b.start_watch()
        old = self.a.head()
        self.b.edit("peas on strings")
        self.until(lambda: self.b.said("Uploaded."))
        self.push_core_from_b()
        self.bring_core_to_a()
        if not self.until(self.settled_after(old), 45):
            raise SystemExit("B's first edit never reached A")
        say("Warm-up done: the harness pushed B's Core and fetched it on A.")

    def first_edit(self):
        """B's first edit after linking, with nobody touching the Manager."""
        a, b = self.a, self.b
        a.start_watch(), b.start_watch()
        original = a.head()
        started = time.monotonic()
        b.edit("peas on strings")
        self.expect("B saved and uploaded it", self.until(lambda: b.said("Uploaded.")))
        # Several rounds of both Hubs' background watch, which runs every 5 seconds here.
        arrived = self.until(self.settled_after(original), 30)
        say(f"After {time.monotonic() - started:.0f}s with nobody touching the Manager, B's edit "
            f"{'reached' if arrived else 'had NOT reached'} A.")
        if arrived:
            return
        self.expect("A kept its own copy", b"peas" not in a.contents()["beds.txt"])
        say("A person pushes the team from B's Manager.")
        self.push_core_from_b()
        arrived = self.until(self.settled_after(original), 15)
        say(f"15s later it {'had' if arrived else 'had NOT'} arrived.")
        if not arrived:
            say("A person fetches and integrates team changes in A's Manager.")
            self.bring_core_to_a()
        self.expect("A then applied B's original edit, with no further edit or Files command",
                    self.until(self.settled_after(original)))
        before = a.head()
        b.edit("garlic by the gate")
        self.expect("B's second edit arrived with nobody's help", self.until(self.settled_after(before)))

    def open_managers(self):
        """The same first edit, with a web Manager open on both computers"""
        a, b = self.a, self.b
        a.open_manager(), b.open_manager()
        a.start_watch(), b.start_watch()
        original = a.head()
        started = time.monotonic()
        b.edit("peas on strings")
        self.expect("B's first edit reached A with nobody's help", self.until(self.settled_after(original), 45))
        say(f"It took {time.monotonic() - started:.0f}s.")
        self.until(lambda: self.manager_a.get_team_sync_status(TEAM) == self.manager_b.get_team_sync_status(TEAM) == "synced", 15)
        heads = [m._team_repo(TEAM).head() for m in (self.manager_a, self.manager_b)]
        time.sleep(12)
        self.expect("Both Managers then settled, with nothing left to push",
                    heads == [m._team_repo(TEAM).head() for m in (self.manager_a, self.manager_b)]
                    and self.manager_a.get_team_sync_status(TEAM) == self.manager_b.get_team_sync_status(TEAM) == "synced")

    def everyday(self):
        """Edits both ways, a manual folder, and a restart with unsent work"""
        a, b = self.a, self.b
        budget = a.home / MANUAL / "2026.txt"
        budget.write_text("seeds 99\n")
        manual = lambda: (a.head(MANUAL), budget.read_text(), self.storage.objects(a.niche_id(MANUAL)))  # noqa: E731
        manual_before = manual()
        self.expect("The harness can see the manual folder's stored objects", bool(manual_before[2]))
        self.warm_up()

        for source, target, line in ((b, a, "marigolds along the path"), (a, b, "garlic by the gate")):
            before = source.head()
            started = time.monotonic()
            source.edit(line)
            arrived = self.until(self.settled_after(before))
            self.expect(f"{source.name}'s edit reached {target.name} in {time.monotonic() - started:.1f}s, same commit and bytes",
                        arrived and line.encode() in target.contents()["beds.txt"])
        before = b.head()
        b.edit("spade", file="tools.txt")
        self.until(self.settled_after(before))
        before = a.head()
        (a.folder / "tools.txt").unlink()
        self.expect("A deletion on A reached B", self.until(self.settled_after(before)) and not (b.folder / "tools.txt").exists())
        head = a.head()
        time.sleep(8)
        self.expect("Nothing more was committed while both sat idle", head == a.head() == b.head())

        say("Storage goes down. B edits, then its watcher is stopped with Ctrl-C.")
        self.storage.stop()
        b.edit("leeks behind the shed")
        self.expect("B saved without storage", self.until(lambda: b.head() != head))
        unsent = b.head()
        self.until(lambda: b.said("Couldn't"))
        self.expect("Ctrl-C ended the command cleanly", b.stop_watch() == 0 and b.said("Stopped."))
        self.storage.start()
        time.sleep(4)
        self.expect("A still has the old version", a.head() == head)
        b.start_watch()
        self.expect("After B's watcher restarted, A got that same commit with no further edit",
                    self.until(self.settled_after(head)) and a.head() == unsent)
        self.expect("The restarted watcher mentioned the unsent commit", b.said("perhaps not uploaded: 1 commit"))
        self.expect("The manual folder kept its edit, and nothing about it was committed or uploaded", manual() == manual_before)

    def pauses(self):
        """An emptied folder, separate edits, and overlapping edits"""
        a, b = self.a, self.b
        self.warm_up()

        say("B's folder is replaced by an empty one, like a drive that has been unplugged.")
        head = b.head()
        kept = b.home / "unplugged"
        b.folder.rename(kept), b.folder.mkdir()
        # The two steps aren't atomic, so the watcher may see a missing folder and stop.
        paused = self.until(lambda: b.said("every file in this folder is gone") or b.watcher.poll() is not None)
        self.expect("B paused or stopped", paused)
        time.sleep(5)
        self.expect("B committed nothing and A kept its files", head == a.head() == b.head() and "beds.txt" in a.contents())
        shutil.rmtree(b.folder), kept.rename(b.folder)
        if b.watcher.poll() is not None:
            say("B's watcher had stopped, so it is started again.")
            b.start_watch()
        b.edit("chard in the corner")
        self.expect("Sync resumed once the files were back", self.until(self.settled_after(head)))

        say("Storage goes down, and both computers edit different lines.")
        base = a.head()
        self.storage.stop()
        text = (a.folder / "beds.txt").read_text()
        (a.folder / "beds.txt").write_text(text.replace("beans\n", "beans on the wall\n"))
        b.edit("beets by the bench")
        self.until(lambda: base not in (a.head(), b.head()))
        self.storage.start()
        together = self.until(self.settled_after(base), 45)
        self.expect("Both edits were combined on both computers", together
                    and b"beans on the wall" in b.contents()["beds.txt"] and b"beets" in a.contents()["beds.txt"])

        say("Storage goes down again, and both computers edit the same line.")
        base = a.head()
        self.storage.stop()
        for computer, where in ((a, "shed"), (b, "pond")):
            text = (computer.folder / "beds.txt").read_text()
            (computer.folder / "beds.txt").write_text(text.replace("by the fence", f"by the {where}"))
        self.until(lambda: base not in (a.head(), b.head()))
        mine = {c.name: c.contents() for c in (a, b)}
        self.storage.start()
        self.expect("One computer paused", self.until(lambda: a.said("Both versions are here") or b.said("Both versions are here"), 45))
        stuck, other = (a, b) if a.said("Both versions are here") else (b, a)
        time.sleep(4)
        self.expect("Neither folder changed", mine == {c.name: c.contents() for c in (a, b)})
        self.expect(f"{stuck.name} holds both commits", stuck.cli(
            "status", stuck.files_root, stuck.alice, TEAM, NICHE, stuck.folder).stdout == "Clean.\n"
            and subprocess.run(["git", "--git-dir", str(files._niche_git_dir(stuck.files_root, stuck.context, NICHE)),
                                "cat-file", "-e", other.head()]).returncode == 0)

        say(f"A person on {stuck.name} runs the commands it printed.")
        stuck.cli("merge", "--from-self", TEAM, NICHE, check=False)
        time.sleep(4)
        marked = (stuck.folder / "beds.txt").read_text()
        self.expect("The watcher left the marked file alone", "<<<<<<<" in marked and stuck.said("a merge is in progress"))
        kept_lines = [line for line in marked.splitlines() if not line.startswith(("<<<<<<<", "=======", ">>>>>>>", "tomatoes"))]
        (stuck.folder / "beds.txt").write_text("\n".join(["tomatoes between shed and pond", *kept_lines]) + "\n")
        before = stuck.head(), other.head()
        stuck.publish(NICHE, stuck.folder)
        self.expect("Watching resumed and both computers have the merged version", self.until(self.settled_after(*before))
                    and b"between shed and pond" in other.contents()["beds.txt"])

    def interruptions(self):
        """Lose the Hub, then lose power at random moments"""
        a, b = self.a, self.b
        self.warm_up()

        say("B's Hub stops, and Alice edits on B.")
        head = b.head()
        _shut_down(b.hub)
        b.edit("chard in the corner")
        self.expect("B says the edit has no saved version yet", self.until(lambda: b.said("hasn't saved a version")))
        self.expect("The edit is still in the folder, uncommitted", b.head() == head and b"chard" in b.contents()["beds.txt"])
        b.start_hub()
        b.wait_for_hub()
        self.expect("Once the Hub was back, the edit arrived", self.until(self.settled_after(head)))

        seed = int.from_bytes(os.urandom(2))
        say(f"Seven times, B edits and everything Files is running on B is killed within 5 seconds. Seed {seed}.")
        moments = random.Random(seed)
        for n in range(7):
            b.edit(f"row {n}", file=f"row{n}.txt")
            a.edit(f"from A {n}", file=f"a{n}.txt")
            time.sleep(moments.uniform(0.5, 5))
            b.kill_watch()
            locks = [p.name for p in pathlib.Path(b.files_root).rglob("*.lock")]
            say(f"Killed. Git locks left behind: {locks or 'none'}")
            b.start_watch()
        everything = {f"row{n}.txt" for n in range(7)} | {f"a{n}.txt" for n in range(7)}
        arrived = self.until(lambda: self.in_step() and everything <= set(a.contents()), 45)
        self.expect("Every edit from both computers reached both, with nobody's help", arrived)
        if not arrived:
            say(f"A lacks {sorted(everything - set(a.contents()))}; B lacks {sorted(everything - set(b.contents()))}")

        say("Now B is killed at the moment its Git has combined two edits but not yet committed the result.")
        merging = pathlib.Path(files._niche_git_dir(b.files_root, b.context, NICHE)) / "MERGE_HEAD"
        caught = False
        for n in range(6):
            b.edit(f"both {n}", file=f"both-b{n}.txt")
            a.edit(f"both {n}", file=f"both-a{n}.txt")
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline and not caught:
                with contextlib.suppress(FileNotFoundError):
                    caught = bool(merging.read_text().strip())  # Git creates it empty first.
            if caught:
                b.kill_watch()
                break
        self.expect("The kill landed during a merge", caught and merging.exists())
        if caught:
            b.start_watch()
            self.expect("B left the interrupted merge for review", self.until(
                lambda: b.said("Paused: a merge is in progress")) and merging.exists())
            b.publish(NICHE, b.folder)
        self.expect("Both computers then held the same version", self.until(
            lambda: self.in_step() and {f"both-a{n}.txt", f"both-b{n}.txt"} <= set(a.contents()), 45))

    def new_key(self):
        """B's upload key is replaced while nothing is edited"""
        a, b = self.a, self.b
        budget = a.home / MANUAL / "2026.txt"
        budget.write_text("seeds 99\n")
        self.warm_up()
        manual = lambda: (a.head(MANUAL), budget.read_text(), self.storage.objects(a.niche_id(MANUAL)))  # noqa: E731
        before, stored, head = manual(), self.storage.objects(a.niche_id()), a.head()
        labels = lambda: upload_key_delivery.current_key(b.root, b.alice, TEAM).label  # noqa: E731
        old_label = labels()
        replace_upload_key(b.root, b.alice, TEAM)
        anyio.run(self.manager_b._tell_hub_team_changed, TEAM)
        self.expect("B has a new key", labels() != old_label)
        time.sleep(15)
        self.expect("B uploaded nothing again", not b.said("everything again")
                    and self.storage.objects(a.niche_id()) == stored)
        self.expect("Neither computer made a commit", head == a.head() == b.head())
        self.expect("The manual folder was left alone", manual() == before)
        b.edit("chard in the corner")
        self.expect("B's next edit still reached A", self.until(self.settled_after(head)))

    def measure(self, label, seconds=60):
        time.sleep(12)  # let MinIO's own totals catch up
        (before, sent_before), started = self.storage.traffic(), time.monotonic()
        time.sleep(seconds)
        (after, sent), minutes = self.storage.traffic(), (time.monotonic() - started) / 60
        counts = {op: round((n - before.get(op, 0)) / minutes) for op, n in after.items() if n != before.get(op, 0)}
        say(f"{label}: {sum(counts.values())} requests and {round((sent - sent_before) / minutes / 1024)} KB "
            f"downloaded a minute, for both computers together. {counts}")
        return counts

    def quiet_looks(self):
        """What looking anyway costs, and that it changes nothing"""
        a, b = self.a, self.b
        budget = a.home / MANUAL / "2026.txt"
        budget.write_text("seeds 99\n")
        self.warm_up()
        state = lambda: (a.head(), b.head(), a.head(MANUAL), budget.read_text(), self.storage.heads_and_counts())  # noqa: E731
        time.sleep(a.look_interval + 2)
        before, lines = state(), (len(a.lines), len(b.lines))
        self.measure("Hubs and watchers", 3 * a.look_interval)
        self.expect("Nothing was saved, uploaded or said", (before, lines) == (state(), (len(a.lines), len(b.lines))))
        a.open_manager(), b.open_manager()
        time.sleep(a.look_interval + 2)  # their first exchange may publish
        before = state()
        self.measure("Hubs, watchers and Managers", 3 * a.look_interval)
        self.expect("Nothing was saved or uploaded with Managers open either", before == state())

    def idle(self):
        """Count storage traffic while nobody edits, at the default settings"""
        a, b = self.a, self.b
        self.warm_up()
        heads = a.head(), b.head()
        measure = self.measure

        for computer in (a, b):
            computer.stop_watch()
            _shut_down(computer.hub)
            computer.watcher_interval = 0 if self.ntfy_url else 60
            computer.start_hub()
            computer.wait_for_hub()
        hubs = measure("Hubs only")
        for computer in (a, b):
            computer.retry = 15
            computer.start_watch()
        both = measure("Hubs and watchers")
        for computer in (a, b):
            computer.open_manager()
        measure("Hubs, watchers and Managers, just opened")
        measure("Hubs, watchers and Managers, a minute later")
        self.expect("The watchers uploaded nothing", both.get("putobject", 0) <= hubs.get("putobject", 0))
        self.expect("Heads stayed still", heads == (a.head(), b.head()))

    def leave_after_upload(self, fault=None, outage=False, b_stays=False):
        """B uploads an edit, then goes away at once"""
        a, b, storage = self.a, self.b, self.storage
        if fault:
            _shut_down(b.hub)
            b.start_hub(faulty=True)
            b.wait_for_hub()
        budget = a.home / MANUAL / "2026.txt"
        budget.write_text("seeds 99\n")
        manual = lambda: (a.head(MANUAL), budget.read_text(), storage.objects(MANUAL))  # noqa: E731
        self.warm_up()

        rounds = 3 * a.watcher_interval
        time.sleep(a.watcher_interval + 5)
        before, old, manual_before = storage.heads_and_counts(), a.head(), manual()
        lines, known = len(a.lines), a.own_count()
        self.expect("Storage and A were still, and A's Hub knew the stored count",
                    f"{a.context.berth_id}: {known}" in "\n".join(
                        content.decode().replace("'", "").replace('"', "")
                        for (_, path), content in before.items() if path == "signals.yaml"))
        if fault:
            b.fault.write_text(fault)
        started = time.monotonic()
        b.edit("basil by the door")
        self.expect("B said it uploaded the edit", self.until(
            lambda: b.head() != old and b.said(f"Uploaded. ({b.head()[:12]})")))
        commit = b.head()
        if not b_stays:
            b.kill_watch(), b.hub.kill(), b.hub.wait()
        after = storage.heads_and_counts()
        changed = sorted(path for (bucket, path) in after if after[bucket, path] != before.get((bucket, path)))
        say(f"B {'stays on' if b_stays else 'is gone'}. Its commit is {commit[:12]}. Heads and counts that changed in storage: {changed}")
        head = f"niches/{b.niche_id()}/{LATEST_LINK_PATH}"
        if fault == "announcement":
            self.expect("B's Hub lost one announcement", b.losses() == 1)
        if fault != "count":
            self.expect("The folder's head and the count both moved", changed == [head, "signals.yaml"])
            arrived = self.until(lambda: a.head() == commit, rounds + 15)
            self.expect(f"B's edit reached A within {time.monotonic() - started:.1f}s of the save",
                        arrived and b"basil" in a.contents()["beds.txt"])
        else:
            say(f"B's Hub has tried to write the count {b.losses()} times.")
            self.expect("Only the folder's head moved", changed == [head])
        if b_stays:
            time.sleep(5)
            self.expect("A still had the old version", a.head() == old)
            b.fault.unlink()
            mended = time.monotonic()
            say(f"B's Hub can write the count again, after trying {b.losses()} times.")
            arrived = self.until(lambda: a.head() == commit, 75 + a.watcher_interval)
            self.expect(f"A had B's exact commit {time.monotonic() - mended:.1f}s later, with nobody's help",
                        arrived and b"basil" in a.contents()["beds.txt"])
            self.expect("The count rose once", a.own_count() == known + 1)
        elif fault == "count" and a.look_interval:
            if outage:
                storage.stop()
                self.expect("A had not looked before storage went down", a.head() == old)
                self.expect("A's next look failed", self.until(
                    lambda: a.said("Couldn't check for changes", lines), a.look_interval + 15))
                storage.start()
                say("Storage is back.")
            arrived = self.until(lambda: a.head() == commit, a.look_interval + 15)
            self.expect(f"A had B's exact commit within {time.monotonic() - started:.1f}s of the save, with B still gone",
                        arrived and b"basil" in a.contents()["beds.txt"])
            time.sleep(a.look_interval + 2)
            self.expect("After one more look, A had applied it once and committed nothing", a.head() == commit
                        and sum("Updated from another" in line for line in a.lines[lines:]) == 1)
            self.expect("A's Hub still knew only the old count", a.own_count() == known)
        elif fault == "count":
            time.sleep(12)  # let MinIO's own totals catch up
            requests = storage.traffic()[0]
            time.sleep(rounds + 5)
            reads = {op: n - requests.get(op, 0) for op, n in storage.traffic()[0].items() if n != requests.get(op, 0)}
            say(f"{time.monotonic() - started:.0f}s after the save, A's Hub knows of {a.own_count()} uploads, as before the edit "
                f"({known}). In the last {rounds + 5}s it made these requests: {reads}")
            self.expect("A's Hub kept reading storage and saw the old count", bool(reads) and a.own_count() == known)
            self.expect("A still had the old version and had said nothing", a.head() == old
                        and b"basil" not in a.contents()["beds.txt"] and len(a.lines) == lines)
            say("Restarting only A's watcher.")
            a.stop_watch()
            started = time.monotonic()
            a.start_watch()
            arrived = self.until(lambda: a.head() == commit)
            self.expect(f"A had B's exact commit {time.monotonic() - started:.1f}s later, with B still gone",
                        arrived and b"basil" in a.contents()["beds.txt"])
        self.expect("The manual folder kept its edit, and nothing about it was uploaded", manual() == manual_before)

    def missed_counter(self):
        """The same, but B's Hub fails to raise the count that A's Hub watches"""
        self.leave_after_upload("count")

    def missed_counter_and_storage(self):
        """The same, and A's next look fails because storage is down"""
        self.leave_after_upload("count", outage=True)

    def missed_announcement(self):
        """B's Hub raises the count, but its ntfy message goes missing"""
        self.leave_after_upload("announcement")

    def late_counter(self):
        """B's Hub fails to raise the count, stays on, and can raise it later"""
        self.leave_after_upload("count", b_stays=True)

    def missed_core_count(self):
        """A newly linked B sends its permission to sign to Core, but Core's count never rises"""
        a, b, storage = self.a, self.b, self.storage
        _shut_down(b.hub)
        b.start_hub(faulty=True)
        b.wait_for_hub()
        a.start_watch(), b.start_watch()
        original = a.head()
        b.edit("peas on strings")
        self.expect("A had B's upload key but not its permission to sign", self.until(lambda: a.said("(missing_authority)")))
        a.open_manager()
        time.sleep(8)  # its first exchange, and any that follows from it
        core = provisioning._team_core_berth_id_from_db(a.root / "Participants" / a.alice / TEAM / "Sync" / "core.db").hex()
        before = storage.heads_and_counts()
        b.fault.write_text(f"count {core}")
        b.open_manager()
        self.expect("B's Manager uploaded Core, and its Hub failed to raise Core's count", self.until(lambda: b.losses() >= 5))
        time.sleep(3)
        after = storage.heads_and_counts()
        changed = sorted(path for where, path in after if after[where, path] != before.get((where, path)))
        self.expect("Only Core's head moved", changed == [LATEST_LINK_PATH])

        started, first = time.monotonic(), b.head()
        b.edit("basil by the door")
        self.expect("B said it uploaded a second edit", self.until(
            lambda: b.head() != first and b.said(f"Uploaded. ({b.head()[:12]})")))
        commit = b.head()
        _shut_down(b.manager), b.kill_watch(), b.hub.kill(), b.hub.wait()
        now = storage.heads_and_counts()
        label = {b.context.berth_id: "Files count", core: "Core count"}
        moved = sorted(next((name for berth, name in label.items() if berth in text.decode()), "another count")
                       if path == "signals.yaml" else path
                       for (where, path), text in now.items() if text != after.get((where, path)))
        say(f"B is gone. Heads and counts that changed with this edit: {moved}")
        self.expect("The folder's head and the Files count both moved", {f"niches/{b.niche_id()}/{LATEST_LINK_PATH}", "Files count"} <= set(moved))
        if a.look_interval:
            arrived = self.until(lambda: a.head() == commit, a.look_interval + 20)
            self.expect(f"A had both of B's edits within {time.monotonic() - started:.1f}s of the last save, with B still gone", arrived)
            return
        arrived = self.until(lambda: a.head() == commit, 30)
        self.expect("30s later nothing had woken A's Manager, and A still had the original line", not arrived and a.head() == original)
        say("Restarting only A's Manager.")
        _shut_down(a.manager)
        started = time.monotonic()
        a.open_manager()
        arrived = self.until(lambda: a.head() == commit)
        self.expect(f"A had both of B's edits {time.monotonic() - started:.1f}s later", arrived)

    def leave_when_told(self, *more):
        """Wait for B to say it isn't needed, then cut its power at once"""
        a, b = self.a, self.b
        done = lambda: b.said("can now use this computer's uploads without it")  # noqa: E731
        deadline = time.monotonic() + 90
        while not done() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.expect("B said it isn't needed", done())
        for process in [b.hub, b.watcher, *more]:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        b.watcher = None
        commit = b.head()
        say(f"B is gone, {'before' if a.head() != commit else 'after'} A had its last edit.")
        left = time.monotonic()
        arrived = self.until(lambda: a.head() == commit, 40)
        self.expect(f"A had it {time.monotonic() - left:.1f}s after B went", arrived and a.contents() == b.contents())

    def warning(self):
        """A newly linked B warns Alice until its Manager has sent its permission to sign"""
        a, b = self.a, self.b
        a.open_manager()
        a.start_watch(), b.start_watch()
        original = a.head()
        b.edit("peas on strings")
        self.expect("B uploaded it, and warned her to open the Manager", self.until(
            lambda: b.said("Uploaded.") and b.said("Open the Manager here")))
        before = len(b.lines)
        b.edit("garlic by the gate")
        self.expect("B repeated the reminder with the next upload", self.until(
            lambda: any("Uploaded." in line and "Keep this computer on" in line for line in b.lines[before:])))
        time.sleep(8)
        self.expect("A still had the original line", a.head() == original)
        b.open_manager()
        self.leave_when_told(b.manager)
        self.expect("B gave the full instructions once", sum("shut this computer down" in line for line in b.lines) == 1)

    def warning_key(self):
        """B's upload key is replaced, and its Hub can't deliver the new one for a while"""
        a, b = self.a, self.b
        _shut_down(b.hub)
        b.start_hub(faulty=True)
        b.wait_for_hub()
        self.warm_up()
        self.until(lambda: b.said("Uploaded."))
        self.expect("B said it isn't needed", self.until(lambda: b.said("uploads without it")))
        before, lines = a.head(), len(b.lines)
        b.edit("chard in the corner")
        self.expect("B's next edit reached A", self.until(self.settled_after(before)))
        time.sleep(3)
        self.expect("B said only that it saved and uploaded it",
                    [line.split("  ")[1].split(" ")[0] for line in b.lines[lines:]] == ["Saved", "Uploaded."])
        b.fault.write_text("key")
        replace_upload_key(b.root, b.alice, TEAM)
        anyio.run(self.manager_b._tell_hub_team_changed, TEAM)
        b.edit("basil by the door")
        self.expect("B warned her to leave this computer on", self.until(lambda: b.said("Leave this computer on", lines)))
        self.expect("It did not send her to the Manager", not b.said("Open the Manager here", lines))
        self.until(lambda: b.said(f"Uploaded. ({b.head()[:12]})") and b.head() != a.head())
        time.sleep(5)
        self.expect("A could not use the edit", a.head() != b.head())
        b.lines.clear()
        b.fault.unlink()
        self.leave_when_told()

    def linked_from(self):
        """A edits just after linking B, with no Manager open, and loses power as soon as it has uploaded"""
        a, b = self.a, self.b
        a.start_watch(), b.start_watch()
        a.edit("peas on strings")
        self.until(lambda: a.said("Uploaded."))
        time.sleep(2)  # Any warning follows at once.
        self.expect("A uploaded it, with no warning", a.said("Uploaded.") and not a.said("down yet"))
        before = a.head()
        a.edit("garlic by the gate")
        self.until(lambda: a.head() != before)
        self.until(lambda: a.said(f"Uploaded. ({a.head()[:12]})"))
        for process in (a.hub, a.watcher):
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        a.watcher = None
        say(f"A is gone, {'before' if b.head() != a.head() else 'after'} B had its last edit.")
        left = time.monotonic()
        self.expect("B had both edits with A gone", self.until(self.in_step, 40))
        say(f"It took {time.monotonic() - left:.1f}s.")

    def interactive(self):
        print("\nThese folders are temporary. Run one command in each of two terminals, then edit either folder.\n")
        for computer in (self.a, self.b):
            setting = shlex.quote(f"SMALL_SEA_FILES_CONFIG={computer.env['SMALL_SEA_FILES_CONFIG']}")
            print(f"  Computer {computer.name}: {computer.folder}\n"
                  f"    PATH={shlex.quote(str(BIN))}:$PATH GIT_CONFIG_GLOBAL=/dev/null env {setting} "
                  f"{shlex.join(computer.watch_command())}\n")
        print("Type 'core' to push the team from B's Manager and fetch it on A, or 'quit' to stop everything.", flush=True)
        for line in sys.stdin:
            if line.strip() == "quit":
                return
            if line.strip() == "core":
                self.push_core_from_b()
                self.bring_core_to_a()
                say("Done.")

    # -- a session with a person --------------------------------------------------

    def session(self, task):
        """Set up one task of files-lid-session.md, then do what the facilitator types."""
        a, b = self.a, self.b
        a_manager = a.open_manager()
        if task == "ordinary":
            a.start_watch(), b.start_watch()
            b.open_manager()
            before = a.head()
            b.edit("peas on strings")
            if not self.until(self.settled_after(before), 120):
                raise SystemExit("B's earlier edit never reached A")
            a.stop_watch(), b.stop_watch()
            _shut_down(b.manager)
            b.manager = None
        # Otherwise B's first warning could name something besides its Manager.
        if not self.until(lambda: "hub" not in b.watch_reply()["keep_open"], 120):
            raise SystemExit("B's Hub still has something to send")
        say(f"B needs to stay on for: {', '.join(b.watch_reply()['keep_open']) or 'nothing'}.")
        for computer in (a, b):
            self.write_watch_script(computer)
        print(f"\nIn the terminal the participant will see, run:\n    sh {shlex.quote(str(b.home / 'watch.sh'))}\n"
              f"In a hidden terminal, run:\n    sh {shlex.quote(str(a.home / 'watch.sh'))}\n", flush=True)
        if not self.until(lambda: all(self.files_pid(c) for c in (a, b)), 600):
            raise SystemExit("Files was not started on both computers")
        print(f"\nB's file: {b.folder / 'beds.txt'}\nA's file: {a.folder / 'beds.txt'} (hide it)\n"
              f"A's Manager: {a_manager} (hide it)\n\n"
              "manager  open the Manager on B\nclose    close B's lid\nopen     open B's lid\n"
              "status   say where B's last edit is\nquit     stop everything and delete both computers\n", flush=True)
        say("Ready.")
        self.task_lines = ([b"Move the kale to the north bed"] if task == "ordinary" else
                           [b"Carrots in bed 2", b"Onions beside the carrots", b"Plant garlic by the gate"])
        self.starter = b.contents().get("beds.txt")
        self.lid_closed = None
        try:
            for line in sys.stdin:
                command = line.strip()
                if command == "quit":
                    return
                if command == "status":
                    self.say_where_the_edit_is()
                elif command == "manager" and not self.lid_closed:
                    self.b_manager = self.b_manager if b.manager else b.open_manager(connect=False)
                    say(f"B's Manager: {self.b_manager}")
                elif command == "close" and not self.lid_closed:
                    self.close_lid()
                elif command == "open" and self.lid_closed:
                    self.lid_closed.set()
                    self.lid_closed = None
                    self.signal_b(signal.SIGCONT)
                    say("B's lid is open.")
                elif command:
                    say(f"Can't do '{command}' now.")
        finally:
            if self.lid_closed:
                self.lid_closed.set()
                self.signal_b(signal.SIGCONT)
            for computer in (a, b):
                with contextlib.suppress(ProcessLookupError):
                    os.kill(self.files_pid(computer), signal.SIGINT)

    def write_watch_script(self, computer):
        # The outer shell stays in front of Files, so that stopping Files
        # doesn't hand the terminal back to the person's own shell.
        command = shlex.join(["ssc-files", "watch", TEAM, NICHE])
        inner = f"echo $$ > {shlex.quote(str(computer.home / 'files.pid'))}; exec {command}"
        (computer.home / "watch.sh").write_text(
            f"export PATH={shlex.quote(str(BIN))}:$PATH GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1\n"
            f"export SMALL_SEA_FILES_CONFIG={shlex.quote(computer.env['SMALL_SEA_FILES_CONFIG'])}\n"
            f"clear\necho '$ {command}'\nsh -c {shlex.quote(inner)}\nexit $?\n")

    def files_pid(self, computer):
        path = computer.home / "files.pid"
        return int(path.read_text() or 0) if path.exists() else 0

    def signal_b(self, number):
        """Stop or continue everything running on B, as closing or opening its lid would."""
        for process in filter(None, (self.b.hub, self.b.manager)):
            os.killpg(process.pid, number)
        with contextlib.suppress(ProcessLookupError):
            os.kill(self.files_pid(self.b), number)

    def close_lid(self):
        # Stop the sender before inspecting either folder. Even a status
        # request can give B time to finish the upload we meant to interrupt.
        self.signal_b(signal.SIGSTOP)
        closed = time.monotonic()
        self.lid_closed = threading.Event()
        say("B's lid is closed.")
        target = self.say_where_the_edit_is()
        if target is not None:
            threading.Thread(target=self.report_arrival, args=(self.lid_closed, closed, target), daemon=True).start()

    def say_where_the_edit_is(self):
        """Return B's file to wait for, if B changed it and A doesn't already have it."""
        b = self.b
        target = b.contents().get("beds.txt")
        if target is None:
            say("beds.txt is missing on B. Check whether it was deleted or renamed and record the outcome by hand.")
            return None
        if target == self.starter:
            say("B's file has no saved change. Check the editor.")
            return None
        # People reword and mistype. Say so, but still follow what they saved.
        written = {line.strip() for line in target.splitlines()}
        missing = [line.decode() for line in self.task_lines if line not in written]
        if missing:
            say(f"B's file doesn't have these lines as printed: {'; '.join(missing)}. Check for a typo or an unsaved edit.")
        if self.a.contents().get("beds.txt") == target:
            say("A already has B's saved file.")
            return None
        if self.lid_closed:
            # Avoid querying a suspended Hub or a database its writer may have locked.
            say("A doesn't have B's saved file yet. Check B's terminal for the last upload and any warning.")
            return target
        saved = subprocess.run(["git", "--git-dir", files._niche_git_dir(b.files_root, b.context, NICHE), "show", "HEAD:beds.txt"],
                               capture_output=True).stdout
        last = files.last_upload(b.files_root, b.alice, b.context, NICHE)
        where = ("in B's folder, not yet saved by Files" if saved != target else
                 "uploaded, but A doesn't have it" if last and last["head"] == b.head() else
                 "saved on B, not uploaded")
        say(f"B's last edit: {where}. Hub dependencies: {', '.join(b.watch_reply()['keep_open']) or 'none'}.")
        return target

    def report_arrival(self, opened, closed, target):
        while not opened.is_set():
            if self.a.contents().get("beds.txt") == target and not opened.is_set():
                say(f"A had B's last edit {time.monotonic() - closed:.1f}s after the lid closed.")
                return
            opened.wait(0.5)
        say(f"Didn't observe B's saved file on A during the {time.monotonic() - closed:.0f}s the lid was closed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", choices=["first_edit", "open_managers", "everyday", "pauses", "interruptions", "new_key", "idle",
                                             "leave_after_upload", "missed_counter", "missed_counter_and_storage",
                                             "missed_announcement", "late_counter", "missed_core_count", "quiet_looks", "warning", "warning_key", "linked_from"])
    parser.add_argument("--hub-interval", type=int, default=5,
                        help="seconds between the Hubs' background rounds (a Hub's own default is 60)")
    parser.add_argument("--ntfy", action="store_true", help="turn off the Hubs' polling and use a local ntfy server")
    parser.add_argument("--keep-polling", action="store_true", help="with --ntfy, leave the Hubs' polling on too")
    parser.add_argument("--look-every", type=int, default=0,
                        help="seconds between the Hubs' reminders to look in storage (a Hub's own default is 300)")
    parser.add_argument("--session", choices=["ordinary", "warning"],
                        help="set up a task for a person, with ntfy and the Hubs' and Files' own default intervals")
    args = parser.parse_args()
    if args.session:
        if args.check:
            parser.error("choose --check or --session")
        args.ntfy = args.keep_polling = True
        args.hub_interval, args.look_every = 60, 300
    Computer.look_interval = args.look_every
    if args.check in ("missed_counter_and_storage", "quiet_looks") and not args.look_every:
        parser.error(f"{args.check} needs --look-every")
    if args.check == "missed_announcement" and not (args.ntfy and args.keep_polling):
        parser.error("missed_announcement needs --ntfy --keep-polling")
    if args.check == "warning_key" and args.ntfy and not args.keep_polling:
        parser.error("warning_key needs polling, because the Hub retries a failed key delivery on a later pass")
    if args.check == "missed_counter" and args.ntfy and not args.look_every:
        parser.error("missed_counter counts the Hubs' polling rounds, which --ntfy turns off")
    with contextlib.ExitStack() as stack:
        tmp = pathlib.Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="files-watch-", ignore_cleanup_errors=True)))
        say("Starting MinIO and two Hubs, and linking two computers")
        if args.ntfy:
            run = Run(tmp.resolve(), stack, args.hub_interval if args.keep_polling else 0,
                      stack.enter_context(local_ntfy())["url"])
        else:
            run = Run(tmp.resolve(), stack, args.hub_interval)
        if args.check:
            check = getattr(run, args.check)
            say(f"== {check.__doc__} ==")
            check()
            for computer in (c for c in (run.a, run.b) if c.watcher):
                run.expect(f"{computer.name}'s watcher stopped cleanly", computer.stop_watch() == 0)
        else:
            with contextlib.suppress(KeyboardInterrupt):
                run.session(args.session) if args.session else run.interactive()
    if run.failed:
        raise SystemExit(f"{len(run.failed)} check(s) failed: {'; '.join(run.failed)}")
    say("Finished; every process is stopped.")


if __name__ == "__main__":
    main()
