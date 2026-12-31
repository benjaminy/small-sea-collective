"""A team with a real Hub process for each computer, for tests of live sessions.

Each person has their own installation. They share a local MinIO as their
storage, and the Hubs connect to each other over loopback.
"""

import contextlib
import functools
import json
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

import anyio
import httpx
from cod_sync.repo import Repo
from cod_sync.store import LocalFolderStore
from small_sea_manager import provisioning
from small_sea_manager.manager import (
    CorePublicationPendingError, TeamManager, bootstrap_existing_identity, create_identity_join_request)
from websockets.sync.client import connect

from test_support import _shut_down, announce_core_route, publish_main, reserve_ports

# Iroh asks the home router to open a port even when it listens only on loopback.
LOCAL_ONLY = ["sandbox-exec", "-f", str(pathlib.Path(__file__).parent / "devtools/local-only.sb")]
if sys.platform != "darwin" or subprocess.run([*LOCAL_ONLY, "true"], capture_output=True).returncode:
    LOCAL_ONLY = []  # not a Mac, or these tests are already running inside it
if "SMALL_SEA_REAL_PROVIDERS" in os.environ:
    LOCAL_ONLY = []  # as in conftest.py

TEAM, APP = "Festival", "Rendezvous"

# A Hub whose clock is wrong by the number of seconds in its second argument, and
# which may give out an address where nobody can reach it, as if behind a strict router.
# If nobody can reach the other Hub either, only WebRTC is left, on loopback here.
# Or it may have no address of its own at all, so that only a relay is left.
# Or it may have to ask a server for its address, as if behind an ordinary home router.
HUB = """
import sys, time, uvicorn
import small_sea_hub.live as live
offset = float(sys.argv[2])
class Clock:
    time = staticmethod(lambda: time.time() + offset)
live.time = Clock
if sys.argv[3]:
    live.link.addresses_of = lambda endpoint, tailscale=True: ["127.0.0.1:9"]
    import aioice.ice
    aioice.ice.get_host_addresses = lambda use_ipv4, use_ipv6: ["127.0.0.1"] if sys.argv[3] in ("hidden", "must ask") else []
if sys.argv[3] == "must ask":
    live.LiveSessions._usable_description = lambda self, text: "".join(
        line for line in text.splitlines(keepends=True) if " typ host" not in line)
if sys.argv[3] in ("hidden", "must ask"):
    live.webrtc.CHECK_SECONDS, live.webrtc.LOST_SECONDS = 0.5, 3
uvicorn.run("small_sea_hub.server:app", host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
"""


def new_person(folder, name, minio, app=APP, ntfy_url=None):
    """One person, with an installation, storage and this app."""
    root = folder / name
    root.mkdir()
    participant = provisioning.create_new_participant(root, name)
    provisioning.add_cloud_storage(
        root, participant, protocol="s3", url=minio["endpoint"],
        access_key=minio["access_key"], secret_key=minio["secret_key"])
    if ntfy_url is not None:
        provisioning.add_notification_service(root, participant, "ntfy", ntfy_url)
    provisioning.register_app_for_participant(root, participant, app)
    return SimpleNamespace(name=name, root=root, hex=participant, minio=minio)


def form_team(folder, team, app, creator, *others):
    """The first person creates a team and lets the others in, one after another."""
    courier = folder / f"courier-{team}"  # how Core gets to the newcomers in this test
    courier.mkdir()

    def publish_core():
        sync = creator.root / "Participants" / creator.hex / team / "Sync"
        publish_main(Repo(sync / ".git", sync), LocalFolderStore(str(courier)))

    provisioning.create_team(creator.root, creator.hex, team)
    assert announce_core_route(creator.root, creator.hex, team) is not None
    provisioning.activate_app_for_team(creator.root, creator.hex, team, app)
    allocation = provisioning.derive_team_join_state(creator.root, creator.hex, team)["allocation"]
    for person in others:
        publish_core()
        token = provisioning.create_invitation(
            creator.root, creator.hex, team,
            {k: allocation[k] for k in ("protocol", "url", "location")}, invitee_label=person.name)
        publish_core()
        acceptance = anyio.run(functools.partial(
            provisioning.accept_invitation, person.root, person.hex, token,
            inviter_store=LocalFolderStore(str(courier))))
        announce_core_route(person.root, person.hex, team)
        state = provisioning.derive_team_join_state(person.root, person.hex, team)
        admitted = provisioning.complete_invitation_acceptance(
            creator.root, creator.hex, team, provisioning.build_acceptance_courier_token(
                acceptance,
                provisioning.serialize_berth_storage_announcement(
                    provisioning.selected_own_berth_storage_announcement(
                        person.root, person.hex, team, state)),
                provisioning.acceptance_prekey_bundle(person.root, person.hex, team)))
        provisioning.import_admission_package(
            person.root, person.hex, team,
            provisioning.decode_admission_package_token(admitted["admission_package"]))


@contextlib.contextmanager
def festival(minio, ntfy_url=None):
    """Alice has let Bob and Carol in. Their Hubs aren't running."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        people = {name: new_person(tmp, name, minio, ntfy_url=ntfy_url) for name in ("alice", "bob", "carol")}
        form_team(tmp, TEAM, APP, *people.values())
        for person in people.values():
            _team_id, me = provisioning._team_row(person.root, person.hex, TEAM)
            person.teammate_id = me.hex()
            person.secret, person.key = provisioning.get_current_team_device_key(person.root, person.hex, TEAM)
        yield SimpleNamespace(**people)


class Hub:
    def __init__(self, person, clock_offset=0, bare=False, look_every=1, on_network=False, local_only=True, avoid_tailscale=False,
                 hidden=False, relay_only=False, relay=None, must_ask=False, lookup=None):
        self.person = person
        (port,) = reserve_ports([None])
        env = {**os.environ, "SMALL_SEA_ROOT_DIR": str(person.root), "SMALL_SEA_AUTO_APPROVE_SESSIONS": "true",
               "SMALL_SEA_WATCHER_INTERVAL": str(look_every),
               **({"SMALL_SEA_LIVE_ON_NETWORK": "true"} if on_network else {}),
               **({"SMALL_SEA_LIVE_AVOID_TAILSCALE": "true"} if avoid_tailscale else {}),
               **({"SMALL_SEA_LIVE_RELAY": str(relay)} if relay else {}),
               **({"SMALL_SEA_LIVE_LOOKUP": lookup} if lookup else {})}
        self.process = subprocess.Popen([*(LOCAL_ONLY if local_only else []), sys.executable, "-c", HUB, str(port), str(clock_offset),
                                         "relay only" if relay_only else "must ask" if must_ask else "hidden" if hidden else ""], env=env)
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30)
        until(self._answers, "the Hub started")
        if bare:
            return  # the person isn't set up here yet
        core = self._session("SmallSeaCollectiveCore")
        self.http.post("/cloud/setup", headers=core).raise_for_status()
        self.app = self._session(APP)
        self.url = f"ws://127.0.0.1:{port}/live"

    def _answers(self):
        assert self.process.poll() is None, "the Hub stopped"
        with contextlib.suppress(httpx.HTTPError):
            return self.http.get("/").status_code == 200

    def _session(self, app, team=TEAM):
        response = self.http.post("/sessions/request", json={
            "participant": self.person.name, "app": app, "team": team, "client": "test"})
        response.raise_for_status()
        return {"Authorization": f"Bearer {response.json()['token']}"}

    def live(self):
        return self.http.get("/live", headers=self.app).raise_for_status().json()["live"]

    def open(self, request):
        socket = connect(self.url, additional_headers=self.app)
        socket.send(json.dumps(request))
        return socket

    def offer(self, to, seconds):
        return self.open({"to": to.teammate_id, "until": time.time() + seconds})

    def offered(self):
        """Wait for one offer to arrive, and return it."""
        return until(lambda: next((s for s in self.live() if (s["direction"], s["state"])
                                    == ("incoming", "offered")), None), "an offer arrived")

    def manager(self):
        """This person's Manager, using this Hub."""
        return TeamManager(self.person.root, self.person.hex, _http_client=self.http)

    def asleep(self):
        """Freeze the whole Hub, as when the computer sleeps or goes out of range. Its apps keep running."""
        return frozen(self.process)

    def stop(self):
        self.http.close()
        _shut_down(self.process)


@contextlib.contextmanager
def frozen(process):
    process.send_signal(signal.SIGSTOP)
    try:
        yield
    finally:
        process.send_signal(signal.SIGCONT)


def until(probe, what, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = probe()
        if found:
            return found
        time.sleep(0.05)
    raise AssertionError(f"Waited {timeout} s, but not so: {what}")


def state(socket, wanted, timeout=15):
    """Read until the Hub reports this state."""
    deadline = time.monotonic() + timeout
    while True:
        message = socket.recv(timeout=max(0.01, deadline - time.monotonic()))
        if isinstance(message, str):
            report = json.loads(message)
            if report.get("state") == wanted:
                return report
            assert report.get("state") != "ended", report


@contextlib.contextmanager
def hubs(*people, bob_clock=0, relays=None, lookups=None, **settings):
    """By a person's name, `relays` gives the file that holds their relay key, and `lookups` a STUN server's URL."""
    running = []
    try:
        for person in people:
            running.append(Hub(person, bob_clock if person.name == "bob" else 0,
                               relay=(relays or {}).get(person.name),
                               lookup=(lookups or {}).get(person.name), **settings))
        yield running
    finally:
        for hub in running:
            hub.stop()


def learn_core_from(hub, person, team=TEAM):
    """Take in what this teammate has published about the team."""
    manager = hub.manager()
    teammate_id = provisioning._team_row(person.root, person.hex, team)[1].hex()

    def fetched():
        try:
            return anyio.run(manager.fetch_teammate_core, team, teammate_id)
        except CorePublicationPendingError:
            return None  # the key it was uploaded with is still on its way

    until(fetched, f"{hub.person.name} can read what {person.name} published")
    manager.integrate_core_sources(team)


def new_computer(running, hub, root):
    """Set up another computer for the person whose Hub this is, and tell the Hubs in `running` about it."""
    person = hub.person
    root.mkdir()
    old = hub.manager()
    anyio.run(old.push_note_to_self)
    join = create_identity_join_request(root, device_label="laptop")
    welcome = anyio.run(old.authorize_identity_join, join["join_request_artifact"], join["auth_string"])
    computer = SimpleNamespace(**{**vars(person), "root": root})
    first_hub = Hub(computer, bare=True)
    try:
        anyio.run(functools.partial(
            bootstrap_existing_identity, root, welcome["welcome_bundle"], _http_client=first_hub.http))
        new = first_hub.manager()
        (account,) = new.list_cloud_storage()
        new.connect_cloud_storage_credentials(
            account["id"], access_key=person.minio["access_key"], secret_key=person.minio["secret_key"])
        anyio.run(new.refresh_note_to_self)
        prepared = new.prepare_linked_device_team_join(TEAM)
        created = old.create_linked_device_bootstrap(TEAM, prepared["join_request_bundle"])
        new.finalize_linked_device_bootstrap(TEAM, created["bootstrap_bundle"])
        anyio.run(old.push_team, TEAM)
        anyio.run(new.exchange_core_with_own_devices, TEAM)
        for other in running:
            if other.person.hex != person.hex:
                learn_core_from(other, person)  # while the new computer's Hub is there to give out its key
    finally:
        first_hub.stop()
    computer.secret, computer.key = provisioning.get_current_team_device_key(root, person.hex, TEAM)
    return computer


def connected(alice_hub, bob_hub, bob, seconds=60):
    alice = alice_hub.offer(bob, seconds)
    offer_id = state(alice, "offered")["id"]  # a Hub that was killed may have left older ones in storage
    until(lambda: offer_id in [s["id"] for s in bob_hub.live()], "the offer arrived")
    bobs = bob_hub.open({"accept": offer_id})
    state(bobs, "connected")
    state(alice, "connected")
    return alice, bobs
