"""Research code: republish a berth's current head under the sender key in use now.

A reader that resumed from a snapshot still has to read the berth's latest
link and its bundle, because Cod Sync validates the latest bundle even when
the reader holds its head. If both were encrypted before the reader had the
publisher's key, an idle publisher leaves the reader stuck.

A refresh writes a new bundle and a new link for the head the berth already
publishes. The new link names the same head and the same predecessor as the
link it replaces, so no Git commit is made and the chain's history is
unchanged; only the objects are new, encrypted by the refreshing device's Hub.
As in an ordinary publication, the bundle and the archived link are written
first and the latest link last, conditional on the etag the refresh read. A
refresh that loses that race stops: whatever replaced the link is newer or
just as new, and was encrypted with a current key.

Observing and writing are separate calls so the tests can put a race between them.
"""

import pathlib
import tempfile
from dataclasses import dataclass

from cod_sync.format import Link, decode_link, encode_link, new_uid
from cod_sync.repo import Repo
from cod_sync.store import CasConflictError, SmallSeaStore


@dataclass(frozen=True)
class Observed:
    link: Link
    etag: str


async def observe_latest(manager, team_name) -> Observed:
    """Read this member's berth's latest link, as this device's Hub decrypts it."""
    async with manager._hub_http() as http:
        session = await manager._hub_session(http, team_name)
        data, etag = await SmallSeaStore(session.token, http).get_latest_link()
    return Observed(decode_link(data), etag)


async def refresh_latest(manager, team_name, observed: Observed) -> str:
    """Republish observed's head under a new link. Returns "refreshed" or "lost"."""
    old = observed.link
    repo_dir = manager._team_repo_dir(team_name)
    repo = Repo(repo_dir / ".git", repo_dir)
    link = Link(link_id=new_uid(), head=old.head, bundle_id=new_uid(), previous=old.previous)
    with tempfile.TemporaryDirectory(prefix="refresh-") as work:
        path = pathlib.Path(work) / "core.bundle"
        repo.create_bundle_from_head(
            path, old.head, predecessor_head=None if old.previous is None else old.previous.head)
        async with manager._hub_http() as http:
            session = await manager._hub_session(http, team_name)
            store = SmallSeaStore(session.token, http)
            await store.put_bundle(link.bundle_id, path)
            blob = encode_link(link)
            await store.put_link(link.link_id, blob)
            try:
                await store.put_latest_link(blob, observed.etag, link_uid=link.link_id)
            except CasConflictError:
                return "lost"
    return "refreshed"


async def rewrite_latest_link_only(manager, team_name, observed: Observed):
    """The cheaper idea that doesn't work: re-upload the same latest link, leaving its bundle as it was."""
    async with manager._hub_http() as http:
        session = await manager._hub_session(http, team_name)
        await SmallSeaStore(session.token, http).put_latest_link(
            encode_link(observed.link), observed.etag, link_uid=observed.link.link_id)
