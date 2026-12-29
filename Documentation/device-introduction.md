# Introducing a new device to a teammate who missed its link

**Status (December 1):** implemented, and the `bob-offline` run of `Experiments/real_providers/test_two_people.py` passes with Alice's first device offline when Bob returns.
Decisions made while building it:
the events travel inside the distribution's encryption;
the receiver accepts the sender only if its anchored authority view names the expected teammate, and only that teammate, as the owner;
distributions live in the team's Core berth whichever session handles them;
the Manager reads one through a Manager-only endpoint that takes the teammate and sender device, and checks the device and chain before writing anything.
Micro tests: `packages/small-sea-manager/tests/test_device_introduction.py` and `packages/small-sea-hub/tests/test_runtime_watch.py`.
Not addressed: caching hints that lead nowhere, and a distribution path that names the chain, so a sender's older chain stays reachable after it rotates.

**Update (December 29):** [lasting upload keys](crypto/keys-for-kept-work.md) replaced Sender Keys, and the introduction now travels with them, at `runtime/upload-keys/<bob device>/<laptop device>.json`.
A computer that Bob already knows can now introduce another of Alice's in the same way.
The path no longer names a chain, so that problem is gone.
The rest of this note describes the older code.

## The problem

Bob trusts Alice's first device, then goes offline.
Alice links a laptop, and the laptop publishes Core and Files to the bucket both of her devices share.
When Bob returns, the newest link in Alice's Core is under the laptop's sender key.
Bob's Hub fetches sender-key distributions only from devices he already trusts.
Bob can learn to trust the laptop only by reading that Core, so he is stuck.
The `bob-offline` run of `Experiments/real_providers/test_two_people.py` shows this; see the branch notes.

## Scope of the first design

One missed device link, and nothing else changed while Bob was away:

- Bob trusts Alice's first device and goes offline.
- Alice links the laptop.
  The laptop publishes Core and a Files change.
  Alice's first device goes offline.
- Bob returns.
  He should establish that the laptop belongs to Alice, read her Core, and accept the laptop's signed Files commit.

One negative case: Bob has already integrated Alice's removal from the team.
Replaying the laptop's introduction must leave that removal in force, and Bob must not read the laptop's Core.
The projection has teammate removal (`record_teammate_removal`) but no device revocation, so this is the removal we can test.

A general certificate-chain format can wait until these two cases show what evidence has to travel.

## Proposed flow

1. **Bob's fetch fails with a hint.**
   The unreadable link's sender header names the laptop's device key ID and chain ID.
   Today that reaches the Manager only inside the text of `PeerSenderKeyUnavailableError`.
   The Hub would return the two IDs as fields instead.
   They are an *untrusted lookup hint*: nothing has authenticated the header yet.
   A forged header can only send Bob looking for an object that is missing or fails the checks below.

2. **The Hub fetches the candidate introduction from storage Bob already reads.**
   The laptop already uploads its distribution for Bob to Alice's bucket at
   `runtime/redistribution/<bob device>/<laptop device>.json`.
   Given the hint, Bob's Hub can fetch that path from Alice's known route without listing the bucket or changing the cod-sync layout.
   The Hub does only the I/O; it decides nothing about trust.

3. **The introduction is the constitution events that link the laptop.**
   The admission package already carries Alice's constitution events, signed by the devices that made them.
   Bob's Manager already checks them with `verify_event` and `check_event` and stores them with `store_and_project`.
   The laptop holds the same events, including the `add_device` event and key certificate that Alice's first device signed when it linked the laptop.
   The laptop would include its constitution events in each distribution it sends to a teammate.
   Bob's Manager would verify, check and project them against his own Core, exactly as for an admission package.
   Those events are what prove the link; the laptop's own signature on the distribution adds nothing to that proof.

4. **The Manager decides.**
   Projection applies Bob's existing team authority.
   If Bob already knows Alice was removed, or the events conflict with what he holds, the Manager refuses them and the laptop stays untrusted.
   If they project, Bob's Core now trusts the laptop, by the same rule that would have applied had he read it from Alice's Core.

5. **The Hub retries the ordinary read.**
   The laptop is now trusted, so the Hub accepts its distribution, installs its sender key, and reads the latest link.
   The ownership check in `decrypt_group_payload` is unchanged: Bob's accepted Core must associate the laptop with Alice before the Hub releases plaintext.
   Bob then integrates Alice's Core as usual, which brings the laptop's workhorse delegation, and reads the Files commit.

This keeps one rule for who may act for Alice: the projection of signed constitution events in Bob's Core.

## Questions the design has to settle

- **Which events travel.**
  The simplest choice is every constitution event the laptop holds, as the admission package does.
  If Alice changed the constitution in other ways while Bob was away, the `add_device` event may depend on events Bob lacks; sending everything avoids that.
  The size grows with the team's history, which is acceptable for now.
- **Whether the events travel in the clear.**
  Distributions keep their routing metadata in the clear and encrypt the key material.
  Constitution events in the clear would publish Alice's device keys and teammate ID to anyone who can read her bucket, which Core's encryption hides today.
  Putting them inside the ratchet-encrypted part keeps them private to Bob, at the cost of decrypting before deciding trust.
  Decrypting first is safe, because nothing is installed until the Manager accepts the events.
- **Who drives the retry.**
  The Manager owns membership decisions, so it should drive: catch the hint from `fetch_teammate_core`, ask the Hub for the artifact, evaluate the events, then fetch again.
  The Hub's watcher would not try to resolve this on its own.
  The open detail is whether the Manager reads the artifact through `/peer_cloud_file` or a new narrow Hub endpoint, and in which berth the runtime artifacts live.
- **Repeated failures.**
  A hint that leads nowhere should not make every fetch repeat the lookup.
  For the first experiment one attempt per fetch is enough; caching negative results can wait.

## Experiments that would settle it

1. The scoped case above, as a third variant of the real-provider experiment, with Alice's first device stopped before Bob returns.
2. A micro test for the negative case: Bob integrates Alice's removal, then receives the laptop's distribution with its events.
   The Manager refuses them, the laptop stays untrusted, and the removal stays in Bob's Core.
3. Checked (see the branch notes): a later Core push from Alice's first device does not restore Bob's access.
   Bob's fetch must decrypt every link since the head he knows, including the laptop's, so the introduction has to come before any of the laptop's links can be read.
   The check also hit the one-time prekey collision in the real flow, and found that the Manager cannot yet merge Core histories that two of a person's devices published.

## Known limits this does not address

- A device that loses its bundle row restarts at generation 1 (see the Manager spec).
