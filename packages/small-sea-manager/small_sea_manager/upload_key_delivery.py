"""Send and receive the lasting keys that open a team's uploads.

Each delivery is sealed to one computer, and carries every key that the sender
may pass on to it: its own, and those of the same person's other computers. So a
later delivery can safely replace one that hasn't been collected. The sender
makes a new one when that list changes or the recipient publishes a new prekey.

The recipient checks that a computer of the expected teammate signed the
delivery, even if that person has since been removed: a computer that was asleep
may find it only then, and needs it to open their old work. It doesn't check who
made each key, because holding a key never says who wrote something (see
cuttlefish/uploads.py).
"""

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace

from cuttlefish.uploads import label_for
from small_sea_note_to_self import upload_keys
from small_sea_note_to_self.upload_keys import OwnKey

from small_sea_manager import provisioning as p
from small_sea_manager.berth_authority import MissingAuthorityAnchor

DELIVERY_PURPOSE = "small-sea/upload-key-delivery/1"
IN_USE_PURPOSE = "small-sea/upload-key-in-use/1"


class DeliveryRefused(ValueError):
    """This isn't a delivery that this computer should accept."""


class HistoryForgotten(Exception):
    """This computer once knew something about the team that it no longer does.

    It may have been restored from a backup, or another copy of it may be
    running. What it forgot may be that someone was removed, so it mustn't
    share anything.
    """

    MEANING = (
        "This computer has forgotten something it once knew about the team. "
        "That happens when a computer is restored from a backup, or when a copy of it is running somewhere. "
        "It may have forgotten that someone was removed, so it won't upload anything more to the team. "
        "Some changes may already have been shared."
    )

    def __init__(self, sign: str):
        super().__init__(f"{self.MEANING} How it can tell: {sign}.")


@dataclass(frozen=True)
class Delivery:
    path: str
    payload: bytes
    target_device_key_id: bytes
    signed_prekey_id: bytes
    contents_id: bytes  # names the set of keys inside


def delivery_path(target_device_key_id: bytes, sender_device_key_id: bytes) -> str:
    return f"runtime/upload-keys/{target_device_key_id.hex()}/{sender_device_key_id.hex()}.json"


def in_use_path(device_key_id: bytes) -> str:
    return f"runtime/upload-keys/in-use/{device_key_id.hex()}.json"


def sign_in_use(root_dir, participant_hex, team_name, label: bytes) -> tuple[str, bytes]:
    """The path and contents of this computer's note about which key it encrypts with.

    It goes into this person's own storage before the key is first used, so that
    the computer can find out later if it has forgotten that key.
    """
    team_id, _self_in_team = p._team_row(root_dir, participant_hex, team_name)
    private_key, public_key = p.get_current_team_device_key(root_dir, participant_hex, team_name)
    body = {"purpose": IN_USE_PURPOSE, "team_id": team_id.hex(), "label": label.hex()}
    return in_use_path(p.key_id_from_public(public_key)), p._json_bytes(
        {"body": body, "signature": p._sign_bytes(private_key, p._json_bytes(body)).hex()})


def require_remembered(root_dir, participant_hex, team_name, payload: bytes) -> bytes:
    """Return the key that this computer's own stored note names.

    Raise HistoryForgotten if this computer doesn't hold that key, and
    ValueError if it didn't write the note.
    """
    team_id, _self_in_team = p._team_row(root_dir, participant_hex, team_name)
    _private_key, public_key = p.get_current_team_device_key(root_dir, participant_hex, team_name)
    try:
        signed = json.loads(payload)
        body, signature = signed["body"], bytes.fromhex(signed["signature"])
        label = bytes.fromhex(body["label"])
        ours = (body["purpose"], body["team_id"]) == (IN_USE_PURPOSE, team_id.hex())
    except (KeyError, TypeError, ValueError) as exn:
        raise ValueError("The note about this computer's key is not readable") from exn
    if not ours or not p._verify_signature(public_key, p._json_bytes(body), signature):
        raise ValueError("This computer did not sign the note about its key")
    if not holds_key(root_dir, participant_hex, team_name, label):
        raise HistoryForgotten("its storage names a key that it used and no longer has")
    return label


def _contents_id(labels) -> bytes:
    return hashlib.sha256(b"small-sea/upload-key-list/1" + b"".join(sorted(labels))).digest()


def _view(root_dir, participant_hex, team_name, team_id):
    """The current computers of each teammate, the removals in force, and whom every removal names.

    The last includes disputed removals. The removals in force are None if this
    computer can't tell, for lack of an adopted anchor for the team.
    """
    engine = p._sqlite_engine(p._team_db_path(root_dir, participant_hex, team_name))
    try:
        with engine.connect() as conn:
            view = p._anchored_view(conn, root_dir, participant_hex, team_id)
            heard = {r.event_id: r.teammate_id for r in p._load_teammate_removals(conn, team_id)}
    finally:
        engine.dispose()
    if not view:
        return {}, None, heard
    return dict(view.trusted_keys), frozenset(view.effective_removals), heard


def current_key(root_dir, participant_hex, team_name) -> OwnKey:
    """Return the key to use for the next upload, making a new one if a removal calls for it.

    Without an adopted anchor this computer can't tell who has been removed, so
    it refuses to choose a key. It also refuses, with HistoryForgotten, if its
    key was made because of a removal that its records no longer mention.
    """
    team_id, _self_in_team = p._team_row(root_dir, participant_hex, team_name)
    _computers, removals, heard = _view(root_dir, participant_hex, team_name, team_id)
    if removals is None:
        raise MissingAuthorityAnchor("This computer has not adopted an anchor for the team")
    return _current_key(root_dir, participant_hex, team_id, removals, heard)


def _current_key(root_dir, participant_hex, team_id, removals, heard) -> OwnKey:
    with closing(_local_db(root_dir, participant_hex)) as conn, conn:
        # Take the write lock first, so two callers can't both make a key.
        conn.execute("BEGIN IMMEDIATE")
        in_use = upload_keys.key_in_use(conn, team_id)
        if _lists_unheard_removal(in_use, heard):
            raise HistoryForgotten("its key lists a removal that its records don't mention")
        if upload_keys.needs_new_key(conn, team_id, removals):
            return upload_keys.start_new_key(conn, team_id, removals)
        return upload_keys.key_in_use(conn, team_id)


def _lists_unheard_removal(in_use, heard) -> bool:
    return in_use is not None and not in_use.removals_known <= heard.keys()


def has_forgotten_a_removal(root_dir, participant_hex, team_name) -> bool:
    """Whether this computer's key was made because of a removal that its records don't mention.

    False doesn't mean that it remembers everything: only its storage can show the other sign.
    """
    team_id, _self_in_team = p._team_row(root_dir, participant_hex, team_name)
    _computers, _removals, heard = _view(root_dir, participant_hex, team_name, team_id)
    with closing(_local_db(root_dir, participant_hex)) as conn:
        return _lists_unheard_removal(upload_keys.key_in_use(conn, team_id), heard)


def _local_db(root_dir, participant_hex) -> sqlite3.Connection:
    return sqlite3.connect(p.device_local_db_path(root_dir, participant_hex))


def prepare_deliveries(root_dir, participant_hex, team_name) -> list[Delivery]:
    """Seal our keys for each accepted computer that hasn't been sent this list.

    A computer that has published no prekey yet is left for a later call.
    """
    team_id, self_in_team = p._team_row(root_dir, participant_hex, team_name)
    private_key, public_key = p.get_current_team_device_key(root_dir, participant_hex, team_name)
    computers, removals, heard = _view(root_dir, participant_hex, team_name, team_id)
    if public_key not in computers.get(self_in_team, ()):
        return []
    _current_key(root_dir, participant_hex, team_id, removals, heard)
    with closing(_local_db(root_dir, participant_hex)) as conn, conn:
        p._prune_retired_redistribution_signed_prekeys(conn, team_id)
        keys_for = {
            teammate: upload_keys.keys_to_pass_on(
                conn, team_id, None if teammate == self_in_team else teammate, heard)
            for teammate in computers
        }
        sent = _sent(conn, team_id)

    deliveries = []
    engine = p._sqlite_engine(p._team_db_path(root_dir, participant_hex, team_name))
    try:
        with engine.begin() as conn:
            events = None
            for target_key, teammate in sorted(
                    (key, teammate) for teammate, theirs in computers.items() for key in theirs
                    if key != public_key):
                target = p.key_id_from_public(target_key)
                keys = keys_for[teammate]
                contents_id = _contents_id(key.label for key in keys)
                try:
                    bundle = p._load_device_prekey_bundle(
                        conn, target, team_id=team_id, trusted_public_key=target_key)
                except ValueError:
                    continue  # its published prekey doesn't verify, so wait for another
                if bundle is None or sent.get(target) == (contents_id, bundle.signed_prekey.prekey_id):
                    continue
                if events is None:
                    # They let a computer that hasn't heard of ours check that it belongs to us.
                    events = [row[0].hex() for row in conn.exec_driver_sql(
                        "SELECT encoded FROM constitution_event ORDER BY event_id")]
                contents = {
                    "keys": [{"secret": key.secret.hex(),
                              "removals_known": sorted(r.hex() for r in key.removals_known)}
                             for key in keys],
                    "constitution_events": events,
                }
                deliveries.append(Delivery(
                    path=delivery_path(target, p.key_id_from_public(public_key)),
                    payload=_seal(private_key, public_key, team_id, target, bundle, contents_id, contents),
                    target_device_key_id=target,
                    signed_prekey_id=bundle.signed_prekey.prekey_id,
                    contents_id=contents_id,
                ))
    finally:
        engine.dispose()
    return deliveries


def removals_without_effect(root_dir, participant_hex, team_name) -> str:
    """List the removals that we have heard of and don't act on, such as disputed ones.

    Someone on this list may miss a key that we used while their removal was in
    force. We never give them that key, so they can't open an upload that
    builds on one made with it.
    """
    team_id, _self_in_team = p._team_row(root_dir, participant_hex, team_name)
    _computers, removals, heard = _view(root_dir, participant_hex, team_name, team_id)
    return "\n".join(sorted(r.hex() for r in heard if r not in (removals or ())))


def _sent(conn, team_id) -> dict[bytes, tuple[bytes, bytes]]:
    return {row[0]: row[1:] for row in conn.execute(
        "SELECT target_device_key_id, contents_id, signed_prekey_id FROM upload_key_delivery "
        "WHERE team_id = ?", (team_id,))}


def all_delivered(root_dir, participant_hex, team_name, device_public_keys) -> bool:
    """Has each of these computers of our own been left everything we may pass on now?"""
    team_id, self_in_team = p._team_row(root_dir, participant_hex, team_name)
    _computers, removals, heard = _view(root_dir, participant_hex, team_name, team_id)
    if removals is None:
        return False
    with closing(_local_db(root_dir, participant_hex)) as conn:
        if upload_keys.needs_new_key(conn, team_id, removals):
            return False
        contents_id = _contents_id(
            key.label for key in upload_keys.keys_to_pass_on(conn, team_id, None, heard))
        sent = _sent(conn, team_id)
    prekeys = p._current_signed_prekey_ids(
        root_dir, participant_hex, team_name, team_id, {self_in_team: device_public_keys})
    targets = map(p.key_id_from_public, device_public_keys)
    return all(t in prekeys and sent.get(t) == (contents_id, prekeys[t]) for t in targets)


def keys_for_new_computer(root_dir, participant_hex, team_name) -> list[dict]:
    """Everything this computer holds, for another of the same person's that it is linking."""
    team_id, _self_in_team = p._team_row(root_dir, participant_hex, team_name)
    current_key(root_dir, participant_hex, team_name)  # so there is one to give
    with closing(_local_db(root_dir, participant_hex)) as conn:
        return upload_keys.export_all(conn, team_id)


def mark_given_at_linking(root_dir, participant_hex, team_name, device_public_key, packed_keys) -> None:
    """Remember which keys linking gave a computer, so nothing more is due to it yet.

    `packed_keys` is what `keys_for_new_computer` returned. The Hub may have
    made a key since, and that one is still due.
    """
    team_id, self_in_team = p._team_row(root_dir, participant_hex, team_name)
    target = p.key_id_from_public(device_public_key)
    prekey = p._current_signed_prekey_ids(
        root_dir, participant_hex, team_name, team_id, {self_in_team: [device_public_key]}).get(target)
    if prekey is None:
        return
    _computers, _removals, heard = _view(root_dir, participant_hex, team_name, team_id)
    packed = {label_for(bytes.fromhex(item["secret"])) for item in packed_keys}
    with closing(_local_db(root_dir, participant_hex)) as conn, conn:
        contents_id = _contents_id(packed.intersection(
            key.label for key in upload_keys.keys_to_pass_on(conn, team_id, None, heard)))
        _save_sent(conn, team_id, target, contents_id, prekey)


def holds_key(root_dir, participant_hex, team_name, label: bytes) -> bool:
    team_id, _self_in_team = p._team_row(root_dir, participant_hex, team_name)
    with closing(_local_db(root_dir, participant_hex)) as conn:
        return upload_keys.find_secret(conn, team_id, label) is not None


def mark_delivered(root_dir, participant_hex, team_name, delivery: Delivery) -> None:
    """Remember that a delivery reached storage. It may not have been collected."""
    team_id, _self_in_team = p._team_row(root_dir, participant_hex, team_name)
    with closing(_local_db(root_dir, participant_hex)) as conn, conn:
        _save_sent(conn, team_id, delivery.target_device_key_id,
                   delivery.contents_id, delivery.signed_prekey_id)


def _save_sent(conn, team_id, target, contents_id, signed_prekey_id):
    conn.execute(
        "INSERT OR REPLACE INTO upload_key_delivery "
        "(team_id, target_device_key_id, contents_id, signed_prekey_id) VALUES (?, ?, ?, ?)",
        (team_id, target, contents_id, signed_prekey_id),
    )


def _seal(private_key, public_key, team_id, target, bundle, contents_id, contents) -> bytes:
    header = {
        "purpose": DELIVERY_PURPOSE,
        "team_id": team_id.hex(),
        "sender_public_key": public_key.hex(),
        "target_device_key_id": target.hex(),
        "contents_id": contents_id.hex(),
    }
    # The signed prekey alone: another sender may already have used a one-time prekey.
    agreed = p.x3dh_send(p.generate_identity_key_pair(), replace(bundle, one_time_prekeys=[]),
                         p.PrekeyExhaustionPolicy.DEGRADE)
    _state, message = p.ratchet_encrypt(
        p.initialize_as_sender(agreed.shared_secret, agreed.signed_prekey_public),
        p._json_bytes(contents), associated_data=p._json_bytes(header))
    body = {
        **header,
        "signed_prekey_id": bundle.signed_prekey.prekey_id.hex(),
        "x3dh_initial_message": p._serialize_x3dh_initial_message(agreed.initial_message),
        "ratchet_message": p._serialize_encrypted_message(message),
    }
    return p._json_bytes({"body": body, "signature": p._sign_bytes(private_key, p._json_bytes(body)).hex()})


def receive_delivery(
    root_dir, participant_hex, team_name, payload: bytes, *,
    expected_teammate_id: bytes, accept_introduction=False, looking_for: bytes | None = None,
) -> bool:
    """Keep the keys in a delivery. Return False if it told us nothing new.

    The sender must be a computer of `expected_teammate_id`, who may have been
    removed since, and of no other teammate.

    With `accept_introduction`, a sender that we haven't heard of is accepted if
    the Constitution events in the delivery show that it is theirs, and those
    events are stored in Core. `looking_for` is the key ID of another computer
    of theirs, whose upload we met without knowing whose it was. If a sender
    that we know can show that, its events are stored too. Only the Manager
    passes these, since the Hub doesn't write Constitution events.
    """
    team_id, self_in_team = p._team_row(root_dir, participant_hex, team_name)
    _private_key, public_key = p.get_current_team_device_key(root_dir, participant_hex, team_name)
    try:
        signed = json.loads(payload)
        body, signature = signed["body"], bytes.fromhex(signed["signature"])
        sender = bytes.fromhex(body["sender_public_key"])
        contents_id = bytes.fromhex(body["contents_id"])
        addressed = (body["purpose"], body["team_id"], body["target_device_key_id"])
    except (KeyError, TypeError, ValueError) as exn:
        raise DeliveryRefused("Not a readable delivery") from exn
    if addressed != (DELIVERY_PURPOSE, team_id.hex(), p.key_id_from_public(public_key).hex()):
        raise DeliveryRefused("This delivery is for another purpose, team or computer")
    if len(sender) != 32 or not p._verify_signature(sender, p._json_bytes(body), signature):
        raise DeliveryRefused("The signature on this delivery does not verify")

    owners = p.get_uploader_owners(root_dir, participant_hex, team_name, sender)
    if owners != {expected_teammate_id} and (owners or not accept_introduction):
        raise DeliveryRefused("The sender is not a computer of the expected teammate")
    sender_id = p.key_id_from_public(sender)
    if owners and accept_introduction:
        # An earlier introduction may have been stored but not recorded in Git.
        p._record_uncommitted_core_database(root_dir, participant_hex, team_name)
    # The Hub may have kept this delivery's keys already and left the events to us.
    introduces = (owners and accept_introduction and looking_for is not None
                  and not p.has_heard_of_device(root_dir, participant_hex, team_name, looking_for))
    with closing(_local_db(root_dir, participant_hex)) as conn:
        have_keys = bool(owners) and conn.execute(
            "SELECT 1 FROM upload_key_receipt WHERE team_id = ? AND sender_device_key_id = ? "
            "AND contents_id = ?", (team_id, sender_id, contents_id)
        ).fetchone() is not None
    if have_keys and not introduces:
        return False

    # Everything decrypted is checked before an introduction can change Core.
    keys, events = _open(root_dir, participant_hex, team_id, body)
    if _contents_id(key.label for key in keys) != contents_id:
        raise DeliveryRefused("The delivery does not hold the keys that it names")
    if not owners:
        p._accept_device_introduction(
            root_dir, participant_hex, team_name, team_id, expected_teammate_id, sender_id, events)
    if introduces:
        try:
            p._accept_device_introduction(
                root_dir, participant_hex, team_name, team_id, expected_teammate_id, looking_for, events)
        except ValueError:
            introduces = False  # this sender can't say whose it is, but its keys are still good
    if have_keys:
        return introduces

    with closing(_local_db(root_dir, participant_hex)) as conn, conn:
        if expected_teammate_id == self_in_team:
            upload_keys.save_own_keys(conn, team_id, keys)
        else:
            upload_keys.save_teammate_secrets(conn, team_id, [key.secret for key in keys])
        conn.execute(
            "INSERT OR REPLACE INTO upload_key_receipt (team_id, sender_device_key_id, contents_id) "
            "VALUES (?, ?, ?)", (team_id, sender_id, contents_id))
    return True


def _open(root_dir, participant_hex, team_id, body) -> tuple[list[OwnKey], list[str]]:
    state = p._redistribution_prekey_state_row(root_dir, participant_hex, team_id)
    if state is None:
        raise DeliveryRefused("This computer has no prekey for the team")
    try:
        initial_message = p._deserialize_x3dh_initial_message(body["x3dh_initial_message"])
        if initial_message.used_one_time_prekey_id is not None:
            raise DeliveryRefused("The delivery uses a one-time prekey")
        prekey = p._redistribution_signed_prekey_pair(
            root_dir, participant_hex, team_id, bytes.fromhex(body["signed_prekey_id"]))
        if prekey is None:
            raise DeliveryRefused("The delivery uses a prekey that this computer no longer holds")
        identity = p.IdentityKeyPair(
            dh_public_key=state["identity_dh_public_key"],
            dh_private_key=state["identity_dh_private_key"],
            signing_public_key=state["identity_signing_public_key"],
            signing_private_key=state["identity_signing_private_key"],
        )
        header = {k: body[k] for k in (
            "purpose", "team_id", "sender_public_key", "target_device_key_id", "contents_id")}
        _state, plaintext = p.ratchet_decrypt(
            p.initialize_as_receiver(p.x3dh_receive(identity, prekey[1], None, initial_message), prekey),
            p._deserialize_encrypted_message(body["ratchet_message"]),
            associated_data=p._json_bytes(header))
        contents = json.loads(plaintext)
        keys = [OwnKey(bytes.fromhex(k["secret"]), frozenset(map(bytes.fromhex, k["removals_known"])))
                for k in contents["keys"]]
        for key in keys:
            label_for(key.secret)  # refuses a secret of the wrong size
        events = contents["constitution_events"]
        if not isinstance(events, list) or not all(isinstance(e, str) for e in events):
            raise ValueError("Constitution events are not a list of strings")
    except DeliveryRefused:
        raise
    except Exception as exn:
        raise DeliveryRefused(f"The delivery could not be opened: {exn}") from exn
    return keys, events
