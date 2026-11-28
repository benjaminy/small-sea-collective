"""Micro tests for the Hub's decrypting identity-bootstrap session (#270).

A joining device reads its participant's NoteToSelf before it holds the
database that names the publication context, so the session carries the
participant and the NoteToSelf IDs from the welcome bundle. The provider is a
dict standing in for an unsigned S3 bucket; the decryption is real.
"""

import json
from types import SimpleNamespace

import boto3
import pytest
from small_sea_hub.backend import SmallSeaBackend, SmallSeaBackendExn
from small_sea_hub.crypto import (
    EpochKeyUnavailableExn,
    PublicationNotAuthenticExn,
    encrypt_epoch_payload,
    publication_context,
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


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A joining device's root with a staged key, and a fake bucket."""
    backend = SmallSeaBackend(root_dir=str(tmp_path))
    initialize_bootstrap_local_state(tmp_path, PARTICIPANT)
    local_db = device_local_db_path(tmp_path, PARTICIPANT)
    key = generate_epoch_key()
    save_epoch_key(local_db, key)
    bucket = {}

    class FakeS3:
        def get_object(self, Bucket, Key):
            data = bucket[Key]
            return {"Body": SimpleNamespace(read=lambda: data), "ETag": '"etag"'}

    monkeypatch.setattr(boto3, "client", lambda *a, **k: FakeS3())
    return SimpleNamespace(backend=backend, local_db=local_db, bucket=bucket)


def _session(env, **overrides):
    fields = {
        "protocol": "s3", "url": "http://provider.invalid", "bucket": "alice",
        "participant_hex": PARTICIPANT,
        "note_to_self_team_id": TEAM_ID, "note_to_self_berth_id": BERTH_ID,
    }
    fields.update(overrides)
    return env.backend.create_bootstrap_session(**fields).hex()


def _publish(env, path, plaintext, context_path=None):
    env.bucket[path] = encrypt_epoch_payload(
        env.local_db, plaintext, publication_context(TEAM_ID, BERTH_ID, context_path or path)
    )


def test_a_decrypting_session_returns_the_plaintext(env):
    _publish(env, PATH, b"Alice's link")

    ok, data, _etag = env.backend.bootstrap_cloud_file(_session(env), PATH)

    assert ok and data == b"Alice's link"


def test_a_decrypting_session_refuses_an_object_moved_from_another_path(env):
    _publish(env, PATH, b"Alice's link", context_path="other-link.yaml")

    with pytest.raises(PublicationNotAuthenticExn) as refused:
        env.backend.bootstrap_cloud_file(_session(env), PATH)
    assert refused.value.reason == "context_mismatch"


def test_a_decrypting_session_refuses_raw_bytes(env):
    env.bucket[PATH] = b"raw NoteToSelf bytes"

    with pytest.raises(PublicationNotAuthenticExn) as refused:
        env.backend.bootstrap_cloud_file(_session(env), PATH)
    assert refused.value.reason == "unreadable_envelope"


def test_a_decrypting_session_without_the_staged_key_is_pending(env):
    _publish(env, PATH, b"Alice's link")
    envelope = json.loads(env.bucket[PATH])
    envelope["key_id"] = "00" * 16
    env.bucket[PATH] = json.dumps(envelope).encode()

    with pytest.raises(EpochKeyUnavailableExn):
        env.backend.bootstrap_cloud_file(_session(env), PATH)


def test_a_plain_session_still_returns_raw_bytes(env):
    env.bucket[PATH] = b"raw NoteToSelf bytes"
    token = _session(env, participant_hex=None, note_to_self_team_id=None, note_to_self_berth_id=None)

    assert env.backend.bootstrap_cloud_file(token, PATH)[1] == b"raw NoteToSelf bytes"


@pytest.mark.parametrize("overrides", [
    {"note_to_self_berth_id": None},
    {"participant_hex": None},
    {"participant_hex": "../" + "ab" * 15},
    {"participant_hex": "ab" * 15},
])
def test_an_incomplete_or_malformed_context_is_refused(env, overrides):
    with pytest.raises(SmallSeaBackendExn):
        _session(env, **overrides)
