"""How a push announced through ntfy wakes teammates' Hubs, without polling."""
import json
import pathlib
from types import SimpleNamespace

import anyio
import pytest

import small_sea_hub.backend as SmallSea
import small_sea_hub.server as Server
import small_sea_manager.provisioning as Provisioning
from small_sea_hub.adapters import SmallSeaNtfyAdapter, ntfy

PUSH = {"event": "message", "message": json.dumps({"event": "push", "count": 3})}
TEXT = {"event": "message", "message": "a linked device joined"}


def _app(**state):
    logger = SimpleNamespace(debug=lambda *_: None, info=lambda *_: None, warning=lambda *_: None)
    return SimpleNamespace(state=SimpleNamespace(
        watcher_lock=anyio.Lock(), watcher_passes_started=0, retrying_pushes=False, logger=logger,
        backend=SimpleNamespace(unsent_pushes={}, unraised_counts={}), heard_pushes={}, **state))


def _count_passes(monkeypatch):
    passes = []

    async def record(_app):
        passes.append("pass")
        await anyio.sleep(0.05)

    monkeypatch.setattr(Server, "_watcher_pass", record)
    return passes


async def _until(condition):
    with anyio.fail_after(10):
        while not condition():
            await anyio.sleep(0.01)


def test_the_listener_checks_on_each_push_and_after_a_dead_connection(monkeypatch):
    """The server goes silent without closing, so only the silence limit can reveal it."""
    passes = _count_passes(monkeypatch)
    monkeypatch.setattr(ntfy, "SILENCE_LIMIT", 0.5)
    monkeypatch.setattr(Server, "NTFY_RECONNECT_DELAY", 0.01)
    connections = []

    async def serve(stream):
        async with stream:
            await stream.receive()
            connections.append(stream)
            events = [{"event": "open"}]
            if len(connections) == 1:
                events += [TEXT, PUSH, {"event": "keepalive"}]
            body = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
            await stream.send(f"HTTP/1.1 200 OK\r\n\r\n{body}".encode())
            await anyio.sleep_forever()

    async def scenario():
        async with await anyio.create_tcp_listener(local_host="127.0.0.1") as listener, \
                anyio.create_task_group() as tasks:
            port = listener.extra(anyio.abc.SocketAttribute.local_port)
            tasks.start_soon(listener.serve, serve)
            app = _app()
            tasks.start_soon(Server._ntfy_listener_loop, app, f"http://127.0.0.1:{port}", "berth")
            await _until(lambda: len(passes) == 2)  # the connection and the push, not the text
            assert len(connections) == 1
            await _until(lambda: len(passes) == 3)  # caught up after reconnecting
            assert len(connections) == 2
            assert [list(counts) for counts in app.state.heard_pushes.values()] == [[3]]
            tasks.cancel_scope.cancel()

    anyio.run(scenario)


def test_callers_waiting_for_a_pass_share_the_next_one(monkeypatch):
    passes = _count_passes(monkeypatch)

    async def scenario():
        app = _app()
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(Server._run_watcher_pass, app)
            await _until(lambda: len(passes) == 1)
            # This pass may already have read what these callers were told about.
            for _ in range(5):
                tasks.start_soon(Server._run_watcher_pass, app)

    anyio.run(scenario)
    assert len(passes) == 2


def test_an_interval_of_zero_checks_once_and_never_polls(monkeypatch):
    passes = _count_passes(monkeypatch)

    async def scenario():
        with anyio.fail_after(10):
            await Server._peer_watcher_loop(_app(watcher_interval=0))

    anyio.run(scenario)
    assert len(passes) == 1


@pytest.fixture
def team_session(playground_dir):
    """Alice's Files session in a team, with an ntfy server that nothing answers."""
    root = pathlib.Path(playground_dir)
    alice = Provisioning.create_new_participant(root, "Alice")
    Provisioning.create_team(root, alice, "ProjectX")
    Provisioning.register_app_for_participant(root, alice, "OtherApp")
    Provisioning.activate_app_for_team(root, alice, "ProjectX", "OtherApp")
    backend = SmallSea.SmallSeaBackend(root_dir=root, auto_approve_sessions=True)
    pending, pin = backend.request_session("Alice", "OtherApp", "ProjectX", "Smoke Tests")
    session = backend.confirm_session(pending, pin)
    return backend, alice, session.hex() if isinstance(session, bytes) else session


def test_a_push_that_ntfy_refuses_is_retried(team_session, monkeypatch):
    backend, alice, session_hex = team_session
    Provisioning.add_notification_service(backend.root_dir, alice, "ntfy", "http://ntfy.test")
    monkeypatch.setattr(Server, "PUSH_RETRY_DELAYS", (0.01,) * 5)
    sent = []

    def publish(self, message, title=None):
        sent.append((self.topic, message))
        return (len(sent) == 3, "id", "refused")

    monkeypatch.setattr(SmallSeaNtfyAdapter, "publish", publish)
    ss_session = backend._lookup_session(session_hex)

    async def scenario():
        app = _app()
        app.state.backend = backend
        backend._ntfy_publish_signal(ss_session, 7)
        async with anyio.create_task_group() as tasks:
            app.state.task_group = tasks
            Server._retry_announcements(app)

    anyio.run(scenario)
    assert sent == [(f"ss-{ss_session.berth_id.hex()}", json.dumps({"event": "push", "count": 7}))] * 3
    assert backend.unsent_pushes == {}


@pytest.mark.parametrize("protocol", ["ntfy", "gotify"])
def test_the_recipient_gets_a_text_alert_on_their_own_service(team_session, monkeypatch, protocol):
    """The sender may use a different server or no service at all."""
    backend, alice, session_hex = team_session
    Provisioning.add_notification_service(backend.root_dir, alice, protocol, "http://recipient.test", access_key="k")
    sent = []
    adapter = backend._make_notification_adapter(backend._lookup_session(session_hex))
    monkeypatch.setattr(type(adapter), "publish", lambda self, message, title=None:
                        sent.append((self.base_url, message)) or (True, "id", None))
    app = _app()
    app.state.backend = backend

    anyio.run(Server._send_peer_notification, app, session_hex, "berth", app.state.logger)

    assert sent == [("http://recipient.test", "A teammate has pushed new data")]
    assert not Server._is_push({"message": sent[0][1]})


def test_a_count_that_storage_refuses_is_raised_and_announced_later(team_session, monkeypatch):
    """Even after a whole round of retries has failed."""
    backend, alice, session_hex = team_session
    Provisioning.add_notification_service(backend.root_dir, alice, "ntfy", "http://ntfy.test")
    monkeypatch.setattr(Server, "PUSH_RETRY_DELAYS", (0.01,) * 3)
    sent, stored, down = [], {}, [True]
    monkeypatch.setattr(SmallSeaNtfyAdapter, "publish",
                        lambda self, message, title=None: sent.append(json.loads(message)) or (True, "id", None))

    class Storage:
        def download(self, path):
            if down[0]:
                raise OSError("no network")
            return False, None, SimpleNamespace(absent=True)

        def upload_fresh(self, path, data):
            stored[path] = data
            return True, "etag", "ok"

    monkeypatch.setattr(backend, "_make_storage_adapter", lambda _session: Storage())
    ss_session = backend._lookup_session(session_hex)

    async def scenario():
        app = _app(own_counts={}, peer_signal_events={})
        app.state.backend = backend
        with pytest.raises(OSError):
            backend._bump_berth_signal(ss_session, session_hex)
        for storage_down in (True, False):
            down[0] = storage_down
            async with anyio.create_task_group() as tasks:
                app.state.task_group = tasks
                Server._retry_announcements(app)
            assert bool(stored) != storage_down
        assert app.state.own_counts == {Server._own_count_key(ss_session): 1}

    anyio.run(scenario)
    assert sent == [{"event": "push", "count": 1}]
    assert backend.unraised_counts == {}


def _alerts(monkeypatch, *rounds, heard=(), server="http://shared.test"):
    """Who is alerted in each watcher pass, as Carol's count takes each value in rounds."""
    sessions = {name: SimpleNamespace(berth_id=b"b", participant_id=person)
                for name, person in (("alice", b"a"), ("alice-tab", b"a"), ("bob", b"b"))}
    berth = b"b".hex()
    peers = {(name, "carol"): {"berth_id_hex": berth} for name in sessions}
    app = _app(watched_sessions={}, watched_peers=peers, peer_counts={}, peer_signal_events={}, own_counts={})
    app.state.heard_pushes[("http://shared.test", berth)] = heard
    sent, counts = [], []
    app.state.backend = SimpleNamespace(
        _lookup_session=sessions.__getitem__,
        get_peer_core_signal_etag=lambda *_: None,
        get_peer_signal=lambda *_: ({berth: counts[-1]}, f"etag-{counts[-1]}"),
        _make_notification_adapter=lambda _: SmallSeaNtfyAdapter(server, "ss-" + berth),
        send_notification=lambda name, *args, **kwargs: sent.append(name) or (True, "id", None),
    )

    async def inbox(*args, **kwargs):
        return True

    monkeypatch.setattr(Server, "_process_runtime_inbox_from_teammate", inbox)
    alerted = []
    for count in rounds:
        counts.append(count)
        anyio.run(Server._watcher_pass, app)
        alerted.append(list(sent))
        sent.clear()
    return alerted


def test_two_participants_sharing_a_hub_each_get_one_alert_per_berth(monkeypatch):
    assert _alerts(monkeypatch, 1, 2)[1] == ["alice", "bob"]


def test_a_count_seen_for_the_first_time_alerts_nobody(monkeypatch):
    """After a restart every earlier push would otherwise look new."""
    assert _alerts(monkeypatch, 7, 7) == [[], []]


def test_nobody_is_alerted_to_a_push_whose_announcement_they_already_got(monkeypatch):
    assert _alerts(monkeypatch, 1, 2, 3, heard=[2]) == [[], [], ["alice", "bob"]]
    assert _alerts(monkeypatch, 1, 2, heard=[2], server="http://other.test")[1] == ["alice", "bob"]


def test_one_berth_on_two_servers_has_separate_listeners_and_pending_pushes(team_session, monkeypatch):
    backend, _, session = team_session
    ss = backend._lookup_session(session)
    berth = ss.berth_id.hex()
    started = []
    app = _app(ntfy_listener_berths=set(), task_group=SimpleNamespace(
        start_soon=lambda _loop, _app, url, _berth: started.append(url)))
    app.state.backend = backend
    first, second = "http://one.test", "http://two.test"
    monkeypatch.setattr(backend, "_make_notification_adapter", lambda _: adapter)
    monkeypatch.setattr(SmallSeaNtfyAdapter, "publish", lambda self, *args, **kwargs:
                        (self.base_url == second, None, "offline"))
    for url in (first, second, second):
        adapter = SmallSeaNtfyAdapter(url, "ss-" + berth)
        Server._maybe_start_ntfy_listener(app, ss, berth)
        backend._ntfy_publish_signal(ss, 1)
    assert started == [first, second]
    assert list(backend.unsent_pushes) == [(first, "ss-" + berth)]


def test_a_session_on_any_berth_also_listens_for_pushes_to_core(team_session, monkeypatch):
    """Teammates deliver upload keys to Core, and no poll would find them."""
    backend, alice, session_hex = team_session
    Provisioning.add_notification_service(backend.root_dir, alice, "ntfy", "http://ntfy.test")
    ss_session = backend._lookup_session(session_hex)
    started = []
    state = Server.app.state
    for name, value in dict(
        backend=backend, logger=backend.logger, watched_sessions={}, watched_peers={},
        peer_signal_events={}, ntfy_listener_berths=set(),
        task_group=SimpleNamespace(start_soon=lambda _loop, _app, _url, berth: started.append(berth)),
    ).items():
        monkeypatch.setattr(state, name, value, raising=False)

    Server._register_session_peers(session_hex)

    core = backend._core_berth_view(ss_session).berth_id
    assert started == [ss_session.berth_id.hex(), core.hex()]
    assert core != ss_session.berth_id
