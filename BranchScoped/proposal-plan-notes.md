# Teammates reading each other's storage on real providers

Working notes for this branch.
Messy on purpose; delete before merging to main.

## Goal

Can we demo two people, each with two devices, each person on their own real cloud storage account, with real ntfy?

Crypto holes are lower priority for this branch.
We are not yet worried about real private data.
The aim is to find and remove the infrastructure cheats that only work because every test shares one local MinIO.

## What we know

- **Cross-person reads assume an anonymously readable S3 bucket.**
  When the Hub creates a bucket, `SmallSeaS3Adapter.ensure_bucket_public` also sets a public-read bucket policy (`adapters/s3.py`).
  Three reads then use unsigned S3 requests against the other side's endpoint and bucket:
  - `_download_peer_file`: teammate reads, including `signals.yaml`;
  - `proxy_cloud_file`: invitation acceptance, before any peer relationship exists;
  - `bootstrap_cloud_file`: a new device's first fetch (#270).
- **Dropbox peer reads assume one shared account.**
  `_download_peer_file` and `proxy_cloud_file` read a teammate's Dropbox objects with the *reader's* own token and the writer's folder prefix.
  That works only if both people use the same Dropbox account.
- **Google Drive has no peer read.**
  The adapter serves a person's own storage only.
  `_download_peer_file` and `proxy_cloud_file` raise for any protocol other than S3 and Dropbox.
- **The bootstrap read supports only S3.**
  `bootstrap_cloud_file` raises for any other protocol.
- **No test has put two people on two accounts.**
  The scenarios start one temporary MinIO.
  The sandbox can run several MinIO servers and accounts, but the README describes one shared store, and I have not checked what its flows actually use.
- **ntfy assumes teammates share one ntfy server.**
  The topic is `ss-<berth_id>`, so every member of a team berth publishes to and listens on the same topic name.
  Each Hub publishes to and subscribes at the URL in its own participant's `notification_service` row.
  Nothing tells a teammate which server another member uses.
  If two people configure different servers, they never hear each other.
- **#9 is related, but it addresses a different question.**
  It proposes moving peer reads into the adapter classes, but it keeps anonymous reads as the model.
  It also predates `bootstrap_cloud_file`.
  If this branch changes the read model, #9's refactor follows from that.

## Provider behavior (from memory; check before relying on it)

- **AWS S3:** new buckets block public bucket policies by default, so `put_bucket_policy` will probably fail unless the account turns that off.
- **Cloudflare R2:** I believe it serves public files through a separate public URL (r2.dev or a custom domain), not through anonymous S3 API calls, and it may not accept bucket policies at all.
- **Backblaze B2:** it has public buckets, but I don't know whether it accepts this S3 bucket policy.
- **ntfy.sh:** anyone can publish to and subscribe to a topic whose name they know, with no account.
  That's enough for a demo.

## Sketch (not decided)

1. **Run the experiment before designing anything.**
   Use two real accounts, one per person, with two devices per person, and ntfy.sh.
   Run the flows we already have: create a team, invite, accept, sync in both directions, then admit a second device for each person.
   Record which step fails and how.
   I expect the first failure at bucket creation or at the first cross-person read.
2. **Then pick a cross-person read model.**
   Options, all compatible with ciphertext-only storage:
   - a per-provider public URL that the owner publishes in their storage announcement;
   - share links that the owner's Hub creates and publishes;
   - presigned URLs, although their expiry would force regular reissue;
   - keeping anonymous S3 reads, but only on providers that allow them.
   Bootstrap and invitation acceptance need the same answer, since they read before any peer relationship exists.
3. **Decide how teammates agree on an ntfy server.**
   For example, a team-level setting, or a server URL in each member's announcement.
4. **Give the sandbox a real-provider mode** that takes credentials instead of starting MinIO.
5. **If the read model is share links, add Nextcloud as a local test provider beside MinIO.**
   MinIO only imitates S3, the one place where anonymous reads happen to work.
   Nextcloud shares through public links that need no account on the server, which is close to how Dropbox and Google Drive share, and neither of those runs locally.
   It speaks WebDAV, not S3, so it would also expose code that quietly assumes S3.
   Hosted Nextcloud providers exist, so it's a plausible provider for ordinary people too.
   Costs:
   - a new Hub WebDAV adapter;
   - Docker as a test prerequisite;
   - slower fixtures than MinIO's single binary.
   Check first that Nextcloud honors `If-Match` and create-only-if-absent writes, which the `latest-link.yaml` check-and-set needs.
   Local ntfy is already covered by the Hub test fixture (#254).

## Open questions

- Which providers can we get two accounts on?
- Should a person be able to read their teammate's storage when the two use different providers?
  The current design implies yes, since every member owns their own storage.
- Do we need the experiment to cover Dropbox or Google Drive, or is S3-compatible storage enough for the first demo?
- How will we run four devices?
  Separate machines, or separate installation directories on one machine with the Hubs on scratch ports?
