"""Probe: can a teammate read single files anonymously through direct links?

If anonymous per-file reads work, Alice's latest-link.yaml could carry a
direct link for each bundle it names, and Bob would need only one fixed link
to latest-link.yaml: no account and no app secret.
That depends on what this probe checks for Dropbox file links and Drive
download-by-ID, each read with no credential at all:

- whether the link serves the file's new bytes after the owner replaces it,
  and how soon;
- whether a 2 MB binary file comes back intact;
- what a reader sees after the owner deletes the file, and whether a new file
  at the same path makes the old link work again.

    uv run python Experiments/real_providers/probe_direct_links.py /path/to/providers.toml

It uses the [dropbox] and [gdrive] sections the other probes describe, and
skips a provider whose section is missing.
It creates one ss-links-<random> folder per provider and leaves it behind.
"""

import os
import sys
import time
import tomllib
import uuid

import httpx

import probe_dropbox_reads as dbx
import probe_gdrive_reads as gd

POLL_SECONDS = 60
BIG = os.urandom(2 * 1024 * 1024)


def anonymous_get(url):
    return httpx.get(url, follow_redirects=True, timeout=120)


def describe(resp, expected=None):
    host = resp.url.host
    match = "" if expected is None else ("  bytes MATCH" if resp.content == expected else "  bytes DIFFER")
    headers = {k: resp.headers.get(k) for k in ("content-type", "etag", "cache-control", "age")}
    return f"{resp.status_code} via {host}{match}  {len(resp.content)} bytes  {headers}"


def poll_until(url, expected):
    start = time.monotonic()
    while True:
        resp = anonymous_get(url)
        elapsed = time.monotonic() - start
        if resp.status_code == 200 and resp.content == expected:
            return f"new bytes after {elapsed:.1f}s"
        if elapsed > POLL_SECONDS:
            return f"still not the new bytes after {elapsed:.0f}s: {describe(resp)}"
        time.sleep(1)


def dropbox(section):
    token = dbx.token_for(section)
    folder = f"/ss-links-{uuid.uuid4().hex[:12]}"
    print("folder:", folder)

    def file_link(path):
        resp = httpx.post(
            f"{dbx.API}/sharing/create_shared_link_with_settings",
            headers=dbx.bearer(token),
            json={"path": path, "settings": {"audience": "public", "access": "viewer"}},
            timeout=60,
        )
        if not resp.is_success:
            print("create link for", path, resp.status_code, dbx.summary(resp))
            return None
        return resp.json()["url"].replace("dl=0", "dl=1")

    def delete(path):
        resp = httpx.post(f"{dbx.API}/files/delete_v2", headers=dbx.bearer(token),
                          json={"path": path}, timeout=60)
        print(f"delete {path}:", resp.status_code)

    path = f"{folder}/latest-link.yaml"
    print("upload v1:", dbx.upload(token, path, b"head 1\n", {".tag": "add"}).status_code)
    url = file_link(path)
    if not url:
        return
    print("link:", url)
    print("anonymous read:", describe(anonymous_get(url), b"head 1\n"))
    print("overwrite with v2:", dbx.upload(token, path, b"head 2\n", {".tag": "overwrite"}).status_code)
    print("anonymous poll:", poll_until(url, b"head 2\n"))

    big_path = f"{folder}/bundle.bin"
    print("upload 2 MB bundle:", dbx.upload(token, big_path, BIG, {".tag": "add"}).status_code)
    big_url = file_link(big_path)
    if big_url:
        print("anonymous read of bundle:", describe(anonymous_get(big_url), BIG))

    delete(path)
    print("anonymous read after delete:", describe(anonymous_get(url)))
    print("re-upload at the same path:", dbx.upload(token, path, b"head 3\n", {".tag": "add"}).status_code)
    print("old link after re-upload:", describe(anonymous_get(url), b"head 3\n"))


def gdrive(section):
    token = gd.token_for(section)
    name = f"ss-links-{uuid.uuid4().hex[:12]}"
    resp = httpx.post(f"{gd.API}/files", headers=gd.bearer(token), params={"fields": "id"},
                      json={"name": name, "mimeType": "application/vnd.google-apps.folder"},
                      timeout=60)
    if not resp.is_success:
        print("create folder:", resp.status_code, gd.brief(resp))
        return
    folder = resp.json()["id"]
    print("folder:", name, folder)
    resp = httpx.post(f"{gd.API}/files/{folder}/permissions", headers=gd.bearer(token),
                      json={"type": "anyone", "role": "reader"}, timeout=60)
    print("share folder with anyone who has the link:", resp.status_code)

    def link(file_id):
        return f"https://drive.google.com/uc?export=download&id={file_id}"

    resp = gd.create_file(token, "latest-link.yaml", folder, b"head 1\n")
    file_id = resp.json()["id"]
    url = link(file_id)
    print("link:", url)
    print("anonymous read:", describe(anonymous_get(url), b"head 1\n"))
    print("update with v2:", gd.update_file(token, file_id, b"head 2\n").status_code)
    print("anonymous poll:", poll_until(url, b"head 2\n"))

    resp = gd.create_file(token, "bundle.bin", folder, BIG)
    print("upload 2 MB bundle:", resp.status_code)
    if resp.is_success:
        print("anonymous read of bundle:", describe(anonymous_get(link(resp.json()["id"])), BIG))

    resp = httpx.delete(f"{gd.API}/files/{file_id}", headers=gd.bearer(token), timeout=60)
    print("delete latest-link.yaml:", resp.status_code)
    print("anonymous read after delete:", describe(anonymous_get(url)))
    print("anonymous read of a made-up ID:", describe(anonymous_get(link("1" + "x" * 32))))


def main(config_path):
    config = tomllib.loads(open(config_path).read())
    if "dropbox" in config:
        print("== Dropbox file links ==")
        dropbox(config["dropbox"])
    if "gdrive" in config:
        print("\n== Drive download by ID ==")
        gdrive(config["gdrive"])


if __name__ == "__main__":
    main(*sys.argv[1:])
