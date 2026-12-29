import json
import os
from dataclasses import replace

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cuttlefish import envelope, uploads
from cuttlefish.group import (_advance_chain_key, _derive_message_key, ContextMismatch,
                              GroupMessage, InvalidIteration, MessageKeyUnavailable,
                              SenderHeaderMismatch, group_decrypt, group_encrypt)
from small_sea_note_to_self.db import device_local_db_path
from small_sea_note_to_self.epoch_keys import (EPOCH_KEY_ID_BYTES, load_current_epoch_key,
                                               load_epoch_key)
from small_sea_note_to_self.sender_keys import (
    load_team_sender_key,
    save_team_sender_key,
    update_peer_sender_key,
)
from wrasse_trust.keys import key_id_from_public


class PublicationExn(Exception):
    """An encrypted object could not be accepted as an authentic publication.

    Never an absent object and never a successful read: every subclass keeps a
    caller from mistaking a refused publication for empty storage.
    """

    error_code = "publication_failed"


class PublicationPendingExn(PublicationExn):
    """Evidence needed to judge this publication has not arrived on this device.

    Distinct from a rejection: nothing here says the bytes are bad, only that
    the local view cannot decide yet. Retrying is the caller's business; the
    Hub runs no polling or repair on its behalf.

    For a team upload, `writer_device_key_id` and `key_label` name the computer
    that signed it and the key that opens it. The signature verifies, but
    nothing yet says that the computer is the expected teammate's: they are
    hints for finding what is missing.
    """

    writer_device_key_id: bytes | None = None
    key_label: bytes | None = None


class SenderKeyUnavailableExn(PublicationPendingExn):
    """The device holds no sender key for the peer device that wrote a payload.

    Sender-key delivery is a separate exchange that may simply not have
    arrived yet. The device and chain come from the payload's unauthenticated
    sender header: a hint for finding the distribution, nothing more.
    """

    error_code = "sender_key_unavailable"

    def __init__(self, detail, *, sender_device_key_id: bytes, sender_chain_id: bytes):
        super().__init__(detail)
        self.sender_device_key_id = sender_device_key_id
        self.sender_chain_id = sender_chain_id


class UploadKeyUnavailableExn(PublicationPendingExn):
    """This device doesn't hold the key that an upload names.

    The expected teammate signed the upload, so any of their computers may
    have a delivery for us that holds the key.
    """

    error_code = "upload_key_unavailable"


class PublishedBeforeSenderKeyExn(PublicationPendingExn):
    """The peer published this before the point where this device's sender key starts.

    Reported only for bytes the expected publisher signed. Waiting does not
    help by itself: this device needs the older key, or another copy of the
    contents from someone who could read them.
    """

    error_code = "published_before_sender_key"


class EpochKeyUnavailableExn(PublicationPendingExn):
    """This device holds no NoteToSelf key with the id a payload names.

    On a device that has the participant's keys, this means the payload was
    encrypted under a key this device never received.
    """

    error_code = "epoch_key_unavailable"


class OwnershipProjectionAbsentExn(PublicationPendingExn):
    """This session has no accepted device-ownership projection at all.

    Its own outcome, not a missing row: a session kind that never carries the
    projection would otherwise look like a team whose sync is merely late, and
    an empty mapping must never be read as permission to skip the check.
    """

    error_code = "ownership_projection_absent"


class DeviceOwnershipUnavailableExn(PublicationPendingExn):
    """Core has no accepted association for the device that signed the payload.

    Normal for a computer that joined or was linked since this device last heard
    from the team, and also what an invalid claim looks like. The reader cannot
    yet tell those apart.
    """

    error_code = "device_ownership_unavailable"


class DeviceOwnershipAmbiguousExn(PublicationPendingExn):
    """Core associates the signing device with more than one teammate.

    Left for a person to resolve. Picking a winner here would silently decide a
    membership question on a download path.
    """

    error_code = "device_ownership_ambiguous"


class ExpectedPublisherUnavailableExn(PublicationPendingExn):
    """The read cannot name the teammate it expects to have published.

    Reads are never accepted without that expectation, so an unresolvable
    publisher pauses the operation rather than widening it to any known sender.
    """

    error_code = "expected_publisher_unknown"


class PublicationNotAuthenticExn(PublicationExn):
    """The retrieved bytes are not this object's authentic publication."""

    error_code = "publication_not_authentic"

    def __init__(self, reason: str, detail: str):
        self.reason = reason
        super().__init__(detail)


class UnexpectedPublisherExn(PublicationNotAuthenticExn):
    """The signing device belongs to a teammate other than the expected one."""

    def __init__(self, detail: str):
        super().__init__("unexpected_publisher", detail)


# --- Publication context ---

PUBLICATION_CONTEXT_PURPOSE = "small-sea/object-publication"
PUBLICATION_CONTEXT_VERSION = 1


def publication_context(team_id: bytes, berth_id: bytes, path: str) -> bytes:
    """The authenticated logical coordinates of one published object.

    Logical, not physical: the same object copied to another authorized
    location keeps its context, which is what lets a retained candidate be
    inspected. `path` is the exact string the Hub received after JSON or
    query-parameter decoding, with no normalization — two different strings are
    two different objects even where a provider treats them as aliases.
    """
    return json.dumps(
        [
            PUBLICATION_CONTEXT_PURPOSE,
            PUBLICATION_CONTEXT_VERSION,
            team_id.hex(),
            berth_id.hex(),
            path,
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


def deserialize_group_message(payload: bytes) -> GroupMessage:
    """Parse an envelope, rejecting anything that is not this bound format.

    An unbound older envelope is refused rather than read on a weaker
    contract; there is no automatic fallback to reinstate the gap this format
    closes.
    """
    try:
        return envelope.deserialize_group_message(payload)
    except Exception as exn:
        raise PublicationNotAuthenticExn(
            "unreadable_envelope", f"Not a readable publication envelope: {exn}"
        ) from exn


def _message_key_for(message: GroupMessage, sender_key) -> bytes:
    """Re-derive the key this message used, from the pre-read record.

    Pure in `sender_key`, so callers can run it only after authentication has
    succeeded and still retain a readable key for a later read.
    """
    target_iteration = message.iteration

    if target_iteration < sender_key.iteration:
        message_key = sender_key.skipped_message_keys.get(target_iteration)
        if message_key is None:
            raise ValueError(
                f"No skipped key for iteration {target_iteration} "
                f"(current iteration: {sender_key.iteration})"
            )
        return message_key

    if target_iteration == sender_key.iteration:
        return _derive_message_key(sender_key.chain_key)

    chain_key = sender_key.chain_key
    for _ in range(sender_key.iteration, target_iteration):
        chain_key = _advance_chain_key(chain_key)
    return _derive_message_key(chain_key)


def prepare_encrypted_upload(
    ss_session, plaintext: bytes, context: bytes
) -> tuple[object, bytes]:
    user_db_path = device_local_db_path(
        ss_session.participant_path.parent.parent, ss_session.participant_id.hex()
    )
    sender_key = load_team_sender_key(user_db_path, ss_session.team_id)
    if sender_key is None:
        raise ValueError(f"No team sender key for {ss_session.team_name!r}")
    next_sender_key, message = group_encrypt(
        ss_session.team_id, sender_key, plaintext, context
    )
    replayable_keys = dict(next_sender_key.skipped_message_keys)
    replayable_keys[message.iteration] = _derive_message_key(sender_key.chain_key)
    next_sender_key = replace(next_sender_key, skipped_message_keys=replayable_keys)
    return next_sender_key, envelope.serialize_group_message(message)


def commit_encrypted_upload(ss_session, next_sender_key) -> None:
    user_db_path = device_local_db_path(
        ss_session.participant_path.parent.parent, ss_session.participant_id.hex()
    )
    save_team_sender_key(user_db_path, ss_session.team_id, next_sender_key)


EPOCH_ENVELOPE_FORMAT = "small-sea/epoch-publication/2"
EPOCH_NONCE_BYTES = 12


def _epoch_associated_data(key_id: bytes, context: bytes) -> bytes:
    return json.dumps(
        [EPOCH_ENVELOPE_FORMAT, key_id.hex(), context.hex()], separators=(",", ":")
    ).encode("utf-8")


def encrypt_epoch_payload(local_db_path, plaintext: bytes, context: bytes) -> bytes:
    """Encrypt one publication under the participant's current NoteToSelf key.

    The key is shared by all the participant's devices and does not ratchet, so
    any of them can read every publication made under it. Authorship is not
    checked here; signed Git history carries that.
    """
    current = load_current_epoch_key(local_db_path)
    if current is None:
        raise EpochKeyUnavailableExn("This device holds no NoteToSelf key")
    key_id, key = current
    nonce = os.urandom(EPOCH_NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, _epoch_associated_data(key_id, context))
    return envelope.pack(
        EPOCH_ENVELOPE_FORMAT,
        {"key_id": key_id.hex(), "context": context.hex(), "nonce": nonce.hex()},
        ciphertext,
    )


def decrypt_epoch_payload(local_db_path, payload: bytes, *, expected_context: bytes) -> bytes:
    """Open one NoteToSelf publication, or refuse it."""
    try:
        header, ciphertext = envelope.unpack(EPOCH_ENVELOPE_FORMAT, payload)
        key_id = bytes.fromhex(header["key_id"])
        context = bytes.fromhex(header["context"])
        nonce = bytes.fromhex(header["nonce"])
        if len(key_id) != EPOCH_KEY_ID_BYTES:
            raise ValueError(f"Key id is {len(key_id)} bytes, not {EPOCH_KEY_ID_BYTES}")
        if len(nonce) != EPOCH_NONCE_BYTES:
            raise ValueError(f"Nonce is {len(nonce)} bytes, not {EPOCH_NONCE_BYTES}")
    except Exception as exn:
        raise PublicationNotAuthenticExn(
            "unreadable_envelope", f"Not a readable publication envelope: {exn}"
        ) from exn
    # The context also goes into the associated data below; checking it first
    # only names the refusal.
    if context != expected_context:
        raise PublicationNotAuthenticExn(
            "context_mismatch", "Publication was made for another object"
        )
    key = load_epoch_key(local_db_path, key_id)
    if key is None:
        raise EpochKeyUnavailableExn(f"No NoteToSelf key with id {key_id.hex()}")
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, _epoch_associated_data(key_id, expected_context))
    except InvalidTag as exn:
        raise PublicationNotAuthenticExn(
            "ciphertext_invalid", "Publication ciphertext failed authenticated decryption"
        ) from exn


def _require_expected_publisher(
    sender_device_key_id: bytes,
    expected_publisher: bytes,
    device_ownership: dict[bytes, set[bytes]] | None,
) -> None:
    """Check Core's accepted ownership of the signing device against the read.

    `device_ownership` maps a team device key id to the set of teammates Core
    associates with it; `None` means this session has no projection at all. The
    values are sets so an ambiguity cannot vanish while the mapping is built.
    """
    if device_ownership is None:
        raise OwnershipProjectionAbsentExn(
            "No accepted device-ownership projection for this session"
        )
    owners = device_ownership.get(sender_device_key_id) or set()
    if not owners:
        raise DeviceOwnershipUnavailableExn(
            f"No accepted owner for device key {sender_device_key_id.hex()}"
        )
    if len(owners) > 1:
        raise DeviceOwnershipAmbiguousExn(
            f"Device key {sender_device_key_id.hex()} is associated with "
            f"{len(owners)} teammates"
        )
    if owners != {expected_publisher}:
        raise UnexpectedPublisherExn(
            f"Device key {sender_device_key_id.hex()} belongs to another teammate, "
            f"not {expected_publisher.hex()}"
        )


def decrypt_group_payload(
    ss_session,
    payload: bytes,
    *,
    expected_context: bytes,
    expected_publisher: bytes,
    device_ownership: dict[bytes, set[bytes]] | None,
) -> bytes:
    """Accept one published object, or refuse it without side effects.

    Plaintext is returned and receiver state is committed only after the
    signature, the sender header, the object context, and Core's accepted
    ownership of the signing device all agree with what this read expects. A
    key that happens to decrypt does not choose the expected publisher.
    """
    user_db_path = device_local_db_path(
        ss_session.participant_path.parent.parent, ss_session.participant_id.hex()
    )
    message = deserialize_group_message(payload)

    def read(sender_key):
        if sender_key is None:
            raise SenderKeyUnavailableExn(
                f"Missing sender key for device key {message.sender_device_key_id.hex()} "
                f"and chain {message.sender_chain_id.hex()}",
                sender_device_key_id=message.sender_device_key_id,
                sender_chain_id=message.sender_chain_id,
            )
        try:
            next_sender_key, plaintext = group_decrypt(message, sender_key, expected_context)
        except InvalidIteration as exn:
            raise PublicationNotAuthenticExn("invalid_iteration", str(exn)) from exn
        except InvalidSignature as exn:
            raise PublicationNotAuthenticExn(
                "invalid_signature", "Publication signature does not verify"
            ) from exn
        except SenderHeaderMismatch as exn:
            raise PublicationNotAuthenticExn("header_mismatch", str(exn)) from exn
        except ContextMismatch as exn:
            raise PublicationNotAuthenticExn("context_mismatch", str(exn)) from exn
        except MessageKeyUnavailable as exn:
            # Name the wrong publisher first: old work from someone else is not
            # history this reader should go looking for.
            _require_expected_publisher(
                message.sender_device_key_id, expected_publisher, device_ownership
            )
            raise PublishedBeforeSenderKeyExn(str(exn)) from exn
        except InvalidTag as exn:
            raise PublicationNotAuthenticExn(
                "ciphertext_invalid", "Publication ciphertext failed authenticated decryption"
            ) from exn
        # Ownership comes after authentication, so a pending ownership outcome only
        # ever describes bytes that are otherwise valid. group_decrypt has confirmed
        # the header names this record's device; nothing is committed yet.
        _require_expected_publisher(
            message.sender_device_key_id, expected_publisher, device_ownership
        )
        replay_message_key = _message_key_for(message, sender_key)
        replayable_keys = dict(next_sender_key.skipped_message_keys)
        replayable_keys[message.iteration] = replay_message_key
        next_sender_key = replace(next_sender_key, skipped_message_keys=replayable_keys)
        return next_sender_key, plaintext

    # The read loads, advances and saves the receiver chain in one transaction,
    # so it can't overwrite keys recovered or another read made meanwhile.
    return update_peer_sender_key(
        user_db_path, ss_session.team_id, message.sender_device_key_id,
        message.sender_chain_id, read,
    )


def open_upload(
    payload: bytes,
    *,
    team_id: bytes,
    expected_context: bytes,
    expected_publisher: bytes,
    owners_of,
    find_secret,
) -> bytes:
    """Open one upload that `expected_publisher` made for this place, or refuse it.

    `owners_of(public_key)` returns the teammates who ever had a computer with
    that key, traced from the team's first member. `find_secret(label)` returns
    a key that this device holds, or None. The owner is checked before looking
    for the key, because holding a key says nothing about who wrote something:
    the whole team holds Alice's.
    """
    try:
        upload = uploads.check_signature(payload, team_id=team_id, context=expected_context)
        writer = key_id_from_public(upload.writer_public_key)
        try:
            _require_expected_publisher(
                writer, expected_publisher, {writer: owners_of(upload.writer_public_key)})
            secret = find_secret(upload.key_label)
            if secret is None:
                raise UploadKeyUnavailableExn(f"Missing upload key {upload.key_label.hex()}")
        except PublicationPendingExn as exn:
            exn.writer_device_key_id, exn.key_label = writer, upload.key_label
            raise
        return upload.open(secret)
    except uploads.UploadRefused as exn:
        raise PublicationNotAuthenticExn(exn.reason, str(exn)) from exn
