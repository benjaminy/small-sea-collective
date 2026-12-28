"""Stories 1-4 from BranchScoped/plan.md, checking the numbered predictions in
BranchScoped/constitution-options.md.

    uv run pytest Experiments/simple_constitution
"""

from dataclasses import replace
from itertools import permutations

import pytest

from Experiments.simple_constitution.model import Computer


def team(follow_own=False, **owners):
    """team(alice=["desktop"]) makes a computer called alice-desktop."""
    names = {f"{o}-{c}": o for o, computers in owners.items() for c in computers}
    return {name: Computer(name, owner, names, follow_own) for name, owner in names.items()}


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
    alice.stop("bob")
    tell_everyone(alice, pcs)
    others = sorted(n for n in pcs if n not in ("alice-one", "bob-one", "bob-two"))
    assert asked(pcs) == others and len(others) == 9
    for name in others:
        pcs[name].answer("bob", follow=True)
    for name in others:
        tell_everyone(pcs[name], pcs)
    assert asked(pcs) == []  # replies raise no new questions

    bob.write("done while removed")
    tell_everyone(bob, pcs)
    assert not pcs["carol-one"].work

    alice.accept("bob")
    tell_everyone(alice, pcs)
    assert asked(pcs) == others
    for name in others:
        pcs[name].answer("bob", follow=True)
    assert answers_given(pcs) == 18
    # Bob's work was waiting, so he has nothing to send again.
    assert all(c.work_signed_by("bob-one") for c in pcs.values())


def test_mistake_corrected_before_anyone_answers():
    pcs = team(**SIX)
    alice = pcs["alice-one"]
    alice.stop("bob")
    tell_everyone(alice, pcs)
    alice.accept("bob")
    tell_everyone(alice, pcs)
    assert asked(pcs) == [] and answers_given(pcs) == 0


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


# Story 4: Alice's laptop sleeps through her decision. "Ask" treats her desktop
# like anyone else's computer; "follow" takes on what she decided there.

ask_or_follow = pytest.mark.parametrize("follow", [False, True], ids=["ask", "follow"])


def while_the_laptop_sleeps(follow):
    pcs = team(
        follow, alice=["desktop", "laptop"], bob=["desktop"], carol=["laptop", "phone"]
    )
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


@ask_or_follow
def test_laptop_hears_the_phone_first(follow):
    pcs, from_desktop, from_phone = while_the_laptop_sleeps(follow)
    laptop = pcs["alice-laptop"]
    laptop.receive(from_phone)
    laptop.write("train notes")
    send_to_thief(laptop, pcs)
    assert thief_reads(pcs) == {"train notes"}

    laptop.receive(from_desktop)
    assert laptop.accepts("carol-phone") != follow
    assert len(laptop.questions()) == (0 if follow else 1)
    send_to_thief(laptop, pcs)
    assert ("after the call" in pcs["carol-phone"].work_signed_by("alice-desktop")) != follow
    # Either way the laptop still sends to a computer the desktop never accepted.
    assert "after the call" in thief_reads(pcs)
    assert laptop.linked_by("carol-phone") & laptop.accepted() == {"thief-laptop"}
    desktop = pcs["alice-desktop"]
    assert desktop.linked_by("carol-phone") == set()
    # The desktop can notice, from who could read the laptop's copy.
    copy = tell(laptop, desktop)
    assert copy.readers - desktop.accepted() >= {"thief-laptop"}


@ask_or_follow
def test_laptop_reads_everything_before_acting(follow):
    pcs, from_desktop, from_phone = while_the_laptop_sleeps(follow)
    laptop = pcs["alice-laptop"]
    laptop.receive(from_phone, from_desktop)
    laptop.write("train notes")
    send_to_thief(laptop, pcs)
    assert thief_reads(pcs) == (set() if follow else {"train notes", "after the call"})


def test_following_makes_the_mistaken_removal_cheaper():
    pcs = team(True, **SIX)
    alice = pcs["alice-one"]
    for decide in (alice.stop, alice.accept):
        decide("bob")
        tell_everyone(alice, pcs)
        assert not pcs["alice-two"].questions()
        for person in ("carol", "dave", "eve", "frank"):
            pcs[f"{person}-one"].answer("bob", follow=True)
            tell(pcs[f"{person}-one"], pcs[f"{person}-two"])
        assert asked(pcs) == []
    assert answers_given(pcs) == 8


@ask_or_follow
def test_a_thief_with_alices_laptop(follow):
    pcs = team(follow, alice=["desktop", "laptop"], bob=["desktop"], carol=["laptop", "phone"])
    desktop, stolen = pcs["alice-desktop"], pcs["alice-laptop"]
    # Carol warns everyone about her phone. The thief answers for Alice.
    pcs["carol-laptop"].stop("carol-phone")
    tell(pcs["carol-laptop"], stolen)
    stolen.answer("carol-phone", follow=False)
    stolen.stop("bob")
    tell(stolen, desktop)
    assert desktop.accepts("bob-desktop") != follow
    assert [q.about for q in desktop.questions()] == (
        [] if follow else ["bob", "carol-phone"]
    )
    # Stopping the laptop undoes nothing, but the desktop has a list to check.
    desktop.stop("alice-laptop")
    assert desktop.accepts("bob-desktop") != follow
    assert {c.about for c in desktop.followed} == (
        {"bob", "carol-phone"} if follow else set()
    )


@ask_or_follow
def test_a_thief_cannot_quietly_reverse_what_alice_decided_here(follow):
    pcs = team(follow, alice=["desktop", "laptop"], bob=["desktop"], carol=["laptop", "phone"])
    desktop, stolen = pcs["alice-desktop"], pcs["alice-laptop"]
    desktop.stop("carol-phone")
    stolen.accept("carol-phone")
    tell(stolen, desktop)
    assert not desktop.accepts("carol-phone")
    assert [q.about for q in desktop.questions()] == ["carol-phone"]


@pytest.mark.parametrize("order", permutations(range(2)))
def test_a_third_computer_asks_when_the_other_two_disagree(order):
    pcs = team(True, alice=["desktop", "laptop", "tablet"], bob=["desktop"])
    pcs["alice-desktop"].stop("bob")
    pcs["alice-laptop"].accept("bob")
    copies = [pcs["alice-desktop"].publish(), pcs["alice-laptop"].publish()]
    tablet = pcs["alice-tablet"]
    for i in order:
        tablet.receive(copies[i])
    assert [q.about for q in tablet.questions()] == ["bob"]
    tablet.answer("bob", follow=True)
    assert tablet.questions() == []


def test_correcting_a_mistake_on_another_computer_costs_a_question():
    pcs = team(True, alice=["desktop", "laptop", "tablet"], bob=["desktop"])
    desktop, laptop, tablet = (
        pcs[f"alice-{c}"] for c in ("desktop", "laptop", "tablet")
    )
    desktop.stop("bob")
    tell_everyone(desktop, pcs)
    laptop.accept("bob")
    tell_everyone(laptop, pcs)
    # The laptop had seen the desktop's decision, but nothing records that.
    assert asked(pcs) == ["alice-desktop", "alice-tablet"]
    desktop.answer("bob", follow=True)
    tell_everyone(desktop, pcs)
    assert asked(pcs) == [] and tablet.accepts("bob-desktop")


def test_alices_computers_may_differ_on_purpose():
    pcs = team(True, alice=["desktop", "laptop"], bob=["desktop"])
    desktop, laptop = pcs["alice-desktop"], pcs["alice-laptop"]
    desktop.stop("bob")
    laptop.accept("bob")
    tell(laptop, desktop)
    desktop.answer("bob", follow=False)
    tell(desktop, laptop)
    # The desktop's reply answers the laptop, so the laptop doesn't ask too.
    assert asked(pcs) == []
    assert not desktop.accepts("bob-desktop") and laptop.accepts("bob-desktop")
