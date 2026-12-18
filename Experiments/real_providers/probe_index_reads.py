"""Probe two unknowns in the Hub design for option A (Archive/design-record-dropbox-drive-hub-index/design.md).

1. ETags on anonymous downloads. The Hub notices a teammate's changes by
   comparing etags, and its read-URL path refuses a response without one.
   For a Dropbox file link and a Drive download by ID, this reads one file
   anonymously twice, overwrites it, and reads it again, printing the ETag
   (and other validators) on every redirect hop. It answers: is there an
   ETag, is it the same for the same bytes, and does it change with them?

2. Drive folders created with a generated ID. If the allocation carried IDs
   from files.generateIds, every device's setup could create the same
   folder and index, and the second create would fail harmlessly. This asks
   for two IDs, creates a folder with one, creates it again with the same
   ID, creates a file inside it with the other ID, and creates that again.

    uv run python Experiments/real_providers/probe_index_reads.py /path/to/providers.toml

It uses the [dropbox] and [gdrive] sections the other probes describe, and
skips a provider whose section is missing.
It leaves one ss-etag-<random> folder per provider (and one generated-ID
folder on Drive) behind.
"""

import sys
import time
import tomllib
import uuid

import httpx

import probe_dropbox_reads as dbx
import probe_gdrive_reads as gd

VALIDATORS = ("etag", "last-modified", "content-type", "cache-control")
FOLDER_MIME = "application/vnd.google-apps.folder"


def anonymous_get(url):
    """Follow redirects by hand; return the list of (url, status, validators) and the last response."""
    hops = []
    for _ in range(6):
        resp = httpx.get(url, timeout=60)
        hops.append((resp.url.host, resp.status_code,
                     {k: resp.headers.get(k) for k in VALIDATORS if resp.headers.get(k)}))
        if not resp.has_redirect_location:
            return hops, resp
        url = resp.next_request.url
    return hops, resp


def etag_report(label, url, expected):
    hops, resp = anonymous_get(url)
    for host, status, headers in hops:
        print(f"  {label}: {status} {host} {headers}")
    print(f"  {label}: bytes {'MATCH' if resp.content == expected else 'DIFFER'}")
    return resp.headers.get("etag")


def compare(first, second, third):
    print(f"  final ETag: first read {first!r}, second read {second!r}, after overwrite {third!r}")
    if first is None:
        print("  => no ETag on the final response")
        return
    print(f"  => same bytes, same ETag: {first == second}; new bytes, new ETag: {third != first}")


def dropbox(section):
    token = dbx.token_for(section)
    folder = f"/ss-etag-{uuid.uuid4().hex[:12]}"
    path = f"{folder}/signals.yaml"
    print("folder:", folder)
    print("upload v1:", dbx.upload(token, path, b"count: 1\n", {".tag": "add"}).status_code)
    resp = httpx.post(f"{dbx.API}/sharing/create_shared_link_with_settings", headers=dbx.bearer(token),
                      json={"path": path, "settings": {"audience": "public", "access": "viewer"}},
                      timeout=60)
    if not resp.is_success:
        print("create link:", resp.status_code, dbx.summary(resp))
        return
    url = resp.json()["url"].replace("dl=0", "dl=1")
    first = etag_report("read 1", url, b"count: 1\n")
    second = etag_report("read 2", url, b"count: 1\n")
    print("overwrite with v2:", dbx.upload(token, path, b"count: 2\n", {".tag": "overwrite"}).status_code)
    time.sleep(3)
    third = etag_report("read 3", url, b"count: 2\n")
    compare(first, second, third)


def gdrive(section):
    token = gd.token_for(section)
    auth = gd.bearer(token)
    name = f"ss-etag-{uuid.uuid4().hex[:12]}"
    resp = httpx.post(f"{gd.API}/files", headers=auth, params={"fields": "id"},
                      json={"name": name, "mimeType": FOLDER_MIME}, timeout=60)
    if not resp.is_success:
        print("create folder:", resp.status_code, gd.brief(resp))
        return
    folder = resp.json()["id"]
    print("folder:", name, folder)
    resp = httpx.post(f"{gd.API}/files/{folder}/permissions", headers=auth,
                      json={"type": "anyone", "role": "reader"}, timeout=60)
    print("share folder:", resp.status_code)
    file_id = gd.create_file(token, "signals.yaml", folder, b"count: 1\n").json()["id"]
    url = f"https://drive.google.com/uc?export=download&id={file_id}"
    first = etag_report("read 1", url, b"count: 1\n")
    second = etag_report("read 2", url, b"count: 1\n")
    print("update:", gd.update_file(token, file_id, b"count: 2\n").status_code)
    time.sleep(3)
    third = etag_report("read 3", url, b"count: 2\n")
    compare(first, second, third)

    print("\n== Drive: a folder created with a generated ID ==")
    resp = httpx.get(f"{gd.API}/files/generateIds", headers=auth,
                     params={"count": 2, "space": "drive"}, timeout=60)
    print("generateIds:", resp.status_code, "" if resp.is_success else gd.brief(resp))
    if not resp.is_success:
        return
    folder_id, index_id = resp.json()["ids"]
    meta = {"id": folder_id, "name": f"ss-genid-{uuid.uuid4().hex[:12]}", "mimeType": FOLDER_MIME}
    for attempt in ("first", "second"):
        resp = httpx.post(f"{gd.API}/files", headers=auth, params={"fields": "id"}, json=meta, timeout=60)
        got = resp.json().get("id") if resp.is_success else gd.brief(resp)
        print(f"create folder with the generated ID, {attempt} time: {resp.status_code} {got}")
    for attempt in ("first", "second"):
        resp = gd.create_file(token, "link-index.yaml", folder_id, b"version: 1\nobjects: {}\n", file_id=index_id)
        got = resp.json().get("id") if resp.is_success else gd.brief(resp)
        print(f"create index with the generated ID in that folder, {attempt} time: {resp.status_code} {got}")


def main(config_path):
    config = tomllib.loads(open(config_path).read())
    if "dropbox" in config:
        print("== Dropbox file link: ETags ==")
        dropbox(config["dropbox"])
    if "gdrive" in config:
        print("\n== Drive download by ID: ETags ==")
        gdrive(config["gdrive"])


if __name__ == "__main__":
    main(*sys.argv[1:])
