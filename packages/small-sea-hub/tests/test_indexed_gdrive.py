"""Micro tests for indexed Google Drive berths, against a stateful fake of Drive.

The owner's side is IndexedStorageAdapter over SmallSeaGDriveAdapter; a
teammate's side is the same IndexReader Dropbox uses. Setup uses IDs Drive
generated before the allocation was written, so two devices' setups make
one folder and one index. The real-provider runs live in
Experiments/real_providers/.
"""

import pytest
import respx

from fake_google_drive import FakeDrive
from small_sea_hub.adapters.gdrive import FOLDER_MIME, SmallSeaGDriveAdapter, generate_ids
from small_sea_hub.adapters.indexed import (
    INDEX_PATH,
    INDEX_READ_HOSTS,
    IndexedStorageAdapter,
    IndexReader,
    decode_index,
    encode_index,
)
from small_sea_hub.cloud_errors import CloudMaterializationFailedExn

FOLDER, INDEX = "gen-folder", "gen-index"


@pytest.fixture
def drive():
    fake = FakeDrive()
    with respx.mock(assert_all_called=False) as router:
        fake.install(router)
        yield fake


def owner(cache=None, folder=FOLDER, index=INDEX):
    return IndexedStorageAdapter(SmallSeaGDriveAdapter("token", folder, index),
                                 {} if cache is None else cache)


def index_of(drive):
    return decode_index(drive.files[INDEX]["data"])


def reader(url):
    return IndexReader(url, INDEX_READ_HOSTS["gdrive"], now=lambda: 0.0, sleep=lambda s: None)


# ---- Setup ----


def test_setup_creates_the_folder_and_index_with_the_generated_ids(drive):
    url = owner().enable_public_reads()
    assert drive.files[FOLDER]["mimeType"] == FOLDER_MIME
    assert drive.files[INDEX]["parents"] == [FOLDER]
    assert FOLDER in drive.shared
    assert index_of(drive) == {}
    assert url == f"https://drive.google.com/uc?export=download&id={INDEX}"


def test_a_second_device_setting_up_finds_the_same_folder_and_index(drive):
    url = owner().enable_public_reads()
    assert owner().enable_public_reads() == url
    assert len(drive.files) == 2


def _add_folder(drive, file_id, name):
    drive.files[file_id] = {"name": name, "mimeType": FOLDER_MIME, "parents": [],
                            "data": b"", "etag": '"x"', "trashed": False}


def test_setup_refuses_an_id_that_names_something_else_and_shares_nothing(drive):
    owner().enable_public_reads()
    # The allocation's folder ID names the index file, not a folder.
    with pytest.raises(CloudMaterializationFailedExn):
        owner(folder=INDEX, index="gen-other").enable_public_reads()
    # The folder ID names a folder setup didn't create.
    _add_folder(drive, "unrelated", "Holiday photos")
    with pytest.raises(CloudMaterializationFailedExn):
        owner(folder="unrelated", index="gen-other").enable_public_reads()
    # The folder looks right, but the index ID names a file in another folder.
    _add_folder(drive, "elsewhere", "small-sea-elsewhere")
    with pytest.raises(CloudMaterializationFailedExn):
        owner(folder="elsewhere", index=INDEX).enable_public_reads()
    # The index ID names an ordinary object in the berth's folder.
    assert owner().upload_fresh("latest-link.yaml", b"head")[0]
    head_id = index_of(drive)["latest-link.yaml"]["file"]
    with pytest.raises(CloudMaterializationFailedExn):
        owner(index=head_id).enable_public_reads()
    # A file named like the index whose contents aren't one.
    drive.files["impostor"] = {"name": INDEX_PATH, "mimeType": "application/octet-stream",
                               "parents": [FOLDER], "data": b"latest: abc\n",
                               "etag": '"x"', "trashed": False}
    with pytest.raises(CloudMaterializationFailedExn):
        owner(index="impostor").enable_public_reads()
    # A file named like the index that PyYAML can't even load.
    drive.files["bad-date"] = {"name": INDEX_PATH, "mimeType": "application/octet-stream",
                               "parents": [FOLDER], "data": b"not_an_index: 2026-02-31\n",
                               "etag": '"x"', "trashed": False}
    with pytest.raises(CloudMaterializationFailedExn):
        owner(index="bad-date").enable_public_reads()
    # A file holding an index under another name.
    drive.files["copy"] = {"name": "backup.yaml", "mimeType": "application/octet-stream",
                           "parents": [FOLDER], "data": encode_index({}),
                           "etag": '"x"', "trashed": False}
    with pytest.raises(CloudMaterializationFailedExn):
        owner(index="copy").enable_public_reads()
    assert drive.shared == {FOLDER}


def test_setup_refuses_a_trashed_index(drive):
    owner().enable_public_reads()
    drive.files[INDEX]["trashed"] = True
    with pytest.raises(CloudMaterializationFailedExn):
        owner().enable_public_reads()


def test_an_allocation_without_an_index_id_needs_a_new_allocation():
    assert SmallSeaGDriveAdapter("token", FOLDER, None).materialize().status == "needs_user_action"
    assert SmallSeaGDriveAdapter("token", FOLDER, INDEX).materialize().status == "materialized"


def test_generated_ids_come_in_a_pair(drive):
    folder, index = generate_ids("token")
    assert folder and index and folder != index


# ---- Writes ----


def test_a_create_is_found_by_the_owner_and_a_reader(drive):
    url = owner().enable_public_reads()
    ok, etag, _ = owner().upload_fresh("latest-link.yaml", b"head")
    assert ok
    assert owner().download("latest-link.yaml") == (True, b"head", etag)
    assert reader(url).download("latest-link.yaml")[1] == b"head"
    assert set(drive.anonymous_hosts) == {"drive.google.com", "drive.usercontent.google.com"}


def test_a_losing_create_conflicts_and_deletes_its_own_file(drive):
    owner().enable_public_reads()
    stale = owner()
    stale.download("anything")  # caches the empty index
    assert owner().upload_fresh("latest-link.yaml", b"first")[0]
    ok, _, failure = stale.upload_fresh("latest-link.yaml", b"second")
    assert not ok and failure.cas_conflict
    assert len(drive.files_in(FOLDER)) == 2  # the index and the winner
    assert owner().download("latest-link.yaml")[1] == b"first"


def test_a_compare_and_swap_needs_the_current_etag(drive):
    owner().enable_public_reads()
    adapter = owner()
    _, first, _ = adapter.upload_fresh("latest-link.yaml", b"one")
    _, second, _ = adapter.upload_if_match("latest-link.yaml", b"two", first)
    ok, _, failure = adapter.upload_if_match("latest-link.yaml", b"three", first)
    assert not ok and failure.cas_conflict
    assert adapter.download("latest-link.yaml") == (True, b"two", second)


def test_a_compare_and_swap_on_a_missing_path_conflicts(drive):
    owner().enable_public_reads()
    ok, _, failure = owner().upload_if_match("latest-link.yaml", b"x", '"e1"')
    assert not ok and failure.cas_conflict


def test_an_overwrite_creates_a_new_path_and_replaces_an_existing_one(drive):
    owner().enable_public_reads()
    path = "runtime/redistribution/a/b.json"
    assert owner().upload_overwrite(path, b"{}")[0]
    first_entry = index_of(drive)[path]
    assert owner().upload_overwrite(path, b'{"n": 2}')[0]
    assert owner().download(path)[1] == b'{"n": 2}'
    assert index_of(drive)[path] == first_entry


def test_an_overwrite_that_loses_a_create_overwrites_the_winner(drive):
    owner().enable_public_reads()
    stale = owner()
    stale.download("anything")
    assert owner().upload_fresh("signals.yaml", b"theirs")[0]
    assert stale.upload_overwrite("signals.yaml", b"ours")[0]
    assert owner().download("signals.yaml")[1] == b"ours"
    assert len(drive.files_in(FOLDER)) == 2


def test_an_index_write_whose_reply_was_lost_is_found_on_retry(drive):
    owner().enable_public_reads()
    drive.lose_reply_for.add(INDEX)
    assert owner().upload_fresh("B-1.bundle", b"bundle")[0]
    assert "B-1.bundle" in index_of(drive)


def test_the_index_path_is_reserved(drive):
    owner().enable_public_reads()
    ok, _, failure = owner().upload_overwrite(INDEX_PATH, b"junk")
    assert not ok and failure.never_applied
    assert index_of(drive) == {}


def test_a_missing_path_reads_as_absent(drive):
    owner().enable_public_reads()
    ok, _, failure = owner().download("latest-link.yaml")
    assert not ok and failure.absent


def test_a_missing_index_is_a_provider_failure_not_an_absent_path(drive):
    owner().enable_public_reads()
    assert owner().upload_fresh("latest-link.yaml", b"head")[0]
    drive.files[INDEX]["trashed"] = True

    ok, _, failure = owner().download("latest-link.yaml")
    assert not ok and not failure.absent
    ok, _, failure = owner().upload_fresh("latest-link.yaml", b"again")
    assert not ok and failure.outcome_unknown


def test_a_file_the_index_names_that_is_gone_is_a_provider_failure(drive):
    owner().enable_public_reads()
    assert owner().upload_fresh("latest-link.yaml", b"head")[0]
    del drive.files[index_of(drive)["latest-link.yaml"]["file"]]

    ok, _, failure = owner().download("latest-link.yaml")
    assert not ok and not failure.absent
    ok, _, failure = owner().upload_if_match("latest-link.yaml", b"x", '"e1"')
    assert not ok and failure.outcome_unknown


def test_an_owner_whose_cached_index_lacks_a_path_reads_the_index_again(drive):
    owner().enable_public_reads()
    cache = {}
    assert owner(cache).upload_fresh("L-1.yaml", b"one")[0]  # caches an index naming L-1
    assert owner().upload_fresh("L-2.yaml", b"two")[0]  # another device
    assert owner(cache).download("L-2.yaml")[1] == b"two"


def test_one_backend_keeps_two_indexes_in_one_folder_apart(drive):
    # Two candidates can share an allocation ID and folder and differ only in
    # their index; each must read through its own.
    from small_sea_hub.backend import BerthCloudRecord, SmallSeaBackend

    for index, head in (("index-a", b"head A"), ("index-b", b"head B")):
        owner(index=index).enable_public_reads()
        assert owner({}, index=index).upload_fresh("latest-link.yaml", head)[0]
    backend = object.__new__(SmallSeaBackend)
    backend._owner_index_caches = {}

    def read(index):
        cloud = BerthCloudRecord(b"\x01" * 16, b"\x02" * 16, FOLDER, b"\x03" * 16, "gdrive",
                                 "https://www.googleapis.com/drive/v3", None, None, None, None, None,
                                 "token", "2999-01-01T00:00:00+00:00", None, index_file_id=index)
        return backend._make_gdrive_adapter(None, cloud).download("latest-link.yaml")[1]

    assert read("index-a") == b"head A"
    assert read("index-b") == b"head B"
