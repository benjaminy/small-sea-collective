"""The Hedgerow as cards: post in one team, and carry a post into another by hand.

This app talks only to its own Hub, through one session for each team. Each
person keeps one Git repository in each team, holding what they wrote or
carried there. The Hub signs its commits and says who signed a teammate's.

A card holds the words of everyone so far. Everyone in a team knows who brought
a card there, from the signature. An earlier person is named only if they took
credit, always together with the team where they said it. The reader has only
the word of whoever brought the card for all of that.

This computer also remembers which arrival each carried card came from. That
stays outside every repository, so no reader gets it.
"""

import json
import pathlib
import re
import secrets
import tempfile
from dataclasses import asdict, dataclass, field, replace

from cod_sync.async_repo import Repo
from cod_sync.protocol import CodSync, NoPublishedHeadError
from cod_sync.store import PeerSmallSeaStore, SmallSeaStore
from small_sea_client.client import SmallSeaSession
from small_sea_client.signing import HubSigner

ID = re.compile(r"[0-9a-f]{32}")
FETCHED = "refs/fetched/main"
LONGEST = 10_000  # characters in one person's words


@dataclass(frozen=True)
class Said:
    """What one person said on the way here. Either both the person and their team are named, or neither."""
    words: str
    stance: str | None = None  # why a carrier carried it
    person: str | None = None
    team: str | None = None


@dataclass(frozen=True)
class Card:
    post: str  # random, and stays with the post so that two arrivals can be recognized as the same one
    id: str  # random, and new each time somebody writes or carries
    said: list[Said]  # the post, then each carrier's note. The last is by whoever signed this
    credit: bool = False  # whether the signer wants to be named beyond this team

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=1)

    @classmethod
    def from_json(cls, text: str) -> "Card":
        """Raises ValueError unless it is a card in every detail."""
        try:
            raw = json.loads(text)
            card = cls(**{**raw, "said": [Said(**said) for said in raw["said"]]})
        except (TypeError, KeyError) as exn:
            raise ValueError("not a card") from exn
        ok = (all(isinstance(i, str) and ID.fullmatch(i) for i in (card.post, card.id))
              and isinstance(card.credit, bool) and card.said)
        for said in card.said:
            labels = [t for t in (said.stance, said.person, said.team) if t is not None]
            ok = (ok and all(isinstance(t, str) and len(t) <= LONGEST for t in [said.words, *labels])
                  and all(t.isprintable() for t in labels)  # a line break could forge a line of the card
                  and (said.person is None) == (said.team is None))
        if not ok or card.said[-1].person is not None:  # the signature says who that is
            raise ValueError("not a card")
        return card


@dataclass(frozen=True)
class Source:
    """Exactly where this computer read an arrival, in its own copy of a teammate's repository."""
    team_id: str
    teammate_id: str
    commit: str
    path: str


@dataclass(frozen=True)
class Arrival:
    """A card in a team, and which teammate brought it, by this Hub's word."""
    card: Card
    by: str
    team: str
    source: Source | None = None


@dataclass
class Feed:
    posts: dict[str, list[Arrival]] = field(default_factory=dict)  # arrivals by post, for reading together
    refused: list[str] = field(default_factory=list)  # what we couldn't accept, and from whom


def write(words: str, credit: bool = False) -> Card:
    return Card(secrets.token_hex(16), secrets.token_hex(16), [Said(words)], credit)


def carry(arrival: Arrival, note: str, stance: str, credit: bool = False) -> Card:
    """The card to take into another team, for the carrier to look at first.

    It is made from this arrival alone. Another arrival of the same post may
    name somebody whom this one leaves out.
    """
    *earlier, last = arrival.card.said
    if arrival.card.credit:
        last = replace(last, person=arrival.by, team=arrival.team)
    return Card(arrival.card.post, secrets.token_hex(16), [*earlier, last, Said(note, stance)], credit)


def without_name(card: Card, step: int) -> Card:
    """Leave out more than we were asked to: who said this, and where."""
    return replace(card, said=[replace(s, person=None, team=None) if i == step else s
                               for i, s in enumerate(card.said)])


def without_note(card: Card, step: int) -> Card:
    """Leave out an earlier carrier altogether. The post itself, and our own note, stay."""
    if not 0 < step < len(card.said) - 1:
        raise ValueError("Only an earlier carrier's note can be left out")
    return replace(card, said=[s for i, s in enumerate(card.said) if i != step])


def remember(home: pathlib.Path, card: Card, arrival: Arrival):
    """Note on this computer alone which arrival a carried card came from."""
    folder = home / "reminders"
    folder.mkdir(parents=True, exist_ok=True)
    note = {"by": arrival.by, "team": arrival.team, "source": asdict(arrival.source)}
    (folder / f"{card.id}.json").write_text(json.dumps(note, indent=1))


async def recall(home: pathlib.Path, card: Card) -> Arrival | None:
    """The arrival that this carried card came from, or None if this computer has no reminder.

    It needs no Hub, and works after the teammate has left. The names are the
    ones we knew them by then. Without a reminder it doesn't guess: arrivals
    that differ can lead to the same outgoing words.
    """
    try:
        note = json.loads((home / "reminders" / f"{card.id}.json").read_text())
    except FileNotFoundError:
        return None
    source = Source(**note["source"])
    repo = Repo(home / source.team_id / source.teammate_id / ".git")
    return Arrival(await _card_at(repo, source.commit, source.path), note["by"], note["team"], source)


async def _card_at(repo, commit, path) -> Card:
    with tempfile.NamedTemporaryFile() as copy:
        await repo.blob_at(commit, path, copy.name)
        return Card.from_json(pathlib.Path(copy.name).read_text())


def show(card: Card, by: str, teammates=()) -> str:
    """The card as a reader sees it. `teammates` are the names in the reader's team."""
    lines = []
    for said in card.said[:-1]:
        who = f"{said.person} · {said.team}" if said.person else "Someone, in another team"
        lines += _said(who, said)
        if said.person in teammates:
            lines.append(f"  (Perhaps not the {said.person} in this team. We can't tell.)")
    lines += _said(by, card.said[-1])
    if len(card.said) > 1:
        lines.append(f"  {by} brought this here. The rest is {by}'s word. To find out more, ask {by}.")
    return "\n".join(lines)


def _said(who, said):
    return [who + (f" · {said.stance}" if said.stance else ""), *(f"  | {line}" for line in said.words.splitlines())]


class Team:
    """This app in one team, through one Hub session."""

    def __init__(self, session: SmallSeaSession, hub_url: str, home: pathlib.Path):
        self.session, self.hub_url, self.home = session, hub_url, home

    async def open(self) -> "Team":
        self.info = await self.session.session_info()
        self.name = self.info["team_name"]
        self.signer = await HubSigner.open(self.session, self.hub_url, f"{self.info['app_name']}/card")
        # Git would otherwise put this computer's idea of my name and address in every commit.
        for who in ("AUTHOR", "COMMITTER"):
            self.signer.env.update({f"GIT_{who}_NAME": "The Hedgerow", f"GIT_{who}_EMAIL": ""})
        self.mine = await self._repo("mine", self.signer.env)
        return self

    async def _repo(self, whose, env=None):
        folder = self.home / self.info["team_id"] / whose
        if not folder.exists():
            folder.mkdir(parents=True)
            await Repo.init(folder / ".git", env=env)
        return Repo(folder / ".git", folder, env=env)

    async def publish(self, card: Card, carried: Arrival | None = None):
        """Sign a card and put it where this team can get it. `carried` is the arrival it was made from."""
        if carried:  # first, because a crash after publishing would lose the link for good
            remember(self.home, card, carried)
        (self.mine.work_tree / f"{card.id}.json").write_text(card.to_json())
        await self.mine.stage()
        await self.mine.commit(await self.signer.message("Card"))
        await self.upload()

    async def upload(self):
        await self.session.ensure_cloud_ready()
        store = SmallSeaStore(self.session.token, self.session._http)
        await CodSync(self.mine, store, verifier=self.signer).publish()

    async def teammates(self) -> dict[str, str]:
        """Names, by teammate ID, without my own."""
        return {p["teammate_id"]: p["label"] for p in await self.session.session_peers()}

    async def read(self) -> Feed:
        """Fetch what every teammate has written or carried here."""
        feed, seen = Feed(), set()
        for teammate_id, name in (await self.teammates()).items():
            repo = await self._repo(teammate_id)
            store = PeerSmallSeaStore(self.session.token, teammate_id, self.session._http)
            try:
                # The ref never moves back, so an old copy can't make cards disappear.
                head = (await CodSync(repo, store, verifier=self.signer).fetch(FETCHED)).pinned_head
            except NoPublishedHeadError:
                continue
            except Exception as exn:
                feed.refused.append(f"{name}: {exn}")
                continue
            # The verifier accepts any teammate's signature, but these must all be this one's.
            history = (await self.session.verify_history(repo.git_dir, head))["commits"]
            if {commit["teammate_id"] for commit in history} != {teammate_id}:
                feed.refused.append(f"{name}: somebody else signed part of this")
                continue
            for entry in await repo.tree_entries(head):
                path = entry.path.decode()
                try:
                    card = await _card_at(repo, head, path)
                except ValueError:
                    feed.refused.append(f"{name}: something that isn't a card")
                    continue
                if (teammate_id, card.id) not in seen:
                    seen.add((teammate_id, card.id))
                    feed.posts.setdefault(card.post, []).append(
                        Arrival(card, name, self.name, Source(self.info["team_id"], teammate_id, head, path)))
        return feed


def same_person(source: Team, destination: Team) -> bool:
    """Whether both sessions are one person's. Otherwise one person would read and another would publish."""
    return source.info["participant_hex"] == destination.info["participant_hex"]


def versions(arrivals: list[Arrival]) -> list[str]:
    """The different wordings of one post. Nothing proves that copies with the same ID match."""
    return list(dict.fromkeys(a.card.said[0].words for a in arrivals))
