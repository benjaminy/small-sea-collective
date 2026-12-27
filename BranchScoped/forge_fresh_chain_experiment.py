"""Can Alice make her next update readable by everyone?

Runs the Core part of forge-fresh-chain.md.
Alice publishes C1, which Carol and Dave fetch, and then C2, which nobody fetches.
Bob joins, and Alice publishes C3. Carol's computer and storage then go away for good.
Bob and Dave use the ordinary `fetch_teammate_core` on Alice's storage, and then Alice publishes C4.

    ordinary        every publication holds only what changed
    fresh           C3 holds Alice's full history; everything else is ordinary
    ordinary-skip   ordinary, and Dave does not come back until C4
    fresh-skip      fresh, and Dave does not come back until C4
    always          every publication by Alice holds her full history
    late            C3 goes up the ordinary way first, and then Alice asks for full history
    auto            nobody asks; the Managers decide for themselves when to send full history
    auto-early      the same, but Alice publishes C3 before her Hub has prepared Bob's key
    auto-replaced   the same, and then she removes Dave, which replaces the key before Bob collects it

`ordinary` and `always` also publish 10 more records, to show how the uploads grow.
The Manager's own decision is turned off except in the `auto` cases.
Elsewhere `full_history()` below asks for full history, for the pushes made inside it.
Lines that begin with "??" are what the harness observed.

Run from the repository root with local MinIO installed:

    .venv/bin/python BranchScoped/forge_fresh_chain_experiment.py

That runs all nine side by side, each with its own team. Name one to run it alone.
"""
import contextlib
import pathlib
import tempfile
from unittest import mock

import anyio

from forge_embedding_experiment import check
from forge_core_copies_experiment import CoreCopies, ManagerCore, before_c3
from forge_history_recovery_experiment import TOO_OLD, core_session, signed_events
from forge_hub_restore_experiment import TEAM, harness, publish_first_core
from forge_independent_peers_experiment import cap, main
from cod_sync.async_repo import Repo as AsyncRepo
from cod_sync.format import decode_link
from cod_sync.protocol import CodSync
from cod_sync.store import SmallSeaStore
from small_sea_manager import provisioning as p
from small_sea_manager.git_verification import core_history_verifier
from small_sea_manager.manager import CorePublicationPendingError, TeamManager

RUNS = ("ordinary", "fresh", "ordinary-skip", "fresh-skip", "always", "late", "auto", "auto-early", "auto-replaced")
COLUMNS = ("Alice sends C3", "Bob gets C3", "Dave gets C3", "Dave fetches C3 again",
           "Alice sends C4", "Alice downloads to send C4", "Bob gets C4", "Dave gets C4")
MORE = 10


def full_history():
    """Make the pushes inside this block upload the whole history."""
    return mock.patch.object(TeamManager, "_changed_readers_marker", lambda self, team: "force-full")


def objects(calls):
    """Leave out the small signal file, which every publication rewrites and no fetch here reads."""
    return [c for c in calls if c.key != "signals.yaml"]


def amount(calls):
    calls = objects(calls)
    missing = sum(c.size is None for c in calls)
    return f"{len(calls)} requests, {sum(c.size or 0 for c in calls):,} bytes" + (f" ({missing} unanswered)" if missing else "")


class FreshChain(CoreCopies):
    columns = COLUMNS

    def __init__(self, *args):
        super().__init__(*args)
        self.owner_of = {}  # stored key: "C1" and so on
        self.sizes = []

    def exchange_keys_with_bob(self):
        if self.name not in ("auto-early", "auto-replaced"):
            return super().exchange_keys_with_bob()
        publish_first_core([self.bob])
        self.carol.take_core_from(self.bob)
        self.carol.push_core()
        for person in (self.alice, self.dave):
            person.take_core_from(self.carol)
        check("Bob does not have Alice's sender key yet", "alice" not in self.bob.sender_key_owners())

    def alice_signs(self, name, full=None):
        full = self.name == "always" if full is None else full
        mark = len(self.traffic.calls)
        with full_history() if full else contextlib.nullcontext():
            super().alice_signs(name)
        wrote = objects(self.traffic.since(mark, "PutObject"))
        read = objects(self.traffic.since(mark, "GetObject"))
        check("Alice's Hub wrote a bundle, a link and the latest link to her own storage", len(wrote) == 3
              and {(c.hub, c.storage) for c in wrote} == {("alice", "alice")})
        for call in wrote:
            if call.key != "latest-link.yaml":
                self.owner_of[call.key] = name
        self.sizes.append(sum(c.size for c in wrote))
        if f"Alice sends {name}" in COLUMNS:
            self.row[f"Alice sends {name}"] = amount(wrote)
        if f"Alice downloads to send {name}" in COLUMNS:
            self.row[f"Alice downloads to send {name}"] = amount(read)
        return full

    def inspect(self, name, full):
        """Read back what Alice stored, through her Hub, and check its shape."""
        alice = self.alice

        async def read(directory):
            async with core_session(alice.manager) as (token, http):
                store = SmallSeaStore(token, http)
                data, _etag = await store.get_latest_link()
                link = decode_link(data)
                assert await store.get_link(link.link_id) == data
                path = pathlib.Path(directory) / "stored.bundle"
                await store.download_bundle(link.bundle_id, path)
                return link, alice.manager._team_repo(TEAM).bundle_prerequisites(path), path.stat().st_size

        with tempfile.TemporaryDirectory() as directory:
            link, needs, size = anyio.run(read, directory)
        before = self.cores[f"C{int(name[1:]) - 1}"]
        check(f"the stored link names {name}", link.head == self.cores[name])
        if full:
            check(f"{name} has no previous link, and its bundle needs no earlier commit", link.previous is None and not needs)
        else:
            check(f"{name} links back to the publication before it, and its bundle needs that commit",
                  link.previous.head == before and before in needs)
        check(f"{name} is still a signed descendant of the Core before it",
              alice.manager._team_repo(TEAM).is_ancestor(before, self.cores[name]))
        print(f"  ??  the bundle is {size:,} bytes before encryption")

    def settled(self, person):
        """What a fetch must leave alone: everything but the parked refs and the list of source heads."""
        main_head, _refs, *rest, _sources = self.state(person)
        return main_head, rest

    def fetches(self, person, name, column=None, disposition="advanced", integrate=True):
        """One ordinary fetch of Alice's Core, with nobody's help. Then integrate, as a separate step."""
        before, mark = self.settled(person), len(self.traffic.calls)
        alice = self.alice.teammate_id
        with self.step(f"{cap(person)}'s Manager fetches Alice's Core"):
            result = anyio.run(person.manager.fetch_teammate_core, TEAM, alice)
        calls = self.traffic.calls[mark:]
        want = self.cores[name]
        check(f"the head it saw is {name}", result.observed_head_sha == want)
        check(f"its ref for Alice's Core is {name}, {disposition}", result.current_head_sha == want
              and person.manager._team_repo(TEAM).resolve_ref(result.latest_ref_name) == want
              and result.disposition == disposition)
        check(f"only {cap(person)}'s Hub and Alice's storage took part, and nothing was written",
              {(c.hub, c.storage, c.operation) for c in calls} == {(person.name, "alice", "GetObject")})
        check("its main, marker, anchor, events, teammates and roles did not change", self.settled(person) == before)
        repo = person.manager._team_repo(TEAM)
        anyio.run(core_history_verifier(person.root, person.hex, TEAM).verify_history,
                  AsyncRepo(repo.git_dir, repo.work_tree), want)
        read = [self.owner_of.get(c.key, "latest link") + (" bundle" if c.key.startswith("B-") else " link" if c.key.startswith("L-") else "")
                for c in objects(calls)]
        print(f"  ??  it read: {', '.join(read)}; {amount(calls)}")
        if column:
            self.row[column] = amount(calls)
        if integrate:
            with self.step(f"{cap(person)}'s Manager integrates it"):
                print(f"  ??  integration: {self.integrate(person)}")
            self.same_facts(person, name)
        return read

    def same_facts(self, person, upto):
        """Compare the reader's accepted Core with Alice's."""
        def facts(who):
            team_id, _ = p._team_row(who.root, who.hex, TEAM)
            # A display name is known only to some Managers, and the roles come in no fixed order.
            people = {t["id"]: (t["status"], sorted((r["berth_id"], r["role"]) for r in t["berth_roles"]), t["effective_core_route"])
                      for t in who.manager.list_teammates(TEAM)}
            anchor = p.get_authority_anchor(who.root, who.hex, team_id)
            # The rest of the anchor record says when and how this device adopted it.
            return (anchor["anchor_public_key"], anchor["view_policy"]), people

        names = [n for n in self.records if int(n[1:]) <= int(upto[1:])]
        check(f"{cap(person)} has the records from {', '.join(names)}", all(self.has(person, n) for n in names))
        theirs, hers = facts(person), facts(self.alice)
        check("it has the same anchor as Alice", theirs[0] == hers[0])
        check("it has the same teammates and roles as Alice", theirs[1] == hers[1])

    def is_stuck(self, person, column=None):
        """The fetch must stop because the reader lacks C2, and change nothing."""
        before, mark = self.state(person), len(self.traffic.calls)
        with self.step(f"{cap(person)}'s Manager fetches Alice's Core"):
            try:
                anyio.run(person.manager.fetch_teammate_core, TEAM, self.alice.teammate_id)
                raise AssertionError("the fetch worked")
            except CorePublicationPendingError as exc:
                check("it stops because it can't open C2", (exc.reason, exc.missing_commit) == (TOO_OLD, self.cores["C2"]))
        check("nothing it had changed, parked refs included", self.state(person) == before)
        calls = self.traffic.calls[mark:]
        print(f"  ??  {amount(calls)}")
        if column:
            self.row[column] = f"stuck at C2: {amount(calls)}"

    def carol_is_gone(self, root):
        self.carol_leaves(root)
        harness("Carol's storage server stops too")
        self.carol.storage.close()

    def grow(self):
        """Publish more records. Only Alice acts."""
        first = len(self.sizes)
        for n in range(5, 5 + MORE):
            self.alice_signs(f"C{n}")
        commits = len(self.alice.manager._team_repo(TEAM)._run(["rev-list", "HEAD"]).stdout.split())
        print(f"  ??  bytes uploaded for each publication, C1 on: {self.sizes}")
        print(f"  ??  the last {MORE} uploaded {sum(self.sizes[first:]):,} bytes; Alice's Core now has {commits} commits")

    def report(self):
        print("\n| " + " | ".join((self.name, "Bob and Dave read Alice", *(self.row.get(c, "-") for c in COLUMNS))) + " |")


def alice_asks_again(run):
    """C3 is already stored the ordinary way, and Alice has nothing new to send."""
    alice = run.alice
    before = len(run.traffic.calls)
    with run.step("Alice's Manager publishes again, asking for full history"), full_history():
        outcome = anyio.run(alice.manager.push_team, TEAM)
    check("it sends and reads nothing, because its marker already names C3",
          outcome == "already_present" and len(run.traffic.calls) == before)

    async def direct():
        async with core_session(alice.manager) as (token, http):
            repo = alice.manager._team_repo(TEAM)
            store = SmallSeaStore(token, http)
            data, _etag = await store.get_latest_link()
            return await CodSync(AsyncRepo(repo.git_dir, repo.work_tree), store,
                                 verifier=ManagerCore(alice).verifier()).publish(
                full_history=True, refresh_link_uid=decode_link(data).link_id)

    mark = len(run.traffic.calls)
    with run.step("The harness asks Cod Sync directly, past the Manager's marker"):
        result = anyio.run(direct)
    wrote = objects(run.traffic.since(mark, "PutObject"))
    check("Cod Sync uploads C3 again, with its full history",
          result.disposition == "published" and len(wrote) == 3)
    print(f"  Uploading C3 again took {amount(wrote)}")
    for call in wrote:
        if call.key != "latest-link.yaml":
            run.owner_of[call.key] = "C3"
    run.inspect("C3", True)


def key_is_replaced(run, root):
    """Alice removes Dave before Bob has collected the sender key that opens C3."""
    alice, bob = run.alice, run.bob
    with run.step("Alice's Hub sends Bob her sender key; he doesn't collect it"):
        alice.watcher_pass()
    with run.step("Alice's Manager removes Dave"):
        outcome = alice.manager.remove_teammate(TEAM, run.dave.teammate_id)
    check("the removal gives Alice a new sender key", outcome["rotated_sender_device_key_id_hex"])
    run.alice_signs("C4")
    run.carol_is_gone(root)
    with run.step("Alice's Hub sends Bob her new sender key, and he collects it"):
        for person in (alice, bob):
            person.watcher_pass()
    check("Bob has Alice's sender key now", "alice" in bob.sender_key_owners())
    run.fetches(bob, "C4", "Bob gets C4", disposition="created")
    run.inspect("C4", True)
    run.report()


def one_team(name, root, monkeypatch, stack, traffic):
    run = before_c3(name, root, monkeypatch, stack, traffic, FreshChain, automatic=name.startswith("auto"))
    alice, bob, dave = run.alice, run.bob, run.dave
    skip = name.endswith("-skip")
    if name.startswith("auto"):
        check("C2 was an ordinary upload, because nobody had joined since Alice's last full one", run.sizes[1] < 10_000)
    print("  ??  Bob already has the records from: " + (", ".join(n for n in run.records if run.has(bob, n)) or "none"))
    held = signed_events(bob, bob.manager._team_repo(TEAM).head())
    hers = signed_events(alice, run.cores["C2"])
    print(f"  ??  Bob has {len(held & hers)} of the {len(hers)} signed events in C2")

    full = run.alice_signs("C3", full=name.startswith("fresh") or None) or name.startswith("auto")
    run.inspect("C3", full)
    if name == "auto-replaced":
        return key_is_replaced(run, root)
    readable = full
    if name == "auto-early":
        harness("Every Hub's watcher runs twice, and Alice's sends Bob her sender key")
        for _ in range(2):
            for person in traffic.people:
                person.watcher_pass()
        check("Bob has Alice's sender key now", "alice" in bob.sender_key_owners())
    run.carol_is_gone(root)
    harness("Alice closes her laptop; her storage stays up")

    if readable:
        run.fetches(bob, "C3", "Bob gets C3", disposition="created")
    else:
        run.is_stuck(bob, "Bob gets C3")
    if not skip:
        run.fetches(dave, "C3", "Dave gets C3")
        read = run.fetches(dave, "C3", "Dave fetches C3 again", disposition="unchanged")
        check("a second fetch downloads the latest bundle again", read == ["latest link", "C3 bundle"])

    if name == "late":
        harness("Alice opens her laptop")
        alice_asks_again(run)
        run.fetches(bob, "C3", "Bob gets C3", disposition="created")
        readable = True

    harness("Alice opens her laptop")
    full = run.alice_signs("C4")
    run.inspect("C4", full)
    harness("Alice closes her laptop; her storage stays up")
    if readable or full:
        run.fetches(bob, "C4", "Bob gets C4", disposition="advanced" if readable else "created")
    else:
        run.is_stuck(bob, "Bob gets C4")
    read = run.fetches(dave, "C4", "Dave gets C4")
    if name == "fresh-skip":
        check("Dave got from C1 to C4 without reading C2's link or bundle", not any(r.startswith("C2") for r in read))
    if name in ("ordinary", "always"):
        run.grow()
    run.report()


if __name__ == "__main__":
    main(__file__, RUNS, one_team, COLUMNS, "forge-fresh-chain")
