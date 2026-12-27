"""Can one shared copy of older history serve a whole team?

Runs forge-reusable-copies.md.
Carol admits Alice and Dave. Alice publishes A1 and A2, Carol keeps A2 and Dave keeps A1.
Then Bob joins, and Alice publishes A3, which he cannot open without A2.

    control         Carol makes a copy and a signed offer for each reader, as in the last experiment
    author          Alice shares a copy once, before her laptop closes
    stale-first     Carol and Dave each share what they have; Bob tries Dave first
    good-first      the same, but Bob tries Carol first
    two-readers     Carol shares once; Bob and Dave both use it
    already-stored  Carol shared before Bob joined, and shares again
    no-head         Carol holds A3 when she shares, and tries a location that leaves out the head
    store-gone      Carol's storage is gone before Bob reads her copy, and Dave has only A1
    other-keeper    the same, but Dave has A2 and shares it
    wrong-history   Dave's storage holds a different history where A2 belongs

Every keeper's computer is out of reach once they have shared, unless the case needs it again.
`share` and `CopyFinder` are the experimental forge code. Nothing in the packages changes.
The lines that begin with "Bob sees" or "Dave sees" are all that a forge tells its owner.
Lines that begin with "??" are what the harness observed and no app can see.

A run fails on a wrong commit, signer or byte, or an error it did not expect.

Run from the repository root with local MinIO installed:

    .venv/bin/python BranchScoped/forge_reusable_copies_experiment.py

That runs all ten, five at a time, each with its own team. Name one to run it alone.
"""
import concurrent.futures
import contextlib
import itertools
import pathlib
import random
import subprocess
import sys
import tempfile

import anyio
from botocore.exceptions import BotoCoreError

from forge_embedding_experiment import check, git, text
from forge_history_recovery_experiment import (
    TOO_OLD, Finder, Refused, TooShort, bobs_work, copy_repo, fresh_chain, offer_copy,
)
from forge_hub_restore_experiment import (
    TEAM, NotAuthorized, add_person, harness, invite, join_up, publish_first_core, start_team, switch_off,
)
from forge_independent_peers_experiment import cap, run_one
from forge_late_join_experiment import CHAIN, LateJoin, forge_predecessor, receipt_for
from cod_sync.protocol import ChainError, NoPublishedHeadError
from cod_sync.repo import RefDivergedError, Repo
from cod_sync.store import (
    ObjectNotFoundError, PeerSmallSeaStore, PublicationNotAuthenticError, PublicationPendingError,
    SmallSeaStore, StoreError,
)
from cod_sync.verify import VerificationError

RUNS = ("control", "author", "stale-first", "good-first", "two-readers", "already-stored", "no-head",
        "store-gone", "other-keeper", "wrong-history")
COLUMNS = ("Bob got", "Copies tried", "Uploaded to share", "Second reader", "Bob read of copies",
           "Bob read from Alice's chain", "People who acted", "Computers used after sharing", "Storage Bob needed", "A4 and receipt")
PHOTO_BYTES = 2_000_000


# -- experimental forge code ----------------------------------------------------


def by_head(writer, chain, head):
    return f"copies/{writer}/{chain}/{head}"


def without_head(writer, chain, _head):
    return f"copies/{writer}/{chain}"


def shares(forge, who, place):
    """Yield (number, whether this device can open it) for each copy stored at a place."""
    async def probe(prefix):
        async with forge.session() as (_session, http):
            store = (PeerSmallSeaStore(forge.token, who, http, path_prefix=prefix) if who
                     else SmallSeaStore(forge.token, http, path_prefix=prefix))
            await store.get_latest_link()

    for number in itertools.count(1):
        try:
            anyio.run(probe, f"{place}/{number}/")
        except ObjectNotFoundError:
            return
        except PublicationPendingError as exc:
            if exc.reason != TOO_OLD:
                raise
            yield number, False
        else:
            yield number, True


def publish_copy(forge, source, ref, prefix, head=None):
    """Publish the history of a ref, or of an ancestor of it, from a scratch repository."""
    with tempfile.TemporaryDirectory() as directory:
        path = pathlib.Path(directory)
        repo = copy_repo(path, source, ref)
        if head:
            git(path, "update-ref", "refs/heads/main", head)
        anyio.run(forge._publish, prefix, repo)


def share(forge, writer, chain, *, place=by_head, head=None):
    """What the "Share a copy" button does. Publish the original history, for anyone on the team now."""
    repo = forge.repo(chain)
    ref = "refs/heads/main" if writer == forge.me else f"refs/peers/{writer}/main"
    head = head or repo.resolve_ref(ref)
    where = place(writer, chain, head)
    prefix = f"{where}/{len(list(shares(forge, None, where))) + 1}"
    publish_copy(forge, repo.git_dir, ref, prefix, head)
    return prefix


class CopyFinder:
    """Gets a teammate's chain, looking in every teammate's storage for a shared copy if it has to."""

    def __init__(self, forge, reader, *, place=by_head, first=None):
        self.forge, self.reader, self.place = forge, reader, place
        self.names = {peer["teammate_id"]: peer["name"] for peer in forge.ask("session_peers")}
        self.order = sorted(self.names, key=lambda who: self.names[who] != first)
        self.missing, self.tried, self.kept = None, [], None

    def say(self, words):
        print(f"  {self.reader} sees: {words}")

    def check_copy(self, candidate, writer, chain, missing):
        """Return the commit worth keeping from a candidate, or raise."""
        head = candidate.resolve_ref("refs/candidate")
        if missing:
            # The ID fixes the whole history, so keep exactly that much.
            if not (candidate.has_commit(missing) and candidate.is_ancestor(missing, head)):
                if self.place is by_head:
                    raise Refused("it is not the history that belongs there")
                raise TooShort("it does not reach the missing work")
            head = missing
        else:
            mine = self.forge.repo(chain).resolve_ref(f"refs/peers/{writer}/main")
            if mine and not (candidate.has_commit(mine) and candidate.is_ancestor(mine, head)):
                raise Refused("it does not build on the work already here")
            if mine == head:
                raise TooShort("it holds nothing new")
        verdicts = self.forge.ask("verify_history", candidate.git_dir, head)["commits"]
        if {(v["result"], v["teammate_id"]) for v in verdicts} != {("authorized", writer)}:
            raise Refused("someone else signed part of it")
        return head

    @contextlib.contextmanager
    def open_copy(self, keeper, prefix, writer, chain, missing):
        """Download and check a copy in a scratch repository, so a bad one leaves nothing behind."""
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory)
            Repo.init(path / ".git")
            candidate = Repo(path / ".git", path)
            anyio.run(self.forge._fetch, keeper, prefix, candidate, "refs/candidate")
            yield path, self.check_copy(candidate, writer, chain, missing)

    def take(self, keeper, writer, chain, missing):
        """Keep the newest copy at this keeper that this device can open. Return what happened."""
        try:
            where = self.place(writer, chain, missing)
            found = list(shares(self.forge, keeper, where))
            readable = [number for number, opens in found if opens]
            if not readable:
                return "shared too early" if found else "none shared"
            with self.open_copy(keeper, f"{where}/{readable[-1]}", writer, chain, missing) as (path, head):
                repo = self.forge.repo(chain)
                git(path, "update-ref", "refs/checked", head)
                git(repo.git_dir, "fetch", "-q", "--no-tags", "--no-write-fetch-head", str(path), "refs/checked")
                repo.advance_ref(f"refs/keepers/{keeper}/{writer}", head)
                self.kept = head
            return "taken"
        except TooShort as exc:
            return f"too short: {exc}"
        except (Refused, NotAuthorized, PublicationNotAuthenticError, VerificationError, ChainError, RefDivergedError) as exc:
            return f"refused: {exc}"
        except (StoreError, BotoCoreError) as exc:
            return f"unreachable: {type(exc).__name__}"

    def fetch(self, writer, chain):
        """Return the verified head and "fetched", or None and why not."""
        try:
            return self.forge.fetch(writer, chain), "fetched"
        except PublicationPendingError as exc:
            if exc.reason != TOO_OLD:
                raise
            self.missing = exc.missing_commit
            return None, "too old"
        except PublicationNotAuthenticError:
            raise
        except (StoreError, BotoCoreError):
            return None, "unreachable"

    def clone(self, writer, chain, told=None):
        """Get the chain from its writer, with a teammate's copy if needed.

        `told` is a commit that a teammate named by hand. Return the writer's
        verified head; None means this forge could not check the writer's own upload.
        """
        name = self.names[writer]
        self.tried, self.kept, self.missing = [], None, None
        self.say(f"Getting {name}'s planting notes...")
        head, outcome = self.fetch(writer, chain)
        if head:
            self.say(f"Done. You have {name}'s latest notes.")
            return head
        self.say(f"This computer can't open some of {name}'s older notes. Looking for a shared copy..."
                 if outcome == "too old" else f"I can't reach {name}'s storage. Looking for a shared copy...")
        wanted = self.missing or told
        print(f"        diagnostics: {outcome}, wants {wanted}")
        if not wanted and self.place is by_head:
            self.say(f"I can't tell which copy to look for until {name}'s storage is back.")
            return None
        for keeper in self.order:
            result = self.take(keeper, writer, chain, wanted)
            self.tried.append((self.names[keeper], result))
            if result == "taken":
                break
        print(f"        diagnostics: copies {self.tried}")
        for who, result in self.tried:
            if result.startswith("refused"):
                self.say(f"{who}'s copy failed a check. I left it out.")
            elif result.startswith("unreachable"):
                self.say(f"I couldn't reach {who}'s storage, so I don't know whether there is a copy there.")
            elif result == "shared too early":
                self.say(f"{who} shared a copy that this computer can't open. {who} can share it again.")
        if not self.kept:
            self.say(f"I found no copy to use. Ask {name}, or anyone who has these notes, to click Share a copy.")
            self.say("Your own notes are as you left them, and you can keep working on them.")
            return None
        keeper = self.tried[-1][0]
        if outcome == "too old":
            self.say(f"Found {keeper}'s copy and checked it. Getting the rest from {name}...")
            head, _ = self.fetch(writer, chain)
            if head:
                self.say(f"Done. You have {name}'s latest notes.")
                return head
        self.say(f"You can open {keeper}'s checked copy of {name}'s notes. {name} may have written more since.")
        return None


# -- the harness -------------------------------------------------------------------


def for_sharing(call):
    return call.key.startswith(("copies/", "copy-", "offers-for-"))


def amount(calls):
    return f"{len(calls)} objects, {sum(c.size or 0 for c in calls):,} bytes"


class Reuse(LateJoin):
    columns = COLUMNS

    def __init__(self, name, traffic, carol, alice, dave, bob):
        super().__init__(name, traffic, carol, alice, bob)
        self.dave, self.actors, self.uploads = dave, [], []

    def alice_publishes(self, name):
        files = {f"{self.alice.teammate_id}/{name}.txt": f"Run {self.id}: note {name}.\n".encode()}
        if name == "A1":  # does not compress, so a full copy has a visible cost
            files[f"{self.alice.teammate_id}/garden.jpg"] = random.Random(self.id).randbytes(PHOTO_BYTES)
        self.heads[name] = self.alice.forge.publish(CHAIN, files), files

    def copies_written(self, mark):
        return [c for c in self.traffic.since(mark, "PutObject") if for_sharing(c)]

    def click_share(self, person, note, **how):
        """One person shares once. Check what it wrote, and that it left their own work alone."""
        repo = person.forge.repo(CHAIN)
        before, mark = repo.list_refs("refs/"), len(self.traffic.calls)
        with self.step(f"{cap(person)} clicks Share a copy, holding {note}"):
            prefix = share(person.forge, self.alice.teammate_id, CHAIN, **how)
        # The Hub also rewrites its small update marker after every publication.
        wrote = [c for c in self.traffic.since(mark, "PutObject") if c.key != "signals.yaml"]
        for call in wrote:
            print(f"        wrote {call.key}, {call.size:,} bytes")
        check(f"{cap(person)} wrote one new copy, to {cap(person)}'s own storage, and nothing else",
              len(wrote) == 3 and {(c.hub, c.storage) for c in wrote} == {(person.name, person.name)}
              and all(c.key.startswith(f"{prefix}/") for c in wrote))
        check(f"{cap(person)}'s own refs did not move", repo.list_refs("refs/") == before)
        self.actors.append(f"{cap(person)} shares")
        self.uploads.append(f"{cap(person)}: {amount(wrote)}")
        return prefix

    def leave(self, root, *people):
        for person in people:
            harness(f"{cap(person)}'s computer goes away; {cap(person)}'s storage stays up")
            switch_off(root, person)

    def click_clone(self, finder, expected, **how):
        """Bob clicks Clone. He must get exactly the expected note's history, or keep what he had."""
        repo = self.bob.forge.repo(CHAIN)
        work, refs, mark = bobs_work(self), repo.list_refs("refs/"), len(self.traffic.calls)
        with self.step("Bob clicks Clone"):
            head = finder.clone(self.alice.teammate_id, CHAIN, **how)
        calls = self.traffic.calls[mark:]
        check("only Bob's computer did anything", {c.hub for c in calls} == {"bob"})
        check("Bob's draft and checkout are untouched", bobs_work(self)[:-1] == work[:-1])
        if expected is None:
            check("nothing was imported and no ref moved", head is None and repo.list_refs("refs/") == refs
                  and not any(repo.has_commit(h) for h, _ in self.heads.values()))
        else:
            check(f"Bob's pin for Alice is {expected}", head == self.pins(self.bob)["alice"] == self.heads[expected][0])
            self.check_history(self.bob, head, int(expected[1]))
            reads = [c for c in calls if c.operation == "GetObject"]
            answered = [c for c in reads if c.size is not None]
            self.row["Bob read from Alice's chain"] = amount([c for c in answered if not for_sharing(c)])
            self.row["Bob read of copies"] = (amount([c for c in answered if for_sharing(c)])
                                              + f"; requests that got nothing: {len(reads) - len(answered)}")
            self.row["Storage Bob needed"] = " and ".join(sorted({c.storage.capitalize() for c in answered}))
            self.row["Bob got"] = expected
        if finder.tried:
            self.row["Copies tried"] = "; ".join(filter(None, (
                self.row.get("Copies tried"), ", ".join(f"{who}: {result}" for who, result in finder.tried))))
        return calls

    def finish(self):
        """Alice comes back with A4, and Bob needs no keeper for it."""
        harness("Alice opens her laptop again")
        self.alice_publishes("A4")
        worked, _ = self.fetch_note("A4", "A4", 4)
        check("Bob fetches A4 from Alice alone", worked)
        receipt_for(self, "A4")
        check("Alice has Bob's signed receipt for A4", self.row["Receipt for A4"] == "yes")
        self.row["A4 and receipt"] = "yes"

    def report(self):
        self.row["Uploaded to share"] = "; ".join(self.uploads)
        self.row["People who acted"] = ", ".join(self.actors)
        print("\n| " + " | ".join((self.name, *(self.row.get(c, "-") for c in COLUMNS))) + " |")


def exchange_everything(people, new):
    """Send keys, let Carol pass on the newcomers' Cores, and check that everyone holds every key."""
    carol = people[0]
    publish_first_core(new)
    carol.watcher_pass()
    for person in new:
        carol.take_core_from(person)
    carol.push_core()
    for person in people[1:]:
        person.take_core_from(carol)
    for _ in range(2):
        for person in people:
            person.watcher_pass()
    check("everyone holds everyone's sender key",
          all(person.sender_key_owners() == {p.name for p in people} for person in people))


def set_up(name, root, monkeypatch, stack, traffic):
    carol, alice, dave = start_team(root, monkeypatch, stack, traffic, names=("carol", "alice", "dave"))
    for person in (alice, dave):
        invite(carol, person)
    join_up(root, traffic)
    exchange_everything(traffic.people, [alice, dave])

    bob = add_person("bob", root, monkeypatch, stack, traffic)
    run = Reuse(name, traffic, carol, alice, dave, bob)
    a = alice.teammate_id
    for number, readers in ((1, [dave]), (2, [carol, dave] if name == "other-keeper" else [carol])):
        run.alice_publishes(f"A{number}")
        for reader in readers:
            run.check_history(reader, reader.forge.fetch(a, CHAIN), number)
    if name == "already-stored":
        prepare_already_stored(run)

    print("\nBob joins")
    invite(carol, bob)
    join_up(root, traffic)
    exchange_everything(traffic.people, [bob])
    monkeypatch.setenv("AWS_MAX_ATTEMPTS", "1")  # a dead server is asked once, to keep the run short
    repo = bob.forge.repo(CHAIN)
    check("Bob has neither A1 nor A2", not any(repo.has_commit(h) for h, _ in run.heads.values()))
    fresh_chain(run)
    bob.forge.commit(repo, CHAIN, {f"{bob.teammate_id}/draft.txt": b"Bob's own plan.\n"})
    (repo.work_tree / bob.teammate_id / "draft.txt").write_bytes(b"Bob's own plan, half rewritten.\n")

    if name == "author":
        run.click_share(alice, "A2")
    run.alice_publishes("A3")
    check("A3 builds directly on A2", forge_predecessor(alice) == run.heads["A2"][0])
    harness("Alice closes her laptop; her storage stays up")
    print("  ??  " + ", ".join(f"{n} is {head[:12]}" for n, (head, _) in run.heads.items()))
    return run


def unnumbered(run):
    return by_head(run.alice.teammate_id, CHAIN, run.heads["A2"][0])


def carol_shares_unnumbered(run):
    """The location as first proposed: repository, writer and head, and nothing else."""
    mark = len(run.traffic.calls)
    publish_copy(run.carol.forge, run.carol.forge.repo(CHAIN).git_dir,
                 f"refs/peers/{run.alice.teammate_id}/main", unnumbered(run))
    return run.copies_written(mark)


def prepare_already_stored(run):
    with run.step("Carol shares A2 before Bob joins, at a location without a number"):
        check("that uploads a copy", len(carol_shares_unnumbered(run)) == 3)
    run.click_share(run.carol, "A2")


# -- the cases ---------------------------------------------------------------------


def first_try(run, finder):
    """Bob tries before anyone has helped. His forge learns which commit it lacks."""
    run.click_clone(finder, None)
    check("his forge learned that it lacks A2", finder.missing == run.heads["A2"][0])


def second_reader(run, prefix, told):
    """Dave uses the copy Bob used, while Alice's storage is down."""
    dave, repo = run.dave, run.dave.forge.repo(CHAIN)
    copies = lambda calls: {c.key for c in calls if c.storage == "carol" and c.size is not None}
    bobs = copies(c for c in run.traffic.calls if c.operation == "GetObject" and c.hub == "bob"
                  and c.key.startswith(f"{prefix}/"))
    harness("Alice's storage cannot be reached (simulated)")
    run.traffic.down.add("alice")
    pin = f"refs/peers/{run.alice.teammate_id}/main"
    finder = CopyFinder(dave.forge, "Dave", place=by_head if told else without_head)
    before = repo.resolve_ref(pin)
    if told:
        with run.step("Dave clicks Update"):
            finder.clone(run.alice.teammate_id, CHAIN)
        check("his forge has no commit to look for, so it asked no keeper", finder.kept is None and not finder.tried)
        harness("Carol tells Dave, by hand, which copy to look for")
        run.actors.append("Carol tells Dave the ID")
    mark = len(run.traffic.calls)
    with run.step("Dave clicks Update" + (" and pastes the ID" if told else "")):
        finder.clone(run.alice.teammate_id, CHAIN, told=told)
    calls = run.traffic.calls[mark:]
    expected = 2 if told else 3
    check(f"Dave has A{expected} from Carol's copy", finder.kept == run.heads[f"A{expected}"][0])
    run.check_history(dave, finder.kept, expected)
    check("Dave's pin for Alice did not move on Carol's word", repo.resolve_ref(pin) == before == run.heads["A1"][0])
    # The latest link and the bundle. No one needs the archived link of a copy with only one.
    check("Bob and Dave read the same two stored objects", bobs == copies(calls) and len(bobs) == 2)
    check("Dave cost no upload", not [c for c in calls if c.operation == "PutObject"])
    run.row["Second reader"] = (f"Dave got A{expected}, no upload, read "
                                f"{amount([c for c in calls if c.operation == 'GetObject' and c.size is not None])}")
    run.traffic.down.clear()
    harness("Alice's storage is back")
    with run.step("Dave clicks Update again"):
        check("Dave gets A3 from Alice", finder.clone(run.alice.teammate_id, CHAIN) == run.heads["A3"][0])


def control(run, root):
    finder = Finder(run.bob.forge)
    for reader in (run.bob, run.dave):
        mark = len(run.traffic.calls)
        with run.step(f"Carol's forge publishes a copy and an offer for {cap(reader)}"):
            offer_copy(run.carol.forge, run.alice.teammate_id, CHAIN, reader.teammate_id)
        wrote = run.copies_written(mark)
        if reader is run.bob:
            run.actors.append("Carol offers to Bob")
            run.uploads.append(f"Carol: {amount(wrote)}")
        else:
            run.row["Second reader"] = f"Carol uploads again: {amount(wrote)}"
    run.leave(root, run.carol, run.dave)
    run.click_clone(finder, "A3")
    check("his forge learned that it lacks A2", finder.missing == run.heads["A2"][0])


def author(run, root):
    run.leave(root, run.carol, run.dave)
    run.click_clone(CopyFinder(run.bob.forge, "Bob"), "A3")


def keepers(run, root, first):
    finder = CopyFinder(run.bob.forge, "Bob", first=first)
    first_try(run, finder)
    run.click_share(run.dave, "A1")
    run.click_share(run.carol, "A2")
    run.leave(root, run.carol, run.dave)
    run.click_clone(finder, "A3")
    dave_tried = ("Dave", "none shared") in finder.tried
    check("Bob got past a teammate who did not have it" if first == "Dave" else "Bob stopped at the first good copy",
          dave_tried == (first == "Dave"))


def two_readers(run, root):
    finder = CopyFinder(run.bob.forge, "Bob")
    first_try(run, finder)
    prefix = run.click_share(run.carol, "A2")
    run.leave(root, run.carol)
    run.click_clone(finder, "A3")
    second_reader(run, prefix, run.heads["A2"][0])


def already_stored(run, root):
    a, a2 = run.alice.teammate_id, run.heads["A2"][0]
    with run.step("Carol shares A2 again at the location without a number"):
        check("Cod Sync finds it there and uploads nothing", not carol_shares_unnumbered(run))
    finder = CopyFinder(run.bob.forge, "Bob")
    with run.step("Bob's forge tries that copy"):
        try:
            with finder.open_copy(run.carol.teammate_id, unnumbered(run), a, CHAIN, a2):
                pass
            refused = None
        except PublicationPendingError as exc:
            refused = exc.reason
        check("Bob cannot open it, before or after she shared again", refused == TOO_OLD)

    def dave_opens(prefix):
        with CopyFinder(run.dave.forge, "Dave").open_copy(run.carol.teammate_id, prefix, a, CHAIN, a2) as (_, head):
            return head == a2

    with run.step("Dave, who was already on the team, tries the same copy"):
        check("Dave can open it", dave_opens(unnumbered(run)))
    first_try(run, finder)
    check("his forge saw a copy it could not open", ("Carol", "shared too early") in finder.tried)
    prefix = run.click_share(run.carol, "A2")
    check("this one has the next number", prefix.endswith("/2"))
    run.leave(root, run.carol)
    run.click_clone(finder, "A3")
    mark = len(run.traffic.calls)
    with run.step("Dave tries the new copy too"):
        check("the new copy serves Dave as well", dave_opens(prefix))
    run.row["Second reader"] = f"Dave can open both copies, no upload, read {amount(run.traffic.since(mark, 'GetObject'))}"


def no_head(run, root):
    a = run.alice.teammate_id
    run.check_history(run.carol, run.carol.forge.fetch(a, CHAIN), 3)
    finder = CopyFinder(run.bob.forge, "Bob")
    first_try(run, finder)
    run.click_share(run.carol, "A3")
    run.click_clone(finder, None)
    check("Bob looked for A2 and missed a copy that contains it", ("Carol", "none shared") in finder.tried)
    prefix = run.click_share(run.carol, "A3", place=without_head)
    run.leave(root, run.carol)
    finder = CopyFinder(run.bob.forge, "Bob", place=without_head)
    run.click_clone(finder, "A3")
    check("Bob kept only the history whose ID he had", finder.kept == run.heads["A2"][0])
    second_reader(run, prefix, None)


def store_gone(run, root, *, other_keeper):
    finder = CopyFinder(run.bob.forge, "Bob", first="Carol")
    run.click_share(run.carol, "A2")
    run.click_share(run.dave, "A2" if other_keeper else "A1")
    run.leave(root, run.carol)
    harness("Carol's storage server stops for good")
    run.carol.storage.close()
    if not other_keeper:
        run.click_clone(finder, None)
        check("Bob's forge could not reach Carol's storage, and found nothing in Dave's",
              [r.split(":")[0] for _, r in finder.tried if _ in ("Carol", "Dave")] == ["unreachable", "none shared"])
        harness("Bob asks Dave for help, and pastes the ID from his diagnostics")
        run.actors.append("Bob asks Dave")
        a = run.alice.teammate_id
        with run.step("Dave clicks Update; Alice's laptop is still closed"):
            run.check_history(run.dave, run.dave.forge.fetch(a, CHAIN), 3)
        run.click_share(run.dave, "A3, up to A2", head=finder.missing)
    run.leave(root, run.dave)
    run.click_clone(finder, "A3")


def wrong_history(run, root):
    """Dave's storage claims to hold A2. It holds A1 and a commit of Dave's with A2's files."""
    a, dave, repo = run.alice.teammate_id, run.dave, run.dave.forge.repo(CHAIN)
    a2, files = run.heads["A2"]
    with run.step("Dave's storage gets a different history at the place for A2"), tempfile.TemporaryDirectory() as directory:
        path = pathlib.Path(directory)
        copy_repo(path, repo.git_dir, f"refs/peers/{a}/main")
        fake = Repo(path / ".git", path, env=dave.forge.signing_env)
        fake.checkout_branch("main", "refs/kept")
        dave.forge.commit(fake, CHAIN, files)
        check("it has the same files as A2 under another commit ID", fake.head() != a2 and all(
            git(path, "cat-file", "blob", f"HEAD:{name}") == data for name, data in files.items()))
        invented = fake.head()
        anyio.run(dave.forge._publish, f"{by_head(a, CHAIN, a2)}/1", fake)
    finder = CopyFinder(run.bob.forge, "Bob", first="Dave")
    first_try(run, finder)
    check("Bob refused Dave's copy", dict(finder.tried)["Dave"].startswith("refused"))
    run.click_share(run.carol, "A2")
    run.leave(root, run.carol, dave)
    run.click_clone(finder, "A3")
    check("Bob refused Dave's copy again and kept nothing from it",
          dict(finder.tried)["Dave"].startswith("refused") and not run.bob.forge.repo(CHAIN).has_commit(invented))


CASES = {
    "control": control,
    "author": author,
    "stale-first": lambda run, root: keepers(run, root, "Dave"),
    "good-first": lambda run, root: keepers(run, root, "Carol"),
    "two-readers": two_readers,
    "already-stored": already_stored,
    "no-head": no_head,
    "store-gone": lambda run, root: store_gone(run, root, other_keeper=False),
    "other-keeper": lambda run, root: store_gone(run, root, other_keeper=True),
    "wrong-history": wrong_history,
}


def one_team(name, root, monkeypatch, stack, traffic):
    run = set_up(name, root, monkeypatch, stack, traffic)
    mark = len(traffic.calls)
    CASES[name](run, root)
    after = traffic.calls[mark:]
    check("Alice's computer did nothing while it was closed", "alice" not in {c.hub for c in after})
    others = {c.hub for c in after} - {"bob"}
    run.row["Computers used after sharing"] = "Bob's only"  # click_clone checks this on every try
    print(f"  ??  computers other than Bob's that did anything after A3: {', '.join(sorted(others)) or 'none'}")
    run.finish()
    run.report()


def main():
    if len(sys.argv) > 1:
        return run_one(sys.argv[1], one_team, "forge-reuse")

    def run_case(name):
        return subprocess.run([sys.executable, "-W", "ignore", __file__, name], text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    rows, failed = [], []
    # Each case runs four Hubs and four storage servers, so do not start them all at once.
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        for name, done in zip(RUNS, pool.map(run_case, RUNS)):
            print(f"\n======== {name} ========\n{done.stdout}")
            rows += [line for line in done.stdout.splitlines() if line.startswith(f"| {name} |")]
            if done.returncode:
                failed.append(name)
    print(f"| Case | {' | '.join(COLUMNS)} |\n|{' --- |' * (len(COLUMNS) + 1)}")
    print("\n".join(rows))
    if failed:
        raise SystemExit(f"Failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
