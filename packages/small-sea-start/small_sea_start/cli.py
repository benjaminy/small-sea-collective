"""One command that sets a person up, then runs the Hub, the Manager and Files."""

import json
import os
import pathlib
import queue
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser

import click

FIRST_PORTS = {"hub": 11437, "manager": 8001, "files": 8000}
NAMES = {"hub": "the Hub", "manager": "the Manager", "files": "Files"}
START_SECONDS = 60
STOP_SECONDS = 8


class StartError(Exception):
    pass


def _in_use(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _choose_ports() -> dict[str, int]:
    """Move all three together, because someone still typing a name has only one in use."""
    ports = dict(FIRST_PORTS)
    while any(_in_use(port) for port in ports.values()):
        ports = {name: port + 10 for name, port in ports.items()}
    return ports


def open_folder(folder: pathlib.Path) -> dict:
    """Return the folder's settings, making the folder on the first run."""
    path = folder / "settings.json"
    if path.exists():
        return json.loads(path.read_text())
    # The person may delete this folder to start over, so it must hold nothing else.
    if folder.exists() and any(folder.iterdir()):
        raise StartError(f"{folder} already has other things in it. Choose an empty or new folder.")
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    (folder / "logs").mkdir()
    settings = {"ports": _choose_ports(), "participant": None}
    save_settings(folder, settings)
    return settings


def save_settings(folder: pathlib.Path, settings: dict) -> None:
    new = folder / "settings.json.new"
    new.write_text(json.dumps(settings, indent=2) + "\n")
    new.replace(folder / "settings.json")


class Programs:
    """The programs this command started. It stops them all together."""

    def __init__(self, folder: pathlib.Path):
        self.folder = folder
        self.env = {
            **os.environ,
            "PYTHONUNBUFFERED": "1",
            # Git runs our signing program by name.
            "PATH": os.pathsep.join([str(pathlib.Path(sys.executable).parent), os.environ.get("PATH", "")]),
            "SMALL_SEA_ROOT_DIR": str(folder / "core"),
            "SMALL_SEA_PRINT_PINS": "1",
            "SMALL_SEA_FILES_CONFIG": str(folder / "files.toml"),
        }
        self.running: dict[str, subprocess.Popen] = {}
        self.readers: dict[str, threading.Thread] = {}
        self.stopped = queue.Queue()

    def log(self, name: str) -> pathlib.Path:
        return self.folder / "logs" / f"{name}.log"

    def start(self, name: str, port: int, *command: str) -> None:
        """Start a program and return once it answers on its port."""
        proc = subprocess.Popen(
            [sys.executable, *command], env=self.env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
        )
        self.running[name] = proc
        self.readers[name] = threading.Thread(target=self._read, args=(name, proc), daemon=True)
        self.readers[name].start()
        deadline = time.monotonic() + START_SECONDS
        while not _in_use(port):
            if proc.poll() is not None:
                raise self.failure(name, "stopped while starting")
            if time.monotonic() > deadline:
                raise self.failure(name, f"didn't start within {START_SECONDS} seconds")
            time.sleep(0.1)

    def _read(self, name: str, proc: subprocess.Popen) -> None:
        """Copy a program's output to its log, but show PINs only to the person."""
        from small_sea_hub.backend import PIN_LINE

        with open(self.log(name), "a") as log:
            for line in proc.stdout:
                if name == "hub" and line.startswith(PIN_LINE):
                    click.echo(line, nl=False)
                else:
                    log.write(line)
                    log.flush()
        proc.wait()
        self.stopped.put(name)

    def failure(self, name: str, what: str) -> StartError:
        if self.running[name].poll() is not None:
            self.readers[name].join(5)  # so that the log is complete
        end = "".join(self.log(name).read_text().splitlines(keepends=True)[-15:])
        named = NAMES[name][0].upper() + NAMES[name][1:]
        return StartError(f"{named} {what}. The end of {self.log(name)}:\n\n{end}")

    def wait(self) -> None:
        """Return only by raising: a program stopped, or the person pressed Ctrl-C."""
        raise self.failure(self.stopped.get(), "stopped unexpectedly")

    def stop(self) -> None:
        for proc in self.running.values():
            if proc.poll() is None:
                proc.terminate()
        deadline = time.monotonic() + STOP_SECONDS
        for name, proc in self.running.items():
            try:
                proc.wait(max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                click.echo(f"{NAMES[name]} didn't stop when asked, so I forced it.", err=True)
                proc.kill()
                proc.wait()


def _set_up_person(folder: pathlib.Path, port: int, open_browser: bool) -> str:
    """Let the Manager ask who this is. Returns the new participant's ID."""
    core = folder / "core"
    if (core / "Participants").exists():
        raise StartError(
            f"Setting up stopped partway through last time. Delete {folder} and run this again."
        )
    proc = subprocess.Popen(
        [sys.executable, "-m", "small_sea_manager.cli", "--root-dir", str(core), "setup",
         "--port", str(port), "--open" if open_browser else "--no-open"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True,
    )
    try:
        printed = proc.communicate()[0].split()
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait()
    if proc.returncode or not printed:
        raise StartError("The Manager couldn't set you up.")
    return printed[-1]


def _interrupt(*_):
    raise KeyboardInterrupt


def run(folder: pathlib.Path, open_browser: bool) -> None:
    if shutil.which("git") is None:
        raise StartError("Small Sea needs Git, and I can't find it. Install Git and run this again.")
    settings = open_folder(folder)
    ports = settings["ports"]
    for name, port in ports.items():
        if _in_use(port):
            raise StartError(
                f"Something else is using port {port}, which {NAMES[name]} needs.\n"
                "Small Sea may already be running in another terminal.\n"
                f"If not, stop the other program, or change the port in {folder / 'settings.json'}."
            )
    click.echo(f"Everything Small Sea keeps for you is in {folder}")
    click.echo("To start over, stop Small Sea and delete that folder.\n")

    manager_url = f"http://127.0.0.1:{ports['manager']}"
    first_time = settings["participant"] is None
    if first_time:
        click.echo(f"Tell Small Sea who you are at {manager_url}")
        settings["participant"] = _set_up_person(folder, ports["manager"], open_browser)
        save_settings(folder, settings)
    participant = settings["participant"]

    programs = Programs(folder)
    try:
        programs.start(
            "hub", ports["hub"], "-m", "uvicorn", "small_sea_hub.server:app",
            "--host", "127.0.0.1", "--port", str(ports["hub"]), "--timeout-graceful-shutdown", "2",
        )
        # The page that asked for a name is waiting for the Manager, so start it before Files.
        programs.start(
            "manager", ports["manager"], "-m", "small_sea_manager.cli",
            "--root-dir", str(folder / "core"), "--participant-hex", participant,
            "--hub-port", str(ports["hub"]), "serve", "--port", str(ports["manager"]), "--no-open",
            "--new-team-app", "SmallSeaCollectiveFiles",
        )
        initialized = subprocess.run(
            [sys.executable, "-m", "ssc_files.cli", "init", str(folder / "files"), participant,
             "--hub-port", str(ports["hub"])],
            env=programs.env, capture_output=True, text=True,
        )
        if initialized.returncode or not (folder / "files.toml").exists():
            raise StartError(f"Files couldn't be set up:\n\n{initialized.stderr}")
        programs.start(
            "files", ports["files"], "-m", "ssc_files.cli", "serve",
            "--port", str(ports["files"]), "--no-open",
        )
        click.echo("Small Sea is running.\n")
        click.echo(f"  Manager  {manager_url}   you, your teams and your storage")
        click.echo(f"  Files    http://127.0.0.1:{ports['files']}   shared folders\n")
        click.echo("When an app asks for a PIN, look for a notification, or look here.")
        click.echo("Press Ctrl-C to stop.\n")
        if open_browser and not first_time:
            webbrowser.open(manager_url)
        programs.wait()
    finally:
        programs.stop()


@click.command()
@click.option("--folder", default="~/SmallSea", show_default=True,
              help="Where Small Sea keeps everything about you")
@click.option("--open/--no-open", "open_browser", default=True, help="Open the Manager in a browser")
def cli(folder, open_browser):
    """Start Small Sea on this computer. The first time, it sets you up."""
    # A script may have started us with SIGINT ignored, and Windows has no SIGHUP.
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _interrupt)
    try:
        run(pathlib.Path(folder).expanduser().absolute(), open_browser)
    except StartError as exc:
        click.echo(f"\n{exc}", err=True)
        raise SystemExit(1) from None
    except KeyboardInterrupt:
        click.echo("\nStopped.")


if __name__ == "__main__":
    cli()
