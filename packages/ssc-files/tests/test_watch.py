"""Micro tests for `ssc-files watch`: when it saves, sends, applies and stops.

Two devices of one participant share a local folder that stands in for their
storage. The Hub is replaced by a local signer and fixed session answers;
Experiments/files_sync/files_watch_run.py covers the real Hub, signing and command.
"""
import dataclasses
import functools
import os
import pathlib
import shlex
import subprocess
from types import SimpleNamespace

import anyio
import pytest
from cod_sync.store import LocalFolderStore
from small_sea_client.client import SmallSeaHubUnavailable, SmallSeaSession
from ssc_files import files, sync, watch
from ssc_files.watch import FolderWatch, WatchStopped
from test_support import local_files_signer

ALICE = "bb" * 16
TEAM = files.FilesMaterializationContext(ALICE, "33" * 16, "22" * 16, "Garden")
SIGNER = local_files_signer(TEAM)


class Device:
    def __init__(self, root):
        self.root = str(root / "files")
        self.folder = root / "plans"
        self.lines = []
        files.init_files(self.root, ALICE)
        files.materialize_team(self.root, TEAM)

    def create(self, niche, folder):
        files.create_niche(self.root, ALICE, TEAM, niche, signer=SIGNER)
        files.add_checkout(self.root, ALICE, TEAM, niche, str(folder))

    def watch(self):
        """A new watcher, as after starting the command again."""
        self.watcher = FolderWatch(self.root, ALICE, TEAM.team_name, "plans", hub_port=1, say=self.lines.append, settle=0)
        return self

    def poll(self, **options):
        return anyio.run(functools.partial(self.watcher.poll, **options))

    def head(self, niche="plans"):
        return files._resolve_ref(files._niche_git_dir(self.root, TEAM, niche), "HEAD")

    def said(self, text):
        return any(text in line for line in self.lines)


@pytest.fixture
def garden(tmp_path, monkeypatch):
    """Devices A and B hold the same version of 'plans' and are both watching it."""
    cloud = tmp_path / "cloud"
    online = [True]

    def store(name):
        if not online[0]:
            raise SmallSeaHubUnavailable("no connection")
        (cloud / name).mkdir(parents=True, exist_ok=True)
        return LocalFolderStore(str(cloud / name))

    async def signer(*args, **kwargs):
        return dataclasses.replace(SIGNER, session_token="token")

    async def answer(value, _session):
        return value

    monkeypatch.setattr(sync, "commit_signer", signer)
    monkeypatch.setattr(sync, "get_team_session", lambda _team, http: SmallSeaSession(http, "token"))
    monkeypatch.setattr(sync, "make_registry_remote", lambda _session: store("registry"))
    monkeypatch.setattr(sync, "make_niche_remote", lambda name, _session: store(name))
    monkeypatch.setattr(SmallSeaSession, "ensure_cloud_ready", functools.partialmethod(functools.partial(answer, None)))
    marker = ["first"]

    async def readers_marker(_session):
        return marker[0]

    monkeypatch.setattr(SmallSeaSession, "readers_marker", readers_marker)

    a, b = Device(tmp_path / "a"), Device(tmp_path / "b")
    a.create("plans", a.folder)
    (a.folder / "beds.txt").write_text("tomatoes\nbeans\nkale\n")
    a.watch().poll()

    anyio.run(sync.fetch_self_via_hub, b.root, ALICE, TEAM.team_name, "plans")
    anyio.run(functools.partial(files.merge_self_registry, b.root, ALICE, TEAM, signer=SIGNER))
    files.add_checkout(b.root, ALICE, TEAM, "plans", str(b.folder))
    b.watch().poll()
    assert (b.folder / "beds.txt").exists() and a.head() == b.head()
    a.lines.clear(), b.lines.clear()
    return SimpleNamespace(a=a, b=b, cloud=cloud, online=online, marker=marker)


def test_edits_and_deletions_travel_both_ways_and_then_stop(garden):
    a, b = garden.a, garden.b
    (b.folder / "beds.txt").write_text("tomatoes\nbeans\nkale\npeas\n")
    (b.folder / "tools.txt").write_text("spade\n")
    b.poll(), a.poll()
    assert (a.folder / "beds.txt").read_text().endswith("peas\n")
    (a.folder / "tools.txt").unlink()
    a.poll(), b.poll()
    assert not (b.folder / "tools.txt").exists()

    head = a.head()
    for _ in range(3):
        a.poll(), b.poll()
    assert head == a.head() == b.head()


def test_a_restart_sends_a_commit_made_without_a_connection(garden):
    a, b = garden.a, garden.b
    garden.online[0] = False
    (b.folder / "beds.txt").write_text("peas\n")
    b.poll()
    unsent = b.head()
    assert unsent != a.head()

    b.watch()
    assert b.watcher.unsent_commits() == 1
    garden.online[0] = True
    b.poll(), a.poll()
    assert a.head() == unsent
    assert b.watcher.unsent_commits() == a.watcher.unsent_commits() == 0


def test_an_emptied_folder_deletes_nothing_elsewhere(garden):
    a, b = garden.a, garden.b
    before = b.head()
    (b.folder / "beds.txt").unlink()
    (b.folder / ".DS_Store").write_bytes(b"scratch")
    for _ in range(3):
        b.poll()
    a.poll()
    assert b.head() == before and (a.folder / "beds.txt").exists()
    assert len([line for line in b.lines if "every file in this folder is gone" in line]) == 1

    (b.folder / "beds.txt").write_text("peas\n")
    b.poll(), a.poll()
    assert (a.folder / "beds.txt").read_text() == "peas\n"


def test_deleting_everything_goes_through_once_a_person_commits_it(garden):
    a, b = garden.a, garden.b
    (b.folder / "beds.txt").unlink()
    b.poll()
    files.publish(b.root, ALICE, TEAM, "plans", str(b.folder), signer=SIGNER)
    b.poll(), a.poll()
    assert a.folder.is_dir() and not (a.folder / "beds.txt").exists()


def test_a_missing_or_reassigned_folder_stops_the_watcher(garden):
    b = garden.b
    before = b.head()
    moved = b.folder.with_name("moved")
    b.folder.rename(moved)
    with pytest.raises(WatchStopped, match="missing"):
        b.poll()
    b.folder.symlink_to(moved)
    with pytest.raises(WatchStopped, match="somewhere else"):
        b.poll()
    files.remove_checkout(b.root, ALICE, TEAM, "plans", str(b.folder))
    with pytest.raises(WatchStopped, match="no longer uses"):
        b.poll()
    assert b.head() == before


def test_relative_attachment_cannot_follow_the_working_directory(garden, monkeypatch, tmp_path):
    b = garden.b
    files.remove_checkout(b.root, ALICE, TEAM, "plans", b.folder)
    monkeypatch.chdir(b.folder.parent)
    files.add_checkout(b.root, ALICE, TEAM, "plans", "plans")
    monkeypatch.chdir(tmp_path)
    other = tmp_path / "plans"
    other.mkdir()
    (other / "private.txt").write_text("unrelated")
    before = b.head()
    b.watch().poll()
    assert b.head() == before and b.watcher.checkout == b.folder

    # Older registrations lack the original working directory.
    monkeypatch.setattr(files, "get_checkout", lambda *args: "plans")
    with pytest.raises(WatchStopped, match="relative"):
        b.watch()


def test_a_populated_replacement_at_the_same_path_is_never_sent(garden):
    a, b = garden.a, garden.b
    b.folder.rename(b.folder.with_name("original"))
    b.folder.mkdir()
    (b.folder / "private.txt").write_text("unrelated")
    with pytest.raises(WatchStopped, match="somewhere else"):
        b.poll()
    a.poll()
    assert b.head() == a.head()
    assert (a.folder / "beds.txt").exists() and not (a.folder / "private.txt").exists()


@pytest.mark.parametrize("when", ["fetch", "authorization"])
def test_a_watch_never_merges_into_a_new_attachment(garden, monkeypatch, tmp_path, when):
    a, b = garden.a, garden.b
    before = b.head()
    (a.folder / "beds.txt").write_text("incoming")
    a.poll()
    new = tmp_path / "elsewhere"

    def reattach():
        files.remove_checkout(b.root, ALICE, TEAM, "plans", b.folder)
        files.add_checkout(b.root, ALICE, TEAM, "plans", new)

    if when == "fetch":
        fetch = sync.fetch_self_via_hub

        async def move_after_fetch(*args, **kwargs):
            result = await fetch(*args, **kwargs)
            reattach()
            return result

        monkeypatch.setattr(sync, "fetch_self_via_hub", move_after_fetch)
    else:
        authorize = files._authorize_history

        async def move_during_authorization(git_dir, ref, signer):
            sha = await authorize(git_dir, ref, signer)
            if str(ref).startswith("refs/"):
                reattach()
            return sha

        monkeypatch.setattr(files, "_authorize_history", move_during_authorization)
    with pytest.raises(WatchStopped, match="no longer uses"):
        b.poll()
    assert b.head() == before
    assert (new / "beds.txt").read_bytes() == (b.folder / "beds.txt").read_bytes()


def test_an_edit_made_during_the_fetch_is_saved_before_the_update_is_applied(garden, monkeypatch):
    a, b = garden.a, garden.b
    (b.folder / "beds.txt").write_text("tomatoes\nbeans\nkale\npeas\n")
    b.poll()
    real_fetch = sync.fetch_self_via_hub

    async def fetch_then_edit(*args, **kwargs):
        result = await real_fetch(*args, **kwargs)
        (a.folder / "notes.txt").write_text("typed during the fetch\n")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(sync, "fetch_self_via_hub", fetch_then_edit)
        a.poll()
    assert "peas" not in (a.folder / "beds.txt").read_text()
    a.poll(), b.poll()
    for device in (a, b):
        assert (device.folder / "notes.txt").read_text() == "typed during the fetch\n"
        assert "peas" in (device.folder / "beds.txt").read_text()


def test_losing_an_upload_race_is_sorted_out_at_the_next_look(garden, monkeypatch):
    a, b = garden.a, garden.b
    (a.folder / "beds.txt").write_text("tomatoes\nbeans\nkale\npeas\n")
    (b.folder / "tools.txt").write_text("spade\n")
    real_fetch = sync.fetch_self_via_hub

    async def fetch_then_a_uploads(*args, **kwargs):
        monkeypatch.setattr(sync, "fetch_self_via_hub", real_fetch)
        try:
            return await real_fetch(*args, **kwargs)
        finally:
            await a.watcher.poll()

    monkeypatch.setattr(sync, "fetch_self_via_hub", fetch_then_a_uploads)
    assert b.poll() is False
    assert b.said("uploaded first") and not b.said("Couldn't")
    assert b.poll() is True
    a.poll()
    assert a.head() == b.head()
    assert "peas" in (b.folder / "beds.txt").read_text() and (a.folder / "tools.txt").exists()


def test_overlapping_edits_pause_until_a_person_merges(garden):
    a, b = garden.a, garden.b
    (a.folder / "beds.txt").write_text("tomatoes by the shed\nbeans\nkale\n")
    (b.folder / "beds.txt").write_text("tomatoes by the pond\nbeans\nkale\n")
    a.poll()
    b.poll(), b.poll()
    assert (b.folder / "beds.txt").read_text().startswith("tomatoes by the pond")
    assert b.said("Both versions are here") and b.said(a.head()[:12])

    with pytest.raises(sync.PullConflictError):
        anyio.run(sync.merge_self, b.root, ALICE, TEAM.team_name, "plans")
    marked = b.head()
    b.poll()
    assert b.head() == marked and "<<<<<<<" in (b.folder / "beds.txt").read_text()

    (b.folder / "beds.txt").write_text("tomatoes by both\nbeans\nkale\n")
    files.publish(b.root, ALICE, TEAM, "plans", str(b.folder), signer=SIGNER)
    b.poll(), a.poll()
    assert (a.folder / "beds.txt").read_text().startswith("tomatoes by both")


def test_a_manual_folder_is_neither_saved_nor_uploaded_again(garden, tmp_path):
    a = garden.a
    budget = tmp_path / "a" / "budget"
    a.create("budget", budget)
    (budget / "2026.txt").write_text("seeds 10\n")
    files.publish(a.root, ALICE, TEAM, "budget", str(budget), signer=SIGNER)
    anyio.run(sync.push_via_hub, a.root, ALICE, TEAM.team_name, "budget")
    (budget / "2026.txt").write_text("seeds 99\n")

    def state():
        stored = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in (garden.cloud / "budget").rglob("*") if p.is_file()}
        return a.head("budget"), (budget / "2026.txt").read_text(), stored

    before = state()
    garden.marker[0] = "second"  # Everything uploaded so far now needs a fresh upload.
    (a.folder / "beds.txt").write_text("peas\n")
    a.poll()
    assert a.said("Uploaded.") and state() == before

    # The manual folder's own next push still refreshes it.
    anyio.run(sync.push_via_hub, a.root, ALICE, TEAM.team_name, "budget")
    assert state() != before


def _uploads(garden, name):
    return sorted(p.name for p in (garden.cloud / name).iterdir())


def _split_and_start_merging(garden):
    """A and B edit different files; then B's Git merges A's commit but is stopped before committing."""
    a, b = garden.a, garden.b
    garden.online[0] = False
    (b.folder / "tools.txt").write_text("spade\n")
    b.poll()
    garden.online[0] = True
    (a.folder / "seeds.txt").write_text("peas\n")
    a.poll()
    anyio.run(functools.partial(sync.fetch_self_via_hub, b.root, ALICE, TEAM.team_name, "plans"))
    git = ["git", "--git-dir", str(files._niche_git_dir(b.root, TEAM, "plans")), "--work-tree", str(b.folder)]
    subprocess.run([*git, "merge", "--no-commit", a.head()], check=True, capture_output=True)
    assert b.watcher.merge_in_progress()
    b.lines.clear()
    return git


def test_a_restart_leaves_a_clean_uncommitted_merge_for_review(garden):
    a, b = garden.a, garden.b
    _split_and_start_merging(garden)
    (b.folder / "seeds.txt").write_text("peas\nbeans\n")  # edited since

    before = b.head()
    b.watch().poll()
    assert b.said("Paused: a merge") and b.watcher.merge_in_progress() and b.head() == before
    files.publish(b.root, ALICE, TEAM, "plans", b.folder, signer=SIGNER)
    b.poll(), a.poll()
    assert a.head() == b.head()
    assert (a.folder / "tools.txt").exists() and (a.folder / "seeds.txt").read_text() == "peas\nbeans\n"


def _printed_command(device, label):
    (line,) = [line for text in device.lines for line in text.split("\n") if line.startswith(label)]
    return shlex.split(line.split(": ", 1)[1])


def test_the_printed_commands_show_and_undo_an_open_merge(garden):
    a, b = garden.a, garden.b
    _split_and_start_merging(garden)
    b.watch().poll()
    shown = subprocess.run(_printed_command(b, "See what"), check=True, capture_output=True, text=True).stdout
    assert "seeds.txt" in shown
    assert _printed_command(b, "To keep")[:2] == ["ssc-files", "publish"]

    # Git refuses to undo the merge over an edit made since.
    undo = _printed_command(b, "To undo")
    (b.folder / "seeds.txt").write_text("edited since\n")
    assert subprocess.run(undo, capture_output=True).returncode != 0
    assert (b.folder / "seeds.txt").read_text() == "edited since\n"

    # Saving the same contents again counts as an edit until the first command has looked.
    (b.folder / "seeds.txt").write_text("peas\n")
    os.utime(b.folder / "seeds.txt", (1, 1))
    assert subprocess.run(undo, capture_output=True).returncode != 0
    subprocess.run(_printed_command(b, "See what"), check=True, capture_output=True)
    subprocess.run(undo, check=True, capture_output=True)
    b.poll(), a.poll()
    assert a.head() == b.head() and (a.folder / "tools.txt").exists()


def test_a_merge_that_a_person_has_changed_is_left_to_them(garden):
    b = garden.b
    git = _split_and_start_merging(garden)
    (b.folder / "seeds.txt").write_text("not finished\n")
    subprocess.run([*git, "add", "seeds.txt"], check=True)
    head = b.head()
    b.watch().poll()
    assert b.said("Paused: a merge") and b.head() == head
    assert b.watcher.merge_in_progress()


def test_unchanged_work_is_uploaded_again_once_when_the_readers_change(garden):
    a, b = garden.a, garden.b
    (b.folder / "beds.txt").write_text("peas\n")
    b.poll(), a.poll()
    heads, before = (a.head(), b.head()), (_uploads(garden, "plans"), _uploads(garden, "registry"))
    garden.marker[0] = "second"
    a.poll()  # The current version is B's upload, so A leaves the folder alone.
    assert _uploads(garden, "plans") == before[0]
    b.poll()
    assert b.said("Uploaded everything again")
    after = _uploads(garden, "plans"), _uploads(garden, "registry")
    assert after[0] != before[0]
    b.lines.clear()
    for _ in range(3):
        a.poll(), b.poll()
    assert after == (_uploads(garden, "plans"), _uploads(garden, "registry"))
    assert heads == (a.head(), b.head()) and b.lines == []


@pytest.mark.parametrize("owed", ["a new folder name", "a fresh upload"])
def test_a_restart_finishes_an_upload_that_stopped_before_the_registry(garden, monkeypatch, owed):
    a, b = garden.a, garden.b
    before = _uploads(garden, "registry")
    if owed == "a new folder name":
        files.create_niche(a.root, ALICE, TEAM, "budget", signer=SIGNER)
    else:
        garden.marker[0] = "second"
    (a.folder / "beds.txt").write_text("peas\n")

    async def fails(*args, **kwargs):
        raise SmallSeaHubUnavailable("stopped here")

    with monkeypatch.context() as patch:
        patch.setattr(files, "push_registry", fails)
        a.poll()
    assert a.said("Couldn't upload") and _uploads(garden, "registry") == before

    a.watch().poll()
    assert _uploads(garden, "registry") != before
    b.poll()
    assert (b.folder / "beds.txt").read_text() == "peas\n"
    names = [niche["name"] for niche in files.list_niches(b.root, ALICE, TEAM)]
    assert ("budget" in names) == (owed == "a new folder name")


def test_editor_scratch_files_stay_here_and_do_not_block_updates(garden):
    a, b = garden.a, garden.b
    scratch = [a.folder / name for name in (".beds.txt.swp", "beds.txt~", "#beds.txt#", ".DS_Store")]
    for path in scratch:
        path.write_bytes(b"scratch")
    (b.folder / "beds.txt").write_text("peas\n")
    head = a.head()
    b.poll(), a.poll(), b.poll()
    assert (a.folder / "beds.txt").read_text() == "peas\n"
    assert all(path.exists() for path in scratch)
    assert sorted(p.name for p in b.folder.iterdir()) == ["beds.txt"]
    assert a.watcher.niche_repo.is_ancestor(head, "HEAD")


def test_scratch_filter_is_local_to_watch_and_manual_files_still_work(garden):
    a, b = garden.a, garden.b
    scratch = a.folder / "notes~"
    scratch.write_text("manual")
    (a.folder / "new.txt").write_text("automatic")
    a.poll(), b.poll()
    assert (b.folder / "new.txt").read_text() == "automatic"
    assert not (b.folder / scratch.name).exists()
    assert scratch.name in {row["path"] for row in files.status(a.root, ALICE, TEAM, "plans", a.folder)}
    files.publish(a.root, ALICE, TEAM, "plans", a.folder, signer=SIGNER)
    a.poll(), b.poll()
    assert (b.folder / scratch.name).read_text() == "manual"


def test_a_quiet_poll_leaves_the_store_alone(garden):
    a = garden.a
    garden.online[0] = False
    a.poll(look=False)
    assert a.lines == []
    a.poll(look=True)
    assert a.said("Couldn't check for changes")


@pytest.mark.parametrize("verdict, line", [("missing_authority", "open the Manager"), ("bad_signature", "can't verify (bad_signature)")])
def test_an_unverified_update_says_what_to_do_once(garden, monkeypatch, verdict, line):
    b = garden.b

    async def refused(*args, **kwargs):
        raise sync.UnauthorizedHistoryError(files.UnauthorizedHistoryError(
            b.root, "c" * 40, [{"commit": "c" * 40, "result": verdict, "reason": "why"}]))

    monkeypatch.setattr(sync, "fetch_self_via_hub", refused)
    b.lines.clear()
    b.poll(), b.poll()
    (said,) = b.lines
    assert line in said and "not applied" in said


def test_start_refuses_a_login_for_someone_else(garden, monkeypatch):
    info = {"participant_hex": "cc" * 16, "team_id": TEAM.team_id, "berth_id": TEAM.berth_id,
            "team_name": "Garden", "app_name": sync.HUB_APP_NAME}

    async def session_info(_session):
        return info

    monkeypatch.setattr(SmallSeaSession, "session_info", session_info)
    monkeypatch.setattr(sync, "cached_session_token", lambda _team: "token")
    with pytest.raises(WatchStopped, match="different team or participant"):
        anyio.run(garden.a.watcher.start)
    info["participant_hex"] = ALICE
    (garden.a.folder / "new.txt").write_text("x")
    anyio.run(garden.a.watcher.start)
    assert garden.a.said("New here, not yet saved: new.txt") and garden.a.said(str(garden.a.folder))


@pytest.fixture
def running(garden, monkeypatch):
    """Run A's watcher with a Hub whose news the micro test controls, and count its looks in the store."""
    monkeypatch.setattr(watch, "LOCAL_INTERVAL", 0.01)
    monkeypatch.setattr(sync, "cached_session_token", lambda _team: "token")
    hub = SimpleNamespace(marker=0, up=True, looks=0, keep_open=[])

    async def watch_notifications(_session, since=None, timeout=30):
        while hub.up and since == hub.marker:
            await anyio.sleep(0.01)
        if not hub.up:
            raise SmallSeaHubUnavailable("no Hub")
        return {"marker": hub.marker, "peers": {}, "own_count": 0, "keep_open": hub.keep_open}

    async def start():
        pass

    fetch = sync.fetch_self_via_hub

    async def counted_fetch(root, *args, **options):
        hub.looks += root == garden.a.root
        return await fetch(root, *args, **options)

    monkeypatch.setattr(SmallSeaSession, "watch_notifications", watch_notifications)
    monkeypatch.setattr(garden.a.watcher, "start", start)
    monkeypatch.setattr(sync, "fetch_self_via_hub", counted_fetch)

    async def until(condition):
        with anyio.fail_after(20):
            while not condition():
                await anyio.sleep(0.01)

    async def quiet():
        """Wait until the watcher stops looking, and return how often it had looked."""
        looks = -1
        while looks != hub.looks:
            looks = hub.looks
            await anyio.sleep(0.5)
        return looks

    def run(scenario, retry=1000):
        async def body():
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(garden.a.watcher.run, retry)
                await scenario(hub, until, quiet)
                tasks.cancel_scope.cancel()
        anyio.run(body)

    return run


def test_it_looks_in_the_store_only_when_the_hub_has_news(garden, running):
    a, b = garden.a, garden.b

    async def scenario(hub, until, quiet):
        looks = await quiet()
        (b.folder / "beds.txt").write_text("leeks\n")
        await b.watcher.poll()
        assert await quiet() == looks
        hub.marker += 1
        await until(lambda: (a.folder / "beds.txt").read_text() == "leeks\n")
        await quiet()

    running(scenario)


def test_it_sends_a_commit_that_it_did_not_make(garden, running):
    a = garden.a

    async def scenario(_hub, until, quiet):
        await quiet()
        uploads = sum("Uploaded." in line for line in a.lines)
        files.create_niche(a.root, ALICE, TEAM, "other", signer=SIGNER)  # changes only the list of folders
        await until(lambda: sum("Uploaded." in line for line in a.lines) > uploads)

    running(scenario)


def test_it_retries_a_failure_and_looks_when_the_hub_returns(garden, running):
    a = garden.a

    async def scenario(hub, until, quiet):
        await quiet()
        garden.online[0] = False
        hub.marker += 1
        await until(lambda: a.said("Couldn't check for changes"))
        looks = hub.looks
        await until(lambda: hub.looks > looks + 1)  # nothing but time asks for these
        garden.online[0] = True
        settled = await quiet()
        hub.up = False
        await until(lambda: hub.looks > settled)
        hub.up = True
        await quiet()

    running(scenario, retry=0.2)


def test_running_stops_when_the_folder_goes_away(garden, running):
    async def scenario(_hub, _until, quiet):
        await quiet()
        garden.a.folder.rename(garden.a.folder.with_name("moved"))
        await anyio.sleep(5)

    with pytest.raises(BaseExceptionGroup) as stopped:
        running(scenario)
    assert stopped.group_contains(WatchStopped, depth=1)  # depth 1 is this micro test's own task group


def test_it_warns_while_other_computers_need_this_one_and_says_when_they_dont(garden, running):
    a = garden.a
    warnings = lambda: [line for line in a.lines if "shut this computer down" in line]  # noqa: E731

    async def scenario(hub, until, quiet):
        await quiet()
        assert not a.said("without it")  # nothing was ever missing

        hub.keep_open = ["manager", "hub"]
        hub.marker += 1
        await until(warnings)
        assert "Open the Manager here" in warnings()[0]
        assert "Review any pending team changes" in warnings()[0]
        (a.folder / "beds.txt").write_text("garlic")
        await until(lambda: a.said("Keep this computer on"))
        assert "Uploaded." in a.lines[-1]
        assert "Keep this computer on" in a.lines[-1]
        hub.keep_open = ["manager"]
        hub.marker += 1
        await quiet()
        assert len(warnings()) == 1  # she would do the same thing about it
        hub.keep_open = ["hub"]
        hub.marker += 1
        await until(lambda: len(warnings()) == 2)
        assert "Manager" not in warnings()[1]
        hub.marker += 1
        await quiet()
        assert len(warnings()) == 2 and not a.said("without it")

        hub.keep_open = []
        hub.marker += 1
        await until(lambda: a.said("can now use this computer's uploads without it"))

    running(scenario)


def test_warning_cannot_clear_while_a_commit_is_unsent(garden, running):
    a = garden.a

    async def scenario(hub, until, quiet):
        hub.keep_open = ["manager"]
        hub.marker += 1
        await until(lambda: a.said("Open the Manager here"))
        garden.online[0] = False
        (a.folder / "beds.txt").write_text("peas")
        await until(lambda: a.said("Couldn't check for changes"))
        hub.keep_open = []
        hub.marker += 1
        await quiet()
        assert a.watcher.unsent_commits() == 1
        assert not a.said("without it")
        garden.online[0] = True
        hub.marker += 1
        await until(lambda: a.said("uploads without it"))
        assert a.watcher.unsent_commits() == 0

    running(scenario)


def test_an_edit_during_exchange_delays_the_all_clear(garden, monkeypatch):
    a = garden.a
    a.watcher.keep_open = ["hub"]
    a.watcher.report_keep_open()
    a.watcher.keep_open = []
    fetch = sync.fetch_self_via_hub

    async def edit_during_fetch(*args, **kwargs):
        result = await fetch(*args, **kwargs)
        (a.folder / "beds.txt").write_text("peas")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(sync, "fetch_self_via_hub", edit_during_fetch)
        assert not a.poll()
        assert not a.said("without it")
    assert a.poll()
    assert a.said("Uploaded.") and a.said("uploads without it")
