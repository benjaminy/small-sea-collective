"""Experiment-only cod-sync stores that read through direct links.

Owner stores write to Dropbox or Google Drive with the owner's token, the way
each of Alice's devices would.
DirectLinkReader reads anonymously, the way Bob would, starting from one fixed
URL for latest-link.yaml and learning every other URL from the links it reads.
See Documentation/dropbox-drive-reads.md for the read model.

These stores talk to providers directly, like the S3 stores in cod_sync.testing.
They are test infrastructure, not a production exception to the rule that the
Hub carries all Small Sea traffic.
The reader also parses link YAML, which a production store must not do; where
that knowledge belongs is one of the questions the experiment is meant to
inform.

Each berth's latest-link.yaml is created empty at setup, because both providers
need the file to exist before it has a stable URL to hand out.
An empty head means "no chain yet", so the first publication is a
compare-and-swap from the empty file rather than a create.
"""

import json
from typing import Tuple

import httpx

from cod_sync.format import DIRECT_LINKS_KEY, decode_link
from cod_sync.store import (
    LATEST_LINK_PATH,
    CasConflictError,
    ObjectNotFoundError,
    StoreProviderError,
    StoreTransportError,
    bundle_path,
    link_path,
)

DROPBOX_API = "https://api.dropboxapi.com/2"
DROPBOX_CONTENT = "https://content.dropboxapi.com/2"
DRIVE_API = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD = "https://www.googleapis.com/upload/drive/v3"
DRIVE_API_V2 = "https://www.googleapis.com/drive/v2"
DRIVE_UPLOAD_V2 = "https://www.googleapis.com/upload/drive/v2"
TIMEOUT = 120


async def _send(client, method, url, **kwargs):
    try:
        return await client.request(method, url, timeout=TIMEOUT, **kwargs)
    except httpx.HTTPError as exc:
        raise StoreTransportError(f"{method} {url}: {exc!r}") from exc


def _dropbox_error(resp) -> str:
    try:
        return resp.json().get("error_summary", resp.text[:200])
    except ValueError:
        return resp.text[:200]


# ---------------------------------------------------------------------- #
# Dropbox
# ---------------------------------------------------------------------- #


class DropboxOwnerStore:
    """One of Alice's devices, writing into her app folder."""

    def __init__(self, client: httpx.AsyncClient, token: str, folder: str):
        self.client = client
        self.token = token
        self.folder = folder

    @classmethod
    async def set_up(cls, client, token, folder) -> Tuple["DropboxOwnerStore", str]:
        """Create the berth's empty head and its link; return the store and the head's URL."""
        store = cls(client, token, folder)
        await store._upload(LATEST_LINK_PATH, b"", {".tag": "add"})
        return store, await store._file_url(LATEST_LINK_PATH)

    def _auth(self, extra=None):
        return {"Authorization": f"Bearer {self.token}", **(extra or {})}

    def _path(self, name):
        return f"{self.folder}/{name}"

    async def _download(self, name) -> Tuple[bytes, str]:
        resp = await _send(self.client, "POST", f"{DROPBOX_CONTENT}/files/download",
                           headers=self._auth({"Dropbox-API-Arg": json.dumps({"path": self._path(name)})}))
        if resp.status_code == 409 and "not_found" in _dropbox_error(resp):
            raise ObjectNotFoundError(name)
        if resp.status_code != 200:
            raise StoreProviderError(f"reading {name}: {resp.status_code} {_dropbox_error(resp)}")
        rev = json.loads(resp.headers["Dropbox-API-Result"])["rev"]
        return resp.content, rev

    async def _upload(self, name, data, mode) -> str:
        return (await self._upload_metadata(name, data, mode))["rev"]

    async def _upload_metadata(self, name, data, mode) -> dict:
        arg = {"path": self._path(name), "mode": mode, "autorename": False,
               "mute": True, "strict_conflict": True}
        resp = await _send(self.client, "POST", f"{DROPBOX_CONTENT}/files/upload",
                           headers=self._auth({"Dropbox-API-Arg": json.dumps(arg),
                                               "Content-Type": "application/octet-stream"}),
                           content=data)
        if resp.status_code == 409 and "conflict" in _dropbox_error(resp):
            raise CasConflictError(f"{name}: {_dropbox_error(resp)}")
        if resp.status_code != 200:
            raise StoreProviderError(f"writing {name}: {resp.status_code} {_dropbox_error(resp)}")
        return resp.json()

    async def _listed_url(self, name):
        resp = await _send(self.client, "POST", f"{DROPBOX_API}/sharing/list_shared_links",
                           headers=self._auth(), json={"path": self._path(name), "direct_only": True})
        if resp.status_code != 200:
            raise StoreProviderError(f"listing links for {name}: {_dropbox_error(resp)}")
        links = resp.json().get("links", [])
        return links[0]["url"] if links else None

    async def _file_url(self, name) -> str:
        """The file's public link, reusing an existing one; Dropbox makes a link only for an existing file.

        Two devices extending the same chain both look up the previous
        archived link's URL, so both may find none and both try to create it.
        The slower one gets shared_link_already_exists and reads the link the
        other made.
        """
        url = await self._listed_url(name)
        if url is None:
            resp = await _send(self.client, "POST", f"{DROPBOX_API}/sharing/create_shared_link_with_settings",
                               headers=self._auth(),
                               json={"path": self._path(name),
                                     "settings": {"audience": "public", "access": "viewer"}})
            if resp.status_code == 200:
                url = resp.json()["url"]
            elif resp.status_code == 409 and "shared_link_already_exists" in _dropbox_error(resp):
                url = await self._listed_url(name)
            if url is None:
                raise StoreProviderError(f"linking {name}: {resp.status_code} {_dropbox_error(resp)}")
        return url.replace("dl=0", "dl=1")

    async def get_latest_link(self):
        data, rev = await self._download(LATEST_LINK_PATH)
        if not data:
            raise ObjectNotFoundError(LATEST_LINK_PATH)
        return data, rev

    async def get_link(self, link_uid):
        return (await self._download(link_path(link_uid)))[0]

    async def download_bundle(self, bundle_uid, local_path):
        data, _ = await self._download(bundle_path(bundle_uid))
        with open(local_path, "wb") as handle:
            handle.write(data)

    async def put_bundle(self, bundle_uid, local_path):
        with open(local_path, "rb") as handle:
            await self._upload(bundle_path(bundle_uid), handle.read(), {".tag": "add"})

    async def put_link(self, link_uid, data):
        await self._upload(link_path(link_uid), data, {".tag": "add"})

    async def put_latest_link(self, data, expected_etag, link_uid=None):
        if expected_etag is None:
            current, expected_etag = await self._download(LATEST_LINK_PATH)
            if current:
                raise CasConflictError("latest-link.yaml already holds a head")
        return await self._upload(LATEST_LINK_PATH, data, {".tag": "update", "update": expected_etag})

    async def direct_links(self, link):
        links = {"bundle": await self._file_url(bundle_path(link.bundle_id))}
        if link.previous is not None:
            links["previous_link"] = await self._file_url(link_path(link.previous.link_id))
        return links


# ---------------------------------------------------------------------- #
# Google Drive
# ---------------------------------------------------------------------- #


def drive_download_url(file_id: str) -> str:
    return f"https://drive.google.com/uc?export=download&id={file_id}"


class DriveOwnerStore:
    """One of Alice's devices, writing into a folder her Small Sea app created.

    Every device must know the head's file ID before publishing: Drive names
    aren't unique, so a device that created its own head would start a second
    chain. Here setup creates the head and hands its ID to every device.
    """

    def __init__(self, client: httpx.AsyncClient, token: str, folder_id: str, head_id: str):
        self.client = client
        self.token = token
        self.folder_id = folder_id
        self.head_id = head_id

    @classmethod
    async def set_up(cls, client, token, name) -> Tuple["DriveOwnerStore", str]:
        """Create a link-shared folder and the berth's empty head; return the store and the head's URL."""
        auth = {"Authorization": f"Bearer {token}"}
        resp = await _send(client, "POST", f"{DRIVE_API}/files", headers=auth, params={"fields": "id"},
                           json={"name": name, "mimeType": "application/vnd.google-apps.folder"})
        resp.raise_for_status()
        folder_id = resp.json()["id"]
        resp = await _send(client, "POST", f"{DRIVE_API}/files/{folder_id}/permissions", headers=auth,
                           json={"type": "anyone", "role": "reader"})
        resp.raise_for_status()
        store = cls(client, token, folder_id, head_id="")
        store.head_id = await store._create(LATEST_LINK_PATH, b"")
        return store, drive_download_url(store.head_id)

    def _auth(self, extra=None):
        return {"Authorization": f"Bearer {self.token}", **(extra or {})}

    async def _find(self, name) -> str:
        resp = await _send(self.client, "GET", f"{DRIVE_API}/files", headers=self._auth(),
                           params={"q": f"'{self.folder_id}' in parents and name = '{name}' and trashed = false",
                                   "fields": "files(id)"})
        if resp.status_code != 200:
            raise StoreProviderError(f"finding {name}: {resp.status_code} {resp.text[:200]}")
        files = resp.json()["files"]
        if not files:
            raise ObjectNotFoundError(name)
        if len(files) > 1:
            raise StoreProviderError(f"{len(files)} files named {name}")
        return files[0]["id"]

    async def _v2_etag(self, file_id) -> str:
        resp = await _send(self.client, "GET", f"{DRIVE_API_V2}/files/{file_id}",
                           headers=self._auth(), params={"fields": "etag"})
        if resp.status_code != 200:
            raise StoreProviderError(f"etag of {file_id}: {resp.status_code} {resp.text[:200]}")
        return resp.json()["etag"]

    async def _media(self, file_id, name) -> bytes:
        resp = await _send(self.client, "GET", f"{DRIVE_API}/files/{file_id}",
                           headers=self._auth(), params={"alt": "media"})
        if resp.status_code == 404:
            raise ObjectNotFoundError(name)
        if resp.status_code != 200:
            raise StoreProviderError(f"reading {name}: {resp.status_code} {resp.text[:200]}")
        return resp.content

    async def _create(self, name, data) -> str:
        boundary = "ss_direct_links"
        metadata = json.dumps({"name": name, "parents": [self.folder_id]})
        body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{metadata}\r\n"
                f"--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n").encode() \
            + data + f"\r\n--{boundary}--".encode()
        resp = await _send(self.client, "POST", f"{DRIVE_UPLOAD}/files",
                           headers=self._auth({"Content-Type": f"multipart/related; boundary={boundary}"}),
                           params={"uploadType": "multipart", "fields": "id"}, content=body)
        if resp.status_code != 200:
            raise StoreProviderError(f"creating {name}: {resp.status_code} {resp.text[:200]}")
        return resp.json()["id"]

    async def get_latest_link(self):
        # Drive can't pin a media read to a version, so check the etag on both sides.
        before = await self._v2_etag(self.head_id)
        data = await self._media(self.head_id, LATEST_LINK_PATH)
        if await self._v2_etag(self.head_id) != before:
            raise StoreProviderError("latest-link.yaml changed during the read")
        if not data:
            raise ObjectNotFoundError(LATEST_LINK_PATH)
        return data, before

    async def get_link(self, link_uid):
        name = link_path(link_uid)
        return await self._media(await self._find(name), name)

    async def download_bundle(self, bundle_uid, local_path):
        name = bundle_path(bundle_uid)
        data = await self._media(await self._find(name), name)
        with open(local_path, "wb") as handle:
            handle.write(data)

    # Bundle and link names carry 8 random bytes, so these creates don't
    # check for an existing name; Drive would keep both rather than replace.
    async def put_bundle(self, bundle_uid, local_path):
        with open(local_path, "rb") as handle:
            await self._create(bundle_path(bundle_uid), handle.read())

    async def put_link(self, link_uid, data):
        await self._create(link_path(link_uid), data)

    async def put_latest_link(self, data, expected_etag, link_uid=None):
        if expected_etag is None:
            current, expected_etag = await self._media(self.head_id, LATEST_LINK_PATH), await self._v2_etag(self.head_id)
            if current:
                raise CasConflictError("latest-link.yaml already holds a head")
        return await self._put_if_match(self.head_id, LATEST_LINK_PATH, data, expected_etag)

    async def _put_if_match(self, file_id, name, data, expected_etag) -> str:
        # v3 ignores If-Match without saying so; v2 honors it.
        resp = await _send(self.client, "PUT", f"{DRIVE_UPLOAD_V2}/files/{file_id}",
                           headers=self._auth({"If-Match": expected_etag,
                                               "Content-Type": "application/octet-stream"}),
                           params={"uploadType": "media"}, content=data)
        if resp.status_code == 412:
            raise CasConflictError(f"{name}: etag mismatch")
        if resp.status_code != 200:
            raise StoreProviderError(f"writing {name}: {resp.status_code} {resp.text[:200]}")
        return resp.json()["etag"]

    async def direct_links(self, link):
        links = {"bundle": drive_download_url(await self._find(bundle_path(link.bundle_id)))}
        if link.previous is not None:
            links["previous_link"] = drive_download_url(await self._find(link_path(link.previous.link_id)))
        return links


# ---------------------------------------------------------------------- #
# Bob's anonymous reader
# ---------------------------------------------------------------------- #


class DirectLinkReader:
    """Bob's view of Alice's berth: one URL, no credentials.

    It learns each object's URL from the signed links it has already read,
    so it can only read objects in the order a chain walk asks for them.
    """

    def __init__(self, client: httpx.AsyncClient, head_url: str):
        self.client = client
        self.head_url = head_url
        self.link_urls = {}
        self.bundle_urls = {}
        self.requests = 0

    def _learn(self, data: bytes):
        link = decode_link(data)
        urls = link.extensions.get(DIRECT_LINKS_KEY, {})
        if "bundle" in urls:
            self.bundle_urls[link.bundle_id] = urls["bundle"]
        if link.previous is not None and "previous_link" in urls:
            self.link_urls[link.previous.link_id] = urls["previous_link"]

    async def _get(self, url, name) -> httpx.Response:
        self.requests += 1
        resp = await _send(self.client, "GET", url, follow_redirects=True)
        # Dropbox answers a dead file link with 200 and an HTML page.
        if resp.headers.get("content-type", "").startswith("text/html"):
            raise ObjectNotFoundError(name) if resp.status_code in (200, 404) else \
                StoreProviderError(f"{name}: {resp.status_code} HTML page")
        if resp.status_code == 404:
            raise ObjectNotFoundError(name)
        if resp.status_code != 200:
            raise StoreProviderError(f"{name}: {resp.status_code}")
        return resp

    async def get_latest_link(self):
        resp = await self._get(self.head_url, LATEST_LINK_PATH)
        if not resp.content:
            raise ObjectNotFoundError(LATEST_LINK_PATH)
        self._learn(resp.content)
        return resp.content, resp.headers.get("etag")

    async def get_link(self, link_uid):
        name = link_path(link_uid)
        if link_uid not in self.link_urls:
            raise StoreProviderError(f"no link read so far names a URL for {name}")
        data = (await self._get(self.link_urls[link_uid], name)).content
        self._learn(data)
        return data

    async def download_bundle(self, bundle_uid, local_path):
        name = bundle_path(bundle_uid)
        if bundle_uid not in self.bundle_urls:
            raise StoreProviderError(f"no link read so far names a URL for {name}")
        data = (await self._get(self.bundle_urls[bundle_uid], name)).content
        with open(local_path, "wb") as handle:
            handle.write(data)
