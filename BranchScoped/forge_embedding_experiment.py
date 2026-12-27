"""Can Bob recover the revision he was asked to review after Alice replaces it?

Runs the first experiment in forge-embedding.md: a project's Git history travels
as bundle files inside a signed Cod Sync history, and a second Cod Sync history
carries the review records that name those bundles.
It uses plain Git and local folders, with no Hub, encryption or network.

Run from the repository root:

    .venv/bin/python BranchScoped/forge_embedding_experiment.py

It exits nonzero at the first check that fails, and keeps its working directory
so the evidence can be inspected.
"""
import json
import os
import pathlib
import random
import shutil
import subprocess
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "packages" / "cod-sync" / "tests"))

import anyio  # noqa: E402

from cod_sync.async_repo import Repo as AsyncRepo  # noqa: E402
from cod_sync.repo import Repo  # noqa: E402
from cod_sync.store import LocalFolderStore  # noqa: E402
from cod_sync.verify import UnknownSignerError, UnsignedCommitError  # noqa: E402
from cod_sync_test_helpers import (  # noqa: E402
    all_refs,
    make_cod_sync,
    make_repo,
    make_ssh_key,
    make_store,
    verifier_for,
)

PIN = "refs/peers/alice/main"
REQUEST = "requests/garden-headings"
DRAFT_MARKER = b"DRAFT-MARKER-7f3a: do not share"
STABLE_BYTES = 1024 * 1024
B_PHOTO_BYTES = 512 * 1024
SEED = 322

checks = []


def check(what, ok):
    if not ok:
        raise SystemExit(f"FAILED: {what}")
    checks.append(what)
    print(f"  ok  {what}")


def git(git_dir, *args, data=None):
    # Fixed dates and names make the project's commit IDs the same on every run.
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="Project Author", GIT_AUTHOR_EMAIL="author@test",
        GIT_COMMITTER_NAME="Project Author", GIT_COMMITTER_EMAIL="author@test",
        GIT_AUTHOR_DATE="2026-01-05T09:00:00Z", GIT_COMMITTER_DATE="2026-01-05T09:00:00Z",
    )
    done = subprocess.run(
        ["git", "-C", str(git_dir), *args], env=env, input=data, capture_output=True
    )
    if done.returncode:
        raise RuntimeError(f"git {args} failed: {done.stderr.decode()}")
    return done.stdout


def text(git_dir, *args):
    return git(git_dir, *args).decode().strip()


def tree_size(path):
    return sum(p.stat().st_size for p in pathlib.Path(path).rglob("*") if p.is_file())


def commit(repo, files, message):
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return text(repo, "rev-parse", "HEAD")


class ByteCountingStore:
    """Count the payload bytes a reader takes from a store, repeats included."""

    def __init__(self, path):
        self.inner = LocalFolderStore(str(path))
        self.bytes = 0
        self.reads = 0

    def _count(self, size):
        self.bytes += size
        self.reads += 1

    async def get_latest_link(self):
        data, etag = await self.inner.get_latest_link()
        self._count(len(data))
        return data, etag

    async def get_link(self, link_uid):
        data = await self.inner.get_link(link_uid)
        self._count(len(data))
        return data

    async def download_bundle(self, bundle_uid, local_path):
        await self.inner.download_bundle(bundle_uid, local_path)
        self._count(pathlib.Path(local_path).stat().st_size)


class Alice:
    """Alice's project and the two signed histories she publishes."""

    def __init__(self, root, stores, key):
        self.root, self.stores = root, stores
        self.outer = {}
        for chain in ("records", "source"):
            repo = make_repo(root / chain, "alice")
            repo.configure_signing(key)
            self.outer[chain] = repo, make_cod_sync(
                repo, make_store(stores / chain), verifier_for(key)
            )
        self.entries = 0

        project = self.project = root / "project"
        project.mkdir()
        git(project, "init", "-q", "-b", "main")
        rng = random.Random(SEED)
        commit(project, {"beds.txt": b"North\nSouth\n"}, "List the beds")
        self.H = commit(
            project,
            {"map.bin": rng.randbytes(STABLE_BYTES), "print.txt": b"walking order\n"},
            "Print beds in walking order",
        )
        git(project, "checkout", "-q", "-b", "draft")
        self.draft = commit(project, {"private.txt": DRAFT_MARKER}, "Private draft")
        self.draft_blob = text(project, "rev-parse", "HEAD:private.txt")
        # C is never published. It shows what bundling a revision built on the draft leaks.
        self.C = commit(project, {"print.txt": b"built on the draft\n"}, "Follow the draft")
        git(project, "checkout", "-q", "-B", "work", self.H)
        self.A = commit(project, {"print.txt": b"A: headings once\n"}, "Add headings")
        self.photo = rng.randbytes(B_PHOTO_BYTES)

    def replace_a_with_b(self):
        git(self.project, "checkout", "-q", "-B", "work", self.H)
        self.B = commit(
            self.project,
            {"print.txt": b"B: headings on every page\n", "photo.bin": self.photo},
            "Repeat headings on every page",
        )

    def bundle(self, sha, dest, base=None):
        """Bundle sha and its history, leaving out what base already has."""
        ref = f"refs/shared/{sha}"
        git(self.project, "update-ref", ref, sha)
        git(self.project, "bundle", "create", "-q", str(dest), ref, *([f"^{base}"] if base else []))

    async def _publish(self, chain, path, message):
        repo, cod_sync = self.outer[chain]
        repo.stage([path])
        repo.commit(message)
        await cod_sync.publish()

    async def publish_source(self, sha, base=None):
        path = f"bundles/{sha}.bundle"
        dest = self.root / "source" / path
        dest.parent.mkdir(exist_ok=True)
        self.bundle(sha, dest, base)
        await self._publish("source", path, "Add source")

    async def publish_record(self, directory, **record):
        self.entries += 1
        path = f"{directory}/{self.entries:04}.json"
        dest = self.root / "records" / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(record, indent=2) + "\n")
        await self._publish("records", path, "Add record")

    async def publish_revision_record(self, directory, sha, base=None):
        await self.publish_record(
            directory,
            kind="revision",
            commit=sha,
            source_chain="source",
            bundle=f"bundles/{sha}.bundle",
            prerequisites=[{"commit": base, "bundle": f"bundles/{base}.bundle"}] if base else [],
        )


class Reader:
    """Someone with Alice's key who reads her stores and keeps their own project."""

    def __init__(self, root, stores, key):
        self.root, self.stores, self.key = root, stores, key
        self.outer = {c: make_repo(root / c, "reader") for c in ("records", "source")}
        self.reads = {"records": 0, "source": 0}
        self.project = root / "project"
        self.project.mkdir()
        git(self.project, "init", "-q", "-b", "mine")
        commit(self.project, {"mine.txt": b"my own work\n"}, "My own work")
        (self.project / "unsaved.txt").write_bytes(b"not committed yet\n")
        self.before = self.local_state()

    def local_state(self):
        return (
            text(self.project, "symbolic-ref", "HEAD"),
            text(self.project, "rev-parse", "HEAD"),
            text(self.project, "status", "--porcelain"),
            {
                p.name: p.read_bytes()
                for p in self.project.iterdir() if p.is_file()
            },
        )

    async def fetch(self, chain):
        """Fetch and verify a chain, and return how many bytes that read."""
        store = ByteCountingStore(self.stores / chain)
        try:
            await make_cod_sync(self.outer[chain], store, verifier_for(self.key)).fetch(
                pin_to_ref=PIN
            )
        finally:
            self.reads[chain] += store.reads
        return store.bytes

    def files(self, chain):
        """List the files at the verified pin, the only outer history we ever use."""
        repo = self.outer[chain]
        if repo.resolve_ref(PIN) is None:
            return []
        return text(repo.git_dir, "ls-tree", "-r", "--name-only", PIN).splitlines()

    def entries(self, directory):
        git_dir = self.outer["records"].git_dir
        return [
            json.loads(git(git_dir, "cat-file", "blob", f"{PIN}:{name}"))
            for name in sorted(self.files("records"))
            if name.startswith(directory + "/")
        ]

    def revisions(self):
        """The commits offered under the review request, oldest first."""
        return [e for e in self.entries(REQUEST) if e["kind"] == "revision"]

    def import_bundle(self, sha, path):
        self.outer["source"].blob_at(PIN, path, self.root / "import.bundle")
        git(
            self.project, "fetch", "-q", "--no-tags", "--no-write-fetch-head",
            str(self.root / "import.bundle"), f"refs/shared/{sha}:refs/imported/{sha}",
        )
        (self.root / "import.bundle").unlink()

    def import_revision(self, record):
        for need in record["prerequisites"]:
            if not self.has(need["commit"]):
                self.import_bundle(need["commit"], need["bundle"])
        self.import_bundle(record["commit"], record["bundle"])

    def has(self, sha):
        return subprocess.run(
            ["git", "-C", str(self.project), "cat-file", "-e", f"{sha}^{{commit}}"],
            capture_output=True,
        ).returncode == 0

    def snapshot(self, sha):
        """The recovered commit object and every file in its tree."""
        names = text(self.project, "ls-tree", "-r", "--name-only", sha).splitlines()
        return (
            git(self.project, "cat-file", "commit", sha),
            {n: git(self.project, "cat-file", "blob", f"{sha}:{n}") for n in names},
        )


def found_draft(scratch, bundles, alice):
    """Unpack bundles together and look for the draft's commit, blob or text."""
    scratch.mkdir()
    git(scratch, "init", "-q", "--bare")
    for path in bundles:
        git(scratch, "bundle", "unbundle", str(path))
    listing = text(scratch, "cat-file", "--batch-all-objects", "--batch-check").splitlines()
    ids = {line.split()[0] for line in listing}
    blobs = [line.split()[0] for line in listing if line.split()[1] == "blob"]
    return (
        alice.draft in ids
        or alice.draft_blob in ids
        or any(DRAFT_MARKER in git(scratch, "cat-file", "blob", b) for b in blobs)
    )


async def publish_h(alice):
    await alice.publish_source(alice.H)
    await alice.publish_revision_record("project", alice.H)


async def publish_a(alice):
    await alice.publish_source(alice.A, alice.H)
    await alice.publish_revision_record(REQUEST, alice.A, alice.H)
    await alice.publish_record(REQUEST, kind="comment", about=alice.A, text="Is this clear?")


async def replacement_run(root, key, other_key):
    print("\nReplacement and recovery")
    stores = root / "stores"
    alice = Alice(root / "alice", stores, key)
    retained = []

    def measure_stores(when):
        retained.append((when, tree_size(stores / "records"), tree_size(stores / "source")))

    await publish_h(alice)
    measure_stores("H")

    stranger = Reader(_dir(root / "stranger"), stores, other_key)
    for chain in ("records", "source"):
        try:
            await stranger.fetch(chain)
            refused = False
        except UnknownSignerError:
            refused = True
        check(f"a reader expecting another key refuses the {chain} chain",
              refused and stranger.files(chain) == [])

    returning = Reader(_dir(root / "returning"), stores, key)
    await returning.fetch("records")
    await returning.fetch("source")
    returning.import_revision(returning.entries("project")[0])

    heads = [{c: r.head() for c, (r, _) in alice.outer.items()}]
    await publish_a(alice)
    measure_stores("A and a comment")
    heads.append({c: r.head() for c, (r, _) in alice.outer.items()})
    alice.replace_a_with_b()
    await alice.publish_source(alice.B, alice.H)
    await alice.publish_revision_record(REQUEST, alice.B, alice.H)
    measure_stores("B")
    heads.append({c: r.head() for c, (r, _) in alice.outer.items()})

    base = text(alice.project, "merge-base", alice.A, alice.B)
    check("Alice's branch moved sideways: neither A nor B contains the other", base == alice.H)
    check("both outer histories only moved forward", all(
        old[c] != new[c] and alice.outer[c][0].is_ancestor(old[c], new[c])
        for old, new in zip(heads, heads[1:]) for c in old
    ))

    names = {"H": alice.H, "A": alice.A, "B": alice.B}
    # Expected contents, taken from Alice only so the checks can compare with them.
    expected = {n: Reader.snapshot(alice, sha) for n, sha in names.items()}
    inner = {n: (alice.root / "source" / "bundles" / f"{sha}.bundle").stat().st_size
             for n, sha in names.items()}
    baseline = root / "baseline"
    baseline.mkdir()
    git(baseline, "init", "-q", "--bare")
    git(baseline, "fetch", "-q", str(alice.project), f"refs/shared/{alice.H}:refs/heads/main")
    git(baseline, "repack", "-adq")
    project_size = sum(p.stat().st_size for p in baseline.rglob("*.pack"))
    leaky = root / "leaky.bundle"
    alice.bundle(alice.C, leaky, alice.H)

    alice.root.rename(root / "alice-is-offline")

    bob = Reader(_dir(root / "bob"), stores, key)
    newcomer = {"records": await bob.fetch("records")}
    offered = bob.revisions()
    comments = [e["text"] for e in bob.entries(REQUEST) if e["kind"] == "comment"]
    check("from records alone Bob reads the comment", comments == ["Is this clear?"])
    check("from records alone Bob sees B as current and can still find A",
          [r["commit"] for r in offered] == [alice.A, alice.B])
    check("reading records took no reads from the source store", bob.reads["source"] == 0)
    check("Bob has none of Alice's commits yet", not any(bob.has(s) for s in names.values()))

    newcomer["source"] = await bob.fetch("source")
    arrived = {pathlib.Path(f).stem for f in bob.files("source")}
    check("asking for A brought the bundles for H, A and also B", arrived == set(names.values()))
    bob.import_revision(offered[0])
    check("Bob recovers exactly H and A, and does not import B",
          all(bob.snapshot(names[n]) == expected[n] for n in "HA") and not bob.has(alice.B))
    bob.import_revision(offered[1])
    check("Bob recovers exactly B", bob.snapshot(alice.B) == expected["B"])
    check("imported revisions sit under their own refs",
          set(all_refs(Repo(bob.project / ".git"))) ==
          {"refs/heads/mine"} | {f"refs/imported/{s}" for s in names.values()})
    check("Bob's branch, checkout and uncommitted file did not change",
          bob.local_state() == bob.before)

    try:
        await verifier_for(key).verify_history(AsyncRepo(bob.project / ".git"), alice.A)
        unsigned = False
    except UnsignedCommitError:
        unsigned = True
    check("the project commits inside the signed outer history are unsigned", unsigned)

    shared = []
    for name in ("H", "A", "B"):
        shared.append(root / f"{name}.bundle")
        bob.outer["source"].blob_at(PIN, f"bundles/{names[name]}.bundle", shared[-1])
    check("the shared bundles do not contain Alice's draft",
          not found_draft(root / "inspect", shared, alice))
    check("the same inspection does find the draft in a revision built on it",
          found_draft(root / "inspect-leaky", [shared[0], leaky], alice))

    back = {c: await returning.fetch(c) for c in ("records", "source")}
    returning.import_revision(returning.revisions()[0])
    check("the returning reader recovers exactly A", returning.snapshot(alice.A) == expected["A"])
    check("the returning reader's branch and checkout did not change",
          returning.local_state() == returning.before)
    idle = {c: await returning.fetch(c) for c in ("records", "source")}

    print("\n| Provider keeps after | Records | Source | Total | Growth |\n| --- | --- | --- | --- | --- |")
    previous = 0
    for when, records, source in retained:
        total = records + source
        print(f"| {when} | {records:,} | {source:,} | {total:,} | {total - previous:,} |")
        previous = total
    print("\n| Reader downloads | Records | Source |\n| --- | --- | --- |")
    for who, cost in (("Newcomer, to get A", newcomer), ("Reader who had H, to get A", back),
                      ("Same reader, nothing new", idle)):
        print(f"| {who} | {cost['records']:,} | {cost['source']:,} |")
    print("\n| Size | Bytes |\n| --- | --- |")
    print(f"| Project at H, as one Git pack | {project_size:,} |")
    for name, size in inner.items():
        print(f"| Inner bundle {name} | {size:,} |")
    print("\n| Bob's disk after importing H, A and B | Bytes |\n| --- | --- |")
    for chain, repo in bob.outer.items():
        print(f"| Outer {chain}, Git data | {tree_size(repo.git_dir):,} |")
    git_data = tree_size(bob.project / ".git")
    print(f"| Inner project, Git data | {git_data:,} |")
    print(f"| Inner project, checked-out files | {tree_size(bob.project) - git_data:,} |")


async def interruption_run(root, key):
    print("\nInterrupted publication")
    stores = root / "stores"
    alice = Alice(root / "alice", stores, key)
    await publish_h(alice)
    await publish_a(alice)
    reader = Reader(_dir(root / "reader"), stores, key)
    await reader.fetch("records")
    await reader.fetch("source")
    known = set(reader.files("source"))

    alice.replace_a_with_b()
    await alice.publish_source(alice.B, alice.H)
    source_head = (stores / "source" / "latest-link.yaml").read_bytes()

    await reader.fetch("records")
    check("before the record appears, the request still names only A",
          [r["commit"] for r in reader.revisions()] == [alice.A])
    await reader.fetch("source")
    (extra,) = set(reader.files("source")) - known
    # The reader takes the commit ID from the bundle, since no record names it.
    reader.outer["source"].blob_at(PIN, extra, root / "extra.bundle")
    found = text(root, "bundle", "list-heads", str(root / "extra.bundle")).split()[0]
    reader.import_revision(reader.revisions()[0])
    reader.import_bundle(found, extra)
    check("the reader can already open B without its record", found == alice.B and
          git(reader.project, "cat-file", "blob", f"{found}:photo.bin") == alice.photo)
    print("      from the bundle alone: "
          + text(reader.project, "log", "-1", "--format=%s, by %an, on top of %p", found))

    await alice.publish_revision_record(REQUEST, alice.B, alice.H)
    await reader.fetch("records")
    check("after Alice resumes, B is current and A is still listed",
          [r["commit"] for r in reader.revisions()] == [alice.A, alice.B])
    check("A is still recoverable", reader.has(alice.A)
          and f"bundles/{alice.A}.bundle" in reader.files("source"))
    check("resuming did not touch the source chain",
          (stores / "source" / "latest-link.yaml").read_bytes() == source_head)


def _dir(path):
    path.mkdir()
    return path


def main():
    # Keep the developer's own Git settings and SSH agent out of the results.
    os.environ.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
    os.environ.pop("SSH_AUTH_SOCK", None)
    root = pathlib.Path(tempfile.mkdtemp(prefix="forge-embedding-")).resolve()
    try:
        key, other_key = make_ssh_key(root, "alice"), make_ssh_key(root, "stranger")
        anyio.run(replacement_run, _dir(root / "replacement"), key, other_key)
        anyio.run(interruption_run, _dir(root / "interruption"), key)
    except BaseException:
        print(f"\nStopped after {len(checks)} checks. Evidence kept in {root}", file=sys.stderr)
        raise
    shutil.rmtree(root)
    print(f"\nAll {len(checks)} checks passed.")


if __name__ == "__main__":
    main()
