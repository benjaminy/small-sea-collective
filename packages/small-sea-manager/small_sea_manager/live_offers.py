"""Offer a teammate a live session, sealed so that only their computers can read it.

Each computer keeps one file in the team's storage, holding all its open offers.
Every offer is sealed once for each of the recipient's computers, the way upload
keys are (see upload_key_delivery.py). The envelopes don't say whom they are
for, so a computer tries each one. When a session ends, the sender writes the
file again without it.

A teammate who looks at the file, or whoever runs the storage, can see that this
computer is offering something, when, and how many envelopes there are. That
number hints at who the recipient is, if people have different numbers of
computers. They could also have kept an older copy.
"""

import json
import secrets
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass, replace

from small_sea_manager import provisioning as p

PURPOSE = "small-sea/live-offers/1"


class OffersRefused(ValueError):
    """This file isn't one that this computer should act on."""


@dataclass(frozen=True)
class Offer:
    id: str  # 32 random bytes, in hex, like the other IDs here
    berth_id: str
    from_teammate_id: str
    to_teammate_id: str
    until: float  # by the sender's clock
    addresses: list[str]


def offers_path(sender_device_key_id: bytes) -> str:
    return f"runtime/live-offers/{sender_device_key_id.hex()}.json"


def trusted_devices(root_dir, participant_hex, team_name) -> dict[bytes, frozenset[bytes]]:
    """Each current teammate's device keys, in this computer's view with its removals applied."""
    team_id, _self_in_team = p._team_row(root_dir, participant_hex, team_name)
    engine = p._sqlite_engine(p._team_db_path(root_dir, participant_hex, team_name))
    try:
        with engine.connect() as conn:
            return {t: frozenset(keys) for t, keys in
                    p._anchored_trusted_keys(conn, root_dir, participant_hex, team_id).items()}
    finally:
        engine.dispose()


def _header(team_id: bytes, sender: bytes) -> dict:
    return {"purpose": PURPOSE, "team_id": team_id.hex(), "sender_public_key": sender.hex()}


def seal_offers(root_dir, participant_hex, team_name, offers: list[Offer]) -> tuple[str, bytes, set[str]]:
    """Return the file's path, its contents, and the IDs of offers that nobody could be sent.

    An offer can't be sent if none of the recipient's computers has published a prekey.
    """
    team_id, _self_in_team = p._team_row(root_dir, participant_hex, team_name)
    private_key, public_key = p.get_current_team_device_key(root_dir, participant_hex, team_name)
    devices = trusted_devices(root_dir, participant_hex, team_name)
    header = _header(team_id, public_key)
    envelopes, unsent = [], set()
    engine = p._sqlite_engine(p._team_db_path(root_dir, participant_hex, team_name))
    try:
        with engine.begin() as conn:
            for offer in offers:
                bundles = []
                for key in devices.get(bytes.fromhex(offer.to_teammate_id), ()):
                    try:
                        bundle = p._load_device_prekey_bundle(
                            conn, p.key_id_from_public(key), team_id=team_id, trusted_public_key=key)
                    except ValueError:
                        continue  # its published prekey doesn't verify
                    if bundle is not None:
                        bundles.append((key, bundle))
                if not bundles:
                    unsent.add(offer.id)
                envelopes += [_seal(header, bundle, {"for_device": key.hex(), "offer": asdict(offer)})
                              for key, bundle in bundles]
    finally:
        engine.dispose()
    secrets.SystemRandom().shuffle(envelopes)
    body = {**header, "envelopes": envelopes}
    signature = p._sign_bytes(private_key, p._json_bytes(body)).hex()
    return (offers_path(p.key_id_from_public(public_key)),
            p._json_bytes({"body": body, "signature": signature}), unsent)


def _seal(header, bundle, contents) -> dict:
    # The signed prekey alone: another sender may already have used a one-time prekey.
    agreed = p.x3dh_send(p.generate_identity_key_pair(), replace(bundle, one_time_prekeys=[]),
                         p.PrekeyExhaustionPolicy.DEGRADE)
    _state, message = p.ratchet_encrypt(
        p.initialize_as_sender(agreed.shared_secret, agreed.signed_prekey_public),
        p._json_bytes(contents), associated_data=p._json_bytes(header))
    return {"x3dh_initial_message": p._serialize_x3dh_initial_message(agreed.initial_message),
            "ratchet_message": p._serialize_encrypted_message(message)}


def open_offers(root_dir, participant_hex, team_name, payload: bytes, *,
                sender: bytes, sender_teammate_id: bytes) -> list[Offer]:
    """Return the offers in a file that are for this computer.

    `sender` is the device key whose file we asked for. The caller has checked
    that it belongs to a current teammate.
    """
    team_id, self_in_team = p._team_row(root_dir, participant_hex, team_name)
    _private_key, public_key = p.get_current_team_device_key(root_dir, participant_hex, team_name)
    header = _header(team_id, sender)
    try:
        signed = json.loads(payload)
        body, signature = signed["body"], bytes.fromhex(signed["signature"])
        named, envelopes = {k: body[k] for k in header}, list(body["envelopes"])
    except (KeyError, TypeError, ValueError) as exn:
        raise OffersRefused("Not a readable file of offers") from exn
    if named != header:
        raise OffersRefused("These offers are for another purpose or team, or from another computer")
    if not p._verify_signature(sender, p._json_bytes(body), signature):
        raise OffersRefused("The signature on these offers does not verify")

    identity, prekeys = _own_prekeys(root_dir, participant_hex, team_id)
    offers = []
    for envelope in envelopes:
        contents = _open(header, envelope, identity, prekeys)
        if contents is None:
            continue  # for another computer
        try:
            offer = Offer(**contents["offer"])
            valid = (contents["for_device"], offer.from_teammate_id, offer.to_teammate_id) == (
                public_key.hex(), sender_teammate_id.hex(), self_in_team.hex())
            valid = (valid and len(bytes.fromhex(offer.id)) == 32 and isinstance(offer.berth_id, str)
                     and type(offer.until) in (int, float) and isinstance(offer.addresses, list)
                     and all(isinstance(a, str) for a in offer.addresses))
        except (KeyError, TypeError, ValueError) as exn:
            raise OffersRefused("An offer is malformed") from exn
        if not valid:
            # Such as somebody else's envelope, copied into the sender's own file.
            raise OffersRefused("An offer names other people or computers than its file does")
        offers.append(offer)
    return offers


def _own_prekeys(root_dir, participant_hex, team_id):
    state = p._redistribution_prekey_state_row(root_dir, participant_hex, team_id)
    if state is None:
        raise OffersRefused("This computer has no prekey for the team")
    with closing(sqlite3.connect(p.device_local_db_path(root_dir, participant_hex))) as conn, conn:
        p._prune_retired_redistribution_signed_prekeys(conn, team_id)
        retired = conn.execute(
            "SELECT signed_prekey_public_key, signed_prekey_private_key "
            "FROM redistribution_retired_signed_prekey WHERE team_id = ?", (team_id,)).fetchall()
    identity = p.IdentityKeyPair(
        dh_public_key=state["identity_dh_public_key"],
        dh_private_key=state["identity_dh_private_key"],
        signing_public_key=state["identity_signing_public_key"],
        signing_private_key=state["identity_signing_private_key"],
    )
    return identity, [(state["signed_prekey_public_key"], state["signed_prekey_private_key"]),
                      *map(tuple, retired)]


def _open(header, envelope, identity, prekeys):
    for prekey in prekeys:
        try:
            initial_message = p._deserialize_x3dh_initial_message(envelope["x3dh_initial_message"])
            _state, plaintext = p.ratchet_decrypt(
                p.initialize_as_receiver(p.x3dh_receive(identity, prekey[1], None, initial_message), prekey),
                p._deserialize_encrypted_message(envelope["ratchet_message"]),
                associated_data=p._json_bytes(header))
            return json.loads(plaintext)
        except Exception:
            continue  # not sealed with this prekey, or damaged: either way, we can't read it
    return None
