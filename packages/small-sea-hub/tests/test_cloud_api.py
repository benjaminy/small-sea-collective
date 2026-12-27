# Integration test for cloud file upload/download through the HTTP API.
#
# Exercises POST /cloud_file and GET /cloud_file against a local MinIO server,
# using FastAPI's TestClient (in-process, no subprocess needed for the hub).

import base64
import pathlib
import sqlite3
from datetime import datetime, timedelta, timezone

import boto3
import pytest
import small_sea_hub.backend as SmallSea
import small_sea_manager.provisioning as Provisioning
from small_sea_hub.adapters.s3 import SmallSeaS3Adapter
from small_sea_hub.cloud_errors import (
    MaterializationOutcome,
    cas_conflict,
    never_applied,
    outcome_unknown,
)
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from small_sea_hub.server import app
from small_sea_note_to_self.db import note_to_self_sync_db_path
from small_sea_note_to_self.ids import uuid7
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from test_support import publish_storage_announcement_for_session



@pytest.fixture(scope="module")
def minio(minio_server_gen):
    return minio_server_gen()


@pytest.fixture()
def test_env(playground_dir, minio):
    """Set up backend, participant, and test client."""
    backend = SmallSea.SmallSeaBackend(root_dir=playground_dir)
    Provisioning.create_new_participant(playground_dir, "alice")

    app.state.backend = backend
    client = TestClient(app)

    return {
        "backend": backend,
        "client": client,
        "playground_dir": playground_dir,
        "minio": minio,
    }


def _open_session(client, mode="passthrough", team="NoteToSelf"):
    resp = client.post(
        "/sessions/request",
        json={
            "participant": "alice",
            "app": "SmallSeaCollectiveCore",
            "team": team,
            "client": "Smoke Tests",
            "mode": mode,
        },
    )
    assert resp.status_code == 200
    result = resp.json()
    pending_id = result["pending_id"]
    pin = result["pin"]

    resp = client.post("/sessions/confirm", json={"pending_id": pending_id, "pin": pin})
    assert resp.status_code == 200
    session_hex = resp.json()
    assert isinstance(session_hex, str)
    return session_hex


def _participant_hex(backend):
    return backend._find_participant("alice")[0].name


def _register_cloud(backend, session_hex, minio):
    return Provisioning.add_cloud_storage(
        backend.root_dir,
        _participant_hex(backend),
        protocol="s3",
        url=minio["endpoint"],
        access_key=minio["access_key"],
        secret_key=minio["secret_key"],
    )


def _derive_bucket_name(playground_dir, session_hex):
    """Derive the bucket name using the same logic as the backend."""
    ss = SmallSea.SmallSeaBackend(root_dir=playground_dir)
    ss_session = ss._lookup_session(session_hex)
    allocation = Provisioning.get_berth_cloud_allocation_for_berth(
        playground_dir,
        ss_session.participant_id.hex(),
        ss_session.berth_id,
    )
    assert allocation is not None
    return allocation["location"]


def test_hub_cloud_file_returns_raw_bytes_and_etag_header(test_env, monkeypatch):
    session_hex = _open_session(test_env["client"])
    monkeypatch.setattr(
        test_env["backend"],
        "download_from_cloud",
        lambda *_: (True, b"raw object bytes", '"etag-1"'),
    )

    response = test_env["client"].get(
        "/cloud_file",
        params={"path": "object"},
        headers={"Authorization": f"Bearer {session_hex}"},
    )

    assert response.status_code == 200
    assert response.content == b"raw object bytes"
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["etag"] == '"etag-1"'


def _create_bucket(minio, bucket_name):
    s3 = boto3.client(
        "s3",
        endpoint_url=minio["endpoint"],
        aws_access_key_id=minio["access_key"],
        aws_secret_access_key=minio["secret_key"],
        config=BotoConfig(signature_version="s3v4"),
        region_name="us-east-1",
    )
    s3.create_bucket(Bucket=bucket_name)


def _read_bucket_object(minio, bucket_name, key):
    s3 = boto3.client(
        "s3",
        endpoint_url=minio["endpoint"],
        aws_access_key_id=minio["access_key"],
        aws_secret_access_key=minio["secret_key"],
        config=BotoConfig(signature_version="s3v4"),
        region_name="us-east-1",
    )
    return s3.get_object(Bucket=bucket_name, Key=key)["Body"].read()


def _assert_cloud_storage_required(resp, reason):
    assert resp.status_code == 409
    payload = resp.json()
    assert payload == {"error": "cloud_storage_required", "reason": reason}


def test_upload_and_download(test_env):
    client = test_env["client"]
    minio = test_env["minio"]
    playground_dir = test_env["playground_dir"]

    # 1. Open session
    session_hex = _open_session(client, mode="encrypted")

    # 2. Register MinIO cloud location with credentials
    storage_id = _register_cloud(test_env["backend"], session_hex, minio)
    ss_session = test_env["backend"]._lookup_session(session_hex)
    allocation = Provisioning.add_berth_cloud_allocation_by_berth_id(
        playground_dir,
        ss_session.participant_id.hex(),
        ss_session.berth_id,
        storage_id,
    )
    bucket_name = allocation["location"]

    auth = {"Authorization": f"Bearer {session_hex}"}

    # 4. Upload a file
    content = b"hello from alice"
    resp = client.post(
        "/cloud_file",
        json={
            "path": "greeting.txt",
            "data": base64.b64encode(content).decode(),
        },
        headers=auth,
    )
    assert resp.status_code == 200
    upload_result = resp.json()
    assert upload_result["ok"] is True
    assert upload_result["etag"] is not None

    # 5. Download the file
    resp = client.get("/cloud_file", params={"path": "greeting.txt"}, headers=auth)
    assert resp.status_code == 200
    downloaded = resp.content
    assert resp.headers["content-type"] == "application/octet-stream"
    assert resp.headers["etag"] == upload_result["etag"]
    assert downloaded == content

    # 6. Upload a second file, download both
    content2 = b"second file contents"
    resp = client.post(
        "/cloud_file",
        json={
            "path": "notes/todo.txt",
            "data": base64.b64encode(content2).decode(),
        },
        headers=auth,
    )
    assert resp.status_code == 200

    resp = client.get("/cloud_file", params={"path": "greeting.txt"}, headers=auth)
    assert resp.content == content

    resp = client.get("/cloud_file", params={"path": "notes/todo.txt"}, headers=auth)
    assert resp.content == content2

    # 7. Overwrite first file, verify new content
    new_content = b"updated greeting"
    resp = client.post(
        "/cloud_file",
        json={
            "path": "greeting.txt",
            "data": base64.b64encode(new_content).decode(),
        },
        headers=auth,
    )
    assert resp.status_code == 200

    resp = client.get("/cloud_file", params={"path": "greeting.txt"}, headers=auth)
    assert resp.content == new_content

    raw = _read_bucket_object(minio, bucket_name, "greeting.txt")
    assert new_content not in raw
    assert raw.startswith(b"small-sea/epoch-publication/2\n")


def test_upload_cas_failure_returns_a_structured_conflict(test_env, monkeypatch):
    client = test_env["client"]
    session_hex = _open_session(client)
    monkeypatch.setattr(
        test_env["backend"],
        "upload_to_cloud",
        lambda *args, **kwargs: (
            False,
            None,
            cas_conflict("ETag mismatch - object was modified"),
        ),
    )

    resp = client.post(
        "/cloud_file",
        json={
            "path": "latest-link.yaml",
            "data": base64.b64encode(b"link").decode(),
            "expected_etag": "stale",
        },
        headers={"Authorization": f"Bearer {session_hex}"},
    )

    assert resp.status_code == 409
    assert resp.json() == {
        "error": "cas_conflict",
        "detail": "ETag mismatch - object was modified",
    }


def test_upload_endpoint_returns_typed_never_applied_and_unknown(test_env, monkeypatch):
    client = test_env["client"]
    session_hex = _open_session(client)

    for failure, expected_status, expected_code in (
        (never_applied("offline"), 502, "write_never_applied"),
        (outcome_unknown("response lost"), 504, "write_outcome_unknown"),
    ):
        monkeypatch.setattr(
            test_env["backend"],
            "upload_to_cloud",
            lambda *args, failure=failure, **kwargs: (False, None, failure),
        )
        resp = client.post(
            "/cloud_file",
            json={
                "path": "latest-link.yaml",
                "data": base64.b64encode(b"link").decode(),
                "expected_etag": "previous-etag",
            },
            headers={"Authorization": f"Bearer {session_hex}"},
        )
        assert resp.status_code == expected_status
        assert resp.json()["error"] == expected_code


def test_non_files_team_path_uses_encryption(test_env):
    client = test_env["client"]
    backend = test_env["backend"]
    minio = test_env["minio"]
    playground_dir = test_env["playground_dir"]

    alice_hex = backend._find_participant("alice")[0].name
    Provisioning.create_team(playground_dir, alice_hex, "ProjectX")

    nts_session = _open_session(client, mode="passthrough")
    storage_id = _register_cloud(backend, nts_session, minio)

    team_resp = client.post(
        "/sessions/request",
        json={
            "participant": "alice",
            "app": "SmallSeaCollectiveCore",
            "team": "ProjectX",
            "client": "Smoke Tests",
        },
    )
    assert team_resp.status_code == 200
    team_pending = team_resp.json()
    team_confirm = client.post(
        "/sessions/confirm",
        json={"pending_id": team_pending["pending_id"], "pin": team_pending["pin"]},
    )
    team_session_hex = team_confirm.json()
    team_session = backend._lookup_session(team_session_hex)
    Provisioning.add_berth_cloud_allocation_by_berth_id(
        playground_dir,
        team_session.participant_id.hex(),
        team_session.berth_id,
        storage_id,
    )
    bucket_name = _derive_bucket_name(playground_dir, team_session_hex)
    setup_resp = client.post(
        "/cloud/setup",
        headers={"Authorization": f"Bearer {team_session_hex}"},
    )
    assert setup_resp.status_code == 200
    publish_storage_announcement_for_session(backend, team_session_hex)

    auth = {"Authorization": f"Bearer {team_session_hex}"}
    plaintext = b"team data that should be encrypted"
    resp = client.post(
        "/cloud_file",
        json={"path": "greeting.txt", "data": base64.b64encode(plaintext).decode()},
        headers=auth,
    )
    assert resp.status_code == 200

    raw = _read_bucket_object(minio, bucket_name, "greeting.txt")
    assert plaintext not in raw
    assert raw.startswith(b"small-sea/group-publication/2\n")


def test_team_cloud_file_requires_storage_announcement(test_env):
    client = test_env["client"]
    backend = test_env["backend"]
    minio = test_env["minio"]
    playground_dir = test_env["playground_dir"]

    alice_hex = backend._find_participant("alice")[0].name
    Provisioning.create_team(playground_dir, alice_hex, "ProjectX")
    nts_session = _open_session(client, mode="passthrough")
    storage_id = _register_cloud(backend, nts_session, minio)
    team_session_hex = _open_session(client, team="ProjectX")
    team_session = backend._lookup_session(team_session_hex)
    Provisioning.add_berth_cloud_allocation_by_berth_id(
        playground_dir,
        team_session.participant_id.hex(),
        team_session.berth_id,
        storage_id,
    )
    auth = {"Authorization": f"Bearer {team_session_hex}"}

    blocked = client.post(
        "/cloud_file",
        json={"path": "team.txt", "data": base64.b64encode(b"hello").decode()},
        headers=auth,
    )
    _assert_cloud_storage_required(blocked, "announcement_missing")

    setup = client.post("/cloud/setup", headers=auth)
    assert setup.status_code == 200
    published = publish_storage_announcement_for_session(backend, team_session_hex)
    assert published["wrote"] is True

    retry = client.post(
        "/cloud_file",
        json={"path": "team.txt", "data": base64.b64encode(b"hello").decode()},
        headers=auth,
    )
    assert retry.status_code == 200

    team_db_path = (
        pathlib.Path(playground_dir)
        / "Participants"
        / team_session.participant_id.hex()
        / "ProjectX"
        / "Sync"
        / "core.db"
    )
    with sqlite3.connect(str(team_db_path)) as conn:
        conn.execute("DELETE FROM teammate_berth_storage_announcement")
        conn.commit()
    blocked_download = client.get(
        "/cloud_file",
        params={"path": "team.txt"},
        headers=auth,
    )
    _assert_cloud_storage_required(blocked_download, "announcement_missing")


def test_team_cloud_file_allows_current_device_bootstrap_announcement(test_env):
    client = test_env["client"]
    backend = test_env["backend"]
    minio = test_env["minio"]
    playground_dir = test_env["playground_dir"]

    alice_hex = backend._find_participant("alice")[0].name
    Provisioning.create_team(playground_dir, alice_hex, "ProjectX")
    nts_session = _open_session(client, mode="passthrough")
    storage_id = _register_cloud(backend, nts_session, minio)
    team_session_hex = _open_session(client, team="ProjectX")
    team_session = backend._lookup_session(team_session_hex)
    Provisioning.add_berth_cloud_allocation_by_berth_id(
        playground_dir,
        team_session.participant_id.hex(),
        team_session.berth_id,
        storage_id,
    )
    auth = {"Authorization": f"Bearer {team_session_hex}"}
    setup = client.post("/cloud/setup", headers=auth)
    assert setup.status_code == 200
    publish_storage_announcement_for_session(backend, team_session_hex)

    team_db = (
        pathlib.Path(playground_dir)
        / "Participants"
        / team_session.participant_id.hex()
        / "ProjectX"
        / "Sync"
        / "core.db"
    )
    with sqlite3.connect(str(team_db)) as conn:
        conn.execute("DELETE FROM key_certificate")
        conn.commit()

    resp = client.post(
        "/cloud_file",
        json={
            "path": "bootstrap.txt",
            "data": base64.b64encode(b"accepted-before-trust").decode(),
        },
        headers=auth,
    )

    assert resp.status_code == 200


def _insert_synthetic_rotated_team_device_key(
    playground_dir, participant_hex, team_id
):
    # Synthetic stand-in for a real device-key rotation: insert a second
    # team_device_key row whose created_at is strictly later than every
    # existing row's, so _current_team_device_public_key picks it as the
    # "current" key. No real Manager rotation primitive exists yet
    # (see PLAN.md follow-up); a direct connection is used so foreign
    # keys stay off and the synthetic device_id does not need a
    # matching user_device row.
    db_path = note_to_self_sync_db_path(playground_dir, participant_hex)
    with sqlite3.connect(str(db_path)) as conn:
        row = conn.execute(
            """
            SELECT created_at FROM team_device_key
            WHERE team_id = ?
            ORDER BY created_at DESC, device_id DESC
            LIMIT 1
            """,
            (team_id,),
        ).fetchone()
        assert row is not None, "expected an initial team_device_key row (K1)"
        previous_created_at = datetime.fromisoformat(row[0])
        rotated_created_at = (
            previous_created_at + timedelta(seconds=1)
        ).isoformat()
        conn.execute(
            """
            INSERT INTO team_device_key (
                team_id, device_id, public_key, created_at
            ) VALUES (?, ?, ?, ?)
            """,
            (team_id, uuid7(), b"rotated-public-key-stub", rotated_created_at),
        )
        conn.commit()


def test_team_cloud_file_bootstrap_allowance_rejects_rotated_signer(test_env):
    # Micro test pinning the rotation discriminant of the own-storage
    # bootstrap allowance: an announcement signed by a no-longer-current
    # team-device key must NOT satisfy _has_current_device_storage_announcement,
    # even when the trusted selection is "missing".
    #
    # Sanity-check expectation (per PLAN.md): removing the synthetic K2
    # insert below should make this test fail with 200 instead of 409,
    # confirming the rotation step is what discriminates this case from
    # the positive-allowance test above.
    client = test_env["client"]
    backend = test_env["backend"]
    minio = test_env["minio"]
    playground_dir = test_env["playground_dir"]

    alice_hex = backend._find_participant("alice")[0].name
    Provisioning.create_team(playground_dir, alice_hex, "ProjectX")
    nts_session = _open_session(client, mode="passthrough")
    storage_id = _register_cloud(backend, nts_session, minio)
    team_session_hex = _open_session(client, team="ProjectX")
    team_session = backend._lookup_session(team_session_hex)
    Provisioning.add_berth_cloud_allocation_by_berth_id(
        playground_dir,
        team_session.participant_id.hex(),
        team_session.berth_id,
        storage_id,
    )
    auth = {"Authorization": f"Bearer {team_session_hex}"}
    setup = client.post("/cloud/setup", headers=auth)
    assert setup.status_code == 200

    # Publish the announcement first — it is signed by K1, the initial
    # team_device_key generated for this team.
    publish_storage_announcement_for_session(backend, team_session_hex)

    # Synthetic rotation: insert K2 with a strictly later created_at, so
    # the existing K1-signed announcement no longer matches the current
    # key returned by _current_team_device_public_key.
    _insert_synthetic_rotated_team_device_key(
        playground_dir,
        team_session.participant_id.hex(),
        team_session.team_id,
    )

    # Drop trusted selection so the bootstrap allowance is the only
    # remaining path that could accept the K1-signed announcement.
    team_db = (
        pathlib.Path(playground_dir)
        / "Participants"
        / team_session.participant_id.hex()
        / "ProjectX"
        / "Sync"
        / "core.db"
    )
    with sqlite3.connect(str(team_db)) as conn:
        conn.execute("DELETE FROM key_certificate")
        conn.commit()

    resp = client.post(
        "/cloud_file",
        json={
            "path": "bootstrap.txt",
            "data": base64.b64encode(b"should-be-rejected-after-rotation").decode(),
        },
        headers=auth,
    )

    _assert_cloud_storage_required(resp, "announcement_missing")


def test_cloud_setup_is_not_blocked_by_missing_announcement(test_env):
    client = test_env["client"]
    backend = test_env["backend"]
    minio = test_env["minio"]
    playground_dir = test_env["playground_dir"]

    alice_hex = backend._find_participant("alice")[0].name
    Provisioning.create_team(playground_dir, alice_hex, "ProjectX")
    nts_session = _open_session(client, mode="passthrough")
    storage_id = _register_cloud(backend, nts_session, minio)
    team_session_hex = _open_session(client, team="ProjectX")
    team_session = backend._lookup_session(team_session_hex)
    Provisioning.add_berth_cloud_allocation_by_berth_id(
        playground_dir,
        team_session.participant_id.hex(),
        team_session.berth_id,
        storage_id,
    )

    resp = client.post(
        "/cloud/setup",
        headers={"Authorization": f"Bearer {team_session_hex}"},
    )

    assert resp.status_code == 200
    assert resp.json()["status"] == "materialized"


def test_a_bucket_is_set_up_once_and_again_when_asked(test_env, monkeypatch):
    client, backend = test_env["client"], test_env["backend"]
    session_hex, ss_session, _storage_id = _core_berth_allocation_setup(test_env)
    headers = {"Authorization": f"Bearer {session_hex}"}
    set_up = []
    real = SmallSeaS3Adapter.ensure_bucket_public
    refusing = [True]

    def ensure(adapter):
        set_up.append(adapter.bucket_name)
        if refusing[0]:
            raise ClientError({"Error": {"Code": "AccessDenied"}}, "CreateBucket")
        real(adapter)

    monkeypatch.setattr(SmallSeaS3Adapter, "ensure_bucket_public", ensure)

    def read():
        return client.get("/cloud_file", params={"path": "absent.txt"}, headers=headers).status_code

    assert read() == read() == 409
    assert len(set_up) == 2  # A failure is not remembered.
    refusing[0] = False
    set_up.clear()
    assert [read() for _ in range(3)] == [404] * 3
    assert len(set_up) == 1

    # Someone deletes the bucket: explicit setup brings it back.
    backend._make_storage_adapter(ss_session).s3.delete_bucket(Bucket=set_up[0])
    assert read() != 404
    assert client.post("/cloud/setup", headers=headers).status_code == 200
    assert len(set_up) == 2 and read() == 404

    _replace_allocation(test_env, ss_session)
    read(), read()
    assert len(set_up) == 3


def test_no_allocation_session_returns_cloud_location_missing(test_env):
    client = test_env["client"]
    minio = test_env["minio"]

    # The test fixture creates the participant's NoteToSelf team; this session
    # intentionally has cloud storage configured but no berth allocation.
    session_hex = _open_session(client)
    _register_cloud(test_env["backend"], session_hex, minio)

    resp = client.get(
        "/cloud_file",
        params={"path": "missing.txt"},
        headers={"Authorization": f"Bearer {session_hex}"},
    )

    _assert_cloud_storage_required(resp, "cloud_location_missing")


def test_missing_credentials_return_cloud_credentials_missing(test_env):
    client = test_env["client"]
    backend = test_env["backend"]
    playground_dir = test_env["playground_dir"]

    session_hex = _open_session(client)
    ss_session = backend._lookup_session(session_hex)
    storage_id = Provisioning.add_cloud_storage(
        playground_dir,
        ss_session.participant_id.hex(),
        protocol="s3",
        url="http://example.invalid",
    )
    Provisioning.add_berth_cloud_allocation_by_berth_id(
        playground_dir,
        ss_session.participant_id.hex(),
        ss_session.berth_id,
        storage_id,
    )

    resp = client.post(
        "/cloud/setup",
        headers={"Authorization": f"Bearer {session_hex}"},
    )

    _assert_cloud_storage_required(resp, "cloud_credentials_missing")


def test_a_drive_berth_set_up_with_generated_ids_round_trips_objects(test_env):
    """Allocation with IDs from the Hub, setup, an upload, and reads by the owner and a teammate."""
    import respx
    from fake_google_drive import FakeDrive

    client = test_env["client"]
    backend = test_env["backend"]
    playground_dir = test_env["playground_dir"]
    session_hex = _open_session(client, mode="encrypted")
    auth = {"Authorization": f"Bearer {session_hex}"}
    ss_session = backend._lookup_session(session_hex)
    participant_hex = ss_session.participant_id.hex()
    storage_id = Provisioning.add_cloud_storage(
        playground_dir,
        participant_hex,
        protocol="gdrive",
        url="https://www.googleapis.com/drive/v3",
        access_token="already-fresh",
        token_expiry=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
    )
    with pytest.raises(Provisioning.DriveIdsRequired):
        Provisioning.add_berth_cloud_allocation_by_berth_id(
            playground_dir, participant_hex, ss_session.berth_id, storage_id
        )

    drive = FakeDrive()
    with respx.mock(assert_all_called=False) as router:
        router.route(host="testserver").pass_through()
        drive.install(router)
        resp = client.post(f"/manager/cloud_storage/{storage_id}/drive_ids", headers=auth)
        assert resp.status_code == 200
        ids = resp.json()
        allocation = Provisioning.add_berth_cloud_allocation_by_berth_id(
            playground_dir, participant_hex, ss_session.berth_id, storage_id,
            drive_ids={"cloud_storage_id": storage_id, **ids},
        )
        assert allocation["location"] == ids["folder_id"]

        greeting = {"path": "greeting.txt", "data": base64.b64encode(b"hello").decode()}
        resp = client.post("/cloud_file", json=greeting, headers=auth)
        _assert_cloud_storage_required(resp, "cloud_setup_incomplete")

        resp = client.post("/cloud/setup", headers=auth)
        assert resp.status_code == 200
        assert set(drive.files) == {ids["folder_id"], ids["index_file_id"]}
        read_url = Provisioning.get_berth_cloud_allocation_for_berth(
            playground_dir, participant_hex, ss_session.berth_id
        )["read_url"]
        assert ids["index_file_id"] in read_url

        resp = client.post("/cloud_file", json=greeting, headers=auth)
        assert resp.status_code == 200 and resp.json()["ok"]
        resp = client.get("/cloud_file", params={"path": "greeting.txt"}, headers=auth)
        assert resp.content == b"hello"

        ok, published, _ = backend._download_from_route(
            "gdrive", read_url, "greeting.txt", "Peer download"
        )
        assert ok and b"hello" not in published


def test_drive_ids_report_a_failed_token_refresh_as_a_materialization_failure(test_env):
    import httpx
    import respx

    client = test_env["client"]
    session_hex = _open_session(client, mode="encrypted")
    participant_hex = test_env["backend"]._lookup_session(session_hex).participant_id.hex()
    storage_id = Provisioning.add_cloud_storage(
        test_env["playground_dir"], participant_hex, protocol="gdrive",
        url="https://www.googleapis.com/drive/v3", client_id="c", client_secret="s",
        refresh_token="r", access_token="stale",
        token_expiry=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
    )
    with respx.mock(assert_all_called=False) as router:
        router.route(host="testserver").pass_through()
        router.post("https://oauth2.googleapis.com/token").mock(
            side_effect=httpx.ConnectError("simulated: offline"))
        resp = client.post(
            f"/manager/cloud_storage/{storage_id}/drive_ids",
            headers={"Authorization": f"Bearer {session_hex}"},
        )
    assert resp.status_code == 409
    assert resp.json() == {"error": "cloud_storage_required", "reason": "cloud_materialization_failed",
                           "failed_operation": "RefreshToken", "provider_code": "ConnectError"}


def test_drive_ids_are_only_for_drive_accounts(test_env):
    client = test_env["client"]
    session_hex = _open_session(client)
    storage_id = _register_cloud(test_env["backend"], session_hex, test_env["minio"])
    resp = client.post(
        f"/manager/cloud_storage/{storage_id}/drive_ids",
        headers={"Authorization": f"Bearer {session_hex}"},
    )
    assert resp.status_code == 400


def test_materialization_failure_returns_cloud_materialization_failed(
    test_env, monkeypatch
):
    class FailedMaterializationAdapter:
        def enable_public_reads(self):
            return None

        def materialize(self):
            return MaterializationOutcome("failed")

    client = test_env["client"]
    backend = test_env["backend"]
    playground_dir = test_env["playground_dir"]

    session_hex = _open_session(client)
    storage_id = _register_cloud(backend, session_hex, test_env["minio"])
    ss_session = backend._lookup_session(session_hex)
    Provisioning.add_berth_cloud_allocation_by_berth_id(
        playground_dir,
        ss_session.participant_id.hex(),
        ss_session.berth_id,
        storage_id,
    )
    monkeypatch.setattr(
        backend,
        "_make_storage_adapter_from_record",
        lambda _session, _cloud: FailedMaterializationAdapter(),
    )

    resp = client.post(
        "/cloud/setup",
        headers={"Authorization": f"Bearer {session_hex}"},
    )

    _assert_cloud_storage_required(resp, "cloud_materialization_failed")


class _PolicyRefusingS3:
    """Creates buckets but refuses public bucket policies, like Backblaze B2."""

    def __init__(self, acl_code=None):
        self.acl_code = acl_code
        self.acls = []

    def create_bucket(self, Bucket):
        pass

    def put_bucket_policy(self, Bucket, Policy):
        from botocore.exceptions import ClientError

        raise ClientError({"Error": {"Code": "AccessDenied"}}, "PutBucketPolicy")

    def put_bucket_acl(self, Bucket, ACL):
        from botocore.exceptions import ClientError

        if self.acl_code:
            raise ClientError({"Error": {"Code": self.acl_code}}, "PutBucketAcl")
        self.acls.append(ACL)


def _setup_with_s3_client(test_env, monkeypatch, s3):
    from small_sea_hub.adapters.s3 import SmallSeaS3Adapter

    client = test_env["client"]
    backend = test_env["backend"]
    session_hex = _open_session(client)
    storage_id = _register_cloud(backend, session_hex, test_env["minio"])
    ss_session = backend._lookup_session(session_hex)
    Provisioning.add_berth_cloud_allocation_by_berth_id(
        test_env["playground_dir"],
        ss_session.participant_id.hex(),
        ss_session.berth_id,
        storage_id,
    )
    monkeypatch.setattr(
        backend,
        "_make_storage_adapter_from_record",
        lambda _session, cloud: SmallSeaS3Adapter(s3, cloud.location),
    )
    return client.post("/cloud/setup", headers={"Authorization": f"Bearer {session_hex}"})


def test_refused_bucket_policy_falls_back_to_public_read_acl(test_env, monkeypatch):
    s3 = _PolicyRefusingS3()

    resp = _setup_with_s3_client(test_env, monkeypatch, s3)

    assert resp.status_code == 200
    assert s3.acls == ["public-read"]


def test_materialization_failure_names_the_refused_s3_operation(test_env, monkeypatch):
    resp = _setup_with_s3_client(
        test_env, monkeypatch, _PolicyRefusingS3(acl_code="AccessControlListNotSupported")
    )

    assert resp.status_code == 409
    assert resp.json() == {
        "error": "cloud_storage_required",
        "reason": "cloud_materialization_failed",
        "failed_operation": "PutBucketAcl",
        "provider_code": "AccessControlListNotSupported",
    }


def test_materialized_with_locator_rebuilds_before_storage_op(test_env, monkeypatch):
    uploads = []

    class LocatorAdapter:
        def __init__(self, location):
            self.location = location

        def enable_public_reads(self):
            return None

        def materialize(self):
            if self.location == "pending-provider-locator":
                return MaterializationOutcome(
                    "materialized_with_locator",
                    "provider-final-locator",
                )
            return MaterializationOutcome("materialized")

        def upload_overwrite(self, path, data):
            uploads.append((self.location, path, data))
            return True, "fake-etag", "Object updated successfully"

    client = test_env["client"]
    backend = test_env["backend"]
    playground_dir = test_env["playground_dir"]

    session_hex = _open_session(client, mode="encrypted")
    storage_id = _register_cloud(backend, session_hex, test_env["minio"])
    ss_session = backend._lookup_session(session_hex)
    Provisioning.add_berth_cloud_allocation_by_berth_id(
        playground_dir,
        ss_session.participant_id.hex(),
        ss_session.berth_id,
        storage_id,
        location="pending-provider-locator",
    )
    monkeypatch.setattr(
        backend,
        "_make_storage_adapter_from_record",
        lambda _session, cloud: LocatorAdapter(cloud.location),
    )

    resp = client.post(
        "/cloud_file",
        json={"path": "locator.txt", "data": base64.b64encode(b"hello").decode()},
        headers={"Authorization": f"Bearer {session_hex}"},
    )

    assert resp.status_code == 200
    assert [(location, path) for location, path, _ in uploads] == [
        ("provider-final-locator", "locator.txt")
    ]
    allocation = Provisioning.get_berth_cloud_allocation_for_berth(
        playground_dir,
        ss_session.participant_id.hex(),
        ss_session.berth_id,
    )
    assert allocation["location"] == "provider-final-locator"


def test_locator_writeback_race_returns_cloud_allocation_conflict(
    test_env, monkeypatch
):
    class RacingLocatorAdapter:
        def enable_public_reads(self):
            return None

        def materialize(self):
            return MaterializationOutcome(
                "materialized_with_locator",
                "provider-final-locator",
            )

        def upload_overwrite(self, path, data):
            raise AssertionError("race test should stop at /cloud/setup")

    client = test_env["client"]
    backend = test_env["backend"]
    playground_dir = test_env["playground_dir"]

    session_hex = _open_session(client)
    storage_id = _register_cloud(backend, session_hex, test_env["minio"])
    ss_session = backend._lookup_session(session_hex)
    Provisioning.add_berth_cloud_allocation_by_berth_id(
        playground_dir,
        ss_session.participant_id.hex(),
        ss_session.berth_id,
        storage_id,
        location="pending-provider-locator",
    )

    def write_conflicting_location(
        participant_hex, allocation_id, expected, new, *, cloud_storage_id=None
    ):
        db_path = note_to_self_sync_db_path(playground_dir, participant_hex)
        with sqlite3.connect(db_path) as conn:
            cur = conn.execute(
                "UPDATE berth_cloud_allocation SET location = ? WHERE id = ?",
                ("different-provider-locator", allocation_id),
            )
            assert cur.rowcount == 1
            conn.commit()
            row = conn.execute(
                "SELECT location FROM berth_cloud_allocation WHERE id = ?",
                (allocation_id,),
            ).fetchone()
        assert row is not None
        assert row[0] == "different-provider-locator"
        return False

    monkeypatch.setattr(
        backend,
        "_make_storage_adapter_from_record",
        lambda _session, _cloud: RacingLocatorAdapter(),
    )
    monkeypatch.setattr(backend, "_writeback_locator", write_conflicting_location)

    resp = client.post(
        "/cloud/setup",
        headers={"Authorization": f"Bearer {session_hex}"},
    )

    _assert_cloud_storage_required(resp, "cloud_allocation_conflict")


def test_no_cloud_team_creation_leaves_storage_missing(test_env):
    client = test_env["client"]
    backend = test_env["backend"]
    playground_dir = test_env["playground_dir"]
    alice_hex = _participant_hex(backend)

    team_result = Provisioning.create_team(playground_dir, alice_hex, "ProjectX")
    assert (
        Provisioning.get_berth_cloud_allocation_for_berth(
            playground_dir,
            alice_hex,
            team_result["berth_id_hex"],
        )
        is None
    )

    session_hex = _open_session(client, team="ProjectX")
    resp = client.post(
        "/cloud_file",
        json={"path": "team.txt", "data": base64.b64encode(b"hello").decode()},
        headers={"Authorization": f"Bearer {session_hex}"},
    )

    _assert_cloud_storage_required(resp, "cloud_location_missing")


def test_only_a_confirmed_missing_object_is_404(test_env):
    """Cod Sync reads 404 as "the store is empty", so nothing else may be one.

    A provider read that failed leaves the object's existence unknown; a client
    that took that for absence would conclude a published chain never existed.
    """
    client = test_env["client"]
    minio = test_env["minio"]
    playground_dir = test_env["playground_dir"]

    session_hex = _open_session(client)
    storage_id = _register_cloud(test_env["backend"], session_hex, minio)
    ss_session = test_env["backend"]._lookup_session(session_hex)
    allocation = Provisioning.add_berth_cloud_allocation_by_berth_id(
        playground_dir,
        ss_session.participant_id.hex(),
        ss_session.berth_id,
        storage_id,
    )
    _create_bucket(minio, allocation["location"])
    auth = {"Authorization": f"Bearer {session_hex}"}
    publish_storage_announcement_for_session(test_env["backend"], session_hex)

    # An object that is genuinely not there.
    resp = client.get("/cloud_file", params={"path": "no-such-object"}, headers=auth)
    assert resp.status_code == 404

    # The same request against a bucket the provider cannot serve.
    backend = test_env["backend"]
    real_adapter = backend._make_materialized_storage_adapter

    def broken_bucket(*args, **kwargs):
        adapter = real_adapter(*args, **kwargs)
        adapter.bucket_name = "no-such-bucket-anywhere"
        return adapter

    backend._make_materialized_storage_adapter = broken_bucket
    try:
        resp = client.get(
            "/cloud_file", params={"path": "no-such-object"}, headers=auth
        )
    finally:
        backend._make_materialized_storage_adapter = real_adapter

    assert resp.status_code != 404
    assert resp.json()["error"] == "cloud_provider_failure"


def test_an_unauthenticated_download_is_not_absence(test_env):
    client = test_env["client"]
    resp = client.get(
        "/cloud_file",
        params={"path": "anything"},
        headers={"Authorization": "Bearer " + "00" * 16},
    )
    assert resp.status_code != 404


# --------------------------------------------------------------------------- #
# Allocation generation (issue #208)
#
# The Manager may replace a berth's allocation while a provider call is in
# flight. Materialization success has to prove it belongs to the generation and
# account it started against; a location string alone does not prove it.
# --------------------------------------------------------------------------- #


def _core_berth_allocation_setup(test_env):
    client = test_env["client"]
    backend = test_env["backend"]
    session_hex = _open_session(client)
    storage_id = _register_cloud(backend, session_hex, test_env["minio"])
    ss_session = backend._lookup_session(session_hex)
    Provisioning.add_berth_cloud_allocation_by_berth_id(
        test_env["playground_dir"],
        ss_session.participant_id.hex(),
        ss_session.berth_id,
        storage_id,
        location="pending-provider-locator",
    )
    return session_hex, ss_session, storage_id


def _replace_allocation(test_env, ss_session, *, location=None, cloud_storage_id=None):
    """Stand in for a Manager-side allocation replacement mid-flight."""
    participant_hex = ss_session.participant_id.hex()
    allocation, reason = Provisioning.resolve_berth_cloud_allocation_intent(
        test_env["playground_dir"],
        participant_hex,
        ss_session.berth_id,
        cloud_storage_id_hex=cloud_storage_id,
        new_location=True,
    )
    assert reason is None
    if location is not None:
        db_path = note_to_self_sync_db_path(test_env["playground_dir"], participant_hex)
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                "UPDATE berth_cloud_allocation SET location = ? WHERE id = ?",
                (location, bytes.fromhex(allocation["id"])),
            )
            conn.commit()
    return allocation


def test_a_superseded_allocation_fails_a_plain_materialization(test_env, monkeypatch):
    client = test_env["client"]
    backend = test_env["backend"]
    session_hex, ss_session, _storage_id = _core_berth_allocation_setup(test_env)

    class ReplacingAdapter:
        def enable_public_reads(self):
            return None

        def materialize(self):
            _replace_allocation(test_env, ss_session)
            return MaterializationOutcome("materialized")

    monkeypatch.setattr(
        backend,
        "_make_storage_adapter_from_record",
        lambda _session, _cloud: ReplacingAdapter(),
    )

    resp = client.post(
        "/cloud/setup", headers={"Authorization": f"Bearer {session_hex}"}
    )

    # No locator to write back, so nothing else would have caught this.
    _assert_cloud_storage_required(resp, "cloud_allocation_conflict")


def test_a_stale_locator_cannot_claim_a_replacement_at_the_same_location(
    test_env, monkeypatch
):
    """Textual equality is not identity.

    Contrived on purpose -- it needs a provider-issued locator to collide with
    a freshly generated name -- but it is what separates checking the location
    from checking the generation.
    """
    client = test_env["client"]
    backend = test_env["backend"]
    session_hex, ss_session, _storage_id = _core_berth_allocation_setup(test_env)
    final_location = "provider-final-locator"

    class ReplacingLocatorAdapter:
        def enable_public_reads(self):
            return None

        def materialize(self):
            _replace_allocation(test_env, ss_session, location=final_location)
            return MaterializationOutcome("materialized_with_locator", final_location)

    monkeypatch.setattr(
        backend,
        "_make_storage_adapter_from_record",
        lambda _session, _cloud: ReplacingLocatorAdapter(),
    )

    resp = client.post(
        "/cloud/setup", headers={"Authorization": f"Bearer {session_hex}"}
    )

    _assert_cloud_storage_required(resp, "cloud_allocation_conflict")


def test_lost_race_recovery_requires_the_same_account(test_env, monkeypatch):
    client = test_env["client"]
    backend = test_env["backend"]
    session_hex, ss_session, _storage_id = _core_berth_allocation_setup(test_env)
    second_storage_id = Provisioning.add_cloud_storage(
        backend.root_dir,
        ss_session.participant_id.hex(),
        protocol="s3",
        url=test_env["minio"]["endpoint"] + "/second",
        access_key=test_env["minio"]["access_key"],
        secret_key=test_env["minio"]["secret_key"],
    )
    final_location = "provider-final-locator"

    class ReplacingLocatorAdapter:
        def enable_public_reads(self):
            return None

        def materialize(self):
            _replace_allocation(
                test_env,
                ss_session,
                location=final_location,
                cloud_storage_id=second_storage_id,
            )
            return MaterializationOutcome("materialized_with_locator", final_location)

    monkeypatch.setattr(
        backend,
        "_make_storage_adapter_from_record",
        lambda _session, _cloud: ReplacingLocatorAdapter(),
    )

    resp = client.post(
        "/cloud/setup", headers={"Authorization": f"Bearer {session_hex}"}
    )

    # Same location string, different account: not the row we materialized.
    _assert_cloud_storage_required(resp, "cloud_allocation_conflict")


def test_hub_own_storage_accepts_a_repaired_and_a_replaced_allocation(test_env):
    """The Hub's own-storage gate follows the Manager's route, both ways.

    A repaired announcement reopens this device's own cloud I/O, and a
    replacement closes it until the new route is published -- the accepted gap
    an established teammate retries through.
    """
    client = test_env["client"]
    backend = test_env["backend"]
    playground_dir = test_env["playground_dir"]

    alice_hex = backend._find_participant("alice")[0].name
    Provisioning.create_team(playground_dir, alice_hex, "ProjectX")
    nts_session = _open_session(client, mode="passthrough")
    storage_id = _register_cloud(backend, nts_session, test_env["minio"])
    session_hex = _open_session(client, team="ProjectX")
    ss_session = backend._lookup_session(session_hex)
    auth = {"Authorization": f"Bearer {session_hex}"}
    Provisioning.add_berth_cloud_allocation_by_berth_id(
        playground_dir,
        ss_session.participant_id.hex(),
        ss_session.berth_id,
        storage_id,
    )

    def _publish_and_round_trip(payload):
        assert client.post("/cloud/setup", headers=auth).status_code == 200
        publish_storage_announcement_for_session(backend, session_hex)
        upload = client.post(
            "/cloud_file",
            json={"path": "core.txt", "data": base64.b64encode(payload).decode()},
            headers=auth,
        )
        assert upload.status_code == 200, upload.text
        download = client.get("/cloud_file", params={"path": "core.txt"}, headers=auth)
        assert download.status_code == 200
        return download.content

    assert _publish_and_round_trip(b"first") == b"first"

    team_db = (
        pathlib.Path(playground_dir)
        / "Participants"
        / ss_session.participant_id.hex()
        / "ProjectX"
        / "Sync"
        / "core.db"
    )
    with sqlite3.connect(str(team_db)) as conn:
        conn.execute("DELETE FROM teammate_berth_storage_announcement")
        conn.commit()
    _assert_cloud_storage_required(
        client.get("/cloud_file", params={"path": "core.txt"}, headers=auth),
        "announcement_missing",
    )
    assert _publish_and_round_trip(b"repaired") == b"repaired"

    replacement, reason = Provisioning.resolve_berth_cloud_allocation_intent(
        playground_dir,
        ss_session.participant_id.hex(),
        ss_session.berth_id,
        new_location=True,
    )
    assert reason is None
    _assert_cloud_storage_required(
        client.post(
            "/cloud_file",
            json={"path": "core.txt", "data": base64.b64encode(b"gap").decode()},
            headers=auth,
        ),
        "announcement_missing",
    )

    # A new location is a new empty bucket: this operation publishes a route,
    # it does not carry existing data across.
    assert _publish_and_round_trip(b"replaced") == b"replaced"
    assert _read_bucket_object(
        test_env["minio"], replacement["location"], "core.txt"
    ) == b"replaced"
