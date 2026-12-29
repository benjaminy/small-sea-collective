"""Who can read what a computer uploads after it hears that Bob is out? See REMOVALS.md.

    .venv/bin/python -m pytest -q -s Experiments/keys_for_kept_work/test_removals.py
"""

import pytest

from Experiments.keys_for_kept_work.model import Store
from Experiments.keys_for_kept_work.removals import Listening
from Experiments.keys_for_kept_work.test_story import can_open

RULES = ("compare members", "remember people", "remember removals")


class Team:
    """Alice has a phone and a laptop, and Carol has a laptop. They all know each other."""

    def __init__(self, rule, holds_back=True):
        self.kind = type("Kind", (Listening,), {"rule": rule, "holds_back": holds_back})
        self.store, self.all = Store(), {}
        self.phone = self.make("alice-phone", "Alice")
        self.phone.found()
        self.laptop = self.add(self.phone, "alice-laptop", "Alice")
        self.carol = self.add(self.phone, "carol-laptop", "Carol")
        self.everyone_catches_up(self.phone, self.laptop, self.carol)

    def make(self, name, person):
        self.all[name] = self.kind(name, person, self.store)
        return self.all[name]

    def add(self, inviter, name, person):
        """The inviter records the newcomer, and the person carries the records across."""
        newcomer = self.make(name, person)
        inviter.record(newcomer.card)
        newcomer.team = inviter.team
        newcomer.hear(inviter)
        return newcomer

    def exchange_keys(self, *computers):
        for _ in range(2):
            for c in computers:
                c.deliver(self.all)
            for c in computers:
                c.collect()

    def everyone_catches_up(self, *computers):
        for a in computers:
            for b in computers:
                if a is not b:
                    a.hear(b)
        self.exchange_keys(*computers)

    def reads(self, reader, path):
        """Could this computer open the stored bytes, with every key that was ever sent to it?

        Asks a copy that knows all the records, so that looking changes nothing.
        """
        reader = reader.stolen()
        for other in self.all.values():
            reader.hear(other)
        reader.collect()
        return can_open(reader, path, self.store.now[path])


def bob_comes_and_goes_while_the_phone_is_off(team):
    bob = team.add(team.laptop, "bob-laptop", "Bob")
    team.exchange_keys(team.laptop, bob)
    team.laptop.remove("Bob", ["bob-laptop"])
    team.phone.hear(team.laptop)
    return bob


def bob_joins_and_leaves_with_everyone_watching(team):
    bob = team.add(team.laptop, "bob-laptop", "Bob")
    team.everyone_catches_up(team.phone, team.laptop, team.carol, bob)
    team.laptop.remove("Bob", ["bob-laptop"])
    team.phone.hear(team.laptop)
    return bob


def bob_returns_and_is_removed_again_while_the_phone_is_off(team):
    bob_joins_and_leaves_with_everyone_watching(team)
    team.phone.deliver(team.all)
    team.laptop.collect()
    again = team.add(team.laptop, "bob-new-laptop", "Bob")
    team.exchange_keys(team.laptop, again)
    team.laptop.remove("Bob", ["bob-new-laptop"])
    team.phone.hear(team.laptop)
    return again


def one_stolen_computer_comes_and_goes_while_the_phone_is_off(team):
    """Carol herself stays. Our real records can't say this yet."""
    tablet = team.add(team.laptop, "carol-tablet", "Carol")
    team.exchange_keys(team.laptop, tablet)
    team.laptop.remove("Carol's tablet", ["carol-tablet"])
    team.phone.hear(team.laptop)
    return tablet


LEAKS = {  # whether the removed computer can read the phone's next upload, by rule. Predicted.
    bob_joins_and_leaves_with_everyone_watching: (False, False, False),
    bob_comes_and_goes_while_the_phone_is_off: (True, False, False),
    one_stolen_computer_comes_and_goes_while_the_phone_is_off: (True, False, False),
    bob_returns_and_is_removed_again_while_the_phone_is_off: (True, True, False),
}


@pytest.mark.parametrize("story", LEAKS, ids=lambda s: s.__name__)
def test_who_reads_the_phones_next_upload(story):
    leaked = []
    for rule in RULES:
        team = Team(rule)
        removed = story(team)
        path = team.phone.upload("plans", "not for them")
        team.exchange_keys(team.phone, team.laptop, team.carol)
        assert team.reads(team.laptop, path) and team.reads(team.carol, path)
        leaked.append(team.reads(removed, path))
    print(f"\n   {story.__name__}: {dict(zip(RULES, leaked))}")
    assert tuple(leaked) == LEAKS[story]


def the_phone_removes_bob_before_the_laptop_hears(team):
    bob = team.add(team.laptop, "bob-laptop", "Bob")
    team.everyone_catches_up(team.phone, team.laptop, team.carol, bob)
    team.phone.remove("Bob", ["bob-laptop"])
    path = team.phone.upload("plans", "not for Bob")
    team.phone.deliver(team.all)
    team.laptop.collect()  # the phone's new key arrives before the news about Bob
    team.laptop.deliver(team.all)
    return bob, path


@pytest.mark.parametrize("holds_back", [False, True])
def test_a_late_laptop_passes_on_the_phones_new_key(holds_back):
    team = Team("remember removals", holds_back)
    bob, path = the_phone_removes_bob_before_the_laptop_hears(team)
    assert team.reads(team.laptop, path)
    print(f"\n   holds back: {holds_back}, Bob reads: {team.reads(bob, path)}")
    assert team.reads(bob, path) == (not holds_back)


def test_a_key_held_back_reaches_newcomers_once_the_laptop_hears():
    team = Team("remember removals")
    bob, path = the_phone_removes_bob_before_the_laptop_hears(team)
    dana = team.add(team.laptop, "dana-laptop", "Dana")
    team.exchange_keys(team.laptop, dana)
    assert not team.reads(dana, path)  # the phone hasn't met Dana, and the laptop is waiting
    team.laptop.hear(team.phone)
    team.laptop.deliver(team.all)
    assert team.reads(dana, path)
    assert not team.reads(bob, path)


def test_a_computer_that_has_not_heard_keeps_sharing():
    team = Team("remember removals")
    bob = team.add(team.laptop, "bob-laptop", "Bob")
    team.everyone_catches_up(team.phone, team.laptop, team.carol, bob)
    team.laptop.remove("Bob", ["bob-laptop"])
    assert team.reads(bob, team.phone.upload("plans", "the phone hasn't heard"))
    team.phone.hear(team.laptop)
    assert not team.reads(bob, team.phone.upload("plans", "now it has"))


def test_a_removal_that_lands_during_an_upload_counts_from_the_next_one():
    team = Team("remember removals")
    bob = team.add(team.laptop, "bob-laptop", "Bob")
    team.everyone_catches_up(team.phone, team.laptop, team.carol, bob)
    team.laptop.remove("Bob", ["bob-laptop"])
    during = team.phone.upload("plans", "already on its way", learns_during=team.laptop)
    assert team.reads(bob, during)
    assert not team.reads(bob, team.phone.upload("plans", "the next one"))


def test_no_more_new_keys_than_batches_of_news():
    team = Team("remember removals")
    before = team.phone.keys_made
    for name in ("bob-laptop", "dave-laptop"):
        team.add(team.laptop, name, name)
        team.laptop.remove(name, [name])
    team.phone.hear(team.laptop)
    for n in range(5):
        team.phone.upload("plans", str(n))
        team.phone.deliver(team.all)
    assert team.phone.keys_made == before + 1

    # Alice's new tablet starts out knowing about those removals. Its first key is made
    # before it has read any records, so it makes one more.
    tablet = team.add(team.phone, "alice-tablet", "Alice")
    for n in range(5):
        tablet.upload("notes", str(n))
    assert tablet.keys_made == 2
