"""Can Bob's forge find and fetch the older history he needs, without asking him who kept it?

Runs forge-history-recovery.md.
Alice publishes A1 and A2 before Bob joins, and builds on them afterwards.
Bob chooses only Alice and the repository. His forge works out which commit he
lacks, looks for a teammate who offers a copy, checks it, and asks Alice again.

    direct        Bob takes Carol's copy, through A2, before he looks at Alice's chain
    missing       no one offers a copy
    stale         Carol only fetched A1, and offers that
    recover       Carol fetched A2 and offers it; her computer goes away, then her storage
    two-links     the same, but Alice publishes A3 and A4 before Bob tries
    interrupted   Carol's storage cannot be reached once Bob has read her offer, then comes back
    wrong-signer  Carol's storage holds an offer in her name that Alice's device signed
    short-copy    Carol's offer promises A2, but the copy ends at A1
    latest-bundle Bob can read the latest link but not its bundle (simulated)
    core          the same recovery by the Managers, for Alice's Core

`Finder` and `offer_copy` are the experimental forge code, and `offer_core` and
`take_core_copy` are the experimental Manager code. Nothing in the packages changes.
The lines that begin with "Bob sees" are all that his forge tells him.
Lines that begin with "??" are what the harness observed and no app can see.

A run fails on a wrong commit, signer or byte, or an error it did not expect.

Run from the repository root with local MinIO installed:

    .venv/bin/python BranchScoped/forge_history_recovery_experiment.py

That runs all ten side by side, each with its own team. Name one to run it alone.
"""
import collections
import contextlib
import json
import pathlib
import tempfile
import uuid

import anyio
from botocore.exceptions import BotoCoreError

from forge_early_keys_experiment import carol_leaves
from forge_embedding_experiment import check, git, text
from forge_hub_restore_experiment import (
    TEAM, NotAuthorized, add_person, harness, invite, join_up, start_team, switch_off,
)
from forge_independent_peers_experiment import main
from forge_late_join_experiment import (
    CHAIN, LateJoin, alice_joins, exchange_keys, forge_predecessor, receipt_for, signed_events,
)
from cod_sync.async_repo import Repo as AsyncRepo
from cod_sync.protocol import ChainError, CodSync, NoPublishedHeadError
from cod_sync.repo import RefDivergedError, Repo
from cod_sync.store import PeerSmallSeaStore, PublicationPendingError, SmallSeaStore, StoreError
from cod_sync.verify import VerificationError
from small_sea_manager import provisioning as p
from small_sea_manager.git_verification import core_history_verifier
from small_sea_manager.manager import CorePublicationPendingError

FORGE_RUNS = ("direct", "missing", "stale", "recover", "latest-bundle", "two-links", "interrupted", "wrong-signer", "short-copy")
RUNS = (*FORGE_RUNS, "core")
COLUMNS = ("Carol kept", "Missing commit found", "Offers tried", "Read from Carol's storage",
           "Read from Alice's storage", "Read more than once", "Result", "Bob's pin for Alice", "Next change", "Receipt")

# The Hub's reason when a key does not reach back far enough.
TOO_OLD = "published_before_sender_key"


# -- experimental code shared by the forge and the Manager -----------------------


class Refused(Exception):
    """A keeper's offer or copy failed a check."""


class TooShort(Exception):
    """A genuine copy that does not reach the commit this device lacks."""


def copy_repo(directory, source, ref):
    """A separate repository whose main is the kept head, so the keeper's own main stays put."""
    Repo.init(directory / ".git")
    git(directory, "fetch", "-q", "--no-tags", "--no-write-fetch-head", str(source), f"{ref}:refs/kept")
    git(directory, "update-ref", "refs/heads/main", "refs/kept")
    return AsyncRepo(directory / ".git", directory)


def box_for(reader):
    """Where to look for a keeper's offers to one reader.

    A box that everyone shared would be a chain of its own, and a newcomer could
    not open the older part of it either. So a keeper starts one per reader.
    """
    return f"offers-for-{reader}"


def take_checked_copy(repo, ref, promised, missing, fetch):
    """Keep a rejected copy out of both the keeper ref and future history searches."""
    with tempfile.TemporaryDirectory() as directory:
        path = pathlib.Path(directory)
        Repo.init(path / ".git")
        candidate = Repo(path / ".git", path)
        fetch(candidate, "refs/candidate")
        head = candidate.resolve_ref("refs/candidate")
        if head != promised:
            raise Refused("the copy does not end where promised")
        if missing and not (candidate.has_commit(missing) and candidate.is_ancestor(missing, head)):
            raise TooShort("the copy does not contain the missing work")
        git(repo.git_dir, "fetch", "-q", "--no-tags", "--no-write-fetch-head", str(path), "refs/candidate")
        repo.advance_ref(ref, head)


def attempt_keeper(act):
    """Run act, which reads one keeper's offer and copy. Return "taken", or why not."""
    try:
        act()
        return "taken"
    except NoPublishedHeadError:
        return "no offer"
    except TooShort as exc:
        return f"too short: {exc}"
    except (Refused, NotAuthorized, VerificationError, ChainError, RefDivergedError) as exc:
        return f"refused: {exc}"
    except (StoreError, BotoCoreError) as exc:
        return f"unreachable: {type(exc).__name__}"


# -- experimental forge code ----------------------------------------------------


def offer_copy(forge, writer, chain, reader, *, kept=None):
    """Publish the history this forge has kept of a teammate's chain, then tell the reader."""
    repo = forge.repo(chain)
    ref = kept or f"refs/peers/{writer}/main"
    prefix = f"copy-{uuid.uuid4().hex[:12]}"
    with tempfile.TemporaryDirectory(dir=forge.root) as directory:
        anyio.run(forge._publish, prefix, copy_repo(pathlib.Path(directory), repo.git_dir, ref))
    offer = {"writer": writer, "chain": chain, "head": text(repo.git_dir, "rev-parse", ref), "prefix": prefix}
    forge.publish(box_for(reader), {f"{writer}/{chain}.json": json.dumps(offer).encode()})
    return offer


class Finder:
    """Gets a teammate's chain for this forge, looking for older history if it has to."""

    def __init__(self, forge):
        self.forge = forge
        self.names = {peer["teammate_id"]: peer["name"] for peer in forge.ask("session_peers")}
        self.tried, self.missing = [], None
        self.copy_only = False

    @staticmethod
    def say(words):
        print(f"  Bob sees: {words}")

    def fetch(self, writer, chain):
        """Return the verified head, or None if it needs older work that this device cannot open."""
        try:
            return self.forge.fetch(writer, chain)
        except PublicationPendingError as exc:
            if exc.reason != TOO_OLD:
                raise
            self.missing = exc.missing_commit
            self.unreadable = exc.unreadable_latest_head
            return None

    def read_offer(self, keeper, writer, chain):
        forge, box = self.forge, box_for(self.forge.me)
        head = forge.fetch(keeper, box)
        path = f"{writer}/{chain}.json"
        if path not in text(forge.root / box, "ls-tree", "-r", "--name-only", head).splitlines():
            raise NoPublishedHeadError("no offer for this chain")
        wrote = text(forge.root / box, "log", "-1", "--format=%H", head, "--", path)
        verdicts = {v["commit"]: v for v in forge.ask("verify_history", forge.repo(box).git_dir, head)["commits"]}
        if (verdicts[wrote]["result"], verdicts[wrote]["teammate_id"]) != ("authorized", keeper):
            raise Refused("someone other than the keeper signed the offer")
        offer = json.loads(forge.read(box, head, path))
        if (offer["writer"], offer["chain"]) != (writer, chain):
            raise Refused("the offer is for something else")
        return offer

    def take_copy(self, keeper, offer, missing):
        """Fetch a copy into the repository that needs it, under a ref that names the keeper."""
        repo = self.forge.repo(offer["chain"])
        ref = f"refs/keepers/{keeper}/{offer['writer']}"
        def fetch(candidate, pin):
            anyio.run(self.forge._fetch, keeper, offer["prefix"], candidate, pin)

        take_checked_copy(repo, ref, offer["head"], missing, fetch)

    def ask_keepers(self, writer, chain, missing=None):
        """Try each teammate's offer in turn. Return the name of the first whose copy passes."""
        for keeper, name in self.names.items():
            if keeper == writer:
                continue
            outcome = attempt_keeper(lambda: self.take_copy(keeper, self.read_offer(keeper, writer, chain), missing))
            self.tried.append((name, outcome))
            if outcome == "taken":
                return name
        return None

    def clone(self, writer, chain):
        name = self.names[writer]
        self.tried = []
        self.copy_only = False
        self.missing = None
        self.say(f"Getting {name}'s planting notes...")
        head = self.fetch(writer, chain)
        if head:
            self.say(f"Fetched the notes from {name}’s storage.")
            return head
        print(f"        diagnostics: missing commit {self.missing}")
        if self.missing is None:
            if self.unreadable:
                repo = self.forge.repo(chain)
                for who, label in self.names.items():
                    kept = repo.resolve_ref(f"refs/keepers/{who}/{writer}")
                    if kept and repo.is_ancestor(self.unreadable, kept):
                        return self.use_copy(label, name, self.unreadable)
            self.say(f"This computer can’t open the update from {name}.")
            return None
        self.say(f"This computer can’t open some of {name}’s work. Looking for another copy…")
        keeper = self.ask_keepers(writer, chain, self.missing)
        print(f"        diagnostics: offers {self.tried}")
        if keeper:
            if self.unreadable:
                return self.use_copy(keeper, name, self.unreadable)
            self.say(f"Verified a copy from {keeper}. Asking {name} for the rest…")
            head = self.fetch(writer, chain)
            if head:
                self.say(f"Fetched the rest from {name}’s storage.")
            else:
                self.say(f"The copy is here, but this computer still can’t open {name}’s update.")
            return head
        for who, outcome in self.tried:
            if outcome.startswith("refused"):
                self.say(f"A check failed for {who}’s offer or copy. I left it out.")
            elif outcome.startswith("unreachable"):
                self.say(f"I couldn’t finish checking {who}’s storage. Try again later.")
        self.say("I couldn’t find a usable copy. You can keep working on your own notes.")
        return None

    def use_copy(self, keeper, writer, head):
        self.copy_only = True
        self.say(f"You can open {keeper}’s verified copy. This computer can’t verify {writer}’s latest upload.")
        return head


# -- experimental Manager code ---------------------------------------------------


@contextlib.asynccontextmanager
async def core_session(manager):
    async with manager._hub_http() as http:
        yield (await manager._hub_session(http, TEAM)).token, http


def core_prefix(reader, writer, head):
    """Both Managers know which commit is needed. Give each snapshot its own location."""
    return f"copies/{reader}/{writer}/{head}/"


def offer_core(manager, writer, reader):
    """Publish a verified parked head without moving the keeper's own main."""
    (kept,) = [h for h in manager.list_core_source_heads(TEAM) if h.teammate_id == writer and h.is_maximal]
    verifier = core_history_verifier(manager.root_dir, manager.participant_hex, TEAM)

    async def publish(repo):
        async with core_session(manager) as (token, http):
            store = SmallSeaStore(token, http, path_prefix=core_prefix(reader, writer, kept.head_sha))
            await CodSync(repo, store, verifier=verifier).publish()

    with tempfile.TemporaryDirectory() as scratch:
        anyio.run(publish, copy_repo(pathlib.Path(scratch), manager._team_repo(TEAM).git_dir, kept.ref_name))
    return kept.head_sha


def keeper_ref(keeper, writer):
    """Outside the prefix that integration reads, so a copy alone changes nothing."""
    return f"refs/small-sea/core-keeper/{keeper}/{writer}"


def take_core_copy(manager, me, keeper, writer, missing):
    """Check the exact snapshot through the keeper's Hub route and the usual Core verifier."""
    verifier = core_history_verifier(manager.root_dir, manager.participant_hex, TEAM)

    async def fetch(repo, ref):
        async with core_session(manager) as (token, http):
            store = PeerSmallSeaStore(token, keeper, http, path_prefix=core_prefix(me, writer, missing))
            await CodSync(AsyncRepo(repo.git_dir, repo.work_tree), store, verifier=verifier).fetch(pin_to_ref=ref)

    take_checked_copy(manager._team_repo(TEAM), keeper_ref(keeper, writer), missing, missing,
                      lambda repo, ref: anyio.run(fetch, repo, ref))


# -- the harness -------------------------------------------------------------------


class Recovery(LateJoin):
    columns = COLUMNS

    def __init__(self, *args):
        super().__init__(*args)
        self.storage_gone = self.name == "core"  # in recover the storage outlasts the computer, and is checked apart

    def read_by_bob(self, mark):
        """Record what Bob's Hub read from each storage server."""
        reads = [c for c in self.traffic.since(mark, "GetObject") if c.hub == "bob"]
        for storage in ("carol", "alice"):
            answered = [c for c in reads if c.storage == storage and c.size is not None]
            failed = sum(c.storage == storage and c.size is None for c in reads)
            self.row[f"Read from {storage.capitalize()}'s storage"] = (
                f"{len(answered)} objects, {sum(c.size for c in answered)} bytes" + (f", {failed} failed" if failed else ""))
        again = collections.Counter((c.storage, c.key) for c in reads)
        self.row["Read more than once"] = str(sum(n > 1 for n in again.values()))
        for (storage, key), n in again.items():
            if n > 1:
                print(f"  ??  Bob's Hub asked {storage}'s storage for {key} {n} times")

    def note_missing(self, missing, expected, name):
        check(f"the missing commit it found is {name}", missing == expected)
        self.row["Missing commit found"] = name

    def note_offers(self, tried):
        self.row["Offers tried"] = "; ".join(f"{who}: {outcome}" for who, outcome in tried) or "none"

    def report(self):
        if self.cutoff is not None:
            self.check_cutoff()
        print("\n| " + " | ".join((self.name, "Bob reads Alice", *(self.row.get(c, "-") for c in COLUMNS))) + " |")


def alice_joins_and_publishes(name, root, monkeypatch, stack, traffic):
    """Alice publishes A1 and A2, Carol keeps what this case calls for, then Bob joins."""
    carol, alice = start_team(root, monkeypatch, stack, traffic, names=("carol", "alice"))
    alices_core = alice_joins(root, traffic, carol, alice)
    bob = add_person("bob", root, monkeypatch, stack, traffic)
    run = Recovery(name, traffic, carol, alice, bob)
    if name != "core":
        for number, note in enumerate(("A1", "A2"), 1):
            run.alice_publishes(note)
            if number == 1 or name != "stale":
                run.check_history(carol, carol.forge.fetch(alice.teammate_id, CHAIN), number)
                run.row["Carol kept"] = note
        print("  ??  " + ", ".join(f"{n} is {head[:12]}" for n, (head, _) in run.heads.items()))
    print("\nBob joins")
    invite(carol, bob)
    join_up(root, traffic)
    exchange_keys(run)
    monkeypatch.setenv("AWS_MAX_ATTEMPTS", "1")  # a dead server is asked once, to keep the run short
    return run, alices_core


def fresh_chain(run):
    """Show that nothing but history stands between Bob and Alice's chain."""
    alice, bob = run.alice, run.bob
    run.chain = f"fresh-{run.id}"
    files = {f"{alice.teammate_id}/fresh.txt": b"The gate code has not changed.\n"}
    run.expected["alice"] = alice.forge.publish(run.chain, files), files
    check("Bob can read and verify a chain that Alice started after he joined",
          run.read_exactly(bob, alice) == run.expected["alice"][0])


def bobs_work(run):
    """Bob's own checkout and pins in the repository that will receive Alice's chain."""
    repo = run.bob.forge.repo(CHAIN)
    files = {path.name: path.read_bytes() for path in sorted(repo.work_tree.rglob("*.txt"))}
    return (repo.head(), text(repo.git_dir, "symbolic-ref", "HEAD"), text(repo.work_tree, "status", "--porcelain"),
            files, run.pins(run.bob))


def make_offer(run):
    """Carol's forge offers its copy. Two cases offer something that must be refused."""
    carol, alice, bob = run.carol, run.alice, run.bob
    repo = carol.forge.repo(CHAIN)
    before = repo.list_refs("refs/")
    if run.name == "short-copy":
        promised = offer_copy(carol.forge, alice.teammate_id, CHAIN, bob.teammate_id)
        git(repo.git_dir, "update-ref", "refs/tests/A1", run.heads["A1"][0])
        prefix = offer_copy(carol.forge, alice.teammate_id, CHAIN, bob.teammate_id, kept="refs/tests/A1")["prefix"]
        git(repo.git_dir, "update-ref", "-d", "refs/tests/A1")
        carol.forge.publish(box_for(bob.teammate_id), {
            f"{alice.teammate_id}/{CHAIN}.json": json.dumps({**promised, "prefix": prefix}).encode()})
    elif run.name == "wrong-signer":
        genuine = offer_copy(carol.forge, alice.teammate_id, CHAIN, "nobody")
        box = box_for(bob.teammate_id)
        alice.forge.publish(box, {f"{alice.teammate_id}/{CHAIN}.json": json.dumps(genuine).encode()})
        carol.forge.repo(box).checkout_branch("main", carol.forge.fetch(alice.teammate_id, box))
        anyio.run(carol.forge._publish, box, carol.forge.repo(box))
    else:
        offer = offer_copy(carol.forge, alice.teammate_id, CHAIN, bob.teammate_id)
        check(f"Carol's offer names the head she kept, {run.row['Carol kept']}",
              offer["head"] == run.heads[run.row["Carol kept"]][0])
    check("offering a copy moved none of Carol's own refs", repo.list_refs("refs/") == before)


def forge_case(run, root, monkeypatch):
    name, carol, alice, bob = run.name, run.carol, run.alice, run.bob
    repo = bob.forge.repo(CHAIN)
    fresh_chain(run)
    a1, a2 = run.heads["A1"][0], run.heads["A2"][0]
    check("Bob's forge has neither A1 nor A2", not repo.has_commit(a1) and not repo.has_commit(a2))
    bob.forge.commit(repo, CHAIN, {f"{bob.teammate_id}/draft.txt": b"Bob's own plan.\n"})
    (repo.work_tree / bob.teammate_id / "draft.txt").write_bytes(b"Bob's own plan, half rewritten.\n")

    latest = 4 if name == "two-links" else 3
    for number in range(3, latest + 1):
        run.alice_publishes(f"A{number}")
    check(f"A{latest} builds directly on A{latest - 1}", forge_predecessor(alice) == run.heads[f"A{latest - 1}"][0])
    needed = "A2"
    if name == "latest-bundle":
        needed = "A3"
        run.check_history(carol, carol.forge.fetch(alice.teammate_id, CHAIN), 3)
        run.row["Carol kept"] = needed
        download = PeerSmallSeaStore.download_bundle
        blocked = set()

        async def unavailable(store, uid, path):
            if store.session_hex == bob.forge.token and store._path_prefix == f"{CHAIN}/":
                if not blocked:
                    blocked.add(uid)
                if uid in blocked:
                    raise PublicationPendingError(TOO_OLD, "simulated unreadable latest bundle")
            return await download(store, uid, path)

        monkeypatch.setattr(PeerSmallSeaStore, "download_bundle", unavailable)
    before = bobs_work(run)
    check("Bob has no pin for Alice yet", before[-1]["alice"] is None)

    # Bob's side gets Alice's teammate ID and the name of the repository, and nothing else.
    finder = Finder(bob.forge)
    fetch_copy = finder.take_copy

    if name not in ("direct", "missing"):
        print("\nBob clicks Clone before anyone has offered a copy")
        check("he cannot have Alice's notes yet", finder.clone(alice.teammate_id, CHAIN) is None)
        run.note_missing(finder.missing, run.heads[needed][0], needed)
        check("his own work and pins are as they were", bobs_work(run) == before)
    if name != "missing":
        with run.step("Carol's forge publishes its copy and offers it to Bob"):
            make_offer(run)
    if name == "recover":
        harness("Carol's computer goes away; her storage stays up")
        switch_off(root, carol)
        run.cutoff = len(run.traffic.calls)

        def then_storage_stops(*args):
            fetch_copy(*args)
            harness("Bob has the copy; now Carol's storage server stops too")
            carol.storage.close()
            run.storage_stopped = len(run.traffic.calls)
        finder.take_copy = then_storage_stops
    if name == "interrupted":
        def after_an_outage(*args):
            harness("Bob has read the offer; now Carol's storage cannot be reached (simulated)")
            run.traffic.down.add("carol")
            fetch_copy(*args)
        finder.take_copy = after_an_outage

    mark = len(run.traffic.calls)
    if name == "direct":
        with run.step("Bob's forge looks for offers before it reads Alice's chain"):
            check("it takes Carol's copy", finder.ask_keepers(alice.teammate_id, CHAIN) == "Carol")
        run.note_offers(finder.tried)
        check("it has not asked Alice's storage for her notes",
              not [c for c in run.traffic.since(mark, "GetObject") if c.storage == "alice"])
        from_here = len(run.traffic.calls)
    with run.step("Bob clicks Clone"):
        head = finder.clone(alice.teammate_id, CHAIN)
    if name == "direct":
        check("he got Alice's notes without contacting a keeper",
              {c.storage for c in run.traffic.calls[from_here:]} == {"alice"})
        run.row["Missing commit found"] = "none"
    else:
        run.note_missing(finder.missing, run.heads[needed][0], needed)
        run.note_offers(finder.tried)

    if name == "interrupted":
        check("Bob's work and pins survive the outage", head is None and bobs_work(run) == before)
        harness("Carol's storage can be reached again")
        run.traffic.down.clear()
        finder.take_copy = fetch_copy
        with run.step("Bob clicks Clone again"):
            head = finder.clone(alice.teammate_id, CHAIN)
        run.row["Offers tried"] += "; then " + "; ".join(f"{who}: {outcome}" for who, outcome in finder.tried)
    run.read_by_bob(mark)

    after = bobs_work(run)
    check("Bob's own checkout is untouched", after[:-1] == before[:-1])
    wanted = name not in ("missing", "stale", "wrong-signer", "short-copy")
    check("he has Alice's notes only if a good copy was on offer", (head is not None) == wanted)
    run.row["Bob's pin for Alice"] = run.named(head) if head else "not set"
    if not wanted:
        check("Bob has no pin for Alice, and her new work was not imported",
              after[-1] == before[-1] and not repo.has_commit(run.heads["A3"][0]))
        kept = repo.list_refs("refs/keepers/")
        check("no rejected copy moved a keeper ref or supplied history",
              not kept and not repo.has_commit(a1) and not repo.has_commit(a2))
        if name == "wrong-signer":
            check("Bob's Hub never asked for the copy itself", not [
                c for c in run.traffic.since(mark, "GetObject") if c.key.startswith("copy-")])
        run.row["Result"] = "refused, stopped" if name in ("wrong-signer", "short-copy") else "explained, stopped"
        return
    run.check_history(bob, head, latest)
    if name == "latest-bundle":
        run.row["Result"], run.row["Bob's pin for Alice"] = "verified keeper copy", "not set"
        check("Bob can reopen the verified copy without claiming Alice’s upload",
              finder.copy_only and finder.clone(alice.teammate_id, CHAIN) == head
              and finder.copy_only and run.pins(bob)["alice"] is None)
    else:
        run.row["Result"] = "cloned"
        check(f"every commit from A1 to A{latest} has Alice's original bytes and signature",
              repo.resolve_ref(f"refs/peers/{alice.teammate_id}/main") == run.heads[f"A{latest}"][0])
    ref = repo.resolve_ref(f"refs/keepers/{carol.teammate_id}/{alice.teammate_id}")
    check("Carol's copy sits under a ref that names her as the keeper", ref == run.heads[needed][0])

    if name == "recover":
        check("Carol's storage was not asked again once it had stopped",
              not [c for c in run.traffic.calls[run.storage_stopped:] if c.storage == "carol"])
    following = f"A{latest + 1}"
    run.alice_publishes(following)
    worked, _ = run.fetch_note(following, "Next change", latest + 1)
    check(f"Bob fetches {following} from Alice alone", worked)
    run.row["Next change"] = f"{following} from Alice"
    receipt_for(run, following)
    run.row["Receipt"] = run.row.pop(f"Receipt for {following}")
    check(f"Alice has Bob's signed receipt for {following}", run.row["Receipt"] == "yes")


def core_case(run, root, alices_core):
    carol, alice, bob = run.carol, run.alice, run.bob
    manager = bob.manager

    def carols_state():
        repo = carol.manager._team_repo(TEAM)
        return repo.list_refs("refs/"), repo.status(), carol.manager._last_published_head(TEAM)

    def bobs_state():
        repo = manager._team_repo(TEAM)
        team_id, _ = p._team_row(bob.root, bob.hex, TEAM)
        return (repo.head(), p.get_authority_anchor(bob.root, bob.hex, team_id), signed_events(bob, repo.head()),
                manager.list_teammates(TEAM), run.mode_records(bob), manager.list_core_source_heads(TEAM))

    def try_direct():
        """Return whether it worked, and the missing commit if it did not."""
        try:
            anyio.run(manager.fetch_teammate_core, TEAM, alice.teammate_id)
        except CorePublicationPendingError as exc:
            assert exc.reason == TOO_OLD, exc
            print(f"  NO  {exc}")
            return False, exc.missing_commit
        return True, None

    with run.step("Alice's Manager signs a new record and publishes Core"):
        run.sign_mode_record(alice)
    check("Bob holds every signed event in the Core Alice published before he joined",
          signed_events(alice, alices_core) <= signed_events(bob, manager._team_repo(TEAM).head()))
    check("Bob does not hold that Core's commit", not manager._team_repo(TEAM).has_commit(alices_core))
    mark = len(run.traffic.calls)
    with run.step("Bob's Manager tries to read Alice's Core"):
        worked, missing = try_direct()
        check("it cannot", not worked)
    run.note_missing(missing, alices_core, "Alice's earlier Core")

    before = carols_state()
    with run.step("Carol's Manager publishes the Core it has parked as Alice's, and offers it to Bob"):
        offer = offer_core(carol.manager, alice.teammate_id, bob.teammate_id)
    check("it offers the commit Bob lacks", offer == alices_core)
    check("Carol can offer the same Core again",
          offer_core(carol.manager, alice.teammate_id, bob.teammate_id) == alices_core)
    check("Carol's main, parked refs and publication marker are as they were", carols_state() == before)
    run.row["Carol kept"] = "Alice's earlier Core, parked"
    carol.take_core_from(alice)
    check("a newer snapshot leaves the earlier one available",
          offer_core(carol.manager, alice.teammate_id, bob.teammate_id) == alice.manager._last_published_head(TEAM))

    before, tried = bobs_state(), []
    with run.step("Bob's Manager looks for a teammate's copy"):
        for peer in manager.list_teammates(TEAM):
            keeper = peer["id"]
            if keeper not in (alice.teammate_id, bob.teammate_id):
                tried.append((keeper, attempt_keeper(
                    lambda: take_core_copy(manager, bob.teammate_id, keeper, alice.teammate_id, missing))))
    check("it takes Carol's", tried == [(carol.teammate_id, "taken")])
    run.note_offers([("Carol", "taken")])
    check("the copy alone changes nothing: Bob's main, anchor, signed events, teammates, roles and sources",
          bobs_state() == before)
    carol_leaves(root, run)

    with run.step("Bob's Manager reads Alice's Core from Alice"):
        check("now it can", try_direct()[0])
    run.read_by_bob(mark)
    pinned = [h for h in manager.list_core_source_heads(TEAM) if h.teammate_id == alice.teammate_id]
    check("it is exactly the head Alice published",
          [h.head_sha for h in pinned] == [alice.manager._last_published_head(TEAM)])
    check("Bob does not have the new record until he integrates it", run.signed["alice"] not in run.mode_records(bob))
    print(f"  ??  integration: {run.integrate(bob)}")
    check("Bob's Manager has the exact new record", run.signed["alice"] in run.mode_records(bob))
    run.row["Result"], run.row["Bob's pin for Alice"] = "read and integrated", "Alice's new Core"

    with run.step("Alice's Manager signs another record; Bob's Manager reads it from Alice"):
        run.sign_mode_record(alice)
        check("Bob's Manager reads it", try_direct()[0])
        run.integrate(bob)
    check("Bob's Manager has that exact record too", run.signed["alice"] in run.mode_records(bob))
    run.row["Next change"] = "next record from Alice"


def one_team(name, root, monkeypatch, stack, traffic):
    run, alices_core = alice_joins_and_publishes(name, root, monkeypatch, stack, traffic)
    if name == "core":
        core_case(run, root, alices_core)
    else:
        forge_case(run, root, monkeypatch)
    run.report()


if __name__ == "__main__":
    main(__file__, RUNS, one_team, COLUMNS, "forge-history-recovery")
