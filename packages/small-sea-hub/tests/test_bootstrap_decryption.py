"""Micro tests for the Hub's decrypting identity-bootstrap session (#270).

A joining device reads its participant's NoteToSelf before it holds the
database that names the publication context. The Hub decrypts such reads only
while this installation is preparing an identity join attempt for that
participant, only for a caller holding the attempt's secret, and takes the
location, context and expiry from that attempt. The provider is a dict standing in for an unsigned S3 bucket, or for an R2
bucket's public read URL; the decryption is real.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import boto3
import pytest
from cuttlefish.envelope import pack, unpack
import small_sea_hub.backend as backend_module
from small_sea_hub.backend import (
    SmallSeaBackend,
    SmallSeaBackendExn,
    SmallSeaNotFoundExn,
)
from small_sea_hub.crypto import (
    EPOCH_ENVELOPE_FORMAT,
    EpochKeyUnavailableExn,
    PublicationNotAuthenticExn,
    encrypt_epoch_payload,
    publication_context,
)
from small_sea_note_to_self.bootstrap_status import (
    clear_pending_identity_bootstrap,
    save_pending_identity_bootstrap,
)
from small_sea_note_to_self.db import (
    device_local_db_path,
    initialize_bootstrap_local_state,
)
from small_sea_note_to_self.epoch_keys import generate_epoch_key, save_epoch_key

PARTICIPANT = "ab" * 16
TEAM_ID = b"t" * 16
BERTH_ID = b"b" * 16
PATH = "latest-link.yaml"
REMOTE = {"protocol": "s3", "url": "http://provider.invalid", "bucket": "alice"}
SECRET = b"s" * 32


def _pend(local_db, *, secret=SECRET, expires_in=timedelta(minutes=10)):
    save_pending_identity_bootstrap(
        local_db,
        attempt_secret=secret,
        remote_descriptor=REMOTE,
        note_to_self_team_id=TEAM_ID,
        note_to_self_berth_id=BERTH_ID,
        expires_at=(datetime.now(UTC) + expires_in).isoformat(),
    )


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A joining device's root with a staged key and a pending join, and a fake bucket."""
    backend = SmallSeaBackend(root_dir=str(tmp_path))
    initialize_bootstrap_local_state(tmp_path, PARTICIPANT)
    local_db = device_local_db_path(tmp_path, PARTICIPANT)
    save_epoch_key(local_db, generate_epoch_key())
    _pend(local_db)
    objects = {}

    class FakeS3:
        def __init__(self, endpoint_url):
            self.endpoint_url = endpoint_url

        def get_object(self, Bucket, Key):
            data = objects[(self.endpoint_url, Bucket, Key)]
            return {"Body": SimpleNamespace(read=lambda: data), "ETag": '"etag"'}

    monkeypatch.setattr(boto3, "client", lambda *a, endpoint_url, **k: FakeS3(endpoint_url))
    return SimpleNamespace(backend=backend, local_db=local_db, objects=objects)


def _session(env, **fields):
    fields = fields or {"participant_hex": PARTICIPANT, "attempt_secret": SECRET}
    return env.backend.create_bootstrap_session(**fields).hex()


def _put(env, path, data):
    env.objects[(REMOTE["url"], REMOTE["bucket"], path)] = data


def _publish(env, path, plaintext, context_path=None):
    _put(env, path, encrypt_epoch_payload(
        env.local_db, plaintext, publication_context(TEAM_ID, BERTH_ID, context_path or path)
    ))


def test_a_decrypting_session_reads_the_pending_joins_location_and_returns_the_plaintext(env):
    _publish(env, PATH, b"Alice's link")

    ok, data, _etag = env.backend.bootstrap_cloud_file(_session(env), PATH)

    assert ok and data == b"Alice's link"


def test_a_decrypting_session_refuses_an_object_moved_from_another_path(env):
    _publish(env, PATH, b"Alice's link", context_path="other-link.yaml")

    with pytest.raises(PublicationNotAuthenticExn) as refused:
        env.backend.bootstrap_cloud_file(_session(env), PATH)
    assert refused.value.reason == "context_mismatch"


def test_a_decrypting_session_refuses_raw_bytes(env):
    _put(env, PATH, b"raw NoteToSelf bytes")

    with pytest.raises(PublicationNotAuthenticExn) as refused:
        env.backend.bootstrap_cloud_file(_session(env), PATH)
    assert refused.value.reason == "unreadable_envelope"


def test_a_decrypting_session_without_the_staged_key_is_pending(env):
    _publish(env, PATH, b"Alice's link")
    header, ciphertext = unpack(EPOCH_ENVELOPE_FORMAT, env.objects[(REMOTE["url"], REMOTE["bucket"], PATH)])
    header["key_id"] = "00" * 16
    _put(env, PATH, pack(EPOCH_ENVELOPE_FORMAT, header, ciphertext))

    with pytest.raises(EpochKeyUnavailableExn):
        env.backend.bootstrap_cloud_file(_session(env), PATH)


def test_an_installation_with_no_pending_join_cannot_open_a_decrypting_session(env):
    """An installation that already holds the participant has its key but no pending join."""
    clear_pending_identity_bootstrap(env.local_db, SECRET)

    with pytest.raises(SmallSeaNotFoundExn):
        _session(env)


def test_the_participant_id_alone_opens_nothing_while_a_join_is_pending(env):
    """The participant ID is public; only the Manager holds the attempt's secret."""
    with pytest.raises(SmallSeaBackendExn):
        _session(env, participant_hex=PARTICIPANT)
    with pytest.raises(SmallSeaNotFoundExn):
        _session(env, participant_hex=PARTICIPANT, attempt_secret=b"x" * 32)


def test_a_retry_keeps_the_earlier_attempts_token_refused(env):
    _publish(env, PATH, b"Alice's link")
    first = _session(env)
    retry_secret = b"r" * 32
    _pend(env.local_db, secret=retry_secret)
    retry = _session(env, participant_hex=PARTICIPANT, attempt_secret=retry_secret)

    with pytest.raises(SmallSeaNotFoundExn):
        env.backend.bootstrap_cloud_file(first, PATH)
    assert env.backend.bootstrap_cloud_file(retry, PATH)[1] == b"Alice's link"

    # The earlier attempt's cleanup leaves the retry pending.
    clear_pending_identity_bootstrap(env.local_db, SECRET)
    assert env.backend.bootstrap_cloud_file(retry, PATH)[1] == b"Alice's link"


def test_a_decrypting_session_stops_reading_when_the_join_ends(env):
    _publish(env, PATH, b"Alice's link")
    token = _session(env)
    assert env.backend.bootstrap_cloud_file(token, PATH)[1] == b"Alice's link"

    clear_pending_identity_bootstrap(env.local_db, SECRET)

    with pytest.raises(SmallSeaNotFoundExn):
        env.backend.bootstrap_cloud_file(token, PATH)


def test_a_decrypting_session_stops_reading_when_the_pending_join_expires(env):
    _publish(env, PATH, b"Alice's link")
    token = _session(env)
    _pend(env.local_db, expires_in=timedelta(seconds=-1))

    with pytest.raises(SmallSeaNotFoundExn):
        env.backend.bootstrap_cloud_file(token, PATH)


def test_a_plain_session_still_returns_raw_bytes(env):
    _put(env, PATH, b"raw NoteToSelf bytes")
    token = _session(env, **REMOTE)

    assert env.backend.bootstrap_cloud_file(token, PATH)[1] == b"raw NoteToSelf bytes"


@pytest.mark.parametrize("fields", [
    {"participant_hex": PARTICIPANT, "attempt_secret": SECRET, **REMOTE},
    {"participant_hex": PARTICIPANT, "attempt_secret": SECRET,
     "expires_at_iso": "2999-01-01T00:00:00+00:00"},
    {"participant_hex": "../" + "ab" * 15, "attempt_secret": SECRET},
    {"participant_hex": "ab" * 15, "attempt_secret": SECRET},
    {"attempt_secret": SECRET, **REMOTE},
])
def test_a_decrypting_session_takes_nothing_but_a_plain_participant_id(env, fields):
    with pytest.raises(SmallSeaBackendExn):
        _session(env, **fields)


R2_REMOTE = {
    "protocol": "r2",
    "url": "https://account.r2.cloudflarestorage.invalid",
    "bucket": "alice",
    "read_url": "https://pub-alice.r2.dev",
}


def _pend_r2(env, remote=R2_REMOTE):
    save_pending_identity_bootstrap(
        env.local_db,
        attempt_secret=SECRET,
        remote_descriptor=remote,
        note_to_self_team_id=TEAM_ID,
        note_to_self_berth_id=BERTH_ID,
        expires_at=(datetime.now(UTC) + timedelta(minutes=10)).isoformat(),
    )


@pytest.fixture()
def r2_reads(env, monkeypatch):
    """A dict standing in for R2's public read URL; its S3 API is never used."""
    reads = {}

    def download_from_read_url(read_url, path, label):
        key = (read_url, path)
        if key not in reads:
            return False, None, SimpleNamespace(absent=True)
        return True, reads[key], "etag"

    monkeypatch.setattr(backend_module, "_download_from_read_url", download_from_read_url)
    monkeypatch.setattr(boto3, "client", lambda *a, **k: pytest.fail("R2 read went to the S3 API"))
    return reads


def test_an_r2_join_reads_through_the_buckets_read_url_and_decrypts(env, r2_reads):
    _pend_r2(env)
    r2_reads[(R2_REMOTE["read_url"], PATH)] = encrypt_epoch_payload(
        env.local_db, b"Alice's link", publication_context(TEAM_ID, BERTH_ID, PATH)
    )

    ok, data, _etag = env.backend.bootstrap_cloud_file(_session(env), PATH)

    assert ok and data == b"Alice's link"


def test_an_r2_join_reports_an_absent_object_as_absent(env, r2_reads):
    _pend_r2(env)

    ok, _data, failure = env.backend.bootstrap_cloud_file(_session(env), PATH)

    assert not ok and failure.absent


def test_an_r2_join_without_a_read_url_reads_nothing(env, r2_reads):
    _pend_r2(env, {key: value for key, value in R2_REMOTE.items() if key != "read_url"})

    with pytest.raises(SmallSeaBackendExn, match="read URL"):
        env.backend.bootstrap_cloud_file(_session(env), PATH)


INDEXED_REMOTES = {
    "gdrive": {"protocol": "gdrive", "url": "https://www.googleapis.com/drive/v3",
               "bucket": "folder-id",
               "read_url": "https://drive.google.com/uc?export=download&id=index-id"},
    "dropbox": {"protocol": "dropbox", "url": "https://api.dropboxapi.com/2",
                "bucket": "ss-alice", "read_url": "https://www.dropbox.com/s/index/link-index.yaml?dl=1"},
}


@pytest.fixture()
def index_reads(env, monkeypatch):
    """A dict standing in for a berth's index and the objects it names."""
    reads = {}
    asked = []

    def download_through_index(protocol, index_url, path, label, expect_present=False):
        asked.append((protocol, index_url, path, expect_present))
        if (index_url, path) not in reads:
            return False, None, SimpleNamespace(absent=True)
        return True, reads[(index_url, path)], "etag"

    monkeypatch.setattr(env.backend, "_download_through_index", download_through_index)
    monkeypatch.setattr(boto3, "client", lambda *a, **k: pytest.fail("an indexed read went to S3"))
    return SimpleNamespace(objects=reads, asked=asked)


@pytest.mark.parametrize("protocol", INDEXED_REMOTES)
def test_a_drive_or_dropbox_join_reads_through_the_index_and_decrypts(env, index_reads, protocol):
    remote = INDEXED_REMOTES[protocol]
    _pend_r2(env, remote)
    index_reads.objects[(remote["read_url"], PATH)] = encrypt_epoch_payload(
        env.local_db, b"Alice's link", publication_context(TEAM_ID, BERTH_ID, PATH)
    )

    ok, data, _etag = env.backend.bootstrap_cloud_file(_session(env), PATH)
    assert ok and data == b"Alice's link"
    ok, _data, failure = env.backend.bootstrap_cloud_file(_session(env), "L-1.yaml", expect_present=True)
    assert not ok and failure.absent
    assert index_reads.asked == [
        (protocol, remote["read_url"], PATH, False),
        (protocol, remote["read_url"], "L-1.yaml", True),
    ]


@pytest.mark.parametrize("protocol", INDEXED_REMOTES)
def test_a_drive_or_dropbox_join_without_a_read_url_reads_nothing(env, index_reads, protocol):
    _pend_r2(env, {k: v for k, v in INDEXED_REMOTES[protocol].items() if k != "read_url"})

    with pytest.raises(SmallSeaBackendExn, match="read URL"):
        env.backend.bootstrap_cloud_file(_session(env), PATH)
