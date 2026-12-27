"""Can Alice and Bob read each other's Core if their acceptances carry their prekeys?

Runs part 1 of forge-history-handoff.md.
Carol admits Alice and Bob and passes on both admissions.
Then her computer and her storage disappear, before either invitee has published Core.
Four runs differ in what the acceptances carried and in what Alice and Bob do first:

    baseline  acceptances without prekeys; each Hub's watcher runs, then its owner publishes Core
    before    acceptances with prekeys; both watchers run twice, then both publish Core
    after     acceptances with prekeys; both publish Core, then the watchers run
    app-first Alice publishes a forge note before Core or any watcher pass

The Manager now puts the prekey in the acceptance; the harness takes it out for baseline.

The measurements are observations, as in forge_independent_peers_experiment.py.
A run fails on a wrong commit, signer or byte, or an error it did not expect.

Run from the repository root with local MinIO installed:

    .venv/bin/python BranchScoped/forge_early_keys_experiment.py

That runs all four side by side, each with its own team. Name one to run it alone.
"""
import json

import anyio

from forge_embedding_experiment import check
from forge_hub_restore_experiment import (
    APP, TEAM, harness, invite, join_up, start_team, switch_off,
)
from forge_independent_peers_experiment import Run, cap, main
from cod_sync.store import PeerStorageUnknownError, PublicationPendingError
from small_sea_hub.crypto import deserialize_group_message
from small_sea_manager import provisioning as p
from small_sea_manager.manager import (
    CorePublicationPendingError, PeerSenderKeyUnavailableError as CoreKeyUnavailable,
)
from test_support import accept_and_export

RUNS = ("baseline", "before", "after", "app-first")
COLUMNS = ("Prekey before first push", "Reader holds key before writer pushes", "Key opens from", "First Core fetch", "First Core integration",
           "Forge route", "First note", "Signed receipt", "New Core fetch", "New Core integration", "New signed record",
           "Second note")


# -- the harness ---------------------------------------------------------------


def stored_bundle(person, device_key_id):
    engine = p._sqlite_engine(p._team_db_path(person.root, person.hex, TEAM))
    try:
        with engine.connect() as conn:
            row = conn.exec_driver_sql("SELECT prekey_bundle_json FROM device_prekey_bundle WHERE device_key_id = ?",
                                       (device_key_id,)).fetchone()
            return row and row[0]
    finally:
        engine.dispose()


def without_prekey(manager, invitation):
    """An acceptance as it was before the Manager put the invitee's prekey in it."""
    return p._tokenize({**p._untokenize(accept_and_export(manager, invitation)), "prekey_bundle": None})


def only(act, expected):
    """Run act. Let an expected refusal through only if its reason is the expected one."""
    try:
        return act()
    except tuple(expected) as exc:
        wanted = next(reason for kind, reason in expected.items() if isinstance(exc, kind))
        assert wanted in (None, getattr(exc, "reason", None)), f"unexpected refusal: {exc}"
        raise


# The refusals these experiments measure, each with the reason it must give, if its type gives several.
CORE_REFUSALS = {CoreKeyUnavailable: None, CorePublicationPendingError: "published_before_sender_key"}
FORGE_REFUSALS = {PeerStorageUnknownError: None, PublicationPendingError: "published_before_sender_key"}


class Peers(Run):
    """The shared measurements, plus one signed Core record per writer and no new apps."""

    columns = COLUMNS
    trace_successes = True

    def __init__(self, *args):
        super().__init__(*args)
        self.storage_gone = True

    def attempt(self, reader, writer, column, operation, act, *, expected_errors=()):
        mark = len(self.traffic.calls)
        worked, value = super().attempt(reader, writer, column, operation, act, expected_errors=expected_errors)
        if not worked:
            # A failed fetch stops at the last object it asked for.
            reads = [c for c in self.traffic.since(mark, "GetObject") if c.size is not None]
            last = self.envelope(reads[-1].storage, reads[-1].key) if reads else None
            self.table[reader.name, writer.name][column] += f" at message {last[0]}" if last else ""
        return worked, value

    def fetch_core(self, reader, writer, column):
        """Fetch the writer's Core straight from their storage. Integrate nothing."""
        return self.attempt(
            reader, writer, column, "fetch Core",
            lambda: (None, only(lambda: anyio.run(reader.manager.fetch_teammate_core, TEAM, writer.teammate_id),
                                CORE_REFUSALS).disposition),
            expected_errors=tuple(CORE_REFUSALS))[0]

    def take_core(self, prefix):
        """Fetch and integrate Core in both directions, recording the two apart."""
        def measure(reader, writer):
            self.table[reader.name, writer.name][f"{prefix} Core integration"] = "not reached"
            with self.step(f"{cap(reader)}'s Manager reads {cap(writer)}'s Core directly"):
                worked = self.fetch_core(reader, writer, f"{prefix} Core fetch")
                if worked:
                    self.attempt(reader, writer, f"{prefix} Core integration", "integrate Core",
                                 lambda: (None, self.integrate(reader)))
            return worked
        self.both_ways(f"{prefix} Core fetch", measure)

    def knows_route(self, reader, writer, app=APP):
        """Whether the reader's Core lists the writer's storage for an app."""
        engine = p._sqlite_engine(p._team_db_path(reader.root, reader.hex, TEAM))
        try:
            with engine.connect() as conn:
                return conn.exec_driver_sql(
                    "SELECT 1 FROM teammate_berth_storage_announcement s JOIN team_app_berth b ON b.id = s.berth_id "
                    "JOIN app a ON a.id = b.app_id WHERE a.name = ? AND s.teammate_id = ?",
                    (app, bytes.fromhex(writer.teammate_id))).fetchone() is not None
        finally:
            engine.dispose()

    def sign_mode_record(self, writer):
        """Restate the writer's own forge role. It changes nothing, but its signed record travels."""
        (berth,) = [b for b, name in self.berth_names(writer) if name == APP]
        self.signed[writer.name] = p.set_teammate_integration_mode(
            writer.root, writer.hex, TEAM, writer.teammate_id, berth, "automatic")
        writer.push_core()

    def messages(self, person):
        """Print every message this device encrypted, in the order its sender key counts."""
        names = dict(self.berth_names(person))
        print(f"  ??  Everything {cap(person)}'s device encrypted")
        for call in self.traffic.since(0, "PutObject"):
            if call.hub == person.name and b"small-sea/group-publication/1" in call.body:
                message = deserialize_group_message(call.body)
                print(f"        message {message.iteration}: {names[json.loads(message.context)[3]]} {call.key}")


def carol_leaves(root, run):
    harness("Carol's computer goes away and her storage server stops")
    switch_off(root, run.carol)
    run.carol.storage.close()
    run.cutoff = len(run.traffic.calls)


def one_team(name, root, monkeypatch, stack, traffic):
    carol, alice, bob = start_team(root, monkeypatch, stack, traffic)
    for person in (alice, bob):
        if name == "baseline":
            invite(carol, person, export=without_prekey)
        else:
            invite(carol, person)
    join_up(root, traffic)
    run = Peers(name, traffic, carol, alice, bob)
    both = (alice, bob)

    def sent_keys():
        return [f"{c.hub}: {c.key}" for c in traffic.since(0, "PutObject")
                if c.hub in ("alice", "bob") and c.key.startswith("runtime/redistribution/")]

    encrypted = [f"{c.hub}: {c.key}" for c in traffic.since(0, "PutObject")
                 if c.hub in ("alice", "bob") and b"small-sea/group-publication/1" in c.body]
    check("neither invitee has encrypted anything or sent anyone a sender key yet", not encrypted and not sent_keys())
    for reader, writer in run.pairs:
        check(f"{cap(reader)}'s Core lists the storage of {cap(writer)}'s Core", run.knows_route(reader, writer, "SmallSeaCollectiveCore"))
        has = stored_bundle(reader, writer.device_key_id()) is not None
        run.table[reader.name, writer.name]["Prekey before first push"] = "yes" if has else "no"
    run.holdings("when Carol leaves")
    monkeypatch.setenv("AWS_MAX_ATTEMPTS", "1")  # a dead server is asked once, to keep the run short
    carol_leaves(root, run)

    if name == "app-first":
        early_head = alice.forge.publish("early", {"note": b"before Core"})
        check("Alice published her note before sending any key", not sent_keys())
    if name == "before":
        run.rounds(2, "before either publishes Core")
    if name == "after":
        check("still no sender key sent", not sent_keys())
    for writer, reader in ((alice, bob), (bob, alice)):
        if name == "baseline":
            run.watch(writer, "before publishing Core")
        with run.step(f"{cap(writer)}'s Manager publishes Core for the first time"):
            held = writer.name in reader.sender_key_owners()
            run.table[reader.name, writer.name]["Reader holds key before writer pushes"] = "yes" if held else "no"
            writer.push_core()
    if name != "before":
        run.rounds(2, "after both published Core")
    run.holdings("before reading the other's Core", both)
    for reader, writer in run.pairs:
        first = run.opens_from(reader).get(writer.name)
        run.table[reader.name, writer.name]["Key opens from"] = "no key" if first is None else f"message {first}"

    run.take_core("First")
    if name == "app-first":
        check("Bob can read the note Alice published before Core",
              bob.forge.fetch(alice.teammate_id, "early") == early_head
              and bob.forge.read("early", early_head, "note") == b"before Core")
        second = alice.forge.publish("early", {"note": b"after Core"})
        check("Bob can follow the same chain", bob.forge.fetch(alice.teammate_id, "early") == second)
    for reader, writer in run.pairs:
        run.table[reader.name, writer.name]["Forge route"] = "yes" if run.knows_route(reader, writer) else "no"
    run.replies(run.notes(1, "First note", rounds=1))
    for writer in both:
        with run.step(f"{cap(writer)}'s Manager signs a new record and publishes Core"):
            run.sign_mode_record(writer)
    run.take_core("New")
    for reader, writer in run.pairs:
        got = run.signed[writer.name] in run.mode_records(reader)
        run.table[reader.name, writer.name]["New signed record"] = "yes" if got else "no"
    run.notes(2, "Second note", rounds=0)
    for person in both:
        run.messages(person)
    run.report()


if __name__ == "__main__":
    main(__file__, RUNS, one_team, COLUMNS, "forge-early-keys")
