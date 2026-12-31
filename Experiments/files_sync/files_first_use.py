"""Two linked computers on which nobody has used Files yet (issue 322).

Run from the repository root with local MinIO installed:

    .venv/bin/python Experiments/files_sync/files_first_use.py

It starts storage and two Hubs, prints how to open a terminal on each computer,
and waits. Follow Experiments/files_sync/files-first-use.md from there. Enter stops
everything and deletes both computers.

    .venv/bin/python Experiments/files_sync/files_first_use.py --play open
    .venv/bin/python Experiments/files_sync/files_first_use.py --play closed

These do the steps in that document themselves: they type its commands, edit
files, and send the requests that the Manager's buttons send. 'closed' closes
B's Manager after setup, before B edits. It may already have sent B's permission
to sign. The runs can proceed at the same time.
"""
import argparse
import contextlib
import html
import pathlib
import re
import shlex
import signal
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request

from files_watch_run import BIN, MANUAL, NICHE, TEAM, Computer, Run, Storage, os, say
from test_support import reserve_ports

HUB_INTERVAL = 60  # the Hub's own default


class Setup(Run):
    """What Alice is given. Everything after this is hers to do."""

    def __init__(self, tmp, stack):
        self.failed = []
        self.ntfy_url = None
        self.storage = Storage(tmp)
        stack.callback(self.storage.stop)
        self.a, self.b = Computer("A", tmp, HUB_INTERVAL), Computer("B", tmp, HUB_INTERVAL)
        for computer in (self.a, self.b):
            stack.callback(computer.close)
        for computer in (self.a, self.b):
            computer.wait_for_hub()
        alice = self.provision_garden()
        self.link_b(alice)
        for computer in (self.a, self.b):
            self.prepare_terminal(computer, alice)

    def prepare_terminal(self, computer, alice):
        """Give the computer its own home folder, a configured Manager, and a script that opens a terminal there."""
        (computer.web_port,) = reserve_ports([None])
        config = computer.home / ".config" / "small-sea"
        config.mkdir(parents=True)
        (config / "manager.toml").write_text(
            f'root_dir = "{computer.root}"\nparticipant_hex = "{alice}"\nhub_port = {computer.port}\n')
        computer.enter = computer.home / "enter.sh"
        computer.enter.write_text(
            f"export HOME={shlex.quote(str(computer.home))} PATH={shlex.quote(str(BIN))}:$PATH\n"
            "unset SMALL_SEA_FILES_CONFIG GIT_CONFIG_GLOBAL GIT_CONFIG_NOSYSTEM\n"
            "cd\n"
            f"PS1='{computer.name}$ '\n")


class Player:
    """Types commands on one computer and shows what came back."""

    def __init__(self, computer, stack):
        self.name, self.enter, self.home = computer.name, computer.enter, computer.home
        self.hub_port, self.web_port = computer.port, computer.web_port
        self.folder = self.home / "plans"
        self.running = {}
        self.lines = []
        stack.callback(self.stop_all)

    def shell(self, command, cwd="."):
        return ["bash", "--norc", "-c", f"source {shlex.quote(str(self.enter))}; cd {shlex.quote(cwd)}; exec {command}"]

    def type(self, command):
        started = time.monotonic()
        done = subprocess.run(self.shell(command), capture_output=True, text=True, stdin=subprocess.DEVNULL)
        say(f"{self.name}$ {command}")
        self.shown = (done.stdout + done.stderr).splitlines()
        for line in self.shown:
            print(f"         [{self.name}] {line}", flush=True)
        print(f"         ({'worked' if done.returncode == 0 else 'FAILED'} in {time.monotonic() - started:.1f}s)", flush=True)
        return done.returncode == 0

    def type_until_it_works(self, command, limit=300):
        started = time.monotonic()
        while not self.type(command):
            if time.monotonic() - started > limit:
                raise SystemExit(f"Gave up on: {command}")
            time.sleep(20)
        say(f"That worked {time.monotonic() - started:.0f}s after the first try.")

    def start(self, command, cwd=".", show=True):
        say(f"{self.name}$ {command}" + (f"   (in {cwd})" if cwd != "." else ""))
        proc = subprocess.Popen(self.shell(command, cwd), text=True, start_new_session=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

        def relay():
            for line in proc.stdout:
                if show:
                    self.lines.append(line.rstrip("\n"))
                    print(f"         [{self.name}] {line}", end="", flush=True)
        threading.Thread(target=relay, daemon=True).start()
        self.running[command.split()[0]] = proc

    def stop(self, program):
        say(f"{self.name}: Ctrl-C in {program}")
        proc = self.running.pop(program)
        os.killpg(proc.pid, signal.SIGINT)
        proc.wait(timeout=30)

    def stop_all(self):
        for proc in self.running.values():
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)

    # -- the Manager ----------------------------------------------------------

    def open_manager(self):
        self.start(f"small-sea-manage serve --port {self.web_port} --no-open", show=False)
        for _ in range(150):
            with contextlib.suppress(urllib.error.URLError, ConnectionError):
                page = self.page("/")
                break
            time.sleep(0.1)
        else:
            raise SystemExit(f"{self.name}'s Manager did not start")
        self.alice = re.search(r"Participant ID.*?<code>(\w+)</code>", page, re.S)[1]
        say(f"{self.name}: the Manager's first page shows participant ID {self.alice}")
        team = self.page(f"/teams/{TEAM}")
        assert "Request session" in team, "no button to press"
        result = self.page(f"/teams/{TEAM}/session/request", method="POST")
        words = " ".join(html.unescape(re.sub(r"<[^>]*>", " ", result)).split())
        say(f"{self.name}: opened {TEAM}, pressed 'Request session'; it now says: {words}")

    def page(self, path, method="GET"):
        request = urllib.request.Request(f"http://127.0.0.1:{self.web_port}{path}", method=method)
        return urllib.request.urlopen(request, timeout=30).read().decode()

    # -- the folder -----------------------------------------------------------

    def edit(self, line):
        say(f"{self.name}: adds the line '{line}' to beds.txt")
        with open(self.folder / "beds.txt", "a") as f:
            f.write(line + "\n")

    def has(self, line):
        return line in (self.folder / "beds.txt").read_text().splitlines()


class Play:
    def __init__(self, setup, stack):
        self.setup, self.expect, self.until = setup, setup.expect, setup.until
        self.a, self.b = Player(setup.a, stack), Player(setup.b, stack)

    def arrives(self, line, at, limit, since=None):
        since = since or time.monotonic()
        arrived = self.until(lambda: at.has(line), limit)
        return self.expect(f"'{line}' reached {at.name} ({time.monotonic() - since:.0f}s)", arrived)

    def set_up(self, wait=0):
        """Up to B receiving the original line. Alice waits before the first fetch, if asked."""
        a, b = self.a, self.b
        for player in (a, b):
            player.open_manager()
            player.type(f"ssc-files init files {player.alice} --hub-port {player.hub_port}")
            player.type(f"ssc-files login {TEAM}")
        for niche in (NICHE, MANUAL):
            a.type(f"ssc-files create files {a.alice} {TEAM} {niche}")
            a.type(f"ssc-files checkout files {a.alice} {TEAM} {niche} {niche}")
        (a.folder / "beds.txt").write_text("tomatoes by the fence\n")
        (a.home / MANUAL / "2026.txt").write_text("seeds 7431\n")
        a.start(f"ssc-files watch {TEAM} {NICHE}")
        self.expect("A uploaded the plan", self.until(lambda: any("Uploaded." in x for x in a.lines), 60))

        if wait:
            say(f"She does something else for {wait}s, with both Managers open.")
            time.sleep(wait)
        b.type_until_it_works(f"ssc-files fetch {TEAM} --from-self")
        self.expect("B showed Alice the folder's name", any(line.startswith(f"  {NICHE}  [") for line in b.shown))
        b.type(f"ssc-files fetch {TEAM} {NICHE} --from-self")
        b.type(f"ssc-files checkout files {b.alice} {TEAM} {NICHE} {NICHE}")
        b.type_until_it_works(f"ssc-files merge {TEAM} {NICHE} --from-self")
        b.start(f"ssc-files watch {TEAM} {NICHE}")
        self.expect("B has the original line", b.has("tomatoes by the fence"))

    def open(self):
        """Both Managers stay open"""
        a, b = self.a, self.b
        self.set_up()
        b.edit("peas on strings")
        if not self.arrives("peas on strings", a, 420):
            return
        a.edit("garlic by the gate")
        self.arrives("garlic by the gate", b, 120)
        b.stop("ssc-files")
        b.edit("leeks behind the shed")
        (b.home / "elsewhere").mkdir()
        b.start(f"ssc-files watch {TEAM} {NICHE}", cwd="elsewhere")
        self.arrives("leeks behind the shed", a, 120)
        self.manual_folder_stayed()

    def closed(self):
        """B's Manager closes after setup, before the first edit"""
        a, b = self.a, self.b
        # B's first fetch gives it permission to sign, which its Manager must send to A.
        # Wait so the fetch can succeed on its first try. The Manager may still send the permission in time.
        self.set_up(wait=130)
        b.stop("small-sea-manage")
        saved = time.monotonic()
        b.edit("peas on strings")
        arrived = self.until(lambda: a.has("peas on strings"), 200)
        say(f"{time.monotonic() - saved:.0f}s after the save, with B's Manager closed, the edit "
            f"{'HAS' if arrived else 'has NOT'} reached A.")
        if not arrived:
            opened = time.monotonic()
            b.open_manager()
            self.arrives("peas on strings", a, 420, since=opened)
        self.manual_folder_stayed()

    def manual_folder_stayed(self):
        self.expect("Nothing from the manual folder was uploaded", not self.setup.storage.objects(MANUAL))
        self.expect("Its unsent edit is still there", "7431" in (self.a.home / MANUAL / "2026.txt").read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--play", choices=["open", "closed"])
    args = parser.parse_args()
    with contextlib.ExitStack() as stack:
        tmp = pathlib.Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="files-first-use-", ignore_cleanup_errors=True)))
        say("Starting MinIO and two Hubs, and linking two computers")
        setup = Setup(tmp.resolve(), stack)
        say("Ready. Neither computer has used Files.")
        if args.play:
            play = Play(setup, stack)
            run = getattr(play, args.play)
            say(f"== {run.__doc__} ==")
            run()
            for player in (play.a, play.b):
                for program in list(player.running):
                    player.stop(program)
        else:
            for computer in (setup.a, setup.b):
                print(f"\nComputer {computer.name}: Hub port {computer.port}, use Manager port {computer.web_port}\n"
                      f"  bash --rcfile {computer.enter}")
            with contextlib.suppress(KeyboardInterrupt, EOFError):
                input("\nPress Enter to stop everything and delete both computers. ")
    if setup.failed:
        raise SystemExit(f"{len(setup.failed)} check(s) failed: {'; '.join(setup.failed)}")
    say("Finished; every process is stopped.")


if __name__ == "__main__":
    main()
