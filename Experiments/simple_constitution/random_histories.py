"""Run option E through short random histories, looking for what it hides.

    uv run python -m Experiments.simple_constitution.random_histories [HISTORIES]

Seeds count up from 0, so the same command always runs the same histories.

`differences()` works from what other computers have signed. This checks it
against something the model can't see: which computers each signer really
accepted just after signing the last change that has arrived.
"""

import random
import sys
from collections import Counter

from Experiments.simple_constitution.test_stories import team, tell

STEPS = 30
UNEXPLAINED = "wrong for some other reason"
ACTIONS = "link stop accept answer tell tell tell tell decide vouch".split()


class Snapshot:
    """What one computer really held at some moment."""

    def __init__(self, computer):
        self.accepted = computer.accepted()
        self.known = set(computer.owners)
        # Stops it took from its owner's other computers and never signed itself.
        unsigned = {
            about
            for about, change in computer.decisions.items()
            if change.kind == "stops" and change.signer != computer.name
        }
        self.unsigned_stops = {
            c for c, owner in computer.owners.items() if {c, owner} & unsigned
        }


class History:
    def __init__(self, seed):
        self.random = random.Random(seed)
        self.computers = team(
            alice=["desktop", "laptop"],
            bob=["desktop"],
            carol=["laptop", "phone"],
            dave=["desktop"],
        )
        self.signer_after = {}  # id of a change -> what its signer then held
        self.asked = set()  # (computer, id of a change that it asked about)
        self.decisions = 0
        self.uninvited = []  # computers that a decision let in, though not chosen
        for _ in range(STEPS):
            self.step()

    def step(self):
        computer = self.random.choice(list(self.computers.values()))
        getattr(self, self.random.choice(ACTIONS))(computer)
        for c in self.computers.values():
            for change in c.changes.values():
                if change.signer == c.name:
                    self.signer_after.setdefault(change.id, Snapshot(c))
            self.asked |= {(c.name, i) for q in c.questions() for i in q.raised_by}

    def link(self, computer):
        if len(self.computers) < 10:
            name = f"{computer.owner}-{len(self.computers)}"
            self.computers[name] = computer.link(name)

    def vouch(self, computer):
        owner = self.random.choice(["alice", "bob", "carol", "dave", "frank"])
        if len(self.computers) < 10 and owner != computer.owner:
            name = f"{owner}-{len(self.computers)}"
            self.computers[name] = computer.vouch(name, owner)

    def someone(self, computer):
        other = self.random.choice([c for c in computer.owners if c != computer.name])
        about = self.random.choice([other, computer.owners[other]])
        return about if about != computer.owner else other

    def stop(self, computer):
        computer.stop(self.someone(computer))

    def accept(self, computer):
        computer.accept(self.someone(computer))

    def answer(self, computer):
        # The model can't answer when two people are named as one computer's owner.
        about = Counter(q.about for q in computer.questions())
        if single := [a for a in about if about[a] == 1]:
            computer.answer(self.random.choice(single), self.random.random() < 0.6)

    def tell(self, computer):
        other = self.random.choice(list(self.computers.values()))
        if other is not computer:
            tell(computer, other)

    def decide(self, computer):
        person = self.random.choice(sorted(set(computer.owners.values())))
        offered = sorted(computer.computers_of(person))
        about = Counter(q.about for q in computer.questions())
        if person == computer.owner or any(about[c] > 1 for c in offered):
            return
        keep = [c for c in offered if self.random.random() < 0.6]
        before = computer.accepted()
        computer.decide(person, *keep)
        self.decisions += 1
        invited = before | set(keep)
        for c in keep:
            invited |= computer.linked_by(c)
        self.uninvited += computer.accepted() - invited


def check(history, count):
    """Compare each computer's list with what the signers really accepted."""
    count["decisions"] += history.decisions
    count["decisions that let in a computer nobody chose"] += len(history.uninvited)
    for computer in history.computers.values():
        listed = {(d[0], d[2]) for d in computer.differences()}
        for signer in computer.accepted() - {computer.name}:
            changes = [c for c in computer.changes.values() if c.signer == signer]
            if not changes:
                continue
            theirs = history.signer_after[max(c.id for c in changes)]
            for about in computer.owners:
                differs = (about in theirs.accepted) != computer.accepts(about)
                on_list = (signer, about) in listed
                spoken = {
                    (computer.name, c.id)
                    for c in computer._latest_opinions()
                    if c.signer == signer
                    and c.about in (about, computer.owners[about])
                }
                if differs and on_list:
                    count["differences listed"] += 1
                    count["of those, never asked about"] += not spoken & history.asked
                elif differs != on_list:
                    count[why(computer, about, theirs, spoken, on_list)] += 1


def why(computer, about, theirs, spoken, on_list):
    """Why the list and the signer's real answer don't match."""
    wrong = "listed wrongly" if on_list else "not listed"
    if about not in theirs.known:
        return f"{wrong}: the signer hadn't heard of that computer"
    if about in theirs.unsigned_stops:
        return f"{wrong}: the signer took a stop from its owner's other computer"
    if about in theirs.accepted and not spoken:
        return f"{wrong}: this computer stopped it, and the signer hasn't said"
    return UNEXPLAINED


def run(histories):
    count = Counter({UNEXPLAINED: 0})
    for seed in range(histories):
        check(History(seed), count)
    return count


if __name__ == "__main__":
    for what, number in run(int(sys.argv[1]) if sys.argv[1:] else 3000).items():
        print(f"{number:7} {what}")
