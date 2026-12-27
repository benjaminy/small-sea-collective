"""Can Alice and Bob keep working after Carol, who invited them both, disappears?

Runs forge-independent-peers.md.
Four runs differ in when Carol last helps and in what is left of her afterwards:

    control  she passes on both Cores and stays available
    early    she disappears, with her storage, before she reads either Core
    laptop   she passes on both Cores, then her computer goes away
    gone     the same, and her storage goes away too

In each, Alice and Bob exchange signed notes and replies, then each changes Core
and tries to read the other's, then they exchange notes again.
There are two changes to Core. Each turns on a new app, which is what the club
would do. Each also signs a record restating their own role in the forge, which
changes nothing but does travel: integrating a teammate's Core copies signed records.

The measurements are observations: a run finishes and reports a note or a Core
that did not arrive. It exits nonzero only if the setup or one of the
harness's own checks fails, and then keeps the three homes.

Run from the repository root with local MinIO installed:

    .venv/bin/python BranchScoped/forge_independent_peers_experiment.py

That runs all four side by side, each with its own team. Name one to run it alone.
"""
import collections
import contextlib
import json
import logging
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import uuid

import anyio
import pytest

from forge_embedding_experiment import check, checks
from forge_hub_restore_experiment import (
    APP, TEAM, Traffic, admit_team, harness, relay_through_carol, switch_off,
)
from cod_sync.store import PeerSenderKeyUnavailableError, PeerStorageUnknownError
from small_sea_manager.manager import CorePublicationPendingError, PeerSenderKeyUnavailableError as CoreKeyUnavailable
from small_sea_hub.crypto import deserialize_group_message
from small_sea_manager import provisioning

RUNS = ("control", "early", "laptop", "gone")
COLUMNS = ("First note", "Signed receipt", "Writer turned on app", "Core fetch", "Integration", "Signed record seen",
           "New app seen", "Second note", "Relay: signed record", "Relay: new app")
PLANTING_LIST = b"beans: bed 1\nsquash: bed 2\n"


def cap(person):
    return person.name.capitalize()


class Run:
    """One team, its measurements and the storage traffic behind each step."""

    columns = COLUMNS
    trace_successes = False

    def __init__(self, name, traffic, carol, alice, bob):
        self.name, self.traffic = name, traffic
        self.carol, self.alice, self.bob = carol, alice, bob
        self.id = uuid.uuid4().hex[:8]
        self.chain = f"notes-{self.id}"
        self.pairs = ((alice, bob), (bob, alice))  # (reader, writer)
        self.table = collections.defaultdict(dict)  # (reader, writer) names: {column: result}
        self.expected = {}  # what each writer published: (head, {path: bytes})
        self.cutoff = None
        self.storage_gone = name in ("early", "gone")
        self.apps, self.signed = {}, {}  # by writer's name

    # -- traffic -----------------------------------------------------------------

    @contextlib.contextmanager
    def step(self, title):
        print(f"\n{title}")
        mark = len(self.traffic.calls)
        try:
            yield
        finally:
            # Only GetObject calls record a missing answer.
            counts = collections.Counter(
                (c.hub, c.storage, "write" if c.operation == "PutObject" else "read" if c.size is not None else "failed read")
                for c in self.traffic.calls[mark:])
            for (hub, storage, kind), n in sorted(counts.items()):
                print(f"  >>  {hub}'s Hub -> {storage}'s storage: {n} {kind}{'s' if n > 1 else ''}")

    def envelope(self, storage, key):
        """The readable header of the last object written to this key: (iteration, berth)."""
        body = [c.body for c in self.traffic.calls
                if (c.operation, c.storage, c.key) == ("PutObject", storage, key)][-1]
        if b"small-sea/group-publication/1" not in body:
            return None
        message = deserialize_group_message(body)
        return message.iteration, json.loads(message.context)[3]

    def trace(self, mark):
        """Print each object read since mark, and return (key, storage, answered, message number)."""
        reads = []
        for call in self.traffic.since(mark, "GetObject"):
            answered = call.size is not None
            found = self.envelope(call.storage, call.key) if answered else None
            reads.append((call.key, call.storage, answered, found[0] if found else None))
            print(f"        read {call.key} from {call.storage}: "
                  + (f"message {found[0]}" if found else "not group-encrypted" if answered else "no answer"))
        return reads

    # -- what the harness can see and the forge cannot -----------------------------

    def opens_from(self, person):
        """The earliest message of each sender's that this device could still open."""
        with contextlib.closing(sqlite3.connect(provisioning.device_local_db_path(person.root, person.hex))) as db:
            return {person.devices[device]: min([iteration, *map(int, json.loads(kept))])
                    for device, iteration, kept in db.execute(
                        "SELECT sender_device_key_id, iteration, skipped_message_keys FROM peer_sender_key")}

    def holdings(self, when, people=None):
        """Read what each device holds from its own databases. Prints no key material."""
        print(f"\nWhat each device holds {when}")
        for person in people or (self.carol, self.alice, self.bob):
            core = person.root / "Participants" / person.hex / TEAM / "Sync" / "core.db"
            with contextlib.closing(sqlite3.connect(core)) as db:
                prekeys = sorted(person.devices[row[0]] for row in db.execute("SELECT device_key_id FROM device_prekey_bundle"))
            names = {p.teammate_id: p.name for p in (self.carol, self.alice, self.bob)}
            with contextlib.closing(sqlite3.connect(core)) as db:
                routes = sorted({f"{names[teammate.hex()]}/{app}" for teammate, app in db.execute(
                    "SELECT s.teammate_id, a.name FROM teammate_berth_storage_announcement s "
                    "JOIN team_app_berth b ON b.id = s.berth_id JOIN app a ON a.id = b.app_id")})
            keys = self.opens_from(person)
            print(f"  ??  {cap(person)}: prekeys of {', '.join(prekeys) or 'no one'}; sender keys "
                  + ", ".join(f"{who} (opens from message {first})" for who, first in sorted(keys.items())))
            print(f"      storage routes: {', '.join(routes)}")

    # -- measuring -----------------------------------------------------------------

    def attempt(self, reader, writer, column, operation, act, *, expected_errors=()):
        """Try one operation and record what happened. Return (worked, value)."""
        mark = len(self.traffic.calls)
        what = f"{cap(reader)} from {cap(writer)}: {operation}"
        try:
            value, note = act()
        except expected_errors as exc:
            print(f"  NO  {what}: {type(exc).__name__}: {str(exc)[:240]}")
            self.trace(mark)
            self.table[reader.name, writer.name][column] = f"no: {operation}, {type(exc).__name__}"
            return False, None
        print(f"  ok  {what}{f' ({note})' if note else ''}")
        if self.trace_successes:
            self.trace(mark)
        self.table[reader.name, writer.name][column] = "yes"
        return True, value

    def rounds(self, count, why):
        for _ in range(count):
            for person in (self.alice, self.bob):
                self.watch(person, why)

    def watch(self, person, why):
        with self.step(f"{cap(person)}'s watcher runs once ({why})"):
            warnings = []
            handler = logging.Handler(logging.WARNING)
            handler.emit = lambda record: warnings.append(record.getMessage())
            person.backend.logger.addHandler(handler)
            started = time.monotonic()
            try:
                person.watcher_pass()
                ending = "finished"
            finally:
                person.backend.logger.removeHandler(handler)
            print(f"  ??  it {ending} after {time.monotonic() - started:.1f} s with {len(warnings)} warnings")
            for text, n in collections.Counter(w[:160] for w in warnings).items():
                print(f"        {n} x {text}")

    def both_ways(self, column, measure, *, rounds=1):
        """Measure each direction, then after a watcher round retry once each that failed."""
        failed = [pair for pair in self.pairs if not measure(*pair)]
        if failed and rounds:
            self.rounds(rounds, "before a retry")
        for reader, writer in failed:
            with self.step(f"{column}: one retry for {cap(reader)} reading {cap(writer)}"):
                if measure(reader, writer):
                    self.table[reader.name, writer.name][column] = "yes, on retry"

    # -- the forge ---------------------------------------------------------------

    def write_note(self, person, number):
        forge, me = person.forge, person.teammate_id
        repo = forge.repo(self.chain)
        if number == 1:
            forge.commit(repo, self.chain, {f"{me}/planting-list.txt": PLANTING_LIST})
        files = {
            f"{me}/planting-list.txt": PLANTING_LIST.replace(b"bed 1", b"bed %d" % (number + 2)),
            f"{me}/note-{number}.txt": f"Run {self.id}: {cap(person)} moved the beans to bed {number + 2}.\n".encode(),
        }
        self.expected[person.name] = forge.publish(self.chain, files), files

    def read_exactly(self, reader, writer):
        """Fetch the writer's chain and compare it with what the harness knows they published."""
        forge = reader.forge
        (peer,) = [p for p in forge.ask("session_peers") if p["teammate_id"] == writer.teammate_id]
        head = forge.fetch(peer["teammate_id"], self.chain)
        expected, files = self.expected[writer.name]
        assert head == expected, f"fetched {head[:12]} instead of {expected[:12]}"
        for path, data in files.items():
            assert forge.read(self.chain, head, path) == data, f"{path} differs"
        verdicts = forge.ask("verify_history", forge.repo(self.chain).git_dir, head)["commits"]
        assert head in {v["commit"] for v in verdicts}
        assert {(v["result"], v["teammate_id"]) for v in verdicts} == {("authorized", writer.teammate_id)}, verdicts
        return head

    def notes(self, number, column, rounds):
        with self.step(f"Alice and Bob each publish note {number} before reading the other's"):
            for person in (self.alice, self.bob):
                self.write_note(person, number)

        received = {}

        def measure(reader, writer):
            with self.step(f"{cap(reader)} reads {cap(writer)}'s note {number}"):
                worked, head = self.attempt(
                    reader, writer, column, "fetch the note",
                    lambda: (head := self.read_exactly(reader, writer), f"commit {head[:12]}, signed by {cap(writer)}"),
                    expected_errors=(PeerStorageUnknownError, PeerSenderKeyUnavailableError))
                if worked:
                    received[reader, writer] = head
            return worked

        self.both_ways(column, measure, rounds=rounds)
        return received

    def replies(self, received):
        """A device reports receipt automatically. No person has reviewed the note."""
        notes = self.expected.copy()
        for reader, author in self.pairs:
            if (reader, author) not in received:
                self.table[reader.name, author.name]["Signed receipt"] = "not sent"
                continue
            head = received[reader, author]
            forge = reader.forge
            path = f"{forge.me}/receipts/{head}.json"
            data = json.dumps({"received_commit": head}).encode()
            with self.step(f"{cap(reader)}'s device signs a receipt for {head[:12]}"):
                reply = forge.publish(self.chain, {path: data})
                self.expected[reader.name] = reply, {}

        # Check against the original author's publication, independently of the receipt.
        for reader, author in received:
            with self.step(f"{cap(author)} looks for {cap(reader)}'s receipt"):
                def check_receipt():
                    reply = self.read_exactly(author, reader)
                    original, _ = notes[author.name]
                    path = f"{reader.teammate_id}/receipts/{original}.json"
                    receipt = json.loads(author.forge.read(self.chain, reply, path))
                    assert receipt == {"received_commit": original}, receipt
                    return reply, f"signed by {cap(reader)}"

                self.attempt(author, reader, "reply", "fetch the receipt", check_receipt,
                             expected_errors=(PeerStorageUnknownError, PeerSenderKeyUnavailableError))
                self.table[reader.name, author.name]["Signed receipt"] = self.table[author.name, reader.name].pop("reply")

    # -- the Managers --------------------------------------------------------------

    def knows(self, person, app):
        apps = {a["app_name"]: a["sources"] for a in anyio.run(person.manager.known_apps, TEAM)}
        return "registered" in apps.get(app, [])

    def mode_records(self, person):
        core = person.root / "Participants" / person.hex / TEAM / "Sync" / "core.db"
        with contextlib.closing(sqlite3.connect(core)) as db:
            return {row[0] for row in db.execute("SELECT record_id FROM integration_mode_change")}

    def seen(self, reader, writer):
        """Whether the reader's Manager has (the writer's signed record, the writer's new app)."""
        return self.signed[writer.name] in self.mode_records(reader), self.knows(reader, self.apps[writer.name])

    def change_core(self):
        self.apps = {"alice": f"Compost{self.id}", "bob": f"Rainfall{self.id}"}
        check("neither device knows either new app's name", not any(
            app in {a["app_name"] for a in anyio.run(p.manager.known_apps, TEAM)}
            for p in (self.alice, self.bob) for app in self.apps.values()))
        for reader, writer in self.pairs:
            app = self.apps[writer.name]
            with self.step(f"{cap(writer)}'s Manager turns on {app}, restates their own forge role and publishes Core"):
                writer.manager.register_app_for_participant(app)
                writer.manager.activate_app_for_team(TEAM, app)
                check(f"{cap(writer)}'s Manager lists {app} as registered", self.knows(writer, app))
                self.table[reader.name, writer.name]["Writer turned on app"] = "yes"
                (berth,) = [b for b, name in self.berth_names(writer) if name == APP]
                self.signed[writer.name] = provisioning.set_teammate_integration_mode(
                    writer.root, writer.hex, TEAM, writer.teammate_id, berth, "automatic")
                writer.push_core()

    def direct_core(self):
        def measure(reader, writer):
            row = self.table[reader.name, writer.name]
            row["Integration"] = "not reached"
            with self.step(f"{cap(reader)}'s Manager reads {cap(writer)}'s Core directly"):
                worked, _ = self.attempt(
                    reader, writer, "Core fetch", "fetch Core",
                    lambda: (None, anyio.run(reader.manager.fetch_teammate_core, TEAM, writer.teammate_id).disposition),
                    expected_errors=(CorePublicationPendingError, CoreKeyUnavailable))
                if worked:
                    worked, _ = self.attempt(
                        reader, writer, "Integration", "integrate Core", lambda: (None, self.integrate(reader)))
                record, app = self.seen(reader, writer)
                row["Signed record seen"], row["New app seen"] = "yes" if record else "no", "yes" if app else "no"
                print(f"  ??  {cap(reader)}'s Manager: {cap(writer)}'s signed record {row['Signed record seen']}, new app {row['New app seen']}")
            return worked

        self.both_ways("Core fetch", measure)

    def integrate(self, person):
        outcomes = [o["outcome"] for o in person.manager.integrate_core_sources(TEAM)]
        assert outcomes and set(outcomes) <= {"integrated", "no_change"}, outcomes
        return ", ".join(outcomes)

    def relay(self):
        with self.step("Carol relays both Cores"):
            self.carol.watcher_pass()
            for person in (self.alice, self.bob):
                self.carol.take_core_from(person)
            for writer in (self.alice, self.bob):
                record, app = self.seen(self.carol, writer)
                check(f"Carol's Manager has {cap(writer)}'s signed record", record)
                print(f"  ??  Carol's Manager {'lists' if app else 'does not list'} {self.apps[writer.name]}")
            self.carol.push_core()
            for reader, writer in self.pairs:
                reader.take_core_from(self.carol)
                record, app = self.seen(reader, writer)
                row = self.table[reader.name, writer.name]
                row["Relay: signed record"], row["Relay: new app"] = "yes" if record else "no", "yes" if app else "no"
                check(f"{cap(reader)}'s Manager has {cap(writer)}'s signed record after the relay", record)

    # -- the whole run ---------------------------------------------------------------

    def core_publications(self):
        """List the Core objects each writer published, in the order their sender key counts."""
        print("\nEvery Core object Alice and Bob published")
        for person in (self.alice, self.bob):
            (core,) = [row for row in self.berth_names(person) if row[1] == "SmallSeaCollectiveCore"]
            sent = []
            for call in self.traffic.since(0, "PutObject"):
                if call.hub == person.name and b"small-sea/group-publication/1" in call.body:
                    message = deserialize_group_message(call.body)
                    if json.loads(message.context)[3] == core[0]:
                        sent.append(f"{message.iteration}: {call.key}")
            print(f"  ??  {cap(person)}: {'; '.join(sent)}")

    def berth_names(self, person):
        core = person.root / "Participants" / person.hex / TEAM / "Sync" / "core.db"
        with contextlib.closing(sqlite3.connect(core)) as db:
            return [(berth.hex(), name) for berth, name in db.execute(
                "SELECT b.id, a.name FROM team_app_berth b JOIN app a ON a.id = b.app_id")]

    def check_cutoff(self):
        after = self.traffic.calls[self.cutoff:]
        if self.name != "control":
            check("Carol's Hub made no storage call after the cutoff", not [c for c in after if c.hub == "carol"])
        at_carols = [c for c in after if c.storage == "carol" and c.hub != "carol"]
        answered = [c for c in at_carols if c.size is not None]
        print(f"\nAlice's and Bob's Hubs asked Carol's storage {len(at_carols)} times after the cutoff; "
              f"it answered {len(answered)} with data")
        for (hub, operation, key), n in sorted(collections.Counter((c.hub, c.operation, c.key) for c in at_carols).items()):
            print(f"  ??  {hub}: {operation} {key} x {n}")
        if self.storage_gone:
            check("Carol's storage answered nothing after the cutoff", not answered)

    def report(self):
        self.check_cutoff()
        print()
        for reader, writer in self.pairs:
            row = self.table[reader.name, writer.name]
            print(f"| {self.name} | {cap(reader)} reads {cap(writer)} | "
                  + " | ".join(row.get(column, "-") for column in self.columns) + " |")


def one_team(name, root, monkeypatch, stack, traffic):
    carol, alice, bob = admit_team(root, monkeypatch, stack, traffic)
    run = Run(name, traffic, carol, alice, bob)
    for reader, writer in run.pairs:
        check(f"{cap(reader)}'s forge finds {cap(writer)} in its Hub's list, by teammate ID",
              writer.teammate_id in {p["teammate_id"] for p in reader.forge.ask("session_peers")})
    run.holdings("at the early cutoff")
    if name != "early":
        relay_through_carol(carol, alice, bob)
        run.holdings("at the late cutoff")

    if name != "control":
        harness("Carol's computer goes away; her Hub runs in this process and is never called again")
        switch_off(root, carol)
    if run.storage_gone:
        harness("Carol's storage server stops")
        carol.storage.close()
    run.cutoff = len(traffic.calls)

    # Each request to a dead server is retried with growing delays. One pass shows
    # what that costs. The rest ask once, so the run takes about a minute.
    run.watch(alice, "after the cutoff, with the Hub's normal retries")
    monkeypatch.setenv("AWS_MAX_ATTEMPTS", "1")
    run.watch(bob, "after the cutoff")
    run.rounds(1, "after the cutoff")
    run.replies(run.notes(1, "First note", rounds=1))
    run.change_core()
    run.direct_core()
    run.notes(2, "Second note", rounds=0)
    run.core_publications()
    if name == "control":
        run.relay()
    run.report()


def run_one(name, one_team, prefix):
    logging.disable(logging.INFO)
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"{prefix}-{name}-")).resolve()
    try:
        with pytest.MonkeyPatch.context() as monkeypatch, contextlib.ExitStack() as stack:
            monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
            monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
            one_team(name, root, monkeypatch, stack, Traffic(monkeypatch))
    except BaseException:
        traceback.print_exc()
        print(f"\nStopped after {len(checks)} checks. Evidence kept in {root}", file=sys.stderr)
        raise SystemExit(1)
    shutil.rmtree(root)
    print(f"\nRun finished. Its {len(checks)} setup and harness checks passed; the table holds the measurements.")


def main(script, names, one_team, columns, prefix):
    """Run the named case, or all of them side by side and collect their table rows."""
    if len(sys.argv) > 1:
        return run_one(sys.argv[1], one_team, prefix)
    # Each run has its own process, team and storage servers.
    runs = [(name, subprocess.Popen([sys.executable, "-W", "ignore", script, name], text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT))
            for name in names]
    rows, failed = [], []
    for name, process in runs:
        output, _ = process.communicate()
        print(f"\n======== {name} ========\n{output}")
        rows += [line for line in output.splitlines() if line.startswith(f"| {name} |")]
        if process.returncode:
            failed.append(name)
    print(f"| Run | Direction | {' | '.join(columns)} |\n|{' --- |' * (len(columns) + 2)}")
    print("\n".join(rows))
    if failed:
        raise SystemExit(f"Failed: {', '.join(failed)}")


if __name__ == "__main__":
    main(__file__, RUNS, one_team, COLUMNS, "forge-peers")
