"""Research code: an invitee joins from one snapshot of Core that the inviter chose.

Not the Manager's invitation path. It tests the reviewer's proposal for the
problem in README.md: once a sibling has published to the inviter's Core
berth, the invitee can't decrypt that sibling's link while walking the chain.

Instead of pointing the invitee at the chain, the inviting device:

1. bundles its committed Core history up to one head,
2. uploads the bundle through its own Hub into its Core berth, where the Hub
   encrypts it with this device's sender key, as it does every publication,
3. adds the bundle's ID, its head, and the SHA-256 of its plaintext to the
   invitation token (bootstrap-trust.md B1 and B2).

The invitee downloads that one object with the sender key the token already
carries, checks the digest, and clones from it. Nothing in the chain is read,
so no other device's sender key is needed.

A second snapshot lets a teammate resume reading a member's chain when a link
in it is one the teammate can't decrypt. Any device of the member that has
given the teammate its sender key bundles the commits from the teammate's
invitation anchor to the berth's head, and leaves a pointer to that bundle for
the teammate's device. The teammate fetches it with the teammate-chain
verifier, so every commit must be signed by a team device; holding the berth's
head, an ordinary fetch then stops before the unreadable link.
"""

import base64
import hashlib
import json
import pathlib
import tempfile

from cod_sync.format import Link, Predecessor, encode_link, new_uid
from cod_sync.repo import Repo
from cod_sync.store import ExplicitProxyStore, PeerSmallSeaStore, SmallSeaStore
from small_sea_manager import provisioning
from small_sea_manager.git_verification import core_history_verifier
from small_sea_manager.manager import (
    NOTE_TO_SELF_SESSION_MODE,
    _AsyncCodSync,
    _AsyncRepo,
    core_peer_latest_ref,
)


class SnapshotRefused(Exception):
    pass


async def publish_snapshot(manager, team_name, token_b64) -> str:
    """Upload this device's committed Core head as one bundle; return the token naming it."""
    repo_dir = manager._team_repo_dir(team_name)
    repo = Repo(repo_dir / ".git", repo_dir)
    head = repo.head()
    bundle_id = new_uid()
    with tempfile.TemporaryDirectory(prefix="invite-snapshot-") as work:
        path = pathlib.Path(work) / "core.bundle"
        repo.create_bundle_from_head(path, head)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        async with manager._hub_http() as http:
            session = await manager._hub_session(http, team_name)
            await SmallSeaStore(session.token, http).put_bundle(bundle_id, path)
    token = json.loads(base64.b64decode(token_b64))
    token["bootstrap_snapshot"] = {"bundle_id": bundle_id, "head": head, "sha256": digest}
    return base64.b64encode(json.dumps(token).encode()).decode()


class _SnapshotStore:
    """A one-link chain whose only bundle is the snapshot the token names.

    The link is made up here from the token; nothing like it is published.
    provisioning.accept_invitation fetches from it as it would from the
    inviter's chain, so the rest of acceptance runs unchanged.
    """

    def __init__(self, proxy, snapshot):
        self._proxy = proxy
        self._snapshot = snapshot
        self._link = Link(link_id=new_uid(), head=snapshot["head"], bundle_id=snapshot["bundle_id"])

    async def get_latest_link(self):
        return encode_link(self._link), None

    async def get_link(self, link_uid):
        raise SnapshotRefused("a snapshot has no predecessor")

    async def download_bundle(self, bundle_uid, local_path):
        await self._proxy.download_bundle(bundle_uid, local_path)
        digest = hashlib.sha256(pathlib.Path(local_path).read_bytes()).hexdigest()
        if digest != self._snapshot["sha256"]:
            raise SnapshotRefused("the snapshot does not match the digest the invitation names")


async def accept_from_snapshot(manager, token_b64):
    """Manager.accept_invitation, except that the clone comes from the token's snapshot."""
    token = json.loads(base64.b64decode(token_b64))
    snapshot = token["bootstrap_snapshot"]
    cloud = token["inviter_cloud"]
    sender_key = provisioning.deserialize_sender_key_record(token["inviter_sender_key"])

    def decrypt(payload):
        nonlocal sender_key
        sender_key, plaintext = provisioning.decrypt_invitation_bootstrap_payload(sender_key, payload)
        return plaintext

    async with manager._hub_http() as http:
        nts_session = await manager._hub_session(http, "NoteToSelf", mode=NOTE_TO_SELF_SESSION_MODE)
        proxy = ExplicitProxyStore(
            nts_session.token, cloud["protocol"], cloud["url"], token["inviter_bucket"], http,
            download_transform=decrypt, read_url=cloud["read_url"],
        )
        await provisioning.accept_invitation(
            manager.root_dir, manager.participant_hex, token_b64,
            inviter_store=_SnapshotStore(proxy, snapshot),
        )
    return await manager.prepare_team_route(token["team_name"])


def _resume_pointer_path(device_key_id_hex):
    return f"resume-{device_key_id_hex}.json"


def _invitation_anchor(root_dir, participant_hex, team_name, teammate_id):
    """The Core commit the teammate's admission proposal names; their first snapshot contains it."""
    engine = provisioning._sqlite_engine(provisioning._team_db_path(root_dir, participant_hex, team_name))
    try:
        with engine.connect() as conn:
            [anchor] = conn.exec_driver_sql(
                "SELECT anchor_commit FROM admission_proposal WHERE invitee_teammate_id = ?",
                (teammate_id,)).fetchone()
    finally:
        engine.dispose()
    return anchor


async def publish_resume_snapshot(manager, team_name, head, teammate_id, device_key_id):
    """Bundle anchor..head for one teammate device and leave it a pointer. Returns the base used."""
    repo_dir = manager._team_repo_dir(team_name)
    repo = Repo(repo_dir / ".git", repo_dir)
    base = _invitation_anchor(manager.root_dir, manager.participant_hex, team_name, teammate_id)
    bundle_id = new_uid()
    with tempfile.TemporaryDirectory(prefix="resume-snapshot-") as work:
        path = pathlib.Path(work) / "core.bundle"
        repo.create_bundle_from_head(path, head, predecessor_head=base)
        async with manager._hub_http() as http:
            session = await manager._hub_session(http, team_name)
            store = SmallSeaStore(session.token, http)
            await store.put_bundle(bundle_id, path)
            pointer = json.dumps({"bundle_id": bundle_id, "base": base, "head": head}).encode()
            await store._upload(_resume_pointer_path(device_key_id.hex()), pointer, None)
    return base


class _ResumeStore:
    """A one-link chain whose bundle builds on a commit the reader already holds.

    Made up from the pointer, as _SnapshotStore is from the token. Because the
    reader holds the predecessor's head, the fetch never reads a predecessor link.
    """

    def __init__(self, peer, pointer):
        self._peer = peer
        self._link = Link(
            link_id=new_uid(), head=pointer["head"], bundle_id=pointer["bundle_id"],
            previous=Predecessor(link_id=new_uid(), head=pointer["base"]),
        )

    async def get_latest_link(self):
        return encode_link(self._link), None

    async def get_link(self, link_uid):
        raise SnapshotRefused("a resume snapshot's base must already be held")

    async def download_bundle(self, bundle_uid, local_path):
        await self._peer.download_bundle(bundle_uid, local_path)


async def resume_from_snapshot(manager, team_name, teammate_id_hex, own_device_key_id):
    """Fetch the resume snapshot a teammate's device left for this device; pin it as that teammate's head."""
    repo_dir = manager._team_repo_dir(team_name)
    verifier = core_history_verifier(manager.root_dir, manager.participant_hex, team_name)
    async with manager._hub_http() as http:
        session = await manager._hub_session(http, team_name)
        peer = PeerSmallSeaStore(session.token, teammate_id_hex, http)
        pointer_bytes, _etag = await peer._download(_resume_pointer_path(own_device_key_id.hex()))
        result = await _AsyncCodSync(
            _AsyncRepo(repo_dir / ".git", repo_dir), _ResumeStore(peer, json.loads(pointer_bytes)),
            verifier=verifier,
        ).fetch(pin_to_ref=core_peer_latest_ref(teammate_id_hex))
    return result.pinned_head
