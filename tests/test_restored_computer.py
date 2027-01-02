"""What Bob can read after Alice's only laptop forgets that she removed him.

Alice backs up her laptop, removes Bob, publishes more, and then gets some or
all of the backup back. Her storage is current and reachable. Then she shares
a new folder. Bob looks for it the way Files does, and also asks for it by its
ID, in case the folder got out and only the list of folders didn't.

See Documentation/crypto/returning-computers.md.
"""

import functools
import pathlib
import shutil

import anyio
import pytest
from cod_sync.protocol import NoPublishedHeadError, PublicationFailedError
from cod_sync.store import PublicationPendingError
from fastapi.testclient import TestClient
from small_sea_client.client import SmallSeaConflict
from small_sea_manager import provisioning
from small_sea_manager.manager import TeamManager
from small_sea_manager.web import create_app
from small_sea_note_to_self.db import device_local_db_path
from ssc_files import files, sync
from test_files_two_device_capstone import FILES_APP, TEAM, _Device
from test_support import accept_and_export, minio_server_gen  # noqa: F401  (pytest fixture)


def run(function, *args, **kwargs):
    return anyio.run(functools.partial(function, *args, **kwargs))


class _Person:
    """One person's only computer: its Hub, Manager and Files."""

    def __init__(self, name, tmp_path, monkeypatch, minio):
        self.monkeypatch = monkeypatch
        self.device = _Device(name, tmp_path / name, monkeypatch)
        self.hex = provisioning.create_new_participant(self.device.root, name)
        self.open_manager()
        self.manager.add_cloud_storage(protocol="s3", url=minio["endpoint"],
                                       access_key=minio["access_key"], secret_key=minio["secret_key"])
        self.manager.register_app_for_participant(FILES_APP)

    def open_manager(self):
        self.manager = TeamManager(self.device.root, self.hex, _http_client=self.device.http)

    def files(self, function, *args):
        """Call Files as this person. It keeps its settings per user, so point it here first."""
        self.device.use_files()
        self.monkeypatch.setattr(sync, "commit_signer", self.device.signer)
        return run(function, self.device.files_root, *args, _http_client=self.device.http)

    def set_up_files(self):
        for app in ({}, {"app_name": FILES_APP}):
            assert run(self.manager.reconcile_team_route, TEAM, **app)["route"] == "ready"
        login = self.files(sync.login_team, TEAM, self.hex)
        self.context = files.materialization_context_from_session_info(login.session_info)

    def share_folder(self, name):
        args = self.device.files_root, self.hex, self.context, name
        self.device.use_files()
        signer = run(self.device.signer, TEAM, _http_client=self.device.http)
        files.create_niche(*args, signer=signer)
        folder = self.device.root / name
        files.add_checkout(*args, str(folder))
        (folder / "beds.txt").write_text(name)
        files.publish(*args, str(folder), message=name, signer=signer)
        self.files(sync.push_via_hub, self.hex, TEAM, name)

    def folders_waiting(self):
        """The folders that Files would offer this person, and what it says went wrong."""
        shared, problems, _unheard = self.files(sync.look_for_shared_folders, self.hex, TEAM)
        return {folder.name for folder in shared}, problems

    def open_folder(self, name, teammate):
        """Open a shared folder as the button in Files does, and return what it says."""
        self.files(sync.open_shared_folder, self.hex, TEAM, name, teammate, str(self.device.root / name))
        return (self.device.root / name / "beds.txt").read_text()

    def folder_id(self, name):
        return files.resolve_niche(self.device.files_root, self.context, name)

    def fetch_by_id(self, folder_id, teammate):
        """Fetch a teammate's folder without looking for it in their list."""
        async def fetch(files_root, participant_hex, *, _http_client):
            signer = await sync.commit_signer(TEAM, 0, _http_client=_http_client)
            async with sync.hub_http(0, _http_client) as http:
                remote = sync.make_peer_niche_remote(
                    folder_id, teammate, sync.SmallSeaSession(http, signer.session_token))
                return await files.fetch_niche(
                    files_root, participant_hex, self.context, folder_id, teammate, remote, signer=signer)
        return self.files(fetch, self.hex)

    def what_the_manager_says_to_push(self):
        web = create_app(self.device.root, self.hex)
        web.state.manager = self.manager
        return TestClient(web).post(f"/teams/{TEAM}/push").text


def _restore(alice, backup, what):
    """Turn Alice's computer off, put back part of the backup, and start it again."""
    root = alice.device.root
    alice.device.http.close()
    if what == "everything":
        for current, saved in ((root, "root"), (pathlib.Path(alice.device.files_root), "files")):
            shutil.rmtree(current)
            shutil.copytree(backup / saved, current)
    elif what == "team records":
        core = provisioning._team_sync_dir(root, alice.hex, TEAM)
        shutil.rmtree(core)
        shutil.copytree(backup / "root" / core.relative_to(root), core)
    elif what == "keys":
        keys = device_local_db_path(root, alice.hex)
        shutil.copyfile(backup / "root" / keys.relative_to(root), keys)
    alice.device.start_hub()
    alice.open_manager()


@pytest.mark.parametrize("what", ["nothing", "keys", "team records", "everything"])
def test_bob_cannot_open_what_alice_shares_after_a_restore(tmp_path, monkeypatch, minio_server_gen, what):
    alice = _Person("Alice", tmp_path, monkeypatch, minio_server_gen())
    alice.manager.create_team(TEAM)
    alice.manager.activate_app_for_team(TEAM, FILES_APP)
    alice.set_up_files()
    alice.share_folder("before")
    run(alice.manager.push_team, TEAM)  # includes the key that her Files signs with
    alice_id = alice.manager.get_team(TEAM)["self_in_team"]

    bob = _Person("Bob", tmp_path, monkeypatch, minio_server_gen())
    invitation = alice.manager.create_invitation(TEAM, invitee_label="Bob")
    run(alice.manager.push_team, TEAM)
    report = alice.manager.complete_invitation_acceptance(TEAM, accept_and_export(bob.manager, invitation))
    assert bob.manager.import_admission_package(TEAM, report["admission_package"])
    run(alice.manager.push_team, TEAM)
    bob.set_up_files()

    def hubs_look():
        for _ in range(2):
            alice.device.watcher_pass()
            bob.device.watcher_pass()

    hubs_look()
    assert bob.folders_waiting() == ({"before"}, [])
    assert bob.open_folder("before", alice_id) == "before"

    backup = tmp_path / "backup"
    alice.device.http.close()
    shutil.copytree(alice.device.root, backup / "root")
    shutil.copytree(alice.device.files_root, backup / "files")
    alice.device.start_hub()
    alice.open_manager()

    (bob_id,) = (t["id"] for t in alice.manager.list_teammates(TEAM) if t["display_name"] == "Bob")
    alice.manager.remove_teammate(TEAM, bob_id)
    run(alice.manager.push_team, TEAM)

    _restore(alice, backup, what)
    hubs_look()
    if what == "nothing":
        alice.share_folder("after")
    else:
        with pytest.raises(sync.HistoryForgottenError):
            alice.share_folder("after")
        alice.manager.create_invitation(TEAM, invitee_label="Dana")
        with pytest.raises(SmallSeaConflict, match="forgotten"):
            run(alice.manager.push_team, TEAM)  # which sends the invitation first
        (invitation,) = [i for i in alice.manager.list_invitations(TEAM) if i["invitee_label"] == "Dana"]
        alice.manager.revoke_invitation(TEAM, invitation["id"])
        with pytest.raises(PublicationFailedError) as refused:
            run(alice.manager.push_team, TEAM)
        # If only the records came back, she can still open what's stored, and the two don't fit together.
        assert refused.value.store_reason == (None if what == "team records" else "history_forgotten")
        assert "It may have forgotten that someone was removed" in alice.what_the_manager_says_to_push()
    hubs_look()

    found, _problems = bob.folders_waiting()
    assert "after" not in found
    bob.fetch_by_id(alice.folder_id("before"), alice_id)  # he can still reach her storage
    after = alice.folder_id("after")
    if what == "nothing":
        with pytest.raises(PublicationPendingError, match="Missing upload key"):
            bob.fetch_by_id(after, alice_id)
    else:
        with pytest.raises(NoPublishedHeadError):
            bob.fetch_by_id(after, alice_id)
