"""Micro tests for sealing offers of live sessions."""

import dataclasses
import json

import pytest
from small_sea_manager import live_offers, provisioning
from small_sea_manager.live_offers import Offer, OffersRefused, Reply
from test_upload_key_delivery import replace_prekey, team  # noqa: F401  (pytest fixture)

pytestmark = pytest.mark.usefixtures("note_to_self_passthrough")


def _device(computer):
    return provisioning.get_current_team_device_key(*computer.me)


def _offer(sender, recipient, **changes):
    return dataclasses.replace(Offer(
        id="ab" * 32, berth_id="cd" * 16, from_teammate_id=sender.teammate.hex(),
        to_teammate_id=recipient.teammate.hex(), until=1000.5, addresses=["127.0.0.1:1"]), **changes)


def _seal(sender, *offers):
    _path, payload, unsent = live_offers.seal(*sender.me, list(offers))
    assert unsent == set()
    return payload


def _open(reader, payload, sender):
    offers, replies = live_offers.unseal(
        *reader.me, payload, sender=_device(sender)[1], sender_teammate_id=sender.teammate)
    return offers + replies


def _resign(payload, computer, **changes):
    """Sign a changed file as this computer."""
    body = {**json.loads(payload)["body"], **changes}
    secret, _public = _device(computer)
    return provisioning._json_bytes(
        {"body": body, "signature": provisioning._sign_bytes(secret, provisioning._json_bytes(body)).hex()})


def test_every_computer_of_the_recipient_can_read_an_offer_and_the_sender_cannot(team):
    alice, bob = team
    bob.hear(alice)
    alice.hear(bob)
    laptop = bob.link_laptop()
    bob.hear(laptop)
    alice.hear(bob)
    offer = _offer(alice, bob, relays=[{"urls": ["turn:r"], "username": "u", "credential": "p"}])
    payload = _seal(alice, offer)
    assert len(json.loads(payload)["body"]["envelopes"]) == 2
    assert _open(bob, payload, alice) == _open(laptop, payload, alice) == [offer]
    assert _open(alice, payload, alice) == []

    # A WebRTC invitation is good for one computer, so each gets only its own.
    keys = [_device(computer)[1].hex() for computer in (bob, laptop)]
    payload = _seal(alice, dataclasses.replace(offer, webrtc=dict(zip(keys, ("phone's", "laptop's")))))
    assert [_open(computer, payload, alice)[0].webrtc for computer in (bob, laptop)] == [
        {keys[0]: "phone's"}, {keys[1]: "laptop's"}]


def test_an_offer_sealed_with_a_replaced_prekey_still_opens(team):
    alice, bob = team
    alice.hear(bob)
    payload = _seal(alice, _offer(alice, bob))
    replace_prekey(bob)
    assert len(_open(bob, payload, alice)) == 1


def test_a_changed_or_misattributed_file_is_refused(team):
    alice, bob = team
    alice.hear(bob)
    payload = _seal(alice, _offer(alice, bob))
    changed = json.loads(payload)
    changed["body"]["envelopes"] *= 2
    for bad in (b"not json", b"[]", provisioning._json_bytes(changed),
                _resign(payload, alice, team_id="00" * 16),
                _resign(payload, alice, purpose="small-sea/upload-key-delivery/1"),
                _resign(payload, bob)):  # names Alice's computer, signed by another
        with pytest.raises(OffersRefused):
            _open(bob, bad, alice)


def test_an_offer_must_agree_with_the_file_that_holds_it(team):
    alice, bob = team
    alice.hear(bob)
    with pytest.raises(OffersRefused):
        _open(bob, _seal(alice, _offer(alice, bob, from_teammate_id="00" * 16)), alice)
    for broken in ({"id": "ab"}, {"until": "soon"}, {"addresses": "127.0.0.1:1"}, {"webrtc": {_device(bob)[1].hex(): 1}},
                   {"seconds_left": float("nan")}, {"seconds_left": -1}, {"relays": ["turn:r"]}, {"relays": [{"urls": "turn:r"}]}, {"relays": [{"urls": [], "more": "x"}]}):
        with pytest.raises(OffersRefused):
            _open(bob, _seal(alice, _offer(alice, bob, **broken)), alice)


def test_an_envelope_copied_into_another_computers_file_does_not_open(team):
    alice, bob = team
    alice.hear(bob)
    laptop = alice.link_laptop()
    alice.hear(laptop)
    bob.hear(alice)
    copied = _resign(_seal(alice, _offer(alice, bob)), laptop, sender_public_key=_device(laptop)[1].hex())
    assert _open(bob, copied, laptop) == []


def test_only_the_computer_that_offered_can_read_a_reply(team):
    alice, bob = team
    alice.hear(bob)
    laptop = alice.link_laptop()
    alice.hear(laptop)
    bob.hear(alice)
    reply = Reply(offer_id="ab" * 32, from_teammate_id=bob.teammate.hex(), to_teammate_id=alice.teammate.hex(),
                  to_device_key=_device(alice)[1].hex(), addresses=["127.0.0.1:1"])

    def seal(reply):
        _path, payload, unsent = live_offers.seal(*bob.me, [_offer(bob, alice)], [reply])
        assert unsent == set()
        return payload

    assert _open(alice, seal(reply), bob) == [_offer(bob, alice), reply]
    assert _open(laptop, seal(reply), bob) == [_offer(bob, alice)]
    for broken in ({"offer_id": "ab"}, {"addresses": "127.0.0.1:1"}, {"from_teammate_id": alice.teammate.hex()},
                   {"webrtc_answer": 1}):
        with pytest.raises(OffersRefused):
            _open(alice, seal(dataclasses.replace(reply, **broken)), bob)
