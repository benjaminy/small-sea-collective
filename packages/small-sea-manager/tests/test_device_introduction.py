"""Micro tests: a distribution introduces a device its recipient has not yet learned of.

Alice trusts Bob's first device and goes offline. Bob links a laptop, and the
laptop sends Alice its sender key. Alice has not read Bob's Core, so she does
not know the laptop. The distribution carries the laptop's Constitution
events, including the one Bob's first device signed to link it; Alice's
Manager checks them as Core integration would, then requires her anchored
authority view to name Bob, and only Bob, as the laptop's owner. See
Documentation/device-introduction.md.
"""

import contextlib
import pathlib
import subprocess

import anyio
import pytest

import small_sea_manager.provisioning as provisioning
from small_sea_manager.manager import PeerSenderKeyUnavailableError, TeamManager

from test_shared_bundle_distributions import (
    _bob_links_a_laptop_and_both_distribute,
    _peer_sender_keys,
    _sender_teammate_id,
)


def _git(root, alice, *args):
    sync = root / "Participants" / alice / "ProjectX" / "Sync"
    return subprocess.run(
        ["git", "-C", str(sync), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def _alice_core_head(root, alice):
    return _git(root, alice, "rev-parse", "HEAD")


def _current_device_ids(root, alice):
    return {
        provisioning.key_id_from_public(public_key).hex()
        for public_keys in provisioning.get_current_recipient_device_keys_by_teammate(
            root, alice, "ProjectX"
        ).values()
        for public_key in public_keys
    }


def _held_chains(root, alice):
    return {row[2].hex() for row in _peer_sender_keys(root, alice)}


def _introduce(root, alice, artifact, teammate):
    return provisioning.receive_sender_key_distribution(
        root, alice, "ProjectX", artifact["distribution_payload"],
        expected_teammate_id=teammate, accept_introduction=True,
    )


def _scenario(root):
    alice, _bob, first, laptop = _bob_links_a_laptop_and_both_distribute(root)
    return alice, _sender_teammate_id(root, alice, first), laptop


def _assert_nothing_stored(root, alice, laptop, head_before):
    assert laptop["sender_device_key_id_hex"] not in _held_chains(root, alice)
    assert laptop["sender_device_key_id_hex"] not in _current_device_ids(root, alice)
    assert _alice_core_head(root, alice) == head_before
    assert _git(root, alice, "status", "--porcelain", "core.db") == ""


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_a_distribution_introduces_a_laptop_alice_has_not_learned_of(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, bob, laptop = _scenario(root)
    laptop_id = laptop["sender_device_key_id_hex"]
    assert laptop_id not in _current_device_ids(root, alice)
    head_before = _alice_core_head(root, alice)

    received = _introduce(root, alice, laptop, bob)

    assert received["sender_device_key_id_hex"] == laptop_id
    assert laptop_id in _current_device_ids(root, alice)
    assert laptop_id in _held_chains(root, alice)
    assert _alice_core_head(root, alice) != head_before


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_without_accept_introduction_an_unknown_laptop_is_refused(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, bob, laptop = _scenario(root)
    head_before = _alice_core_head(root, alice)

    with pytest.raises(ValueError, match="not a device of the expected current teammate"):
        provisioning.receive_sender_key_distribution(
            root, alice, "ProjectX", laptop["distribution_payload"], expected_teammate_id=bob,
        )

    _assert_nothing_stored(root, alice, laptop, head_before)


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_an_introduction_does_not_undo_a_removal(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, bob, laptop = _scenario(root)
    provisioning.remove_teammate(root, alice, "ProjectX", bob)
    head_before = _alice_core_head(root, alice)

    with pytest.raises(ValueError, match="not a device of the expected current teammate"):
        _introduce(root, alice, laptop, bob)

    _assert_nothing_stored(root, alice, laptop, head_before)
    statuses = {m["id"]: m["status"] for m in provisioning.list_teammates(root, alice, "ProjectX", include_removed=True)}
    assert statuses[bob.hex()] == "removed"


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_an_introduction_for_a_different_teammate_is_refused(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, _bob, laptop = _scenario(root)
    alice_teammate = provisioning._team_row(root, alice, "ProjectX")[1]
    head_before = _alice_core_head(root, alice)

    # The laptop is genuinely Bob's, but Alice is reading her own Core.
    with pytest.raises(ValueError, match="not a device of the expected current teammate"):
        _introduce(root, alice, laptop, alice_teammate)

    _assert_nothing_stored(root, alice, laptop, head_before)


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_an_introduction_without_an_adopted_anchor_is_refused(playground_dir, monkeypatch):
    root = pathlib.Path(playground_dir)
    alice, bob, laptop = _scenario(root)
    head_before = _alice_core_head(root, alice)
    monkeypatch.setattr(provisioning, "get_authority_anchor", lambda *args: None)

    with pytest.raises(ValueError, match="not a device of the expected current teammate"):
        _introduce(root, alice, laptop, bob)

    _assert_nothing_stored(root, alice, laptop, head_before)


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_a_retry_records_an_introduction_that_git_failed_to_commit(playground_dir, monkeypatch):
    root = pathlib.Path(playground_dir)
    alice, bob, laptop = _scenario(root)
    head_before = _alice_core_head(root, alice)
    signed_repo = provisioning.core_signed_repo

    class FailingCommit:
        def __init__(self, repo):
            self._repo = repo

        def __getattr__(self, name):
            return getattr(self._repo, name)

        def commit(self, message):
            raise RuntimeError("git failed")

    with monkeypatch.context() as patch:
        patch.setattr(provisioning, "core_signed_repo", lambda *args: FailingCommit(signed_repo(*args)))
        with pytest.raises(RuntimeError, match="git failed"):
            _introduce(root, alice, laptop, bob)
    # The events are in core.db, so the laptop is now known, but Git lacks them.
    assert _git(root, alice, "status", "--porcelain", "core.db") != ""

    _introduce(root, alice, laptop, bob)

    assert _alice_core_head(root, alice) != head_before
    assert _git(root, alice, "status", "--porcelain", "core.db") == ""
    assert laptop["sender_device_key_id_hex"] in _held_chains(root, alice)


class _FakeHubSession:
    def __init__(self, payload):
        self.payload = payload
        self.requests = []

    async def peer_sender_key_distribution(self, teammate_id_hex, sender_device_key_id_hex):
        self.requests.append((teammate_id_hex, sender_device_key_id_hex))
        return self.payload


def _manager_with_hub(root, alice, monkeypatch, payload):
    manager = TeamManager(root, alice)
    hub = _FakeHubSession(payload)

    @contextlib.asynccontextmanager
    async def hub_http():
        yield None

    async def hub_session(_http, _team):
        return hub

    monkeypatch.setattr(manager, "_hub_http", hub_http)
    monkeypatch.setattr(manager, "_hub_session", hub_session)
    return manager, hub


def _hint(device_hex, chain_hex):
    return PeerSenderKeyUnavailableError("latest-link.yaml: missing sender key", device_hex, chain_hex)


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_a_hinted_distribution_is_received_with_its_introduction(playground_dir, monkeypatch):
    root = pathlib.Path(playground_dir)
    alice, bob, laptop = _scenario(root)
    manager, hub = _manager_with_hub(root, alice, monkeypatch, laptop["distribution_payload"])
    hint = _hint(laptop["sender_device_key_id_hex"], laptop["sender_chain_id_hex"])

    assert anyio.run(manager._receive_hinted_distribution, "ProjectX", bob.hex(), hint) is True

    assert hub.requests == [(bob.hex(), laptop["sender_device_key_id_hex"])]
    assert laptop["sender_device_key_id_hex"] in _held_chains(root, alice)
    assert provisioning._receipt_exists(
        root, alice,
        team_id=provisioning._team_row(root, alice, "ProjectX")[0],
        sender_device_key_id=bytes.fromhex(laptop["sender_device_key_id_hex"]),
        sender_chain_id=bytes.fromhex(laptop["sender_chain_id_hex"]),
        target_device_key_id=bytes.fromhex(laptop["target_device_key_id_hex"]),
    )


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_a_distribution_for_another_chain_leaves_the_fetch_pending(playground_dir, monkeypatch):
    root = pathlib.Path(playground_dir)
    alice, bob, laptop = _scenario(root)
    head_before = _alice_core_head(root, alice)
    manager, _hub = _manager_with_hub(root, alice, monkeypatch, laptop["distribution_payload"])
    # The failed bytes need an older chain than the one now stored at the path.
    hint = _hint(laptop["sender_device_key_id_hex"], "00" * 32)

    assert anyio.run(manager._receive_hinted_distribution, "ProjectX", bob.hex(), hint) is False

    _assert_nothing_stored(root, alice, laptop, head_before)


@pytest.mark.usefixtures("note_to_self_passthrough")
def test_a_failed_read_without_a_hint_fetches_nothing(playground_dir, monkeypatch):
    root = pathlib.Path(playground_dir)
    alice, bob, laptop = _scenario(root)
    manager, hub = _manager_with_hub(root, alice, monkeypatch, laptop["distribution_payload"])

    assert anyio.run(manager._receive_hinted_distribution, "ProjectX", bob.hex(), _hint(None, None)) is False
    assert hub.requests == []


_MALFORMED = {
    "message keys in a list": lambda c: {**c, "message_keys": []},
    "a short message key": lambda c: {**c, "message_keys": {"0": "ab"}},
    "a key at the distribution's own iteration": lambda c: {
        **c, "message_keys": {str(c["distribution"]["iteration"]): "00" * 32}},
    "a negative iteration": lambda c: {**c, "message_keys": {"-1": "00" * 32}},
    "events that are not a list": lambda c: {**c, "constitution_events": "events"},
    "a negative distribution iteration": lambda c: _distribution(c, iteration=-1),
    "a distribution iteration too large to store": lambda c: _distribution(c, iteration=2**63),
    "a fractional distribution iteration": lambda c: _distribution(c, iteration=1.5),
    "a one-byte signing public key": lambda c: _distribution(c, signing_public_key="ab"),
    "an empty chain key": lambda c: _distribution(c, chain_key=""),
}


def _distribution(contents, **fields):
    return {**contents, "distribution": {**contents["distribution"], **fields}}


@pytest.mark.usefixtures("note_to_self_passthrough")
@pytest.mark.parametrize("change", _MALFORMED.values(), ids=_MALFORMED.keys())
def test_a_signed_introduction_with_malformed_contents_is_refused_before_core_changes(
        playground_dir, monkeypatch, change):
    root = pathlib.Path(playground_dir)
    alice, bob_hex, first, _laptop = _bob_links_a_laptop_and_both_distribute(root)
    bob = _sender_teammate_id(root, alice, first)
    _private, alice_public = provisioning.get_current_team_device_key(root, alice, "ProjectX")
    # The laptop signs and encrypts contents changed before encryption.
    real = provisioning._json_bytes
    monkeypatch.setattr(provisioning, "_json_bytes", lambda obj: real(
        change(obj) if isinstance(obj, dict) and "distribution" in obj else obj))
    [laptop] = provisioning.redistribute_sender_key(
        root / "bob-laptop", bob_hex, "ProjectX", [provisioning.key_id_from_public(alice_public)],
    )["artifacts"]
    monkeypatch.undo()
    head_before = _alice_core_head(root, alice)

    with pytest.raises(ValueError, match="^Distribution"):
        _introduce(root, alice, laptop, bob)

    _assert_nothing_stored(root, alice, laptop, head_before)
