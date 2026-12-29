"""Micro tests for Core exchange between one person's devices.

Uses the capstone's two installations, two in-process Hubs and one MinIO.
B is newly linked, and has signed for Files but never published Core.
"""
import functools
import json
import sqlite3
from contextlib import closing

import anyio
import pytest

from cod_sync.protocol import LocalHeadChangedError, PublicationIntegrationRequiredError
from small_sea_manager import provisioning
from small_sea_client.client import SmallSeaSession
from small_sea_manager.manager import (
    CorePublicationPendingError,
    TeamManager,
    bootstrap_existing_identity,
    create_identity_join_request,
)
from ssc_files import files, sync
from ssc_files.sync import HUB_APP_NAME
from test_files_two_device_capstone import TEAM, _Device, _two_devices_until_b_has_files
from test_support import accept_and_export, replace_upload_key


@pytest.fixture
def linked(tmp_path, monkeypatch, minio_server_gen):
    return _two_devices_until_b_has_files(tmp_path, monkeypatch, minio_server_gen)


def _exchange(manager):
    return anyio.run(manager.exchange_core_with_own_devices, TEAM)


def _head(manager):
    return manager._team_repo(TEAM).head()


def _delegations(manager):
    return {row[0] for row in _rows(manager, "workhorse_delegation")}


def _rows(manager, table):
    with closing(sqlite3.connect(manager._team_repo_dir(TEAM) / "core.db")) as conn:
        return conn.execute(f"SELECT * FROM {table}").fetchall()


def _trusted_keys(manager):
    """Whose device keys this device accepts now."""
    return provisioning.get_current_recipient_device_keys_by_teammate(
        manager.root_dir, manager.participant_hex, TEAM)


def test_a_new_devices_signing_key_reaches_the_other_device_and_the_exchange_settles(linked, monkeypatch):
    a, b = linked.manager_a, linked.manager_b
    assert not _delegations(b) <= _delegations(a)

    assert _exchange(b) == "published"
    linked.a.watcher_pass()  # A's Hub collects B's upload key.
    told = []
    changed = SmallSeaSession.team_changed

    async def team_changed(session):
        told.append(_delegations(a) == _delegations(b))
        await changed(session)

    monkeypatch.setattr(SmallSeaSession, "team_changed", team_changed)
    assert _exchange(a) == "up_to_date"
    assert _delegations(a) == _delegations(b)

    heads = _head(a), _head(b)
    assert [_exchange(m) for m in (b, a, b, a)] == ["up_to_date"] * 4
    # A's Manager told its Hub when it had the new key, and when it knew all its Core was stored.
    assert told == [True, True]
    assert heads == (_head(a), _head(b))
    assert a.get_team_sync_status(TEAM) == b.get_team_sync_status(TEAM) == "synced"


def _needed(device):
    """What the Hub says this computer must keep running before the other can use its Files uploads."""
    backend = device.backend
    (files_session,) = [s for s in map(backend._lookup_session, backend.all_session_tokens()) if s.app_name == HUB_APP_NAME]
    return backend.keep_open(files_session)


def test_b_is_needed_until_its_permission_and_key_are_stored(linked, monkeypatch):
    b, manager_b = linked.b, linked.manager_b
    assert "manager" in _needed(b)
    b.watcher_pass()  # B's Hub delivers its upload keys, if it hasn't yet.
    assert _needed(b) == ["manager"]
    assert _exchange(manager_b) == "published"
    assert _needed(b) == []

    # B's Hub stores its new key, but can't raise the count that tells A's Hub to collect it.
    replace_upload_key(manager_b.root_dir, manager_b.participant_hex, TEAM)
    assert _needed(b) == ["hub"]
    with monkeypatch.context() as broken:
        broken.setattr(b.backend, "_raise_count", lambda *_: None)
        b.watcher_pass()
        assert _needed(b) == ["hub"]
    b.watcher_pass()
    assert _needed(b) == []


def test_stored_permission_ignores_local_replacement_objects(linked):
    b = linked.manager_b
    repo = b._team_repo(TEAM)
    original = repo._run(["rev-list", "--max-parents=0", "HEAD"]).stdout.split()[0]
    assert _exchange(b) == "published"
    berth = bytes.fromhex(linked.ctx_b.berth_id)
    public = provisioning.get_workhorse_signing_public_key(b.root_dir, b.participant_hex, berth)
    assert provisioning._core_commit_delegates(repo.git_dir, repo.head(), berth, public)
    repo._run(["replace", original, repo.head()])
    assert not provisioning._core_commit_delegates(repo.git_dir, original, berth, public)
    assert not provisioning._core_commit_delegates(repo.git_dir, "", berth, public)


def test_a_is_not_needed_for_what_linking_gave_b(linked, monkeypatch):
    a, b, manager_a = linked.a, linked.b, linked.manager_a
    assert _needed(a) == []  # Its Hub and Manager have sent nothing since.
    edit = linked.original + b"garlic by the gate\n"
    (linked.checkout_a / "beds.txt").write_bytes(edit)
    a.use_files()
    monkeypatch.setattr(sync, "commit_signer", a.signer)
    signer = anyio.run(functools.partial(a.signer, TEAM, _http_client=a.http))
    files.publish(a.files_root, linked.alice_hex, linked.ctx_a, linked.niche, str(linked.checkout_a), message="A2", signer=signer)
    anyio.run(functools.partial(sync.push_via_hub, a.files_root, linked.alice_hex, TEAM, linked.niche, _http_client=a.http))
    assert _needed(a) == []

    # B, which verifies what it fetches, finishes from storage alone.
    b.use_files()
    monkeypatch.setattr(sync, "commit_signer", b.signer)
    fetch = (b.files_root, linked.alice_hex, TEAM, linked.niche)
    anyio.run(functools.partial(sync.fetch_self_via_hub, *fetch, _http_client=b.http))
    anyio.run(functools.partial(sync.merge_self, *fetch, _http_client=b.http))
    assert (linked.checkout_b / "beds.txt").read_bytes() == edit

    # What changed since linking still has to be sent.
    replace_upload_key(manager_a.root_dir, manager_a.participant_hex, TEAM)
    assert _needed(a) == ["hub"]
    berths = {row[0] for row in _rows(manager_a, "team_app_berth")}
    manager_a.register_app_for_participant("Notes")
    manager_a.activate_app_for_team(TEAM, "Notes")
    (notes,) = {row[0] for row in _rows(manager_a, "team_app_berth")} - berths
    provisioning.ensure_signing_is_set_up(manager_a.root_dir, manager_a.participant_hex, TEAM, notes)
    assert provisioning.needed_by_own_devices(
        manager_a.root_dir, manager_a.participant_hex, TEAM, notes) == ["manager", "hub"]


def test_a_persons_decision_waits_for_them_and_can_then_be_pushed(linked):
    a, b = linked.manager_a, linked.manager_b
    assert _exchange(b) == "published"
    linked.a.watcher_pass()

    a.create_invitation(TEAM, invitee_label="Bob")
    with pytest.raises(PublicationIntegrationRequiredError):
        anyio.run(a.push_team, TEAM)

    puts = len(linked.spy.puts)
    assert _exchange(a) == _exchange(a) == "waiting_for_push"
    assert len(linked.spy.puts) == puts
    assert a.get_team_sync_status(TEAM) == "needs_push"
    assert anyio.run(a.push_team, TEAM) == "published"

    # B takes the invitation in, and can still push a decision of its own.
    assert _exchange(b) == "up_to_date"
    (offered,) = _rows(a, "admission_proposal")
    assert _rows(b, "admission_proposal") == [offered]
    b.revoke_invitation(TEAM, offered[0].hex())
    assert _exchange(b) == "waiting_for_push"
    assert anyio.run(b.push_team, TEAM) == "published"
    assert _exchange(a) == "up_to_date"
    assert _rows(a, "admission_revocation") == _rows(b, "admission_revocation") != []


def test_new_keys_waiting_here_survive_taking_in_an_invitation(linked):
    a, b = linked.manager_a, linked.manager_b
    a.create_invitation(TEAM, invitee_label="Bob")
    assert anyio.run(a.push_team, TEAM) == "published"
    ours = _delegations(b)
    assert not ours <= _delegations(a)

    assert _exchange(b) == "published"
    assert _rows(b, "admission_proposal") == _rows(a, "admission_proposal") != []
    linked.a.watcher_pass()
    assert _exchange(a) == "up_to_date"
    assert ours <= _delegations(a) and _delegations(a) == _delegations(b)


def test_someone_who_joins_and_leaves_through_one_device_does_so_on_the_other(
    linked, tmp_path, monkeypatch, minio_server_gen
):
    a, b = linked.manager_a, linked.manager_b
    assert _exchange(b) == "published"
    linked.a.watcher_pass()
    assert _exchange(a) == "up_to_date"

    minio = minio_server_gen()
    bobs = _Device("bob", tmp_path / "device-bob", monkeypatch)
    bob = TeamManager(bobs.root, provisioning.create_new_participant(bobs.root, "Bob"), _http_client=bobs.http)
    bob.add_cloud_storage(protocol="s3", url=minio["endpoint"],
                          access_key=minio["access_key"], secret_key=minio["secret_key"])
    invitation = a.create_invitation(TEAM, invitee_label="Bob")
    anyio.run(a.push_team, TEAM)
    assert _exchange(b) == "up_to_date"  # B sees the offer before Bob answers it.
    a.complete_invitation_acceptance(TEAM, accept_and_export(bob, invitation))
    anyio.run(a.push_team, TEAM)

    def teammates(manager):
        return sorted((t["id"], t["display_name"]) for t in manager.list_teammates(TEAM))

    assert len(teammates(a)) == 2 and teammates(b) != teammates(a)
    assert _exchange(b) == "up_to_date"
    assert teammates(b) == teammates(a)
    assert _trusted_keys(b) == _trusted_keys(a)

    (bob_id,) = {t["id"] for t in b.list_teammates(TEAM)} - {linked.manager_a.get_team(TEAM)["self_in_team"]}
    b.remove_teammate(TEAM, bob_id)
    assert _exchange(b) == "waiting_for_push"  # Removing someone is never sent by itself.
    assert anyio.run(b.push_team, TEAM) == "published"
    linked.b.watcher_pass()  # The removal replaced B's upload key; both Hubs deliver the new one.
    linked.a.watcher_pass()
    assert _exchange(a) in ("up_to_date", "published")
    assert len(teammates(a)) == 1 and _trusted_keys(a) == _trusted_keys(b)


def test_different_decisions_on_both_devices_are_kept_apart(linked):
    a, b = linked.manager_a, linked.manager_b
    assert _exchange(b) == "published"
    linked.a.watcher_pass()
    a.create_invitation(TEAM, invitee_label="Bob")
    assert _exchange(a) == "waiting_for_push"
    assert anyio.run(a.push_team, TEAM) == "published"
    assert _exchange(b) == "up_to_date"

    (offered,) = _rows(a, "admission_proposal")
    a.revoke_invitation(TEAM, offered[0].hex())
    assert anyio.run(a.push_team, TEAM) == "published"
    with closing(sqlite3.connect(b._team_repo_dir(TEAM) / "core.db")) as conn, conn:
        conn.execute("INSERT INTO team_setting VALUES ('colour', 'green')")
    assert _exchange(b) == _exchange(b) == "cannot_combine"
    assert _rows(b, "team_setting")[-1:] == [("colour", "green")]
    assert _rows(b, "admission_revocation") == []
    with pytest.raises(PublicationIntegrationRequiredError):
        anyio.run(b.push_team, TEAM)


def test_a_decision_made_during_an_automatic_push_is_not_sent_with_it(linked, monkeypatch):
    a = linked.manager_a  # A hasn't published since it linked B.
    real_check = a._full_core_due

    def decide_meanwhile(team):
        a.create_invitation(TEAM, invitee_label="Bob")
        a._signing_team_repo(TEAM).commit_paths(["core.db"], "Invite Bob")
        return real_check(team)

    monkeypatch.setattr(a, "_full_core_due", decide_meanwhile)
    puts = len(linked.spy.puts)
    with pytest.raises(LocalHeadChangedError):
        _exchange(a)
    assert not any(key == "latest-link.yaml" for _device, _bucket, key, _body in linked.spy.puts[puts:])


def _link_another_device(linked, tmp_path, monkeypatch, through, name="C"):
    """Link another of the person's computers, using one they already have."""
    device = _Device(name, tmp_path / f"device-{name.lower()}", monkeypatch)
    linked.spy.devices.append(device)
    request = create_identity_join_request(device.root)
    welcome = anyio.run(through.authorize_identity_join, request["join_request_artifact"], request["auth_string"])
    anyio.run(functools.partial(
        bootstrap_existing_identity, device.root, welcome["welcome_bundle"], _http_client=device.http))
    manager = TeamManager(device.root, linked.alice_hex, _http_client=device.http)
    (account,) = manager.list_cloud_storage()
    manager.connect_cloud_storage_credentials(
        account["id"], access_key=linked.minio["access_key"], secret_key=linked.minio["secret_key"])
    anyio.run(manager.refresh_note_to_self)
    prepared = manager.prepare_linked_device_team_join(TEAM)
    created = through.create_linked_device_bootstrap(TEAM, prepared["join_request_bundle"])
    manager.finalize_linked_device_bootstrap(TEAM, created["bootstrap_bundle"])
    return device, manager


@pytest.mark.parametrize("through_b", [False, True], ids=["through_a", "through_b"])
def test_a_third_device_joins_and_all_three_settle(linked, tmp_path, monkeypatch, through_b):
    a, b = linked.manager_a, linked.manager_b
    assert _exchange(b) == "published"
    linked.a.watcher_pass()
    assert _exchange(a) == "up_to_date"

    linking, other = (b, a) if through_b else (a, b)
    device_c, c = _link_another_device(linked, tmp_path, monkeypatch, linking)
    managers = (a, b, c)
    exchanges = []
    for _round in range(2):
        exchanges.append([_exchange(m) for m in (linking, other, c)])
        for device in (linked.a, linked.b, device_c):
            device.watcher_pass()
    assert exchanges[-1] == ["up_to_date"] * 3, exchanges

    for table in ("spine_object", "workhorse_delegation"):
        assert len({frozenset(_rows(m, table)) for m in managers}) == 1, table
    assert [len(keys) for m in managers for keys in _trusted_keys(m).values()] == [3] * 3

    # The computer that didn't do the linking can still push a decision, and the others take it in.
    assert anyio.run(other.reconcile_team_route, TEAM)["route"] == "ready"
    other.create_invitation(TEAM, invitee_label="Bob")
    assert anyio.run(other.push_team, TEAM) == "published"
    assert _exchange(linking) == _exchange(c) == "up_to_date"
    assert _rows(linking, "admission_proposal") == _rows(c, "admission_proposal") == _rows(other, "admission_proposal") != []


@pytest.mark.parametrize("d_first", [False, True], ids=["c_checks_first", "d_checks_first"])
def test_two_devices_linked_at_once_through_different_devices_all_settle(linked, tmp_path, monkeypatch, d_first):
    a, b = linked.manager_a, linked.manager_b
    _exchange(b)
    linked.a.watcher_pass()
    _exchange(a)

    # A and B each link a computer before either hears of the other's link.
    device_c, c = _link_another_device(linked, tmp_path, monkeypatch, a, "C")
    anyio.run(b.refresh_note_to_self)
    device_d, d = _link_another_device(linked, tmp_path, monkeypatch, b, "D")

    managers = (a, b, d, c) if d_first else (a, b, c, d)
    exchanges = []
    for _round in range(2):
        # Neither new computer has anything of its own to publish, so nobody should lack a key.
        exchanges.append([_exchange(m) for m in managers])
        for device in (linked.a, linked.b, device_c, device_d):
            device.watcher_pass()
    assert exchanges[-1] == ["up_to_date"] * 4, exchanges

    # Both links are kept, and every computer trusts all four.
    assert len({frozenset(_rows(m, "spine_object")) for m in managers}) == 1
    assert [len(keys) for m in managers for keys in _trusted_keys(m).values()] == [4] * 4


def test_after_two_links_at_once_people_and_computers_can_still_join(linked, tmp_path, monkeypatch, minio_server_gen):
    a, b = linked.manager_a, linked.manager_b
    _exchange(b)
    linked.a.watcher_pass()
    _exchange(a)
    device_c, c = _link_another_device(linked, tmp_path, monkeypatch, a, "C")
    anyio.run(b.refresh_note_to_self)
    device_d, d = _link_another_device(linked, tmp_path, monkeypatch, b, "D")
    managers, devices = [a, b, c, d], [linked.a, linked.b, device_c, device_d]

    def settle():
        for _round in range(2):
            outcomes = [_exchange(m) for m in managers]
            for device in devices:
                device.watcher_pass()
        assert outcomes == ["up_to_date"] * len(managers)
        assert len({frozenset(_rows(m, "spine_object")) for m in managers}) == 1

    settle()
    assert [kind for _id, kind, _raw in _rows(d, "spine_object")].count("join") == 1

    # A computer that the split left out links the next one.
    anyio.run(d.refresh_note_to_self)
    device_e, e = _link_another_device(linked, tmp_path, monkeypatch, d, "E")
    managers.append(e)
    devices.append(device_e)
    settle()
    assert [len(keys) for m in managers for keys in _trusted_keys(m).values()] == [5] * 5

    assert anyio.run(a.reconcile_team_route, TEAM)["route"] == "ready"
    invitation = a.create_invitation(TEAM, invitee_label="Bob")
    assert anyio.run(a.push_team, TEAM) == "published"
    minio = minio_server_gen()
    bob = _Device("Bob", tmp_path / "device-bob", monkeypatch)
    bob_manager = TeamManager(
        bob.root, provisioning.create_new_participant(bob.root, "Bob"), _http_client=bob.http)
    bob_manager.add_cloud_storage(
        protocol="s3", url=minio["endpoint"], access_key=minio["access_key"], secret_key=minio["secret_key"])
    assert accept_and_export(bob_manager, invitation)


def _replace_prekey(manager):
    provisioning._publish_local_device_prekey_bundle(
        manager.root_dir, manager.participant_hex, TEAM, commit_message="Replace prekey", refresh=True)


def _prekey_generations(manager):
    return sorted(json.loads(bundle)["payload"]["generation"]
                  for _id, bundle, *_ in _rows(manager, "device_prekey_bundle"))


@pytest.mark.parametrize("d_first", [False, True], ids=["c_publishes_first", "d_publishes_first"])
def test_two_new_devices_that_both_publish_recover_from_a_missing_key(linked, tmp_path, monkeypatch, d_first):
    a, b = linked.manager_a, linked.manager_b
    _exchange(b)
    linked.a.watcher_pass()
    _exchange(a)
    device_c, c = _link_another_device(linked, tmp_path, monkeypatch, a, "C")
    anyio.run(b.refresh_note_to_self)
    device_d, d = _link_another_device(linked, tmp_path, monkeypatch, b, "D")
    for new in (c, d):
        _replace_prekey(new)  # Gives each new computer something only it can publish.

    first, second = (d, c) if d_first else (c, d)
    managers = (a, b, first, second)
    devices = (linked.a, linked.b, device_c, device_d)
    _exchange(a)
    _exchange(b)
    assert _exchange(first) == "published"
    # The first one's key hasn't been delivered yet. That must not stop the second for good.
    with pytest.raises(CorePublicationPendingError):
        _exchange(second)
    for device in devices:
        device.watcher_pass()
    # A hears of D here, from an upload by a computer that it doesn't know. The next test has A hear of D later.
    _exchange(a)
    _exchange(b)
    assert _exchange(second) == "published"
    for device in devices:
        device.watcher_pass()
    assert [_exchange(m) for m in managers] == ["up_to_date"] * 4

    for table in ("spine_object", "device_prekey_bundle"):
        assert len({frozenset(_rows(m, table)) for m in managers}) == 1, table
    assert _prekey_generations(a)[-2:] == [2, 2]
    assert [len(keys) for m in managers for keys in _trusted_keys(m).values()] == [4] * 4


@pytest.mark.parametrize("cs_upload, d_left_keys_for_a", [
    ("builds on D's", True), ("builds on D's", False), ("whole history", True)],
    ids=["builds_on_ds_upload", "d_left_nothing_for_a", "whole_history"])
def test_a_device_accepts_another_it_first_meets_inside_combined_core(
    linked, tmp_path, monkeypatch, cs_upload, d_left_keys_for_a
):
    whole = cs_upload == "whole history"
    a, b = linked.manager_a, linked.manager_b
    _exchange(b)
    linked.a.watcher_pass()
    _exchange(a)
    device_c, c = _link_another_device(linked, tmp_path, monkeypatch, a, "C")
    anyio.run(b.refresh_note_to_self)
    device_d, d = _link_another_device(linked, tmp_path, monkeypatch, b, "D")
    for new in (c, d):
        _replace_prekey(new)
    _exchange(a)
    _exchange(b)
    assert _exchange(d) == "published"
    for device in (linked.a, linked.b, device_c, device_d):
        device.watcher_pass()
    if whole:  # as after a disputed removal
        monkeypatch.setattr(c, "_full_core_due", lambda team: "a removal")
    assert _exchange(c) == "published"

    # D is off from here on, and A hasn't heard of it. C's upload builds on one
    # that D made, so the missing key leads A to what D left for it, or, if D
    # went before it heard of A, to what C left. If C sent the whole history, A
    # needs no key of D's, but D signed commits in it.
    for device in (linked.a, linked.b, device_c, linked.a):
        device.watcher_pass()
    assert [len(keys) for keys in _trusted_keys(a).values()] == [3]
    asked = []
    receive = a._collect_missing_keys

    async def recorded(team, teammate, exc):
        asked.append(exc.writer_device_key_id)
        return await receive(team, teammate, exc)

    monkeypatch.setattr(a, "_collect_missing_keys", recorded)
    _private_key, ds_key = provisioning.get_current_team_device_key(device_d.root, linked.alice_hex, TEAM)
    ds_id = provisioning.key_id_from_public(ds_key).hex()
    from_hub = SmallSeaSession.upload_key_delivery

    async def without_ds(session, teammate, device):
        return None if device == ds_id else await from_hub(session, teammate, device)

    if not d_left_keys_for_a:
        monkeypatch.setattr(SmallSeaSession, "upload_key_delivery", without_ds)
    assert _exchange(a) == "up_to_date"
    assert asked == ([] if whole else [ds_id])
    assert [len(keys) for keys in _trusted_keys(a).values()] == [4]
    for device in (linked.a, linked.b, device_c):
        device.watcher_pass()
    assert [_exchange(m) for m in (a, b, c)] == ["up_to_date"] * 3
    for table in ("spine_object", "device_prekey_bundle"):
        assert len({frozenset(_rows(m, table)) for m in (a, b, c)}) == 1, table


def test_an_old_join_request_does_not_bring_back_an_old_prekey(linked, tmp_path, monkeypatch):
    a, b = linked.manager_a, linked.manager_b
    _exchange(b)
    linked.a.watcher_pass()
    _exchange(a)
    requests = []
    create = a.create_linked_device_bootstrap
    monkeypatch.setattr(a, "create_linked_device_bootstrap",
                        lambda team, request: requests.append(request) or create(team, request))
    device_c, c = _link_another_device(linked, tmp_path, monkeypatch, a)
    anyio.run(b.refresh_note_to_self)
    _exchange(a)
    _replace_prekey(c)
    assert _exchange(c) == "published"
    for device in (linked.a, linked.b, device_c):
        device.watcher_pass()
    _exchange(b)
    current = set(_rows(c, "device_prekey_bundle"))
    assert set(_rows(b, "device_prekey_bundle")) == current

    # A handled this request. B has no record of it, so it handles the request as new.
    b.create_linked_device_bootstrap(TEAM, requests[0])
    assert set(_rows(b, "device_prekey_bundle")) == current


def test_two_computers_approving_one_request_leave_the_team_able_to_link_more(linked, tmp_path, monkeypatch):
    a, b = linked.manager_a, linked.manager_b
    _exchange(b)
    linked.a.watcher_pass()
    _exchange(a)
    requests = []
    create = a.create_linked_device_bootstrap
    monkeypatch.setattr(a, "create_linked_device_bootstrap",
                        lambda team, request: requests.append(request) or create(team, request))
    device_c, c = _link_another_device(linked, tmp_path, monkeypatch, a)
    anyio.run(b.refresh_note_to_self)
    b.create_linked_device_bootstrap(TEAM, requests[0])  # B hasn't heard of A's approval.
    managers, devices = [a, b, c], [linked.a, linked.b, device_c]

    def settle():
        for _round in range(2):
            outcomes = [_exchange(m) for m in managers]
            for device in devices:
                device.watcher_pass()
        assert outcomes == ["up_to_date"] * len(managers)
        assert len({frozenset(_rows(m, "spine_object")) for m in managers}) == 1
        assert [len(keys) for m in managers for keys in _trusted_keys(m).values()] == [len(managers)] * len(managers)

    settle()
    # The new computer can link another, so the two approvals left nothing to decide.
    anyio.run(c.refresh_note_to_self)
    device_d, d = _link_another_device(linked, tmp_path, monkeypatch, c, "D")
    managers.append(d)
    devices.append(device_d)
    settle()


def test_one_device_has_nothing_to_exchange(playground_root):
    alice = provisioning.create_new_participant(playground_root, "Alice")
    provisioning.create_team(playground_root, alice, TEAM)
    assert provisioning.self_teammate_with_other_devices(playground_root, alice, TEAM) is None
    core = provisioning._team_core_berth_id_from_db(provisioning._team_sync_dir(playground_root, alice, TEAM) / "core.db")
    provisioning.ensure_signing_is_set_up(playground_root, alice, TEAM, core)
    assert provisioning.needed_by_own_devices(playground_root, alice, TEAM, core) == []


@pytest.fixture
def playground_root(tmp_path):
    return tmp_path / "alone"
