# Micro tests for R2: explicit setup turns on r2.dev and records the read URL,
# ordinary object I/O never calls Cloudflare's API, and readers use the URL.

import hashlib
import json
import threading
import time

import httpx
import pytest
import respx
import small_sea_hub.backend as SmallSea
import small_sea_manager.provisioning as Provisioning
from fastapi.testclient import TestClient
from small_sea_hub.adapters import r2 as r2_module
from small_sea_hub.adapters.r2 import SmallSeaR2Adapter, parse_r2_endpoint, r2_s3_credentials
from small_sea_hub import server as server_module
from small_sea_hub.cloud_errors import provider_failure
from small_sea_hub.server import app

ACCOUNT = "0123456789abcdef0123456789abcdef"
ENDPOINT = f"https://{ACCOUNT}.us.r2.cloudflarestorage.com"
CLOUDFLARE = "https://api.cloudflare.com/client/v4"


class _BucketOnlyS3:
    """Creates buckets and nothing else, like R2 before public reads."""

    def create_bucket(self, Bucket):
        pass


def _cloudflare(requests, domain="pub-abc.r2.dev"):
    def handle(request):
        requests.append(request)
        return httpx.Response(200, json={"result": {"domain": domain, "enabled": True}})

    return httpx.Client(transport=httpx.MockTransport(handle))


@pytest.fixture()
def r2_env(playground_dir, monkeypatch):
    backend = SmallSea.SmallSeaBackend(root_dir=playground_dir, sandbox_mode=True)
    participant_hex = Provisioning.create_new_participant(playground_dir, "alice")
    app.state.backend = backend
    client = TestClient(app)
    resp = client.post("/sessions/request", json={
        "participant": "alice", "app": "SmallSeaCollectiveCore", "team": "NoteToSelf",
        "client": "Smoke Tests", "mode": "passthrough",
    })
    pending = resp.json()
    resp = client.post("/sessions/confirm", json={"pending_id": pending["pending_id"], "pin": pending["pin"]})
    session_hex = resp.json()
    storage_id = Provisioning.add_cloud_storage(
        playground_dir, participant_hex, protocol="r2", url=ENDPOINT, access_token="token-value"
    )
    ss_session = backend._lookup_session(session_hex)
    Provisioning.add_berth_cloud_allocation_by_berth_id(
        playground_dir, participant_hex, ss_session.berth_id, storage_id
    )
    requests = []

    def make_adapter(_session, cloud):
        account_id, jurisdiction = parse_r2_endpoint(cloud.url)
        return SmallSeaR2Adapter(
            _BucketOnlyS3(), cloud.location, api_token=cloud.access_token,
            account_id=account_id, jurisdiction=jurisdiction, http=_cloudflare(requests),
        )

    monkeypatch.setattr(backend, "_make_storage_adapter_from_record", make_adapter)
    return {
        "backend": backend, "client": client, "session_hex": session_hex,
        "participant_hex": participant_hex, "berth_id": ss_session.berth_id,
        "playground_dir": playground_dir, "cloudflare_requests": requests,
    }


def test_setup_turns_on_r2_dev_and_records_the_read_url(r2_env):
    resp = r2_env["client"].post(
        "/cloud/setup", headers={"Authorization": f"Bearer {r2_env['session_hex']}"}
    )

    assert resp.status_code == 200
    allocation = Provisioning.get_berth_cloud_allocation_for_berth(
        r2_env["playground_dir"], r2_env["participant_hex"], r2_env["berth_id"]
    )
    assert allocation["read_url"] == "https://pub-abc.r2.dev"
    [request] = r2_env["cloudflare_requests"]
    assert request.method == "PUT"
    assert str(request.url) == (
        f"{CLOUDFLARE}/accounts/{ACCOUNT}/r2/buckets/{allocation['location']}/domains/managed"
    )
    assert request.headers["cf-r2-jurisdiction"] == "us"
    assert request.headers["authorization"] == "Bearer token-value"
    assert json.loads(request.content) == {"enabled": True}


def test_ordinary_object_access_makes_no_cloudflare_call(r2_env):
    backend = r2_env["backend"]
    ss_session = backend._lookup_session(r2_env["session_hex"])

    backend._make_storage_adapter(ss_session)

    assert r2_env["cloudflare_requests"] == []


def test_r2_endpoint_names_account_and_jurisdiction():
    assert parse_r2_endpoint(ENDPOINT) == (ACCOUNT, "us")
    assert parse_r2_endpoint(f"https://{ACCOUNT}.r2.cloudflarestorage.com") == (ACCOUNT, None)
    with pytest.raises(ValueError):
        parse_r2_endpoint("https://s3.us-east-005.backblazeb2.com")


def test_s3_keys_derive_from_the_token_with_one_lookup(monkeypatch):
    monkeypatch.setattr(r2_module, "_token_ids", {})
    lookups = []

    def handle(request):
        lookups.append(request)
        return httpx.Response(200, json={"result": {"id": "token-id", "status": "active"}})

    http = httpx.Client(transport=httpx.MockTransport(handle))
    first = r2_s3_credentials("token-value", ACCOUNT, http)
    second = r2_s3_credentials("token-value", ACCOUNT, http)

    assert first == second == ("token-id", hashlib.sha256(b"token-value").hexdigest())
    [lookup] = lookups
    assert str(lookup.url) == f"{CLOUDFLARE}/accounts/{ACCOUNT}/tokens/verify"


@respx.mock
def test_invitation_reads_use_the_read_url(r2_env):
    respx.get("https://pub-abc.r2.dev/latest-link.yaml").respond(
        200, content=b"head", headers={"ETag": '"etag-1"'}
    )
    respx.get("https://pub-abc.r2.dev/missing").respond(404)

    backend = r2_env["backend"]
    found = backend.proxy_cloud_file(
        r2_env["session_hex"], "r2", ENDPOINT, "ss-bucket", "latest-link.yaml",
        read_url="https://pub-abc.r2.dev",
    )
    missing = backend.proxy_cloud_file(
        r2_env["session_hex"], "r2", ENDPOINT, "ss-bucket", "missing",
        read_url="https://pub-abc.r2.dev",
    )

    assert found == (True, b"head", "etag-1")
    assert missing[0] is False
    assert missing[2].absent


@respx.mock
def test_read_url_keys_are_encoded_as_paths(r2_env):
    route = respx.get("https://pub-abc.r2.dev/dir/a%23b%3Fc").respond(
        200, content=b"x", headers={"ETag": '"etag-1"'}
    )

    found = r2_env["backend"].proxy_cloud_file(
        r2_env["session_hex"], "r2", ENDPOINT, "ss-bucket", "dir/a#b?c",
        read_url="https://pub-abc.r2.dev",
    )

    assert found == (True, b"x", "etag-1")
    assert route.called


@respx.mock
def test_a_plain_http_read_url_is_refused(r2_env):
    found = r2_env["backend"].proxy_cloud_file(
        r2_env["session_hex"], "r2", ENDPOINT, "ss-bucket", "latest-link.yaml",
        read_url="http://pub-abc.r2.dev",
    )

    assert found[0] is False
    assert not found[2].absent
    assert not respx.calls


@pytest.fixture()
def fake_clock(monkeypatch):
    """Readers retry a refused read once a second; tests advance a fake clock instead."""
    clock = [0.0]

    def sleep(seconds):
        clock[0] += seconds

    monkeypatch.setattr(SmallSea, "_read_url_sleep", sleep)
    monkeypatch.setattr(SmallSea, "_read_url_now", lambda: clock[0])
    return clock


@respx.mock
def test_a_reader_retries_while_a_new_read_url_refuses(r2_env, fake_clock):
    # As in the December 1 probe: refused, served, refused again, then served.
    route = respx.get("https://pub-abc.r2.dev/latest-link.yaml").mock(side_effect=[
        httpx.Response(401), httpx.Response(401),
        httpx.Response(200, content=b"head", headers={"ETag": '"etag-1"'}),
    ])

    found = r2_env["backend"].proxy_cloud_file(
        r2_env["session_hex"], "r2", ENDPOINT, "ss-bucket", "latest-link.yaml",
        read_url="https://pub-abc.r2.dev",
    )

    assert found == (True, b"head", "etag-1")
    assert route.call_count == 3


@respx.mock
def test_a_reader_gives_up_on_a_read_url_that_keeps_refusing(r2_env, fake_clock):
    route = respx.get("https://pub-abc.r2.dev/latest-link.yaml").respond(401)

    found = r2_env["backend"].proxy_cloud_file(
        r2_env["session_hex"], "r2", ENDPOINT, "ss-bucket", "latest-link.yaml",
        read_url="https://pub-abc.r2.dev",
    )

    assert found[0] is False
    assert not found[2].absent
    assert "HTTP 401" in str(found[2])
    assert fake_clock[0] == SmallSea.READ_URL_REFUSAL_RETRY_SECONDS
    assert route.call_count == SmallSea.READ_URL_REFUSAL_RETRY_SECONDS + 1


_REFUSED_READ = (False, None, provider_failure("refused"))


@pytest.mark.parametrize("route, method, params, result", [
    ("/cloud_proxy", "proxy_cloud_file", {
        "protocol": "r2", "url": ENDPOINT, "bucket": "ss-bucket", "path": "latest-link.yaml",
        "read_url": "https://pub-abc.r2.dev",
    }, _REFUSED_READ),
    ("/bootstrap/cloud_file", "bootstrap_cloud_file", {"path": "latest-link.yaml"}, _REFUSED_READ),
    ("/peer_cloud_file", "_download_peer_file", {"teammate_id": "ab" * 16, "path": "latest-link.yaml"}, _REFUSED_READ),
    ("/peer_signal", "get_peer_signal", {"teammate_id": "ab" * 16}, (None, None)),
])
def test_a_read_that_keeps_retrying_does_not_stall_other_requests(r2_env, monkeypatch, route, method, params, result):
    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    def slow_read(*_args, **_kwargs):
        started.set()
        release.wait(10)
        finished.set()
        return result

    monkeypatch.setattr(r2_env["backend"], method, slow_read)
    monkeypatch.setitem(
        app.dependency_overrides, server_module._require_bootstrap_session,
        lambda: r2_env["session_hex"],
    )
    auth = {"Authorization": f"Bearer {r2_env['session_hex']}"}
    # Entered, the client serves every request on one event loop, as the Hub does.
    with TestClient(app) as client:
        reader = threading.Thread(target=lambda: client.get(route, params=params, headers=auth))
        reader.start()
        try:
            assert started.wait(5)
            info = client.get("/session/info", headers=auth)
            # Had the read held the event loop, this answer would wait for it to finish.
            assert info.status_code == 200
            assert not finished.is_set()
        finally:
            release.set()
            reader.join(10)


def test_peer_reads_fetch_together_but_decrypt_one_at_a_time(r2_env, monkeypatch):
    """Only the download leaves the event loop, so two reads never open files at the same time."""
    both_fetching = threading.Barrier(2, timeout=5)
    decrypting = []
    most_at_once = [0]

    def fetch(*_args):
        both_fetching.wait()  # each fetch waits for the other, so both are off the event loop
        return True, b"envelope", "etag"

    def decrypt(_session_hex, _teammate_id_hex, _path, data):
        decrypting.append(1)
        most_at_once[0] = max(most_at_once[0], len(decrypting))
        time.sleep(0.2)
        decrypting.pop()
        return data

    backend = r2_env["backend"]
    monkeypatch.setattr(backend, "_download_peer_file", fetch)
    monkeypatch.setattr(backend, "accept_peer_download", decrypt)
    auth = {"Authorization": f"Bearer {r2_env['session_hex']}"}
    params = {"teammate_id": "ab" * 16, "path": "latest-link.yaml"}
    statuses = []
    with TestClient(app) as client:
        readers = [
            threading.Thread(target=lambda: statuses.append(
                client.get("/peer_cloud_file", params=params, headers=auth).status_code
            ))
            for _ in range(2)
        ]
        for reader in readers:
            reader.start()
        for reader in readers:
            reader.join(10)

    assert statuses == [200, 200]
    assert most_at_once[0] == 1


def _adapter(handle):
    return SmallSeaR2Adapter(
        _BucketOnlyS3(), "ss-bucket", api_token="token-value", account_id=ACCOUNT,
        jurisdiction="us", http=httpx.Client(transport=httpx.MockTransport(handle)),
    )


def test_an_html_error_page_reports_the_operation_and_status():
    adapter = _adapter(lambda request: httpx.Response(502, text="<html>Bad gateway</html>"))

    with pytest.raises(SmallSea.CloudMaterializationFailedExn) as caught:
        adapter.enable_public_reads()

    assert caught.value.details == {"failed_operation": "EnableR2DevDomain", "provider_code": "502"}


def test_a_timeout_reports_the_operation():
    def handle(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(SmallSea.CloudMaterializationFailedExn) as caught:
        _adapter(handle).enable_public_reads()

    assert caught.value.details == {
        "failed_operation": "EnableR2DevDomain", "provider_code": "ReadTimeout",
    }


def test_token_verification_failures_report_the_operation(monkeypatch):
    monkeypatch.setattr(r2_module, "_token_ids", {})

    def timeout(request):
        raise httpx.ConnectTimeout("slow", request=request)

    for handle, code in (
        (lambda request: httpx.Response(403, text="<html>Forbidden</html>"), "403"),
        (timeout, "ConnectTimeout"),
    ):
        http = httpx.Client(transport=httpx.MockTransport(handle))
        with pytest.raises(SmallSea.CloudMaterializationFailedExn) as caught:
            r2_s3_credentials("token-value", ACCOUNT, http)
        assert caught.value.details == {"failed_operation": "VerifyToken", "provider_code": code}
