"""Micro tests: the page says what a merge would do, and the merge then does that."""

import re

import pytest
from cod_sync.git import gitCmd

from ssc_files import files, sync
from ssc_files.preview import Clash, merge_preview
from test_shared_folders import ALICE, BOB, TEAM, people  # noqa: F401 (people is a fixture)

PHOTO = b"\x89PNG\0" + bytes(range(256))
LINES = [f"line {n}\n" for n in range(20)]


class Pair:
    """Alice and Bob, who both have the folder "recipes" and start with the same files."""

    def __init__(self, people, tmp_path, start):
        self.alice, self.bob = people[ALICE], people[BOB]
        self.hers = self.alice.shares("recipes", "soup")
        self.niche = self.alice.ids["recipes"]
        self.save(self.alice, self.hers, start)
        self.alice.uploads("recipes")
        self.his = tmp_path / "his"
        self.bob.look()
        assert "Your copy of recipes" in self.bob.open("recipes", self.alice, self.his)
        self.where = f"/teams/{TEAM}/niches/{self.niche}"

    def save(self, person, folder, changes):
        for name, content in changes.items():
            path = folder / name
            if content is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content if isinstance(content, bytes) else content.encode())
        files.publish(person.root, person.me, person.context, self.niche, folder, signer=person.signer)

    def alice_shares(self, changes):
        self.save(self.alice, self.hers, changes)
        self.alice.uploads("recipes")

    def post(self, action, **data):
        return self.bob.web.post(f"{self.where}/{action}", data={"from_teammate_id": ALICE, **data}).text

    def preview(self):
        return merge_preview(self.bob.root, BOB, self.bob.context, self.niche, ALICE)

    def head(self):
        return files._resolve_ref(files._niche_git_dir(self.bob.root, self.bob.context, self.niche), "HEAD")


@pytest.fixture
def pair(people, tmp_path):  # noqa: F811
    return lambda start: Pair(people, tmp_path, start)


def contents(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_the_list_is_what_the_merge_does(pair):
    both = pair({"bread.txt": "flour", "old.txt": "stale", "long.txt": "".join(LINES),
                 "a.txt": "".join(f"a {n}\n" for n in range(20)), "same.txt": "one"})
    both.save(both.bob, both.his, {"long.txt": "".join(["Bob\n", *LINES[1:]]), "same.txt": "two", "mine.txt": "Bob's"})
    both.alice_shares({
        "sub/soup.txt": "leek", "bread.txt": "rye", "old.txt": None, "same.txt": "two",
        "long.txt": "".join([*LINES[:-1], "Alice\n"]),
        "b.txt": (both.hers / "a.txt").read_text(), "a.txt": None})
    shown = both.post("fetch")
    preview, before = both.preview(), contents(both.his)
    assert (preview.added, preview.changed, preview.combined) == (["sub/soup.txt"], ["bread.txt"], ["long.txt"])
    assert (preview.deleted, preview.renamed, preview.clashes) == (["old.txt"], [("a.txt", "b.txt")], [])
    for words in ("Adds sub/soup.txt", "Changes bread.txt", "Combines your changes and Alice's in long.txt",
                  "Deletes old.txt", "Renames a.txt to b.txt"):
        assert words in shown
    # Both made the same change to this one, and only Bob has the other.
    assert "same.txt" not in shown and "mine.txt" not in shown

    assert "Merged parked changes" in both.post("merge", shown=preview.shown)
    after = contents(both.his)
    assert after.keys() - before.keys() == {"sub/soup.txt", "b.txt"}
    assert before.keys() - after.keys() == {"old.txt", "a.txt"}
    assert {name for name in after.keys() & before.keys() if after[name] != before[name]} == {"bread.txt", "long.txt"}


def test_it_says_which_files_need_the_person_and_what_will_be_there(pair):
    both = pair({"cake.txt": "plain", "photo.png": PHOTO, "hers.txt": "x", "his.txt": "x"})
    both.save(both.bob, both.his, {"cake.txt": "lemon", "photo.png": PHOTO + b"Bob", "hers.txt": None, "his.txt": "Bob"})
    both.alice_shares({"cake.txt": "cocoa", "photo.png": PHOTO + b"Alice", "hers.txt": "Alice", "his.txt": None,
                       "new.txt": "n"})
    shown = both.post("fetch")
    clashes = [Clash("cake.txt", "marked"), Clash("hers.txt", "you_deleted"),
               Clash("his.txt", "they_deleted"), Clash("photo.png", "binary")]
    assert sorted(both.preview().clashes, key=lambda clash: clash.path) == clashes
    assert shown.count("Needs you:") == 4 and "publishing keeps it instead of Alice's" in shown
    assert "Adds new.txt" in shown and "Adds hers.txt" not in shown

    after = both.post("merge", shown=both.preview().shown)
    folder = contents(both.his)
    assert folder["photo.png"] == PHOTO + b"Bob" and folder["hers.txt"] == b"Alice" and folder["his.txt"] == b"Bob"
    assert b"<<<<<<<" in folder["cake.txt"]
    # The merge is open now, so the page says what is left to do and doesn't offer to begin it again.
    assert after.count("haven't finished") == 1 and after.count("Needs you:") == 4
    assert "Adds new.txt" not in after and "Merge Changes" not in after

    both.save(both.bob, both.his, {"cake.txt": "both"})
    assert "haven't finished" not in both.bob.web.get(f"{both.where}/peer_panel").text


def test_an_unfinished_merge_stays_on_the_page_whatever_arrives(pair):
    both = pair({"photo.png": PHOTO, "bread.txt": "flour"})
    both.save(both.bob, both.his, {"photo.png": PHOTO + b"Bob"})
    both.alice_shares({"photo.png": PHOTO + b"Alice"})
    both.post("fetch")
    both.post("merge", shown=both.preview().shown)

    both.alice_shares({"bread.txt": "rye"})
    for page in both.post("fetch"), both.bob.web.get(f"{both.where}/peer_panel").text:
        assert page.count("haven't finished") == 1 and page.count("Needs you: photo.png") == 1
        assert "publishing keeps it instead of the other one" in page and "Finish the merge above first" in page
        assert "Merge Changes" not in page and "Changes bread.txt" not in page

    both.save(both.bob, both.his, {})
    page = both.bob.web.get(f"{both.where}/peer_panel").text
    assert "haven't finished" not in page and "Changes bread.txt" in page and "Merge Changes" in page


def test_a_rename_that_also_changes_the_file_says_so(pair):
    both = pair({"a.txt": "".join(LINES)})
    both.alice_shares({"b.txt": "".join(["Alice\n", *LINES[1:]]), "a.txt": None})
    assert "Renames a.txt to b.txt, and changes it" in both.post("fetch")
    assert (both.preview().renamed, both.preview().rewritten) == ([], [("a.txt", "b.txt")])


def test_a_file_renamed_by_one_and_rewritten_by_both(pair):
    both = pair({"a.txt": "".join(LINES)})
    both.save(both.bob, both.his, {"a.txt": "".join(["Bob\n", *LINES[1:]])})
    both.alice_shares({"b.txt": "".join(["Alice\n", *LINES[1:]]), "a.txt": None})
    both.post("fetch")
    preview = both.preview()
    assert preview.deleted == ["a.txt"] and preview.clashes == [Clash("b.txt", "marked")]


def test_a_rarer_conflict_is_shown_in_gits_words(pair):
    both = pair({"a.txt": "".join(LINES)})
    both.save(both.bob, both.his, {"his-name.txt": "".join(LINES), "a.txt": None})
    both.alice_shares({"her-name.txt": "".join(LINES), "a.txt": None})
    assert "Git says: CONFLICT (rename/rename)" in both.post("fetch")
    assert {clash.kind for clash in both.preview().clashes} == {"other"}


def test_a_merge_does_only_what_was_shown(pair):
    both = pair({"bread.txt": "flour"})
    both.alice_shares({"bread.txt": "rye"})
    shown = re.search(r'name="shown" value="([^"]+)"', both.post("fetch"))[1]
    assert shown == both.preview().shown
    head = both.head()

    # Another tab fetches something newer.
    both.alice_shares({"bread.txt": None})
    both.post("fetch")
    refused = both.post("merge", shown=shown)
    assert "nothing was merged" in refused and "Deletes bread.txt" in refused
    assert both.head() == head and (both.his / "bread.txt").read_text() == "flour"

    # Bob saves something, so the result would differ.
    shown = both.preview().shown
    both.save(both.bob, both.his, {"bread.txt": "oats"})
    assert "nothing was merged" in both.post("merge", shown=shown)
    assert (both.his / "bread.txt").read_text() == "oats"


def test_a_save_while_the_hub_checks_the_history_stops_the_merge(pair, monkeypatch):
    both = pair({"bread.txt": "flour"})
    both.alice_shares({"bread.txt": "rye"})
    both.post("fetch")
    real = files._authorize_history

    async def slow(git_dir, ref, signer):
        result = await real(git_dir, ref, signer)
        if "registry" not in str(git_dir):
            both.save(both.bob, both.his, {"mine.txt": "late"})
        return result

    monkeypatch.setattr(files, "_authorize_history", slow)
    assert "nothing was merged" in both.post("merge", shown=both.preview().shown)
    assert (both.his / "bread.txt").read_text() == "flour"


def test_it_says_what_to_do_first(pair):
    both = pair({"bread.txt": "flour", ".gitignore": "*.log\n"})
    both.save(both.alice, both.hers, {".gitignore": "", "day.log": "hers"})
    both.alice.uploads("recipes")
    (both.his / "day.log").write_text("his")
    assert "First move or rename day.log" in both.post("fetch")
    (both.his / "bread.txt").write_text("unsaved")
    shown = both.bob.web.get(f"{both.where}/peer_panel").text
    assert "First publish your own changes to bread.txt" in shown


def test_folders_that_began_separately_are_not_offered(pair):
    both = pair({"bread.txt": "flour"})
    both.alice_shares({"bread.txt": "rye"})
    both.post("fetch")
    git = ["--git-dir", str(files._niche_git_dir(both.bob.root, both.bob.context, both.niche))]
    tree = gitCmd(git + ["rev-parse", "HEAD^{tree}"]).stdout.strip()
    alone = gitCmd(git + ["-c", "user.name=b", "-c", "user.email=b@example.invalid",
                          "commit-tree", tree, "-m", "alone"]).stdout.strip()
    gitCmd(git + ["update-ref", "refs/heads/main", alone])
    shown = both.bob.web.get(f"{both.where}/peer_panel").text
    assert "began separately" in shown and "Merge Changes" not in shown


def test_news_only_in_the_list_of_folders(pair):
    both = pair({"bread.txt": "flour"})
    both.alice.shares("letters", "dear")
    assert "change any file in this folder" in both.post("fetch")
    assert "Merged parked changes" in both.post("merge", shown=both.preview().shown)
    assert "letters" in both.bob.folders()


def test_without_a_folder_there_is_no_list(pair):
    both = pair({"bread.txt": "flour"})
    both.alice_shares({"bread.txt": "rye"})
    both.bob.web.post(f"{both.where}/checkouts/remove", data={"checkout_path": str(both.his)})
    assert both.preview() is None
    assert "Attach a folder above" in both.post("fetch")
