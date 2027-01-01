"""Micro tests for when the web Manager exchanges Core with this person's other devices."""
import anyio
import pytest
from fastapi.testclient import TestClient

import small_sea_manager.web as manager_web
from small_sea_client.client import SmallSeaHubUnavailable
from small_sea_manager import provisioning
from small_sea_manager.manager import TeamManager


class _Hub:
    """Stands in for the Hub's wait call and for the exchange itself."""

    def __init__(self, manager, monkeypatch):
        self.marker = 0
        self.changed = anyio.Event()
        self.waits, self.exchanged, self.broken = 0, [], None
        self.down = False
        monkeypatch.setattr(manager, "wait_for_team_news", self.wait)
        monkeypatch.setattr(manager, "exchange_core_with_own_devices", self.exchange)
        monkeypatch.setattr(manager, "take_in_teammates_core", self.take_in)
        self.took_in = []

    def news(self):
        self.marker += 1
        self.changed.set()
        self.changed = anyio.Event()

    async def wait(self, team, since, timeout):
        self.waits += 1
        if self.down:
            raise SmallSeaHubUnavailable()
        with anyio.move_on_after(timeout):
            while self.marker == since:
                await self.changed.wait()
        return self.marker

    async def take_in(self, team):
        self.took_in.append((team, self.marker))
        return "took in 0, 0 waiting for the person"

    async def exchange(self, team):
        self.exchanged.append((team, self.marker))
        if self.broken:
            raise self.broken
        return "up_to_date"


@pytest.fixture
def manager(tmp_path):
    return TeamManager(tmp_path, provisioning.create_new_participant(tmp_path, "Alice"))


def _run(manager, scenario, retry=60):
    async def body():
        with anyio.fail_after(10):
            async with anyio.create_task_group() as background:
                background.start_soon(manager_web._exchange_with_own_devices, manager, retry)
                await anyio.wait_all_tasks_blocked()
                await scenario()
                background.cancel_scope.cancel()

    anyio.run(body)


def test_it_exchanges_once_when_a_team_is_connected_and_once_for_each_piece_of_news(manager, monkeypatch):
    hub = _Hub(manager, monkeypatch)

    async def scenario():
        manager.set_session("NoteToSelf", "token")
        await anyio.wait_all_tasks_blocked()
        assert hub.exchanged == [] and hub.waits == 0
        manager.set_session("Garden", "token")
        await anyio.wait_all_tasks_blocked()
        manager.set_session("Garden", "newer token")
        await anyio.wait_all_tasks_blocked()
        assert hub.exchanged == [("Garden", 0)]
        hub.news()
        await anyio.wait_all_tasks_blocked()
        assert hub.exchanged == [("Garden", 0), ("Garden", 1)]

    _run(manager, scenario)


def test_a_wait_that_ends_without_news_exchanges_nothing(manager, monkeypatch):
    hub = _Hub(manager, monkeypatch)
    monkeypatch.setattr(manager_web, "_HUB_WAIT", 0.01)
    manager.set_session("Garden", "token")

    async def scenario():
        while hub.waits < 5:
            await anyio.sleep(0.01)
        assert len(hub.exchanged) == 1

    _run(manager, scenario)


def test_news_during_an_exchange_leads_to_another(manager, monkeypatch):
    hub = _Hub(manager, monkeypatch)

    async def exchange(team):
        await hub.exchange(team)
        if len(hub.exchanged) == 1:
            hub.news()

    monkeypatch.setattr(manager, "exchange_core_with_own_devices", exchange)
    manager.set_session("Garden", "token")

    async def scenario():
        await anyio.wait_all_tasks_blocked()
        assert hub.exchanged == [("Garden", 0), ("Garden", 1)]

    _run(manager, scenario)


def test_a_failed_exchange_is_retried_after_a_while(manager, monkeypatch):
    hub = _Hub(manager, monkeypatch)
    hub.broken = RuntimeError("storage is down")
    manager.set_session("Garden", "token")

    async def scenario():
        while len(hub.exchanged) < 3:
            await anyio.sleep(0.01)
        hub.broken = None
        await anyio.sleep(0.1)  # long enough for the retry that succeeds
        settled = len(hub.exchanged)
        await anyio.sleep(0.1)
        assert len(hub.exchanged) == settled

    _run(manager, scenario, retry=0.02)


def test_news_cuts_the_wait_after_a_failure_short(manager, monkeypatch):
    hub = _Hub(manager, monkeypatch)
    hub.broken = RuntimeError("no key for that yet")
    manager.set_session("Garden", "token")

    async def scenario():
        assert len(hub.exchanged) == 1
        hub.broken = None
        hub.news()
        await anyio.wait_all_tasks_blocked()
        assert len(hub.exchanged) == 2

    _run(manager, scenario, retry=60)


def test_it_carries_on_once_a_stopped_hub_is_back(manager, monkeypatch):
    hub = _Hub(manager, monkeypatch)
    hub.down = True
    manager.set_session("Garden", "token")

    async def scenario():
        while hub.waits < 3:
            await anyio.sleep(0.01)
        assert hub.exchanged == []
        hub.down = False
        while not hub.exchanged:
            await anyio.sleep(0.01)

    _run(manager, scenario, retry=0.02)


def test_news_arriving_just_after_disconnect_cannot_start_an_exchange(manager, monkeypatch):
    hub = _Hub(manager, monkeypatch)
    manager.set_session("Garden", "token")

    async def scenario():
        assert hub.waits == 2  # waiting for news after the initial exchange
        manager.clear_session("Garden")
        hub.news()
        await anyio.wait_all_tasks_blocked()
        assert hub.exchanged == [("Garden", 0)]

    _run(manager, scenario)


def test_disconnecting_a_team_stops_its_exchange_until_it_is_connected_again(manager, monkeypatch):
    hub = _Hub(manager, monkeypatch)
    monkeypatch.setattr(manager_web, "_HUB_WAIT", 0.01)
    manager.set_session("Garden", "token")

    async def scenario():
        manager.clear_session("Garden")
        await anyio.sleep(0.05)
        waits = hub.waits
        hub.news()
        await anyio.sleep(0.05)
        assert hub.waits == waits and len(hub.exchanged) == 1
        manager.set_session("Garden", "token")
        await anyio.sleep(0.05)
        assert len(hub.exchanged) == 2

    _run(manager, scenario)


def test_the_web_app_runs_the_exchange_and_stops_it_on_shutdown(tmp_path, monkeypatch):
    app = manager_web.create_app(str(tmp_path), provisioning.create_new_participant(tmp_path, "Alice"))
    hub = _Hub(app.state.manager, monkeypatch)
    app.state.manager.set_session("Garden", "token")
    with TestClient(app) as http:
        http.get("/")
    assert hub.exchanged == [("Garden", 0)]
