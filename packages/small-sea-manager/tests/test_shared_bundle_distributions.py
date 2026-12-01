"""Micro tests: two senders build distributions from one published prekey bundle.

Alice publishes a bundle and goes offline. Bob's first device, which Alice
already trusts, and his laptop, linked after Alice left, each build a
sender-key distribution for Alice from that same bundle and go offline. When
Alice returns she should accept both, in either order, with neither sender
coming back. See BranchScoped/prekey-collision-design.md.
"""

import pathlib
import subprocess

import anyio
import pytest

import small_sea_manager.provisioning as provisioning
from small_sea_manager.manager import TeamManager, bootstrap_existing_identity, create_identity_join_request

from test_admission_package import _steward_package


class SharedOneTimePrekey(Exception):
    """Alice refused a distribution because another one already consumed its one-time prekey."""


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


def _two_distributions_for_alice(root):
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

    # Alice returns and learns of the laptop from Bob's first device's Core.
    bob_sync = root / "Participants" / bob / "ProjectX" / "Sync"
    assert _integrate_from(root, alice, bob_sync)["outcome"] == "integrated"
    return alice, first, second


def _receive(root, alice, artifact):
    try:
        return provisioning.receive_sender_key_distribution(root, alice, "ProjectX", artifact["distribution_payload"])
    except ValueError as exn:
        if str(exn) == "Distribution payload consumed an unavailable one-time prekey":
            raise SharedOneTimePrekey(str(exn)) from exn
        raise


@pytest.mark.usefixtures("note_to_self_passthrough")
@pytest.mark.xfail(
    strict=True, raises=SharedOneTimePrekey,
    reason="Every distribution takes the bundle's first one-time prekey, so Alice can accept only one",
)
@pytest.mark.parametrize("known_sender_first", [True, False], ids=["first-device-first", "laptop-first"])
def test_alice_accepts_distributions_from_two_senders_built_from_one_bundle(playground_dir, known_sender_first):
    root = pathlib.Path(playground_dir)
    alice, first, second = _two_distributions_for_alice(root)
    ordered = [first, second] if known_sender_first else [second, first]

    received = [_receive(root, alice, artifact) for artifact in ordered]

    assert [r["sender_device_key_id_hex"] for r in received] == [a["sender_device_key_id_hex"] for a in ordered]
