"""Micro tests: signing in to Dropbox from the Manager's page, through a real Hub, with a fake Dropbox."""

import base64
import pathlib
import sqlite3
import sys
from urllib.parse import urlsplit

import anyio
import httpx
import pytest
import respx
import small_sea_hub.backend as SmallSea
import small_sea_manager.provisioning as provisioning
from fastapi.testclient import TestClient
from small_sea_hub.server import app as hub_app
from small_sea_manager import storage_sign_in
from small_sea_manager.manager import TeamManager
from small_sea_manager.web import create_app
from small_sea_note_to_self.db import device_local_db_path

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "small-sea-hub" / "tests"))
from fake_dropbox import DROPBOX_CONTENT, FakeDropbox  # noqa: E402

APP_KEY = "our-app"


class Alice:
    """Her Manager's page, connected to her Hub, and what is stored."""

    def __init__(self, root, dropbox):
        self.root, self.dropbox = root, dropbox
        self.me = provisioning.create_new_participant(root, "Alice")
        hub_app.state.backend = SmallSea.SmallSeaBackend(root_dir=str(root), auto_approve_sessions=True)
        app = create_app(str(root), self.me)
        app.state.manager = TeamManager(root, self.me, _http_client=TestClient(hub_app))
        self.manager = app.state.manager
        self.page = TestClient(app)

    def connects(self):
        assert self.page.post("/session/request").status_code == 200
        return self

    def begins(self, **data):
        reply = self.page.post("/cloud-storage/dropbox/sign-in", data=data)
        assert "HX-Redirect" in reply.headers, reply.text
        return self.dropbox.approve(reply.headers["HX-Redirect"])

    def comes_back(self, params):
        reply = self.page.get(storage_sign_in.DROPBOX_RETURN_PATH, params=params, follow_redirects=False)
        assert reply.status_code == 303 and reply.headers["location"] == "/#cloud-storage"
        return self.page.get("/cloud-storage").text

    def signs_in(self, **data):
        return self.comes_back(self.begins(**data)[1])

    def checks(self):
        [account] = self.accounts()
        return self.page.post(f"/cloud-storage/{account['id']}/check").text

    def accounts(self):
        return self.manager.list_cloud_storage()

    def credentials(self, set_to=None):
        with sqlite3.connect(device_local_db_path(self.root, self.me)) as conn:
            if set_to:
                conn.execute(f"UPDATE cloud_storage_credential SET {set_to}")
            return conn.execute(
                "SELECT client_secret, refresh_token, access_token FROM cloud_storage_credential").fetchall()


@pytest.fixture
def dropbox():
    fake = FakeDropbox()
    with respx.mock(assert_all_called=False) as router:
        fake.install(router)
        yield fake


@pytest.fixture
def alice(playground_dir, dropbox, monkeypatch):
    monkeypatch.setenv("SMALL_SEA_DROPBOX_APP_KEY", APP_KEY)
    return Alice(pathlib.Path(playground_dir), dropbox)


def test_signing_in_connects_dropbox_once_a_teammate_could_read_from_it(alice, dropbox):
    return_address, params = alice.connects().begins()
    assert return_address == "http://localhost:80/cloud-storage/dropbox/done"
    page = alice.comes_back(params)
    assert "Checking that sharing works" in page and "Connected." not in page

    assert "Connected." in alice.checks()
    assert dropbox.files == {} and "dl.dropboxusercontent.com" in dropbox.anonymous_hosts
    assert "Connected." in alice.page.get("/cloud-storage").text
    [account] = alice.accounts()
    assert (account["protocol"], account["client_id"], account["account_id"]) == ("dropbox", APP_KEY, "dbid:alice")
    [(secret, refresh, access)] = alice.credentials()
    assert secret is None and refresh in dropbox.sign_ins and access
    assert refresh not in page and access not in page


def test_the_hub_renews_the_sign_in_without_a_secret(alice, dropbox):
    alice.connects().signs_in()
    [(_none, refresh, before)] = alice.credentials(set_to="token_expiry = '2000-01-01T00:00:00+00:00'")
    assert "Connected." in alice.checks()
    [(_none, still, after)] = alice.credentials()
    assert still == refresh and after != before
    assert dropbox.token_requests[-1] == {
        "client_id": APP_KEY, "refresh_token": refresh, "grant_type": "refresh_token"}


def test_signing_in_twice_keeps_one_account(alice):
    alice.connects().signs_in()
    alice.signs_in()
    assert len(alice.accounts()) == 1


def test_a_device_that_inherited_the_account_must_use_the_same_dropbox(alice, dropbox):
    alice.connects().signs_in()
    [account] = alice.accounts()
    assert "No credentials saved" in alice.page.post(f"/cloud-storage/{account['id']}/disconnect").text
    dropbox.account_id = "dbid:work"
    assert "different Dropbox account" in alice.signs_in(storage_id=account["id"])
    assert alice.credentials() == [] and alice.accounts()[0]["credentials_on_this_device"] is False

    dropbox.account_id = "dbid:alice"
    assert "Checking that sharing works" in alice.signs_in(storage_id=account["id"])
    assert len(alice.accounts()) == len(alice.credentials()) == 1


def test_an_account_whose_dropbox_is_unknown_cant_be_signed_in_to(alice):
    old = provisioning.add_cloud_storage(
        alice.root, alice.me, protocol="dropbox", url="https://api.dropboxapi.com", client_id=APP_KEY,
        refresh_token="old", access_token="old")
    page = alice.connects().page.get("/cloud-storage").text
    assert "know which Dropbox this account was" in page and f'value="{old}"' not in page
    reply = alice.page.post("/cloud-storage/dropbox/sign-in", data={"storage_id": old})
    assert "HX-Redirect" not in reply.headers and "as a new one" in reply.text
    alice.signs_in()
    assert [account["account_id"] for account in alice.accounts()] == [None, "dbid:alice"]


@pytest.mark.parametrize("params", [
    {"error": "access_denied"}, {"code": "stolen", "state": "made up"}, {"code": "no state"}])
def test_coming_back_without_a_sign_in_of_ours_changes_nothing(alice, dropbox, params):
    alice.connects().begins()
    assert "notice-err" in alice.comes_back(params)
    assert alice.accounts() == [] and dropbox.token_requests == []
    assert "notice-err" not in alice.page.get("/cloud-storage").text


def test_a_sign_in_works_once_and_not_for_long(alice, monkeypatch):
    _address, params = alice.connects().begins()
    alice.comes_back(params)
    assert "Start it again" in alice.comes_back(params)
    _address, params = alice.begins()
    later = storage_sign_in.time.monotonic() + 16 * 60
    monkeypatch.setattr(storage_sign_in.time, "monotonic", lambda: later)
    assert "Start it again" in alice.comes_back(params)


def test_what_to_do_first_is_said_before_leaving_the_page(alice, monkeypatch):
    reply = alice.page.post("/cloud-storage/dropbox/sign-in")
    assert "HX-Redirect" not in reply.headers and "Connect to the Hub first" in reply.text
    monkeypatch.delenv("SMALL_SEA_DROPBOX_APP_KEY")
    monkeypatch.setattr(storage_sign_in, "DROPBOX_APP_KEY", "")
    assert "Connect Dropbox" not in alice.page.get("/cloud-storage").text


def _full(dropbox):
    dropbox.refuse_uploads = "path/insufficient_space/.."


def _private(dropbox):
    dropbox.refuse_links = True


def _revoked(dropbox):
    dropbox.sign_ins.clear()


def _down(dropbox):
    dropbox.tokens_down = True


@pytest.mark.parametrize("broken, said", [
    (_full, "Free some space"), (_private, "teammates couldn&#39;t read"),
    (_revoked, "no longer accepts"), (_down, "didn&#39;t answer")])
def test_a_check_that_fails_says_what_to_do(alice, dropbox, broken, said):
    alice.connects().signs_in()
    alice.credentials(set_to="token_expiry = '2000-01-01T00:00:00+00:00'")
    broken(dropbox)
    page = alice.checks()
    assert said in page and "Connected." not in page
    assert len(alice.credentials()) == 1


def test_a_renewal_that_ends_after_a_new_sign_in_leaves_the_new_one_alone(alice, monkeypatch):
    alice.connects().signs_in()
    alice.credentials(set_to="token_expiry = '2000-01-01T00:00:00+00:00'")
    real = SmallSea.refresh_dropbox_token

    def slow(*args):
        result = real(*args)
        alice.credentials(set_to="refresh_token = 'newer', access_token = 'newer'")
        return result

    monkeypatch.setattr(SmallSea, "refresh_dropbox_token", slow)
    alice.checks()
    assert alice.credentials() == [(None, "newer", "newer")]


class SlowDropbox:
    """Holds each upload until told to go on, and counts how many are held at once."""

    def __init__(self, dropbox):
        self.dropbox, self.held, self.most = dropbox, 0, 0
        self.arrived, self.go = anyio.Event(), anyio.Event()
        dropbox.router.post(f"{DROPBOX_CONTENT}/files/upload").mock(side_effect=self.upload)

    async def upload(self, request):
        self.held += 1
        self.most = max(self.most, self.held)
        self.arrived.set()
        try:
            await self.go.wait()
            await anyio.sleep(0.01)
        finally:
            self.held -= 1
        return self.dropbox.upload(request)


def _while_dropbox_is_slow(alice, scenario):
    """Run scenario(slow, hub) in the Hub's own event loop, where hub is Alice's session with a place to put files."""
    alice.connects().signs_in()
    anyio.run(alice.manager.push_note_to_self)
    session = {"Authorization": f"Bearer {alice.manager.note_to_self_token_if_active()}"}

    async def run():
        with anyio.fail_after(10):
            slow = SlowDropbox(alice.dropbox)
            async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(hub_app), base_url="http://hub", headers=session) as hub:
                await scenario(slow, hub)

    anyio.run(run)


def _file(path, **more):
    return {"path": path, "data": base64.b64encode(path.encode()).decode(), **more}


def test_the_hub_answers_others_while_dropbox_is_slow(alice):
    async def scenario(slow, hub):
        async def upload():
            replies.append(await hub.post("/cloud_file", json=_file("one.bundle", notify=True)))

        replies = []
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(upload)
            await slow.arrived.wait()
            assert (await hub.get("/session/info")).status_code == 200
            assert not replies
            slow.go.set()
        assert replies[0].status_code == 200, replies[0].text
        got = await hub.get("/cloud_file", params={"path": "one.bundle"})
        assert got.content == b"one.bundle"

    _while_dropbox_is_slow(alice, scenario)


def test_uploads_that_overlap_all_arrive(alice):
    """Each adds itself to the same list of files, which Dropbox lets only one of them change at a time."""
    names = [f"{n}.bundle" for n in range(4)]

    async def scenario(slow, hub):
        slow.go.set()
        replies = {}

        async def upload(name):
            replies[name] = await hub.post("/cloud_file", json=_file(name, expected_etag="*", notify=True))

        async with anyio.create_task_group() as tasks:
            for name in names:
                tasks.start_soon(upload, name)
        assert slow.most > 1
        assert {name: reply.status_code for name, reply in replies.items()} == dict.fromkeys(names, 200)
        for name in names:
            got = await hub.get("/cloud_file", params={"path": name})
            assert got.content == name.encode()
        [folder] = {path.split("/")[1] for path in slow.dropbox.files}
        assert set(names) <= set(slow.dropbox.index(folder))

    _while_dropbox_is_slow(alice, scenario)


def test_an_upload_that_is_cancelled_stops(alice):
    async def scenario(slow, hub):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(lambda: hub.post("/cloud_file", json=_file("gone.bundle")))
            await slow.arrived.wait()
            tasks.cancel_scope.cancel()
        assert slow.held == 0
        slow.go.set()
        assert (await hub.get("/cloud_file", params={"path": "gone.bundle"})).status_code == 404

    _while_dropbox_is_slow(alice, scenario)
