"""The stories from BranchScoped/plan.md, checking the numbered predictions in
BranchScoped/constitution-options.md.

    uv run pytest Experiments/simple_constitution
"""

from dataclasses import replace
from itertools import permutations

import pytest

from Experiments.simple_constitution.model import Computer


def team(**owners):
    """team(alice=["desktop"]) makes a computer called alice-desktop."""
    names = {f"{o}-{c}": o for o, computers in owners.items() for c in computers}
    return {name: Computer(name, owner, names) for name, owner in names.items()}


def tell(sender, *receivers):
    copy = sender.publish()
    for receiver in receivers:
        receiver.receive(copy)
    return copy


def tell_everyone(sender, computers):
    tell(sender, *(c for c in computers.values() if c is not sender))


def asked(computers):
    return sorted(c.name for c in computers.values() if c.questions())


def answers_given(computers):
    return sum(len(c.answers_given) for c in computers.values())


# Story 1: Alice and Bob each link a laptop while offline


@pytest.mark.parametrize("order", permutations(range(4)))
def test_two_offline_links_need_nobody(order):
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["desktop"])
    for person in ("alice", "bob"):
        pcs[f"{person}-laptop"] = pcs[f"{person}-desktop"].link(f"{person}-laptop")
        pcs[f"{person}-laptop"].write(f"{person}'s note")
    senders = [name for name in pcs if name != "carol-desktop"]
    copies = [pcs[name].publish() for name in senders]
    for computer in pcs.values():
        for i in order:
            computer.receive(copies[i])
    assert pcs["carol-desktop"].accepted() == set(pcs)
    assert len(pcs["carol-desktop"].work) == 2
    # Alice didn't know of Bob's laptop when she published, and Bob didn't know
    # of hers, so the two laptops need a second round to catch up.
    assert not pcs["alice-laptop"].accepts("bob-laptop")
    for sender in list(pcs.values()):
        tell_everyone(sender, pcs)
    for computer in pcs.values():
        assert computer.accepted() == set(pcs)
        assert len(computer.work) == 2
    assert asked(pcs) == [] and answers_given(pcs) == 0


# Story 2: Alice removes Bob by mistake

SIX = {p: ["one", "two"] for p in ("alice", "bob", "carol", "dave", "eve", "frank")}


def test_mistake_that_everyone_follows():
    pcs = team(**SIX)
    alice, bob = pcs["alice-one"], pcs["bob-one"]
    teammates = ("carol", "dave", "eve", "frank")
    alice.stop("bob")
    tell_everyone(alice, pcs)
    assert not pcs["alice-two"].accepts("bob-one")  # follows without asking
    for person in teammates:
        pcs[f"{person}-one"].answer("bob", follow=True)
        tell_everyone(pcs[f"{person}-one"], pcs)
    assert asked(pcs) == []  # each second computer follows the first
    assert answers_given(pcs) == 4

    bob.write("done while removed")
    tell_everyone(bob, pcs)
    assert not pcs["carol-one"].work

    alice.accept("bob")
    tell_everyone(alice, pcs)
    others = sorted(n for n in pcs if n not in ("alice-one", "bob-one", "bob-two"))
    assert asked(pcs) == others
    for name in others:
        pcs[name].answer("bob", follow=True)
        tell_everyone(pcs[name], pcs)
    assert asked(pcs) == [] and answers_given(pcs) == 13
    # Bob's work was waiting, so he has nothing to send again.
    assert all(c.work_signed_by("bob-one") for c in pcs.values())


def test_mistake_corrected_before_anyone_answers():
    pcs = team(**SIX)
    alice = pcs["alice-one"]
    alice.stop("bob")
    tell_everyone(alice, pcs)
    alice.accept("bob")
    tell_everyone(alice, pcs)
    # Only Alice's other computer had already followed her.
    assert asked(pcs) == ["alice-two"]


def test_correction_arriving_first_is_not_undone_by_the_old_news():
    pcs = team(**SIX)
    alice, carol = pcs["alice-one"], pcs["carol-one"]
    alice.stop("bob")
    old = alice.publish()
    alice.accept("bob")
    tell(alice, carol)
    carol.receive(old)
    assert carol.questions() == []


def test_those_who_kept_bob_are_not_asked_about_the_correction():
    pcs = team(**SIX)
    alice, carol = pcs["alice-one"], pcs["carol-one"]
    alice.stop("bob")
    tell(alice, carol)
    carol.answer("bob", follow=False)
    alice.accept("bob")
    tell(alice, carol)
    assert carol.questions() == [] and len(carol.answers_given) == 1


def test_bob_learns_only_through_someone_who_still_includes_him():
    pcs = team(**SIX)
    alice, bob, carol = pcs["alice-one"], pcs["bob-one"], pcs["carol-one"]
    alice.stop("bob")
    tell(alice, bob, carol)
    assert not bob.changes
    assert bob.unreadable_from == {"alice-one": 1}  # but he can see he's left out
    tell(carol, bob)
    assert [(c.kind, c.about) for c in bob.changes.values()] == [("stops", "bob")]


def test_a_laptop_bob_linked_while_removed_comes_back_with_him():
    pcs = team(**SIX)
    alice, bob = pcs["alice-one"], pcs["bob-one"]
    alice.stop("bob")
    bob.link("bob-three")
    tell(bob, alice)
    assert "bob-three" not in alice.owners
    alice.accept("bob")
    assert alice.accepts("bob-three") and alice.questions() == []


# Story 3: a thief links a laptop with Carol's stolen phone


def after_the_theft():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["laptop", "phone"])
    alice, phone = pcs["alice-desktop"], pcs["carol-phone"]
    pcs["carol-tablet"] = phone.link("carol-tablet")  # Carol did this one herself
    pcs["thief-laptop"] = phone.link("thief-laptop")
    tell_everyone(phone, pcs)
    pcs["thief-laptop"].write("thief's edit")
    tell_everyone(pcs["thief-laptop"], pcs)
    alice.write("before the call")
    tell_everyone(alice, pcs)
    return pcs


def test_the_thiefs_laptop_is_accepted_without_a_question():
    pcs = after_the_theft()
    assert asked(pcs) == []
    assert pcs["alice-desktop"].accepts("thief-laptop")
    assert pcs["thief-laptop"].work_signed_by("alice-desktop")


def test_stopping_the_phone_leaves_the_thief_a_door():
    pcs = after_the_theft()
    alice = pcs["alice-desktop"]
    alice.stop("carol-phone")
    alice.write("after the call")
    tell_everyone(alice, pcs)
    assert "after the call" not in pcs["carol-phone"].work_signed_by("alice-desktop")
    assert "after the call" in pcs["thief-laptop"].work_signed_by("alice-desktop")


def test_what_alices_desktop_can_show_her():
    pcs = after_the_theft()
    alice = pcs["alice-desktop"]
    alice.stop("carol-phone")
    # Carol's own tablet looks just the same as the thief's laptop.
    assert alice.linked_by("carol-phone") == {"carol-tablet", "thief-laptop"}
    assert alice.copies_readable_by("thief-laptop") == [1]
    assert alice.work_signed_by("thief-laptop") == {"thief's edit"}
    alice.stop("thief-laptop")
    alice.publish()
    assert alice.copies_readable_by("thief-laptop") == [1]
    assert alice.work_signed_by("thief-laptop") == {"thief's edit"}  # still there


def test_the_list_follows_a_chain_of_links():
    pcs = after_the_theft()
    alice, laptop = pcs["alice-desktop"], pcs["thief-laptop"]
    laptop.link("thief-second")
    tell(laptop, alice)
    assert "thief-second" in alice.linked_by("carol-phone")


def test_nothing_the_phone_signs_later_matters_to_alice():
    pcs = after_the_theft()
    alice, phone = pcs["alice-desktop"], pcs["carol-phone"]
    alice.stop("carol-phone")
    before = alice.accepted()
    for i in range(3):
        phone.link(f"thief-{i}")
        phone.stop("carol-laptop")
        phone.accept("carol-laptop")
        phone.stop("alice")
        tell_everyone(phone, pcs)
        # Bob still accepts the phone and passes its news to Alice.
        tell(pcs["bob-desktop"], alice)
    assert alice.accepted() == before and alice.questions() == []
    # Bob is asked, because he hasn't stopped the phone.
    assert {q.about for q in pcs["bob-desktop"].questions()} == {"alice"}


def test_a_computer_alice_never_accepted_cannot_ask_her_anything():
    pcs = after_the_theft()
    alice, bob, phone = (
        pcs[n] for n in ("alice-desktop", "bob-desktop", "carol-phone")
    )
    alice.stop("carol-phone")
    another = phone.link("thief-another")
    another.stop("carol-laptop")
    tell(phone, bob)
    tell(another, bob)
    tell(bob, alice)
    assert ("thief-another", 1) in alice.changes
    assert alice.questions() == []


def test_the_phone_can_keep_asking_bob_until_he_stops_it():
    pcs = after_the_theft()
    bob, phone = pcs["bob-desktop"], pcs["carol-phone"]
    for _ in range(3):
        phone.stop("alice")
        tell(phone, bob)
        bob.answer("alice", follow=False)
    assert len(bob.answers_given) == 3
    bob.stop("carol-phone")
    phone.stop("alice")
    tell(phone, bob)
    assert bob.questions() == []


def test_the_thief_reads_and_writes_through_bob():
    pcs = after_the_theft()
    alice, bob, laptop = pcs["alice-desktop"], pcs["bob-desktop"], pcs["thief-laptop"]
    alice.stop("carol-phone")
    alice.stop("thief-laptop")
    alice.write("secret")
    laptop.write("another edit")
    tell_everyone(laptop, pcs)
    assert "another edit" not in alice.work_signed_by("thief-laptop")
    tell(alice, bob)
    copy = tell(bob, alice, laptop)
    assert "secret" in laptop.work_signed_by("alice-desktop")
    assert "thief-laptop" in copy.readers
    # Alice took Bob's whole copy, and the thief's new edit came with it.
    assert "another edit" in alice.work_signed_by("thief-laptop")
    # Bob has to answer twice, once per computer.
    assert [q.about for q in bob.questions()] == ["carol-phone", "thief-laptop"]


def test_a_forged_warning_is_dropped():
    pcs = after_the_theft()
    bob, phone = pcs["bob-desktop"], pcs["carol-phone"]
    phone.stop("carol-laptop")
    copy = phone.publish()
    forged = {replace(c, signer="alice-desktop") for c in copy.changes}
    bob.receive(replace(copy, changes=frozenset(forged)))
    assert bob.questions() == []


# The three explanations for Bob's last list


def bob_and_the_warning():
    pcs = after_the_theft()
    alice, bob = pcs["alice-desktop"], pcs["bob-desktop"]
    tell(bob, alice)
    alice.stop("carol-phone")
    return alice, bob


def test_bob_missed_the_warning_or_his_answer_has_not_arrived():
    missed, _ = bob_and_the_warning()
    excluded, bob = bob_and_the_warning()
    tell(excluded, bob)
    bob.answer("carol-phone", follow=True)
    undelivered = bob.publish()
    # Two different truths, one answer: Alice's desktop has to say it doesn't know.
    for alice in (missed, excluded):
        assert alice.explain("bob-desktop", "carol-phone") == "had not heard"
    excluded.receive(undelivered)
    assert excluded.explain("bob-desktop", "carol-phone") == "had stopped"


def test_bob_kept_the_phone_on_purpose():
    alice, bob = bob_and_the_warning()
    tell(alice, bob)
    tell(bob, alice)
    assert alice.explain("bob-desktop", "carol-phone") == "had heard, not answered"
    bob.answer("carol-phone", follow=False)
    tell(bob, alice)
    assert alice.explain("bob-desktop", "carol-phone") == "chose to keep"
    assert alice.questions() == []  # shown to Alice, not asked of her


# Story 4: Alice's laptop sleeps through her decision. Her computers follow each
# other's stops and ask about everything else.


def while_the_laptop_sleeps():
    pcs = team(alice=["desktop", "laptop"], bob=["desktop"], carol=["laptop", "phone"])
    desktop, phone = pcs["alice-desktop"], pcs["carol-phone"]
    desktop.stop("carol-phone")
    desktop.write("after the call")
    pcs["thief-laptop"] = phone.link("thief-laptop")
    return pcs, desktop.publish(), phone.publish()


def thief_reads(pcs):
    found = pcs["carol-phone"].work | pcs["thief-laptop"].work
    return {work.text for work in found}


def send_to_thief(sender, pcs):
    tell(sender, pcs["carol-phone"], pcs["thief-laptop"])


def test_laptop_hears_the_phone_first():
    pcs, from_desktop, from_phone = while_the_laptop_sleeps()
    desktop, laptop = pcs["alice-desktop"], pcs["alice-laptop"]
    laptop.receive(from_phone)
    laptop.write("train notes")
    send_to_thief(laptop, pcs)
    assert thief_reads(pcs) == {"train notes"}

    laptop.receive(from_desktop)
    assert not laptop.accepts("carol-phone") and laptop.questions() == []
    send_to_thief(laptop, pcs)
    assert not pcs["carol-phone"].work_signed_by("alice-desktop")
    # The laptop still sends to a computer that the desktop never accepted.
    assert "after the call" in thief_reads(pcs)
    assert laptop.linked_by("carol-phone") & laptop.accepted() == {"thief-laptop"}
    # The desktop can notice, from who could read the laptop's copy.
    copy = tell(laptop, desktop)
    assert copy.readers - desktop.accepted() == {"thief-laptop"}


def test_laptop_reads_everything_before_acting():
    pcs, from_desktop, from_phone = while_the_laptop_sleeps()
    laptop = pcs["alice-laptop"]
    laptop.receive(from_phone, from_desktop)
    laptop.write("train notes")
    send_to_thief(laptop, pcs)
    assert thief_reads(pcs) == set()


def with_alices_laptop_stolen():
    pcs = team(alice=["desktop", "laptop"], bob=["desktop"], carol=["laptop", "phone"])
    return pcs, pcs["alice-desktop"], pcs["alice-laptop"]


def test_the_thief_cannot_answer_a_warning_for_alice():
    pcs, desktop, stolen = with_alices_laptop_stolen()
    pcs["carol-laptop"].stop("carol-phone")
    tell(pcs["carol-laptop"], stolen)
    stolen.answer("carol-phone", follow=False)
    tell(stolen, desktop)
    assert [q.about for q in desktop.questions()] == ["carol-phone"]


def test_the_thief_cannot_make_the_desktop_accept_anything():
    pcs, desktop, stolen = with_alices_laptop_stolen()
    desktop.stop("carol-phone")
    stolen.accept("carol-phone")
    tell(stolen, desktop)
    assert not desktop.accepts("carol-phone")
    assert [q.about for q in desktop.questions()] == ["carol-phone"]


def test_the_thief_can_isolate_the_desktop_but_not_from_itself():
    pcs, desktop, stolen = with_alices_laptop_stolen()
    for about in ("bob", "carol", "alice", "alice-desktop"):
        stolen.stop(about)
    # The stolen laptop would send only to itself, so hand over its changes.
    copy = stolen.publish()
    desktop.receive(replace(copy, readers=frozenset({"alice-desktop"})))
    assert desktop.accepted() == {"alice-desktop", "alice-laptop"}
    assert desktop.questions() == []
    assert [c.about for c in desktop.followed] == ["bob", "carol"]
    # Stopping the laptop undoes nothing. Alice goes through the list.
    desktop.stop("alice-laptop")
    for change in list(desktop.followed):
        desktop.accept(change.about)
    assert desktop.accepted() == {
        "alice-desktop", "bob-desktop", "carol-laptop", "carol-phone"
    }


def test_a_stopped_laptop_is_no_longer_followed():
    pcs, desktop, stolen = with_alices_laptop_stolen()
    desktop.stop("alice-laptop")
    stolen.stop("bob")
    tell(stolen, desktop, pcs["bob-desktop"])
    tell(pcs["bob-desktop"], desktop)  # Bob passes the change along
    assert ("alice-laptop", 1) in desktop.changes
    assert desktop.accepts("bob-desktop") and desktop.followed == []


def test_the_thief_cannot_silence_carols_warning():
    pcs, desktop, stolen = with_alices_laptop_stolen()
    stolen.stop("carol-laptop")
    tell(stolen, desktop)
    pcs["carol-laptop"].stop("carol-phone")
    tell(pcs["carol-laptop"], desktop)
    assert [c.about for c in desktop.unconfirmed()] == ["carol-laptop"]
    assert [q.about for q in desktop.questions()] == ["carol-phone"]
    desktop.accept("carol-laptop")
    assert desktop.unconfirmed() == []
    assert [q.about for q in desktop.questions()] == ["carol-phone"]


def test_the_phone_can_ask_until_alice_confirms_the_stop():
    pcs = team(alice=["desktop", "laptop"], bob=["desktop"], carol=["laptop", "phone"])
    desktop, laptop, phone = (
        pcs[n] for n in ("alice-desktop", "alice-laptop", "carol-phone")
    )
    desktop.stop("carol-phone")
    tell(desktop, laptop)
    for _ in range(2):
        phone.stop("bob")
        tell(phone, desktop, laptop)
        assert desktop.questions() == []  # she decided there
        laptop.answer("bob", follow=False)
    # Only stops count as warnings, so the phone can't ask to be let back in.
    phone.accept("carol-phone")
    tell(phone, laptop)
    assert laptop.questions() == []
    laptop.stop("carol-phone")
    phone.stop("bob")
    tell(phone, laptop)
    assert laptop.questions() == [] and laptop.unconfirmed() == []


@pytest.mark.parametrize("order", permutations(range(2)))
def test_a_third_computer_asks_when_the_other_two_disagree(order):
    pcs = team(alice=["desktop", "laptop", "tablet"], bob=["desktop"])
    pcs["alice-desktop"].stop("bob")
    pcs["alice-laptop"].accept("bob")
    copies = [pcs["alice-desktop"].publish(), pcs["alice-laptop"].publish()]
    tablet = pcs["alice-tablet"]
    for i in order:
        tablet.receive(copies[i])
    assert [q.about for q in tablet.questions()] == ["bob"]
    tablet.answer("bob", follow=True)
    assert tablet.questions() == []


def test_alices_computers_may_differ_on_purpose():
    pcs = team(alice=["desktop", "laptop"], bob=["desktop"])
    desktop, laptop = pcs["alice-desktop"], pcs["alice-laptop"]
    desktop.stop("bob")
    laptop.accept("bob")
    tell(laptop, desktop)
    desktop.answer("bob", follow=False)
    tell(desktop, laptop)
    # The desktop's reply answers the laptop, so the laptop doesn't ask too.
    assert asked(pcs) == []
    assert not desktop.accepts("bob-desktop") and laptop.accepts("bob-desktop")


# Story 5: Carol replaces a lost phone


def test_replacing_a_lost_phone():
    pcs = team(**SIX)  # carol-two is the phone
    carol = pcs["carol-one"]
    pcs["carol-three"] = carol.link("carol-three")
    carol.stop("carol-two")
    tell_everyone(carol, pcs)
    for person in ("alice", "bob", "dave", "eve", "frank"):
        (question,) = pcs[f"{person}-one"].questions()
        assert question.about == "carol-two"
        pcs[f"{person}-one"].answer("carol-two", follow=True)
        tell_everyone(pcs[f"{person}-one"], pcs)
    assert answers_given(pcs) == 5
    del pcs["carol-two"]
    assert asked(pcs) == []
    assert all(c.accepted() == set(pcs) for c in pcs.values())


# Story 6: Alice removes Bob while Bob links a laptop


@pytest.mark.parametrize("order", permutations(range(2)))
@pytest.mark.parametrize("follow", [True, False])
def test_removing_bob_while_he_links(order, follow):
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["desktop"])
    alice, bob, carol = (pcs[f"{p}-desktop"] for p in ("alice", "bob", "carol"))
    alice.stop("bob")
    pcs["bob-laptop"] = bob.link("bob-laptop")
    copies = [alice.publish(), bob.publish()]
    for i in order:
        carol.receive(copies[i])
    alice.receive(copies[1])
    assert "bob-laptop" not in alice.accepted() and alice.questions() == []
    carol.answer("bob", follow)
    assert carol.accepts("bob-laptop") != follow
    assert carol.accepts("bob-desktop") != follow
    assert asked(pcs) == [] and answers_given(pcs) == 1


# Story 7: Carol's stolen phone and her laptop retire each other


def mutual_retirement():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["laptop", "phone", "tablet"])
    laptop, phone = pcs["carol-laptop"], pcs["carol-phone"]
    laptop.stop("carol-phone")
    phone.stop("carol-laptop")
    return pcs, laptop.publish(), phone.publish()


@pytest.mark.parametrize("order", permutations(range(2)))
def test_teammates_ask_about_both(order):
    pcs, *copies = mutual_retirement()
    alice, bob, phone = (
        pcs[n] for n in ("alice-desktop", "bob-desktop", "carol-phone")
    )
    for i in order:
        alice.receive(copies[i])
        bob.receive(copies[i])
    assert [q.about for q in alice.questions()] == ["carol-laptop", "carol-phone"]
    alice.answer("carol-phone", follow=True)
    assert alice.questions() == []
    bob.answer("carol-laptop", follow=False)
    bob.answer("carol-phone", follow=True)
    assert bob.questions() == []
    for _ in range(3):
        phone.stop("carol-laptop")
        phone.link(f"thief-{_}")
        tell_everyone(phone, pcs)
        assert alice.questions() == bob.questions() == []
        assert alice.accepts("carol-laptop") and bob.accepts("carol-laptop")


@pytest.mark.parametrize("order", permutations(range(2)))
def test_carols_tablet_follows_the_first_and_asks_about_the_second(order):
    pcs, *copies = mutual_retirement()
    tablet = pcs["carol-tablet"]
    names = ["carol-phone", "carol-laptop"]  # whom each copy stops
    first, second = (names[i] for i in order)
    for i in order:
        tablet.receive(copies[i])
    assert [c.about for c in tablet.unconfirmed()] == [first]
    assert [q.about for q in tablet.questions()] == [second]
    # Carol keeps the laptop, whichever came first.
    tablet.stop("carol-phone")
    tablet.accept("carol-laptop")
    assert tablet.questions() == [] and tablet.unconfirmed() == []


def test_carols_tablet_drops_both_if_it_hears_them_together():
    pcs, *copies = mutual_retirement()
    tablet = pcs["carol-tablet"]
    tablet.receive(*copies)
    assert tablet.accepted() == {"alice-desktop", "bob-desktop", "carol-tablet"}
    assert tablet.questions() == []
    assert {c.about for c in tablet.unconfirmed()} == {"carol-laptop", "carol-phone"}


# Story 8: Bob links a laptop just before he hears that Carol changed hers


def test_carols_change_leaves_bobs_laptop_alone():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["laptop", "phone"])
    alice, bob, carol = (
        pcs[n] for n in ("alice-desktop", "bob-desktop", "carol-laptop")
    )
    pcs["carol-tablet"] = carol.link("carol-tablet")
    carol.stop("carol-phone")
    tell(carol, alice)
    alice.answer("carol-phone", follow=True)
    pcs["bob-laptop"] = bob.link("bob-laptop")
    tell_everyone(bob, pcs)
    assert alice.accepts("bob-laptop") and alice.questions() == []
    tell_everyone(carol, pcs)
    assert bob.accepts("carol-tablet")
    assert [q.about for q in bob.questions()] == ["carol-phone"]


# Story 9: Dave returns after a month


def while_dave_is_away(alice_answers_about_the_laptop=True):
    pcs = team(alice=["desktop"], carol=["laptop", "phone"], dave=["desktop"])
    alice, laptop, phone = (
        pcs[n] for n in ("alice-desktop", "carol-laptop", "carol-phone")
    )
    laptop.stop("carol-phone")
    phone.stop("carol-laptop")
    phone.link("thief-laptop")
    tell(phone, alice)
    tell(laptop, alice)
    if alice_answers_about_the_laptop:
        alice.answer("carol-laptop", follow=False)
    alice.answer("carol-phone", follow=True)
    assert alice.questions() == []
    return pcs["dave-desktop"], phone.publish(), alice.publish(), laptop.publish()


@pytest.mark.parametrize("alice_answers_about_the_laptop", [True, False])
def test_dave_believes_the_thief_first(alice_answers_about_the_laptop):
    dave, from_phone, from_alice, from_laptop = while_dave_is_away(
        alice_answers_about_the_laptop
    )
    dave.receive(from_phone)
    dave.answer("carol-laptop", follow=True)
    # Dave stopped Carol's laptop, so its own warning can't reach him.
    dave.receive(from_laptop)
    assert dave.questions() == []
    # Alice's reply can, because it answers a computer he doesn't accept.
    dave.receive(from_alice)
    assert [q.about for q in dave.questions()] == ["carol-phone"]
    dave.answer("carol-phone", follow=True)
    # If Alice stopped the phone first, she never said anything of the laptop.
    asked_about = [("accepts", "carol-laptop")] * alice_answers_about_the_laptop
    assert [(q.kind, q.about) for q in dave.questions()] == asked_about
    # Dave's list doesn't depend on what Alice said.
    assert dave.to_review() == [
        ("carol-phone", "links", "thief-laptop"),
        ("carol-phone", "stops", "carol-laptop"),
    ]
    assert dave.accepts("thief-laptop")  # nothing changes until he acts
    dave.stop("thief-laptop")
    dave.accept("carol-laptop")
    assert dave.to_review() == [] and dave.questions() == []
    assert dave.accepted() == {"alice-desktop", "carol-laptop", "dave-desktop"}


def test_dave_reads_everything_first():
    dave, *copies = while_dave_is_away()
    dave.receive(*copies)
    assert [q.about for q in dave.questions()] == ["carol-laptop", "carol-phone"]


# Story 10: the team really does split


def test_a_real_split_with_someone_in_the_middle():
    pcs = team(**{p: ["desktop"] for p in ("alice", "bob", "carol", "dave", "eve")})
    alice, bob, carol, dave, eve = pcs.values()
    alice.write("from before")
    tell_everyone(alice, pcs)
    for leader, follower, others in (
        (alice, bob, ("carol", "dave")),
        (carol, dave, ("alice", "bob")),
    ):
        for person in others:
            leader.stop(person)
        tell(leader, follower, eve)
        for person in others:
            follower.answer(person, follow=True)
    for question in eve.questions():
        eve.answer(question.about, follow=False)
    for sender in list(pcs.values()):
        tell_everyone(sender, pcs)
    assert asked(pcs) == []
    assert len(eve.answers_given) == 4 and answers_given(pcs) == 8
    assert alice.accepted() == bob.accepted() == {
        "alice-desktop", "bob-desktop", "eve-desktop"
    }
    assert carol.accepted() == dave.accepted() == {
        "carol-desktop", "dave-desktop", "eve-desktop"
    }
    assert all(c.work_signed_by("alice-desktop") for c in pcs.values())

    alice.write("private to our side")
    tell(alice, bob, carol, eve)
    assert "private to our side" not in carol.work_signed_by("alice-desktop")
    tell(eve, carol)
    assert "private to our side" in carol.work_signed_by("alice-desktop")


# Telling people what their computer already knows


def test_a_new_computer_does_not_silence_carols_warning():
    pcs, desktop, stolen = with_alices_laptop_stolen()
    laptop, bob = pcs["carol-laptop"], pcs["bob-desktop"]
    stolen.stop("carol-laptop")
    tell(stolen, desktop)
    tablet = desktop.link("alice-tablet")
    tell(desktop, bob)
    tell(bob, laptop)  # so Carol's laptop knows to include the tablet
    laptop.stop("carol-phone")
    tell(laptop, desktop, tablet)
    for computer in (desktop, tablet):
        assert [c.about for c in computer.unconfirmed()] == ["carol-laptop"]
        assert [q.about for q in computer.questions()] == ["carol-phone"]
    desktop.stop("carol-laptop")
    assert desktop.link("alice-watch").unconfirmed() == []


def test_the_sleeping_laptop_lists_the_thiefs_laptop():
    pcs, from_desktop, from_phone = while_the_laptop_sleeps()
    laptop = pcs["alice-laptop"]
    laptop.receive(from_phone)
    assert laptop.to_review() == []
    laptop.receive(from_desktop)
    assert laptop.to_review() == [("carol-phone", "links", "thief-laptop")]


def test_a_new_computer_has_the_same_list():
    dave, from_phone, *_ = while_dave_is_away()
    dave.receive(from_phone)
    dave.answer("carol-laptop", follow=True)
    dave.stop("carol-phone")
    assert len(dave.to_review()) == 2
    assert dave.link("dave-laptop").to_review() == dave.to_review()


def test_alices_list_covers_what_her_stolen_laptop_made_her_desktop_drop():
    pcs, desktop, stolen = with_alices_laptop_stolen()
    stolen.stop("bob")
    tell(stolen, desktop)
    desktop.stop("alice-laptop")
    assert desktop.to_review() == [("alice-laptop", "stops", "bob")]
    desktop.stop("bob")  # her own decision now
    assert desktop.to_review() == []


def test_refusing_the_phones_news_does_not_rely_on_it():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["phone"])
    alice, phone = pcs["alice-desktop"], pcs["carol-phone"]
    phone.stop("bob")
    tell(phone, alice)
    alice.answer("bob", follow=False)
    alice.stop("carol-phone")
    assert alice.to_review() == []


def test_the_list_covers_what_the_thiefs_laptop_said():
    pcs = after_the_theft()
    alice, laptop = pcs["alice-desktop"], pcs["thief-laptop"]
    laptop.stop("carol-laptop")
    tell(laptop, alice)
    alice.answer("carol-laptop", follow=True)
    alice.stop("carol-phone")
    assert ("carol-phone", "stops", "carol-laptop") in alice.to_review()
    alice.stop("carol")  # now none of her computers is accepted
    assert [item for item in alice.to_review() if item[1] == "links"] == []


def test_a_computer_does_not_ask_about_its_own_decisions():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["phone"])
    laptop = pcs["alice-desktop"].link("alice-laptop")
    laptop.stop("carol-phone")
    laptop.stop("alice-desktop")  # the computer that linked this one
    assert laptop.to_review() == []


def test_news_reaches_alice_through_someone_who_acted_on_it():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["phone"], dave=["desktop"])
    alice, bob, phone, _ = pcs.values()
    alice.stop("carol-phone")
    phone.stop("dave")
    tell(phone, bob)
    tell(bob, alice)
    assert alice.questions() == []  # the phone alone can't reach her
    bob.answer("dave", follow=True)
    tell(bob, alice)
    assert [q.about for q in alice.questions()] == ["dave"]


def test_replies_die_out_between_people_who_will_not_budge():
    pcs = team(**{p: ["desktop"] for p in ("alice", "bob", "carol", "dave", "eve")})
    ring = [pcs[f"{p}-desktop"] for p in ("alice", "bob", "carol", "dave")]
    # Two pairs have stopped each other, and each neighbour disagrees about Eve.
    for i, computer in enumerate(ring):
        computer.stop(ring[i - 2].owner)
        if i % 2 == 0:
            computer.stop("eve")
    answered = []
    for i in range(40):
        sender, hearer = ring[i % 4], ring[(i + 1) % 4]
        tell(sender, hearer)
        if "eve" in [q.about for q in hearer.questions()]:
            hearer.answer("eve", follow=False)
            answered.append(hearer.owner)
    assert answered == ["bob", "carol", "dave"]


# Where the list costs something, misses something or misleads


def test_a_lost_phone_that_linked_a_good_tablet():
    pcs = team(**SIX)  # carol-two is the phone
    carol, phone = pcs["carol-one"], pcs["carol-two"]
    pcs["carol-three"] = phone.link("carol-three")
    tell_everyone(phone, pcs)
    carol.stop("carol-two")
    tell_everyone(carol, pcs)
    for person in ("alice", "bob", "dave", "eve", "frank"):
        pcs[f"{person}-one"].answer("carol-two", follow=True)
        tell_everyone(pcs[f"{person}-one"], pcs)
    del pcs["carol-two"]
    listing = {name for name, c in pcs.items() if c.to_review()}
    assert listing == set(pcs) - {"carol-three"}
    assert len(listing) == 11
    # Alice's word clears only her own computer's list, but Carol's clears all.
    pcs["alice-one"].accept("carol-three")
    tell_everyone(pcs["alice-one"], pcs)
    assert len({name for name, c in pcs.items() if c.to_review()}) == 10
    carol.accept("carol-three")
    tell_everyone(carol, pcs)
    assert not any(c.to_review() for c in pcs.values()) and asked(pcs) == []


def test_a_thief_clears_his_laptop_only_while_his_other_computer_is_accepted():
    pcs = team(alice=["desktop"], carol=["laptop", "phone"])  # both stolen
    alice, laptop, phone = pcs.values()
    thiefs = phone.link("thief-laptop")
    tell(phone, alice, laptop)
    alice.stop("carol-phone")
    listed = ("carol-phone", "links", "thief-laptop")
    assert alice.to_review() == [listed]
    thiefs.accept("thief-laptop")  # his own word doesn't count
    tell(thiefs, alice)
    assert alice.to_review() == [listed]
    laptop.stop("thief-laptop")  # nor does a warning clear anything
    tell(laptop, alice)
    assert alice.to_review() == [listed]
    laptop.accept("thief-laptop")
    tell(laptop, alice)
    assert alice.to_review() == [] and alice.questions() == []
    alice.stop("carol-laptop")
    assert alice.to_review() == [listed]


def test_the_list_cannot_connect_a_phone_call():
    dave, from_phone, *_ = while_dave_is_away()
    dave.receive(from_phone)
    dave.stop("carol-laptop")  # the thief rang him; he answered no question
    dave.stop("carol-phone")
    assert dave.to_review() == [("carol-phone", "links", "thief-laptop")]


def test_believing_the_thief_points_at_carols_good_tablet():
    pcs = team(carol=["laptop", "phone"], dave=["desktop"])
    laptop, phone, dave = (
        pcs[n] for n in ("carol-laptop", "carol-phone", "dave-desktop")
    )
    laptop.link("carol-tablet")
    tell(laptop, dave)
    phone.stop("carol-laptop")
    phone.link("thief-laptop")
    tell(phone, dave)
    dave.answer("carol-laptop", follow=True)
    # Nothing about the thief's laptop, because Dave still accepts the phone.
    assert dave.to_review() == [("carol-laptop", "links", "carol-tablet")]


def test_removing_bob_lists_what_he_was_right_about():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["laptop", "phone"])
    alice, bob = pcs["alice-desktop"], pcs["bob-desktop"]
    bob.stop("carol-phone")
    tell(bob, alice)
    alice.answer("carol-phone", follow=True)
    alice.stop("bob")
    assert alice.to_review() == [("bob", "stops", "carol-phone")]


# Vouching for a new computer


def what(computer):
    """Each question, with who raised it and who says the opposite."""
    return [
        (q.kind, q.about, q.owner, {s for s, _ in q.raised_by}, set(q.denied_by))
        for q in computer.questions()
    ]


def test_recovering_carols_only_computer():
    pcs = team(**(SIX | {"carol": ["phone"]}))
    bob = pcs["bob-one"]
    pcs["carol-new"] = new = bob.vouch("carol-new", "carol")
    new.stop("carol-phone")
    new.write("back again")
    del pcs["carol-phone"]
    tell_everyone(bob, pcs)
    tell_everyone(new, pcs)
    assert what(pcs["alice-one"]) == [
        ("accepts", "carol-new", "carol", {"bob-one"}, set())
    ]
    assert not pcs["alice-one"].work  # Carol's work waits
    # Everyone's computers are asked about the new one. Only one computer each
    # is asked about the phone, and the other follows.
    for person in ("bob", "alice", "dave", "eve", "frank"):
        one, two = pcs[f"{person}-one"], pcs[f"{person}-two"]
        for computer in (one, two):
            if computer is not bob:
                computer.answer("carol-new", follow=True)
        tell(new, one)
        one.answer("carol-phone", follow=True)
        tell(one, two)
    for sender in list(pcs.values()):
        tell_everyone(sender, pcs)
    assert asked(pcs) == []
    given = [q.about for c in pcs.values() for q in c.answers_given]
    assert given.count("carol-new") == 9 and given.count("carol-phone") >= 5
    assert all(c.accepted() == set(pcs) for c in pcs.values())
    assert all(c.work_signed_by("carol-new") for c in pcs.values())


def bob_brings_in_frank():
    pcs = team(alice=["desktop"], bob=["desktop"], dave=["desktop"])
    alice, bob, dave = pcs.values()
    alice.write("from before")
    tell_everyone(alice, pcs)
    bob.stop("dave")
    frank = bob.vouch("frank-desktop", "frank")
    tell(bob, alice)
    return alice, bob, dave, frank


def test_admitting_a_new_person():
    alice, bob, _, frank = bob_brings_in_frank()
    assert ("accepts", "frank-desktop", "frank", {"bob-desktop"}, set()) in what(alice)
    assert bob.linked_by("bob-desktop") == {"frank-desktop"}
    laptop = frank.link("frank-laptop")
    tell(frank, alice)
    alice.answer("frank-desktop", follow=True)
    assert alice.accepts("frank-desktop")
    tell(frank, bob)
    tell(bob, alice)
    assert alice.accepts("frank-laptop")  # after that he is like anyone else
    alice.stop("bob")
    assert alice.linked_by("bob-desktop") == {"frank-desktop", "frank-laptop"}
    assert ("bob", "accepts", "frank-desktop") in alice.to_review()
    assert laptop.accepts("alice-desktop")


def test_alice_cannot_keep_her_work_from_frank():
    alice, bob, dave, frank = bob_brings_in_frank()
    assert frank.work_signed_by("alice-desktop") == {"from before"}
    alice.answer("frank-desktop", follow=False)
    alice.write("after refusing")
    tell(alice, bob, dave, frank)
    assert "after refusing" not in frank.work_signed_by("alice-desktop")
    tell(bob, frank)
    assert "after refusing" in frank.work_signed_by("alice-desktop")


def test_frank_is_told_whom_bob_had_stopped():
    alice, bob, dave, frank = bob_brings_in_frank()
    assert not frank.accepts("dave-desktop")
    assert [c.about for c in frank.unconfirmed()] == ["dave"]


def test_a_refusal_shows_beside_the_question():
    alice, bob, dave, frank = bob_brings_in_frank()
    alice.answer("frank-desktop", follow=False)
    tell(alice, dave)
    assert what(dave) == [
        ("accepts", "frank-desktop", "frank", {"bob-desktop"}, {"alice-desktop"})
    ]


def test_alice_can_change_her_mind_about_frank():
    alice, *_ = bob_brings_in_frank()
    alice.answer("frank-desktop", follow=False)
    assert "frank-desktop" not in alice.owners
    alice.accept("frank-desktop")
    assert alice.accepts("frank-desktop")
    assert alice.linked_by("bob-desktop") == {"frank-desktop"}


def test_a_stopped_computer_has_no_say_in_whose_computer_it_is():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["phone"])
    alice, bob, phone = pcs.values()
    phone.vouch("new", "carol")
    tell(phone, alice)
    alice.stop("carol-phone")
    assert alice.questions() == []
    alice.accept("new")
    assert not alice.accepts("new")  # nobody she accepts has said whose it is
    bob.vouch("new", "frank")
    tell(bob, alice)
    alice.accept("new")
    assert alice.owners["new"] == "frank"


def test_two_teammates_say_the_same_computer_belongs_to_different_people():
    pcs = team(alice=["desktop"], bob=["desktop"], dave=["desktop"])
    alice, bob, dave = pcs.values()
    bob.vouch("new", "carol")
    dave.vouch("new", "frank")
    tell(bob, alice)
    tell(dave, alice)
    assert [(q.about, q.owner) for q in alice.questions()] == [
        ("new", "carol"), ("new", "frank")
    ]
    alice.accept("new")
    assert not alice.accepts("new")  # it doesn't pick one for her


# Carol's lost laptop comes back and disputes the replacement. Alice's computer
# can't tell whether Bob was fooled or a thief has the old laptop.


def the_old_laptop_comes_back():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["old"])
    alice, bob, old = pcs.values()
    new = bob.vouch("carol-new", "carol")
    new.stop("carol-old")
    tell(bob, alice, old)
    assert [(q.kind, q.about) for q in old.questions()] == [("accepts", "carol-new")]
    return alice, bob, old, new


def test_a_protest_before_alice_answers():
    alice, bob, old, new = the_old_laptop_comes_back()
    old.answer("carol-new", follow=False)
    tell(old, alice)
    assert what(alice) == [
        ("accepts", "carol-new", "carol", {"bob-desktop"}, {"carol-old"})
    ]


def test_a_protest_after_alice_accepted_the_replacement():
    alice, bob, old, new = the_old_laptop_comes_back()
    alice.answer("carol-new", follow=True)
    old.answer("carol-new", follow=False)
    tell(old, alice, bob)
    tell(new, alice)
    # Two ordinary questions, and neither settles the other.
    assert [q.about for q in alice.questions()] == ["carol-new", "carol-old"]
    assert [q.about for q in bob.questions()] == ["carol-new"]


def test_a_protest_after_alice_stopped_the_old_laptop_is_held_in_silence():
    alice, bob, old, new = the_old_laptop_comes_back()
    alice.answer("carol-new", follow=True)
    tell(new, alice)
    alice.answer("carol-old", follow=True)
    old.answer("carol-new", follow=False)
    tell(old, alice)
    assert ("carol-old", 1) in alice.changes
    assert alice.questions() == [] and alice.to_review() == []


def test_carol_finds_her_old_laptop_and_keeps_both():
    alice, bob, old, new = the_old_laptop_comes_back()
    alice.answer("carol-new", follow=True)
    tell(new, alice)
    alice.answer("carol-old", follow=True)
    old.answer("carol-new", follow=True)
    new.accept("carol-old")
    tell(new, alice, bob, old)
    assert [(q.kind, q.about) for q in alice.questions()] == [("accepts", "carol-old")]
    alice.answer("carol-old", follow=True)
    assert alice.accepts("carol-old") and alice.accepts("carol-new")
    assert bob.questions() == old.questions() == []


# One answer for all of a person's computers


def test_one_answer_stops_the_phone_and_the_laptop_it_linked():
    pcs = after_the_theft()
    alice, bob = pcs["alice-desktop"], pcs["bob-desktop"]
    pcs["carol-laptop"].stop("carol-phone")
    tell(pcs["carol-laptop"], alice)
    assert alice.computers_of("carol") == {
        "carol-laptop": (True, None, set(), set()),
        "carol-phone": (True, None, {"carol-laptop"}, set()),
        "carol-tablet": (True, "carol-phone", set(), set()),
        "thief-laptop": (True, "carol-phone", set(), set()),
    }
    alice.decide("carol", "carol-laptop", "carol-tablet")
    assert alice.questions() == [] and alice.to_review() == []
    assert not alice.accepts("carol-phone") and not alice.accepts("thief-laptop")
    tell(alice, bob)
    assert len(bob.questions()) == 2  # but both are about Carol's computers
    bob.decide("carol", "carol-laptop", "carol-tablet")
    assert bob.questions() == [] and bob.to_review() == []
    assert bob.accepted() == alice.accepted()
    assert len(alice.answers_given) == len(bob.answers_given) == 1


def test_recovering_carol_with_one_answer_each():
    pcs = team(**(SIX | {"carol": ["phone"]}))
    bob = pcs["bob-one"]
    pcs["carol-new"] = new = bob.vouch("carol-new", "carol")
    new.stop("carol-phone")
    del pcs["carol-phone"]
    tell_everyone(bob, pcs)
    tell_everyone(new, pcs)
    for computer in pcs.values():
        if computer.questions():
            assert set(computer.computers_of("carol")) == {"carol-phone", "carol-new"}
            computer.decide("carol", "carol-new")
    for sender in list(pcs.values()):
        tell_everyone(sender, pcs)
    assert asked(pcs) == [] and answers_given(pcs) == 10
    assert all(c.accepted() == set(pcs) for c in pcs.values())


def test_a_good_tablet_is_settled_with_the_lost_phone():
    pcs = team(**SIX)
    carol, phone = pcs["carol-one"], pcs["carol-two"]
    pcs["carol-three"] = phone.link("carol-three")
    tell_everyone(phone, pcs)
    carol.decide("carol", "carol-three")
    del pcs["carol-two"]
    tell_everyone(carol, pcs)
    for person in ("alice", "bob", "dave", "eve", "frank"):
        pcs[f"{person}-one"].decide("carol", "carol-one", "carol-three")
        tell_everyone(pcs[f"{person}-one"], pcs)
    assert asked(pcs) == [] and answers_given(pcs) == 5
    assert not any(c.to_review() for c in pcs.values())


def test_dave_puts_everything_right_in_one_answer():
    dave, from_phone, from_alice, _ = while_dave_is_away()
    dave.receive(from_phone)
    dave.answer("carol-laptop", follow=True)
    dave.receive(from_alice)
    dave.decide("carol", "carol-laptop")
    assert dave.questions() == [] and dave.to_review() == []
    assert dave.accepted() == {"alice-desktop", "carol-laptop", "dave-desktop"}
    assert len(dave.answers_given) == 2


def test_carols_two_links_do_not_cross():
    pcs = team(alice=["desktop"], carol=["laptop", "phone"])
    alice, laptop, phone = pcs.values()
    laptop.link("carol-tablet")
    phone.link("carol-watch")
    tell(laptop, alice)
    tell(phone, alice)
    assert alice.questions() == []
    assert set(alice.computers_of("carol")) == alice.accepted() - {"alice-desktop"}


def test_refusing_one_change_does_not_bring_more_questions():
    pcs = team(alice=["desktop"], carol=["laptop", "phone"])
    alice, laptop, _ = pcs.values()
    laptop.stop("carol-phone")
    tell(laptop, alice)
    alice.decide("carol", "carol-laptop", "carol-phone")
    for i in range(3):
        laptop.link(f"carol-{i}")
        tell(laptop, alice)
        assert alice.questions() == [] and alice.accepts(f"carol-{i}")
    assert len(alice.answers_given) == 1


def test_an_undecided_bob_does_not_bring_the_phones_links_to_alice():
    pcs = after_the_theft()
    alice, bob, phone = (
        pcs[n] for n in ("alice-desktop", "bob-desktop", "carol-phone")
    )
    alice.decide("carol", "carol-laptop", "carol-tablet")
    before = alice.accepted()
    for i in range(3):
        phone.link(f"thief-{i}")
        tell(phone, bob)
        tell(bob, alice)
    assert bob.accepts("thief-2")
    assert alice.questions() == [] and alice.accepted() == before


def test_news_from_a_computer_accepted_in_the_same_answer_is_dealt_with():
    pcs = team(alice=["desktop"], bob=["desktop"], carol=["laptop"])
    alice, bob, _ = pcs.values()
    new = bob.vouch("carol-new", "carol")
    new.stop("carol-laptop")
    tell(bob, alice)
    tell(new, bob)
    tell(bob, alice)
    alice.decide("carol", "carol-laptop", "carol-new")
    assert alice.accepts("carol-laptop") and alice.accepts("carol-new")
    assert alice.questions() == []


def test_deciding_about_carol_settles_nothing_about_frank():
    alice, bob, _, frank = bob_brings_in_frank()
    alice.answer("frank-desktop", follow=True)
    frank.link("frank-laptop")
    tell(frank, alice)
    alice.stop("bob")
    before = alice.to_review()
    assert ("bob", "links", "frank-laptop") in before
    alice.decide("dave", "dave-desktop")
    assert alice.to_review() == before


def test_deciding_about_her_own_computers_leaves_out_this_one():
    pcs = team(alice=["desktop", "laptop"], bob=["desktop"])
    desktop = pcs["alice-desktop"]
    desktop.decide("alice")
    assert desktop.accepted() == {"alice-desktop", "bob-desktop"}
