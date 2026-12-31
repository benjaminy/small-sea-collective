"""Offer a teammate a live session, or reply to an offer, sealed so that only their computers can read it.

Each computer keeps one file in the team's storage, holding all its open offers
and replies. Every offer is sealed once for each of the recipient's computers,
the way upload keys are (see upload_key_delivery.py), and a reply only for the
computer that made the offer. The envelopes don't say whom they are for, so a
computer tries each one. When a session ends, the sender writes the file again
without it.

A teammate who looks at the file, or whoever runs the storage, can see that this
computer is offering or answering something, when, and how many envelopes there
are. That number hints at who the recipient is, if people have different numbers
of computers. If two files change one after the other, that hints at who is
answering whom. They could also have kept an older copy.
"""

import json
import math
import secrets
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass, field, replace

from small_sea_manager import provisioning as p

PURPOSE = "small-sea/live/1"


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
    # A WebRTC invitation for each of the recipient's computers, by device key. Each is sent only its own.
    webrtc: dict[str, str] = field(default_factory=dict)
    # The sender's own relays, for the recipient to use too, with a password that expires. See small_sea_live.webrtc.
    relays: list[dict] = field(default_factory=list)
    # How long was left when the sender wrote this. It's never less than what's left now, whatever the clocks say.
    seconds_left: float = 0


@dataclass(frozen=True)
class Reply:
    """How the offer's sender can reach a computer that accepted it."""
    offer_id: str
    from_teammate_id: str
    to_teammate_id: str
    to_device_key: str
    addresses: list[str]
    webrtc_invitation: str = ""  # the one that this answers, because the sender may since have made another
    webrtc_answer: str = ""
    relays: list[dict] = field(default_factory=list)  # likewise, those of whoever replies


def live_path(sender_device_key_id: bytes) -> str:
    return f"runtime/live/{sender_device_key_id.hex()}.json"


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


def seal(root_dir, participant_hex, team_name, offers: list[Offer],
         replies: list[Reply] = ()) -> tuple[str, bytes, set[str]]:
    """Return the file's path, its contents, and the IDs of offers that nobody could be sent, or whose reply couldn't.

    That happens if none of the recipient's computers has published a prekey.
    """
    team_id, _self_in_team = p._team_row(root_dir, participant_hex, team_name)
    private_key, public_key = p.get_current_team_device_key(root_dir, participant_hex, team_name)
    devices = trusted_devices(root_dir, participant_hex, team_name)
    header = _header(team_id, public_key)
    envelopes, unsent = [], set()
    messages = [("offer", o, o.id, devices.get(bytes.fromhex(o.to_teammate_id), ())) for o in offers]
    messages += [("reply", r, r.offer_id, [bytes.fromhex(r.to_device_key)]) for r in replies]
    engine = p._sqlite_engine(p._team_db_path(root_dir, participant_hex, team_name))
    try:
        with engine.begin() as conn:
            for kind, message, offer_id, keys in messages:
                bundles = []
                for key in keys:
                    try:
                        bundle = p._load_device_prekey_bundle(
                            conn, p.key_id_from_public(key), team_id=team_id, trusted_public_key=key)
                    except ValueError:
                        continue  # its published prekey doesn't verify
                    if bundle is not None:
                        bundles.append((key, bundle))
                if not bundles:
                    unsent.add(offer_id)
                for key, bundle in bundles:
                    contents = asdict(message)
                    if kind == "offer":
                        contents["webrtc"] = {k: v for k, v in message.webrtc.items() if k == key.hex()}
                    envelopes.append(_seal(header, bundle, {"for_device": key.hex(), kind: contents}))
    finally:
        engine.dispose()
    secrets.SystemRandom().shuffle(envelopes)
    body = {**header, "envelopes": envelopes}
    signature = p._sign_bytes(private_key, p._json_bytes(body)).hex()
    return (live_path(p.key_id_from_public(public_key)),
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


def unseal(root_dir, participant_hex, team_name, payload: bytes, *,
           sender: bytes, sender_teammate_id: bytes) -> tuple[list[Offer], list[Reply]]:
    """Return the offers and the replies in a file that are for this computer.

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
    offers, replies = [], []
    for envelope in envelopes:
        contents = _open(header, envelope, identity, prekeys)
        if contents is None:
            continue  # for another computer
        try:
            if "reply" in contents:
                found, kept = Reply(**contents["reply"]), replies
                valid = (found.to_device_key == public_key.hex() and len(bytes.fromhex(found.offer_id)) == 32
                         and isinstance(found.webrtc_invitation, str) and isinstance(found.webrtc_answer, str))
            else:
                found, kept = Offer(**contents["offer"]), offers
                valid = (len(bytes.fromhex(found.id)) == 32 and isinstance(found.berth_id, str)
                         and type(found.until) in (int, float)
                         and type(found.seconds_left) in (int, float) and 0 <= found.seconds_left < math.inf and isinstance(found.webrtc, dict)
                         and all(isinstance(v, str) for v in found.webrtc.values()))
            valid = (valid and (contents["for_device"], found.from_teammate_id, found.to_teammate_id) == (
                public_key.hex(), sender_teammate_id.hex(), self_in_team.hex())
                and _strings(found.addresses) and isinstance(found.relays, list) and all(map(_is_relay, found.relays)))
        except (KeyError, TypeError, ValueError) as exn:
            raise OffersRefused("An offer or reply is malformed") from exn
        if not valid:
            # Such as somebody else's envelope, copied into the sender's own file.
            raise OffersRefused("An offer or reply names other people or computers than its file does")
        kept.append(found)
    return offers, replies


def _strings(found) -> bool:
    return isinstance(found, list) and all(isinstance(s, str) for s in found)


def _is_relay(found) -> bool:
    return (isinstance(found, dict) and _strings(found.get("urls"))
            and set(found) in ({"urls"}, {"urls", "username", "credential"})
            and all(isinstance(v, str) for k, v in found.items() if k != "urls"))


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
