"""Micro tests: signing in to storage from the Manager's page, through a real Hub, with fake providers."""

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
from fake_google_drive import DRIVE_UPLOAD, DRIVE_UPLOAD_V2, FakeDrive  # noqa: E402

APP_KEY = "our-app"
PROTOCOL = {FakeDropbox: "dropbox", FakeDrive: "gdrive"}


class Alice:
    """Her Manager's page, connected to her Hub, and what is stored."""

    def __init__(self, root, cloud):
        self.root, self.cloud, self.protocol = root, cloud, PROTOCOL[type(cloud)]
        self.me = provisioning.create_new_participant(root, "Alice")
        hub_app.state.backend = SmallSea.SmallSeaBackend(root_dir=str(root), auto_approve_sessions=True)
        app = create_app(str(root), self.me)
        app.state.manager = TeamManager(root, self.me, _http_client=TestClient(hub_app))
        self.manager = app.state.manager
        self.page = TestClient(app)

    def connects(self):
        assert self.page.post("/session/request").status_code == 200
        return self

    def asks(self, **data):
        return self.page.post(f"/cloud-storage/{self.protocol}/sign-in", data=data)

    def begins(self, **data):
        reply = self.asks(**data)
        assert "HX-Redirect" in reply.headers, reply.text
        return self.cloud.approve(reply.headers["HX-Redirect"])

    def comes_back(self, params):
        reply = self.page.get(f"/cloud-storage/{self.protocol}/done", params=params, follow_redirects=False)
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


@pytest.fixture(autouse=True)
def our_apps(monkeypatch, tmp_path):
    """The apps that this copy of Small Sea has, whatever this computer's own are."""
    monkeypatch.setenv("SMALL_SEA_DROPBOX_APP_KEY", APP_KEY)
    providers = tmp_path / "providers.toml"
    providers.write_text(f'[gdrive]\nclient_id = "{APP_KEY}"\nclient_secret = "{FakeDrive.client_secret}"\n')
    monkeypatch.setattr(storage_sign_in, "PROVIDERS_FILE", providers)
    return providers


@pytest.fixture(params=[FakeDropbox, FakeDrive], ids=["dropbox", "drive"])
def cloud(request):
    fake = request.param()
    with respx.mock(assert_all_called=False) as router:
        fake.install(router)
        yield fake


@pytest.fixture
def alice(playground_dir, cloud):
    return Alice(pathlib.Path(playground_dir), cloud)


def test_signing_in_connects_once_a_teammate_could_read(alice, cloud):
    return_address, params = alice.connects().begins()
    assert return_address == f"http://localhost:80/cloud-storage/{alice.protocol}/done"
    page = alice.comes_back(params)
    assert "Checking that sharing works" in page and "Connected." not in page

    assert "Connected." in alice.checks()
    assert cloud.files == {} and cloud.anonymous_hosts
    assert "Connected." in alice.page.get("/cloud-storage").text
    [account] = alice.accounts()
    assert (account["protocol"], account["client_id"], account["account_id"]) == (
        alice.protocol, APP_KEY, cloud.account_id)
    [(secret, refresh, access)] = alice.credentials()
    assert secret == cloud.client_secret and refresh in cloud.sign_ins and access
    assert refresh not in page and access not in page


def test_the_hub_renews_the_sign_in(alice, cloud):
    alice.connects().signs_in()
    [(secret, refresh, before)] = alice.credentials(set_to="token_expiry = '2000-01-01T00:00:00+00:00'")
    assert "Connected." in alice.checks()
    [(_secret, still, after)] = alice.credentials()
    assert still == refresh and after != before
    expected = {"client_id": APP_KEY, "refresh_token": refresh, "grant_type": "refresh_token"}
    assert cloud.token_requests[-1] == (expected if secret is None else {**expected, "client_secret": secret})


def test_signing_in_twice_keeps_one_account(alice):
    alice.connects().signs_in()
    alice.signs_in()
    assert len(alice.accounts()) == 1


def test_a_device_that_inherited_the_account_must_use_the_same_one(alice, cloud):
    alice.connects().signs_in()
    [account] = alice.accounts()
    assert "No credentials saved" in alice.page.post(f"/cloud-storage/{account['id']}/disconnect").text
    cloud.account_id = "work"
    assert "You signed in to a different" in alice.signs_in(storage_id=account["id"])
    assert alice.credentials() == [] and alice.accounts()[0]["credentials_on_this_device"] is False

    cloud.account_id = type(cloud).account_id
    assert "Checking that sharing works" in alice.signs_in(storage_id=account["id"])
    assert len(alice.accounts()) == len(alice.credentials()) == 1


def test_an_account_whose_owner_is_unknown_cant_be_signed_in_to(alice, cloud):
    old = provisioning.add_cloud_storage(
        alice.root, alice.me, protocol=alice.protocol, url="https://example.com", client_id=APP_KEY,
        refresh_token="old", access_token="old")
    page = alice.connects().page.get("/cloud-storage").text
    assert "Small Sea doesn't know which" in page and f'value="{old}"' not in page
    reply = alice.asks(storage_id=old)
    assert "HX-Redirect" not in reply.headers and "as a new one" in reply.text
    alice.signs_in()
    assert [account["account_id"] for account in alice.accounts()] == [None, cloud.account_id]


@pytest.mark.parametrize("params", [
    {"error": "access_denied"}, {"code": "stolen", "state": "made up"}, {"code": "no state"}])
def test_coming_back_without_a_sign_in_of_ours_changes_nothing(alice, cloud, params):
    alice.connects().begins()
    assert "notice-err" in alice.comes_back(params)
    assert alice.accounts() == [] and cloud.token_requests == []
    assert "notice-err" not in alice.page.get("/cloud-storage").text


def test_a_sign_in_works_once_and_not_for_long(alice, monkeypatch):
    _address, params = alice.connects().begins()
    alice.comes_back(params)
    assert "Start it again" in alice.comes_back(params)
    _address, params = alice.begins()
    later = storage_sign_in.time.monotonic() + 16 * 60
    monkeypatch.setattr(storage_sign_in.time, "monotonic", lambda: later)
    assert "Start it again" in alice.comes_back(params)


def test_what_to_do_first_is_said_before_leaving_the_page(alice):
    reply = alice.asks()
    assert "HX-Redirect" not in reply.headers and "Connect to the Hub first" in reply.text


def test_only_providers_that_we_have_an_app_for_are_offered(alice, our_apps, monkeypatch):
    page = alice.connects().page.get("/cloud-storage").text
    assert "Connect Dropbox" in page and "Connect Google Drive" in page
    monkeypatch.delenv("SMALL_SEA_DROPBOX_APP_KEY")
    monkeypatch.setattr(storage_sign_in, "DROPBOX_APP_KEY", "")
    for contents in ("", "not [ toml", '[gdrive]\nclient_id = "no secret"\n'):
        our_apps.write_text(contents)
        page = alice.page.get("/cloud-storage").text
        assert "Connect Dropbox" not in page and "Connect Google Drive" not in page
    assert "HX-Redirect" not in alice.asks().headers


@pytest.mark.parametrize("settings", [
    'gdrive = "disabled"',
    "gdrive = [1]",
    "[gdrive]",
    '[gdrive]\nclient_id = "an-id"',
    '[gdrive]\nclient_id = ""\nclient_secret = ""',
    '[gdrive]\nclient_id = "an-id"\nclient_secret = "  "',
    "[gdrive]\nclient_id = 1\nclient_secret = 2",
    "not toml",
])
def test_a_mistake_in_googles_settings_leaves_dropbox(alice, our_apps, settings):
    our_apps.write_text(settings)
    page = alice.page.get("/cloud-storage")
    assert page.status_code == 200
    assert "Connect Dropbox" in page.text and "Connect Google Drive" not in page.text


@pytest.mark.parametrize("cloud", [FakeDrive], indirect=True)
def test_drive_cant_use_another_apps_account(alice, our_apps):
    """A secret goes with one app, and teammates' other devices may have registered with another."""
    alice.connects().signs_in()
    our_apps.write_text('[gdrive]\nclient_id = "another"\nclient_secret = "another"\n')
    reply = alice.asks(storage_id=alice.accounts()[0]["id"])
    assert "HX-Redirect" not in reply.headers and "lacks the app" in reply.text


@pytest.mark.parametrize("cloud", [FakeDrive], indirect=True)
def test_drive_isnt_connected_if_the_person_didnt_allow_it(alice, cloud):
    cloud.scope = "openid"
    assert "Sign in again" in alice.connects().signs_in()
    assert alice.accounts() == []


def _full(cloud):
    cloud.refuse_uploads = "path/insufficient_space/.."
    cloud.full = True


def _private(cloud):
    cloud.refuse_links = cloud.refuse_sharing = True


def _revoked(cloud):
    cloud.sign_ins.clear()


def _down(cloud):
    cloud.tokens_down = True


@pytest.mark.parametrize("broken, said", [
    (_full, "Free some space"), (_private, "teammates couldn&#39;t read"),
    (_revoked, "no longer accepts"), (_down, "didn&#39;t answer")])
def test_a_check_that_fails_says_what_to_do(alice, cloud, broken, said):
    alice.connects().signs_in()
    alice.credentials(set_to="token_expiry = '2000-01-01T00:00:00+00:00'")
    broken(cloud)
    page = alice.checks()
    assert said in page and "Connected." not in page
    assert len(alice.credentials()) == 1 and cloud.files == {}


def test_a_renewal_that_ends_after_a_new_sign_in_leaves_the_new_one_alone(alice, monkeypatch):
    alice.connects().signs_in()
    alice.credentials(set_to="token_expiry = '2000-01-01T00:00:00+00:00'")
    refresh = {"dropbox": "refresh_dropbox_token", "gdrive": "refresh_google_token"}[alice.protocol]
    real = getattr(SmallSea, refresh)

    def slow(*args):
        result = real(*args)
        alice.credentials(set_to="refresh_token = 'newer', access_token = 'newer'")
        return result

    monkeypatch.setattr(SmallSea, refresh, slow)
    alice.checks()
    assert alice.credentials() == [(alice.cloud.client_secret, "newer", "newer")]


class SlowUploads:
    """Holds each upload until told to go on, and counts how many are held at once."""

    def __init__(self, cloud):
        self.cloud, self.held, self.most = cloud, 0, 0
        self.arrived, self.go = anyio.Event(), anyio.Event()
        if isinstance(cloud, FakeDropbox):
            self.reply = cloud.upload
            cloud.router.post(f"{DROPBOX_CONTENT}/files/upload").mock(side_effect=self.upload)
        else:
            self.reply = cloud.api
            # Put ahead of the route that answers everything else, which is first in line.
            cloud.router.routes._routes.insert(0, cloud.router.route(
                url__regex=f"^({DRIVE_UPLOAD}|{DRIVE_UPLOAD_V2})/").mock(side_effect=self.upload))

    async def upload(self, request):
        self.held += 1
        self.most = max(self.most, self.held)
        self.arrived.set()
        try:
            await self.go.wait()
            await anyio.sleep(0.01)
        finally:
            self.held -= 1
        return self.reply(request)


def _while_uploads_are_slow(alice, scenario):
    """Run scenario(slow, hub) in the Hub's own event loop, where hub is Alice's session with a place to put files."""
    alice.connects().signs_in()
    anyio.run(alice.manager.push_note_to_self)
    session = {"Authorization": f"Bearer {alice.manager.note_to_self_token_if_active()}"}

    async def run():
        with anyio.fail_after(10):
            slow = SlowUploads(alice.cloud)
            async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(hub_app), base_url="http://hub", headers=session) as hub:
                await scenario(slow, hub)

    anyio.run(run)


def _file(path, **more):
    return {"path": path, "data": base64.b64encode(path.encode()).decode(), **more}


def test_the_hub_answers_others_while_uploads_are_slow(alice):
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

    _while_uploads_are_slow(alice, scenario)


def test_uploads_that_overlap_all_arrive(alice):
    """Each adds itself to the same list of files, which only one of them can change at a time."""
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

    _while_uploads_are_slow(alice, scenario)


def test_an_upload_that_is_cancelled_stops(alice):
    async def scenario(slow, hub):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(lambda: hub.post("/cloud_file", json=_file("gone.bundle")))
            await slow.arrived.wait()
            tasks.cancel_scope.cancel()
        assert slow.held == 0
        slow.go.set()
        assert (await hub.get("/cloud_file", params={"path": "gone.bundle"})).status_code == 404

    _while_uploads_are_slow(alice, scenario)
