"""Research code: give one reader the message keys for links it can't decrypt.

A reader that got a device's sender key after that device had published can't
read those earlier links: a distribution starts at the chain's current
position. But the device can still derive those keys. When its Hub encrypts
an upload, it keeps that iteration's message key in the device's sender
record (`prepare_encrypted_upload` in the Hub's crypto.py). And whenever the
device starts a chain, it also installs a receiver record for that chain, so
it can read its own publications. That record survives a rotation, and holds
either the chain key from before the device read anything or the keys of what
it read since.

Here the reader asks for the iterations it lacks, naming the chain, as its
failed read tells it. The device sends just those keys, in an artifact
addressed to that reader alone: encrypted over X3DH to the reader's current
signed prekey, as a sender-key distribution is, and signed by the device's
team key. The reader adds them to its record of that chain. Nothing shared is
republished, so no other reader is affected.

Each request has an ID the reader chooses, and each answer its own artifact,
so a device can answer several requests before the reader collects any.
The request travels as a function argument; there is no channel for it yet.
"""

import json
import sqlite3
from dataclasses import replace

import anyio

from cuttlefish.group import _advance_chain_key, _derive_message_key
from small_sea_manager import provisioning
from small_sea_note_to_self.sender_keys import (
    load_peer_sender_key,
    load_team_sender_key,
    save_peer_sender_key,
)
from wrasse_trust.keys import key_id_from_public


def _path(target_device_key_id, sender_device_key_id, request_id):
    """One artifact per request, so answering a second request doesn't overwrite the first."""
    return f"recovery-{target_device_key_id.hex()}-{sender_device_key_id.hex()}-{request_id}.json"


def _session_token(manager, team_name):
    async def open_session():
        async with manager._hub_http() as http:
            return (await manager._hub_session(http, team_name)).token
    return anyio.run(open_session)


def _associated_data(team_id, sender_device_key_id, target_device_key_id, request_id):
    return provisioning._json_bytes({
        "purpose": "recovery-message-keys",
        "request_id": request_id,
        "team_id": team_id.hex(),
        "sender_device_key_id": sender_device_key_id.hex(),
        "target_device_key_id": target_device_key_id.hex(),
    })


def _trusted_keys(conn, manager, team_id):
    """{teammate ID: set of device public keys} in this device's anchored view."""
    return provisioning._anchored_trusted_keys(conn, manager.root_dir, manager.participant_hex, team_id)


# Bounds the work a request can cause on a chain whose last iteration isn't known.
MAX_DERIVED = 1000


def _own_message_keys(db, team_id, sender_device_key_id, chain_id, iterations):
    """{iteration: message key} for the requested iterations this device can supply on its own chain."""
    record = load_team_sender_key(db, team_id)
    if record.chain_id != chain_id:
        # An earlier chain: only its receiver record is left.
        record = load_peer_sender_key(db, team_id, sender_device_key_id, chain_id)
        if record is None:
            return {}
        limit = record.iteration + MAX_DERIVED
    else:
        # The current chain: nothing at or past the sender's position was encrypted.
        limit = record.iteration
    keys = {}
    chain_key, position = record.chain_key, record.iteration
    for i in sorted(iterations):
        if i in record.skipped_message_keys:
            keys[i] = record.skipped_message_keys[i]
        elif record.iteration <= i < limit:
            while position < i:
                chain_key, position = _advance_chain_key(chain_key), position + 1
            keys[i] = _derive_message_key(chain_key)
    return keys


def publish_recovery_keys(
        manager, backend, team_name, target_device_key_id, chain_id, iterations, request_id) -> int:
    """Leave the target device the requested keys of one of this device's chains. Returns how many.

    request_id is the reader's name for its request; it becomes part of a path, so only hex digits.
    """
    if not request_id or set(request_id) - set("0123456789abcdef"):
        raise ValueError("request ID must be lowercase hex")
    root, participant = manager.root_dir, manager.participant_hex
    team_id, _ = provisioning._team_row(root, participant, team_name)
    private_key, public_key = provisioning.get_current_team_device_key(root, participant, team_name)
    sender_device_key_id = key_id_from_public(public_key)
    message_keys = _own_message_keys(
        provisioning.device_local_db_path(root, participant), team_id, sender_device_key_id,
        chain_id, iterations)

    engine = provisioning._sqlite_engine(provisioning._team_db_path(root, participant, team_name))
    try:
        with engine.connect() as conn:
            target_public = next(
                k for keys in _trusted_keys(conn, manager, team_id).values() for k in keys
                if key_id_from_public(k) == target_device_key_id)
            bundle = provisioning._load_device_prekey_bundle(
                conn, target_device_key_id, team_id=team_id, trusted_public_key=target_public)
    finally:
        engine.dispose()
    if bundle is None:
        raise ValueError("no prekey bundle for the target device")

    plaintext = provisioning._json_bytes({
        "sender_chain_id": chain_id.hex(),
        "message_keys": {str(i): k.hex() for i, k in message_keys.items()},
    })
    x3dh = provisioning.x3dh_send(
        provisioning.generate_identity_key_pair(), replace(bundle, one_time_prekeys=[]),
        provisioning.PrekeyExhaustionPolicy.DEGRADE)
    ratchet = provisioning.initialize_as_sender(x3dh.shared_secret, x3dh.signed_prekey_public)
    _ratchet, message = provisioning.ratchet_encrypt(
        ratchet, plaintext,
        associated_data=_associated_data(team_id, sender_device_key_id, target_device_key_id, request_id))
    body = {
        "team_id": team_id.hex(),
        "sender_device_key_id": sender_device_key_id.hex(),
        "target_device_key_id": target_device_key_id.hex(),
        "request_id": request_id,
        "signed_prekey_id": bundle.signed_prekey.prekey_id.hex(),
        "x3dh_initial_message": provisioning._serialize_x3dh_initial_message(x3dh.initial_message),
        "ratchet_message": provisioning._serialize_encrypted_message(message),
    }
    signed = {**body, "signature": provisioning._sign_bytes(private_key, provisioning._json_bytes(body)).hex()}
    ok, _etag, msg = backend.upload_runtime_artifact(
        _session_token(manager, team_name), _path(target_device_key_id, sender_device_key_id, request_id),
        provisioning._tokenize(signed).encode())
    assert ok, msg
    return len(message_keys)


def take_recovery_keys(manager, backend, team_name, member_hex, sender_device_key_id, request_id) -> int:
    """Read the keys a device of member_hex left for this device. Returns how many were added.

    The sender must be a device of that member in this device's anchored view,
    and this device must already hold the sender's current chain.
    """
    root, participant = manager.root_dir, manager.participant_hex
    team_id, _ = provisioning._team_row(root, participant, team_name)
    _private, own_public = provisioning.get_current_team_device_key(root, participant, team_name)
    own_device_key_id = key_id_from_public(own_public)
    ok, data, _etag = backend.download_runtime_artifact_from_peer(
        _session_token(manager, team_name), member_hex, _path(own_device_key_id, sender_device_key_id, request_id))
    if not ok:
        return 0
    signed = provisioning._untokenize(data.decode())
    body = {k: v for k, v in signed.items() if k != "signature"}

    engine = provisioning._sqlite_engine(provisioning._team_db_path(root, participant, team_name))
    try:
        with engine.connect() as conn:
            member_keys = _trusted_keys(conn, manager, team_id).get(bytes.fromhex(member_hex), ())
    finally:
        engine.dispose()
    sender_public = next((k for k in member_keys if key_id_from_public(k) == sender_device_key_id), None)
    if (sender_public is None
            or body["team_id"] != team_id.hex()
            or body["sender_device_key_id"] != sender_device_key_id.hex()
            or body["target_device_key_id"] != own_device_key_id.hex()
            or body["request_id"] != request_id
            or not provisioning._verify_signature(
                sender_public, provisioning._json_bytes(body), bytes.fromhex(signed["signature"]))):
        raise ValueError("recovery artifact is not from a device of this member, for this device")

    state = provisioning._redistribution_prekey_state_row(root, participant, team_id)
    identity = provisioning.IdentityKeyPair(
        dh_public_key=state["identity_dh_public_key"],
        dh_private_key=state["identity_dh_private_key"],
        signing_public_key=state["identity_signing_public_key"],
        signing_private_key=state["identity_signing_private_key"],
    )
    pair = provisioning._redistribution_signed_prekey_pair(
        root, participant, team_id, bytes.fromhex(body["signed_prekey_id"]))
    if pair is None:
        raise ValueError("recovery artifact uses a signed prekey this device no longer holds")
    shared = provisioning.x3dh_receive(
        identity, pair[1], None, provisioning._deserialize_x3dh_initial_message(body["x3dh_initial_message"]))
    _ratchet, plaintext = provisioning.ratchet_decrypt(
        provisioning.initialize_as_receiver(shared, pair),
        provisioning._deserialize_encrypted_message(body["ratchet_message"]),
        associated_data=_associated_data(team_id, sender_device_key_id, own_device_key_id, request_id))
    contents = json.loads(plaintext)

    db = provisioning.device_local_db_path(root, participant)
    # Read, merge and save in one write transaction, so another collection
    # can't save between this one's read and its save.
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        record = load_peer_sender_key(db, team_id, sender_device_key_id, bytes.fromhex(contents["sender_chain_id"]))
        if record is None:
            raise ValueError("this device doesn't hold the sender's chain yet")
        skipped = dict(record.skipped_message_keys)
        added = 0
        for iteration, key_hex in contents["message_keys"].items():
            iteration = int(iteration)
            if iteration < record.iteration and iteration not in skipped:
                skipped[iteration] = bytes.fromhex(key_hex)
                added += 1
        save_peer_sender_key(db, team_id, replace(record, skipped_message_keys=skipped), connection=conn)
        conn.execute("COMMIT")
    finally:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        conn.close()
    return added
