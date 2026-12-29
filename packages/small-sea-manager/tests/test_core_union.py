"""Micro tests for unioning Constitution events from parked Core commits."""

import pathlib
import sqlite3
from dataclasses import replace

import pytest
from sqlalchemy import create_engine

from cod_sync.repo import Repo
from small_sea_manager import provisioning
from small_sea_manager.constitution_projection import encode_certificate, store_and_project
from small_sea_manager.spine import bootstrap, encoding as spine, view as spine_view
from test_constitution_projection import _cert, _delegation, _mode
from test_admission_records import _setup_team
from wrasse_trust.events import encode_event, make_event
from wrasse_trust.constitution import canonical_constitution_bytes, derive_record_id, sign_constitution_record
from wrasse_trust.keys import key_id_from_public
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def _source(root, alice_hex, event=None, *, corrupt=False, non_sqlite=False, conflict=False, source_ref=None, raw_event=False):
    sync = root / "Participants" / alice_hex / "ProjectX" / "Sync"
    db = sync / "core.db"
    repo = Repo(sync / ".git", sync)
    original = db.read_bytes()
    original_head = repo.head()
    if non_sqlite:
        db.write_bytes(b"not a sqlite database")
    else:
        engine = create_engine(f"sqlite:///{db}")
        with engine.begin() as conn:
            if event is not None:
                if raw_event:
                    conn.exec_driver_sql(
                        "INSERT INTO constitution_event(event_id,event_type,encoded) VALUES(?,?,?)",
                        (event.event_id, event.event_type, encode_event(event)),
                    )
                elif conflict:
                    existing = conn.exec_driver_sql("SELECT event_id FROM constitution_event LIMIT 1").scalar_one()
                    conn.exec_driver_sql("DELETE FROM constitution_event WHERE event_id=?", (existing,))
                    conn.exec_driver_sql(
                        "INSERT INTO constitution_event(event_id,event_type,encoded) VALUES(?,?,?)",
                        (existing, event.event_type, encode_event(event)),
                    )
                else:
                    store_and_project(conn, event)
            if corrupt:
                conn.exec_driver_sql("UPDATE constitution_event SET encoded = x'00' WHERE rowid = (SELECT min(rowid) FROM constitution_event)")
        engine.dispose()
    repo.stage(["core.db"])
    sha = repo.commit("Create parked event source")
    db.write_bytes(original)
    import subprocess
    subprocess.run(["git", "-C", str(sync), "update-ref", "refs/heads/main", original_head], check=True)
    ref = source_ref or "refs/small-sea/core-peer/" + "ab" * 32 + "/latest"
    repo.create_ref_immutable(ref, sha)
    return repo, sha, ref


def _fixture(playground_dir, event_factory=None, **kwargs):
    root = pathlib.Path(playground_dir)
    alice_hex, _bob_hex, _cloud, sync = _setup_team(root)
    event = event_factory() if event_factory else make_event(
        "future_union_test", {"value": 1}, (), Ed25519PrivateKey.generate().private_bytes_raw()
    )
    repo, sha, ref = _source(root, alice_hex, event, **kwargs)
    return root, alice_hex, sync, repo, sha, ref, event


def _integrate(args):
    root, alice_hex, _sync, _repo, sha, _ref, _event = args
    return provisioning.integrate_core_events(root, alice_hex, "ProjectX", sha)


def test_union_adds_teammate_events_and_projects_rows(playground_dir):
    private, _row, payload = _delegation()
    event = make_event("workhorse_delegation", payload, (), private)
    args = _fixture(playground_dir, lambda: event)
    assert _integrate(args) == {"outcome": "integrated", "code": None, "new_events": 1}
    with sqlite3.connect(args[2] / "core.db") as conn:
        assert conn.execute("SELECT count(*) FROM workhorse_delegation WHERE record_id=?", (_row["record_id"],)).fetchone()[0] == 1


def test_union_is_noop_on_replay(playground_dir):
    args = _fixture(playground_dir)
    assert _integrate(args)["outcome"] == "integrated"
    assert _integrate(args) == {"outcome": "no_change", "code": None, "new_events": 0}


def test_union_refuses_whole_batch_on_bad_event(playground_dir):
    args = _fixture(playground_dir, corrupt=True)
    before = (args[2] / "core.db").read_bytes()
    assert _integrate(args)["code"] == "bad_event"
    assert (args[2] / "core.db").read_bytes() == before


def test_union_refuses_conflicting_event_id(playground_dir):
    args = _fixture(playground_dir, conflict=True)
    # A valid event with the same ID but noncanonical trailing whitespace
    # models a conflicting encoding already present in the live Core.
    encoded = encode_event(args[6])
    with sqlite3.connect(args[2] / "core.db") as conn:
        conn.execute(
            "INSERT INTO constitution_event(event_id,event_type,encoded) VALUES(?,?,?)",
            (args[6].event_id, args[6].event_type, encoded + b" "),
        )
        conn.commit()
    assert _integrate(args)["code"] == "event_conflict"


def test_union_refuses_non_sqlite_source(playground_dir):
    args = _fixture(playground_dir, non_sqlite=True)
    assert _integrate(args)["code"] == "bad_source_db"


def test_union_leaves_parked_refs_untouched(playground_dir):
    args = _fixture(playground_dir)
    before = args[3].list_refs("refs/small-sea/core-peer")
    _integrate(args)
    assert args[3].list_refs("refs/small-sea/core-peer") == before


def test_union_commits_core_db_to_git(playground_dir):
    args = _fixture(playground_dir)
    repo, sha = args[3], args[4]
    result = _integrate(args)
    assert result["outcome"] == "integrated"
    assert repo.work_tree_paths_differ_from_head(["core.db"]) is False
    assert repo.head() != sha


def test_union_one_bad_source_does_not_block_another(playground_dir):
    root = pathlib.Path(playground_dir)
    alice_hex, _bob_hex, _cloud, sync = _setup_team(root)
    event_bad = make_event("bad_source", {}, (), Ed25519PrivateKey.generate().private_bytes_raw())
    teammate = "ab" * 32
    _bad_repo, bad_sha, bad_ref = _source(root, alice_hex, event_bad, corrupt=True, source_ref=f"refs/small-sea/core-peer/{teammate}/observations/bad")
    event = make_event("another_union_test", {}, (), Ed25519PrivateKey.generate().private_bytes_raw())
    _good_repo, good_sha, good_ref = _source(root, alice_hex, event, source_ref=f"refs/small-sea/core-peer/{teammate}/observations/good")
    from small_sea_manager.manager import TeamManager
    tm = TeamManager(root, alice_hex)
    # Source refs share one logical teammate, so leave the older bad head
    # visible alongside the latest good one by making the refs divergent.
    result = tm.integrate_core_sources("ProjectX")
    assert len(result) >= 2
    assert {item["outcome"] for item in result} >= {"refused", "integrated"}


def test_union_does_not_change_berth_roles(playground_dir):
    private, row, payload = _mode()
    root = pathlib.Path(playground_dir)
    alice_hex, _bob_hex, _cloud, sync = _setup_team(root)
    with sqlite3.connect(sync / "core.db") as conn:
        teammate_id = conn.execute("SELECT id FROM teammate LIMIT 1").fetchone()[0]
        berth_id = conn.execute("SELECT id FROM team_app_berth LIMIT 1").fetchone()[0]
        role_before = conn.execute("SELECT role FROM berth_role WHERE teammate_id=? AND berth_id=?", (teammate_id, berth_id)).fetchone()[0]
    fields = {k: payload[k] for k in ("record_type", "author_teammate_id", "author_device_key_id", "created_at", "anchor_commit", "constitution_digest", "schema_version", "teammate_id", "berth_id", "mode")}
    fields["teammate_id"], fields["berth_id"] = teammate_id.hex(), berth_id.hex()
    canonical = canonical_constitution_bytes(fields)
    payload.update(fields, record_id=derive_record_id(canonical).hex(), signature=sign_constitution_record(private, canonical).hex())
    row["teammate_id"], row["berth_id"] = teammate_id, berth_id
    row["record_id"] = derive_record_id(canonical)
    event = make_event("integration_mode_change", payload, (), private)
    repo, sha, ref = _source(root, alice_hex, event)
    args = (root, alice_hex, sync, repo, sha, ref, event)
    result = _integrate(args)
    assert result["outcome"] == "integrated"
    with sqlite3.connect(args[2] / "core.db") as conn:
        role_after = conn.execute("SELECT role FROM berth_role WHERE teammate_id=? AND berth_id=?", (row["teammate_id"], row["berth_id"])).fetchone()[0]
        assert role_after == role_before
        assert conn.execute("SELECT count(*) FROM integration_mode_change WHERE record_id=?", (row["record_id"],)).fetchone()[0] == 1


def test_bad_pending_event_does_not_block_other_source(playground_dir):
    root = pathlib.Path(playground_dir)
    alice_hex, _bob_hex, _cloud, _sync = _setup_team(root)
    cert, teammate_id, private, _ = _cert()
    cert = replace(cert, signature=b"\x00" * 64)
    parent = make_event("unknown_parent", {}, (), private)
    bad = make_event("key_certificate", encode_certificate(cert, teammate_id), (parent.event_id,), private)
    _bad_repo, bad_sha, _ = _source(root, alice_hex, bad, raw_event=True, source_ref="refs/small-sea/core-peer/" + "cd" * 32 + "/observations/bad")
    assert provisioning.integrate_core_events(root, alice_hex, "ProjectX", bad_sha)["code"] == "bad_projection"
    _good_repo, good_sha, _ = _source(root, alice_hex, parent, source_ref="refs/small-sea/core-peer/" + "cd" * 32 + "/observations/good")
    assert provisioning.integrate_core_events(root, alice_hex, "ProjectX", good_sha) == {"outcome": "integrated", "code": None, "new_events": 1}


def test_removal_event_travels_by_core_union(playground_dir):
    from test_teammate_removal_and_prekeys import _bootstrap_remote_teammate_installation
    from small_sea_manager.constitution_projection import record_key_certificate
    from wrasse_trust.identity import issue_membership_cert
    from wrasse_trust.keys import ProtectionLevel, generate_key_pair, teammate_id_for

    state = _bootstrap_remote_teammate_installation(pathlib.Path(playground_dir))
    alice_root, alice = state["alice_root"], state["alice_hex"]
    bob_root, bob = state["bob_root"], state["bob_hex"]
    team_id, alice_id = provisioning._team_row(alice_root, alice, "ProjectX")
    private, public = provisioning.get_current_team_device_key(alice_root, alice, "ProjectX")
    provisioning._record_authority_anchor(
        bob_root, bob, team_id, public, adopted_via="invitation-acceptance",
        evidence_ref="shared baseline", enrollment_completed=True,
    )
    carol, _ = generate_key_pair(ProtectionLevel.DAILY)
    carol_id = teammate_id_for(carol.public_key)
    cert = issue_membership_cert(
        carol, provisioning._participant_key_from_public(public),
        private, team_id, alice_id,
    )
    alice_sync = provisioning._team_sync_dir(alice_root, alice, "ProjectX")
    alice_repo = Repo(alice_sync / ".git", alice_sync)
    bob_sync = provisioning._team_sync_dir(bob_root, bob, "ProjectX")
    engine = create_engine(f"sqlite:///{alice_sync / 'core.db'}")
    with engine.begin() as conn:
        record_key_certificate(conn, cert, alice_id, private)
    engine.dispose()
    alice_repo.stage(["core.db"])
    alice_repo.commit("Enroll Carol")
    # Fetch Alice's commits into Bob's repository before each Core union.
    import subprocess
    def integrate_alice():
        subprocess.run(
            ["git", "-C", str(bob_sync), "fetch", str(alice_sync), "HEAD"],
            check=True, capture_output=True,
        )
        return provisioning.integrate_core_events(bob_root, bob, "ProjectX", alice_repo.head())

    assert integrate_alice()["outcome"] == "integrated"
    before = provisioning.load_transitional_authority_view(bob_root, bob, "ProjectX")
    assert carol.public_key in before.trusted_keys[carol_id]
    provisioning.remove_teammate(alice_root, alice, "ProjectX", carol_id)
    assert integrate_alice()["outcome"] == "integrated"
    after = provisioning.load_transitional_authority_view(bob_root, bob, "ProjectX")
    assert carol_id not in after.trusted_keys
    assert after.identifier != before.identifier
    with sqlite3.connect(bob_sync / "core.db") as conn:
        # Bob retains Carol's certificate: the view, not row deletion, removes trust.
        assert conn.execute("SELECT 1 FROM key_certificate WHERE cert_id=?", (cert.cert_id,)).fetchone()
        assert conn.execute("SELECT count(*) FROM constitution_event WHERE event_type='teammate_removed'").fetchone()[0] == 1


def _announcement_pair(playground_dir):
    """Alice and Bob installations, with Alice already holding Bob's Core state."""
    from test_teammate_removal_and_prekeys import _bootstrap_remote_teammate_installation
    import subprocess

    state = _bootstrap_remote_teammate_installation(pathlib.Path(playground_dir))
    alice_root, alice = state["alice_root"], state["alice_hex"]
    bob_root, bob = state["bob_root"], state["bob_hex"]
    team_id, bob_id = provisioning._team_row(bob_root, bob, "ProjectX")
    alice_sync = provisioning._team_sync_dir(alice_root, alice, "ProjectX")
    bob_sync = provisioning._team_sync_dir(bob_root, bob, "ProjectX")
    bob_repo = Repo(bob_sync / ".git", bob_sync)
    with sqlite3.connect(bob_sync / "core.db") as conn:
        berth_id = conn.execute("SELECT id FROM team_app_berth LIMIT 1").fetchone()[0]

    def bob_commits():
        bob_repo.stage(["core.db"])
        return bob_repo.commit("Bob's Core change")

    def alice_integrates(sha):
        subprocess.run(["git", "-C", str(alice_sync), "fetch", str(bob_sync), sha], check=True, capture_output=True)
        return provisioning.integrate_core_events(alice_root, alice, "ProjectX", sha)

    def bob_moves_storage(location):
        return provisioning.publish_teammate_berth_storage_announcement(
            bob_root, bob, "ProjectX", bob_id, berth_id,
            {"protocol": "s3", "url": "http://bob.invalid", "location": location},
        )

    def alice_selects():
        engine = create_engine(f"sqlite:///{alice_sync / 'core.db'}")
        try:
            with engine.connect() as conn:
                return provisioning.selected_teammate_berth_storage_announcement(conn, bob_id, berth_id, team_id=team_id)
        finally:
            engine.dispose()

    # Bring Alice up to date with Bob's baseline, so later changes are route-only.
    alice_integrates(bob_commits())
    return alice_sync, bob_sync, bob_commits, alice_integrates, bob_moves_storage, alice_selects


def test_route_only_change_travels_by_core_union(playground_dir):
    _alice_sync, _bob_sync, bob_commits, alice_integrates, bob_moves_storage, alice_selects = _announcement_pair(playground_dir)
    published = bob_moves_storage("bob-moved")
    sha = bob_commits()
    assert alice_integrates(sha) == {"outcome": "integrated", "code": None, "new_events": 0}
    selection = alice_selects()
    assert selection.status == "announced"
    assert selection.announcement_id.hex() == published["announcement_id_hex"]
    assert selection.transport.location == "bob-moved"
    assert alice_integrates(sha) == {"outcome": "no_change", "code": None, "new_events": 0}


def test_forged_copy_does_not_block_the_real_announcement(playground_dir):
    alice_sync, bob_sync, bob_commits, alice_integrates, bob_moves_storage, alice_selects = _announcement_pair(playground_dir)
    published = bob_moves_storage("bob-moved")
    with sqlite3.connect(bob_sync / "core.db") as bob_db:
        real = list(bob_db.execute(
            "SELECT * FROM teammate_berth_storage_announcement WHERE announcement_id=?",
            (bytes.fromhex(published["announcement_id_hex"]),),
        ).fetchone())
    bob_db.close()
    forged = real[:5] + ["forged-location"] + real[6:]
    # A forged copy under Bob's ID reaches Alice first, say through another teammate.
    conn = sqlite3.connect(alice_sync / "core.db")
    conn.execute("INSERT INTO teammate_berth_storage_announcement VALUES (?,?,?,?,?,?,?,?,?,?)", forged)
    conn.commit()
    conn.close()
    # Bob's source carries his real row and an unrelated Constitution event.
    engine = create_engine(f"sqlite:///{bob_sync / 'core.db'}")
    with engine.begin() as bob_conn:
        store_and_project(bob_conn, make_event(
            "future_union_test", {"value": 2}, (), Ed25519PrivateKey.generate().private_bytes_raw()))
    engine.dispose()

    assert alice_integrates(bob_commits()) == {"outcome": "integrated", "code": None, "new_events": 1}
    selection = alice_selects()
    assert selection.announcement_id.hex() == published["announcement_id_hex"]
    assert selection.transport.location == "bob-moved"


def test_union_refuses_malformed_announcement_row(playground_dir):
    _alice_sync, bob_sync, bob_commits, alice_integrates, bob_moves_storage, _alice_selects = _announcement_pair(playground_dir)
    bob_moves_storage("bob-moved")
    conn = sqlite3.connect(bob_sync / "core.db")
    conn.execute(
        "UPDATE teammate_berth_storage_announcement SET signature='not bytes' "
        "WHERE rowid = (SELECT min(rowid) FROM teammate_berth_storage_announcement)"
    )
    conn.commit()
    conn.close()
    assert alice_integrates(bob_commits())["code"] == "bad_announcement"


def _spine_change(playground_dir):
    """A team, its Core, and a way to park a source with more spine_object rows."""
    root = pathlib.Path(playground_dir)
    alice_hex, _bob_hex, _cloud, sync = _setup_team(root)
    with sqlite3.connect(sync / "core.db") as conn:
        ((origin, genesis),) = conn.execute("SELECT object_id, encoded FROM spine_object")
    (founder,) = spine.decode_genesis(genesis)["body"]["devices"]
    seed, _public = provisioning.get_current_team_device_key(root, alice_hex, "ProjectX")

    def link(signer=seed, origin=origin, parent=None, device=None, label="", time=1):
        """One signed event that adds a device to the founder's."""
        device = device or spine.public_key(Ed25519PrivateKey.generate().private_bytes_raw())
        return spine.make_event(signer, origin, "ordinary", parent or origin, {
            "op": "add_device", "member_id": founder["member_id"], "device_key": device, "label": label,
        }, time)

    def integrate(*rows):
        db, repo = sync / "core.db", Repo(sync / ".git", sync)
        original, head = db.read_bytes(), repo.head()
        with sqlite3.connect(db) as conn:
            conn.executemany("INSERT INTO spine_object VALUES (?, ?, ?)", rows)
        repo.stage(["core.db"])
        source = repo.commit("Create parked spine source")
        repo._run(["update-ref", "refs/heads/main", head])
        db.write_bytes(original)
        return provisioning.integrate_core_events(root, alice_hex, "ProjectX", source)

    def held():
        with sqlite3.connect(sync / "core.db") as conn:
            return set(conn.execute("SELECT * FROM spine_object"))

    return link, integrate, held, sync


def _spine_row(raw):
    return spine.decode_object(raw)["id"], "ordinary", raw


def test_union_records_a_source_with_only_spine_changes(playground_dir):
    link, integrate, held, sync = _spine_change(playground_dir)
    row = _spine_row(link())
    assert integrate(row) == {"outcome": "integrated", "code": None, "new_events": 0}
    assert row in held()
    assert not Repo(sync / ".git", sync).work_tree_paths_differ_from_head(["core.db"])


def _classification(rows):
    genesis = next(raw for _id, kind, raw in rows if kind == "genesis")
    return spine_view.compute_view([raw for _id, _kind, raw in rows], genesis)["classification"]


def test_union_stores_the_join_of_concurrent_spine_changes(playground_dir):
    link, integrate, held, sync = _spine_change(playground_dir)
    first, second = _spine_row(link()), _spine_row(link())
    assert integrate(first)["outcome"] == integrate(second)["outcome"] == "integrated"
    rows = held()
    assert {first, second} <= rows
    (join,) = [raw for _id, kind, raw in rows if kind == "join"]
    assert spine.decode_join(join)["body"]["payload"]["tips"] == sorted([first[0], second[0]])
    assert _classification(rows) == "followed"
    assert not Repo(sync / ".git", sync).work_tree_paths_differ_from_head(["core.db"])


def test_union_takes_in_a_join_another_computer_already_stored(playground_dir):
    link, integrate, held, _sync = _spine_change(playground_dir)
    first, second = _spine_row(link()), _spine_row(link())
    integrate(first)
    (genesis,) = [raw for _id, kind, raw in held() if kind == "genesis"]
    join = spine_view.compute_view([first[2], second[2]], genesis)["join"]
    before = held()
    assert integrate(second, (spine.decode_join(join)["id"], "join", join))["outcome"] == "integrated"
    assert held() == before | {second, (spine.decode_join(join)["id"], "join", join)}


def test_a_late_spine_change_beside_work_built_on_the_join_joins_too(playground_dir):
    link, integrate, held, _sync = _spine_change(playground_dir)
    first, second = _spine_row(link()), _spine_row(link())
    integrate(first)
    integrate(second)
    (join_id,) = [object_id for object_id, kind, _raw in held() if kind == "join"]
    integrate(_spine_row(link(parent=join_id)))
    # Its author hadn't seen the join.
    late = _spine_row(link(parent=second[0]))
    assert integrate(late)["outcome"] == "integrated"
    assert late in held()
    assert _classification(held()) == "followed"


def test_union_joins_many_changes_that_do_not_touch_each_other(playground_dir):
    link, integrate, held, _sync = _spine_change(playground_dir)
    links = {_spine_row(link()) for _ in range(20)}
    assert integrate(*links)["outcome"] == "integrated"
    assert links <= held()
    assert _classification(held()) == "followed"


def test_union_joins_two_approvals_of_the_same_device(playground_dir):
    link, integrate, held, _sync = _spine_change(playground_dir)
    device = spine.public_key(Ed25519PrivateKey.generate().private_bytes_raw())
    approvals = {_spine_row(link(device=device, time=time)) for time in (1, 2)}
    assert integrate(*approvals)["outcome"] == "integrated"
    assert approvals <= held()
    assert _classification(held()) == "followed"


@pytest.mark.parametrize("why, expected", [
    ("different_labels", "conflict"), ("eleven_approvals", "too many to check automatically")])
def test_union_leaves_changes_it_cannot_join_for_a_person(playground_dir, why, expected):
    link, integrate, held, sync = _spine_change(playground_dir)
    if why == "different_labels":
        device = spine.public_key(Ed25519PrivateKey.generate().private_bytes_raw())
        rows = [_spine_row(link(device=device, label=label)) for label in ("", "laptop")]
    else:
        device = spine.public_key(Ed25519PrivateKey.generate().private_bytes_raw())
        rows = [_spine_row(link(device=device, time=time)) for time in range(11)]
    assert integrate(*rows)["outcome"] == "integrated"
    assert set(rows) <= held()
    assert not [kind for _id, kind, _raw in held() if kind == "join"]
    assert _classification(held()) == expected
    # What a person sees when they then link a computer or accept an invitation.
    engine = provisioning._sqlite_engine(sync / "core.db")
    with engine.connect() as conn, pytest.raises(ValueError, match=f"this one is: {expected}"):
        objects = bootstrap.objects(conn)
        bootstrap.linked_view(objects, next(i for i, kind, _raw in held() if kind == "genesis"))
    engine.dispose()


@pytest.mark.parametrize("bad", [
    "unauthorized", "other_origin", "wrong_id", "wrong_kind", "missing_parent", "not_bytes",
    "a_number", "nested_too_deeply"])
def test_union_refuses_a_source_with_a_bad_spine_object(playground_dir, bad):
    link, integrate, held, _sync = _spine_change(playground_dir)
    good = link()
    object_id, kind, raw = _spine_row(good)
    if bad == "unauthorized":
        row = _spine_row(link(signer=Ed25519PrivateKey.generate().private_bytes_raw()))
    elif bad == "other_origin":
        row = _spine_row(link(origin="ab" * 32))
    elif bad == "wrong_id":
        row = ("cd" * 32, kind, link())
    elif bad == "wrong_kind":
        row = (_spine_row(other := link())[0], "join", other)
    elif bad == "missing_parent":
        body = spine.decode_object(good)["body"]
        seed = Ed25519PrivateKey.generate().private_bytes_raw()
        row = _spine_row(spine.make_event(seed, body["origin"], "ordinary", "ef" * 32, body["payload"], 1))
    elif bad == "not_bytes":
        row = ("cd" * 32, kind, "text")
    elif bad == "a_number":
        row = ("cd" * 32, kind, b"1")
    else:
        row = ("cd" * 32, kind, b"[" * 100_000)
    before = held()
    assert integrate((object_id, kind, raw), row) == {
        "outcome": "refused", "code": "bad_spine_object", "new_events": 0}
    assert held() == before
