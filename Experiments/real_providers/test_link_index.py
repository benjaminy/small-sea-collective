"""Option A on Dropbox and Google Drive: a per-berth path index, with option B for comparison.

Documentation/dropbox-drive-hub-design.md proposes that the owner's Hub keep
link-index.yaml, mapping each path to its anonymous URL, and that readers hold
only the index's URL. This experiment checks what the sketch says A needs
before it goes into the Hub:

- test_two_writers_claim_one_path: two devices create one path at once
  through one index; exactly one wins, and everyone reads the winner's bytes.
  A device whose index write lands but whose reply is lost still reports
  success on retry, and keeps its file.
- test_index_chain: real cod-sync chains through the index, with one index
  update per new object and with the bundle's and link's entries batched
  into one update before the head write: an idle poll
  doesn't refetch the index, a reader whose index is older than the head
  catches up, a second device extends the chain, and racing publications
  leave exactly one winner, and the loser loses the compare-and-swap at
  its head write. Each racer waits until both have read the old head, so
  neither can see the other's new head before writing its own.
- test_writer_stops_after_first_head: a writer stops right after creating
  the first head, before any index update, and loses everything in memory;
  a fresh writer retries, and the owner and an anonymous reader fetch the
  same chain.
- test_publish_and_read_times: for A, A batched, and B (the direct-link stores), how
  long a publication takes, and how long until an anonymous reader holding
  the earlier state can fetch the new head and everything it names.

It talks to the providers directly, which only experiments may do, and needs
SMALL_SEA_REAL_PROVIDERS as test_direct_links.py describes:

    SMALL_SEA_REAL_PROVIDERS=/path/to/providers.toml uv run pytest Experiments/real_providers/test_link_index.py -s

Each run leaves its ss-index-<random> and ss-direct-<random> folders behind.
"""

import time
import uuid

import anyio
import httpx
import pytest

from cod_sync.store import LATEST_LINK_PATH, CasConflictError, ObjectNotFoundError, StoreError

from direct_link_stores import DirectLinkReader
from index_stores import (
    ALLOWED_HOSTS,
    DriveIndexRaw,
    DropboxIndexRaw,
    IndexedBerth,
    IndexOwnerStore,
    IndexReader,
)
from test_direct_links import (
    _config,
    _token,
    cod_sync,
    commit_file,
    files,
    make_repo,
    publish_outcome,
    race,
    set_up_berth,
)

pytestmark = pytest.mark.anyio
PROVIDERS = ["dropbox", "gdrive"]
TIMED_COMMITS = 3


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _provider_token(provider):
    config = _config()
    if provider not in config:
        pytest.skip(f"no [{provider}] section")
    return _token(provider, config[provider])


async def set_up_indexed(provider, client, token):
    """Return (a factory for one device's IndexedBerth, the index's URL)."""
    name = f"ss-index-{uuid.uuid4().hex[:12]}"
    if provider == "dropbox":
        raw, index_url = await DropboxIndexRaw.set_up_indexed(client, token, f"/{name}")
        return lambda: IndexedBerth(DropboxIndexRaw(client, token, raw.folder)), index_url
    raw, index_url = await DriveIndexRaw.set_up_indexed(client, token, name)
    return lambda: IndexedBerth(DriveIndexRaw(client, token, raw.folder_id, raw.index_id)), index_url


def reader(provider, client, index_url, **kwargs):
    return IndexReader(client, index_url, ALLOWED_HOSTS[provider], **kwargs)


class BothReadFirst:
    """Wraps two racing stores so that neither returns from its first head read until both have read.

    Without this, one publication could finish before the other reads the
    head; the second would then see the winner's head and correctly stop
    before its head write, and the race would test nothing.
    """

    def __init__(self, store, shared):
        self.store, self.shared, self.waited = store, shared, False

    def __getattr__(self, name):
        return getattr(self.store, name)

    async def get_latest_link(self):
        try:
            return await self.store.get_latest_link()
        finally:
            if not self.waited:
                self.waited = True
                self.shared["read"] += 1
                if self.shared["read"] == 2:
                    self.shared["both"].set()
                with anyio.fail_after(120):
                    await self.shared["both"].wait()


def racing(first_store, second_store):
    shared = {"read": 0, "both": anyio.Event()}
    return BothReadFirst(first_store, shared), BothReadFirst(second_store, shared)


def assert_one_winner(outcomes):
    """Exactly one publication won, and the other lost at its head write."""
    assert sorted(outcomes).count("published") == 1, outcomes
    loser = next(o for o in outcomes if o != "published")
    assert "write_phase=head" in loser and "cause=CasConflictError" in loser, loser


async def outcome(coro):
    try:
        await coro
        return "created"
    except CasConflictError as exc:
        return f"CasConflictError: {exc}"


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_two_writers_claim_one_path(provider):
    token = _provider_token(provider)
    async with httpx.AsyncClient() as client:
        device, index_url = await set_up_indexed(provider, client, token)
        first, second = device(), device()

        results = {}

        async def claim(key, berth, data):
            results[key] = await outcome(berth.create("claim.txt", data))

        async with anyio.create_task_group() as group:
            group.start_soon(claim, "first", first, b"first device's bytes\n")
            group.start_soon(claim, "second", second, b"second device's bytes\n")
        print(f"\n[{provider}] two devices claim claim.txt: {results}")
        assert list(results.values()).count("created") == 1
        winner = b"first device's bytes\n" if results["first"] == "created" else b"second device's bytes\n"
        for berth in (first, second, device()):
            assert (await berth.read("claim.txt"))[0] == winner
        anonymous = reader(provider, client, index_url)
        assert (await anonymous.get("claim.txt", evidence=True))[0] == winner
        if provider == "gdrive":
            assert await first.raw.files_named("claim.txt") == 1
        print(f"[{provider}] both owners and an anonymous reader read the winner's bytes")

        # The index write lands, but the device sees an error instead of the reply.
        unlucky = device()
        unlucky.lose_next_index_reply = True
        await unlucky.create("lost-reply.txt", b"written once\n")
        assert (await device().read("lost-reply.txt"))[0] == b"written once\n"
        assert (await anonymous.get("lost-reply.txt", evidence=True))[0] == b"written once\n"
        if provider == "gdrive":
            assert await first.raw.files_named("lost-reply.txt") == 1
        print(f"[{provider}] a lost index reply: the retry found its own entry and kept its file")


@pytest.mark.parametrize("batch", [False, True], ids=["per-object", "batched"])
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_index_chain(provider, batch, tmp_path):
    token = _provider_token(provider)
    started = time.monotonic()
    label = f"{provider}{' batched' if batch else ''}"

    def step(message):
        print(f"[{label} {time.monotonic() - started:6.1f}s] {message}")

    async with httpx.AsyncClient() as client:
        device, index_url = await set_up_indexed(provider, client, token)
        owner_store = lambda: IndexOwnerStore(device(), batch=batch)
        step(f"berth set up; Bob's one URL: {index_url}")

        # Idle polls: no head, no niche. Only the first poll fetches the index.
        bob_reader = reader(provider, client, index_url, poll_refresh=60)
        for _ in range(3):
            with pytest.raises(ObjectNotFoundError):
                await bob_reader.get_latest_link()
            with pytest.raises(ObjectNotFoundError):
                await bob_reader.get("niche-x/latest-link.yaml", evidence=False)
        assert bob_reader.index_fetches == 1
        step(f"6 idle polls fetched the index {bob_reader.index_fetches} time")

        alice1 = make_repo(tmp_path / "alice1", "alice")
        commit_file(alice1, "a.txt", "from Alice's first device\n")
        assert await publish_outcome(alice1, owner_store()) == "published"
        step("Alice's first device published")

        # Bob's cached index predates the head; a poll waits for poll_refresh,
        # so a new reader stands in for one whose refresh interval has passed.
        bob = make_repo(tmp_path / "bob", "bob")
        bob_reader = reader(provider, client, index_url)
        fetched = await cod_sync(bob, bob_reader).fetch()
        bob.checkout_branch("main", fetched.observed_head)
        assert files(bob) == ["a.txt"]
        step(f"Bob fetched the first head ({bob_reader.requests} requests, "
             f"{bob_reader.index_fetches} index fetches)")

        alice2 = make_repo(tmp_path / "alice2", "alice")
        fetched = await cod_sync(alice2, owner_store()).fetch()
        alice2.checkout_branch("main", fetched.observed_head)
        commit_file(alice2, "b.txt", "from Alice's second device\n")
        assert await publish_outcome(alice2, owner_store()) == "published"
        step("Alice's second device extended the chain")

        # Bob's index lacks the new link and bundle; the head names them.
        fetches_before = bob_reader.index_fetches
        fetched = await cod_sync(bob, bob_reader).fetch()
        bob.checkout_branch("main", fetched.observed_head)
        assert files(bob) == ["a.txt", "b.txt"]
        assert bob_reader.index_fetches > fetches_before
        step(f"Bob caught up from a stale index ({bob_reader.index_fetches - fetches_before} more index fetches)")

        carol = make_repo(tmp_path / "carol", "carol")
        carol_reader = reader(provider, client, index_url)
        fetched = await cod_sync(carol, carol_reader).fetch()
        carol.checkout_branch("main", fetched.observed_head)
        assert files(carol) == ["a.txt", "b.txt"]
        step(f"a new reader walked the whole chain ({carol_reader.requests} requests, "
             f"{carol_reader.index_fetches} index fetches)")

        fetched = await cod_sync(alice1, owner_store()).fetch()
        alice1.checkout_branch("main", fetched.observed_head)
        commit_file(alice1, "c1.txt", "first device, racing\n")
        commit_file(alice2, "c2.txt", "second device, racing\n")
        first_store, second_store = racing(owner_store(), owner_store())
        outcomes = await race((alice1, first_store), (alice2, second_store))
        step(f"racing publications: {outcomes}")
        assert_one_winner(outcomes)

        fresh_device, _ = await set_up_indexed(provider, client, token)
        first = make_repo(tmp_path / "first", "alice")
        commit_file(first, "x.txt", "one first head\n")
        second = make_repo(tmp_path / "second", "alice")
        commit_file(second, "y.txt", "another first head\n")
        first_store, second_store = racing(IndexOwnerStore(fresh_device(), batch=batch),
                                           IndexOwnerStore(fresh_device(), batch=batch))
        outcomes = await race((first, first_store), (second, second_store))
        step(f"racing first publications: {outcomes}")
        assert_one_winner(outcomes)


class WriterStopped(Exception):
    """Stands in for a Hub that stops; not a StoreError, so cod-sync doesn't handle it."""


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_writer_stops_after_first_head(provider, tmp_path):
    token = _provider_token(provider)
    async with httpx.AsyncClient() as client:
        device, index_url = await set_up_indexed(provider, client, token)
        alice = make_repo(tmp_path / "alice", "alice")
        commit_file(alice, "a.txt", "first head\n")
        head = alice.resolve_ref("refs/heads/main")

        # The first file this writer creates at latest-link.yaml is its last act.
        stopping = device()
        create = stopping.raw.create

        async def create_then_stop(path, data):
            result = await create(path, data)
            if path == LATEST_LINK_PATH:
                raise WriterStopped(f"stopped after creating {path}")
            return result

        stopping.raw.create = create_then_stop
        with pytest.raises(WriterStopped):
            await cod_sync(alice, IndexOwnerStore(stopping, batch=True)).publish()
        print(f"\n[{provider}] the writer stopped after creating the first head")

        # A fresh writer, as after a restart: nothing carries over but the repo.
        assert await publish_outcome(alice, IndexOwnerStore(device(), batch=True)) == "published"
        print(f"[{provider}] a fresh writer published")

        owner = make_repo(tmp_path / "owner", "alice")
        fetched = await cod_sync(owner, IndexOwnerStore(device(), batch=True)).fetch()
        assert fetched.observed_head == head
        anonymous = make_repo(tmp_path / "bob", "bob")
        fetched = await cod_sync(anonymous, reader(provider, client, index_url)).fetch()
        assert fetched.observed_head == head
        anonymous.checkout_branch("main", head)
        assert files(anonymous) == ["a.txt"]
        print(f"[{provider}] the owner and an anonymous reader fetched the same head")


async def until_readable(repo, store, head, timeout=180):
    """Fetch until the reader sees `head`; return how many fetches it took."""
    deadline = time.monotonic() + timeout
    attempts = 0
    while True:
        attempts += 1
        try:
            fetched = await cod_sync(repo, store).fetch()
            if fetched.observed_head == head:
                repo.checkout_branch("main", head)
                return attempts
        except StoreError:
            if time.monotonic() >= deadline:
                raise
        if time.monotonic() >= deadline:
            raise AssertionError(f"head {head} not readable after {timeout}s")
        await anyio.sleep(0.5)


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_publish_and_read_times(provider, tmp_path):
    token = _provider_token(provider)
    rows = []
    async with httpx.AsyncClient() as client:
        for option in ("A", "A batched", "B"):
            if option.startswith("A"):
                device, index_url = await set_up_indexed(provider, client, token)
                batch = option == "A batched"
                owner_store = lambda: IndexOwnerStore(device(), batch=batch)
                # poll_refresh=0: Bob checks for new heads every time, as a
                # reader would after a signal or notification told it to.
                bob_reader = reader(provider, client, index_url, poll_refresh=0)
            else:
                _, head_url, owner_store = await set_up_berth(provider, client, token)
                bob_reader = DirectLinkReader(client, head_url)

            alice = make_repo(tmp_path / f"alice-{option.replace(' ', '-')}", "alice")
            bob = make_repo(tmp_path / f"bob-{option.replace(' ', '-')}", "bob")
            commit_file(alice, "start.txt", "first head\n")
            assert await publish_outcome(alice, owner_store()) == "published"
            await until_readable(bob, bob_reader, alice.resolve_ref("refs/heads/main"))

            for n in range(TIMED_COMMITS):
                commit_file(alice, f"n{n}.txt", f"commit {n}\n")
                head = alice.resolve_ref("refs/heads/main")
                started = time.monotonic()
                assert await publish_outcome(alice, owner_store()) == "published"
                published = time.monotonic()
                attempts = await until_readable(bob, bob_reader, head)
                readable = time.monotonic()
                rows.append((option, n, published - started, readable - started, attempts))

    print(f"\n[{provider}] option      commit  published(s)  readable(s)  reader fetches")
    for option, n, pub, read, attempts in rows:
        print(f"[{provider}]   {option:10}  {n}      {pub:8.1f}     {read:8.1f}       {attempts}")
