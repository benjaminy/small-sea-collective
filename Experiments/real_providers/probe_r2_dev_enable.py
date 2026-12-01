"""Probe: how soon after Cloudflare turns on a bucket's r2.dev domain does it serve reads?

The two-person run failed when Alice's second device read her NoteToSelf
through r2.dev and got HTTP 401, seconds after setup had turned that domain
on. This probe creates a new bucket, writes one object, turns on r2.dev, and
polls the object and a missing key anonymously for two minutes, printing each
status with the seconds elapsed since the API call returned.

    uv run python Experiments/real_providers/probe_r2_dev_enable.py /path/to/providers.toml [section]

The section defaults to "alice" and must be an R2 section (see test_two_people.py).
The bucket is left behind, like the two-person run's buckets.
"""

import sys
import time
import tomllib
import uuid

import boto3
import httpx

from small_sea_hub.adapters.r2 import SmallSeaR2Adapter, parse_r2_endpoint, r2_s3_credentials

POLL_SECONDS = 120


def main(config_path, section="alice"):
    provider = tomllib.loads(open(config_path).read())[section]
    account_id, jurisdiction = parse_r2_endpoint(provider["endpoint"])
    http = httpx.Client(timeout=30)
    access_key, secret_key = r2_s3_credentials(provider["api_token"], account_id, http)
    s3 = boto3.client(
        "s3", endpoint_url=provider["endpoint"], aws_access_key_id=access_key,
        aws_secret_access_key=secret_key, region_name="auto",
    )
    bucket = f"ss-probe-{uuid.uuid4().hex[:20]}"
    adapter = SmallSeaR2Adapter(
        s3, bucket, api_token=provider["api_token"], account_id=account_id,
        jurisdiction=jurisdiction, http=http,
    )
    print("bucket:", adapter.materialize().status)
    s3.put_object(Bucket=bucket, Key="latest-link.yaml", Body=b"probe\n")
    read_url = adapter.enable_public_reads()
    enabled_at = time.monotonic()
    print("r2.dev enabled")

    # A new domain can serve once and then refuse again, so the probe polls
    # for the whole window and reports the last refusal, not the first success.
    first_ok = last_refusal = None
    while time.monotonic() - enabled_at < POLL_SECONDS:
        elapsed = time.monotonic() - enabled_at
        present = httpx.get(f"{read_url}/latest-link.yaml", timeout=30).status_code
        missing = httpx.get(f"{read_url}/no-such-key", timeout=30).status_code
        print(f"{elapsed:6.1f}s  object={present}  missing-key={missing}")
        if present == 200 and first_ok is None:
            first_ok = elapsed
        if present != 200 or missing != 404:
            last_refusal = elapsed
        time.sleep(1)
    print("first 200 after:", "never" if first_ok is None else f"{first_ok:.1f}s")
    print("last other answer after:", "none" if last_refusal is None else f"{last_refusal:.1f}s")


if __name__ == "__main__":
    main(*sys.argv[1:])
