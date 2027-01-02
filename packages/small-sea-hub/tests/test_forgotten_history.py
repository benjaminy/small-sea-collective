"""Micro tests for a computer that has forgotten something it did for its team.

Real provisioning, keys and sessions. Storage is a dictionary that compares
etags as a provider does, and outlives any one copy of Alice's computer.
tests/test_restored_computer.py tells the same story with Files and MinIO.
"""

import contextlib
import json
import shutil
from types import SimpleNamespace

import pytest
from small_sea_hub import backend as backend_module
from small_sea_hub.backend import SmallSeaBackend
from small_sea_hub.cloud_errors import absent, cas_conflict, outcome_unknown, provider_failure
from small_sea_manager import provisioning as p
from small_sea_manager.upload_key_delivery import HistoryForgotten
from small_sea_note_to_self.db import device_local_db_path
from test_publication_routes import isolated_git, open_session, team  # noqa: F401  (pytest fixtures)


class _Storage:
    """One person's storage."""

    def __init__(self):
        self.files, self.writes, self.reads = {}, 0, []
        self.reachable, self.lose_next_reply = True, False

    def download(self, path):
        self.reads.append(path)
        if not self.reachable:
            return False, None, provider_failure("no network")
        if path not in self.files:
            return False, None, absent(path)
        return True, *self.files[path]

    def upload_if_match(self, path, data, etag):
        held = self.files.get(path)
        if (held is None) != (etag == "*") or (held is not None and held[1] != etag):
            return False, None, cas_conflict(path)
        return self.upload_overwrite(path, data)

    def upload_overwrite(self, path, data):
        if not self.reachable:
            return False, None, provider_failure("no network")
        self.writes += 1
        self.files[path] = data, f"etag{self.writes}"
        if self.lose_next_reply:
            self.lose_next_reply = False
            return False, None, outcome_unknown("no reply")
        return True, self.files[path][1], ""


@pytest.fixture()
def alice(team, tmp_path_factory, monkeypatch):
    clock = SimpleNamespace(now=1_000_000.0)
    monkeypatch.setattr(backend_module, "time", SimpleNamespace(time=lambda: clock.now))
    storage = _Storage()
    token = open_session(team, "Alice", app_name="OtherApp")

    class Computer:
        def __init__(self, root):
            self.root = root
            self.start_hub()

        def start_hub(self):
            hub = self.hub = SmallSeaBackend(root_dir=self.root, sandbox_mode=True)
            hub._resolve_berth_cloud_or_raise = lambda session: object()
            hub._require_own_storage_announcement = lambda session, cloud: None
            hub._make_materialized_storage_adapter = lambda session, cloud: storage
            hub._make_storage_adapter = lambda session: storage
            hub._bump_berth_signal = lambda session, token: 1

        def share(self, path="folder"):
            return self.hub.upload_to_cloud(token, path, b"work")

        def remove_bob(self):
            p.remove_teammate(self.root, team.alice, "ProjectX", team.bob_teammate)

        def copy(self):
            root = tmp_path_factory.mktemp("copy") / "root"
            shutil.copytree(self.root, root)
            return Computer(root)

        @property
        def records(self):
            return p._team_sync_dir(self.root, team.alice, "ProjectX")

        @property
        def keys(self):
            return device_local_db_path(self.root, team.alice)

    return SimpleNamespace(computer=Computer(team.root), storage=storage, clock=clock, token=token)


def _notes(storage):
    return {path: json.loads(data) for path, (data, _etag) in storage.files.items() if "/in-use/" in path}


@contextlib.contextmanager
def _nothing_written(storage):
    before = dict(storage.files)
    yield
    assert storage.files == before


def test_a_note_names_the_key_before_it_is_used(alice):
    alice.storage.files["folder"] = b"", "etag0"
    assert not alice.computer.hub.upload_to_cloud(alice.token, "folder", b"work", "another etag")[0]
    (note,) = _notes(alice.storage).values()  # though the upload itself was refused

    assert alice.computer.share()[0]
    assert alice.computer.share()[0]
    assert _notes(alice.storage) == {alice.storage.reads[0]: note}
    assert len(alice.storage.reads) == 1  # one look lasts a while


def test_a_restored_computer_shares_nothing(alice):
    alice.computer.share()
    backup = alice.computer.copy()
    alice.computer.remove_bob()
    alice.computer.share()

    with _nothing_written(alice.storage):
        for share in (
            lambda: backup.share("a new folder"),
            lambda: backup.hub.upload_runtime_artifact(alice.token, "runtime/keys for someone", b"keys"),
            lambda: backup.hub.upload_invitation_snapshot(alice.token, "invitation", b"records"),
            lambda: backup.hub.require_may_share(backup.hub._lookup_session(alice.token)),
        ):
            with pytest.raises(HistoryForgotten, match="no longer has"):
                share()
    assert alice.computer.share()[0]


def test_a_computer_whose_records_alone_were_restored_shares_nothing(alice):
    alice.computer.share()
    backup = alice.computer.copy()
    alice.computer.remove_bob()
    alice.computer.share()
    shutil.rmtree(alice.computer.records)
    shutil.copytree(backup.records, alice.computer.records)

    alice.storage.reachable = False  # it can tell without storage
    with pytest.raises(HistoryForgotten, match="don't mention"):
        alice.computer.share()
    with pytest.raises(HistoryForgotten):
        alice.computer.hub.require_may_share(alice.computer.hub._lookup_session(alice.token))


def test_old_storage_shows_a_restored_computer_nothing(alice):
    """We can't do better from storage alone. See Documentation/crypto/returning-computers.md."""
    alice.computer.share()
    backup, old = alice.computer.copy(), dict(alice.storage.files)
    alice.computer.remove_bob()
    alice.computer.share()

    alice.storage.files = old
    assert backup.share()[0]


def test_another_copy_stops_at_its_next_look(alice):
    alice.computer.share()
    copy = alice.computer.copy()
    assert copy.share()[0]
    alice.computer.remove_bob()
    alice.computer.share()

    assert copy.share()[0]  # what it shares until it looks again, Bob can open
    alice.clock.now += SmallSeaBackend._REMEMBERED_SECONDS
    with pytest.raises(HistoryForgotten):
        copy.share()


def test_stopping_partway_is_not_forgetting(alice):
    alice.computer.share()
    alice.computer.remove_bob()

    alice.storage.reachable = False  # the new key is made, and nothing says so yet
    with _nothing_written(alice.storage):
        ok, _etag, failure = alice.computer.share()
    assert not ok and failure.never_applied
    alice.storage.reachable = True
    alice.computer.start_hub()
    assert alice.computer.share()[0]

    alice.computer.start_hub()  # the note is written, and the Hub stops before the upload
    assert alice.computer.hub._key_to_share_with(alice.computer.hub._lookup_session(alice.token))[1] is None
    alice.computer.start_hub()
    assert alice.computer.share()[0]


def test_a_lost_reply_is_not_forgetting(alice):
    alice.storage.lose_next_reply = True
    assert alice.computer.share()[0]
    assert len(_notes(alice.storage)) == 1


def _conflicts_before_the_last_try(storage, meanwhile=lambda: None):
    """Let another writer win every try but the last. Do something while that one is under way."""
    write, tries = storage.upload_if_match, []

    def upload_if_match(path, data, etag):
        if "/in-use/" not in path:
            return write(path, data, etag)
        tries.append(path)
        if len(tries) < SmallSeaBackend._SIGNAL_MAX_RETRIES:
            return False, None, cas_conflict(path)
        storage.upload_if_match = write
        meanwhile()
        return write(path, data, etag)

    storage.upload_if_match = upload_if_match
    return tries


def test_success_on_the_last_try_counts(alice):
    tries = _conflicts_before_the_last_try(alice.storage)
    assert alice.computer.share()[0]
    assert len(tries) == SmallSeaBackend._SIGNAL_MAX_RETRIES


def test_a_removal_during_the_last_try_is_heard(alice):
    _conflicts_before_the_last_try(alice.storage, meanwhile=alice.computer.remove_bob)
    ok, _etag, failure = alice.computer.share()
    assert not ok and failure.never_applied
    assert "folder" not in alice.storage.files  # it would have used a key that Bob has
    assert alice.computer.share()[0]


def test_a_long_rest_is_not_forgetting(alice):
    alice.computer.share()
    alice.clock.now += 200 * 24 * 3600
    alice.computer.start_hub()
    assert alice.computer.share()[0]


def test_a_note_that_this_computer_did_not_sign_stops_it(alice):
    alice.computer.share()
    ((path, note),) = _notes(alice.storage).items()
    note["body"]["label"] = "00" * 32
    alice.storage.files[path] = json.dumps(note).encode(), "changed"
    alice.computer.start_hub()
    with _nothing_written(alice.storage):
        ok, _etag, failure = alice.computer.share()
    assert not ok and "did not sign" in str(failure)


def test_a_live_session_waits_until_storage_can_be_checked(alice):
    session = alice.computer.hub._lookup_session(alice.token)
    alice.storage.reachable = False
    assert "could not check" in str(alice.computer.hub.require_may_share(session))
    alice.storage.reachable = True
    assert alice.computer.hub.require_may_share(session) is None
    alice.storage.reachable = False  # a short interruption doesn't matter
    assert alice.computer.hub.require_may_share(session) is None
