"""Probe: can a teammate read a Dropbox folder that its owner shared by link?

The read model must let Bob follow Alice's changes using only what she gave him:
read a file by path inside her shared folder, including files written after she
shared it, and see a replaced file's new bytes.
This probe also checks the conditional writes cod-sync needs.

    uv run python Experiments/real_providers/probe_dropbox_reads.py /path/to/providers.toml

The file needs a [dropbox] section for the owner (Alice):

    [dropbox]
    access_token = "..."      # or client_id, client_secret and refresh_token
    client_id = "..."         # optional: the app key
    client_secret = "..."     # optional: the app secret

With the app key and secret, the probe also tries reading with only the app's
own credentials, as Basic auth.
A Hub couldn't rely on that read even if it works: every installed Hub would
carry the secret, so anyone could extract it and act as the app.
The result shows only how strict Dropbox's check is.

Optionally, add a [dropbox_bob] section with another account's access_token
(or refresh trio) for the same app, to try reading with a non-owner's token.

The probe creates one folder, /ss-probe-<random>, and leaves it behind.
"""

import base64
import json
import sys
import time
import tomllib
import uuid

import httpx

from small_sea_hub.adapters.oauth import refresh_dropbox_token

API = "https://api.dropboxapi.com/2"
CONTENT = "https://content.dropboxapi.com/2"


def token_for(section):
    if section.get("access_token"):
        return section["access_token"]
    token, _ = refresh_dropbox_token(
        section["client_id"], section["client_secret"], section["refresh_token"]
    )
    return token


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def summary(resp):
    try:
        return resp.json().get("error_summary", resp.text[:200])
    except ValueError:
        return resp.text[:200]


def upload(token, path, data, mode):
    arg = {"path": path, "mode": mode, "autorename": False, "mute": True}
    if mode != {".tag": "overwrite"}:
        arg["strict_conflict"] = True
    return httpx.post(
        f"{CONTENT}/files/upload",
        headers={
            **bearer(token),
            "Dropbox-API-Arg": json.dumps(arg),
            "Content-Type": "application/octet-stream",
        },
        content=data,
        timeout=60,
    )


def shared_link_file(url, path, headers):
    """Read one file inside a shared folder link; return (status, bytes or error, metadata)."""
    resp = httpx.post(
        f"{CONTENT}/sharing/get_shared_link_file",
        headers={**headers, "Dropbox-API-Arg": json.dumps({"url": url, "path": path})},
        timeout=60,
    )
    if resp.status_code != 200:
        return resp.status_code, summary(resp), None
    meta = json.loads(resp.headers.get("Dropbox-API-Result", "{}"))
    return 200, resp.content, {k: meta.get(k) for k in ("rev", "content_hash", "server_modified")}


def main(config_path):
    config = tomllib.loads(open(config_path).read())
    alice = config["dropbox"]
    token = token_for(alice)
    readers = {"none": {}, "alice-token": bearer(token)}
    if alice.get("client_id") and alice.get("client_secret"):
        pair = f"{alice['client_id']}:{alice['client_secret']}".encode()
        readers["app-auth"] = {"Authorization": "Basic " + base64.b64encode(pair).decode()}
    if "dropbox_bob" in config:
        readers["bob-token"] = bearer(token_for(config["dropbox_bob"]))

    folder = f"/ss-probe-{uuid.uuid4().hex[:12]}"
    print("folder:", folder)

    resp = upload(token, f"{folder}/a.txt", b"a version 1\n", {".tag": "add"})
    print("upload a.txt:", resp.status_code, "" if resp.is_success else summary(resp))
    rev_a1 = resp.json().get("rev") if resp.is_success else None

    resp = httpx.post(
        f"{API}/sharing/create_shared_link_with_settings",
        headers=bearer(token),
        json={"path": folder, "settings": {"audience": "public", "access": "viewer"}},
        timeout=60,
    )
    print("create shared link:", resp.status_code, "" if resp.is_success else summary(resp))
    if not resp.is_success:
        return
    link = resp.json()["url"]
    print("link:", link)

    resp = upload(token, f"{folder}/b.txt", b"b, written after sharing\n", {".tag": "add"})
    print("upload b.txt after sharing:", resp.status_code, "" if resp.is_success else summary(resp))

    print("\n== Reads through the shared link ==")
    for reader, headers in readers.items():
        for path in ("/a.txt", "/b.txt", "/missing.txt"):
            status, body, meta = shared_link_file(link, path, headers)
            shown = body.decode().strip() if isinstance(body, bytes) else body
            print(f"{reader:12} {path:13} {status}  {shown!r}  {meta or ''}")

    print("\n== Anonymous GET of the folder link with dl=1 ==")
    sep = "&" if "?" in link else "?"
    resp = httpx.get(link.replace("dl=0", "dl=1") if "dl=0" in link else f"{link}{sep}dl=1",
                     follow_redirects=True, timeout=60)
    print(resp.status_code, resp.headers.get("content-type"), len(resp.content), "bytes")

    print("\n== Freshness: replace a.txt, then poll it through the link ==")
    poll_headers = readers.get("app-auth") or readers.get("bob-token") or readers["alice-token"]
    resp = upload(token, f"{folder}/a.txt", b"a version 2\n", {".tag": "overwrite"})
    written = time.monotonic()
    print("overwrite a.txt:", resp.status_code)
    for _ in range(30):
        status, body, meta = shared_link_file(link, "/a.txt", poll_headers)
        elapsed = time.monotonic() - written
        print(f"{elapsed:5.1f}s  {status}  {body!r}  {meta or ''}")
        if body == b"a version 2\n":
            break
        time.sleep(1)

    print("\n== Conditional writes (owner's token) ==")
    resp = upload(token, f"{folder}/a.txt", b"add over existing\n", {".tag": "add"})
    print("add when a.txt exists:", resp.status_code, summary(resp) if not resp.is_success else "SUCCEEDED")
    resp = upload(token, f"{folder}/a.txt", b"stale update\n", {".tag": "update", "update": rev_a1})
    print("update with stale rev:", resp.status_code, summary(resp) if not resp.is_success else "SUCCEEDED")
    resp = upload(token, f"{folder}/c.txt", b"c\n", {".tag": "add"})
    print("add new c.txt:", resp.status_code, "" if resp.is_success else summary(resp))
    if resp.is_success:
        rev_c = resp.json()["rev"]
        resp = upload(token, f"{folder}/c.txt", b"c\n", {".tag": "update", "update": rev_c})
        print("update c.txt with current rev, same bytes:", resp.status_code,
              summary(resp) if not resp.is_success else f"rev {resp.json().get('rev')}")


if __name__ == "__main__":
    main(*sys.argv[1:])
