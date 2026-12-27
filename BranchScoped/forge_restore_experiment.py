"""Can Carol restore a release from Bob's storage after Alice's is gone?

Runs a local version of the question that ends forge-availability.md.
Alice publishes a release: a Git revision and an installer that Git cannot supply.
Bob keeps a copy in his own storage, and Carol keeps only the record of it.
Then Alice's storage is deleted, Bob goes offline, and Carol starts again on an
empty device.

It uses plain Git and local folders, with no Hub, encryption or network, and
builds on forge_embedding_experiment.py.
Run from the repository root:

    .venv/bin/python BranchScoped/forge_restore_experiment.py

It exits nonzero at the first check that fails, and keeps its working directory
so the evidence can be inspected.
"""
import hashlib
import json
import os
import pathlib
import random
import shutil
import sys
import tempfile

import anyio

from forge_embedding_experiment import (
    ByteCountingStore, _dir, check, checks, commit, git, text, tree_size,
)
from cod_sync.store import StoreError
from cod_sync.protocol import CodSyncError
from cod_sync.verify import UnknownSignerError
from cod_sync_test_helpers import (
    make_cod_sync, make_repo, make_ssh_key, make_store, verifier_for,
)

BASE_BYTES = 1024 * 1024
INSTALLER_BYTES = 2 * 1024 * 1024
UNRELATED_BYTES = 512 * 1024
SEED = 322
RELEASE = "alice/releases/garden-report-1.1.json"
FORGED = "alice/releases/garden-report-1.2.json"
INSTALLER = "desk-installer.bin"


class NotTrusted(Exception):
    """What a store returned does not match what a teammate signed."""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def pin(name):
    return f"refs/peers/{name}/main"


class Person:
    """One person's device: signed records, signed source, and a project.

    The records history is shared. Each person merges the others' into their
    own and republishes the result, so everyone holds everyone's records. Each
    person writes only under their own name. The source history stays personal.
    """

    def __init__(self, root, name, keys, stores):
        self.root, self.name, self.keys, self.stores = _dir(root), name, keys, stores
        self.outer = {}
        for chain in ("records", "source"):
            self.outer[chain] = make_repo(root / chain, name)
            self.outer[chain].configure_signing(keys[name])
        self.project = _dir(root / "project")
        git(self.project, "init", "-q", "-b", "main")

    async def publish(self, chain, files):
        repo = self.outer[chain]
        for path, data in files.items():
            (repo.work_tree / path).parent.mkdir(parents=True, exist_ok=True)
            (repo.work_tree / path).write_bytes(data)
        if files:
            repo.stage(list(files))
            repo.commit(f"Add {chain}")
        store = make_store(self.stores / self.name / chain)
        await make_cod_sync(repo, store, verifier_for(*self.keys.values())).publish()

    async def publish_record(self, path, record):
        await self.publish("records", {path: json.dumps(record, indent=2).encode() + b"\n"})

    async def fetch(self, who, chain, trusted=None):
        """Fetch and verify another person's chain, and return the bytes read."""
        store = ByteCountingStore(self.stores / who / chain)
        keys = [self.keys[n] for n in trusted or self.keys]
        await make_cod_sync(self.outer[chain], store, verifier_for(*keys)).fetch(
            pin_to_ref=pin(who))
        return store.bytes

    def adopt_records(self, who):
        repo = self.outer["records"]
        if repo.has_commits():
            repo.merge(pin(who))
        else:
            repo.checkout_branch("main", pin(who))

    # -- reading records -----------------------------------------------------

    async def signed_record(self, who, path):
        """Read a record from who's copy, after checking who wrote it.

        A record belongs to the person whose name starts its path. It must have
        exactly one commit in its history, signed by that person's own key.
        """
        repo = self.outer["records"]
        author = path.split("/")[0]
        touched = text(repo.git_dir, "log", "--format=%H", pin(who), "--", path).split()
        if len(touched) != 1:
            raise NotTrusted(f"{path} was written {len(touched)} times")
        signers = await verifier_for(*self.keys.values()).verify_history(
            _async(repo), pin(who))
        if signers[touched[0]] not in verifier_for(self.keys[author]).fingerprints:
            raise NotTrusted(f"{path} was not written by {author}")
        return json.loads(git(repo.git_dir, "cat-file", "blob", f"{pin(who)}:{path}"))

    async def reported_copies(self, who, release_path):
        names = text(self.outer["records"].git_dir, "ls-tree", "-r", "--name-only", pin(who))
        copies = [await self.signed_record(who, n) for n in names.splitlines()
                  if n.startswith(f"{who}/copies/")]
        return [c for c in copies if c["release"] == release_path]

    # -- publishing and keeping ----------------------------------------------

    def bundle(self, sha, base=None):
        ref = f"refs/shared/{sha}"
        git(self.project, "update-ref", ref, sha)
        dest = self.root / "new.bundle"
        git(self.project, "bundle", "create", "-q", str(dest), ref, *([f"^{base}"] if base else []))
        return dest.read_bytes()

    async def offer_copy(self, release_path, bundles, files):
        """Upload the bytes first, then say what this storage holds and where.

        bundles is [(commit, bytes)] in the order a reader must import them.
        """
        source = {f"bundles/{sha}.bundle": data for sha, data in bundles}
        source |= {f"files/{sha256(data)}": data for data in files}
        await self.publish("source", source)
        await self.publish_record(f"{self.name}/copies/{pathlib.Path(release_path).name}", {
            "kind": "copy",
            "release": release_path,
            "bundles": [{"commit": sha, "path": f"bundles/{sha}.bundle"} for sha, _ in bundles],
            "files": {sha256(data): f"files/{sha256(data)}" for data in files},
        })

    async def restore(self, who, release):
        """Recover what who's copy holds of a release. Returns (commit, files).

        Either part is None, or absent, if the copy does not include it.
        """
        copies = await self.reported_copies(who, RELEASE)
        if not copies:
            return None, {}
        repo, copy = self.outer["source"], copies[0]
        supplied = set()
        for item in copy["bundles"]:
            path = self.root / "import.bundle"
            repo.blob_at(pin(who), item["path"], path)
            ref = f"refs/shared/{item['commit']}:refs/imported/{item['commit']}"
            git(self.project, "fetch", "-q", "--no-tags", "--no-write-fetch-head", str(path), ref)
            supplied.add(text(self.project, "rev-parse", f"refs/imported/{item['commit']}"))
        wanted = release["commit"]
        files = {}
        for name, digest in release["files"].items():
            if digest in copy["files"]:
                path = copy["files"][digest]
                if not git(repo.git_dir, "ls-tree", pin(who), "--", path):
                    continue
                data = git(repo.git_dir, "cat-file", "blob", f"{pin(who)}:{path}")
                if sha256(data) != digest:
                    raise NotTrusted(f"{name} does not match the release")
                files[name] = data
        return (wanted if wanted in supplied else None), files


def _async(repo):
    from cod_sync.async_repo import Repo
    return Repo(repo.git_dir)


async def club(root, keys, *, installer_keeper="bob", tamper=None):
    """Play the story up to the moment Alice's storage is gone and Bob is offline."""
    stores = root / "stores"
    alice, bob, carol = (Person(root / n, n, keys, stores) for n in ("alice", "bob", "carol"))
    rng = random.Random(SEED)
    base = commit(alice.project, {"map.bin": rng.randbytes(BASE_BYTES)}, "Print beds in order")
    simulator = commit(alice.project, {"dry.bin": rng.randbytes(UNRELATED_BYTES)}, "Simulate")
    git(alice.project, "checkout", "-q", "-B", "main", base)
    release_commit = commit(alice.project, {"print.txt": b"two lists\n"}, "Choose a list")
    installer = rng.randbytes(INSTALLER_BYTES)
    release = {"kind": "release", "name": "garden-report", "version": "1.1",
               "commit": release_commit, "files": {INSTALLER: sha256(installer)}}

    # Alice publishes her work in pieces. Her own storage is the first copy.
    await alice.publish("source", {f"bundles/{base}.bundle": alice.bundle(base)})
    await alice.publish("source", {f"bundles/{simulator}.bundle": alice.bundle(simulator, base)})
    await alice.publish_record(RELEASE, release)
    base_bundle = alice.bundle(base)
    change_bundle = alice.bundle(release_commit, base)
    await alice.offer_copy(RELEASE, [(base, base_bundle), (release_commit, change_bundle)],
                           [installer])

    # Carol keeps the records only.
    await carol.fetch("alice", "records")
    carol.adopt_records("alice")
    await carol.publish("records", {})

    # Bob keeps the release, repacked as one bundle that needs nothing else.
    sizes = {"keep": await bob.fetch("alice", "records") + await bob.fetch("alice", "source")}
    bob.adopt_records("alice")
    commit_found, files = await bob.restore("alice", await bob.signed_record("alice", RELEASE))
    whole_bundle = bob.bundle(commit_found)
    kept = [files[INSTALLER]] if installer_keeper != "dave" else []
    if tamper == "record":
        await bob.publish_record(RELEASE, release | {"files": {INSTALLER: sha256(b"swapped")}})
        await bob.publish_record(FORGED, release | {"version": "1.2"})
    if tamper == "installer":
        digest = release["files"][INSTALLER]
        await bob.publish("source", {f"files/{digest}": b"swapped"})
        await bob.publish("source", {f"bundles/{commit_found}.bundle": whole_bundle})
        await bob.publish_record(f"bob/copies/{pathlib.Path(RELEASE).name}", {
            "kind": "copy", "release": RELEASE,
            "bundles": [{"commit": commit_found, "path": f"bundles/{commit_found}.bundle"}],
            "files": {digest: f"files/{digest}"}})
    else:
        await bob.offer_copy(RELEASE, [(commit_found, whole_bundle)], kept)

    if installer_keeper == "dave":
        dave = Person(root / "dave", "dave", keys, stores)
        await dave.offer_copy(RELEASE, [], [files[INSTALLER]])
        dave.root.rename(root / "dave-is-offline")
    if installer_keeper is None:
        # Bob still advertises the installer, but his latest tree no longer has it.
        repo = bob.outer["source"]
        (repo.work_tree / "files" / sha256(installer)).unlink()
        repo.stage()
        repo.commit("Remove installer")
        await bob.publish("source", {})

    sizes |= {
        "alice_store": tree_size(stores / "alice"), "bob_store": tree_size(stores / "bob"),
        "carol_store": tree_size(stores / "carol"),
        "whole": len(whole_bundle), "change": len(change_bundle), "installer": len(installer),
    }
    expected = {
        "commit": git(alice.project, "cat-file", "commit", release_commit),
        "history": text(alice.project, "rev-list", "--objects", release_commit).splitlines(),
        "installer": installer, "simulator": simulator,
    }
    shutil.rmtree(alice.root)
    shutil.rmtree(stores / "alice")
    bob.root.rename(root / "bob-is-offline")
    carol.root.rename(root / "carols-broken-computer")
    return Person(root / "carols-new-computer", "carol", keys, stores), release, expected, sizes


async def restore_run(root, keys):
    print("\nAlice is gone, and Bob kept everything")
    carol, release, expected, sizes = await club(root, keys)
    try:
        await carol.fetch("alice", "source")
        gone = False
    except (StoreError, CodSyncError):
        gone = True
    check("Alice's storage no longer answers", gone)

    records = await carol.fetch("carol", "records")
    found = await carol.signed_record("carol", RELEASE)
    check("Carol's own storage still has the release record, signed by Alice", found == release)
    records += await carol.fetch("bob", "records")
    check("Bob's records report a copy, signed by Bob",
          len(await carol.reported_copies("bob", RELEASE)) == 1)
    source = await carol.fetch("bob", "source")
    commit_found, files = await carol.restore("bob", found)
    check("Carol recovers the exact release commit and its whole history",
          commit_found == release["commit"]
          and git(carol.project, "cat-file", "commit", commit_found) == expected["commit"]
          and text(carol.project, "rev-list", "--objects", commit_found).splitlines()
          == expected["history"])
    check("Git finds nothing missing or damaged in it",
          git(carol.project, "fsck", "--full", "--strict") is not None)
    check("Carol recovers the exact installer", files == {INSTALLER: expected["installer"]})
    check("Bob's copy left out Alice's unrelated simulator",
          expected["simulator"] not in text(
              carol.project, "cat-file", "--batch-all-objects", "--batch-check"))

    # A stricter reader, who has forgotten Alice's key along with her membership.
    strict = Person(root / "strict", "carol", keys, carol.stores)
    others = ("bob", "carol")
    await strict.fetch("bob", "source", trusted=others)
    check("Bob's source can be checked without Alice's key", True)
    try:
        await strict.fetch("bob", "records", trusted=others)
        refused = False
    except UnknownSignerError:
        refused = True
    check("the records cannot: a reader who drops Alice's key refuses them", refused)

    print("\n| What | Bytes |\n| --- | --- |")
    for label, size in (
        ("Alice's storage, before she left", sizes["alice_store"]),
        ("Bob downloads to keep 1.1", sizes["keep"]),
        ("Bob's storage", sizes["bob_store"]),
        ("Carol's storage (records only)", sizes["carol_store"]),
        ("Carol downloads: records", records),
        ("Carol downloads: Bob's source", source),
        ("Installer", sizes["installer"]),
        ("Release source as one whole bundle", sizes["whole"]),
        ("Release source as a change to the base", sizes["change"]),
    ):
        print(f"| {label} | {size:,} |")


async def missing_installer_run(root, keys):
    print("\nBob kept only the source and Dave kept only the installer")
    keys = keys | {"dave": make_ssh_key(root, "dave")}
    carol, release, expected, _ = await club(root, keys, installer_keeper="dave")
    for who, chain in (("carol", "records"), ("bob", "records"), ("bob", "source")):
        await carol.fetch(who, chain)
    commit_found, files = await carol.restore("bob", await carol.signed_record("carol", RELEASE))
    check("Carol still recovers the source", commit_found == release["commit"])
    check("the installer is reported missing, by name",
          [n for n in release["files"] if n not in files] == [INSTALLER])
    await carol.fetch("dave", "records")
    await carol.fetch("dave", "source")
    commit_found, files = await carol.restore("dave", await carol.signed_record("carol", RELEASE))
    check("Dave supplies the installer without getting credit for Bob's source",
          commit_found is None and files == {INSTALLER: expected["installer"]})


async def stale_copy_run(root, keys):
    print("\nBob removed the advertised installer from his current copy")
    carol, _, _, _ = await club(root, keys, installer_keeper=None)
    for who, chain in (("carol", "records"), ("bob", "records"), ("bob", "source")):
        await carol.fetch(who, chain)
    release = await carol.signed_record("carol", RELEASE)
    copy, = await carol.reported_copies("bob", RELEASE)
    check("Bob still advertises the installer", release["files"][INSTALLER] in copy["files"])
    commit_found, files = await carol.restore("bob", release)
    check("Carol recovers the source despite the stale offer", commit_found == release["commit"])
    check("Carol can name the missing installer", release["files"].keys() - files.keys() == {INSTALLER})


async def tampering_run(root, keys):
    print("\nBob's copy is not what Alice released")
    carol, release, _, _ = await club(_dir(root / "installer"), keys, tamper="installer")
    for who, chain in (("carol", "records"), ("bob", "records"), ("bob", "source")):
        await carol.fetch(who, chain)
    try:
        await carol.restore("bob", await carol.signed_record("carol", RELEASE))
        reason = ""
    except NotTrusted as exc:
        reason = str(exc)
    check("a swapped installer is refused", reason == f"{INSTALLER} does not match the release")

    carol, release, _, _ = await club(_dir(root / "record"), keys, tamper="record")
    await carol.fetch("carol", "records")
    await carol.fetch("bob", "records")
    for path, why, what in (
        (RELEASE, "was written 2 times", "a release record that Bob rewrote is refused"),
        (FORGED, "was not written by alice", "a release Bob announced in Alice's name is refused"),
    ):
        try:
            await carol.signed_record("bob", path)
            reason = ""
        except NotTrusted as exc:
            reason = str(exc)
        check(what, why in reason)
    check("Carol's own copy of that record is unaffected",
          await carol.signed_record("carol", RELEASE) == release)


def main():
    # Keep the developer's own Git settings and SSH agent out of the results.
    os.environ.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
    os.environ.pop("SSH_AUTH_SOCK", None)
    root = pathlib.Path(tempfile.mkdtemp(prefix="forge-restore-")).resolve()
    try:
        keys = {name: make_ssh_key(root, name) for name in ("alice", "bob", "carol")}
        for run in (restore_run, missing_installer_run, stale_copy_run, tampering_run):
            anyio.run(run, _dir(root / run.__name__), keys)
    except BaseException:
        print(f"\nStopped after {len(checks)} checks. Evidence kept in {root}", file=sys.stderr)
        raise
    shutil.rmtree(root)
    print(f"\nAll {len(checks)} checks passed.")


if __name__ == "__main__":
    main()
