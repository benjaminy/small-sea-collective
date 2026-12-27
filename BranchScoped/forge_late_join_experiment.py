"""Can Bob read what Alice published before he joined, and keep up once Carol is gone?

Runs part 2 of forge-history-handoff.md.
Carol admits Alice, who publishes a signed history with two heads, A1 and A2.
Carol keeps the exact Git history. Only then does Bob join.
Alice publishes A3 on top of A2 after his key exchange.
Then Carol's computer and storage disappear, and Bob fetches A3 from Alice.
Four runs differ in what Bob got from Carol first:

    empty    nothing
    courier  nothing, but Bob's acceptance carried his prekey (see forge_early_keys_experiment.py)
    partial  Carol's copy of Alice's history, ending at A1
    exact    the same, ending at A2

Before Carol leaves, each run also tries the same thing with Alice's Core.

The measurements are observations, as in forge_independent_peers_experiment.py.
A run fails on a wrong commit, signer or byte, or an error it did not expect.

Run from the repository root with local MinIO installed:

    .venv/bin/python BranchScoped/forge_late_join_experiment.py

That runs all four side by side, each with its own team. Name one to run it alone.
"""
import contextlib
import json
import sqlite3
import tempfile

import anyio

from forge_early_keys_experiment import (
    CORE_REFUSALS, FORGE_REFUSALS, Peers, carol_leaves, only, without_prekey,
)
from forge_embedding_experiment import check, git, text
from forge_hub_restore_experiment import TEAM, add_person, harness, invite, join_up, relay_through_carol, start_team
from forge_independent_peers_experiment import main
from cod_sync.format import decode_link
from cod_sync.store import SmallSeaStore

RUNS = ("empty", "courier", "partial", "exact")
COLUMNS = ("Carol relayed Bob's Core", "Bob starts with", "Fresh chain", "A3", "Asked Alice for", "A4", "Receipt for A4",
           "Old Core events held", "Core predecessor held", "Core fetch")
CHAIN = "garden-notes"
KEPT = "alices-notes-kept-by-carol"


class LateJoin(Peers):
    columns = COLUMNS

    def __init__(self, *args):
        super().__init__(*args)
        self.pairs = ((self.bob, self.alice),)
        self.row = self.table["bob", "alice"]
        self.heads = {}  # "A1" and so on: (commit, {path: bytes}) as Alice published it

    # -- what Alice published ----------------------------------------------------

    def alice_publishes(self, name):
        files = {f"{self.alice.teammate_id}/{name}.txt": f"Run {self.id}: note {name}.\n".encode()}
        self.heads[name] = self.alice.forge.publish(CHAIN, files), files

    def named(self, commit):
        return next((name for name, (head, _files) in self.heads.items() if head == commit), commit[:12])

    def check_history(self, person, head, upto):
        """Compare a fetched history with the one Alice made: IDs, bytes and signer."""
        expected = [self.heads[f"A{n}"] for n in range(1, upto + 1)]
        repo = person.forge.repo(CHAIN)
        assert head == expected[-1][0], f"got {self.named(head)}"
        assert text(repo.git_dir, "rev-list", "--reverse", head).split() == [c for c, _ in expected]
        for commit, files in expected:
            assert git(repo.git_dir, "cat-file", "commit", commit) == git(
                self.alice.forge.repo(CHAIN).git_dir, "cat-file", "commit", commit)
            for path, data in files.items():
                assert person.forge.read(CHAIN, commit, path) == data, f"{path} differs"
        verdicts = person.forge.ask("verify_history", repo.git_dir, head)["commits"]
        assert {v["commit"] for v in verdicts} == {c for c, _ in expected}
        assert {(v["result"], v["teammate_id"]) for v in verdicts} == {("authorized", self.alice.teammate_id)}

    def pins(self, person):
        return {who: person.forge.repo(CHAIN).resolve_ref(f"refs/peers/{p.teammate_id}/main")
                for who, p in (("alice", self.alice), ("carol", self.carol))}

    # -- measuring -----------------------------------------------------------------

    def fetch_note(self, name, column, upto):
        """Bob fetches Alice's chain, and must get exactly the named head."""
        bob, alice = self.bob, self.alice

        def fetch():
            head = only(lambda: bob.forge.fetch(alice.teammate_id, CHAIN), FORGE_REFUSALS)
            self.check_history(bob, head, upto)
            return head, f"{name} and the history behind it, all signed by Alice"

        mark = len(self.traffic.calls)
        with self.step(f"Bob fetches {name} from Alice"):
            worked, _ = self.attempt(bob, alice, column, f"fetch {name}", fetch, expected_errors=tuple(FORGE_REFUSALS))
        calls = self.traffic.since(mark, "GetObject")
        assert {(c.hub, c.storage) for c in calls} == {("bob", "alice")}, "someone else took part"
        kinds = [c.key.removeprefix(f"{CHAIN}/").split("-")[0] for c in calls]
        return worked, f"{kinds.count('latest')} latest link, {kinds.count('B')} bundles, {kinds.count('L')} older links"


def core_predecessor(person):
    async def read():
        async with person.manager._hub_http() as http:
            session = await person.manager._hub_session(http, TEAM)
            data, _etag = await SmallSeaStore(session.token, http).get_latest_link()
            return decode_link(data).previous.head
    return anyio.run(read)


def forge_predecessor(person):
    async def read():
        async with person.forge.session() as (_session, http):
            data, _etag = await SmallSeaStore(person.forge.token, http, path_prefix=f"{CHAIN}/").get_latest_link()
            return decode_link(data).previous.head
    return anyio.run(read)


def alice_joins(root, traffic, carol, alice):
    invite(carol, alice)
    join_up(root, traffic)
    harness("Alice sends Carol her sender key and publishes Core; Carol takes it and passes it back")
    alice.watcher_pass()
    alice.push_core()
    published = alice.manager._last_published_head(TEAM)
    carol.watcher_pass()
    carol.take_core_from(alice)
    carol.push_core()
    alice.take_core_from(carol)
    for person in (alice, carol, alice):
        person.watcher_pass()
    check("Alice and Carol hold each other's sender keys",
          alice.sender_key_owners() == carol.sender_key_owners() == {"alice", "carol"})
    return published


def exchange_keys(run):
    """Alice learns Bob's prekey and forge route from his Core, and sends him her key. Carol only helps if she must."""
    carol, alice, bob = run.carol, run.alice, run.bob
    harness("Bob's Hub sends out his sender key, then his Manager publishes Core")
    bob.watcher_pass()
    bob.push_core()
    alice.watcher_pass()
    with run.step("Alice's Manager reads Bob's Core directly, before Carol has read it"):
        worked, _ = run.attempt(
            alice, bob, "Core", "fetch and integrate Core",
            lambda: (None, only(lambda: alice.take_core_from(bob), CORE_REFUSALS)),
            expected_errors=tuple(CORE_REFUSALS))
    alice.watcher_pass()
    bob.watcher_pass()
    run.row["Carol relayed Bob's Core"] = "no" if worked and "alice" in bob.sender_key_owners() else "yes"
    if run.row["Carol relayed Bob's Core"] == "yes":
        relay_through_carol(carol, alice, bob)
    check("Bob holds Alice's and Carol's sender keys, and Alice holds Bob's",
          {"alice", "carol"} <= bob.sender_key_owners() and "bob" in alice.sender_key_owners())
    check("Alice knows where Bob's forge stores its data", run.knows_route(alice, bob))


def signed_events(person, head):
    """Read event IDs and signed bytes from a specific Core commit without changing the checkout."""
    with tempfile.NamedTemporaryFile() as snapshot:
        person.manager._team_repo(TEAM).blob_at(head, "core.db", snapshot.name)
        with contextlib.closing(sqlite3.connect(f"file:{snapshot.name}?mode=ro", uri=True)) as db:
            return set(db.execute("SELECT event_id, encoded FROM constitution_event"))


def try_core(run, alices_core):
    """Bob's Manager reads a record that Alice signed after he joined."""
    carol, alice, bob = run.carol, run.alice, run.bob
    with run.step("Alice's Manager signs a new record and publishes Core"):
        run.sign_mode_record(alice)
    previous = core_predecessor(alice)
    check("it builds on the Core that Alice published before Bob joined", previous == alices_core)
    held = bob.manager._team_repo(TEAM).has_commit(previous)
    run.row["Core predecessor held"] = "yes" if held else "no"
    with run.step("Bob's Manager reads Alice's Core directly"):
        worked = run.fetch_core(bob, alice, "Core fetch")
        if worked:
            run.integrate(bob)
    got = run.signed["alice"] in run.mode_records(bob)
    check("Bob's Manager has the new record only if it could fetch Core", got == worked)
    parked = [h for h in carol.manager.list_core_source_heads(TEAM)
              if h.teammate_id == alice.teammate_id and h.head_sha == previous]
    print(f"  ??  Carol's Manager {'has' if parked else 'does not have'} that earlier Core parked as Alice's, "
          f"{'in' if parked and parked[0].contained_in_main else 'outside'} Carol's own main")


def give_copy(run, name):
    """Carol publishes one of Alice's heads under a new prefix, and Bob fetches it beside Alice's chain."""
    carol, bob = run.carol, run.bob
    head, _files = run.heads[name]
    with run.step(f"Carol publishes her exact copy of Alice's history, ending at {name}, under a new prefix"):
        repo = carol.forge.repo(CHAIN)
        repo.checkout_branch("main", head)
        anyio.run(carol.forge._publish, KEPT, repo)
    with run.step("Bob fetches Carol's copy into the repository that will receive Alice's chain"):
        repo = bob.forge.repo(CHAIN)
        anyio.run(bob.forge._fetch, carol.teammate_id, KEPT, repo, f"refs/peers/{carol.teammate_id}/main")
    run.check_history(bob, run.pins(bob)["carol"], int(name[1]))
    check(f"Bob holds Alice's original commits up to {name}, with her signatures, under Carol's ref only",
          run.pins(bob) == {"alice": None, "carol": head})


def one_team(name, root, monkeypatch, stack, traffic):
    carol, alice = start_team(root, monkeypatch, stack, traffic, names=("carol", "alice"))
    alices_core = alice_joins(root, traffic, carol, alice)

    bob = add_person("bob", root, monkeypatch, stack, traffic)  # a home and a Hub, but not yet on the team
    run = LateJoin(name, traffic, carol, alice, bob)
    for note in ("A1", "A2"):
        with run.step(f"Alice publishes {note}, and Carol fetches it"):
            run.alice_publishes(note)
            run.check_history(carol, carol.forge.fetch(alice.teammate_id, CHAIN), int(note[1]))
    print("  ??  " + ", ".join(f"{n} is {head[:12]}" for n, (head, _) in run.heads.items())
          + f"; Alice's published Core is {alices_core[:12]}")

    print("\nBob joins")
    if name == "courier":
        invite(carol, bob)
    else:
        invite(carol, bob, export=without_prekey)
    join_up(root, traffic)
    # Compare before Bob can learn more from Alice through sender-key exchange.
    old = signed_events(alice, alices_core)
    check("Alice's pre-admission Core contains signed events", bool(old))
    for person in (carol, bob):
        events = signed_events(person, person.manager._team_repo(TEAM).head())
        check(f"{person.name.capitalize()}'s main holds {len(events & old)} of Alice's {len(old)} old events byte for byte",
              old <= events)
    run.row["Old Core events held"] = f"{len(old)} of {len(old)}"
    exchange_keys(run)
    run.holdings("after Bob's key exchange")
    notes = bob.forge.repo(CHAIN)
    check("Bob's forge has neither A1 nor A2", not any(notes.has_commit(run.heads[n][0]) for n in ("A1", "A2")))
    core = text(alice.manager._team_repo(TEAM).git_dir, "rev-list", alices_core).split()
    held = [c for c in core if bob.manager._team_repo(TEAM).has_commit(c)]
    print(f"  ??  Bob's Manager holds {len(held)} of the {len(core)} commits in the Core that Alice published before he joined")
    print(f"        the ones it lacks: {'; '.join(text(alice.manager._team_repo(TEAM).git_dir, 'log', '-1', '--format=%s', c) for c in core if c not in held)}")

    with run.step("Alice publishes A3 on the same chain, and one note on a new chain"):
        run.alice_publishes("A3")
        run.chain = f"fresh-{run.id}"
        fresh = {f"{alice.teammate_id}/fresh.txt": b"The gate code has not changed.\n"}
        run.expected["alice"] = alice.forge.publish(run.chain, fresh), fresh
    check("A3 builds directly on A2", forge_predecessor(alice) == run.heads["A2"][0])
    with run.step("Bob reads the new chain"):
        # This raises if the route, key or signing authority is missing, before anything is blamed on history.
        head = run.read_exactly(bob, alice)
    check("Bob can read and verify a chain that Alice started after he joined", head == run.expected["alice"][0])
    run.row["Fresh chain"] = "yes"

    try_core(run, alices_core)
    run.row["Bob starts with"] = {"partial": "A1", "exact": "A2"}.get(name, "nothing")
    if name in ("partial", "exact"):
        give_copy(run, run.row["Bob starts with"])
        check("Bob lacks A2 before he asks Alice for A3" if name == "partial" else "Bob holds A2",
              notes.has_commit(run.heads["A2"][0]) == (name == "exact"))

    monkeypatch.setenv("AWS_MAX_ATTEMPTS", "1")  # a dead server is asked once, to keep the run short
    carol_leaves(root, run)

    before = run.pins(bob)
    worked, run.row["Asked Alice for"] = run.fetch_note("A3", "A3", 3)
    if not worked:
        run.rounds(1, "before a retry")
        worked, _ = run.fetch_note("A3", "A3", 3)
    if not worked:
        check("Alice's ref in Bob's forge did not move, and A3 was not imported",
              run.pins(bob) == before and before["alice"] is None and not notes.has_commit(run.heads["A3"][0]))
        run.row["A4"] = run.row["Receipt for A4"] = "not reached"
    else:
        with run.step("Alice publishes A4"):
            run.alice_publishes("A4")
        worked, _ = run.fetch_note("A4", "A4", 4)
        if worked:
            receipt_for(run, "A4")
    if before["carol"]:
        run.check_history(bob, run.pins(bob)["carol"], int(run.row["Bob starts with"][1]))
        check("Bob still has Carol's copy, intact", run.pins(bob)["carol"] == before["carol"])
    run.messages(alice)
    run.report()


def receipt_for(run, name):
    alice, bob = run.alice, run.bob
    run.chain = f"receipts-{run.id}"
    published, _ = run.heads[name]
    received = run.pins(bob)["alice"]
    path = f"{bob.teammate_id}/{received}.json"
    data = json.dumps({"received_commit": received}).encode()
    with run.step(f"Bob's device signs a receipt for {received[:12]}, and Alice looks for it"):
        run.expected["bob"] = bob.forge.publish(run.chain, {path: data}), {path: data}

        def check_receipt():
            head = only(lambda: run.read_exactly(alice, bob), FORGE_REFUSALS)
            receipt = json.loads(alice.forge.read(run.chain, head, path))
            assert receipt == {"received_commit": published}, receipt
            return head, f"signed by Bob, naming {name}"

        worked, _ = run.attempt(alice, bob, "receipt", "fetch the receipt", check_receipt,
                                expected_errors=tuple(FORGE_REFUSALS))
    run.row[f"Receipt for {name}"] = run.table["alice", "bob"]["receipt"] if not worked else "yes"


if __name__ == "__main__":
    main(__file__, RUNS, one_team, COLUMNS, "forge-late-join")
