"""Cloudflare R2: S3 for object I/O, Cloudflare's API for public reads.

The person supplies one account-owned R2 API token. Its ID is the S3 access
key and the SHA-256 of its value is the S3 secret. R2 refuses public bucket
policies and ACLs, and anonymous S3 reads; it serves public reads through a
per-bucket r2.dev domain that only Cloudflare's API turns on.
"""

import hashlib
from urllib.parse import urlparse

import httpx
from botocore.exceptions import ClientError

from small_sea_hub.cloud_errors import CloudMaterializationFailedExn, MaterializationOutcome

from .s3 import SmallSeaS3Adapter

CLOUDFLARE_API = "https://api.cloudflare.com/client/v4"
R2_HOST_SUFFIX = ".r2.cloudflarestorage.com"

# Token IDs by SHA-256 of the token value, resolved once per Hub process.
_token_ids: dict[str, str] = {}


def parse_r2_endpoint(endpoint: str) -> tuple[str, str | None]:
    """Return (account_id, jurisdiction) from an R2 S3 endpoint.

    `https://<account>.r2.cloudflarestorage.com` has no jurisdiction;
    `https://<account>.<jurisdiction>.r2.cloudflarestorage.com` names one.
    """
    host = urlparse(endpoint).hostname or ""
    if not host.endswith(R2_HOST_SUFFIX):
        raise ValueError("Not an R2 S3 endpoint")
    labels = host[: -len(R2_HOST_SUFFIX)].split(".")
    if len(labels) == 1:
        return labels[0], None
    if len(labels) == 2:
        return labels[0], labels[1]
    raise ValueError("Not an R2 S3 endpoint")


def r2_s3_credentials(api_token: str, account_id: str, http: httpx.Client) -> tuple[str, str]:
    """Return the S3 (access key, secret) pair derived from an R2 API token."""
    token_hash = hashlib.sha256(api_token.encode()).hexdigest()
    token_id = _token_ids.get(token_hash)
    if token_id is None:
        response = _cloudflare_call(
            "VerifyToken",
            http.get,
            f"{CLOUDFLARE_API}/accounts/{account_id}/tokens/verify",
            headers={"Authorization": f"Bearer {api_token}"},
        )
        token_id = (_json_body(response).get("result") or {}).get("id")
        if response.status_code != 200 or not token_id:
            raise CloudMaterializationFailedExn("VerifyToken", _error_code(response))
        _token_ids[token_hash] = token_id
    return token_id, token_hash


class SmallSeaR2Adapter(SmallSeaS3Adapter):
    def __init__(self, s3, bucket_name, *, api_token, account_id, jurisdiction, http):
        super().__init__(s3, bucket_name)
        self.api_token = api_token
        self.account_id = account_id
        self.jurisdiction = jurisdiction
        self.http = http

    def materialize(self) -> MaterializationOutcome:
        # Runs before ordinary object I/O too, so it only makes sure the
        # bucket exists; public reads are turned on by explicit setup alone.
        try:
            self.s3.create_bucket(Bucket=self.bucket_name)
        except ClientError as exn:
            code = exn.response["Error"].get("Code")
            if code not in ("BucketAlreadyExists", "BucketAlreadyOwnedByYou"):
                return MaterializationOutcome(
                    "failed",
                    self.bucket_name,
                    failed_operation=exn.operation_name,
                    provider_code=code,
                )
        return MaterializationOutcome("materialized", self.bucket_name)

    def enable_public_reads(self) -> str:
        """Turn on the bucket's r2.dev domain and return its HTTPS base URL."""
        headers = {"Authorization": f"Bearer {self.api_token}"}
        if self.jurisdiction:
            headers["cf-r2-jurisdiction"] = self.jurisdiction
        response = _cloudflare_call(
            "EnableR2DevDomain",
            self.http.put,
            f"{CLOUDFLARE_API}/accounts/{self.account_id}/r2/buckets/"
            f"{self.bucket_name}/domains/managed",
            headers=headers,
            json={"enabled": True},
        )
        domain = None
        if response.status_code == 200:
            domain = (_json_body(response).get("result") or {}).get("domain")
        if not domain:
            raise CloudMaterializationFailedExn("EnableR2DevDomain", _error_code(response))
        return f"https://{domain}"


def _cloudflare_call(operation: str, send, url: str, **kwargs) -> httpx.Response:
    """Send one Cloudflare API request; a transport failure names `operation`."""
    try:
        return send(url, **kwargs)
    except httpx.HTTPError as exn:
        raise CloudMaterializationFailedExn(operation, type(exn).__name__) from exn


def _json_body(response: httpx.Response) -> dict:
    """The response's JSON object, or {} when the body is not one (an HTML error page, say)."""
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _error_code(response: httpx.Response) -> str:
    """Cloudflare's first error code if the body has one, else the HTTP status."""
    errors = _json_body(response).get("errors")
    if errors and isinstance(errors[0], dict) and errors[0].get("code") is not None:
        return str(errors[0]["code"])
    return str(response.status_code)
