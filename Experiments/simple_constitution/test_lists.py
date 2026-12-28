"""The same stories for options B and C together, checking predictions 62-76 in
BranchScoped/constitution-options.md.

    uv run pytest Experiments/simple_constitution
"""

from dataclasses import replace
from itertools import permutations

import pytest

from Experiments.simple_constitution.lists import TEAM, Computer, Version
from Experiments.simple_constitution.test_stories import (
    SIX,
    answers_given,
    asked,
    tell,
    tell_everyone,
)


def team(**owners):
    lists = {TEAM: Version(TEAM, frozenset(owners), "founders")}
    for owner, computers in owners.items():
        names = frozenset(f"{owner}-{c}" for c in computers)
        lists[owner] = Version(owner, names, "founders")
    return {
        name: Computer(name, owner, lists)
        for owner in owners
        for name in sorted(lists[owner].members)
    }


def what(computer):
    """Each question: whose list, whom it adds, and whom it drops."""
    return [(q.about, set(q.adds), set(q.drops)) for q in computer.questions()]


def carols_theft(alice=("desktop",)):
    pcs = team(alice=alice, bob=["desktop"], carol=["laptop", "phone"])
    return pcs, pcs["alice-desktop"], pcs["carol-laptop"], pcs["carol-phone"]


# What went well


@pytest.mark.parametrize("order", permutations(range(4)))
def test_two_offline_links_need_nobody(order):
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["desktop"])
    for person in ("alice", "bob"):
        pcs[f"{person}-laptop"] = pcs[f"{person}-desktop"].link(f"{person}-laptop")
    for _ in range(2):
        copies = [c.publish() for c in pcs.values() if c.owner != "carol"]
        for computer in pcs.values():
            for i in order:
                computer.receive(copies[i])
    assert asked(pcs) == []
    assert all(c.accepted() == set(pcs) for c in pcs.values())


def test_missing_a_version_in_the_middle_needs_nobody():
    pcs = team(alice=["desktop"], carol=["laptop"])
    alice, laptop = pcs.values()
    tablet = laptop.link("carol-tablet")
    tablet.link("carol-watch")
    tell(tablet, laptop)
    tell(laptop, alice)
    assert alice.questions() == [] and alice.accepts("carol-watch")


def test_one_question_drops_the_phone_and_all_it_linked():
    pcs, alice, laptop, phone = carols_theft()
    phone.link("thief-laptop")
    tell_everyone(phone, pcs)
    assert alice.accepts("thief-laptop")
    laptop.replace("carol", "carol-laptop")
    tell(laptop, alice)
    assert what(alice) == [("carol", set(), {"carol-phone", "thief-laptop"})]
    alice.answer("carol", follow=True)
    assert not alice.accepts("thief-laptop") and alice.questions() == []


def test_the_sleeping_laptop_drops_what_the_phone_linked():
    pcs, desktop, _, phone = carols_theft(alice=["desktop", "laptop"])
    sleeper = pcs["alice-laptop"]
    desktop.drop("carol", "carol-phone")
    phone.link("thief-laptop")
    tell(phone, sleeper)
    assert sleeper.accepts("thief-laptop")
    tell(desktop, sleeper)
    assert sleeper.questions() == []
    assert not sleeper.accepts("carol-phone") and not sleeper.accepts("thief-laptop")


def test_replacing_a_lost_phone():
    pcs = team(**SIX)  # carol-two is the phone
    carol = pcs["carol-one"]
    pcs["carol-three"] = carol.link("carol-three")
    carol.drop("carol", "carol-two")
    del pcs["carol-two"]
    tell_everyone(carol, pcs)
    for person in ("alice", "bob", "dave", "eve", "frank"):
        assert what(pcs[f"{person}-one"]) == [("carol", set(), {"carol-two"})]
        pcs[f"{person}-one"].answer("carol", follow=True)
        tell_everyone(pcs[f"{person}-one"], pcs)
    assert asked(pcs) == [] and answers_given(pcs) == 5
    assert all(c.accepted() == set(pcs) for c in pcs.values())


def test_recovering_carols_only_computer():
    pcs = team(**(SIX | {"carol": ["phone"]}))
    bob = pcs["bob-one"]
    pcs["carol-new"] = bob.invite("carol", "carol-new")
    del pcs["carol-phone"]
    tell_everyone(bob, pcs)
    assert what(pcs["alice-one"]) == [("carol", {"carol-new"}, {"carol-phone"})]
    for computer in pcs.values():
        if computer.questions():
            computer.answer("carol", follow=True)
    for sender in list(pcs.values()):
        tell_everyone(sender, pcs)
    assert asked(pcs) == [] and answers_given(pcs) == 9
    assert all(c.accepted() == set(pcs) for c in pcs.values())


def test_dave_gets_unstuck():
    pcs = team(alice=["desktop"], carol=["laptop", "phone"], dave=["desktop"])
    alice, laptop, phone, dave = pcs.values()
    laptop.drop("carol", "carol-phone")
    phone.drop("carol", "carol-laptop")
    phone.link("thief-laptop")
    tell(laptop, alice)
    alice.answer("carol", follow=True)
    tell(phone, dave)
    dave.answer("carol", follow=True)
    tell(laptop, dave)
    assert dave.questions() == []  # he has dropped her laptop
    tell(alice, dave)
    assert what(dave) == [("carol", {"carol-laptop"}, {"carol-phone", "thief-laptop"})]
    dave.answer("carol", follow=True)
    assert dave.accepted() == {"alice-desktop", "carol-laptop", "dave-desktop"}


def test_one_computer_signing_two_different_lists_shows():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["phone"])
    alice, bob, phone = pcs.values()
    # A restored backup starts from the same point as the phone.
    backup = Computer("carol-phone", "carol", phone.follows)
    phone.link("one")
    backup.link("two")
    tell(phone, alice)
    tell(backup, bob)
    tell(bob, alice)
    assert what(alice) == [("carol", {"two"}, {"one"})]


def test_a_forged_list_is_dropped():
    pcs, alice, laptop, phone = carols_theft()
    phone.drop("carol", "carol-laptop")
    copy = phone.publish()
    forged = {replace(v, signer="carol-laptop") for v in copy.versions}
    alice.receive(replace(copy, versions=frozenset(forged), views=frozenset()))
    assert alice.questions() == [] and len(alice.versions) == len(pcs)


# What works about as well as in E


def test_a_mistaken_removal():
    pcs = team(**SIX)
    alice = pcs["alice-one"]
    alice.drop(TEAM, "bob")
    tell_everyone(alice, pcs)
    for person in ("carol", "dave", "eve", "frank"):
        pcs[f"{person}-one"].answer(TEAM, follow=True)
        tell_everyone(pcs[f"{person}-one"], pcs)
    assert asked(pcs) == [] and answers_given(pcs) == 4
    alice.replace(TEAM, *SIX)
    tell_everyone(alice, pcs)
    # Bob's computers never dropped him, so they ask about the others, who
    # haven't yet followed the correction. He can wait.
    assert what(pcs["bob-one"]) == [(TEAM, set(), {"bob"})]
    for computer in pcs.values():
        if computer.questions() and computer.owner != "bob":
            computer.answer(TEAM, follow=True)
            tell_everyone(computer, pcs)
    assert asked(pcs) == [] and answers_given(pcs) == 13
    assert all(c.accepted() == set(pcs) for c in pcs.values())


@pytest.mark.parametrize("order", permutations(range(2)))
@pytest.mark.parametrize("follow", [True, False])
def test_removing_bob_while_he_links(order, follow):
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["desktop"])
    alice, bob, carol = pcs.values()
    alice.drop(TEAM, "bob")
    bob.link("bob-laptop")
    copies = [alice.publish(), bob.publish()]
    for i in order:
        carol.receive(copies[i])
    carol.answer(TEAM, follow)
    assert carol.accepts("bob-laptop") != follow and carol.questions() == []


def test_old_news_arriving_late_changes_nothing():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["desktop"])
    alice, bob, carol = pcs.values()
    alice.drop(TEAM, "bob")
    old = alice.publish()
    alice.replace(TEAM, "alice", "bob", "carol")
    tell(alice, carol)
    carol.receive(old)
    assert carol.questions() == []


def test_carols_change_leaves_bobs_laptop_alone():
    pcs, alice, laptop, _ = carols_theft()
    bob = pcs["bob-desktop"]
    laptop.drop("carol", "carol-phone")
    tell(laptop, alice)
    alice.answer("carol", follow=True)
    bob.link("bob-laptop")
    tell(bob, alice)
    assert alice.accepts("bob-laptop") and alice.questions() == []


def test_a_real_split():
    pcs = team(**{p: ["desktop"] for p in ("alice", "bob", "carol", "dave", "eve")})
    alice, bob, carol, dave, eve = pcs.values()
    alice.replace(TEAM, "alice", "bob", "eve")
    carol.replace(TEAM, "carol", "dave", "eve")
    for leader, follower in ((alice, bob), (carol, dave)):
        tell(leader, follower, eve)
        follower.answer(TEAM, follow=True)
    for question in eve.questions():  # one list from each side
        eve.choose(question.version, follow=False)
    for sender in list(pcs.values()):
        tell_everyone(sender, pcs)
    assert asked(pcs) == [] and answers_given(pcs) == 4
    assert eve.accepted() == set(pcs)


def test_the_thief_cannot_bury_carols_warning_by_replacing_it():
    pcs, alice, laptop, phone = carols_theft()
    laptop.drop("carol", "carol-phone")
    tell(laptop, alice)
    tell(alice, phone)  # she hasn't answered, so the phone reads the warning
    phone.replace("carol", "carol-laptop", "carol-phone", "thief-laptop")
    tell(phone, alice)
    assert not alice.accepts("thief-laptop")
    assert ("carol", set(), {"carol-phone"}) in what(alice)


def test_a_computer_does_not_drop_itself():
    pcs, alice, laptop, phone = carols_theft()
    phone.drop("carol", "carol-laptop")
    tell(phone, alice)
    tell(alice, laptop)
    assert what(laptop) == [("carol", set(), {"carol-laptop"})]
    assert laptop.accepts("carol-laptop")


# What went badly


def test_carols_own_two_links_cross():
    pcs, alice, laptop, phone = carols_theft()
    laptop.link("carol-tablet")
    phone.link("carol-watch")
    tell_everyone(laptop, pcs)
    tell_everyone(phone, pcs)
    assert asked(pcs) == sorted(pcs)
    # If Carol signs a third list first, nobody has to answer.
    laptop.replace("carol", *laptop.accepted() & {
        "carol-laptop", "carol-phone", "carol-tablet"
    }, "carol-watch")
    tell_everyone(laptop, pcs)
    assert asked(pcs) == [] and alice.accepts("carol-watch")


def test_two_invitations_cross():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["desktop"])
    alice, bob, carol = pcs.values()
    alice.invite("frank", "frank-desktop")
    bob.invite("grace", "grace-desktop")
    tell_everyone(alice, pcs)
    tell_everyone(bob, pcs)
    assert what(alice) == [(TEAM, {"grace"}, {"frank"})]
    frank, grace = carol.questions()
    carol.choose(frank.version, follow=True)
    assert carol.accepts("frank-desktop")
    # Someone has to sign a list with both, and then she is asked again.
    alice.replace(TEAM, "alice", "bob", "carol", "frank", "grace")
    tell(alice, bob, carol)
    assert (TEAM, {"grace"}, set()) in what(carol)


def test_carols_old_laptop_cannot_protest():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["old"], dave=["desktop"])
    alice, bob, old, dave = pcs.values()
    bob.invite("carol", "carol-new")
    tell(bob, alice, old)
    assert old.questions() == []  # Bob's copy already leaves it out
    tell(alice, old)  # Alice hasn't answered, so she passes it on
    assert what(old) == [("carol", {"carol-new"}, {"carol-old"})]
    alice.answer("carol", follow=True)
    old.replace("carol", "carol-old")
    tell_everyone(old, pcs)
    assert any(v.signer == "carol-old" for v in alice.versions)
    assert alice.questions() == bob.questions() == []
    # So a protest works only if it reaches people before Bob's list does.
    # Dave is asked about Bob's list, with no sign that Carol's laptop objects.
    tell(bob, dave)
    assert what(dave) == [("carol", {"carol-new"}, {"carol-old"})]


def test_the_phone_reaches_alice_through_an_undecided_bob():
    pcs, alice, laptop, phone = carols_theft()
    bob = pcs["bob-desktop"]
    alice.drop("carol", "carol-phone")
    tell(alice, bob)
    for i in range(3):
        phone.link(f"thief-{i}")
        tell(phone, bob)
        tell(bob, alice)  # Bob did nothing; his computer followed the phone
        (question,) = alice.questions()
        assert f"thief-{i}" in question.adds
        alice.answer("carol", follow=False)
    assert len(alice.answers_given) == 3


@pytest.mark.parametrize("order", permutations(range(2)))
def test_carols_tablet_follows_the_first_and_says_nothing_of_the_second(order):
    pcs = team(alice=["desktop"], carol=["laptop", "phone", "tablet"])
    laptop, phone, tablet = (
        pcs[f"carol-{c}"] for c in ("laptop", "phone", "tablet")
    )
    laptop.drop("carol", "carol-phone")
    phone.drop("carol", "carol-laptop")
    copies = [laptop.publish(), phone.publish()]
    for i in order:
        tablet.receive(copies[i])
    kept = ["carol-laptop", "carol-phone"][order[0]]
    assert tablet.computers_of("carol") == {kept, "carol-tablet"}
    assert tablet.questions() == []


def test_a_thief_with_alices_laptop_silences_carols_warning():
    pcs, desktop, laptop, phone = carols_theft(alice=["desktop", "laptop"])
    pcs["alice-laptop"].drop("carol", "carol-laptop")
    tell(pcs["alice-laptop"], desktop)
    laptop.drop("carol", "carol-phone")
    tell(laptop, desktop)
    assert desktop.accepts("carol-phone") and desktop.questions() == []


def test_after_one_no_every_later_change_asks():
    pcs, alice, laptop, _ = carols_theft()
    laptop.drop("carol", "carol-phone")
    tell(laptop, alice)
    alice.answer("carol", follow=False)
    for i in range(3):
        laptop.link(f"carol-{i}")
        tell(laptop, alice)
        assert not alice.accepts(f"carol-{i}")
        alice.answer("carol", follow=False)
    assert len(alice.answers_given) == 4
