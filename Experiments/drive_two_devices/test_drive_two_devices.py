"""Two of Alice's devices put one team's Core berth on Google Drive.

Each device has its own installation root and its own in-process Hub; one
stateful fake of Drive serves both Hubs, and NoteToSelf travels between the
devices through a local MinIO, so the experiment controls exactly when each
device learns what the other did.

See README.md for the question and FINDINGS.md for what the runs showed.
"""

import pathlib
import shutil
import tempfile
from types import SimpleNamespace

import anyio
import pytest
import respx
import small_sea_manager.provisioning as provisioning
from fastapi.testclient import TestClient
from small_sea_hub.adapters.gdrive import FOLDER_MIME
from small_sea_hub.adapters.indexed import INDEX_PATH, decode_index
from small_sea_hub.backend import SmallSeaBackend
from small_sea_hub.server import app
from small_sea_manager.manager import TeamManager, create_identity_join_request
from small_sea_note_to_self.db import attached_note_to_self_connection
from test_support import bootstrap_on_own_hub, minio_server_gen  # noqa: F401  (pytest fixture)

from fake_google_drive import FakeDrive

TEAM = "ProjectX"


@pytest.fixture
def playground_dir():
    path = tempfile.mkdtemp()
    yield pathlib.Path(path)
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def drive():
    fake = FakeDrive()
    with respx.mock(assert_all_called=False) as router:
        router.route(host="testserver").pass_through()
        router.route(host="127.0.0.1").pass_through()
        router.route(host="localhost").pass_through()
        fake.install(router)
        yield fake


class Device:
    """One installation of Alice, with its own Hub backend.

    The Hub's FastAPI app holds one backend at a time, so every call made on
    a device's behalf points the app at that device's backend first.
    """

    def __init__(self, root, participant_hex):
        self.root = root
        self.participant_hex = participant_hex
        self.backend = SmallSeaBackend(root_dir=str(root), auto_approve_sessions=True)
        self.manager = TeamManager(root, participant_hex, _http_client=TestClient(app))

    def sync(self, method, *args, **kwargs):
        app.state.backend = self.backend
        return getattr(self.manager, method)(*args, **kwargs)

    def run(self, method, *args, **kwargs):
        app.state.backend = self.backend
        return anyio.run(lambda: getattr(self.manager, method)(*args, **kwargs))

    def core_allocations(self):
        berth = provisioning._resolve_berth_id_for_allocation(
            self.root, self.participant_hex, TEAM, "SmallSeaCollectiveCore")
        with attached_note_to_self_connection(self.root, self.participant_hex) as conn:
            return [tuple(r) for r in conn.execute(
                "SELECT location, index_file_id, read_url FROM berth_cloud_allocation "
                "WHERE berth_id = ? ORDER BY location", (berth,))]


def _two_devices(workspace, minio, exchange_sender_keys):
    """Alice on device A and device B, both joined to TEAM, with no Core allocation.

    The Drive account is registered first, so team creation picks it and,
    being offline, leaves the berth unallocated. NoteToSelf is on MinIO.
    """
    root_a, root_b = workspace / "install-a", workspace / "install-b"
    root_a.mkdir()
    root_b.mkdir()
    alice = provisioning.create_new_participant(root_a, "Alice")
    a = Device(root_a, alice)
    drive_account = provisioning.add_cloud_storage(
        root_a, alice, protocol="gdrive", url="https://www.googleapis.com/drive/v3",
        client_id="client", client_secret="secret", refresh_token="refresh",
        access_token="token-a", token_expiry="2999-01-01T00:00:00+00:00",
    )
    s3_account = provisioning.add_cloud_storage(
        root_a, alice, protocol="s3", url=minio["endpoint"],
        access_key=minio["access_key"], secret_key=minio["secret_key"],
    )
    nts_berth = provisioning._resolve_berth_id_for_allocation(
        root_a, alice, "NoteToSelf", "SmallSeaCollectiveCore")
    provisioning.add_berth_cloud_allocation_by_berth_id(root_a, alice, nts_berth, s3_account)
    a.run("push_note_to_self")

    join_request = create_identity_join_request(root_b)
    app.state.backend = a.backend
    welcome = a.run("authorize_identity_join",
                    join_request["join_request_artifact"], join_request["auth_string"])
    bootstrap_on_own_hub(root_b, welcome["welcome_bundle"])
    b = Device(root_b, alice)
    b.sync("connect_cloud_storage_credentials", s3_account,
           access_key=minio["access_key"], secret_key=minio["secret_key"])
    b.sync("connect_cloud_storage_credentials", drive_account,
           client_secret="secret", refresh_token="refresh",
           access_token="token-b", token_expiry="2999-01-01T00:00:00+00:00")

    a.sync("create_team", TEAM)
    a.run("push_note_to_self")
    b.run("refresh_note_to_self")
    prepared = b.sync("prepare_linked_device_team_join", TEAM)
    created = a.sync("create_linked_device_bootstrap", TEAM, prepared["join_request_bundle"])
    b.sync("finalize_linked_device_bootstrap", TEAM, created["bootstrap_bundle"])
    if exchange_sender_keys:
        # By hand, as test_linked_device_bootstrap does: A learns B's sender key.
        redistribution = provisioning.redistribute_sender_key(root_b, alice, TEAM)
        provisioning.receive_sender_key_distribution(
            root_a, alice, TEAM, redistribution["artifacts"][0]["distribution_payload"],
            expected_teammate_id=provisioning._team_row(root_a, alice, TEAM)[1],
        )
    return SimpleNamespace(a=a, b=b, drive_account=drive_account)


def _folders(drive):
    return sorted(i for i, f in drive.files.items() if f["mimeType"] == FOLDER_MIME)


def _indexed_paths(drive, folder):
    [index] = [f for f in drive.files_in(folder).values() if f["name"] == INDEX_PATH]
    return sorted(decode_index(index["data"]))


def _outcome(device, method, *args):
    try:
        return device.run(method, *args)
    except Exception as exn:  # the experiment records what happened, whatever it is
        return type(exn).__name__


@pytest.mark.parametrize("exchange_sender_keys", [False, True], ids=["keys-not-exchanged", "keys-exchanged"])
def test_two_devices_that_allocate_before_syncing(playground_dir, minio_server_gen, drive, exchange_sender_keys):
    env = _two_devices(playground_dir, minio_server_gen(), exchange_sender_keys)
    a, b = env.a, env.b
    assert a.core_allocations() == [] and b.core_allocations() == []

    # 1. Neither device has heard from the other since both joined. Each
    #    allocates, sets up and publishes on its own.
    for device in (a, b):
        report = device.run("reconcile_team_route", TEAM, cloud_storage_id=env.drive_account)
        assert report == {"route": "ready", "route_reason": None}
        assert device.run("push_team", TEAM) == "published"
    [(a_folder, a_index, _)] = a.core_allocations()
    [(b_folder, b_index, _)] = b.core_allocations()
    assert a_folder != b_folder and a_index != b_index
    assert _folders(drive) == sorted([a_folder, b_folder])
    for folder in (a_folder, b_folder):
        assert "latest-link.yaml" in _indexed_paths(drive, folder)

    # 2. NoteToSelf carries each allocation to the other device. Both devices
    #    now hold both rows and pause the berth.
    a.run("push_note_to_self")
    b.run("refresh_note_to_self")
    b.run("push_note_to_self")
    a.run("refresh_note_to_self")
    for device in (a, b):
        assert [row[:2] for row in device.core_allocations()] == sorted(
            [(a_folder, a_index), (b_folder, b_index)])
        status = device.sync("berth_source_status", TEAM)
        assert status["paused"]
        assert sorted((c["location"], c["index_file_id"]) for c in status["candidates"]) == sorted(
            [(a_folder, a_index), (b_folder, b_index)])

    # 3. A inspects both candidates through its Hub. Reading B's folder needs
    #    B's sender key; Drive itself serves both folders.
    status = a.sync("berth_source_status", TEAM)
    observed = {}
    for candidate in status["candidates"]:
        result = a.run("inspect_berth_source_candidate", TEAM, candidate["candidate_key"])
        observed[candidate["location"]] = result["observation"]
    assert observed[a_folder]["reached"]
    if exchange_sender_keys:
        assert observed[b_folder]["reached"]
    else:
        assert not observed[b_folder]["reached"]
        assert observed[b_folder]["failure"] == "PeerSenderKeyUnavailableError"

    # 4. A keeps its own folder. Nothing is deleted from Drive.
    status = a.sync("berth_source_status", TEAM)
    keep = next(c for c in status["candidates"] if c["location"] == a_folder)
    assert a.sync("resolve_berth_source", TEAM, keep["candidate_key"], status["evidence_digest"])["resolved"]
    assert [row[0] for row in a.core_allocations()] == [a_folder]
    assert _folders(drive) == sorted([a_folder, b_folder])

    # 5. B adopts A's deletion of its row but stays paused: a sibling's
    #    decision is not B's decision. B resolves the same way.
    a.run("push_note_to_self")
    b.run("refresh_note_to_self")
    assert [row[0] for row in b.core_allocations()] == [a_folder]
    assert b.sync("berth_source_status", TEAM)["paused"]
    status = b.sync("berth_source_status", TEAM)
    keep = next(c for c in status["candidates"] if c["location"] == a_folder)
    b.run("inspect_berth_source_candidate", TEAM, keep["candidate_key"])
    status = b.sync("berth_source_status", TEAM)
    assert b.sync("resolve_berth_source", TEAM, keep["candidate_key"], status["evidence_digest"])["resolved"]

    # 6. B can't publish to A's folder. Its push marker still names the head
    #    it published to its own folder, so push_team reports already_present
    #    without asking the Hub. Without the marker, B's Hub refuses: B's
    #    chain announces B's folder. After B re-announces, Cod Sync finds B's
    #    chain diverged from A's, and integrating A's rows doesn't end that.
    assert b.run("push_team", TEAM) == "already_present"
    b.manager._push_status_file(TEAM).unlink()
    assert _outcome(b, "push_team", TEAM) == "PublicationRetryableError"
    assert b.run("reconcile_team_route", TEAM) == {"route": "ready", "route_reason": None}
    assert _outcome(b, "push_team", TEAM) == "PublicationIntegrationRequiredError"
    assert [r["outcome"] for r in b.sync("integrate_core_sources", TEAM)] == ["integrated"]
    assert _outcome(b, "push_team", TEAM) == "PublicationIntegrationRequiredError"


def test_two_devices_that_share_an_allocation_make_one_folder(playground_dir, minio_server_gen, drive):
    env = _two_devices(playground_dir, minio_server_gen(), exchange_sender_keys=False)
    a, b = env.a, env.b
    assert a.run("reconcile_team_route", TEAM, cloud_storage_id=env.drive_account)["route"] == "ready"
    a.run("push_note_to_self")
    b.run("refresh_note_to_self")
    assert [row[:2] for row in b.core_allocations()] == [row[:2] for row in a.core_allocations()]

    # B's setup runs with the same IDs and finds A's folder and index.
    assert drive.refused_ids == []
    assert b.run("reconcile_team_route", TEAM)["route"] == "ready"
    assert drive.refused_ids == [row[0] for row in a.core_allocations()] + [a.core_allocations()[0][1]]
    assert b.core_allocations() == a.core_allocations()
    assert len(_folders(drive)) == 1
    [(folder, index, _)] = a.core_allocations()
    assert [i for i, f in drive.files.items() if f["name"] == INDEX_PATH] == [index]
