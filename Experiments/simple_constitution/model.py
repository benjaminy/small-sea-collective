"""A throwaway model of option E: each computer keeps its own answer.

See BranchScoped/plan.md and BranchScoped/constitution-options.md.
Signatures are pretend, and nothing is encrypted: `Copy.readers` stands for the
computers that hold the key. So this can show whether the rules make sense to
people, not whether they are secure.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Change:
    """One signed piece of news. A signer numbers its changes from 1."""

    signer: str
    number: int
    kind: str  # "links", "stops" or "accepts"
    about: str  # a computer, or a person for "stops" and "accepts"
    replies_to: frozenset = frozenset()  # ids of the changes this answers
    signed_with: str = ""
    owner: str = ""  # whose computer it is, for "accepts"

    @property
    def id(self):
        return (self.signer, self.number)


@dataclass(frozen=True)
class Work:
    author: str
    text: str


@dataclass(frozen=True)
class Copy:
    """Everything one computer held when it published, as teammates receive it."""

    sender: str
    number: int
    readers: frozenset
    changes: frozenset
    work: frozenset


@dataclass(frozen=True)
class Question:
    kind: str
    about: str
    raised_by: frozenset  # ids of the changes that raised it
    owner: str = ""  # whose computer it is, for "accepts"
    denied_by: frozenset = frozenset()  # computers that say the opposite


class Computer:
    def __init__(self, name, owner, team):
        """`team` maps each founding computer to its owner."""
        self.name, self.owner = name, owner
        self.followed = []  # stops taken on from the owner's other computers
        self.owners = dict(team)
        self.introduced_by = {}  # computer -> the change that linked it
        self.decisions = {}  # person or computer -> the change behind this answer
        self.changes = {}  # every genuine change heard, acted on or not
        self.answered = set()
        self.answers_given = []  # each time the owner had to answer
        self.work = set()
        self.published = []
        self.latest_from = {}  # sender -> newest copy this computer could read
        self.unreadable_from = {}  # sender -> newest number it couldn't read
        self.waiting = {}  # copies from computers it doesn't accept

    # What this computer accepts

    @property
    def stopped(self):
        return {a for a, change in self.decisions.items() if change.kind == "stops"}

    def accepts(self, computer):
        return (
            computer in self.owners
            and computer not in self.stopped
            and self.owners[computer] not in self.stopped
        )

    def _why_stopped(self, computer):
        return {computer, self.owners.get(computer, computer)} & self.stopped

    def accepted(self):
        return {c for c in self.owners if self.accepts(c)}

    # What its owner does

    def link(self, new_name):
        """Add another computer for the same owner, starting from this answer."""
        self._sign("links", new_name)
        self._look_again()
        return self._start(new_name, self.owner)

    def vouch(self, new_name, owner):
        """Say that a new computer is someone else's, and get it started."""
        self.owners[new_name] = owner
        self._sign("accepts", new_name)
        self.introduced_by[new_name] = self.decisions[new_name]
        new = self._start(new_name, owner)
        # Its owner chose none of these.
        new.followed = [c for c in self.decisions.values() if c.kind == "stops"]
        return new

    def _start(self, new_name, owner):
        new = Computer(new_name, owner, self.owners)
        new.introduced_by = dict(self.introduced_by)
        new.decisions = dict(self.decisions)
        new.followed = list(self.followed)
        new.changes = dict(self.changes)
        new.answered = set(self.answered)
        new.work = set(self.work)
        new.latest_from = dict(self.latest_from)
        return new

    def stop(self, about):
        self._settle(about)
        self._sign("stops", about)

    def accept(self, about):
        self._settle(about)
        self._admit(about)
        self._sign("accepts", about)
        self._look_again()

    def write(self, text):
        self.work.add(Work(self.name, text))

    def answer(self, about, follow):
        """Follow the news about someone, or keep this computer's own answer."""
        (question,) = [q for q in self.questions() if q.about == about]
        self.answers_given.append(question)
        self._settle(about)
        stop = (question.kind == "stops") == follow
        if not stop:
            self._admit(about)
        self._sign("stops" if stop else "accepts", about, question.raised_by)
        self._look_again()

    def decide(self, person, *keep):
        """Say which of someone's computers to accept, all in one answer."""
        before = len(self.answers_given)
        computers = set(self.computers_of(person))
        if keep and person in self.stopped:
            # Accepting lets in what their computers linked, so stop these first.
            for computer in sorted(computers - set(keep) - self.stopped):
                self.stop(computer)
            self.accept(person)
        for computer in sorted(computers):
            differs = (computer in keep) != self.accepts(computer)
            if computer in {q.about for q in self.questions()}:
                self.answer(computer, follow=differs)
            elif differs:
                (self.accept if computer in keep else self.stop)(computer)
        for _, kind, about in self.to_review():
            if kind == "links" and about in keep:
                self.accept(about)
        for computer in computers:  # a newly accepted one may have brought news
            self._settle(computer)
        del self.answers_given[before + 1 :]

    # Sending and receiving

    def publish(self):
        copy = Copy(
            self.name,
            len(self.published) + 1,
            frozenset(self.accepted()),
            frozenset(self.changes.values()),
            frozenset(self.work),
        )
        self.published.append(copy)
        return copy

    def receive(self, *copies):
        """Take in some copies, then act on all of them together."""
        for copy in copies:
            self._take(copy)
        self._look_again()

    def _take(self, copy):
        if self.name not in copy.readers:
            seen = self.unreadable_from.get(copy.sender, 0)
            self.unreadable_from[copy.sender] = max(seen, copy.number)
            return
        for change in copy.changes:
            if change.signed_with == change.signer:
                self.changes.setdefault(change.id, change)
        self.waiting[copy.sender, copy.number] = copy

    # What it can tell its owner

    def unconfirmed(self):
        """Stops it followed that its owner hasn't confirmed or undone here."""
        return [c for c in self.followed if self.decisions[c.about] == c]

    def questions(self):
        """News that differs from this computer's answer.

        A reply counts only if it answers nobody this computer accepts, because
        its owner may not have seen what was being answered, or if someone is
        speaking about their own computer.
        """
        unconfirmed = {c.about for c in self.unconfirmed()}
        found = {}
        for change in self._latest_opinions():
            stopped = change.about in self.stopped
            known = (
                stopped
                or change.about in self.owners
                or change.about in self.owners.values()
            )
            if (
                (
                    self.accepts(change.signer)
                    or change.kind == "stops"
                    and set() < self._why_stopped(change.signer) <= unconfirmed
                )
                and (
                    self.owners.get(change.signer) == self.owners.get(change.about, 0)
                    or not any(self.accepts(s) for s, _ in change.replies_to)
                )
                and change.id not in self.answered
                and change.about not in (self.name, self.owner)
                and (
                    stopped != (change.kind == "stops")
                    if known
                    else change.owner
                )
            ):
                key = (change.kind, change.about, change.owner)
                found.setdefault(key, set()).add(change.id)
        return [
            Question(kind, about, frozenset(ids), owner, self._denied_by(kind, about))
            for (kind, about, owner), ids in sorted(found.items())
        ]

    def computers_of(self, person):
        """All of someone's computers that this one knows of, to decide together.

        Gives each one's name, whether this computer accepts it, who introduced
        it, and which computers say to stop or accept it.
        """
        names = {c for c, owner in self.owners.items() if owner == person}
        names |= {q.about for q in self.questions() if q.owner == person}
        return {
            name: (
                self.accepts(name),
                self.introduced_by[name].signer if name in self.introduced_by else None,
                self._denied_by("accepts", name),
                self._denied_by("stops", name),
            )
            for name in names - {self.name}
        }

    def differences(self):
        """Where a computer we accept last reported including someone we don't.

        Or the reverse. This never asks anything. Each entry gives the computer
        that reported, whether it includes the other one, which one that is, and
        what it said about that computer or its owner.
        """
        found = []
        for signer in sorted(self.accepted() - {self.name}):
            said = {c.about: c.kind for c in self._latest_opinions() if c.signer == signer}
            for computer in sorted({*self.owners, *said} - {*self.owners.values()}):
                about = {computer, self.owners.get(computer)} & set(said)
                includes = "stops" not in {said[a] for a in about}
                if about and includes != self.accepts(computer):
                    reasons = tuple((said[a], a) for a in sorted(about))
                    found.append((signer, includes, computer, reasons))
        return found

    def _denied_by(self, kind, about):
        return frozenset(
            c.signer
            for c in self._latest_opinions()
            if c.about == about and c.kind != kind
        )

    def to_review(self):
        """What still rests on those this computer has stopped accepting.

        Lists (whom it stopped, "links", a computer they linked), or (whom it
        stopped, this computer's answer, whom that answer is about).
        """
        found = set()
        for gone in self.stopped:
            named = {c for c, owner in self.owners.items() if gone in (c, owner)}
            linked = set().union(*(self.linked_by(c) for c in named)) - {self.name}
            for computer in linked - set(self.decisions):
                if self.accepts(computer) and not self._cleared(computer, named | linked):
                    found.add((gone, "links", computer))
            for about, decision in self.decisions.items():
                agreed = {
                    c.signer
                    for c in self.changes.values()
                    if c.id in decision.replies_to and c.kind == decision.kind
                }
                if (agreed | {decision.signer}) & (named | linked):
                    found.add((gone, decision.kind, about))
        return sorted(found)

    def _cleared(self, computer, doubted):
        """Whether its owner accepts it, on a computer that isn't in doubt."""
        return any(
            c.about == computer
            and c.kind == "accepts"
            and c.signer not in doubted
            and self.accepts(c.signer)
            and self.owners[c.signer] == self.owners[computer]
            for c in self._latest_opinions()
        )

    def linked_by(self, computer):
        """The computers that this one linked, and those that they linked."""
        found = set()
        for new, change in self.introduced_by.items():
            if change.signer == computer:
                found |= {new} | self.linked_by(new)
        return found

    def copies_readable_by(self, computer):
        return [copy.number for copy in self.published if computer in copy.readers]

    def work_signed_by(self, computer):
        return {work.text for work in self.work if work.author == computer}

    def explain(self, teammate, about):
        """What the teammate's newest readable copy says about someone we stopped."""
        copy = self.latest_from.get(teammate)
        if copy is None:
            return "nothing received"
        if about not in copy.readers:
            return "had stopped"
        ours = {
            c.id for c in self.changes.values() if c.about == about and c.kind == "stops"
        }
        if any(
            c.signer == teammate and c.kind == "accepts" and c.replies_to & ours
            for c in copy.changes
        ):
            return "chose to keep"
        if ours & {c.id for c in copy.changes}:
            return "had heard, not answered"
        return "had not heard"

    # Inside

    def _settle(self, about):
        """The owner has now seen every opinion held about someone."""
        self.answered |= {c.id for c in self._latest_opinions() if c.about == about}

    def _admit(self, about):
        """Take teammates' word for whose computer this is, unless they differ."""
        claims = [
            c
            for c in self._latest_opinions()
            if c.about == about and c.owner and self.accepts(c.signer)
        ]
        if about not in self.owners and len({c.owner for c in claims}) == 1:
            self.owners[about] = claims[0].owner
            self.introduced_by[about] = claims[0]

    def _follow_own_stops(self):
        """Stop accepting whoever the owner stopped on another computer.

        If any of the owner's computers has said to accept them, ask instead.
        """
        own = [
            c
            for c in self._latest_opinions()
            if self.accepts(c.signer)
            and self.owners[c.signer] == self.owner
            and c.about not in (self.name, self.owner)
        ]
        kept = {c.about for c in own if c.kind == "accepts"}
        for change in own:
            if change.about not in self.stopped | kept:
                self.followed.append(change)
                self.decisions[change.about] = change

    def _sign(self, kind, about, replies_to=frozenset()):
        number = 1 + sum(c.signer == self.name for c in self.changes.values())
        owner = self.owners.get(about, "") if kind == "accepts" else ""
        change = Change(self.name, number, kind, about, replies_to, self.name, owner)
        self.changes[change.id] = change
        if kind != "links":
            self.decisions[about] = change

    def _latest_opinions(self):
        latest = {}
        for change in sorted(self.changes.values(), key=lambda c: c.number):
            if change.kind != "links":
                latest[change.signer, change.about] = change
        return latest.values()

    def _look_again(self):
        """Act on everything held that this computer now has reason to accept."""
        progress = True
        while progress:
            progress = False
            self._follow_own_stops()  # first, so a stop beats a link
            for change in sorted(self.changes.values(), key=lambda c: c.id):
                if (
                    change.kind == "links"
                    and change.about not in self.owners
                    and self.accepts(change.signer)
                ):
                    self.owners[change.about] = self.owners[change.signer]
                    self.introduced_by[change.about] = change
                    progress = True
        for key in sorted(self.waiting):
            if self.accepts(key[0]):
                copy = self.waiting.pop(key)
                self.work |= copy.work
                old = self.latest_from.get(copy.sender)
                if old is None or old.number < copy.number:
                    self.latest_from[copy.sender] = copy
