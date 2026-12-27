"""Can one shared copy of a teammate's Core serve the whole team?

Repeats "Location without the head" from forge-reusable-copies-results.md with the Managers' Core.
Alice publishes C1, which Carol and Dave fetch, and then C2, which nobody fetches.
Bob joins, and Alice publishes C3 on top of C2. C2 and C3 each add one signed record.

    copy    Carol fetches C3 and shares it once; Bob and Dave both use her copy
    wrong   Carol's storage first holds two wrong histories at that location
    reversed   Carol shares C3 first, then the two wrong histories in reverse order
    relay   nobody shares a copy; Carol takes C3 into her own Core and publishes that, as usual

A copy goes to copies/{writer}/{number} in the keeper's Core storage.
`ManagerCore`, `CoreFinder` and `share_core` are the experimental Manager code. Nothing in the packages changes.
Lines that begin with "??" are what the harness observed.

Run from the repository root with local MinIO installed:

    .venv/bin/python BranchScoped/forge_core_copies_experiment.py

That runs all four side by side, each with its own team. Name one to run it alone.
"""
import contextlib
import pathlib
import tempfile

import anyio
from botocore.exceptions import BotoCoreError

from forge_embedding_experiment import check, text
from forge_history_recovery_experiment import TOO_OLD, Refused, TooShort, copy_repo, core_session, signed_events
from forge_hub_restore_experiment import TEAM, add_person, harness, invite, join_up, start_team, switch_off
from forge_independent_peers_experiment import cap, main
from forge_late_join_experiment import LateJoin, core_predecessor
from forge_reusable_copies_experiment import CopyFinder, amount, exchange_everything, publish_copy, shares
from cod_sync.async_repo import Repo as AsyncRepo
from cod_sync.protocol import CodSync
from cod_sync.repo import Repo
from cod_sync.store import PeerSmallSeaStore, SmallSeaStore
from small_sea_manager import berth_authority
from small_sea_manager import provisioning as p
from small_sea_manager.git_verification import _fingerprint, core_history_verifier
from small_sea_manager.manager import CoreFetchRemoteError, CorePublicationPendingError

RUNS = ("copy", "wrong", "reversed", "relay")
COLUMNS = ("Uploaded to share", "Bob read of copies", "Dave read of copies", "Copies tried",
           "Bob has Alice's records", "Dave has Alice's records", "Bob can read Alice's next Core directly")


# -- experimental Manager code ----------------------------------------------------


def place_for(writer, _chain=None, _missing=None):
    return f"copies/{writer}"


class ManagerCore:
    """What the forge's copy code needs, answered by a Manager for its Core berth."""

    def __init__(self, person):
        self.manager, self.me, self.token = person.manager, person.teammate_id, None

    @contextlib.asynccontextmanager
    async def session(self):
        async with core_session(self.manager) as (self.token, http):
            yield None, http

    def repo(self, _chain=None):
        return self.manager._team_repo(TEAM)

    def verifier(self):
        return core_history_verifier(self.manager.root_dir, self.manager.participant_hex, TEAM)

    async def _publish(self, prefix, repo):
        async with self.session() as (_session, http):
            store = SmallSeaStore(self.token, http, path_prefix=f"{prefix}/")
            await CodSync(repo, store, verifier=self.verifier()).publish()

    async def _fetch(self, who, prefix, repo, pin):
        async with self.session() as (_session, http):
            store = PeerSmallSeaStore(self.token, who, http, path_prefix=f"{prefix}/")
            await CodSync(AsyncRepo(repo.git_dir, repo.work_tree), store, verifier=self.verifier()).fetch(pin_to_ref=pin)

    def parked(self, writer):
        """The single maximal Core fetched from the writer's own storage."""
        found = [h for h in self.manager.list_core_source_heads(TEAM) if h.teammate_id == writer and h.is_maximal]
        if len({h.head_sha for h in found}) > 1:
            raise RuntimeError(f"Divergent Core histories for {writer}. Choose a history before continuing.")
        return found[0] if found else None

    def signers(self, repo, head):
        """Return {commit: teammate ID}, from the certificates this device has accepted."""
        root, me = self.manager.root_dir, self.manager.participant_hex
        team_id, _ = p._team_row(root, me, TEAM)
        engine = p._sqlite_engine(p._team_sync_dir(root, me, TEAM) / "core.db")
        try:
            with engine.begin() as conn:
                view = berth_authority.build_view(
                    team_id=team_id, anchor_public_key=p._adopted_anchor_or_pause(root, me, team_id),
                    certs=p._load_team_certificates(conn, team_id), mode_changes=[], delegations=[], berth_ids=[])
        finally:
            engine.dispose()
        owners = {_fingerprint(key): who.hex() for who, keys in view.trusted_keys.items() for key in keys}
        verified = anyio.run(self.verifier().verify_history, AsyncRepo(repo.git_dir, repo.work_tree), head)
        return {commit: owners[fingerprint] for commit, fingerprint in verified.items()}


def share_core(core, writer):
    """Publish the writer's Core that this Manager has parked, for anyone on the team now."""
    place = place_for(writer)
    prefix = f"{place}/{len(list(shares(core, None, place))) + 1}"
    publish_copy(core, core.repo().git_dir, core.parked(writer).ref_name, prefix)
    return prefix


class CoreFinder(CopyFinder):
    """Gets a teammate's Core, looking in every teammate's storage for a shared copy if it has to.

    The inherited `take` keeps a checked copy at refs/keepers/{keeper}/{writer},
    which `integrate_core_sources` does not read.
    """

    def __init__(self, person):
        self.forge, self.place = ManagerCore(person), place_for
        self.names = {t["id"]: t["display_name"] or t["id"][:8] for t in person.manager.list_teammates(TEAM)}
        self.missing, self.tried, self.kept = None, [], None

    def check_copy(self, candidate, writer, chain, missing):
        head = candidate.resolve_ref("refs/candidate")
        if missing:
            # The ID fixes the whole history, so keep exactly that much.
            if not (candidate.has_commit(missing) and candidate.is_ancestor(missing, head)):
                raise TooShort("it does not reach the missing work")
            return missing
        # Core's early commits can be the founder's, so only the part after our own copy must be the writer's.
        mine = self.forge.parked(writer)
        if not mine:
            raise Refused("there is nothing here to compare it with")
        if not (candidate.has_commit(mine.head_sha) and candidate.is_ancestor(mine.head_sha, head)):
            raise Refused("it does not build on the Core already here")
        new = text(candidate.git_dir, "rev-list", f"{mine.head_sha}..{head}").split()
        if not new:
            raise TooShort("it holds nothing new")
        signers = self.forge.signers(candidate, head)
        if {signers[commit] for commit in new} != {writer}:
            raise Refused("someone else signed the new part")
        return head

    def fetch(self, writer, chain=None):
        try:
            result = anyio.run(self.forge.manager.fetch_teammate_core, TEAM, writer)
            if result.disposition == "divergent":
                raise RuntimeError(f"Divergent Core from {writer} parked at {result.observation_ref_name}")
            return result.observed_head_sha, "fetched"
        except CorePublicationPendingError as exc:
            if exc.reason != TOO_OLD:
                raise
            self.missing = exc.missing_commit
            return None, "too old"
        except (CoreFetchRemoteError, BotoCoreError):
            return None, "unreachable"

    def look(self, writer):
        """Try to read the writer's Core directly, then look for a copy. Return why direct reading failed."""
        self.tried, self.kept, self.missing = [], None, None
        head, outcome = self.fetch(writer)
        assert head is None, "this Manager could read the Core directly"
        for keeper, name in self.names.items():
            if keeper not in (self.forge.me, writer):
                result = self.take(keeper, writer, None, self.missing)
                self.tried.append((name, result))
                if result == "taken":
                    break
        print(f"        diagnostics: {outcome}, wants {self.missing}; copies {self.tried}")
        return outcome


# -- the harness -------------------------------------------------------------------


class CoreCopies(LateJoin):
    columns = COLUMNS

    def __init__(self, name, traffic, carol, alice, dave, bob):
        super().__init__(name, traffic, carol, alice, bob)
        self.dave, self.cores, self.records, self.all_tried = dave, {}, {}, []

    def exchange_keys_with_bob(self):
        exchange_everything(self.traffic.people, [self.bob])

    def alice_signs(self, name):
        with self.step(f"Alice's Manager signs a record and publishes {name}"):
            self.sign_mode_record(self.alice)
        self.cores[name] = self.alice.manager._last_published_head(TEAM)
        self.records[name] = self.signed["alice"]

    def has(self, person, name):
        return self.records[name] in self.mode_records(person)

    def state(self, person):
        """What a copy alone must not change."""
        repo = person.manager._team_repo(TEAM)
        team_id, _ = p._team_row(person.root, person.hex, TEAM)
        refs = {ref: sha for ref, sha in repo.list_refs("refs/").items() if not ref.startswith("refs/keepers/")}
        return (repo.head(), refs, repo.status(), person.manager._last_published_head(TEAM),
                p.get_authority_anchor(person.root, person.hex, team_id), signed_events(person, repo.head()),
                person.manager.list_teammates(TEAM), self.mode_records(person), person.manager.list_core_source_heads(TEAM))

    def looks(self, person, finder, why, kept, outcomes):
        """One Manager looks for a copy. Check what it kept, and that nothing else changed."""
        before, mark = self.state(person), len(self.traffic.calls)
        with self.step(f"{cap(person)}'s Manager looks for Alice's Core"):
            outcome = finder.look(self.alice.teammate_id)
        calls = self.traffic.calls[mark:]
        check(f"it could not read Alice's storage because: {why}", outcome == why)
        self.all_tried += [f"{cap(person)}: {who} {result}" for who, result in finder.tried]
        check(f"it kept {kept or 'nothing'}", finder.kept == (self.cores[kept] if kept else None)
              and all(any(who == name and result.startswith(start) for name, result in finder.tried)
                      for who, start in outcomes.items()))
        check("its main, parked refs, anchor, events, teammates and roles did not change", self.state(person) == before)
        check(f"only {cap(person)}'s computer did anything, and it uploaded nothing",
              {(c.hub, c.operation) for c in calls} == {(person.name, "GetObject")})
        copies = [c for c in calls if c.key.startswith("copies/") and c.size is not None]
        self.row[f"{cap(person)} read of copies"] = amount(copies)
        return copies

    def reads_directly(self, person, name):
        with self.step(f"{cap(person)}'s Manager reads {name} from Alice"):
            head, _ = CoreFinder(person).fetch(self.alice.teammate_id)
            check(f"it has exactly {name}", head == self.cores[name])
            print(f"  ??  integration: {self.integrate(person)}")
        check(f"{cap(person)} has the record from {name}", self.has(person, name))

    def carol_shares(self, number):
        before, mark = self.state(self.carol), len(self.traffic.calls)
        with self.step("Carol shares Alice's Core"):
            prefix = share_core(ManagerCore(self.carol), self.alice.teammate_id)
        wrote = [c for c in self.traffic.since(mark, "PutObject") if c.key != "signals.yaml"]
        for call in wrote:
            print(f"        wrote {call.key}, {call.size:,} bytes")
        check(f"she wrote one copy, numbered {number}, to her own storage, and nothing else",
              prefix.endswith(f"/{number}") and len(wrote) == 3
              and all(c.key.startswith(f"{prefix}/") and (c.hub, c.storage) == ("carol", "carol") for c in wrote))
        check("her main, parked refs and publication marker did not change", self.state(self.carol) == before)
        self.row["Uploaded to share"] = amount(wrote)

    def carol_leaves(self, root):
        harness("Carol's computer goes away; her storage stays up")
        switch_off(root, self.carol)

    def report(self):
        self.row["Copies tried"] = "; ".join(self.all_tried) or "none"
        print("\n| " + " | ".join((self.name, "Bob and Dave read Alice", *(self.row.get(c, "-") for c in COLUMNS))) + " |")


def before_c3(name, root, monkeypatch, stack, traffic, kind=CoreCopies, automatic=False):
    """Admit everyone, up to where Alice is about to sign C3."""
    carol, alice, dave = start_team(root, monkeypatch, stack, traffic, names=("carol", "alice", "dave"), automatic=automatic)
    for person in (alice, dave):
        invite(carol, person)
    join_up(root, traffic)
    exchange_everything(traffic.people, [alice, dave])
    bob = add_person("bob", root, monkeypatch, stack, traffic)
    run = kind(name, traffic, carol, alice, dave, bob)
    run.alice_signs("C1")
    for person in (carol, dave):
        run.reads_directly(person, "C1")
    run.alice_signs("C2")

    print("\nBob joins")
    invite(carol, bob)
    join_up(root, traffic)
    run.exchange_keys_with_bob()
    monkeypatch.setenv("AWS_MAX_ATTEMPTS", "1")
    check("Bob has neither C1 nor C2", not any(bob.manager._team_repo(TEAM).has_commit(run.cores[n]) for n in ("C1", "C2")))
    return run


def set_up(name, root, monkeypatch, stack, traffic):
    run = before_c3(name, root, monkeypatch, stack, traffic)
    alice = run.alice
    run.alice_signs("C3")
    check("C3 builds directly on C2", core_predecessor(alice) == run.cores["C2"])
    signers = ManagerCore(alice).signers(alice.manager._team_repo(TEAM), run.cores["C3"])
    print("  ??  signers of the commits in C3: " + ", ".join(
        f"{cap(person)} {list(signers.values()).count(person.teammate_id)}" for person in traffic.people))
    print("  ??  " + ", ".join(f"{n} is {head[:12]}" for n, head in run.cores.items()))
    return run


# -- the cases ---------------------------------------------------------------------


def both_use_carols_copy(run, root, number):
    carol, alice, dave, bob = run.carol, run.alice, run.dave, run.bob
    with run.step("Carol's Manager fetches C3"):
        CoreFinder(carol).fetch(alice.teammate_id)
    run.carol_shares(number)
    run.carol_leaves(root)

    finder = CoreFinder(bob)
    bobs = run.looks(bob, finder, "too old", "C2", {"Carol": "taken"})
    run.reads_directly(bob, "C3")
    check("Bob has the record from C2 too", run.has(bob, "C2"))

    harness("Alice's storage cannot be reached (simulated)")
    run.traffic.down.add("alice")
    finder = CoreFinder(dave)
    daves = run.looks(dave, finder, "unreachable", "C3", {"Carol": "taken"})
    copy = {c.key for c in bobs if c.key.split("/")[2] == str(number)}
    check("Bob and Dave read the same two stored objects", len(copy) == 2
          and copy == {c.key for c in daves if c.key.split("/")[2] == str(number)})
    check("Dave does not have C2's or C3's record yet", not run.has(dave, "C2") and not run.has(dave, "C3"))
    with run.step("Dave's Manager integrates the copy, with Alice's storage still down"):
        result = p.integrate_core_events(dave.root, dave.hex, TEAM, finder.kept)
        print(f"  ??  {result}")
    check("Dave has both records, without Alice's storage", run.has(dave, "C2") and run.has(dave, "C3"))
    check("Dave's record of what Alice published is still C1",
          ManagerCore(dave).parked(alice.teammate_id).head_sha == run.cores["C1"])
    run.traffic.down.clear()
    harness("Alice's storage is back")

    run.alice_signs("C4")
    for person in (bob, dave):
        run.reads_directly(person, "C4")
        run.row[f"{cap(person)} has Alice's records"] = "yes"
    run.row["Bob can read Alice's next Core directly"] = "yes"


def copy_case(run, root):
    run.looks(run.bob, CoreFinder(run.bob), "too old", None, {"Carol": "none shared"})
    both_use_carols_copy(run, root, 1)


def wrong_case(run, root):
    """Carol's storage holds histories that every signature check on Core accepts, but that are not Alice's."""
    carol, a = run.carol, run.alice.teammate_id
    core = ManagerCore(carol)

    def bob_and_dave_look(daves):
        run.looks(run.bob, CoreFinder(run.bob), "too old", None, {"Carol": "too short"})
        run.traffic.down.add("alice")
        run.looks(run.dave, CoreFinder(run.dave), "unreachable", None, {"Carol": daves})
        run.traffic.down.clear()

    def carols_own(number):
        with run.step("Carol's storage gets her own Core at the place for Alice's"):
            publish_copy(core, core.repo().git_dir, "refs/heads/main", f"{place_for(a)}/{number}")
        bob_and_dave_look("refused: it does not build on")

    c1 = core.parked(a).head_sha
    if run.name == "reversed":
        with run.step("Carol shares the good copy first"):
            check("Carol fetched C3", CoreFinder(carol).fetch(a) == (run.cores["C3"], "fetched"))
        run.carol_shares(1)
    else:
        carols_own(1)

    with run.step("Carol's storage gets C1 with a commit of Carol's on top"), tempfile.TemporaryDirectory() as directory:
        path = pathlib.Path(directory)
        copy_repo(path, core.repo().git_dir, c1)
        fake = Repo(path / ".git", path, env=carol.manager._signing_team_repo(TEAM).env)
        fake.checkout_branch("main", "refs/kept")
        (path / "note.txt").write_text("Not from Alice.\n")
        fake.stage(["note.txt"])
        invented = fake.commit("Update team Core")
        anyio.run(core.verifier().verify_history, AsyncRepo(path / ".git", path), invented)
        check("the usual Core verifier accepts it", True)
        anyio.run(core._publish, f"{place_for(a)}/2", AsyncRepo(path / ".git", path))
    bob_and_dave_look("refused: someone else signed")
    check("neither Bob nor Dave kept the invented commit", not any(
        person.manager._team_repo(TEAM).has_commit(invented) for person in (run.bob, run.dave)))
    if run.name == "reversed":
        carols_own(3)
        # The harness names the older copy only to check what the normal lookup missed.
        for reader, missing in ((run.bob, run.cores["C2"]), (run.dave, None)):
            finder = CoreFinder(reader)
            with finder.open_copy(carol.teammate_id, f"{place_for(a)}/1", a, None, missing) as (_, head):
                check(f"{cap(reader)} can still verify copy 1", head == (missing or run.cores["C3"]))
        harness("Carol clicks Share again")
        both_use_carols_copy(run, root, 4)
    else:
        both_use_carols_copy(run, root, 3)


def relay_case(run, root):
    """The ordinary way records travel: each person's Core carries every signed event they have taken in."""
    carol, alice, dave, bob = run.carol, run.alice, run.dave, run.bob
    mark = len(run.traffic.calls)
    with run.step("Carol's Manager takes C3 into her own Core and publishes that"):
        carol.take_core_from(alice)
        carol.push_core()
    print(f"  ??  she uploaded {amount([c for c in run.traffic.since(mark, 'PutObject') if c.key != 'signals.yaml'])}")
    run.carol_leaves(root)
    run.traffic.down.add("alice")
    harness("Alice's storage cannot be reached (simulated)")
    for person in (bob, dave):
        with run.step(f"{cap(person)}'s Manager takes Carol's Core"):
            person.take_core_from(carol)
        check(f"{cap(person)} has the records from C2 and C3", run.has(person, "C2") and run.has(person, "C3"))
        run.row[f"{cap(person)} has Alice's records"] = "yes, up to C3"
    run.traffic.down.clear()
    harness("Alice's storage is back")
    run.alice_signs("C4")
    run.reads_directly(dave, "C4")
    finder = CoreFinder(bob)
    run.looks(bob, finder, "too old", None, {"Carol": "none shared"})
    print(f"  ??  the commit Bob's Manager says it lacks is "
          f"{next((n for n, head in run.cores.items() if head == finder.missing), finder.missing)}")
    check("Bob does not have the record from C4", not run.has(bob, "C4"))
    run.row["Bob can read Alice's next Core directly"] = "no"


def one_team(name, root, monkeypatch, stack, traffic):
    run = set_up(name, root, monkeypatch, stack, traffic)
    {"copy": copy_case, "wrong": wrong_case, "reversed": wrong_case, "relay": relay_case}[name](run, root)
    run.report()


if __name__ == "__main__":
    main(__file__, RUNS, one_team, COLUMNS, "forge-core-copies")
