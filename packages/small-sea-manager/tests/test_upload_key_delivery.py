"""Micro tests for delivering the lasting keys that open uploads.

Alice founded the team and invited Bob. They share one root folder, and a
laptop that one of them links has its own.
"""

import contextlib
import json
import pathlib
import sqlite3
import subprocess
from contextlib import closing
from types import SimpleNamespace

import anyio
import pytest
from small_sea_manager import provisioning
from small_sea_manager import upload_key_delivery as keys
from small_sea_manager.berth_authority import MissingAuthorityAnchor
from small_sea_manager.manager import (
    CorePublicationPendingError, TeamManager, bootstrap_existing_identity, create_identity_join_request)
from small_sea_note_to_self import upload_keys
from test_admission_package import _steward_package

TEAM = "ProjectX"
pytestmark = pytest.mark.usefixtures("note_to_self_passthrough")


def integrate_from(reader_root, reader_hex, source_sync):
    """Fetch another computer's Core head and integrate it, as Core sync would."""
    def git(sync, *args):
        return subprocess.run(
            ["git", "-C", str(sync), *args], capture_output=True, text=True, check=True).stdout.strip()

    head = git(source_sync, "rev-parse", "HEAD")
    git(provisioning._team_sync_dir(reader_root, reader_hex, TEAM), "fetch", "--no-tags", str(source_sync), head)
    return provisioning.integrate_core_events(reader_root, reader_hex, TEAM, head)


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
        assert integrate_from(self.root, self.participant, other.sync)["outcome"] != "refused"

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
    return two_teammates(pathlib.Path(playground_dir))


def two_teammates(root):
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
        assert upload_keys.keys_to_pass_on(conn, bob.team_id, None, {}) == [bobs]
    assert bobs != alice.key()


def test_a_delivery_is_made_again_only_when_something_changed(team):
    alice, bob = team
    first = alice.prepare()[bob.id]
    assert alice.prepare()  # it never reached storage, so it's still due
    keys.mark_delivered(*alice.me, first)
    assert alice.prepare() == {}

    replace_prekey(bob)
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
    assert laptop.key() != phones_key

    bob.hear(phone)
    assert bob.receive(laptop.prepare()[bob.id], laptop)
    assert bob.holds(phones_key) and bob.holds(laptop.key())


def test_linking_gives_a_laptop_every_key_that_the_phone_holds(team):
    phone, bob = team
    old = phone.key()
    with phone.db() as conn, conn:
        upload_keys.start_new_key(conn, phone.team_id, [])
    assert phone.receive(bob.prepare()[phone.id], bob)

    laptop = phone.link_laptop()

    assert all(laptop.holds(key) for key in (old, phone.key(), bob.key()))
    # It may pass on Alice's, and never Bob's.
    with laptop.db() as conn:
        ours = upload_keys.keys_to_pass_on(conn, laptop.team_id, None, {})
    assert {key.label for key in ours} == {old.label, phone.key().label}
    assert laptop.id not in phone.prepare()  # it has everything already
    # A change makes a delivery due again.
    with phone.db() as conn, conn:
        upload_keys.start_new_key(conn, phone.team_id, [])
    assert laptop.id in phone.prepare()


def test_a_key_made_while_linking_is_still_due(team, monkeypatch):
    """The Hub may replace the key just after the phone packs its list for the laptop."""
    phone, _bob = team
    pack, made = keys.keys_for_new_computer, []

    def pack_then_replace(*me):
        packed = pack(*me)
        with phone.db() as conn, conn:
            made.append(upload_keys.start_new_key(conn, phone.team_id, []))
        return packed

    monkeypatch.setattr(keys, "keys_for_new_computer", pack_then_replace)
    laptop = phone.link_laptop()
    assert not laptop.holds(made[0])
    assert laptop.receive(phone.prepare()[laptop.id], phone)
    assert laptop.holds(made[0])


def test_a_disputed_removal_costs_no_one_else_their_access(team):
    """Alice removes Bob, and he removes her before hearing of it, so neither removal has effect."""
    alice, bob = team
    before = alice.key()
    laptop = alice.link_laptop()
    provisioning.remove_teammate(*alice.me, bob.teammate.hex())
    without_bob = alice.key()
    provisioning.remove_teammate(*bob.me, alice.teammate.hex())
    alice.hear(bob)
    statuses = {m["id"]: m["status"] for m in provisioning.list_teammates(*alice.me, include_removed=True)}
    assert set(statuses.values()) == {"disputed"}

    deliveries, now = alice.prepare(), alice.key()
    laptop.hear(alice)
    assert laptop.receive(deliveries[laptop.id], alice)
    assert all(laptop.holds(key) for key in (before, without_bob, now))
    # The laptop has heard too, so it can stand in for the phone.
    assert set(laptop.prepare()) == {alice.id, bob.id}
    # Bob is sent keys again, but not the one that was made to shut him out.
    for sender in (deliveries, laptop.prepare()):
        assert bob.receive(sender[bob.id], alice, accept_introduction=True)
        assert bob.holds(now) and not bob.holds(without_bob)


def test_a_removed_persons_own_computers_still_share_their_keys(team):
    """Bob heard that he was removed, and made a key that says so. Then the removal is disputed."""
    alice, bob = team
    laptop = bob.link_laptop()
    provisioning.remove_teammate(*alice.me, bob.teammate.hex())
    provisioning.remove_teammate(*bob.me, alice.teammate.hex())
    with bob.db() as conn, conn:
        own = upload_keys.start_new_key(conn, bob.team_id, alice.key().removals_known)
    bob.hear(alice)
    laptop.hear(bob)
    assert laptop.receive(bob.prepare()[laptop.id], bob)
    assert laptop.holds(own)


def test_the_hub_is_needed_until_our_laptop_has_been_left_our_keys(team):
    phone, bob = team
    phone.key()
    laptop = phone.link_laptop()
    berth = provisioning._team_core_berth_id_from_db(phone.sync / "core.db")

    def hub_needed():
        return "hub" in provisioning.needed_by_own_devices(*phone.me, berth)

    def deliver():
        keys.mark_delivered(*phone.me, phone.prepare()[laptop.id])

    assert not hub_needed()  # linking gave it everything
    with phone.db() as conn, conn:
        upload_keys.start_new_key(conn, phone.team_id, [])
    assert hub_needed()
    deliver()
    assert not hub_needed()
    provisioning.remove_teammate(*phone.me, bob.teammate.hex())
    assert hub_needed()  # though the new key isn't made yet
    deliver()
    assert not hub_needed()


def collect(reader, owner, deliveries, writer, key, reason="upload_key_unavailable"):
    """Have a Manager look for a key, in storage that holds these deliveries by sender.

    Returns whether it says to read again, and whose deliveries it asked for.
    """
    asked = []

    async def upload_key_delivery(teammate_hex, device_hex):
        assert teammate_hex == owner.hex()
        asked.append(bytes.fromhex(device_hex))
        return deliveries.get(asked[-1])

    async def hub_session(_http, _team):
        return SimpleNamespace(upload_key_delivery=upload_key_delivery)

    @contextlib.asynccontextmanager
    async def hub_http():
        yield None

    manager = TeamManager(reader.root, reader.participant)
    manager._hub_http, manager._hub_session = hub_http, hub_session
    missing = CorePublicationPendingError(
        reason, "", None, None, writer and writer.hex(), key and key.label.hex())
    return anyio.run(manager._collect_missing_keys, TEAM, owner.hex(), missing), asked


def test_a_missing_key_is_looked_for_in_each_of_a_persons_computers(team):
    """Alice's phone made the upload and is gone, and her laptop left the key."""
    phone, bob = team
    key = phone.key()
    laptop = phone.link_laptop()
    phone.hear(laptop)
    bob.hear(phone)
    left = {laptop.id: laptop.prepare()[bob.id].payload}

    assert collect(bob, phone.teammate, left, phone.id, key) == (True, [phone.id, laptop.id])
    assert bob.holds(key)
    # What was already taken in is no reason to read again.
    again, _asked = collect(bob, phone.teammate, left, phone.id, SimpleNamespace(label=bytes(32)))
    assert again is False


def test_a_laptop_looks_for_a_missing_key_only_in_its_owners_other_computers(team):
    phone, _bob = team
    laptop = phone.link_laptop()
    phone.hear(laptop)
    assert collect(phone, phone.teammate, {}, laptop.id, laptop.key()) == (False, [laptop.id])


def test_a_failed_read_can_bring_in_a_laptop_that_bob_has_not_heard_of(team):
    phone, bob = team
    laptop = phone.link_laptop()
    left = {laptop.id: laptop.prepare()[bob.id].payload}

    found, asked = collect(
        bob, phone.teammate, left, laptop.id, laptop.key(), "device_ownership_unavailable")
    assert found is True and asked[0] == laptop.id
    assert bob.holds(laptop.key())
    assert provisioning.get_uploader_owners(
        *bob.me, provisioning.get_current_team_device_key(*laptop.me)[1]) == {phone.teammate}


@pytest.mark.parametrize("hub_was_first, ask_another_first", [(False, False), (True, False), (True, True)],
                         ids=["manager-first", "hub-first", "one-that-cannot-say-is-asked-first"])
def test_a_computer_that_left_nothing_can_be_introduced_by_another(
    team, monkeypatch, hub_was_first, ask_another_first
):
    """Alice's laptop is gone, and Bob never heard of it. Her phone knows it and has its key.
    A made-up tablet of hers, which hasn't heard of the laptop, may be asked first.
    """
    phone, bob = team
    says_nothing = phone.prepare()[bob.id].payload
    laptop = phone.link_laptop()
    phone.hear(laptop)
    phone.receive(laptop.prepare()[phone.id], laptop)
    tablets_public = bytes(32)
    tablet = provisioning.key_id_from_public(tablets_public)
    left = {tablet: says_nothing, phone.id: phone.prepare()[bob.id].payload}
    phones_public = provisioning.get_current_team_device_key(*phone.me)[1]
    monkeypatch.setattr(provisioning, "get_current_recipient_device_keys_by_teammate",
                        lambda *args: {phone.teammate: [tablets_public] * ask_another_first + [phones_public]})
    if hub_was_first:
        assert bob.receive(left[phone.id], phone)
        assert bob.holds(laptop.key())
        assert not provisioning.has_heard_of_device(*bob.me, laptop.id)  # the Hub leaves that to the Manager

    def look(deliveries):
        return collect(bob, phone.teammate, deliveries, laptop.id, laptop.key(), "device_ownership_unavailable")

    assert look(left) == (True, [laptop.id] + [tablet] * ask_another_first + [phone.id])
    assert bob.holds(laptop.key())
    assert provisioning.get_uploader_owners(
        *bob.me, provisioning.get_current_team_device_key(*laptop.me)[1]) == {phone.teammate}
    assert look({phone.id: left[phone.id]})[0] is False  # nothing more to learn


@pytest.mark.parametrize("repair", ["the same delivery", "the next Core integration"])
def test_an_introduction_that_git_failed_to_commit_is_recorded_later(team, monkeypatch, repair):
    """The Hub had taken in the keys, so once the laptop is known no read fails and asks for a retry."""
    phone, bob = team
    laptop = phone.link_laptop()
    phone.hear(laptop)
    phone.receive(laptop.prepare()[phone.id], laptop)
    left = {phone.id: phone.prepare()[bob.id].payload}
    assert bob.receive(left[phone.id], phone)

    def look():
        return collect(bob, phone.teammate, left, laptop.id, laptop.key(), "device_ownership_unavailable")

    def core_status():
        return subprocess.run(
            ["git", "-C", str(provisioning._team_sync_dir(*bob.me)), "status", "--porcelain", "core.db"],
            capture_output=True, text=True, check=True).stdout

    signed_repo = provisioning.core_signed_repo

    def repo_that_cannot_commit(*args):
        repo = signed_repo(*args)

        def fail(message):
            raise RuntimeError("git failed")
        monkeypatch.setattr(repo, "commit", fail)
        return repo

    with monkeypatch.context() as patch:
        patch.setattr(provisioning, "core_signed_repo", repo_that_cannot_commit)
        with pytest.raises(RuntimeError, match="git failed"):
            look()
    assert provisioning.has_heard_of_device(*bob.me, laptop.id)
    assert core_status() != ""

    if repair == "the same delivery":
        assert look()[0] is False  # it teaches us nothing new
    else:
        bob.hear(phone)
    assert core_status() == ""


def test_a_known_computer_that_cannot_introduce_another_still_gives_its_keys(team):
    phone, bob = team
    left = {phone.id: phone.prepare()[bob.id].payload}
    stranger = b"\7" * 16
    looked = [collect(bob, phone.teammate, left, stranger, phone.key(), "device_ownership_unavailable")[0]
              for _ in range(2)]
    assert looked == [True, False]
    assert bob.holds(phone.key()) and not provisioning.has_heard_of_device(*bob.me, stranger)


def test_a_failed_read_finds_nothing_in_a_false_delivery(team):
    phone, bob = team
    delivery = phone.prepare()[bob.id].payload
    false = delivery[:-9] + bytes([delivery[-9] ^ 1]) + delivery[-8:]
    assert collect(bob, phone.teammate, {phone.id: false}, phone.id, phone.key()) == (False, [phone.id])
    assert not bob.holds(phone.key())


def test_only_a_missing_key_or_owner_starts_a_search(team):
    phone, bob = team
    left = {phone.id: phone.prepare()[bob.id].payload}
    assert collect(bob, phone.teammate, left, None, None) == (False, [])
    assert collect(bob, phone.teammate, left, phone.id, phone.key(), "device_ownership_ambiguous") == (False, [])


@pytest.mark.parametrize("phone_first", [True, False], ids=["phone-first", "laptop-first"])
def test_two_computers_can_both_use_one_published_prekey(team, phone_first):
    phone, bob = team
    laptop = phone.link_laptop()
    from_phone, from_laptop = phone.prepare()[bob.id], laptop.prepare()[bob.id]
    assert from_phone.signed_prekey_id == from_laptop.signed_prekey_id
    bob.hear(phone)
    for delivery in (from_phone, from_laptop) if phone_first else (from_laptop, from_phone):
        assert bob.receive(delivery, phone)


def replace_prekey(computer):
    provisioning._publish_local_device_prekey_bundle(*computer.me, refresh=True)
    provisioning._record_uncommitted_core_database(*computer.me)


def retired_prekeys(computer, *, expire=False):
    with computer.db() as conn, conn:
        if expire:
            conn.execute("UPDATE redistribution_retired_signed_prekey SET retired_at = '2000-01-01T00:00:00+00:00'")
        return conn.execute("SELECT COUNT(*) FROM redistribution_retired_signed_prekey").fetchone()[0]


@pytest.mark.parametrize("expired", [False, True])
def test_a_delivery_to_a_replaced_prekey_opens_until_the_grace_period_ends(team, expired):
    alice, bob = team
    delivery = alice.prepare()[bob.id]
    replace_prekey(bob)
    assert retired_prekeys(bob, expire=expired) == 1
    if expired:
        refuses(bob, delivery, alice, "prekey that this computer no longer holds")
        assert not bob.holds(alice.key())
    else:
        assert bob.receive(delivery, alice)
    assert retired_prekeys(bob) == (0 if expired else 1)


def test_preparing_deliveries_deletes_expired_prekeys(team):
    _alice, bob = team
    replace_prekey(bob)
    retired_prekeys(bob, expire=True)
    bob.prepare()
    assert retired_prekeys(bob) == 0


def test_a_computer_without_a_published_prekey_waits_for_a_later_delivery(team):
    phone, _bob = team
    laptop = phone.link_laptop()
    phone.key()
    with phone.db() as conn, conn:
        upload_keys.start_new_key(conn, phone.team_id, [])
    with closing(sqlite3.connect(phone.sync / "core.db")) as conn, conn:
        columns = "device_key_id, prekey_bundle_json, published_at"
        bundle = conn.execute(
            f"SELECT {columns} FROM device_prekey_bundle WHERE device_key_id = ?", (laptop.id,)).fetchone()
        conn.execute("DELETE FROM device_prekey_bundle WHERE device_key_id = ?", (laptop.id,))
    assert laptop.id not in phone.prepare()
    with closing(sqlite3.connect(phone.sync / "core.db")) as conn, conn:
        conn.execute(f"INSERT INTO device_prekey_bundle ({columns}) VALUES (?, ?, ?)", bundle)
    assert laptop.id in phone.prepare()


def test_a_removed_person_gets_nothing_more_but_the_keys_they_left_still_count(team):
    alice, bob = team
    before, from_bob = alice.key(), bob.prepare()[alice.id]
    keys.mark_delivered(*alice.me, alice.prepare()[bob.id])
    provisioning.remove_teammate(*alice.me, bob.teammate.hex())
    after = alice.key()
    assert after != before and alice.key() == after  # one new key, not one each time
    assert bob.id not in alice.prepare()
    assert alice.receive(from_bob, bob)
    assert alice.holds(bob.key())
    with alice.db() as conn:  # still his, so not hers to pass on
        assert bob.key().label not in {
            k.label for k in upload_keys.keys_to_pass_on(conn, alice.team_id, None, {})}
    assert alice.key() == after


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
    refuses(bob, delivery, bob, "not a computer of the expected")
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
        with pytest.raises(MissingAuthorityAnchor):
            alice.key()
        assert alice.prepare() == {}
    assert alice.key() == key
