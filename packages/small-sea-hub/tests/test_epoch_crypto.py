"""Micro tests for the NoteToSelf epoch-key envelope (#270).

Each test holds the key fixed and changes one thing, so a refusal comes from
the publication context or the key id, never from a different key.
"""

import pytest
from cuttlefish.envelope import pack, unpack
from small_sea_hub.crypto import (
    EPOCH_ENVELOPE_FORMAT,
    EpochKeyUnavailableExn,
    PublicationNotAuthenticExn,
    decrypt_epoch_payload,
    encrypt_epoch_payload,
    publication_context,
)
from small_sea_note_to_self.db import initialize_device_local_db
from small_sea_note_to_self.epoch_keys import generate_epoch_key, save_epoch_key

TEAM = b"t" * 16
BERTH = b"b" * 16
OTHER_BERTH = b"o" * 16
PATH = "chains/latest-link.yaml"


@pytest.fixture()
def key():
    return generate_epoch_key()


def _device(tmp_path, name, key=None):
    db = tmp_path / name / "device_local.db"
    initialize_device_local_db(db)
    if key is not None:
        save_epoch_key(db, key)
    return db


def test_another_device_with_the_same_key_reads_a_publication(tmp_path, key):
    a = _device(tmp_path, "a", key)
    b = _device(tmp_path, "b", key)
    context = publication_context(TEAM, BERTH, PATH)

    payload = encrypt_epoch_payload(a, b"Alice's teams", context)

    assert decrypt_epoch_payload(b, payload, expected_context=context) == b"Alice's teams"


def test_a_device_without_the_key_is_pending_not_refused(tmp_path, key):
    a = _device(tmp_path, "a", key)
    stranger = _device(tmp_path, "stranger", generate_epoch_key())
    context = publication_context(TEAM, BERTH, PATH)
    payload = encrypt_epoch_payload(a, b"Alice's teams", context)

    with pytest.raises(EpochKeyUnavailableExn):
        decrypt_epoch_payload(stranger, payload, expected_context=context)


def test_a_publication_does_not_move_to_another_berth(tmp_path, key):
    a = _device(tmp_path, "a", key)
    payload = encrypt_epoch_payload(a, b"Alice's teams", publication_context(TEAM, BERTH, PATH))

    with pytest.raises(PublicationNotAuthenticExn) as refused:
        decrypt_epoch_payload(a, payload, expected_context=publication_context(TEAM, OTHER_BERTH, PATH))
    assert refused.value.reason == "context_mismatch"


def test_rewriting_the_envelope_context_does_not_move_a_publication(tmp_path, key):
    """The context field only names the refusal; the associated data enforces it."""
    a = _device(tmp_path, "a", key)
    payload = encrypt_epoch_payload(a, b"Alice's teams", publication_context(TEAM, BERTH, PATH))
    other = publication_context(TEAM, BERTH, "chains/other-link.yaml")
    header, ciphertext = unpack(EPOCH_ENVELOPE_FORMAT, payload)
    header["context"] = other.hex()

    with pytest.raises(PublicationNotAuthenticExn) as refused:
        decrypt_epoch_payload(a, pack(EPOCH_ENVELOPE_FORMAT, header, ciphertext), expected_context=other)
    assert refused.value.reason == "ciphertext_invalid"


def test_a_publication_names_the_key_that_encrypted_it(tmp_path, key):
    """After a later key is added, older publications still read under theirs."""
    a = _device(tmp_path, "a", key)
    context = publication_context(TEAM, BERTH, PATH)
    old = encrypt_epoch_payload(a, b"before", context)
    save_epoch_key(a, generate_epoch_key())
    new = encrypt_epoch_payload(a, b"after", context)

    old_key, new_key = (unpack(EPOCH_ENVELOPE_FORMAT, p)[0]["key_id"] for p in (old, new))
    assert old_key != new_key
    assert decrypt_epoch_payload(a, old, expected_context=context) == b"before"
    assert decrypt_epoch_payload(a, new, expected_context=context) == b"after"


@pytest.mark.parametrize("field, value", [
    ("nonce", "00" * 11),
    ("nonce", "00" * 64),
    ("key_id", "00" * 15),
    ("key_id", "00" * 17),
])
def test_a_malformed_field_is_a_refusal_not_a_pending_read(tmp_path, key, field, value):
    """Only a well-formed key id the device lacks is pending."""
    a = _device(tmp_path, "a", key)
    context = publication_context(TEAM, BERTH, PATH)
    header, ciphertext = unpack(EPOCH_ENVELOPE_FORMAT, encrypt_epoch_payload(a, b"Alice's teams", context))
    header[field] = value

    with pytest.raises(PublicationNotAuthenticExn) as refused:
        decrypt_epoch_payload(a, pack(EPOCH_ENVELOPE_FORMAT, header, ciphertext), expected_context=context)
    assert refused.value.reason == "unreadable_envelope"


def test_logical_paths_that_differ_at_all_are_different_objects():
    # The last two look the same, but spell the accent differently.
    paths = ["percent%2Fname", "percent/name", "plus+name", "plus name", "caf\u00e9", "cafe\u0301"]
    assert len({publication_context(TEAM, BERTH, path) for path in paths}) == len(paths)
