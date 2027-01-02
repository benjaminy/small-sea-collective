import json
from typing import Optional

import httpx

from .base import SmallSeaStorageAdapter
from small_sea_hub.cloud_errors import (
    CloudValidatorMissingExn,
    absent,
    cas_conflict,
    provider_failure,
)
from small_sea_hub.waiting import send

from .indexed import (
    IndexAbsent,
    IndexConflict,
    IndexProviderError,
    IndexTransportError,
    decode_index,
    encode_index,
    INDEX_PATH,
)

DROPBOX_API = "https://api.dropboxapi.com/2"
DROPBOX_CONTENT = "https://content.dropboxapi.com/2"


class SmallSeaDropboxAdapter(SmallSeaStorageAdapter):
    """Dropbox adapter using app-folder access.

    Path-based API — simpler than Google Drive, no ID mapping needed.
    Conditional writes use the Dropbox `rev` field as the ETag equivalent.
    """

    def __init__(self, access_token: str, folder_prefix: str = ""):
        super().__init__("dropbox")
        self.access_token = access_token
        self.folder_prefix = folder_prefix.strip("/")

    def _make_path(self, path: str) -> str:
        if self.folder_prefix:
            return f"/{self.folder_prefix}/{path}"
        return f"/{path}"

    def _headers(self, extra: dict | None = None) -> dict:
        h = {"Authorization": f"Bearer {self.access_token}"}
        if extra:
            h.update(extra)
        return h

    def download(self, path: str):
        api_arg = json.dumps({"path": self._make_path(path)})
        resp = send(
            "POST", f"{DROPBOX_CONTENT}/files/download",
            headers=self._headers({"Dropbox-API-Arg": api_arg}),
        )

        if resp.status_code == 409:
            try:
                body = resp.json()
                error = body.get("error", {})
                path_error = error.get("path", {}) if error.get(".tag") == "path" else {}
                detail = body.get("error_summary", "Download failed: HTTP 409")
            except (TypeError, ValueError):
                return False, None, provider_failure("Download failed: HTTP 409")
            if path_error.get(".tag") == "not_found":
                return False, None, absent(detail)
            return False, None, provider_failure(detail)

        if resp.status_code != 200:
            return False, None, provider_failure(
                f"Download failed: HTTP {resp.status_code}"
            )

        # Dropbox returns file metadata in the Dropbox-API-Result header
        result_header = resp.headers.get("Dropbox-API-Result", "{}")
        result = json.loads(result_header)
        rev = result.get("rev")
        if not rev:
            raise CloudValidatorMissingExn("Dropbox returned no revision")
        return True, resp.content, rev

    def _upload(
        self,
        path: str,
        data: bytes,
        expected_etag: Optional[str],
        content_type: str = "application/octet-stream",
    ):

        if expected_etag is None:
            mode = {".tag": "overwrite"}
        elif expected_etag == "*":
            mode = {".tag": "add"}
        else:
            mode = {".tag": "update", "update": expected_etag}

        resp = self._upload_request(path, data, mode, strict=expected_etag is not None)

        if resp.status_code == 409:
            body = resp.json()
            error_tag = body.get("error", {}).get(".tag", "")
            if error_tag == "path" and expected_etag == "*":
                return False, None, cas_conflict("File already exists")
            if error_tag == "path":
                reason = body.get("error", {}).get("reason", {}).get(".tag", "")
                if reason == "conflict":
                    return False, None, cas_conflict(
                        "ETag mismatch - object was modified"
                    )
            return False, None, f"Upload failed: {body.get('error_summary', 'unknown')}"

        resp.raise_for_status()
        result = resp.json()
        rev = result.get("rev")
        if not rev:
            raise CloudValidatorMissingExn("Dropbox returned no revision")
        return True, rev, "Object updated successfully"

    def _upload_request(self, path: str, data: bytes, mode: dict, strict: bool) -> httpx.Response:
        api_arg = {
            "path": self._make_path(path),
            "mode": mode,
            "autorename": False,
            "mute": True,
        }
        if strict:
            # Without this, Dropbox reports success for a conditional write whose
            # bytes match the file already there, so two writers who both
            # computed the same new contents would each think they won.
            api_arg["strict_conflict"] = True
        return send(
            "POST", f"{DROPBOX_CONTENT}/files/upload",
            headers=self._headers(
                {
                    "Dropbox-API-Arg": json.dumps(api_arg),
                    "Content-Type": "application/octet-stream",
                }
            ),
            content=data,
        )

    # ---- Raw operations for IndexedStorageAdapter (adapters/indexed.py) ----
    #
    # Dropbox paths are unique and `add` mode refuses an existing path, so the
    # owner reads and writes by path; the index exists for anonymous readers.

    uses_index_for_owner_reads = False

    def _send(self, url: str, what: str, **kwargs) -> httpx.Response:
        try:
            return send("POST", url, timeout=60, **kwargs)
        except httpx.HTTPError as exn:
            raise IndexTransportError(f"{what}: {type(exn).__name__}") from exn

    def _raw_upload(self, path: str, data: bytes, mode: dict) -> dict:
        try:
            resp = self._upload_request(path, data, mode, strict=mode[".tag"] != "overwrite")
        except httpx.HTTPError as exn:
            raise IndexTransportError(f"writing {path}: {type(exn).__name__}") from exn
        if resp.status_code == 409 and "conflict" in _error_summary(resp):
            raise IndexConflict(f"{path}: {_error_summary(resp)}")
        if resp.status_code != 200:
            raise IndexProviderError(f"writing {path}: HTTP {resp.status_code} {_error_summary(resp)}")
        return resp.json()

    def create(self, path: str, data: bytes) -> dict:
        """Create-only; return the index entry for the new file."""
        meta = self._raw_upload(path, data, {".tag": "add"})
        return {"file": meta["id"], "url": self.link(path)}

    def entry_at(self, path: str) -> dict:
        """The index entry for the file already at `path`."""
        resp = self._send(f"{DROPBOX_API}/files/get_metadata", f"reading {path}'s metadata",
                          headers=self._headers(), json={"path": self._make_path(path)})
        if resp.status_code != 200:
            raise IndexProviderError(f"reading {path}'s metadata: HTTP {resp.status_code} {_error_summary(resp)}")
        return {"file": resp.json()["id"], "url": self.link(path)}

    def read(self, path: str) -> tuple[bytes, str]:
        try:
            ok, data, rev = self.download(path)
        except httpx.HTTPError as exn:
            raise IndexTransportError(f"reading {path}: {type(exn).__name__}") from exn
        if not ok:
            if rev.absent:
                raise IndexAbsent(path)
            raise IndexProviderError(str(rev))
        return data, rev

    def update(self, path: str, data: bytes, rev: str) -> str:
        return self._raw_upload(path, data, {".tag": "update", "update": rev})["rev"]

    def overwrite(self, path: str, data: bytes) -> str:
        return self._raw_upload(path, data, {".tag": "overwrite"})["rev"]

    def link(self, path: str) -> str:
        """The file's public link for anonymous download, reusing an existing one.

        Two devices may both find no link and both try to create one; the
        slower gets shared_link_already_exists and reads the other's.
        """
        url = self._listed_link(path)
        if url is None:
            resp = self._send(f"{DROPBOX_API}/sharing/create_shared_link_with_settings",
                              f"linking {path}", headers=self._headers(),
                              json={"path": self._make_path(path),
                                    "settings": {"audience": "public", "access": "viewer"}})
            if resp.status_code == 200:
                url = resp.json()["url"]
            elif resp.status_code == 409 and "shared_link_already_exists" in _error_summary(resp):
                url = self._listed_link(path)
            if url is None:
                raise IndexProviderError(f"linking {path}: HTTP {resp.status_code} {_error_summary(resp)}")
        return url.replace("dl=0", "dl=1")

    def _listed_link(self, path: str) -> str | None:
        resp = self._send(f"{DROPBOX_API}/sharing/list_shared_links", f"listing links for {path}",
                          headers=self._headers(),
                          json={"path": self._make_path(path), "direct_only": True})
        if resp.status_code != 200:
            raise IndexProviderError(f"listing links for {path}: HTTP {resp.status_code} {_error_summary(resp)}")
        links = resp.json().get("links", [])
        return links[0]["url"] if links else None

    def try_writing(self) -> None:
        """Save a small file, for a connection check."""
        self.overwrite("first.txt", b"Small Sea connection check")

    def delete_folder(self) -> None:
        """Delete this adapter's whole folder, such as the one a connection check made."""
        if not self.folder_prefix:
            raise ValueError("refusing to delete everything")
        resp = self._send(f"{DROPBOX_API}/files/delete_v2", f"deleting {self.folder_prefix}",
                          headers=self._headers(), json={"path": f"/{self.folder_prefix}"})
        if resp.status_code != 200 and "not_found" not in _error_summary(resp):
            raise IndexProviderError(f"deleting {self.folder_prefix}: HTTP {resp.status_code} {_error_summary(resp)}")

    def set_up_index(self) -> str:
        """Create the empty index, or find the one already there; return its URL."""
        try:
            return self.create(INDEX_PATH, encode_index({}))["url"]
        except IndexConflict:
            return self.link(INDEX_PATH)

    def read_index(self) -> tuple[dict, str]:
        data, rev = self.read(INDEX_PATH)
        return decode_index(data), rev

    def write_index(self, objects: dict, rev: str) -> None:
        self.update(INDEX_PATH, encode_index(objects), rev)


def _error_summary(resp: httpx.Response) -> str:
    try:
        return resp.json().get("error_summary", resp.text[:200])
    except ValueError:
        return resp.text[:200]
