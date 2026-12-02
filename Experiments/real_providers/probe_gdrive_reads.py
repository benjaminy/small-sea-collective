"""Probe: can a teammate read a Google Drive folder that its owner shared by link?

The read model must let Bob follow Alice's changes using only what she gave him:
find a file by name inside her shared folder, including files written after she
shared it, and see a replaced file's new bytes.
This probe also checks the conditional writes cod-sync needs.

Drive never lets anyone share the hidden appDataFolder that the Hub's adapter
uses today, so this probe writes to an ordinary folder the app creates,
which the drive.file scope allows.

    uv run python Experiments/real_providers/probe_gdrive_reads.py /path/to/providers.toml

The file needs a [gdrive] section for the owner (Alice):

    [gdrive]
    client_id = "..."         # a "Desktop app" OAuth client
    client_secret = "..."
    refresh_token = "..."     # from --login, below; or give access_token instead
    api_key = "..."           # a Google Cloud API key with the Drive API enabled

To get the refresh token, run the probe with --login and sign in as Alice
in the browser window it opens:

    uv run python Experiments/real_providers/probe_gdrive_reads.py /path/to/providers.toml --login

The login asks only for the drive.file scope, which reaches the files this app
creates or opens, and prints a refresh token to paste into the section.

and, optionally, a [gdrive_bob] section with another account's drive.file
access_token (or refresh trio), to try reading with a non-owner's token.

The probe creates one folder, ss-probe-<random>, in Alice's My Drive and leaves it behind.
"""

import base64
import hashlib
import http.server
import json
import secrets
import sys
import urllib.parse
import webbrowser
import time
import tomllib
import uuid

import httpx

from small_sea_hub.adapters.oauth import refresh_google_token

API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3"
BOUNDARY = "ss_probe_boundary"
SCOPE = "https://www.googleapis.com/auth/drive.file"


def login(section):
    """Run Google's installed-app sign-in (loopback redirect with PKCE); print the refresh token."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    received = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            received.update({k: v[0] for k, v in query.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Signed in. You can close this window.\n")

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    redirect_uri = f"http://127.0.0.1:{server.server_port}"
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": section["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    })
    print("Opening the browser to sign in; if it doesn't open, visit:\n" + url)
    webbrowser.open(url)
    while "code" not in received and "error" not in received:
        server.handle_request()
    server.server_close()
    if received.get("state") != state or "code" not in received:
        sys.exit(f"sign-in failed: {received}")
    resp = httpx.post("https://oauth2.googleapis.com/token", data={
        "client_id": section["client_id"],
        "client_secret": section["client_secret"],
        "code": received["code"],
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }, timeout=60)
    if not resp.is_success:
        sys.exit(f"token exchange failed: {resp.status_code} {resp.text}")
    body = resp.json()
    print("granted scope:", body.get("scope"))
    print("refresh_token =", json.dumps(body.get("refresh_token")))


def token_for(section):
    if section.get("access_token"):
        return section["access_token"]
    token, _ = refresh_google_token(
        section["client_id"], section["client_secret"], section["refresh_token"]
    )
    return token


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def brief(resp):
    try:
        return resp.json().get("error", {}).get("message", resp.text[:200])
    except ValueError:
        return resp.text[:200]


def create_file(token, name, parent, data, file_id=None):
    metadata = {"name": name, "parents": [parent]}
    if file_id:
        metadata["id"] = file_id
    body = (
        f"--{BOUNDARY}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
        f"{json.dumps(metadata)}\r\n--{BOUNDARY}\r\n"
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode() + data + f"\r\n--{BOUNDARY}--".encode()
    return httpx.post(
        f"{UPLOAD}/files",
        headers={**bearer(token), "Content-Type": f"multipart/related; boundary={BOUNDARY}"},
        params={"uploadType": "multipart", "fields": "id,version,resourceKey"},
        content=body,
        timeout=60,
    )


def update_file(token, file_id, data, if_match=None):
    headers = {**bearer(token), "Content-Type": "application/octet-stream"}
    if if_match:
        headers["If-Match"] = if_match
    return httpx.patch(
        f"{UPLOAD}/files/{file_id}",
        headers=headers,
        params={"uploadType": "media", "fields": "id,version"},
        content=data,
        timeout=60,
    )


def etag_of(token, file_id):
    resp = httpx.get(f"{API}/files/{file_id}", headers=bearer(token),
                     params={"fields": "id,version"}, timeout=60)
    return resp.headers.get("ETag"), resp.json().get("version")


def find_and_read(name, folder, auth, resource_keys=None):
    """Find a file by name in the folder, then download it; return a printable result."""
    params = dict(auth.get("params", {}))
    headers = dict(auth.get("headers", {}))
    if resource_keys:
        headers["X-Goog-Drive-Resource-Keys"] = resource_keys
    resp = httpx.get(
        f"{API}/files",
        headers=headers,
        params={**params, "q": f"'{folder}' in parents and name = '{name}' and trashed = false",
                "fields": "files(id,version,md5Checksum,resourceKey)"},
        timeout=60,
    )
    if resp.status_code != 200:
        return f"list {resp.status_code}: {brief(resp)}"
    files = resp.json().get("files", [])
    if not files:
        return "list 200: no match"
    found = files[0]
    resp = httpx.get(f"{API}/files/{found['id']}", headers=headers,
                     params={**params, "alt": "media"}, timeout=60)
    content = resp.content.decode().strip() if resp.status_code == 200 else brief(resp)
    return f"list 200 ({len(files)} match), get {resp.status_code}: {content!r}  version={found.get('version')}"


def main(config_path, option=None):
    config = tomllib.loads(open(config_path).read())
    alice = config["gdrive"]
    if option == "--login":
        login(alice)
        return
    token = token_for(alice)
    readers = {
        "none": {},
        "api-key": {"params": {"key": alice["api_key"]}},
        "alice-token": {"headers": bearer(token)},
    }
    if "gdrive_bob" in config:
        readers["bob-token"] = {"headers": bearer(token_for(config["gdrive_bob"]))}

    name = f"ss-probe-{uuid.uuid4().hex[:12]}"
    resp = httpx.post(f"{API}/files", headers=bearer(token),
                      params={"fields": "id,resourceKey"},
                      json={"name": name, "mimeType": "application/vnd.google-apps.folder"},
                      timeout=60)
    print("create folder:", resp.status_code, "" if resp.is_success else brief(resp))
    if not resp.is_success:
        return
    folder = resp.json()["id"]
    print("folder:", name, folder)

    resp = create_file(token, "a.txt", folder, b"a version 1\n")
    print("create a.txt:", resp.status_code, "" if resp.is_success else brief(resp))
    a_id = resp.json()["id"]

    resp = httpx.post(f"{API}/files/{folder}/permissions", headers=bearer(token),
                      json={"type": "anyone", "role": "reader"}, timeout=60)
    print("share folder with anyone who has the link:", resp.status_code, "" if resp.is_success else brief(resp))

    resp = create_file(token, "b.txt", folder, b"b, written after sharing\n")
    print("create b.txt after sharing:", resp.status_code)

    resp = httpx.get(f"{API}/files/{folder}", headers=bearer(token),
                     params={"fields": "id,resourceKey,webViewLink"}, timeout=60)
    folder_key = resp.json().get("resourceKey")
    print("folder resourceKey:", folder_key, " link:", resp.json().get("webViewLink"))
    keys = f"{folder}/{folder_key}" if folder_key else None

    print("\n== Find by name and read ==")
    for reader, auth in readers.items():
        for fname in ("a.txt", "b.txt", "missing.txt"):
            print(f"{reader:12} {fname:12} {find_and_read(fname, folder, auth)}")
        if keys:
            print(f"{reader:12} {'b.txt +key':12} {find_and_read('b.txt', folder, auth, keys)}")

    print("\n== Anonymous download by file ID, no key ==")
    resp = httpx.get("https://drive.google.com/uc", params={"export": "download", "id": a_id},
                     follow_redirects=True, timeout=60)
    print(resp.status_code, resp.headers.get("content-type"), resp.content[:40])

    print("\n== Freshness: replace a.txt, then poll it with the API key ==")
    resp = update_file(token, a_id, b"a version 2\n")
    written = time.monotonic()
    print("update a.txt:", resp.status_code)
    for _ in range(30):
        result = find_and_read("a.txt", folder, readers["api-key"])
        print(f"{time.monotonic() - written:5.1f}s  {result}")
        if "a version 2" in result:
            break
        time.sleep(1)

    print("\n== Conditional writes (owner's token) ==")
    old_etag, old_version = etag_of(token, a_id)
    print("a.txt ETag header:", old_etag, " version:", old_version)
    resp = update_file(token, a_id, b"a version 3\n")
    print("unconditional update:", resp.status_code)
    if old_etag:
        resp = update_file(token, a_id, b"stale update\n", if_match=old_etag)
        print("update with stale If-Match:", resp.status_code, brief(resp) if not resp.is_success else "SUCCEEDED")
        new_etag, _ = etag_of(token, a_id)
        resp = update_file(token, a_id, b"a version 4\n", if_match=new_etag)
        print("update with current If-Match:", resp.status_code, brief(resp) if not resp.is_success else "succeeded")

    resp = create_file(token, "a.txt", folder, b"second a.txt\n")
    print("create a second a.txt in the same folder:", resp.status_code,
          "SUCCEEDED (names are not unique)" if resp.is_success else brief(resp))

    resp = httpx.get(f"{API}/files/generateIds", headers=bearer(token),
                     params={"count": 1, "space": "drive", "type": "files"}, timeout=60)
    print("generateIds:", resp.status_code, "" if resp.is_success else brief(resp))
    if resp.is_success:
        fixed_id = resp.json()["ids"][0]
        first = create_file(token, "c.txt", folder, b"c first\n", file_id=fixed_id)
        second = create_file(token, "c.txt", folder, b"c second\n", file_id=fixed_id)
        print("create with a generated ID:", first.status_code,
              "" if first.is_success else brief(first))
        print("create again with the same ID:", second.status_code,
              brief(second) if not second.is_success else "SUCCEEDED")


if __name__ == "__main__":
    main(*sys.argv[1:])
