"""Micro tests for the protected read entry points.

Real provisioning, real sessions, real crypto, real HTTP. Only placement and
provider I/O are substituted, so the bytes a route receives can be swapped the
way a misbehaving or compromised provider would swap them. The publication
check itself is never mocked out.

Transcript details belong to the shared boundary tests; what these check is
that each entry point resolves the right context and the right expected
publisher, and that a refusal reaches the client as a refusal.
"""

import anyio
import base64
import functools
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from cod_sync.store import LocalFolderStore as AsyncLocalFolderStore
from cod_sync.repo import Repo
from cod_sync.store import PublicationPendingError
from fastapi.testclient import TestClient

from small_sea_hub import backend as backend_module
from small_sea_hub.backend import SmallSeaBackend
from small_sea_hub.server import app
from small_sea_manager import provisioning as p
from small_sea_manager import upload_key_delivery
from small_sea_note_to_self.db import device_local_db_path
from wrasse_trust.keys import ProtectionLevel, generate_key_pair
from test_support import announce_core_route, async_hub_client, fetch_main, hand_over_upload_key, link_device, publish_main

OBJECT_PATH = "chains/latest-link.yaml"
OTHER_PATH = "chains/other-link.yaml"


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch):
    """Keep disposable provisioning repos independent of personal Git settings."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Publication tests")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "tests@example.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Publication tests")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "tests@example.invalid")
    monkeypatch.setenv(
        "PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    )


def owners(db_path):
    with sqlite3.connect(db_path) as conn:
        return dict(conn.execute("SELECT device_key_id, teammate_id FROM team_device"))


@pytest.fixture()
def team(tmp_path):
    """Real team creation and admission over a local folder.

    Alice is the inviter; Bob has fetched the proposal snapshot but his own
    accepted ownership row has not reached it yet, which is the ordinary
    intermediate state of admission rather than a broken projection.
    """
    cloud = tmp_path / "cloud"
    cloud.mkdir()
    alice = p.create_new_participant(tmp_path, "Alice")
    bob = p.create_new_participant(tmp_path, "Bob")
    p.add_cloud_storage(tmp_path, alice, protocol="localfolder", url=str(cloud))
    created = p.create_team(tmp_path, alice, "ProjectX")
    announce_core_route(tmp_path, alice, "ProjectX")
    p.register_app_for_participant(tmp_path, alice, "OtherApp")
    p.activate_app_for_team(tmp_path, alice, "ProjectX", "OtherApp")
    token = p.create_invitation(
        tmp_path,
        alice,
        "ProjectX",
        {"protocol": "localfolder", "url": str(cloud)},
        invitee_label="Bob",
    )
    alice_sync = tmp_path / "Participants" / alice / "ProjectX" / "Sync"
    publish_main(Repo(alice_sync / ".git", alice_sync), AsyncLocalFolderStore(str(cloud)))
    acceptance = anyio.run(
        functools.partial(
            p.accept_invitation,
            tmp_path, bob, token, inviter_store=AsyncLocalFolderStore(str(cloud)),
        )
    )
    p.complete_invitation_acceptance(tmp_path, alice, "ProjectX", acceptance)
    hand_over_upload_key(tmp_path, alice, tmp_path, bob, "ProjectX")

    backend = SmallSeaBackend(root_dir=tmp_path)
    team_id = bytes.fromhex(created["team_id_hex"])
    alice_db = alice_sync / "core.db"
    bob_device = p.key_id_from_public(p.get_current_team_device_key(tmp_path, bob, "ProjectX")[1])
    return SimpleNamespace(
        root=tmp_path,
        cloud=cloud,
        backend=backend,
        alice=alice,
        bob=bob,
        team_id=team_id,
        alice_teammate=bytes.fromhex(created["teammate_id_hex"]),
        bob_teammate=owners(alice_db)[bob_device],
        alice_db=alice_db,
        bob_db=tmp_path / "Participants" / bob / "ProjectX" / "Sync" / "core.db",
        bob_device=bob_device,
    )


def open_session(
    env, nickname, team_name="ProjectX", app_name="SmallSeaCollectiveCore", mode=None
):
    pending, pin = env.backend.request_session(
        nickname, app_name, team_name, "Smoke Tests", mode=mode
    )
    return env.backend.confirm_session(pending, pin).hex()


@pytest.fixture()
def routed(team, monkeypatch):
    """Substitute provider I/O only, and record what each route asked for.

    `stored` is the object store the routes read from and write to; a test
    moves bytes between its keys to stand in for a provider serving the wrong
    object.
    """
    env = team
    stored = {}
    requested = []

    def upload_overwrite(path, data):
        stored[path] = data
        return True, "fixture-etag", ""

    def download(path):
        requested.append(path)
        if path not in stored:
            return False, None, SimpleNamespace(absent=True)
        return True, stored[path], "fixture-etag"

    adapter = SimpleNamespace(
        upload_overwrite=upload_overwrite,
        upload_if_match=lambda path, data, etag: upload_overwrite(path, data),
        download=download,
    )
    monkeypatch.setattr(env.backend, "_resolve_berth_cloud_or_raise", lambda s: object())
    monkeypatch.setattr(env.backend, "_require_own_storage_announcement", lambda s, c: None)
    monkeypatch.setattr(
        env.backend, "_make_materialized_storage_adapter", lambda s, c: adapter
    )
    monkeypatch.setattr(
        env.backend,
        "_download_peer_file",
        lambda token, teammate, path, expect_present=False: download(path),
    )
    monkeypatch.setattr(app.state, "backend", env.backend, raising=False)
    env.stored = stored
    env.requested = requested
    env.http = TestClient(app)
    return env


def get(env, token, route, **params):
    return env.http.get(
        route, params=params, headers={"Authorization": f"Bearer {token}"}
    )


def put(env, token, path, data):
    return env.http.post(
        "/cloud_file",
        json={"path": path, "data": base64.b64encode(data).decode()},
        headers={"Authorization": f"Bearer {token}"},
    )


# --- Own reads ---


def test_an_own_read_accepts_only_its_own_object(routed):
    env = routed
    token = open_session(env, "Alice")
    assert put(env, token, OBJECT_PATH, b"Alice's object").status_code == 200
    assert get(env, token, "/cloud_file", path=OBJECT_PATH).status_code == 200

    # The provider serves the same valid publication under a different key.
    env.stored[OTHER_PATH] = env.stored[OBJECT_PATH]
    response = get(env, token, "/cloud_file", path=OTHER_PATH)

    assert response.status_code == 502
    assert response.json()["error"] == "publication_not_authentic"
    assert response.json()["reason"] == "context_mismatch"
    assert "data" not in response.json()


def test_an_own_read_rejects_another_berth_of_the_same_team(routed):
    env = routed
    core = open_session(env, "Alice")
    other_berth = open_session(env, "Alice", app_name="OtherApp")
    assert put(env, core, OBJECT_PATH, b"Alice's Core object").status_code == 200

    response = get(env, other_berth, "/cloud_file", path=OBJECT_PATH)

    assert response.status_code == 502
    assert response.json()["reason"] == "context_mismatch"
    # The control: the berth it was published for still reads it.
    assert get(env, core, "/cloud_file", path=OBJECT_PATH).status_code == 200


def test_exact_logical_path_strings_survive_the_http_boundary(routed):
    env = routed
    token = open_session(env, "Alice")
    paths = [
        "percent%2Fname",
        "percent/name",
        "plus+name",
        "plus name",
        "café",
        "café",
    ]
    for path in paths:
        assert put(env, token, path, f"object at {path}".encode()).status_code == 200
    for path in paths:
        response = get(env, token, "/cloud_file", path=path)
        assert response.status_code == 200
        assert response.content == f"object at {path}".encode()

    # Two strings a provider might treat as aliases are two different objects.
    env.stored["café"] = env.stored["café"]
    assert get(env, token, "/cloud_file", path="café").status_code == 502


# --- Peer reads ---


def test_a_peer_read_expects_the_teammate_the_request_named(routed):
    env = routed
    alice_token = open_session(env, "Alice")
    bob_token = open_session(env, "Bob")
    assert put(env, alice_token, OBJECT_PATH, b"Alice's object").status_code == 200

    accepted = get(
        env,
        bob_token,
        "/peer_cloud_file",
        path=OBJECT_PATH,
        teammate_id=env.alice_teammate.hex(),
    )
    assert accepted.status_code == 200
    assert accepted.content == b"Alice's object"

    # The same bytes, offered as another teammate's publication.
    refused = get(
        env,
        bob_token,
        "/peer_cloud_file",
        path=OBJECT_PATH,
        teammate_id=env.bob_teammate.hex(),
    )
    assert refused.status_code == 502
    assert refused.json()["reason"] == "unexpected_publisher"
    assert "data" not in refused.json()


# --- Retained candidate inspection ---


def test_candidate_inspection_applies_the_own_read_contract(routed, monkeypatch):
    env = routed
    token = open_session(env, "Alice")
    assert put(env, token, OBJECT_PATH, b"Alice's object").status_code == 200

    session = env.backend._lookup_session(token)
    with sqlite3.connect(
        str(env.root / "Participants" / env.alice / "NoteToSelf" / "Sync" / "core.db")
    ) as conn:
        account = conn.execute(
            "SELECT id, protocol, url, client_id, path_metadata FROM cloud_storage"
        ).fetchone()
    route = {
        "allocation_id": (b"\x01" * 16).hex(),
        "cloud_storage_id": account[0].hex(),
        "protocol": account[1],
        "url": account[2],
        "location": "retained-candidate-location",
        "client_id": account[3],
        "path_metadata": account[4],
        "created_at": "2026-01-01T00:00:00+00:00",
    }
    monkeypatch.setattr(
        "small_sea_hub.backend.saved_route_for_candidate",
        lambda conn, berth_id, key: route if key == "candidate-a" else None,
    )
    stored = env.stored
    monkeypatch.setattr(
        env.backend,
        "_make_storage_adapter_from_record",
        lambda s, cloud: SimpleNamespace(
            download=lambda path: (True, stored[path], "fixture-etag")
            if path in stored
            else (False, None, SimpleNamespace(absent=True))
        ),
    )

    # An old physical location, the same logical object: accepted.
    ok, data, _etag = env.backend.inspect_berth_source_candidate(
        token, "candidate-a", OBJECT_PATH
    )
    assert ok and data == b"Alice's object"

    # The same candidate bytes offered as a different object: refused.
    stored[OTHER_PATH] = stored[OBJECT_PATH]
    response = env.http.get(
        "/berth_source/inspect",
        params={"candidate_key": "candidate-a", "path": OTHER_PATH},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 502
    assert response.json()["reason"] == "context_mismatch"
    assert session.mode == "encrypted"


# --- Missing ownership evidence ---


def test_a_new_invitee_waits_for_its_own_accepted_ownership_row(routed):
    env = routed
    bob_token = open_session(env, "Bob")
    alice_token = open_session(env, "Alice")
    assert put(env, bob_token, OBJECT_PATH, b"Bob's object").status_code == 200

    # Bob holds his own key, but his copy of Core doesn't say yet that he was
    # admitted. His own read waits; nothing about it is decided.
    pending = get(env, bob_token, "/cloud_file", path=OBJECT_PATH)
    assert pending.status_code == 409
    assert pending.json()["error"] == "device_ownership_unavailable"

    # Work whose prerequisites are satisfied is not blocked: Bob can still read
    # from the inviter he already recognizes.
    assert put(env, alice_token, OTHER_PATH, b"Alice's object").status_code == 200
    from_inviter = get(
        env,
        bob_token,
        "/peer_cloud_file",
        path=OTHER_PATH,
        teammate_id=env.alice_teammate.hex(),
    )
    assert from_inviter.status_code == 200

    # The evidence arrives. Retrying the same read now succeeds; no automatic
    # synchronization or repair is involved.
    shutil.copyfile(env.alice_db, env.bob_db)
    resolved = get(env, bob_token, "/cloud_file", path=OBJECT_PATH)
    assert resolved.status_code == 200
    assert resolved.content == b"Bob's object"


def test_a_row_in_core_alone_does_not_say_whose_an_upload_is(routed):
    env = routed
    bob_token = open_session(env, "Bob")
    assert put(env, bob_token, OBJECT_PATH, b"Bob's object").status_code == 200

    # The row is true, but nothing traces it to the team's first member.
    _record_ownership(env.bob_db, env.bob_device, env.bob_teammate)
    response = get(env, bob_token, "/cloud_file", path=OBJECT_PATH)

    assert response.status_code == 409
    assert response.json()["error"] == "device_ownership_unavailable"


def test_an_uploaders_owner_is_remembered_until_the_teams_records_change(routed, monkeypatch):
    env = routed
    token = open_session(env, "Alice")
    assert put(env, token, OBJECT_PATH, b"Alice's object").status_code == 200
    asked = []
    trace = backend_module.get_uploader_owners
    monkeypatch.setattr(
        backend_module, "get_uploader_owners", lambda *args: asked.append(args) or trace(*args))

    for _ in range(3):
        assert get(env, token, "/cloud_file", path=OBJECT_PATH).status_code == 200
    assert len(asked) == 1
    with sqlite3.connect(env.alice_db) as conn:
        conn.execute("DELETE FROM key_certificate")
    assert get(env, token, "/cloud_file", path=OBJECT_PATH).status_code == 409


def test_an_upload_is_refused_if_we_cannot_tell_who_was_removed(routed, monkeypatch):
    env = routed
    token = open_session(env, "Alice")
    monkeypatch.setattr(p, "get_authority_anchor", lambda *args: None)

    response = put(env, token, OBJECT_PATH, b"Alice's object")

    assert response.status_code == 409
    assert response.json()["error"] == "authority_anchor_absent"
    assert OBJECT_PATH not in env.stored


def test_the_first_upload_after_a_removal_uses_a_new_key(routed):
    """Even if the Hub's watcher hasn't looked since. Bob's old uploads still open."""
    env = routed
    alice, bob = open_session(env, "Alice", app_name="OtherApp"), open_session(env, "Bob")
    assert put(env, bob, "bobs", b"Bob's object").status_code == 200
    hand_over_upload_key(env.root, env.bob, env.root, env.alice, "ProjectX")

    def key_of(path):
        assert put(env, alice, path, b"Alice's object").status_code == 200
        return json.loads(env.stored[path].split(b"\n", 2)[1])["key"]

    before = key_of("one")
    assert key_of("two") == before
    p.remove_teammate(env.root, env.alice, "ProjectX", env.bob_teammate.hex())
    assert key_of("three") == key_of("four") != before
    assert get(env, open_session(env, "Alice"), "/peer_cloud_file",
               path="bobs", teammate_id=env.bob_teammate.hex()).content == b"Bob's object"


def test_a_removal_during_an_upload_counts_from_the_next_one(routed, monkeypatch):
    env = routed
    alice = open_session(env, "Alice", app_name="OtherApp")
    seal = backend_module.uploads.seal
    before = upload_key_delivery.current_key(env.root, env.alice, "ProjectX").label.hex()

    def remove_then_seal(*args, **kwargs):
        monkeypatch.setattr(backend_module.uploads, "seal", seal)
        p.remove_teammate(env.root, env.alice, "ProjectX", env.bob_teammate.hex())
        return seal(*args, **kwargs)

    monkeypatch.setattr(backend_module.uploads, "seal", remove_then_seal)
    keys = []
    for path in ("during", "after", "later"):
        assert put(env, alice, path, b"Alice's object").status_code == 200
        keys.append(json.loads(env.stored[path].split(b"\n", 2)[1])["key"])
    assert keys[0] == before != keys[1] == keys[2]


# --- NoteToSelf (#270) ---


def test_note_to_self_reaches_storage_only_as_ciphertext(routed):
    """An encrypted NoteToSelf session encrypts under the participant's shared key."""
    env = routed
    token = open_session(env, "Alice", team_name="NoteToSelf", mode="encrypted")
    secret = b"Alice's team list: ProjectX"
    assert put(env, token, OBJECT_PATH, secret).status_code == 200

    stored = env.stored[OBJECT_PATH]
    assert b"ProjectX" not in stored
    assert stored.startswith(b"small-sea/epoch-publication/2\n")
    response = get(env, token, "/cloud_file", path=OBJECT_PATH)
    assert response.status_code == 200
    assert response.content == secret


def test_note_to_self_refuses_an_object_moved_to_another_path(routed):
    env = routed
    token = open_session(env, "Alice", team_name="NoteToSelf", mode="encrypted")
    assert put(env, token, OBJECT_PATH, b"Alice's object").status_code == 200

    env.stored[OTHER_PATH] = env.stored[OBJECT_PATH]
    response = get(env, token, "/cloud_file", path=OTHER_PATH)

    assert response.status_code == 502
    assert response.json()["reason"] == "context_mismatch"
    assert "data" not in response.json()
    # The control: the path it was published for still reads it.
    assert get(env, token, "/cloud_file", path=OBJECT_PATH).status_code == 200


def test_note_to_self_refuses_a_passthrough_write(routed):
    """A passthrough session cannot put plaintext NoteToSelf bytes in storage."""
    env = routed
    passthrough = open_session(env, "Alice", team_name="NoteToSelf", mode="passthrough")

    response = put(env, passthrough, OBJECT_PATH, b"raw bytes")

    assert response.status_code == 403
    assert response.json()["error"] == "note_to_self_requires_encryption"
    assert OBJECT_PATH not in env.stored


def test_note_to_self_refuses_plaintext_through_an_encrypted_session(routed):
    """Raw bytes are refused, not quietly handed back as if decrypted."""
    env = routed
    # The Hub no longer writes these, but a provider can still hold them.
    env.stored[OBJECT_PATH] = b"raw bytes"

    encrypted = open_session(env, "Alice", team_name="NoteToSelf", mode="encrypted")
    refused = get(env, encrypted, "/cloud_file", path=OBJECT_PATH)

    assert refused.status_code == 502
    assert refused.json()["reason"] == "unreadable_envelope"
    assert "data" not in refused.json()


def test_note_to_self_without_a_key_refuses_to_publish(routed):
    env = routed
    token = open_session(env, "Alice", team_name="NoteToSelf", mode="encrypted")
    with sqlite3.connect(device_local_db_path(env.root, env.alice)) as conn:
        conn.execute("DELETE FROM note_to_self_epoch_key")

    response = put(env, token, OBJECT_PATH, b"Alice's object")

    assert response.status_code == 409
    assert response.json()["error"] == "epoch_key_unavailable"
    assert OBJECT_PATH not in env.stored


def _record_ownership(core_db, device_key_id, teammate_id):
    """Stand in for the accepted admission evidence reaching a local snapshot."""
    with sqlite3.connect(str(core_db)) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO team_device "
            "(device_key_id, teammate_id, public_key, created_at) "
            "VALUES (?, ?, ?, ?)",
            (device_key_id, teammate_id, b"unused-here", "2026-01-01T00:00:00+00:00"),
        )
        conn.commit()


# --- Newcomer and pre-join history (#280) ---


def test_a_newcomers_cod_sync_fetch_reads_a_link_published_before_it_joined(routed):
    # The end of #280 through the Hub: Alice's key opens everything she uploaded with it.
    from cod_sync.store import PeerSmallSeaStore, SmallSeaStore

    env = routed
    alice_token = open_session(env, "Alice")
    bob_token = open_session(env, "Bob")

    work = env.root / "alice-work"
    work.mkdir()
    repo = Repo.init(work / ".git").with_work_tree(work)
    repo.config("user.email", "alice@test")
    repo.config("user.name", "alice")
    alice_store = SmallSeaStore(alice_token, async_hub_client(env.http))

    def publish_commit(name):
        (work / name).write_text(name)
        repo.stage([name])
        repo.commit(f"write {name}")
        publish_main(repo, alice_store)

    publish_commit("before-join.txt")

    # Bob joins now, and collects Alice's key.
    hand_over_upload_key(env.root, env.alice, env.root, env.bob, "ProjectX")

    publish_commit("after-join.txt")

    bob_work = env.root / "bob-work"
    bob_work.mkdir()
    bob_repo = Repo.init(bob_work / ".git").with_work_tree(bob_work)
    bob_store = PeerSmallSeaStore(bob_token, env.alice_teammate.hex(), async_hub_client(env.http))
    fetch_main(bob_repo, bob_store)
    assert bob_repo.has_commit(repo.head())


def test_the_readers_marker_changes_when_someone_may_miss_earlier_uploads(routed):
    """An ordinary app can tell when to upload everything again without seeing keys or devices."""
    env = routed

    def marker(token):
        resp = get(env, token, "/session/readers_marker")
        assert resp.status_code == 200, resp.text
        return resp.json()["readers_marker"]

    token = open_session(env, "Alice", app_name="OtherApp")
    seen = [marker(token)]
    assert put(env, token, OBJECT_PATH, b"something new").status_code == 200
    assert marker(token) == seen[0]

    link_device(env.root, env.alice, "ProjectX", generate_key_pair(ProtectionLevel.DAILY)[1])
    seen.append(marker(token))
    p.remove_teammate(env.root, env.alice, "ProjectX", env.bob_teammate.hex())
    seen.append(marker(token))
    assert len(set(seen)) == 3
    assert marker(token) == seen[-1]

    assert marker(open_session(env, "Alice", app_name="OtherApp", mode="passthrough")) is None
    assert marker(open_session(env, "Alice", team_name="NoteToSelf")) is None
