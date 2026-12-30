import base64
import json
import pathlib
import shutil
import sqlite3
import subprocess

import anyio
import pytest

from small_sea_manager.manager import (
    TeamManager,
    bootstrap_existing_identity,
    create_identity_join_request,
)
from small_sea_manager import provisioning, upload_key_delivery
from small_sea_manager.provisioning import (
    add_cloud_storage,
    create_new_participant,
)
from small_sea_note_to_self.db import device_local_db_path, note_to_self_sync_db_path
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

    # Each computer has its own key, and can open what the other uploads.
    first, second = (root1, alice_hex, "ProjectX"), (root2, alice_hex, "ProjectX")
    key1, key2 = (upload_key_delivery.current_key(*computer) for computer in (first, second))
    assert key1 != key2
    assert upload_key_delivery.holds_key(*second, key1.label)
    assert not upload_key_delivery.holds_key(*first, key2.label)
    [delivery] = upload_key_delivery.prepare_deliveries(*second)
    assert upload_key_delivery.receive_delivery(*first, delivery.payload, expected_teammate_id=teammate_id)
    assert upload_key_delivery.holds_key(*first, key2.label)

    with pytest.raises(ValueError, match="already belongs to team"):
        provisioning.prepare_linked_device_team_join(*second)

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


@pytest.mark.parametrize("version", [None, True, "5", 6, 8])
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
        note_to_self_key = provisioning._read_enclave_secret(
            root2, alice_hex, provisioning._current_device_row(conn)[4])
    changed = {key: value for key, value in request.items()
               if key not in ("note_to_self_signature", "team_device_signature")}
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
