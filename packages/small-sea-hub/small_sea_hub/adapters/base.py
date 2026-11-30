from typing import Optional

from small_sea_hub.cloud_errors import MaterializationOutcome


class SmallSeaStorageAdapter:
    def __init__(self, bucket_name: str):
        self.bucket_name = bucket_name

    def upload_overwrite(
        self, path: str, data: bytes, content_type: str = "application/octet-stream"
    ):
        return self._upload(path, data, None, content_type)

    def upload_fresh(
        self, path: str, data: bytes, content_type: str = "application/octet-stream"
    ):
        return self._upload(path, data, "*", content_type)

    def upload_if_match(
        self,
        path: str,
        data: bytes,
        expected_etag: str,
        content_type: str = "application/octet-stream",
    ):
        return self._upload(path, data, expected_etag, content_type)

    def materialize(self) -> MaterializationOutcome:
        return MaterializationOutcome("materialized")

    def enable_public_reads(self) -> str | None:
        """Turn on public reads outside the protocol's own reader, if needed.

        Called only by explicit storage setup. Returns the HTTPS base URL
        teammates should read from, or None when they use the protocol's
        own reader.
        """
        return None
