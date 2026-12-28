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


class Computer:
    def __init__(self, name, owner, team, follow_own=False):
        """`team` maps each founding computer to its owner.

        With `follow_own`, this computer takes on what its owner decided on
        their other computers, and asks only when those disagree.
        """
        self.name, self.owner, self.follow_own = name, owner, follow_own
        self.followed = []  # what it took on from the owner's other computers
        self.owners = dict(team)
        self.introduced_by = {}  # computer -> the change that linked it
        self.stopped = set()  # people and computers this one doesn't accept
        self.changes = {}  # every genuine change heard, acted on or not
        self.answered = set()
        self.answers_given = []  # each time the owner had to answer
        self.work = set()
        self.published = []
        self.latest_from = {}  # sender -> newest copy this computer could read
        self.unreadable_from = {}  # sender -> newest number it couldn't read
        self.waiting = {}  # copies from computers it doesn't accept

    # What this computer accepts

    def accepts(self, computer):
        return (
            computer in self.owners
            and computer not in self.stopped
            and self.owners[computer] not in self.stopped
        )

    def accepted(self):
        return {c for c in self.owners if self.accepts(c)}

    # What its owner does

    def link(self, new_name):
        """Add another computer for the same owner, starting from this answer."""
        self._sign("links", new_name)
        self._look_again()
        new = Computer(new_name, self.owner, self.owners, self.follow_own)
        new.introduced_by = dict(self.introduced_by)
        new.stopped = set(self.stopped)
        new.changes = dict(self.changes)
        new.answered = set(self.answered)
        new.work = set(self.work)
        new.latest_from = dict(self.latest_from)
        return new

    def stop(self, about):
        self._settle(about)
        self.stopped.add(about)
        self._sign("stops", about)

    def accept(self, about):
        self._settle(about)
        self.stopped.discard(about)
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
        (self.stopped.add if stop else self.stopped.discard)(about)
        self._sign("stops" if stop else "accepts", about, question.raised_by)
        self._look_again()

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

    def questions(self):
        """News that differs from this computer's answer.

        Replies don't count, unless they come from the owner's other computers
        and those disagree.
        """
        mine = {id for id in self.changes if id[0] == self.name}
        found = {}
        for change in self._latest_opinions():
            stopped = change.about in self.stopped
            if (
                self.accepts(change.signer)
                and (
                    not change.replies_to
                    or (self._own(change) and not change.replies_to & mine)
                )
                and change.id not in self.answered
                and change.about not in (self.name, self.owner)
                and (change.about in self.owners or change.about in self.owners.values())
                and stopped != (change.kind == "stops")
            ):
                found.setdefault((change.kind, change.about), set()).add(change.id)
        return [Question(k, a, frozenset(ids)) for (k, a), ids in sorted(found.items())]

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

    def _own(self, change):
        """Whether this computer should follow the change as its owner's."""
        return (
            self.follow_own
            and self.accepts(change.signer)
            and self.owners[change.signer] == self.owner
        )

    def _settle(self, about):
        """The owner has now seen every opinion held about someone."""
        self.answered |= {c.id for c in self._latest_opinions() if c.about == about}

    def _follow_own_computers(self):
        """Take on what the owner decided elsewhere, where it's all one answer."""
        opinions = {}
        for change in self._latest_opinions():
            if self._own(change):
                opinions.setdefault(change.about, []).append(change)
        for about, changes in opinions.items():
            if len({c.kind for c in changes}) > 1:
                continue
            stop = changes[0].kind == "stops"
            replies = frozenset().union(*(c.replies_to for c in changes))
            if stop != (about in self.stopped) or replies - self.answered:
                self.followed += [c for c in changes if c.signer != self.name]
                (self.stopped.add if stop else self.stopped.discard)(about)
                self.answered |= replies

    def _sign(self, kind, about, replies_to=frozenset()):
        number = 1 + sum(c.signer == self.name for c in self.changes.values())
        change = Change(self.name, number, kind, about, replies_to, self.name)
        self.changes[change.id] = change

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
            self._follow_own_computers()  # first, so a stop beats a link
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
