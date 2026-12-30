"""Bob's installation moves to another folder, as it will when he goes to another laptop."""

import shutil

from live_test_support import connected, festival, hubs
from test_support import minio_server_gen  # noqa: F401  (pytest fixture)
from try_it import pack, unpack


def test_bob_still_works_after_moving(minio_server_gen, tmp_path):
    with festival(minio_server_gen()) as people:
        pack(people.bob, tmp_path / "bob.tar.gz")
        shutil.rmtree(people.bob.root)
        moved = unpack(tmp_path / "bob.tar.gz", tmp_path / "other laptop")
        assert moved.root != people.bob.root
        with hubs(people.alice, moved) as (alice_hub, bob_hub):
            alice, bob = connected(alice_hub, bob_hub, moved)
            alice.send(b"by the main gate")
            assert bob.recv(timeout=5) == b"by the main gate"
