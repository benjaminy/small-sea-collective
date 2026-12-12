"""The Hub's indexed Dropbox adapter and index reader against the real Dropbox.

test_link_index.py tested option A with the experiment's own stores; this runs
the Hub's code (small_sea_hub.adapters.indexed over SmallSeaDropboxAdapter)
the same way the Hub would, in one fresh folder:

1. setup creates the index, and a second setup finds the same one;
2. creates, a compare-and-swap, and an overwrite, each read back by the
   owner and by an anonymous reader holding only the index's URL;
3. a create that stopped after its empty file reads as absent to both, and
   the next create finishes it;
4. a reader polling for a missing path, then catching up when a head names
   a new path;
5. two devices creating one path at once: exactly one wins.

It talks to Dropbox directly, which only experiments may do, and needs
SMALL_SEA_REAL_PROVIDERS as test_direct_links.py describes:

    SMALL_SEA_REAL_PROVIDERS=/path/to/providers.toml uv run pytest Experiments/real_providers/test_hub_index_adapter.py -s

Each run leaves its ss-hubindex-<random> folder behind.
"""

import threading
import uuid

import pytest

from small_sea_hub.adapters.dropbox import SmallSeaDropboxAdapter
from small_sea_hub.adapters.indexed import INDEX_READ_HOSTS, IndexedStorageAdapter, IndexReader

from test_direct_links import _config, _token


def test_hub_indexed_dropbox():
    config = _config()
    if "dropbox" not in config:
        pytest.skip("no [dropbox] section")
    token = _token("dropbox", config["dropbox"])
    folder = f"ss-hubindex-{uuid.uuid4().hex[:12]}"

    def device():
        return IndexedStorageAdapter(SmallSeaDropboxAdapter(token, folder_prefix=folder), {})

    # 1. Setup, twice.
    index_url = device().enable_public_reads()
    assert device().enable_public_reads() == index_url
    print(f"\nfolder {folder}; index URL {index_url}")
    bob = IndexReader(index_url, INDEX_READ_HOSTS["dropbox"])

    # 4 (first half). An idle poll for a head nobody has written.
    ok, _, failure = bob.download("latest-link.yaml")
    assert not ok and failure.absent

    # 2. Creates, compare-and-swap, overwrite.
    alice = device()
    ok, etag, _ = alice.upload_fresh("latest-link.yaml", b"head 1\n")
    assert ok
    ok, _, failure = device().upload_fresh("latest-link.yaml", b"another head\n")
    assert not ok and failure.cas_conflict
    ok, etag2, _ = alice.upload_if_match("latest-link.yaml", b"head 2\n", etag)
    assert ok
    ok, _, failure = alice.upload_if_match("latest-link.yaml", b"stale\n", etag)
    assert not ok and failure.cas_conflict
    assert device().download("latest-link.yaml") == (True, b"head 2\n", etag2)
    assert device().upload_overwrite("runtime/r.json", b"{}")[0]
    assert device().upload_overwrite("runtime/r.json", b'{"n": 2}')[0]
    print("creates, compare-and-swap and overwrite behaved")

    # 4 (second half). A new path that a head names: Bob's cached index lacks it.
    assert alice.upload_fresh("L-1.yaml", b"link 1\n")[0]
    assert bob.download("L-1.yaml", expect_present=True)[1] == b"link 1\n"
    assert bob.download("runtime/r.json", expect_present=True)[1] == b'{"n": 2}'
    print("Bob caught up on a path his cached index lacked")

    # 3. A create that stopped after its empty file.
    stopped = device()
    stopped.raw.create("signals.yaml", b"")
    ok, _, failure = device().download("signals.yaml")
    assert not ok and failure.absent
    ok, _, failure = IndexReader(index_url, INDEX_READ_HOSTS["dropbox"]).download("signals.yaml")
    assert not ok and failure.absent
    assert device().upload_fresh("signals.yaml", b"version: 1\n")[0]
    assert IndexReader(index_url, INDEX_READ_HOSTS["dropbox"]).download(
        "signals.yaml", expect_present=True)[1] == b"version: 1\n"
    print("a stopped create read as absent, and the next create finished it")

    # 5. Two devices create one path at once.
    results = {}

    def claim(key, data):
        results[key] = device().upload_fresh("claim.txt", data)

    threads = [threading.Thread(target=claim, args=(k, f"{k}\n".encode())) for k in ("first", "second")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    outcomes = {k: ("created" if r[0] else str(r[2])) for k, r in results.items()}
    print(f"two devices create claim.txt: {outcomes}")
    assert [r[0] for r in results.values()].count(True) == 1
    loser = next(r for r in results.values() if not r[0])
    assert loser[2].cas_conflict
    winner = next(k for k, r in results.items() if r[0])
    assert IndexReader(index_url, INDEX_READ_HOSTS["dropbox"]).download(
        "claim.txt", expect_present=True)[1] == f"{winner}\n".encode()
