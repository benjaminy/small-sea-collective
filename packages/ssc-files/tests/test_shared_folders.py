"""Micro tests: finding and opening a folder that a teammate shared.

Alice and Bob each have their own Files root. Local folders stand in for storage
and for the Hub's list of teammates.
"""

import functools
import sqlite3

import anyio
import pytest
from cod_sync.git import gitCmd
from cod_sync.store import LocalFolderStore
from fastapi.testclient import TestClient
from test_support import local_files_signer

from ssc_files import files, registry, sync
from ssc_files.web import create_app

ALICE, BOB, CAROL = "aa" * 16, "bb" * 16, "cc" * 16
TEAM = "Book Club"
NAMES = {ALICE: "Alice", BOB: "Bob", CAROL: "Carol"}


class Person:
    def __init__(self, base, me):
        self.me, self.root, self.base = me, base / me[:2], base
        self.context = files.FilesMaterializationContext(me, "44" * 16, "22" * 16, TEAM)
        self.signer = local_files_signer(self.context)
        files.init_files(self.root, me)
        files.materialize_team(self.root, self.context)
        self.ids = {}  # of the folders this person made, by name
        self.web = TestClient(create_app(str(self.root), me))

    def shares(self, name, text):
        """Make a folder with one file in it, and upload both the folder and the list."""
        folder = self.root / "mine" / name
        self.ids[name] = files.create_niche(self.root, self.me, self.context, name, signer=self.signer)
        files.add_checkout(self.root, self.me, self.context, name, folder)
        (folder / "notes.txt").write_text(text)
        files.publish(self.root, self.me, self.context, name, folder, signer=self.signer)
        self.uploads(name)
        return folder

    def uploads(self, name):
        for push, where in ((functools.partial(files.push_niche, self.root, self.me, self.context, name), self.ids[name]),
                            (functools.partial(files.push_registry, self.root, self.me, self.context), "registry")):
            anyio.run(functools.partial(push, _store(self.base, self.me, where), signer=self.signer))

    def look(self):
        return self.web.post(f"/teams/{TEAM}/shared").text

    def open(self, name, whose, dest):
        return self.web.post(f"/teams/{TEAM}/shared/{whose.ids[name]}/open",
                             data={"from_teammate_id": whose.me, "dest_path": str(dest)}).text

    def merges(self, name, whose):
        """Fetch and merge a teammate's version of a folder that this person already opened."""
        where = f"/teams/{TEAM}/niches/{whose.ids[name]}"
        self.web.post(f"{where}/fetch", data={"from_teammate_id": whose.me})
        return self.web.post(f"{where}/merge", data={"from_teammate_id": whose.me}).text

    def folders(self):
        return [niche["name"] for niche in files.list_niches(self.root, self.me, self.context)]


def _store(base, who, what):
    path = base / "cloud" / who / what
    path.mkdir(parents=True, exist_ok=True)
    return LocalFolderStore(str(path))


@pytest.fixture
def people(tmp_path, monkeypatch):
    person = {me: Person(tmp_path, me) for me in (ALICE, BOB, CAROL)}
    config = tmp_path / "files.toml"
    config.write_text(f'[team_sessions."{TEAM}"]\nsession_token = "{"0" * 64}"\n')
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(config))

    async def signer(*_a, **_k):
        return person[BOB].signer

    async def peers(_self):
        return [{"teammate_id": who, "label": NAMES[who], "signal_count": 0,
                 "status": "active"} for who in (ALICE, CAROL)]

    monkeypatch.setattr(sync, "commit_signer", signer)
    monkeypatch.setattr(sync.SmallSeaSession, "session_peers", peers)
    monkeypatch.setattr(sync, "make_peer_registry_remote", lambda who, _s: _store(tmp_path, who, "registry"))
    monkeypatch.setattr(sync, "make_peer_niche_remote", lambda name, who, _s: _store(tmp_path, who, name))
    return person


def test_a_newcomer_finds_and_opens_a_folder(people, tmp_path):
    people[ALICE].shares("recipes", "soup")
    bob = people[BOB]
    # Carol has uploaded nothing, which is no problem worth showing.
    shown = bob.look()
    assert "recipes" in shown and "shared by Alice" in shown and "notice-err" not in shown

    dest = tmp_path / "Bob's copies" / "recipes"
    shown = bob.open("recipes", people[ALICE], dest)
    assert "Your copy of recipes is in" in shown and "notice-err" not in shown
    assert (dest / "notes.txt").read_text() == "soup"
    assert bob.folders() == ["recipes"]
    assert "No new folders" in bob.look()


def test_a_teammate_whose_storage_is_unknown_is_named_but_is_no_error(people, monkeypatch):
    class NoRoute:
        async def get_latest_link(self):
            raise sync.PeerStorageUnknownError("latest-link.yaml: No peer found for teammate cccc")

    known = sync.make_peer_registry_remote
    monkeypatch.setattr(sync, "make_peer_registry_remote",
                        lambda who, s: NoRoute() if who == CAROL else known(who, s))
    people[ALICE].shares("recipes", "soup")
    shown = people[BOB].look()
    assert "shared by Alice" in shown and "Nothing from Carol yet" in shown
    assert "notice-err" not in shown and "No peer found" not in shown


def test_people_who_each_started_with_their_own_folder_can_still_share(people, tmp_path):
    people[ALICE].shares("recipes", "soup")
    people[CAROL].shares("maps", "here")
    bob = people[BOB]
    bob.shares("photos", "cat")
    shown = bob.look()
    assert "recipes" in shown and "maps" in shown
    assert "notice-err" not in bob.open("recipes", people[ALICE], tmp_path / "recipes")
    assert "notice-err" not in bob.open("maps", people[CAROL], tmp_path / "maps")
    assert bob.folders() == ["maps", "photos", "recipes"]
    assert (tmp_path / "maps" / "notes.txt").read_text() == "here"


def test_opening_one_folder_leaves_the_others_on_offer(people, tmp_path):
    alice, bob = people[ALICE], people[BOB]
    alice.shares("photos", "cat")
    alice.shares("recipes", "soup")
    assert bob.look().count("Open folder") == 2
    bob.open("recipes", alice, tmp_path / "recipes")
    shown = bob.look()
    assert "photos" in shown and shown.count("Open folder") == 1
    assert "notice-err" not in bob.open("photos", alice, tmp_path / "photos")
    assert (tmp_path / "photos" / "notes.txt").read_text() == "cat"
    assert "No new folders" in bob.look()


def test_folders_of_the_same_name_stay_separate(people, tmp_path):
    alice, bob, carol = people[ALICE], people[BOB], people[CAROL]
    alice.shares("docs", "Alice's")
    carol.shares("docs", "Carol's")
    mine = bob.shares("docs", "Bob's")
    shown = bob.look()
    assert "shared by Alice" in shown and "shared by Carol" in shown
    assert shown.count("Another folder is also called docs") == 2
    assert "docs from Alice" in shown and "docs from Carol" in shown
    assert "notice-err" not in bob.open("docs", alice, tmp_path / "docs from Alice")
    assert "notice-err" not in bob.open("docs", carol, tmp_path / "docs from Carol")

    for folder, text in ((mine, "Bob's"), (tmp_path / "docs from Alice", "Alice's"), (tmp_path / "docs from Carol", "Carol's")):
        assert (folder / "notes.txt").read_text() == text
    labels = {niche["label"] for niche in files.list_niches(bob.root, BOB, bob.context)}
    assert len(labels) == 3
    page = bob.web.get("/").text
    assert all(label in page for label in labels)

    # The name alone no longer says which folder, so nothing guesses.
    ids = [person.ids["docs"] for person in (alice, bob, carol)]
    with pytest.raises(sync.NicheNameError) as asked:
        sync.resolve_niche(bob.root, bob.context, "docs")
    assert all(id_ in str(asked.value) for id_ in ids)
    assert bob.web.get(f"/teams/{TEAM}/niches/docs").status_code == 404
    with pytest.raises(ValueError, match="already a folder called 'docs'"):
        files.create_niche(bob.root, BOB, bob.context, "docs", signer=bob.signer)


@pytest.fixture
def ignoring(tmp_path, monkeypatch):
    """A person whose own Git settings ignore *.log, so that Git never mentions those files."""
    (tmp_path / "ignore").write_text("*.log\n")
    (tmp_path / "gitconfig").write_text(f'[core]\n\texcludesFile = "{tmp_path / "ignore"}"\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))


def _adds(person, name, folder, path, text):
    (folder / path).parent.mkdir(exist_ok=True)
    (folder / path).write_text(text)
    gitCmd(["--git-dir", str(files._niche_git_dir(person.root, person.context, name)),
            "--work-tree", str(folder), "add", "--force", path])
    files.publish(person.root, person.me, person.context, name, folder, signer=person.signer)
    person.uploads(name)


@pytest.mark.parametrize("ignored_by", ["person", "team"])  # Git itself would replace the file only for "team"
@pytest.mark.parametrize("both_changed", [False, True])
@pytest.mark.parametrize("theirs, mine", [("day.log", "day.log"), ("day.log/one.txt", "day.log"), ("old/day.log", "old/day.log")])
def test_a_merge_never_replaces_an_ignored_file(people, tmp_path, ignoring, ignored_by, both_changed, theirs, mine):
    alice, bob, copy = people[ALICE], people[BOB], tmp_path / "copy"
    folder = alice.shares("recipes", "soup")
    if ignored_by == "team":
        _adds(alice, "recipes", folder, ".gitignore", "*.log\n")
    bob.look()
    assert "notice-err" not in bob.open("recipes", alice, copy)
    if both_changed:  # Git takes a different path here, with different safeguards
        (copy / "bob.txt").write_text("bob")
        files.publish(bob.root, BOB, bob.context, alice.ids["recipes"], copy, signer=bob.signer)
    _adds(alice, "recipes", folder, theirs, "Alice's")
    (copy / mine).parent.mkdir(exist_ok=True)
    (copy / mine).write_text("Bob's")

    shown = bob.merges("recipes", alice)
    assert f"already in this folder and that Files hasn&#39;t saved: {mine}" in shown
    assert (copy / mine).read_text() == "Bob's"
    (copy / mine).rename(tmp_path / "moved")
    assert "Merged parked changes" in bob.merges("recipes", alice)
    assert (copy / theirs).read_text() == "Alice's"


def test_a_file_whose_name_differs_only_in_case_is_not_replaced(people, tmp_path):
    (tmp_path / "Case").touch()
    if (tmp_path / "case").exists():
        pytest.skip("this disk treats the two names as one file")
    alice, bob, copy = people[ALICE], people[BOB], tmp_path / "copy"
    folder = alice.shares("recipes", "soup")
    _adds(alice, "recipes", folder, ".gitignore", "*.log\n")
    _adds(alice, "recipes", folder, "Day.log", "Alice's old one")
    bob.look()
    bob.open("recipes", alice, copy)
    _adds(alice, "recipes", folder, "day.log", "Alice's new one")
    (copy / "day.log").write_text("Bob's")
    assert "hasn&#39;t saved: day.log" in bob.merges("recipes", alice)
    assert (copy / "day.log").read_text() == "Bob's"


def test_publish_leaves_out_what_the_person_ignores(people, ignoring):
    alice = people[ALICE]
    folder = alice.shares("recipes", "soup")
    (folder / "day.log").write_text("private")
    (folder / "extra.txt").write_text("more")
    where = alice.root, ALICE, alice.context, "recipes", folder
    assert [entry["path"] for entry in files.status(*where)] == ["extra.txt"]
    files.publish(*where, signer=alice.signer)
    git_dir = files._niche_git_dir(alice.root, alice.context, "recipes")
    assert "day.log" not in gitCmd(["--git-dir", str(git_dir), "ls-tree", "--name-only", "HEAD"]).stdout


def test_a_file_put_in_a_new_copy_while_it_is_fetched_survives(people, tmp_path, ignoring, monkeypatch):
    alice, bob, copy = people[ALICE], people[BOB], tmp_path / "copy"
    folder = alice.shares("recipes", "soup")
    _adds(alice, "recipes", folder, "day.log", "Alice's")
    bob.look()
    before, meanwhile = files.merge_registry, files.merge_niche

    async def late(real, name, *args, **kwargs):
        copy.mkdir(exist_ok=True)
        (copy / name).write_text("Bob's")
        return await real(*args, **kwargs)

    monkeypatch.setattr(files, "merge_registry", functools.partial(late, before, "day.log"))
    assert "already has something in it" in bob.open("recipes", alice, copy)
    assert [(path.name, path.read_text()) for path in copy.iterdir()] == [("day.log", "Bob's")]
    monkeypatch.setattr(files, "merge_registry", before)

    (copy / "day.log").unlink()
    monkeypatch.setattr(files, "merge_niche", functools.partial(late, meanwhile, "day.log"))
    assert "already in this folder" in bob.open("recipes", alice, copy)
    assert [(path.name, path.read_text()) for path in copy.iterdir()] == [("day.log", "Bob's")]


def test_attaching_a_folder_again_keeps_what_changed_meanwhile(people, tmp_path):
    alice = people[ALICE]
    folder, name = alice.shares("recipes", "soup"), "recipes"
    where = alice.root, ALICE, alice.context, name
    files.remove_checkout(*where, folder)
    (folder / "notes.txt").write_text("stew")
    with pytest.raises(files.LocalFilesInTheWayError) as refused:
        files.add_checkout(*where, folder)
    assert refused.value.paths == ["notes.txt"] and (folder / "notes.txt").read_text() == "stew"
    assert files.get_checkout(*where) is None
    (folder / "notes.txt").write_text("soup")
    files.add_checkout(*where, folder)  # only what the team has already
    files.remove_checkout(*where, folder)
    (folder / "extra.txt").write_text("mine")
    with pytest.raises(files.FolderNotEmptyError) as refused:
        files.add_checkout(*where, folder)
    assert refused.value.names == ["extra.txt"] and files.get_checkout(*where) is None
    files.add_checkout(*where, folder, share_existing=True)
    assert (folder / "extra.txt").read_text() == "mine"


def test_a_folder_that_holds_something_is_attached_only_after_a_yes(people, tmp_path):
    alice, folder = people[ALICE], tmp_path / "recipes"
    (folder / "private").mkdir(parents=True)
    (folder / "private" / "diary.txt").write_text("dear diary")
    (folder / "old soup.txt").write_text("leeks")
    niche = files.create_niche(alice.root, ALICE, alice.context, "recipes", signer=alice.signer)
    page = f"/teams/{TEAM}/niches/{niche}/checkouts"
    asked = alice.web.post(page, data={"dest_path": str(folder)}).text
    assert "old soup.txt" in asked and "private/" in asked and "Attach it anyway" in asked
    assert files.get_checkout(alice.root, ALICE, alice.context, niche) is None
    alice.web.post(page, data={"dest_path": str(folder), "share_existing": "true"})
    assert files.get_checkout(alice.root, ALICE, alice.context, niche) == str(folder)


def test_a_teammate_may_change_the_case_of_a_file_name(people, tmp_path):
    alice, bob, copy = people[ALICE], people[BOB], tmp_path / "copy"
    folder = alice.shares("recipes", "soup")
    bob.look()
    bob.open("recipes", alice, copy)
    git = ["--git-dir", str(files._niche_git_dir(alice.root, alice.context, "recipes")), "--work-tree", str(folder)]
    gitCmd(["-C", str(folder), *git, "mv", "notes.txt", "Notes.txt"])
    files.publish(alice.root, ALICE, alice.context, "recipes", folder, signer=alice.signer)
    alice.uploads("recipes")
    assert "Merged parked changes" in bob.merges("recipes", alice)
    assert [path.name for path in copy.iterdir()] == ["Notes.txt"]


@pytest.mark.parametrize("where, complaint", [
    ("used", "already has something in it"), ("used/thesis.txt", "already has something in it"),
    ("copy", "Type the whole path"),
])
def test_a_copy_goes_only_somewhere_new_or_empty(people, tmp_path, where, complaint):
    people[ALICE].shares("recipes", "soup")
    bob = people[BOB]
    (tmp_path / "used").mkdir()
    (tmp_path / "used" / "thesis.txt").write_text("precious")
    bob.look()
    shown = bob.open("recipes", people[ALICE], where if where == "copy" else tmp_path / where)
    assert complaint in shown
    assert bob.folders() == []
    assert [path.name for path in (tmp_path / "used").iterdir()] == ["thesis.txt"]


def _uploads_list(person, *, sql=(), data=None, extra=None):
    """Upload a list of folders that this app would not have written."""
    checkout = files._registry_checkout_dir(person.root, person.context)
    path = checkout / registry.FILENAME
    if data is not None:
        path.write_bytes(data)
    conn = sqlite3.connect(path) if sql else None
    for statement in sql:
        conn.execute(*statement)
        conn.commit()
    if conn:
        conn.close()
    if extra:
        (checkout / extra).write_text("surprise")
    where = ["--git-dir", str(files._registry_git_dir(person.root, person.context)), "--work-tree", str(checkout)]
    gitCmd([*where, "add", "--all"])
    gitCmd([*where, "commit", "-m", person.signer.message("bad", files.REGISTRY_PURPOSE)], env=person.signer.env)
    anyio.run(functools.partial(files.push_registry, person.root, person.me, person.context,
                                _store(person.base, person.me, "registry"), signer=person.signer))


@pytest.mark.parametrize("id_, name", [
    (b"1" * 16, "."), (b"1" * 16, "../../evil"), (b"1" * 16, b"docs"), (b"1" * 16, "OTHER"),
    (b"1" * 16, "ab" * 16), (b"short", "docs"), ("../../../evil", "docs"),
])
def test_a_bad_entry_in_a_teammates_list_is_ignored(people, tmp_path, id_, name):
    alice, bob = people[ALICE], people[BOB]
    alice.shares("recipes", "soup")
    _uploads_list(alice, sql=[("INSERT INTO niche VALUES (?, ?, 'now')", (id_, name))])
    assert bob.look().count("Open folder") == 1
    assert "notice-err" not in bob.open("recipes", alice, tmp_path / "recipes")
    assert bob.folders() == ["recipes"]
    assert bob.web.get("/").status_code == 200


@pytest.mark.parametrize("bad", [
    {"data": b"not a database"},
    {"data": b""},
    {"sql": [("CREATE TRIGGER sneaky AFTER INSERT ON niche BEGIN DELETE FROM niche; END",)]},
    {"sql": [("CREATE TABLE more (x)",)]},
    {"extra": "registry.db-journal"},  # SQLite would replay it into the list
    {"extra": ".gitattributes"},
    {"extra": "sqlite3.py"},
])
def test_an_unusable_list_is_reported_and_never_merged(people, tmp_path, bad):
    alice, bob, carol = people[ALICE], people[BOB], people[CAROL]
    alice.shares("recipes", "soup")
    carol.shares("maps", "here")
    bob.look()  # while Alice's list was still good
    bob.shares("photos", "cat")
    _uploads_list(alice, **bad)
    if bad.get("data") == b"":
        # An empty file is an empty list, as before anyone makes a folder.
        assert "recipes" not in bob.look()
        return
    shown = bob.look()
    assert "Alice: The list of folders" in shown and "maps" in shown and "recipes" not in shown
    assert "That folder isn&#39;t waiting" in bob.open("recipes", alice, tmp_path / "recipes")
    with pytest.raises(files.BadRegistryError):
        anyio.run(functools.partial(files.merge_registry, bob.root, BOB, bob.context, ALICE, signer=bob.signer))
    assert bob.folders() == ["photos"]


def test_two_versions_of_one_entry_stop_the_merge(people, tmp_path):
    alice, bob = people[ALICE], people[BOB]
    alice.shares("recipes", "soup")
    bob.look()
    bob.open("recipes", alice, tmp_path / "recipes")
    for person, name in ((alice, "soups"), (bob, "stews")):
        _uploads_list(person, sql=[("UPDATE niche SET name = ?", (name,))])
    bob.look()
    head = lambda: files._resolve_ref(files._registry_git_dir(bob.root, bob.context), "HEAD")  # noqa: E731
    before = head()
    with pytest.raises(files.MergeWouldConflictError):
        anyio.run(functools.partial(files.merge_registry, bob.root, BOB, bob.context, ALICE, signer=bob.signer))
    assert bob.folders() == ["stews"] and head() == before


def test_one_teammates_broken_storage_does_not_hide_the_others(people, monkeypatch, tmp_path):
    people[ALICE].shares("recipes", "soup")
    working = sync.make_peer_registry_remote

    def remote(who, session):
        if who == CAROL:
            raise sync.StoreError("out of reach")
        return working(who, session)

    monkeypatch.setattr(sync, "make_peer_registry_remote", remote)
    shown = people[BOB].look()
    assert "recipes" in shown and "Couldn&#39;t fetch the list of folders from Carol" in shown


def test_without_a_session_the_page_offers_to_connect(people):
    sync.clear_session_token(TEAM)
    shown = people[BOB].look()
    assert "connect to this team" in shown and "Request team session" in shown
