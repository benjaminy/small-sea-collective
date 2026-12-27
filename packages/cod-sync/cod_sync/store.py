"""Bundle stores: dumb, truthful byte transports.

A store reads and writes opaque link bytes and bundle files. It does not parse
YAML, know Git semantics, or interpret a link's contents. Its whole
responsibility is to move bytes and report accurately what happened, because
every safety property above it rests on one distinction: an object that is
exactly missing versus a read that failed for any other reason.

Object naming inside a store:

    latest-link.yaml    the current head of the chain, the serialization point
    L-{link_uid}.yaml   an archived link, written once and never replaced
    B-{bundle_uid}.bundle   a bundle, written once and never replaced

Production stores reach the network only through the Hub. LocalFolderStore
performs local filesystem I/O; the direct-provider stores in cod_sync.testing
are test infrastructure, not a production exception to the gateway rule.

Every store method is a coroutine. A Hub store takes an httpx.AsyncClient
whose base_url is the Hub. The caller owns the client and closes it, so one
connection pool can serve every store and session object an app holds.
"""

import base64
import fcntl
import hashlib
import logging
import os
import pathlib
import shutil
import tempfile
from typing import Optional, Protocol, Tuple

import httpx

logger = logging.getLogger("cod_sync")

LATEST_LINK_PATH = "latest-link.yaml"

#: Passed as expected_etag to request a create-only write.
CREATE_ONLY = "*"


def link_path(link_uid: str) -> str:
    return f"L-{link_uid}.yaml"


def bundle_path(bundle_uid: str) -> str:
    return f"B-{bundle_uid}.bundle"


# ---------------------------------------------------------------------- #
# Typed transport results
# ---------------------------------------------------------------------- #


class StoreError(Exception):
    """Base class for every store failure.

    write_closed is the store's proof that a failed write has no request that
    can still take effect. It says nothing about whether the write was applied
    before it failed; a caller that needs that reads the store's current state.
    A store that can report "never applied" from the transport sets this too,
    because a write that was never applied can no longer be applied either.
    """

    #: Set on a failure the store proves cannot take effect later.
    write_closed = False


class ObjectNotFoundError(StoreError):
    """The store confirmed this exact object does not exist.

    The only failure a caller may read as "empty store" or "missing
    predecessor". Every other failure leaves the store's contents unknown.
    """

    def __init__(self, path: str):
        super().__init__(f"no such object: {path}")
        self.path = path


class StoreAuthenticationError(StoreError):
    """The store rejected the caller's credentials."""


class StoreAuthorizationError(StoreError):
    """The caller authenticated but is not permitted to touch this object."""


class StoreProviderError(StoreError):
    """The Hub or the cloud provider behind it failed.

    The object's existence is unknown.
    """


class WriteNeverAppliedError(StoreProviderError):
    """The Hub proved a conditional write never reached the provider."""

    write_closed = True


class StoreTransportError(StoreError):
    """The request did not complete: connection, timeout, or similar."""


class DownloadTooLargeError(StoreError):
    """The named object exceeds the configured download byte ceiling."""

    def __init__(self, path: str, limit: int):
        self.path = path
        self.limit = limit
        super().__init__(f"{path}: download exceeds byte limit of {limit}")


class MalformedStoreResponseError(StoreError):
    """The transport answered, but not with something this store can read."""


class CasConflictError(StoreError):
    """A create-only or compare-and-swap write lost to a concurrent writer.

    Losing the condition is proof the write will not take effect later.
    """

    write_closed = True


class PeerStorageUnknownError(StoreError):
    """The Hub knows of no storage route for the peer being read.

    A retryable prerequisite, not a provider failure: the peer's chain may
    exist and simply have no route this device can resolve yet.
    """


class PublicationNotAuthenticError(StoreError):
    """The Hub rejected the publication's authenticity."""


class PublicationPendingError(StoreError):
    """Local evidence is missing or ambiguous; `reason` identifies what to resolve.

    `missing_commit` names absent history a keeper may have. If the latest
    bundle itself cannot be opened, `unreadable_latest_head` names the commit
    its link advertised, even if already local. A copy can supply that history
    but cannot validate the publisher's bundle. Both IDs are hints only.
    """

    def __init__(self, reason: str, detail: str):
        self.reason = reason
        self.missing_commit: Optional[str] = None
        self.unreadable_latest_head: Optional[str] = None
        super().__init__(detail)


class PeerSenderKeyUnavailableError(PublicationPendingError):
    """This device holds no sender key for the peer device that wrote the bytes.

    Also a retryable prerequisite: sender-key delivery is a separate exchange.
    The device and chain IDs, when the Hub supplies them, come from the bytes'
    unauthenticated sender header: a hint for finding the distribution.
    """

    def __init__(
        self,
        detail: str,
        sender_device_key_id_hex: str | None = None,
        sender_chain_id_hex: str | None = None,
    ):
        super().__init__("sender_key_unavailable", detail)
        self.sender_device_key_id_hex = sender_device_key_id_hex
        self.sender_chain_id_hex = sender_chain_id_hex


_OWNERSHIP_PREREQUISITES = frozenset({
    "ownership_projection_absent",
    "device_ownership_unavailable",
    "device_ownership_ambiguous",
    "expected_publisher_unknown",
})


class PublicationOutcomeUnknownError(StoreError):
    """The final head write may or may not have taken effect.

    Retrying blindly could overwrite a competing publication that actually
    won, so the caller rereads instead.
    """

    def __init__(self, message: str, expected_etag: Optional[str], link_uid: Optional[str] = None):
        super().__init__(message)
        self.expected_etag = expected_etag
        self.link_uid = link_uid


# ---------------------------------------------------------------------- #
# Interfaces
# ---------------------------------------------------------------------- #


class ReadableBundleStore(Protocol):
    """Everything fetch needs, and nothing publication needs."""

    async def get_latest_link(self) -> Tuple[bytes, Optional[str]]:
        """Return the current head link's bytes and its etag.

        Raises ObjectNotFoundError when the store holds no chain yet.
        """

    async def get_link(self, link_uid: str) -> bytes:
        """Return an archived link's bytes."""

    async def download_bundle(self, bundle_uid: str, local_path) -> None:
        """Write a bundle's bytes to local_path."""


class WritableBundleStore(ReadableBundleStore, Protocol):
    """Adds the three writes publication performs, in that order."""

    async def put_bundle(self, bundle_uid: str, local_path) -> None:
        """Create a bundle object. A colliding uid raises CasConflictError."""

    async def put_link(self, link_uid: str, data: bytes) -> None:
        """Create an archived link. A colliding uid raises CasConflictError."""

    async def put_latest_link(
        self, data: bytes, expected_etag: Optional[str], link_uid: Optional[str] = None
    ) -> Optional[str]:
        """Move the chain head, the moment a publication becomes visible.

        expected_etag None creates the first head and fails with
        CasConflictError if any head already exists; otherwise the write is a
        compare-and-swap against that etag. Returns the new etag when the
        transport reports one.
        """


# ---------------------------------------------------------------------- #
# Local folder
# ---------------------------------------------------------------------- #


class LocalFolderStore:
    """A local directory pretending to be cloud storage.

    The head is atomically visible: a reader sees exactly the previous head or
    exactly a complete new one, whichever write mode installed it. Bundles and
    archived links are create-only and write-once but not atomically visible,
    which is harmless because a write-once object is unreachable until the head
    naming it lands, and the head is written last.

    A returned head-write failure is closed: the write never awaits, so it
    leaves no request that could take effect after it returns.

    Its reads and writes are small local file operations, so they run on the
    event loop rather than in a thread. A head replacement holds an flock, but
    only within one call, so two publishers on one loop cannot deadlock.
    """

    def __init__(self, path):
        self.path = pathlib.Path(path)
        if not self.path.is_dir():
            raise StoreError(f"LocalFolderStore: not a directory '{path}'")

    def _full(self, name: str) -> pathlib.Path:
        return self.path / name

    @staticmethod
    def _etag_bytes(data: bytes) -> str:
        return hashlib.md5(data).hexdigest()

    def _read(self, name: str) -> Tuple[bytes, str]:
        try:
            data = self._full(name).read_bytes()
        except FileNotFoundError as exc:
            raise ObjectNotFoundError(name) from exc
        except OSError as exc:
            raise StoreProviderError(f"reading {name} failed: {exc}") from exc
        return data, self._etag_bytes(data)

    def _create_only(self, name: str, data: bytes) -> str:
        target = self._full(name)
        try:
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError as exc:
            raise CasConflictError(f"{name} already exists") from exc
        except OSError as exc:
            raise StoreProviderError(f"creating {name} failed: {exc}") from exc
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            raise StoreProviderError(f"writing {name} failed: {exc}") from exc
        return self._etag_bytes(data)

    async def get_latest_link(self) -> Tuple[bytes, Optional[str]]:
        return self._read(LATEST_LINK_PATH)

    async def get_link(self, link_uid: str) -> bytes:
        return self._read(link_path(link_uid))[0]

    async def download_bundle(self, bundle_uid: str, local_path) -> None:
        source = self._full(bundle_path(bundle_uid))
        try:
            shutil.copyfile(source, local_path)
        except FileNotFoundError as exc:
            raise ObjectNotFoundError(bundle_path(bundle_uid)) from exc
        except OSError as exc:
            raise StoreProviderError(
                f"reading {bundle_path(bundle_uid)} failed: {exc}"
            ) from exc

    async def put_bundle(self, bundle_uid: str, local_path) -> None:
        with open(local_path, "rb") as handle:
            self._create_only(bundle_path(bundle_uid), handle.read())

    async def put_link(self, link_uid: str, data: bytes) -> None:
        self._create_only(link_path(link_uid), data)

    def _stage_head(self, data: bytes) -> str:
        """Write a complete head under a name no reader looks at."""
        handle, temp_name = tempfile.mkstemp(dir=self.path, prefix=".latest-link-")
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        except OSError as exc:
            self._discard_staged_head(temp_name)
            raise StoreProviderError(
                f"staging {LATEST_LINK_PATH} failed: {exc}"
            ) from exc
        return temp_name

    @staticmethod
    def _discard_staged_head(temp_name: str) -> None:
        """Remove staging residue without hiding the head write's outcome."""
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("removing staged head %s failed: %s", temp_name, exc)

    def _create_head(self, data: bytes) -> str:
        """Install the first head, or lose to whoever already installed one.

        The bytes are complete before the name exists, and the name appears in
        one link operation, so a reader sees exact absence or a whole head.
        """
        temp_name = self._stage_head(data)
        try:
            os.link(temp_name, self._full(LATEST_LINK_PATH))
        except FileExistsError as exc:
            raise CasConflictError(f"{LATEST_LINK_PATH} already exists") from exc
        except OSError as exc:
            raise StoreProviderError(
                f"creating {LATEST_LINK_PATH} failed: {exc}"
            ) from exc
        finally:
            self._discard_staged_head(temp_name)
        return self._etag_bytes(data)

    def _replace_head(self, data: bytes, expected_etag: str) -> str:
        # Compare and replace under one lock so a concurrent publisher cannot
        # slip between reading the current etag and installing the new head.
        target = self._full(LATEST_LINK_PATH)
        lock_path = self._full(".latest-link.lock")
        with open(lock_path, "a+b") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                try:
                    current = target.read_bytes()
                except FileNotFoundError as exc:
                    raise CasConflictError(
                        f"{LATEST_LINK_PATH} does not exist but an etag was expected"
                    ) from exc
                current_etag = self._etag_bytes(current)
                if current_etag != expected_etag:
                    raise CasConflictError(
                        f"{LATEST_LINK_PATH} is at etag {current_etag}, expected {expected_etag}"
                    )
                temp_name = self._stage_head(data)
                try:
                    os.replace(temp_name, target)
                except OSError as exc:
                    self._discard_staged_head(temp_name)
                    raise StoreProviderError(
                        f"replacing {LATEST_LINK_PATH} failed: {exc}"
                    ) from exc
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        return self._etag_bytes(data)

    async def put_latest_link(
        self, data: bytes, expected_etag: Optional[str], link_uid: Optional[str] = None
    ) -> Optional[str]:
        try:
            if expected_etag is None:
                return self._create_head(data)
            return self._replace_head(data, expected_etag)
        except StoreError as exc:
            exc.write_closed = True
            raise
        except OSError as exc:
            failure = StoreProviderError(
                f"writing {LATEST_LINK_PATH} failed: {exc}"
            )
            failure.write_closed = True
            raise failure from exc


# ---------------------------------------------------------------------- #
# Hub-backed stores
# ---------------------------------------------------------------------- #


class _HubStore:
    """Shared HTTP handling for every store that reaches the Hub.

    Subclasses supply the endpoint and its parameters; this class owns the
    single place where a status code becomes a typed result.
    """

    def __init__(
        self,
        session_hex: str,
        client: httpx.AsyncClient,
        path_prefix: str = "",
        max_download_bytes: int = 256 * 1024 * 1024,
    ):
        self.session_hex = session_hex
        self._client = client
        self._auth = {"Authorization": f"Bearer {session_hex}"}
        self._path_prefix = path_prefix
        self._max_download_bytes = max_download_bytes

    def _download_endpoint(self, cloud_path: str) -> Tuple[str, dict]:
        raise NotImplementedError

    #: Whether the endpoint takes `expect_present`: a read of a teammate's
    #: indexed berth (Dropbox, Drive) waits for a path a head names, but
    #: reports a missing head at once.
    _sends_expect_present = False

    # -- status classification -- #

    @staticmethod
    def _detail(resp) -> str:
        try:
            body = resp.json()
        except Exception:
            return resp.text
        if isinstance(body, dict):
            return str(body.get("detail") or body.get("error") or body)
        return str(body)

    def _classify(self, resp, cloud_path: str) -> StoreError:
        detail = self._detail(resp)
        if resp.status_code == 404:
            return ObjectNotFoundError(cloud_path)
        if resp.status_code == 401:
            return StoreAuthenticationError(f"{cloud_path}: {detail}")
        if resp.status_code == 403:
            return StoreAuthorizationError(f"{cloud_path}: {detail}")
        try:
            body = resp.json()
            error_code = body.get("error")
        except Exception:
            body, error_code = {}, None
        if resp.status_code == 502 and error_code == "publication_not_authentic":
            reason = body.get("reason") or error_code
            return PublicationNotAuthenticError(f"{cloud_path}: {reason}: {detail}")
        if resp.status_code == 409 and error_code == "sender_key_unavailable":
            return PeerSenderKeyUnavailableError(
                f"{cloud_path}: {detail}",
                body.get("sender_device_key_id"),
                body.get("sender_chain_id"),
            )
        if resp.status_code == 409 and error_code in _OWNERSHIP_PREREQUISITES:
            return PublicationPendingError(error_code, f"{cloud_path}: {detail}")
        if resp.status_code == 409 and error_code == "published_before_sender_key":
            # This device's key for the peer starts after these bytes were published.
            return PublicationPendingError(error_code, f"{cloud_path}: {detail}")
        if resp.status_code == 409 and error_code == "epoch_key_unavailable":
            # This device lacks the NoteToSelf key, so it can neither write nor read (#270).
            return PublicationPendingError(error_code, f"{cloud_path}: {detail}")
        if resp.status_code == 409 and error_code == "cas_conflict":
            return CasConflictError(f"{cloud_path}: {detail}")
        if error_code == "write_never_applied":
            return WriteNeverAppliedError(f"{cloud_path}: {detail}")
        if error_code == "write_outcome_unknown":
            return StoreProviderError(f"{cloud_path}: {detail}")
        return StoreProviderError(f"{cloud_path}: HTTP {resp.status_code}: {detail}")

    async def _post(self, path: str, **kwargs):
        try:
            return await self._client.post(path, **kwargs)
        except Exception as exc:
            raise StoreTransportError(f"request failed: {exc}") from exc

    async def _download(
        self, cloud_path: str, expect_present: bool = False
    ) -> Tuple[bytes, Optional[str]]:
        data = bytearray()
        etag = await self._read_download(cloud_path, data.extend, expect_present)
        return bytes(data), etag

    async def _read_download(
        self, cloud_path: str, write_chunk, expect_present: bool = False
    ) -> Optional[str]:
        endpoint, params = self._download_endpoint(cloud_path)
        if expect_present and self._sends_expect_present:
            params = {**params, "expect_present": "true"}
        try:
            async with self._client.stream(
                "GET", endpoint, params=params, headers=self._auth
            ) as resp:
                if resp.status_code != 200:
                    await resp.aread()
                    raise self._classify(resp, cloud_path)
                content_type = resp.headers.get("content-type", "").split(";", 1)[0]
                if content_type != "application/octet-stream":
                    raise MalformedStoreResponseError(
                        f"{cloud_path}: expected application/octet-stream, got {content_type!r}"
                    )
                length = resp.headers.get("content-length")
                expected = int(length) if length is not None else None
                if expected is not None and expected > self._max_download_bytes:
                    raise DownloadTooLargeError(cloud_path, self._max_download_bytes)
                total = 0
                async for chunk in resp.aiter_bytes(chunk_size=64 * 1024):
                    total += len(chunk)
                    if total > self._max_download_bytes:
                        raise DownloadTooLargeError(cloud_path, self._max_download_bytes)
                    write_chunk(chunk)
                if expected is not None and total != expected:
                    raise StoreTransportError(
                        f"{cloud_path}: response ended at {total} of {expected} bytes"
                    )
                return resp.headers.get("etag")
        except StoreError:
            raise
        except Exception as exc:
            raise StoreTransportError(f"{cloud_path}: download failed: {exc}") from exc

    async def get_latest_link(self) -> Tuple[bytes, Optional[str]]:
        return await self._download(LATEST_LINK_PATH)

    # A link or bundle is read because a head or link already named it.

    async def get_link(self, link_uid: str) -> bytes:
        return (await self._download(link_path(link_uid), expect_present=True))[0]

    async def download_bundle(self, bundle_uid: str, local_path) -> None:
        with open(local_path, "wb") as handle:
            await self._read_download(bundle_path(bundle_uid), handle.write, expect_present=True)


class SmallSeaStore(_HubStore):
    """The session's own cloud storage, reached through the Hub.

    path_prefix namespaces one Cod Sync chain within a bucket, so several
    chains and the Hub's own signals.yaml can share it.
    """

    def _download_endpoint(self, cloud_path: str):
        return "/cloud_file", {"path": self._path_prefix + cloud_path}

    async def _upload(
        self,
        cloud_path: str,
        data: bytes,
        expected_etag: Optional[str],
        notify: bool = False,
    ) -> Optional[str]:
        payload = {
            "path": self._path_prefix + cloud_path,
            "data": base64.b64encode(data).decode(),
        }
        if expected_etag is not None:
            payload["expected_etag"] = expected_etag
        if notify:
            payload["notify"] = True
        resp = await self._post("/cloud_file", json=payload, headers=self._auth)
        if resp.status_code != 200:
            raise self._classify(resp, cloud_path)
        try:
            return resp.json().get("etag")
        except Exception as exc:
            raise MalformedStoreResponseError(
                f"{cloud_path}: unreadable Hub response: {exc}"
            ) from exc

    async def put_bundle(self, bundle_uid: str, local_path) -> None:
        with open(local_path, "rb") as handle:
            data = handle.read()
        await self._upload(bundle_path(bundle_uid), data, CREATE_ONLY)

    async def put_link(self, link_uid: str, data: bytes) -> None:
        await self._upload(link_path(link_uid), data, CREATE_ONLY)

    async def put_latest_link(
        self, data: bytes, expected_etag: Optional[str], link_uid: Optional[str] = None
    ) -> Optional[str]:
        # notify=True tells the Hub to bump signals.yaml once the head moves.
        try:
            return await self._upload(
                LATEST_LINK_PATH,
                data,
                CREATE_ONLY if expected_etag is None else expected_etag,
                notify=True,
            )
        except (StoreTransportError, MalformedStoreResponseError) as exc:
            raise PublicationOutcomeUnknownError(
                f"the {LATEST_LINK_PATH} write may have taken effect: {exc}",
                expected_etag=expected_etag,
                link_uid=link_uid,
            ) from exc


class PeerSmallSeaStore(_HubStore):
    """Read-only view of a teammate's chain, proxied by the Hub.

    The Hub authenticates the session, resolves the peer's cloud location, and
    returns the bytes, so the client never talks to cloud storage itself.
    """

    def __init__(
        self,
        session_hex: str,
        teammate_id_hex: str,
        client: httpx.AsyncClient,
        path_prefix: str = "",
    ):
        super().__init__(session_hex, client, path_prefix=path_prefix)
        self.teammate_id_hex = teammate_id_hex

    #: Storage discovery is specific to peer reads. Publication prerequisites
    #: also apply to own and candidate reads and are classified by _HubStore.
    _PREREQUISITE_ERRORS = {
        "peer_storage_unknown": PeerStorageUnknownError,
    }

    _sends_expect_present = True

    def _download_endpoint(self, cloud_path: str):
        return "/peer_cloud_file", {
            "teammate_id": self.teammate_id_hex,
            "path": self._path_prefix + cloud_path,
        }

    def _classify(self, resp, cloud_path: str) -> StoreError:
        if resp.status_code == 409:
            try:
                error_code = resp.json().get("error")
            except Exception:
                error_code = None
            failure = self._PREREQUISITE_ERRORS.get(error_code)
            if failure is not None:
                return failure(f"{cloud_path}: {self._detail(resp)}")
        return super()._classify(resp, cloud_path)


class CandidateInspectionStore(_HubStore):
    """Read-only view of one retained placement candidate of this own berth.

    Used while a berth's placement is a held pause, to look at a location the
    ordinary path refuses. Every object request carries the same candidate key,
    so a whole chain walk stays bound to the location it started at: unlike the
    ordinary store, which lets the Hub reselect the berth's allocation per
    request, this one cannot drift onto a newer announcement mid-walk.

    The key names evidence the Hub already holds; no route travels in the
    request, so this is not a general proxy.
    """

    def __init__(
        self,
        session_hex: str,
        candidate_key: str,
        client: httpx.AsyncClient,
        path_prefix: str = "",
    ):
        super().__init__(session_hex, client, path_prefix=path_prefix)
        self.candidate_key = candidate_key

    def _download_endpoint(self, cloud_path: str):
        return "/berth_source/inspect", {
            "candidate_key": self.candidate_key,
            "path": self._path_prefix + cloud_path,
        }


class ExplicitProxyStore(_HubStore):
    """Read-only view of a chain at explicit cloud coordinates.

    Used during invitation acceptance, when the inviter's repository must be
    read before any peer relationship exists. Requires a NoteToSelf session.
    download_transform, when
    given, receives each whole downloaded object, so a bundle is held in
    memory rather than streamed to disk.
    """

    def __init__(
        self,
        session_hex: str,
        protocol: str,
        url: str,
        bucket: str,
        client: httpx.AsyncClient,
        download_transform=None,
        read_url: str = "",
    ):
        super().__init__(session_hex, client)
        self._protocol = protocol
        self._url = url
        self._bucket = bucket
        self._read_url = read_url
        self._download_transform = download_transform

    def _download_endpoint(self, cloud_path: str):
        params = {
            "protocol": self._protocol,
            "url": self._url,
            "bucket": self._bucket,
            "path": cloud_path,
        }
        if self._read_url:
            params["read_url"] = self._read_url
        return "/cloud_proxy", params

    _sends_expect_present = True

    def _transform(self, data: bytes) -> bytes:
        if self._download_transform is None:
            return data
        return self._download_transform(data)

    async def _download(
        self, cloud_path: str, expect_present: bool = False
    ) -> Tuple[bytes, Optional[str]]:
        data, etag = await super()._download(cloud_path, expect_present)
        return self._transform(data), etag

    async def download_bundle(self, bundle_uid: str, local_path) -> None:
        data, _etag = await super()._download(bundle_path(bundle_uid), expect_present=True)
        with open(local_path, "wb") as handle:
            handle.write(self._transform(data))


class BootstrapProxyStore(_HubStore):
    """Read-only view of the cloud location bound to a bootstrap token."""

    _sends_expect_present = True

    def _download_endpoint(self, cloud_path: str):
        return "/bootstrap/cloud_file", {"path": cloud_path}
