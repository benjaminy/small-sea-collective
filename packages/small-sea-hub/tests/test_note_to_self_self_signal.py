"""Micro tests for the NoteToSelf self-update signal axis on /notifications/watch.

Covers:
- watch with known_self_count returns self_updated_count when berth counter is higher
- watch without known_self_count never returns self_updated_count (opt-in)
- watch with known_self_count already current returns no self_updated_count
- NoteToSelf session registers with watch_self_only; non-NoteToSelf sessions are unaffected
"""
import anyio
import pathlib

import small_sea_hub.backend as SmallSea
import small_sea_manager.provisioning as Provisioning
from fastapi.testclient import TestClient
import small_sea_hub.server as Server
from small_sea_hub.server import app
from wrasse_trust.keys import ProtectionLevel, generate_key_pair


def _open_session(http, nickname, team, mode="encrypted"):
    resp = http.post(
        "/sessions/request",
        json={
            "participant": nickname,
            "app": "SmallSeaCollectiveCore",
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


def _setup_backend_and_session(root):
    backend = SmallSea.SmallSeaBackend(root_dir=str(root), auto_approve_sessions=True)
    app.state.backend = backend
    app.state.logger = backend.logger
    # Initialize watcher state that the lifespan would normally set up
    app.state.self_signal_counts = {}
    if not hasattr(app.state, "peer_signal_events"):
        import asyncio
        app.state.peer_signal_events = {}
    else:
        app.state.peer_signal_events = {}
    app.state.peer_counts = {}
    app.state.watched_sessions = {}
    app.state.watched_peers = {}
    http = TestClient(app)
    return backend, http


def test_watch_returns_self_updated_count_when_known_self_count_provided(playground_dir):
    """watch with known_self_count < current count returns self_updated_count."""
    root = pathlib.Path(playground_dir)
    Provisioning.create_new_participant(root, "Alice")
    backend, http = _setup_backend_and_session(root)

    token = _open_session(http, "Alice", "NoteToSelf", mode="passthrough")
    auth = {"Authorization": f"Bearer {token}"}

    ss_session = backend._lookup_session(token)
    berth_id_hex = ss_session.berth_id.hex()

    # Simulate a remote NoteToSelf push having bumped the counter
    app.state.self_signal_counts[berth_id_hex] = 5

    resp = http.post(
        "/notifications/watch",
        json={"known": {}, "known_self_count": 0, "timeout": 0},
        headers=auth,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data.get("self_updated_count") == 5


def test_watch_no_self_update_when_already_current(playground_dir):
    """watch with known_self_count matching current count returns no self_updated_count."""
    root = pathlib.Path(playground_dir)
    Provisioning.create_new_participant(root, "Alice")
    backend, http = _setup_backend_and_session(root)

    token = _open_session(http, "Alice", "NoteToSelf", mode="passthrough")
    auth = {"Authorization": f"Bearer {token}"}

    ss_session = backend._lookup_session(token)
    berth_id_hex = ss_session.berth_id.hex()
    app.state.self_signal_counts[berth_id_hex] = 3

    resp = http.post(
        "/notifications/watch",
        json={"known": {}, "known_self_count": 3, "timeout": 0},
        headers=auth,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "self_updated_count" not in data


def test_watch_without_known_self_count_never_returns_self_updated(playground_dir):
    """watch without known_self_count does not return self_updated_count (opt-in)."""
    root = pathlib.Path(playground_dir)
    Provisioning.create_new_participant(root, "Alice")
    backend, http = _setup_backend_and_session(root)

    token = _open_session(http, "Alice", "NoteToSelf", mode="passthrough")
    auth = {"Authorization": f"Bearer {token}"}

    ss_session = backend._lookup_session(token)
    berth_id_hex = ss_session.berth_id.hex()
    app.state.self_signal_counts[berth_id_hex] = 10

    resp = http.post(
        "/notifications/watch",
        json={"known": {}, "timeout": 0},
        headers=auth,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "self_updated_count" not in data


def test_existing_peer_watch_behavior_unaffected(playground_dir):
    """Adding self-update axis does not break peer-watch for non-NoteToSelf sessions."""
    root = pathlib.Path(playground_dir)
    alice_hex = Provisioning.create_new_participant(root, "Alice")
    team_result = Provisioning.create_team(root, alice_hex, "CoolTeam")
    backend, http = _setup_backend_and_session(root)

    token = _open_session(http, "Alice", "CoolTeam")
    auth = {"Authorization": f"Bearer {token}"}

    # No known peers — watch should return empty updated dict immediately
    resp = http.post(
        "/notifications/watch",
        json={"known": {}, "timeout": 0},
        headers=auth,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "updated" in data
    assert "self_updated_count" not in data


def test_a_zero_timeout_watch_answers_without_waiting(playground_dir):
    """A timeout of 0 is a check: it never waits on the berth's event, which may belong to another event loop."""
    root = pathlib.Path(playground_dir)
    alice_hex = Provisioning.create_new_participant(root, "Alice")
    Provisioning.create_team(root, alice_hex, "CoolTeam")
    backend, http = _setup_backend_and_session(root)
    token = _open_session(http, "Alice", "CoolTeam")
    berth_id_hex = backend._lookup_session(token).berth_id.hex()

    stale = anyio.Event()

    async def wait_briefly():
        with anyio.move_on_after(0.01):
            await stale.wait()

    anyio.run(wait_briefly)  # the event now belongs to that finished loop
    app.state.peer_signal_events[berth_id_hex] = stale

    resp = http.post(
        "/notifications/watch",
        json={"known": {}, "timeout": 0},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"updated": {}}


def test_one_sessions_storage_error_does_not_stop_the_watcher_pass(playground_dir, monkeypatch):
    """A session whose storage cannot be reached is skipped; the pass still serves the others."""
    root = pathlib.Path(playground_dir)
    alice_hex = Provisioning.create_new_participant(root, "Alice")
    Provisioning.create_team(root, alice_hex, "Broken")
    Provisioning.create_team(root, alice_hex, "Healthy")
    backend, http = _setup_backend_and_session(root)
    broken = _open_session(http, "Alice", "Broken")  # watched first
    healthy = _open_session(http, "Alice", "Healthy")

    read = []

    def get_own_core_signal_etag(session_hex):
        read.append(session_hex)
        if session_hex == broken:
            raise RuntimeError("storage unreachable")
        return None

    monkeypatch.setattr(backend, "get_own_core_signal_etag", get_own_core_signal_etag)

    anyio.run(Server._watcher_pass, app)

    assert read == [broken, healthy]
    assert broken in app.state.watched_sessions


def test_team_db_revision_pulses_watchers_for_device_link_only_changes(playground_dir, monkeypatch):
    """A device_link-only team DB change wakes berth waiters even without teammate-list changes."""
    root = pathlib.Path(playground_dir)
    cloud_dir = root / "cloud"
    cloud_dir.mkdir()
    alice_hex = Provisioning.create_new_participant(root, "Alice")
    Provisioning.add_cloud_storage(root, alice_hex, protocol="localfolder", url=str(cloud_dir))
    Provisioning.create_team(root, alice_hex, "ProjectX")
    backend, http = _setup_backend_and_session(root)

    token = _open_session(http, "Alice", "ProjectX")
    berth_id_hex = backend._lookup_session(token).berth_id.hex()

    pulses: list[str] = []

    def capture_pulse(_app, candidate_berth_id_hex):
        pulses.append(candidate_berth_id_hex)

    monkeypatch.setattr(Server, "_pulse_berth_event", capture_pulse)
    async def skip_local_runtime_signal(*_args, **_kwargs):
        return None

    monkeypatch.setattr(Server, "_refresh_local_runtime_signal", skip_local_runtime_signal)

    anyio.run(Server._watcher_pass, app)
    pulses.clear()

    linked_public_key = generate_key_pair(ProtectionLevel.DAILY)[0].public_key
    Provisioning.issue_device_link_for_teammate(root, alice_hex, "ProjectX", linked_public_key)

    anyio.run(Server._watcher_pass, app)

    assert berth_id_hex in pulses
