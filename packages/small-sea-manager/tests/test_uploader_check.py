"""Micro tests: can someone who holds Alice's key pass off an upload as hers?

Bob is a current teammate, so he holds Alice's key and may write to Core. He
plays the attacker, and the reader is Alice's own computer.
"""

import sqlite3

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cuttlefish.uploads import new_secret, seal
from small_sea_hub import crypto
from small_sea_manager import provisioning
from small_sea_manager.constitution_projection import record_key_certificate
from small_sea_note_to_self import upload_keys
from sqlalchemy import create_engine
from test_upload_key_delivery import TEAM, team  # noqa: F401  (fixture)
from wrasse_trust.identity import (
    CertType, issue_cert, issue_device_link_cert, issue_membership_cert, sign_device_link)
from wrasse_trust.keys import key_id_from_public

PLACE = b"Alice's plans"
pytestmark = pytest.mark.usefixtures("note_to_self_passthrough")


def private_key(computer):
    return provisioning.get_current_team_device_key(*computer.me)[0]


def upload(computer, signer=None, secret=None):
    return seal(secret or computer.key().secret, signer or private_key(computer),
                team_id=computer.team_id, context=PLACE, plaintext=b"work")


def read(reader, payload, publisher):
    with reader.db() as conn:
        return crypto.open_upload(
            payload, team_id=reader.team_id, expected_context=PLACE,
            expected_publisher=publisher.teammate,
            owners_of=lambda key: provisioning.get_uploader_owners(*reader.me, key),
            find_secret=lambda label: upload_keys.find_secret(conn, reader.team_id, label))


def fresh_key():
    key = Ed25519PrivateKey.generate()
    return key.private_bytes_raw(), key.public_key().public_bytes_raw()


def test_a_teammates_upload_opens(team):
    alice, bob = team
    alice.receive(bob.prepare()[alice.id], bob)
    assert read(alice, upload(bob), bob) == b"work"
    assert read(alice, upload(alice), alice) == b"work"


def test_bob_cannot_use_alices_key_to_write_as_alice(team):
    alice, bob = team
    forged = upload(bob, secret=alice.key().secret)
    with pytest.raises(crypto.UnexpectedPublisherExn):
        read(alice, forged, alice)
    assert read(alice, forged, bob) == b"work"  # it opens only as what it is


def test_a_stranger_who_stole_alices_key_cannot_write_as_alice(team):
    alice, _bob = team
    with pytest.raises(crypto.DeviceOwnershipUnavailableExn):
        read(alice, upload(alice, signer=fresh_key()[0]), alice)


def test_a_false_row_in_core_does_not_make_a_key_alices(team):
    """The table that today's check relies on isn't signed. This one ignores it."""
    alice, bob = team
    private, public = fresh_key()
    with sqlite3.connect(alice.sync / "core.db") as conn:
        for key in (public, provisioning.get_current_team_device_key(*bob.me)[1]):
            conn.execute(
                "INSERT OR REPLACE INTO team_device (device_key_id, teammate_id, public_key, created_at) "
                "VALUES (?, ?, ?, 'now')", (key_id_from_public(key), alice.teammate, key))
    with pytest.raises(crypto.DeviceOwnershipUnavailableExn):
        read(alice, upload(alice, signer=private), alice)
    with pytest.raises(crypto.UnexpectedPublisherExn):
        read(alice, upload(bob, secret=alice.key().secret), alice)


def test_a_false_certificate_does_not_make_a_key_alices(team):
    """Bob signs a certificate saying that a key of his is Alice's, and Alice takes in his Core."""
    alice, bob = team
    private, public = fresh_key()
    bobs_private, bobs_public = provisioning.get_current_team_device_key(*bob.me)
    certificate = issue_cert(
        provisioning._participant_key_from_public(public),
        provisioning._participant_key_from_public(bobs_public),
        bobs_private, bob.teammate, CertType.MEMBERSHIP, team_id=bob.team_id,
        claims={"teammate_id": alice.teammate.hex()})
    engine = create_engine(f"sqlite:///{bob.sync / 'core.db'}")
    with engine.begin() as conn:
        record_key_certificate(conn, certificate, bob.teammate, bobs_private)
    engine.dispose()
    provisioning._record_uncommitted_core_database(*bob.me)
    alice.hear(bob)
    with pytest.raises(crypto.DeviceOwnershipUnavailableExn):
        read(alice, upload(alice, signer=private), alice)
    assert key_id_from_public(public) not in alice.prepare()  # nor is it sent her keys


def _bob_signs(bob, cert):
    """Bob records a certificate in his own Core, as a changed program could."""
    private = provisioning.get_current_team_device_key(*bob.me)[0]
    engine = create_engine(f"sqlite:///{bob.sync / 'core.db'}")
    with engine.begin() as conn:
        record_key_certificate(conn, cert, bob.teammate, private)
    engine.dispose()
    provisioning._record_uncommitted_core_database(*bob.me)


@pytest.mark.parametrize("claim", ["his own", "a new teammate"])
def test_a_teammate_cannot_claim_alices_laptop(team, claim):
    """Nor does the false claim get in the way of her uploads."""
    alice, bob = team
    laptop = alice.link_laptop()
    alice.hear(laptop)
    laptops_public = provisioning.get_current_team_device_key(*laptop.me)[1]
    subject = provisioning._participant_key_from_public(laptops_public)
    private, public = provisioning.get_current_team_device_key(*bob.me)
    issuer = provisioning._participant_key_from_public(public)
    if claim == "his own":
        cert = issue_device_link_cert(subject, issuer, private, bob.team_id, bob.teammate,
                                      sign_device_link(private, bob.team_id, bob.teammate))
    else:
        cert = issue_membership_cert(subject, issuer, private, bob.team_id, bob.teammate)
    _bob_signs(bob, cert)
    alice.hear(bob)
    assert provisioning.get_uploader_owners(*alice.me, laptops_public) == {alice.teammate}
    assert read(alice, upload(laptop, secret=alice.key().secret), alice) == b"work"
    with pytest.raises(crypto.UnexpectedPublisherExn):
        read(alice, upload(laptop, secret=alice.key().secret), bob)


def test_an_upload_whose_key_has_two_owners_is_refused():
    """No false claim should lead here, but the Hub must not pick a winner if one does."""
    private, public = fresh_key()
    secret = new_secret()
    payload = seal(secret, private, team_id=b"team", context=b"place", plaintext=b"work")
    with pytest.raises(crypto.DeviceOwnershipAmbiguousExn):
        crypto.open_upload(
            payload, team_id=b"team", expected_context=b"place", expected_publisher=b"alice",
            owners_of=lambda _key: {b"alice", b"bob"}, find_secret=lambda _label: secret)


def test_a_removed_teammates_uploads_still_open_as_theirs(team):
    alice, bob = team
    alice.receive(bob.prepare()[alice.id], bob)
    old = upload(bob)
    provisioning.remove_teammate(*alice.me, bob.teammate.hex())
    assert read(alice, old, bob) == b"work"
    with pytest.raises(crypto.UnexpectedPublisherExn):
        read(alice, old, alice)


def test_a_missing_key_is_named_and_is_not_an_absent_file(team):
    alice, bob = team
    secret = new_secret()
    with pytest.raises(crypto.UploadKeyUnavailableExn) as caught:
        read(alice, upload(bob, secret=secret), bob)
    assert caught.value.key_label == upload_keys.OwnKey(secret, frozenset()).label
    assert isinstance(caught.value, crypto.PublicationPendingExn)


def test_an_altered_upload_is_refused(team):
    alice, _bob = team
    payload = upload(alice)
    with pytest.raises(crypto.PublicationNotAuthenticExn) as caught:
        read(alice, payload[:-1] + bytes([payload[-1] ^ 1]), alice)
    assert caught.value.reason == "invalid_signature"


def test_without_an_adopted_anchor_nobody_owns_a_key(team, monkeypatch):
    alice, _bob = team
    payload = upload(alice)
    monkeypatch.setattr(provisioning, "get_authority_anchor", lambda *args: None)
    with pytest.raises(crypto.DeviceOwnershipUnavailableExn):
        read(alice, payload, alice)
