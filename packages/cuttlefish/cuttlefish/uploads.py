"""Encrypt and sign work that a computer uploads and people keep.

Each computer has a random secret for its team, and uses it for every upload
until it stops accepting someone. Two values are derived from the secret: the
key that encrypts, and a public label that tells a reader which secret to use.

Everyone on the team holds the secret, so opening an upload says nothing about
who wrote it. Only the signature does, made with the computer's identity key.

To read an upload:

    upload = check_signature(payload, team_id=..., context=...)
    # The caller decides whether upload.writer_public_key belongs to the
    # person expected here. Cuttlefish can't know that.
    plaintext = upload.open(secrets[upload.key_label])

Why it is built this way: Documentation/crypto/keys-for-kept-work.md.
"""

import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from cuttlefish import envelope

UPLOAD_FORMAT = "small-sea/upload/1"

SECRET_BYTES = 32
# Two secrets with one label would let a writer show different contents to
# different readers, so the label is long enough that nobody can find a pair.
LABEL_BYTES = 32
_NONCE_BYTES = 12

_KEY_PURPOSE = b"small-sea/upload/1/encryption-key"
_LABEL_PURPOSE = b"small-sea/upload/1/key-label"
_AAD_PURPOSE = b"small-sea/upload/1/associated-data"
# The identity key also signs commits, certificates and prekeys. None of those
# signed bytes can begin the way these do.
_SIGNATURE_PURPOSE = b"small-sea/upload/1/signature"

_FIELD_BYTES = {"writer": 32, "key": LABEL_BYTES, "nonce": _NONCE_BYTES, "signature": 64}


class UploadRefused(ValueError):
    """These bytes are not an authentic upload for the place they were read from."""

    def __init__(self, reason: str, detail: str):
        self.reason = reason
        super().__init__(detail)


def new_secret() -> bytes:
    return os.urandom(SECRET_BYTES)


def _derive(secret: bytes, purpose: bytes, size: int) -> bytes:
    if len(secret) != SECRET_BYTES:
        raise ValueError(f"A secret is {SECRET_BYTES} bytes, not {len(secret)}")
    return HKDF(algorithm=hashes.SHA256(), length=size, salt=None, info=purpose).derive(secret)


def label_for(secret: bytes) -> bytes:
    """The public name of a secret. Always compute it; never take someone's word for it."""
    return _derive(secret, _LABEL_PURPOSE, LABEL_BYTES)


def _length_prefixed(*fields: bytes) -> bytes:
    """Join fields so that no boundary between them can be moved."""
    return b"".join(len(f).to_bytes(8, "big") + f for f in fields)


def _associated_data(team_id: bytes, context: bytes, writer: bytes, label: bytes) -> bytes:
    return _length_prefixed(_AAD_PURPOSE, team_id, context, writer, label)


def _signed_bytes(associated_data: bytes, nonce: bytes, ciphertext: bytes) -> bytes:
    return _length_prefixed(_SIGNATURE_PURPOSE, associated_data, nonce, ciphertext)


def _pack(team_id, context, writer, label, nonce, signature, ciphertext) -> bytes:
    fields = {"team": team_id, "context": context, "writer": writer, "key": label,
              "nonce": nonce, "signature": signature}
    return envelope.pack(UPLOAD_FORMAT, {k: v.hex() for k, v in fields.items()}, ciphertext)


def seal(
    secret: bytes, signing_private_key: bytes, *, team_id: bytes, context: bytes, plaintext: bytes
) -> bytes:
    """Encrypt and sign one upload. `context` names the place it belongs."""
    signing_key = Ed25519PrivateKey.from_private_bytes(signing_private_key)
    writer = signing_key.public_key().public_bytes_raw()
    label = label_for(secret)
    associated_data = _associated_data(team_id, context, writer, label)
    # Random nonces are safe for about four billion uploads under one secret.
    nonce = os.urandom(_NONCE_BYTES)
    key = _derive(secret, _KEY_PURPOSE, 32)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, associated_data)
    signature = signing_key.sign(_signed_bytes(associated_data, nonce, ciphertext))
    return _pack(team_id, context, writer, label, nonce, signature, ciphertext)


@dataclass(frozen=True)
class SignedUpload:
    """An upload whose signature is good. It doesn't say whose computer signed it."""

    writer_public_key: bytes
    key_label: bytes
    _associated_data: bytes
    _nonce: bytes
    _ciphertext: bytes

    def open(self, secret: bytes) -> bytes:
        """Decrypt with the secret that `key_label` names."""
        if label_for(secret) != self.key_label:
            raise UploadRefused("wrong_key", "This secret is not the one the upload names")
        key = _derive(secret, _KEY_PURPOSE, 32)
        try:
            return AESGCM(key).decrypt(self._nonce, self._ciphertext, self._associated_data)
        except InvalidTag as exn:
            raise UploadRefused(
                "ciphertext_invalid", "The contents failed authenticated decryption"
            ) from exn


def _unpack(payload: bytes) -> tuple[dict, bytes]:
    try:
        header, ciphertext = envelope.unpack(UPLOAD_FORMAT, payload)
        fields = {name: bytes.fromhex(header[name])
                  for name in ("team", "context", "writer", "key", "nonce", "signature")}
        for name, size in _FIELD_BYTES.items():
            if len(fields[name]) != size:
                raise ValueError(f"{name} is {len(fields[name])} bytes, not {size}")
        # The signature covers the values and not their spelling, so allow one spelling.
        if not payload.startswith(_pack(
            fields["team"], fields["context"], fields["writer"], fields["key"],
            fields["nonce"], fields["signature"], b"",
        )):
            raise ValueError("The header is not written in its one accepted form")
    except Exception as exn:
        raise UploadRefused("unreadable_envelope", f"Not a readable upload: {exn}") from exn
    return fields, ciphertext


def check_signature(payload: bytes, *, team_id: bytes, context: bytes) -> SignedUpload:
    """Check an upload's signature, and that it belongs to this team and place.

    The caller must still check who owns `writer_public_key`, then call open().
    """
    fields, ciphertext = _unpack(payload)
    writer, label, nonce = fields["writer"], fields["key"], fields["nonce"]
    associated_data = _associated_data(fields["team"], fields["context"], writer, label)
    try:
        Ed25519PublicKey.from_public_bytes(writer).verify(
            fields["signature"], _signed_bytes(associated_data, nonce, ciphertext)
        )
    except (InvalidSignature, ValueError) as exn:
        raise UploadRefused("invalid_signature", "The signature does not verify") from exn
    if (fields["team"], fields["context"]) != (team_id, context):
        raise UploadRefused("context_mismatch", "This was uploaded for another place")
    return SignedUpload(writer, label, associated_data, nonce, ciphertext)
