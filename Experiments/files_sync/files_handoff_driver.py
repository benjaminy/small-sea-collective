"""Let a demonstrator interrupt a real two-device Files handoff (issue 322).

Phone A and newly linked laptop B are set up as in the signed Files micro test.
B edits the garden plan offline, then reconnects and runs its handoff steps one
at a time.
The demonstrator may stop B after any step; A then tries to get the edit from
storage alone.
After an early stop, B can reconnect to finish, and A retries.
A second edit on B then checks whether the Files upload alone is enough.

"Offline" means the driver withholds every operation that contacts storage for
that device, including Hub watcher passes.
Both Hubs keep running, because `files.publish` signs through the local Hub.
The network stays available; the driver simply does not ask.
This works because each Hub runs in a `TestClient`, which never starts the
Hub's background watch loop.

Lines marked [Files] are what the Files app could tell Alice.
Lines marked [driver] are the demonstrator's controls and observations.

Run from the repository root with local MinIO installed:

    GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 \\
        .venv/bin/python Experiments/files_sync/files_handoff_driver.py

Pass `--stop upload|watcher|core` to choose B's stopping point without prompts.

Pass `--session automatic|manual` to run a session with a person in Alice's place.
It shows only what Files could tell Alice on one device at a time, and prints
the technical trace when the session ends.
There `--stop` still chooses where B stops, and defaults to `upload`.
"""
import argparse
import collections
import contextlib
import dataclasses
import datetime
import functools
import io
import logging
import pathlib
import sqlite3
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "tests")]

import anyio  # noqa: E402
import pytest  # noqa: E402

import test_files_two_device_capstone as capstone  # noqa: E402
from cod_sync.repo import Repo  # noqa: E402
from small_sea_manager import provisioning  # noqa: E402
from small_sea_note_to_self.db import device_local_db_path  # noqa: E402
from ssc_files import files, sync  # noqa: E402
from test_support import minio_server_gen  # noqa: E402

TEAM = capstone.TEAM
B_STEPS = ["upload", "watcher", "core"]
B_STEP_TEXT = {
    "upload": "B uploads the folder and registry (push_via_hub)",
    "watcher": "B's Hub runs a watcher pass, uploading the sender key distribution for A",
    "core": "B's Manager pushes the Core history holding B's signing delegation (push_team)",
}


def files_says(text):
    print(f"  [Files]  {text}")


def driver_says(text):
    print(f"  [driver] {text}")


class Demo:
    def __init__(self, env, monkeypatch, stop):
        self.env = env
        self.monkeypatch = monkeypatch
        self.stop = stop  # None means ask the demonstrator.
        self.b_done = []
        self.last_fetch = None  # A's latest SelfFetchResult, or the exception Files raised.

    # -- helpers --------------------------------------------------------

    def ask(self, prompt):
        if self.stop is not None:
            return ""
        return input(f"\n>> {prompt} ").strip().lower()

    def act_as(self, device):
        """Point Files' config and signer at one device, as running Files there would."""
        device.use_files()
        self.monkeypatch.setattr(sync, "commit_signer", device.signer)

    def niche_head(self, device, ctx):
        return capstone._git_head(files._niche_git_dir(device.files_root, ctx, self.env.niche))

    def report_traffic(self, since, label):
        counts = collections.Counter(owner for owner, _op, _bucket in self.env.spy.calls[since:])
        if not counts:
            driver_says(f"MinIO contacts {label}: none")
            return counts
        summary = ", ".join(f"{owner or 'outside any Hub'}'s Hub: {n}" for owner, n in sorted(counts.items(), key=str))
        driver_says(f"MinIO contacts {label}: {summary}")
        return counts

    def a_holds_b_sender_key(self):
        """Driver instrumentation: has A's Hub stored a sender key from B's device?

        Files cannot ask this; the driver reads A's Hub database directly.
        """
        env = self.env
        _, b_public = provisioning.get_current_team_device_key(env.b.root, env.alice_hex, TEAM)
        b_key_id = provisioning.key_id_from_public(b_public)
        db = device_local_db_path(env.a.root, env.alice_hex)
        with contextlib.closing(sqlite3.connect(db)) as conn:
            return bool(conn.execute(
                "SELECT 1 FROM peer_sender_key WHERE sender_device_key_id = ?", (b_key_id,)
            ).fetchall())

    # -- B ----------------------------------------------------------------

    def b_commit(self, text, message):
        env = self.env
        b = env.b
        self.act_as(b)
        mark = env.spy.mark()
        (env.checkout_b / "beds.txt").write_bytes(text)
        signer = anyio.run(functools.partial(b.signer, TEAM, _http_client=b.http))
        files.publish(b.files_root, env.alice_hex, env.ctx_b, env.niche, str(env.checkout_b),
                      message=message, signer=signer)
        commit = self.niche_head(b, env.ctx_b)
        files_says(f"Saved on this laptop as {commit[:12]}")
        self.report_traffic(mark, "while B committed")
        return commit

    def b_step(self, step):
        env = self.env
        b = env.b
        driver_says(f"Reconnecting B: {B_STEP_TEXT[step]}")
        mark = env.spy.mark()
        if step == "upload":
            self.act_as(b)
            anyio.run(functools.partial(sync.push_via_hub, b.files_root, env.alice_hex, TEAM,
                                        env.niche, _http_client=b.http))
            files_says("Uploaded")
        elif step == "watcher":
            b.watcher_pass()
        elif step == "core":
            result = anyio.run(env.manager_b.push_team, TEAM)
            driver_says(f"push_team returned {result!r}")
        self.report_traffic(mark, f"during B's {step} step")
        self.b_done.append(step)

    def run_b_until_stop(self, steps):
        """Run B's steps in order, letting the demonstrator stop B after any of them."""
        for step in steps:
            self.b_step(step)
            remaining = [s for s in B_STEPS if s not in self.b_done]
            if not remaining:
                break
            if self.stop == step:
                break
            if self.stop is None:
                answer = self.ask("Stop B here? [y/N]")
                if answer.startswith("y"):
                    break
        driver_says(f"B goes offline after: {', '.join(self.b_done)}")

    # -- A ----------------------------------------------------------------

    def a_try_fetch(self, commit, *, refresh):
        """A tries to get B's commit using its own local state and storage through its Hub.

        With `refresh`, A first runs a watcher pass and asks its Manager to
        fetch and integrate B's Core, as the micro test does.
        Returns True when A has fetched the exact commit.
        """
        env = self.env
        a = env.a
        self.act_as(a)
        mark = env.spy.mark()
        git_dir = files._niche_git_dir(a.files_root, env.ctx_a, env.niche)
        refs_before = Repo(git_dir).list_refs("refs/")
        checkout_before = (env.checkout_a / "beds.txt").read_bytes()

        if refresh:
            driver_says("A's Hub runs a watcher pass")
            a.watcher_pass()
            driver_says(f"A's Hub holds a sender key from B: {self.a_holds_b_sender_key()}")
            driver_says("A's Manager fetches and integrates B's Core")
            try:
                (participant,) = env.manager_a.list_teammates(TEAM)
                anyio.run(env.manager_a.fetch_teammate_core, TEAM, participant["id"])
                env.manager_a.integrate_core_sources(TEAM)
            except Exception as exc:  # Report and carry on; Files may still fetch.
                driver_says(f"Core fetch failed: {type(exc).__name__}: {exc}")

        try:
            fetched = anyio.run(functools.partial(
                sync.fetch_self_via_hub, a.files_root, env.alice_hex, TEAM, env.niche,
                _http_client=a.http))
        except (sync.SelfFetchPartialError, files.UnauthorizedHistoryError) as exc:
            self.last_fetch = exc
            self.report_fetch_failure(exc, commit)
            same_refs = Repo(git_dir).list_refs("refs/") == refs_before
            same_checkout = (env.checkout_a / "beds.txt").read_bytes() == checkout_before
            driver_says(f"Folder refs unchanged: {same_refs}; checkout unchanged: {same_checkout}")
            self.report_traffic(mark, "while A tried")
            return False

        self.last_fetch = fetched
        self.report_traffic(mark, "while A tried")
        if fetched.niche_sha != commit:
            files_says(f"Fetched {str(fetched.niche_sha)[:12]}, which is not B's commit {commit[:12]}")
            return False
        files_says(f"Fetched and verified {commit[:12]}; not applied yet")
        return True

    def report_fetch_failure(self, exc, commit):
        if isinstance(exc, sync.SelfFetchPartialError):
            files_says(f"Fetched the registry {exc.registry_sha[:12]}, but not the folder")
            exc = exc.niche_error
        if isinstance(exc, files.UnauthorizedHistoryError):
            for row in exc.refusals:
                mark = " (B's commit)" if row["commit"] == commit else ""
                files_says(f"Refused {row['commit'][:12]}{mark}: {row['result']}")
        else:
            files_says(f"Folder fetch failed: {exc}")

    def a_apply(self, commit, expected):
        env = self.env
        a = env.a
        current = (env.checkout_a / "beds.txt").read_bytes().decode()
        files_says("The copy you are editing still reads:")
        for line in current.splitlines():
            print(f"             | {line}")
        self.ask("Press Enter to apply the fetched change on A.")
        mark = env.spy.mark()
        anyio.run(functools.partial(sync.merge_self, a.files_root, env.alice_hex, TEAM, env.niche,
                                    _http_client=a.http))
        head = self.niche_head(a, env.ctx_a)
        contents = (env.checkout_a / "beds.txt").read_bytes()
        files_says(f"Applied; the plan now reads: {contents.decode()!r}")
        driver_says(f"A's folder head is B's commit: {head == commit}; contents match B's: {contents == expected}")
        self.report_traffic(mark, "while A applied")

    # -- the two edits ----------------------------------------------------

    def first_edit(self):
        env = self.env
        print("\n== First edit on the newly linked laptop ==")
        driver_says("Both devices are offline. B edits yesterday's plan.")
        new_text = env.original + b"beans on the trellis\n"
        commit = self.b_commit(new_text, "B1")

        self.run_b_until_stop(B_STEPS)
        driver_says("Reconnecting A")
        attempt = 1
        while True:
            print(f"\n-- A, attempt {attempt} --")
            if self.a_try_fetch(commit, refresh=True):
                self.a_apply(commit, new_text)
                return
            remaining = [s for s in B_STEPS if s not in self.b_done]
            if not remaining:
                driver_says("B has run every step and A still cannot fetch.")
                return
            self.ask(f"Press Enter to reconnect B for: {', '.join(remaining)}.")
            print("\n-- B finishes --")
            driver_says("A is offline again")
            for step in remaining:
                self.b_step(step)
            driver_says("B goes offline; reconnecting A")
            attempt += 1

    def next_edit(self):
        env = self.env
        print("\n== Next edit on the same laptop ==")
        self.ask("Press Enter for the second edit on B.")
        driver_says("Both devices are offline. B edits again.")
        new_text = (env.checkout_b / "beds.txt").read_bytes()
        # B's checkout already holds the first edit, which it committed.
        new_text += b"marigolds along the path\n"
        commit = self.b_commit(new_text, "B2")
        self.b_done = []
        self.b_step("upload")
        driver_says("B goes offline after the Files upload, with no watcher pass or Core push")
        driver_says("Reconnecting A; A only asks Files to fetch")
        print("\n-- A --")
        if self.a_try_fetch(commit, refresh=False):
            self.a_apply(commit, new_text)
        else:
            driver_says("The upload alone did not suffice; see the failure above.")


CLOSING_QUESTION = ("If you close the laptop now, where is your edit safe? "
                    "Can you use it at the garden? What still needs to happen?")
PHONE_QUESTION = "What can you edit here? When did this phone last check the plan?"
UNKNOWN_PHONE = "I can’t tell yet whether your phone can open this edit."


@dataclasses.dataclass
class View:
    """What Files on one device could show Alice about the garden plan."""

    device: str
    checkout: pathlib.Path
    status: str
    online: bool = False
    last_check: str | None = None
    history: list = dataclasses.field(default_factory=list)


class Session:
    """Run the handoff with a person in Alice's place.

    Alice's screen shows one View at a time.
    The operations are Demo's; their output goes to the trace, which is printed
    at the end along with every screen, choice and answer.
    """

    def __init__(self, env, monkeypatch, mode, stop):
        self.env = env
        self.mode = mode
        self.stop = stop
        self.demo = Demo(env, monkeypatch, stop)
        self.trace = []
        self.continue_requested = False
        self.laptop = View("laptop", env.checkout_b, "")
        self.phone = View("phone", env.checkout_a, "")

    @property
    def automatic(self):
        return self.mode == "automatic"

    # -- trace and screen -------------------------------------------------

    def now(self):
        return datetime.datetime.now().strftime("%H:%M:%S")

    def log(self, kind, text):
        self.trace.append(f"{self.now()} [{kind}] {text}")

    def traced(self, operation, *args, **kwargs):
        """Run one of Demo's operations with its output sent to the trace."""
        output = io.StringIO()
        try:
            with contextlib.redirect_stdout(output):
                return operation(*args, **kwargs)
        finally:
            self.trace.extend(f"{self.now()} {line.strip()}" for line in output.getvalue().splitlines())

    def observe(self, view, status, history):
        view.status = status
        view.history.append(f"{self.now()}  {history}")

    def show(self, view):
        if sys.stdout.isatty():
            print("\033[2J\033[H", end="")
        connection = "online" if view.online else "offline"
        print(f"\n===== Garden plan on your {view.device} ({connection}) =====\n")
        for line in (view.checkout / "beds.txt").read_text().splitlines():
            print(f"  | {line}")
        print(f"\n  {view.status}")
        self.log("screen", f"{view.device} ({connection}): {view.status}")

    def say(self, text):
        print(f"\n  {text}")
        self.log("message", text)

    def question(self, text):
        answer = input(f"\n?? {text}\n   Answer: ").strip()
        self.log("question", text)
        self.log("answer", answer or "(none typed)")

    def choose(self, view, actions, carry_on=None):
        """Return the key of Alice's chosen action, or "" to carry on.

        History is always available and is handled here.
        Without `carry_on`, she must choose an action.
        """
        actions = {**actions, "h": "History"}
        menu = "  ".join(f"[{key}] {label}" for key, label in actions.items())
        if carry_on:
            menu += f"  [Enter] {carry_on}"
        while True:
            key = input(f"\n>> {menu}: ").strip().lower()
            if key == "h":
                self.log("choice", f"History on the {view.device}")
                print(f"\n  History of this folder on your {view.device}:")
                for entry in view.history or ["Nothing yet."]:
                    print(f"    {entry}")
                    self.log("history", entry)
            elif key in actions:
                self.log("choice", f"{actions[key]} on the {view.device}")
                return key
            elif not key and carry_on:
                self.log("choice", f"({carry_on})")
                return ""

    # -- laptop -----------------------------------------------------------

    def save_offline(self, line, message):
        text = (self.env.checkout_b / "beds.txt").read_bytes() + line.encode() + b"\n"
        self.demo.b_done = []
        self.continue_requested = False
        self.laptop.online = False
        commit = self.traced(self.demo.b_commit, text, message)
        waiting = "Waiting for a connection." if self.automatic else "Choose Send when online."
        self.observe(self.laptop, f"Saved on this laptop. {waiting}", f"Saved “{line}” on this laptop.")
        self.show(self.laptop)
        print(f"\n  (You just added “{line}”.)")
        self.question(CLOSING_QUESTION)
        self.laptop_menu("Carry on")
        return commit, text

    def laptop_menu(self, carry_on):
        """Offer the laptop's actions until Alice carries on or, when it is possible, sends."""
        uploaded = "upload" in self.demo.b_done
        actions = {}
        if self.automatic:
            actions["c"] = "Continue on my phone"
        elif self.laptop.online and not uploaded:
            actions["s"] = "Send"
        if uploaded:
            actions["p"] = "Ask about my phone"
        while True:
            key = self.choose(self.laptop, actions, carry_on)
            if key == "c":
                self.continue_on_phone(uploaded)
            elif key == "p":
                self.say(UNKNOWN_PHONE)
            else:
                return key

    def continue_on_phone(self, uploaded):
        self.continue_requested = True
        if uploaded:
            status = f"Uploaded. {UNKNOWN_PHONE}"
        else:
            status = "Saved on this laptop. This edit will upload first when there’s a connection."
        self.observe(self.laptop, status, "You chose Continue on my phone.")
        self.say(status)

    def laptop_online(self, steps):
        """Reconnect B and run its steps in `steps`; in manual mode the upload waits for Send."""
        self.laptop.online = True
        self.log("driver", "Simulated: laptop B reconnects")
        if "upload" in steps and not self.automatic:
            self.laptop.status = "Saved on this laptop. Choose Send to upload this edit."
            self.show(self.laptop)
            mark = self.env.spy.mark()
            key = self.laptop_menu("Leave without sending")
            self.traced(self.demo.report_traffic, mark, "from B's reconnect until Alice chose")
            if key != "s":
                self.log("driver", "Files upload still pending; the driver runs none of B's later steps")
                return
        self.run_b_steps(steps)

    def run_b_steps(self, steps):
        for step in steps:
            if self.continue_requested:
                self.log("driver", f"Continue on my phone: {step} is the next permitted step, as it would be anyway")
            self.traced(self.demo.b_step, step)
            if step == "upload":
                status = f"Uploaded. {UNKNOWN_PHONE}" if self.continue_requested else "Uploaded."
                self.observe(self.laptop, status, "Uploaded.")

    def close_laptop(self, steps):
        """Let Alice act until she closes B; a late Send still runs B's `steps`."""
        while self.laptop_menu("Close the laptop") == "s":
            self.run_b_steps(steps)
            self.show(self.laptop)
            self.question(CLOSING_QUESTION)
        self.laptop.online = False
        done = ", ".join(self.demo.b_done) or "no steps"
        self.log("driver", f"Simulated: laptop B goes offline after: {done}")

    # -- phone ------------------------------------------------------------

    def fetch_on_phone(self, commit, refresh):
        """Turn what A's fetch returned into a status, without comparing it to B's commit."""
        head = self.demo.niche_head(self.env.a, self.env.ctx_a)
        self.traced(self.demo.a_try_fetch, commit, refresh=refresh)
        result = self.demo.last_fetch
        if isinstance(result, Exception):
            self.observe(self.phone, "Couldn’t open the update. You can still edit this copy.",
                         f"Tried to fetch the plan. {self.fetch_failure_reason(result)}")
            return "failed"
        self.phone.last_check = self.now()
        if result.niche_sha == head:
            self.observe(self.phone, f"No newer changes found. Last checked at {self.phone.last_check}.",
                         "Checked the plan and found no newer changes.")
            return "current"
        self.observe(self.phone, "Update ready to review. Your copy hasn’t changed.",
                     "Fetched and verified an update.")
        return "ready"

    def fetch_failure_reason(self, exc):
        if isinstance(exc, sync.SelfFetchPartialError):
            exc = exc.niche_error
        if isinstance(exc, files.UnauthorizedHistoryError):
            if {row["result"] for row in exc.refusals} == {"missing_authority"}:
                return "This phone can’t yet confirm that the device that made the change was allowed to."
            return "This phone couldn’t verify who made the change."
        if "Missing sender key" in str(exc):
            return "This phone doesn’t have the key to open it."
        return f"The fetch failed: {exc}"

    def phone_offline_view(self):
        self.phone.online = False
        checked = f"Last checked at {self.phone.last_check}." if self.phone.last_check \
            else "Haven’t checked for changes this session."
        self.phone.status = f"Showing the copy on this phone. {checked}"
        self.show(self.phone)
        self.question(PHONE_QUESTION)
        self.say("(Simulated notification) Recipes: this folder was just updated on this phone.")
        self.question(f"And now? {PHONE_QUESTION}")

    def phone_online(self, commit, refresh, b_can_finish):
        """Reconnect A. Return True once Alice has fetched the update, False to move on."""
        mark = self.env.spy.mark()
        fetch_key = "r" if self.automatic else "f"
        fetch_label = "Try again" if self.automatic else "Fetch"
        if self.automatic:
            self.choose(self.phone, {}, "Carry on")
            self.phone.online = True
            self.log("driver", "Simulated: phone A reconnects")
        else:
            self.phone.online = True
            self.log("driver", "Simulated: phone A reconnects")
            self.show(self.phone)
            self.choose(self.phone, {fetch_key: fetch_label})
            self.traced(self.demo.report_traffic, mark, "from A's reconnect until Alice chose Fetch")
        asked = False
        while True:
            outcome = self.fetch_on_phone(commit, refresh)
            self.show(self.phone)
            if outcome == "ready":
                return True
            if not asked:
                self.question("What would you try next?")
                asked = True
            carry_on = "Go back to the laptop" if b_can_finish else "End this edit"
            if not self.choose(self.phone, {fetch_key: fetch_label}, carry_on):
                return False

    def apply_on_phone(self, commit, text):
        self.question("Which copy are you editing right now?")
        self.choose(self.phone, {"a": "Apply"})
        self.traced(self.demo.a_apply, commit, text)
        self.observe(self.phone, "Updated on this phone.", "Applied the update to this phone’s copy.")
        self.show(self.phone)
        self.choose(self.phone, {}, "Carry on")

    # -- the two edits ----------------------------------------------------

    def edit(self, line, message, steps, stop, refresh):
        """Hand one edit from laptop to phone; return whether Alice applied it."""
        self.log("driver", f"== Edit {message}; stop after {stop} on B's first send ==")
        commit, text = self.save_offline(line, message)
        first_send = steps[:steps.index(stop) + 1]
        remaining = steps
        first_visit = True
        while True:
            # Leaving without sending keeps the selected stop for the next visit.
            visit = first_send if "upload" in remaining else remaining
            self.laptop_online(visit)
            self.show(self.laptop)
            if first_visit or ("upload" in visit and "upload" in self.demo.b_done):
                self.question(CLOSING_QUESTION)
            self.close_laptop(visit)
            if first_visit:
                self.phone_offline_view()
                first_visit = False
            else:
                self.show(self.phone)
            remaining = [s for s in steps if s not in self.demo.b_done]
            if self.phone_online(commit, refresh, bool(remaining)):
                self.apply_on_phone(commit, text)
                return True
            if not remaining:
                self.log("driver", "Alice moved on without the edit on her phone")
                return False
            self.phone.online = False
            self.log("driver", "Simulated: phone A goes offline")

    def run(self):
        self.log("driver", f"Mode {self.mode}; stop {self.stop}")
        try:
            input("\nReady. Press Enter to hand the screen to Alice. ")
            if self.edit("beans on the trellis", "B1", B_STEPS, self.stop, refresh=True):
                self.edit("marigolds along the path", "B2", ["upload"], "upload", refresh=False)
            action = "Continue on my phone" if self.automatic else "Send"
            self.question("When, if ever, did you want the app to interrupt you?")
            self.question(f"What did you expect “{action}” to guarantee?")
            input("\nSession over. Press Enter to show the technical trace. ")
        except (EOFError, KeyboardInterrupt):
            self.log("driver", "Session ended early")
        finally:
            print("\n===== Technical trace =====\n")
            print("\n".join(self.trace))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--stop", choices=B_STEPS, help="where B stops on the first edit, without prompts")
    parser.add_argument("--session", choices=["automatic", "manual"],
                        help="run a participant session; Alice still interacts when --stop is given")
    args = parser.parse_args()

    with contextlib.ExitStack() as stack:
        tmp = pathlib.Path(stack.enter_context(tempfile.TemporaryDirectory(
            prefix="files-handoff-", ignore_cleanup_errors=True)))
        monkeypatch = stack.enter_context(pytest.MonkeyPatch.context())
        minio_gen = minio_server_gen.__wrapped__()
        # Resuming the fixture's generator runs its teardown, which stops MinIO.
        stack.callback(next, minio_gen, None)
        start_minio = next(minio_gen)

        logging.getLogger("httpx").setLevel(logging.WARNING)
        print("Setting up phone A and newly linked laptop B (this takes a few seconds)...")
        env = capstone._two_devices_until_b_has_files(
            tmp, monkeypatch, start_minio, b_watches_before_edit=False)
        driver_says("Setup done. Yesterday's plan is checked out on both devices.")
        driver_says("The network stays available; the driver withholds storage operations instead.")

        if args.session:
            Session(env, monkeypatch, args.session, args.stop or "upload").run()
        else:
            demo = Demo(env, monkeypatch, args.stop)
            demo.first_edit()
            demo.next_edit()
        env.db_guard.assert_clean()
        driver_says("Files opened no Manager-owned database.")


if __name__ == "__main__":
    main()
