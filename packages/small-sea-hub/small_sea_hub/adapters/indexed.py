"""A per-berth path index for providers that serve objects only through per-object URLs.

On Dropbox and Google Drive a teammate can read an object anonymously
only through a URL the provider assigned to that object, so the owner's Hub
keeps link-index.yaml in the berth, mapping each path to its URL, and the
storage announcement carries the index's own URL. A teammate's Hub looks
paths up in the index. See Archive/design-record-dropbox-drive-hub-index/design.md
and Documentation/dropbox-drive-hub-design.md.

IndexedStorageAdapter is the owner's side, over a raw provider adapter.
IndexReader is the reader's side, with no credentials.
"""

import hashlib
import posixpath
import threading
import time
from urllib.parse import urlsplit

import httpx
import yaml

from small_sea_hub.cloud_errors import (
    CloudMaterializationFailedExn,
    absent,
    cas_conflict,
    never_applied,
    outcome_unknown,
    provider_failure,
)

from .base import SmallSeaStorageAdapter

INDEX_PATH = "link-index.yaml"
MAX_INDEX_ATTEMPTS = 10
MAX_REDIRECTS = 5

#: Protocols whose announced read URL is an index, with the hosts a reader may
#: fetch from (or their subdomains), on every redirect.
INDEX_READ_HOSTS = {
    "dropbox": ("dropbox.com", "dropboxusercontent.com"),
    "gdrive": ("drive.google.com", "drive.usercontent.google.com"),
}


def read_route_kind(protocol: str) -> str:
    """What an announced read URL means for this protocol.

    "index": look the path up in the index at that URL.
    "base": append the path to that URL (R2).
    """
    return "index" if protocol in INDEX_READ_HOSTS else "base"


class IndexConflict(Exception):
    """A create found the path taken, or a compare-and-swap lost."""


class IndexAbsent(Exception):
    """The provider definitely has nothing at this path."""


class IndexProviderError(Exception):
    """The provider refused or failed the request."""


class IndexTransportError(Exception):
    """The request may or may not have reached the provider."""


def encode_index(objects: dict) -> bytes:
    return yaml.safe_dump({"version": 1, "objects": objects}, sort_keys=True).encode()


def decode_index(data: bytes) -> dict:
    """The index's entries, path -> {"file": provider ID, "url": anonymous URL}.

    A teammate wrote the index a reader decodes, so every entry is checked.
    """
    try:
        doc = yaml.safe_load(data)
    except (yaml.YAMLError, ValueError) as exn:
        # PyYAML raises ValueError for some values it can't build, like 2026-02-31.
        raise IndexProviderError("link-index.yaml is not YAML") from exn
    if not isinstance(doc, dict) or doc.get("version") != 1 or not isinstance(doc.get("objects"), dict):
        raise IndexProviderError("link-index.yaml is malformed")
    for path, entry in doc["objects"].items():
        if not (isinstance(path, str) and isinstance(entry, dict)
                and isinstance(entry.get("file"), str) and isinstance(entry.get("url"), str)):
            raise IndexProviderError(f"link-index.yaml has a malformed entry for {path!r}")
    return doc["objects"]


def is_index_path(path: str) -> bool:
    """Whether `path` names the index, as the provider would resolve it.

    Dropbox paths are case-insensitive, so the comparison is too.
    """
    return posixpath.normpath(path.lstrip("/")).casefold() == INDEX_PATH.casefold()


class IndexedStorageAdapter(SmallSeaStorageAdapter):
    """The owner's side of an indexed berth, over a raw Dropbox or Drive adapter.

    On Drive (`raw.uses_index_for_owner_reads`), names aren't unique, so the
    owner finds every object through the index too. A create makes a new file
    and then adds its entry with compare-and-swap; if another device's entry
    for the path got there first, this device deletes its own file and
    reports a conflict.

    On Dropbox, the raw adapter reads and writes by path (Dropbox paths are
    unique). Every create follows three steps, so that a Hub that stops
    partway never leaves a file the owner can read and teammates can't:

    1. create an empty file in create-only mode, or find the one already there;
    2. make sure the index names whatever file is at the path;
    3. write the bytes with a compare-and-swap on the empty file.

    An empty file therefore means "created but not yet written": downloads
    report it absent, the next create finishes it, and no caller may upload
    zero bytes.

    `cache` is a dict the backend keeps for this allocation across adapters;
    it holds the last index this Hub read.
    """

    def __init__(self, raw, cache: dict):
        super().__init__(raw.bucket_name)
        self.raw = raw
        self.cache = cache

    def materialize(self):
        return self.raw.materialize()

    def _timing_name(self) -> str:
        return f"indexed {self.raw._timing_name()}"

    def enable_public_reads(self) -> str:
        """Create the berth's index if it isn't there yet; return its anonymous URL.

        Idempotent: the index's name (Dropbox) or ID (Drive) is fixed, so a
        second device, or a second run, finds the same file and the same URL.
        """
        try:
            return self.raw.set_up_index()
        except (IndexProviderError, IndexTransportError, IndexConflict) as exn:
            raise CloudMaterializationFailedExn("CreateLinkIndex") from exn

    def _entry(self, path: str) -> dict:
        """The index's entry for `path` (Drive), refreshing the cached index on a miss."""
        if path not in self.cache.get("objects", {}):
            self.cache["objects"], _ = self.raw.read_index()
        if path not in self.cache["objects"]:
            raise IndexAbsent(path)
        return self.cache["objects"][path]

    def _read(self, path: str):
        if self.raw.uses_index_for_owner_reads:
            return self.raw.read(path, self._entry(path))
        return self.raw.read(path)

    def _update(self, path: str, data: bytes, etag: str) -> str:
        if self.raw.uses_index_for_owner_reads:
            return self.raw.update(path, self._entry(path), data, etag)
        return self.raw.update(path, data, etag)

    def _download(self, path: str):
        try:
            data, etag = self._read(path)
        except IndexAbsent:
            return False, None, absent(f"{path}: not found")
        except (IndexProviderError, IndexTransportError) as exn:
            return False, None, provider_failure(f"{path}: {exn}")
        if not data:
            return False, None, absent(f"{path}: created but not yet written")
        return True, data, etag

    def _upload(self, path, data, expected_etag, content_type="application/octet-stream"):
        if not data:
            raise ValueError("an indexed berth refuses zero-byte uploads")
        if is_index_path(path):
            return False, None, never_applied(f"{path}: reserved for the berth's index")
        try:
            if expected_etag == "*":
                return True, self._create(path, data), "Object created"
            if expected_etag is not None:
                return True, self._update(path, data, expected_etag), "Object updated"
            return True, self._overwrite(path, data), "Object written"
        except IndexConflict as exn:
            return False, None, cas_conflict(str(exn))
        except IndexAbsent:
            return False, None, cas_conflict(f"{path} does not exist")
        except (IndexProviderError, IndexTransportError) as exn:
            # A create may have stopped after its empty file or its index
            # entry; either is safe to finish later, but whether anything
            # landed is unknown here.
            return False, None, outcome_unknown(f"{path}: {exn}")

    def _create(self, path: str, data: bytes) -> str:
        if self.raw.uses_index_for_owner_reads:
            entry, etag = self.raw.create_new(path, data)
            self._add_entries({path: entry})
            return etag
        try:
            entry = self.raw.create(path, b"")
        except IndexConflict:
            entry = self.raw.entry_at(path)
        self._add_entries({path: entry})
        current, etag = self.raw.read(path)
        if current:
            raise IndexConflict(f"{path}: another device created it first")
        return self.raw.update(path, data, etag)

    def _overwrite(self, path: str, data: bytes) -> str:
        if self.raw.uses_index_for_owner_reads:
            try:
                return self.raw.overwrite(path, self._entry(path), data)
            except IndexAbsent:
                pass
            try:
                return self._create(path, data)
            except IndexConflict:
                return self.raw.overwrite(path, self._entry(path), data)
        if path in self.cache.get("objects", {}):
            return self.raw.overwrite(path, data)
        try:
            return self._create(path, data)
        except IndexConflict:
            return self.raw.overwrite(path, data)

    def _add_entries(self, entries: dict) -> None:
        for _ in range(MAX_INDEX_ATTEMPTS):
            objects, etag = self.raw.read_index()
            self.cache["objects"] = objects
            ours = [p for p in entries if objects.get(p, {}).get("file") == entries[p]["file"]]
            if len(ours) == len(entries):
                return  # already there, perhaps from a write whose reply we lost
            taken = [p for p in entries if p in objects and p not in ours]
            if taken and self.raw.uses_index_for_owner_reads:
                # Another device's create won; nothing names our files.
                for p in taken:
                    self.raw.discard(p, entries[p])
                raise IndexConflict(f"{', '.join(taken)}: another device created it first")
            if taken:
                # Dropbox paths are unique, so the index naming another file
                # at a path means the index and the folder disagree.
                raise IndexProviderError(f"the index names another file at {', '.join(taken)}")
            try:
                self.raw.write_index({**objects, **entries}, etag)
            except (IndexConflict, IndexTransportError):
                continue  # read the index again to learn whether our entries are there
            self.cache["objects"] = {**objects, **entries}
            return
        raise IndexProviderError(f"{', '.join(entries)}: gave up adding the index entries")


class IndexReader:
    """A teammate's indexed berth, read anonymously by path.

    A path missing from the cached index means different things depending on
    why the caller asked. With `expect_present` (a link or bundle that a head
    names), the reader fetches the index again and keeps trying for up to
    `evidence_wait` seconds. Without it (a head or signals.yaml that may not
    exist), it reports the path absent and fetches the index again at most
    once per `poll_refresh` seconds.

    The backend keeps one reader per index URL, so a new route starts with no
    cached entries.
    """

    def __init__(self, index_url: str, allowed_hosts, *, poll_refresh: float = 10.0,
                 evidence_wait: float = 90.0, now=time.monotonic, sleep=time.sleep):
        self.index_url = index_url
        self.allowed_hosts = allowed_hosts
        self.poll_refresh = poll_refresh
        self.evidence_wait = evidence_wait
        self._now = now
        self._sleep = sleep
        self._lock = threading.Lock()
        self.objects = None
        self.fetched_at = None

    def download(self, path: str, expect_present: bool = False):
        try:
            entry = self._lookup(path, expect_present)
            if entry is None:
                return False, None, absent(f"{path}: not in the index")
            resp = self._fetch(entry["url"], path)
        except (IndexProviderError, IndexTransportError) as exn:
            return False, None, provider_failure(str(exn))
        if not resp.content:
            return False, None, absent(f"{path}: created but not yet written")
        return True, resp.content, _etag(resp)

    def _lookup(self, path: str, expect_present: bool):
        # The lock guards only the cached index, never a fetch or a sleep, so
        # a long wait for one path doesn't hold up reads of others.
        with self._lock:
            objects, fetched_at = self.objects, self.fetched_at
        refreshed = False
        if objects is None or (
            path not in objects and not expect_present
            and self._now() - fetched_at >= self.poll_refresh
        ):
            objects = self._refresh()
            refreshed = True
        if path not in objects and expect_present:
            deadline = self._now() + self.evidence_wait
            if not refreshed:
                objects = self._refresh()
            while path not in objects and self._now() < deadline:
                self._sleep(1)
                objects = self._refresh()
        return objects.get(path)

    def _refresh(self) -> dict:
        fetched = decode_index(self._fetch(self.index_url, INDEX_PATH).content)
        # Index entries are only ever added, so a fetch can only add to what
        # this reader knows. Merging, rather than replacing, keeps a fetch
        # that started earlier but finished later from forgetting entries.
        with self._lock:
            self.objects = {**(self.objects or {}), **fetched}
            self.fetched_at = self._now()
            return self.objects

    def _check_host(self, url) -> None:
        try:
            parts = urlsplit(str(url))
            host = parts.hostname or ""
        except ValueError as exn:
            raise IndexProviderError(f"refusing to read from a malformed URL: {exn}") from exn
        if parts.scheme != "https" or not any(host == h or host.endswith("." + h) for h in self.allowed_hosts):
            raise IndexProviderError(f"refusing to read from {parts.scheme}://{host}")

    def _fetch(self, url, name: str) -> httpx.Response:
        # Follow redirects one at a time, checking each destination before
        # sending anything to it.
        for _ in range(MAX_REDIRECTS + 1):
            self._check_host(url)
            try:
                resp = httpx.get(url, timeout=30, follow_redirects=False)
            except (httpx.InvalidURL, UnicodeError) as exn:
                raise IndexProviderError(f"{name}: malformed URL: {exn}") from exn
            except httpx.HTTPError as exn:
                raise IndexTransportError(f"{name}: {type(exn).__name__}") from exn
            if not resp.is_redirect:
                break
            if not resp.has_redirect_location:
                raise IndexProviderError(f"{name}: HTTP {resp.status_code} without a usable Location")
            try:
                url = resp.next_request.url
            except (httpx.InvalidURL, ValueError) as exn:  # UnicodeError is a ValueError
                raise IndexProviderError(f"{name}: malformed redirect: {exn}") from exn
        else:
            raise IndexProviderError(f"{name}: more than {MAX_REDIRECTS} redirects")
        # The index names this object, so an HTML page is an error, not an
        # absence (Dropbox serves one for a dead link).
        if resp.status_code != 200 or resp.headers.get("content-type", "").startswith("text/html"):
            raise IndexProviderError(f"{name}: HTTP {resp.status_code} {resp.headers.get('content-type')}")
        return resp


def _etag(resp: httpx.Response) -> str:
    """The response's ETag, or a hash of its bytes when it has none.

    Readers use etags only to notice change and never send them back to the
    provider, so a content hash serves until a probe shows whether these
    providers return a stable ETag on anonymous downloads.
    """
    etag = (resp.headers.get("etag") or "").strip().removeprefix("W/").strip('"')
    return etag or "sha256-" + hashlib.sha256(resp.content).hexdigest()
