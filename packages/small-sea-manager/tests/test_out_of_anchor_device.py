"""Micro tests: a device outside the adopted anchor's team gets no sender key.

Mallory mints a self-issued genesis membership for Alice's team ID and signs a
prekey bundle with that device key. Both are well formed, and the plain
certificate-history resolver trusts them, because it starts trust at any
self-issued genesis. Bob adopted Alice's genesis key as his anchor, so his
anchored view never reaches Mallory's device: he sends it no sender key, and
his Core integration stores no bundle for it.
"""

import os
import pathlib
import sqlite3
import subprocess
from datetime import datetime, timezone

import pytest

import small_sea_manager.provisioning as provisioning
from wrasse_trust.identity import trusted_device_keys_by_teammate

from test_admission_package import _steward_package
from test_shared_bundle_distributions import _integrate_from


def _core_db(root, participant):
    return root / "Participants" / participant / "ProjectX" / "Sync" / "core.db"


def _mallory_device(team_id):
    device_key, device_private_key = provisioning.generate_key_pair(provisioning.ProtectionLevel.DAILY)
    mallory = os.urandom(16)
    cert = provisioning.issue_membership_cert(
        subject_key=device_key,
        issuer_key=device_key,
        issuer_private_key=device_private_key,
        team_id=team_id,
        issuer_teammate_id=mallory,
        admitted_teammate_id=mallory,
    )
    device_key_id = provisioning.key_id_from_public(device_key.public_key)
    identity = provisioning.generate_identity_key_pair()
    signed_prekey, _signed_prekey_private_key = provisioning.generate_signed_prekey(
        identity.signing_private_key
    )
    now = datetime.now(timezone.utc).isoformat()
    signed_bundle = provisioning._signed_device_prekey_bundle(
        team_id=team_id,
        device_key_id=device_key_id,
        prekey_bundle=provisioning.build_prekey_bundle(
            participant_id=device_key_id,
            identity=identity,
            signed_prekey=signed_prekey,
            one_time_prekeys=[],
        ),
        private_key=device_private_key,
        published_at=now,
        generation=1,
    )
    return {"teammate_id": mallory, "public_key": device_key.public_key,
            "device_key_id": device_key_id, "cert": cert, "signed_bundle": signed_bundle, "now": now}


def _plant(core_db, mallory, *, with_bundle):
    """Write Mallory's membership, and optionally her bundle, as if they had reached this Core."""
    cert = mallory["cert"]
    with sqlite3.connect(core_db) as conn:
        conn.execute("INSERT INTO teammate (id) VALUES (?)", (mallory["teammate_id"],))
        conn.execute(
            "INSERT INTO team_device (device_key_id, teammate_id, public_key, created_at) VALUES (?, ?, ?, ?)",
            (mallory["device_key_id"], mallory["teammate_id"], mallory["public_key"], mallory["now"]),
        )
        conn.execute(
            "INSERT INTO key_certificate (cert_id, cert_type, subject_key_id, subject_public_key, "
            "issuer_key_id, issuer_teammate_id, issued_at, claims, signature) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (cert.cert_id, cert.cert_type, cert.subject_key_id, cert.subject_public_key, cert.issuer_key_id,
             mallory["teammate_id"], cert.issued_at_iso, provisioning.json.dumps(cert.claims, sort_keys=True),
             cert.signature),
        )
        if with_bundle:
            conn.execute(
                "INSERT INTO device_prekey_bundle (device_key_id, prekey_bundle_json, published_at) VALUES (?, ?, ?)",
                (mallory["device_key_id"], provisioning.json.dumps(mallory["signed_bundle"], sort_keys=True),
                 mallory["now"]),
            )


def _unanchored_trusts(core_db, team_id, mallory):
    engine = provisioning._sqlite_engine(core_db)
    try:
        with engine.begin() as conn:
            trusted = trusted_device_keys_by_teammate(provisioning._load_team_certificates(conn, team_id), team_id)
    finally:
        engine.dispose()
    return mallory["public_key"] in trusted.get(mallory["teammate_id"], set())


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_bob_sends_no_sender_key_to_a_device_outside_his_anchor(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, bob, _acceptance, package = _steward_package(root)
    assert provisioning.import_admission_package(root, bob, "ProjectX", package) is True
    team_id = provisioning._team_row(root, bob, "ProjectX")[0]
    mallory = _mallory_device(team_id)
    _plant(_core_db(root, bob), mallory, with_bundle=True)
    # The scenario is live: the certificate-history resolver trusts Mallory.
    assert _unanchored_trusts(_core_db(root, bob), team_id, mallory)

    result = provisioning.redistribute_sender_key(root, bob, "ProjectX")

    targets = {artifact["target_device_key_id_hex"] for artifact in result["artifacts"]}
    assert mallory["device_key_id"].hex() not in targets
    assert mallory["teammate_id"] not in provisioning.get_current_recipient_device_keys_by_teammate(
        root, bob, "ProjectX"
    )
    _private, alice_public = provisioning.get_current_team_device_key(root, alice, "ProjectX")
    assert provisioning.key_id_from_public(alice_public).hex() in targets


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_core_integration_stores_no_bundle_for_a_device_outside_the_anchor(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, bob, _acceptance, package = _steward_package(root)
    assert provisioning.import_admission_package(root, bob, "ProjectX", package) is True
    team_id = provisioning._team_row(root, alice, "ProjectX")[0]
    mallory = _mallory_device(team_id)
    # Bob already holds Mallory's membership; Alice's next Core commit carries her bundle.
    _plant(_core_db(root, bob), mallory, with_bundle=False)
    assert _unanchored_trusts(_core_db(root, bob), team_id, mallory)
    _plant(_core_db(root, alice), mallory, with_bundle=True)
    alice_sync = _core_db(root, alice).parent
    subprocess.run(["git", "-C", str(alice_sync), "commit", "-qam", "Carry Mallory's bundle"], check=True)

    _integrate_from(root, bob, alice_sync)

    with sqlite3.connect(_core_db(root, bob)) as conn:
        stored = conn.execute(
            "SELECT 1 FROM device_prekey_bundle WHERE device_key_id = ?", (mallory["device_key_id"],)
        ).fetchone()
    assert stored is None
