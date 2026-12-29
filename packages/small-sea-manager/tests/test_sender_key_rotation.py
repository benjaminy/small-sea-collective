import json
import pathlib
import shutil
import sqlite3
from dataclasses import replace

import pytest
from cryptography.exceptions import InvalidSignature

from cuttlefish.group import _derive_message_key, group_decrypt, group_encrypt

# These tests exercise sender-key distribution and rotation, not the publication
# context; one fixed context stands in for whatever object is being published.
CONTEXT = b"sender-key-fixture-context"
from small_sea_manager.manager import TeamManager
from small_sea_manager import provisioning
from small_sea_manager.provisioning import (
    _publish_local_device_prekey_bundle,
    _store_team_certificate,
    _team_row,
    _team_sync_dir,
    create_new_participant,
    create_team,
    get_current_team_device_key,
)
from small_sea_note_to_self.db import device_local_db_path, note_to_self_sync_db_path
from small_sea_note_to_self.sender_keys import (
    load_peer_sender_key,
    load_all_peer_sender_keys,
    load_team_sender_key,
    receiver_record_from_distribution,
    install_peer_sender_key,
    save_team_sender_key,
)
from sqlalchemy import create_engine, text
from wrasse_trust.identity import issue_membership_cert
from wrasse_trust.keys import ProtectionLevel, generate_key_pair, key_id_from_public
from cod_sync.git import gitCmd


def _copy_team_baseline(
    src_root,
    src_participant_hex: str,
    dst_root,
    dst_participant_hex: str,
    team_name: str,
    team_id: bytes,
    teammate_id: bytes,
):
    src = src_root / "Participants" / src_participant_hex / team_name
    dst = dst_root / "Participants" / dst_participant_hex / team_name
    shutil.copytree(src, dst)
    with sqlite3.connect(note_to_self_sync_db_path(dst_root, dst_participant_hex)) as conn:
        conn.execute(
            "INSERT INTO team (id, name, self_in_team) VALUES (?, ?, ?)",
            (team_id, team_name, teammate_id),
        )
        conn.commit()


def _copy_device_prekey_bundle_row(src_team_db: pathlib.Path, dst_team_db: pathlib.Path, device_key_id: bytes):
    with sqlite3.connect(src_team_db) as src_conn:
        row = src_conn.execute(
            "SELECT device_key_id, prekey_bundle_json, published_at "
            "FROM device_prekey_bundle WHERE device_key_id = ?",
            (device_key_id,),
        ).fetchone()
    assert row is not None
    with sqlite3.connect(dst_team_db) as dst_conn:
        dst_conn.execute(
            """
            INSERT OR REPLACE INTO device_prekey_bundle
            (device_key_id, prekey_bundle_json, published_at)
            VALUES (?, ?, ?)
            """,
            row,
        )
        dst_conn.commit()


def _team_db(root: pathlib.Path, participant_hex: str, team_name: str) -> pathlib.Path:
    return root / "Participants" / participant_hex / team_name / "Sync" / "core.db"


def _add_same_teammate_linked_device_bundle(root: pathlib.Path, participant_hex: str, team_name: str):
    linked_device_key, _linked_device_private_key = generate_key_pair(ProtectionLevel.DAILY)
    return _publish_device_prekey_bundle_for_public_key(
        root,
        participant_hex,
        team_name,
        linked_device_key.public_key,
        _linked_device_private_key,
        issue_link_cert=True,
    )


def _publish_device_prekey_bundle_for_public_key(
    root: pathlib.Path,
    participant_hex: str,
    team_name: str,
    public_key: bytes,
    private_key: bytes,
    *,
    issue_link_cert: bool = False,
):
    team_id, _teammate_id = _team_row(root, participant_hex, team_name)
    if issue_link_cert:
        provisioning.issue_device_link_for_teammate(
            root,
            participant_hex,
            team_name,
            public_key,
        )
    device_key_id = key_id_from_public(public_key)
    identity = provisioning.generate_identity_key_pair()
    signed_prekey, _signed_prekey_private_key = provisioning.generate_signed_prekey(
        identity.signing_private_key
    )
    one_time_prekeys = provisioning.generate_one_time_prekeys(2)
    bundle = provisioning.build_prekey_bundle(
        participant_id=device_key_id,
        identity=identity,
        signed_prekey=signed_prekey,
        one_time_prekeys=[prekey for prekey, _private_key in one_time_prekeys],
    )
    team_db = _team_db(root, participant_hex, team_name)
    with sqlite3.connect(team_db) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO device_prekey_bundle
            (device_key_id, prekey_bundle_json, published_at)
            VALUES (?, ?, ?)
            """,
            (
                device_key_id,
                json.dumps(provisioning._signed_device_prekey_bundle(
                    team_id=team_id, device_key_id=device_key_id,
                    prekey_bundle=bundle, private_key=private_key,
                    published_at="2026-04-13T00:00:00+00:00", generation=1,
                ), sort_keys=True),
                "2026-04-13T00:00:00+00:00",
            ),
        )
        conn.commit()
    return device_key_id


def _bootstrap_remote_teammate_installation(workspace: pathlib.Path):
    alice_root = workspace / "alice"
    bob_root = workspace / "bob"
    alice_root.mkdir()
    bob_root.mkdir()

    alice_hex = create_new_participant(alice_root, "Alice")
    bob_hex = create_new_participant(bob_root, "Bob")

    team_result = create_team(alice_root, alice_hex, "ProjectX")
    team_id = bytes.fromhex(team_result["team_id_hex"])
    alice_teammate_id = bytes.fromhex(team_result["teammate_id_hex"])
    alice_local_db = device_local_db_path(alice_root, alice_hex)
    alice_sender = load_team_sender_key(alice_local_db, team_id)
    assert alice_sender is not None

    key_pair = provisioning.generate_key_pair(provisioning.ProtectionLevel.DAILY)
    bob_teammate_id = provisioning.teammate_id_for(key_pair[0].public_key)
    alice_team_db = _team_db(alice_root, alice_hex, "ProjectX")
    _copy_team_baseline(
        alice_root,
        alice_hex,
        bob_root,
        bob_hex,
        "ProjectX",
        team_id,
        bob_teammate_id,
    )

    bob_team_id, bob_self_teammate_id = _team_row(bob_root, bob_hex, "ProjectX")
    assert bob_team_id == team_id
    # Admission would have Bob adopt Alice's anchor; receiving a sender key
    # checks the sender against the view rooted there.
    provisioning._record_authority_anchor(
        bob_root, bob_hex, team_id,
        provisioning.get_authority_anchor(alice_root, alice_hex, team_id)["anchor_public_key"],
        adopted_via="invitation-acceptance", evidence_ref="test-fixture", enrollment_completed=True,
    )
    assert bob_self_teammate_id == bob_teammate_id

    bob_team_keys = provisioning._generate_initial_team_device_key(bob_root, bob_hex, team_id, key_pair)
    alice_private_key, alice_public_key = get_current_team_device_key(
        alice_root, alice_hex, "ProjectX"
    )
    bob_membership_cert = issue_membership_cert(
        subject_key=provisioning._participant_key_from_public(bob_team_keys["device_key"].public_key),
        issuer_key=provisioning._participant_key_from_public(alice_public_key),
        issuer_private_key=alice_private_key,
        team_id=team_id,
        issuer_teammate_id=alice_teammate_id,
    )
    for team_db in (alice_team_db, _team_db(bob_root, bob_hex, "ProjectX")):
        engine = create_engine(f"sqlite:///{team_db}")
        try:
            with engine.begin() as conn:
                berth_id = conn.execute(text("SELECT id FROM team_app_berth LIMIT 1")).fetchone()[0]
                existing_teammate = conn.execute(
                    text("SELECT 1 FROM teammate WHERE id = :id"),
                    {"id": bob_teammate_id},
                ).fetchone()
                if existing_teammate is None:
                    conn.execute(
                        text("INSERT INTO teammate (id, display_name) VALUES (:id, :display_name)"),
                        {"id": bob_teammate_id, "display_name": "Bob"},
                    )
                conn.execute(
                    text(
                        "INSERT OR IGNORE INTO team_device "
                        "(device_key_id, teammate_id, public_key, created_at) "
                        "VALUES (:device_key_id, :teammate_id, :public_key, :created_at)"
                    ),
                    {
                        "device_key_id": key_id_from_public(bob_team_keys["device_key"].public_key),
                        "teammate_id": bob_teammate_id,
                        "public_key": bob_team_keys["device_key"].public_key,
                        "created_at": provisioning._now_iso(),
                    },
                )
                _store_team_certificate(conn, bob_membership_cert, issuer_teammate_id=alice_teammate_id)
                role_exists = conn.execute(
                    text("SELECT 1 FROM berth_role WHERE teammate_id = :teammate_id AND berth_id = :berth_id"),
                    {"teammate_id": bob_teammate_id, "berth_id": berth_id},
                ).fetchone()
                if role_exists is None:
                    conn.execute(
                        text(
                            "INSERT INTO berth_role (id, teammate_id, berth_id, role) "
                            "VALUES (:id, :teammate_id, :berth_id, :role)"
                        ),
                        {
                            "id": provisioning.uuid7(),
                            "teammate_id": bob_teammate_id,
                            "berth_id": berth_id,
                            "role": "read-write",
                        },
                    )
        finally:
            engine.dispose()

    bob_sender_record, bob_distribution = provisioning.create_sender_key(
        team_id,
        key_id_from_public(bob_team_keys["device_key"].public_key),
    )
    install_peer_sender_key(
        alice_local_db,
        team_id,
        receiver_record_from_distribution(bob_distribution),
    )
    install_peer_sender_key(
        device_local_db_path(bob_root, bob_hex),
        team_id,
        receiver_record_from_distribution(
            provisioning.distribution_message_from_record(alice_sender)
        ),
    )
    _publish_local_device_prekey_bundle(
        bob_root,
        bob_hex,
        "ProjectX",
        commit_message=None,
    )
    bob_device_key_id = key_id_from_public(bob_team_keys["device_key"].public_key)
    _copy_device_prekey_bundle_row(
        _team_db(bob_root, bob_hex, "ProjectX"),
        alice_team_db,
        bob_device_key_id,
    )

    return {
        "alice_root": alice_root,
        "alice_hex": alice_hex,
        "alice_team_db": alice_team_db,
        "alice_teammate_id": alice_teammate_id,
        "alice_sender": alice_sender,
        "bob_root": bob_root,
        "bob_hex": bob_hex,
        "bob_teammate_id": bob_teammate_id,
        "bob_device_key_id": bob_device_key_id,
        "team_id": team_id,
    }


def test_create_team_publishes_local_device_prekey_bundle(playground_dir):
    root = pathlib.Path(playground_dir)
    alice_hex = create_new_participant(root, "Alice")
    result = create_team(root, alice_hex, "ProjectX")
    team_db = _team_db(root, alice_hex, "ProjectX")
    with sqlite3.connect(team_db) as conn:
        row = conn.execute(
            "SELECT device_key_id, prekey_bundle_json, published_at FROM device_prekey_bundle"
        ).fetchone()
    assert row is not None
    assert len(row[0]) == 16
    wrapper = json.loads(row[1])
    assert wrapper["payload"]["version"] == 2
    assert wrapper["payload"]["published_at"] == row[2]
    assert wrapper["payload"]["generation"] == 1
    assert wrapper["payload"]["team_id"] == result["team_id_hex"]
    assert wrapper["payload"]["device_key_id"] == row[0].hex()
    _, public_key = provisioning.get_current_team_device_key(root, alice_hex, "ProjectX")
    assert provisioning._verify_signature(
        public_key,
        provisioning._device_prekey_bundle_bytes(wrapper["payload"]),
        bytes.fromhex(wrapper["signature"]),
    )


def test_rotate_and_redistribute_round_trip_cross_teammate(playground_dir):
    state = _bootstrap_remote_teammate_installation(pathlib.Path(playground_dir))
    alice_sender_before = load_team_sender_key(
        device_local_db_path(state["alice_root"], state["alice_hex"]),
        state["team_id"],
    )
    assert alice_sender_before is not None
    alice_sender_before, old_message = group_encrypt(
        state["team_id"], alice_sender_before, b"before rotation", CONTEXT
    )

    rotated = provisioning.rotate_team_sender_key(
        state["alice_root"], state["alice_hex"], "ProjectX"
    )
    redistribution = provisioning.redistribute_sender_key(
        state["alice_root"],
        state["alice_hex"],
        "ProjectX",
        target_device_key_ids=[state["bob_device_key_id"]],
    )
    assert redistribution["skipped_device_key_ids_hex"] == []
    assert len(redistribution["artifacts"]) == 1

    provisioning.receive_sender_key_distribution(
        state["bob_root"],
        state["bob_hex"],
        "ProjectX",
        redistribution["artifacts"][0]["distribution_payload"],
        expected_teammate_id=state["alice_teammate_id"],
    )

    bob_peer_for_alice = load_peer_sender_key(
        device_local_db_path(state["bob_root"], state["bob_hex"]),
        state["team_id"],
        bytes.fromhex(rotated["sender_device_key_id_hex"]),
        bytes.fromhex(rotated["sender_distribution"]["sender_chain_id"]),
    )
    assert bob_peer_for_alice is not None

    alice_sender_after = load_team_sender_key(
        device_local_db_path(state["alice_root"], state["alice_hex"]),
        state["team_id"],
    )
    assert alice_sender_after is not None
    alice_sender_after, new_message = group_encrypt(
        state["team_id"], alice_sender_after, b"after rotation", CONTEXT
    )
    bob_peer_for_alice, plaintext = group_decrypt(new_message, bob_peer_for_alice, CONTEXT)
    assert plaintext == b"after rotation"

    with pytest.raises(InvalidSignature):
        group_decrypt(old_message, bob_peer_for_alice, CONTEXT)


def test_remove_teammate_rejects_self_removal(playground_dir):
    root = pathlib.Path(playground_dir)
    alice_hex = create_new_participant(root, "Alice")
    result = create_team(root, alice_hex, "ProjectX")
    alice_teammate_id = result["teammate_id_hex"]

    manager = TeamManager(root, alice_hex)
    with pytest.raises(ValueError, match="cannot remove self"):
        manager.remove_teammate("ProjectX", alice_teammate_id)


def test_remove_teammate_requires_core_write_permission(playground_dir):
    state = _bootstrap_remote_teammate_installation(pathlib.Path(playground_dir))
    with sqlite3.connect(state["alice_team_db"]) as conn:
        core = conn.execute("SELECT id FROM team_app_berth LIMIT 1").fetchone()[0]
    _, alice_id = _team_row(state["alice_root"], state["alice_hex"], "ProjectX")
    provisioning.set_teammate_integration_mode(
        state["alice_root"], state["alice_hex"], "ProjectX", alice_id, core, "proposal-only",
    )

    manager = TeamManager(state["alice_root"], state["alice_hex"])
    with pytest.raises(ValueError, match="Core berth"):
        manager.remove_teammate("ProjectX", state["bob_teammate_id"].hex())


def test_remove_teammate_purges_local_receiver_state_but_preserves_evidence(playground_dir):
    state = _bootstrap_remote_teammate_installation(pathlib.Path(playground_dir))
    manager = TeamManager(state["alice_root"], state["alice_hex"])
    result = manager.remove_teammate("ProjectX", state["bob_teammate_id"].hex())

    assert result["removed_teammate_id_hex"] == state["bob_teammate_id"].hex()
    assert state["bob_device_key_id"].hex() in result["removed_device_key_ids_hex"]
    assert result["redistribution_artifacts"] == []

    with sqlite3.connect(state["alice_team_db"]) as conn:
        teammate_row = conn.execute(
            "SELECT 1 FROM teammate WHERE id = ?",
            (state["bob_teammate_id"],),
        ).fetchone()
        assert teammate_row is not None
        team_device_row = conn.execute(
            "SELECT 1 FROM team_device WHERE teammate_id = ?",
            (state["bob_teammate_id"],),
        ).fetchone()
        assert team_device_row is not None
        prekey_row = conn.execute(
            "SELECT 1 FROM device_prekey_bundle WHERE device_key_id = ?",
            (state["bob_device_key_id"],),
        ).fetchone()
        assert prekey_row is not None
        cert_rows = conn.execute("SELECT claims FROM key_certificate").fetchall()
    assert any(json.loads(row[0]).get("teammate_id") == state["bob_teammate_id"].hex() for row in cert_rows)

    assert all(
        record.sender_device_key_id != state["bob_device_key_id"]
        for record in load_all_peer_sender_keys(
            device_local_db_path(state["alice_root"], state["alice_hex"]), state["team_id"]
        )
    )


def test_a_removal_replaces_the_sender_key_only_once(playground_dir):
    """The next reconciliation keeps the key that remove_teammate made.

    A second replacement would leave everything published in between under a key
    that no one is ever sent.
    """
    state = _bootstrap_remote_teammate_installation(pathlib.Path(playground_dir))
    args = (state["alice_root"], state["alice_hex"], "ProjectX")
    provisioning.reconcile_runtime_state(*args)

    provisioning.remove_teammate(*args, state["bob_teammate_id"])
    replaced = load_team_sender_key(device_local_db_path(*args[:2]), state["team_id"]).chain_id
    assert replaced != state["alice_sender"].chain_id

    result = provisioning.reconcile_runtime_state(*args)
    assert result["rotated"] is False
    assert result["sender_chain_id_hex"] == replaced.hex()


def test_redistribute_sender_key_includes_same_teammate_linked_devices(playground_dir):
    root = pathlib.Path(playground_dir)
    alice_hex = create_new_participant(root, "Alice")
    create_team(root, alice_hex, "ProjectX")
    linked_device_key_id = _add_same_teammate_linked_device_bundle(root, alice_hex, "ProjectX")

    redistribution = provisioning.redistribute_sender_key(root, alice_hex, "ProjectX")

    artifact_targets = {
        artifact["target_device_key_id_hex"] for artifact in redistribution["artifacts"]
    }
    assert linked_device_key_id.hex() in artifact_targets


def test_redistribute_sender_key_skips_trusted_devices_without_prekey_bundle(playground_dir):
    root = pathlib.Path(playground_dir)
    alice_hex = create_new_participant(root, "Alice")
    create_team(root, alice_hex, "ProjectX")
    linked_device_key, _linked_device_private_key = generate_key_pair(ProtectionLevel.DAILY)
    provisioning.issue_device_link_for_teammate(
        root,
        alice_hex,
        "ProjectX",
        linked_device_key.public_key,
    )

    redistribution = provisioning.redistribute_sender_key(root, alice_hex, "ProjectX")

    assert key_id_from_public(linked_device_key.public_key).hex() in redistribution["skipped_device_key_ids_hex"]


def test_reconcile_runtime_state_does_not_repeat_delivered_current_sender_key(playground_dir):
    root = pathlib.Path(playground_dir)
    alice_hex = create_new_participant(root, "Alice")
    create_team(root, alice_hex, "ProjectX")
    linked_device_key_id = _add_same_teammate_linked_device_bundle(root, alice_hex, "ProjectX")

    first = provisioning.reconcile_runtime_state(root, alice_hex, "ProjectX")

    assert first["rotated"] is False
    assert linked_device_key_id.hex() in {
        artifact["target_device_key_id_hex"] for artifact in first["redistribution_artifacts"]
    }
    for artifact in first["redistribution_artifacts"]:
        provisioning.mark_redistribution_delivery(
            root,
            alice_hex,
            team_id=bytes.fromhex(first["team_id_hex"]),
            sender_device_key_id=bytes.fromhex(artifact["sender_device_key_id_hex"]),
            sender_chain_id=bytes.fromhex(artifact["sender_chain_id_hex"]),
            target_device_key_id=bytes.fromhex(artifact["target_device_key_id_hex"]),
            target_signed_prekey_id=bytes.fromhex(artifact["target_signed_prekey_id_hex"]),
        )

    second = provisioning.reconcile_runtime_state(root, alice_hex, "ProjectX")

    assert second["redistribution_artifacts"] == []
    assert second["skipped_device_key_ids_hex"] == []


def test_reconcile_runtime_state_sends_again_after_the_target_rotates_its_signed_prekey(playground_dir):
    """The target may prune the signed prekey an earlier delivery used, so that delivery no longer counts."""
    root = pathlib.Path(playground_dir)
    alice_hex = create_new_participant(root, "Alice")
    create_team(root, alice_hex, "ProjectX")
    linked_device_key, linked_device_private_key = generate_key_pair(ProtectionLevel.DAILY)
    linked_device_key_id = _publish_device_prekey_bundle_for_public_key(
        root, alice_hex, "ProjectX", linked_device_key.public_key, linked_device_private_key,
        issue_link_cert=True,
    )

    first = provisioning.reconcile_runtime_state(root, alice_hex, "ProjectX")
    [artifact] = [a for a in first["redistribution_artifacts"]
                  if a["target_device_key_id_hex"] == linked_device_key_id.hex()]
    provisioning.mark_redistribution_delivery(
        root, alice_hex,
        team_id=bytes.fromhex(first["team_id_hex"]),
        sender_device_key_id=bytes.fromhex(artifact["sender_device_key_id_hex"]),
        sender_chain_id=bytes.fromhex(artifact["sender_chain_id_hex"]),
        target_device_key_id=linked_device_key_id,
        target_signed_prekey_id=bytes.fromhex(artifact["target_signed_prekey_id_hex"]),
    )
    assert provisioning.reconcile_runtime_state(root, alice_hex, "ProjectX")["redistribution_artifacts"] == []

    # The linked device publishes a bundle with a new signed prekey; the same sender chain goes again.
    _publish_device_prekey_bundle_for_public_key(
        root, alice_hex, "ProjectX", linked_device_key.public_key, linked_device_private_key,
    )
    [again] = provisioning.reconcile_runtime_state(root, alice_hex, "ProjectX")["redistribution_artifacts"]
    assert again["target_device_key_id_hex"] == linked_device_key_id.hex()
    assert again["sender_chain_id_hex"] == artifact["sender_chain_id_hex"]
    assert again["target_signed_prekey_id_hex"] != artifact["target_signed_prekey_id_hex"]


@pytest.mark.parametrize("first_delivery", ["recorded", "not recorded", "overtaken"])
def test_a_resend_keeps_what_the_distribution_it_replaces_could_read(playground_dir, first_delivery):
    """Bob hasn't collected Alice's key when she publishes and he rotates his signed prekey.

    Her resend overwrites the first distribution, so it must still let him read
    what she published in between. That holds even if her Hub stopped after
    uploading the first one and before recording its delivery, and even if an
    overlapping reconciliation that read her later position recorded its start
    first.
    """
    state = _bootstrap_remote_teammate_installation(pathlib.Path(playground_dir))
    alice_root, alice_hex, bob_root, bob_hex = (
        state["alice_root"], state["alice_hex"], state["bob_root"], state["bob_hex"])
    team_id, bob_device_key_id = state["team_id"], state["bob_device_key_id"]
    # The setup gave Bob Alice's chain; here he has yet to collect it.
    with sqlite3.connect(device_local_db_path(bob_root, bob_hex)) as conn:
        conn.execute("DELETE FROM peer_sender_key WHERE sender_device_key_id = ?",
                     (state["alice_sender"].sender_device_key_id,))

    def deliver(record=True):
        """What Alice's Hub watcher does; returns the artifact for Bob."""
        result = provisioning.reconcile_runtime_state(alice_root, alice_hex, "ProjectX")
        [artifact] = [a for a in result["redistribution_artifacts"]
                      if a["target_device_key_id_hex"] == bob_device_key_id.hex()]
        if record:
            provisioning.mark_redistribution_delivery(
                alice_root, alice_hex, team_id=team_id,
                sender_device_key_id=bytes.fromhex(artifact["sender_device_key_id_hex"]),
                sender_chain_id=bytes.fromhex(artifact["sender_chain_id_hex"]),
                target_device_key_id=bob_device_key_id,
                target_signed_prekey_id=bytes.fromhex(artifact["target_signed_prekey_id_hex"]),
            )
        return artifact

    alice_db = device_local_db_path(alice_root, alice_hex)
    sender = load_team_sender_key(alice_db, team_id)
    if first_delivery == "overtaken":
        provisioning._distribution_start(
            alice_root, alice_hex, team_id=team_id,
            sender_device_key_id=sender.sender_device_key_id, sender_chain_id=sender.chain_id,
            target_device_key_id=bob_device_key_id, current_iteration=sender.iteration + 1)
    first = deliver(record=first_delivery != "not recorded")

    # Alice publishes; as in the Hub's prepare_encrypted_upload, she keeps the message key.
    next_sender, message = group_encrypt(team_id, sender, b"published in between", CONTEXT)
    kept = {**next_sender.skipped_message_keys, message.iteration: _derive_message_key(sender.chain_key)}
    save_team_sender_key(alice_db, team_id, replace(next_sender, skipped_message_keys=kept))

    # Bob rotates his signed prekey, and Alice's Core learns of it.
    _publish_local_device_prekey_bundle(bob_root, bob_hex, "ProjectX", refresh=True)
    _copy_device_prekey_bundle_row(
        _team_db(bob_root, bob_hex, "ProjectX"), state["alice_team_db"], bob_device_key_id)
    resent = deliver()
    assert resent["artifact_path"] == first["artifact_path"]

    provisioning.receive_sender_key_distribution(
        bob_root, bob_hex, "ProjectX", resent["distribution_payload"],
        expected_teammate_id=state["alice_teammate_id"],
    )
    record = load_peer_sender_key(
        device_local_db_path(bob_root, bob_hex), team_id,
        message.sender_device_key_id, message.sender_chain_id)
    _record, plaintext = group_decrypt(message, record, CONTEXT)
    assert plaintext == b"published in between"


def test_reconcile_runtime_state_retries_after_bundle_publication(playground_dir):
    root = pathlib.Path(playground_dir)
    alice_hex = create_new_participant(root, "Alice")
    create_team(root, alice_hex, "ProjectX")
    linked_device_key, _linked_device_private_key = generate_key_pair(ProtectionLevel.DAILY)
    provisioning.issue_device_link_for_teammate(
        root,
        alice_hex,
        "ProjectX",
        linked_device_key.public_key,
    )
    linked_device_key_id = key_id_from_public(linked_device_key.public_key)

    first = provisioning.reconcile_runtime_state(root, alice_hex, "ProjectX")
    assert linked_device_key_id.hex() in first["skipped_device_key_ids_hex"]
    assert first["redistribution_artifacts"] == []

    _publish_device_prekey_bundle_for_public_key(
        root,
        alice_hex,
        "ProjectX",
        linked_device_key.public_key,
        _linked_device_private_key,
    )

    second = provisioning.reconcile_runtime_state(root, alice_hex, "ProjectX")
    assert linked_device_key_id.hex() in {
        artifact["target_device_key_id_hex"] for artifact in second["redistribution_artifacts"]
    }


def test_reconcile_runtime_state_rotates_after_adopted_teammate_removal(playground_dir):
    state = _bootstrap_remote_teammate_installation(pathlib.Path(playground_dir))
    alice_sender_before = load_team_sender_key(
        device_local_db_path(state["alice_root"], state["alice_hex"]),
        state["team_id"],
    )
    assert alice_sender_before is not None
    removed_teammate_id = provisioning.uuid7()
    provisioning._store_runtime_reconciliation_state(
        state["alice_root"],
        state["alice_hex"],
        team_id=state["team_id"],
        trusted_teammate_ids_hex=[
            state["alice_teammate_id"].hex(),
            state["bob_teammate_id"].hex(),
            removed_teammate_id.hex(),
        ],
        trusted_device_key_ids_hex=[
            alice_sender_before.sender_device_key_id.hex(),
            state["bob_device_key_id"].hex(),
        ],
        last_sender_device_key_id=alice_sender_before.sender_device_key_id,
        last_sender_chain_id=alice_sender_before.chain_id,
    )

    reconciliation = provisioning.reconcile_runtime_state(
        state["alice_root"],
        state["alice_hex"],
        "ProjectX",
    )

    assert reconciliation["rotated"] is True
    assert removed_teammate_id.hex() in reconciliation["removed_teammate_ids_hex"]
    assert reconciliation["sender_chain_id_hex"] != alice_sender_before.chain_id.hex()


def test_parallel_device_prekey_bundle_rows_merge(playground_dir):
    workspace = pathlib.Path(playground_dir)
    root = workspace / "alice"
    root.mkdir()
    alice_hex = create_new_participant(root, "Alice")
    create_team(root, alice_hex, "ProjectX")
    repo_a = _team_sync_dir(root, alice_hex, "ProjectX")
    repo_b = workspace / "repo-b"
    shutil.copytree(repo_a, repo_b)

    team_db_a = repo_a / "core.db"
    team_db_b = repo_b / "core.db"
    with sqlite3.connect(team_db_a) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO device_prekey_bundle
            (device_key_id, prekey_bundle_json, published_at)
            VALUES (?, ?, ?)
            """,
            (b"a" * 16, '{"row":"a"}', "2026-04-13T00:00:00+00:00"),
        )
        conn.commit()
    with sqlite3.connect(team_db_b) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO device_prekey_bundle
            (device_key_id, prekey_bundle_json, published_at)
            VALUES (?, ?, ?)
            """,
            (b"b" * 16, '{"row":"b"}', "2026-04-13T00:00:01+00:00"),
        )
        conn.commit()

    gitCmd(["-C", str(repo_a), "add", "core.db"])
    gitCmd(["-C", str(repo_a), "commit", "-m", "Publish row A"])
    gitCmd(["-C", str(repo_b), "add", "core.db"])
    gitCmd(["-C", str(repo_b), "commit", "-m", "Publish row B"])
    gitCmd(["-C", str(repo_a), "remote", "add", "other", str(repo_b)])
    gitCmd(["-C", str(repo_a), "fetch", "other"])
    gitCmd(["-C", str(repo_a), "merge", "--no-edit", "other/main"])

    with sqlite3.connect(team_db_a) as conn:
        rows = conn.execute(
            "SELECT device_key_id FROM device_prekey_bundle ORDER BY device_key_id"
        ).fetchall()
    device_key_ids = {row[0] for row in rows}
    assert b"a" * 16 in device_key_ids
    assert b"b" * 16 in device_key_ids


def test_remove_teammate_records_removal_event(playground_dir):
    from small_sea_manager.constitution_store import current_heads, list_events
    from wrasse_trust.events import verify_event

    state = _bootstrap_remote_teammate_installation(pathlib.Path(playground_dir))
    engine = create_engine(f"sqlite:///{state['alice_team_db']}")
    with engine.connect() as conn:
        heads = tuple(current_heads(conn))
    root, participant = state["alice_root"], state["alice_hex"]
    team_id, author = _team_row(root, participant, "ProjectX")
    _, public = get_current_team_device_key(root, participant, "ProjectX")
    TeamManager(root, participant).remove_teammate("ProjectX", state["bob_teammate_id"].hex())
    with engine.connect() as conn:
        removals = [e for e in list_events(conn) if e.event_type == "teammate_removed"]
    engine.dispose()
    assert len(removals) == 1
    event = removals[0]
    verify_event(event)
    assert event.signer_public_key == public
    assert event.parents == heads
    assert event.payload == dict(
        version=1, team_id=team_id.hex(), author_teammate_id=author.hex(),
        teammate_id=state["bob_teammate_id"].hex(),
    )


def test_removal_arrival_order_independent(playground_dir):
    from itertools import permutations
    from small_sea_manager.constitution_projection import encode_certificate, store_and_project
    from small_sea_manager.constitution_store import current_heads
    from wrasse_trust.events import make_event

    state = _bootstrap_remote_teammate_installation(pathlib.Path(playground_dir))
    root, participant = state["alice_root"], state["alice_hex"]
    private, public = get_current_team_device_key(root, participant, "ProjectX")
    team_id, author = _team_row(root, participant, "ProjectX")
    target = state["bob_teammate_id"]
    engine = create_engine(f"sqlite:///{state['alice_team_db']}")
    with engine.connect() as conn:
        parents = tuple(current_heads(conn))
    engine.dispose()
    parent = make_event("teammate_removed", dict(
        version=1, team_id=team_id.hex(), author_teammate_id=author.hex(),
        teammate_id=target.hex(),
    ), parents, private)
    late_key, _ = generate_key_pair(ProtectionLevel.DAILY)
    bob_private, bob_public = get_current_team_device_key(state["bob_root"], state["bob_hex"], "ProjectX")
    late_cert = provisioning.issue_device_link_cert(
        subject_key=late_key, issuer_key=provisioning._participant_key_from_public(bob_public),
        issuer_private_key=bob_private, team_id=team_id, teammate_id=target,
    )
    child = make_event("key_certificate", encode_certificate(late_cert, target), (parent.event_id,), bob_private)
    # A concurrent second removal remains separate evidence.
    sibling = make_event("teammate_removed", dict(parent.payload), (), private)
    expected = None
    saw_pending = False
    for index, order in enumerate(permutations((parent, child, sibling))):
        db = pathlib.Path(playground_dir) / f"replay-{index}.db"
        shutil.copy2(state["alice_team_db"], db)
        engine = create_engine(f"sqlite:///{db}")
        with engine.begin() as conn:
            for event in order:
                status, _ = store_and_project(conn, event)
                saw_pending |= status == "pending"
                assert store_and_project(conn, event) == ("already_present", [])
            assert conn.execute(text("SELECT count(*) FROM constitution_event_pending")).scalar_one() == 0
            view = provisioning._load_transitional_view(conn, team_id, public)
            assert target not in view.trusted_keys
            assert set(view.effective_removals) == {parent.event_id, sibling.event_id}
            if expected is None:
                expected = view
            assert view == expected
        engine.dispose()
    assert saw_pending


@pytest.mark.parametrize("outcome,status", [("effective_removals", "removed"), ("disputed_removals", "disputed"), ("anchor_removals_pending", "active")])
def test_membership_status_uses_only_removal_outcomes(playground_dir, monkeypatch, outcome, status):
    from dataclasses import replace
    from small_sea_manager import berth_authority
    from small_sea_manager.constitution_projection import record_teammate_removal
    from small_sea_manager.constitution_store import list_events

    state = _bootstrap_remote_teammate_installation(pathlib.Path(playground_dir))
    args = (state["alice_root"], state["alice_hex"], "ProjectX")
    private, _ = get_current_team_device_key(*args)
    engine = create_engine(f"sqlite:///{state['alice_team_db']}")
    with engine.begin() as conn:
        record_teammate_removal(conn, state["team_id"], state["alice_teammate_id"], state["bob_teammate_id"], private)
        event = next(e for e in list_events(conn) if e.event_type == "teammate_removed")
    engine.dispose()
    view = provisioning.load_transitional_authority_view(*args)
    # Inject outcomes at the view boundary: mode ambiguity must never set status.
    view = replace(view, effective_removals=(), disputed_removals=(), anchor_removals_pending=(),
                   standing={key: berth_authority.Standing.AMBIGUOUS for key in view.standing})
    view = replace(view, **{outcome: (event.event_id,)})
    monkeypatch.setattr(provisioning, "_load_transitional_view", lambda *args: view)
    members = {m["id"]: m["status"] for m in provisioning.list_teammates(*args, include_removed=True)}
    assert members == {state["alice_teammate_id"].hex(): "active", state["bob_teammate_id"].hex(): status}
    # Recipients come from the view's trusted keys, which already leave out
    # effective removals, rather than from these injected outcomes.
    assert provisioning.get_current_recipient_device_keys_by_teammate(*args) == dict(view.trusted_keys)


@pytest.mark.parametrize("anchor", [None, {"view_policy": "unsupported"}])
def test_without_a_supported_anchor_membership_keeps_history_and_no_one_gets_a_sender_key(playground_dir, monkeypatch, anchor):
    state = _bootstrap_remote_teammate_installation(pathlib.Path(playground_dir))
    args = (state["alice_root"], state["alice_hex"], "ProjectX")
    provisioning.remove_teammate(*args, state["bob_teammate_id"])
    monkeypatch.setattr(provisioning, "get_authority_anchor", lambda *args: anchor)
    # Certificate history alone would trust any self-issued genesis, so
    # without an anchor the device pauses distribution rather than guess.
    assert provisioning.get_current_recipient_device_keys_by_teammate(*args) == {}
    assert {m["status"] for m in provisioning.list_teammates(*args)} == {"active"}
    assert state["bob_teammate_id"].hex() in {m["id"] for m in provisioning.list_teammates(*args)}


def test_reconciliation_excludes_retained_removed_teammate(playground_dir):
    from small_sea_manager.constitution_projection import record_teammate_removal

    state = _bootstrap_remote_teammate_installation(pathlib.Path(playground_dir))
    args = (state["alice_root"], state["alice_hex"], "ProjectX")
    provisioning.reconcile_runtime_state(*args)
    private, _ = get_current_team_device_key(*args)
    engine = create_engine(f"sqlite:///{state['alice_team_db']}")
    with engine.begin() as conn:
        record_teammate_removal(conn, state["team_id"], state["alice_teammate_id"], state["bob_teammate_id"], private)
    engine.dispose()
    result = provisioning.reconcile_runtime_state(*args)
    assert result["rotated"]
    assert result["removed_teammate_ids_hex"] == [state["bob_teammate_id"].hex()]
    assert result["redistribution_artifacts"] == []
    assert result["skipped_device_key_ids_hex"] == []


def _alice_bundle(root):
    """Alice's team, her device ID and public key, and her stored bundle."""
    alice_hex = create_new_participant(root, "Alice")
    result = create_team(root, alice_hex, "ProjectX")
    private_key, public_key = get_current_team_device_key(root, alice_hex, "ProjectX")
    with sqlite3.connect(_team_db(root, alice_hex, "ProjectX")) as conn:
        device_key_id, bundle_json = conn.execute(
            "SELECT device_key_id, prekey_bundle_json FROM device_prekey_bundle"
        ).fetchone()
    return alice_hex, bytes.fromhex(result["team_id_hex"]), device_key_id, public_key, private_key, bundle_json


def _resigned(bundle_json, private_key, **fields):
    wrapper = json.loads(bundle_json)
    wrapper["payload"].update(fields)
    wrapper["signature"] = provisioning._sign_bytes(
        private_key, provisioning._device_prekey_bundle_bytes(wrapper["payload"])
    ).hex()
    return json.dumps(wrapper, sort_keys=True)


def _merge(root, alice_hex, team_id, device_key_id, public_key, bundle_json):
    engine = create_engine(f"sqlite:///{_team_db(root, alice_hex, 'ProjectX')}")
    try:
        with engine.begin() as conn:
            stored = provisioning._merge_device_prekey_bundle(
                conn, device_key_id, bundle_json, team_id=team_id, trusted_public_key=public_key,
            )
            current = conn.execute(
                text("SELECT prekey_bundle_json FROM device_prekey_bundle WHERE device_key_id = :d"),
                {"d": device_key_id},
            ).fetchone()[0]
    finally:
        engine.dispose()
    return stored, current


def test_republishing_a_prekey_bundle_advances_its_generation(playground_dir):
    root = pathlib.Path(playground_dir)
    alice_hex, _team_id, _device, _public_key, _private_key, local = _alice_bundle(root)
    provisioning._publish_local_device_prekey_bundle(root, alice_hex, "ProjectX", refresh=True)
    with sqlite3.connect(_team_db(root, alice_hex, "ProjectX")) as conn:
        (republished,) = conn.execute("SELECT prekey_bundle_json FROM device_prekey_bundle").fetchone()

    assert json.loads(local)["payload"]["generation"] == 1
    assert json.loads(republished)["payload"]["generation"] == 2


def test_integration_takes_only_a_later_generation_whatever_its_clock_says(playground_dir):
    root = pathlib.Path(playground_dir)
    alice_hex, team_id, device, public_key, private_key, local = _alice_bundle(root)
    same_but_later_clock = _resigned(local, private_key, published_at="2999-01-01T00:00:00+00:00")
    next_but_earlier_clock = _resigned(
        local, private_key, generation=2, published_at="2000-01-01T00:00:00+00:00"
    )

    assert _merge(root, alice_hex, team_id, device, public_key, same_but_later_clock) == (False, local)
    assert _merge(root, alice_hex, team_id, device, public_key, next_but_earlier_clock) == (
        True, next_but_earlier_clock
    )
    assert _merge(root, alice_hex, team_id, device, public_key, local) == (False, next_but_earlier_clock)


def test_integration_keeps_a_usable_bundle_over_one_that_does_not_verify(playground_dir):
    root = pathlib.Path(playground_dir)
    alice_hex, team_id, device, public_key, private_key, local = _alice_bundle(root)
    forged = json.loads(_resigned(local, private_key, generation=2))
    forged["payload"]["generation"] = 3  # no longer what was signed
    forged = json.dumps(forged, sort_keys=True)
    wrong_signer = _resigned(local, generate_key_pair(ProtectionLevel.DAILY)[1], generation=2)

    assert _merge(root, alice_hex, team_id, device, public_key, forged) == (False, local)
    assert _merge(root, alice_hex, team_id, device, public_key, wrong_signer) == (False, local)


def test_integration_replaces_a_local_bundle_that_does_not_verify(playground_dir):
    root = pathlib.Path(playground_dir)
    alice_hex, team_id, device, public_key, _private_key, local = _alice_bundle(root)
    broken = json.loads(local)
    broken["signature"] = "00" * 64
    with sqlite3.connect(_team_db(root, alice_hex, "ProjectX")) as conn:
        conn.execute(
            "UPDATE device_prekey_bundle SET prekey_bundle_json = ? WHERE device_key_id = ?",
            (json.dumps(broken, sort_keys=True), device),
        )

    assert _merge(root, alice_hex, team_id, device, public_key, local) == (True, local)
