"""Micro tests: a delivery introduces a computer that its recipient has not yet heard of.

Bob trusts Alice's phone and goes offline. Alice links a laptop, and the laptop
leaves Bob its keys. Bob has not read Alice's Core since, so he does not know
the laptop. The delivery carries the laptop's Constitution events, including
the one that the phone signed to link it. Bob's Manager checks them as Core
integration would, then requires his anchored view to name Alice, and only
Alice, as the laptop's owner. See Documentation/device-introduction.md.
"""

import pathlib
import subprocess

import pytest
import small_sea_manager.provisioning as provisioning
from test_upload_key_delivery import two_teammates

pytestmark = pytest.mark.usefixtures("note_to_self_passthrough")


@pytest.fixture
def scene(playground_dir):
    phone, bob = two_teammates(pathlib.Path(playground_dir))
    laptop = phone.link_laptop()
    return phone, bob, laptop, laptop.prepare()[bob.id]


def git(computer, *args):
    return subprocess.run(
        ["git", "-C", str(computer.sync), *args], capture_output=True, text=True, check=True).stdout.strip()


def knows(computer, other):
    current = provisioning.get_current_recipient_device_keys_by_teammate(*computer.me)
    return any(other.id == provisioning.key_id_from_public(key) for keys in current.values() for key in keys)


def refused_without_a_trace(bob, laptop, delivery, owner, **options):
    head = git(bob, "rev-parse", "HEAD")
    with pytest.raises(ValueError, match="not a (computer|device) of the expected (current )?teammate"):
        bob.receive(delivery, owner, **options)
    assert not bob.holds(laptop.key())
    assert not knows(bob, laptop)
    assert git(bob, "rev-parse", "HEAD") == head
    assert git(bob, "status", "--porcelain", "core.db") == ""


def test_a_delivery_introduces_a_laptop_that_bob_has_not_heard_of(scene):
    phone, bob, laptop, delivery = scene
    refused_without_a_trace(bob, laptop, delivery, phone)  # the Hub doesn't accept introductions
    refused_without_a_trace(bob, laptop, delivery, bob, accept_introduction=True)  # it isn't Bob's own

    head = git(bob, "rev-parse", "HEAD")
    assert bob.receive(delivery, phone, accept_introduction=True)
    assert bob.holds(laptop.key()) and knows(bob, laptop)
    assert git(bob, "rev-parse", "HEAD") != head
    assert bob.receive(delivery, phone) is False  # Bob now knows the laptop


def test_an_introduction_does_not_undo_a_removal(playground_dir):
    alice, bob = two_teammates(pathlib.Path(playground_dir))
    laptop = bob.link_laptop()
    delivery = laptop.prepare()[alice.id]
    provisioning.remove_teammate(*alice.me, bob.teammate.hex())
    refused_without_a_trace(alice, laptop, delivery, bob, accept_introduction=True)
    statuses = {m["id"]: m["status"] for m in provisioning.list_teammates(*alice.me, include_removed=True)}
    assert statuses[bob.teammate.hex()] == "removed"


def test_a_removed_persons_known_computer_cannot_introduce_another(playground_dir):
    alice, bob = two_teammates(pathlib.Path(playground_dir))
    laptop = bob.link_laptop()
    bob.hear(laptop)
    bob.receive(laptop.prepare()[bob.id], laptop)
    delivery = bob.prepare()[alice.id]
    provisioning.remove_teammate(*alice.me, bob.teammate.hex())
    head = git(alice, "rev-parse", "HEAD")
    assert alice.receive(delivery, bob, accept_introduction=True, looking_for=laptop.id)  # the keys are still good
    assert not provisioning.has_heard_of_device(*alice.me, laptop.id)
    assert git(alice, "rev-parse", "HEAD") == head


def test_an_introduction_without_an_adopted_anchor_is_refused(scene, monkeypatch):
    phone, bob, laptop, delivery = scene
    key = laptop.key()
    monkeypatch.setattr(laptop, "key", lambda: key)  # it can't choose one without an anchor either
    monkeypatch.setattr(provisioning, "get_authority_anchor", lambda *args: None)
    refused_without_a_trace(bob, laptop, delivery, phone, accept_introduction=True)


def test_a_retry_records_an_introduction_that_git_failed_to_commit(scene, monkeypatch):
    phone, bob, laptop, delivery = scene
    head = git(bob, "rev-parse", "HEAD")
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
            bob.receive(delivery, phone, accept_introduction=True)
    # The events are in core.db, so the laptop is now known, but Git lacks them.
    assert git(bob, "status", "--porcelain", "core.db") != ""

    bob.receive(delivery, phone, accept_introduction=True)
    assert git(bob, "rev-parse", "HEAD") != head
    assert git(bob, "status", "--porcelain", "core.db") == ""
    assert bob.holds(laptop.key())
