"""Alice, Bob and Carol find each other at a festival.

Each person's app talks to a real Hub in its own process, and positions go from
one Hub to another. Run with -s to read what each person sees. `Hub.asleep`
freezes a Hub, which stands in for a computer that is asleep or out of range.
"""

import asyncio
import base64
import contextlib
import functools
import json
import time

import anyio
import pytest
from rendezvous import AlreadyOpen, Following, Rendezvous, Sharing
from small_sea_manager import provisioning

from live_test_support import APP, TEAM, festival, hubs, learn_core_from, new_computer, until
from test_support import minio_server_gen  # noqa: F401  (pytest fixture)

GATE, STAGE, TENT = (51.15011, -2.58611), (51.15122, -2.58722), (51.15233, -2.58833)


@pytest.fixture(scope="module")
def storage(tmp_path_factory):
    return tmp_path_factory.mktemp("storage")


@pytest.fixture(scope="module")
def team(minio_server_gen, storage):
    with festival(minio_server_gen(root_dir=str(storage))) as people:
        yield people


@contextlib.asynccontextmanager
async def _apps(*running):
    """Open the app on each of these computers."""
    async with contextlib.AsyncExitStack() as stack:
        yield [await stack.enter_async_context(Rendezvous(
            str(hub.http.base_url).rstrip("/"), hub.app["Authorization"].removeprefix("Bearer ")))
            for hub in running]


async def _until(probe, what, seconds=15):
    with anyio.move_on_after(seconds):
        while True:
            found = probe()
            if hasattr(found, "__await__"):
                found = await found
            if found:
                return found
            await anyio.sleep(0.05)
    raise AssertionError(f"Waited {seconds} s, but not so: {what}")


async def _meet(sharer, follower, to, seconds=60):
    """One shares, and the other accepts."""
    await sharer.share_with(to.teammate_id, seconds)
    (invitation,) = await _until(follower.invitations, "an invitation arrived")
    await follower.follow(invitation)
    await _until(lambda: sharer.sharing[to.teammate_id].state == "connected", "they connected")
    return sharer.sharing[to.teammate_id], follower.following[invitation["with"]]


async def _show(moment, **apps):
    print(f"\n{moment}")
    for name, app in apps.items():
        print(*(f"  {name:12} {line}" for line in (await app.screen()).split("\n")), sep="\n")


def _reading(left, place):
    return json.dumps({"left": left, "at": place}).encode()


def test_an_older_position_never_replaces_a_newer_one():
    alice = Following("Alice")
    alice.report({"state": "connected", "seconds_left": 1000})
    alice.received(_reading(998, GATE))
    alice.received(_reading(1030, STAGE))  # taken earlier, and overtaken on the way
    assert alice.place == GATE
    for damaged in (b"", b"[]", b'{"left": 5}', b'{"left": NaN, "at": [1, 2]}', b'{"left": 5, "at": [1, "x"]}'):
        alice.received(damaged)
    assert alice.place == GATE


def test_the_age_counts_from_the_reading_and_not_from_its_arrival():
    alice = Following("Alice")
    alice.report({"state": "connected", "seconds_left": 1000})
    alice.received(_reading(1000 + 1800, GATE))  # it sat in a sleeping computer for half an hour
    assert alice.age() == pytest.approx(1800, abs=1)


def test_a_position_disappears_at_the_end_even_if_the_hub_says_nothing():
    alice = Following("Alice")
    alice.report({"state": "connected", "seconds_left": 0.05})
    alice.received(_reading(0.05, GATE))
    assert "51.15011" in alice.line()
    time.sleep(0.06)
    assert alice.line() == "You can't see where Alice is: time ran out."


@pytest.mark.parametrize("ways", [{}, {"on_network": True, "hidden": True}], ids=["iroh", "webrtc"])
def test_three_people_find_each_other(team, tmp_path, ways):
    """The app is the same, whichever way the Hubs connect."""
    alice, bob, carol = team.alice, team.bob, team.carol
    with hubs(alice, bob, carol, **ways) as running:
        # Bob joined before Carol did, so he hasn't heard of her yet.
        anyio.run(running[0].manager().push_team, TEAM)
        learn_core_from(running[1], alice)
        laptop = new_computer(running, running[1], tmp_path / "laptop")

        async def story():
            async with _apps(*running) as (alices, bobs, carols):
                alices.moved(*GATE)
                bobs.moved(*TENT)
                await alices.share_with(bob.teammate_id, 60)
                (invitation,) = await _until(bobs.invitations, "Bob got the invitation")
                await _show("Alice invites Bob.", alice=alices, bob=bobs, carol=carols)
                assert await carols.invitations() == []

                await bobs.follow(invitation)
                following = bobs.following[alice.teammate_id]
                await _until(lambda: following.place == GATE, "Bob sees Alice")
                await _show("Bob accepts.", alice=alices, bob=bobs)
                assert alices.following == {}, "Alice sees Bob, who didn't share"

                await bobs.share_with(alice.teammate_id, 60)
                (back,) = await _until(alices.invitations, "Alice got Bob's invitation")
                await alices.follow(back)
                await _until(lambda: alices.following[bob.teammate_id].place == TENT, "Alice sees Bob")

                await _meet(alices, carols, carol)
                alices.moved(*STAGE)
                await _until(lambda: following.place == STAGE, "Bob sees Alice move")
                await _until(lambda: carols.following[alice.teammate_id].place == STAGE, "Carol sees Alice")
                await _show("Bob shares back, Carol joins, and Alice walks to the stage.",
                            alice=alices, bob=bobs, carol=carols)
                assert set(alices.sharing) == {bob.teammate_id, carol.teammate_id}
                assert set(carols.following) == {alice.teammate_id}, "Carol sees Bob, who didn't share with her"
                assert carol.teammate_id not in bobs.sharing

                # Bob's laptop wakes, and finds an invitation that his phone has answered.
                with hubs(laptop, **ways) as (laptop_hub,):
                    async with _apps(laptop_hub) as (laptops,):
                        (invitation,) = await _until(laptops.invitations, "the laptop found the invitation")
                        await laptops.follow(invitation)
                        answer = laptops.following[alice.teammate_id]
                        await _until(answer.over, "the laptop was told")
                        await _show("Bob's laptop wakes up.", laptop=laptops)
                        assert "another of your computers" in answer.line()
                assert not following.over()

                # Alice stops sharing with Bob. That changes nothing for Carol, or for what Bob shares.
                alices.stop(alices.sharing[bob.teammate_id])
                await _until(following.over, "Bob was told")
                await _show("Alice stops sharing with Bob.", alice=alices, bob=bobs, carol=carols)
                assert following.place is None
                assert alices.sharing[carol.teammate_id].state == "connected"
                assert alices.following[bob.teammate_id].state == "connected"

        anyio.run(story)


def test_nobody_can_see_me_without_my_screen_saying_so(team):
    with hubs(team.alice, team.bob) as running:
        async def story():
            async with _apps(*running) as (alices, bobs):
                alices.moved(*GATE)
                sharing, following = await _meet(alices, bobs, team.bob)
                with pytest.raises(AlreadyOpen):
                    await alices.share_with(team.bob.teammate_id, 60)
                assert alices.sharing[team.bob.teammate_id] is sharing

                # A second window opens. It shows the first one's session, and can start its own.
                async with _apps(running[0]) as (window,):
                    (line,) = await window.who_can_see_me()
                    assert line.startswith("bob can see where you are") and line.endswith("another window.")
                    await window.share_with(team.bob.teammate_id, 60)
                    (second,) = await _until(bobs.invitations, "the second invitation arrived")
                    with pytest.raises(AlreadyOpen):
                        await bobs.follow(second)
                    assert bobs.following[team.alice.teammate_id] is following

                    alices.stop(sharing)
                    await _until(following.over, "Bob was told")
                    (line,) = await alices.who_can_see_me()
                    assert line == "Waiting for bob to answer. The invitation can take a minute to reach them. You started this in another window."

                async def nobody():
                    return await alices.who_can_see_me() == ["bob can't see where you are: you stopped."]
                await _until(nobody, "closing the window ended its session")

                await alices.share_with(team.bob.teammate_id, 60)  # the first is over, so this may start
        anyio.run(story)


def test_two_quick_taps_start_one_session(team):
    with hubs(team.alice, team.bob) as running:
        async def story():
            async with _apps(running[0]) as (alices,):
                refused = []

                async def tap():
                    try:
                        await alices.share_with(team.bob.teammate_id, 60)
                    except AlreadyOpen:
                        refused.append(True)
                async with anyio.create_task_group() as taps:
                    taps.start_soon(tap)
                    taps.start_soon(tap)
                assert refused == [True]
                await _until(lambda: running[0].live(), "the Hub has the session")
                assert len(running[0].live()) == 1
        anyio.run(story)


def test_alice_drops_out_and_comes_back(team):
    with hubs(team.alice, team.bob) as running:
        async def story():
            async with _apps(*running) as (alices, bobs):
                alices.moved(*GATE)
                _sharing, following = await _meet(alices, bobs, team.bob)
                await _until(lambda: following.place == GATE, "Bob sees Alice")
                with running[0].asleep():
                    await _until(lambda: following.state == "interrupted", "Bob's Hub noticed", 40)
                    print("\nAlice's computer drops out.\n ", following.line())
                    assert following.place == GATE and following.age() > 25
                    alices.moved(*STAGE)
                await _until(lambda: following.place == STAGE, "Bob sees her again")
                await _show("It comes back.", alice=alices, bob=bobs)

        anyio.run(story)


def test_bob_is_away_until_after_the_end(team):
    with hubs(team.alice, team.bob) as running:
        async def story():
            async with _apps(*running) as (alices, bobs):
                alices.moved(*GATE)
                _sharing, following = await _meet(alices, bobs, team.bob, seconds=4)
                await _until(lambda: following.place == GATE, "Bob sees Alice")
                with running[1].asleep():
                    await anyio.sleep(following.left() + 0.1)
                    assert following.line() == "You can't see where alice is: time ran out."
                # Nothing starts again when his Hub wakes.
                await _until(lambda: following.state == "ended", "his Hub agrees")
                await anyio.sleep(2)
                assert await bobs.invitations() == [] and following.place is None

        anyio.run(story)


def _files_holding(root, *needles):
    return {str(f.relative_to(root)) for f in root.rglob("*") if f.is_file()
            for data in [f.read_bytes()] if any(n in data for n in needles)}


def test_a_new_computer_gets_the_files_and_not_the_trip(team, storage, tmp_path):
    traces = [str(number).encode() for number in GATE]
    schedule = b"The band starts at nine"

    with hubs(team.alice, team.bob) as running:
        alice_hub, bob_hub = running
        # Give Alice's app somewhere to keep ordinary files, and tell Bob where.
        anyio.run(functools.partial(alice_hub.manager().reconcile_team_route, TEAM, app_name=APP))
        anyio.run(alice_hub.manager().push_team, TEAM)
        learn_core_from(bob_hub, team.alice)
        alice_hub.http.post("/cloud_file", headers=alice_hub.app, json={
            "path": "schedule.txt", "data": base64.b64encode(schedule).decode()}).raise_for_status()

        async def trip():
            async with _apps(*running) as (alices, bobs):
                alices.moved(*GATE)
                sharing, following = await _meet(alices, bobs, team.bob)
                await _until(lambda: following.place == GATE, "Bob sees Alice")
                (session,) = alice_hub.live()
                assert _files_holding(storage, *traces) == set()
                alices.stop(sharing)
                await _until(following.over, "Bob was told")
                return session["id"]

        traces.append(anyio.run(trip).encode())

        computer = new_computer(running, bob_hub, tmp_path / "next-week")
        with hubs(computer) as (new_hub,):
            def schedule_arrived():
                response = new_hub.http.get("/peer_cloud_file", headers=new_hub.app, params={
                    "teammate_id": team.alice.teammate_id, "path": "schedule.txt"})
                return response.status_code == 200 and response.content

            assert until(schedule_arrived, "the new computer can read the schedule") == schedule
            assert new_hub.live() == []
    assert _files_holding(team.bob.root, b"SQLite format 3"), "the search looks inside files"
    for place in (computer.root, team.bob.root, team.alice.root, storage):
        assert _files_holding(place, *traces) == set()


def test_removing_bob_stops_the_sharing_and_says_why(minio_server_gen):
    with festival(minio_server_gen()) as team, hubs(team.alice, team.bob) as running:
        async def story():
            async with _apps(*running) as (alices, bobs):
                alices.moved(*GATE)
                sharing, following = await _meet(alices, bobs, team.bob)
                provisioning.remove_teammate(
                    team.alice.root, team.alice.hex, TEAM, team.bob.teammate_id)
                await _until(sharing.over, "Alice's Hub stopped")
                await _until(following.over, "Bob was told")
                print("\nAlice's team removes Bob.\n ", sharing.line(), "\n ", following.line())
                assert sharing.ended_because == "removed"

        anyio.run(story)


@pytest.mark.parametrize("told", [True, False])
def test_the_app_knows_its_own_sharing_while_it_starts(told):
    """The Hub can list a new session just before, or just after, it tells the app the session's ID."""
    async def story():
        app = Rendezvous("http://hub", "token")
        app.sharing["b0b"] = mine = Sharing("bob")

        async def hub_says(path):
            if path == "/session/peers":
                return {"peers": [{"teammate_id": "b0b", "label": "bob"}]}
            if told:
                mine.report({"id": "1", "state": "offered"})
            return {"live": [{"id": "1", "with": "b0b", "direction": "outgoing", "state": "offered"}]}

        app._get = hub_says
        (line,) = await app.who_can_see_me()
        assert "another window" not in line

    asyncio.run(story())
