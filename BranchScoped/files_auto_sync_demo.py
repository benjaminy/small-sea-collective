"""Keep one folder in step on Alice's two computers while she uses her own editor (issue 322).

Computers A and B are set up as in the signed Files micro test, and complete a
handoff in each direction.
Then a loop polls both.
Save a file in either checkout and it should appear in the other.

`AutoSync` is the part Files would own.
It sees one device's checkout, Files data and Hub, and nothing of the other device.
Everything else here is the harness: it sets up the devices, takes turns
between them, simulates outages and measures.

Lines marked [A] and [B] are what Files on that computer knows.
Lines marked [demo] come from the harness.

Run from the repository root with local MinIO installed:

    GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 \\
        .venv/bin/python BranchScoped/files_auto_sync_demo.py

Add `--check` to run the checks in files-auto-sync.md without a person.
"""
import argparse
import collections
import contextlib
import datetime
import functools
import inspect
import logging
import os
import pathlib
import select
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO), str(REPO / "tests")]

import anyio  # noqa: E402
import boto3  # noqa: E402
import httpx  # noqa: E402
import pytest  # noqa: E402
from botocore.exceptions import BotoCoreError, EndpointConnectionError  # noqa: E402

import test_files_two_device_capstone as capstone  # noqa: E402
from cod_sync.git import GitCmdFailed  # noqa: E402
from cod_sync.protocol import CodSyncError  # noqa: E402
from cod_sync.repo import Repo  # noqa: E402
from cod_sync.store import StoreError  # noqa: E402
from small_sea_client.client import SmallSeaError, SmallSeaHubUnavailable  # noqa: E402
from small_sea_hub.backend import SmallSeaBackend  # noqa: E402
from ssc_files import files, sync  # noqa: E402
from ssc_files.cli import display_path  # noqa: E402
from test_support import minio_server_gen  # noqa: E402

TEAM = capstone.TEAM

# Failures after which trying again later is reasonable.
# BotoCoreError is here only because the in-process Hub lets its own exceptions
# through to the caller; over a real connection Files would see an HTTP error.
RETRY_LATER = (sync.FilesSyncError, StoreError, CodSyncError, SmallSeaError,
               SmallSeaHubUnavailable, httpx.HTTPError, BotoCoreError)

# Files an editor or file manager leaves beside the real one while it is open.
# Without this, an open editor would send its scratch files to the other
# computer, and would make this checkout look dirty and block updates.
EDITOR_SCRATCH = ["*.swp", "*.swo", "*.swx", "4913", "*~", ".#*", "#*#", "~$*", ".~lock.*#", ".DS_Store"]


def clock():
    return datetime.datetime.now().strftime("%H:%M:%S")


def demo_says(text):
    print(f"{clock()} [demo] {text}", flush=True)


class AutoSync:
    """Files' automatic sync of one folder on one device.

    Each poll works out what to do from the checkout, the local history and the
    store, so nothing has to be remembered across a restart.
    """

    def __init__(self, name, files_root, participant_hex, context, niche, http, make_signer, settle):
        self.name = name
        self.files_root = files_root
        self.participant_hex = participant_hex
        self.context = context
        self.niche = niche
        self.http = http
        self.make_signer = make_signer
        self.settle = settle
        self.checkout = pathlib.Path(files.get_checkout(files_root, participant_hex, context, niche))
        self.niche_repo = Repo(files._niche_git_dir(files_root, context, niche))
        self.registry_repo = Repo(files._registry_git_dir(files_root, context))
        self.unsettled = None  # (fingerprint, when first seen)
        self.last_state = None
        self.events = []  # (time, kind, commit)

    # -- what Files tells Alice ---------------------------------------------

    def say(self, text):
        print(f"{clock()} [{self.name}]    {text}", flush=True)

    def say_once(self, state, text):
        """Report a lasting condition when it starts, not on every poll."""
        if state != self.last_state:
            self.say(text)
        self.last_state = state

    def record(self, kind, commit, when=None):
        self.events.append((when or time.time(), kind, commit))

    # -- one poll -----------------------------------------------------------

    def poll(self):
        if self.merge_in_progress():
            self.say_once("merging", "Paused: someone started merging this folder by hand. "
                                     "Nothing here is saved or sent until they finish.")
            return
        try:
            if self.save_local():
                self.exchange()
        except GitCmdFailed as exc:
            self.say_once(("git", str(exc)), f"Git refused, so nothing moved; will try again: {exc}")

    def merge_in_progress(self):
        return any(repo.resolve_ref("MERGE_HEAD") for repo in (self.niche_repo, self.registry_repo))

    # -- outgoing -----------------------------------------------------------

    def fingerprint(self):
        """Name, time and size of everything in the checkout, to see when saving has stopped."""
        entries = []
        for path in sorted([self.checkout, *self.checkout.rglob("*")]):
            with contextlib.suppress(FileNotFoundError):
                stat = path.lstat()
                entries.append((str(path), stat.st_mtime_ns, stat.st_size))
        return entries

    def save_local(self):
        """Commit a settled local edit. Return False while an edit is still settling."""
        if not files.status(self.files_root, self.participant_hex, self.context, self.niche, self.checkout):
            self.unsettled = None
            return True
        now = time.monotonic()
        seen = self.fingerprint()
        if self.unsettled is None or self.unsettled[0] != seen:
            self.unsettled = (seen, now)
        if now - self.unsettled[1] < self.settle:
            return False
        self.unsettled = None
        commit = files.publish(self.files_root, self.participant_hex, self.context, self.niche,
                               str(self.checkout), message="Automatic save", signer=self.make_signer())
        self.say(f"Saved here as {commit[:12]}")
        self.record("saved", commit, max(mtime for _path, mtime, _size in seen) / 1e9)
        return True

    # -- exchange -----------------------------------------------------------

    def exchange(self):
        """Fetch, then apply, combine or send, stopping only where changes overlap."""
        try:
            fetched = self.call(sync.fetch_self_via_hub)
        except sync.SelfFetchNoHeadError:
            fetched = sync.SelfFetchResult(None, None)
        except (*RETRY_LATER, files.UnauthorizedHistoryError) as exc:
            self.report_failure("check for changes", exc)
            return

        outstanding = sync.self_conflict_status(
            self.files_root, self.participant_hex, self.context, self.niche)
        registry = self.compare(self.registry_repo, fetched.registry_sha, outstanding.registry_shas)
        niche = self.compare(self.niche_repo, fetched.niche_sha, outstanding.niche_shas)

        relations = {registry, niche}
        if relations & {"behind", "split"} and not self.apply(fetched, niche):
            return
        if relations & {"ahead", "split"} and not self.send():
            return
        self.last_state = None

    def compare(self, repo, stored, outstanding):
        """How local history relates to the stored head: same, ahead, behind or split."""
        head = repo.head()
        if outstanding:
            only_new_work = outstanding == [stored] and repo.is_ancestor(head, stored)
            return "behind" if only_new_work else "split"
        return "same" if head == stored else "ahead"

    def apply(self, fetched, niche):
        try:
            self.call(functools.partial(sync.merge_self, refuse_conflicts=True))
        except sync.WouldConflictError as exc:
            self.pause_for_person(exc.scope, fetched, exc.paths)
            return False
        except sync.DirtyCheckoutError:
            self.say("An update arrived while this folder was being edited. "
                     "Saving the edit first; the update waits.")
            return False
        except (*RETRY_LATER, files.UnauthorizedHistoryError) as exc:
            self.report_failure("apply the update", exc)
            return False
        if niche == "behind":
            self.say(f"Updated to {fetched.niche_sha[:12]}")
            self.record("applied", fetched.niche_sha)
        elif niche == "split":
            combined = self.niche_repo.head()
            self.say(f"Combined changes made here and on another computer, as {combined[:12]}")
            self.record("combined", combined)
            self.record("applied", fetched.niche_sha)
        return True

    def send(self):
        commit = self.niche_repo.head()
        try:
            self.call(sync.push_via_hub)
        except sync.NothingToPushError:
            return True
        except RETRY_LATER as exc:
            # This includes losing a race to another device; the next fetch sorts that out.
            self.report_failure("upload", exc)
            return False
        self.say(f"Uploaded {commit[:12]}")
        self.record("uploaded", commit)
        return True

    def call(self, operation):
        return anyio.run(functools.partial(
            operation, self.files_root, self.participant_hex, TEAM, self.niche, _http_client=self.http))

    def report_failure(self, action, exc):
        cause = exc.niche_error if isinstance(exc, sync.SelfFetchPartialError) else exc
        if isinstance(cause, (files.UnauthorizedHistoryError, sync.UnauthorizedHistoryError)):
            reasons = ", ".join(sorted({row["result"] for row in cause.refusals}))
            self.say_once(("refused", reasons),
                          f"Refused an update this computer could not verify ({reasons}). Nothing was applied.")
        else:
            self.say_once(("waiting", action),
                          f"Couldn’t {action} ({type(cause).__name__}). Your saved work is here; will keep trying.")

    def pause_for_person(self, scope, fetched, paths):
        if scope == "registry":
            self.say_once(("split", "registry"), "Paused: the two computers changed the list of folders separately.")
            return
        if not paths:
            self.say_once(("split", "several"), "Paused: several unrelated versions of this folder are waiting.")
            return
        mine = self.niche_repo.head()
        git_dir = self.niche_repo.git_dir
        self.say_once(("split", fetched.niche_sha), (
            f"Paused: {', '.join(map(display_path, paths))} changed in overlapping ways here and on another computer.\n"
            f"             This computer’s version:  {mine[:12]} (what you see in the folder)\n"
            f"             The other version:        {fetched.niche_sha[:12]} (kept here, not applied)\n"
            f"             See the differences:      git --git-dir '{git_dir}' diff {mine[:12]} {fetched.niche_sha[:12]}\n"
            "             Someone needs to choose one version or combine them. "
            "Until then, new edits are saved here but not sent."))


# -- harness ------------------------------------------------------------------


class Outage:
    """Cut one device's Hub off from storage, and count bytes downloaded.

    A cut-off Hub gets the error botocore raises when it cannot connect.
    """

    def __init__(self, monkeypatch, env):
        self.cut_off = set()
        self.bytes_down = collections.Counter()
        names = {id(env.a.backend): "A", id(env.b.backend): "B"}
        real_client = boto3.client

        def client(*args, **kwargs):
            made = real_client(*args, **kwargs)
            frame = inspect.currentframe()
            while frame and not isinstance(frame.f_locals.get("self"), SmallSeaBackend):
                frame = frame.f_back
            name = names.get(id(frame.f_locals["self"])) if frame else None

            def before(**_):
                if name in self.cut_off:
                    raise EndpointConnectionError(endpoint_url="(simulated outage)")

            def after(parsed, **_):
                self.bytes_down[name] += parsed.get("ContentLength") or 0

            made.meta.events.register("before-call.s3.*", before)
            made.meta.events.register("after-call.s3.GetObject", after)
            return made

        monkeypatch.setattr(boto3, "client", client)


class Demo:
    def __init__(self, env, monkeypatch, interval, settle):
        self.env = env
        self.monkeypatch = monkeypatch
        self.interval = interval
        self.outage = Outage(monkeypatch, env)
        self.devices = {"A": env.a, "B": env.b}
        self.sync = {}
        for name, context in (("A", env.ctx_a), ("B", env.ctx_b)):
            device = self.devices[name]
            exclude = files._niche_git_dir(device.files_root, context, env.niche) / "info" / "exclude"
            exclude.parent.mkdir(exist_ok=True)
            exclude.write_text("".join(f"{pattern}\n" for pattern in EDITOR_SCRATCH))
            self.sync[name] = AutoSync(
                name, device.files_root, env.alice_hex, context, env.niche, device.http,
                functools.partial(self.signer, device), settle)
        self.reported = set()
        self.traffic_mark = 0

    def signer(self, device):
        return anyio.run(functools.partial(device.signer, TEAM, _http_client=device.http))

    @contextlib.contextmanager
    def acting_as(self, name):
        """Point Files' process-wide config and signer at one device."""
        device = self.devices[name]
        device.use_files()
        self.monkeypatch.setattr(sync, "commit_signer", device.signer)
        yield device

    # -- setup --------------------------------------------------------------

    def exchange_first_edits(self):
        """Complete a signed handoff each way, driving the Hub and Manager by hand."""
        env = self.env
        a, b = self.sync["A"], self.sync["B"]
        for sync_ in (a, b):
            sync_.settle, sync_.kept_settle = 0, sync_.settle

        self.edit("B", "beans on the trellis")
        self.poll("B")
        demo_says("Setup step: B's Hub runs a watcher pass, uploading its sender key for A")
        env.b.watcher_pass()
        demo_says("Setup step: B's Manager pushes Core, which holds B's permission to sign")
        anyio.run(env.manager_b.push_team, TEAM)
        demo_says("Setup step: A's Hub runs a watcher pass, collecting B's sender key")
        env.a.watcher_pass()
        demo_says("Setup step: A's Manager fetches and integrates B's Core")
        (participant,) = env.manager_a.list_teammates(TEAM)
        anyio.run(env.manager_a.fetch_teammate_core, TEAM, participant["id"])
        env.manager_a.integrate_core_sources(TEAM)
        self.poll("A")
        self.edit("A", "squash in the corner")
        self.poll("A")
        self.poll("B")
        if not self.in_step():
            raise SystemExit("Setup failed: the computers did not reach the same commit.")
        for sync_ in (a, b):
            sync_.settle = sync_.kept_settle
        demo_says(f"Setup done: each computer verified and applied the other's edit; both are at {self.head('A')[:12]}")

    # -- running ------------------------------------------------------------

    def poll(self, name):
        with self.acting_as(name):
            self.sync[name].poll()
        self.report_arrivals()

    def poll_both(self):
        self.poll("A")
        self.poll("B")

    def report_arrivals(self):
        """Measure from the time of the save to the other checkout changing."""
        saved = {commit: when for s in self.sync.values() for when, kind, commit in s.events if kind == "saved"}
        for s in self.sync.values():
            for when, kind, commit in s.events:
                if kind == "applied" and commit in saved and commit not in self.reported:
                    self.reported.add(commit)
                    demo_says(f"{commit[:12]} took {when - saved[commit]:.1f}s from save to the other checkout")

    def head(self, name):
        return self.sync[name].niche_repo.head()

    def contents(self, name):
        checkout = self.sync[name].checkout
        return {str(p.relative_to(checkout)): p.read_bytes() for p in checkout.rglob("*") if p.is_file()}

    def in_step(self):
        return self.head("A") == self.head("B") and self.contents("A") == self.contents("B")

    def set_online(self, name, online):
        (self.outage.cut_off.discard if online else self.outage.cut_off.add)(name)
        demo_says(f"Simulated: {name}'s Hub {'can reach storage again' if online else 'cannot reach storage'}")

    def edit(self, name, line, file="beds.txt"):
        """Append a line with a separate process, standing in for an editor."""
        subprocess.run(["sh", "-c", 'printf "%s\\n" "$1" >> "$2"', "sh", line,
                        str(self.sync[name].checkout / file)], check=True)

    def status(self):
        calls = collections.Counter(owner for owner, _op, _bucket in self.env.spy.calls[self.traffic_mark:])
        for name in self.sync:
            demo_says(f"{name}: at {self.head(name)[:12]}; since the last status, {calls[name]} storage requests "
                      f"and {self.outage.bytes_down[name]} bytes downloaded")
        demo_says(f"Same commit and contents on both: {self.in_step()}")
        self.reset_traffic()

    def reset_traffic(self):
        self.traffic_mark = self.env.spy.mark()
        self.outage.bytes_down.clear()

    # -- with a person --------------------------------------------------------

    def interactive(self):
        print(f"""
Edit files in either directory with any editor. Changes are shared automatically.
Both directories are temporary, and are deleted when the demo stops.

  Computer A:  {self.sync["A"].checkout}
  Computer B:  {self.sync["B"].checkout}

Demonstrator's controls, which stand in for the world and not for a sync button:
  offline A | offline B | online A | online B | status | quit
""", flush=True)
        self.reset_traffic()
        typed = ""
        while True:
            self.poll_both()
            if not select.select([sys.stdin], [], [], self.interval)[0]:
                continue
            chunk = os.read(sys.stdin.fileno(), 4096).decode()
            if not chunk:
                return
            *lines, typed = (typed + chunk).split("\n")
            for line in lines:
                words = line.split()
                if words == ["quit"]:
                    return
                if words == ["status"]:
                    self.status()
                elif len(words) == 2 and words[0] in ("offline", "online") and words[1].upper() in self.sync:
                    self.set_online(words[1].upper(), words[0] == "online")
                elif words:
                    demo_says("Commands: offline A, offline B, online A, online B, status, quit")


class Checks:
    """The run sheet's checks, with scripted edits in place of a person."""

    NAMES = ["both_ways", "idle", "open_editor", "outage", "separate_edits", "conflict", "edit_during_fetch"]

    def __init__(self, demo):
        self.demo = demo
        self.failed = []

    def expect(self, what, passed):
        demo_says(f"{'PASS' if passed else 'FAIL'}: {what}")
        if not passed:
            self.failed.append(what)

    def run_until(self, done, limit=30):
        deadline = time.monotonic() + limit
        while not done() and time.monotonic() < deadline:
            self.demo.poll_both()
            time.sleep(self.demo.interval)
        return done()

    def polls(self, count):
        for _ in range(count):
            self.demo.poll_both()
            time.sleep(self.demo.interval)

    def saved_since(self, name, old_head):
        return lambda: self.demo.head(name) != old_head

    def paused(self, name):
        state = self.demo.sync[name].last_state
        return isinstance(state, tuple) and state[0] == "split"

    def merge_by_hand(self, name):
        with self.demo.acting_as(name):
            self.demo.sync[name].call(sync.merge_self)

    def run(self, names):
        for check in (getattr(self, name) for name in names):
            print(f"\n== {check.__doc__} ==", flush=True)
            check()
        return self.failed

    def both_ways(self):
        """An edit on B reaches A, and an edit on A reaches B"""
        demo = self.demo
        for name, other, line in (("B", "A", "marigolds along the path"), ("A", "B", "garlic by the gate")):
            before = demo.head(name)
            demo.edit(name, line)
            arrived = self.run_until(lambda: demo.head(name) != before and demo.in_step())
            self.expect(f"{name}'s edit reached {other} with the same commit and bytes",
                        arrived and line.encode() in demo.contents(other)["beds.txt"])

    def idle(self):
        """Nothing happens while nobody edits"""
        demo = self.demo
        heads = demo.head("A"), demo.head("B")
        demo.reset_traffic()
        started = time.monotonic()
        self.polls(5)
        demo_says(f"5 polls of each computer took {time.monotonic() - started:.1f}s, "
                  f"including {demo.interval}s between polls")
        self.expect("Heads stayed put", heads == (demo.head("A"), demo.head("B")))
        operations = collections.Counter(op for _owner, op, _bucket in demo.env.spy.calls[demo.traffic_mark:])
        demo_says(f"Storage requests: {dict(operations)}")
        self.expect("Idle polls uploaded nothing", "PutObject" not in operations)
        demo.status()

    def open_editor(self):
        """An editor's scratch file stays put and does not block updates"""
        demo = self.demo
        swap = demo.sync["A"].checkout / ".beds.txt.swp"
        swap.write_bytes(b"scratch")
        before = demo.head("B")
        demo.edit("B", "leeks behind the shed")
        arrived = self.run_until(lambda: demo.head("B") != before and demo.head("A") == demo.head("B"))
        self.expect("A updated while an editor had the file open", arrived)
        self.expect("The scratch file did not reach B", ".beds.txt.swp" not in demo.contents("B"))
        swap.unlink()

    def outage(self):
        """B saves without storage, then reconnects"""
        demo = self.demo
        before = demo.head("B")
        demo.set_online("B", False)
        demo.edit("B", "peas on strings")
        self.expect("B committed locally", self.run_until(self.saved_since("B", before)))
        offline_commit = demo.head("B")
        self.polls(3)
        self.expect("A still had the old commit", demo.head("A") == before)
        demo.set_online("B", True)
        self.expect("A got B's exact commit, with no further edit",
                    self.run_until(demo.in_step) and demo.head("A") == offline_commit)

    def conflict(self):
        """Both computers change the same line offline"""
        demo = self.demo
        base = demo.head("A")
        mine = {}
        for name, line in (("A", b"tomatoes by the shed"), ("B", b"tomatoes by the pond")):
            demo.set_online(name, False)
            path = demo.sync[name].checkout / "beds.txt"
            path.write_bytes(path.read_bytes().replace(b"tomatoes by the fence", line))
            mine[name] = path.read_bytes()
        self.run_until(lambda: base not in (demo.head("A"), demo.head("B")))
        commits = demo.head("A"), demo.head("B")
        demo.set_online("A", True)
        demo.set_online("B", True)
        self.expect("One computer paused", self.run_until(lambda: self.paused("A") or self.paused("B")))
        self.polls(3)
        self.expect("Neither checkout nor commit changed",
                    commits == (demo.head("A"), demo.head("B"))
                    and all(demo.contents(n)["beds.txt"] == mine[n] for n in mine))
        stuck, other = ("A", "B") if self.paused("A") else ("B", "A")
        self.expect(f"{stuck} holds both commits",
                    all(demo.sync[stuck].niche_repo.has_commit(commit) for commit in commits))
        demo_says(f"{other} shows no sign of the split; its own state is {demo.sync[other].last_state}")

        demo.edit(stuck, "written while paused")
        self.expect("An edit made while paused was still saved locally",
                    self.run_until(self.saved_since(stuck, demo.head(stuck))) and self.paused(stuck))

        demo_says(f"A person merges by hand on {stuck}, which leaves conflict markers")
        try:
            self.merge_by_hand(stuck)
            self.expect("The merge conflicted", False)
        except sync.PullConflictError:
            pass
        head = demo.head(stuck)
        self.expect("There are conflict markers", b"<<<<<<<" in demo.contents(stuck)["beds.txt"])
        self.polls(4)
        self.expect("The loop did not commit the conflict markers", demo.head(stuck) == head)

        demo_says("The person resolves the conflict and publishes")
        resolved = mine[stuck].replace(b"tomatoes by the ", b"tomatoes between shed and pond, not the ")
        s = demo.sync[stuck]
        with demo.acting_as(stuck) as device:
            (s.checkout / "beds.txt").write_bytes(resolved)
            files.publish(s.files_root, s.participant_hex, s.context, s.niche, str(s.checkout),
                          message="Resolved", signer=demo.signer(device))
        self.expect("Automatic sync resumed and both computers match",
                    self.run_until(demo.in_step) and demo.contents(other)["beds.txt"] == resolved)

    def edit_during_fetch(self):
        """A is edited while it fetches B's change, in a different file"""
        demo = self.demo
        a = demo.sync["A"]
        real_fetch = sync.fetch_self_via_hub
        before = demo.head("A")
        injected = []

        async def fetch_then_edit(files_root, *args, **kwargs):
            result = await real_fetch(files_root, *args, **kwargs)
            if files_root == a.files_root and result.niche_sha != before and not injected:
                injected.append(True)
                demo.edit("A", "typed during the fetch", file="notes.txt")
            return result

        sync.fetch_self_via_hub = fetch_then_edit
        try:
            demo.edit("B", "kale by the compost")
            together = self.run_until(lambda: injected and demo.head("A") != before and demo.in_step())
        finally:
            sync.fetch_self_via_hub = real_fetch
        self.expect("Both computers have both edits, with nobody's help",
                    together and demo.contents("B")["notes.txt"] == b"typed during the fetch\n"
                    and b"kale" in demo.contents("A")["beds.txt"])

    def separate_edits(self):
        """Both computers change different lines of one file offline"""
        demo = self.demo
        base = demo.head("A")
        for name in ("A", "B"):
            demo.set_online(name, False)
        path = demo.sync["A"].checkout / "beds.txt"
        path.write_bytes(path.read_bytes().replace(b"beans on the trellis", b"beans on the wall"))
        demo.edit("B", "beets by the bench")
        self.run_until(lambda: base not in (demo.head("A"), demo.head("B")))
        commits = demo.head("A"), demo.head("B")
        for name in ("A", "B"):
            demo.set_online(name, True)
        self.expect("Both computers settled on the same commit", self.run_until(demo.in_step))
        text = demo.contents("A")["beds.txt"]
        self.expect("It holds both edits", b"beans on the wall" in text and b"beets by the bench" in text)
        self.expect("Both original commits are in its history",
                    all(demo.sync["A"].niche_repo.is_ancestor(commit, "HEAD") for commit in commits))
        head = demo.head("A")
        self.polls(3)
        self.expect("Combining did not set off more commits", head == demo.head("A") == demo.head("B"))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", nargs="*", choices=Checks.NAMES, metavar="NAME",
                        help="run scripted checks instead of waiting for edits; "
                             f"all of them, or any of: {', '.join(Checks.NAMES)}")
    parser.add_argument("--interval", type=float, default=0.5, help="seconds between polls")
    parser.add_argument("--settle", type=float, default=1.0,
                        help="seconds a folder must stay unchanged before an edit counts as saved")
    args = parser.parse_args()

    failed = []
    with contextlib.ExitStack() as stack:
        tmp = pathlib.Path(stack.enter_context(tempfile.TemporaryDirectory(
            prefix="files-auto-sync-", ignore_cleanup_errors=True)))
        monkeypatch = stack.enter_context(pytest.MonkeyPatch.context())
        minio_gen = minio_server_gen.__wrapped__()
        # Resuming the fixture's generator runs its teardown, which stops MinIO.
        stack.callback(next, minio_gen, None)
        start_minio = next(minio_gen)
        endpoint = []

        def start_and_remember():
            server = start_minio()
            endpoint.append(server["endpoint"])
            return server

        logging.getLogger("httpx").setLevel(logging.WARNING)
        demo_says("Setting up two computers (this takes a few seconds)")
        env = capstone._two_devices_until_b_has_files(
            tmp, monkeypatch, start_and_remember, b_watches_before_edit=False)
        demo = Demo(env, monkeypatch, args.interval, args.settle)
        demo.exchange_first_edits()
        try:
            if args.check is not None:
                failed = Checks(demo).run(args.check or Checks.NAMES)
            else:
                demo.interactive()
        except KeyboardInterrupt:
            print()
        env.db_guard.assert_clean()
        demo_says("Files opened no Manager-owned database.")

    try:
        urllib.request.urlopen(f"{endpoint[0]}/minio/health/live", timeout=2)
        stopped = False
    except urllib.error.URLError:
        stopped = True
    demo_says(f"Stopped. MinIO stopped: {stopped}; temporary directories removed: {not tmp.exists()}")
    if not (stopped and not tmp.exists()):
        failed.append("teardown")
    if failed:
        raise SystemExit(f"{len(failed)} check(s) failed: {'; '.join(failed)}")


if __name__ == "__main__":
    main()
