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
"""

import base64
import hashlib
import json
import pathlib
import tempfile

from cod_sync.format import Link, encode_link, new_uid
from cod_sync.repo import Repo
from cod_sync.store import ExplicitProxyStore, SmallSeaStore
from small_sea_manager import provisioning
from small_sea_manager.manager import NOTE_TO_SELF_SESSION_MODE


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
