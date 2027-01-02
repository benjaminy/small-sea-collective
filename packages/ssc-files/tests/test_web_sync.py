from test_support import local_files_signer
import functools
import pathlib
import sqlite3

import anyio
import small_sea_hub.backend as SmallSea
import small_sea_manager.provisioning as Provisioning
from fastapi.testclient import TestClient

from ssc_files import sync, files
from ssc_files.web import create_app
from small_sea_hub.server import app
from small_sea_manager.manager import TeamManager, _CORE_APP
from test_support import (
    accept_and_export,
    acceptance_record_from_courier,
    async_hub_client,
    hand_over_upload_key,
    publish_main,
)


def _open_session(http, nickname, team, mode="encrypted", app_name=sync.HUB_APP_NAME):
    resp = http.post(
        "/sessions/request",
        json={
            "participant": nickname,
            "app": app_name,
            "team": team,
            "client": "Smoke Tests",
            "mode": mode,
        },
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()
    if "token" in result:
        return result["token"]
    resp = http.post(
        "/sessions/confirm",
        json={"pending_id": result["pending_id"], "pin": result["pin"]},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _push_team_repo_via_hub(http, session_hex, repo_dir, manager, team_name):
    auth = {"Authorization": f"Bearer {session_hex}"}
    resp = http.post("/cloud/setup", headers=auth)
    assert resp.status_code == 200, resp.text
    report = anyio.run(functools.partial(manager.reconcile_team_route, team_name, app_name=_CORE_APP))
    assert report["route"] == "ready", report

    from cod_sync.store import SmallSeaStore
    from cod_sync.repo import Repo
    remote = SmallSeaStore(session_hex, async_hub_client(http))
    repo_path = pathlib.Path(repo_dir)
    publish_main(Repo(repo_path / ".git", repo_path), remote)


def _session_berth_info(http, session_hex):
    return http.get(
        "/session/info",
        headers={"Authorization": f"Bearer {session_hex}"},
    ).json()


def _setup_two_teammate_team(playground_dir, minio_server_gen):
    alice_minio = minio_server_gen()
    bob_minio = minio_server_gen()
    root = pathlib.Path(playground_dir)

    backend = SmallSea.SmallSeaBackend(root_dir=str(root), auto_approve_sessions=True)
    app.state.backend = backend
    http = TestClient(app)

    alice_hex = Provisioning.create_new_participant(root, "Alice")
    bob_hex = Provisioning.create_new_participant(root, "Bob")
    alice_manager = TeamManager(root, alice_hex, _http_client=http)
    Provisioning.register_app_for_participant(root, alice_hex, sync.HUB_APP_NAME)
    Provisioning.register_app_for_participant(root, bob_hex, sync.HUB_APP_NAME)

    alice_nts = _open_session(http, "Alice", "NoteToSelf", mode="passthrough")
    alice_cloud_id = Provisioning.add_cloud_storage(
        root,
        alice_hex,
        protocol="s3",
        url=alice_minio["endpoint"],
        access_key=alice_minio["access_key"],
        secret_key=alice_minio["secret_key"],
    )
    bob_nts = _open_session(http, "Bob", "NoteToSelf", mode="passthrough")
    bob_cloud_id = Provisioning.add_cloud_storage(
        root,
        bob_hex,
        protocol="s3",
        url=bob_minio["endpoint"],
        access_key=bob_minio["access_key"],
        secret_key=bob_minio["secret_key"],
    )

    team_result = Provisioning.create_team(root, alice_hex, "ProjectX")
    Provisioning.activate_app_for_team(root, alice_hex, "ProjectX", sync.HUB_APP_NAME)
    alice_teammate_id_hex = team_result["teammate_id_hex"]

    alice_team_token = _open_session(http, "Alice", "ProjectX")
    alice_files_berth = _session_berth_info(http, alice_team_token)["berth_id"]
    # Keep this fixture's public bucket stable so peer-sync assertions can
    # inspect exactly where Alice's app berth writes.
    Provisioning.add_berth_cloud_allocation_by_berth_id(
        root,
        alice_hex,
        alice_files_berth,
        alice_cloud_id,
        location=f"ss-{alice_files_berth[:16]}",
    )
    alice_team_sync = root / "Participants" / alice_hex / "ProjectX" / "Sync"
    resp = http.post(
        "/cloud/setup",
        headers={"Authorization": f"Bearer {alice_team_token}"},
    )
    assert resp.status_code == 200, resp.text
    report = anyio.run(functools.partial(alice_manager.reconcile_team_route, "ProjectX", app_name=sync.HUB_APP_NAME))
    assert report["route"] == "ready", report

    alice_core_team_token = _open_session(http, "Alice", "ProjectX", app_name=_CORE_APP)
    _push_team_repo_via_hub(http, alice_core_team_token, alice_team_sync, alice_manager, "ProjectX")

    token_b64 = Provisioning.create_invitation(
        root,
        alice_hex,
        "ProjectX",
        {"protocol": "s3", "url": alice_minio["endpoint"]},
        invitee_label="Bob",
    )
    _push_team_repo_via_hub(http, alice_core_team_token, alice_team_sync, alice_manager, "ProjectX")
    anyio.run(alice_manager.upload_invitation_snapshots, "ProjectX")

    bob_manager = TeamManager(root, bob_hex, _http_client=http)
    acceptance_b64 = accept_and_export(bob_manager, token_b64)
    hand_over_upload_key(root, alice_hex, root, bob_hex, "ProjectX")
    acceptance = acceptance_record_from_courier(acceptance_b64)
    bob_teammate_id_hex = acceptance["author_teammate_id"]
    bob_team_token = _open_session(http, "Bob", "ProjectX")
    bob_files_berth = _session_berth_info(http, bob_team_token)["berth_id"]
    # Match Alice's stable fixture shape for Bob's own app berth.
    Provisioning.add_berth_cloud_allocation_by_berth_id(
        root,
        bob_hex,
        bob_files_berth,
        bob_cloud_id,
        location=f"ss-{bob_files_berth[:16]}",
    )
    resp = http.post(
        "/cloud/setup",
        headers={"Authorization": f"Bearer {bob_team_token}"},
    )
    assert resp.status_code == 200, resp.text
    Provisioning.complete_invitation_acceptance(root, alice_hex, "ProjectX", acceptance_b64)
    _push_team_repo_via_hub(http, alice_core_team_token, alice_team_sync, alice_manager, "ProjectX")
    anyio.run(bob_manager.fetch_teammate_core, "ProjectX", alice_teammate_id_hex)
    bob_manager.integrate_core_sources("ProjectX")
    report = anyio.run(functools.partial(bob_manager.reconcile_team_route, "ProjectX", app_name=sync.HUB_APP_NAME))
    assert report["route"] == "ready", report

    return {
        "root": root,
        "http": http,
        "alice_hex": alice_hex,
        "bob_hex": bob_hex,
        "alice_teammate_id_hex": alice_teammate_id_hex,
        "bob_teammate_id_hex": bob_teammate_id_hex,
    }


def test_web_push_requires_cached_session(playground_dir, monkeypatch):
    runner_root = playground_dir
    config_file = f"{runner_root}/files.toml"
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", config_file)

    files_root = f"{runner_root}/files"
    participant_hex = "aa" * 16
    files.init_files(files_root, participant_hex)
    context = files.FilesMaterializationContext(participant_hex, "11" * 16, "22" * 16, "ProjectX")
    files.materialize_team(files_root, context)
    files.create_niche(files_root, participant_hex, context, "docs", signer=local_files_signer(context))

    files_app = create_app(files_root, participant_hex)
    client = TestClient(files_app)

    resp = client.post("/teams/ProjectX/niches/docs/push")
    assert resp.status_code == 200
    assert "No cached Hub session" in resp.text


def test_web_session_request_auto_approve(playground_dir, monkeypatch):
    root = pathlib.Path(playground_dir)
    config_file = root / "files.toml"
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(config_file))

    backend = SmallSea.SmallSeaBackend(root_dir=str(root), auto_approve_sessions=True)
    app.state.backend = backend
    http = TestClient(app)

    alice_hex = Provisioning.create_new_participant(root, "Alice")
    Provisioning.register_app_for_participant(root, alice_hex, sync.HUB_APP_NAME)
    Provisioning.create_team(root, alice_hex, "ProjectX")
    Provisioning.activate_app_for_team(root, alice_hex, "ProjectX", sync.HUB_APP_NAME)

    files_root = str(root / "files")
    files.init_files(files_root, alice_hex)

    files_app = create_app(files_root, alice_hex, _http_client=http)
    client = TestClient(files_app)

    resp = client.post("/teams/ProjectX/session/request")
    assert resp.status_code == 200
    assert "session active" in resp.text
    assert sync.load_config()["team_sessions"]["ProjectX"]["session_token"]

    # Auto-approve must also materialize the team so subsequent offline
    # operations can resolve the friendly name to team_id.
    ctx = sync.resolve_team_context(files_root, alice_hex, "ProjectX")
    assert ctx.team_name == "ProjectX"
    assert ctx.participant_hex == alice_hex
    assert ctx.team_id


def test_web_session_request_pin_flow(playground_dir, monkeypatch):
    root = pathlib.Path(playground_dir)
    config_file = root / "files.toml"
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(config_file))

    backend = SmallSea.SmallSeaBackend(root_dir=str(root), sandbox_mode=True)
    app.state.backend = backend
    http = TestClient(app)

    alice_hex = Provisioning.create_new_participant(root, "Alice")
    Provisioning.register_app_for_participant(root, alice_hex, sync.HUB_APP_NAME)
    Provisioning.create_team(root, alice_hex, "ProjectX")
    Provisioning.activate_app_for_team(root, alice_hex, "ProjectX", sync.HUB_APP_NAME)

    captured = {}
    original = backend.request_session

    def _capturing(participant, app_name, team, client_name, mode="encrypted"):
        pending_id, pin = original(participant, app_name, team, client_name, mode=mode)
        captured["pin"] = pin
        return pending_id, pin

    backend.request_session = _capturing
    try:
        files_root = str(root / "files")
        files.init_files(files_root, alice_hex)

        files_app = create_app(files_root, alice_hex, _http_client=http)
        client = TestClient(files_app)

        resp = client.post("/teams/ProjectX/session/request")
        assert resp.status_code == 200
        assert "Enter the PIN from the notification" in resp.text

        confirm = client.post(
            "/teams/ProjectX/session/confirm",
            data={"pin": captured["pin"]},
        )
        assert confirm.status_code == 200
        assert "session active" in confirm.text
        assert sync.load_config()["team_sessions"]["ProjectX"]["session_token"]

        # PIN confirmation must also materialize the team so subsequent
        # offline operations can resolve the friendly name to team_id.
        ctx = sync.resolve_team_context(files_root, alice_hex, "ProjectX")
        assert ctx.team_name == "ProjectX"
        assert ctx.participant_hex == alice_hex
        assert ctx.team_id
    finally:
        backend.request_session = original


def test_web_push_and_pull_through_hub(playground_dir, minio_server_gen, monkeypatch):
    env = _setup_two_teammate_team(playground_dir, minio_server_gen)
    root = env["root"]
    http = env["http"]

    alice_files_root = str(root / "files-alice")
    bob_files_root = str(root / "files-bob")
    files.init_files(alice_files_root, env["alice_hex"])
    files.init_files(bob_files_root, env["bob_hex"])

    alice_checkout = root / "alice-checkout"
    bob_checkout = root / "bob-checkout"

    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(root / "alice-files.toml"))
    alice_login = anyio.run(functools.partial(sync.login_team, alice_files_root, "ProjectX", env["alice_hex"], _http_client=http, pin_reader=lambda _: ""))
    alice_context = files.materialization_context_from_session_info(alice_login.session_info)
    files.create_niche(alice_files_root, env["alice_hex"], alice_context, "docs", signer=local_files_signer(alice_context))
    files.add_checkout(alice_files_root, env["alice_hex"], alice_context, "docs", str(alice_checkout))
    (alice_checkout / "notes.txt").write_text("hello from web\n")
    files.publish(alice_files_root, env["alice_hex"], alice_context, "docs", str(alice_checkout), message="init", signer=local_files_signer(alice_context))

    alice_app = create_app(alice_files_root, env["alice_hex"], _http_client=http)
    alice_client = TestClient(alice_app)
    detail_resp = alice_client.get("/teams/ProjectX/niches/docs")
    assert detail_resp.status_code == 200
    assert "Check For Updates" in detail_resp.text
    assert 'placeholder="Peer teammate ID hex"' not in detail_resp.text

    push_resp = alice_client.post("/teams/ProjectX/niches/docs/push")
    assert push_resp.status_code == 200
    assert "Pushed niche and registry through the Hub." in push_resp.text

    # Bob joins: fetch → attach checkout → merge (3-step join flow)
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(root / "bob-files.toml"))
    bob_login = anyio.run(functools.partial(sync.login_team, bob_files_root, "ProjectX", env["bob_hex"], _http_client=http, pin_reader=lambda _: ""))
    bob_context = files.materialization_context_from_session_info(bob_login.session_info)
    anyio.run(functools.partial(sync.fetch_via_hub, bob_files_root, env["bob_hex"], "ProjectX", "docs", env["alice_teammate_id_hex"], _http_client=http))
    files.add_checkout(bob_files_root, env["bob_hex"], bob_context, "docs", str(bob_checkout))
    anyio.run(functools.partial(sync.merge_via_hub, bob_files_root, env["bob_hex"], "ProjectX", "docs", env["alice_teammate_id_hex"], _http_client=http))

    (alice_checkout / "notes.txt").write_text("hello again\n")
    files.publish(alice_files_root, env["alice_hex"], alice_context, "docs", str(alice_checkout), message="update", signer=local_files_signer(alice_context))
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(root / "alice-files.toml"))
    push_resp = alice_client.post("/teams/ProjectX/niches/docs/push")
    assert push_resp.status_code == 200

    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(root / "bob-files.toml"))
    bob_app = create_app(bob_files_root, env["bob_hex"], _http_client=http)
    bob_client = TestClient(bob_app)
    detail_resp = bob_client.get("/teams/ProjectX/niches/docs")
    assert detail_resp.status_code == 200
    assert "Check For Updates" in detail_resp.text
    assert 'placeholder="Peer teammate ID hex"' not in detail_resp.text
    assert "Merge Changes" not in detail_resp.text

    fetch_resp = bob_client.post(
        "/teams/ProjectX/niches/docs/fetch",
        data={"from_teammate_id": env["alice_teammate_id_hex"]},
    )
    assert fetch_resp.status_code == 200
    assert f"Fetched changes from {env['alice_teammate_id_hex']}. They are ready to merge." in fetch_resp.text
    assert "Merge Changes" in fetch_resp.text
    assert (bob_checkout / "notes.txt").read_text() == "hello from web\n"

    merge_resp = bob_client.post(
        "/teams/ProjectX/niches/docs/merge",
        data={"from_teammate_id": env["alice_teammate_id_hex"]},
    )
    assert merge_resp.status_code == 200
    assert f"Merged parked changes from {env['alice_teammate_id_hex']}." in merge_resp.text
    assert (bob_checkout / "notes.txt").read_text() == "hello again\n"


def test_page_warns_when_a_teammates_storage_goes_backwards(playground_dir, minio_server_gen, monkeypatch):
    env = _setup_two_teammate_team(playground_dir, minio_server_gen)
    root, http, alice_id = env["root"], env["http"], env["alice_teammate_id_hex"]
    alice_root, bob_root = str(root / "files-alice"), str(root / "files-bob")
    checkout = root / "alice-checkout"

    def log_in(name, files_root, participant):
        files.init_files(files_root, participant)
        monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(root / f"{name}-files.toml"))
        login = anyio.run(functools.partial(sync.login_team, files_root, "ProjectX", participant, _http_client=http, pin_reader=lambda _: ""))
        return files.materialization_context_from_session_info(login.session_info)

    alice = log_in("alice", alice_root, env["alice_hex"])
    signer = local_files_signer(alice)
    niche = files.create_niche(alice_root, env["alice_hex"], alice, "docs", signer=signer)
    files.add_checkout(alice_root, env["alice_hex"], alice, "docs", str(checkout))

    def alice_pushes(text):
        monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(root / "alice-files.toml"))
        (checkout / "notes.txt").write_text(text)
        files.publish(alice_root, env["alice_hex"], alice, "docs", str(checkout), message=text, signer=signer)
        anyio.run(functools.partial(sync.push_via_hub, alice_root, env["alice_hex"], "ProjectX", "docs", _http_client=http))
        monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(root / "bob-files.toml"))

    alice_pushes("one")
    bob = log_in("bob", bob_root, env["bob_hex"])
    page = TestClient(create_app(bob_root, env["bob_hex"], _http_client=http))

    def fetch():
        response = page.post(f"/teams/ProjectX/niches/{niche}/fetch", data={"from_teammate_id": alice_id})
        assert response.status_code == 200
        return response.text

    # The provider keeps the first encrypted head of the folder, and later serves it again.
    backend, head = app.state.backend, f"niches/{niche}/latest-link.yaml"
    real_download, first = backend._download_peer_file, {}

    def remember(session_hex, teammate_id, path, *args):
        result = real_download(session_hex, teammate_id, path, *args)
        if path == head:
            first.setdefault("head", result)
        return result

    monkeypatch.setattr(backend, "_download_peer_file", remember)
    assert "older copy" not in fetch()
    alice_pushes("two")
    assert "older copy" not in fetch()
    parked = sync.peer_update_status(bob_root, env["bob_hex"], bob, niche, alice_id).parked_sha
    seen = sync.get_signal_watermark(bob_root, env["bob_hex"], bob, alice_id)

    app.state.peer_counts = {(bob.berth_id, alice_id): seen + 1}  # Alice's storage says there is more
    monkeypatch.setattr(backend, "_download_peer_file", lambda session_hex, teammate_id, path, *args:
                        first["head"] if path == head else real_download(session_hex, teammate_id, path, *args))
    text = fetch()
    assert "returned an older copy of this folder than this computer already has" in text
    assert "Fetched" not in text
    assert sync.peer_update_status(bob_root, env["bob_hex"], bob, niche, alice_id).parked_sha == parked
    assert sync.get_signal_watermark(bob_root, env["bob_hex"], bob, alice_id) == seen

    monkeypatch.setattr(backend, "_download_peer_file", real_download)
    assert "older copy" not in fetch()
    assert sync.get_signal_watermark(bob_root, env["bob_hex"], bob, alice_id) == seen + 1


def test_peer_panel_fragment_no_session(playground_dir, monkeypatch):
    config_file = f"{playground_dir}/files.toml"
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", config_file)

    files_root = f"{playground_dir}/files"
    participant_hex = "aa" * 16
    files.init_files(files_root, participant_hex)
    context = files.FilesMaterializationContext(participant_hex, "11" * 16, "22" * 16, "ProjectX")
    files.materialize_team(files_root, context)
    files.create_niche(files_root, participant_hex, context, "docs", signer=local_files_signer(context))

    files_app = create_app(files_root, participant_hex)
    client = TestClient(files_app)

    resp = client.get("/teams/ProjectX/niches/docs/peer_panel")
    assert resp.status_code == 200
    # No active session → no peer cards rendered
    assert "Check For Updates" not in resp.text


def test_peer_panel_fragment_active_session(playground_dir, minio_server_gen, monkeypatch):
    env = _setup_two_teammate_team(playground_dir, minio_server_gen)
    root = env["root"]
    http = env["http"]

    files_root = str(root / "files-alice")
    files.init_files(files_root, env["alice_hex"])

    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(root / "alice-files.toml"))
    login = anyio.run(functools.partial(sync.login_team, files_root, "ProjectX", env["alice_hex"], _http_client=http, pin_reader=lambda _: ""))
    context = files.materialization_context_from_session_info(login.session_info)
    files.create_niche(files_root, env["alice_hex"], context, "docs", signer=local_files_signer(context))

    files_app = create_app(files_root, env["alice_hex"], _http_client=http)
    client = TestClient(files_app)

    resp = client.get("/teams/ProjectX/niches/docs/peer_panel")
    assert resp.status_code == 200
    # Active session with a known peer → Check For Updates present
    assert "Check For Updates" in resp.text
    assert "removed from team" not in resp.text

    Provisioning.remove_teammate(env["root"], env["alice_hex"], "ProjectX", env["bob_teammate_id_hex"])
    resp = client.get("/teams/ProjectX/niches/docs/peer_panel")
    assert "removed from team" in resp.text
    assert "Check For Updates" not in resp.text
    assert "can no longer read their storage" in resp.text


def test_unfetched_hint_appears_after_peer_push_and_clears_after_fetch(
    playground_dir, minio_server_gen, monkeypatch
):
    from small_sea_hub.server import app as hub_app

    env = _setup_two_teammate_team(playground_dir, minio_server_gen)
    root = env["root"]
    http = env["http"]

    alice_files_root = str(root / "files-alice")
    bob_files_root = str(root / "files-bob")
    files.init_files(alice_files_root, env["alice_hex"])
    files.init_files(bob_files_root, env["bob_hex"])

    alice_checkout = root / "alice-checkout"

    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(root / "alice-files.toml"))
    alice_login = anyio.run(functools.partial(sync.login_team, alice_files_root, "ProjectX", env["alice_hex"], _http_client=http, pin_reader=lambda _: ""))
    alice_context = files.materialization_context_from_session_info(alice_login.session_info)
    niche = files.create_niche(alice_files_root, env["alice_hex"], alice_context, "docs", signer=local_files_signer(alice_context))
    files.add_checkout(alice_files_root, env["alice_hex"], alice_context, "docs", str(alice_checkout))
    (alice_checkout / "notes.txt").write_text("v1\n")
    files.publish(alice_files_root, env["alice_hex"], alice_context, "docs", str(alice_checkout), message="init", signer=local_files_signer(alice_context))

    anyio.run(functools.partial(sync.push_via_hub, alice_files_root, env["alice_hex"], "ProjectX", "docs", _http_client=http))

    # Bob logs in.
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(root / "bob-files.toml"))
    bob_login = anyio.run(functools.partial(sync.login_team, bob_files_root, "ProjectX", env["bob_hex"], _http_client=http, pin_reader=lambda _: ""))

    # Seed peer_counts so /session/peers reports Alice's signal_count = 3.
    # The background watcher is not running in TestClient; we set it directly.
    bob_berth_id_hex = bob_login.session_info["berth_id"]
    if not hasattr(hub_app.state, "peer_counts"):
        hub_app.state.peer_counts = {}
    hub_app.state.peer_counts[(bob_berth_id_hex, env["alice_teammate_id_hex"])] = 3

    bob_app = create_app(bob_files_root, env["bob_hex"], _http_client=http)
    bob_client = TestClient(bob_app)

    # Before fetch: signal_count(3) > watermark(0) → hint shown.
    panel_resp = bob_client.get(f"/teams/ProjectX/niches/{niche}/peer_panel")
    assert panel_resp.status_code == 200
    assert "Has changes since your last fetch" in panel_resp.text

    # Bob fetches — watermark advances to 3, hint clears.
    fetch_resp = bob_client.post(
        f"/teams/ProjectX/niches/{niche}/fetch",
        data={"from_teammate_id": env["alice_teammate_id_hex"]},
    )
    assert fetch_resp.status_code == 200

    panel_resp = bob_client.get(f"/teams/ProjectX/niches/{niche}/peer_panel")
    assert panel_resp.status_code == 200
    assert "Has changes since your last fetch" not in panel_resp.text

    # Having merged everything he fetched doesn't hide the next push from him.
    bob_checkout = root / "bob-checkout"
    files.add_checkout(bob_files_root, env["bob_hex"], files.materialization_context_from_session_info(bob_login.session_info), niche, str(bob_checkout))
    bob_client.post(f"/teams/ProjectX/niches/{niche}/merge", data={"from_teammate_id": env["alice_teammate_id_hex"]})
    assert (bob_checkout / "notes.txt").read_text() == "v1\n"
    assert "is already merged" in bob_client.get(f"/teams/ProjectX/niches/{niche}/peer_panel").text
    hub_app.state.peer_counts[(bob_berth_id_hex, env["alice_teammate_id_hex"])] = 4
    assert "Has changes since your last fetch" in bob_client.get(f"/teams/ProjectX/niches/{niche}/peer_panel").text


def _fresh_web_client(playground_dir, monkeypatch, *, auto_approve):
    root = pathlib.Path(playground_dir)
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(root / "files.toml"))
    backend = SmallSea.SmallSeaBackend(root_dir=str(root), auto_approve_sessions=auto_approve)
    app.state.backend = backend
    http = TestClient(app)
    alice_hex = Provisioning.create_new_participant(root, "Alice")
    Provisioning.register_app_for_participant(root, alice_hex, sync.HUB_APP_NAME)
    Provisioning.create_team(root, alice_hex, "ProjectX")
    Provisioning.activate_app_for_team(root, alice_hex, "ProjectX", sync.HUB_APP_NAME)
    files_root = str(root / "files")
    files.init_files(files_root, alice_hex)
    client = TestClient(create_app(files_root, alice_hex, _http_client=http))
    return files_root, alice_hex, backend, client


def _assert_no_path_named_for_team(files_root, team_name):
    assert not [p for p in pathlib.Path(files_root).rglob("*") if p.name == team_name]


def test_web_fresh_index_offers_team_login(playground_dir, monkeypatch):
    _, _, _, client = _fresh_web_client(playground_dir, monkeypatch, auto_approve=True)
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'action="/teams/login"' in resp.text
    assert 'name="team_name"' in resp.text


def test_web_login_auto_approved_team_appears_on_index(playground_dir, monkeypatch):
    files_root, alice_hex, _, client = _fresh_web_client(
        playground_dir, monkeypatch, auto_approve=True
    )
    resp = client.post("/teams/login", data={"team_name": "ProjectX"})
    assert resp.status_code == 200
    assert 'id="team-ProjectX"' in resp.text
    assert "Add niche" in resp.text
    assert sync.resolve_team_context(files_root, alice_hex, "ProjectX").team_id
    _assert_no_path_named_for_team(files_root, "ProjectX")


def test_web_login_pin_flow_team_appears_on_index(playground_dir, monkeypatch):
    files_root, alice_hex, backend, client = _fresh_web_client(
        playground_dir, monkeypatch, auto_approve=False
    )
    captured = {}
    original = backend.request_session

    def _capturing(participant, app_name, team, client_name, mode="encrypted"):
        pending_id, pin = original(participant, app_name, team, client_name, mode=mode)
        captured["pin"] = pin
        return pending_id, pin

    backend.request_session = _capturing
    try:
        resp = client.post("/teams/login", data={"team_name": "ProjectX"})
        assert resp.status_code == 200
        # Pending: the PIN form is on the index, and the team is not materialized.
        assert "Enter the PIN from the notification" in resp.text
        assert 'id="team-ProjectX"' not in resp.text
        assert not list(files.iter_materialized_teams(files_root, alice_hex))

        wrong = client.post("/teams/ProjectX/session/confirm", data={"pin": "nope"}).text
        assert "the right PIN" in wrong and "HTTP" not in wrong and 'name="pin"' in wrong

        # Once it expires, asking to see it again gets a new one.
        with sqlite3.connect(backend.path_local_db) as conn:
            conn.execute("UPDATE pending_session SET expires_at = '2020-01-01T00:00:00+00:00'")
        late = client.post("/teams/ProjectX/session/confirm", data={"pin": captured.pop("pin")}).text
        assert "That PIN has expired. Ask for a new one." in late and "Resend PIN" in late
        again = client.post("/teams/ProjectX/session/resend-notification").text
        assert "notice-err" not in again and 'name="pin"' in again

        confirm = client.post("/teams/ProjectX/session/confirm", data={"pin": captured["pin"]})
        assert confirm.status_code == 200
        assert confirm.headers["HX-Refresh"] == "true"

        index = client.get("/")
        assert 'id="team-ProjectX"' in index.text
        assert "Enter the PIN from the notification" not in index.text
        _assert_no_path_named_for_team(files_root, "ProjectX")
    finally:
        backend.request_session = original


def test_web_login_unknown_team_shows_error_on_index(playground_dir, monkeypatch):
    files_root, alice_hex, _, client = _fresh_web_client(
        playground_dir, monkeypatch, auto_approve=True
    )
    resp = client.post("/teams/login", data={"team_name": "NoSuchTeam"})
    assert resp.status_code == 200
    assert "notice-err" in resp.text
    assert not list(files.iter_materialized_teams(files_root, alice_hex))


def test_web_merge_self_uses_the_configured_hub(playground_dir, monkeypatch):
    """merge_self asks the Hub to judge and sign, so it must reach the app's Hub."""
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", f"{playground_dir}/files.toml")
    files_root = f"{playground_dir}/files"
    participant_hex = "aa" * 16
    files.init_files(files_root, participant_hex)
    context = files.FilesMaterializationContext(participant_hex, "11" * 16, "22" * 16, "ProjectX")
    files.materialize_team(files_root, context)
    files.create_niche(files_root, participant_hex, context, "docs", signer=local_files_signer(context))

    seen = {}

    async def fake_merge_self(*_args, **kwargs):
        seen.update(kwargs)
        raise sync.FilesSyncError("stopped")

    monkeypatch.setattr(sync, "merge_self", fake_merge_self)
    injected = object()
    client = TestClient(create_app(files_root, participant_hex, hub_port=5299, _http_client=injected))

    resp = client.post("/teams/ProjectX/niches/docs/merge-self")
    assert resp.status_code == 200
    assert seen == {"hub_port": 5299, "_http_client": injected}


def test_a_newcomer_opens_a_teammates_folder_through_the_hub(playground_dir, minio_server_gen, monkeypatch):
    env = _setup_two_teammate_team(playground_dir, minio_server_gen)
    root, http = env["root"], env["http"]
    pages = {}
    for name in ("alice", "bob"):
        files_root = str(root / f"files-{name}")
        files.init_files(files_root, env[f"{name}_hex"])
        monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(root / f"{name}-files.toml"))
        pages[name] = TestClient(create_app(files_root, env[f"{name}_hex"], _http_client=http))
        assert pages[name].post("/teams/login", data={"team_name": "ProjectX"}).status_code == 200

    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(root / "alice-files.toml"))
    folder = root / "alice-checkout"
    alice = pages["alice"]
    assert "docs" in alice.post("/teams/ProjectX/niches", data={"niche_name": "docs"}).text
    attach = "/teams/ProjectX/niches/docs/checkouts"
    assert "Type the whole path" in alice.post(attach, data={"dest_path": "alice-checkout"}).text
    with monkeypatch.context() as at_home:
        at_home.setenv("HOME", str(root))
        refused = alice.post(attach, data={"dest_path": "~"}).text
        assert "already has something in it" in refused and "Attach it anyway" in refused
        assert "No checkout attached" in refused
        alice.post(attach, data={"dest_path": "~/alice-checkout"})
    (folder / "notes.txt").write_text("hello\n")
    alice.post("/teams/ProjectX/niches/docs/publish", data={"checkout_path": str(folder)})
    assert "Pushed niche" in alice.post("/teams/ProjectX/niches/docs/push").text

    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(root / "bob-files.toml"))
    bob = pages["bob"]
    shown = bob.post("/teams/ProjectX/shared").text
    assert "docs" in shown and "Open folder" in shown, shown
    shown = bob.post("/teams/ProjectX/shared/docs/open", data={
        "from_teammate_id": env["alice_teammate_id_hex"], "dest_path": str(root / "bob-copy")}).text
    assert "Your copy of docs is in" in shown, shown
    assert (root / "bob-copy" / "notes.txt").read_text() == "hello\n"
