"""Micro tests: two senders build distributions from one published prekey bundle.

Alice publishes a bundle and goes offline. Bob's first device, which Alice
already trusts, and his laptop, linked after Alice left, each build a
sender-key distribution for Alice from that same bundle and go offline. When
Alice returns she should accept both, in either order, with neither sender
coming back. See BranchScoped/prekey-collision-design.md.
"""

import pathlib
import sqlite3
import subprocess

import anyio
import pytest

import small_sea_manager.provisioning as provisioning
from small_sea_manager.manager import TeamManager, bootstrap_existing_identity, create_identity_join_request

from test_admission_package import _steward_package


def _head(sync):
    return subprocess.run(
        ["git", "-C", str(sync), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


def _integrate_from(reader_root, reader_hex, source_sync):
    """Fetch another installation's Core head and integrate it, as Core sync would."""
    head = _head(source_sync)
    reader_sync = reader_root / "Participants" / reader_hex / "ProjectX" / "Sync"
    subprocess.run(
        ["git", "-C", str(reader_sync), "fetch", "--no-tags", str(source_sync), head],
        capture_output=True, text=True, check=True,
    )
    return provisioning.integrate_core_events(reader_root, reader_hex, "ProjectX", head)


def _bob_links_a_laptop_and_both_distribute(root):
    alice, bob, _acceptance, package = _steward_package(root)
    assert provisioning.import_admission_package(root, bob, "ProjectX", package) is True
    _private, alice_public = provisioning.get_current_team_device_key(root, alice, "ProjectX")
    alice_device = provisioning.key_id_from_public(alice_public)

    # Bob's first device builds its distribution from the bundle Alice
    # published; his Core holds it from the admission package.
    [first] = provisioning.redistribute_sender_key(root, bob, "ProjectX", [alice_device])["artifacts"]

    # Alice is away. Bob links his laptop, whose Core starts from his first
    # device's, Alice's bundle included.
    cloud = root / "bob-cloud"
    cloud.mkdir()
    provisioning.add_cloud_storage(root, bob, protocol="localfolder", url=str(cloud))
    laptop_root = root / "bob-laptop"
    laptop_root.mkdir()
    bob_manager = TeamManager(root, bob)
    request = create_identity_join_request(laptop_root)
    welcome = anyio.run(bob_manager.authorize_identity_join, request["join_request_artifact"], request["auth_string"])
    anyio.run(bootstrap_existing_identity, laptop_root, welcome["welcome_bundle"])
    laptop = TeamManager(laptop_root, bob)
    join = laptop.prepare_linked_device_team_join("ProjectX")
    response = bob_manager.create_linked_device_bootstrap("ProjectX", join["join_request_bundle"])
    laptop.finalize_linked_device_bootstrap("ProjectX", response["bootstrap_bundle"])
    [second] = provisioning.redistribute_sender_key(laptop_root, bob, "ProjectX", [alice_device])["artifacts"]
    assert first["sender_device_key_id_hex"] != second["sender_device_key_id_hex"]
    return alice, bob, first, second


def _two_distributions_for_alice(root):
    alice, bob, first, second = _bob_links_a_laptop_and_both_distribute(root)
    # Alice returns and learns of the laptop from Bob's first device's Core.
    bob_sync = root / "Participants" / bob / "ProjectX" / "Sync"
    assert _integrate_from(root, alice, bob_sync)["outcome"] == "integrated"
    return alice, bob, first, second


def _receive(root, alice, artifact):
    return provisioning.receive_sender_key_distribution(
        root, alice, "ProjectX", artifact["distribution_payload"],
        expected_teammate_id=_sender_teammate_id(root, alice, artifact),
    )


def _peer_sender_keys(root, alice):
    with sqlite3.connect(provisioning.device_local_db_path(root, alice)) as conn:
        return conn.execute("SELECT * FROM peer_sender_key ORDER BY sender_device_key_id, chain_id").fetchall()


@pytest.mark.usefixtures("note_to_self_passthrough")
@pytest.mark.parametrize("known_sender_first", [True, False], ids=["first-device-first", "laptop-first"])
def test_alice_accepts_distributions_from_two_senders_built_from_one_bundle(playground_dir, known_sender_first):
    root = pathlib.Path(playground_dir)
    alice, _bob, first, second = _two_distributions_for_alice(root)
    ordered = [first, second] if known_sender_first else [second, first]

    received = [_receive(root, alice, artifact) for artifact in ordered]

    assert [r["sender_device_key_id_hex"] for r in received] == [a["sender_device_key_id_hex"] for a in ordered]


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_a_replayed_distribution_does_not_rewind_a_chain(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, _bob, first, _second = _two_distributions_for_alice(root)
    _receive(root, alice, first)
    # Stand in for messages Alice has read since: her chain has moved on.
    with sqlite3.connect(provisioning.device_local_db_path(root, alice)) as conn:
        conn.execute(
            "UPDATE peer_sender_key SET iteration = iteration + 5, chain_key = ? WHERE sender_device_key_id = ?",
            (b"\x01" * 32, bytes.fromhex(first["sender_device_key_id_hex"])),
        )
    advanced = _peer_sender_keys(root, alice)

    _receive(root, alice, first)

    assert _peer_sender_keys(root, alice) == advanced


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_a_distribution_from_before_a_rotation_is_accepted_within_the_grace_period(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, _bob, first, second = _two_distributions_for_alice(root)
    provisioning._publish_local_device_prekey_bundle(root, alice, "ProjectX", refresh=True)

    assert _receive(root, alice, first)["sender_device_key_id_hex"] == first["sender_device_key_id_hex"]
    assert _receive(root, alice, second)["sender_device_key_id_hex"] == second["sender_device_key_id_hex"]


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_a_distribution_from_before_a_rotation_is_refused_after_the_grace_period(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, _bob, first, _second = _two_distributions_for_alice(root)
    provisioning._publish_local_device_prekey_bundle(root, alice, "ProjectX", refresh=True)
    db = provisioning.device_local_db_path(root, alice)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE redistribution_retired_signed_prekey SET retired_at = '2000-01-01T00:00:00+00:00'")

    with pytest.raises(ValueError, match="signed prekey this device no longer holds"):
        _receive(root, alice, first)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM redistribution_retired_signed_prekey").fetchone() == (0,)


def _sender_teammate_id(root, alice, artifact):
    for teammate, public_keys in provisioning.get_trusted_device_keys_by_teammate(root, alice, "ProjectX").items():
        if any(provisioning.key_id_from_public(k).hex() == artifact["sender_device_key_id_hex"] for k in public_keys):
            return teammate
    raise AssertionError("sender not found")


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_a_delayed_distribution_from_a_removed_teammate_is_refused(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, _bob, first, _second = _two_distributions_for_alice(root)
    # Removal rotates Alice's signed prekey, but the retired one still decrypts
    # Bob's distribution for the grace period.
    provisioning.remove_teammate(root, alice, "ProjectX", _sender_teammate_id(root, alice, first))

    with pytest.raises(ValueError, match="not a device of the expected current teammate"):
        _receive(root, alice, first)
    held = {row[2].hex() for row in _peer_sender_keys(root, alice)}
    assert first["sender_device_key_id_hex"] not in held


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_a_delayed_distribution_from_a_remaining_teammate_survives_another_removal(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, _bob, first, second = _two_distributions_for_alice(root)
    carol = bytes.fromhex("0" * 31 + "c")
    team_db = root / "Participants" / alice / "ProjectX" / "Sync" / "core.db"
    with sqlite3.connect(team_db) as conn:
        conn.execute("INSERT INTO teammate (id, display_name) VALUES (?, 'Carol')", (carol,))
    provisioning.remove_teammate(root, alice, "ProjectX", carol)

    assert _receive(root, alice, first)["sender_device_key_id_hex"] == first["sender_device_key_id_hex"]
    assert _receive(root, alice, second)["sender_device_key_id_hex"] == second["sender_device_key_id_hex"]


def _expire_retired_prekeys(root, alice):
    provisioning._publish_local_device_prekey_bundle(
        root, alice, "ProjectX", refresh=True, commit_message="Rotate signed prekey"
    )
    with sqlite3.connect(provisioning.device_local_db_path(root, alice)) as conn:
        conn.execute("UPDATE redistribution_retired_signed_prekey SET retired_at = '2000-01-01T00:00:00+00:00'")


def _retired_prekey_count(root, alice):
    with sqlite3.connect(provisioning.device_local_db_path(root, alice)) as conn:
        return conn.execute("SELECT COUNT(*) FROM redistribution_retired_signed_prekey").fetchone()[0]


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_receiving_on_the_current_prekey_deletes_expired_retired_prekeys(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, bob, _first, _second = _two_distributions_for_alice(root)
    _expire_retired_prekeys(root, alice)
    assert _retired_prekey_count(root, alice) == 1
    # Bob learns Alice's new bundle and sends on her current signed prekey.
    alice_sync = root / "Participants" / alice / "ProjectX" / "Sync"
    assert _integrate_from(root, bob, alice_sync)["outcome"] == "integrated"
    _private, alice_public = provisioning.get_current_team_device_key(root, alice, "ProjectX")
    [current] = provisioning.redistribute_sender_key(
        root, bob, "ProjectX", [provisioning.key_id_from_public(alice_public)]
    )["artifacts"]

    _receive(root, alice, current)

    assert _retired_prekey_count(root, alice) == 0


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_runtime_reconciliation_deletes_expired_retired_prekeys(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, _bob, _first, _second = _two_distributions_for_alice(root)
    _expire_retired_prekeys(root, alice)

    provisioning.reconcile_runtime_state(root, alice, "ProjectX")

    assert _retired_prekey_count(root, alice) == 0
