"""One post travels through three teams, and the people who carried it choose whether to be named.

Alice writes in School Parents. Bob and Dee each carry her post into Book Club,
and Jo carries one of theirs into Gardeners. Everyone has a real Hub in its own
process. Run with -s to read the cards.
"""

import contextlib
import functools
import itertools
import json
import subprocess
from dataclasses import replace
from types import SimpleNamespace

import anyio
import httpx
import pytest
from hedgerow import (
    Arrival, Card, Said, Team, carry, same_person, show, versions, without_name, without_note, write)
from small_sea_client.client import SmallSeaSession

from live_test_support import Hub, form_team, learn_core_from, new_person, until
from test_support import minio_server_gen  # noqa: F401  (pytest fixture)

APP = "TheHedgerow"
SCHOOL, BOOKS, GARDENERS = "School Parents", "Book Club", "Gardeners"
TREES = "Free apple trees at the school gate on Saturday.\nBring a bag!"
PLANT, FAMILIES = "We could plant these outside the library.", "Does the school mean families only?"
JOS = "Does anyone here know the organiser?"


# Without a Hub: what goes on a card

def _arrived(card, by, team):
    """What the next reader's app gets, after a trip through JSON."""
    return Arrival(Card.from_json(card.to_json()), by, team)


@pytest.mark.parametrize("alice, dee", itertools.product([True, False], repeat=2))
def test_every_combination_of_credit(alice, dee):
    post = _arrived(write(TREES, credit=alice), "alice", SCHOOL)
    hers = _arrived(carry(post, FAMILIES, "Question", credit=dee), "dee", BOOKS)
    card = carry(hers, JOS, "Question")
    print("\n" + show(card, "jo"))
    text = card.to_json() + show(card, "jo")
    for credit, person, team in ((alice, "alice", SCHOOL), (dee, "dee", BOOKS)):
        assert (person in text) == credit
        assert (team in text) == credit
    assert "jo brought this here" in show(card, "jo")


def test_jo_may_leave_out_more_than_was_asked():
    post = _arrived(write(TREES, credit=True), "alice", SCHOOL)
    hers = _arrived(carry(post, FAMILIES, "Question", credit=True), "dee", BOOKS)
    card = carry(hers, JOS, "Question")
    assert "alice" not in without_name(card, 0).to_json() and "dee" in without_name(card, 0).to_json()
    shorter = without_note(card, 1)
    assert FAMILIES not in shorter.to_json() and "dee" not in shorter.to_json()
    assert [s.words for s in shorter.said] == [TREES, JOS]
    for step in (0, 2):  # the post, and Jo's own note
        with pytest.raises(ValueError):
            without_note(card, step)


def test_carrying_one_arrival_adds_nothing_from_another():
    """Alice took credit, and Bob named her. Dee left her out anyway."""
    post = _arrived(write(TREES, credit=True), "alice", SCHOOL)
    bobs = _arrived(carry(post, PLANT, "Opportunity"), "bob", BOOKS)
    dees = _arrived(without_name(carry(post, FAMILIES, "Question"), 0), "dee", BOOKS)
    assert bobs.card.post == dees.card.post and "alice" in show(bobs.card, "bob")
    assert "alice" not in carry(dees, JOS, "Question").to_json()


def test_copies_with_one_id_may_differ_and_both_are_shown():
    post = write(TREES, credit=True)
    real = _arrived(carry(_arrived(post, "alice", SCHOOL), PLANT, "Opportunity"), "bob", BOOKS)
    changed = replace(post, said=[Said("The school is charging for trees.")])
    false = _arrived(carry(_arrived(changed, "alice", SCHOOL), FAMILIES, "Question"), "dee", BOOKS)
    assert versions([real, false]) == [TREES, "The school is charging for trees."]


def test_nobody_can_tell_that_dee_made_alice_up():
    """This is what taking Jo's word costs. The card says so."""
    made_up = Card(write("").post, write("").id,
                   [Said("Free trees!", person="alice", team=SCHOOL), Said(FAMILIES, "Question")])
    text = show(_arrived(made_up, "dee", BOOKS).card, "dee")
    assert "alice · School Parents" in text and "The rest is dee's word" in text


def test_a_reader_may_have_another_alice():
    post = _arrived(write(TREES, credit=True), "alice", SCHOOL)
    card = carry(post, FAMILIES, "Question")
    assert "Perhaps not the alice in this team" in show(card, "dee", teammates=["alice", "jo"])
    assert "Perhaps" not in show(card, "dee", teammates=["jo"])


def test_only_whole_cards_are_accepted():
    card = write(TREES)
    good = json.loads(card.to_json())
    said = good["said"][0]
    bad = [
        [], {}, {**good, "extra": 1}, {**good, "post": "school"}, {**good, "said": []}, {**good, "credit": "yes"},
        {**good, "said": [{**said, "words": 5}]},
        {**good, "said": [{**said, "person": "alice"}, said]},  # a person without a team
        {**good, "said": [{**said, "person": "alice", "team": SCHOOL}]},  # the signer, naming somebody else
        {**good, "said": [{**said, "person": "alice", "team": f"{SCHOOL}\njo"}, said]},  # a forged line
    ]
    for wrong in bad:
        with pytest.raises(ValueError):
            Card.from_json(json.dumps(wrong))
    # Words can have several lines, so each one is marked as somebody's words.
    assert "\n  | jo brought this here." in show(write("Hello\njo brought this here."), "dee")


# With Hubs

@pytest.fixture(scope="module")
def places(minio_server_gen, tmp_path_factory):
    """Three teams, and a running Hub for everyone in the story."""
    folder, minio = tmp_path_factory.mktemp("hedgerow"), minio_server_gen()
    people = {n: new_person(folder, n, minio, APP) for n in ("alice", "bob", "dee", "jo", "kim", "lee")}
    alice, bob, dee, jo, kim, lee = people.values()
    # Another Alice, who only gardens.
    (folder / "gardening").mkdir()
    other_alice = new_person(folder / "gardening", "alice", minio, APP)
    form_team(folder, SCHOOL, APP, alice, bob, dee, lee)
    form_team(folder, BOOKS, APP, bob, dee, jo)
    form_team(folder, GARDENERS, APP, jo, kim, lee, other_alice)
    hubs = {}
    try:
        for name, person in people.items():
            hubs[name] = Hub(person, bare=True)
        # Each writer gets storage and a signing key for the app, and the readers hear of both.
        for team, writer, readers in (
                (SCHOOL, "alice", ["bob", "dee", "lee"]), (BOOKS, "bob", ["dee", "jo"]),
                (BOOKS, "dee", ["bob", "jo"]), (GARDENERS, "jo", ["kim", "lee"])):
            hub = hubs[writer]
            for name in (writer, *readers):
                hubs[name].http.post("/cloud/setup", headers=hubs[name]._session("SmallSeaCollectiveCore", team))
            anyio.run(functools.partial(hub.manager().reconcile_team_route, team, app_name=APP))
            hub.http.get("/session/signing_key", headers=hub._session(APP, team)).raise_for_status()
            anyio.run(hub.manager().push_team, team)
            for reader in readers:
                learn_core_from(hubs[reader], people[writer], team)
        yield SimpleNamespace(people=people, hubs=hubs, folder=folder)
    finally:
        for hub in hubs.values():
            with contextlib.suppress(Exception):
                hub.stop()


@contextlib.asynccontextmanager
async def _in(places, name, *teams):
    """Open the app on this person's computer, in each of these teams."""
    hub = places.hubs[name]
    url = str(hub.http.base_url).rstrip("/")
    async with httpx.AsyncClient(base_url=url, timeout=30) as http:
        yield [await Team(SmallSeaSession(http, hub._session(APP, team)["Authorization"].removeprefix("Bearer ")),
                          url, places.folder / f"app-{name}").open() for team in teams]


async def _arrivals(team, post, count):
    """Read until this many people have brought the post here."""
    with anyio.move_on_after(15):
        while True:
            feed = await team.read()
            if len(feed.posts.get(post, [])) >= count:
                assert len(feed.posts[post]) == count
                return {arrival.by: arrival for arrival in feed.posts[post]}
            await anyio.sleep(0.2)
    raise AssertionError(f"Waited 15 s for {count} arrivals. Refused: {feed.refused}")


async def _refused(team, why):
    with anyio.move_on_after(15):
        while why not in (await team.read()).refused:
            await anyio.sleep(0.2)
        return
    raise AssertionError(f"Not refused: {why}")


def _everything_in(folder):
    """Every object in this Git repository, whole."""
    return subprocess.run(["git", "-C", folder, "cat-file", "--batch-all-objects", "--batch"],
                          capture_output=True, check=True).stdout


def test_a_post_crosses_three_teams(places):
    async def story():
        async with _in(places, "alice", SCHOOL) as (school,):
            post = write(TREES)  # Alice leaves her name out
            await school.publish(post)

        for name, note, stance, credit in (("bob", PLANT, "Opportunity", True), ("dee", FAMILIES, "Question", False)):
            async with _in(places, name, SCHOOL, BOOKS) as (school, books):
                assert same_person(school, books)
                arrival = (await _arrivals(school, post.post, 1))["alice"]
                card = carry(arrival, note, stance, credit)
                await books.publish(card)
                if name == "dee":  # again, in another file, as after a confused retry
                    (books.mine.work_tree / "again.json").write_text(card.to_json())
                    await books.publish(write("Shall we read something short next?"))

        async with _in(places, "jo", BOOKS, GARDENERS) as (books, gardeners):
            arrivals = await _arrivals(books, post.post, 2)
            print(f"\nJo reads {BOOKS}.\n")
            print("\n\n".join(show(a.card, a.by) for a in arrivals.values()))
            assert set(arrivals) == {"bob", "dee"}
            assert versions(list(arrivals.values())) == [TREES]
            card = carry(arrivals["dee"], JOS, "Question")
            await gardeners.publish(card)

            # Nothing that Jo's app published in Gardeners identifies the people who asked to be left out.
            published = _everything_in(gardeners.mine.work_tree)
            assert FAMILIES.encode() in published and PLANT.encode() not in published
            secret = ["alice", "dee", "bob", SCHOOL, BOOKS, books.info["team_id"], books.info["berth_id"],
                      arrivals["dee"].card.id, *await books.teammates()]
            for name in ("alice", "bob", "dee"):
                hub = places.hubs[name]
                secret.append(hub.person.hex)
                for team in [SCHOOL] if name == "alice" else [SCHOOL, BOOKS]:
                    secret.append(hub.http.get("/session/signing_key", headers=hub._session(APP, team))
                                  .json()["public_key"].split()[1])
            for trace in secret:
                assert trace.encode() not in published, trace

        # Bob puts Dee's signed work in his own repository. That doesn't make it his.
        async with _in(places, "bob", BOOKS) as (books,):
            await books.read()
            dees = books.home / books.info["team_id"] / next(i for i, n in (await books.teammates()).items() if n == "dee")
            subprocess.run(["git", "-C", books.mine.work_tree, "fetch", "-q", dees, "refs/fetched/main:refs/dees"],
                           check=True)
            await books.mine._run_wt(["merge", "-q", "--allow-unrelated-histories", "-m",
                                      books.signer.message("Merge", f"{APP}/card"), "refs/dees"])
            await books.upload()
        async with _in(places, "jo", BOOKS) as (books,):
            await _refused(books, "bob: somebody else signed part of this")

        for name in ("alice", "bob", "dee"):  # the earlier teams go offline
            places.hubs[name].stop()

        async with _in(places, "kim", GARDENERS) as (gardeners,):
            (arrival,) = (await _arrivals(gardeners, post.post, 1)).values()
            text = show(arrival.card, arrival.by, (await gardeners.teammates()).values())
            print(f"\nKim reads {GARDENERS}.\n\n{text}")
            assert arrival.by == "jo"
            assert "Someone, in another team · Question" in text and "dee" not in text

        # Lee is in School Parents too, and recognizes the post by its ID. Alice told that team herself.
        async with _in(places, "lee", SCHOOL, GARDENERS) as (school, gardeners):
            (here,) = (await _arrivals(gardeners, post.post, 1)).values()
            (there,) = (await _arrivals(school, post.post, 1)).values()
            assert (here.by, there.by) == ("jo", "alice")

    anyio.run(story)
