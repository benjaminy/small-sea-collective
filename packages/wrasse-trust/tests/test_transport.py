import json
from dataclasses import replace

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from wrasse_trust.identity import (
    issue_device_link_cert,
    issue_membership_cert,
    trusted_device_keys_for_teammate,
)
from wrasse_trust.keys import ProtectionLevel, generate_key_pair, key_id_from_public
from wrasse_trust.transport import (
    TeammateBerthStorageAnnouncement,
    canonical_teammate_berth_storage_announcement_bytes,
    key_certificate_from_team_db_record,
    select_effective_teammate_berth_storage,
    verify_teammate_berth_storage_announcement_signature,
)


TEAM_ID = bytes.fromhex("11" * 16)
TEAMMATE_ID = bytes.fromhex("22" * 16)
BERTH_ID = bytes.fromhex("55" * 16)


def _uuid7(n: int) -> bytes:
    """A UUIDv7-shaped ID whose timestamp is n, so IDs sort by n."""
    return bytes.fromhex(f"{n:012x}" + "7000" + "8000" + "00" * 6)


def _signed_storage_announcement(
    *,
    announcement_id: bytes,
    teammate_id: bytes,
    berth_id: bytes,
    protocol: str,
    url: str,
    location: str,
    announced_at: str,
    signer_private_key: bytes,
    signer_key_id: bytes,
) -> TeammateBerthStorageAnnouncement:
    unsigned = TeammateBerthStorageAnnouncement(
        announcement_id=announcement_id,
        teammate_id=teammate_id,
        berth_id=berth_id,
        protocol=protocol,
        url=url,
        location=location,
        announced_at=announced_at,
        signer_key_id=signer_key_id,
        signature=b"",
    )
    signature = Ed25519PrivateKey.from_private_bytes(signer_private_key).sign(
        canonical_teammate_berth_storage_announcement_bytes(unsigned)
    )
    return replace(unsigned, signature=signature)


def test_key_certificate_from_team_db_record_injects_team_id_for_trust_lookup():
    founder_key, founder_private_key = generate_key_pair(ProtectionLevel.DAILY)
    membership = issue_membership_cert(
        founder_key,
        founder_key,
        founder_private_key,
        TEAM_ID,
        issuer_teammate_id=TEAMMATE_ID,
        admitted_teammate_id=TEAMMATE_ID,
    )
    reconstructed = key_certificate_from_team_db_record(
        team_id=TEAM_ID,
        cert_id=membership.cert_id,
        cert_type=membership.cert_type.value,
        subject_key_id=membership.subject_key_id,
        subject_public_key=membership.subject_public_key,
        issuer_key_id=membership.issuer_key_id,
        issuer_teammate_id=membership.issuer_participant_id,
        issued_at=membership.issued_at_iso,
        claims_json=json.dumps(membership.claims, sort_keys=True),
        signature=membership.signature,
    )

    trusted = trusted_device_keys_for_teammate([reconstructed], TEAM_ID, TEAMMATE_ID)

    assert founder_key.public_key in trusted


def test_teammate_berth_storage_canonical_bytes_are_stable():
    announcement = TeammateBerthStorageAnnouncement(
        announcement_id=bytes.fromhex("01" * 16),
        teammate_id=bytes.fromhex("02" * 16),
        berth_id=bytes.fromhex("03" * 16),
        protocol="s3",
        url="http://minio.example",
        location="ss-abc123",
        announced_at="2026-01-02T03:04:05+00:00",
        signer_key_id=bytes.fromhex("04" * 32),
        signature=b"ignored",
    )

    assert canonical_teammate_berth_storage_announcement_bytes(announcement) == (
        b'{"announced_at":"2026-01-02T03:04:05+00:00",'
        b'"announcement_id":"01010101010101010101010101010101",'
        b'"berth_id":"03030303030303030303030303030303",'
        b'"location":"ss-abc123",'
        b'"protocol":"s3",'
        b'"read_url":"",'
        b'"signer_key_id":"0404040404040404040404040404040404040404040404040404040404040404",'
        b'"teammate_id":"02020202020202020202020202020202",'
        b'"url":"http://minio.example"}'
    )


def test_select_effective_teammate_berth_storage_uses_announcement_id_and_berth():
    founder_key, founder_private_key = generate_key_pair(ProtectionLevel.DAILY)
    membership = issue_membership_cert(
        founder_key,
        founder_key,
        founder_private_key,
        TEAM_ID,
        issuer_teammate_id=TEAMMATE_ID,
        admitted_teammate_id=TEAMMATE_ID,
    )
    signer_key_id = key_id_from_public(founder_key.public_key)
    other_berth = _signed_storage_announcement(
        announcement_id=_uuid7(3),
        teammate_id=TEAMMATE_ID,
        berth_id=bytes.fromhex("66" * 16),
        protocol="s3",
        url="http://wrong-berth.example",
        location="wrong-berth-location",
        announced_at="2026-01-01T00:00:00+00:00",
        signer_private_key=founder_private_key,
        signer_key_id=signer_key_id,
    )
    older = _signed_storage_announcement(
        announcement_id=_uuid7(1),
        teammate_id=TEAMMATE_ID,
        berth_id=BERTH_ID,
        protocol="s3",
        url="http://future.example",
        location="future-location",
        announced_at="2099-01-01T00:00:00+00:00",
        signer_private_key=founder_private_key,
        signer_key_id=signer_key_id,
    )
    newer = _signed_storage_announcement(
        announcement_id=_uuid7(2),
        teammate_id=TEAMMATE_ID,
        berth_id=BERTH_ID,
        protocol="s3",
        url="http://current.example",
        location="current-location",
        announced_at="2026-01-01T00:00:00+00:00",
        signer_private_key=founder_private_key,
        signer_key_id=signer_key_id,
    )

    selection = select_effective_teammate_berth_storage(
        teammate_id=TEAMMATE_ID,
        berth_id=BERTH_ID,
        announcements=[older, newer, other_berth],
        certs=[membership],
        team_id=TEAM_ID,
        device_public_keys_by_key_id={signer_key_id: founder_key.public_key},
    )

    assert selection.status == "announced"
    assert selection.transport is not None
    assert selection.transport.url == "http://current.example"
    assert selection.transport.location == "current-location"


def test_select_effective_teammate_berth_storage_binds_signer_key_id_in_signature():
    founder_key, founder_private_key = generate_key_pair(ProtectionLevel.DAILY)
    linked_key, linked_private_key = generate_key_pair(ProtectionLevel.DAILY)
    membership = issue_membership_cert(
        founder_key,
        founder_key,
        founder_private_key,
        TEAM_ID,
        issuer_teammate_id=TEAMMATE_ID,
        admitted_teammate_id=TEAMMATE_ID,
    )
    device_link = issue_device_link_cert(
        linked_key,
        founder_key,
        founder_private_key,
        TEAM_ID,
        TEAMMATE_ID,
    )
    founder_key_id = key_id_from_public(founder_key.public_key)
    linked_key_id = key_id_from_public(linked_key.public_key)
    valid = _signed_storage_announcement(
        announcement_id=_uuid7(3),
        teammate_id=TEAMMATE_ID,
        berth_id=BERTH_ID,
        protocol="s3",
        url="http://valid.example",
        location="valid-location",
        announced_at="2026-01-01T00:00:00+00:00",
        signer_private_key=founder_private_key,
        signer_key_id=founder_key_id,
    )
    tampered = replace(valid, signer_key_id=linked_key_id)

    selection = select_effective_teammate_berth_storage(
        teammate_id=TEAMMATE_ID,
        berth_id=BERTH_ID,
        announcements=[tampered],
        certs=[membership, device_link],
        team_id=TEAM_ID,
        device_public_keys_by_key_id={
            founder_key_id: founder_key.public_key,
            linked_key_id: linked_key.public_key,
        },
    )

    # Re-pointing signer_key_id at another trusted device of the same teammate
    # breaks the signature over the canonical bytes, so the row is rejected.
    assert linked_private_key is not None
    assert selection.status == "missing"
    assert selection.transport is None


def test_select_effective_teammate_berth_storage_rejects_other_teammates_signer():
    alice_key, alice_private_key = generate_key_pair(ProtectionLevel.DAILY)
    bob_key, bob_private_key = generate_key_pair(ProtectionLevel.DAILY)
    alice_teammate_id = bytes.fromhex("33" * 16)
    bob_teammate_id = bytes.fromhex("44" * 16)
    alice_membership = issue_membership_cert(
        alice_key,
        alice_key,
        alice_private_key,
        TEAM_ID,
        issuer_teammate_id=alice_teammate_id,
        admitted_teammate_id=alice_teammate_id,
    )
    bob_membership = issue_membership_cert(
        bob_key,
        bob_key,
        bob_private_key,
        TEAM_ID,
        issuer_teammate_id=bob_teammate_id,
        admitted_teammate_id=bob_teammate_id,
    )
    bad_announcement = _signed_storage_announcement(
        announcement_id=_uuid7(4),
        teammate_id=alice_teammate_id,
        berth_id=BERTH_ID,
        protocol="s3",
        url="http://wrong-teammate.example",
        location="wrong-teammate-location",
        announced_at="2026-01-01T00:00:00+00:00",
        signer_private_key=bob_private_key,
        signer_key_id=key_id_from_public(bob_key.public_key),
    )

    selection = select_effective_teammate_berth_storage(
        teammate_id=alice_teammate_id,
        berth_id=BERTH_ID,
        announcements=[bad_announcement],
        certs=[alice_membership, bob_membership],
        team_id=TEAM_ID,
        device_public_keys_by_key_id={
            key_id_from_public(alice_key.public_key): alice_key.public_key,
            key_id_from_public(bob_key.public_key): bob_key.public_key,
        },
    )

    # Bob's key is trusted for Bob, not for Alice, so Alice's row is rejected.
    assert selection.status == "missing"
    assert selection.transport is None


def _founder():
    key, private_key = generate_key_pair(ProtectionLevel.DAILY)
    membership = issue_membership_cert(
        key, key, private_key, TEAM_ID,
        issuer_teammate_id=TEAMMATE_ID, admitted_teammate_id=TEAMMATE_ID,
    )
    return key, private_key, membership


def _select(announcements, key, membership):
    return select_effective_teammate_berth_storage(
        teammate_id=TEAMMATE_ID,
        berth_id=BERTH_ID,
        announcements=announcements,
        certs=[membership],
        team_id=TEAM_ID,
        device_public_keys_by_key_id={key_id_from_public(key.public_key): key.public_key},
    )


def _announce(announcement_id, location, key, private_key):
    return _signed_storage_announcement(
        announcement_id=announcement_id,
        teammate_id=TEAMMATE_ID,
        berth_id=BERTH_ID,
        protocol="s3",
        url="http://storage.example",
        location=location,
        announced_at="2026-01-01T00:00:00+00:00",
        signer_private_key=private_key,
        signer_key_id=key_id_from_public(key.public_key),
    )


def test_select_skips_signed_ids_that_are_not_uuid7():
    key, private_key, membership = _founder()
    valid = _announce(_uuid7(1), "valid-location", key, private_key)
    # Sorts above every real UUIDv7, but the publisher could never supersede it.
    unbeatable = _announce(b"\xff" * 16, "stuck-location", key, private_key)

    selection = _select([valid, unbeatable], key, membership)

    assert selection.transport.location == "valid-location"


def test_select_ignores_a_forged_copy_under_the_same_id():
    key, private_key, membership = _founder()
    real = _announce(_uuid7(1), "real-location", key, private_key)
    forged = replace(real, location="forged-location")

    for order in ([forged, real], [real, forged]):
        assert _select(order, key, membership).transport.location == "real-location"


def test_select_breaks_a_same_id_tie_the_same_way_in_any_order():
    key, private_key, membership = _founder()
    first = _announce(_uuid7(1), "first-location", key, private_key)
    second = _announce(_uuid7(1), "second-location", key, private_key)
    expected = max(first, second, key=lambda a: a.signature).location

    for order in ([first, second], [second, first]):
        assert _select(order, key, membership).transport.location == expected


def test_signature_covers_the_read_url():
    _founder_key, private_key = generate_key_pair(ProtectionLevel.DAILY)
    public_key = Ed25519PrivateKey.from_private_bytes(private_key).public_key().public_bytes_raw()
    unsigned = TeammateBerthStorageAnnouncement(
        announcement_id=_uuid7(1),
        teammate_id=TEAMMATE_ID,
        berth_id=BERTH_ID,
        protocol="r2",
        url="https://account.r2.cloudflarestorage.com",
        location="ss-abc123",
        announced_at="2026-01-02T03:04:05+00:00",
        signer_key_id=key_id_from_public(public_key),
        signature=b"",
        read_url="https://pub-real.r2.dev",
    )
    signed = replace(
        unsigned,
        signature=Ed25519PrivateKey.from_private_bytes(private_key).sign(
            canonical_teammate_berth_storage_announcement_bytes(unsigned)
        ),
    )

    assert verify_teammate_berth_storage_announcement_signature(signed, public_key)
    redirected = replace(signed, read_url="https://pub-attacker.r2.dev")
    assert not verify_teammate_berth_storage_announcement_signature(redirected, public_key)
