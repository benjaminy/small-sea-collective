"""Can a fresh reader see a losing edit without ever fetching its upload?"""

import pytest
from cod_sync.async_repo import Repo as AsyncRepo
from cod_sync.format import decode_link
from cod_sync.protocol import CodSync, PublicationIntegrationRequiredError
from cod_sync.repo import Repo
from cod_sync.store import LocalFolderStore, PublicationPendingError


@pytest.fixture
def anyio_backend():
    return "asyncio"


def device(path, store):
    path.mkdir()
    repo = Repo.init(path / ".git").with_work_tree(path)
    repo.config("user.name", path.name)
    repo.config("user.email", f"{path.name}@test")
    return repo, CodSync(AsyncRepo(repo.git_dir, repo.work_tree), store)


def edit(repo, content):
    (repo.work_tree / "note").write_text(content)
    repo.stage(["note"])
    return repo.commit("Edit note")


class RaceStore(LocalFolderStore):
    """Let the other device publish after the first has uploaded its bundle and link."""

    competitor = None

    async def put_latest_link(self, data, expected_etag, link_uid=None):
        if self.competitor:
            winner, self.competitor = self.competitor, None
            self.loser = decode_link(data)
            assert (await winner.publish()).disposition == "published"
        return await super().put_latest_link(data, expected_etag, link_uid)


class ReaderStore(LocalFolderStore):
    """Fail the experiment if the reader requests either losing object."""

    def __init__(self, store):
        super().__init__(store.path)
        self.loser = store.loser

    async def get_link(self, link_uid):
        assert link_uid != self.loser.link_id
        return await super().get_link(link_uid)

    async def download_bundle(self, bundle_uid, local_path):
        assert bundle_uid != self.loser.bundle_id
        await super().download_bundle(bundle_uid, local_path)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "include_loser", [False, True], ids=["one-parent", "two-parents"]
)
async def test_same_tree_different_history(tmp_path, include_loser):
    cloud = tmp_path / "cloud"
    cloud.mkdir()
    store = RaceStore(cloud)
    phone, phone_sync = device(tmp_path / "phone", store)
    laptop, laptop_sync = device(tmp_path / "laptop", store)
    edit(phone, "original")
    await phone_sync.publish()
    laptop.checkout_branch("main", (await laptop_sync.fetch()).observed_head)

    winning = edit(phone, "agreed text")
    losing = edit(laptop, "discarded wording")
    discarded_blob = laptop.resolve_ref(f"{losing}:note")
    assert discarded_blob
    store.competitor = phone_sync
    with pytest.raises(PublicationIntegrationRequiredError):
        await laptop_sync.publish()
    assert store.loser.head == losing
    assert decode_link(await store.get_link(store.loser.link_id)) == store.loser
    assert (await laptop_sync.fetch()).observed_head == winning
    carol, carol_sync = device(tmp_path / "carol", ReaderStore(store))
    assert (await carol_sync.fetch()).observed_head == winning
    assert not carol.has_commit(losing)
    assert not carol.resolve_ref(f"{discarded_blob}^{{blob}}")

    # Both resolutions keep exactly the phone's tree. Only the parents differ.
    parents = [winning, losing] if include_loser else [winning]
    tree = laptop.resolve_ref(f"{winning}^{{tree}}")
    resolved = laptop.commit_tree(tree, parents, "Keep phone wording")
    laptop.checkout_branch("main", resolved)
    assert (await laptop_sync.publish()).disposition == "published"

    bob, bob_sync = device(tmp_path / "bob", ReaderStore(store))
    result = await bob_sync.fetch()
    assert result.observed_head == resolved
    assert result.bundles_downloaded == 3
    bob.checkout_branch("main", resolved)
    assert (bob.work_tree / "note").read_text() == "agreed text"
    assert bob.has_commit(losing) == include_loser
    assert bool(bob.resolve_ref(f"{discarded_blob}^{{blob}}")) == include_loser
    if include_loser:
        bob.checkout_branch("earlier", losing)
        assert (bob.work_tree / "note").read_text() == "discarded wording"


class MissingBundleKey(LocalFolderStore):
    """Model a readable link whose bundle was encrypted under a missing key."""

    async def download_bundle(self, bundle_uid, local_path):
        if bundle_uid == self.unreadable:
            raise PublicationPendingError("upload_key_unavailable", bundle_uid)
        await super().download_bundle(bundle_uid, local_path)


@pytest.mark.anyio
async def test_snapshot_covers_a_predecessor_but_not_the_latest_bundle(tmp_path):
    cloud = tmp_path / "cloud"
    cloud.mkdir()
    store = LocalFolderStore(cloud)
    writer, publisher = device(tmp_path / "writer", store)
    first = edit(writer, "first")
    await publisher.publish()
    reader = MissingBundleKey(cloud)
    reader.unreadable = decode_link((await store.get_latest_link())[0]).bundle_id
    bob, sync = device(tmp_path / "bob", reader)
    snapshot = tmp_path / "first.bundle"
    writer.create_bundle_from_head(snapshot, first)
    bob.import_bundle(snapshot)
    assert bob.has_commit(first)
    with pytest.raises(PublicationPendingError) as error:
        await sync.fetch()
    assert str(error.value) == reader.unreadable

    second = edit(writer, "second")
    await publisher.publish()
    second_bundle = decode_link((await store.get_latest_link())[0]).bundle_id
    result = await sync.fetch()
    assert result.observed_head == second
    assert result.bundles_downloaded == 1

    # A reader with the same snapshot but no access to the intervening update.
    carol, late_sync = device(tmp_path / "carol", reader)
    carol.import_bundle(snapshot)
    reader.unreadable = second_bundle
    third = edit(writer, "third")
    await publisher.publish()
    with pytest.raises(PublicationPendingError) as error:
        await late_sync.fetch()
    assert str(error.value) == second_bundle
    assert not carol.has_commit(third)

    catch_up = tmp_path / "second.bundle"
    writer.create_bundle_from_head(catch_up, second, predecessor_head=first)
    carol.import_bundle(catch_up)
    result = await late_sync.fetch()
    assert result.observed_head == third
    assert result.bundles_downloaded == 1
