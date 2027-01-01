"""A stateful fake of the Dropbox endpoints that the Hub uses, for respx."""

import base64
import hashlib
import itertools
import json
from urllib.parse import parse_qsl, urlsplit

import httpx

from small_sea_hub.adapters.dropbox import DROPBOX_API, DROPBOX_CONTENT
from small_sea_hub.adapters.indexed import INDEX_PATH, decode_index
from small_sea_hub.adapters.oauth import DROPBOX_TOKEN_URL


class FakeDropbox:
    """Files by path, revisions, file IDs and shared links, as the adapter sees them."""

    def __init__(self):
        self.files = {}  # path -> {"id", "data", "rev"}
        self.links = {}  # path -> url
        self.ids = itertools.count(1)
        self.revs = itertools.count(1)
        self.lose_reply_for = set()  # paths whose next upload lands but whose reply is lost
        self.anonymous_hosts = []
        self.refuse_links = False
        self.refuse_uploads = None  # an error summary, such as "path/insufficient_space/.."
        self.account_id = "dbid:alice"  # whoever is signed in to the browser
        self.sign_ins = {}  # refresh token -> account ID
        self.token_requests = []
        self.tokens_down = False

    def install(self, router):
        self.router = router
        router.post(f"{DROPBOX_CONTENT}/files/upload").mock(side_effect=self.upload)
        router.post(f"{DROPBOX_CONTENT}/files/download").mock(side_effect=self.download)
        router.post(f"{DROPBOX_API}/files/get_metadata").mock(side_effect=self.get_metadata)
        router.post(f"{DROPBOX_API}/sharing/list_shared_links").mock(side_effect=self.list_links)
        router.post(f"{DROPBOX_API}/sharing/create_shared_link_with_settings").mock(
            side_effect=self.create_link
        )
        router.post(f"{DROPBOX_API}/files/delete_v2").mock(side_effect=self.delete)
        router.post(DROPBOX_TOKEN_URL).mock(side_effect=self.token)
        router.get(host="www.dropbox.com").mock(side_effect=self.anonymous)
        router.get(host="dl.dropboxusercontent.com").mock(side_effect=self.anonymous)

    @staticmethod
    def conflict(summary):
        return httpx.Response(409, json={"error_summary": summary, "error": {".tag": "path"}})

    def approve(self, address):
        """What the person's browser does with the Manager's address: sign in, allow, come back with a code."""
        asked = dict(parse_qsl(urlsplit(address).query))
        assert asked["response_type"] == "code" and asked["token_access_type"] == "offline"
        assert asked["code_challenge_method"] == "S256" and "client_secret" not in asked
        self.asked = asked
        self.code = f"code{next(self.ids)}"
        return asked["redirect_uri"], {"code": self.code, "state": asked["state"]}

    def token(self, request):
        """Dropbox's answers, as its real token service gave them on January 1, 2027."""
        form = dict(parse_qsl(request.content.decode()))
        self.token_requests.append(form)

        def refuse(error):
            return httpx.Response(400, json={"error": error, "error_description": "no"})

        if self.tokens_down:
            return httpx.Response(503, text="try later")
        if "client_secret" in form:
            return refuse("invalid_client")
        reply = {"access_token": f"access{next(self.ids)}", "token_type": "bearer", "expires_in": 14400}
        if form["grant_type"] == "refresh_token":
            return httpx.Response(200, json=reply) if form["refresh_token"] in self.sign_ins else refuse("invalid_grant")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=")
        if form["code"] != self.code or any(
            form[name] != self.asked[name] for name in ("client_id", "redirect_uri")
        ) or challenge.decode() != self.asked["code_challenge"]:
            return refuse("invalid_grant")
        self.code = None
        refresh = f"refresh{next(self.ids)}"
        self.sign_ins[refresh] = self.account_id
        return httpx.Response(200, json={**reply, "refresh_token": refresh, "account_id": self.account_id})

    def delete(self, request):
        folder = json.loads(request.content)["path"]
        gone = [path for path in self.files if path.startswith(folder + "/")]
        if not gone:
            return self.conflict("path_lookup/not_found/..")
        for path in gone:
            del self.files[path]
        return httpx.Response(200, json={})

    def upload(self, request):
        if self.refuse_uploads:
            return self.conflict(self.refuse_uploads)
        arg = json.loads(request.headers["Dropbox-API-Arg"])
        path, mode = arg["path"], arg["mode"]
        existing = self.files.get(path)
        if mode[".tag"] == "add" and existing is not None:
            return self.conflict("path/conflict/file/..")
        if mode[".tag"] == "update" and (existing is None or existing["rev"] != mode["update"]):
            return self.conflict("path/conflict/file/..")
        file_id = existing["id"] if existing else f"id:{next(self.ids)}"
        self.files[path] = {"id": file_id, "data": request.content, "rev": f"rev{next(self.revs)}"}
        if path in self.lose_reply_for:
            self.lose_reply_for.discard(path)
            raise httpx.ReadTimeout("simulated: the write landed but the reply was lost")
        return httpx.Response(200, json={"id": file_id, "rev": self.files[path]["rev"]})

    def download(self, request):
        path = json.loads(request.headers["Dropbox-API-Arg"])["path"]
        f = self.files.get(path)
        if f is None:
            return httpx.Response(409, json={"error_summary": "path/not_found/",
                                             "error": {".tag": "path", "path": {".tag": "not_found"}}})
        return httpx.Response(200, content=f["data"],
                              headers={"Dropbox-API-Result": json.dumps({"rev": f["rev"]})})

    def get_metadata(self, request):
        return httpx.Response(200, json={"id": self.files[json.loads(request.content)["path"]]["id"]})

    def list_links(self, request):
        path = json.loads(request.content)["path"]
        links = [{"url": self.links[path]}] if path in self.links else []
        return httpx.Response(200, json={"links": links})

    def create_link(self, request):
        path = json.loads(request.content)["path"]
        if self.refuse_links:
            return httpx.Response(403, json={"error_summary": "no_permission/.."})
        if path in self.links:
            return httpx.Response(409, json={"error_summary": "shared_link_already_exists/.."})
        file_id = self.files[path]["id"].removeprefix("id:")
        self.links[path] = f"https://www.dropbox.com/scl/fi/{file_id}/x?dl=0"
        return httpx.Response(200, json={"url": self.links[path]})

    def anonymous(self, request):
        self.anonymous_hosts.append(request.url.host)
        file_id = request.url.path.split("/")[3] if request.url.host == "www.dropbox.com" else \
            request.url.path.strip("/")
        if request.url.host == "www.dropbox.com":
            return httpx.Response(302, headers={"location": f"https://dl.dropboxusercontent.com/{file_id}"})
        for f in self.files.values():
            if f["id"] == f"id:{file_id}":
                return httpx.Response(200, content=f["data"],
                                      headers={"content-type": "application/octet-stream"})
        return httpx.Response(200, content=b"<html>gone</html>", headers={"content-type": "text/html"})

    def index(self, folder):
        return decode_index(self.files[f"/{folder}/{INDEX_PATH}"]["data"])
