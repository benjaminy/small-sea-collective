"""Attacks on option E, from the spine's micro tests and known stuck cases.

Most of these pin something E gets wrong today, so a fix should change them.
See "Attacking E" in BranchScoped/constitution-options.md.

    uv run pytest Experiments/simple_constitution
"""

from copy import deepcopy

from Experiments.simple_constitution.random_histories import UNEXPLAINED, run
from Experiments.simple_constitution.test_stories import team, tell


def news(computer):
    return [(q.kind, q.about) for q in computer.questions()]


# Two mistakes in the model, now fixed


def test_deciding_brings_back_someone_stopped_as_a_person():
    pcs = team(alice=["desktop"], carol=["laptop", "phone"])
    alice = pcs["alice-desktop"]
    alice.stop("carol")
    alice.decide("carol", "carol-laptop")
    assert alice.accepts("carol-laptop") and not alice.accepts("carol-phone")


def test_news_from_a_computer_known_only_from_a_stop():
    pcs = team(alice=["desktop", "laptop"], bob=["desktop"], carol=["phone"])
    desktop, laptop, bob, phone = pcs.values()
    new = phone.link("carol-new")
    tell(phone, bob)
    desktop.stop("carol-phone")
    desktop.stop("carol-new")
    tell(desktop, laptop)  # follows both stops, so never learns whose it is
    assert "carol-new" not in laptop.owners
    new.stop("alice-desktop")
    tell(new, bob)
    tell(bob, laptop)
    assert ("carol-new", 1) in laptop.changes
    # This used to crash. Alice hasn't confirmed the stop here, so it still asks.
    assert news(laptop) == [("stops", "alice-desktop")]


def test_keeping_one_computer_does_not_let_in_what_another_linked():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["laptop", "phone"])
    alice, bob, _, phone = pcs.values()
    alice.stop("carol")
    phone.link("thief-laptop")
    tell(phone, bob)
    tell(bob, alice)
    phone.write("a thief's note")
    tell(phone, alice)
    assert set(alice.computers_of("carol")) == {"carol-laptop", "carol-phone"}
    alice.decide("carol", "carol-laptop")
    # This used to accept Carol first, and so everything her phone had sent.
    assert alice.accepted() == {"alice-desktop", "bob-desktop", "carol-laptop"}
    assert alice.work == set()


# Differences that raise no question, but are on the list


def test_carols_laptop_lists_that_her_phone_stopped_it():
    pcs = team(alice=["desktop"], carol=["laptop", "phone"])
    alice, laptop, phone = pcs.values()
    phone.stop("carol-laptop")
    tell(phone, alice)
    tell(alice, laptop)
    assert ("carol-phone", 1) in laptop.changes
    assert laptop.questions() == [] and laptop.to_review() == []
    reasons = (("stops", "carol-laptop"),)
    assert laptop.differences() == [("carol-phone", False, "carol-laptop", reasons)]


def test_alices_list_shows_that_dave_refused_her_correction():
    pcs = team(alice=["desktop"], bob=["desktop"], dave=["desktop"])
    alice, _, dave = pcs.values()
    alice.stop("bob")
    tell(alice, dave)
    dave.answer("bob", follow=True)
    alice.accept("bob")
    tell(alice, dave)
    dave.answer("bob", follow=False)
    tell(dave, alice)
    assert alice.accepts("bob-desktop") and not dave.accepts("bob-desktop")
    assert alice.questions() == []
    reasons = (("stops", "bob"),)
    assert alice.differences() == [("dave-desktop", False, "bob-desktop", reasons)]


def test_alices_list_shows_that_carol_still_stops_bob():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["desktop"])
    alice, _, carol = pcs.values()
    alice.stop("bob")
    carol.stop("bob")
    tell(carol, alice)
    alice.accept("bob")  # she changes her mind after they had agreed
    assert alice.questions() == []
    reasons = (("stops", "bob"),)
    assert alice.differences() == [("carol-desktop", False, "bob-desktop", reasons)]


def test_alice_and_carol_each_give_way_and_swap_places():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["desktop"])
    alice, _, carol = pcs.values()
    alice.stop("bob")
    carol.accept("bob")
    for _ in range(2):
        from_alice, from_carol = alice.publish(), carol.publish()
        alice.receive(from_carol)
        carol.receive(from_alice)
        for computer in (alice, carol):
            if computer.questions():
                computer.answer("bob", follow=True)
    assert alice.accepts("bob-desktop") and not carol.accepts("bob-desktop")
    assert alice.questions() == carol.questions() == []
    assert [d[:3] for d in alice.differences()] == [
        ("carol-desktop", False, "bob-desktop")
    ]
    assert [d[:3] for d in carol.differences()] == [
        ("alice-desktop", True, "bob-desktop")
    ]


def test_the_list_compares_who_is_included_not_what_was_said():
    pcs = team(alice=["desktop"], carol=["laptop"], dave=["desktop"])
    alice, _, dave = pcs.values()
    alice.stop("carol")
    dave.stop("carol-laptop")
    tell(dave, alice)
    assert alice.differences() == []  # different words, but both exclude it
    dave.accept("carol-laptop")
    tell(dave, alice)
    reasons = (("accepts", "carol-laptop"),)
    assert alice.differences() == [("dave-desktop", True, "carol-laptop", reasons)]


def test_the_list_shows_a_newcomer_whom_alice_refused():
    pcs = team(alice=["desktop"], bob=["desktop"])
    alice, bob = pcs.values()
    bob.vouch("frank-desktop", "frank")
    tell(bob, alice)
    alice.answer("frank-desktop", follow=False)
    assert "frank-desktop" not in alice.owners
    reasons = (("accepts", "frank-desktop"),)
    assert alice.differences() == [("bob-desktop", True, "frank-desktop", reasons)]


def test_a_thief_leaves_the_list_once_alice_stops_the_phone():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["phone"])
    alice, _, phone = pcs.values()
    phone.stop("bob")
    tell(phone, alice)
    assert [d[0] for d in alice.differences()] == ["carol-phone"]
    alice.stop("carol-phone")
    assert alice.differences() == []


def test_random_histories_hide_no_reported_difference():
    count = run(200)
    assert count["of those, never asked about"] > 0  # the list adds something
    assert count[UNEXPLAINED] == 0
    assert count["decisions that let in a computer nobody chose"] == 0


# What E hides: something it drops or takes in without a word


def test_a_restored_backup_loses_carols_warning():
    pcs = team(alice=["desktop"], carol=["laptop", "phone"])
    alice, laptop, _ = pcs.values()
    backup = deepcopy(laptop)
    laptop.link("carol-tablet")
    tell(laptop, alice)
    backup.stop("carol-phone")  # signed under a number already used
    tell(backup, alice)
    assert alice.questions() == [] and alice.accepts("carol-phone")


def test_the_phone_claims_bobs_new_laptop():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["phone"])
    alice, bob, phone = pcs.values()
    bob.link("bob-laptop")
    phone.link("bob-laptop")
    tell(phone, alice)
    tell(bob, alice)
    assert alice.owners["bob-laptop"] == "carol" and alice.questions() == []
    alice.stop("carol")
    assert not alice.accepts("bob-laptop")


def test_accepting_the_phone_again_brings_in_what_it_linked_meanwhile():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["laptop", "phone"])
    alice, bob, _, phone = pcs.values()
    alice.stop("carol-phone")
    phone.link("thief-laptop")
    tell(phone, bob)
    tell(bob, alice)
    assert not alice.accepts("thief-laptop")
    alice.accept("carol-phone")  # Carol has found it
    assert alice.accepts("thief-laptop")
    assert alice.questions() == [] and alice.to_review() == []


def test_a_newcomer_believes_whatever_the_voucher_says():
    pcs = team(alice=["desktop"], bob=["desktop"])
    alice, bob = pcs.values()
    bob.owners["thief-laptop"] = "alice"  # Bob's computer lies
    frank = bob.vouch("frank-desktop", "frank")
    tell(bob, alice)
    alice.answer("frank-desktop", follow=True)
    tell(alice, frank)
    assert frank.accepts("thief-laptop") and frank.questions() == []
    # Nothing signed says that the laptop is Alice's.
    assert not any(c.about == "thief-laptop" for c in frank.changes.values())


# What holds up


def test_two_people_who_agree_need_nobody():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["desktop"])
    alice, _, carol = pcs.values()
    alice.stop("bob")
    carol.stop("bob")
    tell(alice, carol)
    tell(carol, alice)
    assert alice.questions() == carol.questions() == []


def test_a_warning_that_arrives_before_the_link():
    pcs = team(alice=["desktop"], carol=["laptop", "phone"])
    alice, laptop, phone = pcs.values()
    phone.link("thief-laptop")
    laptop.stop("thief-laptop")  # Carol sees it on the phone's screen
    tell(laptop, alice)
    # Alice's desktop doesn't know this computer, so it has nothing to ask yet.
    assert news(alice) == [] and "thief-laptop" not in alice.owners
    tell(phone, alice)
    # It asks as soon as the link arrives, but has already accepted the laptop.
    assert news(alice) == [("stops", "thief-laptop")]
    assert alice.accepts("thief-laptop")


def test_a_warning_that_arrives_with_the_link():
    pcs = team(alice=["desktop"], carol=["laptop", "phone"])
    alice, laptop, phone = pcs.values()
    phone.link("thief-laptop")
    tell(phone, laptop)
    laptop.stop("thief-laptop")
    tell(laptop, alice)
    assert news(alice) == [("stops", "thief-laptop")]
    assert alice.accepts("thief-laptop")


def test_carols_tablet_survives_bobs_laptop():
    # In the spine, rejecting the laptop also undoes the tablet linked after it.
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["desktop"])
    alice, bob, carol = pcs.values()
    bob.link("bob-laptop")
    tell(bob, alice, carol)
    carol.link("carol-tablet")
    tell(carol, alice)
    alice.stop("bob-laptop")
    assert alice.accepts("carol-tablet") and alice.to_review() == []
