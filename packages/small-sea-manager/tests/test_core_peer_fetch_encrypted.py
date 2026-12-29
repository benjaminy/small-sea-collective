"""Encrypted Core peer-fetch probes, one per invitation direction (#185).

Integration probes, not micro tests: the real peer path runs over S3 or
Dropbox, so LocalFolderStore cannot stand in for it. Everything here is local —
one in-process Hub and two MinIO servers — and every byte moves through Hub
endpoints.

Both participant orderings are exercised against separately configured storage
and Hub routes.
They are staged as two invitations in opposite directions, in two teams, over
one shared setup.
The first reads are invitee-reads-inviter. The invitee joins from the copy of
Core that the invitation names, which gives them none of the inviter's keys, and
collects those after the admission from what the inviter's Hub leaves for them.

What is proved: a fetch through the encrypted Core session imports the peer's
published head, parks it under that teammate's ref, and leaves local `main`
alone. What is not proved, here or anywhere in #185: that the head was authored
by that teammate, or that it may be integrated.
"""

import base64
import json
import pathlib
import sqlite3

import anyio
import boto3
import pytest
import small_sea_hub.backend as SmallSea
import small_sea_manager.provisioning as Provisioning
from botocore.config import Config as BotoConfig
from cod_sync.repo import Repo
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cuttlefish import envelope, group
from fastapi.testclient import TestClient
from small_sea_hub.server import _register_session_peers, _watcher_pass
from small_sea_hub.server import app as hub_app
from small_sea_manager import invitation_snapshot
from small_sea_manager.manager import (
    InvitationNotUploadedError,
    PeerSenderKeyUnavailableError,
    TeamManager,
    core_peer_latest_ref,
)
from test_support import accept_and_export, acceptance_record_from_courier

_ALICE_TEAM = "ProjectX"
_BOB_TEAM = "ProjectY"
_MAIN = "refs/heads/main"


def _s3(minio):
    return boto3.client(
        "s3",
        endpoint_url=minio["endpoint"],
        aws_access_key_id=minio["access_key"],
        aws_secret_access_key=minio["secret_key"],
        config=BotoConfig(signature_version="s3v4"),
        region_name="us-east-1",
    )


def _make_bucket_public(minio, bucket_name):
    _s3(minio).put_bucket_policy(
        Bucket=bucket_name,
        Policy=json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Principal": "*",
                        "Action": ["s3:GetObject"],
                        "Resource": [f"arn:aws:s3:::{bucket_name}/*"],
                    }
                ],
            }
        ),
    )


def _team_repo(root, participant_hex, team_name):
    sync = root / "Participants" / participant_hex / team_name / "Sync"
    return Repo(sync / ".git", sync)


def _core_berth_id_hex(root, participant_hex, team_name):
    db = root / "Participants" / participant_hex / team_name / "Sync" / "core.db"
    with sqlite3.connect(str(db)) as conn:
        row = conn.execute(
            "SELECT b.id FROM team_app_berth b JOIN app a ON a.id = b.app_id "
            "WHERE a.name = 'SmallSeaCollectiveCore'"
        ).fetchone()
    return row[0].hex()


def _invite(root, inviter, inviter_hex, invitee, team_name, inviter_minio):
    """Run one whole invitation and return (inviter_teammate_id, admission_package_token).

    Publication is encrypted throughout. No Hub watcher runs here, so the
    invitee has none of the inviter's keys yet.
    """
    team = Provisioning.create_team(root, inviter_hex, team_name)
    allocation = Provisioning.get_berth_cloud_allocation_for_berth(
        root, inviter_hex, team["berth_id_hex"]
    )
    inviter.publish_teammate_berth_storage_announcement(
        team_name, bytes.fromhex(team["berth_id_hex"]), allocation
    )
    anyio.run(inviter.push_team, team_name)
    _make_bucket_public(inviter_minio, allocation["location"])

    token = Provisioning.create_invitation(
        root, inviter_hex, team_name,
        {"protocol": "s3", "url": inviter_minio["endpoint"]},
        invitee_label="invitee",
    )
    anyio.run(inviter.push_team, team_name)

    acceptance_b64 = accept_and_export(invitee, token)
    report = inviter.complete_invitation_acceptance(team_name, acceptance_b64)
    anyio.run(inviter.push_team, team_name)
    return team["teammate_id_hex"], report["admission_package"]


@pytest.fixture(scope="module")
def minios(minio_server_gen):
    return minio_server_gen(), minio_server_gen()


@pytest.fixture()
def teams(playground_dir, minios):
    """Alice and Bob, each the inviter of one team and the invitee of the other.

    Shared by both probes: they read different chains and assert on different
    refs, so neither depends on the other having run.
    """
    alice_minio, bob_minio = minios
    root = pathlib.Path(playground_dir)

    backend = SmallSea.SmallSeaBackend(root_dir=str(root), auto_approve_sessions=True)
    hub_app.state.backend = backend
    http = TestClient(hub_app)

    alice_hex = Provisioning.create_new_participant(root, "Alice")
    bob_hex = Provisioning.create_new_participant(root, "Bob")

    Provisioning.add_cloud_storage(
        root, alice_hex, protocol="s3", url=alice_minio["endpoint"],
        access_key=alice_minio["access_key"], secret_key=alice_minio["secret_key"],
    )
    Provisioning.add_cloud_storage(
        root, bob_hex, protocol="s3", url=bob_minio["endpoint"],
        access_key=bob_minio["access_key"], secret_key=bob_minio["secret_key"],
    )

    alice = TeamManager(root, alice_hex, _http_client=http)
    bob = TeamManager(root, bob_hex, _http_client=http)

    alice_teammate_id, alice_package = _invite(root, alice, alice_hex, bob, _ALICE_TEAM, alice_minio)
    bob_teammate_id, _ = _invite(root, bob, bob_hex, alice, _BOB_TEAM, bob_minio)

    return dict(
        root=root,
        alice=alice, alice_hex=alice_hex, alice_teammate_id=alice_teammate_id,
        alice_package=alice_package,
        bob=bob, bob_hex=bob_hex, bob_teammate_id=bob_teammate_id,
    )


def _hub_pass(*watching, team_name):
    """Run one pass of the Hub's watcher for these people's sessions in one team."""
    backend = hub_app.state.backend
    hub_app.state.watched_sessions = {}
    hub_app.state.watched_peers = {}
    hub_app.state.peer_counts = {}
    hub_app.state.peer_signal_events = {}
    hub_app.state.ntfy_listener_berths = set()
    hub_app.state.logger = backend.logger
    for nickname in watching:
        token = backend.open_session(
            nickname, "SmallSeaCollectiveCore", team_name, "Smoke Tests", mode="encrypted")
        _register_session_peers(token.hex())
    anyio.run(_watcher_pass, hub_app)


def _publish_something_new(teams, writer, team_name):
    manager = teams[writer]
    repo = manager._signing_team_repo(team_name)
    (repo.work_tree / "note.txt").write_text("Something new.\n")
    repo.stage(["note.txt"])
    head = repo.commit("Something new")
    anyio.run(manager.push_team, team_name)
    return head


def _probe(teams, *, team_name, reader, writer, teammate_id):
    """Fetch the inviter's Core chain as the invitee, and check what landed."""
    reader_manager = teams[reader]
    published_head = _team_repo(teams["root"], teams[f"{writer}_hex"], team_name).resolve_ref(_MAIN)
    repo = _team_repo(teams["root"], teams[f"{reader}_hex"], team_name)
    main_before = repo.resolve_ref(_MAIN)

    # The invitation gave the reader a copy of Core and no keys.
    with pytest.raises(PeerSenderKeyUnavailableError):
        anyio.run(reader_manager.fetch_teammate_core, team_name, teammate_id)
    # The writer's Hub knows the reader's prekey from the acceptance, and leaves
    # a delivery. The reader's Manager collects it when its read fails.
    _hub_pass(writer.capitalize(), team_name=team_name)

    result = anyio.run(reader_manager.fetch_teammate_core, team_name, teammate_id)

    assert result.disposition == "created"
    assert result.observed_head_sha == published_head
    assert result.current_head_sha == published_head
    assert result.observation_ref_name is None
    latest_ref = core_peer_latest_ref(teammate_id)
    assert repo.resolve_ref(latest_ref) == published_head
    assert repo.has_commit(published_head)
    # Fetch and park only: the local checkout is untouched.
    assert repo.resolve_ref(_MAIN) == main_before

    parked = [
        head
        for head in reader_manager.list_core_source_heads(team_name)
        if head.ref_name == latest_ref
    ]
    assert len(parked) == 1
    assert parked[0].source_kind == "teammate"
    assert parked[0].teammate_id == teammate_id
    assert parked[0].is_maximal
    assert parked[0].head_sha == published_head

    newer = _publish_something_new(teams, writer, team_name)
    result = anyio.run(reader_manager.fetch_teammate_core, team_name, teammate_id)
    assert result.current_head_sha == newer


def test_the_invitee_fetches_the_inviters_core_chain(teams):
    _probe(
        teams,
        team_name=_ALICE_TEAM,
        reader="bob",
        writer="alice",
        teammate_id=teams["alice_teammate_id"],
    )


def test_the_same_fetch_works_with_the_invitation_direction_reversed(teams):
    _probe(
        teams,
        team_name=_BOB_TEAM,
        reader="alice",
        writer="bob",
        teammate_id=teams["bob_teammate_id"],
    )


def _every_object(minio, bucket):
    s3 = _s3(minio)
    return {
        entry["Key"]: s3.get_object(Bucket=bucket, Key=entry["Key"])["Body"].read()
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket)
        for entry in page.get("Contents", [])
    }


def test_someone_with_a_leaked_invitation_can_open_only_its_copy_of_the_team(teams, minios):
    """Mallory gets the invitation meant for Carol, and Alice never completes it."""
    root, alice = teams["root"], teams["alice"]
    leaked = alice.create_invitation(_ALICE_TEAM, invitee_label="Carol")
    anyio.run(alice.push_team, _ALICE_TEAM)
    token = json.loads(base64.b64decode(leaked))
    proposal_id = bytes.fromhex(token["proposal_id"])

    # The key to that copy is the only secret in the invitation.
    assert set(token) == {
        "payload_version", "spine_origin", "proposal_id", "nonce", "team_name", "team_id",
        "inviter_teammate_id", "inviter_display_name", "inviter_cloud", "inviter_bucket",
        "invitation_id", "invitee_label",
        "invitee_teammate_id", "inviter_device_key_id", "snapshot",
        "authority_anchor", "authority_anchor_signature",
    }
    assert set(token["snapshot"]) == {"key", "head", "sha256"}
    assert set(token["inviter_cloud"]) == {"protocol", "url", "read_url"}

    # It opens that copy, and nothing else in Alice's storage.
    objects = _every_object(minios[0], token["inviter_bucket"])
    path = Provisioning.invitation_snapshot_path(proposal_id)
    assert len([name for name in objects if name.startswith("invitations/")]) == 2
    invitation_snapshot.open_sealed(token["snapshot"], objects.pop(path), proposal_id)
    key = AESGCM(bytes.fromhex(token["snapshot"]["key"]))
    published = 0
    for data in objects.values():
        with pytest.raises(invitation_snapshot.SnapshotRefused):
            invitation_snapshot.open_sealed(token["snapshot"], data, proposal_id)
        if data.startswith(envelope.GROUP_FORMAT.encode()):
            message = envelope.deserialize_group_message(data)
            with pytest.raises(InvalidTag):
                key.decrypt(message.iv, message.ciphertext, group._associated_data(
                    bytes.fromhex(token["team_id"]), message.context,
                    message.sender_device_key_id, message.sender_chain_id, message.iteration))
            published += 1
    assert published > 0

    # Mallory can join as far as a newcomer can alone. Alice's Hub leaves no
    # keys for someone she hasn't admitted, so her Core stays closed.
    mallory_hex = Provisioning.create_new_participant(root, "Mallory")
    Provisioning.add_cloud_storage(
        root, mallory_hex, protocol="s3", url=minios[1]["endpoint"],
        access_key=minios[1]["access_key"], secret_key=minios[1]["secret_key"])
    mallory = TeamManager(root, mallory_hex, _http_client=TestClient(hub_app))
    accept_and_export(mallory, leaked)
    _publish_something_new(teams, "alice", _ALICE_TEAM)
    _hub_pass("Alice", team_name=_ALICE_TEAM)
    with pytest.raises(PeerSenderKeyUnavailableError):
        anyio.run(mallory.fetch_teammate_core, _ALICE_TEAM, teams["alice_teammate_id"])


def test_an_invitation_is_refused_if_its_copy_of_the_team_was_exchanged(teams, minios):
    """Whoever holds the invitation has the key, and so could lock other contents with it."""
    root, alice = teams["root"], teams["alice"]
    genuine = alice.create_invitation(_ALICE_TEAM, invitee_label="Carol")
    anyio.run(alice.push_team, _ALICE_TEAM)
    token = json.loads(base64.b64decode(genuine))
    proposal_id = bytes.fromhex(token["proposal_id"])
    carol_hex = Provisioning.create_new_participant(root, "Carol")
    carol = TeamManager(root, carol_hex, _http_client=TestClient(hub_app))

    key, nonce = bytes.fromhex(token["snapshot"]["key"]), b"n" * 12
    other = b"another history"
    forged = envelope.pack(
        envelope.INVITATION_SNAPSHOT_FORMAT, {"nonce": nonce.hex()},
        AESGCM(key).encrypt(nonce, other, invitation_snapshot._bound_to(proposal_id)))
    path = Provisioning.invitation_snapshot_path(proposal_id)
    s3, bucket = _s3(minios[0]), token["inviter_bucket"]
    s3.put_object(Bucket=bucket, Key=path, Body=forged)
    with pytest.raises(invitation_snapshot.SnapshotRefused, match="not the one this invitation names"):
        anyio.run(carol.accept_invitation, genuine)

    # A real later copy of the same team, with an invitation altered to name it.
    _publish_something_new(teams, "alice", _ALICE_TEAM)
    repo = _team_repo(root, teams["alice_hex"], _ALICE_TEAM)
    token["snapshot"], sealed = invitation_snapshot.seal(repo, repo.head(), proposal_id)
    s3.put_object(Bucket=bucket, Key=path, Body=sealed)
    altered = base64.b64encode(json.dumps(token).encode()).decode()
    with pytest.raises(ValueError, match="anchor signature is invalid"):
        anyio.run(carol.accept_invitation, altered)
    assert not (root / "Participants" / carol_hex / _ALICE_TEAM / "Sync").exists()


def test_accepting_before_the_copy_is_uploaded_says_what_to_do(teams):
    root, alice = teams["root"], teams["alice"]
    token = alice.create_invitation(_ALICE_TEAM, invitee_label="Carol")
    carol_hex = Provisioning.create_new_participant(root, "Carol")
    carol = TeamManager(root, carol_hex, _http_client=TestClient(hub_app))
    with pytest.raises(InvitationNotUploadedError, match="Ask them to push the team"):
        anyio.run(carol.accept_invitation, token)

    anyio.run(alice.push_team, _ALICE_TEAM)
    assert anyio.run(carol.accept_invitation, token)["join"] == "complete"


@pytest.mark.parametrize("ended", ["revoked", "expired"])
def test_an_invitation_that_ended_before_its_copy_was_uploaded_never_uploads_it(
    teams, minios, monkeypatch, ended
):
    root, alice, alice_hex = teams["root"], teams["alice"], teams["alice_hex"]
    tokens = [json.loads(base64.b64decode(alice.create_invitation(_ALICE_TEAM, invitee_label=name)))
              for name in ("Carol", "Dave")]
    ended_id, open_id = (t["proposal_id"] for t in tokens)
    waiting = Provisioning.invitation_snapshots_to_upload(root, alice_hex, _ALICE_TEAM)
    assert {p.name for p in waiting.iterdir()} == {ended_id, open_id}

    if ended == "revoked":
        alice.revoke_invitation(_ALICE_TEAM, ended_id)
    else:
        listed = Provisioning.list_invitations
        monkeypatch.setattr(Provisioning, "list_invitations", lambda *args: [
            {**i, "status": "expired"} if i["id"] == ended_id else i for i in listed(*args)])
    anyio.run(alice.push_team, _ALICE_TEAM)

    stored = {o["Key"] for o in _s3(minios[0]).list_objects_v2(
        Bucket=tokens[0]["inviter_bucket"])["Contents"]}
    assert Provisioning.invitation_snapshot_path(bytes.fromhex(open_id)) in stored
    assert Provisioning.invitation_snapshot_path(bytes.fromhex(ended_id)) not in stored
    assert not list(waiting.iterdir())


def test_admission_import_alone_does_not_let_the_inviter_read_the_invitee(teams):
    """The admission package fixes the invitee's side but not the inviter's read (#228, task 99).

    Alice invited Bob to ProjectX.
    After Bob imports the admission package, his Core holds his own membership
    certificate, so `reconcile_runtime_state` reports his device as trusted and
    produces a sender-key redistribution artifact for Alice's device.
    That is the step that returned early before the import.

    Alice's fetch of Bob's chain still fails with `PeerSenderKeyUnavailableError`.
    The artifact is only returned to the caller here.
    Delivering it to Alice runs in the Hub's runtime watch, which this probe
    does not start, so Alice never receives Bob's sender key.
    """
    root, alice, bob = teams["root"], teams["alice"], teams["bob"]
    assert bob.import_admission_package(_ALICE_TEAM, teams["alice_package"]) is True

    db = root / "Participants" / teams["alice_hex"] / _ALICE_TEAM / "Sync" / "core.db"
    with sqlite3.connect(str(db)) as conn:
        ids = [row[0].hex() for row in conn.execute("SELECT id FROM teammate")]
    (bob_id,) = [i for i in ids if i != teams["alice_teammate_id"]]

    anyio.run(bob.push_team, _ALICE_TEAM)
    report = bob.reconcile_runtime_state(_ALICE_TEAM)
    assert report["local_device_trusted"] is True
    assert len(report["redistribution_artifacts"]) == 1

    with pytest.raises(PeerSenderKeyUnavailableError):
        anyio.run(alice.fetch_teammate_core, _ALICE_TEAM, bob_id)


@pytest.mark.parametrize("prekey_known", [True, False])
def test_a_sender_key_prepared_after_publication_still_covers_it(teams, monkeypatch, prekey_known):
    """Bob publishes Core before his Hub prepares his sender key for Alice, and she can still read it.

    The Hub saves where her distribution must start, even if Bob has yet to
    learn her prekey. Bob's artifact is handed to Alice's Provisioning directly,
    the same call the Hub's runtime inbox makes on receipt.
    """
    root, alice, bob = teams["root"], teams["alice"], teams["bob"]
    assert bob.import_admission_package(_ALICE_TEAM, teams["alice_package"]) is True

    db = root / "Participants" / teams["alice_hex"] / _ALICE_TEAM / "Sync" / "core.db"
    with sqlite3.connect(str(db)) as conn:
        ids = [row[0].hex() for row in conn.execute("SELECT id FROM teammate")]
    (bob_id,) = [i for i in ids if i != teams["alice_teammate_id"]]

    with monkeypatch.context() as patch:
        if not prekey_known:
            patch.setattr(Provisioning, "_load_device_prekey_bundle", lambda *args, **kwargs: None)
        anyio.run(bob.push_team, _ALICE_TEAM)
        if not prekey_known:
            assert bob.reconcile_runtime_state(_ALICE_TEAM)["redistribution_artifacts"] == []
    (artifact,) = bob.reconcile_runtime_state(_ALICE_TEAM)["redistribution_artifacts"]

    Provisioning.receive_sender_key_distribution(
        root, teams["alice_hex"], _ALICE_TEAM, artifact["distribution_payload"],
        expected_teammate_id=bytes.fromhex(bob_id),
    )
    fetched = anyio.run(alice.fetch_teammate_core, _ALICE_TEAM, bob_id)
    assert fetched.observed_head_sha == _team_repo(root, teams["bob_hex"], _ALICE_TEAM).head()


def test_full_history_goes_out_again_after_the_sender_key_is_replaced(teams):
    """Bob's key for Alice is replaced before she collects it, as when he removes someone.

    She never gets the key that opens his earlier uploads, so his next one must
    not depend on them.
    """
    root, alice, bob = teams["root"], teams["alice"], teams["bob"]
    assert bob.import_admission_package(_ALICE_TEAM, teams["alice_package"]) is True
    db = root / "Participants" / teams["alice_hex"] / _ALICE_TEAM / "Sync" / "core.db"
    with sqlite3.connect(str(db)) as conn:
        ids = [row[0].hex() for row in conn.execute("SELECT id FROM teammate")]
    (bob_id,) = [i for i in ids if i != teams["alice_teammate_id"]]
    anyio.run(bob.push_team, _ALICE_TEAM)

    Provisioning.rotate_team_sender_key(root, teams["bob_hex"], _ALICE_TEAM)
    (artifact,) = bob.reconcile_runtime_state(_ALICE_TEAM)["redistribution_artifacts"]
    repo = bob._signing_team_repo(_ALICE_TEAM)
    (repo.work_tree / "note.txt").write_text("Something new.\n")
    repo.stage(["note.txt"])
    head = repo.commit("Something new")
    anyio.run(bob.push_team, _ALICE_TEAM)

    Provisioning.receive_sender_key_distribution(
        root, teams["alice_hex"], _ALICE_TEAM, artifact["distribution_payload"],
        expected_teammate_id=bytes.fromhex(bob_id),
    )
    assert anyio.run(alice.fetch_teammate_core, _ALICE_TEAM, bob_id).observed_head_sha == head


def _bob_sender_keys_held_by_alice(teams):
    _private, bob_device_public = Provisioning.get_current_team_device_key(
        teams["root"], teams["bob_hex"], _ALICE_TEAM
    )
    bob_device_key_id = Provisioning.key_id_from_public(bob_device_public)
    db = Provisioning.device_local_db_path(teams["root"], teams["alice_hex"])
    with sqlite3.connect(str(db)) as conn:
        return conn.execute(
            "SELECT chain_id FROM peer_sender_key WHERE sender_device_key_id = ?",
            (bob_device_key_id,),
        ).fetchall()


def test_the_hub_watcher_delivers_the_invitees_sender_key_to_the_inviter(teams):
    """The Hub's runtime watch carries Bob's sender key to Alice (#235).

    The test above handed Bob's redistribution artifact to Alice's Provisioning by
    hand. Here nobody touches the artifact: Bob's Hub session reconciles and
    uploads it to Bob's storage, and Alice's session finds it when Bob's peer
    signal changes.
    The test calls the watcher pass directly instead of running the Hub's
    background loop, and both sessions share one Hub backend, as the rest of
    this file does.
    Not tested here: whether Alice can then read Bob's chain; the test above covers that.
    """
    bob = teams["bob"]
    assert bob.import_admission_package(_ALICE_TEAM, teams["alice_package"]) is True
    anyio.run(bob.push_team, _ALICE_TEAM)

    backend = hub_app.state.backend
    hub_app.state.watched_sessions = {}
    hub_app.state.watched_peers = {}
    hub_app.state.peer_counts = {}
    hub_app.state.peer_signal_events = {}
    hub_app.state.ntfy_listener_berths = set()
    hub_app.state.logger = backend.logger

    def watch(nickname):
        token = backend.open_session(
            nickname, "SmallSeaCollectiveCore", _ALICE_TEAM, "Smoke Tests", mode="encrypted"
        )
        _register_session_peers(token.hex())

    # Alice's session is already watching, and has seen Bob's current signal.
    watch("Alice")
    anyio.run(_watcher_pass, hub_app)
    assert _bob_sender_keys_held_by_alice(teams) == []

    # Bob's session reconciles and uploads the artifact, which bumps his signal.
    # The same pass then checks Alice's peers, sees the change, and reads it.
    watch("Bob")
    anyio.run(_watcher_pass, hub_app)
    assert len(_bob_sender_keys_held_by_alice(teams)) == 1
