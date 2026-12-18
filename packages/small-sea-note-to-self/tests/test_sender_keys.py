"""Micro tests for retaining independent receiver chains."""

from dataclasses import replace

import pytest
from cuttlefish.group import create_sender_key
from small_sea_note_to_self.db import initialize_device_local_db
from small_sea_note_to_self.sender_keys import (
    deserialize_distribution_message,
    install_peer_sender_key,
    load_all_peer_sender_keys,
    load_peer_sender_key,
    receiver_record_from_distribution,
    deserialize_sender_key_record,
    save_peer_sender_key,
    serialize_distribution_message,
    serialize_sender_key_record,
)


@pytest.mark.parametrize("reverse", [False, True])
def test_first_delivery_of_old_chain_preserves_new_chain(tmp_path, reverse):
    db = tmp_path / "local.db"
    initialize_device_local_db(db)
    records = [
        receiver_record_from_distribution(create_sender_key(b"team", b"device")[1])
        for _ in range(2)
    ]
    for record in reversed(records) if reverse else records:
        install_peer_sender_key(db, b"team", record)
    assert {record.chain_id for record in load_all_peer_sender_keys(db, b"team")} == {
        record.chain_id for record in records
    }
    for record in records:
        assert load_peer_sender_key(db, b"team", b"device", record.chain_id) == record


def test_decrypt_update_cannot_install_or_resurrect_a_chain(tmp_path):
    db = tmp_path / "local.db"
    initialize_device_local_db(db)
    record = receiver_record_from_distribution(create_sender_key(b"team", b"device")[1])
    with pytest.raises(ValueError, match="not installed"):
        save_peer_sender_key(db, b"team", record)
    assert load_all_peer_sender_keys(db, b"team") == []


def test_repeated_distribution_does_not_advance_or_rewind_receiver(tmp_path):
    db = tmp_path / "local.db"
    initialize_device_local_db(db)
    record = receiver_record_from_distribution(create_sender_key(b"team", b"device")[1])
    install_peer_sender_key(db, b"team", record)
    retained = replace(record, iteration=2, skipped_message_keys={0: b"retained"})
    save_peer_sender_key(db, b"team", retained)
    for repeated in (record, replace(record, iteration=10)):
        install_peer_sender_key(db, b"team", repeated)
        assert load_peer_sender_key(db, b"team", b"device", record.chain_id) == retained


_MALFORMED_FIELDS = {
    "a negative iteration": {"iteration": -1},
    "an iteration too large to store": {"iteration": 2**63},
    "a fractional iteration": {"iteration": 1.5},
    "an iteration in a string": {"iteration": "1"},
    "a boolean iteration": {"iteration": True},
    "a one-byte signing public key": {"signing_public_key": "ab"},
    "an empty chain key": {"chain_key": ""},
    "a short chain ID": {"sender_chain_id": "00" * 16},
    "a group ID that is not hex": {"group_id": "team"},
    "a missing sender": {"sender_device_key_id": None},
}


@pytest.mark.parametrize("fields", _MALFORMED_FIELDS.values(), ids=_MALFORMED_FIELDS.keys())
def test_a_malformed_distribution_is_refused(fields):
    distribution = create_sender_key(b"team", b"device")[1]
    data = serialize_distribution_message(distribution)
    assert deserialize_distribution_message(data) == distribution
    with pytest.raises(ValueError, match="^Distribution"):
        deserialize_distribution_message({**data, **fields})


_MALFORMED_RECORD_FIELDS = {
    "a fractional iteration": {"iteration": 1.5},
    "a one-byte signing public key": {"signing_public_key": "ab"},
    "an empty chain key": {"chain_key": ""},
    "kept keys in a list": {"skipped_message_keys": []},
    "a short kept key": {"skipped_message_keys": {"0": "ab"}},
    "a kept key at the record's own iteration": {"skipped_message_keys": {"2": "00" * 32}},
    "a negative kept iteration": {"skipped_message_keys": {"-1": "00" * 32}},
}


@pytest.mark.parametrize(
    "fields", _MALFORMED_RECORD_FIELDS.values(), ids=_MALFORMED_RECORD_FIELDS.keys())
def test_a_malformed_receiver_record_is_refused(fields):
    record = replace(receiver_record_from_distribution(create_sender_key(b"team", b"device")[1]),
                     iteration=2, skipped_message_keys={1: bytes(32)})
    data = serialize_sender_key_record(record)
    assert deserialize_sender_key_record(data) == record
    with pytest.raises(ValueError, match="^Receiver record"):
        deserialize_sender_key_record({**data, **fields})

