# Public reads on Cloudflare R2

**Status (December 2):** implemented as proposed, including a new device's first read through the welcome bundle.
Both runs of `Experiments/real_providers/test_two_people.py` pass with Alice and Bob on R2, each with two devices; see that experiment's README for results.
The Hub retries a 401 from any read URL for up to 90 seconds, because a newly turned-on `r2.dev` domain refuses some reads for about a minute (below).
Not addressed: custom domains, turning `r2.dev` off when a berth is retired, and `r2.dev` rate limits.

## The problem

Teammates read each other's berths with unsigned S3 `GetObject` calls to the owner's S3 endpoint.
R2 refuses those calls (`400 InvalidArgument`) and refuses both ways of making a bucket public through S3 (`PutBucketPolicy` and `PutBucketAcl` return `501 NotImplemented`).
R2 does serve public reads through a per-bucket `https://pub-<random>.r2.dev` domain, which Cloudflare's own API turns on.
So on R2, the place teammates read from differs from the place the owner writes to, and the provider chooses it.

## What the probes established (November 30, one test account)

- **One R2 API token is enough.**
  Its ID is the S3 access key, and the SHA-256 of its value is the S3 secret.
  The token value also works as a bearer token for Cloudflare's API.
- **The endpoint names the bucket's jurisdiction** (`<account>.us.r2.cloudflarestorage.com`).
  Cloudflare's API finds the bucket only with the header `cf-r2-jurisdiction: us`.
  The account ID and the jurisdiction can both be read from the endpoint.
- **`PUT /accounts/{account}/r2/buckets/{bucket}/domains/managed` with `{"enabled": true}`** returns the `r2.dev` domain.
  An anonymous HTTPS GET through it returned the object about 3 seconds later.
- **Conditional writes through S3 work** (`If-None-Match: *` and `If-Match`, with 412 on mismatch).
- Cloudflare describes `r2.dev` as rate-limited and meant for development; the production route is a custom domain.

## Proposal

The principle: **a storage announcement may carry a read URL**.
A read URL is an HTTPS base URL under which the Hub can fetch an object by its key.
It is empty when teammates read through the protocol's existing reader (unsigned S3 for MinIO, AWS and B2; Dropbox's own reader).
Readers use the read URL when it is set, and the protocol's existing reader otherwise.
Share links don't fit this definition; they wait for a provider whose behavior we have tested.
Nothing outside the R2 adapter knows about R2.

1. **R2 is its own protocol, `r2`, with its own Hub adapter.**
   The adapter reuses the S3 adapter for writes and reads by the owner, and adds turning on the public domain.
   Provider quirks live in that adapter, and the Hub picks the adapter from the protocol, as it already does for `s3`, `gdrive` and `dropbox`.
   I prefer this to recognizing R2 from the endpoint's host name, which would spread provider detection into generic code.
2. **The credential is the token.**
   The person enters the endpoint and the token value; the token is an account-owned R2 API token, the kind the probe used.
   The token value goes in `cloud_storage_credential.access_token`.
   The protocol says how to read that column: for `r2` it is a long-lived Cloudflare bearer token, and the OAuth refresh logic stays limited to `dropbox` and `gdrive`.
   The account ID and the jurisdiction come from the endpoint's host.
   The S3 secret is the SHA-256 of the token value.
   The S3 access key is the token's ID, which only Cloudflare's token verification API returns.
   The Hub asks for it the first time it needs the credential and keeps it in memory for the life of the process.
   It doesn't write it anywhere: connecting credentials is the Manager's job, and a cache isn't worth a new Hub write.
3. **Explicit storage setup turns on the public domain and records it; ordinary object I/O does not.**
   Today every ordinary upload and download calls the adapter's `materialize()` first (`backend.py`, `_make_materialized_storage_adapter`).
   Turning on `r2.dev` there would call Cloudflare's API on every read and write, would turn public access back on after an owner turned it off, and would let a Cloudflare API outage block reads from a healthy bucket.
   So only explicit setup (`/cloud/setup` and the Manager's per-berth setup) turns on the domain.
   Every adapter has `enable_public_reads()`, which returns None by default; only explicit setup calls it, and the R2 adapter turns on the domain there and returns its URL.
   (A separate method rather than a `MaterializationOutcome` field, because `materialize()` also runs before ordinary I/O.)
   The Hub writes the URL to a new `berth_cloud_allocation.read_url` column, conditioned on the same allocation ID and account.
   The Hub spec's list of Hub writes gains this one entry.
   Ordinary I/O for an `r2` berth uses the recorded allocation without calling Cloudflare's API.
   (The S3 adapter's current `materialize()` also runs `CreateBucket` and the public-read calls before every object operation.
   That's an older wart; this change leaves it alone.)
4. **The Manager signs the read URL.**
   It already rereads the allocation after setup and before signing; the announcement gains a `read_url` column (empty string when unused), covered by the signature and by the whole-row primary key.
   The route-ready checks in the Manager (`provisioning.py`, near line 3805) and in the Hub (`_require_own_storage_announcement`) compare `read_url` too.
   Team schema version goes up.
5. **Readers use the read URL.**
   `TransportEndpoint` gains `read_url`.
   The Hub's peer reads do a plain HTTPS GET of `{read_url}/{path}` when it is set, and the unsigned S3 call otherwise.
   Invitations carry the inviter's route in the same form, so the invitee's bootstrap read follows the same rule.
6. **The experiment config gains `protocol = "r2"` and `api_token`.**

## What this deliberately leaves out

- **A new device's first read.**
  A welcome bundle's descriptor carries only the bucket (`provisioning.py`, near line 2073), and the Hub's bootstrap reader accepts only S3 (`backend.py`, near line 1968).
  The two-person milestone doesn't need it; the four-device milestone does.
  **Done (December 1):** for an R2 remote, the Manager sets up the NoteToSelf bucket, which turns on its read URL, and puts the URL in the welcome bundle; the Hub's decrypting bootstrap reader reads through it.
- **The team creator's Core berth never got explicit setup** (fixed).
  `create_team` used to announce Core before any setup, and route preparation skips a route that already counts as ready, so on R2 the creator's Core had no read URL.
  Now `create_team` is local and announces nothing; the CLI and web UI then run `reconcile_team_route`, which sets up storage before signing the first announcement.
- Custom domains, and turning `r2.dev` off when a berth is retired.
- Rate limits on `r2.dev`: if the demo hits them, we will see it in the report.
- A general "provider capabilities" framework.
  The read URL is the one capability this step needs.
- B2's missing conditional writes; see the experiment notes.

## Check before building

Can a teammate follow a changing object through `r2.dev`?
Cloudflare serves `r2.dev` through its network, and if it caches responses, readers would keep seeing an old `latest-link.yaml`.
The probe reads an object anonymously, replaces it through signed S3, and polls until the new bytes appear, recording ETags and timing.
It also reads a newly named object and a missing key.

Result (one run, November 30, small objects, one reader location):
- The replaced `latest-link.yaml` was visible on the first poll, 0.2 seconds after the S3 write returned.
- Through `r2.dev`, the ETag matched the S3 ETag, for both versions.
- Responses carried no `cf-cache-status`, `cache-control` or `age` header; only `etag` and `last-modified`.
- A newly named object was visible after 0.3 seconds.
- A missing key returned 404.

Not tested: larger objects, readers in other regions, and many reads in a short time (rate limits).

A newly turned-on `r2.dev` domain does not serve at once.
The two-person `bob-offline` run failed on December 1 when Alice's second device read her NoteToSelf through `r2.dev` and got 401, seconds after setup had turned the domain on.
`Experiments/real_providers/probe_r2_dev_enable.py` then measured one new bucket (December 1, one run):
the object returned 401 until 4.3 seconds, 200 once, then 401 again;
a missing key returned 401 until it first returned 404 at 10.2 seconds, when that version of the probe stopped.
A second run of the same test then failed even though setup had waited until a missing key returned 404 five times in a row:
18 seconds after Alice's Core domain was turned on, Bob read her `latest-link.yaml` and then got 401 for her bundle.
A two-minute run of the probe, with a new connection for every read, saw about a quarter of reads refused, scattered, until 63 seconds, and none from then until 119 seconds.
So setup doesn't wait.
Instead, a Hub reading through any read URL retries a 401 once a second for up to 90 seconds.
A read URL that stays closed therefore costs each read 90 seconds before it fails.

## Risks to check while building

- Whether every peer read path goes through one function, or several call the S3 client directly (`backend.py` near lines 1946, 1994 and 2048 each build one).
- Whether `r2.dev` returns the ETag and status codes the readers rely on, for example 404 for a missing `latest-link.yaml`.
