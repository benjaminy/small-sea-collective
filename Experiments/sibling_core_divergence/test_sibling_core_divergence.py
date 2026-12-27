"""Two of Alice's devices change one team's Core before either sees the other's change.

Both devices share one Core allocation on a local MinIO, so there is no
storage dispute and no Drive: only two Core chains that diverge from a common
base. Each device has its own installation root and its own in-process Hub.

See README.md for the question and what the runs showed.
"""

import base64
import contextlib
import pathlib
import shutil
import tempfile
import threading
import uuid

import json
import re
import sqlite3

import anyio
import boto3
import pytest
from botocore.config import Config as BotoConfig
from cryptography.exceptions import InvalidSignature
import small_sea_manager.provisioning as provisioning
from cod_sync.protocol import PublicationRetryableError
from cod_sync.repo import Repo
from fastapi.testclient import TestClient
from small_sea_hub.backend import SmallSeaBackend
from small_sea_hub.server import app
from small_sea_manager.git_signing import core_signed_repo
from small_sea_manager.git_verification import core_history_verifier
from small_sea_manager.note_to_self_sync import live_differs_from_head
from small_sea_note_to_self.sender_keys import load_all_peer_sender_keys, load_peer_sender_key, load_team_sender_key
from small_sea_manager.manager import (
    AsyncSmallSeaStore,
    CorePublicationPendingError,
    PeerSenderKeyUnavailableError,
    TeamManager,
    _AsyncCodSync,
    _AsyncRepo,
    core_peer_latest_ref,
    create_identity_join_request,
)
from test_support import accept_and_export, bootstrap_on_own_hub, minio_server_gen  # noqa: F401  (pytest fixture)

from invitation_snapshot import (
    SnapshotRefused,
    accept_from_snapshot,
    offered_commits,
    publish_resume_snapshot,
    publish_snapshot,
    resume_from_snapshot,
)
import prekey_artifacts
import recovery_keys
from refresh_publication import observe_latest, refresh_latest, rewrite_latest_link_only
from sibling_merge import SiblingMergeRefused, merge_sibling_head

TEAM = "ProjectX"
# Where a device keeps the head it last fetched from its own Core berth.
SIBLING_REF = "refs/small-sea/experiment/own-berth"


@pytest.fixture
def playground_dir():
    path = tempfile.mkdtemp()
    yield pathlib.Path(path)
    shutil.rmtree(path, ignore_errors=True)


class Device:
    """One installation of Alice, with its own Hub backend.

    The Hub's FastAPI app holds one backend at a time, so every call made on
    a device's behalf points the app at that device's backend first.
    """

    def __init__(self, root, participant_hex, backend=None):
        self.root = root
        self.participant_hex = participant_hex
        self.backend = backend or SmallSeaBackend(root_dir=str(root), auto_approve_sessions=True)
        self.manager = TeamManager(root, participant_hex, _http_client=TestClient(app))

    def sync(self, method, *args, **kwargs):
        app.state.backend = self.backend
        return getattr(self.manager, method)(*args, **kwargs)

    def run(self, method, *args, **kwargs):
        app.state.backend = self.backend
        return anyio.run(lambda: getattr(self.manager, method)(*args, **kwargs))

    def outcome(self, method, *args):
        """What a call returned, or the name of what it raised."""
        try:
            return self.run(method, *args)
        except Exception as exn:  # the experiment records what happened, whatever it is
            return type(exn).__name__

    def main(self):
        sync = self.root / "Participants" / self.participant_hex / TEAM / "Sync"
        return Repo(sync / ".git", sync)

    def fetch_own_core(self):
        """Fetch the head published in this member's own Core berth, as a push would see it."""
        manager = self.manager

        async def fetch():
            repo_dir = manager._team_repo_dir(TEAM)
            verifier = core_history_verifier(self.root, self.participant_hex, TEAM)
            async with manager._hub_http() as http:
                session = await manager._hub_session(http, TEAM)
                store = AsyncSmallSeaStore(session.token, http)
                result = await _AsyncCodSync(
                    _AsyncRepo(repo_dir / ".git", repo_dir), store, verifier=verifier
                ).fetch(pin_to_ref=SIBLING_REF)
            return result.observed_head

        app.state.backend = self.backend
        return anyio.run(fetch)

    def sync_core(self):
        """Fetch the berth's head and join it with this device's main."""
        return merge_sibling_head(self.root, self.participant_hex, TEAM, self.fetch_own_core())

    def invitations(self):
        return sorted(i["invitee_label"] for i in self.sync("list_invitations", TEAM))


def _two_devices(workspace, minio):
    """Alice on devices A and B, both joined to TEAM, whose Core is on MinIO and published."""
    root_a, root_b = workspace / "install-a", workspace / "install-b"
    root_a.mkdir()
    root_b.mkdir()
    alice = provisioning.create_new_participant(root_a, "Alice")
    a = Device(root_a, alice)
    account = provisioning.add_cloud_storage(
        root_a, alice, protocol="s3", url=minio["endpoint"],
        access_key=minio["access_key"], secret_key=minio["secret_key"],
    )
    nts_berth = provisioning._resolve_berth_id_for_allocation(
        root_a, alice, "NoteToSelf", "SmallSeaCollectiveCore")
    provisioning.add_berth_cloud_allocation_by_berth_id(root_a, alice, nts_berth, account)
    a.run("push_note_to_self")

    join_request = create_identity_join_request(root_b)
    welcome = a.run("authorize_identity_join",
                    join_request["join_request_artifact"], join_request["auth_string"])
    bootstrap_on_own_hub(root_b, welcome["welcome_bundle"])
    b = Device(root_b, alice)
    b.sync("connect_cloud_storage_credentials", account,
           access_key=minio["access_key"], secret_key=minio["secret_key"])

    a.sync("create_team", TEAM)
    assert a.run("reconcile_team_route", TEAM)["route"] == "ready"
    a.run("push_note_to_self")
    b.run("refresh_note_to_self")
    prepared = b.sync("prepare_linked_device_team_join", TEAM)
    created = a.sync("create_linked_device_bootstrap", TEAM, prepared["join_request_bundle"])
    b.sync("finalize_linked_device_bootstrap", TEAM, created["bootstrap_bundle"])
    # B got A's sender key in the bootstrap. A gets B's by hand here; in a
    # running Hub, the watcher's sender-key distribution does this.
    redistribution = provisioning.redistribute_sender_key(root_b, alice, TEAM)
    provisioning.receive_sender_key_distribution(
        root_a, alice, TEAM, redistribution["artifacts"][0]["distribution_payload"],
        expected_teammate_id=provisioning._team_row(root_a, alice, TEAM)[1],
    )
    a.run("push_team", TEAM)
    return a, b


def _diverged(refused, sibling):
    """The refused device holds both heads, and they share a base that is neither.

    Asks the refused device's repository: its push fetched the sibling's head.
    """
    repo = refused.main()
    mine, theirs = repo.head(), sibling.main().head()
    assert repo.has_commit(mine) and repo.has_commit(theirs)
    base = repo.merge_base(mine, theirs)
    return base is not None and base not in (mine, theirs)


def test_two_devices_that_change_core_before_syncing(playground_dir, minio_server_gen):
    a, b = _two_devices(playground_dir, minio_server_gen())
    # A linked device's route starts pending; announcing it is its first Core commit.
    assert provisioning.derive_team_join_state(b.root, b.participant_hex, TEAM)["route"] == "pending"
    assert b.run("reconcile_team_route", TEAM)["route"] == "ready"

    # Each device invites someone before hearing from the other.
    a.sync("create_invitation", TEAM, "Bob")
    b.sync("create_invitation", TEAM, "Carol")
    assert a.outcome("push_team", TEAM) == "published"
    assert b.outcome("push_team", TEAM) == "PublicationIntegrationRequiredError"

    # B's push parked A's head. Integrating it copies Constitution events,
    # announcements and prekey bundles, which A didn't change; A's invitation
    # isn't among them, and B's main still doesn't contain A's head.
    [source] = b.sync("list_core_source_heads", TEAM)
    assert source.source_kind == "self_publication"
    assert [r["outcome"] for r in b.sync("integrate_core_sources", TEAM)] == ["no_change"]
    assert [i["invitee_label"] for i in b.sync("list_invitations", TEAM)] == ["Carol"]
    assert b.outcome("push_team", TEAM) == "PublicationIntegrationRequiredError"
    assert _diverged(b, a)


def test_two_devices_that_take_turns(playground_dir, minio_server_gen):
    a, b = _two_devices(playground_dir, minio_server_gen())
    # B announces its route and publishes while A is idle.
    assert b.run("reconcile_team_route", TEAM)["route"] == "ready"
    assert b.outcome("push_team", TEAM) == "published"

    # A changes Core afterwards. Nothing moved A's main to B's head, so A's
    # change diverges from it, and integrating B's head doesn't join them.
    a.sync("create_invitation", TEAM, "Bob")
    assert a.outcome("push_team", TEAM) == "PublicationIntegrationRequiredError"
    assert [r["outcome"] for r in a.sync("integrate_core_sources", TEAM)] == ["integrated"]
    assert a.outcome("push_team", TEAM) == "PublicationIntegrationRequiredError"
    assert _diverged(a, b)


# ---- With the research merge in sibling_merge.py ----

def test_a_device_that_fetches_first_fast_forwards(playground_dir, minio_server_gen):
    a, b = _two_devices(playground_dir, minio_server_gen())
    assert b.run("reconcile_team_route", TEAM)["route"] == "ready"
    assert b.outcome("push_team", TEAM) == "published"

    # A fetches B's publication before changing Core, so it has nothing to merge.
    assert a.sync_core() == "fast_forward"
    a.sync("create_invitation", TEAM, "Bob")
    assert a.outcome("push_team", TEAM) == "published"
    assert b.sync_core() == "fast_forward"
    assert b.invitations() == ["Bob"]
    # B changed nothing after fast-forwarding, so it has nothing to publish.
    assert b.outcome("push_team", TEAM) == "already_present"


def test_idle_devices_that_keep_syncing_add_no_commits(playground_dir, minio_server_gen):
    a, b = _two_devices(playground_dir, minio_server_gen())
    assert b.run("reconcile_team_route", TEAM)["route"] == "ready"
    assert b.outcome("push_team", TEAM) == "published"
    assert a.sync_core() == "fast_forward"
    settled = b.main().head()
    assert a.main().head() == settled
    for _ in range(3):
        for device in (a, b):
            assert device.sync_core() == "already_contained"
            assert device.outcome("push_team", TEAM) == "already_present"
    for device in (a, b):
        assert device.main().head() == settled
        assert device.fetch_own_core() == settled


def test_two_devices_that_change_core_before_syncing_merge_and_publish(playground_dir, minio_server_gen):
    a, b = _two_devices(playground_dir, minio_server_gen())
    assert b.run("reconcile_team_route", TEAM)["route"] == "ready"

    # Round 1: A publishes first; B merges.
    a.sync("create_invitation", TEAM, "Bob")
    b.sync("create_invitation", TEAM, "Carol")
    assert a.outcome("push_team", TEAM) == "published"
    assert b.outcome("push_team", TEAM) == "PublicationIntegrationRequiredError"
    head_a, head_b = a.main().head(), b.main().head()
    assert b.sync_core() == "merged"
    merged = b.main().head()
    assert b.main().is_ancestor(head_a, merged) and b.main().is_ancestor(head_b, merged)
    assert b.invitations() == ["Bob", "Carol"]
    assert b.outcome("push_team", TEAM) == "published"
    assert a.sync_core() == "fast_forward"
    assert a.invitations() == ["Bob", "Carol"]

    # Round 2, the other way: B publishes first; A merges.
    a.sync("create_invitation", TEAM, "Dana")
    b.sync("create_invitation", TEAM, "Erin")
    assert b.outcome("push_team", TEAM) == "published"
    assert a.outcome("push_team", TEAM) == "PublicationIntegrationRequiredError"
    assert a.sync_core() == "merged"
    assert a.outcome("push_team", TEAM) == "published"
    assert b.sync_core() == "fast_forward"
    for device in (a, b):
        assert device.invitations() == ["Bob", "Carol", "Dana", "Erin"]


# ---- Hazards that need decisions; these record today's behavior ----

def _refusal(device):
    try:
        return device.sync_core()
    except SiblingMergeRefused as exn:
        return exn.code


def _core_db(device):
    return device.root / "Participants" / device.participant_hex / TEAM / "Sync" / "core.db"


def _diverge(a, b, change_a, change_b):
    """Both devices change Core before syncing; A publishes and B is refused."""
    assert b.run("reconcile_team_route", TEAM)["route"] == "ready"
    assert b.outcome("push_team", TEAM) == "published"
    assert a.sync_core() == "fast_forward"
    change_a()
    change_b()
    assert a.outcome("push_team", TEAM) == "published"
    assert b.outcome("push_team", TEAM) == "PublicationIntegrationRequiredError"


def test_two_devices_that_activate_one_app_end_with_two(playground_dir, minio_server_gen):
    a, b = _two_devices(playground_dir, minio_server_gen())
    _diverge(a, b, lambda: a.sync("activate_app_for_team", TEAM, "Files"),
             lambda: b.sync("activate_app_for_team", TEAM, "Files"))
    # Each activation made its own random IDs, so the rows don't collide and
    # the merge keeps both: two Files apps, each with its own berth.
    assert b.sync_core() == "merged"
    with sqlite3.connect(_core_db(b)) as conn:
        assert conn.execute("SELECT count(*) FROM app WHERE name = 'Files'").fetchone() == (2,)
        assert conn.execute(
            "SELECT count(*) FROM team_app_berth JOIN app ON app.id = team_app_berth.app_id "
            "WHERE app.name = 'Files'").fetchone() == (2,)


def test_two_devices_that_change_one_setting_differently_conflict(playground_dir, minio_server_gen):
    a, b = _two_devices(playground_dir, minio_server_gen())

    def expiry(device, seconds):
        return lambda: provisioning.set_team_admission_policy(
            device.root, device.participant_hex, TEAM, proposal_expiry_seconds=seconds)

    _diverge(a, b, expiry(a, 3600), expiry(b, 7200))
    # B's refused push committed B's change, so the merge has no local rows to commit.
    head_b = b.main().head()
    assert _refusal(b) == "conflict"
    # Nothing moved: B keeps its own value and its own main.
    assert b.main().head() == head_b
    with sqlite3.connect(_core_db(b)) as conn:
        assert conn.execute(
            "SELECT value FROM team_setting WHERE key = 'proposal_expiry_seconds'").fetchone() == ("7200",)


def test_a_refused_fast_forward_keeps_none_of_the_siblings_rows(playground_dir, minio_server_gen):
    a, b = _two_devices(playground_dir, minio_server_gen())
    assert b.run("reconcile_team_route", TEAM)["route"] == "ready"
    assert b.outcome("push_team", TEAM) == "published"
    assert a.sync_core() == "fast_forward"

    # B invites Carol, and its Core also gains a row in `invitation`, a table
    # the merge ignores, so the merged rows can't equal B's.
    b.sync("create_invitation", TEAM, "Carol")
    with sqlite3.connect(_core_db(b)) as conn:
        conn.execute("INSERT INTO invitation (id, nonce, created_at) VALUES (x'01', x'02', 'now')")
    assert b.outcome("push_team", TEAM) == "published"

    head_a = a.main().head()
    assert _refusal(a) == "fast_forward_rows_differ"
    assert a.main().head() == head_a
    assert a.invitations() == []
    with contextlib.closing(sqlite3.connect(_core_db(a))) as conn:
        assert not live_differs_from_head(a.main(), conn)


def _make_bucket_public(minio, bucket):
    boto3.client(
        "s3", endpoint_url=minio["endpoint"], aws_access_key_id=minio["access_key"],
        aws_secret_access_key=minio["secret_key"], config=BotoConfig(signature_version="s3v4"),
        region_name="us-east-1",
    ).put_bucket_policy(Bucket=bucket, Policy=json.dumps({
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Principal": "*", "Action": ["s3:GetObject"],
                       "Resource": [f"arn:aws:s3:::{bucket}/*"]}],
    }))


def _on(device, fn, *args):
    """Run a coroutine function with the app pointed at this device's Hub."""
    app.state.backend = device.backend
    return anyio.run(lambda: fn(*args))


def _bob_accepts(a, minio, snapshot=False):
    """Bob, a new participant on A's installation and Hub, accepts an invitation from A.

    With snapshot, A also publishes a Core snapshot, and Bob clones from it
    instead of reading A's chain (invitation_snapshot.py).

    Returns (Bob's device, the proposal ID, the acceptance token).
    """
    bob_hex = provisioning.create_new_participant(a.root, "Bob")
    provisioning.add_cloud_storage(
        a.root, bob_hex, protocol="s3", url=minio["endpoint"],
        access_key=minio["access_key"], secret_key=minio["secret_key"],
    )
    bob = Device(a.root, bob_hex, backend=a.backend)
    berth = provisioning._resolve_berth_id_for_allocation(
        a.root, a.participant_hex, TEAM, "SmallSeaCollectiveCore")
    allocation = provisioning.get_berth_cloud_allocation_for_berth(a.root, a.participant_hex, berth.hex())
    _make_bucket_public(minio, allocation["location"])
    token = a.sync("create_invitation", TEAM, "Bob")
    assert a.outcome("push_team", TEAM) in ("published", "already_present")
    if snapshot:
        token = _on(a, publish_snapshot, a.manager, TEAM, token)
        report = _on(bob, accept_from_snapshot, bob.manager, token)
        assert (report["route"], report["acceptance"]) == ("ready", "exportable"), report
        acceptance = bob.sync("export_admission_acceptance", TEAM)["acceptance_token"]
    else:
        app.state.backend = a.backend
        acceptance = accept_and_export(bob.manager, token)
    [proposal] = [i["id"] for i in a.sync("list_invitations", TEAM) if i["invitee_label"] == "Bob"]
    return bob, proposal, acceptance


def _b_catches_up(a, b):
    """B takes A's head, announces its own route, and publishes; A takes that."""
    assert a.outcome("push_team", TEAM) in ("published", "already_present")
    # The linked bootstrap left B's own prekey bundle uncommitted in its live
    # core.db. That counts as local work, so B merges rather than fast-forwarding.
    assert b.sync_core() == "merged"
    assert b.run("reconcile_team_route", TEAM)["route"] == "ready"
    assert b.outcome("push_team", TEAM) == "published"
    assert a.sync_core() == "fast_forward"


def test_an_invitee_cannot_read_a_chain_that_a_sibling_published_to(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    assert b.run("reconcile_team_route", TEAM)["route"] == "ready"
    assert b.outcome("push_team", TEAM) == "published"
    assert a.sync_core() == "fast_forward"
    # The invitation carries A's sender key only, and B published a link in
    # the chain Bob must read, so Bob can't decrypt it.
    with pytest.raises(InvalidSignature):
        _bob_accepts(a, minio)


def test_both_devices_completing_one_acceptance_collide(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    _bob, _proposal, acceptance = _bob_accepts(a, minio)
    _b_catches_up(a, b)

    # Alice pastes Bob's acceptance into both devices. Each endorses it.
    assert a.sync("complete_invitation_acceptance", TEAM, acceptance)["admission"] == "finalized"
    assert b.sync("complete_invitation_acceptance", TEAM, acceptance)["admission"] == "finalized"
    assert a.outcome("push_team", TEAM) == "published"
    assert b.outcome("push_team", TEAM) == "PublicationIntegrationRequiredError"
    # One member may hold one endorsement per proposal, so B can't take A's.
    with pytest.raises(SiblingMergeRefused) as refused:
        b.sync_core()
    assert refused.value.code == "constraint"
    assert "endorsement" in refused.value.detail


def test_one_device_revokes_while_its_sibling_finalizes(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    _bob, proposal, acceptance = _bob_accepts(a, minio)
    _b_catches_up(a, b)

    assert a.sync("complete_invitation_acceptance", TEAM, acceptance)["admission"] == "finalized"
    b.sync("revoke_invitation", TEAM, proposal)
    assert [i["status"] for i in b.sync("list_invitations", TEAM)] == ["invalidated"]
    assert a.outcome("push_team", TEAM) == "published"
    assert b.outcome("push_team", TEAM) == "PublicationIntegrationRequiredError"
    # The merge holds both rows; the status calculation ranks finalization first.
    assert b.sync_core() == "merged"
    assert [i["status"] for i in b.sync("list_invitations", TEAM)] == ["finalized"]


def test_a_sibling_history_with_another_members_commit_is_refused(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob, _proposal, acceptance = _bob_accepts(a, minio)
    assert a.sync("complete_invitation_acceptance", TEAM, acceptance)["admission"] == "finalized"
    _b_catches_up(a, b)

    # B publishes a change committed under Bob's team device key: an unsigned
    # setting that would otherwise be adopted as Alice's decision.
    provisioning.set_team_admission_policy(b.root, b.participant_hex, TEAM, proposal_expiry_seconds=60)
    sync = _core_db(b).parent
    bobs_repo = core_signed_repo(a.root, bob.participant_hex, TEAM, Repo(sync / ".git", sync))
    bobs_repo.stage(["core.db"])
    bobs_repo.commit("Change expiry, signed by Bob")
    assert b.outcome("push_team", TEAM) == "published"

    # The Hub accepts the publication (B's device published it), and the
    # fetch-time verifier accepts the history (Bob is a trusted team device).
    # Only the member check refuses it.
    head = a.fetch_own_core()
    assert head == b.main().head()
    with pytest.raises(SiblingMergeRefused) as refused:
        merge_sibling_head(a.root, a.participant_hex, TEAM, head)
    assert refused.value.code == "not_this_members_device"


# ---- Inviting from a snapshot (invitation_snapshot.py) ----

def _peer_sender_devices(device):
    """The devices whose sender keys this device holds for TEAM."""
    team_id, _ = provisioning._team_row(device.root, device.participant_hex, TEAM)
    db = provisioning.device_local_db_path(device.root, device.participant_hex)
    return {r.sender_device_key_id for r in load_all_peer_sender_keys(db, team_id)}


def _device_key_id(device):
    _private, public = provisioning.get_current_team_device_key(device.root, device.participant_hex, TEAM)
    return provisioning.key_id_from_public(public)


def _deliver_sender_keys(device):
    """What a device's Hub watcher does: leave its sender key for each teammate device that lacks it.

    As in the Hub (server.py), each upload is recorded, so a later pass sends
    only what is new: a new sender chain, a new device, or a new signed prekey.
    Returns how many were sent.
    """
    result = provisioning.reconcile_runtime_state(device.root, device.participant_hex, TEAM)
    artifacts = result["redistribution_artifacts"]

    async def upload():
        async with device.manager._hub_http() as http:
            session = await device.manager._hub_session(http, TEAM)
        for artifact in artifacts:
            ok, _etag, msg = device.backend.upload_runtime_artifact(
                session.token, artifact["artifact_path"], artifact["distribution_payload"].encode())
            assert ok, msg
            provisioning.mark_redistribution_delivery(
                device.root, device.participant_hex,
                team_id=bytes.fromhex(result["team_id_hex"]),
                sender_device_key_id=bytes.fromhex(artifact["sender_device_key_id_hex"]),
                sender_chain_id=bytes.fromhex(artifact["sender_chain_id_hex"]),
                target_device_key_id=bytes.fromhex(artifact["target_device_key_id_hex"]),
                target_signed_prekey_id=bytes.fromhex(artifact["target_signed_prekey_id_hex"]),
            )

    app.state.backend = device.backend
    anyio.run(upload)
    return len(artifacts)


def test_an_invitee_joins_from_a_snapshot_after_a_sibling_published(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    assert b.run("reconcile_team_route", TEAM)["route"] == "ready"
    assert b.outcome("push_team", TEAM) == "published"
    assert a.sync_core() == "fast_forward"

    # The chain now holds a link only B's sender key opens. Bob reads none of it.
    bob, _proposal, acceptance = _bob_accepts(a, minio, snapshot=True)
    # Bob's main is the snapshot plus his own route announcement.
    assert bob.main().is_ancestor(a.main().head(), bob.main().head())
    held = _peer_sender_devices(bob)
    assert _device_key_id(a) in held and _device_key_id(b) not in held
    assert a.sync("complete_invitation_acceptance", TEAM, acceptance)["admission"] == "finalized"
    assert a.outcome("push_team", TEAM) == "published"



def test_a_snapshot_that_does_not_match_its_digest_is_refused(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, _b = _two_devices(playground_dir, minio)
    bob_hex = provisioning.create_new_participant(a.root, "Bob")
    bob = Device(a.root, bob_hex, backend=a.backend)
    token = a.sync("create_invitation", TEAM, "Bob")
    assert a.outcome("push_team", TEAM) == "published"
    token = json.loads(base64.b64decode(_on(a, publish_snapshot, a.manager, TEAM, token)))
    token["bootstrap_snapshot"]["sha256"] = "0" * 64
    with pytest.raises(SnapshotRefused):
        _on(bob, accept_from_snapshot, bob.manager, base64.b64encode(json.dumps(token).encode()).decode())


@pytest.fixture
def incremental_publications(monkeypatch):
    """Recreate the original experiment's inputs so the recovery paths still run.

    The old publisher always extended the chain. It first recorded a recipient's
    starting position when preparing delivery, which could be after an upload.
    """
    monkeypatch.setattr(TeamManager, "_changed_readers_marker", lambda self, team: None)
    monkeypatch.setattr("small_sea_hub.backend.save_distribution_starts", lambda *args: None)


def _admit_without_prekey(a, acceptance):
    """Reproduce late delivery. Bob normally includes his prekey with his acceptance now."""
    courier = provisioning._untokenize(acceptance)
    token = provisioning.build_acceptance_courier_token(courier["admission_acceptance"], courier["route"])
    completion = a.sync("complete_invitation_acceptance", TEAM, token)
    assert completion["prekey_delivery"] == "missing"
    return completion


def _admit_bob_from_snapshot(a, b, minio):
    """B publishes, A takes it, and Bob joins from A's snapshot and imports his admission."""
    assert b.run("reconcile_team_route", TEAM)["route"] == "ready"
    assert b.outcome("push_team", TEAM) == "published"
    assert a.sync_core() == "fast_forward"
    bob, _proposal, acceptance = _bob_accepts(a, minio, snapshot=True)
    completion = _admit_without_prekey(a, acceptance)
    assert completion["admission"] == "finalized"
    assert a.outcome("push_team", TEAM) == "published"
    assert bob.sync("import_admission_package", TEAM, completion["admission_package"])
    return bob


def _teammate_hex(device):
    return provisioning._team_row(device.root, device.participant_hex, TEAM)[1].hex()


def _b_learns_bobs_prekeys(b, bob):
    """Bob leaves his sender key and publishes; B fetches Bob's Core and takes his prekey bundle."""
    assert _deliver_sender_keys(bob) == 2  # one each for A and B
    assert bob.outcome("push_team", TEAM) == "published"
    b.run("fetch_teammate_core", TEAM, _teammate_hex(bob))
    assert [r["outcome"] for r in b.sync("integrate_core_sources", TEAM)] == ["integrated"]


@pytest.mark.parametrize("delivery", ["before_upload", "after_upload"])
def test_a_teammate_reads_a_siblings_publication_once_the_sibling_has_his_prekeys(
        playground_dir, minio_server_gen, delivery):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _admit_bob_from_snapshot(a, b, minio)
    assert b.sync_core() == "fast_forward"
    if delivery == "before_upload":
        _b_learns_bobs_prekeys(b, bob)
        assert _deliver_sender_keys(b) >= 1

    b.sync("create_invitation", TEAM, "Carol")
    assert b.outcome("push_team", TEAM) == "published"
    uploaded = b.main().head()
    if delivery == "after_upload":
        assert bob.outcome("fetch_teammate_core", TEAM, _teammate_hex(a)) == "PeerSenderKeyUnavailableError"
        _b_learns_bobs_prekeys(b, bob)
        assert _deliver_sender_keys(b) >= 1

    # Bob's fetch finds B's link, asks for B's distribution, and reads on.
    assert bob.run("fetch_teammate_core", TEAM, _teammate_hex(a)).observed_head_sha == uploaded
    assert _device_key_id(b) in _peer_sender_devices(bob)


@pytest.mark.usefixtures("incremental_publications")
def test_a_teammate_cannot_read_what_a_sibling_published_before_it_had_his_prekeys(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _admit_bob_from_snapshot(a, b, minio)
    # B takes in Bob's admission and publishes before Bob has published anything.
    assert b.sync_core() == "fast_forward"
    b.sync("create_invitation", TEAM, "Carol")
    assert b.outcome("push_team", TEAM) == "published"
    assert bob.outcome("fetch_teammate_core", TEAM, _teammate_hex(a)) == "PeerSenderKeyUnavailableError"

    # B gets Bob's prekey bundle only now, so the key it gives him starts after Carol's link.
    _b_learns_bobs_prekeys(b, bob)
    assert _deliver_sender_keys(b) >= 1
    with pytest.raises(CorePublicationPendingError, match="No skipped key"):
        bob.run("fetch_teammate_core", TEAM, _teammate_hex(a))
    # Publishing again doesn't help: the walk back still passes Carol's link.
    b.sync("create_invitation", TEAM, "Dana")
    assert b.outcome("push_team", TEAM) == "published"
    with pytest.raises(CorePublicationPendingError, match="No skipped key"):
        bob.run("fetch_teammate_core", TEAM, _teammate_hex(a))



def _sibling_publishes_while_bob_is_invited(a, b, minio):
    """B publishes between Bob's invitation and his admission; afterwards everyone trades keys.

    With incremental publications Bob's first fetch passes through B's old
    link. Today's Manager publishes a full copy when Alice admits Bob.
    """
    assert b.run("reconcile_team_route", TEAM)["route"] == "ready"
    assert b.outcome("push_team", TEAM) == "published"
    assert a.sync_core() == "fast_forward"
    bob, _proposal, acceptance = _bob_accepts(a, minio, snapshot=True)
    # The invitation is outstanding; B catches up with A and publishes.
    assert b.sync_core() == "fast_forward"
    b.sync("create_invitation", TEAM, "Carol")
    assert b.outcome("push_team", TEAM) == "published"
    # A catches up with B and admits Bob.
    assert a.sync_core() == "fast_forward"
    completion = _admit_without_prekey(a, acceptance)
    assert completion["admission"] == "finalized"
    assert a.outcome("push_team", TEAM) == "published"
    assert bob.sync("import_admission_package", TEAM, completion["admission_package"])
    # B learns of the admission and Bob's prekeys, and gives Bob its key.
    assert b.sync_core() == "fast_forward"
    _b_learns_bobs_prekeys(b, bob)
    assert _deliver_sender_keys(b) == 2  # one each for A and Bob
    return bob


def test_admission_republishes_history_after_a_sibling_published_during_the_invitation(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _sibling_publishes_while_bob_is_invited(a, b, minio)
    assert bob.run("fetch_teammate_core", TEAM, _teammate_hex(a)).current_head_sha == a.main().head()


@pytest.mark.usefixtures("incremental_publications")
def test_a_sibling_publication_between_invitation_and_admission_stays_unreadable(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _sibling_publishes_while_bob_is_invited(a, b, minio)
    # B published nothing after learning of Bob, yet Carol's link is behind his key.
    with pytest.raises(CorePublicationPendingError, match="No skipped key"):
        bob.run("fetch_teammate_core", TEAM, _teammate_hex(a))


@pytest.mark.usefixtures("incremental_publications")
def test_a_resume_snapshot_from_the_sibling_lets_the_teammate_read_on(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _sibling_publishes_while_bob_is_invited(a, b, minio)
    alice = _teammate_hex(a)
    bob_main = bob.main().head()

    # Bob's ordinary fetch fails on Carol's link; on the way it picks up B's
    # current key, through the hint in an earlier failure on B's link.
    with pytest.raises(CorePublicationPendingError, match="No skipped key"):
        bob.run("fetch_teammate_core", TEAM, alice)
    assert _device_key_id(b) in _peer_sender_devices(bob)

    # Only B and Bob act here. (Bob runs on A's installation and Hub, a
    # shortcut of this experiment; A's Manager does nothing.)
    head = b.fetch_own_core()
    _resume(b, bob, alice, head)
    # The snapshot only imported commits; the ordinary fetch pins the head.
    fetched = bob.run("fetch_teammate_core", TEAM, alice)
    assert (fetched.observed_head_sha, fetched.current_head_sha) == (head, head)
    assert bob.main().head() == bob_main

    # Ordinary fetches carry on from there, whichever of Alice's devices publishes.
    b.sync("create_invitation", TEAM, "Dana")
    assert b.outcome("push_team", TEAM) == "published"
    assert bob.run("fetch_teammate_core", TEAM, alice).observed_head_sha == b.main().head()
    assert a.sync_core() == "fast_forward"
    a.sync("create_invitation", TEAM, "Erin")
    assert a.outcome("push_team", TEAM) == "published"
    assert bob.run("fetch_teammate_core", TEAM, alice).observed_head_sha == a.main().head()

    # Integration runs. Alice has only added invitations since admitting Bob,
    # and teammate integration doesn't copy those, so Bob's main stays put.
    assert [r["outcome"] for r in bob.sync("integrate_core_sources", TEAM)] == ["no_change"]
    assert bob.main().head() == bob_main


def _resume(publisher, reader, member_hex, head):
    """The reader offers what it holds; the publisher bundles up to head; the reader imports it."""
    offered = offered_commits(reader.manager, TEAM, member_hex)
    _on(publisher, publish_resume_snapshot, publisher.manager, TEAM, head, offered, _device_key_id(reader))
    assert _on(reader, resume_from_snapshot, reader.manager, TEAM, member_hex, _device_key_id(reader)) == head


@pytest.mark.usefixtures("incremental_publications")
def test_a_resume_snapshot_cannot_make_an_unpublished_head_the_members_latest(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _sibling_publishes_while_bob_is_invited(a, b, minio)
    alice = _teammate_hex(a)
    with pytest.raises(CorePublicationPendingError, match="No skipped key"):
        bob.run("fetch_teammate_core", TEAM, alice)

    # B commits an invitation it never publishes, and puts it in the snapshot.
    published = b.fetch_own_core()
    b.sync("create_invitation", TEAM, "Zed")
    sync = _core_db(b).parent
    b_repo = core_signed_repo(b.root, b.participant_hex, TEAM, Repo(sync / ".git", sync))
    b_repo.stage(["core.db"])
    b_repo.commit("Invite Zed, unpublished")
    unpublished = b.main().head()
    assert unpublished != published
    _resume(b, bob, alice, unpublished)

    # Bob holds the commit, but Alice's latest is what her berth publishes.
    fetched = bob.run("fetch_teammate_core", TEAM, alice)
    assert (fetched.observed_head_sha, fetched.current_head_sha) == (published, published)
    assert bob.main().resolve_ref(core_peer_latest_ref(alice)) == published


def _b_and_bob_cannot_trade_keys(a, b, minio):
    """B publishes nothing before Bob's invitation; afterwards neither can give the other a key."""
    # B's prekey bundle is not in A's Core yet, so it isn't in Bob's snapshot either.
    bob, _proposal, acceptance = _bob_accepts(a, minio, snapshot=True)
    assert b.sync_core() == "merged"
    assert b.run("reconcile_team_route", TEAM)["route"] == "ready"
    b.sync("create_invitation", TEAM, "Carol")
    assert b.outcome("push_team", TEAM) == "published"
    assert a.sync_core() == "fast_forward"
    completion = _admit_without_prekey(a, acceptance)
    assert a.outcome("push_team", TEAM) == "published"
    assert bob.sync("import_admission_package", TEAM, completion["admission_package"])
    assert b.sync_core() == "fast_forward"

    # Bob knows B's device but has no prekey bundle for it, so his key goes to A only.
    assert _deliver_sender_keys(bob) == 1
    assert bob.outcome("push_team", TEAM) == "published"
    # So B can't read Bob's Core, never learns his prekeys, and gives its key to A only.
    assert b.outcome("fetch_teammate_core", TEAM, _teammate_hex(bob)) == "PeerSenderKeyUnavailableError"
    assert _deliver_sender_keys(b) == 1
    return bob


@pytest.mark.usefixtures("incremental_publications")
def test_a_sibling_that_never_published_before_the_invitation_cannot_trade_keys_with_the_invitee(
        playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _b_and_bob_cannot_trade_keys(a, b, minio)
    assert _device_key_id(b) not in _peer_sender_devices(bob)
    assert bob.outcome("fetch_teammate_core", TEAM, _teammate_hex(a)) == "PeerSenderKeyUnavailableError"


@pytest.mark.usefixtures("incremental_publications")
def test_after_a_starts_it_b_and_bob_recover_each_others_chains(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _b_and_bob_cannot_trade_keys(a, b, minio)
    alice, bob_hex = _teammate_hex(a), _teammate_hex(bob)

    # A leaves Bob a snapshot of Alice's chain, which Bob can open with A's key.
    _resume(a, bob, alice, a.fetch_own_core())
    bob.run("fetch_teammate_core", TEAM, alice)
    assert [r["outcome"] for r in bob.sync("integrate_core_sources", TEAM)] == ["integrated"]
    # Alice's Core gave Bob B's prekey bundle, so now his key reaches B too.
    assert _deliver_sender_keys(bob) == 1  # B; A already has it

    # B still can't read Bob's chain: Bob published before B had his key.
    with pytest.raises(CorePublicationPendingError, match="No skipped key"):
        b.run("fetch_teammate_core", TEAM, bob_hex)
    # Bob leaves B a snapshot of his own chain; A takes no part from here.
    bob_head = bob.main().head()
    assert bob.outcome("push_team", TEAM) in ("published", "already_present")
    _resume(bob, b, bob_hex, bob.main().head())
    b.run("fetch_teammate_core", TEAM, bob_hex)
    assert [r["outcome"] for r in b.sync("integrate_core_sources", TEAM)] == ["integrated"]
    assert _deliver_sender_keys(b) == 1  # Bob; A already has it

    # Ordinary publications now go both ways.
    b.sync("create_invitation", TEAM, "Dana")
    assert b.outcome("push_team", TEAM) == "published"
    assert bob.run("fetch_teammate_core", TEAM, alice).observed_head_sha == b.main().head()
    bob.sync("create_invitation", TEAM, "Erin")
    assert bob.outcome("push_team", TEAM) == "published"
    assert b.run("fetch_teammate_core", TEAM, bob_hex).observed_head_sha == bob.main().head()
    assert bob.main().is_ancestor(bob_head, bob.main().head())



def _publish_prekeys(device, **kwargs):
    app.state.backend = device.backend
    return prekey_artifacts.publish_own_prekeys(device.manager, device.backend, TEAM, **kwargs)


def test_a_late_write_of_an_older_prekey_bundle_does_not_replace_a_newer_one(playground_dir, minio_server_gen):
    a, b = _two_devices(playground_dir, minio_server_gen())
    app.state.backend = b.backend
    # A slow writer reads the path, holding generation 1, and stalls.
    stalled = prekey_artifacts.observe_own_prekeys(b.manager, b.backend, TEAM)
    generation_1 = prekey_artifacts._own(b.manager, TEAM)[3]
    # Meanwhile B rotates and leaves generation 2.
    provisioning._publish_local_device_prekey_bundle(b.root, b.participant_hex, TEAM, refresh=True)
    assert _publish_prekeys(b) == "written"
    # The stalled write loses its condition; a fresh attempt sees the newer generation.
    assert _publish_prekeys(b, bundle_json=generation_1, observed=stalled) == "lost"
    assert _publish_prekeys(b, bundle_json=generation_1) == "kept"
    app.state.backend = b.backend
    assert prekey_artifacts.observe_own_prekeys(b.manager, b.backend, TEAM)[0] == 2


def _take_prekeys(reader, member, device):
    app.state.backend = reader.backend
    return prekey_artifacts.take_teammate_prekeys(
        reader.manager, reader.backend, TEAM, _teammate_hex(member), _device_key_id(device))


@pytest.mark.usefixtures("incremental_publications")
def test_with_prekeys_outside_core_b_and_bob_recover_without_a(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _b_and_bob_cannot_trade_keys(a, b, minio)
    alice, bob_hex = _teammate_hex(a), _teammate_hex(bob)
    # From here A does nothing. (Bob still runs on A's installation and Hub.)

    # Each leaves its signed prekey bundle in its member's berth; each takes the other's.
    _publish_prekeys(b)
    _publish_prekeys(bob)
    assert _take_prekeys(bob, a, b)
    assert _take_prekeys(b, bob, bob)
    assert _deliver_sender_keys(bob) == 1  # B; A already has it
    assert _deliver_sender_keys(b) == 1  # Bob; A already has it

    # Each now holds the other's current key, but not for what was published before.
    with pytest.raises(CorePublicationPendingError, match="No skipped key"):
        bob.run("fetch_teammate_core", TEAM, alice)
    with pytest.raises(CorePublicationPendingError, match="No skipped key"):
        b.run("fetch_teammate_core", TEAM, bob_hex)

    # Resume snapshots repair both, each based on a commit both devices hold.
    alice_head = b.fetch_own_core()
    _resume(b, bob, alice, alice_head)
    assert bob.run("fetch_teammate_core", TEAM, alice).current_head_sha == alice_head
    assert [r["outcome"] for r in bob.sync("integrate_core_sources", TEAM)] == ["integrated"]
    # B's ordinary fetch must read Bob's latest link to learn his head, and the
    # one Bob published before B had his key is unreadable. Bob publishes what
    # he just took in, so his latest link uses the key B now holds.
    assert bob.outcome("push_team", TEAM) == "published"
    bob_head = bob.main().head()
    _resume(bob, b, bob_hex, bob_head)
    assert b.run("fetch_teammate_core", TEAM, bob_hex).current_head_sha == bob_head
    # B took Bob's prekey bundle from his artifact already; integration finds
    # nothing else of the kinds it copies.
    assert [r["outcome"] for r in b.sync("integrate_core_sources", TEAM)] == ["no_change"]

    # Ordinary publications now go both ways.
    b.sync("create_invitation", TEAM, "Dana")
    assert b.outcome("push_team", TEAM) == "published"
    assert bob.run("fetch_teammate_core", TEAM, alice).observed_head_sha == b.main().head()
    bob.sync("create_invitation", TEAM, "Erin")
    assert bob.outcome("push_team", TEAM) == "published"
    assert b.run("fetch_teammate_core", TEAM, bob_hex).observed_head_sha == bob.main().head()


def test_a_prekey_bundle_under_another_devices_name_or_malformed_is_refused(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _b_and_bob_cannot_trade_keys(a, b, minio)
    # B leaves its own bundle where A's should be.
    _publish_prekeys(b)
    token = prekey_artifacts._session_token(b.manager, TEAM)
    ok, data, _etag = b.backend.download_runtime_artifact_from_cloud(token, prekey_artifacts._path(_device_key_id(b)))
    assert ok
    assert b.backend.upload_runtime_artifact(token, prekey_artifacts._path(_device_key_id(a)), data)[0]
    assert not _take_prekeys(bob, a, a)

    # Bytes that aren't a bundle at all are refused the same way.
    for junk in (b"\xff\xfe not utf-8", b"not json", b"[]"):
        assert b.backend.upload_runtime_artifact(token, prekey_artifacts._path(_device_key_id(a)), junk)[0]
        assert not _take_prekeys(bob, a, a)



# ---- Refreshing a publication without a new commit (refresh_publication.py) ----

@pytest.mark.usefixtures("incremental_publications")
def test_an_idle_publisher_refreshes_its_head_so_a_resumed_reader_can_read_it(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _b_and_bob_cannot_trade_keys(a, b, minio)
    bob_hex = _teammate_hex(bob)
    _publish_prekeys(b)
    _publish_prekeys(bob)
    assert _take_prekeys(bob, a, b)
    assert _take_prekeys(b, bob, bob)
    assert _deliver_sender_keys(bob) == 1  # B; A already has it

    # B's fetch fails on Bob's earlier publication, and picks up Bob's key on the way.
    with pytest.raises(CorePublicationPendingError, match="No skipped key"):
        b.run("fetch_teammate_core", TEAM, bob_hex)
    # B resumes from a snapshot of Bob's published head; Bob publishes nothing new.
    bob_head = bob.fetch_own_core()
    _resume(bob, b, bob_hex, bob_head)
    with pytest.raises(CorePublicationPendingError, match="latest-link.yaml"):
        b.run("fetch_teammate_core", TEAM, bob_hex)

    # Re-uploading the latest link alone isn't enough: Cod Sync still reads its bundle.
    _on(bob, rewrite_latest_link_only, bob.manager, TEAM, _on(bob, observe_latest, bob.manager, TEAM))
    with pytest.raises(CorePublicationPendingError, match=r"B-\w+\.bundle"):
        b.run("fetch_teammate_core", TEAM, bob_hex)

    # A refresh writes a new bundle and link for the same head; no commit is made.
    observed = _on(bob, observe_latest, bob.manager, TEAM)
    assert observed.link.head == bob_head
    assert _on(bob, refresh_latest, bob.manager, TEAM, observed) == "refreshed"
    assert bob.fetch_own_core() == bob_head
    assert b.run("fetch_teammate_core", TEAM, bob_hex).current_head_sha == bob_head

    # Bob's next ordinary publication reads as usual.
    bob.sync("create_invitation", TEAM, "Erin")
    assert bob.outcome("push_team", TEAM) == "published"
    assert b.run("fetch_teammate_core", TEAM, bob_hex).observed_head_sha == bob.main().head()


def test_a_refresh_under_one_devices_key_strands_a_reader_who_lacks_it(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _b_and_bob_cannot_trade_keys(a, b, minio)
    alice = _teammate_hex(a)
    # A's snapshot gets Bob reading Alice's head, under A's key.
    head = a.fetch_own_core()
    _resume(a, bob, alice, head)
    assert bob.run("fetch_teammate_core", TEAM, alice).current_head_sha == head
    assert _device_key_id(b) not in _peer_sender_devices(bob)

    # B refreshes that same head, for some other reader, under B's key.
    assert _on(b, refresh_latest, b.manager, TEAM, _on(b, observe_latest, b.manager, TEAM)) == "refreshed"
    assert bob.outcome("fetch_teammate_core", TEAM, alice) == "PeerSenderKeyUnavailableError"


def _both_publishing(playground_dir, minio_server_gen):
    a, b = _two_devices(playground_dir, minio_server_gen())
    assert b.run("reconcile_team_route", TEAM)["route"] == "ready"
    assert b.outcome("push_team", TEAM) == "published"
    assert a.sync_core() == "fast_forward"
    return a, b


def test_a_refresh_that_a_real_publication_overtakes_stops(playground_dir, minio_server_gen):
    a, b = _both_publishing(playground_dir, minio_server_gen)
    observed = _on(b, observe_latest, b.manager, TEAM)
    a.sync("create_invitation", TEAM, "Bob")
    assert a.outcome("push_team", TEAM) == "published"
    assert _on(b, refresh_latest, b.manager, TEAM, observed) == "lost"
    assert _on(b, observe_latest, b.manager, TEAM).link.head == a.main().head()


def test_two_refreshes_of_one_head_leave_one_link_for_it(playground_dir, minio_server_gen):
    a, b = _both_publishing(playground_dir, minio_server_gen)
    seen_by_a = _on(a, observe_latest, a.manager, TEAM)
    seen_by_b = _on(b, observe_latest, b.manager, TEAM)
    assert _on(b, refresh_latest, b.manager, TEAM, seen_by_b) == "refreshed"
    assert _on(a, refresh_latest, a.manager, TEAM, seen_by_a) == "lost"
    latest = _on(a, observe_latest, a.manager, TEAM).link
    assert latest.head == seen_by_a.link.head
    assert latest.link_id != seen_by_a.link.link_id
    assert a.outcome("push_team", TEAM) == "already_present"


class _RefreshBeforeHeadWrite:
    """A's store, except that B refreshes the berth just before A's head write."""

    def __init__(self, inner, a, b):
        self._inner, self._a, self._b = inner, a, b
        self.refresh = None

    def __getattr__(self, name):
        return getattr(self._inner, name)

    async def put_latest_link(self, data, expected_etag, link_uid=None):
        app.state.backend = self._b.backend
        observed = await observe_latest(self._b.manager, TEAM)
        self.refresh = await refresh_latest(self._b.manager, TEAM, observed)
        app.state.backend = self._a.backend
        return await self._inner.put_latest_link(data, expected_etag, link_uid=link_uid)


def test_a_publication_that_a_refresh_overtakes_is_retried_not_lost(playground_dir, minio_server_gen):
    a, b = _both_publishing(playground_dir, minio_server_gen)
    a.sync("create_invitation", TEAM, "Bob")
    sync = _core_db(a).parent
    a_repo = core_signed_repo(a.root, a.participant_hex, TEAM, Repo(sync / ".git", sync))
    a_repo.stage(["core.db"])
    a_repo.commit("Invite Bob")

    async def publish():
        repo_dir = a.manager._team_repo_dir(TEAM)
        verifier = core_history_verifier(a.root, a.participant_hex, TEAM)
        async with a.manager._hub_http() as http:
            session = await a.manager._hub_session(http, TEAM)
            store = _RefreshBeforeHeadWrite(AsyncSmallSeaStore(session.token, http), a, b)
            try:
                await _AsyncCodSync(_AsyncRepo(repo_dir / ".git", repo_dir), store, verifier=verifier).publish()
            except PublicationRetryableError:
                return store.refresh, "retryable"
            return store.refresh, "published"

    app.state.backend = a.backend
    assert anyio.run(publish) == ("refreshed", "retryable")
    # The refresh rolled nothing back, and A's next push goes on top of it.
    assert a.outcome("push_team", TEAM) == "published"
    assert _on(b, observe_latest, b.manager, TEAM).link.head == a.main().head()



# ---- A stale prekey bundle on first contact ----

def _stored_generation(reader, device):
    with sqlite3.connect(_core_db(reader)) as conn:
        [bundle_json] = conn.execute(
            "SELECT prekey_bundle_json FROM device_prekey_bundle WHERE device_key_id = ?",
            (_device_key_id(device),)).fetchone()
    return json.loads(bundle_json)["payload"]["generation"]


def _bob_meets_bs_old_bundle(a, b, minio):
    """B rotates its prekeys, a late write puts the old bundle back, and Bob reads that first."""
    bob = _b_and_bob_cannot_trade_keys(a, b, minio)
    _publish_prekeys(b)
    token = prekey_artifacts._session_token(b.manager, TEAM)
    path = prekey_artifacts._path(_device_key_id(b))
    ok, first, _etag = b.backend.download_runtime_artifact_from_cloud(token, path)
    assert ok
    provisioning._publish_local_device_prekey_bundle(b.root, b.participant_hex, TEAM, refresh=True)
    _publish_prekeys(b)
    assert b.backend.upload_runtime_artifact(token, path, first)[0]  # the late write
    assert _take_prekeys(bob, a, b)
    assert _stored_generation(bob, b) == 1
    return bob


def test_a_stale_prekey_bundle_still_works_while_b_keeps_the_retired_key(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _bob_meets_bs_old_bundle(a, b, minio)
    assert _deliver_sender_keys(bob) == 1  # B; A already has it
    # B's fetch of Bob's Core receives Bob's key, sent to B's retired signed prekey.
    b.outcome("fetch_teammate_core", TEAM, _teammate_hex(bob))
    assert _device_key_id(bob) in _peer_sender_devices(b)


def test_a_stale_prekey_bundle_fails_once_b_has_pruned_the_retired_key(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _bob_meets_bs_old_bundle(a, b, minio)
    # Past the grace period, B deletes the retired signed prekey on its next lookup.
    with sqlite3.connect(provisioning.device_local_db_path(b.root, b.participant_hex)) as conn:
        conn.execute("UPDATE redistribution_retired_signed_prekey SET retired_at = '2000-01-01T00:00:00+00:00'")
    assert _deliver_sender_keys(bob) == 1  # B; A already has it
    assert b.outcome("fetch_teammate_core", TEAM, _teammate_hex(bob)) == "PeerSenderKeyUnavailableError"
    assert _device_key_id(bob) not in _peer_sender_devices(b)

    # Bob recovers only once he sees the newer bundle, which the late write had hidden.
    _publish_prekeys(b)
    assert _take_prekeys(bob, a, b)
    assert _stored_generation(bob, b) == 2
    assert _deliver_sender_keys(bob) == 1  # B again, for its new signed prekey
    b.outcome("fetch_teammate_core", TEAM, _teammate_hex(bob))
    assert _device_key_id(bob) in _peer_sender_devices(b)



# ---- Message keys for one reader, instead of a snapshot or a refresh (recovery_keys.py) ----

def _sender_chain(device):
    team_id, _ = provisioning._team_row(device.root, device.participant_hex, TEAM)
    return load_team_sender_key(provisioning.device_local_db_path(device.root, device.participant_hex), team_id).chain_id


def _send_recovery_keys(publisher, reader, chain_id, iterations, request_id="01"):
    app.state.backend = publisher.backend
    return recovery_keys.publish_recovery_keys(
        publisher.manager, publisher.backend, TEAM, _device_key_id(reader), chain_id, iterations, request_id)


def _take_recovery_keys(reader, member, publisher, request_id="01"):
    app.state.backend = reader.backend
    return recovery_keys.take_recovery_keys(
        reader.manager, reader.backend, TEAM, _teammate_hex(member), _device_key_id(publisher), request_id)


def _missing_iteration(error):
    return int(re.search(r"No skipped key for iteration (\d+)", str(error)).group(1))


def _recover(reader, member, publisher, chain_id):
    """Fetch member's chain, asking publisher for each key a read lacks. Returns (fetch result, keys sent).

    The reader would take the chain ID from the envelope it failed to read;
    the Hub's error names only the iteration, so the test supplies the chain.
    """
    sent = 0
    for _ in range(10):
        try:
            return reader.run("fetch_teammate_core", TEAM, _teammate_hex(member)), sent
        except CorePublicationPendingError as error:
            request_id = uuid.uuid4().hex
            sent += _send_recovery_keys(publisher, reader, chain_id, [_missing_iteration(error)], request_id)
            assert _take_recovery_keys(reader, member, publisher, request_id) >= 1
    raise AssertionError("still missing keys after ten requests")


@pytest.mark.usefixtures("incremental_publications")
def test_recovery_keys_let_a_reader_past_a_siblings_earlier_link_without_republishing(
        playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _sibling_publishes_while_bob_is_invited(a, b, minio)
    alice = _teammate_hex(a)
    with pytest.raises(CorePublicationPendingError, match="No skipped key"):
        bob.run("fetch_teammate_core", TEAM, alice)
    latest = _on(b, observe_latest, b.manager, TEAM).link

    # Bob's ordinary fetch now reads Carol's link; no snapshot, and nothing shared changed.
    result, sent = _recover(bob, a, b, _sender_chain(b))
    assert sent >= 1
    assert result.current_head_sha == latest.head
    assert _on(b, observe_latest, b.manager, TEAM).link == latest

    b.sync("create_invitation", TEAM, "Dana")
    assert b.outcome("push_team", TEAM) == "published"
    assert bob.run("fetch_teammate_core", TEAM, alice).observed_head_sha == b.main().head()


@pytest.mark.usefixtures("incremental_publications")
def test_recovery_keys_unblock_a_reader_of_an_idle_publisher_without_a_refresh(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _b_and_bob_cannot_trade_keys(a, b, minio)
    bob_hex = _teammate_hex(bob)
    _publish_prekeys(b)
    _publish_prekeys(bob)
    assert _take_prekeys(bob, a, b)
    assert _take_prekeys(b, bob, bob)
    assert _deliver_sender_keys(bob) == 1  # B; A already has it
    with pytest.raises(CorePublicationPendingError, match="No skipped key"):
        b.run("fetch_teammate_core", TEAM, bob_hex)
    bob_latest = _on(bob, observe_latest, bob.manager, TEAM).link

    # Bob publishes nothing; he only gives B the keys for what he already published.
    result, sent = _recover(b, bob, bob, _sender_chain(bob))
    assert sent >= 1
    assert result.current_head_sha == bob_latest.head
    assert _on(bob, observe_latest, bob.manager, TEAM).link == bob_latest
    # A, who could read Bob's chain all along, still can.
    assert a.run("fetch_teammate_core", TEAM, bob_hex).observed_head_sha == bob_latest.head


@pytest.mark.usefixtures("incremental_publications")
def test_an_altered_recovery_artifact_is_refused(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _sibling_publishes_while_bob_is_invited(a, b, minio)
    with pytest.raises(CorePublicationPendingError, match="No skipped key") as failed:
        bob.run("fetch_teammate_core", TEAM, _teammate_hex(a))
    assert _send_recovery_keys(b, bob, _sender_chain(b), [_missing_iteration(failed.value)]) == 1
    # Someone who can write to the berth swaps in another device's name.
    token = recovery_keys._session_token(b.manager, TEAM)
    path = recovery_keys._path(_device_key_id(bob), _device_key_id(b), "01")
    ok, data, _etag = b.backend.download_runtime_artifact_from_cloud(token, path)
    assert ok
    altered = provisioning._untokenize(data.decode())
    altered["target_device_key_id"] = _device_key_id(a).hex()
    assert b.backend.upload_runtime_artifact(token, path, provisioning._tokenize(altered).encode())[0]
    with pytest.raises(ValueError, match="not from a device of this member"):
        _take_recovery_keys(bob, a, b)


@pytest.mark.usefixtures("incremental_publications")
def test_recovery_keys_reach_a_chain_the_device_has_rotated_away_from(playground_dir, minio_server_gen):
    """After a rotation the sender record holds only the new chain; the old chain's receiver record remains."""
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _sibling_publishes_while_bob_is_invited(a, b, minio)
    alice = _teammate_hex(a)
    with pytest.raises(CorePublicationPendingError, match="No skipped key"):
        bob.run("fetch_teammate_core", TEAM, alice)
    latest = _on(b, observe_latest, b.manager, TEAM).link
    old_chain = _sender_chain(b)

    provisioning.rotate_team_sender_key(b.root, b.participant_hex, TEAM)
    assert _sender_chain(b) != old_chain
    result, sent = _recover(bob, a, b, old_chain)
    assert sent >= 1
    assert result.current_head_sha == latest.head


@pytest.mark.usefixtures("incremental_publications")
def test_recovery_keys_are_only_those_asked_for_and_none_past_the_current_position(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _sibling_publishes_while_bob_is_invited(a, b, minio)
    with pytest.raises(CorePublicationPendingError, match="No skipped key") as failed:
        bob.run("fetch_teammate_core", TEAM, _teammate_hex(a))
    needed = _missing_iteration(failed.value)
    team_id, _ = provisioning._team_row(b.root, b.participant_hex, TEAM)
    position = load_team_sender_key(provisioning.device_local_db_path(b.root, b.participant_hex), team_id).iteration
    # One key asked for, one sent; the position B hasn't encrypted at yet is refused.
    assert _send_recovery_keys(b, bob, _sender_chain(b), [needed, position, position + 5]) == 1


@pytest.mark.usefixtures("incremental_publications")
def test_two_recovery_requests_answered_before_either_is_collected_both_arrive(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _sibling_publishes_while_bob_is_invited(a, b, minio)
    with pytest.raises(CorePublicationPendingError, match="No skipped key") as failed:
        bob.run("fetch_teammate_core", TEAM, _teammate_hex(a))
    needed = _missing_iteration(failed.value)
    team_id, _ = provisioning._team_row(b.root, b.participant_hex, TEAM)
    kept = load_team_sender_key(provisioning.device_local_db_path(b.root, b.participant_hex), team_id)
    bob_db = provisioning.device_local_db_path(bob.root, bob.participant_hex)
    held = load_peer_sender_key(bob_db, team_id, _device_key_id(b), kept.chain_id)
    # Another iteration B kept and Bob lacks, standing in for a second unreadable object.
    other = next(i for i in sorted(kept.skipped_message_keys)
                 if i != needed and i < held.iteration and i not in held.skipped_message_keys)

    assert _send_recovery_keys(b, bob, kept.chain_id, [needed], "0a") == 1
    assert _send_recovery_keys(b, bob, kept.chain_id, [other], "0b") == 1
    assert _take_recovery_keys(bob, a, b, "0a") == 1
    assert _take_recovery_keys(bob, a, b, "0b") == 1
    held = load_peer_sender_key(bob_db, team_id, _device_key_id(b), kept.chain_id)
    assert {needed, other} <= set(held.skipped_message_keys)


@pytest.mark.usefixtures("incremental_publications")
def test_a_collection_that_starts_while_another_is_saving_keeps_both_keys(
        playground_dir, minio_server_gen, monkeypatch):
    """The second collection starts once the first has merged its key, before it saves."""
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _sibling_publishes_while_bob_is_invited(a, b, minio)
    with pytest.raises(CorePublicationPendingError, match="No skipped key") as failed:
        bob.run("fetch_teammate_core", TEAM, _teammate_hex(a))
    needed = _missing_iteration(failed.value)
    team_id, _ = provisioning._team_row(b.root, b.participant_hex, TEAM)
    kept = load_team_sender_key(provisioning.device_local_db_path(b.root, b.participant_hex), team_id)
    bob_db = provisioning.device_local_db_path(bob.root, bob.participant_hex)
    held = load_peer_sender_key(bob_db, team_id, _device_key_id(b), kept.chain_id)
    other = next(i for i in sorted(kept.skipped_message_keys)
                 if i != needed and i < held.iteration and i not in held.skipped_message_keys)
    assert _send_recovery_keys(b, bob, kept.chain_id, [needed], "0a") == 1
    assert _send_recovery_keys(b, bob, kept.chain_id, [other], "0b") == 1

    second = {}
    def collect_second():
        second["added"] = _take_recovery_keys(bob, a, b, "0b")
    thread = threading.Thread(target=collect_second)
    update = recovery_keys.update_peer_sender_key
    def first_merge_waits_for_the_second(db, team_id, sender, chain, merge):
        monkeypatch.setattr(recovery_keys, "update_peer_sender_key", update)
        def merge_then_wait(record):
            merged = merge(record)
            thread.start()
            # Without a write transaction around the first collection, the
            # second finishes here; with one, it waits for the first to commit.
            thread.join(timeout=1)
            return merged
        return update(db, team_id, sender, chain, merge_then_wait)
    monkeypatch.setattr(recovery_keys, "update_peer_sender_key", first_merge_waits_for_the_second)

    assert _take_recovery_keys(bob, a, b, "0a") == 1
    thread.join(timeout=10)
    assert second == {"added": 1}
    held = load_peer_sender_key(bob_db, team_id, _device_key_id(b), kept.chain_id)
    assert {needed, other} <= set(held.skipped_message_keys)


@pytest.mark.usefixtures("incremental_publications")
def test_a_sender_that_rotates_before_the_reader_collects_strands_the_old_chain(playground_dir, minio_server_gen):
    minio = minio_server_gen()
    a, b = _two_devices(playground_dir, minio)
    bob = _sibling_publishes_while_bob_is_invited(a, b, minio)
    old_chain = _sender_chain(b)
    # Bob hasn't collected B's distribution when B rotates; the new chain's
    # distribution goes to the same path.
    provisioning.rotate_team_sender_key(b.root, b.participant_hex, TEAM)
    assert _deliver_sender_keys(b) == 2
    with pytest.raises(PeerSenderKeyUnavailableError, match=old_chain.hex()):
        bob.run("fetch_teammate_core", TEAM, _teammate_hex(a))
    # The new chain's distribution is waiting, but the fetch asked for the old one.
    team_id, _ = provisioning._team_row(bob.root, bob.participant_hex, TEAM)
    bob_db = provisioning.device_local_db_path(bob.root, bob.participant_hex)
    assert load_peer_sender_key(bob_db, team_id, _device_key_id(b), old_chain) is None
    assert load_peer_sender_key(bob_db, team_id, _device_key_id(b), _sender_chain(b)) is None
    # Message keys need a chain to add to.
    assert _send_recovery_keys(b, bob, old_chain, [0]) == 1
    with pytest.raises(ValueError, match="doesn't hold the sender's chain"):
        _take_recovery_keys(bob, a, b)
