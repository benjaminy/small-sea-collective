"""Micro tests for indexed Dropbox berths: the owner's IndexedStorageAdapter and a teammate's IndexReader.

A stateful fake of the Dropbox endpoints the adapter uses stands in for the
service, through respx. The real-provider runs live in
Experiments/real_providers/.
"""

import itertools
import json
import threading

import httpx
import pytest
import respx

from small_sea_hub.adapters.dropbox import DROPBOX_API, DROPBOX_CONTENT, SmallSeaDropboxAdapter
from small_sea_hub.adapters.indexed import (
    INDEX_PATH,
    INDEX_READ_HOSTS,
    IndexedStorageAdapter,
    IndexReader,
    decode_index,
    read_route_kind,
)
from small_sea_hub.backend import BerthCloudRecord, SmallSeaBackend
from small_sea_hub.cloud_errors import CloudMaterializationFailedExn, CloudSetupIncompleteExn

FOLDER = "berth-1"


class FakeDropbox:
    """Files by path, revisions, file IDs and shared links, as the adapter sees them."""

    def __init__(self):
        self.files = {}  # path -> {"id", "data", "rev"}
        self.links = {}  # path -> url
        self.ids = itertools.count(1)
        self.revs = itertools.count(1)
        self.lose_reply_for = set()  # paths whose next upload lands but whose reply is lost
        self.anonymous_hosts = []
        self.refuse_links = False

    def install(self, router):
        router.post(f"{DROPBOX_CONTENT}/files/upload").mock(side_effect=self.upload)
        router.post(f"{DROPBOX_CONTENT}/files/download").mock(side_effect=self.download)
        router.post(f"{DROPBOX_API}/files/get_metadata").mock(side_effect=self.get_metadata)
        router.post(f"{DROPBOX_API}/sharing/list_shared_links").mock(side_effect=self.list_links)
        router.post(f"{DROPBOX_API}/sharing/create_shared_link_with_settings").mock(
            side_effect=self.create_link
        )
        router.get(host="www.dropbox.com").mock(side_effect=self.anonymous)
        router.get(host="dl.dropboxusercontent.com").mock(side_effect=self.anonymous)

    @staticmethod
    def conflict(summary):
        return httpx.Response(409, json={"error_summary": summary, "error": {".tag": "path"}})

    def upload(self, request):
        arg = json.loads(request.headers["Dropbox-API-Arg"])
        path, mode = arg["path"], arg["mode"]
        existing = self.files.get(path)
        if mode[".tag"] == "add" and existing is not None:
            return self.conflict("path/conflict/file/..")
        if mode[".tag"] == "update" and (existing is None or existing["rev"] != mode["update"]):
            return self.conflict("path/conflict/file/..")
        file_id = existing["id"] if existing else f"id:{next(self.ids)}"
        self.files[path] = {"id": file_id, "data": request.content, "rev": f"rev{next(self.revs)}"}
        if path in self.lose_reply_for:
            self.lose_reply_for.discard(path)
            raise httpx.ReadTimeout("simulated: the write landed but the reply was lost")
        return httpx.Response(200, json={"id": file_id, "rev": self.files[path]["rev"]})

    def download(self, request):
        path = json.loads(request.headers["Dropbox-API-Arg"])["path"]
        f = self.files.get(path)
        if f is None:
            return httpx.Response(409, json={"error_summary": "path/not_found/",
                                             "error": {".tag": "path", "path": {".tag": "not_found"}}})
        return httpx.Response(200, content=f["data"],
                              headers={"Dropbox-API-Result": json.dumps({"rev": f["rev"]})})

    def get_metadata(self, request):
        return httpx.Response(200, json={"id": self.files[json.loads(request.content)["path"]]["id"]})

    def list_links(self, request):
        path = json.loads(request.content)["path"]
        links = [{"url": self.links[path]}] if path in self.links else []
        return httpx.Response(200, json={"links": links})

    def create_link(self, request):
        path = json.loads(request.content)["path"]
        if self.refuse_links:
            return httpx.Response(403, json={"error_summary": "no_permission/.."})
        if path in self.links:
            return httpx.Response(409, json={"error_summary": "shared_link_already_exists/.."})
        file_id = self.files[path]["id"].removeprefix("id:")
        self.links[path] = f"https://www.dropbox.com/scl/fi/{file_id}/x?dl=0"
        return httpx.Response(200, json={"url": self.links[path]})

    def anonymous(self, request):
        self.anonymous_hosts.append(request.url.host)
        file_id = request.url.path.split("/")[3] if request.url.host == "www.dropbox.com" else \
            request.url.path.strip("/")
        if request.url.host == "www.dropbox.com":
            return httpx.Response(302, headers={"location": f"https://dl.dropboxusercontent.com/{file_id}"})
        for f in self.files.values():
            if f["id"] == f"id:{file_id}":
                return httpx.Response(200, content=f["data"],
                                      headers={"content-type": "application/octet-stream"})
        return httpx.Response(200, content=b"<html>gone</html>", headers={"content-type": "text/html"})

    def index(self):
        return decode_index(self.files[f"/{FOLDER}/{INDEX_PATH}"]["data"])


@pytest.fixture
def dropbox():
    fake = FakeDropbox()
    with respx.mock(assert_all_called=False) as router:
        fake.install(router)
        yield fake


def owner(cache=None):
    return IndexedStorageAdapter(SmallSeaDropboxAdapter("token", folder_prefix=FOLDER),
                                 {} if cache is None else cache)


def set_up(dropbox):
    return owner().enable_public_reads()


# ---- Setup ----


def test_setup_creates_the_index_and_a_second_setup_finds_the_same_one(dropbox):
    url = set_up(dropbox)
    assert url.endswith("dl=1")
    assert dropbox.index() == {}
    assert owner().enable_public_reads() == url
    assert len(dropbox.files) == 1


def test_a_refused_setup_reports_materialization_failed(dropbox):
    dropbox.refuse_links = True
    with pytest.raises(CloudMaterializationFailedExn) as caught:
        owner().enable_public_reads()
    assert caught.value.reason == "cloud_materialization_failed"


# ---- Writes ----


def test_a_create_writes_the_bytes_last_and_indexes_the_path(dropbox):
    set_up(dropbox)
    adapter = owner()
    ok, etag, _ = adapter.upload_fresh("L-1.yaml", b"link")
    assert ok
    assert adapter.download("L-1.yaml") == (True, b"link", etag)
    entry = dropbox.index()["L-1.yaml"]
    assert entry["file"] == dropbox.files[f"/{FOLDER}/L-1.yaml"]["id"]
    assert entry["url"].endswith("dl=1")


def test_a_second_create_of_a_path_conflicts(dropbox):
    set_up(dropbox)
    assert owner().upload_fresh("latest-link.yaml", b"first")[0]
    ok, _, failure = owner().upload_fresh("latest-link.yaml", b"second")
    assert not ok and failure.cas_conflict
    assert owner().download("latest-link.yaml")[1] == b"first"


@pytest.mark.parametrize("indexed", [False, True], ids=["no-entry", "entry"])
def test_a_create_that_stopped_partway_reads_as_absent_and_the_next_create_finishes_it(dropbox, indexed):
    set_up(dropbox)
    # A Hub stopped after creating the empty file, before or after its entry.
    stopped = owner()
    entry = stopped.raw.create("signals.yaml", b"")
    if indexed:
        stopped._add_entries({"signals.yaml": entry})

    ok, _, failure = owner().download("signals.yaml")
    assert not ok and failure.absent
    assert owner().upload_fresh("signals.yaml", b"version: 1\n")[0]
    assert owner().download("signals.yaml")[1] == b"version: 1\n"
    assert dropbox.index()["signals.yaml"]["file"] == entry["file"]


def test_a_compare_and_swap_needs_the_current_revision(dropbox):
    set_up(dropbox)
    adapter = owner()
    _, first, _ = adapter.upload_fresh("latest-link.yaml", b"one")
    _, second, _ = adapter.upload_if_match("latest-link.yaml", b"two", first)
    ok, _, failure = adapter.upload_if_match("latest-link.yaml", b"three", first)
    assert not ok and failure.cas_conflict
    assert adapter.download("latest-link.yaml") == (True, b"two", second)


def test_an_overwrite_creates_a_new_path_and_replaces_an_existing_one(dropbox):
    set_up(dropbox)
    path = "runtime/redistribution/a/b.json"
    assert owner().upload_overwrite(path, b"{}")[0]
    first_entry = dropbox.index()[path]
    assert owner().upload_overwrite(path, b'{"n": 2}')[0]
    assert owner().download(path)[1] == b'{"n": 2}'
    assert dropbox.index()[path] == first_entry


def test_an_index_write_whose_reply_was_lost_is_found_on_retry(dropbox):
    set_up(dropbox)
    dropbox.lose_reply_for.add(f"/{FOLDER}/{INDEX_PATH}")
    assert owner().upload_fresh("B-1.bundle", b"bundle")[0]
    assert "B-1.bundle" in dropbox.index()


@pytest.mark.parametrize("path", [INDEX_PATH, "Link-Index.YAML", "/link-index.yaml", "a/../link-index.yaml"])
def test_writes_to_the_index_path_are_refused_and_leave_the_index_intact(dropbox, path):
    url = set_up(dropbox)
    owner().upload_fresh("latest-link.yaml", b"head")
    before = dropbox.index()
    _, rev = owner().raw.read(INDEX_PATH)
    for result in (owner().upload_fresh(path, b"junk"), owner().upload_overwrite(path, b"junk"),
                   owner().upload_if_match(path, b"junk", rev)):
        ok, _, failure = result
        assert not ok and failure.never_applied
    assert dropbox.index() == before
    assert reader(url).download("latest-link.yaml")[1] == b"head"


def test_zero_bytes_are_refused(dropbox):
    set_up(dropbox)
    with pytest.raises(ValueError):
        owner().upload_overwrite("x", b"")


def test_ordinary_io_before_setup_reports_setup_incomplete(tmp_path):
    backend = SmallSeaBackend(tmp_path)
    cloud = BerthCloudRecord(
        allocation_id=b"a", berth_id=b"b", location=FOLDER, cloud_storage_id=b"c",
        protocol="dropbox", url="https://api.dropboxapi.com", access_key=None, secret_key=None,
        client_id=None, client_secret=None, refresh_token=None, access_token="token",
        token_expiry="2999-01-01T00:00:00+00:00", path_metadata=None, read_url=None,
    )
    with pytest.raises(CloudSetupIncompleteExn):
        backend._make_materialized_storage_adapter(None, cloud)


# ---- Reads ----


class Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


def reader(url, clock=None):
    clock = clock or Clock()
    return IndexReader(url, INDEX_READ_HOSTS["dropbox"], now=clock.now, sleep=clock.sleep)


def test_a_reader_follows_the_index_and_the_redirect(dropbox):
    url = set_up(dropbox)
    owner().upload_fresh("latest-link.yaml", b"head")
    ok, data, etag = reader(url).download("latest-link.yaml")
    assert (ok, data) == (True, b"head")
    assert etag.startswith("sha256-")  # the fake sends no ETag
    assert set(dropbox.anonymous_hosts) == {"www.dropbox.com", "dl.dropboxusercontent.com"}


def test_polls_for_a_missing_path_fetch_the_index_once_per_interval(dropbox):
    url = set_up(dropbox)
    clock = Clock()
    bob = reader(url, clock)
    for _ in range(3):
        ok, _, failure = bob.download("signals.yaml")
        assert not ok and failure.absent
    assert dropbox.anonymous_hosts.count("www.dropbox.com") == 1
    clock.t += bob.poll_refresh
    bob.download("signals.yaml")
    assert dropbox.anonymous_hosts.count("www.dropbox.com") == 2


def test_a_path_the_reader_expects_is_fetched_after_refreshing_a_stale_index(dropbox):
    url = set_up(dropbox)
    bob = reader(url)
    assert not bob.download("latest-link.yaml")[0]  # caches the empty index
    owner().upload_fresh("L-1.yaml", b"link")
    assert bob.download("L-1.yaml", expect_present=True)[1] == b"link"


def test_a_path_the_reader_expects_but_never_appears_gives_up_as_absent(dropbox):
    url = set_up(dropbox)
    clock = Clock()
    ok, _, failure = reader(url, clock).download("L-9.yaml", expect_present=True)
    assert not ok and failure.absent
    assert clock.t >= 90


def test_an_empty_object_reads_as_absent(dropbox):
    url = set_up(dropbox)
    stopped = owner()
    stopped._add_entries({"latest-link.yaml": stopped.raw.create("latest-link.yaml", b"")})
    ok, _, failure = reader(url).download("latest-link.yaml")
    assert not ok and failure.absent


def test_a_wait_for_a_missing_path_does_not_block_reads_of_cached_ones(dropbox):
    url = set_up(dropbox)
    owner().upload_fresh("latest-link.yaml", b"head")
    waiting, release = threading.Event(), threading.Event()
    clock = Clock()

    def sleep(seconds):
        waiting.set()
        release.wait(10)
        clock.sleep(seconds)

    bob = IndexReader(url, INDEX_READ_HOSTS["dropbox"], now=clock.now, sleep=sleep)
    assert bob.download("latest-link.yaml")[1] == b"head"  # caches the index
    waiter = threading.Thread(target=bob.download, args=("B-9.bundle",), kwargs={"expect_present": True})
    waiter.start()
    try:
        assert waiting.wait(10)
        result = []
        head = threading.Thread(target=lambda: result.append(bob.download("latest-link.yaml")))
        head.start()
        head.join(5)
        assert result and result[0][1] == b"head"
    finally:
        release.set()
        waiter.join(10)


def test_an_older_index_that_arrives_late_does_not_hide_newer_entries():
    old = b"version: 1\nobjects: {}\n"
    new = b"version: 1\nobjects:\n  latest-link.yaml: {url: 'https://www.dropbox.com/h', file: 'id:1'}\n"
    first_in, second_done = threading.Event(), threading.Event()
    calls = itertools.count()

    def index(request):
        if next(calls) == 0:  # the first fetch is answered last, with the older index
            first_in.set()
            second_done.wait(10)
            return httpx.Response(200, content=old)
        return httpx.Response(200, content=new)

    with respx.mock() as router:
        router.get("https://www.dropbox.com/i").mock(side_effect=index)
        router.get("https://www.dropbox.com/h").mock(return_value=httpx.Response(200, content=b"head"))
        bob = reader("https://www.dropbox.com/i")
        late = []
        first = threading.Thread(target=lambda: late.append(bob.download("latest-link.yaml")))
        first.start()
        try:
            assert first_in.wait(10)
            assert bob.download("latest-link.yaml")[1] == b"head"
        finally:
            second_done.set()
            first.join(10)
        assert late[0][1] == b"head"
        assert bob.download("latest-link.yaml")[1] == b"head"


@pytest.mark.parametrize("url", ["https://[bad", "https://www.dropbox.com:notaport/x",
                                 "https://www.dropbox.com/x\\uD800"],
                         ids=["bad-host", "bad-port", "lone-surrogate"])
def test_a_malformed_url_in_the_index_is_a_provider_failure(url):
    with respx.mock(assert_all_called=False) as router:
        router.get("https://www.dropbox.com/i").mock(return_value=httpx.Response(
            200, content=f'version: 1\nobjects:\n  x: {{url: "{url}", file: "id:1"}}\n'.encode()))
        ok, _, failure = reader("https://www.dropbox.com/i").download("x")
    assert not ok and not failure.absent and "malformed" in str(failure)


@pytest.mark.parametrize("body", [b"version: 1\nobjects: [\n", b"version: 1\nobjects: {}\nwhen: 2026-02-31\n"],
                         ids=["not-yaml", "impossible-date"])
def test_an_index_that_does_not_parse_is_a_provider_failure(body):
    with respx.mock() as router:
        router.get("https://www.dropbox.com/i").mock(return_value=httpx.Response(200, content=body))
        ok, _, failure = reader("https://www.dropbox.com/i").download("latest-link.yaml")
    assert not ok and not failure.absent and "not YAML" in str(failure)


@pytest.mark.parametrize(
    "entry",
    ["{}", "{file: 'id:1'}", "{url: 7, file: 'id:1'}", "'just a string'"],
    ids=["empty", "no-url", "url-not-a-string", "not-a-mapping"],
)
def test_a_malformed_index_entry_is_a_provider_failure(entry):
    with respx.mock() as router:
        router.get("https://www.dropbox.com/i").mock(return_value=httpx.Response(
            200, content=f"version: 1\nobjects:\n  latest-link.yaml: {entry}\n".encode()))
        ok, _, failure = reader("https://www.dropbox.com/i").download("latest-link.yaml")
    assert not ok and not failure.absent and "malformed" in str(failure)


@pytest.mark.parametrize(
    "response, expected",
    [
        (httpx.Response(302, headers={"location": "https://evil.example/x"}), "evil.example"),
        (httpx.Response(302), "Location"),
    ],
    ids=["disallowed-host", "no-location"],
)
def test_a_bad_redirect_is_refused_before_anything_is_sent(response, expected):
    with respx.mock(assert_all_called=False) as router:
        evil = router.get(host="evil.example").mock(return_value=httpx.Response(200))
        router.get(host="www.dropbox.com").mock(return_value=response)
        ok, _, failure = reader("https://www.dropbox.com/scl/fi/1/x?dl=1").download("x")
    assert not ok and not failure.absent and expected in str(failure)
    assert not evil.called


def test_a_plain_http_index_url_is_refused():
    ok, _, failure = reader("http://www.dropbox.com/scl/fi/1/x?dl=1").download("x")
    assert not ok and "http://" in str(failure)


def test_a_response_etag_is_used_when_there_is_one():
    with respx.mock() as router:
        router.get("https://www.dropbox.com/i").mock(return_value=httpx.Response(
            200, content=b"version: 1\nobjects:\n  x: {url: 'https://www.dropbox.com/x', file: 'id:1'}\n"))
        router.get("https://www.dropbox.com/x").mock(return_value=httpx.Response(
            200, content=b"bytes", headers={"etag": 'W/"abc"'}))
        assert reader("https://www.dropbox.com/i").download("x") == (True, b"bytes", "abc")


def test_the_protocol_decides_the_read_route():
    assert read_route_kind("dropbox") == "index"
    assert read_route_kind("gdrive") == "index"
    assert read_route_kind("r2") == "base"
    assert read_route_kind("s3") == "base"


def test_the_backend_keeps_one_reader_per_index_url(tmp_path, dropbox):
    first, second = set_up(dropbox), "https://www.dropbox.com/scl/fi/other/x?dl=1"
    backend = SmallSeaBackend(tmp_path)
    backend._download_from_route("dropbox", first, "a", "Peer download")
    backend._download_from_route("dropbox", first, "b", "Peer download")
    backend._download_from_route("dropbox", second, "a", "Peer download")
    assert set(backend._index_readers) == {first, second}
