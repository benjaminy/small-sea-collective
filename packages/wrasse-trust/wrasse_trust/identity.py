# Wrasse Trust — Certificates and the CA-style key hierarchy
#
# A certificate is a signed statement: "I (signer) vouch that this public key
# belongs to this participant." All certs are published publicly to cloud
# storage so any party can trace a trust chain.
#
# The hierarchy means: BURIED signs GUARDED, GUARDED signs DAILY. A signing
# ceremony with a teammate typically targets the GUARDED key; trust flows down
# to DAILY keys automatically through the local hierarchy.
#
# Canonical cert bytes for signing:
#   JSON with sorted keys over the cert fields (excluding signature).
#   This is simple, deterministic, and debuggable.

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from .keys import ParticipantKey, teammate_id_for


class CertType(StrEnum):
    SELF_BINDING = "self_binding"
    DEVICE_BINDING = "device_binding"
    DEVICE_LINK = "device_link"
    CROSS_CERTIFICATION = "cross_certification"
    MEMBERSHIP = "membership"
    SUCCESSION = "succession"
    IDENTITY_LINK = "identity_link"
    ATTESTATION = "attestation"
    AMBIENT_PROXIMITY = "ambient_proximity"
    REVOCATION = "revocation"


SUPPORTED_CERT_TYPES = frozenset(
    {
        CertType.SELF_BINDING,
        CertType.CROSS_CERTIFICATION,
        CertType.MEMBERSHIP,
        CertType.DEVICE_LINK,
    }
)


def parse_cert_type(value: CertType | str) -> CertType:
    """Parse one canonical certificate type string into a CertType enum."""
    if isinstance(value, CertType):
        return value
    return CertType(value)


@dataclass
class KeyCertificate:
    """A signed vouching statement from one key to another."""

    cert_id: bytes
    cert_type: CertType
    team_id: bytes | None
    subject_key_id: bytes
    subject_public_key: bytes
    issuer_key_id: bytes
    issuer_participant_id: bytes
    issued_at_iso: str
    claims: dict
    signature: bytes

    def __post_init__(self):
        self.cert_type = parse_cert_type(self.cert_type)


@dataclass
class RevocationCertificate:
    """A signed statement that a key should no longer be trusted."""

    cert_id: bytes
    revoked_key_id: bytes
    issuer_key_id: bytes
    issuer_participant_id: bytes
    issued_at_iso: str
    reason: str
    signature: bytes


def _canonical_cert_bytes(
    cert_type: CertType,
    team_id: bytes | None,
    subject_key_id: bytes,
    subject_public_key: bytes,
    issuer_key_id: bytes,
    issuer_participant_id: bytes,
    issued_at_iso: str,
    claims: dict,
) -> bytes:
    """Produce the deterministic byte string that is signed for a cert."""
    obj = {
        "cert_type": cert_type.value,
        "team_id": team_id.hex() if team_id is not None else None,
        "subject_key_id": subject_key_id.hex(),
        "subject_public_key": subject_public_key.hex(),
        "issuer_key_id": issuer_key_id.hex(),
        "issuer_participant_id": issuer_participant_id.hex(),
        "issued_at_iso": issued_at_iso,
        "claims": claims,
    }
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _canonical_revocation_bytes(
    cert_id: bytes,
    revoked_key_id: bytes,
    issuer_key_id: bytes,
    issuer_participant_id: bytes,
    issued_at_iso: str,
    reason: str,
) -> bytes:
    """Produce the deterministic byte string that is signed for a revocation."""
    obj = {
        "cert_id": cert_id.hex(),
        "revoked_key_id": revoked_key_id.hex(),
        "issuer_key_id": issuer_key_id.hex(),
        "issuer_participant_id": issuer_participant_id.hex(),
        "issued_at_iso": issued_at_iso,
        "reason": reason,
    }
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def issue_cert(
    subject_key: ParticipantKey,
    issuer_key: ParticipantKey,
    issuer_private_key: bytes,
    issuer_participant_id: bytes,
    cert_type: CertType,
    team_id: bytes | None = None,
    claims: dict | None = None,
) -> KeyCertificate:
    """Sign subject_key with issuer_key, returning a certificate."""
    if cert_type not in SUPPORTED_CERT_TYPES:
        raise ValueError(f"Unsupported cert type for issuance: {cert_type.value}")

    now = datetime.now(timezone.utc).isoformat()
    claims = claims or {}

    canonical = _canonical_cert_bytes(
        cert_type, team_id, subject_key.key_id, subject_key.public_key,
        issuer_key.key_id, issuer_participant_id, now, claims,
    )
    cert_id = hashlib.sha256(canonical).digest()[:16]

    private_key = Ed25519PrivateKey.from_private_bytes(issuer_private_key)
    signature = private_key.sign(canonical)

    return KeyCertificate(
        cert_id=cert_id,
        cert_type=cert_type,
        team_id=team_id,
        subject_key_id=subject_key.key_id,
        subject_public_key=subject_key.public_key,
        issuer_key_id=issuer_key.key_id,
        issuer_participant_id=issuer_participant_id,
        issued_at_iso=now,
        claims=claims,
        signature=signature,
    )


def verify_cert(cert: KeyCertificate, issuer_public_key: bytes) -> bool:
    """Verify the signature on a certificate. Returns True if valid."""
    if not isinstance(cert.cert_type, CertType):
        return False
    if cert.cert_type not in SUPPORTED_CERT_TYPES:
        return False

    canonical = _canonical_cert_bytes(
        cert.cert_type, cert.team_id, cert.subject_key_id, cert.subject_public_key,
        cert.issuer_key_id, cert.issuer_participant_id,
        cert.issued_at_iso, cert.claims,
    )
    expected_cert_id = hashlib.sha256(canonical).digest()[:16]
    if expected_cert_id != cert.cert_id:
        return False
    public_key = Ed25519PublicKey.from_public_bytes(issuer_public_key)
    try:
        public_key.verify(cert.signature, canonical)
        return True
    except InvalidSignature:
        return False


def issue_device_binding_cert(
    subject_key: ParticipantKey,
    issuer_key: ParticipantKey,
    issuer_private_key: bytes,
    team_id: bytes,
    teammate_id: bytes,
) -> KeyCertificate:
    """Issue a team-scoped device-binding cert for one teammate's device key."""
    return issue_cert(
        subject_key,
        issuer_key,
        issuer_private_key,
        issuer_participant_id=teammate_id,
        cert_type=CertType.DEVICE_BINDING,
        team_id=team_id,
        claims={"teammate_id": teammate_id.hex()},
    )


def issue_membership_cert(
    subject_key: ParticipantKey,
    issuer_key: ParticipantKey,
    issuer_private_key: bytes,
    team_id: bytes,
    issuer_teammate_id: bytes,
) -> KeyCertificate:
    """Issue a team-scoped membership cert for one teammate's initial device key.

    The key determines the teammate's ID, so the issuer has no say in it.
    """
    return issue_cert(
        subject_key,
        issuer_key,
        issuer_private_key,
        issuer_participant_id=issuer_teammate_id,
        cert_type=CertType.MEMBERSHIP,
        team_id=team_id,
        claims={"teammate_id": teammate_id_for(subject_key.public_key).hex()},
    )


def _device_link_statement(team_id: bytes, teammate_id: bytes) -> bytes:
    return b"small-sea/i-am-this-teammates-device/1\0" + json.dumps(
        {"team_id": team_id.hex(), "teammate_id": teammate_id.hex()},
        sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")


def sign_device_link(device_private_key: bytes, team_id: bytes, teammate_id: bytes) -> bytes:
    """Sign, as a device that is being linked, that it belongs to this teammate."""
    return Ed25519PrivateKey.from_private_bytes(device_private_key).sign(
        _device_link_statement(team_id, teammate_id))


def _device_signed_link(cert: KeyCertificate) -> bool:
    """Did the device that this link is about sign it too?"""
    try:
        Ed25519PublicKey.from_public_bytes(cert.subject_public_key).verify(
            bytes.fromhex(cert.claims["device_signature"]),
            _device_link_statement(cert.team_id, bytes.fromhex(cert.claims["teammate_id"])),
        )
    except (InvalidSignature, KeyError, TypeError, ValueError):
        return False
    return True


def keys_linked_by_their_devices(certs: list[KeyCertificate], team_id: bytes) -> set[bytes]:
    """The keys whose own devices say that they belong to a teammate who already had another.

    A membership certificate makes its key the first device of a new teammate.
    For one of these keys that contradicts what the device itself signed, so
    readers ignore it. Otherwise Carol could certify Alice's laptop as a new
    teammate, and its uploads would seem to have two owners.
    """
    return {
        cert.subject_public_key for cert in certs
        if cert.cert_type == CertType.DEVICE_LINK and cert.team_id == team_id
        and cert.claims.get("teammate_id") != teammate_id_for(cert.subject_public_key).hex()
        and _device_signed_link(cert)
    }


def issue_device_link_cert(
    subject_key: ParticipantKey,
    issuer_key: ParticipantKey,
    issuer_private_key: bytes,
    team_id: bytes,
    teammate_id: bytes,
    device_signature: bytes,
) -> KeyCertificate:
    """Issue a team-scoped device-link cert for an additional teammate device.

    The device supplies `device_signature`, from `sign_device_link`.
    """
    return issue_cert(
        subject_key,
        issuer_key,
        issuer_private_key,
        issuer_participant_id=teammate_id,
        cert_type=CertType.DEVICE_LINK,
        team_id=team_id,
        claims={"teammate_id": teammate_id.hex(), "device_signature": device_signature.hex()},
    )


def verify_device_binding_cert(
    cert: KeyCertificate,
    issuer_public_key: bytes,
    team_id: bytes,
    teammate_id: bytes,
    subject_public_key: bytes,
) -> bool:
    """Verify a device-binding cert against explicit team/teammate constraints."""
    if cert.cert_type != CertType.DEVICE_BINDING:
        return False
    if cert.team_id != team_id:
        return False
    if cert.subject_public_key != subject_public_key:
        return False
    if cert.issuer_participant_id != teammate_id:
        return False
    if cert.claims.get("teammate_id") != teammate_id.hex():
        return False
    return verify_cert(cert, issuer_public_key)


def verify_device_link_cert(
    cert: KeyCertificate,
    issuer_public_key: bytes,
    team_id: bytes,
    teammate_id: bytes,
    subject_public_key: bytes,
) -> bool:
    """Verify a device-link cert against explicit team/teammate/device constraints.

    The linked device must have signed it too. Otherwise Carol could claim
    Alice's computer as her own.
    """
    if cert.cert_type != CertType.DEVICE_LINK:
        return False
    if cert.team_id != team_id:
        return False
    if cert.subject_public_key != subject_public_key:
        return False
    if cert.issuer_participant_id != teammate_id:
        return False
    if cert.claims.get("teammate_id") != teammate_id.hex():
        return False
    return _device_signed_link(cert) and verify_cert(cert, issuer_public_key)


def verify_membership_cert(
    cert: KeyCertificate,
    issuer_public_key: bytes,
    team_id: bytes,
    issuer_teammate_id: bytes,
    subject_public_key: bytes,
) -> bool:
    """Verify a membership cert against explicit team/issuer/device constraints.

    It must name the teammate ID that its key gives. Otherwise Carol could
    certify a key of hers as Alice's.
    """
    if cert.cert_type != CertType.MEMBERSHIP:
        return False
    if cert.team_id != team_id:
        return False
    if cert.subject_public_key != subject_public_key:
        return False
    if cert.issuer_participant_id != issuer_teammate_id:
        return False
    if cert.claims.get("teammate_id") != teammate_id_for(subject_public_key).hex():
        return False
    return verify_cert(cert, issuer_public_key)


def trusted_device_keys_by_teammate(
    certs: list[KeyCertificate],
    team_id: bytes,
) -> dict[bytes, set[bytes]]:
    """Resolve each teammate's trusted device keys from team cert history.

    Trust starts from self-issued genesis memberships and expands through:
    - memberships signed by already-trusted devices of some teammate
    - device_link certs signed by an already-trusted device of the same teammate,
      and by the new device
    """
    trusted: dict[bytes, set[bytes]] = {}
    linked = keys_linked_by_their_devices(certs, team_id)
    memberships = [cert for cert in certs
                   if cert.cert_type == CertType.MEMBERSHIP and cert.subject_public_key not in linked]
    device_links = [cert for cert in certs if cert.cert_type == CertType.DEVICE_LINK]

    changed = True
    while changed:
        changed = False

        for cert in memberships:
            if cert.team_id != team_id:
                continue
            teammate_id_hex = cert.claims.get("teammate_id")
            if not isinstance(teammate_id_hex, str):
                continue
            try:
                admitted_teammate_id = bytes.fromhex(teammate_id_hex)
            except ValueError:
                continue

            # Team genesis membership is self-issued; later memberships are
            # authorized by an already-trusted device of some teammate.
            if cert.issuer_participant_id == admitted_teammate_id:
                issuer_keys = [cert.subject_public_key]
            else:
                issuer_keys = sorted(trusted.get(cert.issuer_participant_id, set()))

            if not issuer_keys:
                continue

            for issuer_public_key in issuer_keys:
                if not verify_membership_cert(
                    cert,
                    issuer_public_key=issuer_public_key,
                    team_id=team_id,
                    issuer_teammate_id=cert.issuer_participant_id,
                    subject_public_key=cert.subject_public_key,
                ):
                    continue
                teammate_keys = trusted.setdefault(admitted_teammate_id, set())
                if cert.subject_public_key not in teammate_keys:
                    teammate_keys.add(cert.subject_public_key)
                    changed = True
                break

        for cert in device_links:
            if cert.team_id != team_id:
                continue
            teammate_id_hex = cert.claims.get("teammate_id")
            if not isinstance(teammate_id_hex, str):
                continue
            try:
                teammate_id = bytes.fromhex(teammate_id_hex)
            except ValueError:
                continue
            issuer_keys = sorted(trusted.get(teammate_id, set()))
            if not issuer_keys:
                continue
            for issuer_public_key in issuer_keys:
                if not verify_device_link_cert(
                    cert,
                    issuer_public_key=issuer_public_key,
                    team_id=team_id,
                    teammate_id=teammate_id,
                    subject_public_key=cert.subject_public_key,
                ):
                    continue
                teammate_keys = trusted.setdefault(teammate_id, set())
                if cert.subject_public_key not in teammate_keys:
                    teammate_keys.add(cert.subject_public_key)
                    changed = True
                break

    return trusted


def trusted_device_keys_for_teammate(
    certs: list[KeyCertificate],
    team_id: bytes,
    teammate_id: bytes,
) -> set[bytes]:
    """Resolve one teammate's trusted device keys from team cert history."""
    return trusted_device_keys_by_teammate(certs, team_id).get(teammate_id, set())


def issue_revocation(
    revoked_key: ParticipantKey,
    issuer_key: ParticipantKey,
    issuer_private_key: bytes,
    issuer_participant_id: bytes,
    reason: str,
) -> RevocationCertificate:
    """Issue a revocation certificate for a key."""
    cert_id = os.urandom(16)
    now = datetime.now(timezone.utc).isoformat()

    canonical = _canonical_revocation_bytes(
        cert_id, revoked_key.key_id, issuer_key.key_id,
        issuer_participant_id, now, reason,
    )

    private_key = Ed25519PrivateKey.from_private_bytes(issuer_private_key)
    signature = private_key.sign(canonical)

    return RevocationCertificate(
        cert_id=cert_id,
        revoked_key_id=revoked_key.key_id,
        issuer_key_id=issuer_key.key_id,
        issuer_participant_id=issuer_participant_id,
        issued_at_iso=now,
        reason=reason,
        signature=signature,
    )


def verify_revocation(rev: RevocationCertificate, issuer_public_key: bytes) -> bool:
    """Verify the signature on a revocation certificate."""
    canonical = _canonical_revocation_bytes(
        rev.cert_id, rev.revoked_key_id, rev.issuer_key_id,
        rev.issuer_participant_id, rev.issued_at_iso, rev.reason,
    )
    public_key = Ed25519PublicKey.from_public_bytes(issuer_public_key)
    try:
        public_key.verify(rev.signature, canonical)
        return True
    except InvalidSignature:
        return False


def build_hierarchy_certs(
    buried_key: ParticipantKey,
    buried_private_key: bytes,
    guarded_key: ParticipantKey,
    daily_key: ParticipantKey,
    guarded_private_key: bytes,
    participant_id: bytes,
) -> tuple[KeyCertificate, KeyCertificate]:
    """Issue the two intra-participant certs that establish the local hierarchy.

    Returns (buried_signs_guarded, guarded_signs_daily).
    When a DAILY key is rotated, only the second cert needs to be reissued.
    """
    buried_signs_guarded = issue_cert(
        guarded_key, buried_key, buried_private_key, participant_id,
        cert_type=CertType.SELF_BINDING,
        claims={"type": "hierarchy", "relationship": "buried_signs_guarded"},
    )
    guarded_signs_daily = issue_cert(
        daily_key, guarded_key, guarded_private_key, participant_id,
        cert_type=CertType.SELF_BINDING,
        claims={"type": "hierarchy", "relationship": "guarded_signs_daily"},
    )
    return buried_signs_guarded, guarded_signs_daily
