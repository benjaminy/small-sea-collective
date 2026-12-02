"""Can cod-sync chains on Dropbox and Google Drive be read through direct links?

Alice's devices publish into her storage with her token; Bob reads with no
credential at all, starting from one fixed URL for her latest-link.yaml and
following the URLs each signed link carries (Documentation/dropbox-drive-reads.md).
For each provider the experiment runs:

1. setup: an empty berth whose latest-link.yaml already has a URL;
2. Bob reads the empty berth and finds no chain;
3. Alice's first device publishes, and Bob fetches;
4. Alice's second device fetches with her token, commits, and extends the chain,
   which needs the current archived link's URL from an owner-side lookup;
5. Bob fetches the new link, and a new reader with no history walks the whole chain;
6. both devices publish competing commits at once, and exactly one wins;
7. on a new berth, two devices publish first heads at once, and exactly one wins.

It talks to the providers directly, which only experiments may do.
It needs SMALL_SEA_REAL_PROVIDERS pointing at the providers file that the probes
in this directory describe, and runs each provider whose section is present:

    [dropbox]
    access_token = "..."      # or client_id, client_secret and refresh_token

    [gdrive]
    client_id = "..."
    client_secret = "..."
    refresh_token = "..."     # from probe_gdrive_reads.py --login

    SMALL_SEA_REAL_PROVIDERS=/path/to/providers.toml uv run pytest Experiments/real_providers/test_direct_links.py -s

Each run leaves one ss-direct-<random> folder per berth behind.
"""

import os
import pathlib
import time
import tomllib
import uuid

import anyio
import httpx
import pytest

from cod_sync.async_repo import Repo as AsyncRepo
from cod_sync.format import DIRECT_LINKS_KEY, decode_link
from cod_sync.protocol import CodSync, PublicationFailedError
from cod_sync.repo import Repo
from cod_sync.store import ObjectNotFoundError

from direct_link_stores import DirectLinkReader, DriveOwnerStore, DropboxOwnerStore
from small_sea_hub.adapters.oauth import refresh_dropbox_token, refresh_google_token

CONFIG_ENV = "SMALL_SEA_REAL_PROVIDERS"
PROVIDERS = {"dropbox": refresh_dropbox_token, "gdrive": refresh_google_token}

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _config():
    path = os.environ.get(CONFIG_ENV)
    if not path:
        pytest.skip(f"set {CONFIG_ENV} to run against real providers")
    return tomllib.loads(pathlib.Path(path).read_text())


def _token(provider, section):
    if section.get("access_token"):
        return section["access_token"]
    token, _ = PROVIDERS[provider](section["client_id"], section["client_secret"], section["refresh_token"])
    return token


def make_repo(path, name):
    path.mkdir(parents=True)
    repo = Repo.init(path / ".git").with_work_tree(path)
    repo.config("user.email", f"{name}@test")
    repo.config("user.name", name)
    repo.config("commit.gpgsign", "false")
    return repo


def commit_file(repo, name, content):
    (repo.work_tree / name).write_text(content)
    repo.stage([name])
    return repo.commit(f"write {name}")


def cod_sync(repo, store):
    return CodSync(AsyncRepo(repo.git_dir, repo.work_tree, env=repo.env), store)


def files(repo):
    return sorted(p.name for p in repo.work_tree.iterdir() if p.name != ".git")


async def set_up_berth(provider, client, token):
    name = f"ss-direct-{uuid.uuid4().hex[:12]}"
    if provider == "dropbox":
        store, head_url = await DropboxOwnerStore.set_up(client, token, f"/{name}")
        return store, head_url, lambda: DropboxOwnerStore(client, token, store.folder)
    store, head_url = await DriveOwnerStore.set_up(client, token, name)
    return store, head_url, lambda: DriveOwnerStore(client, token, store.folder_id, store.head_id)


async def publish_outcome(repo, store):
    try:
        return (await cod_sync(repo, store).publish()).disposition
    except PublicationFailedError as exc:
        # A loser that wrote its head and lost the compare-and-swap reports
        # write_phase "head" and the store's conflict as the cause; one that
        # saw the winner's head before writing reports neither.
        cause = f"{type(exc.cause).__name__}: {exc.cause}" if exc.cause else None
        return f"{type(exc).__name__}(write_phase={exc.write_phase}, cause={cause})"


async def race(first, second):
    """Publish two (repo, store) pairs at once; return both outcomes."""
    outcomes = {}

    async def run(key, repo, store):
        outcomes[key] = await publish_outcome(repo, store)

    async with anyio.create_task_group() as group:
        group.start_soon(run, "first", *first)
        group.start_soon(run, "second", *second)
    return outcomes["first"], outcomes["second"]


@pytest.mark.parametrize("provider", ["dropbox", "gdrive"])
async def test_direct_link_chain(provider, tmp_path):
    config = _config()
    if provider not in config:
        pytest.skip(f"no [{provider}] section")
    token = _token(provider, config[provider])
    started = time.monotonic()

    def step(message):
        print(f"[{provider} {time.monotonic() - started:6.1f}s] {message}")

    async with httpx.AsyncClient() as client:
        # 1. Setup.
        _, head_url, owner_store = await set_up_berth(provider, client, token)
        step(f"berth set up; Bob's one URL: {head_url}")

        # 2. Bob reads the empty berth.
        with pytest.raises(ObjectNotFoundError):
            await DirectLinkReader(client, head_url).get_latest_link()
        step("Bob sees no chain yet")

        # 3. Alice's first device publishes; Bob fetches.
        alice1 = make_repo(tmp_path / "alice1", "alice")
        commit_file(alice1, "a.txt", "from Alice's first device\n")
        assert await publish_outcome(alice1, owner_store()) == "published"
        step("Alice's first device published")

        bob = make_repo(tmp_path / "bob", "bob")
        bob_reader = DirectLinkReader(client, head_url)
        fetched = await cod_sync(bob, bob_reader).fetch()
        bob.checkout_branch("main", fetched.observed_head)
        assert files(bob) == ["a.txt"]
        step(f"Bob fetched the first head anonymously ({bob_reader.requests} requests)")

        # 4. Alice's second device fetches with her token and extends the chain.
        alice2 = make_repo(tmp_path / "alice2", "alice")
        fetched = await cod_sync(alice2, owner_store()).fetch()
        alice2.checkout_branch("main", fetched.observed_head)
        commit_file(alice2, "b.txt", "from Alice's second device\n")
        assert await publish_outcome(alice2, owner_store()) == "published"
        head = decode_link((await owner_store().get_latest_link())[0])
        assert set(head.extensions[DIRECT_LINKS_KEY]) == {"bundle", "previous_link"}
        step("Alice's second device extended the chain")

        # 5. Bob catches up; a reader with no history walks the whole chain.
        bob_reader = DirectLinkReader(client, head_url)
        fetched = await cod_sync(bob, bob_reader).fetch()
        bob.checkout_branch("main", fetched.observed_head)
        assert files(bob) == ["a.txt", "b.txt"]
        step(f"Bob fetched the second head ({fetched.links_read} links read, "
             f"{fetched.bundles_downloaded} bundles, {bob_reader.requests} requests)")

        carol = make_repo(tmp_path / "carol", "carol")
        carol_reader = DirectLinkReader(client, head_url)
        fetched = await cod_sync(carol, carol_reader).fetch()
        carol.checkout_branch("main", fetched.observed_head)
        assert files(carol) == ["a.txt", "b.txt"]
        assert fetched.bundles_downloaded == 2
        step(f"a new reader walked the whole chain ({fetched.links_read} links read, "
             f"{fetched.bundles_downloaded} bundles, {carol_reader.requests} requests)")

        # 6. Both devices publish competing commits at once.
        fetched = await cod_sync(alice1, owner_store()).fetch()
        alice1.checkout_branch("main", fetched.observed_head)
        commit_file(alice1, "c1.txt", "first device, racing\n")
        commit_file(alice2, "c2.txt", "second device, racing\n")
        outcomes = await race((alice1, owner_store()), (alice2, owner_store()))
        step(f"racing publications: {outcomes}")
        assert sorted(outcomes).count("published") == 1
        winner = alice1 if outcomes[0] == "published" else alice2
        stored = decode_link((await owner_store().get_latest_link())[0])
        assert stored.head == winner.resolve_ref("refs/heads/main")

        # 7. Two first publications race on a new berth.
        _, _, fresh_store = await set_up_berth(provider, client, token)
        first = make_repo(tmp_path / "first", "alice")
        commit_file(first, "x.txt", "one first head\n")
        second = make_repo(tmp_path / "second", "alice")
        commit_file(second, "y.txt", "another first head\n")
        outcomes = await race((first, fresh_store()), (second, fresh_store()))
        step(f"racing first publications: {outcomes}")
        assert sorted(outcomes).count("published") == 1
