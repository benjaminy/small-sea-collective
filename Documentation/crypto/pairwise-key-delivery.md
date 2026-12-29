# Delivering a key to one device

When Alice's laptop gives Bob's phone a key, it uses code named after Signal's X3DH and Double Ratchet.
What runs is simpler than either name suggests: one sealed message, signed by the laptop, that nobody answers.
That may be a good design for Small Sea.
We never chose it, though, and some of our documentation claims protection that only the fuller protocols provide.

This account describes commit `488cd8c` (December 19, 2026).
It records what the code does, where it came from, and which choices look worth reopening.
It changes nothing.

## Sources

| Source | Revision read |
| --- | --- |
| [X3DH](https://signal.org/docs/specifications/x3dh/) | Revision 1, 2016-11-04 |
| [Double Ratchet](https://signal.org/docs/specifications/doubleratchet/) | Revision 4, 2025-11-04 |
| [HPKE, RFC 9180](https://www.rfc-editor.org/rfc/rfc9180) | §9.7.4 only, as a comparison |

X3DH lets Alice agree on a secret with Bob while he is offline, using public keys he left on a server.
The Double Ratchet then protects a conversation.
Each reply mixes in a fresh key, so someone who copied a device's keys can eventually be shut out again.

## What runs today

Four paths hand a key to another device.
Only the first two use X3DH and the ratchet.

| Path | Protection | Authenticated by |
| --- | --- | --- |
| Sender-key redistribution, `redistribute_sender_key` | X3DH with the signed prekey alone, then one ratchet message | Team-device signature over the whole artifact |
| Linked-device bootstrap, `create_linked_device_bootstrap` | X3DH with a one-time prekey, then one ratchet message | Team-device signature over the whole response |
| Identity bootstrap, `seal_welcome_bundle` | X25519, HKDF, and ChaCha20-Poly1305 to the joining device's key | Device signature inside the encryption, plus a comparison by the person |
| Invitation token (one copy of Core, not lasting keys) | None; the token is encoded, not encrypted | Whoever carries the token; see below |

The first three are in [provisioning.py](../../packages/small-sea-manager/small_sea_manager/provisioning.py), built on [Cuttlefish](../../packages/cuttlefish/README.md).

### One redistribution, step by step

1. Bob's phone publishes a prekey bundle in the team's Core, signed by its team-device key.
2. Alice's laptop generates a new X3DH identity for this delivery alone.
   It runs X3DH against Bob's signed prekey and ignores any one-time prekeys.
3. The laptop starts a ratchet and encrypts one message.
   The message holds its sender key, any message keys a resend must carry, and the Constitution events it knows.
4. The laptop signs the result with its team-device key and uploads it.
   It doesn't save the ratchet state.
5. Bob's phone checks the signature, decrypts, checks that the contents match the envelope, and installs the sender key.
   It discards the ratchet state.

Linked-device bootstrap follows the same shape.
The joining device saves its ratchet state, but nothing ever sends a second message with it.

## Where it came from

| Date | Commit | What happened |
| --- | --- | --- |
| March 21 | `64367a2` | The package skeleton says Cuttlefish follows PQXDH, Signal's post-quantum successor to X3DH. |
| March 25 | `614a1ae`, `1ba666a` | The Double Ratchet and X3DH arrive. The post-quantum part is deferred. |
| April 13 | `51f5efe`, `354fbb6` | Linked-device bootstrap, then redistribution, start using them. Each sends one ratchet message. |
| December 1 | `9ad7005` | Redistribution stops using one-time prekeys; see [two senders, one bundle](../prekey-collision.md). |

In the first version of linked-device bootstrap, the joining device did answer.
Its answer was signed but not encrypted, so it never advanced the ratchet.

The March README called any deviation from Signal "a deliberate research decision that needs a documented justification".
The December change has one.
We found none for the other departures below.
The March commits credit Claude models as co-authors, and nothing records which reference text the code was written from.

**Classification.**
We *adopted* X3DH's key derivation.
We *adapted* the way it is used for delivery.
The Double Ratchet is *adapted* code whose distinguishing feature never runs.

## Where we depart from the sources

### Nobody replies, so the ratchet never heals (D1)

The Double Ratchet recovers from a compromise when each side receives a new ratchet key from the other (§2.3).
We send one message, so that never happens.
The Cuttlefish README says the ratchet "provides forward secrecy and post-compromise recovery".
The module can, but neither path that calls it gets post-compromise recovery.

Replies would be awkward here.
Two devices would each have to store a session for every peer, send messages only to keep it fresh, and survive being restored from an old backup.
We don't know of a decision that weighed this.

### The X3DH identity doesn't identify the sender (D3)

In X3DH, Alice's long-term identity key helps prove who she is.
Ours is created for one delivery and thrown away, so it proves nothing.
The team-device signature identifies the sender instead.

That loses X3DH's deniability: the signed artifact is lasting evidence of who sent it.
Under D3 we may want exactly that.

### The encryption leaves out two inputs the specifications include

- X3DH §3.3 binds both parties' identity keys into the first message's authenticated data.
  Our callers bind the team and device or bootstrap IDs instead.
- Double Ratchet §3.4 binds the message header.
  `ratchet.py` doesn't, and its list of deviations doesn't mention it.
  In a probe, `decrypt` accepted a message whose `previous_chain_length` had been changed.

In both callers the outer signature covers the header and the sender's X3DH message, so that edit would fail there.
The signature covers the target device and the signed prekey's ID, but not the recipient's X3DH identity key.
We haven't looked for an attack on either gap.
Any new caller that trusted `ratchet.py` without an outer signature would be exposed to the second.

### The signed prekey may live for years (D1)

X3DH suggests replacing the signed prekey weekly or monthly (§3.2).
A Small Sea device replaces its own only when it removes a teammate, then keeps the old private key for 30 days.
A device that never removes anyone never replaces it.

Without a one-time prekey, someone who later obtains the recipient's X3DH identity key and that signed prekey can open every recorded delivery made to it (X3DH §4.6).
A storage provider can keep all of them.

### There is no post-quantum protection

Every exchange uses X25519 alone.
A provider could store deliveries now and open them if X25519 is ever broken.
[Open architecture questions](../open-architecture-questions.md) still lists PQXDH among the settled decisions, which is wrong about the code.

## Forward secrecy protects little here (D4)

This changes how much the departures above matter.

Forward secrecy for a delivery means that copying Bob's phone later doesn't open the old envelope.
But Bob's phone keeps the contents of the envelope.
[The Hub retains message keys](sender-keys.md#the-hub-keeps-what-the-ratchet-discards) so that Bob can read stored work again.
They sit in the same local database as the keys that open the envelope.

So a thief who copies that database usually gains nothing more from the recorded delivery.
The installed record already opens what the delivery would have opened.
One-time prekeys, prompt prekey rotation, and a running ratchet would all guard a door beside an open window.

We argued this from the code and haven't tested it.
We know of three cases where the delivery could still reveal more:

- `remove_teammate` deletes the removed devices' records on the device that runs it.
  A recorded delivery could bring those keys back while its prekey survives.
- The phone hasn't collected the delivery yet.
- The phone already held the chain at a later position from another source, so the delivery installed nothing.

If we later let devices forget old keys, forward secrecy for deliveries starts to matter again.

## The invitation token

The token carries one secret: a key that opens one copy of Core, made for that invitation.
Anyone who sees the token, and can download from the inviter's storage, can read Core's history up to that point.
The inviter's signature covers the key and the copy's SHA-256.
Bob gets Alice's real keys through an ordinary delivery, after her Manager admits him.

Micro tests in `packages/small-sea-manager/tests/test_core_peer_fetch_encrypted.py` show that:

- Bob's Manager collects that delivery without having any of Alice's keys first, and then reads her later updates.
- Someone with a leaked token opens only that copy of everything in Alice's storage, and Alice's Hub leaves no keys for them.
- An exchanged copy, or a token altered to name another one, is refused.

Until December 28, 2026, the token carried the inviter's sender key and its saved message keys in readable form, so a leaked token opened later uploads too.

**Open experiment for [#264](https://github.com/benjaminy/small-sea-collective/issues/264).**
Give Bob an empty store and copies of the provider's encrypted objects.
Save the bytes he receives at invitation, acceptance, final admission and first sync separately.
At each step, check which objects he can decrypt with those bytes, including fields the importer ignores.
The tests above cover an invitation that Alice never finalizes.
Repeat with an expired invitation and a revoked one.
Compare the first readable object with the point where Alice's Manager authorizes access.

## What we know, and how

| Claim | Evidence |
| --- | --- |
| Two senders can use one bundle, in either order, and a replay installs nothing | Micro tests in `packages/small-sea-manager/tests/test_shared_bundle_distributions.py` |
| The recipient's identity key and signed prekey reopen a delivery made without a one-time prekey | Probe against Cuttlefish, December 19 |
| The ratchet alone accepts a changed `previous_chain_length` | Same probe |
| Neither path sends a ratchet reply | Read in the code |
| A stolen database already holds what its deliveries contained | Argued from the code, not tested |
| The missing authenticated inputs are harmless behind the outer signature | **Unknown** |

## Choices worth reopening

We picked these pieces about nine months ago, with little knowledge of how comparable systems work.
These are possibilities, not recommendations.

**Call it a one-shot envelope.**
Replace X3DH and the ratchet with a standard construction such as HPKE, and keep the team-device signature.
HPKE gives no forward secrecy against the recipient's key being stolen (RFC 9180 §9.7.4), so a device would still have to rotate that key.
We already maintain a homemade construction of this kind for identity bootstrap, and one reviewed design might replace both.

**Keep a real session between devices.**
This could restore security after a compromise, which an envelope can't do.
It costs state for every pair of devices, regular replies, and a rule for devices restored from backup.
It is hard to justify while each device keeps every message key it has used.

**Stop delivering one key per sender.**
Keybase and p2panda's data scheme [share keys for a whole group](../history-access-prior-art.md#shared-stores).
There would be fewer deliveries, and we would need another way to show who wrote what.
The choice belongs with the [Sender Keys questions](sender-keys.md#choices-worth-reopening).

**Leave it alone for now.**
The outer signature does the work we depend on.
In that case, correct the claims and list the missing inputs in the code.

Three results would help us choose:

- whether a device can forget old keys and still let its owner read old work
- whether recovery after a silent compromise is something we intend to promise
- whether the missing authenticated inputs allow an attack
