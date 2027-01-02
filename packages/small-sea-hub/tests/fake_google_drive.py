"""A stateful fake of the Google Drive endpoints the indexed Drive adapter uses, for respx.

Files have IDs, a parent, bytes and an etag. Creates may name a generated ID,
and a second create with the same ID gets 409, as the probe found. A folder
shared with "anyone" lets anonymous downloads of its files through, by way
of one redirect, as Drive does.
"""

import itertools
import json
import re

import httpx

from fake_sign_in import FakeSignIn
from small_sea_hub.adapters.gdrive import (
    DRIVE_API,
    DRIVE_API_V2,
    DRIVE_UPLOAD,
    DRIVE_UPLOAD_V2,
    FOLDER_MIME,
)
from small_sea_hub.adapters.oauth import GOOGLE_TOKEN_URL


class FakeDrive(FakeSignIn):
    account_id = "perm-alice"
    client_secret = "not-so-secret"
    expires_in = 3599
    scope = "https://www.googleapis.com/auth/drive.file"  # what the person allowed

    def __init__(self):
        super().__init__()
        self.files = {}  # id -> {"name", "mimeType", "parents", "data", "etag", "trashed"}
        self.shared = set()  # folder IDs shared with anyone
        self.etags = itertools.count(1)
        self.lose_reply_for = set()  # file IDs whose next PUT lands but whose reply is lost
        self.anonymous_hosts = []
        self.refused_ids = []  # IDs a create named that already existed
        self.full = False
        self.refuse_sharing = False

    def install(self, router):
        self.router = router
        router.post(GOOGLE_TOKEN_URL).mock(side_effect=self.token)
        router.route(host="www.googleapis.com").mock(side_effect=self.api)
        router.get(host="drive.google.com").mock(side_effect=self.anonymous)
        router.get(host="drive.usercontent.google.com").mock(side_effect=self.anonymous)

    def check_asked(self, asked):
        assert asked["scope"] == "https://www.googleapis.com/auth/drive.file"
        assert asked["access_type"] == "offline" and "consent" in asked["prompt"]

    def signed_in(self):
        return {"scope": self.scope}

    # ---- Helpers for tests ----

    def files_in(self, folder_id):
        return {i: f for i, f in self.files.items() if folder_id in f["parents"]}

    # ---- The API ----

    def _new(self, file_id, name, mime, parents, data):
        if file_id is None:
            file_id = f"file{next(self.ids)}"
        elif file_id in self.files:
            self.refused_ids.append(file_id)
            return httpx.Response(409, json={"error": {"message": "A file already exists with the provided ID."}})
        self.files[file_id] = {"name": name, "mimeType": mime, "parents": parents,
                               "data": data, "etag": f'"e{next(self.etags)}"', "trashed": False}
        return httpx.Response(200, json={"id": file_id})

    def api(self, request):
        url, method = request.url, request.method
        path = url.path
        if path == "/drive/v3/about":
            return httpx.Response(200, json={"user": {"permissionId": self.account_id}})
        if path == "/drive/v3/files/generateIds":
            count = int(url.params["count"])
            return httpx.Response(200, json={"ids": [f"gen{next(self.ids)}" for _ in range(count)]})
        if method == "POST" and path == "/drive/v3/files":
            meta = json.loads(request.content)
            return self._new(meta.get("id"), meta["name"], meta.get("mimeType"), meta.get("parents", []), b"")
        if method == "POST" and path == "/upload/drive/v3/files":
            if self.full:
                return httpx.Response(403, json={"error": {
                    "code": 403, "message": "The user's Drive storage quota has been exceeded.",
                    "errors": [{"domain": "global", "reason": "storageQuotaExceeded"}]}})
            meta, data = _parse_multipart(request)
            if not any(p in self.files for p in meta["parents"]):
                return httpx.Response(404, json={"error": {"message": "parent not found"}})
            return self._new(meta.get("id"), meta["name"], "application/octet-stream", meta["parents"], data)
        m = re.fullmatch(r"/drive/v3/files/([^/]+)/permissions", path)
        if m and method == "POST":
            if m.group(1) not in self.files:
                return httpx.Response(404)
            if self.refuse_sharing:
                return httpx.Response(403, json={"error": {"message": "sharing outside is off"}})
            self.shared.add(m.group(1))
            return httpx.Response(200, json={"id": "anyoneWithLink"})
        m = re.fullmatch(r"/(drive|upload/drive)/(v2|v3)/files/([^/]+)", path)
        if not m:
            return httpx.Response(400, json={"error": f"the fake doesn't serve {method} {path}"})
        f = self.files.get(m.group(3))
        if f is None or f["trashed"]:
            return httpx.Response(404, json={"error": {"message": "File not found"}})
        if method == "DELETE":
            for file_id in [m.group(3), *self.files_in(m.group(3))]:
                del self.files[file_id]
            return httpx.Response(204)
        if method == "GET" and m.group(2) == "v2":
            return httpx.Response(200, json={"etag": f["etag"]})
        if method == "GET" and url.params.get("alt") == "media":
            return httpx.Response(200, content=f["data"])
        if method == "GET":
            return httpx.Response(200, json={"id": m.group(3), "name": f["name"], "mimeType": f["mimeType"],
                                             "parents": f["parents"], "trashed": f["trashed"]})
        if method == "PUT" and m.group(1) == "upload/drive" and m.group(2) == "v2":
            expected = request.headers.get("if-match")
            if expected is not None and expected != f["etag"]:
                return httpx.Response(412)
            f["data"], f["etag"] = request.content, f'"e{next(self.etags)}"'
            if m.group(3) in self.lose_reply_for:
                self.lose_reply_for.discard(m.group(3))
                raise httpx.ReadTimeout("simulated: the write landed but the reply was lost")
            return httpx.Response(200, json={"etag": f["etag"]})
        return httpx.Response(400, json={"error": f"the fake doesn't serve {method} {path}"})

    def anonymous(self, request):
        self.anonymous_hosts.append(request.url.host)
        file_id = request.url.params.get("id")
        if request.url.host == "drive.google.com":
            return httpx.Response(303, headers={
                "location": f"https://drive.usercontent.google.com/download?id={file_id}"})
        f = self.files.get(file_id)
        if f is None or not any(p in self.shared for p in f["parents"]):
            return httpx.Response(404, content=b"<html>not found</html>", headers={"content-type": "text/html"})
        return httpx.Response(200, content=f["data"], headers={"content-type": "application/octet-stream"})


def _parse_multipart(request):
    boundary = re.search(r"boundary=(\S+)", request.headers["content-type"]).group(1).encode()
    parts = request.content.split(b"--" + boundary)
    meta = json.loads(parts[1].split(b"\r\n\r\n", 1)[1].rstrip(b"\r\n"))
    data = parts[2].split(b"\r\n\r\n", 1)[1]
    return meta, data[:-2] if data.endswith(b"\r\n") else data
