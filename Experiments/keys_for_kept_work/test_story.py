"""The lost-phone story, run through each design. Predictions are in README.md.

    .venv/bin/python -m pytest -q -s Experiments/keys_for_kept_work
"""

import json

import pytest

from Experiments.keys_for_kept_work.model import (
    CannotOpen, Computer, MissingHistory, OneKeyEach, OneKeyEachListed, Rejected, Snapshot, Store,
    digest, pack,
)

DESIGNS = {"B": OneKeyEach, "B without locks": OneKeyEachListed, "E": Snapshot}


def can_open(computer, path, data):
    try:
        computer.decrypt(path, data)
        return True
    except CannotOpen:
        return False


def try_read(computer, person, folder):
    try:
        return computer.stolen().read(person, folder)  # look without changing anything
    except (CannotOpen, MissingHistory) as error:
        return type(error).__name__


class Team:
    """Everything up to the moment the phone sinks."""

    def __init__(self, design, edits=0):
        self.store = Store()
        self.all = {}
        make = lambda name, person: self.all.setdefault(name, design(name, person, self.store))
        phone = self.phone = make("alice-phone", "Alice")
        laptop = self.laptop = make("alice-laptop", "Alice")
        carol = self.carol = make("carol-laptop", "Carol")
        tablet = self.tablet = make("carol-tablet", "Carol")
        dave = self.dave = make("dave-laptop", "Dave")
        self.bob = make("bob-laptop", "Bob")

        phone.found()
        phone.commit("plans", "plans 1")
        phone.publish("plans")
        self.before_laptop = len(self.store.seen)
        self.introduce(phone, laptop)
        for newcomer in (carol, tablet, dave):
            inviter = carol if newcomer is tablet else phone
            self.introduce(inviter, newcomer)
            for other in (phone, laptop, carol, tablet):
                if other not in (inviter, newcomer) and other.team and newcomer.name not in other.accepts:
                    other.accept(newcomer)
                    if other.name not in newcomer.accepts:
                        newcomer.accept(other)

        laptop.read("Alice", "plans")
        for n in range(edits):
            laptop.commit("harvest", f"harvest edit {n}")
            laptop.publish("harvest")
        laptop.commit("harvest", "harvest 1")
        laptop.publish("harvest")
        self.dave_could = try_read(dave, "Alice", "harvest")

        # Everyone stops accepting Dave, so every key changes once.
        for computer in (phone, laptop, carol, tablet):
            computer.stop_accepting("dave-laptop", self.all)
        self.after_dave = len(self.store.seen)

        phone.commit("plans", "plans 2")
        phone.publish("plans")
        laptop.read("Alice", "plans")

        # The race: the laptop's upload loses, and only the phone's parent is kept.
        phone.commit("race", "agreed")
        phone.publish("race")
        laptop.read("Alice", "race")
        saw = self.store.now["Alice/race/head"]
        self.lost_commit = laptop.commit("race", "agreed, plus the laptop's unlucky words")
        phone.commit("race", "agreed, and the phone won")
        assert phone.publish("race")[0]
        self.winning_head = self.store.now["Alice/race/head"]
        won, self.lost_path = laptop.publish("race", onto=saw)
        self.lost_head = self.store.seen[-1][1]
        assert not won
        laptop.read("Alice", "race")
        laptop.commit("race", "agreed, and settled")
        assert laptop.publish("race")[0]

        # Carol has work that Alice's laptop never merges.
        carol.read("Alice", "plans")
        carol.commit("plans", "plans 2, plus Carol's note")
        carol.publish("plans")
        self.seen_when_phone_sank = len(self.store.seen)
        phone.sunk = True

    def introduce(self, inviter, newcomer):
        inviter.accept(newcomer)
        newcomer.accept(inviter)


@pytest.fixture(params=DESIGNS, scope="module")
def story(request):
    """Run the whole story once and write down what happened."""
    name = request.param
    team = Team(DESIGNS[name])
    store, laptop, carol, tablet, bob = team.store, team.laptop, team.carol, team.tablet, team.bob
    saw = {}

    saw["Dave read the team's work before he was dropped"] = team.dave_could == "harvest 1"
    saw["Dave can open something uploaded later"] = any(
        can_open(team.dave, p, d) for p, d in store.seen[team.after_dave:]
        if p.split("/")[0] in ("Alice", "Carol")
    )

    # The laptop admits Bob. The phone never comes back.
    sent = store.sent["alice-laptop"]
    team.introduce(laptop, bob)
    saw["bytes the laptop sent to admit Bob"] = store.sent["alice-laptop"] - sent
    saw["keys Bob holds on arrival"] = bob.keys_kept()

    latest = store.now["Alice/plans/head"]
    saw["Bob can open the latest stored upload of the phone's folder"] = can_open(
        bob, "Alice/plans/head", latest)
    if "plans" not in bob.heads:
        bob.read("Alice", "plans")
        bob.read("Alice", "race")
    text = lambda folder: bob.commits[bob.heads[folder]]["body"]["text"]
    saw["Bob has the phone's work"] = text("plans") == "plans 2"
    saw["Bob checked that Alice wrote it"] = all(
        bob.author(c) == "Alice" for c in bob.ancestry(bob.heads["plans"]))

    lost = next(d for p, d in store.seen if p == team.lost_path)
    saw["Bob can open the losing upload"] = can_open(bob, team.lost_path, lost)
    saw["Bob received the losing commit as history"] = team.lost_commit in bob.commits

    # The laptop publishes first, then Bob.
    laptop.commit("plans", "plans 3")
    laptop.publish("plans")
    saw["Bob follows the laptop's next update"] = bob.read("Alice", "plans") == "plans 3"
    bob.commit("plans", "plans 4, by Bob")
    bob.publish("plans")
    saw["the laptop reads Bob's first update"] = laptop.read("Bob", "plans") == "plans 4, by Bob"

    # Carol's laptop accepts Bob, at first without sending any history.
    saw["Bob reads Carol's work before she accepts him"] = try_read(bob, "Carol", "plans")
    if name == "E":
        carol.accept(bob, snapshot=False)
    else:
        carol.accept(bob)
    carol.commit("plans", "plans 2, plus Carol's second note")
    carol.publish("plans")
    saw["Bob reads Carol's next update once she gives him her key"] = try_read(bob, "Carol", "plans")
    if name == "E":
        carol.accept(bob)
        saw["and once she also sends a snapshot"] = try_read(bob, "Carol", "plans")
    bob.accept(carol)
    tablet.accept(bob)
    bob.accept(tablet)

    # Alice stops accepting Bob. Carol's laptop hears, and her tablet doesn't.
    sent = store.sent["alice-laptop"]
    laptop.stop_accepting("bob-laptop", team.all)
    saw["bytes the laptop sent to drop Bob"] = store.sent["alice-laptop"] - sent
    carol.stop_accepting("bob-laptop", team.all)
    laptop.commit("plans", "plans 5, not for Bob")
    laptop.publish("plans")
    carol.commit("secret", "Carol's laptop, not for Bob")
    carol.publish("secret")
    saw["Bob reads the laptop after it drops him"] = try_read(bob, "Alice", "plans")
    saw["Bob reads Carol's laptop after it drops him"] = try_read(bob, "Carol", "secret")
    tablet.read("Carol", "secret")
    tablet.commit("secret", "Carol's laptop, not for Bob; tablet adds a line")
    _, by_tablet = tablet.publish("secret")
    opened = next(d for p, d in store.seen if p == by_tablet)
    saw["Bob reads that same work through the late tablet"] = can_open(bob, by_tablet, opened)
    tablet.stop_accepting("bob-laptop", team.all)
    tablet.commit("secret", "after the tablet hears")
    tablet.publish("secret")
    saw["Bob reads the tablet after it hears"] = try_read(bob, "Carol", "secret")

    # The laptop is stolen. Alice has no computer left.
    thief = laptop.stolen()
    uploads = [(p, d) for p, d in store.seen if p.split("/")[0] in ("Alice", "Bob", "Carol")]
    early = [(p, d) for p, d in store.seen[:team.before_laptop] if p.startswith("Alice/")]
    saw["stored uploads the thief can open"] = (
        f"{sum(can_open(laptop.stolen(), p, d) for p, d in uploads)} of {len(uploads)}")
    saw["those from before the laptop joined"] = (
        f"{sum(can_open(laptop.stolen(), p, d) for p, d in early)} of {len(early)}")
    saw["keys on the stolen laptop"] = laptop.keys_kept()

    def thief_reads(writer, words):
        writer.commit("later", words)
        _, path = writer.publish("later")
        return can_open(thief, path, store.now[path])

    saw["thief reads Carol's laptop before it hears"] = thief_reads(carol, "one")
    carol.stop_accepting("alice-laptop", team.all)
    saw["thief reads Carol's laptop after it hears"] = thief_reads(carol, "two")
    tablet.read("Carol", "later")
    saw["thief reads that same work through the late tablet"] = thief_reads(tablet, "two, plus")
    tablet.stop_accepting("alice-laptop", team.all)
    saw["thief reads the tablet after it hears"] = thief_reads(tablet, "three")

    print(f"\n== {name}")
    for what, result in saw.items():
        print(f"   {what}: {result}")
    return name, saw


def test_predictions(story):
    name, saw = story
    b = name != "E"
    expected = {
        "Dave read the team's work before he was dropped": True,
        "Dave can open something uploaded later": False,
        "Bob can open the latest stored upload of the phone's folder": b,
        "Bob has the phone's work": True,
        "Bob checked that Alice wrote it": True,
        "Bob can open the losing upload": b,
        "Bob received the losing commit as history": False,
        "Bob follows the laptop's next update": True,
        "the laptop reads Bob's first update": True,
        "Bob reads Carol's work before she accepts him": "CannotOpen",
        "Bob reads Carol's next update once she gives him her key":
            "plans 2, plus Carol's second note" if b else "CannotOpen",
        "Bob reads the laptop after it drops him": "CannotOpen",
        "Bob reads Carol's laptop after it drops him": "CannotOpen",
        "Bob reads that same work through the late tablet": True,
        "Bob reads the tablet after it hears": "CannotOpen",
        "thief reads Carol's laptop before it hears": True,
        "thief reads Carol's laptop after it hears": False,
        "thief reads that same work through the late tablet": True,
        "thief reads the tablet after it hears": False,
    }
    if not b:
        expected["and once she also sends a snapshot"] = "plans 2, plus Carol's second note"
    assert {k: saw[k] for k in expected} == expected
    opened, total = saw["stored uploads the thief can open"].split(" of ")
    assert (opened == total) == b
    assert saw["those from before the laptop joined"].startswith("2" if b else "0")


@pytest.mark.parametrize("name", DESIGNS)
def test_the_laptop_cannot_put_words_in_the_phones_mouth(name):
    team = Team(DESIGNS[name])
    laptop, bob = team.laptop, team.bob
    body = {"folder": "plans", "text": "forged", "parents": [], "by": "alice-phone"}
    forged = {"body": body, "signature": laptop.sign("commit", body)}
    laptop.commits[digest(pack(forged))] = forged
    laptop.heads = {"plans": digest(pack(forged))}
    laptop.publish("plans")
    with pytest.raises(Rejected, match="alice-phone"):
        team.introduce(laptop, bob)  # E's snapshot already carries the forgery
        bob.read("Alice", "plans")
    assert digest(pack(forged)) not in bob.commits


@pytest.mark.parametrize("name", DESIGNS)
def test_the_laptop_cannot_swap_the_phones_signing_key(name):
    team = Team(DESIGNS[name])
    laptop, bob = team.laptop, team.bob
    impostor = DESIGNS[name]("alice-phone", "Alice", Store())
    laptop.record(impostor.card)
    with pytest.raises(Rejected, match="one name"):
        laptop.accept(bob)


def test_what_one_stolen_key_opens():
    """The newest key of one computer, taken without anything else."""
    opens = {}
    for name, design in DESIGNS.items():
        team = Team(design)
        mine = [(p, d) for p, d in team.store.seen
                if p.startswith("Alice/") and b"alice-phone" in d and can_open(team.phone, p, d)]
        finder = design("finder", "nobody", team.store)
        finder.team, finder.records = team.phone.team, team.phone.records
        newest = team.phone.newest_key()
        if name == "E":
            chain_id, chain_key, n, public = newest["chain"]
            from Experiments.keys_for_kept_work import sender_keys as group
            finder.senders[("alice-phone", chain_id)] = group.process_sender_key_distribution(
                group.SenderKeyDistributionMessage(
                    b"team", b"alice-phone", bytes.fromhex(chain_id), n,
                    bytes.fromhex(chain_key), bytes.fromhex(public)))
        else:
            seed = bytes.fromhex(newest["seeds"]["alice-phone"][0])
            finder.seeds["alice-phone"] = {
                finder.key_id(seed): seed, **finder.unlock_older("alice-phone", seed)}
        opens[name] = sum(can_open(finder, p, d) for p, d in mine), len(mine)
    print("\n   phone's stored uploads that its newest key opens:", opens)
    assert opens["B"][0] == opens["B"][1]
    assert 0 < opens["B without locks"][0] < opens["B without locks"][1]
    assert opens["E"][0] == 0


def test_cost_as_history_grows():
    print()
    cost = {}
    for name, design in DESIGNS.items():
        for edits in (10, 100, 400):
            team = Team(design, edits)
            sent = team.store.sent["alice-laptop"]
            team.introduce(team.laptop, team.bob)
            admit = team.store.sent["alice-laptop"] - sent
            sent = team.store.sent["alice-laptop"]
            team.laptop.stop_accepting("bob-laptop", team.all)
            drop = team.store.sent["alice-laptop"] - sent
            cost[name, edits] = admit, drop, team.laptop.keys_kept()
            print(f"   {name}, {edits} edits: admit {admit} bytes, drop {drop} bytes,"
                  f" laptop keeps {team.laptop.keys_kept()} keys")
    for name in ("B", "B without locks"):
        assert cost[name, 10] == cost[name, 400]
    assert cost["E", 400][0] > 10 * cost["E", 10][0]
