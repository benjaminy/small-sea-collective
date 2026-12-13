"""Micro tests for allocating berths on Google Drive.

A Drive allocation carries a folder ID and an index ID that Drive generated
before the Manager wrote the row, so every device's setup creates the same
folder and index. Only the Hub can ask Drive for them, so offline flows
(team creation, invitation acceptance) leave the berth unallocated, and the
flows that talk to the Hub fetch the IDs and allocate.
"""

import pathlib
import sqlite3
from datetime import datetime, timedelta, timezone

import anyio
import pytest
import small_sea_manager.provisioning as provisioning
from small_sea_client.client import SmallSeaCloudStorageRequired
from small_sea_manager import berth_source_decision
from small_sea_manager.manager import TeamManager
from small_sea_note_to_self.db import attached_note_to_self_connection

TEAM = "ProjectX"
IDS = {"folder_id": "gen-folder", "index_file_id": "gen-index"}


def _add_drive(root, participant_hex):
    return provisioning.add_cloud_storage(
        root, participant_hex, protocol="gdrive", url="https://www.googleapis.com/drive/v3",
        access_token="fresh",
        token_expiry=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
    )


def _rows(root, participant_hex, berth_id_hex):
    with attached_note_to_self_connection(root, participant_hex) as conn:
        return [tuple(row) for row in conn.execute(
            "SELECT location, index_file_id FROM berth_cloud_allocation WHERE berth_id = ?",
            (bytes.fromhex(berth_id_hex),),
        )]


class _FakeSession:
    """Stands in for the Manager's Hub session."""

    def __init__(self, *, drive_error=None):
        self.drive_error = drive_error
        self.drive_id_requests = []

    async def drive_ids(self, cloud_storage_id_hex):
        self.drive_id_requests.append(cloud_storage_id_hex)
        if self.drive_error is not None:
            raise self.drive_error
        return dict(IDS)

    async def ensure_cloud_ready(self):
        pass


def _manager(root, participant_hex, session):
    mgr = TeamManager(root, participant_hex)

    async def _open(http, team, mode="encrypted"):
        return session

    mgr._hub_session = _open
    return mgr


def test_creating_a_team_on_drive_works_offline_and_leaves_core_unallocated(playground_dir):
    root = pathlib.Path(playground_dir)
    alice = provisioning.create_new_participant(root, "Alice")
    _add_drive(root, alice)
    team = provisioning.create_team(root, alice, TEAM)
    assert _rows(root, alice, team["berth_id_hex"]) == []


def test_a_drive_allocation_needs_ids_for_its_own_account(playground_dir):
    root = pathlib.Path(playground_dir)
    alice = provisioning.create_new_participant(root, "Alice")
    storage = _add_drive(root, alice)
    berth = provisioning.create_team(root, alice, TEAM)["berth_id_hex"]

    with pytest.raises(provisioning.DriveIdsRequired) as caught:
        provisioning._auto_allocate_berth_cloud_if_available(root, alice, berth)
    assert caught.value.cloud_storage_id_hex == storage
    with pytest.raises(provisioning.DriveIdsRequired):
        provisioning._auto_allocate_berth_cloud_if_available(
            root, alice, berth, drive_ids={"cloud_storage_id": "00" * 16, **IDS})
    assert _rows(root, alice, berth) == []

    allocation = provisioning._auto_allocate_berth_cloud_if_available(
        root, alice, berth, drive_ids={"cloud_storage_id": storage, **IDS})
    assert allocation["location"] == "gen-folder"
    assert _rows(root, alice, berth) == [("gen-folder", "gen-index")]


def test_route_reconciliation_fetches_drive_ids_and_allocates(playground_dir):
    root = pathlib.Path(playground_dir)
    alice = provisioning.create_new_participant(root, "Alice")
    storage = _add_drive(root, alice)
    berth = provisioning.create_team(root, alice, TEAM)["berth_id_hex"]
    session = _FakeSession()

    anyio.run(_manager(root, alice, session).reconcile_team_route, TEAM)

    assert session.drive_id_requests == [storage]
    assert _rows(root, alice, berth) == [("gen-folder", "gen-index")]


def test_route_reconciliation_reports_when_drive_ids_are_unavailable(playground_dir):
    root = pathlib.Path(playground_dir)
    alice = provisioning.create_new_participant(root, "Alice")
    _add_drive(root, alice)
    berth = provisioning.create_team(root, alice, TEAM)["berth_id_hex"]
    session = _FakeSession(drive_error=SmallSeaCloudStorageRequired("cloud_materialization_failed", ""))

    report = anyio.run(_manager(root, alice, session).reconcile_team_route, TEAM)

    assert report["route_reason"] == "materialization_failed"
    assert _rows(root, alice, berth) == []


def test_a_drive_candidate_snapshot_carries_its_index_id(playground_dir):
    root = pathlib.Path(playground_dir)
    alice = provisioning.create_new_participant(root, "Alice")
    storage = _add_drive(root, alice)
    berth = provisioning.create_team(root, alice, TEAM)["berth_id_hex"]
    provisioning._auto_allocate_berth_cloud_if_available(
        root, alice, berth, drive_ids={"cloud_storage_id": storage, **IDS})
    with attached_note_to_self_connection(root, alice) as conn:
        conn.row_factory = sqlite3.Row
        [candidate] = berth_source_decision.live_candidates(conn, bytes.fromhex(berth))
    assert candidate["index_file_id"] == "gen-index"
