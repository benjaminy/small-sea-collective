"""The copy of Core that an invitation gives to a newcomer.

The newcomer has none of the team's keys yet, so the inviter locks one copy of
Core with a key that is used for nothing else, and the invitation carries that
key. Someone who sees the invitation can open this copy. They can't open
anything else the inviter ever uploads.
"""

import hashlib
import os
import pathlib
import tempfile

from cod_sync.format import Link, encode_link, new_uid
from cod_sync.repo import Repo
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cuttlefish.envelope import INVITATION_SNAPSHOT_FORMAT, pack, unpack


class SnapshotRefused(ValueError):
    """The stored object is not the copy of Core that the invitation names."""


def seal(repo: Repo, head: str, proposal_id: bytes) -> tuple[dict, bytes]:
    """Lock the history up to head. Return what the invitation must carry, and the object to upload."""
    with tempfile.TemporaryDirectory(prefix="invitation-snapshot-") as work:
        path = pathlib.Path(work) / "core.bundle"
        repo.create_bundle_from_head(path, head)
        bundle = path.read_bytes()
    key, nonce = os.urandom(32), os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, bundle, _bound_to(proposal_id))
    sealed = pack(INVITATION_SNAPSHOT_FORMAT, {"nonce": nonce.hex()}, ciphertext)
    # Anyone who has the invitation has the key, and could lock other contents
    # with it. The digest is what ties the invitation to these.
    return {"key": key.hex(), "head": head, "sha256": hashlib.sha256(bundle).hexdigest()}, sealed


def open_sealed(snapshot: dict, sealed: bytes, proposal_id: bytes) -> bytes:
    """Unlock the bundle, or raise SnapshotRefused."""
    try:
        header, ciphertext = unpack(INVITATION_SNAPSHOT_FORMAT, sealed)
        bundle = AESGCM(bytes.fromhex(snapshot["key"])).decrypt(
            bytes.fromhex(header["nonce"]), ciphertext, _bound_to(proposal_id))
    except (InvalidTag, ValueError, KeyError, TypeError) as exc:
        raise SnapshotRefused("The stored copy of the team can't be opened with this invitation") from exc
    if hashlib.sha256(bundle).hexdigest() != snapshot["sha256"]:
        raise SnapshotRefused("The stored copy of the team is not the one this invitation names")
    return bundle


def _bound_to(proposal_id: bytes) -> bytes:
    return INVITATION_SNAPSHOT_FORMAT.encode() + b"\n" + proposal_id


class SnapshotStore:
    """Present an opened copy as a store with one link, which Cod Sync can fetch from.

    The link is made up here. Nothing like it is published.
    """

    def __init__(self, head: str, bundle: bytes):
        self._bundle = bundle
        self._link = Link(link_id=new_uid(), head=head, bundle_id=new_uid())

    async def get_latest_link(self):
        return encode_link(self._link), None

    async def get_link(self, link_uid):
        raise SnapshotRefused("A copy of the team has no earlier links")

    async def download_bundle(self, bundle_uid, local_path):
        pathlib.Path(local_path).write_bytes(self._bundle)
