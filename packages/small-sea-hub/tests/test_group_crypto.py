"""Micro tests for the Hub's publication boundary.

Everything here uses real keys, real sender-key records and real SQLite state
in a temporary directory. What each test varies is the evidence a read is given
— the expected context, the expected publisher, and Core's accepted device
ownership — because that is what decides whether bytes are an acceptable
publication.
"""

import json
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from cuttlefish.group import _derive_message_key, create_sender_key, group_encrypt
from small_sea_hub import crypto
from small_sea_hub.crypto import (
    DeviceOwnershipAmbiguousExn,
    DeviceOwnershipUnavailableExn,
    OwnershipProjectionAbsentExn,
    PublicationNotAuthenticExn,
    PublishedBeforeSenderKeyExn,
    SenderKeyUnavailableExn,
    UnexpectedPublisherExn,
    commit_encrypted_upload,
    decrypt_group_payload,
    deserialize_group_message,
    prepare_encrypted_upload,
    publication_context,
    serialize_group_message,
)
from small_sea_manager.provisioning import (
    create_new_participant,
    create_team,
    rotate_team_sender_key,
)
from small_sea_note_to_self.db import device_local_db_path
from small_sea_note_to_self.sender_keys import (
    distribution_message_from_record,
    load_peer_sender_key,
    load_team_sender_key,
    receiver_record_from_distribution,
    save_peer_sender_key,
    install_peer_sender_key,
    load_all_peer_sender_keys,
    update_peer_sender_key,
)
from wrasse_trust.keys import ProtectionLevel, generate_key_pair

TEAMMATE_ALICE = b"alice-teammate--"
TEAMMATE_CAROL = b"carol-teammate--"
BERTH = b"berth-id--------"
PATH = "chains/latest-link.yaml"


@pytest.fixture()
def reader(playground_dir):
    """Bob's real local state, plus Alice's two devices publishing into it.

    Alice's devices are separate sender chains that Core associates with one
    teammate, which is what a linked-device pair looks like to a reader.
    """
    root = Path(playground_dir)
    bob_hex = create_new_participant(root, "Bob")
    team_result = create_team(root, bob_hex, "ProjectX")
    team_id = bytes.fromhex(team_result["team_id_hex"])
    bob_local_db = device_local_db_path(root, bob_hex)

    devices = {}
    for name in ("alice_d", "alice_g", "carol"):
        device, _private = generate_key_pair(ProtectionLevel.DAILY)
        record, distribution = create_sender_key(team_id, device.key_id)
        install_peer_sender_key(
            bob_local_db, team_id, receiver_record_from_distribution(distribution)
        )
        devices[name] = record

    session = SimpleNamespace(
        participant_path=root / "Participants" / bob_hex,
        participant_id=bytes.fromhex(bob_hex),
        team_id=team_id,
        team_name="ProjectX",
        berth_id=BERTH,
    )
    ownership = {
        devices["alice_d"].sender_device_key_id: {TEAMMATE_ALICE},
        devices["alice_g"].sender_device_key_id: {TEAMMATE_ALICE},
        devices["carol"].sender_device_key_id: {TEAMMATE_CAROL},
    }
    return SimpleNamespace(
        root=root,
        participant=bob_hex,
        local_db=bob_local_db,
        team_id=team_id,
        session=session,
        devices=devices,
        ownership=ownership,
        context=publication_context(team_id, BERTH, PATH),
    )


def publish(env, device_name, plaintext, context=None):
    record, message = group_encrypt(
        env.team_id,
        env.devices[device_name],
        plaintext,
        env.context if context is None else context,
    )
    env.devices[device_name] = record
    return serialize_group_message(message)


def accept(env, payload, *, context=None, publisher=TEAMMATE_ALICE, ownership=True):
    return decrypt_group_payload(
        env.session,
        payload,
        expected_context=env.context if context is None else context,
        expected_publisher=publisher,
        device_ownership=env.ownership if ownership is True else ownership,
    )


def _with_extra_ciphertext(payload):
    message = deserialize_group_message(payload)
    return serialize_group_message(
        replace(message, ciphertext=message.ciphertext + b"\x00")
    )


def receiver_state(env):
    return {
        name: load_peer_sender_key(
            env.local_db, env.team_id, record.sender_device_key_id, record.chain_id
        )
        for name, record in env.devices.items()
    }


# --- Multiple devices for one teammate ---


def test_two_devices_of_one_teammate_are_both_accepted_and_stay_distinct(reader):
    env = reader
    assert accept(env, publish(env, "alice_d", b"from device d")) == b"from device d"
    assert accept(env, publish(env, "alice_g", b"from device g")) == b"from device g"

    runtime = receiver_state(env)
    assert (
        runtime["alice_d"].sender_device_key_id
        != runtime["alice_g"].sender_device_key_id
    )
    assert runtime["alice_d"].iteration == runtime["alice_g"].iteration == 1


def test_a_device_of_another_teammate_is_refused_though_its_key_is_available(reader):
    env = reader
    payload = publish(env, "carol", b"from carol")

    with pytest.raises(UnexpectedPublisherExn):
        accept(env, payload)

    # Carol's own read of the same bytes succeeds, so the refusal was about the
    # expected publisher and not about the key or the context.
    assert accept(env, payload, publisher=TEAMMATE_CAROL) == b"from carol"


def test_a_device_core_does_not_know_yields_the_pending_result(reader):
    env = reader
    payload = publish(env, "alice_d", b"from an unrecognized device")
    without_alice_d = {
        device: owners
        for device, owners in env.ownership.items()
        if device != env.devices["alice_d"].sender_device_key_id
    }

    with pytest.raises(DeviceOwnershipUnavailableExn):
        accept(env, payload, ownership=without_alice_d)


def test_bytes_that_fail_authentication_are_refused_rather_than_left_pending(reader):
    env = reader
    payload = publish(env, "alice_d", b"published")
    without_alice_d = {
        device: owners
        for device, owners in env.ownership.items()
        if device != env.devices["alice_d"].sender_device_key_id
    }

    # Missing ownership evidence is only worth waiting for when the bytes
    # themselves verify; altered bytes are refused however long one waits.
    with pytest.raises(PublicationNotAuthenticExn) as refused:
        accept(env, _with_extra_ciphertext(payload), ownership=without_alice_d)
    assert refused.value.reason == "invalid_signature"

    with pytest.raises(DeviceOwnershipUnavailableExn):
        accept(env, payload, ownership=without_alice_d)


def test_an_absent_projection_is_its_own_outcome(reader):
    env = reader
    payload = publish(env, "alice_d", b"published")

    with pytest.raises(OwnershipProjectionAbsentExn):
        accept(env, payload, ownership=None)

    # An empty mapping is a projection with no matching row, not permission to
    # skip the check.
    with pytest.raises(DeviceOwnershipUnavailableExn):
        accept(env, payload, ownership={})


def test_competing_associations_are_left_for_a_person(reader):
    env = reader
    payload = publish(env, "alice_d", b"published")
    contested = dict(env.ownership)
    contested[env.devices["alice_d"].sender_device_key_id] = {
        TEAMMATE_ALICE,
        TEAMMATE_CAROL,
    }

    with pytest.raises(DeviceOwnershipAmbiguousExn):
        accept(env, payload, ownership=contested)


# --- Object context ---


@pytest.mark.parametrize(
    "substituted",
    [
        "another path in the same berth",
        "another berth in the same team",
        "another team",
    ],
)
def test_a_valid_payload_does_not_move_between_contexts(reader, substituted):
    env = reader
    published_for = {
        "another path in the same berth": publication_context(
            env.team_id, BERTH, "chains/other-link.yaml"
        ),
        "another berth in the same team": publication_context(
            env.team_id, b"other-berth-----", PATH
        ),
        "another team": publication_context(b"other-team-id---", BERTH, PATH),
    }[substituted]
    payload = publish(env, "alice_d", b"published elsewhere", context=published_for)

    with pytest.raises(PublicationNotAuthenticExn) as refused:
        accept(env, payload)
    assert refused.value.reason == "context_mismatch"

    # Same fixture, same key, correct expectations: accepted.
    assert accept(env, payload, context=published_for) == b"published elsewhere"


def test_context_and_ownership_refusals_are_told_apart(reader):
    env = reader
    elsewhere = publication_context(env.team_id, BERTH, "chains/other-link.yaml")

    # The key is deliberately available for both, so only the checked evidence
    # differs.
    with pytest.raises(PublicationNotAuthenticExn) as by_context:
        accept(env, publish(env, "alice_d", b"a", context=elsewhere))
    assert by_context.value.reason == "context_mismatch"

    with pytest.raises(UnexpectedPublisherExn) as by_owner:
        accept(env, publish(env, "carol", b"b"))
    assert by_owner.value.reason == "unexpected_publisher"


def test_logical_paths_that_differ_at_all_are_different_objects(reader):
    env = reader
    paths = [
        "percent%2Fname",
        "percent/name",
        "plus+name",
        "plus name",
        "café",
        "café",
    ]
    contexts = {publication_context(env.team_id, BERTH, path) for path in paths}
    assert len(contexts) == len(paths)


# --- Refusals leave nothing behind ---


@pytest.mark.parametrize("iteration_position", ["current", "future", "retained"])
def test_a_refused_read_changes_no_receiver_state(reader, iteration_position):
    env = reader
    if iteration_position == "future":
        # Advance the sender without letting the reader see the messages.
        publish(env, "alice_d", b"unseen")
        publish(env, "alice_d", b"also unseen")
    payload = publish(env, "alice_d", b"the real object")
    if iteration_position == "retained":
        assert accept(env, payload) == b"the real object"

    before = receiver_state(env)
    forgeries = [
        publish(env, "carol", b"wrong writer"),
        publish(
            env,
            "alice_d",
            b"wrong context",
            context=publication_context(env.team_id, BERTH, "chains/other.yaml"),
        ),
        _with_extra_ciphertext(payload),
    ]
    for forgery in forgeries:
        with pytest.raises((PublicationNotAuthenticExn, UnexpectedPublisherExn)):
            accept(env, forgery)
    assert receiver_state(env) == before

    # The original still reads afterwards, at every position.
    assert accept(env, payload) == b"the real object"


def test_an_unbound_envelope_is_refused_rather_than_read(reader):
    env = reader
    payload = publish(env, "alice_d", b"published")
    unbound = json.loads(payload.decode("utf-8"))
    del unbound["format"]

    with pytest.raises(PublicationNotAuthenticExn) as refused:
        accept(env, json.dumps(unbound).encode("utf-8"))
    assert refused.value.reason == "unreadable_envelope"


# --- Newcomer and re-read limits (#280, #264) ---


def _hand_current_key_to_newcomer(env, device_name):
    """Replace the reader's stored key for a device with the device's current one.

    This is what a device that joins now receives: the chain at its present
    step, without the signing private key.
    """
    current = env.devices[device_name]
    save_peer_sender_key(
        env.local_db,
        env.team_id,
        replace(current, signing_private_key=None, skipped_message_keys={}),
    )


def test_newcomer_cannot_read_a_message_published_before_it_joined(reader):
    # Pins #280: a sender key handed over at step N cannot derive step < N.
    env = reader
    before_join = publish(env, "alice_d", b"published before join")
    _hand_current_key_to_newcomer(env, "alice_d")
    after_join = publish(env, "alice_d", b"published after join")

    held = receiver_state(env)
    with pytest.raises(PublishedBeforeSenderKeyExn):
        accept(env, before_join)

    # Only the expected publisher's own bytes are called old: forged bytes and
    # another teammate's work keep their own refusals.
    with pytest.raises(PublicationNotAuthenticExn) as forged:
        accept(env, _with_extra_ciphertext(before_join))
    assert forged.value.reason == "invalid_signature"
    with pytest.raises(UnexpectedPublisherExn):
        accept(env, before_join, publisher=b"another-teammate")
    assert receiver_state(env) == held

    assert accept(env, after_join) == b"published after join"


def test_a_successful_read_keeps_that_messages_key_so_a_reread_works(reader):
    # Pins #264: every decrypt retains its iteration's key in skipped_message_keys.
    env = reader
    payload = publish(env, "alice_d", b"read me twice")
    device_id = env.devices["alice_d"].sender_device_key_id
    assert load_peer_sender_key(env.local_db, env.team_id, device_id, env.devices["alice_d"].chain_id).skipped_message_keys == {}

    assert accept(env, payload) == b"read me twice"

    stored = load_peer_sender_key(env.local_db, env.team_id, device_id, env.devices["alice_d"].chain_id)
    assert set(stored.skipped_message_keys) == {0}
    assert stored.iteration == 1
    assert accept(env, payload) == b"read me twice"


@pytest.mark.parametrize("read_before_rotation", [False, True])
def test_after_a_rotation_both_chains_are_readable(reader, read_before_rotation):
    # Rotation preserves both retained keys and unread old-chain objects.
    env = reader
    bob_device = load_team_sender_key(env.local_db, env.team_id).sender_device_key_id
    env.ownership[bob_device] = {b"bob-teammate----"}

    def publish_own(plaintext):
        next_record, payload = prepare_encrypted_upload(env.session, plaintext, env.context)
        commit_encrypted_upload(env.session, next_record)
        return payload

    def accept_own(payload):
        return accept(env, payload, publisher=b"bob-teammate----")

    peer_before = publish(env, "alice_d", b"peer, before")
    own_before = publish_own(b"own, before")
    if read_before_rotation:
        assert accept(env, peer_before) == b"peer, before"
        assert accept_own(own_before) == b"own, before"

    # Bob rotates his own key; Alice rotates hers and Bob stores the receiver
    # record, as receive_sender_key_distribution does.
    rotate_team_sender_key(env.root, env.participant, "ProjectX")
    alice_device = env.devices["alice_d"].sender_device_key_id
    env.devices["alice_d"], distribution = create_sender_key(env.team_id, alice_device)
    install_peer_sender_key(
        env.local_db, env.team_id, receiver_record_from_distribution(distribution)
    )

    peer_after = publish(env, "alice_d", b"peer, after")
    own_after = publish_own(b"own, after")
    assert accept(env, peer_after) == b"peer, after"
    assert accept_own(own_after) == b"own, after"

    assert accept(env, peer_before) == b"peer, before"
    assert accept_own(own_before) == b"own, before"


def test_unknown_chain_is_pending_without_changing_receiver_state(reader):
    payload = publish(reader, "alice_d", b"hello")
    message = deserialize_group_message(payload)
    before = load_all_peer_sender_keys(reader.local_db, reader.team_id)
    with pytest.raises(SenderKeyUnavailableExn):
        accept(reader, serialize_group_message(replace(message, sender_chain_id=b"unknown")))
    assert load_all_peer_sender_keys(reader.local_db, reader.team_id) == before


def test_delayed_distribution_preserves_both_chains_and_retained_keys(reader):
    env = reader
    original = replace(env.devices["alice_d"], signing_private_key=None)
    old_payload = publish(env, "alice_d", b"old")
    assert accept(env, old_payload) == b"old"
    env.devices["alice_d"], distribution = create_sender_key(
        env.team_id, original.sender_device_key_id
    )
    install_peer_sender_key(env.local_db, env.team_id, receiver_record_from_distribution(distribution))
    new_payload = publish(env, "alice_d", b"new")
    assert accept(env, new_payload) == b"new"
    before = load_all_peer_sender_keys(env.local_db, env.team_id)
    install_peer_sender_key(env.local_db, env.team_id, original)
    assert load_all_peer_sender_keys(env.local_db, env.team_id) == before
    assert accept(env, old_payload) == b"old"
    assert accept(env, new_payload) == b"new"


def test_a_read_saving_meanwhile_keeps_a_key_recovered_during_it(reader, monkeypatch):
    """Bob's record starts after message 0; a recovery adds its key while he reads message 1."""
    env = reader
    message_0_key = _derive_message_key(env.devices["alice_d"].chain_key)
    first = publish(env, "alice_d", b"message 0")
    sender = env.devices["alice_d"]
    save_peer_sender_key(env.local_db, env.team_id, receiver_record_from_distribution(
        distribution_message_from_record(sender)))
    second = publish(env, "alice_d", b"message 1")

    def recover():
        update_peer_sender_key(
            env.local_db, env.team_id, sender.sender_device_key_id, sender.chain_id,
            lambda record: (replace(record, skipped_message_keys={
                **record.skipped_message_keys, 0: message_0_key}), None))
    collection = threading.Thread(target=recover)
    check_publisher = crypto._require_expected_publisher
    def recovery_arrives_mid_read(*args):
        collection.start()
        # Unless the read holds a write transaction, the recovery saves here.
        collection.join(timeout=1)
        return check_publisher(*args)
    monkeypatch.setattr(crypto, "_require_expected_publisher", recovery_arrives_mid_read)

    assert accept(env, second) == b"message 1"
    collection.join(timeout=10)
    monkeypatch.undo()
    assert accept(env, first) == b"message 0"
