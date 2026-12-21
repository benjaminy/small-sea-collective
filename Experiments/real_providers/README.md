# Teammates on real cloud storage

Can Alice and Bob collaborate when each controls their own storage and neither gives the other an account credential?

`test_two_people.py` runs two people, each with two devices, each person on their own storage.
Without configuration it gives each person a local MinIO server and starts a local ntfy server in Docker; its docstring explains how to point it at real providers.
On December 1, both four-device runs passed with Alice and Bob using separate buckets in one Cloudflare R2 test account and all four Hubs using a local ntfy server.
The two runs took 424 seconds together.
Only the pass/fail summary was kept.
The aim was to find and remove the infrastructure cheats that only worked because every test shared one local MinIO.

## What the experiment does

1. Alice creates a team and invites Bob; each publishes a Files change that the other reads.
2. Alice links a second device, which publishes a change Bob reads.
   In the `bob-online` run, Bob learns about the device before it publishes.
   In the `bob-offline` run, Bob is away until the device has published everything, and Alice's first device is offline when he returns, so the device's sender-key distribution must introduce it ([device introductions](../../Documentation/device-introduction.md)).
3. With everyone online, Bob links a second device, and the two second devices each read a change the other published.

Each person's devices write into one bucket, so a reader walks links from both of that person's devices and needs both their sender keys.

## How teammates read each other's storage

A storage announcement may carry a read URL: an HTTPS base URL under which a teammate's Hub can fetch an object by its key.
Readers use it when set, and the protocol's own reader otherwise.
R2 needs it, because it refuses anonymous S3 reads; see [public reads on R2](../../Documentation/r2-public-reads.md).
Invitations and welcome bundles carry the same route, so an invitee's and a new device's first reads follow the same rule.

How to judge a read model: suppose Bob has Alice's invitation, Alice publishes another change, and then her devices go offline.
Can Bob use only what he already has to fetch the current `latest-link.yaml` and the newly named bundle it points to?
Each publication writes a new bundle name, so access to one object can't reach the next change; a reader needs the whole folder or prefix.
This rules out presigned URLs, which are per object and expire.

## Providers

- **Cloudflare R2 works** (one test account, November 30 to December 1).
  - Bucket creation, signed reads, and both conditional writes work (`If-None-Match: *` and `If-Match`, 412 on mismatch).
  - `PutBucketPolicy` and `PutBucketAcl` return `501 NotImplemented`; an anonymous S3 `GetObject` returns `400 InvalidArgument`.
  - One R2 API token gives both S3 access (its ID is the access key, the SHA-256 of its value is the secret) and Cloudflare API access.
  - Cloudflare's API turns on a bucket's `pub-<random>.r2.dev` domain, given the jurisdiction header `cf-r2-jurisdiction: us` that the endpoint's host names.
  - A newly turned-on `r2.dev` domain refuses some reads with 401 for about a minute, so the Hub retries a 401 from any read URL once a second for up to 90 seconds (`probe_r2_dev_enable.py` measures this).
  - Cloudflare describes `r2.dev` as rate-limited and meant for development; the production route is a custom domain.
- **Backblaze B2 can't publish** (one free account, endpoint `s3.us-east-005`, November 30).
  - B2 refused `PutBucketPolicy` with `AccessDenied`; the Hub falls back to the canned ACL `public-read`.
  - B2 then refused `PutBucketAcl` with `AccountProblem`.
    The account owner found that B2 requires payment history for public buckets.
    After they made one bucket public through the dashboard, the Hub's ACL call succeeded on new buckets.
    Whatever unblocked it, every B2 user who publishes this way would face the same requirement.
  - B2 accepted requests signed for region `us-east-1`, even though its endpoint names `us-east-005`.
  - Conditional writes fail: with boto3 1.40.53, B2 closed the connection (`ConnectionClosedError`) for `If-None-Match: *` (with either checksum setting) and for `If-Match` with a wrong or the current ETag.
    Plain uploads worked; two plain uploads to one name kept both, as two versions.
  - Backblaze's documentation lists conditional requests neither as supported nor as unsupported, and the native `b2_upload_file` documents no precondition header.
    A July 2025 Proxmox patch reports that B2 fails puts that carry `If-None-Match`.
  - Not tested: whether two simultaneous uploads to one name both survive, and whether B2 has another way to make a write conditional.
  - The Hub classifies the dropped connection as "outcome unknown", so cod-sync would retry a write that cannot succeed.
- **AWS S3 is untested.**
  From memory, not checked: new buckets block public bucket policies by default, so `put_bucket_policy` will probably fail unless the account turns that off.
- **Dropbox and Google Drive had no working peer read when this experiment started** (November).
  Dropbox peer reads used the reader's own token with the writer's folder prefix, which works only if both people share one account.
  The Google Drive adapter serves only a person's own storage.
- **Alice on Google Drive and Bob on Dropbox collaborated, one device each** (December 18; one run, one test account per provider, 170 seconds).
  The Hub's index adapters ([design notes](../../Archive/design-record-dropbox-drive-hub-index/design.md)) replaced those reads.
  Every step up to the second devices passed: Alice's Drive folder and index created with IDs the Hub got from Drive, Bob's acceptance of her invitation, Bob's Dropbox berth, each person's Files change read by the other through the other's index, ntfy pushes, and Bob's sender-key distribution reaching Alice after she came back online.
  Alice's Hub authorized both of Bob's signed commits.
  That run stopped before linking second devices, because identity bootstrap then supported only S3 and R2.
  Each person's section named the provider's OAuth section (`provider = "gdrive"`), chosen with `SMALL_SEA_PEOPLE`; the test's docstring explains.
  The run recorded no timing per step.
- **With bootstrap on Drive and Dropbox, all four devices worked** (December 18; one run each of bob-online and bob-offline, 943 seconds together, against 424 seconds for R2 on December 1).
  Each second device joined its person's identity by reading NoteToSelf through the index, joined the team, delivered and received sender keys, and read a change published by the other person's second device.
  In bob-offline, Bob learned about Alice's second device from its sender-key distribution while her first device was offline.
  Alice's second device signed in to Drive separately (its own refresh token, same app and account) and published into the folder her first device's sign-in created; Bob's second device reused his Dropbox token.
- **Where a Drive and Dropbox run's time goes** (December 18; one timed bob-online run, Alice on Drive, Bob on Dropbox; 455 seconds of steps, against 36 on MinIO).
  The four Hubs made 1,532 provider calls taking 1,220 seconds in all (Hubs run at once, so this exceeds the run's length).
  - Reading `signals.yaml` took 49% of that: 939 reads, 600 seconds, about 0.55 to 0.8 seconds each. Most come from the watcher passes described under "Other findings".
  - Reading runtime artifacts took another 18%.
  - A create on Dropbox took about 6.5 seconds (links, bundles, a first `signals.yaml`, a new runtime artifact), against 1.1 seconds for a compare-and-swap of an existing `signals.yaml`: the three-step create, with its index update, costs about six times as much.
  - A create on Drive took about 2.8 to 3.4 seconds, against about 1 second for a compare-and-swap.
  - So one publication (a bundle, a link and the head) costs roughly 16 seconds on Dropbox and 7 on Drive in provider calls alone.
  - Anonymous reads through an index took about 0.7 seconds for a link or a bundle.
  This run's report labels a create of a link or bundle `upload_if_match`, because the Hub passes `"*"` to it; later runs label it `create`.
  Its per-step figures also count some calls twice: a call logged in the second one step ends and the next begins went to both steps (1,671 calls and 1,310 seconds across steps, against the summary's 1,532 and 1,220).
  The numbers above come from the summary, which counted each call once; later reports give each call to one step.

## ntfy

- **Bob's Hub received a push through ntfy.sh** (November 30).
  With polling set to once an hour, Bob's Hub logged an incoming push within 30 seconds of Alice's Files push.
  That version of the experiment counted incoming pushes on any topic.
- **ntfy limits requests per client address, and Hubs on one network share one** (December 1).
  A later R2 run failed because ntfy.sh refused Alice's publishes with `429 Too Many Requests`.
  A local ntfy refused them the same way: its default allows 60 requests from one address, then one more every 5 seconds.
  ntfy's documentation ([limitations](https://docs.ntfy.sh/publish/#limitations), [rate limiting](https://docs.ntfy.sh/config/#rate-limiting), read December 2) adds:
  - On ntfy.sh, an address may publish 250 messages in any rolling 24 hours.
  - An address may keep 30 subscriptions open by default.
  - A refused request gets a 429, sometimes with a `Retry-After` header.
    The Hub logs neither the response body nor that header, so we can't tell which limit refused the R2 run.
  - ntfy.sh may temporarily ban an address that keeps exceeding the limits.
  - Clients can publish and subscribe anonymously or with a username and password or an access token.
    A new account has no tier, and the docs suggest it gets the default limits; paid tiers raise the daily limit to 2,500, 20,000 or 50,000 messages.
    The Hub publishes anonymously.
- **Decision (December 2): use a local ntfy server for development and testing.**
  ntfy is conceptually simple, and the public server's limits get in the way of repeated runs.
  The experiment starts one in Docker with a larger allowance, unless the providers file names a server.
- **Risk for real teams:** each Hub published 12 to 21 times in one short run, every signal change is a publish, and a household's devices share an address.
  Ordinary use could plausibly exceed 250 a day; a refused publish is logged only at debug level, and teammates don't hear about the change until their Hub's next poll.
- **Teammates must share an ntfy server.**
  The topic is `ss-<berth_id>`, and each Hub publishes to and subscribes at the server in its own participant's `notification_service` row.
  Nothing tells a teammate which server another member uses, so two people on different servers never hear each other (#314).

## Other findings

- **Teammates can send sender keys to a new device only after that device pushes Core** (local MinIO, December 1).
  A linked device's prekey bundle reaches teammates only through its own Core push; the push that carries its link does not include it.
  A teammate who fetches between the two trusts the new device but has no bundle for it, so their Hub skips the device when sending sender keys, without logging it.
  The Hub doesn't try again until it fetches a Core that has the bundle.
  The experiment orders its steps to avoid this; a real team has no such script (#315).
- **Once an untrusted device has published into a chain, later publications by trusted devices don't make it readable** (local MinIO, December 1).
  A probe had Alice's first device publish Core again after her new device, which Bob didn't yet trust, had published.
  Bob could then read the newest link, but his fetch walks back through every link since the head he knows, and failed at one the new device had encrypted.
  Device introductions now let Bob learn about the new device; this limit remains.
  The same probe hit two other obstacles: one-time prekey collisions, since removed ([two senders, one bundle](../../Documentation/prekey-collision.md)), and the Manager's lack of an operation that merges Core Git histories (#185, #48).
- **Alice's Core fetch of Bob succeeded, although the November 24 probe predicted "No skipped key for iteration 1".**
  The run doesn't show which of Bob's earlier links she downloaded or decrypted.
  To settle it, record the link paths Alice's fetch requests and the Git head where it stops, and compare them with the probe.
- **Core integration now copies signed storage announcements** (#150), without checking signatures.
  Because rows arrive unchecked, an announcement row's primary key is its whole content, so a forged copy can't occupy the real row's ID; route selection skips rows that don't verify.
- **A Hub reads signals far more often than its watcher interval suggests** (local MinIO, December 18; one bob-online run).
  With the interval set to an hour, Bob's Hub ran 84 watcher passes in about 40 seconds, each started by an ntfy push, and each pass read between 16 and 42 `signals.yaml` files, often the same file several times.
  In all, it read Alice's signals 822 times and its own 708 times.
  On MinIO each read takes milliseconds, so the run took 36 seconds of steps; on Drive or Dropbox each read is at least one HTTP request to the provider, and the passes run one at a time under the watcher lock.
  This is the Hub's watcher, not a provider; it is recorded here because a provider makes it expensive.
  Not yet known: why one pass reads the same file several times (one read per watched session is a guess).
  On the real Drive and Dropbox, `signals.yaml` reads took about half of all provider time (see "Where a Drive and Dropbox run's time goes").
  [#318](https://github.com/benjaminy/small-sea-collective/issues/318) tracks the [watcher follow-up](../../Archive/design-record-dropbox-drive-hub-index/watcher.md).

## Deferred

- **Providers without conditional writes:** rely on versioning, then detect.
  1. A device uploads a new head with a plain write; the head records the head it replaced.
  2. It lists the head's versions.
  3. Another version is a conflict only if it replaced the same head as ours.
     A version that replaced ours is the normal case: another device built on our write, and we only need to pull.
  4. On a conflict, both versions are still stored; the device merges them or shows the conflict to its person.

  Open details: how versions are ordered, how long old versions are kept, and who may list versions (teammates reading anonymously probably can't).
  This is a second publish path in cod-sync.
- **A real-provider mode for the sandbox** that takes credentials instead of starting MinIO.
- **Nextcloud as a local test provider beside MinIO, if a later read model uses share links.**
  Nextcloud shares through public links that need no account, close to how Dropbox and Google Drive share, and it speaks WebDAV, so it would expose code that quietly assumes S3.
  Costs: a new Hub WebDAV adapter, Docker as a test prerequisite, and slower fixtures than MinIO.
  Check first that it honors `If-Match` and create-only-if-absent writes.

## Open questions

- Can [the two-person run](test_two_people.py) drop the Hub restarts that prompt sender key distribution before publication?
  Remove one restart at a time, beginning with delivery from a linked device to the sibling that authorized it.
  The [signed Files demo](../../packages/ssc-files/Documentation/two-devices-one-participant.md#when-can-alice-close-the-laptop) covers that pair on MinIO.
  Test delivery to other teammates separately because linking only records an earlier starting position for the authorizing sibling.
  Check whether each reader can fetch and verify the first edit after the writer goes offline.
  Record when the writer published Files, the distribution and the signing delegation in Core.
- Which provider next (#313)?
  It needs conditional writes and some form of public read.
- How many setup steps outside Small Sea does each provider cost a person?
  Steps like creating an API key, adding payment history, or turning on a public URL quickly limit the audience to enthusiasts.
- Do Dropbox or Google Drive matter for a first demo, or is S3-compatible storage enough?
- How do teammates agree on an ntfy server (#314)?
  For example, a team-level setting, or a server URL in each member's announcement.
- Where should the four devices run for a demo: separate machines, or separate installation directories on one machine?
