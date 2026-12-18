import logging
import time
from typing import Optional

from small_sea_hub.cloud_errors import MaterializationOutcome

_timing_log = logging.getLogger("small_sea_hub.provider_timing")


def timed_provider_call(who: str, op: str, path: str, call):
    """Run one provider operation and log how long it took, at debug level.

    The line reads "provider call: <who> <op> <path> <seconds> s <ok|failed>";
    Experiments/real_providers reads it back to see where a run's time goes.
    """
    started = time.monotonic()
    result = None
    try:
        result = call()
        return result
    finally:
        ok = isinstance(result, tuple) and bool(result) and result[0] is True
        _timing_log.debug("provider call: %s %s %s %.3f s %s",
                          who, op, path, time.monotonic() - started, "ok" if ok else "failed")


class SmallSeaStorageAdapter:
    def __init__(self, bucket_name: str):
        self.bucket_name = bucket_name

    def _timing_name(self) -> str:
        return type(self).__name__

    def download(self, path: str):
        return timed_provider_call(self._timing_name(), "download", path, lambda: self._download(path))

    def upload_overwrite(
        self, path: str, data: bytes, content_type: str = "application/octet-stream"
    ):
        return timed_provider_call(self._timing_name(), "upload_overwrite", path,
                                   lambda: self._upload(path, data, None, content_type))

    def upload_fresh(
        self, path: str, data: bytes, content_type: str = "application/octet-stream"
    ):
        return timed_provider_call(self._timing_name(), "create", path,
                                   lambda: self._upload(path, data, "*", content_type))

    def upload_if_match(
        self,
        path: str,
        data: bytes,
        expected_etag: str,
        content_type: str = "application/octet-stream",
    ):
        # The Hub's uploads pass "*" here for a create-only write.
        op = "create" if expected_etag == "*" else "upload_if_match"
        return timed_provider_call(self._timing_name(), op, path,
                                   lambda: self._upload(path, data, expected_etag, content_type))

    def materialize(self) -> MaterializationOutcome:
        return MaterializationOutcome("materialized")

    def enable_public_reads(self) -> str | None:
        """Turn on public reads outside the protocol's own reader, if needed.

        Called only by explicit storage setup. Returns the HTTPS base URL
        teammates should read from, or None when they use the protocol's
        own reader.
        """
        return None
