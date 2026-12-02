"""Probe: does Google Drive offer a compare-and-swap update?

cod-sync replaces latest-link.yaml only if it still holds the version the
writer last read, so that two devices publishing at once can't both win.
probe_gdrive_reads.py found no ETag header on a Drive v3 metadata read, so it
couldn't test If-Match. This probe looks for a validator anywhere Drive
returns one, then tries each precondition it can send.
For each attempt it reports the update's status and what a readback found,
and calls the write landed or refused only when the two agree.

    uv run python Experiments/real_providers/probe_gdrive_cas.py /path/to/providers.toml

It uses the [gdrive] section that probe_gdrive_reads.py describes (run that
probe's --login first). It creates one folder, ss-cas-<random>, in the
account's My Drive and leaves it behind.
"""

import sys
import tomllib
import uuid

import httpx

from probe_gdrive_reads import API, UPLOAD, bearer, brief, create_file, token_for

API_V2 = "https://www.googleapis.com/drive/v2"
UPLOAD_V2 = "https://www.googleapis.com/upload/drive/v2"


def etag_header(resp):
    return resp.headers.get("ETag")


def v2_etag(token, file_id):
    resp = httpx.get(f"{API_V2}/files/{file_id}", headers=bearer(token),
                     params={"fields": "etag"}, timeout=60)
    if resp.status_code != 200:
        return None
    return resp.json().get("etag")


def read_back(token, file_id):
    """Return the file's bytes, or None if the read itself failed."""
    resp = httpx.get(f"{API}/files/{file_id}", headers=bearer(token),
                     params={"alt": "media"}, timeout=60)
    return resp.content if resp.status_code == 200 else None


def update_v3(token, file_id, data, headers):
    return httpx.patch(f"{UPLOAD}/files/{file_id}",
                       headers={**bearer(token), "Content-Type": "application/octet-stream", **headers},
                       params={"uploadType": "media", "fields": "id,version"},
                       content=data, timeout=60)


def update_v2(token, file_id, data, headers):
    return httpx.put(f"{UPLOAD_V2}/files/{file_id}",
                     headers={**bearer(token), "Content-Type": "application/octet-stream", **headers},
                     params={"uploadType": "media"},
                     content=data, timeout=60)


def attempt(label, token, file_id, update, headers, data):
    """Send one conditional update; report its status, the readback, and a verdict.

    The verdict is LANDED only for a 2xx followed by the new bytes, and
    refused only for a 412 followed by the old bytes; anything else,
    including a failed readback, is inconclusive.
    """
    before = read_back(token, file_id)
    resp = update(token, file_id, data, headers)
    after = read_back(token, file_id)
    if after is None:
        readback = "read failed"
    elif after == data:
        readback = "new bytes"
    elif after == before:
        readback = "old bytes"
    else:
        readback = "other bytes"
    if before is not None and resp.is_success and readback == "new bytes":
        verdict = "LANDED"
    elif before is not None and resp.status_code == 412 and readback == "old bytes":
        verdict = "refused"
    else:
        verdict = "INCONCLUSIVE"
    detail = "" if resp.is_success else f" ({brief(resp)})"
    print(f"{label:40} update {resp.status_code}{detail}, readback {readback}: {verdict}")


def main(config_path):
    alice = tomllib.loads(open(config_path).read())["gdrive"]
    token = token_for(alice)

    name = f"ss-cas-{uuid.uuid4().hex[:12]}"
    resp = httpx.post(f"{API}/files", headers=bearer(token), params={"fields": "id"},
                      json={"name": name, "mimeType": "application/vnd.google-apps.folder"},
                      timeout=60)
    print("create folder:", resp.status_code, "" if resp.is_success else brief(resp))
    if not resp.is_success:
        return
    folder = resp.json()["id"]
    resp = create_file(token, "latest-link.yaml", folder, b"head 1\n")
    print("create latest-link.yaml:", resp.status_code, " ETag header:", etag_header(resp))
    file_id = resp.json()["id"]
    print("folder:", name, folder)

    print("\n== Where does Drive return a validator? ==")
    resp = httpx.get(f"{API}/files/{file_id}", headers=bearer(token), params={"fields": "*"}, timeout=60)
    meta = resp.json()
    print("v3 metadata, fields=*:   ETag header:", etag_header(resp))
    print("   version:", meta.get("version"), " headRevisionId:", meta.get("headRevisionId"),
          " md5Checksum:", meta.get("md5Checksum"), " modifiedTime:", meta.get("modifiedTime"))
    resp = httpx.get(f"{API}/files/{file_id}", headers=bearer(token), params={"alt": "media"}, timeout=60)
    print("v3 media download:       ETag header:", etag_header(resp))
    resp = httpx.get(f"{API}/files", headers=bearer(token),
                     params={"q": f"'{folder}' in parents", "fields": "files(id)"}, timeout=60)
    print("v3 list:                 ETag header:", etag_header(resp))
    resp = httpx.get(f"{API_V2}/files/{file_id}", headers=bearer(token), timeout=60)
    print("v2 metadata:            ", resp.status_code, " ETag header:", etag_header(resp),
          " etag field:", resp.json().get("etag") if resp.is_success else brief(resp))

    print("\n== Preconditions on update ==")
    stale = v2_etag(token, file_id)
    resp = update_v3(token, file_id, b"head 2\n", {})
    print("unconditional v3 update to 'head 2':", resp.status_code)
    current = v2_etag(token, file_id)
    print("v2 etag before:", stale, " after:", current)

    attempt("v3, If-Match: \"bogus\"", token, file_id, update_v3,
            {"If-Match": '"bogus"'}, b"v3 bogus\n")
    if stale:
        attempt("v3, If-Match: stale v2 etag", token, file_id, update_v3,
                {"If-Match": stale}, b"v3 stale\n")
    attempt("v3, If-Unmodified-Since: 2000", token, file_id, update_v3,
            {"If-Unmodified-Since": "Sat, 01 Jan 2000 00:00:00 GMT"}, b"v3 old date\n")

    attempt("v2, If-Match: \"bogus\"", token, file_id, update_v2,
            {"If-Match": '"bogus"'}, b"v2 bogus\n")
    if stale:
        attempt("v2, If-Match: stale v2 etag", token, file_id, update_v2,
                {"If-Match": stale}, b"v2 stale\n")
    current = v2_etag(token, file_id)
    if current:
        attempt("v2, If-Match: current v2 etag", token, file_id, update_v2,
                {"If-Match": current}, b"v2 current\n")


if __name__ == "__main__":
    main(*sys.argv[1:])
