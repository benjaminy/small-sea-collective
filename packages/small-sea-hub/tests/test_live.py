"""Two real Hub processes hold a live session for a test app.

Alice, Bob and Carol each have their own installation, and share a local MinIO
as their storage. The Hubs connect to each other over loopback.
"""

import contextlib
import functools
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

import anyio
import httpx
import pytest
from cod_sync.store import LocalFolderStore
from cod_sync.repo import Repo
from small_sea_live import link
from small_sea_manager import live_offers, provisioning
from websockets.sync.client import connect

from test_support import _shut_down, announce_core_route, publish_main, reserve_ports

TEAM, APP = "Festival", "Rendezvous"

# A Hub whose clock is wrong by the number of seconds in its second argument.
HUB = """
import sys, time, uvicorn
import small_sea_hub.live as live
offset = float(sys.argv[2])
class Clock:
    time = staticmethod(lambda: time.time() + offset)
live.time = Clock
uvicorn.run("small_sea_hub.server:app", host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
"""


def _team_db_repo(person):
    folder = person.root / "Participants" / person.hex / TEAM / "Sync"
    return Repo(folder / ".git", folder)


@pytest.fixture(scope="module")
def team(minio_server_gen):
    """Alice has let Bob and Carol in. Their Hubs aren't running."""
    minio = minio_server_gen()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        courier = tmp / "courier"  # how Core gets to the newcomers in this test
        courier.mkdir()
        people = {}
        for name in ("alice", "bob", "carol"):
            root = tmp / name
            root.mkdir()
            person = provisioning.create_new_participant(root, name)
            provisioning.add_cloud_storage(
                root, person, protocol="s3", url=minio["endpoint"],
                access_key=minio["access_key"], secret_key=minio["secret_key"])
            provisioning.register_app_for_participant(root, person, APP)
            people[name] = SimpleNamespace(name=name, root=root, hex=person)
        alice = people["alice"]
        provisioning.create_team(alice.root, alice.hex, TEAM)
        route = announce_core_route(alice.root, alice.hex, TEAM)
        assert route is not None
        provisioning.activate_app_for_team(alice.root, alice.hex, TEAM, APP)
        allocation = provisioning.derive_team_join_state(alice.root, alice.hex, TEAM)["allocation"]
        for name in ("bob", "carol"):
            person = people[name]
            publish_main(_team_db_repo(alice), LocalFolderStore(str(courier)))
            token = provisioning.create_invitation(
                alice.root, alice.hex, TEAM,
                {k: allocation[k] for k in ("protocol", "url", "location")}, invitee_label=name)
            publish_main(_team_db_repo(alice), LocalFolderStore(str(courier)))
            acceptance = anyio.run(functools.partial(
                provisioning.accept_invitation, person.root, person.hex, token,
                inviter_store=LocalFolderStore(str(courier))))
            announce_core_route(person.root, person.hex, TEAM)
            state = provisioning.derive_team_join_state(person.root, person.hex, TEAM)
            admitted = provisioning.complete_invitation_acceptance(
                alice.root, alice.hex, TEAM, provisioning.build_acceptance_courier_token(
                    acceptance,
                    provisioning.serialize_berth_storage_announcement(
                        provisioning.selected_own_berth_storage_announcement(
                            person.root, person.hex, TEAM, state)),
                    provisioning.acceptance_prekey_bundle(person.root, person.hex, TEAM)))
            provisioning.import_admission_package(
                person.root, person.hex, TEAM,
                provisioning.decode_admission_package_token(admitted["admission_package"]))
        for person in people.values():
            _team_id, me = provisioning._team_row(person.root, person.hex, TEAM)
            person.teammate_id = me.hex()
            person.secret, person.key = provisioning.get_current_team_device_key(person.root, person.hex, TEAM)
        yield SimpleNamespace(**people)


class Hub:
    def __init__(self, person, clock_offset=0):
        self.person = person
        (port,) = reserve_ports([None])
        env = {**os.environ, "SMALL_SEA_ROOT_DIR": str(person.root), "SMALL_SEA_AUTO_APPROVE_SESSIONS": "true",
               "SMALL_SEA_WATCHER_INTERVAL": "1"}
        self.process = subprocess.Popen([sys.executable, "-c", HUB, str(port), str(clock_offset)], env=env)
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30)
        _until(self._answers, "the Hub started")
        core = self._session("SmallSeaCollectiveCore")
        self.http.post("/cloud/setup", headers=core).raise_for_status()
        self.app = self._session(APP)
        self.url = f"ws://127.0.0.1:{port}/live"

    def _answers(self):
        assert self.process.poll() is None, "the Hub stopped"
        with contextlib.suppress(httpx.HTTPError):
            return self.http.get("/").status_code == 200

    def _session(self, app):
        response = self.http.post("/sessions/request", json={
            "participant": self.person.name, "app": app, "team": TEAM, "client": "test"})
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
        return _until(lambda: next((s for s in self.live() if (s["direction"], s["state"])
                                    == ("incoming", "offered")), None), "an offer arrived")

    def stop(self):
        self.http.close()
        _shut_down(self.process)


def _until(probe, what, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = probe()
        if found:
            return found
        time.sleep(0.05)
    raise AssertionError(f"Waited {timeout} s, but not so: {what}")


def _state(socket, wanted, timeout=15):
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
def _hubs(*people, bob_clock=0):
    hubs = []
    try:
        for person in people:
            hubs.append(Hub(person, bob_clock if person.name == "bob" else 0))
        yield hubs
    finally:
        for hub in hubs:
            hub.stop()


@pytest.fixture(scope="module")
def running(team):
    with _hubs(team.alice, team.bob, team.carol) as hubs:
        yield hubs


def _connected(alice_hub, bob_hub, bob, seconds=60):
    alice = alice_hub.offer(bob, seconds)
    _state(alice, "offered")
    bobs = bob_hub.open({"accept": bob_hub.offered()["id"]})
    _state(bobs, "connected")
    _state(alice, "connected")
    return alice, bobs


def test_bytes_pass_until_the_sender_stops(team, running):
    alice_hub, bob_hub, carol_hub = running
    alice, bob = _connected(alice_hub, bob_hub, team.bob)
    assert carol_hub.live() == []
    alice.send(b"by the main gate")
    assert bob.recv(timeout=5) == b"by the main gate"

    bob.send(b"here I am")
    assert json.loads(bob.recv(timeout=5)) == {"not_sent": "receiving_only"}
    alice.send(b"x" * 1001)
    assert json.loads(alice.recv(timeout=5)) == {"not_sent": "too_big"}

    alice.close()
    assert _state(bob, "ended")["ended_because"] == "stopped_there"
    _until(lambda: alice_hub.live() == bob_hub.live() == [], "both lists are empty")


def test_an_app_that_dies_ends_its_session(team, running):
    alice_hub, bob_hub, _carol_hub = running
    alice, bob = _connected(alice_hub, bob_hub, team.bob)
    alice.socket.close()  # as when its process is killed
    assert _state(bob, "ended")["ended_because"] == "stopped_there"
    alice, bob = _connected(alice_hub, bob_hub, team.bob)
    bob.socket.close()
    assert _state(alice, "ended")["ended_because"] == "stopped_there"


def test_a_withdrawn_offer_disappears(team, running):
    alice_hub, bob_hub, _carol_hub = running
    alice = alice_hub.offer(team.bob, 60)
    offer = bob_hub.offered()
    alice.close()
    _until(lambda: bob_hub.live() == [], "the offer went away")
    assert _state(bob_hub.open({"accept": offer["id"]}), "ended")["ended_because"] == "no_such_offer"


def test_offers_to_people_outside_the_team_are_refused(team, running):
    alice_hub, _bob_hub, _carol_hub = running
    for to in ("00" * 16, team.alice.teammate_id):
        socket = alice_hub.open({"to": to, "until": time.time() + 60})
        assert _state(socket, "ended")["ended_because"] == "not_a_teammate"
    assert _state(alice_hub.offer(team.bob, -1), "ended")["ended_because"] == "time_ran_out"


def _stored_offers(hub):
    """Alice's file of offers, as anybody who can read her storage sees it."""
    alice = hub.person
    allocation = provisioning.derive_team_join_state(alice.root, alice.hex, TEAM)["allocation"]
    path = live_offers.offers_path(provisioning.key_id_from_public(alice.key))
    return httpx.get(f"{allocation['url']}/{allocation['location']}/{path}").raise_for_status().content


def _dial_as(secret, offer, alice_key, session_id=None):
    """Answer an offer without a Hub, holding this device key. Return the code we're refused with,
    or None if nobody lets us in within a few seconds."""
    async def main():
        endpoint = await link.open_endpoint(secret, ["127.0.0.1:0", "[::1]:0"])
        try:
            with anyio.move_on_after(3):
                await link.dial(endpoint, alice_key, offer.addresses, session_id or bytes.fromhex(offer.id))
                return "let in"
        except link.Closed as closed:
            return closed.code
        finally:
            await endpoint.close()

    return anyio.run(main)


def _open_as(person, alice, payload):
    return live_offers.open_offers(person.root, person.hex, TEAM, payload,
                                   sender=alice.key, sender_teammate_id=bytes.fromhex(alice.teammate_id))


def test_only_the_invited_teammate_can_read_or_answer_an_offer(team, running):
    alice_hub, _bob_hub, carol_hub = running
    alice = alice_hub.offer(team.carol, 60)
    carol_hub.offered()
    payload = _stored_offers(alice_hub)
    # The file names Alice's computer, but not the people or the recipient's computer.
    carol = team.carol
    for secret in (carol.teammate_id, carol.key.hex(), provisioning.key_id_from_public(carol.key).hex(),
                   team.alice.teammate_id):
        assert secret.encode() not in payload
    assert _open_as(team.bob, team.alice, payload) == []

    # Suppose that Carol shows the offer to Bob and to a stranger.
    (offer,) = _open_as(carol, team.alice, payload)
    assert _dial_as(team.bob.secret, offer, team.alice.key) == link.REFUSED
    assert _dial_as(os.urandom(32), offer, team.alice.key) == link.REFUSED
    assert alice_hub.live()[0]["state"] == "offered"

    # An answer to one session doesn't work for another.
    assert _dial_as(carol.secret, offer, team.alice.key, session_id=os.urandom(32)) == link.REFUSED
    second = alice_hub.offer(team.carol, 60)
    _until(lambda: len(carol_hub.live()) == 2, "the second offer arrived")
    other = next(o for o in _open_as(carol, team.alice, _stored_offers(alice_hub)) if o.id != offer.id)
    assert _dial_as(carol.secret, other, team.alice.key, bytes.fromhex(offer.id)) == link.REFUSED
    alice.close()
    second.close()


def test_a_second_computer_is_told_that_the_offer_was_answered(team, running):
    alice_hub, bob_hub, _carol_hub = running
    alice, bob = _connected(alice_hub, bob_hub, team.bob)
    (offer,) = _open_as(team.bob, team.alice, _stored_offers(alice_hub))
    # A linked computer would have its own key. This one only shows that the first answer holds.
    assert _dial_as(team.bob.secret, offer, team.alice.key) == link.ANSWERED_ELSEWHERE
    alice.send(b"still here")
    assert bob.recv(timeout=5) == b"still here"
    alice.close()


def test_the_stored_file_keeps_nothing_of_an_ended_session(team, running):
    alice_hub, bob_hub, _carol_hub = running
    alice, _bob = _connected(alice_hub, bob_hub, team.bob)
    assert json.loads(_stored_offers(alice_hub))["body"]["envelopes"]
    alice.close()
    _until(lambda: not json.loads(_stored_offers(alice_hub))["body"]["envelopes"], "the envelopes are gone")


@pytest.mark.parametrize("bob_clock", [-300, 300])
def test_both_stop_on_time_when_their_clocks_disagree(team, bob_clock):
    with _hubs(team.alice, team.bob, bob_clock=bob_clock) as (alice_hub, bob_hub):
        alice, bob = _connected(alice_hub, bob_hub, team.bob, seconds=4)
        started = time.monotonic()
        alice.send(b"by the main gate")
        assert bob.recv(timeout=5) == b"by the main gate"
        for socket in (alice, bob):
            assert _state(socket, "ended")["ended_because"] == "time_ran_out"
        assert time.monotonic() - started < 6


def test_bob_stops_on_time_even_if_he_is_cut_off(team):
    with _hubs(team.alice, team.bob, bob_clock=-300) as (alice_hub, bob_hub):
        _alice, bob = _connected(alice_hub, bob_hub, team.bob, seconds=4)
        alice_hub.process.kill()  # says nothing to Bob
        assert _state(bob, "ended", timeout=6)["ended_because"] == "time_ran_out"


def _files_holding(root, *needles):
    return {str(f.relative_to(root)) for f in root.rglob("*") if f.is_file()
            for data in [f.read_bytes()] if any(n in data for n in needles)}


def test_what_is_left_afterwards(team, running):
    """Bob's computer and Alice's storage after a session, and what a saved copy of the offer tells a thief."""
    alice_hub, bob_hub, _carol_hub = running
    alice, bob = _connected(alice_hub, bob_hub, team.bob)
    kept_by_storage = _stored_offers(alice_hub)
    alice.send(b"by the main gate")
    assert bob.recv(timeout=5) == b"by the main gate"
    (offer,) = _open_as(team.bob, team.alice, kept_by_storage)
    alice.close()
    _until(lambda: bob_hub.live() == [], "the session ended")
    traces = (b"by the main gate", offer.id.encode(), bytes.fromhex(offer.id), offer.addresses[0].encode())
    assert _files_holding(team.bob.root, *traces) == set()
    assert _files_holding(team.alice.root, *traces) == set()
    # Somebody who saved the file, and takes Bob's disk later, reads the offer. It holds no position.
    assert _open_as(team.bob, team.alice, kept_by_storage) == [offer]


def test_a_removal_ends_sessions_and_hides_offers(team):
    """Last, because it changes the team."""
    with _hubs(team.alice, team.bob) as (alice_hub, bob_hub):
        alice, bob = _connected(alice_hub, bob_hub, team.bob)
        unanswered = alice_hub.offer(team.bob, 60)
        _until(lambda: len(bob_hub.live()) == 2, "the second offer arrived")
        second = next(o for o in _open_as(team.bob, team.alice, _stored_offers(alice_hub))
                      if o.id == next(s["id"] for s in bob_hub.live() if s["state"] == "offered"))
        from_bob = bob_hub.offer(team.alice, 60)
        _state(from_bob, "offered")
        bobs_offer = alice_hub.offered()

        provisioning.remove_teammate(team.alice.root, team.alice.hex, TEAM, team.bob.teammate_id)
        assert _dial_as(team.bob.secret, second, team.alice.key) != "let in"
        for socket in (alice, unanswered):
            assert _state(socket, "ended")["ended_because"] == "removed"
        assert alice_hub.live() == []
        answer = alice_hub.open({"accept": bobs_offer["id"]})
        assert _state(answer, "ended")["ended_because"] == "no_such_offer"
        assert _state(bob, "ended")["ended_because"] == "stopped_there"
        assert _state(alice_hub.offer(team.bob, 60), "ended")["ended_because"] == "not_a_teammate"
