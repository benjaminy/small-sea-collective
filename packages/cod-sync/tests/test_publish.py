"""Micro tests for publication.

Two properties carry the weight here. A store may only move forward: a
non-descendant head stops before anything is uploaded, and the competing head
is preserved for whoever integrates it. And one invocation gets one fixed
envelope — at most one head write and at most two validated observation passes
— after which every terminal result follows from what those passes saw about
stored Git state and about whether this invocation's write can still land.
"""

import pathlib

import pytest
from cod_sync_test_helpers import (
    CountingStore,
    all_refs,
    assert_no_scratch,
    commit_file,
    make_cod_sync,
    make_repo,
    make_store,
)

from cod_sync.format import LinkFormatError, decode_link, encode_link
from cod_sync.protocol import (
    MAIN_REF,
    ChainError,
    NoLocalHeadError,
    PublicationIntegrationRequiredError,
    PublicationOutcomeUnresolvedError,
    PublicationRetryableError,
    outstanding_parked_heads,
    parked_ref_name,
)
from cod_sync.store import LocalFolderStore
from cod_sync.store import (
    CasConflictError,
    ObjectNotFoundError,
    StoreProviderError,
)

pytestmark = pytest.mark.anyio


class FrozenEmptyView:
    """A store still reporting the empty state its owner observed earlier.

    Writes go through to the real store, so a publication built on a stale
    observation reaches the same create-only head write the winner already
    performed.
    """

    def __init__(self, inner):
        self.inner = inner

    def __getattr__(self, name):
        return getattr(self.inner, name)

    async def get_latest_link(self):
        raise ObjectNotFoundError("latest-link.yaml")


@pytest.fixture
def alice(scratch_dir):
    """A repo with one commit and an empty store."""
    scratch = pathlib.Path(scratch_dir)
    repo = make_repo(scratch / "alice", "alice")
    commit_file(repo, "README.md", "# Project\n")
    store = make_store(scratch / "publication")
    return repo, store


async def latest(store) -> "object":
    return decode_link((await store.get_latest_link())[0])


# ------------------------------------------------------------ empty store #


async def test_initial_publication_writes_bundle_link_and_head(alice):
    repo, store = alice
    result = await make_cod_sync(repo, store).publish()

    assert result.disposition == "published"
    assert result.observed_head == repo.resolve_ref(MAIN_REF)

    link = await latest(store)
    assert link.previous is None
    assert link.head == result.observed_head
    assert link.link_id == result.observed_link_uid
    # The first link is randomly named like every other link, so two first
    # publishers cannot collide on a sentinel id.
    assert link.link_id != "initial-snapshot"
    assert await store.get_link(link.link_id) == (await store.get_latest_link())[0]
    assert_no_scratch(repo)


async def test_initial_publication_moves_no_local_ref(alice):
    repo, store = alice
    before = all_refs(repo)
    await make_cod_sync(repo, store).publish()
    assert all_refs(repo) == before


async def test_a_repo_with_no_main_cannot_publish(scratch_dir):
    scratch = pathlib.Path(scratch_dir)
    repo = make_repo(scratch / "empty", "alice")
    store = make_store(scratch / "publication")
    with pytest.raises(NoLocalHeadError):
        await make_cod_sync(repo, store).publish()


async def test_two_racing_first_publications_leave_one_winner(scratch_dir):
    scratch = pathlib.Path(scratch_dir)
    publication = scratch / "publication"
    winner = make_repo(scratch / "winner", "alice")
    commit_file(winner, "a.txt", "alice\n")
    loser = make_repo(scratch / "loser", "bob")
    commit_file(loser, "b.txt", "bob\n")

    # Both observed an empty store; the loser's write arrives second. The
    # frozen view is what makes this a race rather than a sequence.
    winner_store = make_store(publication)
    loser_store = FrozenEmptyView(LocalFolderStore(str(publication)))

    winner_result = await make_cod_sync(winner, winner_store).publish()
    # The frozen view still reports absence when settlement rereads, so the
    # loser proves only that its own create-only write is over.
    with pytest.raises(PublicationRetryableError) as exc:
        await make_cod_sync(loser, loser_store).publish()
    assert isinstance(exc.value.cause, CasConflictError)
    assert exc.value.observed_absent is True

    link = await latest(winner_store)
    assert link.head == winner_result.observed_head

    # The winning chain is still fetchable and the loser left only orphans.
    reader = make_repo(scratch / "reader", "carol")
    fetched = await make_cod_sync(reader, LocalFolderStore(str(publication))).fetch()
    assert fetched.observed_head == winner_result.observed_head


# --------------------------------------------------------- non-empty store #


async def test_second_publication_is_incremental(alice):
    repo, store = alice
    first = await make_cod_sync(repo, store).publish()
    second_head = commit_file(repo, "notes.txt", "more\n")

    result = await make_cod_sync(repo, store).publish()
    assert result.disposition == "published"
    assert result.observed_head == second_head

    link = await latest(store)
    assert link.previous is not None
    assert link.previous.link_id == first.observed_link_uid
    assert link.previous.head == first.observed_head
    assert len(list(pathlib.Path(store.path).glob("B-*.bundle"))) == 2


async def test_full_history_replaces_the_head_and_needs_nothing_older(alice, scratch_dir):
    repo, store = alice
    first = await make_cod_sync(repo, store).publish()
    second_head = commit_file(repo, "notes.txt", "more\n")
    full = await make_cod_sync(repo, store).publish(full_history=True)

    assert full.disposition == "published"
    assert full.predecessor_head == first.observed_head
    link = await latest(store)
    assert (link.head, link.previous) == (second_head, None)
    assert repo.bundle_prerequisites(pathlib.Path(store.path) / f"B-{link.bundle_id}.bundle") == set()

    third_head = commit_file(repo, "notes.txt", "still more\n")
    await make_cod_sync(repo, store).publish()
    increment = await latest(store)
    assert (increment.previous.link_id, increment.previous.head) == (link.link_id, second_head)

    counting = CountingStore(store)
    reader = make_repo(pathlib.Path(scratch_dir) / "reader", "bob")
    result = await make_cod_sync(reader, counting).fetch()
    assert result.observed_head == third_head
    assert counting.link_reads == [link.link_id]
    assert counting.bundle_reads == [increment.bundle_id, link.bundle_id]


async def test_full_history_uploads_an_unchanged_head_again_only_if_asked(alice, scratch_dir):
    repo, store = alice
    await make_cod_sync(repo, store).publish()
    head = commit_file(repo, "notes.txt", "more\n")
    await make_cod_sync(repo, store).publish()
    current = make_repo(pathlib.Path(scratch_dir) / "current", "bob")
    await make_cod_sync(current, store).fetch()

    stored = await store.get_latest_link()
    assert (await make_cod_sync(repo, store).publish(full_history=True)).disposition == "already_present"
    assert await store.get_latest_link() == stored

    previous = await latest(store)
    result = await make_cod_sync(repo, store).publish(full_history=True, refresh_link_uid=previous.link_id)
    assert result.disposition == "published"
    link = await latest(store)
    assert (link.link_id, link.head, link.previous) == (result.attempted_link_uid, head, None)
    # A second device that remembers the older link must leave this one alone.
    stale = await make_cod_sync(repo, store).publish(full_history=True, refresh_link_uid=previous.link_id)
    assert stale.disposition == "already_present"
    assert await latest(store) == link
    # A reader who was already up to date can still fetch, and so can a new one.
    for reader in (current, make_repo(pathlib.Path(scratch_dir) / "new", "carol")):
        assert (await make_cod_sync(reader, store).fetch()).observed_head == head


async def test_full_history_adds_nothing_when_the_store_is_ahead(alice):
    repo, store = alice
    first = commit_file(repo, "notes.txt", "more\n")
    commit_file(repo, "notes.txt", "still more\n")
    await make_cod_sync(repo, store).publish()
    before = await store.get_latest_link()

    repo._run(["update-ref", "refs/heads/main", first])
    previous = await latest(store)
    result = await make_cod_sync(repo, store).publish(full_history=True, refresh_link_uid=previous.link_id)
    assert result.disposition == "already_present"
    assert await store.get_latest_link() == before


async def test_publishing_an_unchanged_head_uploads_nothing(alice):
    repo, store = alice
    first = await make_cod_sync(repo, store).publish()
    _bytes, etag_before = await store.get_latest_link()
    objects_before = sorted(p.name for p in pathlib.Path(store.path).iterdir())

    counting = CountingStore(store)
    result = await make_cod_sync(repo, counting).publish()

    assert result.disposition == "already_present"
    assert result.observed_head == first.observed_head
    assert result.observed_link_uid == first.observed_link_uid
    assert (await store.get_latest_link())[1] == etag_before
    assert sorted(p.name for p in pathlib.Path(store.path).iterdir()) == objects_before


async def test_an_unchanged_head_is_still_validated_against_its_bundle(alice):
    """Local possession of the declared commit proves nothing about the store."""
    repo, store = alice
    await make_cod_sync(repo, store).publish()

    counting = CountingStore(store)
    await make_cod_sync(repo, counting).publish()
    assert len(counting.bundle_reads) == 1


async def test_a_stored_head_missing_locally_stops_before_upload(scratch_dir):
    scratch = pathlib.Path(scratch_dir)
    publication = scratch / "publication"
    alice = make_repo(scratch / "alice", "alice")
    commit_file(alice, "a.txt", "alice\n")
    store = make_store(publication)
    await make_cod_sync(alice, store).publish()

    # Bob's history is unrelated: he does not have Alice's head at all.
    bob = make_repo(scratch / "bob", "bob")
    commit_file(bob, "b.txt", "bob\n")

    before = sorted(p.name for p in pathlib.Path(publication).iterdir())
    with pytest.raises(PublicationIntegrationRequiredError) as exc:
        await make_cod_sync(bob, LocalFolderStore(str(publication))).publish()

    assert exc.value.observed_head == alice.resolve_ref(MAIN_REF)
    assert exc.value.attempted_head == bob.resolve_ref(MAIN_REF)
    assert exc.value.observed_link_uid
    # Bob did not have Alice's head at all, so the observation pass imported it
    # in order to compare, park, and report it.
    assert exc.value.imported is True
    assert bob.resolve_ref(exc.value.parked_ref) == exc.value.observed_head
    assert sorted(p.name for p in pathlib.Path(publication).iterdir()) == before


async def test_a_non_ancestor_stored_head_stops_before_upload(scratch_dir):
    scratch = pathlib.Path(scratch_dir)
    publication = scratch / "publication"
    alice = make_repo(scratch / "alice", "alice")
    base = commit_file(alice, "a.txt", "alice\n")
    store = make_store(publication)
    await make_cod_sync(alice, store).publish()

    # Bob shares Alice's base but has since diverged, and Alice publishes
    # again. Bob's next publication would drop her second commit.
    commit_file(alice, "a2.txt", "alice again\n")
    await make_cod_sync(alice, store).publish()

    # Bob has all of Alice's history locally but his own main branched off the
    # base, so the stored head is present and still not an ancestor.
    bob = make_repo(scratch / "bob", "bob")
    await make_cod_sync(bob, LocalFolderStore(str(publication))).fetch()
    bob.checkout_branch("main", base)
    commit_file(bob, "b.txt", "bob\n")

    _before_bytes, etag_before = await store.get_latest_link()
    with pytest.raises(PublicationIntegrationRequiredError) as exc:
        await make_cod_sync(bob, LocalFolderStore(str(publication))).publish()

    assert exc.value.observed_head == alice.resolve_ref(MAIN_REF)
    assert exc.value.merge_base == base
    assert bob.resolve_ref(exc.value.parked_ref) == exc.value.observed_head
    assert (await store.get_latest_link())[1] == etag_before


async def test_a_descendant_stored_head_publishes(scratch_dir):
    scratch = pathlib.Path(scratch_dir)
    publication = scratch / "publication"
    alice = make_repo(scratch / "alice", "alice")
    commit_file(alice, "a.txt", "alice\n")
    store = make_store(publication)
    await make_cod_sync(alice, store).publish()

    bob = make_repo(scratch / "bob", "bob")
    bob_store = LocalFolderStore(str(publication))
    result = await make_cod_sync(bob, bob_store).fetch()
    bob.checkout_branch("main", result.observed_head)
    bob_head = commit_file(bob, "b.txt", "bob\n")

    published = await make_cod_sync(bob, bob_store).publish()
    assert published.disposition == "published"
    assert published.observed_head == bob_head
    assert (await latest(bob_store)).previous.head == result.observed_head


async def test_a_missing_archived_copy_of_the_head_stops_publication(alice):
    repo, store = alice
    first = await make_cod_sync(repo, store).publish()
    commit_file(repo, "notes.txt", "more\n")

    (pathlib.Path(store.path) / f"L-{first.observed_link_uid}.yaml").unlink()
    _bytes, etag_before = await store.get_latest_link()
    with pytest.raises(ChainError, match="archived copy"):
        await make_cod_sync(repo, store).publish()
    assert (await store.get_latest_link())[1] == etag_before


async def test_a_mismatched_archived_copy_of_the_head_stops_publication(alice):
    repo, store = alice
    first = await make_cod_sync(repo, store).publish()
    commit_file(repo, "notes.txt", "more\n")

    archived = pathlib.Path(store.path) / f"L-{first.observed_link_uid}.yaml"
    archived.write_bytes(archived.read_bytes() + b"# nudged\n")
    _bytes, etag_before = await store.get_latest_link()
    with pytest.raises(ChainError, match="differ"):
        await make_cod_sync(repo, store).publish()
    assert (await store.get_latest_link())[1] == etag_before


async def test_a_doctored_head_bundle_stops_publication(alice):
    """The store's own head must be a valid publication before it is extended."""
    repo, store = alice
    await make_cod_sync(repo, store).publish()
    commit_file(repo, "notes.txt", "more\n")

    bundle = next(pathlib.Path(store.path).glob("B-*.bundle"))
    bundle.write_bytes(b"# v2 git bundle\n" + bundle.read_bytes())
    with pytest.raises(Exception):
        await make_cod_sync(repo, store).publish()


async def test_an_unavailable_extra_prerequisite_stops_publication(alice):
    """A publisher must not extend a current bundle it cannot validate."""
    repo, store = alice
    await make_cod_sync(repo, store).publish()
    commit_file(repo, "notes.txt", "more\n")
    await make_cod_sync(repo, store).publish()

    link = await latest(store)
    bundle = pathlib.Path(store.path) / f"B-{link.bundle_id}.bundle"
    lines = bundle.read_bytes().splitlines(keepends=True)
    for index, line in enumerate(lines[1:], start=1):
        if not line.startswith((b"-", b"@")):
            lines.insert(index, b"-" + b"d" * 40 + b" hidden\n")
            break
    bundle.write_bytes(b"".join(lines))

    commit_file(repo, "later.txt", "later\n")
    objects_before = sorted(path.name for path in pathlib.Path(store.path).iterdir())
    _bytes, etag_before = await store.get_latest_link()

    with pytest.raises(ChainError, match="unavailable prerequisites"):
        await make_cod_sync(repo, store).publish()

    assert sorted(path.name for path in pathlib.Path(store.path).iterdir()) == objects_before
    assert (await store.get_latest_link())[1] == etag_before


async def test_publication_cleans_its_temporary_directory(alice, monkeypatch):
    repo, store = alice
    seen = []

    real = store.put_bundle

    async def record(bundle_uid, bundle_path):
        seen.append(pathlib.Path(bundle_path).parent)
        return await real(bundle_uid, bundle_path)

    monkeypatch.setattr(store, "put_bundle", record)
    await make_cod_sync(repo, store).publish()

    assert seen, "publication never uploaded a bundle"
    for work_dir in seen:
        assert not work_dir.exists()
    assert_no_scratch(repo)


async def test_a_failed_publication_still_cleans_up(scratch_dir, monkeypatch):
    scratch = pathlib.Path(scratch_dir)
    repo = make_repo(scratch / "alice", "alice")
    commit_file(repo, "a.txt", "alice\n")
    store = make_store(scratch / "publication")
    seen = []

    async def explode(bundle_uid, bundle_path):
        seen.append(pathlib.Path(bundle_path).parent)
        raise RuntimeError("upload interrupted")

    monkeypatch.setattr(store, "put_bundle", explode)
    with pytest.raises(RuntimeError):
        await make_cod_sync(repo, store).publish()

    assert seen
    for work_dir in seen:
        assert not work_dir.exists()
    assert_no_scratch(repo)


# ------------------------------------------------------ the fixed envelope #


class ScriptedStore:
    """Counts head writes and observation passes, and can fail either.

    "At most one head write and at most two observation passes" is the central
    claim of the publication boundary, so it has to be measured rather than
    asserted. This is the instrument for that, plus the smallest fault
    injection the settlement matrix needs. It is deliberately not a general
    fault-scripting framework.
    """

    def __init__(self, inner, *, head_write=None, reads=()):
        self.inner = inner
        self.head_writes = 0
        self.latest_reads = 0
        self._head_write = head_write
        self._reads = list(reads)

    def __getattr__(self, name):
        return getattr(self.inner, name)

    async def get_latest_link(self):
        index = self.latest_reads
        self.latest_reads += 1
        if index < len(self._reads) and self._reads[index] is not None:
            return await self._reads[index](self.inner)
        return await self.inner.get_latest_link()

    async def put_latest_link(self, data, expected_etag, link_uid=None):
        self.head_writes += 1
        if self._head_write is not None:
            return await self._head_write(self.inner, data, expected_etag, link_uid)
        return await self.inner.put_latest_link(data, expected_etag, link_uid=link_uid)


def assert_within_envelope(store):
    assert store.head_writes <= 1
    assert store.latest_reads <= 2


def inconclusive():
    """A failure that proves nothing about the write's future."""
    return StoreProviderError("the Hub answered 500")


def conclusive():
    """A failure the store proves cannot take effect later."""
    failure = StoreProviderError("the write is over")
    failure.write_closed = True
    return failure


def refuse(make_failure):
    async def write(inner, data, expected_etag, link_uid):
        raise make_failure()

    return write


def apply_then_fail(make_failure):
    async def write(inner, data, expected_etag, link_uid):
        await inner.put_latest_link(data, expected_etag, link_uid=link_uid)
        raise make_failure()

    return write


async def absent(inner):
    raise ObjectNotFoundError("latest-link.yaml")


async def unreadable(inner):
    raise StoreProviderError("the Hub answered 500")


def with_etag(value):
    async def read(inner):
        data, _etag = await inner.get_latest_link()
        return data, value

    return read


def frozen(snapshot):
    """Replay a head observation that has since been overtaken."""

    async def read(inner):
        return snapshot

    return read


async def malformed(inner):
    return b"not a cod sync link", "settlement-etag"


async def ready_to_extend(alice):
    """Publish once, then commit again: a later-chain write is next."""
    repo, store = alice
    first = await make_cod_sync(repo, store).publish()
    commit_file(repo, "notes.txt", "more\n")
    return repo, store, first


async def test_the_attempted_head_is_frozen_for_the_whole_invocation(alice):
    """One invocation publishes one state, whatever main does meanwhile."""
    repo, store = alice
    attempted = repo.resolve_ref(MAIN_REF)

    class CommitsDuringInitialObservation:
        def __init__(self, inner):
            self.inner = inner

        def __getattr__(self, name):
            return getattr(self.inner, name)

        async def get_latest_link(self):
            try:
                return await self.inner.get_latest_link()
            except ObjectNotFoundError:
                commit_file(repo, "racing.txt", "committed mid-publication\n")
                raise

    result = await make_cod_sync(repo, CommitsDuringInitialObservation(store)).publish()

    assert result.attempted_head == attempted
    assert result.observed_head == attempted
    assert (await latest(store)).head == attempted
    assert repo.resolve_ref(MAIN_REF) != attempted


async def test_an_initial_observation_failure_is_retryable(alice):
    repo, store = alice
    scripted = ScriptedStore(store, reads=[unreadable])

    with pytest.raises(PublicationRetryableError) as exc:
        await make_cod_sync(repo, scripted).publish()

    assert exc.value.write_phase is None
    assert exc.value.cause is None
    assert isinstance(exc.value.observation_failure, StoreProviderError)
    assert scripted.head_writes == 0
    assert_within_envelope(scripted)


async def test_a_covering_stored_head_that_is_not_local_is_already_present(scratch_dir):
    """Coverage is a Git fact, so it survives the head not being local yet."""
    scratch = pathlib.Path(scratch_dir)
    publication = scratch / "publication"
    alice = make_repo(scratch / "alice", "alice")
    commit_file(alice, "a.txt", "alice\n")
    store = make_store(publication)
    first = await make_cod_sync(alice, store).publish()

    bob = make_repo(scratch / "bob", "bob")
    bob_store = ScriptedStore(LocalFolderStore(str(publication)))
    await make_cod_sync(bob, bob_store).fetch()
    bob.checkout_branch("main", first.observed_head)

    # Alice publishes a descendant Bob has never seen.
    covering = commit_file(alice, "a2.txt", "alice again\n")
    await make_cod_sync(alice, store).publish()

    bob_store = ScriptedStore(LocalFolderStore(str(publication)))
    refs_before = all_refs(bob)
    result = await make_cod_sync(bob, bob_store).publish()

    assert result.disposition == "already_present"
    assert result.observed_head == covering
    assert result.attempted_head == first.observed_head
    assert result.predecessor_head is None
    # Importing is all an observation pass may do to the repository.
    assert bob.has_commit(covering)
    assert all_refs(bob) == refs_before
    assert bob_store.head_writes == 0
    assert_within_envelope(bob_store)


# ------------------------------------------------- settlement: later chain #


async def test_an_unchanged_head_after_an_inconclusive_failure_is_unresolved(alice):
    repo, store, first = await ready_to_extend(alice)
    scripted = ScriptedStore(store, head_write=refuse(inconclusive))

    with pytest.raises(PublicationOutcomeUnresolvedError) as exc:
        await make_cod_sync(repo, scripted).publish()

    assert exc.value.write_phase == "head"
    assert exc.value.observed_head == first.observed_head
    assert exc.value.observed_etag == exc.value.predecessor_etag
    assert exc.value.attempted_link_uid
    assert_within_envelope(scripted)


async def test_a_changed_etag_on_an_unchanged_head_closes_the_write(alice):
    """The condition is spent, which settles this invocation on its own."""
    repo, store, first = await ready_to_extend(alice)
    scripted = ScriptedStore(
        store, head_write=refuse(inconclusive), reads=[None, with_etag("moved-on")]
    )

    with pytest.raises(PublicationRetryableError) as exc:
        await make_cod_sync(repo, scripted).publish()

    assert exc.value.observed_head == first.observed_head
    assert exc.value.observed_etag == "moved-on"
    assert_within_envelope(scripted)


async def test_a_strict_ancestor_after_a_conclusive_failure_is_retryable(alice):
    repo, store, first = await ready_to_extend(alice)
    scripted = ScriptedStore(store, head_write=refuse(conclusive))

    with pytest.raises(PublicationRetryableError) as exc:
        await make_cod_sync(repo, scripted).publish()

    assert exc.value.observed_head == first.observed_head
    assert exc.value.observation_failure is None
    assert (await store.get_latest_link())[0] == await store.get_link(first.observed_link_uid)
    assert_within_envelope(scripted)


async def test_confirmed_absence_after_a_later_chain_write_closes_it(alice):
    """A head this invocation read cannot come back, so the etag is spent."""
    repo, store, _first = await ready_to_extend(alice)
    scripted = ScriptedStore(
        store, head_write=refuse(inconclusive), reads=[None, absent]
    )

    with pytest.raises(PublicationRetryableError) as exc:
        await make_cod_sync(repo, scripted).publish()

    assert exc.value.observed_absent is True
    assert exc.value.observed_head is None
    assert_within_envelope(scripted)


async def test_an_unreadable_pass_leaves_a_conclusive_failure_retryable(alice):
    repo, store, _first = await ready_to_extend(alice)
    scripted = ScriptedStore(
        store, head_write=refuse(conclusive), reads=[None, unreadable]
    )

    with pytest.raises(PublicationRetryableError) as exc:
        await make_cod_sync(repo, scripted).publish()

    # Nothing was observed, so this says no divergence was seen, not none exists.
    assert exc.value.observed_head is None
    assert isinstance(exc.value.observation_failure, StoreProviderError)
    assert_within_envelope(scripted)


async def test_never_applied_head_write_settles_retryable_even_when_observation_fails(alice):
    repo, store, _first = await ready_to_extend(alice)
    from cod_sync.store import WriteNeverAppliedError

    scripted = ScriptedStore(
        store,
        head_write=refuse(lambda: WriteNeverAppliedError("request rejected")),
        reads=[None, unreadable],
    )
    with pytest.raises(PublicationRetryableError) as exc:
        await make_cod_sync(repo, scripted).publish()
    assert isinstance(exc.value.cause, WriteNeverAppliedError)
    assert isinstance(exc.value.observation_failure, StoreProviderError)
    assert_within_envelope(scripted)


async def test_unknown_head_write_stays_outcome_unresolved_when_observation_fails(alice):
    repo, store, _first = await ready_to_extend(alice)
    scripted = ScriptedStore(
        store, head_write=refuse(inconclusive), reads=[None, unreadable]
    )
    with pytest.raises(PublicationOutcomeUnresolvedError) as exc:
        await make_cod_sync(repo, scripted).publish()
    assert isinstance(exc.value.observation_failure, StoreProviderError)
    assert_within_envelope(scripted)


async def test_an_unreadable_pass_leaves_an_inconclusive_failure_unresolved(alice):
    repo, store, _first = await ready_to_extend(alice)
    scripted = ScriptedStore(
        store, head_write=refuse(inconclusive), reads=[None, unreadable]
    )

    with pytest.raises(PublicationOutcomeUnresolvedError) as exc:
        await make_cod_sync(repo, scripted).publish()

    assert isinstance(exc.value.observation_failure, StoreProviderError)
    assert_within_envelope(scripted)


async def test_a_malformed_settlement_observation_preserves_the_open_write(alice):
    repo, store, _first = await ready_to_extend(alice)
    scripted = ScriptedStore(
        store, head_write=refuse(inconclusive), reads=[None, malformed]
    )

    with pytest.raises(PublicationOutcomeUnresolvedError) as exc:
        await make_cod_sync(repo, scripted).publish()

    assert isinstance(exc.value.observation_failure, LinkFormatError)
    assert_within_envelope(scripted)


@pytest.mark.parametrize("etag", [None, ""])
async def test_an_incomparable_settlement_etag_leaves_the_write_open(alice, etag):
    """Neither None nor "" can prove a conditional write is spent."""
    repo, store, _first = await ready_to_extend(alice)
    scripted = ScriptedStore(
        store, head_write=apply_then_fail(inconclusive), reads=[None, with_etag(etag)]
    )

    with pytest.raises(PublicationOutcomeUnresolvedError) as exc:
        await make_cod_sync(repo, scripted).publish()

    # The pass even saw the attempted state stored; an open write outranks it.
    assert exc.value.observed_head == repo.resolve_ref(MAIN_REF)
    assert exc.value.observed_etag == etag
    assert_within_envelope(scripted)


async def test_an_applied_but_unacknowledged_head_write_is_already_present(alice):
    """The lost response is not retried: rereading settles it."""
    repo, store, _first = await ready_to_extend(alice)
    scripted = ScriptedStore(store, head_write=apply_then_fail(inconclusive))

    result = await make_cod_sync(repo, scripted).publish()

    assert result.disposition == "already_present"
    assert result.observed_head == repo.resolve_ref(MAIN_REF)
    assert result.observed_link_uid == result.attempted_link_uid
    assert_within_envelope(scripted)


# ------------------------------------------------ settlement: divergence #


async def diverging_race(scratch):
    """Bob publishes against a head Alice has already replaced with her own.

    Returns Bob's repo, the publication path, Alice's competing head, the merge
    base, and the stale observation Bob's first pass replays.
    """
    publication = scratch / "publication"
    alice = make_repo(scratch / "alice", "alice")
    base = commit_file(alice, "a.txt", "alice\n")
    store = make_store(publication)
    await make_cod_sync(alice, store).publish()

    bob = make_repo(scratch / "bob", "bob")
    await make_cod_sync(bob, LocalFolderStore(str(publication))).fetch()
    bob.checkout_branch("main", base)
    commit_file(bob, "b.txt", "bob\n")

    stale = await store.get_latest_link()
    competing = commit_file(alice, "a2.txt", "alice again\n")
    await make_cod_sync(alice, store).publish()
    return bob, publication, competing, base, stale


async def test_full_history_that_loses_the_race_leaves_the_winner_alone(alice):
    """The winner holds the same commit but not the full bundle, and the result shows that."""
    repo, store, _first = await ready_to_extend(alice)
    stale = await store.get_latest_link()
    winner = await make_cod_sync(repo, store).publish()
    stored = await store.get_latest_link()

    scripted = ScriptedStore(store, reads=[frozen(stale)])
    result = await make_cod_sync(repo, scripted).publish(full_history=True)
    assert result.disposition == "already_present"
    assert result.observed_link_uid == winner.observed_link_uid != result.attempted_link_uid
    assert await store.get_latest_link() == stored
    assert (await latest(store)).previous is not None
    assert_within_envelope(scripted)


async def test_divergence_under_a_closed_write_is_integration_required(scratch_dir):
    scratch = pathlib.Path(scratch_dir)
    bob, publication, competing, base, stale = await diverging_race(scratch)

    # Bob's own etag lost the race, so his write is conclusively over.
    scripted = ScriptedStore(LocalFolderStore(str(publication)), reads=[frozen(stale)])
    with pytest.raises(PublicationIntegrationRequiredError) as exc:
        await make_cod_sync(bob, scripted).publish()

    assert isinstance(exc.value.cause, CasConflictError)
    assert exc.value.observed_head == competing
    assert exc.value.predecessor_head == stale_head(stale)
    assert exc.value.merge_base == base
    assert bob.resolve_ref(exc.value.parked_ref) == competing
    assert exc.value.parked_ref == parked_ref_name(exc.value.observed_link_uid)
    assert_within_envelope(scripted)


async def test_divergence_under_an_open_write_keeps_its_evidence(scratch_dir):
    """Choosing the honest disposition never costs the caller evidence."""
    scratch = pathlib.Path(scratch_dir)
    bob, publication, competing, base, stale = await diverging_race(scratch)

    scripted = ScriptedStore(
        LocalFolderStore(str(publication)),
        head_write=refuse(inconclusive),
        reads=[frozen(stale), with_etag(None)],
    )
    with pytest.raises(PublicationOutcomeUnresolvedError) as exc:
        await make_cod_sync(bob, scripted).publish()

    assert exc.value.observed_head == competing
    assert exc.value.merge_base == base
    assert bob.resolve_ref(exc.value.parked_ref) == competing
    assert_within_envelope(scripted)


async def test_settlement_refuses_to_replace_a_park_holding_another_head(scratch_dir):
    """One link uid records one observation, whoever wrote the ref first."""
    scratch = pathlib.Path(scratch_dir)
    bob, publication, competing, base, stale = await diverging_race(scratch)

    async def publish_divergent():
        scripted = ScriptedStore(
            LocalFolderStore(str(publication)), reads=[frozen(stale)]
        )
        with pytest.raises(PublicationIntegrationRequiredError) as exc:
            await make_cod_sync(bob, scripted).publish()
        return exc.value.parked_ref

    parked_ref = await publish_divergent()
    assert bob.resolve_ref(parked_ref) == competing

    # Something else already holds this link uid at a different head.
    bob._run(["update-ref", parked_ref, base])
    with pytest.raises(ChainError):
        await publish_divergent()
    assert bob.resolve_ref(parked_ref) == base


def stale_head(snapshot):
    return decode_link(snapshot[0]).head


# ------------------------------------------------ settlement: create-only #


async def test_confirmed_absence_after_a_create_only_write_leaves_it_open(alice):
    """A create-only write's condition is absence, which absence does not spend."""
    repo, store = alice
    scripted = ScriptedStore(store, head_write=refuse(inconclusive))

    with pytest.raises(PublicationOutcomeUnresolvedError) as exc:
        await make_cod_sync(repo, scripted).publish()

    assert exc.value.predecessor_head is None
    assert exc.value.observed_absent is True
    assert_within_envelope(scripted)


async def test_any_head_spends_a_create_only_write(scratch_dir):
    """Presence closes the write whatever the observed head's etag says."""
    scratch = pathlib.Path(scratch_dir)
    publication = scratch / "publication"
    winner = make_repo(scratch / "winner", "alice")
    commit_file(winner, "a.txt", "alice\n")
    await make_cod_sync(winner, make_store(publication)).publish()

    loser = make_repo(scratch / "loser", "bob")
    commit_file(loser, "b.txt", "bob\n")
    scripted = ScriptedStore(
        LocalFolderStore(str(publication)),
        head_write=refuse(inconclusive),
        reads=[absent, with_etag(None)],
    )

    with pytest.raises(PublicationIntegrationRequiredError) as exc:
        await make_cod_sync(loser, scripted).publish()

    assert exc.value.observed_head == winner.resolve_ref(MAIN_REF)
    assert loser.resolve_ref(exc.value.parked_ref) == exc.value.observed_head
    assert_within_envelope(scripted)


# ------------------------------------------------------- the etag contract #


@pytest.mark.parametrize("etag", [None, ""])
async def test_a_chain_head_without_a_comparable_etag_is_refused(alice, etag):
    """A store that cannot express a conditional head write says so up front."""
    repo, store, _first = await ready_to_extend(alice)
    scripted = ScriptedStore(store, reads=[with_etag(etag)])
    objects_before = sorted(p.name for p in pathlib.Path(store.path).iterdir())

    with pytest.raises(ChainError, match="comparable etag"):
        await make_cod_sync(repo, scripted).publish()

    assert scripted.head_writes == 0
    assert sorted(p.name for p in pathlib.Path(store.path).iterdir()) == objects_before


async def test_a_covering_head_needs_no_etag(alice):
    """A head that already covers the attempt needs no successor written."""
    repo, store = alice
    first = await make_cod_sync(repo, store).publish()
    scripted = ScriptedStore(store, reads=[with_etag(None)])

    result = await make_cod_sync(repo, scripted).publish()

    assert result.disposition == "already_present"
    assert result.observed_head == first.observed_head
    assert scripted.head_writes == 0


# ---------------------------------------------------------------------------
# Parked-head discovery
# ---------------------------------------------------------------------------


async def test_outstanding_parked_heads_reports_nothing_when_none_are_parked(scratch_dir):
    repo = make_repo(pathlib.Path(scratch_dir) / "repo")
    commit_file(repo, "a.txt", "a")
    assert outstanding_parked_heads(repo) == []


async def test_outstanding_parked_heads_drops_heads_already_in_local_history(scratch_dir):
    repo = make_repo(pathlib.Path(scratch_dir) / "repo")
    base = commit_file(repo, "a.txt", "a")
    head = commit_file(repo, "a.txt", "ab")
    repo._run(["update-ref", parked_ref_name("absorbed"), base])
    repo._run(["update-ref", parked_ref_name("current"), head])

    assert outstanding_parked_heads(repo) == []


async def test_outstanding_parked_heads_suppresses_an_ancestor_of_another_head(scratch_dir):
    """The descendant already carries the ancestor's commits."""
    repo = make_repo(pathlib.Path(scratch_dir) / "repo")
    base = commit_file(repo, "a.txt", "a")
    repo.checkout_branch("side", start_point=base)
    older = commit_file(repo, "a.txt", "ab")
    newer = commit_file(repo, "a.txt", "abc")
    repo.checkout_branch("main", start_point=base)
    repo._run(["update-ref", parked_ref_name("older"), older])
    repo._run(["update-ref", parked_ref_name("newer"), newer])

    assert outstanding_parked_heads(repo) == [(parked_ref_name("newer"), newer)]


async def test_outstanding_parked_heads_keeps_incomparable_heads_and_dedupes_shas(scratch_dir):
    repo = make_repo(pathlib.Path(scratch_dir) / "repo")
    base = commit_file(repo, "a.txt", "a")
    repo.checkout_branch("left", start_point=base)
    left = commit_file(repo, "a.txt", "left")
    repo.checkout_branch("right", start_point=base)
    right = commit_file(repo, "a.txt", "right")
    repo.checkout_branch("main", start_point=base)
    repo._run(["update-ref", parked_ref_name("left"), left])
    repo._run(["update-ref", parked_ref_name("left-again"), left])
    repo._run(["update-ref", parked_ref_name("right"), right])

    assert outstanding_parked_heads(repo) == [
        (parked_ref_name("left"), left),
        (parked_ref_name("right"), right),
    ]


# ----------------------------------------------------------- direct links #


class DirectLinkStore:
    """A local store whose readers would fetch each object by its own URL.

    It records whether the bundle was already stored when publication asked
    for links, since some providers give a file a URL only once it exists.
    """

    def __init__(self, inner, publication):
        self.inner = inner
        self.publication = publication
        self.bundle_stored_when_asked = []

    def __getattr__(self, name):
        return getattr(self.inner, name)

    async def direct_links(self, link):
        bundle = self.publication / f"B-{link.bundle_id}.bundle"
        self.bundle_stored_when_asked.append(bundle.exists())
        links = {"bundle": f"https://example.test/{link.bundle_id}"}
        if link.previous is not None:
            links["previous_link"] = f"https://example.test/{link.previous.link_id}"
        return links


async def test_a_direct_link_store_gets_its_links_into_the_signed_link(scratch_dir):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import (
        Encoding,
        NoEncryption,
        PrivateFormat,
        PublicFormat,
    )

    from cod_sync.format import (
        DIRECT_LINKS_KEY,
        SIGNATURES_KEY,
        canonical_link_bytes,
        verify_link_signature,
    )

    scratch = pathlib.Path(scratch_dir)
    publication = scratch / "publication"
    repo = make_repo(scratch / "alice", "alice")
    commit_file(repo, "a.txt", "a\n")
    store = DirectLinkStore(make_store(publication), publication)
    device_key = Ed25519PrivateKey.generate()
    raw = device_key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    public = device_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    signing = dict(signing_key=raw, teammate_id="alice", device_public_key=public)

    await make_cod_sync(repo, store).publish(**signing)
    first = await latest(store)
    commit_file(repo, "b.txt", "b\n")
    await make_cod_sync(repo, store).publish(**signing)
    second = await latest(store)

    assert store.bundle_stored_when_asked == [True, True]
    assert dict(first.extensions[DIRECT_LINKS_KEY]) == {
        "bundle": f"https://example.test/{first.bundle_id}",
    }
    assert dict(second.extensions[DIRECT_LINKS_KEY]) == {
        "bundle": f"https://example.test/{second.bundle_id}",
        "previous_link": f"https://example.test/{first.link_id}",
    }
    assert await store.get_link(second.link_id) == (await store.get_latest_link())[0]

    # The signature covers the links, so a reader can trust where they point.
    signature = second.extensions[SIGNATURES_KEY]["alice"]["signature"]
    assert verify_link_signature(public, signature, canonical_link_bytes(second))
    redirected = second.with_extensions({
        **second.extensions,
        DIRECT_LINKS_KEY: {"bundle": "https://attacker.test/x"},
    })
    assert not verify_link_signature(public, signature, canonical_link_bytes(redirected))


async def test_a_failed_direct_link_lookup_stops_before_the_archived_link(scratch_dir):
    scratch = pathlib.Path(scratch_dir)
    publication = scratch / "publication"
    repo = make_repo(scratch / "alice", "alice")
    commit_file(repo, "a.txt", "a\n")

    class FailingLookup(DirectLinkStore):
        async def direct_links(self, link):
            raise StoreProviderError("the provider refused to create a link")

    store = FailingLookup(make_store(publication), publication)
    with pytest.raises(PublicationRetryableError) as exc:
        await make_cod_sync(repo, store).publish()

    assert exc.value.write_phase == "direct_links"
    assert isinstance(exc.value.cause, StoreProviderError)
    assert list(publication.glob("L-*.yaml")) == []
    with pytest.raises(ObjectNotFoundError):
        await store.get_latest_link()
