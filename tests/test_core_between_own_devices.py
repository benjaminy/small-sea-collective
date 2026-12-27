"""Micro tests for Core exchange between one person's devices.

Uses the capstone's two installations, two in-process Hubs and one MinIO.
B is newly linked, and has signed for Files but never published Core.
"""
import functools
import sqlite3
from contextlib import closing

import anyio
import pytest

from cod_sync.protocol import LocalHeadChangedError, PublicationIntegrationRequiredError
from small_sea_manager import provisioning
from small_sea_client.client import SmallSeaSession
from small_sea_manager.manager import TeamManager
from ssc_files import files, sync
from ssc_files.sync import HUB_APP_NAME
from test_files_two_device_capstone import TEAM, _Device, _two_devices_until_b_has_files
from test_support import accept_and_export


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
    linked.a.watcher_pass()  # A's Hub collects B's sender key.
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
    b.watcher_pass()  # B's Hub delivers its sender key, if it hasn't yet.
    assert _needed(b) == ["manager"]
    assert _exchange(manager_b) == "published"
    assert _needed(b) == []

    # B's Hub stores its new key, but can't raise the count that tells A's Hub to collect it.
    provisioning.rotate_team_sender_key(manager_b.root_dir, manager_b.participant_hex, TEAM)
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
    provisioning.rotate_team_sender_key(manager_a.root_dir, manager_a.participant_hex, TEAM)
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
    linked.b.watcher_pass()  # The removal replaced B's sender key; both Hubs deliver the new one.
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
    real_marker = a._changed_readers_marker

    def decide_meanwhile(team):
        a.create_invitation(TEAM, invitee_label="Bob")
        a._signing_team_repo(TEAM).commit_paths(["core.db"], "Invite Bob")
        return real_marker(team)

    monkeypatch.setattr(a, "_changed_readers_marker", decide_meanwhile)
    puts = len(linked.spy.puts)
    with pytest.raises(LocalHeadChangedError):
        _exchange(a)
    assert not any(key == "latest-link.yaml" for _device, _bucket, key, _body in linked.spy.puts[puts:])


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
