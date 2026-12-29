"""Micro tests for the /peer_cloud_file error contract.

Each failure below is a prerequisite a client can wait out: the route may be
announced later, and the upload key or the accepted device-ownership row may
arrive later. None of them is the peer's storage failing, so none may reach the
client as a 500 or as an absent object.
A stub backend stands in for the real one because the behavior
under test is the response, not how the failure was produced.
"""

import pytest
from fastapi.testclient import TestClient

import small_sea_hub.backend as SmallSea
from small_sea_hub.crypto import (DeviceOwnershipUnavailableExn,
                                  UploadKeyUnavailableExn)
from small_sea_hub.server import app


class _RaisingBackend:
    def __init__(self, failure):
        self.failure = failure

    def _download_peer_file(self, session_hex, teammate_id_hex, path, expect_present=False):
        if isinstance(self.failure, SmallSea.SmallSeaNotFoundExn):
            raise self.failure
        return True, b"envelope", "etag"

    def accept_peer_download(self, session_hex, teammate_id_hex, path, data):
        raise self.failure


@pytest.mark.parametrize(
    "failure,error_code",
    [
        (SmallSea.SmallSeaNotFoundExn("no route"), "peer_storage_unknown"),
        (
            UploadKeyUnavailableExn("no sender key"),
            "upload_key_unavailable",
        ),
        (
            DeviceOwnershipUnavailableExn("no accepted owner"),
            "device_ownership_unavailable",
        ),
    ],
)
def test_a_peer_read_prerequisite_is_a_409_with_a_stable_code(failure, error_code):
    app.state.backend = _RaisingBackend(failure)
    client = TestClient(app)

    resp = client.get(
        "/peer_cloud_file",
        params={"teammate_id": "aa" * 16, "path": "latest-link.yaml"},
        headers={"Authorization": "Bearer session"},
    )

    assert resp.status_code == 409
    assert resp.json()["error"] == error_code
    assert resp.json()["detail"]


def test_a_missing_upload_key_names_the_device_and_key():
    failure = UploadKeyUnavailableExn("no key")
    failure.writer_device_key_id, failure.key_label = b"\x01" * 16, b"\x02" * 32
    app.state.backend = _RaisingBackend(failure)
    client = TestClient(app)

    resp = client.get(
        "/peer_cloud_file",
        params={"teammate_id": "aa" * 16, "path": "latest-link.yaml"},
        headers={"Authorization": "Bearer session"},
    )

    assert resp.status_code == 409
    assert resp.json()["writer_device_key_id"] == "01" * 16
    assert resp.json()["key_label"] == "02" * 32
