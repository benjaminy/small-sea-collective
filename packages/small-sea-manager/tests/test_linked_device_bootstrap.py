import base64
import json
import pathlib
import shutil
import sqlite3
import subprocess

import anyio
import pytest
from cryptography.exceptions import InvalidSignature
from sqlalchemy import create_engine, text

from cuttlefish.group import group_decrypt, group_encrypt

# These tests exercise sender-key distribution and rotation, not the publication
# context; one fixed context stands in for whatever object is being published.
CONTEXT = b"sender-key-fixture-context"
from small_sea_manager.manager import (
    TeamManager,
    bootstrap_existing_identity,
    create_identity_join_request,
)
from small_sea_manager import provisioning
from small_sea_manager.provisioning import (
    _publish_local_device_prekey_bundle,
    add_cloud_storage,
    create_new_participant,
)
from small_sea_note_to_self.db import device_local_db_path, note_to_self_sync_db_path
from small_sea_note_to_self.sender_keys import (
    load_peer_sender_key,
    load_team_sender_key,
    receiver_record_from_distribution,
    save_peer_sender_key,
    install_peer_sender_key,
    save_team_sender_key,
)
from wrasse_trust.identity import issue_membership_cert
from wrasse_trust.keys import key_id_from_public

# Every test here bootstraps over localfolder, which encrypted NoteToSelf
# refuses (#270).
pytestmark = pytest.mark.usefixtures("note_to_self_passthrough")


def _copy_team_baseline(
    src_root,
    dst_root,
    src_participant_hex: str,
    dst_participant_hex: str,
    team_name: str,
    team_id: bytes,
    teammate_id: bytes,
):
    src = provisioning._team_sync_dir(src_root, src_participant_hex, team_name).parent
    dst = provisioning._team_sync_dir(dst_root, dst_participant_hex, team_name).parent
    shutil.copytree(src, dst)
    with sqlite3.connect(note_to_self_sync_db_path(dst_root, dst_participant_hex)) as conn:
        conn.execute(
            "INSERT INTO team (id, name, self_in_team) VALUES (?, ?, ?)",
            (team_id, team_name, teammate_id),
        )
        conn.commit()


def _row_count(db_path, sql, params=()):
    with sqlite3.connect(db_path) as conn:
        return conn.execute(sql, params).fetchone()[0]


def _git_commit_count(repo_dir: pathlib.Path) -> int:
    return int(
        subprocess.check_output(
            ["git", "-C", str(repo_dir), "rev-list", "--count", "HEAD"],
            text=True,
        ).strip()
    )


def _team_db(root: pathlib.Path, participant_hex: str, team_name: str) -> pathlib.Path:
    return provisioning._team_db_path(root, participant_hex, team_name)


def _copy_device_prekey_bundle_row(src_team_db: pathlib.Path, dst_team_db: pathlib.Path, device_key_id: bytes):
    with sqlite3.connect(src_team_db) as src_conn:
        row = src_conn.execute(
            "SELECT device_key_id, prekey_bundle_json, published_at "
            "FROM device_prekey_bundle WHERE device_key_id = ?",
            (device_key_id,),
        ).fetchone()
    assert row is not None
    with sqlite3.connect(dst_team_db) as dst_conn:
        dst_conn.execute(
            """
            INSERT OR REPLACE INTO device_prekey_bundle
            (device_key_id, prekey_bundle_json, published_at)
            VALUES (?, ?, ?)
            """,
            row,
        )
        dst_conn.commit()


def _bootstrap_remote_teammate_installation(
    alice_root: pathlib.Path,
    alice_hex: str,
    bob_root: pathlib.Path,
    bob_hex: str,
    team_name: str,
    team_id: bytes,
    alice_teammate_id: bytes,
):
    key_pair = provisioning.generate_key_pair(provisioning.ProtectionLevel.DAILY)
    bob_teammate_id = provisioning.teammate_id_for(key_pair[0].public_key)
    _copy_team_baseline(
        alice_root,
        bob_root,
        alice_hex,
        bob_hex,
        team_name,
        team_id,
        bob_teammate_id,
    )
    # Admission would have Bob adopt Alice's anchor; choosing sender-key
    # recipients reads the view rooted there.
    provisioning._record_authority_anchor(
        bob_root, bob_hex, team_id,
        provisioning.get_authority_anchor(alice_root, alice_hex, team_id)["anchor_public_key"],
        adopted_via="invitation-acceptance", evidence_ref="test-fixture", enrollment_completed=True,
    )

    bob_team_keys = provisioning._generate_initial_team_device_key(bob_root, bob_hex, team_id, key_pair)
    alice_private_key, alice_public_key = provisioning.get_current_team_device_key(
        alice_root,
        alice_hex,
        team_name,
    )
    membership_cert = issue_membership_cert(
        subject_key=provisioning._participant_key_from_public(bob_team_keys["device_key"].public_key),
        issuer_key=provisioning._participant_key_from_public(alice_public_key),
        issuer_private_key=alice_private_key,
        team_id=team_id,
        issuer_teammate_id=alice_teammate_id,
    )

    bob_device_key_id = key_id_from_public(bob_team_keys["device_key"].public_key)
    for team_db, root in (
        (_team_db(alice_root, alice_hex, team_name), alice_root),
        (_team_db(bob_root, bob_hex, team_name), bob_root),
    ):
        engine = create_engine(f"sqlite:///{team_db}")
        try:
            with engine.begin() as conn:
                existing_teammate = conn.execute(
                    text("SELECT 1 FROM teammate WHERE id = :id"),
                    {"id": bob_teammate_id},
                ).fetchone()
                if existing_teammate is None:
                    conn.execute(
                        text("INSERT INTO teammate (id, display_name) VALUES (:id, :display_name)"),
                        {"id": bob_teammate_id, "display_name": "Bob"},
                    )
                berth_rows = conn.execute(text("SELECT id FROM team_app_berth")).fetchall()
                for berth_row in berth_rows:
                    conn.execute(
                        text(
                            "INSERT OR IGNORE INTO berth_role (id, teammate_id, berth_id, role) "
                            "VALUES (:id, :teammate_id, :berth_id, :role)"
                        ),
                        {
                            "id": provisioning.uuid7(),
                            "teammate_id": bob_teammate_id,
                            "berth_id": berth_row[0],
                            "role": "read-write",
                        },
                    )
                provisioning._store_team_certificate(
                    conn,
                    membership_cert,
                    issuer_teammate_id=alice_teammate_id,
                )
                provisioning._upsert_team_device_row(
                    conn,
                    bob_teammate_id,
                    bob_team_keys["device_key"].public_key,
                )
        finally:
            engine.dispose()

    bob_local_db = device_local_db_path(bob_root, bob_hex)
    bob_sender_record, bob_distribution = provisioning.create_sender_key(
        team_id,
        bob_device_key_id,
    )
    save_team_sender_key(bob_local_db, team_id, bob_sender_record)
    install_peer_sender_key(
        device_local_db_path(alice_root, alice_hex),
        team_id,
        receiver_record_from_distribution(bob_distribution),
    )
    _publish_local_device_prekey_bundle(
        bob_root,
        bob_hex,
        team_name,
        commit_message=None,
    )
    _copy_device_prekey_bundle_row(
        _team_db(bob_root, bob_hex, team_name),
        _team_db(alice_root, alice_hex, team_name),
        bob_device_key_id,
    )

    return {
        "teammate_id": bob_teammate_id,
        "device_key_id": bob_device_key_id,
        "local_db": bob_local_db,
    }


def test_linked_device_bootstrap_round_trip_same_teammate(playground_dir):
    workspace = pathlib.Path(playground_dir)
    root1 = workspace / "install-a"
    root2 = workspace / "install-b"
    cloud_dir = workspace / "cloud"
    root1.mkdir()
    root2.mkdir()
    cloud_dir.mkdir()

    alice_hex = create_new_participant(root1, "Alice")
    add_cloud_storage(root1, alice_hex, protocol="localfolder", url=str(cloud_dir))

    join_request = create_identity_join_request(root2)
    manager1 = TeamManager(root1, alice_hex)
    welcome = anyio.run(manager1.authorize_identity_join, join_request["join_request_artifact"], join_request["auth_string"])
    anyio.run(bootstrap_existing_identity, root2, welcome["welcome_bundle"])

    team_result = manager1.create_team("ProjectX")
    team_id = bytes.fromhex(team_result["team_id_hex"])
    teammate_id = bytes.fromhex(team_result["teammate_id_hex"])
    _copy_team_baseline(root1, root2, alice_hex, alice_hex, "ProjectX", team_id, teammate_id)

    local_db1 = device_local_db_path(root1, alice_hex)
    local_db2 = device_local_db_path(root2, alice_hex)

    manager2 = TeamManager(root2, alice_hex)
    prepared = manager2.prepare_linked_device_team_join("ProjectX")

    assert _row_count(
        local_db1,
        "SELECT COUNT(*) FROM pending_linked_team_bootstrap",
    ) == 0

    created = manager1.create_linked_device_bootstrap(
        "ProjectX",
        prepared["join_request_bundle"],
    )

    assert _row_count(
        local_db1,
        "SELECT COUNT(*) FROM pending_linked_team_bootstrap",
    ) == 1

    finalized = manager2.finalize_linked_device_bootstrap(
        "ProjectX",
        created["bootstrap_bundle"],
    )
    finalized_again = manager2.finalize_linked_device_bootstrap(
        "ProjectX",
        created["bootstrap_bundle"],
    )
    assert set(finalized) == {"bootstrap_id_hex"}
    assert finalized_again == finalized

    root1_sender = load_team_sender_key(local_db1, team_id)
    root2_sender = load_team_sender_key(local_db2, team_id)
    assert root1_sender is not None
    assert root2_sender is not None
    assert root1_sender.sender_device_key_id != root2_sender.sender_device_key_id

    root1_sender, message_to_b = group_encrypt(root1_sender.group_id, root1_sender, b"hello from A", CONTEXT)
    root2_peer_for_a = load_peer_sender_key(local_db2, team_id, root1_sender.sender_device_key_id, root1_sender.chain_id)
    assert root2_peer_for_a is not None
    root2_peer_for_a, plaintext_to_b = group_decrypt(message_to_b, root2_peer_for_a, CONTEXT)
    assert plaintext_to_b == b"hello from A"

    assert load_peer_sender_key(local_db1, team_id, root2_sender.sender_device_key_id, root2_sender.chain_id) is None
    redistribution = provisioning.redistribute_sender_key(root2, alice_hex, "ProjectX")
    assert redistribution["skipped_device_key_ids_hex"] == []
    assert len(redistribution["artifacts"]) == 1
    provisioning.receive_sender_key_distribution(
        root1,
        alice_hex,
        "ProjectX",
        redistribution["artifacts"][0]["distribution_payload"],
        expected_teammate_id=provisioning._team_row(root1, alice_hex, "ProjectX")[1],
    )

    root1_peer_for_b = load_peer_sender_key(local_db1, team_id, root2_sender.sender_device_key_id, root2_sender.chain_id)
    assert root1_peer_for_b is not None
    root2_sender, message_to_a = group_encrypt(root2_sender.group_id, root2_sender, b"hello from B", CONTEXT)
    root1_peer_for_b, plaintext_to_a = group_decrypt(message_to_a, root1_peer_for_b, CONTEXT)
    assert plaintext_to_a == b"hello from B"

    with sqlite3.connect(_team_db(root1, alice_hex, "ProjectX")) as conn:
        cert_types = [row[0] for row in conn.execute(
            "SELECT cert_type FROM key_certificate ORDER BY issued_at"
        ).fetchall()]
    assert cert_types == ["membership", "device_link"]

    with sqlite3.connect(_team_db(root2, alice_hex, "ProjectX")) as conn:
        cert_types = [row[0] for row in conn.execute(
            "SELECT cert_type FROM key_certificate ORDER BY issued_at"
        ).fetchall()]
    assert cert_types == ["membership", "device_link"]

    assert _row_count(
        local_db2,
        "SELECT COUNT(*) FROM linked_team_bootstrap_session",
    ) == 1
    with sqlite3.connect(note_to_self_sync_db_path(root2, alice_hex)) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = ?",
            ("linked_team_bootstrap_session",),
        ).fetchone()[0] == 0


@pytest.mark.parametrize("version", [None, True, "5", 5, 7])
def test_linked_device_bootstrap_rejects_invalid_payload_version_without_mutation(
    playground_dir, version
):
    workspace = pathlib.Path(playground_dir)
    root1, root2, cloud_dir = (workspace / name for name in ("install-a", "install-b", "cloud"))
    root1.mkdir()
    root2.mkdir()
    cloud_dir.mkdir()
    participant_hex = create_new_participant(root1, "Alice")
    add_cloud_storage(root1, participant_hex, protocol="localfolder", url=str(cloud_dir))
    join_request = create_identity_join_request(root2)
    manager1 = TeamManager(root1, participant_hex)
    welcome = anyio.run(manager1.authorize_identity_join, join_request["join_request_artifact"], join_request["auth_string"])
    anyio.run(bootstrap_existing_identity, root2, welcome["welcome_bundle"])
    team = manager1.create_team("ProjectX")
    team_id = bytes.fromhex(team["team_id_hex"])
    teammate_id = bytes.fromhex(team["teammate_id_hex"])
    _copy_team_baseline(root1, root2, participant_hex, participant_hex, "ProjectX", team_id, teammate_id)

    manager2 = TeamManager(root2, participant_hex)
    prepared = manager2.prepare_linked_device_team_join("ProjectX")
    created = manager1.create_linked_device_bootstrap(
        "ProjectX", prepared["join_request_bundle"]
    )
    response = provisioning._untokenize(created["bootstrap_bundle"])
    if version is None:
        response.pop("version")
    else:
        response["version"] = version
    bundle = provisioning._tokenize(response)

    local_db = device_local_db_path(root2, participant_hex)
    team_db = _team_db(root2, participant_hex, "ProjectX")
    shared_db = note_to_self_sync_db_path(root2, participant_hex)
    before = {path: path.read_bytes() for path in (local_db, team_db, shared_db)}
    with pytest.raises(ValueError, match="payload version"):
        manager2.finalize_linked_device_bootstrap("ProjectX", bundle)
    assert {path: path.read_bytes() for path in before} == before


def test_linked_device_bootstrap_rejects_invalid_join_signatures(playground_dir):
    workspace = pathlib.Path(playground_dir)
    root1 = workspace / "install-a"
    root2 = workspace / "install-b"
    cloud_dir = workspace / "cloud"
    root1.mkdir()
    root2.mkdir()
    cloud_dir.mkdir()

    alice_hex = create_new_participant(root1, "Alice")
    add_cloud_storage(root1, alice_hex, protocol="localfolder", url=str(cloud_dir))

    join_request = create_identity_join_request(root2)
    manager1 = TeamManager(root1, alice_hex)
    welcome = anyio.run(manager1.authorize_identity_join, join_request["join_request_artifact"], join_request["auth_string"])
    anyio.run(bootstrap_existing_identity, root2, welcome["welcome_bundle"])

    team_result = manager1.create_team("ProjectX")
    team_id = bytes.fromhex(team_result["team_id_hex"])
    teammate_id = bytes.fromhex(team_result["teammate_id_hex"])
    _copy_team_baseline(root1, root2, alice_hex, alice_hex, "ProjectX", team_id, teammate_id)

    manager2 = TeamManager(root2, alice_hex)
    prepared = manager2.prepare_linked_device_team_join("ProjectX")
    request = json.loads(
        base64.b64decode(prepared["join_request_bundle"].encode("ascii")).decode("utf-8")
    )

    tampered_note_to_self = dict(request)
    tampered_note_to_self["note_to_self_signature"] = ("00" * 64)
    with pytest.raises(ValueError, match="NoteToSelf signature"):
        manager1.create_linked_device_bootstrap(
            "ProjectX",
            base64.b64encode(json.dumps(tampered_note_to_self).encode("utf-8")).decode("ascii"),
        )

    tampered_team = dict(request)
    tampered_team["team_device_signature"] = ("11" * 64)
    with pytest.raises(ValueError, match="Team X signature"):
        manager1.create_linked_device_bootstrap(
            "ProjectX",
            base64.b64encode(json.dumps(tampered_team).encode("utf-8")).decode("ascii"),
        )


@pytest.mark.parametrize("bad", ["altered", "for_another_device"])
def test_linking_publishes_the_new_devices_prekey_bundle_only_if_it_signed_it(playground_dir, bad):
    workspace = pathlib.Path(playground_dir)
    root1, root2, cloud_dir = (workspace / name for name in ("install-a", "install-b", "cloud"))
    for directory in (root1, root2, cloud_dir):
        directory.mkdir()
    alice_hex = create_new_participant(root1, "Alice")
    add_cloud_storage(root1, alice_hex, protocol="localfolder", url=str(cloud_dir))
    join_request = create_identity_join_request(root2)
    manager1 = TeamManager(root1, alice_hex)
    welcome = anyio.run(manager1.authorize_identity_join, join_request["join_request_artifact"], join_request["auth_string"])
    anyio.run(bootstrap_existing_identity, root2, welcome["welcome_bundle"])
    team_result = manager1.create_team("ProjectX")
    team_id, teammate_id = (bytes.fromhex(team_result[key]) for key in ("team_id_hex", "teammate_id_hex"))
    _copy_team_baseline(root1, root2, alice_hex, alice_hex, "ProjectX", team_id, teammate_id)
    manager2 = TeamManager(root2, alice_hex)
    prepared = manager2.prepare_linked_device_team_join("ProjectX")
    request = provisioning._untokenize(prepared["join_request_bundle"])
    bundle = request["device_prekey_bundle"]
    device_key_id = key_id_from_public(bytes.fromhex(request["team_device_public_key"]))
    team_db = _team_db(root1, alice_hex, "ProjectX")

    def stored(db):
        with sqlite3.connect(db) as conn:
            return [json.loads(row[0]) for row in conn.execute(
                "SELECT prekey_bundle_json FROM device_prekey_bundle WHERE device_key_id = ?", (device_key_id,))]

    # The new device signs the request again, so only the bundle itself is wrong.
    with sqlite3.connect(device_local_db_path(root2, alice_hex)) as conn:
        ((team_device_key,),) = conn.execute("SELECT team_device_private_key FROM linked_team_bootstrap_session")
    with provisioning.attached_note_to_self_connection(root2, alice_hex) as conn:
        note_to_self_key = provisioning._read_local_secret(pathlib.Path(provisioning._current_device_row(conn)[4]))
    changed = {key: value for key, value in request.items() if not key.endswith("_signature")}
    if bad == "altered":
        changed["device_prekey_bundle"] = {**bundle, "payload": {**bundle["payload"], "generation": 9}}
    else:
        private_key, public_key = provisioning.get_current_team_device_key(root1, alice_hex, "ProjectX")
        changed["device_prekey_bundle"] = provisioning._first_device_prekey_bundle(
            root1, alice_hex, team_id=team_id, public_key=public_key, private_key=private_key)
    body = provisioning._json_bytes(changed)
    changed["note_to_self_signature"] = provisioning._sign_bytes(note_to_self_key, body).hex()
    changed["team_device_signature"] = provisioning._sign_bytes(team_device_key, body).hex()
    commits = _git_commit_count(team_db.parent)
    with pytest.raises(ValueError, match="prekey bundle"):
        manager1.create_linked_device_bootstrap("ProjectX", provisioning._tokenize(changed))
    assert stored(team_db) == []
    assert _git_commit_count(team_db.parent) == commits

    created = manager1.create_linked_device_bootstrap("ProjectX", prepared["join_request_bundle"])
    assert stored(team_db) == [bundle]
    manager2.finalize_linked_device_bootstrap("ProjectX", created["bootstrap_bundle"])
    assert stored(_team_db(root2, alice_hex, "ProjectX")) == [bundle]


def test_linked_device_bootstrap_create_replay_returns_stored_bundle_without_extra_commit(
    playground_dir,
):
    workspace = pathlib.Path(playground_dir)
    root1 = workspace / "install-a"
    root2 = workspace / "install-b"
    cloud_dir = workspace / "cloud"
    root1.mkdir()
    root2.mkdir()
    cloud_dir.mkdir()

    alice_hex = create_new_participant(root1, "Alice")
    add_cloud_storage(root1, alice_hex, protocol="localfolder", url=str(cloud_dir))

    join_request = create_identity_join_request(root2)
    manager1 = TeamManager(root1, alice_hex)
    welcome = anyio.run(manager1.authorize_identity_join, join_request["join_request_artifact"], join_request["auth_string"])
    anyio.run(bootstrap_existing_identity, root2, welcome["welcome_bundle"])

    team_result = manager1.create_team("ProjectX")
    team_id = bytes.fromhex(team_result["team_id_hex"])
    teammate_id = bytes.fromhex(team_result["teammate_id_hex"])
    _copy_team_baseline(root1, root2, alice_hex, alice_hex, "ProjectX", team_id, teammate_id)

    manager2 = TeamManager(root2, alice_hex)
    prepared = manager2.prepare_linked_device_team_join("ProjectX")

    team_repo_dir = _team_db(root1, alice_hex, "ProjectX").parent
    before_commits = _git_commit_count(team_repo_dir)

    created = manager1.create_linked_device_bootstrap(
        "ProjectX",
        prepared["join_request_bundle"],
    )
    after_first_create_commits = _git_commit_count(team_repo_dir)
    replayed = manager1.create_linked_device_bootstrap(
        "ProjectX",
        prepared["join_request_bundle"],
    )
    after_replay_commits = _git_commit_count(team_repo_dir)

    assert replayed == created
    assert after_first_create_commits == before_commits + 1
    assert after_replay_commits == after_first_create_commits
    assert _row_count(
        device_local_db_path(root1, alice_hex),
        "SELECT COUNT(*) FROM pending_linked_team_bootstrap",
    ) == 1

    with sqlite3.connect(_team_db(root1, alice_hex, "ProjectX")) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM key_certificate WHERE cert_type = 'device_link'"
        ).fetchone()[0] == 1


def test_linked_device_bootstrap_retry_after_interrupted_finalize_is_idempotent(
    playground_dir, monkeypatch
):
    workspace = pathlib.Path(playground_dir)
    root1 = workspace / "install-a"
    root2 = workspace / "install-b"
    cloud_dir = workspace / "cloud"
    root1.mkdir()
    root2.mkdir()
    cloud_dir.mkdir()

    alice_hex = create_new_participant(root1, "Alice")
    add_cloud_storage(root1, alice_hex, protocol="localfolder", url=str(cloud_dir))

    join_request = create_identity_join_request(root2)
    manager1 = TeamManager(root1, alice_hex)
    welcome = anyio.run(manager1.authorize_identity_join, join_request["join_request_artifact"], join_request["auth_string"])
    anyio.run(bootstrap_existing_identity, root2, welcome["welcome_bundle"])

    team_result = manager1.create_team("ProjectX")
    team_id = bytes.fromhex(team_result["team_id_hex"])
    teammate_id = bytes.fromhex(team_result["teammate_id_hex"])
    _copy_team_baseline(root1, root2, alice_hex, alice_hex, "ProjectX", team_id, teammate_id)

    manager2 = TeamManager(root2, alice_hex)
    prepared = manager2.prepare_linked_device_team_join("ProjectX")
    created = manager1.create_linked_device_bootstrap(
        "ProjectX",
        prepared["join_request_bundle"],
    )

    original_update = provisioning._update_linked_team_bootstrap_session

    def fail_after_cert_store(*args, **kwargs):
        raise RuntimeError("simulated crash after cert store")

    monkeypatch.setattr(
        provisioning,
        "_update_linked_team_bootstrap_session",
        fail_after_cert_store,
    )
    with pytest.raises(RuntimeError, match="simulated crash"):
        manager2.finalize_linked_device_bootstrap(
            "ProjectX",
            created["bootstrap_bundle"],
        )

    monkeypatch.setattr(
        provisioning,
        "_update_linked_team_bootstrap_session",
        original_update,
    )
    retried = manager2.finalize_linked_device_bootstrap(
        "ProjectX",
        created["bootstrap_bundle"],
    )
    retried_again = manager2.finalize_linked_device_bootstrap(
        "ProjectX",
        created["bootstrap_bundle"],
    )
    assert retried_again == retried


def test_linked_device_bootstrap_peer_sender_keys_transferred(playground_dir):
    workspace = pathlib.Path(playground_dir)
    root1 = workspace / "install-a"
    root2 = workspace / "install-b"
    bob_root = workspace / "install-bob"
    cloud_dir = workspace / "cloud"
    root1.mkdir()
    root2.mkdir()
    bob_root.mkdir()
    cloud_dir.mkdir()

    alice_hex = create_new_participant(root1, "Alice")
    add_cloud_storage(root1, alice_hex, protocol="localfolder", url=str(cloud_dir))
    bob_hex = create_new_participant(bob_root, "Bob")

    join_request = create_identity_join_request(root2)
    manager1 = TeamManager(root1, alice_hex)
    welcome = anyio.run(manager1.authorize_identity_join, join_request["join_request_artifact"], join_request["auth_string"])
    anyio.run(bootstrap_existing_identity, root2, welcome["welcome_bundle"])

    team_result = manager1.create_team("ProjectX")
    team_id = bytes.fromhex(team_result["team_id_hex"])
    teammate_id = bytes.fromhex(team_result["teammate_id_hex"])
    bob = _bootstrap_remote_teammate_installation(
        root1,
        alice_hex,
        bob_root,
        bob_hex,
        "ProjectX",
        team_id,
        teammate_id,
    )
    _copy_team_baseline(root1, root2, alice_hex, alice_hex, "ProjectX", team_id, teammate_id)

    local_db1 = device_local_db_path(root1, alice_hex)
    local_db2 = device_local_db_path(root2, alice_hex)
    bob_sender = load_team_sender_key(bob["local_db"], team_id)
    assert bob_sender is not None

    alice_peer_for_bob = load_peer_sender_key(local_db1, team_id, bob["device_key_id"], bob_sender.chain_id)
    assert alice_peer_for_bob is not None
    bob_sender, historical_bob_message = group_encrypt(team_id, bob_sender, b"before bootstrap", CONTEXT)
    save_team_sender_key(bob["local_db"], team_id, bob_sender)
    alice_peer_for_bob, plaintext = group_decrypt(historical_bob_message, alice_peer_for_bob, CONTEXT)
    save_peer_sender_key(local_db1, team_id, alice_peer_for_bob)
    assert plaintext == b"before bootstrap"

    with sqlite3.connect(_team_db(root2, alice_hex, "ProjectX")) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM team_device WHERE device_key_id = ?",
            (bob["device_key_id"],),
        ).fetchone()[0] == 1

    manager2 = TeamManager(root2, alice_hex)
    prepared = manager2.prepare_linked_device_team_join("ProjectX")
    created = manager1.create_linked_device_bootstrap(
        "ProjectX",
        prepared["join_request_bundle"],
    )
    finalized = manager2.finalize_linked_device_bootstrap(
        "ProjectX",
        created["bootstrap_bundle"],
    )
    assert "bootstrap_id_hex" in finalized

    # Only the device that authorized the link gets an early start.
    # Bob's presence in the baseline does not grant him those message keys.
    authorizer = load_team_sender_key(local_db1, team_id)
    linked = load_team_sender_key(local_db2, team_id)
    with sqlite3.connect(local_db2) as conn:
        starts = conn.execute(
            "SELECT target_device_key_id, first_iteration FROM redistribution_start "
            "WHERE team_id = ? AND sender_device_key_id = ? AND sender_chain_id = ?",
            (team_id, linked.sender_device_key_id, linked.chain_id),
        ).fetchall()
    assert starts == [(authorizer.sender_device_key_id, linked.iteration)]

    root2_peer_for_bob = load_peer_sender_key(local_db2, team_id, bob["device_key_id"], bob_sender.chain_id)
    assert root2_peer_for_bob is not None
    with pytest.raises(ValueError):
        group_decrypt(historical_bob_message, root2_peer_for_bob, CONTEXT)

    bob_sender = load_team_sender_key(bob["local_db"], team_id)
    assert bob_sender is not None
    bob_sender, bob_message = group_encrypt(team_id, bob_sender, b"hello from Bob", CONTEXT)
    save_team_sender_key(bob["local_db"], team_id, bob_sender)
    root2_peer_for_bob, plaintext = group_decrypt(bob_message, root2_peer_for_bob, CONTEXT)
    assert plaintext == b"hello from Bob"


@pytest.mark.parametrize("rotate_before_link", [False, True])
def test_linked_device_bootstrap_transfers_skipped_peer_sender_keys(playground_dir, rotate_before_link):
    workspace = pathlib.Path(playground_dir)
    root1 = workspace / "install-a"
    root2 = workspace / "install-b"
    bob_root = workspace / "install-bob"
    cloud_dir = workspace / "cloud"
    root1.mkdir()
    root2.mkdir()
    bob_root.mkdir()
    cloud_dir.mkdir()

    alice_hex = create_new_participant(root1, "Alice")
    add_cloud_storage(root1, alice_hex, protocol="localfolder", url=str(cloud_dir))
    bob_hex = create_new_participant(bob_root, "Bob")

    join_request = create_identity_join_request(root2)
    manager1 = TeamManager(root1, alice_hex)
    welcome = anyio.run(manager1.authorize_identity_join, join_request["join_request_artifact"], join_request["auth_string"])
    anyio.run(bootstrap_existing_identity, root2, welcome["welcome_bundle"])

    team_result = manager1.create_team("ProjectX")
    team_id = bytes.fromhex(team_result["team_id_hex"])
    teammate_id = bytes.fromhex(team_result["teammate_id_hex"])
    bob = _bootstrap_remote_teammate_installation(
        root1,
        alice_hex,
        bob_root,
        bob_hex,
        "ProjectX",
        team_id,
        teammate_id,
    )
    _copy_team_baseline(root1, root2, alice_hex, alice_hex, "ProjectX", team_id, teammate_id)

    local_db1 = device_local_db_path(root1, alice_hex)
    local_db2 = device_local_db_path(root2, alice_hex)
    bob_sender = load_team_sender_key(bob["local_db"], team_id)
    assert bob_sender is not None

    alice_peer_for_bob = load_peer_sender_key(local_db1, team_id, bob["device_key_id"], bob_sender.chain_id)
    assert alice_peer_for_bob is not None
    bob_sender, first_bob_message = group_encrypt(team_id, bob_sender, b"first from Bob", CONTEXT)
    bob_sender, second_bob_message = group_encrypt(team_id, bob_sender, b"second from Bob", CONTEXT)
    save_team_sender_key(bob["local_db"], team_id, bob_sender)

    alice_peer_for_bob, plaintext = group_decrypt(second_bob_message, alice_peer_for_bob, CONTEXT)
    assert plaintext == b"second from Bob"
    assert alice_peer_for_bob.skipped_message_keys
    save_peer_sender_key(local_db1, team_id, alice_peer_for_bob)

    if rotate_before_link:
        # Both chains retain iteration zero, but with different message keys.
        # Bootstrap must neither drop the old chain nor mix their skipped keys.
        new_sender, new_distribution = provisioning.create_sender_key(team_id, bob["device_key_id"])
        install_peer_sender_key(local_db1, team_id, receiver_record_from_distribution(new_distribution))
        new_sender, new_first = group_encrypt(team_id, new_sender, b"new first", CONTEXT)
        new_sender, new_second = group_encrypt(team_id, new_sender, b"new second", CONTEXT)
        new_receiver = load_peer_sender_key(local_db1, team_id, bob["device_key_id"], new_sender.chain_id)
        new_receiver, _ = group_decrypt(new_second, new_receiver, CONTEXT)
        save_peer_sender_key(local_db1, team_id, new_receiver)

    manager2 = TeamManager(root2, alice_hex)
    prepared = manager2.prepare_linked_device_team_join("ProjectX")
    created = manager1.create_linked_device_bootstrap(
        "ProjectX",
        prepared["join_request_bundle"],
    )
    finalized = manager2.finalize_linked_device_bootstrap(
        "ProjectX",
        created["bootstrap_bundle"],
    )
    assert "bootstrap_id_hex" in finalized

    root2_peer_for_bob = load_peer_sender_key(local_db2, team_id, bob["device_key_id"], bob_sender.chain_id)
    assert root2_peer_for_bob is not None
    assert root2_peer_for_bob.skipped_message_keys == alice_peer_for_bob.skipped_message_keys

    root2_peer_for_bob, plaintext = group_decrypt(first_bob_message, root2_peer_for_bob, CONTEXT)
    assert plaintext == b"first from Bob"

    if rotate_before_link:
        linked_new = load_peer_sender_key(local_db2, team_id, bob["device_key_id"], new_sender.chain_id)
        assert linked_new == new_receiver
        _, plaintext = group_decrypt(new_first, linked_new, CONTEXT)
        assert plaintext == b"new first"


def test_linked_device_bootstrap_exclusion_cuts_off_peer(playground_dir):
    workspace = pathlib.Path(playground_dir)
    root1 = workspace / "install-a"
    root2 = workspace / "install-b"
    bob_root = workspace / "install-bob"
    cloud_dir = workspace / "cloud"
    root1.mkdir()
    root2.mkdir()
    bob_root.mkdir()
    cloud_dir.mkdir()

    alice_hex = create_new_participant(root1, "Alice")
    add_cloud_storage(root1, alice_hex, protocol="localfolder", url=str(cloud_dir))
    bob_hex = create_new_participant(bob_root, "Bob")

    join_request = create_identity_join_request(root2)
    manager1 = TeamManager(root1, alice_hex)
    welcome = anyio.run(manager1.authorize_identity_join, join_request["join_request_artifact"], join_request["auth_string"])
    anyio.run(bootstrap_existing_identity, root2, welcome["welcome_bundle"])

    team_result = manager1.create_team("ProjectX")
    team_id = bytes.fromhex(team_result["team_id_hex"])
    teammate_id = bytes.fromhex(team_result["teammate_id_hex"])
    bob = _bootstrap_remote_teammate_installation(
        root1,
        alice_hex,
        bob_root,
        bob_hex,
        "ProjectX",
        team_id,
        teammate_id,
    )
    _copy_team_baseline(root1, root2, alice_hex, alice_hex, "ProjectX", team_id, teammate_id)

    local_db1 = device_local_db_path(root1, alice_hex)
    local_db2 = device_local_db_path(root2, alice_hex)
    bob_sender = load_team_sender_key(bob["local_db"], team_id)
    assert bob_sender is not None
    alice_peer_for_bob = load_peer_sender_key(local_db1, team_id, bob["device_key_id"], bob_sender.chain_id)
    assert alice_peer_for_bob is not None

    bob_sender, initial_bob_message = group_encrypt(team_id, bob_sender, b"before bootstrap", CONTEXT)
    save_team_sender_key(bob["local_db"], team_id, bob_sender)
    alice_peer_for_bob, plaintext = group_decrypt(initial_bob_message, alice_peer_for_bob, CONTEXT)
    save_peer_sender_key(local_db1, team_id, alice_peer_for_bob)
    assert plaintext == b"before bootstrap"

    manager2 = TeamManager(root2, alice_hex)
    prepared = manager2.prepare_linked_device_team_join("ProjectX")
    created = manager1.create_linked_device_bootstrap(
        "ProjectX",
        prepared["join_request_bundle"],
    )
    finalized = manager2.finalize_linked_device_bootstrap(
        "ProjectX",
        created["bootstrap_bundle"],
    )
    assert "bootstrap_id_hex" in finalized

    root2_peer_for_bob = load_peer_sender_key(local_db2, team_id, bob["device_key_id"], bob_sender.chain_id)
    assert root2_peer_for_bob is not None
    bob_sender = load_team_sender_key(bob["local_db"], team_id)
    assert bob_sender is not None
    bob_sender, readable_message = group_encrypt(team_id, bob_sender, b"readable after bootstrap", CONTEXT)
    save_team_sender_key(bob["local_db"], team_id, bob_sender)
    root2_peer_for_bob, plaintext = group_decrypt(readable_message, root2_peer_for_bob, CONTEXT)
    save_peer_sender_key(local_db2, team_id, root2_peer_for_bob)
    assert plaintext == b"readable after bootstrap"

    _alice_private_key, alice_public_key = provisioning.get_current_team_device_key(
        root1,
        alice_hex,
        "ProjectX",
    )
    alice_device_key_id = key_id_from_public(alice_public_key)
    rotated = provisioning.rotate_team_sender_key(bob_root, bob_hex, "ProjectX")
    redistribution = provisioning.redistribute_sender_key(
        bob_root,
        bob_hex,
        "ProjectX",
        target_device_key_ids=[alice_device_key_id],
    )
    assert redistribution["skipped_device_key_ids_hex"] == []
    assert {
        artifact["target_device_key_id_hex"] for artifact in redistribution["artifacts"]
    } == {alice_device_key_id.hex()}

    provisioning.receive_sender_key_distribution(
        root1,
        alice_hex,
        "ProjectX",
        redistribution["artifacts"][0]["distribution_payload"],
        expected_teammate_id=bob["teammate_id"],
    )
    alice_peer_for_bob = load_peer_sender_key(
        local_db1,
        team_id,
        bytes.fromhex(rotated["sender_device_key_id_hex"]),
        bytes.fromhex(rotated["sender_distribution"]["sender_chain_id"]),
    )
    assert alice_peer_for_bob is not None

    bob_sender = load_team_sender_key(bob["local_db"], team_id)
    assert bob_sender is not None
    bob_sender, post_rotation_message = group_encrypt(team_id, bob_sender, b"after exclusion", CONTEXT)
    save_team_sender_key(bob["local_db"], team_id, bob_sender)

    alice_peer_for_bob, plaintext = group_decrypt(post_rotation_message, alice_peer_for_bob, CONTEXT)
    assert plaintext == b"after exclusion"
    with pytest.raises(InvalidSignature):
        group_decrypt(post_rotation_message, root2_peer_for_bob, CONTEXT)


def test_linked_device_bootstrap_prepare_reentry_is_rejected(playground_dir):
    workspace = pathlib.Path(playground_dir)
    root1 = workspace / "install-a"
    root2 = workspace / "install-b"
    cloud_dir = workspace / "cloud"
    root1.mkdir()
    root2.mkdir()
    cloud_dir.mkdir()

    alice_hex = create_new_participant(root1, "Alice")
    add_cloud_storage(root1, alice_hex, protocol="localfolder", url=str(cloud_dir))

    join_request = create_identity_join_request(root2)
    manager1 = TeamManager(root1, alice_hex)
    welcome = anyio.run(manager1.authorize_identity_join, join_request["join_request_artifact"], join_request["auth_string"])
    anyio.run(bootstrap_existing_identity, root2, welcome["welcome_bundle"])

    team_result = manager1.create_team("ProjectX")
    team_id = bytes.fromhex(team_result["team_id_hex"])
    teammate_id = bytes.fromhex(team_result["teammate_id_hex"])
    _copy_team_baseline(root1, root2, alice_hex, alice_hex, "ProjectX", team_id, teammate_id)

    manager2 = TeamManager(root2, alice_hex)
    manager2.prepare_linked_device_team_join("ProjectX")
    with pytest.raises(ValueError, match="already in progress"):
        manager2.prepare_linked_device_team_join("ProjectX")


@pytest.mark.parametrize("rotate_before_link", [False, True])
def test_linked_device_reads_authorizer_pre_link_messages(playground_dir, rotate_before_link):
    """A linked device can read the authorizer's pre-link messages (task 101, #280).

    Alice's device A encrypts two messages on her team sender chain, then links
    device B.
    B's peer row for A's own device key arrives at iteration 0 with no
    skipped keys, because A's own receiver row advances only when A reads its
    own objects.
    B decrypts both pre-link messages from that row.
    So the linked-device bootstrap already gives B A's full history, which
    contradicts #280's account of linked devices.
    Crypto level only: the Hub fetch path is not exercised.
    Not tested: a case where A has read its own objects first, which moves
    the row forward.
    """
    workspace = pathlib.Path(playground_dir)
    root1 = workspace / "install-a"
    root2 = workspace / "install-b"
    bob_root = workspace / "install-bob"
    cloud_dir = workspace / "cloud"
    root1.mkdir()
    root2.mkdir()
    bob_root.mkdir()
    cloud_dir.mkdir()

    alice_hex = create_new_participant(root1, "Alice")
    add_cloud_storage(root1, alice_hex, protocol="localfolder", url=str(cloud_dir))
    bob_hex = create_new_participant(bob_root, "Bob")

    join_request = create_identity_join_request(root2)
    manager1 = TeamManager(root1, alice_hex)
    welcome = anyio.run(manager1.authorize_identity_join, join_request["join_request_artifact"], join_request["auth_string"])
    anyio.run(bootstrap_existing_identity, root2, welcome["welcome_bundle"])

    team_result = manager1.create_team("ProjectX")
    team_id = bytes.fromhex(team_result["team_id_hex"])
    teammate_id = bytes.fromhex(team_result["teammate_id_hex"])
    bob = _bootstrap_remote_teammate_installation(
        root1,
        alice_hex,
        bob_root,
        bob_hex,
        "ProjectX",
        team_id,
        teammate_id,
    )
    _copy_team_baseline(root1, root2, alice_hex, alice_hex, "ProjectX", team_id, teammate_id)

    local_db1 = device_local_db_path(root1, alice_hex)
    local_db2 = device_local_db_path(root2, alice_hex)
    alice_sender = load_team_sender_key(local_db1, team_id)
    assert alice_sender is not None
    alice_key_id = alice_sender.sender_device_key_id
    alice_sender, first_message = group_encrypt(team_id, alice_sender, b"first from Alice", CONTEXT)
    alice_sender, second_message = group_encrypt(team_id, alice_sender, b"second from Alice", CONTEXT)
    save_team_sender_key(local_db1, team_id, alice_sender)

    if rotate_before_link:
        provisioning.rotate_team_sender_key(root1, alice_hex, "ProjectX")

    manager2 = TeamManager(root2, alice_hex)
    prepared = manager2.prepare_linked_device_team_join("ProjectX")
    created = manager1.create_linked_device_bootstrap("ProjectX", prepared["join_request_bundle"])
    manager2.finalize_linked_device_bootstrap("ProjectX", created["bootstrap_bundle"])

    own_row = load_peer_sender_key(local_db2, team_id, alice_key_id, alice_sender.chain_id)
    assert own_row is not None
    assert own_row.iteration == 0
    assert not own_row.skipped_message_keys

    own_row, plaintext = group_decrypt(first_message, own_row, CONTEXT)
    assert plaintext == b"first from Alice"
    own_row, plaintext = group_decrypt(second_message, own_row, CONTEXT)
    assert plaintext == b"second from Alice"
