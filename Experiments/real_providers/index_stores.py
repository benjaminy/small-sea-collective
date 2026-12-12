"""Experiment-only stores for option A: a per-berth path index.

The owner's devices keep one file per berth, link-index.yaml, that maps every
path they have created to that object's anonymous URL (and, for the owner, the
provider's ID for it). A reader holds only the index's URL; it looks paths up
in a cached copy of the index. See Documentation/dropbox-drive-hub-design.md.

IndexedBerth is what a Hub would do for one berth: it works by path and knows
nothing of cod-sync. IndexOwnerStore and IndexReader put a cod-sync store
interface on top, the way the Hub's callers would read and write by path.

These stores talk to providers directly, which only experiments may do.
"""

import time
from typing import Optional, Tuple
from urllib.parse import urlsplit

import anyio
import httpx
import yaml

from cod_sync.store import (
    LATEST_LINK_PATH,
    CasConflictError,
    ObjectNotFoundError,
    StoreProviderError,
    StoreTransportError,
    bundle_path,
    link_path,
)

from direct_link_stores import (
    DROPBOX_API,
    DRIVE_API,
    DropboxOwnerStore,
    DriveOwnerStore,
    _dropbox_error,
    _send,
    drive_download_url,
)

INDEX_PATH = "link-index.yaml"
MAX_REDIRECTS = 5

#: A reader fetches only from these hosts or their subdomains, on every hop.
ALLOWED_HOSTS = {
    "dropbox": ("dropbox.com", "dropboxusercontent.com"),
    "gdrive": ("drive.google.com", "drive.usercontent.google.com"),
}


def encode_index(objects: dict) -> bytes:
    return yaml.safe_dump({"version": 1, "objects": objects}, sort_keys=True).encode()


def decode_index(data: bytes) -> dict:
    doc = yaml.safe_load(data)
    if not isinstance(doc, dict) or doc.get("version") != 1 or not isinstance(doc.get("objects"), dict):
        raise StoreProviderError("link-index.yaml is malformed")
    return doc["objects"]


# ---------------------------------------------------------------------- #
# What each provider must do for an IndexedBerth
# ---------------------------------------------------------------------- #


class DropboxIndexRaw(DropboxOwnerStore):
    """Dropbox operations for an indexed berth, by path.

    `add` mode already makes a create fail if the path exists, so on Dropbox
    the index never decides a create; the owner reads and overwrites by path.
    That also means a file can exist at a path the index lacks, so
    IndexedBerth creates a path in three steps (see create_by_path).
    """

    uses_index_for_owner_reads = False

    @classmethod
    async def set_up_indexed(cls, client, token, folder) -> Tuple["DropboxIndexRaw", str]:
        raw = cls(client, token, folder)
        await raw._upload(INDEX_PATH, encode_index({}), {".tag": "add"})
        return raw, await raw._file_url(INDEX_PATH)

    async def create(self, path, data) -> dict:
        meta = await self._upload_metadata(path, data, {".tag": "add"})
        return {"file": meta["id"], "url": await self._new_file_url(path)}

    async def entry_at(self, path) -> dict:
        """The index entry for the file already at `path`, which another device created."""
        resp = await _send(self.client, "POST", f"{DROPBOX_API}/files/get_metadata",
                           headers=self._auth(), json={"path": self._path(path)})
        if resp.status_code != 200:
            raise StoreProviderError(f"reading {path}'s metadata: {resp.status_code} {_dropbox_error(resp)}")
        return {"file": resp.json()["id"], "url": await self._file_url(path)}

    async def _new_file_url(self, path) -> str:
        # The file is new, so try to create its link before listing.
        resp = await _send(self.client, "POST", f"{DROPBOX_API}/sharing/create_shared_link_with_settings",
                           headers=self._auth(),
                           json={"path": self._path(path),
                                 "settings": {"audience": "public", "access": "viewer"}})
        if resp.status_code == 200:
            return resp.json()["url"].replace("dl=0", "dl=1")
        if resp.status_code == 409 and "shared_link_already_exists" in _dropbox_error(resp):
            return await self._file_url(path)
        raise StoreProviderError(f"linking {path}: {resp.status_code} {_dropbox_error(resp)}")

    async def read(self, path, entry) -> Tuple[bytes, str]:
        return await self._download(path)

    async def update(self, path, entry, data, expected_etag) -> str:
        return await self._upload(path, data, {".tag": "update", "update": expected_etag})

    async def discard(self, path, entry):
        # A Dropbox create that got past `add` mode owns the path, so the index
        # naming another file there means the index and the folder disagree.
        raise StoreProviderError(f"the index names another file at {path}, which this device created")

    async def read_index(self) -> Tuple[dict, str]:
        data, rev = await self._download(INDEX_PATH)
        return decode_index(data), rev

    async def write_index(self, objects, etag) -> None:
        await self._upload(INDEX_PATH, encode_index(objects), {".tag": "update", "update": etag})


class DriveIndexRaw(DriveOwnerStore):
    """Drive operations for an indexed berth.

    Names in a Drive folder aren't unique, so the owner finds every object
    through the index, and the index's own file ID comes from setup.
    """

    uses_index_for_owner_reads = True

    def __init__(self, client, token, folder_id, index_id):
        super().__init__(client, token, folder_id, head_id="")
        self.index_id = index_id

    @classmethod
    async def set_up_indexed(cls, client, token, name) -> Tuple["DriveIndexRaw", str]:
        auth = {"Authorization": f"Bearer {token}"}
        resp = await _send(client, "POST", f"{DRIVE_API}/files", headers=auth, params={"fields": "id"},
                           json={"name": name, "mimeType": "application/vnd.google-apps.folder"})
        resp.raise_for_status()
        folder_id = resp.json()["id"]
        resp = await _send(client, "POST", f"{DRIVE_API}/files/{folder_id}/permissions", headers=auth,
                           json={"type": "anyone", "role": "reader"})
        resp.raise_for_status()
        raw = cls(client, token, folder_id, index_id="")
        raw.index_id = await raw._create(INDEX_PATH, encode_index({}))
        return raw, drive_download_url(raw.index_id)

    async def create(self, path, data) -> dict:
        file_id = await self._create(path, data)
        return {"file": file_id, "url": drive_download_url(file_id)}

    async def read(self, path, entry) -> Tuple[bytes, str]:
        # Drive can't pin a media read to a version, so check the etag on both sides.
        before = await self._v2_etag(entry["file"])
        data = await self._media(entry["file"], path)
        if await self._v2_etag(entry["file"]) != before:
            raise StoreProviderError(f"{path} changed during the read")
        return data, before

    async def update(self, path, entry, data, expected_etag) -> str:
        return await self._put_if_match(entry["file"], path, data, expected_etag)

    async def discard(self, path, entry):
        resp = await _send(self.client, "DELETE", f"{DRIVE_API}/files/{entry['file']}", headers=self._auth())
        if resp.status_code not in (204, 404):
            raise StoreProviderError(f"deleting the losing {path}: {resp.status_code} {resp.text[:200]}")

    async def read_index(self) -> Tuple[dict, str]:
        # Etag first, then bytes, with no second etag check: if another device
        # writes in between, the bytes are newer than the etag, and the
        # compare-and-swap that follows fails and rereads.
        etag = await self._v2_etag(self.index_id)
        return decode_index(await self._media(self.index_id, INDEX_PATH)), etag

    async def write_index(self, objects, etag) -> None:
        await self._put_if_match(self.index_id, INDEX_PATH, encode_index(objects), etag)

    async def files_named(self, name) -> int:
        resp = await _send(self.client, "GET", f"{DRIVE_API}/files", headers=self._auth(),
                           params={"q": f"'{self.folder_id}' in parents and name = '{name}' and trashed = false",
                                   "fields": "files(id)"})
        resp.raise_for_status()
        return len(resp.json()["files"])


# ---------------------------------------------------------------------- #
# The owner's side: what a Hub would do for one berth
# ---------------------------------------------------------------------- #


class IndexedBerth:
    """One owner device's view of an indexed berth. Works by path only."""

    MAX_INDEX_ATTEMPTS = 10

    def __init__(self, raw):
        self.raw = raw
        self.objects = {}
        #: Entries for objects created with create_unlisted, not yet in the index.
        self.pending = {}
        #: Set by the experiment: the next index write lands, but this device
        #: sees a transport error instead of the reply.
        self.lose_next_index_reply = False

    async def _write_index(self, objects, etag):
        await self.raw.write_index(objects, etag)
        if self.lose_next_index_reply:
            self.lose_next_index_reply = False
            raise StoreTransportError("simulated: the index write landed but its reply was lost")

    async def lookup(self, path) -> dict:
        if path not in self.objects:
            self.objects, _ = await self.raw.read_index()
        if path not in self.objects:
            raise ObjectNotFoundError(path)
        return self.objects[path]

    async def create(self, path, data) -> None:
        """Create-only: exactly one device's object becomes the one the index names.

        Entries this device deferred with create_unlisted go into the same
        index update.
        """
        if not self.raw.uses_index_for_owner_reads:
            await self.create_by_path(path, data)
            return
        entries = {**self.pending, path: await self.raw.create(path, data)}
        self.pending = {}
        await self._add_entries(entries)

    async def create_by_path(self, path, data) -> None:
        """Create-only where paths are unique and owners read by path (Dropbox).

        The file at a path is the one the index must name, but the file has
        to exist before it has a URL to index. So the device creates an empty
        file, makes sure the index names whatever file is at the path, and
        writes the bytes last, with a compare-and-swap on the empty file.
        If a device stops partway, it leaves an empty file, with or without
        an entry; both mean "not created yet", and the next device to create
        the path finishes the entry and writes its own bytes.
        So a caller can't create an empty object at such a path.
        """
        try:
            entry = await self.raw.create(path, b"")
        except CasConflictError:
            entry = await self.raw.entry_at(path)
        entries, self.pending = {**self.pending, path: entry}, {}
        await self._add_entries(entries)
        current, etag = await self.raw.read(path, entry)
        if current:
            raise CasConflictError(f"{path}: another device created it first")
        await self.raw.update(path, entry, data, etag)

    async def create_unlisted(self, path, data) -> None:
        """Create an object now and add its index entry with the next create or flush.

        Only for paths no other device will create (random bundle and link
        names). Readers can't find the object until its entry is added.
        """
        self.pending[path] = await self.raw.create(path, data)

    async def flush(self) -> None:
        """Add every deferred entry in one index update."""
        if self.pending:
            entries, self.pending = self.pending, {}
            await self._add_entries(entries)

    async def _add_entries(self, entries) -> None:
        for _ in range(self.MAX_INDEX_ATTEMPTS):
            objects, etag = await self.raw.read_index()
            self.objects = objects
            ours = [p for p in entries if objects.get(p, {}).get("file") == entries[p]["file"]]
            if len(ours) == len(entries):
                return  # an earlier index write of ours landed; we didn't see its reply
            taken = [p for p in entries if p in objects and p not in ours]
            if taken:
                for p in taken:
                    await self.raw.discard(p, entries[p])
                raise CasConflictError(f"{', '.join(taken)}: another device created it first")
            try:
                await self._write_index({**objects, **entries}, etag)
            except (CasConflictError, StoreTransportError):
                continue  # read the index again to learn whether our entries are there
            self.objects = {**objects, **entries}
            return
        raise StoreProviderError(f"{', '.join(entries)}: gave up adding the index entries")

    async def read(self, path) -> Tuple[bytes, str]:
        entry = await self.lookup(path) if self.raw.uses_index_for_owner_reads else None
        return await self.raw.read(path, entry)

    async def overwrite(self, path, data, expected_etag) -> str:
        entry = await self.lookup(path) if self.raw.uses_index_for_owner_reads else None
        return await self.raw.update(path, entry, data, expected_etag)


class IndexOwnerStore:
    """A cod-sync store over an IndexedBerth, for one of Alice's devices.

    With batch=True, the bundle and archived link go into the index in one
    update just before the head write, instead of one update each.
    The head write still follows the index update, so a reader never sees a
    head that names something the index lacks.
    """

    def __init__(self, berth: IndexedBerth, batch: bool = False):
        self.berth = berth
        self.batch = batch

    async def get_latest_link(self):
        data, etag = await self.berth.read(LATEST_LINK_PATH)
        if not data:
            raise ObjectNotFoundError(LATEST_LINK_PATH)  # created but not yet written
        return data, etag

    async def get_link(self, link_uid):
        return (await self.berth.read(link_path(link_uid)))[0]

    async def download_bundle(self, bundle_uid, local_path):
        data, _ = await self.berth.read(bundle_path(bundle_uid))
        with open(local_path, "wb") as handle:
            handle.write(data)

    async def _create_object(self, path, data):
        # Bundle and link names are random, so no other device creates them.
        await self.berth.create_unlisted(path, data)
        if not self.batch:
            await self.berth.flush()

    async def put_bundle(self, bundle_uid, local_path):
        with open(local_path, "rb") as handle:
            await self._create_object(bundle_path(bundle_uid), handle.read())

    async def put_link(self, link_uid, data):
        await self._create_object(link_path(link_uid), data)

    async def put_latest_link(self, data, expected_etag, link_uid=None) -> Optional[str]:
        if expected_etag is None:
            # A first head carries the deferred entries in its own index update.
            await self.berth.create(LATEST_LINK_PATH, data)
            return None
        await self.berth.flush()
        return await self.berth.overwrite(LATEST_LINK_PATH, data, expected_etag)


# ---------------------------------------------------------------------- #
# The reader's side: Bob, with one URL and no credentials
# ---------------------------------------------------------------------- #


class IndexReader:
    """Reads a teammate's indexed berth anonymously, by path.

    A path missing from the cached index is handled by why the caller asked
    (Documentation/dropbox-drive-hub-design.md):
    with evidence that it exists, the reader fetches the index again and keeps
    trying for up to evidence_wait seconds; on a poll, it fetches the index at
    most once per poll_refresh seconds.
    """

    def __init__(self, client: httpx.AsyncClient, index_url: str, allowed_hosts,
                 poll_refresh: float = 10.0, evidence_wait: float = 90.0):
        self.client = client
        self.index_url = index_url
        self.allowed_hosts = allowed_hosts
        self.poll_refresh = poll_refresh
        self.evidence_wait = evidence_wait
        self.objects = None
        self.fetched_at = None
        self.requests = 0
        self.index_fetches = 0

    def _check_host(self, url):
        parts = urlsplit(str(url))
        host = parts.hostname or ""
        if parts.scheme != "https" or not any(host == h or host.endswith("." + h) for h in self.allowed_hosts):
            raise StoreProviderError(f"refusing to read from {parts.scheme}://{host}")

    async def _fetch(self, url, name) -> httpx.Response:
        # Follow redirects one at a time, checking each destination before
        # sending anything to it.
        self.requests += 1
        for _ in range(MAX_REDIRECTS + 1):
            self._check_host(url)
            resp = await _send(self.client, "GET", url, follow_redirects=False)
            if not resp.is_redirect:
                break
            if not resp.has_redirect_location:
                raise StoreProviderError(f"{name}: {resp.status_code} without a usable Location")
            url = resp.next_request.url
        else:
            raise StoreProviderError(f"{name}: more than {MAX_REDIRECTS} redirects")
        # The index says the object exists, so an HTML page here is an error,
        # not an absence (Dropbox serves one for a dead link).
        if resp.status_code != 200 or resp.headers.get("content-type", "").startswith("text/html"):
            raise StoreProviderError(f"{name}: {resp.status_code} {resp.headers.get('content-type')}")
        return resp

    async def _refresh(self):
        resp = await self._fetch(self.index_url, INDEX_PATH)
        self.index_fetches += 1
        self.objects = decode_index(resp.content)
        self.fetched_at = time.monotonic()

    async def get(self, path, evidence: bool) -> Tuple[bytes, Optional[str]]:
        refreshed = False
        if self.objects is None or (path not in self.objects and not evidence
                                    and time.monotonic() - self.fetched_at >= self.poll_refresh):
            await self._refresh()
            refreshed = True
        if path not in self.objects and evidence:
            deadline = time.monotonic() + self.evidence_wait
            if not refreshed:
                await self._refresh()
            while path not in self.objects and time.monotonic() < deadline:
                await anyio.sleep(1)
                await self._refresh()
        if path not in self.objects:
            raise ObjectNotFoundError(path)
        resp = await self._fetch(self.objects[path]["url"], path)
        return resp.content, resp.headers.get("etag")

    # cod-sync's reader interface. A head is a poll; links and bundles are
    # named by something already read.

    async def get_latest_link(self):
        data, etag = await self.get(LATEST_LINK_PATH, evidence=False)
        if not data:
            raise ObjectNotFoundError(LATEST_LINK_PATH)  # created but not yet written
        return data, etag

    async def get_link(self, link_uid):
        return (await self.get(link_path(link_uid), evidence=True))[0]

    async def download_bundle(self, bundle_uid, local_path):
        data, _ = await self.get(bundle_path(bundle_uid), evidence=True)
        with open(local_path, "wb") as handle:
            handle.write(data)
