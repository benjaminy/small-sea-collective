"""Micro tests: a distribution introduces a device its recipient has not yet learned of.

Alice trusts Bob's first device and goes offline. Bob links a laptop, and the
laptop sends Alice its sender key. Alice has not read Bob's Core, so she does
not know the laptop. The distribution carries the laptop's Constitution
events, including the one Bob's first device signed to link it; Alice's
Manager checks them as Core integration would. See
BranchScoped/device-introduction-design.md.
"""

import pathlib
import subprocess

import pytest

import small_sea_manager.provisioning as provisioning

from test_shared_bundle_distributions import (
    _bob_links_a_laptop_and_both_distribute,
    _peer_sender_keys,
    _sender_teammate_id,
)


def _alice_core_head(root, alice):
    sync = root / "Participants" / alice / "ProjectX" / "Sync"
    return subprocess.run(
        ["git", "-C", str(sync), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


def _current_device_ids(root, alice):
    return {
        provisioning.key_id_from_public(public_key).hex()
        for public_keys in provisioning.get_current_recipient_device_keys_by_teammate(
            root, alice, "ProjectX"
        ).values()
        for public_key in public_keys
    }


def _introduce(root, alice, artifact):
    return provisioning.receive_sender_key_distribution(
        root, alice, "ProjectX", artifact["distribution_payload"], accept_introduction=True,
    )


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_a_distribution_introduces_a_laptop_alice_has_not_learned_of(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, _bob, _first, laptop = _bob_links_a_laptop_and_both_distribute(root)
    laptop_id = laptop["sender_device_key_id_hex"]
    assert laptop_id not in _current_device_ids(root, alice)
    head_before = _alice_core_head(root, alice)

    received = _introduce(root, alice, laptop)

    assert received["sender_device_key_id_hex"] == laptop_id
    assert laptop_id in _current_device_ids(root, alice)
    assert laptop_id in {row[2].hex() for row in _peer_sender_keys(root, alice)}
    assert _alice_core_head(root, alice) != head_before


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_without_accept_introduction_an_unknown_laptop_is_refused(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, _bob, _first, laptop = _bob_links_a_laptop_and_both_distribute(root)
    head_before = _alice_core_head(root, alice)

    with pytest.raises(ValueError, match="not a current team member"):
        provisioning.receive_sender_key_distribution(
            root, alice, "ProjectX", laptop["distribution_payload"]
        )

    assert laptop["sender_device_key_id_hex"] not in _current_device_ids(root, alice)
    assert _alice_core_head(root, alice) == head_before


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_an_introduction_does_not_undo_a_removal(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, _bob, first, laptop = _bob_links_a_laptop_and_both_distribute(root)
    bob_teammate = _sender_teammate_id(root, alice, first)
    provisioning.remove_teammate(root, alice, "ProjectX", bob_teammate)
    head_before = _alice_core_head(root, alice)

    with pytest.raises(ValueError, match="not a current team member"):
        _introduce(root, alice, laptop)

    assert laptop["sender_device_key_id_hex"] not in {row[2].hex() for row in _peer_sender_keys(root, alice)}
    assert laptop["sender_device_key_id_hex"] not in _current_device_ids(root, alice)
    statuses = {m["id"]: m["status"] for m in provisioning.list_teammates(root, alice, "ProjectX", include_removed=True)}
    assert statuses[bob_teammate.hex()] == "removed"
    assert _alice_core_head(root, alice) == head_before
