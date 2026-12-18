"""Micro tests: the welcome bundle's NoteToSelf remote on Cloudflare R2, Dropbox and Drive.

A joining device has none of the participant's credentials, and R2 refuses
anonymous reads through its S3 API. So for R2 the Manager asks the Hub to set
up the NoteToSelf bucket, which turns on its public read URL, and puts that
URL in the descriptor. The Hub is a stand-in that records the setup call and
writes the read URL as real setup would.
"""

import contextlib
import pathlib
import sqlite3

import anyio
import pytest

import small_sea_manager.provisioning as provisioning
from small_sea_manager.manager import TeamManager

READ_URL = "https://pub-alice.r2.dev"
INDEXED_URLS = {
    "gdrive": "https://www.googleapis.com/drive/v3",
    "dropbox": "https://api.dropboxapi.com/2",
}


def _note_to_self_db(root, participant):
    return root / "Participants" / participant / "NoteToSelf" / "Sync" / "core.db"


def _note_to_self_berth(root, participant):
    with sqlite3.connect(_note_to_self_db(root, participant)) as conn:
        [(berth_id,)] = conn.execute(
            "SELECT tab.id FROM team_app_berth tab JOIN app a ON a.id = tab.app_id "
            "WHERE a.name = 'SmallSeaCollectiveCore'"
        ).fetchall()
    return berth_id


class _FakeNoteToSelfSession:
    def __init__(self, root, participant, read_url):
        self.root, self.participant, self.read_url = root, participant, read_url
        self.setups = 0

    async def session_info(self):
        return {"berth_id": _note_to_self_berth(self.root, self.participant).hex()}

    async def drive_ids(self, _cloud_storage_id_hex):
        return {"folder_id": "gen-folder", "index_file_id": "gen-index"}

    async def ensure_cloud_ready(self):
        self.setups += 1
        with sqlite3.connect(_note_to_self_db(self.root, self.participant)) as conn:
            conn.execute("UPDATE berth_cloud_allocation SET read_url = ?", (self.read_url,))


def _manager(root, participant, monkeypatch, read_url=READ_URL):
    manager = TeamManager(root, participant)
    session = _FakeNoteToSelfSession(root, participant, read_url)

    @contextlib.asynccontextmanager
    async def hub_http():
        yield None

    async def hub_session(_http, _team, mode=None):
        return session

    monkeypatch.setattr(manager, "_hub_http", hub_http)
    monkeypatch.setattr(manager, "_hub_session", hub_session)
    return manager, session


def _participant(root, protocol):
    alice = provisioning.create_new_participant(root, "Alice")
    if protocol == "r2":
        provisioning.add_cloud_storage(
            root, alice, protocol="r2", url="https://account.r2.cloudflarestorage.invalid",
            access_token="token",
        )
    elif protocol in INDEXED_URLS:
        provisioning.add_cloud_storage(
            root, alice, protocol=protocol, url=INDEXED_URLS[protocol], access_token="token",
        )
    else:
        provisioning.add_cloud_storage(
            root, alice, protocol="s3", url="https://s3.invalid", access_key="k", secret_key="s",
        )
    return alice


def test_an_r2_remote_names_the_buckets_read_url(playground_dir, monkeypatch):
    root = pathlib.Path(playground_dir)
    alice = _participant(root, "r2")
    manager, session = _manager(root, alice, monkeypatch)

    descriptor = anyio.run(manager._note_to_self_remote_descriptor)

    assert session.setups == 1
    assert descriptor["protocol"] == "r2"
    assert descriptor["read_url"] == READ_URL
    assert descriptor["bucket"]


def test_an_r2_remote_without_a_read_url_is_refused(playground_dir, monkeypatch):
    root = pathlib.Path(playground_dir)
    alice = _participant(root, "r2")
    manager, _session = _manager(root, alice, monkeypatch, read_url=None)

    with pytest.raises(ValueError, match="no read URL"):
        anyio.run(manager._note_to_self_remote_descriptor)


def test_an_s3_remote_needs_no_setup_and_no_read_url(playground_dir, monkeypatch):
    root = pathlib.Path(playground_dir)
    alice = _participant(root, "s3")
    manager, session = _manager(root, alice, monkeypatch)

    descriptor = anyio.run(manager._note_to_self_remote_descriptor)

    assert session.setups == 0
    assert descriptor["protocol"] == "s3" and "read_url" not in descriptor


def test_the_remote_names_the_provider_that_holds_note_to_self(playground_dir, monkeypatch):
    root = pathlib.Path(playground_dir)
    alice = _participant(root, "s3")
    r2_id = provisioning.add_cloud_storage(
        root, alice, protocol="r2", url="https://account.r2.cloudflarestorage.invalid",
        access_token="token",
    )
    # S3 was registered first, but NoteToSelf lives on R2.
    provisioning.add_berth_cloud_allocation_by_berth_id(
        root, alice, _note_to_self_berth(root, alice), r2_id,
    )
    manager, session = _manager(root, alice, monkeypatch)

    descriptor = anyio.run(manager._note_to_self_remote_descriptor)

    assert session.setups == 1
    assert descriptor["protocol"] == "r2"
    assert descriptor["url"] == "https://account.r2.cloudflarestorage.invalid"
    assert descriptor["read_url"] == READ_URL


@pytest.mark.parametrize("protocol", INDEXED_URLS)
def test_a_drive_or_dropbox_remote_names_the_berths_index(playground_dir, monkeypatch, protocol):
    """The read URL stands for the index's URL, which setup records the same way."""
    root = pathlib.Path(playground_dir)
    alice = _participant(root, protocol)
    manager, session = _manager(root, alice, monkeypatch)

    descriptor = anyio.run(manager._note_to_self_remote_descriptor)

    assert session.setups == 1
    assert descriptor["protocol"] == protocol
    assert descriptor["read_url"] == READ_URL
    if protocol == "gdrive":
        # Drive's folder ID came from Drive, through the Hub.
        assert descriptor["bucket"] == "gen-folder"


@pytest.mark.parametrize("protocol", INDEXED_URLS)
def test_a_drive_or_dropbox_remote_without_a_read_url_is_refused(playground_dir, monkeypatch, protocol):
    root = pathlib.Path(playground_dir)
    alice = _participant(root, protocol)
    manager, _session = _manager(root, alice, monkeypatch, read_url=None)

    with pytest.raises(ValueError, match="no read URL"):
        anyio.run(manager._note_to_self_remote_descriptor)
