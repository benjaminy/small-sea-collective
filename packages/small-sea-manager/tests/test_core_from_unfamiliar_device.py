"""Micro tests: Core's own records introduce a device that signed its history.

Alice trusts Bob's first device and hasn't heard of the laptop that device
linked. She is given Core history with commits the laptop signed. The same
Core holds the signed Constitution events that link the laptop, so Alice can
check them against her own anchor and accept the history. Verification stores
nothing, whether or not it succeeds.
"""

import pathlib
import sqlite3
import subprocess
from contextlib import closing
from types import SimpleNamespace

import anyio
import pytest
from cod_sync.async_repo import Repo as AsyncRepo
from cod_sync.repo import Repo
from cod_sync.verify import SignatureInvalidError, UnknownSignerError
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from wrasse_trust.identity import issue_device_link_cert, sign_device_link

import small_sea_manager.provisioning as provisioning
from small_sea_manager.git_signing import core_signed_repo, signed_repo
from small_sea_manager.git_verification import core_history_verifier

from test_upload_key_delivery import integrate_from, two_teammates

TEAM = "ProjectX"

pytestmark = pytest.mark.usefixtures("note_to_self_passthrough")


@pytest.fixture
def scene(playground_dir):
    root = pathlib.Path(playground_dir)
    alice, bobs_first = two_teammates(root)
    laptop_root = bobs_first.link_laptop().root
    alice, bob = alice.participant, bobs_first.participant
    sync = provisioning._team_sync_dir(laptop_root, bob, TEAM)
    repo = core_signed_repo(laptop_root, bob, TEAM, Repo(sync / ".git", sync))
    scene = SimpleNamespace(root=root, laptop_root=laptop_root, alice=alice, bob=bob, sync=sync, repo=repo)
    _commit(scene, "laptop was here")
    return scene


def _commit(scene, content):
    """Record whatever is in the laptop's core.db, with a new file so there is always a change."""
    (scene.sync / "note").write_text(content)
    scene.repo.stage(["note", "core.db"])
    return scene.repo.commit(content)


def _alice_sync(scene):
    return provisioning._team_sync_dir(scene.root, scene.alice, TEAM)


def _git(sync, *args, **kwargs):
    return subprocess.run(["git", "-C", str(sync), *args], capture_output=True, check=True, **kwargs).stdout.strip()


def _verify(scene, head):
    """Alice checks a head from the laptop, which must leave her own Core as it was."""
    sync = _alice_sync(scene)
    _git(sync, "fetch", "--no-tags", str(scene.sync), head)
    before = _state(scene)
    verifier = core_history_verifier(scene.root, scene.alice, TEAM)
    try:
        return anyio.run(verifier.verify_history, AsyncRepo(sync / ".git", sync), head)
    finally:
        assert _state(scene) == before


def _state(scene):
    sync = _alice_sync(scene)
    with closing(sqlite3.connect(sync / "core.db")) as conn:
        return _git(sync, "rev-parse", "HEAD"), "\n".join(conn.iterdump())


def _current_device_keys(scene):
    return {
        key for keys in provisioning.get_current_recipient_device_keys_by_teammate(
            scene.root, scene.alice, TEAM).values() for key in keys
    }


def _laptop_key(scene):
    return provisioning.get_current_team_device_key(scene.laptop_root, scene.bob, TEAM)[1]


def _change_laptop_core(scene, sql, *args):
    with closing(sqlite3.connect(scene.sync / "core.db")) as conn:
        assert conn.execute(sql, args).rowcount > 0
        conn.commit()


def _new_key():
    private = Ed25519PrivateKey.generate()
    return private.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption(),
    ), private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def test_core_introduces_another_teammates_laptop(scene):
    assert _laptop_key(scene) not in _current_device_keys(scene)
    head = scene.repo.head()

    assert head in _verify(scene, head)

    assert integrate_from(scene.root, scene.alice, scene.sync)["outcome"] == "integrated"
    assert _laptop_key(scene) in _current_device_keys(scene)


def test_a_removed_teammates_laptop_signed_history_but_gains_no_authority(scene):
    [bob_teammate] = [
        bytes.fromhex(m["id"]) for m in provisioning.list_teammates(scene.root, scene.alice, TEAM)
        if bytes.fromhex(m["id"]) != provisioning._team_row(scene.root, scene.alice, TEAM)[1]
    ]
    provisioning.remove_teammate(scene.root, scene.alice, TEAM, bob_teammate)
    head = scene.repo.head()

    assert head in _verify(scene, head)

    assert integrate_from(scene.root, scene.alice, scene.sync)["outcome"] == "integrated"
    assert _laptop_key(scene) not in _current_device_keys(scene)


@pytest.mark.parametrize("damage", ["missing", "invalid", "no_table", "no_core"])
def test_without_usable_records_the_laptop_stays_unknown(scene, damage):
    if damage == "missing":
        with closing(sqlite3.connect(_alice_sync(scene) / "core.db")) as conn:
            known = [row[0] for row in conn.execute("SELECT event_id FROM constitution_event")]
        marks = ",".join("?" * len(known))
        _change_laptop_core(scene, f"DELETE FROM constitution_event WHERE event_id NOT IN ({marks})", *known)
    elif damage == "invalid":
        _change_laptop_core(scene, "UPDATE constitution_event SET encoded = x'00'")
    elif damage == "no_table":
        with closing(sqlite3.connect(scene.sync / "core.db")) as conn:
            conn.execute("DROP TABLE constitution_event")
    else:
        _git(scene.sync, "rm", "-q", "--cached", "core.db")
        (scene.sync / "core.db").rename(scene.sync.parent / "elsewhere.db")
    (scene.sync / "note").write_text(damage)
    scene.repo.stage(["note"] + ([] if damage == "no_core" else ["core.db"]))
    head = scene.repo.commit(damage)

    with pytest.raises(UnknownSignerError):
        _verify(scene, head)


@pytest.mark.parametrize("claims_link", [False, True])
def test_a_stranger_is_refused_even_with_records_that_link_itself(scene, claims_link):
    private, public = _new_key()
    if claims_link:
        team_id, teammate = provisioning._team_row(scene.laptop_root, scene.bob, TEAM)
        stranger = provisioning._participant_key_from_public(public)
        cert = issue_device_link_cert(
            subject_key=stranger, issuer_key=stranger, issuer_private_key=private,
            team_id=team_id, teammate_id=teammate,
            device_signature=sign_device_link(private, team_id, teammate),
        )
        engine = provisioning._sqlite_engine(scene.sync / "core.db")
        with engine.begin() as conn:
            provisioning.record_key_certificate(conn, cert, teammate, private)
        engine.dispose()
    scene.repo = signed_repo(scene.repo, private, scene.root / "stranger-keys")
    head = _commit(scene, "stranger")

    with pytest.raises(UnknownSignerError) as caught:
        _verify(scene, head)
    assert caught.value.commit == head


def test_a_bad_signature_is_refused_after_the_laptop_is_introduced(scene):
    raw = _git(scene.sync, "cat-file", "commit", _commit(scene, "honest words"))
    forged = raw.replace(b"honest words", b"forged words") + b"\n"
    assert forged != raw + b"\n"
    bad = _git(scene.sync, "hash-object", "-t", "commit", "-w", "--stdin", input=forged).decode()
    _git(scene.sync, "update-ref", "HEAD", bad)
    # Git reports newest first, so Alice meets the unfamiliar signer before the bad commit.
    head = _commit(scene, "on top")

    with pytest.raises(SignatureInvalidError) as caught:
        _verify(scene, head)
    assert caught.value.commit == bad


def test_the_laptop_cannot_start_a_history(scene):
    _git(scene.sync, "checkout", "-q", "--orphan", "other")
    head = _commit(scene, "wrong root")

    with pytest.raises(UnknownSignerError, match="authority-anchor"):
        _verify(scene, head)
