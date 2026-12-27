"""Can Alice publish Core before the upload carrying her sender key for Bob gets through?

Runs forge-delayed-delivery.md.
Carol admits Alice and Bob, whose acceptances carry their prekeys, and then her
computer and storage disappear.
Bob's Hub sends Alice his sender key and he publishes Core, as in the working case.
Six cases differ in how far Alice's sender key for Bob gets before she publishes Core:

    delivered    her Hub prepares and uploads it, and Bob's Hub collects it
    uncollected  uploaded, not collected; Bob collects it while Alice's computer is away
    failed       prepared, but the upload fails; uploads work again afterwards
    later-work   the same, and then her Manager reads Bob's Core, as it ordinarily would
    restart      prepared, but the upload fails; her Hub restarts before the next attempt
    late         her Hub prepares nothing for Bob until she has published

Only the upload of Alice's distribution for Bob is made to fail. The Hub sees an
ordinary unsuccessful answer, and no request leaves for her storage.

The measurements are observations, as in forge_independent_peers_experiment.py.
A run fails on a wrong commit, signer or byte, an early delivery, or an error it did not expect.

Run from the repository root with local MinIO installed:

    .venv/bin/python BranchScoped/forge_delayed_delivery_experiment.py

That runs all six side by side, each with its own team. Name one to run it alone.
"""
import contextlib
import json
import sqlite3
from types import SimpleNamespace

import anyio

from forge_early_keys_experiment import Peers, carol_leaves
from forge_embedding_experiment import check
from forge_hub_restore_experiment import TEAM, harness, invite, join_up, start_team
from forge_independent_peers_experiment import cap, main
from small_sea_hub.crypto import deserialize_group_message
from small_sea_manager import provisioning as p
from small_sea_manager.manager import TeamManager

RUNS = ("delivered", "uncollected", "failed", "later-work", "restart", "late")
HELD = ("failed", "later-work", "restart")
COLUMNS = ("Preparation starts at", "Uploaded before push", "Collected before push", "Core while upload fails",
           "Natural retry", "Retry after reading Bob's Core", "Forced retry", "Bob's key opens from", "First unreadable object", "Original Core",
           "Next Core record", "Forge note", "Receipt from Bob", "Bob to Alice", "Distribution bytes")


class Delivery(Peers):
    """Watches, and can hold back, the one upload that carries Alice's sender key to Bob."""

    columns = COLUMNS

    def __init__(self, *args):
        super().__init__(*args)
        self.row = self.table["bob", "alice"]
        self.held = False
        self.attempts, self.preparations = [], []
        self.path = p.runtime_redistribution_artifact_path(self.bob.device_key_id(), self.alice.device_key_id())

    def watch_uploads(self):
        """Wrap this Hub's upload. A restarted Hub has a new backend, so it is wrapped again."""
        backend = self.alice.backend
        upload = backend.upload_runtime_artifact

        def wrapped(session_hex, path, data, expected_etag=None):
            if path != self.path:
                return upload(session_hex, path, data, expected_etag)
            held = self.held
            result = (False, None, "simulated upload failure") if held else upload(session_hex, path, data, expected_etag)
            self.attempts.append(SimpleNamespace(session=backend._lookup_session(session_hex).app_name, ok=result[0]))
            print(f"  ??  Alice's Hub tried to upload her sender key for Bob from its {self.attempts[-1].session} session: "
                  + ("uploaded" if result[0] else result[2]))
            return result

        backend.upload_runtime_artifact = wrapped

    def watch_preparations(self, monkeypatch):
        prepare = p.redistribute_sender_key

        def wrapped(root_dir, participant_hex, team_name, target_device_key_ids=None):
            result = prepare(root_dir, participant_hex, team_name, target_device_key_ids)
            if participant_hex == self.alice.hex and any(a["artifact_path"] == self.path for a in result["artifacts"]):
                self.preparations.append(self.sender_state())
                print(f"  ??  Alice's Hub prepared a distribution for Bob: {self.describe(self.preparations[-1])}")
            return result

        monkeypatch.setattr(p, "redistribute_sender_key", wrapped)

    def sender_state(self):
        """Alice's own sender key counts and her delivery records for Bob, without any keys."""
        alice, target = self.alice, self.bob.device_key_id()
        with contextlib.closing(sqlite3.connect(p.device_local_db_path(alice.root, alice.hex))) as db:
            ((chain, following, kept),) = db.execute("SELECT chain_id, iteration, skipped_message_keys FROM team_sender_key")
            start = db.execute("SELECT first_iteration FROM redistribution_start "
                               "WHERE sender_chain_id = ? AND target_device_key_id = ?", (chain, target)).fetchone()
            delivered = db.execute("SELECT 1 FROM redistribution_delivery "
                                   "WHERE sender_chain_id = ? AND target_device_key_id = ?", (chain, target)).fetchone()
        return SimpleNamespace(chain=chain, next=following, kept=sorted(map(int, json.loads(kept))),
                               start=start and start[0], delivered=delivered is not None)

    @staticmethod
    def describe(state):
        return (f"next message {state.next}, keys kept for messages {state.kept}, "
                f"start saved for Bob {'none' if state.start is None else state.start}, "
                f"{'marked' if state.delivered else 'not marked'} delivered")

    def show(self, when):
        state = self.sender_state()
        print(f"  ??  Alice's device {when}: {self.describe(state)}")
        return state

    def bob_has_key(self):
        return "alice" in self.bob.sender_key_owners()

    def show_revisions(self):
        """Whether each session's watcher has any reason to look at Core again."""
        state = self.alice.hub.app.state
        now = self.alice.hub._team_db_revision(p._team_db_path(self.alice.root, self.alice.hex, TEAM))
        seen = [s["team_db_revision"] for s in getattr(state, "watched_sessions", {}).values() if not s["watch_self_only"]]
        print(f"  ??  {sum(r == now for r in seen)} of Alice's {len(seen)} watched team sessions have already seen this Core database")

    def alices_uploads(self, mark):
        return [c for c in self.traffic.since(mark, "PutObject") if c.hub == "alice"]

    def first_unreadable(self):
        """The oldest of Alice's first three objects that Bob's key cannot open."""
        first = self.opens_from(self.bob).get("alice")
        for number, key in self.first_objects:
            if first is None or number < first:
                return f"{ {'B': 'bundle', 'L': 'link'}.get(key[0], 'latest link')} (message {number})"
        return "none"

    def read_original(self, column):
        """Bob's Manager fetches Alice's first Core from her storage, and must get exactly that head."""
        with self.step("Bob's Manager reads Alice's first Core directly"):
            worked = self.fetch_core(self.bob, self.alice, column)
            heads = [h.head_sha for h in self.bob.manager.list_core_source_heads(TEAM) if h.teammate_id == self.alice.teammate_id]
            assert heads == ([self.original] if worked else []), heads
            print(f"  ??  Bob's pin for Alice's Core is {heads[0][:12] if heads else 'not set'}")
        return worked

    def integrated(self, person, column, writer):
        return self.attempt(person, writer, column, "integrate Core", lambda: (None, self.integrate(person)))[0]

    def next_record(self, reader, writer, column):
        """The writer signs a record and publishes Core. The reader must end up with that record, or a refusal."""
        with self.step(f"{cap(writer)}'s Manager signs a new record and publishes Core; {cap(reader)}'s Manager reads it"):
            self.sign_mode_record(writer)
            worked = self.fetch_core(reader, writer, column) and self.integrated(reader, "integration", writer)
            check(f"{cap(reader)}'s Manager has the exact new record only if it could read Core",
                  (self.signed[writer.name] in self.mode_records(reader)) == worked)
        return worked

    def report(self):
        self.check_cutoff()
        row = self.row
        print()
        print(f"| {self.name} | {cap(self.bob)} reads {cap(self.alice)} | "
              + " | ".join(row.get(column, "-") for column in COLUMNS) + " |")


def keep_core_sessions(people):
    """Each Manager keeps one Core session, as the real one does after the PIN.

    Without this a test Manager opens a session for every call, and the Hub's
    watcher treats each new session as a reason to look at Core again.
    """
    for person in people:
        async def open_one():
            async with person.manager._hub_http() as http:
                return (await person.manager._hub_session(http, TEAM)).token
        person.manager.set_session(TEAM, anyio.run(open_one))


def restart_hub(run):
    alice = run.alice
    token = alice.manager._sessions[TEAM, "encrypted"]
    alice.http.close()
    alice.start_hub()
    alice.manager = TeamManager(alice.root, alice.hex, _http_client=alice.http)
    alice.manager.set_session(TEAM, token)
    alice.forge.hub = alice.http
    run.watch_uploads()


def one_team(name, root, monkeypatch, stack, traffic):
    carol, alice, bob = start_team(root, monkeypatch, stack, traffic)
    for person in (alice, bob):
        invite(carol, person)
    join_up(root, traffic)
    run = Delivery(name, traffic, carol, alice, bob)
    row = run.row
    run.watch_uploads()
    run.watch_preparations(monkeypatch)
    keep_core_sessions((alice, bob))
    for reader, writer in run.pairs:
        check(f"{cap(reader)}'s Core lists the storage of {cap(writer)}'s Core",
              run.knows_route(reader, writer, "SmallSeaCollectiveCore"))
    monkeypatch.setenv("AWS_MAX_ATTEMPTS", "1")  # a dead server is asked once, to keep the run short
    carol_leaves(root, run)

    run.watch(bob, "Bob sends Alice his sender key")
    with run.step("Bob's Manager publishes Core for the first time"):
        bob.push_core()

    # -- before Alice publishes ------------------------------------------------
    if name in HELD:
        run.held = True
        print("  --  From here every upload of Alice's sender key for Bob fails")
    if name != "late":
        run.watch(alice, "before publishing Core")
    if name == "delivered":
        run.watch(bob, "before Alice publishes Core")
    before = run.show("before publishing Core")
    in_storage = [c for c in run.alices_uploads(0) if c.key == run.path]
    check("nothing Alice's device encrypted has moved her sender key on", before.next == 0 and not before.kept)
    row["Preparation starts at"] = "none" if before.start is None else f"message {before.start}"
    row["Uploaded before push"] = "yes" if in_storage else "no"
    row["Collected before push"] = "yes" if run.bob_has_key() else "no"
    check("Alice's Hub prepared and uploaded exactly what this case calls for",
          (before.start is not None) == (name != "late")
          and bool(in_storage) == before.delivered == (name in ("delivered", "uncollected"))
          and run.bob_has_key() == (name == "delivered"))

    mark = len(traffic.calls)
    with run.step("Alice's Manager publishes Core for the first time"):
        alice.push_core()
    run.original = alice.manager._last_published_head(TEAM)
    sent = [(deserialize_group_message(c.body).iteration, c.key) for c in run.alices_uploads(mark)
            if b"small-sea/group-publication/1" in c.body]
    run.first_objects = sorted(sent)
    print(f"  ??  Alice published {run.original[:12]} as " + ", ".join(f"message {n}: {key}" for n, key in run.first_objects))
    check("it took messages 0, 1 and 2", [n for n, _ in run.first_objects] == [0, 1, 2])
    run.show("after publishing Core")

    if name in HELD:
        check("Bob cannot read Alice's first Core while the upload fails", not run.read_original("Core while upload fails"))
        check("asking did not get Bob a key", not run.bob_has_key())

    # -- the handoff -------------------------------------------------------------
    if name == "restart":
        with run.step("Alice's Hub stops, and starts again on the same home"):
            state = run.sender_state()
            restart_hub(run)
            check("her saved start, message number and kept keys are the same after the restart",
                  run.show("after the restart") == state)
    run.held = False
    after_release = len(run.attempts)
    if name in HELD:
        print("  --  Uploads of Alice's sender key for Bob work again")
        run.show_revisions()
    alice_away = len(traffic.calls)
    if name == "uncollected":
        harness("Alice's laptop is closed; her storage stays up")
        for _ in range(2):
            run.watch(bob, "while Alice is away")
    else:
        run.rounds(2, "after Alice published Core")
    retried = run.attempts[after_release:]
    if name in HELD:
        row["Natural retry"] = "yes" if retried else "no"
    if name == "later-work":
        with run.step("Alice's Manager reads Bob's first Core and integrates it, as it ordinarily would"):
            assert run.fetch_core(alice, bob, "First Core") and run.integrated(alice, "First Core integration", bob)
        run.show_revisions()
        run.rounds(2, "after Alice read Bob's Core")
        row["Retry after reading Bob's Core"] = "yes" if run.attempts[after_release:] else "no"
    if name in HELD and not run.attempts[after_release:]:
        run.read_original("Original Core")
        with run.step("DIAGNOSTIC: the harness makes Alice's Hub reconcile once, although Core has not changed"):
            token = alice.manager._sessions[TEAM, "encrypted"]
            alice.hub.app.state.watched_sessions[token]["team_db_revision"] = None
            anyio.run(alice.hub._run_runtime_reconciliation_for_session, alice.hub.app, token)
        row["Forced retry"] = "uploaded" if run.attempts[-1].ok else "failed"
        run.watch(bob, "after the forced retry")
    run.show("after the handoff")
    first = run.opens_from(bob).get("alice")
    row["Bob's key opens from"] = "no key" if first is None else f"message {first}"
    row["First unreadable object"] = run.first_unreadable()

    # -- the Core she published at the start -----------------------------------------
    original = run.read_original("Original Core")
    if original:
        original = run.integrated(bob, "Original Core", alice)
        check("Bob's Manager now lists the storage of Alice's forge", run.knows_route(bob, alice))
    encrypted = [c.key for c in run.alices_uploads(mark) if b"small-sea/group-publication/1" in c.body]
    check("Alice has published nothing else since", len(encrypted) == 3)
    if name == "uncollected":
        check("Alice's Hub made no storage call from her publication to Bob's integration",
              not [c for c in traffic.calls[alice_away:] if c.hub == "alice"])
        harness("Alice opens her laptop again")

    # -- carrying on -------------------------------------------------------------------
    run.watch(alice, "before carrying on")
    with run.step("Alice's Manager reads Bob's first Core directly"):
        reverse = run.fetch_core(alice, bob, "First Core") and run.integrated(alice, "First Core integration", bob)
    row["Next Core record"] = "no"
    if run.next_record(bob, alice, "next Core"):
        row["Next Core record"] = "yes"
    reverse = run.next_record(alice, bob, "next Core") and reverse
    received = run.notes(1, "Forge note", rounds=0)
    run.replies(received)
    row["Receipt from Bob"] = row.pop("Signed receipt")
    reverse = reverse and (alice, bob) in received
    back = run.table["alice", "bob"]["Signed receipt"]
    row["Bob to Alice"] = ("Core, record and note read" if reverse else "failed") + (
        ", receipt read" if back == "yes" else f", receipt {back}")
    sizes = [c.size for c in run.alices_uploads(0) if c.key == run.path]
    fetched = [c.size for c in traffic.since(0, "GetObject") if (c.hub, c.key) == ("bob", run.path) and c.size is not None]
    row["Distribution bytes"] = f"{sum(sizes)} up, {sum(fetched)} down"
    check("Bob holds a key only if a distribution reached Alice's storage", bool(sizes) == run.bob_has_key())
    print(f"  ??  {len(run.preparations)} preparations, {len(run.attempts)} upload attempts, "
          f"{sum(not a.ok for a in run.attempts)} of them failed on purpose")
    run.messages(alice)
    run.report()


if __name__ == "__main__":
    main(__file__, RUNS, one_team, COLUMNS, "forge-delayed-delivery")
