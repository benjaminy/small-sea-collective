"""Micro tests for how the Hub's watcher learns what /notifications/watch reports.

Covers a participant's own uploads from other devices, team facts, and which
sessions the watcher follows. tests/test_watch_notifications.py covers waiting.
"""
import anyio
import pathlib
import sqlite3
from types import SimpleNamespace

import small_sea_hub.backend as SmallSea
import small_sea_manager.provisioning as Provisioning
import pytest
from fastapi.testclient import TestClient
import small_sea_hub.server as Server
from small_sea_hub.server import app
from small_sea_note_to_self.db import device_local_db_path
from wrasse_trust.keys import ProtectionLevel, generate_key_pair


def _open_session(http, nickname, team, mode="encrypted", app_name="SmallSeaCollectiveCore"):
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


def _setup_backend_and_session(root):
    backend = SmallSea.SmallSeaBackend(root_dir=str(root), auto_approve_sessions=True)
    app.state.backend = backend
    app.state.logger = backend.logger
    # Initialize watcher state that the lifespan would normally set up
    app.state.own_counts = {}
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


def _watch(http, token, **request):
    resp = http.post("/notifications/watch", json={"timeout": 0, **request},
                     headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.mark.parametrize("team", ["NoteToSelf", "CoolTeam"])
def test_a_push_from_another_of_my_devices_is_news(playground_dir, monkeypatch, team):
    root = pathlib.Path(playground_dir)
    alice_hex = Provisioning.create_new_participant(root, "Alice")
    Provisioning.create_team(root, alice_hex, "CoolTeam")
    backend, http = _setup_backend_and_session(root)
    token = _open_session(http, "Alice", team)  # before storage is set up
    berth_id_hex = backend._lookup_session(token).berth_id.hex()
    anyio.run(Server._watcher_pass, app)
    before = _watch(http, token)
    assert before["own_count"] == 0

    monkeypatch.setattr(backend, "get_local_signal", lambda _session: ({"version": 1, berth_id_hex: 4}, "etag"))
    monkeypatch.setattr(backend, "get_own_core_signal_etag", lambda _session: None)
    anyio.run(Server._watcher_pass, app)

    after = _watch(http, token)
    assert after["own_count"] == 4
    assert after["marker"] != before["marker"]


def test_one_pass_reads_each_berths_own_count_once(playground_dir, monkeypatch):
    root = pathlib.Path(playground_dir)
    alice_hex = Provisioning.create_new_participant(root, "Alice")
    Provisioning.create_team(root, alice_hex, "CoolTeam")
    backend, http = _setup_backend_and_session(root)
    for _ in range(3):
        _open_session(http, "Alice", "CoolTeam")
    monkeypatch.setattr(backend, "get_own_core_signal_etag", lambda _session: None)
    reads = []
    monkeypatch.setattr(backend, "get_local_signal", lambda session: reads.append(session) or (None, None))
    anyio.run(Server._watcher_pass, app)
    assert len(reads) == 1


def test_the_manager_can_ask_for_a_check(playground_dir, monkeypatch):
    """Only a Manager session may ask, and the check runs after the answer."""
    root = pathlib.Path(playground_dir)
    alice_hex = Provisioning.create_new_participant(root, "Alice")
    Provisioning.create_team(root, alice_hex, "CoolTeam")
    Provisioning.register_app_for_participant(root, alice_hex, "OtherApp")
    Provisioning.activate_app_for_team(root, alice_hex, "CoolTeam", "OtherApp")
    _backend, http = _setup_backend_and_session(root)
    started = []
    monkeypatch.setattr(app.state, "task_group", SimpleNamespace(start_soon=lambda *call: started.append(call)),
                        raising=False)

    def ask(token):
        return http.post("/manager/team_changed", headers={"Authorization": f"Bearer {token}"}).status_code

    assert ask(_open_session(http, "Alice", "CoolTeam", app_name="OtherApp")) == 403
    core = _open_session(http, "Alice", "CoolTeam")
    started.clear()  # opening a session may start listeners
    assert ask(core) == 200
    assert started == [(Server._run_watcher_pass, app)]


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
        json={"timeout": 0},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["peers"] == {}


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


def test_new_team_facts_and_new_keys_are_news(playground_dir):
    """A linked device changes no peer list, and a received key changes only this device's own database."""
    root = pathlib.Path(playground_dir)
    alice_hex = Provisioning.create_new_participant(root, "Alice")
    Provisioning.create_team(root, alice_hex, "ProjectX")
    backend, http = _setup_backend_and_session(root)
    token = _open_session(http, "Alice", "ProjectX")
    markers = [_watch(http, token)["marker"]]
    assert _watch(http, token)["marker"] == markers[0]

    linked_public_key = generate_key_pair(ProtectionLevel.DAILY)[0].public_key
    Provisioning.issue_device_link_for_teammate(root, alice_hex, "ProjectX", linked_public_key)
    markers.append(_watch(http, token)["marker"])

    team_id = backend._lookup_session(token).team_id
    with sqlite3.connect(device_local_db_path(root, alice_hex)) as conn:
        conn.execute(
            "INSERT INTO peer_sender_key (team_id, group_id, sender_device_key_id, chain_id, chain_key, iteration, "
            "signing_public_key) VALUES (?, ?, x'01', x'02', x'03', 0, x'04')", (team_id, team_id))
    markers.append(_watch(http, token)["marker"])
    assert len(set(markers)) == 3

    with sqlite3.connect(device_local_db_path(root, alice_hex)) as conn:
        conn.execute("UPDATE peer_sender_key SET iteration = 9")  # using a key isn't news
    assert _watch(http, token)["marker"] == markers[2]
