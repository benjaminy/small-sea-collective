"""Micro tests for the stored layout of encrypted objects."""

import pytest
from cuttlefish import envelope
from cuttlefish.group import create_sender_key, group_encrypt


def _message(plaintext):
    record, _ = create_sender_key(b"t" * 16, b"d" * 32)
    return group_encrypt(b"t" * 16, record, plaintext, b"context\nwith a newline")[1]


@pytest.mark.parametrize("plaintext", [b"", b"\n\n", bytes(range(256)) * 40])
def test_a_group_message_survives_storage(plaintext):
    message = _message(plaintext)
    assert envelope.deserialize_group_message(envelope.serialize_group_message(message)) == message


def test_the_layout_adds_a_fixed_cost_and_not_a_multiple():
    small, large = (len(envelope.serialize_group_message(_message(bytes(n)))) for n in (0, 1_000_000))
    assert large - small == 1_000_000


@pytest.mark.parametrize("ciphertext", [b"", b"\n", b"\nabc\n"])
def test_encrypted_bytes_may_hold_the_separator(ciphertext):
    packed = envelope.pack("f/1", {"a": "b\nc"}, ciphertext)
    assert envelope.unpack("f/1", packed) == ({"a": "b\nc"}, ciphertext)


@pytest.mark.parametrize("payload", [
    b"", b"f/1", b"f/1\n{}", b"f/2\n{}\nx", b"f/1\n[]\nx", b"f/1\nnot json\nx", b"f/1\n\xff\nx", b'{"format": "f/1"}',
])
def test_anything_else_is_refused(payload):
    with pytest.raises(ValueError):
        envelope.unpack("f/1", payload)
