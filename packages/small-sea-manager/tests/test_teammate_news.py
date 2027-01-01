"""Micro tests: an ordinary team works from the Manager's own pages, and what a teammate changes that waits for a person."""

import html
import pathlib
import re
import subprocess
from types import SimpleNamespace

import anyio
import pytest
import small_sea_hub.backend as SmallSea
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from small_sea_hub.server import _run_watcher_pass
from small_sea_hub.server import app as hub_app
from small_sea_manager import provisioning, teammate_news
from small_sea_manager.manager import CoreFetchRemoteError, TeamManager, core_peer_latest_ref
from small_sea_manager.spine import encoding as spine
from small_sea_manager.web import create_app
from small_sea_manager.constitution_projection import record_key_certificate
from wrasse_trust.identity import issue_membership_cert

from test_admission_package import _admit
from test_upload_key_delivery import Computer, two_teammates

TEAM = "ProjectX"
FILES = "SmallSeaCollectiveFiles"

pytestmark = pytest.mark.usefixtures("note_to_self_passthrough")


def _token(page):
    return html.unescape(re.search(r'<div class="token-box">(.*?)</div>', page, re.S).group(1)).strip()


def _route(viewer, teammate, app_name):
    """The storage that viewer's Core announces for one of a teammate's apps."""
    db = viewer.root_dir / "Participants" / viewer.participant_hex / TEAM / "Sync" / "core.db"
    engine = provisioning._sqlite_engine(db)
    try:
        with engine.begin() as conn:
            return conn.exec_driver_sql(
                "SELECT location FROM teammate_berth_storage_announcement a "
                "JOIN team_app_berth b ON b.id = a.berth_id JOIN app ON app.id = b.app_id "
                "WHERE a.teammate_id = ? AND app.name = ?", (teammate, app_name)).scalars().all()
    finally:
        engine.dispose()


def test_two_people_learn_where_each_others_files_are_using_only_the_pages(playground_dir, minio_server_gen):
    root = pathlib.Path(playground_dir)
    hub_app.state.backend = SmallSea.SmallSeaBackend(root_dir=str(root), auto_approve_sessions=True)
    with TestClient(hub_app) as http:
        _two_people_use_the_pages(root, http, minio_server_gen)


def _two_people_use_the_pages(root, http, minio_server_gen):
    def person(name):
        participant, minio = provisioning.create_new_participant(root, name), minio_server_gen()
        app = create_app(str(root), participant)
        manager = app.state.manager = TeamManager(root, participant, _http_client=http, new_team_apps=(FILES,))
        manager.add_cloud_storage(protocol="s3", url=minio["endpoint"],
                                  access_key=minio["access_key"], secret_key=minio["secret_key"])
        page = TestClient(app)

        def post(path, **data):
            response = page.post(path, data=data)
            assert response.status_code == 200, response.text
            return response.text
        return manager, page, post

    alice, _alice_page, alice_post = person("Alice")
    bob, bob_page, bob_post = person("Bob")

    alice_post("/teams", team_name=TEAM)
    alice_id = provisioning._team_row(root, alice.participant_hex, TEAM)[1]
    assert len(_route(alice, alice_id, FILES)) == 1
    assert alice.get_team_sync_status(TEAM) == "synced"

    alice_post(f"/teams/{TEAM}/session/request")
    invitation = _token(alice_post(f"/teams/{TEAM}/invitations", invitee_label="Bob"))
    assert alice.get_team_sync_status(TEAM) == "synced"
    accepted = bob_post("/accept-invitation", invitation_token=invitation)
    # Bob reloads the page, and then pastes the invitation again.
    reloaded = bob_page.get(f"/teams/{TEAM}").text
    assert _token(reloaded) == _token(accepted)
    assert "Import admission package" in reloaded
    again = bob_post("/accept-invitation", invitation_token=invitation)
    assert _token(again) == _token(accepted) and "already exists" not in again

    told = []
    tell = alice.tell_hub_team_changed

    async def count_telling(team):
        told.append(team)
        await tell(team)

    alice.tell_hub_team_changed = count_telling
    finished = alice_post(f"/teams/{TEAM}/complete-acceptance", acceptance_token=_token(accepted))
    assert told and alice.get_team_sync_status(TEAM) == "synced"
    # The Hub is told so that Alice's Hub sends Bob her keys now, not at its next check
    bob_post(f"/teams/{TEAM}/session/request")
    bob_post(f"/teams/{TEAM}/import-admission-package", package_token=_token(finished))
    assert "invitation isn't finished" not in bob_page.get(f"/teams/{TEAM}").text

    bob_id = provisioning._team_row(root, bob.participant_hex, TEAM)[1]
    assert _route(bob, bob_id, FILES) == []  # he hasn't said that he uses Files
    bob_post("/app-sightings/register", app_name=FILES)
    [where] = _route(bob, bob_id, FILES)

    assert _route(alice, bob_id, FILES) == []
    # Bob's Manager tells the Hub to check at once, which sends Alice his keys. The
    # Hub runs on another event loop here, so that has to be done for it.
    http.portal.call(_run_watcher_pass, hub_app)
    assert anyio.run(alice.take_in_teammates_core, TEAM) == "took in 1, 0 waiting for the person"
    assert _route(alice, bob_id, FILES) == [where]
    assert anyio.run(alice.take_in_teammates_core, TEAM) == "took in 0, 0 waiting for the person"

    # Something else that Alice hasn't pushed stays hers to push, and so does what she does next.
    alice.create_invitation(TEAM, invitee_label="Carol")
    carols = next(i["id"] for i in alice.list_invitations(TEAM) if i["invitee_label"] == "Carol")
    alice_post(f"/teams/{TEAM}/invitations/{carols}/revoke")
    assert alice.get_team_sync_status(TEAM) == "needs_push"


@pytest.fixture
def pair(playground_dir, monkeypatch):
    """Alice, Bob, and Alice's Manager, whose Hub calls are replaced by a direct copy of Bob's Core."""
    alice, bob = two_teammates(pathlib.Path(playground_dir))
    return alice, bob, *_manager(monkeypatch, alice, bob)


@pytest.fixture
def trio(playground_dir, monkeypatch, request):
    """Alice, Bob, Carol, and Alice's Manager. Carol is a steward unless the test asks for another role."""
    alice, bob = two_teammates(pathlib.Path(playground_dir))
    carol = _joins(alice, "Carol", getattr(request, "param", "steward"))
    bob.hear(alice)
    return alice, bob, carol, *_manager(monkeypatch, alice, bob, carol)


def _joins(alice, name, role):
    person = provisioning.create_new_participant(alice.root, name)
    acceptance = _admit(alice.root, alice.participant, person, alice.root / "alice-cloud", label=name,
                        mode_plan=provisioning.mode_plan_for_preset(role))
    package = provisioning.export_admission_package(*alice.me, bytes.fromhex(acceptance["record_id"]))
    provisioning.import_admission_package(alice.root, person, TEAM, package)
    return Computer(alice.root, person)


def _manager(monkeypatch, reader, *others):
    manager = TeamManager(reader.root, reader.participant)
    syncs = {other.teammate.hex(): other.sync for other in others}
    pushes = []

    async def fetch(team, teammate):
        _git(reader.sync, "fetch", "--no-tags", str(syncs[teammate]), f"+HEAD:{core_peer_latest_ref(teammate)}")

    async def push(team, expected_head=None):
        pushes.append(team)

    async def told(team):
        pass

    monkeypatch.setattr(manager, "fetch_teammate_core", fetch)
    monkeypatch.setattr(manager, "_push_team_locked", push)
    monkeypatch.setattr(manager, "tell_hub_team_changed", told)
    return manager, pushes


def _git(sync, *args):
    return subprocess.run(["git", "-C", str(sync), *args], capture_output=True, text=True, check=True).stdout.strip()


def _commit(person):
    TeamManager(person.root, person.participant)._signing_team_repo(TEAM).commit_paths(["core.db"], "A change")


def _roles(person, teammate):
    [found] = [t for t in provisioning.list_teammates(*person.me) if t["id"] == teammate.hex()]
    return {r["role"] for r in found["berth_roles"]}


def _take_in(manager):
    return anyio.run(manager.take_in_teammates_core, TEAM)


def test_a_linked_computer_is_taken_in_and_passed_on_only_if_nothing_else_waits_to_be_pushed(pair):
    alice, bob, manager, pushes = pair
    laptop = bob.link_laptop()
    manager._push_status_file(TEAM).write_text(_git(alice.sync, "rev-parse", "HEAD"))
    _take_in(manager)
    assert laptop.id in {provisioning.key_id_from_public(key) for keys in
                         provisioning.get_current_recipient_device_keys_by_teammate(*alice.me).values() for key in keys}
    assert pushes == [TEAM]

    # An app here signs for the first time. Teammates need its key, and nobody has to decide that.
    manager._push_status_file(TEAM).write_text(_git(alice.sync, "rev-parse", "HEAD"))
    core = provisioning.derive_team_join_state(*alice.me)["berth_id"]
    provisioning.delegate_workhorse_key(*alice.me, core)
    _take_in(manager)
    assert pushes == [TEAM, TEAM]

    # Turning on an app is the person's own decision, so that and everything after it waits.
    manager._push_status_file(TEAM).write_text(_git(alice.sync, "rev-parse", "HEAD"))
    provisioning.activate_app_for_team(*alice.me, "Chess")
    _announce_elsewhere(bob)
    assert _take_in(manager).startswith("took in 1")
    assert pushes == [TEAM, TEAM]


def _announce_elsewhere(person):
    cloud = person.root / "another-cloud"
    cloud.mkdir()
    storage = provisioning.add_cloud_storage(person.root, person.participant, protocol="localfolder", url=str(cloud))
    berth = provisioning.derive_team_join_state(*person.me)["berth_id"]
    allocation, _reason = provisioning.resolve_berth_cloud_allocation_intent(
        person.root, person.participant, berth, cloud_storage_id_hex=storage)
    provisioning.publish_teammate_berth_storage_announcement(*person.me, person.teammate, berth, allocation)
    _commit(person)


def _events(person, event_type):
    engine = provisioning._sqlite_engine(person.sync / "core.db")
    try:
        with engine.begin() as conn:
            return conn.exec_driver_sql(
                "SELECT COUNT(*) FROM constitution_event WHERE event_type = ?", (event_type,)).scalar()
    finally:
        engine.dispose()


def test_a_removal_waits_until_the_person_accepts_it(pair):
    alice, bob, manager, pushes = pair
    provisioning.remove_teammate(*bob.me, alice.teammate)
    _commit(bob)
    assert _take_in(manager) == "took in 0, 1 waiting for the person"
    assert _events(alice, "teammate_removed") == 0 and pushes == []

    # A Manager that has just started shows it too.
    [item] = TeamManager(alice.root, alice.participant).teammate_news_waiting(TEAM)
    [change] = item["changes"]
    assert (item["from"], change["kind"], change["by"], change["about"]) == ("Bob", "removal", "Bob", "Alice")
    page = TestClient(create_app(str(alice.root), alice.participant)).get(f"/teams/{TEAM}").text
    assert "Bob's copy of the team has something that waits for you" in page and "Bob removed Alice from the team" in page

    with pytest.raises(ValueError, match="no longer waiting"):
        anyio.run(manager.accept_teammate_news, TEAM, "0" * 40)
    anyio.run(manager.accept_teammate_news, TEAM, item["head_sha"])
    assert _events(alice, "teammate_removed") == 1
    assert manager.teammate_news_waiting(TEAM) == []


@pytest.mark.parametrize("whose, can_accept", [("Carol", True), ("Alice", False)])
def test_a_change_of_role_waits(trio, whose, can_accept):
    alice, bob, carol, manager, _pushes = trio
    target = {"Alice": alice, "Carol": carol}[whose].teammate
    before = _roles(alice, target)
    core = provisioning.derive_team_join_state(*bob.me)["berth_id"]
    provisioning.set_teammate_integration_mode(*bob.me, target, core, "proposal-only")
    _commit(bob)
    assert _take_in(manager).endswith("1 waiting for the person")
    assert _roles(alice, target) == before
    [item] = manager.teammate_news_waiting(TEAM)
    [change] = item["changes"]
    assert (change["kind"], change["by"], change["about"], change["detail"]) == ("role", "Bob", whose, "proposal-only")
    # Alice founded the team, and everyone's say comes from hers. So nobody here could act on that.
    assert item["can_accept"] == change["takes_effect"] == can_accept
    if can_accept:
        anyio.run(manager.accept_teammate_news, TEAM, item["head_sha"])
        assert _roles(alice, target) == {"read-only"}


def _set_role(person, teammate, mode):
    core = provisioning.derive_team_join_state(*person.me)["berth_id"]
    provisioning.set_teammate_integration_mode(*person.me, teammate.teammate, core, mode)
    _commit(person)


@pytest.mark.parametrize("alice_is_last", [True, False])
def test_opposite_roles_set_without_knowing_of_each_other_cant_be_accepted(trio, alice_is_last):
    alice, bob, carol, manager, _pushes = trio
    decisions = [(bob, "proposal-only"), (alice, "automatic")]
    for person, mode in decisions if alice_is_last else reversed(decisions):
        _set_role(person, carol, mode)
    assert _take_in(manager).endswith("1 waiting for the person")
    [item] = manager.teammate_news_waiting(TEAM)
    [change] = item["changes"]
    assert change["kind"] == "disagreement" and not item["can_accept"]
    assert [(c["by"], c["about"], c["detail"]) for c in change["choices"]] == [
        ("Bob", "Carol", "proposal-only"), ("Alice", "Carol", "automatic")]


def test_opposite_roles_fetched_together_both_wait(trio, monkeypatch):
    alice, bob, carol, _manager_for_three, _pushes = trio
    dave = _joins(alice, "Dave", "steward")
    manager, _pushes = _manager(monkeypatch, alice, bob, carol, dave)
    for person, mode in ((bob, "proposal-only"), (carol, "automatic")):
        person.hear(alice)
        _set_role(person, dave, mode)
    _take_in(manager)
    items = manager.teammate_news_waiting(TEAM)
    assert [(item["can_accept"], any(c["kind"] == "disagreement" for c in item["changes"])) for item in items] == [
        (False, True)] * 2


def test_a_role_set_by_someone_who_knew_of_the_last_one_can_be_accepted(trio):
    alice, bob, carol, manager, _pushes = trio
    _set_role(alice, carol, "proposal-only")
    bob.hear(alice)
    _set_role(bob, carol, "automatic")
    _take_in(manager)
    [item] = manager.teammate_news_waiting(TEAM)
    assert item["can_accept"]
    anyio.run(manager.accept_teammate_news, TEAM, item["head_sha"])
    assert _roles(alice, carol.teammate) == {"read-write"}


@pytest.mark.parametrize("bob_knew", [False, True])
@pytest.mark.parametrize("alice_has_carols", [False, True])
def test_holding_two_opposite_roles_doesnt_show_that_either_signer_knew_of_the_other(
        trio, monkeypatch, bob_knew, alice_has_carols):
    alice, bob, carol, _manager_for_three, _pushes = trio
    dave = _joins(alice, "Dave", "steward")
    for person in (bob, carol):
        person.hear(alice)
        _commit(person)
    if bob_knew:
        _set_role(carol, dave, "automatic")
        bob.hear(carol)
        _commit(bob)
        _set_role(bob, dave, "proposal-only")
    else:
        # Bob's own role is the last by the clock, and his copy holds Carol's by the time Alice sees it.
        _set_role(carol, dave, "automatic")
        _set_role(bob, dave, "proposal-only")
        bob.hear(carol)
        _commit(bob)
    if alice_has_carols:
        alice.hear(carol)
        _commit(alice)
    # The others have nothing new to fetch.
    quiet = [SimpleNamespace(teammate=person.teammate, sync=alice.sync) for person in (carol, dave)]
    manager, _pushes = _manager(monkeypatch, alice, bob, *quiet)
    _take_in(manager)
    [item] = manager.teammate_news_waiting(TEAM)
    assert item["can_accept"] == bob_knew
    assert any(c["kind"] == "disagreement" for c in item["changes"]) != bob_knew


@pytest.mark.parametrize("named", [None, "", "HEAD", "--output=x", "0" * 40])
def test_a_role_whose_signer_names_no_commit_we_have_settles_nothing(pair, named):
    alice, _bob, _manager, _pushes = pair
    repo = TeamManager(*alice.me[:2])._signing_team_repo(TEAM)
    newest, other = (SimpleNamespace(record_id=key, mode=mode, anchor_commit=named)
                     for key, mode in ((b"1", "automatic"), (b"2", "proposal-only")))
    assert teammate_news._unheard_role(repo, [newest, other]) is other


@pytest.mark.parametrize("change, kinds", [
    ("retire_device", ["device_removal"]), ("conflict", ["disagreement"])])
def test_constitution_decisions_that_wait(pair, change, kinds):
    alice, bob, manager, _pushes = pair
    device = spine.public_key(Ed25519PrivateKey.generate().private_bytes_raw())
    if change == "retire_device":
        added = _decide(bob, alice, {"op": "add_device", "device_key": device, "label": "laptop"})
        _decide(bob, alice, {"op": "retire_device", "device_key": device}, parent=added)
    else:
        for label in ("", "laptop"):
            _decide(bob, alice, {"op": "add_device", "device_key": device, "label": label})
    _commit(bob)
    assert _take_in(manager) == "took in 0, 1 waiting for the person"
    [item] = manager.teammate_news_waiting(TEAM)
    assert [c["kind"] for c in item["changes"]] == kinds
    page = TestClient(create_app(str(alice.root), alice.participant)).get(f"/teams/{TEAM}").text
    assert ("teammate-news/accept" in page) == item["can_accept"] == (change == "retire_device")
    assert "one of their own computers, “laptop”" in page


def _decide(holder, author, payload, parent=None):
    """Put a decision that author's device signed about their own computers into holder's Core."""
    seed, _public = provisioning.get_current_team_device_key(*author.me)
    origin = provisioning._team_spine_origin(author.root, author.participant, author.team_id)
    if payload["op"] == "add_device":
        payload = payload | {"member_id": author.teammate.hex()}
    raw = spine.make_event(seed, origin, "ordinary", parent or origin, payload, 5)
    key = spine.decode_object(raw)["id"]
    engine = provisioning._sqlite_engine(holder.sync / "core.db")
    with engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO spine_object (object_id, kind, encoded) VALUES (?, 'ordinary', ?)", (key, raw))
    engine.dispose()
    return key


def _spine_size(person):
    engine = provisioning._sqlite_engine(person.sync / "core.db")
    try:
        with engine.begin() as conn:
            return conn.exec_driver_sql("SELECT COUNT(*) FROM spine_object").scalar()
    finally:
        engine.dispose()


def test_conflicting_decisions_that_arrive_together_both_wait(trio):
    alice, bob, carol, manager, _pushes = trio
    device = spine.public_key(Ed25519PrivateKey.generate().private_bytes_raw())
    for holder, label in ((bob, "laptop"), (carol, "tablet")):
        _decide(holder, alice, {"op": "add_device", "device_key": device, "label": label})
        _commit(holder)
    before = _spine_size(alice)
    assert _take_in(manager) == "took in 0, 2 waiting for the person"
    assert _spine_size(alice) == before
    items = manager.teammate_news_waiting(TEAM)
    assert {item["from"] for item in items} == {"Bob", "Carol"}
    for item in items:
        [change] = item["changes"]
        assert change["kind"] == "disagreement" and not item["can_accept"]
        assert {choice["detail"] for choice in change["choices"]} == {"laptop", "tablet"}
        with pytest.raises(ValueError, match="can't settle"):
            anyio.run(manager.accept_teammate_news, TEAM, item["head_sha"])


def test_separate_news_that_arrives_together_is_all_taken_in(trio):
    _alice, bob, carol, manager, _pushes = trio
    bob.link_laptop()
    _announce_elsewhere(carol)
    assert _take_in(manager) == "took in 2, 0 waiting for the person"


def test_two_people_who_remove_each_other_are_shown_together(trio):
    alice, bob, carol, manager, _pushes = trio
    carol.hear(alice)
    provisioning.remove_teammate(*bob.me, carol.teammate)
    provisioning.remove_teammate(*carol.me, bob.teammate)
    _commit(bob), _commit(carol)
    assert _take_in(manager) == "took in 0, 2 waiting for the person"
    assert [item["can_accept"] for item in manager.teammate_news_waiting(TEAM)] == [False, False]
    # Alice decides, and says so with her own removal. Then nothing is in conflict here.
    provisioning.remove_teammate(*alice.me, carol.teammate)
    assert [(item["from"], item["can_accept"]) for item in manager.teammate_news_waiting(TEAM)] == [("Bob", True)]


@pytest.mark.parametrize("trio, waits", [("contributor", True), ("steward", False)], indirect=["trio"])
def test_a_proposal_only_teammate_can_say_where_they_are_but_not_who_is_in_the_team(trio, waits):
    alice, _bob, carol, manager, _pushes = trio
    _announce_elsewhere(carol)
    carol.link_laptop()
    assert _take_in(manager) == "took in 1, 0 waiting for the person"

    # Carol's Manager wouldn't make this, but nothing stops changed software that has her key.
    dave = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
    private, public = provisioning.get_current_team_device_key(*carol.me)
    cert = issue_membership_cert(provisioning._participant_key_from_public(dave), provisioning._participant_key_from_public(public), private,
                                 carol.team_id, carol.teammate)
    engine = provisioning._sqlite_engine(carol.sync / "core.db")
    with engine.begin() as conn:
        record_key_certificate(conn, cert, carol.teammate, private)
    engine.dispose()
    _commit(carol)
    assert _take_in(manager) == ("took in 0, 1 waiting for the person" if waits else "took in 1, 0 waiting for the person")
    if waits:
        [item] = manager.teammate_news_waiting(TEAM)
        assert [(c["kind"], c["by"]) for c in item["changes"]] == [("admission", "Carol")]


def test_an_unreachable_teammate_is_reported_so_that_the_caller_tries_again(pair, monkeypatch):
    _alice, _bob, manager, _pushes = pair

    async def fails(team, teammate):
        raise CoreFetchRemoteError("storage is down")

    monkeypatch.setattr(manager, "fetch_teammate_core", fails)
    with pytest.raises(CoreFetchRemoteError):
        _take_in(manager)


def test_connecting_the_team_readies_an_unfinished_acceptance_and_reloads_the_page(playground_dir, monkeypatch):
    root = pathlib.Path(playground_dir)
    participant = provisioning.create_new_participant(root, "Alice")
    provisioning.create_team(root, participant, TEAM)
    app = create_app(str(root), participant)
    manager, did = app.state.manager, []

    async def request(team, mode, client):
        manager.set_session(team, "token", mode=mode)

    async def prepare(team):
        did.append(("prepare", team))

    async def set_up(team):
        did.append(("set up", team))

    monkeypatch.setattr(manager, "request_session", request)
    monkeypatch.setattr(manager, "prepare_team_route", prepare)
    monkeypatch.setattr(manager, "set_up_team_storage", set_up)
    unfinished = {"proposal_id": None}
    monkeypatch.setattr(manager, "unfinished_acceptance", lambda team: unfinished)
    page = TestClient(app).post(f"/teams/{TEAM}/session/request").text
    assert 'hx-trigger="load" hx-target="#team-detail"' in page
    unfinished = None
    TestClient(app).post(f"/teams/{TEAM}/session/request")
    assert did == [("prepare", TEAM), ("set up", TEAM)]


def test_the_only_pin_for_a_new_team_is_one_the_page_takes(playground_dir, monkeypatch):
    root, shown = pathlib.Path(playground_dir), []
    monkeypatch.setattr(SmallSea.SmallSeaBackend, "_send_os_notification", lambda self, client, pin, *rest: shown.append(pin))
    backend = hub_app.state.backend = SmallSea.SmallSeaBackend(root_dir=str(root))
    participant = provisioning.create_new_participant(root, "Alice")
    cloud = root / "cloud"
    cloud.mkdir()
    provisioning.add_cloud_storage(root, participant, protocol="localfolder", url=str(cloud))
    with TestClient(hub_app) as http:
        app = create_app(str(root), participant)
        manager = app.state.manager = TeamManager(root, participant, _http_client=http)
        page = TestClient(app)

        # Creating the team needs the Hub, which shows a PIN. The team's page opens with the box for it.
        created = page.post("/teams", data={"team_name": TEAM}).text
        assert len(shown) == 1
        assert f'hx-get="/teams/{TEAM}" hx-trigger="load" hx-target="#team-detail"' in created
        assert 'name="pin"' in page.get(f"/teams/{TEAM}").text
        # Doing something else first asks for no other PIN, and shows the box again.
        pushed = page.post(f"/teams/{TEAM}/push").text
        assert 'hx-swap-oob="true"' in pushed and 'name="pin"' in pushed
        assert len(shown) == 1

        # It expires before Alice gets to it, so asking to see it again gets her a new one.
        engine = provisioning._sqlite_engine(backend.path_local_db)
        with engine.begin() as conn:
            conn.exec_driver_sql("UPDATE pending_session SET expires_at = '2020-01-01T00:00:00+00:00'")
        engine.dispose()
        late = page.post(f"/teams/{TEAM}/session/confirm", data={"pin": shown[-1]}).text
        assert "That PIN has expired. Ask for a new one." in late and "Resend PIN" in late
        page.post(f"/teams/{TEAM}/session/resend-notification")
        assert len(shown) == 2
        wrong = page.post(f"/teams/{TEAM}/session/confirm", data={"pin": f"{(int(shown[-1]) + 1) % 1000:03}"}).text
        assert "the right PIN" in wrong and "HTTP" not in wrong and 'name="pin"' in wrong
        page.post(f"/teams/{TEAM}/session/confirm", data={"pin": shown[-1]})
        assert manager.session_state(TEAM) == "active"


def test_the_invitation_steps_are_in_order(playground_dir):
    root = pathlib.Path(playground_dir)
    participant = provisioning.create_new_participant(root, "Alice")
    provisioning.create_team(root, participant, TEAM)
    page = TestClient(create_app(str(root), participant)).get(f"/teams/{TEAM}").text
    assert 0 < page.index("Step 1 of invitation") < page.index("invitation-token-area") < page.index("Step 3 of invitation")
