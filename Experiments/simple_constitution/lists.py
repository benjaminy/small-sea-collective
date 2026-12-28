"""A throwaway model of options B and C together: lists that replace lists.

The team is a list of people, and each person has a list of computers. Each
computer follows one version of each list and tells the others which.
See BranchScoped/constitution-options.md, and model.py for what this kind of
model leaves out.
"""

from dataclasses import dataclass

from Experiments.simple_constitution.model import Work

TEAM = "the team"


@dataclass(frozen=True)
class Version:
    subject: str  # TEAM or a person
    members: frozenset  # people for TEAM, or that person's computers
    signer: str
    replaces: frozenset = frozenset()  # the versions themselves
    signed_with: str = ""

    def older(self):
        """Every version that this one replaces, directly or not."""
        return self.replaces.union(*(v.older() for v in self.replaces))

    def dropped(self):
        """Whoever was on a list that this one replaces, but isn't on this one."""
        return frozenset().union(*(v.members for v in self.replaces)) - self.members


@dataclass(frozen=True)
class View:
    """Which version of each list a computer followed when it published."""

    computer: str
    number: int
    follows: frozenset
    signed_with: str


@dataclass(frozen=True)
class Copy:
    sender: str
    number: int
    readers: frozenset
    versions: frozenset
    views: frozenset
    work: frozenset


@dataclass(frozen=True)
class Question:
    version: Version
    followed_by: frozenset  # accepted computers that follow it
    adds: frozenset
    drops: frozenset

    @property
    def about(self):
        return self.version.subject


class Computer:
    def __init__(self, name, owner, follows):
        self.name, self.owner = name, owner
        self.follows = dict(follows)  # subject -> Version
        self.versions = set(follows.values())
        self.views = {}  # computer -> its newest View
        self.answered = set()  # versions the owner has decided about
        self.answers_given = []
        self.work = set()
        self.published = []
        self.waiting = {}

    # What this computer accepts

    def people(self):
        return self.follows[TEAM].members

    def computers_of(self, person):
        version = self.follows.get(person)
        return version.members if version else frozenset()

    def accepted(self):
        return set().union(*(self.computers_of(p) for p in self.people()))

    def accepts(self, computer):
        return computer in self.accepted()

    # What its owner does

    def link(self, new_name):
        """Add a computer to the owner's own list."""
        mine = self.follows[self.owner]
        self._sign(self.owner, mine.members | {new_name}, {mine})
        return self._start(new_name, self.owner)

    def replace(self, subject, *members):
        """Sign a list that replaces every version this computer holds."""
        held = {v for v in self.versions if v.subject == subject}
        self._sign(subject, frozenset(members), held)
        self._look_again()

    def drop(self, subject, *members):
        self.replace(subject, *(self.follows[subject].members - set(members)))

    def invite(self, person, computer):
        """Bring in a new person, or give someone a fresh start."""
        self.replace(person, computer)
        if person not in self.people():
            mine = self.follows[TEAM]
            self._sign(TEAM, mine.members | {person}, {mine})
        return self._start(computer, person)

    def answer(self, about, follow):
        (question,) = [q for q in self.questions() if q.about == about]
        self.choose(question.version, follow)

    def choose(self, version, follow):
        """Decide about one of several versions."""
        self.answers_given.append(version)
        self.answered.add(version)
        if follow:
            self._follow(version)
        self._look_again()

    def write(self, text):
        self.work.add(Work(self.name, text))

    # Sending and receiving

    def publish(self):
        number = len(self.published) + 1
        view = View(self.name, number, frozenset(self.follows.values()), self.name)
        self.views[self.name] = view
        copy = Copy(
            self.name,
            number,
            frozenset(self.accepted()),
            frozenset(self.versions),
            frozenset(self.views.values()),
            frozenset(self.work),
        )
        self.published.append(copy)
        return copy

    def receive(self, *copies):
        for copy in copies:
            if self.name in copy.readers:
                self._take(copy)
        self._look_again()

    def _take(self, copy):
        self.versions |= {v for v in copy.versions if v.signed_with == v.signer}
        for view in copy.views:
            old = self.views.get(view.computer)
            if view.signed_with == view.computer and (
                old is None or old.number < view.number
            ):
                self.views[view.computer] = view
        self.waiting[copy.sender, copy.number] = copy

    # What it can tell its owner

    def questions(self):
        """Versions that accepted computers follow and this one doesn't."""
        found = {}
        for computer, version in self._others():
            mine = self.follows.get(version.subject)
            if (
                version not in self.answered
                and mine is not None
                and version.members != mine.members
                and version not in mine.older()
            ):
                found.setdefault(version, set()).add(computer)
        return [
            Question(
                version,
                frozenset(computers),
                version.members - self.follows[version.subject].members,
                self.follows[version.subject].members - version.members,
            )
            for version, computers in sorted(
                found.items(), key=lambda f: (f[0].subject, f[0].signer)
            )
        ]

    def work_signed_by(self, computer):
        return {work.text for work in self.work if work.author == computer}

    # Inside

    def _start(self, name, owner):
        new = Computer(name, owner, self.follows)
        new.versions = set(self.versions)
        new.views = dict(self.views)
        new.answered = set(self.answered)
        new.work = set(self.work)
        return new

    def _sign(self, subject, members, replaces):
        version = Version(subject, members, self.name, frozenset(replaces), self.name)
        self.versions.add(version)
        self._follow(version)

    def _follow(self, version):
        self.follows[version.subject] = version
        for person in version.members if version.subject == TEAM else ():
            # A new person's computers come from whoever brought them in.
            for theirs in self._followed_by(version.signer):
                if theirs.subject == person:
                    self.follows.setdefault(person, theirs)

    def _followed_by(self, computer):
        view = self.views.get(computer)
        return view.follows if view else ()

    def _others(self):
        """What each other accepted computer follows."""
        return [
            (computer, version)
            for computer in sorted(self.accepted() - {self.name})
            for version in self._followed_by(computer)
        ]

    def _routine(self, version):
        """The person's own computer added to the list this one follows.

        Nothing in between may have dropped anyone. Otherwise a thief could
        bury a warning by replacing it.
        """
        mine = self.follows.get(version.subject)
        if mine is None or mine not in version.older():
            return False
        new = {version} | version.older() - mine.older() - {mine}
        return version.signer in self.computers_of(version.subject) and not any(
            v.dropped() for v in new
        )

    def _shorter(self, computer, version):
        """The owner's other computer follows a list with less on it."""
        mine = self.follows.get(version.subject)
        return (
            computer in self.computers_of(self.owner)
            and mine is not None
            and version.members < mine.members
            and version not in mine.older()
            and (version.subject != self.owner or self.name in version.members)
        )

    def _look_again(self):
        while True:
            routine = [v for v in self.versions if self._routine(v)]
            shorter = [v for c, v in self._others() if self._shorter(c, v)]
            if not routine + shorter:
                break
            self._follow(min(routine + shorter, key=lambda v: (len(v.older()), v.signer)))
        for key in sorted(self.waiting):
            if self.accepts(key[0]):
                self.work |= self.waiting.pop(key).work
