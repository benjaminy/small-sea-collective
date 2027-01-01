"""Micro tests for the command that starts everything. They run the real programs."""

import json
import os
import pathlib
import queue
import re
import signal
import socket
import subprocess
import sys
import threading

import httpx
import pytest
import small_sea_manager
import ssc_files

from small_sea_start import cli

PIN = re.compile(r"^PIN: (\d+)")


class Start:
    """A running `small-sea`, as a person at a terminal sees it."""

    def __init__(self, folder, **env):
        self.folder = folder
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "small_sea_start.cli", "--folder", str(folder), "--no-open"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
            env={**os.environ, "PYTHONUNBUFFERED": "1", **env},
        )
        self.lines = queue.Queue()
        self.shown = []
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def until(self, text):
        while True:
            try:
                line = self.lines.get(timeout=60)
            except queue.Empty:
                line = None
            if line is None:  # it ended, or went quiet
                pytest.fail(f"Never saw {text!r} in:\n{''.join(self.shown)}")
            self.shown.append(line)
            if text in self.shown[-1]:
                return self.shown[-1]

    def ports(self):
        return json.loads((self.folder / "settings.json").read_text())["ports"]

    def url(self, name):
        return f"http://127.0.0.1:{self.ports()[name]}"

    def interrupt(self):
        self.proc.send_signal(signal.SIGINT)
        assert self.proc.wait(20) == 0
        assert not [name for name, port in self.ports().items() if cli._in_use(port)]


@pytest.fixture
def start(tmp_path, monkeypatch):
    # A developer whose own Git settings would stop Small Sea if it used them.
    (tmp_path / "ignore").write_text("*.db\n")
    (tmp_path / "gitconfig").write_text(
        f'[core]\n excludesFile = "{tmp_path / "ignore"}"\n[commit]\n gpgsign = true\n'
        "[gpg]\n format = ssh\n[user]\n signingKey = /nowhere\n[merge]\n ff = only\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    started = []

    def begin(name="sea", **env):
        started.append(Start(tmp_path / name, **env))
        return started[-1]

    yield begin
    for each in started:
        if each.proc.poll() is None:
            each.proc.terminate()
            each.proc.wait(20)


def test_a_new_person_starts_connects_stops_and_comes_back(start):
    alice = start()
    alice.until("Tell Small Sea who you are")
    cli_url = alice.url("manager")
    page = _get(cli_url)
    assert "What should we call you?" in page.text
    assert "Please type a name" in httpx.post(cli_url, data={"nickname": "  "}).text
    created = httpx.post(cli_url, data={"nickname": "Alice <3"}).text
    assert "Hello, Alice &lt;3" in created
    alice.until("Press Ctrl-C to stop.")
    assert "Alice &lt;3" in _get(cli_url).text
    assert _get(alice.url("files")).status_code == 200

    # The Hub's request for approval reaches the person here, and no log.
    httpx.post(f"{cli_url}/session/request", timeout=20)
    pin = PIN.match(alice.until("PIN: ")).group(1)
    confirmed = httpx.post(f"{cli_url}/session/confirm", data={"pin": pin}, timeout=20).text
    assert "Disconnect" in confirmed
    logs = [path.read_text() for path in (alice.folder / "logs").iterdir()]
    logs.append((alice.folder / "core/Logging/small_sea_hub.log").read_text())
    assert not [log for log in logs if f"PIN: {pin}" in log or f"request: {pin}" in log]
    assert (alice.folder.stat().st_mode & 0o777) == 0o700
    alice.interrupt()

    again = start()
    again.until("Press Ctrl-C to stop.")
    assert not [line for line in again.shown if "who you are" in line]
    assert "Alice &lt;3" in _get(cli_url).text

    # A second copy says what is wrong, and leaves the first alone.
    second = start()
    second.until("may already be running")
    assert second.proc.wait(10) == 1
    assert _get(cli_url).status_code == 200


def test_two_people_on_one_computer_get_their_own_ports(start):
    alice = start("alice")
    alice.until("Tell Small Sea who you are")
    _get(alice.url("manager"))
    bob = start("bob")
    bob.until("Tell Small Sea who you are")
    # Alice's Hub starts only after she gives a name, but Bob must not take its port.
    assert not set(alice.ports().values()) & set(bob.ports().values())
    _get(bob.url("manager"))
    for person, name in ((alice, "Alice"), (bob, "Bob")):
        httpx.post(person.url("manager"), data={"nickname": name})
        person.until("Press Ctrl-C to stop.")
        assert name in _get(person.url("manager")).text


def test_one_program_stopping_stops_the_others_and_says_which(start, tmp_path):
    alice = start()
    alice.until("Tell Small Sea who you are")
    _get(alice.url("manager"))
    httpx.post(alice.url("manager"), data={"nickname": "Alice"})
    alice.until("Press Ctrl-C to stop.")
    found = subprocess.run(["pgrep", "-P", str(alice.proc.pid), "-f", "small_sea_hub"],
                           capture_output=True, text=True).stdout.split()
    assert len(found) == 1
    os.kill(int(found[0]), signal.SIGKILL)
    alice.until("The Hub stopped unexpectedly")
    assert alice.proc.wait(20) == 1
    assert not [port for port in alice.ports().values() if cli._in_use(port)]


def test_a_folder_with_other_things_in_it_is_refused(tmp_path):
    (tmp_path / "thesis.txt").write_text("precious")
    with pytest.raises(cli.StartError, match="other things"):
        cli.open_folder(tmp_path)
    assert [path.name for path in tmp_path.iterdir()] == ["thesis.txt"]


def test_ports_that_are_taken_are_skipped(monkeypatch):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        monkeypatch.setitem(cli.FIRST_PORTS, "files", port)
        assert cli._choose_ports()["files"] != port


def _get(url):
    return httpx.Client(transport=httpx.HTTPTransport(retries=8)).get(url, timeout=20)


def test_both_pages_show_that_a_click_is_being_carried_out():
    """They share one script, as two copies, because neither package depends on the other."""
    packages = [pathlib.Path(small_sea_manager.__file__).parent, pathlib.Path(ssc_files.__file__).parent]
    assert len({(package / "static/busy.js").read_text() for package in packages}) == 1
    for package in packages:
        assert '<script src="/static/busy.js">' in (package / "templates/base.html").read_text()
