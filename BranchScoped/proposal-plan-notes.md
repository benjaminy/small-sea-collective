# Teammates reading each other's storage on real providers

Working notes for this branch.
Messy on purpose; delete before merging to main.

## Goal

Can Alice and Bob collaborate when each controls their own storage and neither gives the other an account credential?

The finish line is a demo with two people, each with two devices, each person on their own real cloud storage account, with real ntfy.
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
- **The S3 adapter hides which step failed.**
  `materialize` reports `failed` for any `ClientError` from `ensure_bucket_public`.
  A refused bucket creation and a refused public-read policy look the same.
- **Dropbox peer reads assume one shared account.**
  `_download_peer_file` and `proxy_cloud_file` read a teammate's Dropbox objects with the *reader's* own token and the writer's folder prefix.
  That works only if both people use the same Dropbox account.
- **Google Drive has no peer read.**
  The adapter serves a person's own storage only.
  `_download_peer_file` and `proxy_cloud_file` raise for any protocol other than S3 and Dropbox.
- **The bootstrap read supports only S3.**
  `bootstrap_cloud_file` raises for any other protocol.
- **Only local MinIO has put two people on two accounts.**
  `Experiments/files_two_homes` gives each person a separate MinIO server, but Bob never pushed there, and both servers allow anonymous reads.
  The scenarios start one temporary MinIO.
  The sandbox can run several MinIO servers and accounts, but the README describes one shared store, and I have not checked what its flows actually use.
- **Each publication writes a new bundle name.**
  `latest-link.yaml` stays at a fixed path and names the newest bundle.
  So access to one object can't reach the next change; a reader needs access to the whole folder or prefix.
- **The three readers learn where to look in different ways.**
  - A new device learns its location from the welcome bundle.
  - An invitee learns the inviter's location from the invitation.
  - A teammate learns a location from a storage announcement, but has to read the repository containing that announcement first, so an announcement can't be the first pointer.
  The reads can share Hub download code, but each needs its own answer for how the reader got the location and whatever access it needs.
- **Credentials are per device; account descriptions are not.**
  The shared `cloud_storage` row reaches every device through NoteToSelf, but each device's `cloud_storage_credential` row starts empty until someone connects credentials there (Manager spec, "Cloud storage accounts").
  A bootstrapped device that never writes leaves that half untested.
- **ntfy assumes teammates share one ntfy server.**
  The topic is `ss-<berth_id>`, so every member of a team berth publishes to and listens on the same topic name.
  Each Hub publishes to and subscribes at the URL in its own participant's `notification_service` row.
  Nothing tells a teammate which server another member uses.
  If two people configure different servers, they never hear each other.
- **A change that arrives doesn't prove ntfy worked.**
  The Hub also polls on `watcher_interval`.
  On a push, the receiving Hub logs `ntfy push received on ss-…, running watcher pass` at debug level.
- **Only S3 has a peer read that doesn't need a shared account.**
  So for now, "Bob on a different provider" means two S3-compatible providers.
  Anything else needs adapter work first.
- **#9 is related, but it addresses a different question.**
  It proposes moving peer reads into the adapter classes, but it keeps anonymous reads as the model.
  It also predates `bootstrap_cloud_file`.
  If this branch changes the read model, #9's refactor follows from that.

## Provider behavior (from memory; check before relying on it)

- **AWS S3:** new buckets block public bucket policies by default, so `put_bucket_policy` will probably fail unless the account turns that off.
- **Cloudflare R2:** tested November 30; see Results so far.
- **Backblaze B2:** tested November 30; see Results so far.
- **ntfy.sh:** anyone can publish to and subscribe to a topic whose name they know, with no account.
  That's enough for a demo.

## How to judge a read model

Suppose Bob has Alice's invitation, Alice publishes another change, and then her devices go offline.
Can Bob use only what he already has to fetch the current `latest-link.yaml` and the newly named bundle it points to?

This test separates a stable folder URL from a link to one object, and it makes expiry concrete.
Candidates, all compatible with ciphertext-only storage:
- keeping anonymous S3 reads, on providers that allow them;
- a per-provider public folder URL;
- folder share links that the owner's Hub creates;
- presigned URLs, though they are per object and expire, so they probably fail this test.

## Sketch (not decided)

1. **First milestone: two people, one device each, two accounts on one real provider.**
   Alice invites Bob; then each makes a change that the other reads.
   This covers both directions, including the case where Alice can publish an invitation but can't read Bob's reply.
   Both use ntfy.sh, with `watcher_interval` set long or the debug log watched, and we record whether a push triggered the receiving Hub's fetch.
   Record each failing operation with the provider's actual error, especially whether bucket creation or the public-read policy failed.
2. **Pick a read model** using the test above.
   Answer separately for bootstrap, invitation acceptance and teammate reads, since each reader gets its location differently.
3. **Second milestone: second devices.**
   Give each second device a fresh installation directory and its own Hub on a scratch port.
   Alice's second device bootstraps, has Alice's storage credentials connected there, and publishes a change that Bob's second device reads.
4. **Put Bob on a different S3-compatible provider.**
   This is the run most likely to show whether Alice's choice of storage is really hers to make.
5. **Decide how teammates agree on an ntfy server.**
   For example, a team-level setting, or a server URL in each member's announcement.

## Deferred

- **A real-provider mode for the sandbox** that takes credentials instead of starting MinIO.
- **Nextcloud as a local test provider beside MinIO, if the read model is share links.**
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

## Results so far

- **Two people on two local MinIO servers, with Bob publishing while Alice is offline, now works end to end** (`Experiments/real_providers/test_two_people.py`).
  It first stopped because Bob's Files route never reached Alice: Core integration copied only Constitution events (#150).
  Core integration now also copies signed storage announcements, without checking signatures.
  Because rows arrive unchecked, an announcement row's primary key is its whole content, so a forged copy can't occupy the real row's ID; route selection skips rows that don't verify.
- **Alice's Core fetch of Bob succeeded, although the November 24 probe predicts "No skipped key for iteration 1".**
  The run doesn't show which of Bob's earlier links she downloaded or decrypted.
  To settle it, record the link paths Alice's fetch requests and the Git head where it stops, and compare them with the probe.
- **On Backblaze B2 (one free account, endpoint `s3.us-east-005`), storage setup now works, but publishing Core does not.**
  - B2 refused `PutBucketPolicy` with `AccessDenied`.
    The Hub now falls back to the canned ACL `public-read`.
  - B2 then refused `PutBucketAcl` with `AccountProblem`.
    The account owner found that B2 requires payment history for public buckets.
    After the account owner made one bucket public through the dashboard, the Hub's ACL call succeeded on new buckets.
    Whatever unblocked it, every B2 user who publishes this way would face the same requirement.
  - B2 accepted requests signed for region `us-east-1`, even though its endpoint names `us-east-005`.
  - Alice's first conditional upload, a create-only bundle put, ended with B2 closing the connection (`ConnectionClosedError`).
    Plain uploads worked.
  - Probes against the same bucket, with boto3 1.40.53:
    - `If-None-Match: *`: connection closed, with the default checksum setting and with `request_checksum_calculation="when_required"`.
      So the newer upload checksum format is not the cause.
    - `If-Match` with a wrong ETag and with the current ETag: connection closed both times.
    - Two plain uploads, one after the other, to one name: B2 kept both, as two versions.
  - Backblaze's documentation neither lists conditional requests as supported nor as unsupported.
    The native `b2_upload_file` documents no precondition header.
    A July 2025 Proxmox patch reports that B2 fails puts that carry `If-None-Match`.
  - Not tested: whether two simultaneous uploads to one name both survive, and whether B2 has some other way to make a write conditional.
  - The Hub classifies the dropped connection as "outcome unknown", so cod-sync would retry a write that cannot succeed.
- **Probes on Cloudflare R2 (one test account, November 30):**
  - Bucket creation, signed reads, and both conditional writes work (`If-None-Match: *` and `If-Match`, 412 on mismatch).
  - `PutBucketPolicy` and `PutBucketAcl` return `501 NotImplemented`; an anonymous S3 `GetObject` returns `400 InvalidArgument`.
  - One R2 API token gives both S3 access (its ID is the access key, the SHA-256 of its value is the secret) and Cloudflare API access.
  - Cloudflare's API turned on a bucket's `pub-<random>.r2.dev` domain, given the jurisdiction header `cf-r2-jurisdiction: us` that the endpoint's host names.
    An anonymous HTTPS GET through it worked about 3 seconds later.
  - Design for using this: `BranchScoped/r2-public-reads-design.md`.
- **The two-person experiment passes with Alice and Bob both on R2** (one test account, two buckets each, November 30).
  Teammates read each other through signed `r2.dev` read URLs, and the owners write through S3 with conditional writes.
  That run set up Alice's Core berth by hand, because nothing else ran explicit setup for the team creator's Core.
  Now the experiment calls `reconcile_team_route` after `create_team`, which sets up storage before the first announcement (see the design note).
  That flow also passed on R2 (same account, November 30), with invitations requiring a ready route.
- **ntfy.sh works between the two Hubs** (same R2 run setup, both Hubs on `https://ntfy.sh`, November 30).
  Bob's Hub logged `ntfy push received` within 30 seconds of Alice's Files push, with polling set to once an hour.
  The run checks only that the push arrived and started a watcher pass; Bob's read of Alice's change is a separate step.
  Both Hubs used one ntfy server, so how teammates agree on a server is still open.
  Not yet tried: two separate accounts, or a second provider.
- **ntfy limits requests per client address, and Hubs on one network share one** (December 1).
  A later R2 run failed because ntfy.sh refused Alice's publishes with `429 Too Many Requests`, so Bob's Hub heard nothing.
  A local ntfy in Docker refused them the same way.
  Its default allows 60 requests from one address and then refills slowly; request 61 to a fresh server got `"limit reached: too many requests"`.
  All the experiment's Hubs run on one machine, and they made about 45 publishes in the `bob-online` run, plus their subscriptions, so the `bob-offline` run ran out.
  The experiment now uses the local ntfy with a larger allowance, unless the providers file names a server.
  Not checked: whether ntfy.sh's limit is the same 60.
  The same could happen to a real team: each Hub published 12 to 21 times in one short run, and a household's devices behind one router share an address.
  A refused publish is logged only at debug level, and the receiver doesn't hear about the change until its next poll.
- **Both two-person runs pass on Cloudflare R2 with the local ntfy** (December 1, 347 seconds for the two runs together).
  This was the first R2 run with the Hub retrying reads that a new `r2.dev` domain refuses, and with the watcher and peer-read fixes from review.
  Only the pass/fail summary was kept.
- **Four devices pass on Cloudflare R2 with the local ntfy** (December 1, 424 seconds for the two runs together).
  Both runs end with Bob linking a second device while everyone is online; the two second devices then each read a Files change the other published.
  This is the branch's finish line except for ntfy: the run used a local ntfy server, not ntfy.sh.
  Only the pass/fail summary was kept.
- **Teammates can send sender keys to a new device only after that device pushes Core** (local MinIO, December 1).
  A linked device's prekey bundle reaches teammates only through its own Core push.
  The first device's push, which carries the link, does not include it.
  In a first draft of the four-device run, Alice's devices fetched Bob's Core after his first device's push and before his second device's.
  They trusted the new device but had no bundle for it, so their Hubs skipped it when sending sender keys (`redistribute_sender_key` lists it as skipped, and the Hub ignores that list without logging it).
  They don't try again until they fetch Bob's Core after the new device has pushed.
  The experiment now has the new device send its distributions, push Core, and only then has Alice's devices fetch; Alice's second device already ran in that order.
  A real team has no such script, so a teammate who fetches at the wrong moment silently can't send the device their keys until a later fetch.
- **Alice's second device works only if Bob is online while it joins** (local MinIO, December 1).
  In the `bob-online` run, Bob integrates Alice's Core after her first device signs the laptop's link and before the laptop publishes; he then reads the laptop's Files change.
  In the `bob-offline` run, Bob is away from before the link until the laptop has published Core and Files.
  His first fetch of Alice's Core then fails: `latest-link.yaml` lacks the laptop's sender key.
  Both of Alice's devices write her Core to one bucket, so the laptop's push replaced the newest link with one under its own sender key.
  Bob's Hub reads sender keys only from devices he trusts, and he could learn to trust the laptop only from that Core.
  So Bob cannot recover through the current discovery path; the experiment records this as a strict expected failure.
  **Update (December 1):** device introductions fix this, and the `bob-offline` run now passes with Alice's first device offline when Bob returns.
  The failed read names the laptop; Bob's Manager fetches the laptop's distribution, whose Constitution events introduce it, and reads again.
  See `BranchScoped/device-introduction-design.md`.
- **The `bob-offline` run passes on Cloudflare R2** (Alice and Bob both on R2, December 1, 85 seconds).
  Alice's second device joined her identity by reading her NoteToSelf through the bucket's `r2.dev` read URL, which the welcome bundle now carries.
  Bob then trusted that device through its distribution's introduction, with Alice's first device offline, and read its Files change.
  Only the pass/fail summary was kept; the step report was not.
  The `bob-online` run also passes on R2 (December 1, 154 seconds; again only the summary was kept).
- **A later Core push from Alice's first device does not restore Bob's access** (local MinIO, December 1; probe in `Scratch/republish_probe/`, which Git ignores).
  The first device met three obstacles in turn:
  1. It could not read the bucket's newest link either, because its Hub rejected the laptop's distribution: "Distribution payload consumed an unavailable one-time prekey".
     Bob's earlier distribution to the first device had used the first one-time prekey in its published bundle, and the laptop then used the same one.
     This is the collision described in `Experiments/autonomous_bootstrap/prekey_consumption/README.md`, now seen in the real flow.
     The probe worked around it by republishing the first device's bundle before the laptop joined.
  2. With the laptop's key, its publish stopped with `integration_required`: the bucket's head was the laptop's.
     `integrate_core_events` unions the laptop's events, but the Manager has no operation that merges Core Git histories (#185, #48), so the publish refused again.
     The probe stood in for that operation with a signed `git merge -s ours` that kept the integrated `core.db`.
  3. The publish then succeeded, and Bob could read the newest link.
     But Bob's fetch walks back through every link since the head he knows, and failed at `L-de9182b3745151b0.yaml`, which the laptop had encrypted.
  So once a device Bob does not trust has published into a chain, no later publication by a trusted device makes that chain readable to him.
- **Sketch for providers without conditional writes (deferred):** rely on versioning, then detect.
  1. A device uploads a new head with a plain write; the head records the head it replaced.
  2. It lists the head's versions.
  3. Another version is a conflict only if it replaced the same head as ours.
     A version that replaced ours is the normal case: another device built on our write, and we only need to pull.
  4. On a conflict, both versions are still stored; the device merges them or shows the conflict to its person.
  Open details: how versions are ordered, how long old versions are kept, and who may list versions (teammates reading anonymously probably can't).
  This is a second publish path in cod-sync, which is too much for now.

## Open questions

- Which providers can we get two accounts on?
  So far: one free account each at Backblaze B2 and Cloudflare R2.
- Which provider do we try next?
  It needs both conditional writes and public reads.
  R2 documents conditional writes, but serves public reads only through a separate public URL.
- How many setup steps outside Small Sea does each provider cost a person?
  Steps like creating an API key, adding payment history, or turning on a public URL quickly limit the audience to enthusiasts.
- Do Dropbox or Google Drive matter for the first demo, or is S3-compatible storage enough?
- Where do the four devices run: separate machines, or separate installation directories on one machine?
