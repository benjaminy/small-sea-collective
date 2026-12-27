"""Can Carol restore release 1.1 through her Hub once Alice's storage is gone?

Runs steps 1 to 4 of forge-hub-restore.md.
Carol creates a team and invites Alice and Bob.
Each has a separate home, Hub and MinIO server.
Small records check that everyone can read what they need to.
Then Alice publishes a release, Bob keeps a copy, and Carol keeps the record of it.
Alice's storage goes away, Bob goes offline, and Carol starts her forge with nothing.
The ciphertext case stops after the small records, and serves Carol a copy of
Alice's encrypted record when she asks for Bob's.
The late case also stops there: Carol removes Alice, who then publishes something new.

`Forge` is the part an ordinary app would own.
It holds a Hub session, its own Git repositories and its teammate ID from the Hub.
Everything else is the harness: it plays each person's Manager, runs the Hubs'
watchers by hand, and watches the storage traffic.

Run from the repository root with local MinIO installed:

    .venv/bin/python BranchScoped/forge_hub_restore_experiment.py

That runs all six cases side by side, each with its own team.
Name one, `outage`, `removal`, `installer`, `ciphertext`, `keepers` or `late`, to run it alone.
It exits nonzero at the first step or check that fails, and keeps the three
homes so the evidence can be inspected.
"""
import contextlib
import functools
import inspect
import io
import json
import logging
import os
import pathlib
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import traceback
from types import SimpleNamespace

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO), str(REPO / "tests")]

import anyio  # noqa: E402
import boto3  # noqa: E402
import pytest  # noqa: E402
from botocore.awsrequest import AWSResponse  # noqa: E402
from botocore.exceptions import BotoCoreError, EndpointConnectionError  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import test_files_two_device_capstone as capstone  # noqa: E402
import small_sea_manager.provisioning as provisioning  # noqa: E402
from cod_sync.async_repo import Repo as AsyncRepo  # noqa: E402
from cod_sync.git import signing_git_env  # noqa: E402
from cod_sync.protocol import CodSync, CodSyncError  # noqa: E402
from cod_sync.repo import Repo  # noqa: E402
from cod_sync.store import (  # noqa: E402
    PeerSenderKeyUnavailableError, PeerSmallSeaStore, SmallSeaStore, StoreError,
)
from cod_sync.work_context import WorkContext, commit_message_with_context  # noqa: E402
from forge_embedding_experiment import check, checks, commit, git, text  # noqa: E402
from forge_restore_experiment import (  # noqa: E402
    BASE_BYTES, INSTALLER, INSTALLER_BYTES, SEED, UNRELATED_BYTES, NotTrusted, sha256,
)
from small_sea_client.client import SmallSeaSession  # noqa: E402
from small_sea_hub.backend import SmallSeaBackend  # noqa: E402
from small_sea_manager.manager import TeamManager  # noqa: E402
from test_support import (  # noqa: E402
    accept_and_export, acceptance_record_from_courier, async_hub_client, minio_server_gen,
)

TEAM = "Garden"
APP = "ForgeDemo"
PURPOSE = f"{APP}/records"
PROBE = "probe/"
CASES = ("outage", "removal", "installer", "ciphertext", "late", "keepers")
PROJECT, VERSION = "garden-report", "1.1"

# What a forge sees when someone's storage cannot be reached. BotoCoreError is
# here only because these Hubs run in process and let their own exceptions
# through; over a real connection the forge would see an HTTP error.
UNREACHABLE = (StoreError, CodSyncError, BotoCoreError)


def harness(text):
    """Report a step that some part of Small Sea other than the forge must do."""
    print(f"  --  {text}", flush=True)


# -- the forge ---------------------------------------------------------------


class NotAuthorized(Exception):
    """The Hub refused some commit in a history."""


class Forge:
    """One person's forge, identified by the teammate ID in the Hub session."""

    def __init__(self, root, hub, token, signing_env):
        self.root, self.hub, self.token, self.signing_env = root, hub, token, signing_env
        self.me = self.ask("session_info")["teammate_id"]
        self.project = root / "project"

    @contextlib.asynccontextmanager
    async def session(self):
        async with async_hub_client(self.hub) as http:
            yield SmallSeaSession(http, self.token), http

    def ask(self, method, *args):
        async def call():
            async with self.session() as (session, _http):
                return await getattr(session, method)(*args)
        return anyio.run(call)

    def repo(self, chain):
        path = self.root / chain
        if not (path / ".git").exists():
            path.mkdir(parents=True)
            Repo.init(path / ".git")
        return Repo(path / ".git", path, env=self.signing_env)

    async def verify_history(self, repo, head):
        """Cod Sync calls this before it publishes a head or accepts one."""
        async with self.session() as (session, _http):
            verdicts = (await session.verify_history(repo.git_dir, head))["commits"]
        refused = [v for v in verdicts if v["result"] != "authorized"]
        if refused or not verdicts:
            raise NotAuthorized(refused or "the Hub returned no verdicts")

    def publish(self, chain, files):
        """Commit files, if there are any, and publish the chain."""
        repo = self.repo(chain)
        if files:
            self.commit(repo, chain, files)
        anyio.run(self._publish, chain, repo)
        return repo.head()

    def commit(self, repo, chain, files):
        for name, data in files.items():
            (repo.work_tree / name).parent.mkdir(parents=True, exist_ok=True)
            if data is None:
                (repo.work_tree / name).unlink()
            else:
                (repo.work_tree / name).write_bytes(data)
        info = self.ask("session_info")
        context = WorkContext("commit", info["team_id"], info["berth_id"], PURPOSE,
                              self.ask("authority_view"))
        repo.stage(list(files))
        repo.commit(commit_message_with_context(f"Add to {chain}", context))

    async def _publish(self, chain, repo):
        async with self.session() as (_session, http):
            store = SmallSeaStore(self.token, http, path_prefix=f"{chain}/")
            await CodSync(AsyncRepo(repo.git_dir, repo.work_tree), store, verifier=self).publish()

    def fetch(self, who, chain):
        """Fetch a teammate's chain, or this person's own if who is None. Return the verified head."""
        repo = self.repo(chain)
        pin = f"refs/peers/{who or 'me'}/main"
        anyio.run(self._fetch, who, chain, repo, pin)
        return repo.resolve_ref(pin)

    async def _fetch(self, who, chain, repo, pin):
        async with self.session() as (_session, http):
            store = (PeerSmallSeaStore(self.token, who, http, path_prefix=f"{chain}/") if who
                     else SmallSeaStore(self.token, http, path_prefix=f"{chain}/"))
            await CodSync(AsyncRepo(repo.git_dir, repo.work_tree), store, verifier=self).fetch(pin_to_ref=pin)

    def read(self, chain, head, path):
        return git(self.root / chain, "cat-file", "blob", f"{head}:{path}")

    # -- releases and copies ---------------------------------------------------

    def start_project(self):
        self.project.mkdir(parents=True, exist_ok=True)
        git(self.project, "init", "-q", "-b", "main")

    def adopt_records(self, head):
        """Take in a teammate's records, to republish beside this person's own."""
        self.repo("records").checkout_branch("main", head)

    def records(self, head, kind):
        """[(path, commit that wrote it, record)] for each record of a kind.

        fetch has already had the Hub judge every commit. A record that was
        written more than once is refused, because the later version could
        come from someone other than its author.
        """
        repo = self.root / "records"
        verdicts = self.ask("verify_history", self.repo("records").git_dir, head)["commits"]
        authors = {v["commit"]: v["teammate_id"] for v in verdicts if v["result"] == "authorized"}
        found = []
        for path in text(repo, "ls-tree", "-r", "--name-only", head).splitlines():
            if path.split("/")[1:2] != [kind]:
                continue
            touched = text(repo, "log", "--format=%H", head, "--", path).split()
            if len(touched) != 1:
                raise NotTrusted(f"{path} was written {len(touched)} times")
            if authors.get(touched[0]) != path.split("/")[0]:
                raise NotTrusted(f"{path} was not signed by its owner")
            found.append((path, touched[0], json.loads(self.read("records", head, path))))
        return found

    def find_release(self, head):
        (release,) = [r for r in self.records(head, "releases")
                      if (r[2]["name"], r[2]["version"]) == (PROJECT, VERSION)]
        return release

    def bundle(self, sha, base=None):
        ref = f"refs/shared/{sha}"
        git(self.project, "update-ref", ref, sha)
        dest = self.root / "new.bundle"
        git(self.project, "bundle", "create", "-q", str(dest), ref, *([f"^{base}"] if base else []))
        return dest.read_bytes()

    def offer_copy(self, release_path, bundles, files):
        """Upload the bytes first, then say what this person's storage holds."""
        self.publish("source", {f"bundles/{sha}.bundle": data for sha, data in bundles}
                     | {f"files/{sha256(data)}": data for data in files})
        self.publish("records", {f"{self.me}/copies/{pathlib.Path(release_path).name}": json.dumps({
            "release": release_path,
            "bundles": [{"commit": sha, "path": f"bundles/{sha}.bundle"} for sha, _ in bundles],
            "files": {sha256(data): f"files/{sha256(data)}" for data in files},
        }, indent=2).encode()})

    def take_copy(self, who, offer, release):
        """Fetch who's source and return (commit, files) for the parts that match the release."""
        head = self.fetch(who, "source")
        present = set(text(self.root / "source", "ls-tree", "-r", "--name-only", head).splitlines())
        supplied = set()
        for item in offer["bundles"]:
            if item["path"] not in present:
                # Later bundles in this chain depend on the earlier ones.
                break
            path = self.root / "import.bundle"
            path.write_bytes(self.read("source", head, item["path"]))
            git(self.project, "fetch", "-q", "--no-tags", "--no-write-fetch-head", str(path),
                f"refs/shared/{item['commit']}:refs/imported/{item['commit']}")
            supplied.add(text(self.project, "rev-parse", f"refs/imported/{item['commit']}"))
        files = {}
        for name, digest in release["files"].items():
            if offer["files"].get(digest) in present:
                data = self.read("source", head, offer["files"][digest])
                if sha256(data) != digest:
                    raise NotTrusted(f"{name} does not match the release")
                files[name] = data
        return (release["commit"] if release["commit"] in supplied else None), files

    def restore(self):
        """Recover the release from whichever teammate offers a copy and can be reached."""
        result = SimpleNamespace(unreachable=[], source_from=None, commit=None, files={},
                                 files_from={}, offered_by=set())
        self.start_project()
        head = self.fetch(None, "records")
        path, result.release_commit, result.release = self.find_release(head)
        result.published_by = path.split("/")[0]
        for peer in self.ask("session_peers"):
            who = peer["teammate_id"]
            try:
                head = self.fetch(who, "records")
                for offer_path, _commit, offer in self.records(head, "copies"):
                    if offer_path.split("/")[0] != who or offer["release"] != path:
                        continue
                    result.offered_by.add(who)
                    commit, files = self.take_copy(who, offer, result.release)
                    if commit and result.commit is None:
                        result.commit, result.source_from = commit, who
                    for name, data in files.items():
                        if name not in result.files:
                            result.files[name], result.files_from[name] = data, who
            except UNREACHABLE as exc:
                result.unreachable.append((who, type(exc).__name__))
        result.missing = sorted(result.release["files"].keys() - result.files.keys())
        return result


# -- the harness ---------------------------------------------------------------


class Traffic:
    """Record which Hub made each storage call, whose server it went to, and what it carried."""

    def __init__(self, monkeypatch):
        self.people = []
        self.calls = []  # hub and storage are the names of their owners; size is None if a read failed
        self.replay = {}  # (storage, key): bytes to answer with, in place of what that server holds
        self.replayed = 0
        self.down = set()  # owners whose servers cannot be reached for reads, as a simulation
        real_client = boto3.client

        def client(*args, **kwargs):
            made = real_client(*args, **kwargs)
            frame = inspect.currentframe()
            while frame and not isinstance(frame.f_locals.get("self"), SmallSeaBackend):
                frame = frame.f_back
            backend = frame.f_locals["self"] if frame else None
            hub = next((p.name for p in self.people if p.backend is backend), None)
            storage = next((p.name for p in self.people if p.minio["endpoint"] == kwargs.get("endpoint_url")), None)

            def record(operation):
                def before(params, **_):
                    body = params.get("Body")
                    if hasattr(body, "read"):
                        params["Body"] = body = body.read()
                    self.calls.append(SimpleNamespace(
                        hub=hub, storage=storage, operation=operation, key=params.get("Key"),
                        body=body, size=len(body) if body is not None else None))
                return before

            def answered(parsed, **_):
                if parsed["ResponseMetadata"]["HTTPStatusCode"] == 200:
                    self.calls[-1].size = parsed["ContentLength"]

            def replay(request, **_):
                if storage in self.down:
                    raise EndpointConnectionError(endpoint_url=request.url)
                body = self.replay.get((storage, self.calls[-1].key))
                if body is None:
                    return None
                self.replayed += 1
                return AWSResponse(request.url, 200, {"Content-Length": str(len(body)), "ETag": '"replayed"'},
                                   io.BytesIO(body))

            for operation in ("GetObject", "PutObject"):
                made.meta.events.register(f"before-parameter-build.s3.{operation}", record(operation))
            made.meta.events.register("before-send.s3.GetObject", replay)
            made.meta.events.register("after-call.s3.GetObject", answered)
            return made

        monkeypatch.setattr(boto3, "client", client)

    def since(self, mark, operation):
        return [c for c in self.calls[mark:] if c.operation == operation]


class Person(capstone._Device):
    """One person's home, Hub, storage server and Manager."""

    def __init__(self, name, root, monkeypatch, storage):
        self.storage = storage
        self.minio = storage.enter_context(storage_server())
        super().__init__(name, root / name / "home", monkeypatch)
        self.hex = provisioning.create_new_participant(self.root, name.capitalize())
        self.manager = TeamManager(self.root, self.hex, _http_client=self.http)
        self.manager.add_cloud_storage(protocol="s3", url=self.minio["endpoint"],
                                       access_key=self.minio["access_key"],
                                       secret_key=self.minio["secret_key"])
        self.manager.register_app_for_participant(APP)

    def ready_route(self, **kwargs):
        report = anyio.run(functools.partial(self.manager.reconcile_team_route, TEAM, **kwargs))
        assert report["route"] == "ready", report

    def push_core(self):
        anyio.run(self.manager.push_team, TEAM)

    def take_core_from(self, person):
        anyio.run(self.manager.fetch_teammate_core, TEAM, person.teammate_id)
        outcomes = self.manager.integrate_core_sources(TEAM)
        assert outcomes and all(o["outcome"] in ("integrated", "no_change") for o in outcomes), outcomes

    def device_key_id(self):
        _private, public = provisioning.get_current_team_device_key(self.root, self.hex, TEAM)
        return provisioning.key_id_from_public(public)

    def sender_key_owners(self):
        """Whose sender keys this device can decrypt with, read from its own database."""
        with contextlib.closing(sqlite3.connect(provisioning.device_local_db_path(self.root, self.hex))) as db:
            return {self.devices[row[0]] for row in db.execute("SELECT sender_device_key_id FROM peer_sender_key")}

    def open_forge(self, directory):
        """Open an encrypted forge session.

        The Hub's Git signing program needs a Hub on a real port, and these
        Hubs run in process, so the harness exports the session's own signing
        key to a file for ssh-keygen. The signature is the one the Hub makes.
        """
        answer = self.http.post("/sessions/request", json={
            "participant": self.name.capitalize(), "app": APP, "team": TEAM,
            "client": "forge-hub-restore", "mode": "encrypted"})
        answer.raise_for_status()
        token = answer.json()["token"]
        forge = Forge(directory, self.http, token, None)
        key_path = self.root.parent / "forge-signing-key"
        key_path.touch(mode=0o600)
        key_path.write_bytes(Ed25519PrivateKey.from_private_bytes(self.backend.signing_key(token)).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()))
        public_key = forge.ask("signing_public_key")
        forge.signing_env = signing_git_env(
            os.environ, program=shutil.which("ssh-keygen"), public_key=public_key,
            signing_key=str(key_path),
            extra_env={f"GIT_{role}_{field}": value for role in ("AUTHOR", "COMMITTER")
                       for field, value in (("NAME", self.name), ("EMAIL", f"{self.name}@test"))})
        self.forge = forge


def start_team(root, monkeypatch, stack, traffic, names=("carol", "alice", "bob"), automatic=False):
    """Give each person a home, a Hub and a storage server, and let Carol create the team.

    Managers now send their full Core history after someone joins. These
    experiments measured what happens without that, so it is off unless automatic.
    """
    if not automatic:
        monkeypatch.setattr(TeamManager, "_changed_readers_marker", lambda self, team: None)
    print(f"\n{len(names)} homes, one team")
    for name in names:
        add_person(name, root, monkeypatch, stack, traffic)
    carol = traffic.people[0]
    harness("Carol's Manager creates the team and turns the forge on for it")
    carol.teammate_id = carol.manager.create_team(TEAM)["teammate_id_hex"]
    carol.manager.activate_app_for_team(TEAM, APP)
    carol.ready_route()
    carol.ready_route(app_name=APP)
    carol.push_core()
    return traffic.people


def add_person(name, root, monkeypatch, stack, traffic):
    person = Person(name, root, monkeypatch, stack.enter_context(contextlib.ExitStack()))
    traffic.people.append(person)
    return person


def invite(carol, person, *, export=accept_and_export, receive=TeamManager.complete_invitation_acceptance):
    """Admit one person. export and receive handle the acceptance at its two ends."""
    harness(f"Carol invites {person.name.capitalize()}; three messages pass between them by hand")
    invitation = carol.manager.create_invitation(TEAM, invitee_label=person.name.capitalize())
    carol.push_core()
    acceptance = export(person.manager, invitation)
    person.teammate_id = acceptance_record_from_courier(acceptance)["author_teammate_id"]
    report = receive(carol.manager, TEAM, acceptance)
    assert report["admission"] == "finalized" and report["route_delivery"] == "imported", report
    assert person.manager.import_admission_package(TEAM, report["admission_package"])


def join_up(root, traffic):
    """Everyone takes Carol's Core, and those who are new set up their forge."""
    carol, *others = traffic.people
    carol.push_core()
    names = " and ".join(f"{person.name.capitalize()}'s" for person in others)
    harness(f"{names} Manager{'s take' if len(others) > 1 else ' takes'} Carol's Core")
    for person in others:
        person.take_core_from(carol)

    devices = {person.device_key_id(): person.name for person in traffic.people}
    for person in traffic.people:
        person.devices = devices

    new = [person for person in traffic.people if not hasattr(person, "forge")]
    for person in new:
        if person is not carol:
            harness(f"{person.name.capitalize()}'s Manager sets up forge storage")
            person.ready_route(app_name=APP)
    for person in new:
        person.open_forge(root / person.name / "forge")


def publish_first_core(people):
    # Each Hub sends its key before its owner publishes Core or forge data.
    # Sending one takes the recipient's prekey, which came with their acceptance
    # and which Carol's Core passed on.
    names = " and ".join(f"{person.name.capitalize()}'s" for person in people)
    harness(f"{names} Hubs send their sender keys to everyone whose prekey they have, then their Managers publish Core")
    for person in people:
        person.watcher_pass()
        person.push_core()


def admit_team(root, monkeypatch, stack, traffic):
    """Create the team, up to where Alice and Bob have each published Core once and Carol has read neither."""
    carol, alice, bob = start_team(root, monkeypatch, stack, traffic)
    for person in (alice, bob):
        invite(carol, person)
    join_up(root, traffic)
    publish_first_core((alice, bob))
    return carol, alice, bob


def relay_through_carol(carol, alice, bob):
    """Carol passes on both Cores, and then Alice and Bob exchange sender keys."""
    harness("Carol's Hub collects the keys; her Manager takes both Cores and publishes the combined one")
    carol.watcher_pass()
    for person in (alice, bob):
        carol.take_core_from(person)
    carol.push_core()
    harness("Alice's and Bob's Managers take Carol's Core again, which now carries both of theirs")
    for person in (alice, bob):
        person.take_core_from(carol)
    harness("Alice's and Bob's Hubs send each other sender keys and collect them")
    for _ in range(2):
        for person in (alice, bob):
            person.watcher_pass()
    for person in (carol, alice, bob):
        check(f"{person.name.capitalize()}'s device holds everyone's sender key",
              person.sender_key_owners() == {"alice", "bob", "carol"})


def set_up_team(root, monkeypatch, stack, traffic):
    carol, alice, bob = admit_team(root, monkeypatch, stack, traffic)
    relay_through_carol(carol, alice, bob)

    for person in (alice, bob):
        person.push_core()
    for person, other in ((alice, bob), (bob, alice)):
        person.take_core_from(other)
        heads = [h.head_sha for h in person.manager.list_core_source_heads(TEAM) if h.teammate_id == other.teammate_id]
        check(f"{person.name.capitalize()} reads {other.name.capitalize()}'s Core directly, up to its latest head",
              heads == [other.manager._last_published_head(TEAM)])
    return carol, alice, bob


def probe(traffic, writer, readers):
    name = writer.name.capitalize()
    print(f"\n{name} publishes one small record")
    path = f"{writer.forge.me}/note.txt"
    record = f"A small record from {name}, for the {TEAM} team only.\n".encode()
    chain = PROBE.rstrip("/")
    mark = len(traffic.calls)
    head = writer.forge.publish(chain, {path: record})
    uploads = [c for c in traffic.since(mark, "PutObject") if c.key.startswith(PROBE)]
    check(f"{name}'s Hub uploads it to {name}'s storage and nowhere else",
          uploads and {(c.hub, c.storage) for c in uploads} == {(writer.name, writer.name)})
    check("the storage server receives the encrypted form, not a Git bundle",
          all(b"small-sea/group-publication/2" in c.body and b"git bundle" not in c.body for c in uploads))

    for reader in readers:
        who = reader.name.capitalize()
        (peer,) = [p for p in reader.forge.ask("session_peers") if p["teammate_id"] == writer.teammate_id]
        mark = len(traffic.calls)
        found = reader.forge.fetch(peer["teammate_id"], chain)
        downloads = traffic.since(mark, "GetObject")
        check(f"{who}'s forge finds {name} through the Hub and reads the exact record",
              found == head and reader.forge.read(chain, found, path) == record)
        check(f"only {who}'s Hub and {name}'s storage took part",
              downloads and {(c.hub, c.storage) for c in downloads} == {(reader.name, writer.name)})
        (verdict,) = reader.forge.ask("verify_history", reader.forge.repo(chain).git_dir, found)["commits"]
        check(f"{who}'s Hub judges {name}'s commit authorized", verdict["result"] == "authorized")
        yield reader, verdict


def who_signed(people, verdicts):
    """Compare what the forge is told about a signature with what the harness knows."""
    carol, alice, bob = people
    print("\nWho signed it?")
    check("Carol's Hub names Alice and Bob as the signers of their own records",
          verdicts["alice"]["teammate_id"] == alice.teammate_id
          and verdicts["bob"]["teammate_id"] == bob.teammate_id)
    check("each forge can ask which teammate it belongs to",
          all(p.forge.ask("session_info")["teammate_id"] == p.teammate_id for p in people))


def copied_ciphertext(traffic, carol, alice, bob):
    """Bob's storage answers Carol with Alice's encrypted record, copied byte for byte."""
    print("\nBob's storage serves a copy of Alice's encrypted record")
    chain = PROBE.rstrip("/")
    genuine = carol.forge.fetch(bob.teammate_id, chain)
    uploads = {k.key: k.body for k in traffic.calls if (k.operation, k.hub) == ("PutObject", "alice")
               and k.key.startswith(PROBE)}

    # The same bytes at the same path are offered twice. Only the name Carol asks for differs.
    traffic.replay = {("alice", key): body for key, body in uploads.items()}
    head = carol.forge.fetch(alice.teammate_id, chain)
    check("asked for Alice's record, Carol's Hub accepts the copied bytes",
          traffic.replayed and b"from Alice" in carol.forge.read(chain, head, f"{alice.teammate_id}/note.txt"))

    traffic.replay = {("bob", key): body for key, body in uploads.items()}
    mark, before = len(traffic.calls), traffic.replayed
    try:
        carol.forge.fetch(bob.teammate_id, chain)
        refusal = None
    except StoreError as exc:
        refusal = exc
    (asked,) = traffic.since(mark, "GetObject")
    check("asked for Bob's record, Carol's forge gets an error instead of the copied bytes",
          refusal is not None and traffic.replayed == before + 1)
    answer = carol.http.get("/peer_cloud_file", params={"teammate_id": bob.teammate_id, "path": asked.key},
                            headers={"Authorization": f"Bearer {carol.forge.token}"})
    print(f"  ??  the Hub's answer: {answer.status_code} {answer.text}")
    check("her Hub refuses because the publisher is not Bob",
          answer.status_code == 502 and answer.json().get("reason") == "unexpected_publisher")

    traffic.replay = {}
    check("Bob's genuine record can still be read afterwards", carol.forge.fetch(bob.teammate_id, chain) == genuine)


def late_work(carol, alice, bob):
    """Alice signs and publishes records after Carol has removed her."""
    def no_key(chain):
        try:
            carol.forge.fetch(alice.teammate_id, chain)
        except PeerSenderKeyUnavailableError:
            return True
        return False

    remove_alice(carol, alice, bob)
    print("\nAlice keeps publishing")
    check("Carol can no longer read Alice's storage, even the record from before the removal",
          no_key(PROBE.rstrip("/")))
    path, record = f"{alice.teammate_id}/late.txt", b"Signed after Carol removed me.\n"
    late = alice.forge.publish("records", {path: record})
    check("nor can she read the new record there", no_key("records"))
    for person in (alice, carol, alice, carol):
        person.watcher_pass()
    check("two more rounds of both Hubs' watchers do not change that", no_key("records"))

    harness("Bob's Manager has not taken in the removal, and his forge republishes Alice's record")
    bob.forge.adopt_records(bob.forge.fetch(alice.teammate_id, "records"))
    built_on = bob.forge.publish("records", {f"{bob.teammate_id}/note.txt": b"Built on Alice's record.\n"})

    def waiting_for():
        """The commits that Carol's forge must ask her about before it takes Bob's records."""
        try:
            carol.forge.fetch(bob.teammate_id, "records")
        except NotAuthorized as exc:
            (refused,) = exc.args
            assert {(v["result"], v["teammate_id"]) for v in refused} == {("needs_decision", alice.teammate_id)}
            return [v["commit"] for v in refused]
        return []

    check("Carol's Hub says Alice's late record needs a decision, and Bob's work on top of it waits too",
          waiting_for() == [late])
    carol.forge.ask("accept_commits", [late])
    head = carol.forge.fetch(bob.teammate_id, "records")
    check("once Carol accepts that commit, she gets both", head == built_on
          and carol.forge.read("records", head, path) == record)

    alice.forge.adopt_records(alice.forge.fetch(bob.teammate_id, "records"))
    later = alice.forge.publish("records", {f"{alice.teammate_id}/later.txt": b"And again.\n"})
    bob.forge.adopt_records(bob.forge.fetch(alice.teammate_id, "records"))
    bob.forge.publish("records", {})
    check("the next record Alice signs needs its own decision", waiting_for() == [later])


@contextlib.contextmanager
def storage_server():
    generator = minio_server_gen.__wrapped__()
    try:
        yield next(generator)()
    finally:
        # Resuming the fixture's generator runs its teardown, which stops MinIO.
        next(generator, None)


def publish_and_keep(traffic, carol, alice, bob, keep_installer):
    """Alice releases 1.1, Carol keeps the record of it, and Bob keeps a copy."""
    print("\nAlice releases 1.1, and Bob keeps a copy")
    a, b, c = alice.forge, bob.forge, carol.forge
    a.start_project()
    rng = random.Random(SEED)
    base = commit(a.project, {"map.bin": rng.randbytes(BASE_BYTES)}, "Print beds in order")
    simulator = commit(a.project, {"dry.bin": rng.randbytes(UNRELATED_BYTES)}, "Simulate")
    git(a.project, "checkout", "-q", "-B", "main", base)
    release_commit = commit(a.project, {"print.txt": b"two lists\n"}, "Choose a list")
    installer = rng.randbytes(INSTALLER_BYTES)
    release = {"name": PROJECT, "version": VERSION, "commit": release_commit,
               "files": {INSTALLER: sha256(installer)}}
    path = f"{a.me}/releases/{PROJECT}-{VERSION}.json"
    a.publish("source", {f"bundles/{base}.bundle": a.bundle(base)})
    a.publish("source", {f"bundles/{simulator}.bundle": a.bundle(simulator, base)})
    a.publish("records", {path: json.dumps(release, indent=2).encode()})
    a.offer_copy(path, [(base, a.bundle(base)), (release_commit, a.bundle(release_commit, base))], [installer])

    c.adopt_records(c.fetch(alice.teammate_id, "records"))
    c.publish("records", {})

    b.start_project()
    head = b.fetch(alice.teammate_id, "records")
    b.adopt_records(head)
    found_path, _commit, found = b.find_release(head)
    ((_path, _commit, offer),) = b.records(head, "copies")
    kept, files = b.take_copy(alice.teammate_id, offer, found)
    b.offer_copy(found_path, [(kept, b.bundle(kept))], list(files.values()) if keep_installer else [])

    check(f"Bob's forge checked Alice's release and stored the source {'and' if keep_installer else 'but not the'} installer",
          kept == release_commit and files == {INSTALLER: installer})
    forge_calls = [k for k in traffic.calls if k.key.startswith(("records/", "source/"))]
    check("Carol has read no one's source",
          not [k for k in forge_calls if k.hub == "carol" and k.key.startswith("source/")])
    check("every release upload reached storage encrypted",
          all(b"small-sea/group-publication/2" in k.body for k in forge_calls if k.operation == "PutObject"))
    return SimpleNamespace(
        release=release, base=base, installer=installer, kept_installer=keep_installer, simulator=simulator,
        commit=git(a.project, "cat-file", "commit", release_commit),
        history=text(a.project, "rev-list", "--objects", release_commit).splitlines())


def split_copies(root, traffic, carol, alice, bob):
    """Exercise stale offers and split copies with indistinguishable display names."""
    expected = publish_and_keep(traffic, carol, alice, bob, keep_installer=False)
    a, b = alice.teammate_id, bob.teammate_id
    release = expected.release["commit"]
    installer = "files/" + expected.release["files"][INSTALLER]
    alice.forge.publish("source", {f"bundles/{expected.base}.bundle": None})

    def fresh(name, order):
        carol.open_forge(root / "carol" / name)
        forge = carol.forge
        ask = forge.ask
        peers = {p["teammate_id"]: dict(p, name="Sam") for p in ask("session_peers")}
        forge.ask = lambda method, *args: ([peers[t] for t in order] if method == "session_peers"
                                           else ask(method, *args))
        return forge

    for name, order in (("alice-first", [a, b]), ("bob-first", [b, a])):
        result = fresh(name, order).restore()
        check(f"{name} recovers Bob's source and Alice's installer with both peers named Sam",
              result.published_by == a and result.offered_by == {a, b}
              and result.commit == release and result.source_from == b
              and result.files == {INSTALLER: expected.installer} and result.files_from == {INSTALLER: a})

    alice.forge.publish("source", {installer: b"wrong installer"})
    with pytest.raises(NotTrusted) as refusal:
        fresh("wrong", [a, b]).restore()
    check("a wrong installer is refused", str(refusal.value) == f"{INSTALLER} does not match the release")
    alice.forge.publish("source", {installer: None})
    result = fresh("stale", [b, a]).restore()
    check("a stale installer offer leaves the source intact and the installer missing",
          result.commit == release and result.source_from == b and not result.files
          and result.missing == [INSTALLER] and not result.unreachable)

    forge = fresh("interrupted", [a, b])
    fetch = forge.fetch

    def interrupt(who, chain):
        if who == a and chain == "source":
            alice.storage.close()
        return fetch(who, chain)

    forge.fetch = interrupt
    result = forge.restore()
    check("Alice goes offline after her offer and Carol still gets Bob's source",
          result.offered_by == {a, b} and [who for who, _ in result.unreachable] == [a]
          and result.commit == release and result.source_from == b)

    for kind in ("copies", "releases"):
        bob.forge.publish("records", {f"{a}/{kind}/false.json": b"{}"})
        head = forge.fetch(b, "records")
        with pytest.raises(NotTrusted) as refusal:
            forge.records(head, kind)
        check(f"Carol refuses a record Bob signed under Alice's {kind}",
              str(refusal.value) == f"{a}/{kind}/false.json was not signed by its owner")


def switch_off(root, person):
    """Put a person's computer out of reach. Its Hub runs in process, so nothing calls it again."""
    person.http = person.forge = person.manager = None
    (root / person.name).rename(root / f"{person.name}-is-away")


def pull_the_plug(root, carol, alice, bob):
    print("\nAlice's storage is gone, and both writers' computers are out of reach")
    alice.storage.close()
    for person in (alice, bob):
        switch_off(root, person)
    (root / "carol" / "forge").rename(root / "carols-old-forge")
    carol.open_forge(root / "carol" / "forge")
    check("Carol's new forge starts with nothing", not carol.forge.root.exists())


def remove_alice(carol, alice, bob):
    print("\nCarol removes Alice from the team")
    outcome = carol.manager.remove_teammate(TEAM, alice.teammate_id)
    check("Carol's Manager removes Alice and deletes her device's sender key",
          outcome["removed_teammate_id_hex"] == alice.teammate_id and outcome["removed_device_key_ids_hex"]
          and carol.sender_key_owners() == {"carol", "bob"})
    print(f"  ??  new sender keys prepared for other devices: {len(outcome['redistribution_artifacts'])}")
    listed = {t["id"] for t in carol.manager.list_teammates(TEAM)}
    check("Carol's Manager no longer lists Alice", listed == {carol.teammate_id, bob.teammate_id})
    status = {p["teammate_id"]: p["status"] for p in carol.forge.ask("session_peers")}
    check("Carol's Hub tells the forge that Alice was removed and Bob was not",
          status == {alice.teammate_id: "removed", bob.teammate_id: "active"})


def restore(traffic, carol, expected, alice, bob):
    print("\nCarol restores 1.1")
    mark = len(traffic.calls)
    result = carol.forge.restore()
    calls = traffic.calls[mark:]
    project = carol.forge.project
    check("Carol's own storage still has Alice's release record, unchanged", result.release == expected.release)
    check("Carol's forge finds Bob's offer without being told about him", result.offered_by == {bob.teammate_id})
    check("her forge can say that Alice published the release", result.published_by == alice.teammate_id)
    check("she recovers the exact release commit and its whole history",
          result.source_from == bob.teammate_id and result.commit == expected.release["commit"]
          and git(project, "cat-file", "commit", result.commit) == expected.commit
          and text(project, "rev-list", "--objects", result.commit).splitlines() == expected.history)
    git(project, "fsck", "--full", "--strict")
    if expected.kept_installer:
        check("she recovers the exact installer",
              result.files_from == {INSTALLER: bob.teammate_id} and result.files == {INSTALLER: expected.installer} and result.missing == [])
    else:
        check("her forge names the missing installer and claims no copy of it",
              result.missing == [INSTALLER] and result.files == {})
    check("Alice's unrelated simulator did not come with it",
          expected.simulator not in text(project, "cat-file", "--batch-all-objects", "--batch-check"))
    served = {k.storage for k in calls if k.size is not None}
    check("only Carol's Hub asked, and only her storage and Bob's answered",
          {k.hub for k in calls} == {"carol"} and served == {"carol", "bob"})
    check("her forge tried Alice's storage, failed and went on",
          [who for who, _ in result.unreachable] == [alice.teammate_id] and "alice" in {k.storage for k in calls})

    verdicts = carol.forge.ask("verify_history", carol.forge.repo("records").git_dir, result.release_commit)
    (verdict,) = [v for v in verdicts["commits"] if v["commit"] == result.release_commit]
    check("Carol's Hub still judges the commit that wrote the release authorized", verdict["result"] == "authorized")
    check("the harness, which knows everyone's teammate ID, confirms the Hub named Alice",
          verdict["teammate_id"] == alice.teammate_id)
    return calls


def report_bytes(traffic, calls):
    def total(calls, prefix, **match):
        return sum(k.size or 0 for k in calls if k.key.startswith(prefix)
                   and all(getattr(k, name) == value for name, value in match.items()))
    forge = ("records/", "source/")
    print("\n| What | Bytes |\n| --- | --- |")
    for label, size in (
        ("Bob downloads to keep 1.1", total(traffic.calls, forge, hub="bob", operation="GetObject")),
        ("Bob uploads", total(traffic.calls, forge, hub="bob", operation="PutObject")),
        ("Carol downloads: records", total(calls, "records/", operation="GetObject")),
        ("Carol downloads: Bob's source", total(calls, "source/", operation="GetObject")),
        ("Setup, everyone's Core, keys and signals, down", sum(
            k.size or 0 for k in traffic.calls if k.operation == "GetObject"
            and not k.key.startswith((*forge, PROBE)))),
        ("Setup, everyone's Core, keys and signals, up", sum(
            k.size or 0 for k in traffic.calls if k.operation == "PutObject"
            and not k.key.startswith((*forge, PROBE)))),
    ):
        print(f"| {label} | {size:,} |")


def run_case(case):
    logging.getLogger("httpx").setLevel(logging.WARNING)
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"forge-hub-{case}-")).resolve()
    try:
        with pytest.MonkeyPatch.context() as monkeypatch, contextlib.ExitStack() as stack:
            monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
            monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
            traffic = Traffic(monkeypatch)
            carol, alice, bob = people = set_up_team(root, monkeypatch, stack, traffic)
            by_bob = dict(probe(traffic, bob, [carol]))
            by_alice = dict(probe(traffic, alice, [bob, carol]))
            who_signed(people, {"bob": by_bob[carol], "alice": by_alice[carol]})
            if case == "ciphertext":
                copied_ciphertext(traffic, carol, alice, bob)
            elif case == "keepers":
                split_copies(root, traffic, carol, alice, bob)
            elif case == "late":
                late_work(carol, alice, bob)
            else:
                expected = publish_and_keep(traffic, carol, alice, bob, keep_installer=case != "installer")
                pull_the_plug(root, carol, alice, bob)
                if case == "removal":
                    remove_alice(carol, alice, bob)
                calls = restore(traffic, carol, expected, alice, bob)
                report_bytes(traffic, calls)
    except BaseException:
        traceback.print_exc()
        print(f"\nStopped after {len(checks)} checks. Evidence kept in {root}", file=sys.stderr)
        raise SystemExit(1)
    shutil.rmtree(root)
    print(f"\nAll {len(checks)} checks passed.")


def main():
    if len(sys.argv) > 1:
        return run_case(sys.argv[1])
    # Each case has its own process, team and storage servers.
    runs = [(case, subprocess.Popen([sys.executable, "-W", "ignore", __file__, case], text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT))
            for case in CASES]
    failed = []
    for case, process in runs:
        output, _ = process.communicate()
        print(f"\n======== {case} ========\n{output}")
        if process.returncode:
            failed.append(case)
    if failed:
        raise SystemExit(f"Failed: {', '.join(failed)}")
    print(f"All cases passed: {', '.join(CASES)}.")


if __name__ == "__main__":
    main()
