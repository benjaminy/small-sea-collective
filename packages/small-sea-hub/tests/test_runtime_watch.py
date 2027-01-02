import anyio
import functools
import json
import sqlite3
import threading
import time
from types import SimpleNamespace
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

import small_sea_hub.backend as SmallSea
import small_sea_hub.server as Server
from small_sea_hub.cloud_errors import absent, provider_failure
from cod_sync.store import LocalFolderStore as AsyncLocalFolderStore
from cod_sync.repo import Repo
from small_sea_hub.server import app, _register_session_peers, _run_runtime_reconciliation_for_session
from small_sea_manager import admission_events as AdmissionEvents
from small_sea_manager import provisioning, upload_key_delivery
from small_sea_note_to_self import upload_keys
from small_sea_manager.provisioning import (
    _signed_device_prekey_bundle,
    _team_row,
)
from wrasse_trust.keys import ProtectionLevel, generate_key_pair, key_id_from_public
from test_support import announce_core_route, link_device, publish_main


def _request_and_confirm(client, team="ProjectX", mode="encrypted"):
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
    result = resp.json()
    resp = client.post(
        "/sessions/confirm",
        json={"pending_id": result["pending_id"], "pin": result["pin"]},
    )
    return resp.json()


def _add_same_teammate_linked_device_bundle(root: Path, participant_hex: str, team_name: str):
    linked_device_key, linked_device_private_key = generate_key_pair(ProtectionLevel.DAILY)
    link_device(root, participant_hex, team_name, linked_device_private_key)
    device_key_id = key_id_from_public(linked_device_key.public_key)
    team_id, _teammate_id = _team_row(root, participant_hex, team_name)
    identity = provisioning.generate_identity_key_pair()
    signed_prekey, _signed_prekey_private_key = provisioning.generate_signed_prekey(
        identity.signing_private_key
    )
    one_time_prekeys = provisioning.generate_one_time_prekeys(2)
    bundle = provisioning.build_prekey_bundle(
        participant_id=device_key_id,
        identity=identity,
        signed_prekey=signed_prekey,
        one_time_prekeys=[prekey for prekey, _private in one_time_prekeys],
    )
    signed_bundle = _signed_device_prekey_bundle(
        team_id=team_id,
        device_key_id=device_key_id,
        prekey_bundle=bundle,
        private_key=linked_device_private_key,
        published_at="2026-04-13T00:00:00+00:00",
        generation=1,
    )
    team_db = (
        root / "Participants" / participant_hex / team_name / "Sync" / "core.db"
    )
    with sqlite3.connect(team_db) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO device_prekey_bundle
            (device_key_id, prekey_bundle_json, published_at)
            VALUES (?, ?, ?)
            """,
            (
                device_key_id,
                json.dumps(signed_bundle, sort_keys=True),
                "2026-04-13T00:00:00+00:00",
            ),
        )
        conn.commit()
    return device_key_id


def _push_to_localfolder(repo_dir: Path, cloud_dir: Path):
    publish_main(Repo(repo_dir / ".git", repo_dir), AsyncLocalFolderStore(str(cloud_dir)))


def _create_shared_team_with_bob(root: Path):
    alice_cloud = root / "alice-cloud"
    bob_cloud = root / "bob-cloud"
    alice_cloud.mkdir()
    bob_cloud.mkdir()

    alice_hex = provisioning.create_new_participant(root, "alice")
    bob_hex = provisioning.create_new_participant(root, "bob")
    provisioning.add_cloud_storage(root, alice_hex, protocol="localfolder", url=str(alice_cloud))
    provisioning.add_cloud_storage(root, bob_hex, protocol="localfolder", url=str(bob_cloud))

    provisioning.create_team(root, alice_hex, "ProjectX")
    announce_core_route(root, alice_hex, "ProjectX")
    alice_repo = root / "Participants" / alice_hex / "ProjectX" / "Sync"
    _push_to_localfolder(alice_repo, alice_cloud)

    token_b64 = provisioning.create_invitation(
        root,
        alice_hex,
        "ProjectX",
        {"protocol": "localfolder", "url": str(alice_cloud)},
        invitee_label="Bob",
    )
    _push_to_localfolder(alice_repo, alice_cloud)

    bob_acceptance = anyio.run(
        functools.partial(
            provisioning.accept_invitation,
            root,
            bob_hex,
            token_b64,
            inviter_store=AsyncLocalFolderStore(str(alice_cloud)),
        )
    )
    provisioning.complete_invitation_acceptance(root, alice_hex, "ProjectX", bob_acceptance)
    return alice_hex, bob_hex


def _insert_teammate_linked_device_event(root: Path, observer_hex: str, teammate_hex: str):
    team_id, teammate_teammate_id = provisioning._team_row(root, teammate_hex, "ProjectX")
    teammate_private_key, teammate_public_key = provisioning.get_current_team_device_key(
        root,
        teammate_hex,
        "ProjectX",
    )
    linked_key, linked_private_key = generate_key_pair(ProtectionLevel.DAILY)
    linked_public_key = linked_key.public_key
    cert = provisioning.issue_device_link_cert(
        subject_key=provisioning._participant_key_from_public(linked_public_key),
        issuer_key=provisioning._participant_key_from_public(teammate_public_key),
        issuer_private_key=teammate_private_key,
        team_id=team_id,
        teammate_id=teammate_teammate_id,
        device_signature=provisioning.sign_device_link(linked_private_key, team_id, teammate_teammate_id),
    )
    observer_db_path = root / "Participants" / observer_hex / "ProjectX" / "Sync" / "core.db"
    engine = provisioning._sqlite_engine(observer_db_path)
    try:
        with engine.begin() as conn:
            provisioning._store_team_certificate(conn, cert, issuer_teammate_id=teammate_teammate_id)
            provisioning._upsert_team_device_row(conn, teammate_teammate_id, linked_public_key)
    finally:
        engine.dispose()
    return cert


def test_watcher_reconciliation_uploads_runtime_artifact_once(playground_dir, monkeypatch):
    root = Path(playground_dir)
    backend = SmallSea.SmallSeaBackend(root_dir=playground_dir, sandbox_mode=True)
    alice_hex = provisioning.create_new_participant(playground_dir, "alice")
    provisioning.create_team(playground_dir, alice_hex, "ProjectX")
    linked_device_key_id = _add_same_teammate_linked_device_bundle(root, alice_hex, "ProjectX")
    app.state.backend = backend
    app.state.watched_sessions = {}
    app.state.watched_peers = {}
    app.state.peer_counts = {}
    app.state.peer_signal_events = {}
    app.state.logger = backend.logger
    with TestClient(app) as client:
        session_hex = _request_and_confirm(client)
    _register_session_peers(session_hex)

    uploads = []

    def _fake_upload_runtime_artifact(session_hex_arg, path, data, expected_etag=None):
        uploads.append((session_hex_arg, path, data.decode("utf-8")))
        return True, None, ""

    monkeypatch.setattr(backend, "upload_runtime_artifact", _fake_upload_runtime_artifact)

    anyio.run(_run_runtime_reconciliation_for_session, app, session_hex)
    assert len(uploads) == 1
    assert linked_device_key_id.hex() in uploads[0][1]
    anyio.run(_run_runtime_reconciliation_for_session, app, session_hex)
    assert len(uploads) == 1


def test_watcher_retries_a_failed_runtime_artifact_upload(playground_dir, monkeypatch):
    root = Path(playground_dir)
    backend = SmallSea.SmallSeaBackend(root_dir=playground_dir, sandbox_mode=True)
    alice_hex = provisioning.create_new_participant(playground_dir, "alice")
    provisioning.create_team(playground_dir, alice_hex, "ProjectX")
    linked_device_key_id = _add_same_teammate_linked_device_bundle(root, alice_hex, "ProjectX")
    app.state.backend = backend
    app.state.watched_sessions = {}
    app.state.watched_peers = {}
    app.state.peer_counts = {}
    app.state.peer_signal_events = {}
    app.state.logger = backend.logger
    with TestClient(app) as client:
        session_hex = _request_and_confirm(client)
    _register_session_peers(session_hex)

    uploads = []

    def _fail_twice(session_hex_arg, path, data, expected_etag=None):
        uploads.append(path)
        return (False, None, "offline") if len(uploads) <= 2 else (True, None, "")

    monkeypatch.setattr(backend, "upload_runtime_artifact", _fail_twice)

    # The team DB never changes here, so only the first pass may wake the berth.
    changed = [
        anyio.run(_run_runtime_reconciliation_for_session, app, session_hex) for _ in range(5)
    ]
    assert changed == [True, False, False, False, False]
    assert len(uploads) == 3
    assert all(linked_device_key_id.hex() in path for path in uploads)


def test_a_device_linked_during_an_upload_gets_a_later_reconciliation(playground_dir, monkeypatch):
    root = Path(playground_dir)
    backend = SmallSea.SmallSeaBackend(root_dir=playground_dir, sandbox_mode=True)
    alice_hex = provisioning.create_new_participant(playground_dir, "alice")
    provisioning.create_team(playground_dir, alice_hex, "ProjectX")
    _add_same_teammate_linked_device_bundle(root, alice_hex, "ProjectX")
    app.state.backend = backend
    app.state.watched_sessions = {}
    app.state.watched_peers = {}
    app.state.peer_counts = {}
    app.state.peer_signal_events = {}
    app.state.logger = backend.logger
    with TestClient(app) as client:
        session_hex = _request_and_confirm(client)
    _register_session_peers(session_hex)

    uploads = []
    late_device = []

    def _upload_while_a_device_links(session_hex_arg, path, data, expected_etag=None):
        uploads.append(path)
        if not late_device:
            late_device.append(_add_same_teammate_linked_device_bundle(root, alice_hex, "ProjectX"))
        return True, None, ""

    monkeypatch.setattr(backend, "upload_runtime_artifact", _upload_while_a_device_links)

    anyio.run(_run_runtime_reconciliation_for_session, app, session_hex)
    assert len(uploads) == 1
    anyio.run(_run_runtime_reconciliation_for_session, app, session_hex)
    assert len(uploads) == 2
    assert late_device[0].hex() in uploads[1]


def test_the_hub_notices_a_removal_and_sends_a_new_key_to_those_who_remain(playground_dir, monkeypatch):
    root = Path(playground_dir)
    alice_hex, bob_hex = _create_shared_team_with_bob(root)
    linked_device_key_id = _add_same_teammate_linked_device_bundle(root, alice_hex, "ProjectX")
    backend = SmallSea.SmallSeaBackend(root_dir=playground_dir, sandbox_mode=True)
    app.state.backend = backend
    app.state.watched_sessions = {}
    app.state.watched_peers = {}
    app.state.peer_counts = {}
    app.state.peer_signal_events = {}
    app.state.logger = backend.logger
    with TestClient(app) as client:
        session_hex = _request_and_confirm(client)
    _register_session_peers(session_hex)
    monkeypatch.setattr(backend, "upload_runtime_artifact", lambda *args, **kwargs: (True, None, ""))
    team = (root, alice_hex, "ProjectX")
    local_db = provisioning.device_local_db_path(root, alice_hex)

    def hub_looks():
        return anyio.run(_run_runtime_reconciliation_for_session, app, session_hex)

    def sent():
        with sqlite3.connect(local_db) as conn:
            return dict(conn.execute("SELECT target_device_key_id, contents_id FROM upload_key_delivery"))

    hub_looks()
    before, key = sent(), upload_key_delivery.current_key(*team)
    assert linked_device_key_id in before

    # The removal is all that the Manager records. The Hub makes the key.
    _, bob_teammate_id = _team_row(root, bob_hex, "ProjectX")
    provisioning.remove_teammate(*team, bob_teammate_id)
    hub_looks()
    after, new_key = sent(), upload_key_delivery.current_key(*team)
    assert new_key != key
    assert {target for target in after if after[target] != before.get(target)} == {linked_device_key_id}
    hub_looks()
    assert (sent(), upload_key_delivery.current_key(*team)) == (after, new_key)


def test_a_key_from_our_other_device_is_passed_on(playground_dir, monkeypatch):
    """Only this device's own database changes then, not Core."""
    root = Path(playground_dir)
    alice_hex, _bob_hex = _create_shared_team_with_bob(root)
    linked_device_key_id = _add_same_teammate_linked_device_bundle(root, alice_hex, "ProjectX")
    backend = SmallSea.SmallSeaBackend(root_dir=playground_dir, sandbox_mode=True)
    app.state.backend = backend
    app.state.watched_sessions = {}
    app.state.watched_peers = {}
    app.state.peer_counts = {}
    app.state.peer_signal_events = {}
    app.state.logger = backend.logger
    with TestClient(app) as client:
        session_hex = _request_and_confirm(client)
    _register_session_peers(session_hex)
    uploads = []
    monkeypatch.setattr(backend, "upload_runtime_artifact",
                        lambda _session, path, _payload: uploads.append(path) or (True, None, ""))

    def hub_looks():
        return anyio.run(_run_runtime_reconciliation_for_session, app, session_hex)

    hub_looks()
    hub_looks()
    uploads.clear()
    hub_looks()
    assert uploads == []
    team_id, _ = _team_row(root, alice_hex, "ProjectX")
    with sqlite3.connect(provisioning.device_local_db_path(root, alice_hex)) as conn:
        upload_keys.save_own_keys(conn, team_id, [upload_keys.OwnKey(upload_keys.new_secret(), frozenset())])
    assert hub_looks() is False  # Core is unchanged, so the watched berth isn't woken.
    assert any(linked_device_key_id.hex() in path for path in uploads)


def test_watcher_retries_linked_device_notification_after_missing_adapter(playground_dir, monkeypatch):
    root = Path(playground_dir)
    backend = SmallSea.SmallSeaBackend(root_dir=playground_dir, sandbox_mode=True)
    alice_hex, bob_hex = _create_shared_team_with_bob(root)
    alice_self_teammate_id = provisioning.get_self_in_team(root, alice_hex, "ProjectX")

    app.state.backend = backend
    app.state.watched_sessions = {}
    app.state.watched_peers = {}
    app.state.peer_counts = {}
    app.state.peer_signal_events = {}
    app.state.logger = backend.logger
    with TestClient(app) as client:
        session_hex = _request_and_confirm(client)
    _register_session_peers(session_hex)

    AdmissionEvents.list_linked_device_notification_candidates(
        root,
        alice_hex,
        "ProjectX",
        self_teammate_id_hex=alice_self_teammate_id,
    )
    linked_cert = _insert_teammate_linked_device_event(root, alice_hex, bob_hex)

    attempts = []

    def _missing_adapter(*_args, **_kwargs):
        attempts.append("missing")
        raise SmallSea.SmallSeaNotFoundExn("No notification service configured")

    sent_payloads = []

    def _success(_session_hex, message, title=None):
        attempts.append("sent")
        sent_payloads.append((title, message))
        return True, "msg-1", ""

    monkeypatch.setattr(backend, "send_notification", _missing_adapter)
    assert anyio.run(_run_runtime_reconciliation_for_session, app, session_hex) is True
    assert attempts == ["missing"]
    assert (
        AdmissionEvents.AdmissionEventType.LINKED_DEVICE.value,
        linked_cert.cert_id.hex(),
    ) not in provisioning.list_notified_admission_events(root, alice_hex, "ProjectX")

    monkeypatch.setattr(backend, "send_notification", _success)
    assert anyio.run(_run_runtime_reconciliation_for_session, app, session_hex) is False
    assert attempts == ["missing", "sent"]
    assert sent_payloads
    assert "`" not in sent_payloads[0][0]
    assert "`" not in sent_payloads[0][1]
    assert (
        AdmissionEvents.AdmissionEventType.LINKED_DEVICE.value,
        linked_cert.cert_id.hex(),
    ) in provisioning.list_notified_admission_events(root, alice_hex, "ProjectX")

    assert anyio.run(_run_runtime_reconciliation_for_session, app, session_hex) is False
    assert attempts == ["missing", "sent"]


def test_watcher_does_not_notify_for_self_linked_device_events(playground_dir, monkeypatch):
    root = Path(playground_dir)
    backend = SmallSea.SmallSeaBackend(root_dir=playground_dir, sandbox_mode=True)
    alice_hex = provisioning.create_new_participant(playground_dir, "alice")
    provisioning.create_team(playground_dir, alice_hex, "ProjectX")

    app.state.backend = backend
    app.state.watched_sessions = {}
    app.state.watched_peers = {}
    app.state.peer_counts = {}
    app.state.peer_signal_events = {}
    app.state.logger = backend.logger
    with TestClient(app) as client:
        session_hex = _request_and_confirm(client)
    _register_session_peers(session_hex)

    AdmissionEvents.list_linked_device_notification_candidates(
        root,
        alice_hex,
        "ProjectX",
        self_teammate_id_hex=provisioning.get_self_in_team(root, alice_hex, "ProjectX"),
    )
    link_device(root, alice_hex, "ProjectX", generate_key_pair(ProtectionLevel.DAILY)[1])

    sends = []

    def _capture_send(*_args, **_kwargs):
        sends.append("sent")
        return True, "msg-1", ""

    monkeypatch.setattr(backend, "send_notification", _capture_send)
    assert anyio.run(_run_runtime_reconciliation_for_session, app, session_hex) is True
    assert sends == []


def test_a_held_peer_signal_read_does_not_stall_other_requests(playground_dir, monkeypatch):
    backend = SmallSea.SmallSeaBackend(root_dir=playground_dir, sandbox_mode=True)
    app.state.backend = backend
    app.state.watched_sessions = {}
    app.state.watched_peers = {("session", "teammate"): {"etag": None, "signals": {}, "berth_id_hex": "berth"}}
    app.state.peer_counts = {}
    app.state.peer_signal_events = {}
    app.state.logger = backend.logger

    read_started = threading.Event()
    read_finished = threading.Event()

    def _held_read(_session_hex, _teammate_id_hex):
        read_started.set()
        time.sleep(2)
        read_finished.set()
        return None, None

    monkeypatch.setattr(backend, "get_peer_signal", _held_read)

    async def scenario():
        async with anyio.create_task_group() as tg:
            tg.start_soon(Server._watcher_pass, app)
            assert await anyio.to_thread.run_sync(read_started.wait, 5)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hub") as client:
                resp = await client.get("/")
            answered_during_read = not read_finished.is_set()
        return resp.status_code, answered_during_read

    status, answered_during_read = anyio.run(scenario)
    assert status == 200
    assert answered_during_read


def test_runtime_artifacts_go_to_core_whichever_session_is_watched(playground_dir, monkeypatch):
    """A watched app session must not choose where key deliveries live.

    Alice's Core and OtherApp berths have separate stores, and only the
    OtherApp session is watched. The distribution still lands in Core, where
    teammates look for it, and the delivery recorded for it is true of Core.
    """
    root = Path(playground_dir)
    cloud = root / "cloud"
    cloud.mkdir()
    backend = SmallSea.SmallSeaBackend(root_dir=playground_dir, sandbox_mode=True)
    alice_hex = provisioning.create_new_participant(playground_dir, "alice")
    provisioning.add_cloud_storage(root, alice_hex, protocol="localfolder", url=str(cloud))
    provisioning.create_team(playground_dir, alice_hex, "ProjectX")
    announce_core_route(root, alice_hex, "ProjectX")
    provisioning.register_app_for_participant(root, alice_hex, "OtherApp")
    provisioning.activate_app_for_team(root, alice_hex, "ProjectX", "OtherApp")
    linked_device_key_id = _add_same_teammate_linked_device_bundle(root, alice_hex, "ProjectX")

    stores = {}

    def adapter_for(berth_id):
        store = stores.setdefault(berth_id, {})

        def upload(path, data, *_etag):
            store[path] = data
            return True, "etag", ""

        def download(path):
            if path not in store:
                return False, None, SimpleNamespace(absent=True)
            return True, store[path], "etag"

        return SimpleNamespace(
            upload_overwrite=upload, upload_if_match=upload, upload_fresh=upload, download=download,
        )

    monkeypatch.setattr(backend, "_resolve_berth_cloud_or_raise", lambda s: s.berth_id)
    monkeypatch.setattr(backend, "_make_materialized_storage_adapter", lambda s, berth_id: adapter_for(berth_id))
    app.state.backend = backend
    app.state.watched_sessions = {}
    app.state.watched_peers = {}
    app.state.peer_counts = {}
    app.state.peer_signal_events = {}
    app.state.logger = backend.logger

    def open_session(app_name):
        pending, pin = backend.request_session("alice", app_name, "ProjectX", "Smoke Tests")
        return backend.confirm_session(pending, pin).hex()

    other_session = open_session("OtherApp")
    _register_session_peers(other_session)
    core_session = open_session("SmallSeaCollectiveCore")
    core_berth = backend._lookup_session(core_session).berth_id
    other_berth = backend._lookup_session(other_session).berth_id
    assert core_berth != other_berth

    anyio.run(_run_runtime_reconciliation_for_session, app, other_session)

    [path] = [p for p in stores.get(core_berth, {})
              if p.startswith("runtime/upload-keys/") and "/in-use/" not in p]
    assert linked_device_key_id.hex() in path
    assert not any(p.startswith("runtime/") for p in stores.get(other_berth, {}))
    assert backend.download_runtime_artifact_from_cloud(core_session, path)[0]
    assert backend.download_runtime_artifact_from_cloud(other_session, path)[0]


def _bob_watches_only(app_name, playground_dir, monkeypatch, inbox_results, notifications=None):
    """Bob has only app_name open. Alice's OtherApp and Core signals live in
    separate stores; her delivery bumps Core and leaves OtherApp alone.

    Inbox scans are recorded and report the next of inbox_results, or True.
    Berth notifications are recorded in notifications.
    Returns Bob's session, Alice's teammate ID, a one-item list holding
    Alice's Core write count, and the recorded scans.
    """
    root = Path(playground_dir)
    alice_hex, bob_hex = _create_shared_team_with_bob(root)
    if app_name == "OtherApp":
        provisioning.register_app_for_participant(root, bob_hex, "OtherApp")
        provisioning.activate_app_for_team(root, bob_hex, "ProjectX", "OtherApp")
    alice_teammate_hex = provisioning._team_row(root, alice_hex, "ProjectX")[1].hex()

    backend = SmallSea.SmallSeaBackend(root_dir=playground_dir, sandbox_mode=True)
    app.state.backend = backend
    app.state.watched_sessions = {}
    app.state.watched_peers = {}
    app.state.peer_counts = {}
    app.state.peer_signal_events = {}
    app.state.own_counts = {}
    app.state.logger = backend.logger
    pending, pin = backend.request_session("bob", app_name, "ProjectX", "Smoke Tests")
    session_hex = backend.confirm_session(pending, pin).hex()
    _register_session_peers(session_hex)
    assert (session_hex, alice_teammate_hex) in app.state.watched_peers

    core_berth = backend._core_berth_view(backend._lookup_session(session_hex)).berth_id
    assert (core_berth == backend._lookup_session(session_hex).berth_id) == (app_name == "SmallSeaCollectiveCore")
    core_writes = [1]

    def peer_signal(ss_session, _teammate_id_hex, _path, _expect_present=False):
        if ss_session.berth_id == core_berth:
            body = f'version: 1\n"{core_berth.hex()}": {core_writes[0]}\n'
            return True, body.encode(), f"core-{core_writes[0]}"
        return True, b"version: 1\n", "other-1"

    async def record_notification(_app, _session_hex, berth_id_hex, _logger):
        if notifications is not None:
            notifications.append(berth_id_hex)

    inbox_checks = []

    async def check_inbox(_app, session, teammate, *, use_local_bucket):
        inbox_checks.append((session, teammate))
        return inbox_results.pop(0) if inbox_results else True

    async def nothing(*_args):
        return None

    monkeypatch.setattr(backend, "_download_peer_file_for", peer_signal)
    monkeypatch.setattr(Server, "_send_peer_notification", record_notification)
    monkeypatch.setattr(Server, "_process_runtime_inbox_from_teammate", check_inbox)
    monkeypatch.setattr(Server, "_run_runtime_reconciliation_for_session", nothing)
    monkeypatch.setattr(Server, "_refresh_local_runtime_signal", nothing)
    monkeypatch.setattr(Server, "_refresh_own_count", nothing)

    anyio.run(Server._watcher_pass, app)
    inbox_checks.clear()
    anyio.run(Server._watcher_pass, app)
    assert inbox_checks == []
    return session_hex, alice_teammate_hex, core_writes, inbox_checks


def test_an_app_only_watcher_checks_the_inbox_when_a_teammates_core_changes(playground_dir, monkeypatch):
    """A delivery that changes only Core still reaches a watcher of another berth."""
    session_hex, alice_teammate_hex, core_writes, inbox_checks = _bob_watches_only(
        "OtherApp", playground_dir, monkeypatch, []
    )

    core_writes[0] += 1  # Alice delivers an upload key; OtherApp is unchanged.
    anyio.run(Server._watcher_pass, app)

    assert inbox_checks == [(session_hex, alice_teammate_hex)]


def test_a_teammate_with_no_known_storage_does_not_end_the_session_watch(playground_dir, monkeypatch):
    """Bob opens an app before Alice's storage announcement for it arrives, and must still hear her later."""
    session_hex, alice_teammate_hex, _core_writes, _inbox_checks = _bob_watches_only(
        "OtherApp", playground_dir, monkeypatch, []
    )
    backend = app.state.backend
    berth = backend._lookup_session(session_hex).berth_id.hex()

    def not_announced(*_args):
        raise SmallSea.SmallSeaNotFoundExn("No peer found")

    monkeypatch.setattr(backend, "get_peer_signal", not_announced)
    anyio.run(Server._watcher_pass, app)
    monkeypatch.setattr(backend, "get_peer_signal", lambda *_args: ({"version": 1, berth: 1}, "announced"))
    anyio.run(Server._watcher_pass, app)

    assert app.state.peer_counts == {(berth, alice_teammate_hex): 1}


def test_a_watcher_checks_the_inbox_again_after_a_scan_that_did_not_finish(playground_dir, monkeypatch):
    """Alice may send nothing more, so a failed read must not use up her Core change."""
    inbox_results = []
    session_hex, alice_teammate_hex, core_writes, inbox_checks = _bob_watches_only(
        "OtherApp", playground_dir, monkeypatch, inbox_results
    )

    core_writes[0] += 1
    inbox_results.append(False)  # say, the artifact read timed out
    anyio.run(Server._watcher_pass, app)
    anyio.run(Server._watcher_pass, app)
    anyio.run(Server._watcher_pass, app)

    assert inbox_checks == [(session_hex, alice_teammate_hex)] * 2


def test_a_core_watcher_checks_the_inbox_again_without_notifying_again(playground_dir, monkeypatch):
    """Watching Core itself, the ordinary signal path scans the inbox; a failed scan stays pending."""
    inbox_results = []
    notifications = []
    session_hex, alice_teammate_hex, core_writes, inbox_checks = _bob_watches_only(
        "SmallSeaCollectiveCore", playground_dir, monkeypatch, inbox_results, notifications,
    )
    notifications.clear()

    core_writes[0] += 1
    inbox_results.append(False)  # say, the artifact read timed out
    anyio.run(Server._watcher_pass, app)
    anyio.run(Server._watcher_pass, app)
    anyio.run(Server._watcher_pass, app)

    assert inbox_checks == [(session_hex, alice_teammate_hex)] * 2
    assert len(notifications) == 1


def test_an_inbox_scan_with_a_failed_read_reports_that_it_did_not_finish(playground_dir, monkeypatch):
    root = Path(playground_dir)
    alice_hex = provisioning.create_new_participant(playground_dir, "alice")
    provisioning.create_team(playground_dir, alice_hex, "ProjectX")
    _add_same_teammate_linked_device_bundle(root, alice_hex, "ProjectX")
    alice_teammate_hex = provisioning._team_row(root, alice_hex, "ProjectX")[1].hex()
    backend = SmallSea.SmallSeaBackend(root_dir=playground_dir, sandbox_mode=True)
    app.state.backend = backend
    app.state.logger = backend.logger
    pending, pin = backend.request_session("alice", "SmallSeaCollectiveCore", "ProjectX", "Smoke Tests")
    session_hex = backend.confirm_session(pending, pin).hex()
    scan = functools.partial(
        Server._process_runtime_inbox_from_teammate,
        app, session_hex, alice_teammate_hex, use_local_bucket=True,
    )
    reads = []

    def download(_session_hex, path, failure):
        reads.append(path)
        return False, None, failure

    monkeypatch.setattr(
        backend, "download_runtime_artifact_from_cloud",
        lambda s, path: download(s, path, provider_failure("timed out")),
    )
    assert anyio.run(scan) is False
    assert reads  # the linked device's artifact was looked for

    monkeypatch.setattr(
        backend, "download_runtime_artifact_from_cloud",
        lambda s, path: download(s, path, absent("404")),
    )
    assert anyio.run(scan) is True


def test_an_app_only_watcher_checks_the_inbox_when_a_sibling_device_delivers_to_core(
    playground_dir, monkeypatch,
):
    """Alice's other device delivers to her own Core; her OtherApp signal stays the same."""
    root = Path(playground_dir)
    alice_hex = provisioning.create_new_participant(playground_dir, "alice")
    provisioning.create_team(playground_dir, alice_hex, "ProjectX")
    provisioning.register_app_for_participant(root, alice_hex, "OtherApp")
    provisioning.activate_app_for_team(root, alice_hex, "ProjectX", "OtherApp")
    alice_teammate_hex = provisioning._team_row(root, alice_hex, "ProjectX")[1].hex()

    backend = SmallSea.SmallSeaBackend(root_dir=playground_dir, sandbox_mode=True)
    app.state.backend = backend
    app.state.watched_sessions = {}
    app.state.watched_peers = {}
    app.state.peer_counts = {}
    app.state.peer_signal_events = {}
    app.state.own_counts = {}
    app.state.logger = backend.logger
    pending, pin = backend.request_session("alice", "OtherApp", "ProjectX", "Smoke Tests")
    session_hex = backend.confirm_session(pending, pin).hex()
    _register_session_peers(session_hex)

    core_berth = backend._core_berth_view(backend._lookup_session(session_hex)).berth_id
    assert core_berth != backend._lookup_session(session_hex).berth_id
    core_writes = [1]

    def own_adapter(view):
        etag = f"core-{core_writes[0]}" if view.berth_id == core_berth else "other-1"
        return SimpleNamespace(download=lambda _path: (True, b"version: 1\n", etag))

    inbox_checks = []

    inbox_results = []

    async def check_inbox(_app, session, teammate, *, use_local_bucket):
        inbox_checks.append((session, teammate, use_local_bucket))
        return inbox_results.pop(0) if inbox_results else True

    async def nothing(*_args):
        return None

    monkeypatch.setattr(backend, "_make_storage_adapter", own_adapter)
    monkeypatch.setattr(Server, "_process_runtime_inbox_from_teammate", check_inbox)
    monkeypatch.setattr(Server, "_run_runtime_reconciliation_for_session", nothing)
    monkeypatch.setattr(Server, "_refresh_own_count", nothing)

    anyio.run(Server._watcher_pass, app)
    inbox_checks.clear()
    anyio.run(Server._watcher_pass, app)
    assert inbox_checks == []

    core_writes[0] += 1  # Alice's other device delivers an upload key.
    anyio.run(Server._watcher_pass, app)

    assert inbox_checks == [(session_hex, alice_teammate_hex, True)]

    # A scan that did not finish leaves the change pending for the next pass.
    inbox_checks.clear()
    core_writes[0] += 1
    inbox_results.append(False)
    anyio.run(Server._watcher_pass, app)
    anyio.run(Server._watcher_pass, app)
    anyio.run(Server._watcher_pass, app)

    assert inbox_checks == [(session_hex, alice_teammate_hex, True)] * 2
