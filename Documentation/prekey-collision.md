# Two senders, one published bundle

**Status (December 1):** option 6 is implemented, with a 30-day grace period for retired signed prekeys.
`packages/small-sea-manager/tests/test_upload_key_delivery.py` covers the case below, replay, and the grace period.
Still open: a periodic rotation schedule (today a device rotates only when it removes a teammate), and whether receipts can ever be pruned.
A review found three gaps, now settled:
the receiver checks effective removals, because the retained prekey could otherwise install a chain from a teammate removed after sending;
expired keys are deleted on every receive and runtime reconciliation, not only when an older key is looked up;
and a distribution that expires unreceived is not retried (see the corrected question below).

**Update (December 29):** these messages now carry [lasting upload keys](crypto/keys-for-kept-work.md) instead of Sender Keys, through `prepare_deliveries` and `receive_delivery`.
A receiver now also accepts keys from a teammate who has since been removed, because keys only open uploads.
Whether to accept the work is decided separately.

## The case

One recipient, Bob, publishes a prekey bundle and goes offline.
Two senders each build a sender-key distribution for Bob from that same bundle, upload it, and go offline:

- **S1**, a device Bob already trusts (Alice's first device).
- **S2**, a device linked after Bob left (Alice's laptop), whose ID Bob could not have anticipated.

When Bob returns, he must accept both distributions, in either order, without consuming any one-time secret twice, and without either sender coming back.

The device-introduction design sends the introduction inside S2's distribution, so whatever rule we choose here decides whether Bob can receive the introduction at all.

## What happens today

- `x3dh_send` (`cuttlefish/x3dh.py`) always takes the bundle's *first* one-time prekey.
- `redistribute_sender_key` (`provisioning.py`) calls it with the published bundle and a freshly generated X3DH identity for each distribution.
  The X3DH identity proves nothing about the sender; the sender's team-device signature on the artifact authenticates it.
- `receive_sender_key_distribution` decrypts and then marks that prekey consumed, in one SQLite transaction.
  A second distribution naming the same prekey fails with "Distribution payload consumed an unavailable one-time prekey".
- So the first distribution Bob processes wins and the other is lost until its sender builds a new one from a newer bundle.
  The republish probe hit exactly this in the real flow.
- Separately, `refresh=True` (run on teammate removal) replaces the signed prekey and every one-time prekey at once.
  Any distribution built from the previous bundle and not yet received then fails too, whichever prekey it used.

## Options against the case

1. **Republish between sends.**
   Ruled out by the case: Bob is offline, so nothing can change the bundle between S1's send and S2's.

2. **Partition the one-time prekeys among senders**, by reservation or by hashing the sender's ID to an index.
   Reservation works only for senders known when Bob publishes; S2 was not.
   Hashing chooses without coordination but collides by chance, so it reduces the failure without removing it.

3. **Random choice among the one-time prekeys.**
   Same as hashing: less likely to collide, still possible, so it still needs a rule for the collision.

4. **Sender retries after a fresh bundle.**
   Correct, but makes Bob wait for S2 to come back online.
   In the introduction case that means Bob cannot read Alice's Core until her laptop is online again.
   If we choose this, the dependency must be explicit and visible to Bob, not a silent failure.

5. **Keep a consumed one-time prekey's private key for a while.**
   Both distributions decrypt, but the key is no longer one-time, and the deletion rule becomes a retention policy.
   It gives the same protection as option 6 with more machinery.

6. **No one-time prekey in distributions: X3DH with the signed prekey only (recommended).**
   The X3DH specification allows this; Signal uses it when a recipient's one-time prekeys run out.
   Each sender uses its own ephemeral key, so S1 and S2 derive different secrets from the same bundle and share no consumable state.
   Bob accepts both, in either order, and neither sender has to return.

## What option 6 gives up, and what replaces it

- **Forward secrecy for distributions now lasts as long as Bob's signed prekey does.**
  Distributions sit in storage that anyone may read.
  Someone who later obtains Bob's X3DH identity private key and his signed-prekey private key can decrypt every distribution built from that signed prekey, and so read team content from those chain positions onward.
  A compromise of Bob's device would expose both, so deleting old signed prekeys still matters.
  With one-time prekeys, deleting each key after use closed that window per distribution.
  The replacement is to rotate the signed prekey and delete each old private key after a set period.
- **Rotation must not strand distributions in flight.**
  After rotating, Bob keeps the previous signed prekey's private key for a grace period, so distributions built from the old bundle still decrypt.
  The signed generation we just added lets peers adopt the new bundle reliably.
  The removal refresh would follow the same rule instead of discarding the old key at once.
- **Replay protection rests on receipts.**
  Without a consumed one-time prekey, a replayed distribution decrypts again.
  The Hub already skips a distribution whose (sender device, chain, target) receipt exists, so a replay installs nothing new.
  Receipts would have to be kept at least as long as the signed prekey that a replay could use.
- **The one-time prekey machinery would go unused by distributions.**
  Linked-device bootstrap generates its own single-use prekey per request and is not affected.
  Removing the now-unused bundle field and tables is a replacement we can make once this is decided.

## Questions to settle

- How long a signed prekey lives, and how long Bob keeps the previous one.
  Short periods shrink the exposure window; long ones tolerate senders that were offline for longer.
  A sender whose distribution is older than the grace period would need option 4's visible retry, which does not exist yet.
  Today the sender marks a distribution delivered when it uploads it, and that record keeps suppressing the same chain and target even after Bob publishes a newer bundle.
  So the delivery stays stuck; we defer recovery.
  Recovery would also have to give Bob the chain position he originally needed, not the sender's current one.
- Whether any distribution content needs the stronger guarantee, which would argue for a hybrid with a retry path.
  Nothing in the current case does.
- Whether receipts can be pruned at all once tied to signed-prekey lifetime.

## How to evaluate it before the four-device harness

A micro test with real Manager code and no network:

1. Bob publishes his bundle.
2. Alice's first device builds a distribution for Bob from it.
3. Alice links a laptop, and the laptop builds a distribution for Bob from the same bundle.
4. Bob receives both, in one order in one run and the other order in a second run.

Today the second distribution in each run fails.
Under option 6 both are accepted, and a replay of either installs nothing.
A second test rotates Bob's signed prekey between steps 3 and 4 and checks that both distributions are still accepted during the grace period and refused after it.
