"""Google Drive operations for an indexed berth.

A Drive berth is a link-shared folder holding link-index.yaml and one file per
object. Drive names aren't unique and every create makes a new file, so the
owner finds every object through the index, as teammates do; see
IndexedStorageAdapter in indexed.py.

The folder's and the index's IDs come from files.generateIds before the
Manager writes the allocation (`location` is the folder's ID, and
`index_file_id` the index's). Every device's setup creates both with those
IDs; Drive refuses a second create with the same ID (409), so two devices
setting up at once end with one folder and one index.

Compare-and-swap uses the v2 API: v3 ignores If-Match without saying so.

Every operation here reaches a file by an ID the index (or the allocation)
named, so a 404 means that file is gone, not that the path is absent: it is a
provider failure. Only the index lookup in IndexedStorageAdapter says absent.
"""

import json
import logging

import httpx

from small_sea_hub.cloud_errors import (
    CloudMaterializationFailedExn,
    CloudSignInUnavailableExn,
    MaterializationOutcome,
)
from small_sea_hub.waiting import send

from .base import SmallSeaStorageAdapter
from .indexed import (
    INDEX_PATH,
    IndexConflict,
    IndexProviderError,
    IndexTransportError,
    decode_index,
    encode_index,
)

_LOG = logging.getLogger(__name__)

DRIVE_API = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD = "https://www.googleapis.com/upload/drive/v3"
DRIVE_API_V2 = "https://www.googleapis.com/drive/v2"
DRIVE_UPLOAD_V2 = "https://www.googleapis.com/upload/drive/v2"
FOLDER_MIME = "application/vnd.google-apps.folder"


def drive_download_url(file_id: str) -> str:
    """The URL anyone holding the folder's link can download a file from."""
    return f"https://drive.google.com/uc?export=download&id={file_id}"


def generate_ids(access_token: str) -> tuple[str, str]:
    """Two file IDs that a later create may use: (folder, index)."""
    try:
        resp = send(
            "GET", f"{DRIVE_API}/files/generateIds",
            headers={"Authorization": f"Bearer {access_token}"},
            params={"count": 2, "space": "drive"},
            timeout=60,
        )
    except httpx.HTTPError as exn:
        raise CloudMaterializationFailedExn("GenerateIds", type(exn).__name__) from exn
    if resp.status_code != 200:
        raise CloudMaterializationFailedExn("GenerateIds", f"HTTP {resp.status_code}")
    ids = resp.json().get("ids") or []
    if len(ids) != 2 or not all(isinstance(i, str) and i for i in ids):
        raise CloudMaterializationFailedExn("GenerateIds", "malformed reply")
    return ids[0], ids[1]


def account_id(access_token: str) -> str:
    """Google's ID for the person whose Drive this is. Unlike an email address, it says nothing about them."""
    try:
        resp = send("GET", f"{DRIVE_API}/about", headers={"Authorization": f"Bearer {access_token}"},
                    params={"fields": "user(permissionId)"}, timeout=30)
    except httpx.HTTPError as exn:
        raise CloudSignInUnavailableExn(type(exn).__name__) from exn
    if resp.status_code != 200:
        _LOG.warning("Google Drive didn't say whose account this is: %s", _brief(resp))
        raise CloudSignInUnavailableExn(f"HTTP {resp.status_code}")
    found = (resp.json().get("user") or {}).get("permissionId")
    if not found:
        raise CloudSignInUnavailableExn("malformed reply")
    return found


class SmallSeaGDriveAdapter(SmallSeaStorageAdapter):
    """The raw Drive operations IndexedStorageAdapter needs, for one berth."""

    uses_index_for_owner_reads = True

    def __init__(self, access_token: str, folder_id: str, index_file_id: str | None):
        super().__init__(folder_id)
        self.access_token = access_token
        self.folder_id = folder_id
        self.index_file_id = index_file_id

    def materialize(self) -> MaterializationOutcome:
        # An allocation from before generated IDs has a placeholder location
        # and no index ID; only a new allocation can fix that.
        if not self.index_file_id or not self.folder_id or self.folder_id.startswith("pending-"):
            return MaterializationOutcome("needs_user_action", self.folder_id)
        return MaterializationOutcome("materialized", self.folder_id)

    # ---- Setup ----

    def try_writing(self) -> None:
        """Create the folder and the index, shared with nobody.

        Idempotent across devices: the IDs are fixed, so a create that finds
        its ID taken checks that the existing file is the one setup expects.
        """
        resp = self._send("POST", f"{DRIVE_API}/files", "creating the berth's folder",
                          params={"fields": "id"},
                          json={"id": self.folder_id, "name": self._folder_name(),
                                "mimeType": FOLDER_MIME})
        if resp.status_code == 409:
            self._check_existing(
                self.folder_id, "folder",
                lambda m: m.get("mimeType") == FOLDER_MIME and m.get("name") == self._folder_name(),
            )
        elif resp.status_code != 200:
            raise IndexProviderError(f"creating the berth's folder: {_brief(resp)}")

        resp = self._multipart_create(INDEX_PATH, encode_index({}), file_id=self.index_file_id)
        if resp.status_code == 409:
            self._check_existing(
                self.index_file_id, "index",
                lambda m: m.get("name") == INDEX_PATH and self.folder_id in (m.get("parents") or []),
            )
            # An object of ours could carry the name too; only an index decodes.
            decode_index(self._media(self.index_file_id, INDEX_PATH))
        elif resp.status_code != 200:
            raise IndexProviderError(f"creating {INDEX_PATH}: {_brief(resp)}")

    def set_up_index(self) -> str:
        """Create the folder and the index, and share the folder; return the index's URL."""
        self.try_writing()
        # Shared last, so a folder that fails either check is never made public.
        # Files in the folder inherit this, so every object's URL works for
        # anyone holding it.
        resp = self._send("POST", f"{DRIVE_API}/files/{self.folder_id}/permissions",
                          "sharing the berth's folder", json={"type": "anyone", "role": "reader"})
        if resp.status_code != 200:
            raise IndexProviderError(f"sharing the berth's folder: {_brief(resp)}")
        return drive_download_url(self.index_file_id)

    def delete_folder(self) -> None:
        """Delete this adapter's folder and everything in it, such as the one a connection check made."""
        resp = self._send("DELETE", f"{DRIVE_API}/files/{self.folder_id}", "deleting the folder")
        if resp.status_code not in (204, 404):
            raise IndexProviderError(f"deleting the folder: {_brief(resp)}")

    def _folder_name(self) -> str:
        return f"small-sea-{self.folder_id}"

    def _check_existing(self, file_id: str, what: str, expected) -> None:
        resp = self._send("GET", f"{DRIVE_API}/files/{file_id}", f"checking the existing {what}",
                          params={"fields": "id,name,mimeType,parents,trashed"})
        if resp.status_code != 200:
            raise IndexProviderError(f"checking the existing {what}: {_brief(resp)}")
        meta = resp.json()
        if meta.get("trashed") or not expected(meta):
            raise IndexProviderError(
                f"the berth's {what} ID {file_id} names a file that isn't the {what} setup creates"
            )

    # ---- Objects ----

    def create_new(self, path: str, data: bytes) -> tuple[dict, str]:
        """Create a new file; return its index entry and its etag.

        No other device knows the new file's ID until its entry is in the
        index, so the etag read right after the create is the created bytes'.
        """
        resp = self._multipart_create(path, data)
        if resp.status_code != 200:
            raise IndexProviderError(f"creating {path}: {_brief(resp)}")
        file_id = resp.json()["id"]
        return {"file": file_id, "url": drive_download_url(file_id)}, self._etag(file_id, path)

    def read(self, path: str, entry: dict) -> tuple[bytes, str]:
        # Drive can't pin a media read to a version, so check the etag on both sides.
        before = self._etag(entry["file"], path)
        data = self._media(entry["file"], path)
        if self._etag(entry["file"], path) != before:
            raise IndexProviderError(f"{path} changed during the read")
        return data, before

    def update(self, path: str, entry: dict, data: bytes, etag: str) -> str:
        return self._put(entry["file"], path, data, etag)

    def overwrite(self, path: str, entry: dict, data: bytes) -> str:
        return self._put(entry["file"], path, data, None)

    def discard(self, path: str, entry: dict) -> None:
        """Delete a file whose create lost; nothing names it."""
        resp = self._send("DELETE", f"{DRIVE_API}/files/{entry['file']}", f"deleting the losing {path}")
        if resp.status_code not in (204, 404):
            raise IndexProviderError(f"deleting the losing {path}: {_brief(resp)}")

    def read_index(self) -> tuple[dict, str]:
        # Etag first, then bytes, with no second check: if another device
        # writes in between, the bytes are newer than the etag, and the
        # compare-and-swap that follows fails and reads again.
        etag = self._etag(self.index_file_id, INDEX_PATH)
        return decode_index(self._media(self.index_file_id, INDEX_PATH)), etag

    def write_index(self, objects: dict, etag: str) -> None:
        self._put(self.index_file_id, INDEX_PATH, encode_index(objects), etag)

    # ---- HTTP ----

    def _headers(self, extra: dict | None = None) -> dict:
        return {"Authorization": f"Bearer {self.access_token}", **(extra or {})}

    def _send(self, method: str, url: str, what: str, headers: dict | None = None, **kwargs) -> httpx.Response:
        try:
            return send(method, url, headers=self._headers(headers), timeout=60, **kwargs)
        except httpx.HTTPError as exn:
            raise IndexTransportError(f"{what}: {type(exn).__name__}") from exn

    def _multipart_create(self, name: str, data: bytes, file_id: str | None = None) -> httpx.Response:
        metadata = {"name": name, "parents": [self.folder_id]}
        if file_id is not None:
            metadata["id"] = file_id
        boundary = "small_sea_boundary"
        body = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
            f"{json.dumps(metadata)}\r\n"
            f"--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n"
        ).encode() + data + f"\r\n--{boundary}--".encode()
        return self._send("POST", f"{DRIVE_UPLOAD}/files", f"creating {name}",
                          headers={"Content-Type": f"multipart/related; boundary={boundary}"},
                          params={"uploadType": "multipart", "fields": "id"}, content=body)

    def _etag(self, file_id: str, path: str) -> str:
        resp = self._send("GET", f"{DRIVE_API_V2}/files/{file_id}", f"reading {path}'s etag",
                          params={"fields": "etag"})
        if resp.status_code != 200 or not resp.json().get("etag"):
            raise IndexProviderError(f"reading {path}'s etag: {_brief(resp)}")
        return resp.json()["etag"]

    def _media(self, file_id: str, path: str) -> bytes:
        resp = self._send("GET", f"{DRIVE_API}/files/{file_id}", f"reading {path}",
                          params={"alt": "media"})
        if resp.status_code != 200:
            raise IndexProviderError(f"reading {path}: {_brief(resp)}")
        return resp.content

    def _put(self, file_id: str, path: str, data: bytes, etag: str | None) -> str:
        headers = {"Content-Type": "application/octet-stream"}
        if etag is not None:
            headers["If-Match"] = etag
        resp = self._send("PUT", f"{DRIVE_UPLOAD_V2}/files/{file_id}", f"writing {path}",
                          headers=headers, params={"uploadType": "media"}, content=data)
        if resp.status_code == 412:
            raise IndexConflict(f"{path}: etag mismatch")
        if resp.status_code != 200 or not resp.json().get("etag"):
            raise IndexProviderError(f"writing {path}: {_brief(resp)}")
        return resp.json()["etag"]


def _brief(resp: httpx.Response) -> str:
    try:
        error = resp.json()["error"]
        said = f"{error['errors'][0]['reason']}: {error['message']}"
    except (ValueError, KeyError, IndexError, TypeError):
        said = resp.text
    return f"HTTP {resp.status_code} {said[:200]}"
