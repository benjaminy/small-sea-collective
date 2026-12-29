"""Micro tests for delivering the lasting keys that open uploads.

Alice founded the team and invited Bob. They share one root folder, and a
laptop that one of them links has its own.
"""

import json
import pathlib
import sqlite3
from contextlib import closing

import anyio
import pytest
from small_sea_manager import provisioning
from small_sea_manager import upload_key_delivery as keys
from small_sea_manager.manager import TeamManager, bootstrap_existing_identity, create_identity_join_request
from small_sea_note_to_self import upload_keys
from test_admission_package import _steward_package
from test_shared_bundle_distributions import _integrate_from

TEAM = "ProjectX"
pytestmark = pytest.mark.usefixtures("note_to_self_passthrough")


class Computer:
    def __init__(self, root, participant):
        self.root, self.participant, self.me = root, participant, (root, participant, TEAM)
        self.team_id, self.teammate = provisioning._team_row(*self.me)

    @property
    def id(self):
        return provisioning.key_id_from_public(provisioning.get_current_team_device_key(*self.me)[1])

    @property
    def sync(self):
        return self.root / "Participants" / self.participant / TEAM / "Sync"

    def db(self):
        return closing(sqlite3.connect(provisioning.device_local_db_path(self.root, self.participant)))

    def holds(self, key):
        with self.db() as conn:
            return upload_keys.find_secret(conn, self.team_id, key.label) == key.secret

    def key(self):
        return keys.current_key(*self.me)

    def prepare(self):
        return {d.target_device_key_id: d for d in keys.prepare_deliveries(*self.me)}

    def receive(self, delivery, sender, **options):
        payload = getattr(delivery, "payload", delivery)
        return keys.receive_delivery(*self.me, payload, expected_teammate_id=sender.teammate, **options)

    def hear(self, other):
        assert _integrate_from(self.root, self.participant, other.sync)["outcome"] != "refused"

    def link_laptop(self):
        # Its own folder: the shared setup keeps Alice's copy of the team in her first one.
        cloud = self.root / f"{self.participant}-own-cloud"
        cloud.mkdir()
        with provisioning.attached_note_to_self_connection(self.root, self.participant) as conn:
            moved = conn.execute("UPDATE cloud_storage SET url = ?", (str(cloud),)).rowcount
            conn.commit()
        if not moved:
            provisioning.add_cloud_storage(self.root, self.participant, protocol="localfolder", url=str(cloud))
        root = self.root / f"{self.participant}-laptop"
        root.mkdir()
        manager = TeamManager(self.root, self.participant)
        request = create_identity_join_request(root)
        welcome = anyio.run(manager.authorize_identity_join, request["join_request_artifact"], request["auth_string"])
        anyio.run(bootstrap_existing_identity, root, welcome["welcome_bundle"])
        laptop = TeamManager(root, self.participant)
        join = laptop.prepare_linked_device_team_join(TEAM)
        response = manager.create_linked_device_bootstrap(TEAM, join["join_request_bundle"])
        laptop.finalize_linked_device_bootstrap(TEAM, response["bootstrap_bundle"])
        return Computer(root, self.participant)


@pytest.fixture
def team(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, bob, _acceptance, package = _steward_package(root)
    assert provisioning.import_admission_package(root, bob, TEAM, package) is True
    alice, bob = Computer(root, alice), Computer(root, bob)
    alice.hear(bob)  # his prekey, which she needs to send him anything
    return alice, bob


def refuses(computer, delivery, sender, match, **options):
    with pytest.raises((keys.DeliveryRefused, ValueError), match=match):
        computer.receive(delivery, sender, **options)


def test_a_teammate_gets_our_key_once(team):
    alice, bob = team
    delivery = alice.prepare()[bob.id]
    assert delivery.path == keys.delivery_path(bob.id, alice.id)
    assert alice.key().secret.hex().encode() not in delivery.payload
    assert bob.receive(delivery, alice) is True
    assert bob.holds(alice.key())
    assert bob.receive(delivery, alice) is False  # already taken in

    # Alice's key isn't Bob's to pass on, and he doesn't encrypt with it.
    bobs = bob.key()
    with bob.db() as conn:
        assert upload_keys.keys_to_pass_on(conn, bob.team_id, []) == [bobs]
    assert bobs != alice.key()


def test_a_delivery_is_made_again_only_when_something_changed(team):
    alice, bob = team
    first = alice.prepare()[bob.id]
    assert alice.prepare()  # it never reached storage, so it's still due
    keys.mark_delivered(*alice.me, first)
    assert alice.prepare() == {}

    provisioning._publish_local_device_prekey_bundle(*bob.me, refresh=True)
    provisioning._record_uncommitted_core_database(*bob.me)
    alice.hear(bob)
    again = alice.prepare()[bob.id]
    assert again.signed_prekey_id != first.signed_prekey_id and again.contents_id == first.contents_id
    keys.mark_delivered(*alice.me, again)

    with alice.db() as conn, conn:
        upload_keys.start_new_key(conn, alice.team_id, [])
    assert alice.prepare()[bob.id].contents_id != first.contents_id


def test_a_later_delivery_holds_everything_that_an_uncollected_one_did(team):
    alice, bob = team
    first_key = alice.key()
    alice.prepare()
    with alice.db() as conn, conn:
        upload_keys.start_new_key(conn, alice.team_id, [])
    assert bob.receive(alice.prepare()[bob.id], alice)
    assert bob.holds(first_key) and bob.holds(alice.key())


def test_a_laptop_passes_on_the_phones_key(team):
    """Alice's phone could sink now, and Bob would still get its key."""
    phone, bob = team
    phones_key = phone.key()
    laptop = phone.link_laptop()
    phone.hear(laptop)
    laptop.receive(phone.prepare()[laptop.id], phone)
    assert laptop.key() != phones_key

    bob.hear(phone)
    assert bob.receive(laptop.prepare()[bob.id], laptop)
    assert bob.holds(phones_key) and bob.holds(laptop.key())


def test_a_delivery_introduces_a_laptop_that_bob_has_not_heard_of(team):
    phone, bob = team
    laptop = phone.link_laptop()
    delivery = laptop.prepare()[bob.id]
    refuses(bob, delivery, laptop, "not a computer of the expected")
    assert not bob.holds(laptop.key())
    refuses(bob, delivery, bob, "not a device of the expected", accept_introduction=True)
    assert bob.receive(delivery, laptop, accept_introduction=True)
    assert bob.holds(laptop.key())
    assert bob.receive(delivery, laptop) is False  # Bob now knows the laptop


def test_a_removed_person_gets_nothing_more_and_is_not_believed(team):
    alice, bob = team
    before, from_bob = alice.key(), bob.prepare()[alice.id]
    keys.mark_delivered(*alice.me, alice.prepare()[bob.id])
    provisioning.remove_teammate(*alice.me, bob.teammate.hex())
    after = alice.key()
    assert after != before and alice.key() == after  # one new key, not one each time
    assert bob.id not in alice.prepare()
    refuses(alice, from_bob, bob, "expected current teammate")
    refuses(alice, from_bob, bob, "expected current teammate|not a device", accept_introduction=True)


def test_a_late_laptop_keeps_back_the_phones_new_key(team):
    """The key reaches the laptop before the news that Bob is out."""
    phone, bob = team
    laptop = phone.link_laptop()
    phone.hear(laptop)
    old_key = phone.key()
    provisioning.remove_teammate(*phone.me, bob.teammate.hex())
    laptop.receive(phone.prepare()[laptop.id], phone)
    assert phone.key() != old_key and laptop.holds(phone.key())

    # The laptop still accepts Bob, and passes on only what it may.
    bob.receive(laptop.prepare()[bob.id], laptop, accept_introduction=True)
    assert bob.holds(laptop.key()) and bob.holds(old_key)
    assert not bob.holds(phone.key())

    before = laptop.key()
    laptop.hear(phone)
    assert bob.id not in laptop.prepare()
    assert laptop.key() != before


def test_a_delivery_that_was_changed_or_misdirected_is_refused(team):
    alice, bob = team
    delivery = alice.prepare()[bob.id]
    refuses(alice, delivery, alice, "another purpose, team or computer")
    refuses(bob, delivery, bob, "expected current teammate")
    # Bob would otherwise take Alice's key for his own, and pass it on.
    refuses(bob, delivery, bob, "not a computer of the expected", accept_introduction=True)
    refuses(bob, b"not json", alice, "Not a readable")
    refuses(bob, b"[]", alice, "Not a readable")

    signed = json.loads(delivery.payload)
    for field, value in signed["body"].items():
        changed = {**signed, "body": {**signed["body"], field: "00" * 32 if isinstance(value, str) else {}}}
        refuses(bob, json.dumps(changed).encode(), alice, "purpose|signature|readable")
    assert not bob.holds(alice.key())


def test_a_signed_delivery_with_bad_contents_is_refused_before_anything_changes(team, monkeypatch):
    alice, bob = team
    good = alice.key()
    for bad in ({"secret": "00", "removals_known": []}, {"secret": good.secret.hex()}, "not a key"):
        real = keys._seal
        with monkeypatch.context() as patch:
            patch.setattr(keys, "_seal", lambda *a: real(*a[:-1], {**a[-1], "keys": [a[-1]["keys"][0], bad]}))
            refuses(bob, alice.prepare()[bob.id], alice, "could not be opened")
    with monkeypatch.context() as patch:
        patch.setattr(keys, "_seal", lambda *a: real(*a[:-1], {**a[-1], "keys": []}))
        refuses(bob, alice.prepare()[bob.id], alice, "does not hold the keys that it names")
    assert not bob.holds(good)


def test_a_computer_that_is_not_in_the_team_yet_sends_nothing(playground_dir):
    root = pathlib.Path(playground_dir)
    _alice, bob, _acceptance, _package = _steward_package(root)  # never imported by Bob
    assert Computer(root, bob).prepare() == {}


def test_without_an_adopted_anchor_the_key_is_left_alone(team, monkeypatch):
    """This computer can't tell who is out, so it mustn't act as if nobody were."""
    alice, bob = team
    provisioning.remove_teammate(*alice.me, bob.teammate.hex())
    key = alice.key()
    with monkeypatch.context() as patch:
        patch.setattr(provisioning, "get_authority_anchor", lambda *args: None)
        with pytest.raises(ValueError, match="has not adopted an anchor"):
            alice.key()
        assert alice.prepare() == {}
    assert alice.key() == key
