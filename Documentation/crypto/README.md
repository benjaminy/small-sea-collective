# Cryptography in Small Sea

**The Constitution gives Small Sea identities their meaning within a team.**
Any protocol that relies on a Small Sea identity needs a way to connect its own keys and actions to that identity.
For example, a call can use fresh session keys.
To tell Alice that Carol joined, the app needs a reason to associate a session key with a device the team recognizes as Carol's.
That chain of evidence leads back to a [Constitution](constitution.md) whose origin Alice's device has accepted.
The framework can supply the identity decision even when the app never reads a constitutional event.
The Constitution alone cannot establish that the person holding the phone is Carol.

Alice loses her phone for good.
Her laptop still has a readable copy of the team's work.
Can she invite Bob from the laptop and give him enough evidence to check who wrote that work?
If Bob later leaves, can Alice keep reading his contributions while keeping her next edit private from him?

These questions run through several protocols.
The laptop has to recognize Bob's device, decide what Bob may read, deliver keys, and preserve signatures made by a device that no longer exists.
Each step depends on what the previous one established.

The seven requirements below explain where to look for a mismatch between Small Sea and a protocol we might borrow.
They describe what we want to build.
The examples show how far the prototypes have taken us and where questions remain.
Other systems face many of the same problems.
A comparison here says nothing by itself about where our code came from or whether our approach is new.

## D1. No central Small Sea service

Alice and Bob can rent storage and use a service to announce changes.
They have to be able to establish trust, admit teammates, and replace keys without a Small Sea operator keeping a roster or coordinating their devices.
Whenever a protocol calls for a server, ask what job the server does and who can do it here.

For example, in [Signal's X3DH, §3.3](https://signal.org/docs/specifications/x3dh/), the server hands out a one-time public key if one is available and removes it from circulation.
In [our two-sender case](../prekey-collision.md), Bob publishes a bundle of public keys and goes offline.
Both of Alice's devices can read exactly the same bundle before either learns of the other device's delivery.
By the time Bob returns, both senders may be gone.

For this exchange the [Manager](../../packages/small-sea-manager/small_sea_manager/provisioning.py) uses Bob's signed prekey and skips any one-time keys in the bundle.
X3DH permits an exchange without one.
The choice matters because [§4.6](https://signal.org/docs/specifications/x3dh/) ties the protection of earlier exchanges to which private keys Bob later loses or deletes.
We need to account for the keys Bob actually keeps and for how long.
D1 explains why allocation needs attention and leaves room for other solutions.

## D2. Security policies vary and evolve

One team may let Alice admit Bob on her own.
Another may require Carol's endorsement as well.
What should happen if the team changes that rule while Bob's admission is pending?
What evidence will a replacement laptop need a year later to understand the decision?

The Manager's [two-steward micro test](../../packages/small-sea-manager/tests/test_admission_proposals.py) requires a second steward's endorsement and a final step by the inviter.
Lowering the quorum from two to one leaves the proposal waiting for Carol.
Raising it to three after Carol endorses still lets Alice finalize the admission.
The rule in effect when Alice opened the proposal governs both decisions.
We still have to decide [who can change the rule and when it takes effect](../configurable-team-policies.md).
[The Update Framework](https://theupdateframework.github.io/specification/latest/index.html) offers a useful comparison.
When a client updates its trusted root, it checks the new root against the signing thresholds of both the old and new roots.
That makes the transition itself a decision a client can verify.

Keep enough evidence to identify the rule a device applied and what it relied on.
Distinguish a team's admission rule from a device owner's choice to accept particular work.
Changing either policy cannot make an invalid signature valid.

## D3. Preserve evidence when prevention would cost too much coordination

In the [sibling Core experiment](../../Experiments/sibling_core_divergence/README.md), two of Alice's devices each invited someone before hearing from the other.
Only one device could publish its version of the team's records first.
An experimental merge kept both invitations and both original histories.
That lets a reviewer inspect what each device proposed without requiring Alice's devices to take turns making proposals.

For each action, ask what harm could occur before anyone notices a conflict.
[Certificate Transparency](https://www.rfc-editor.org/rfc/rfc9162.html#section-1) gives people a way to discover suspect certificate issuance after the fact.
Small Sea faces a similar question about what a reviewer can learn later, with no public log that everyone can consult.
The [Team Constitution](../team-constitution.md#security-claims) lets a reviewer check which key signed an event and which earlier events it cited.
The signer could have seen other events and left them out.
A signature cannot tell us what Alice intended.

Preserving both proposals may be enough to resolve a disagreement about whom to invite.
Before Alice's device gives Bob a secret, it must check that it has authority to do so.
If an invitation already carries decryption keys, that check matters when Alice sends the invitation.
Rejecting Bob's admission later cannot take those keys back.

## D4. Retained shared history must outlive its publisher

Bob joins the team to work with what the team has kept.
He needs to read that history even if Alice's phone wrote it before he joined.
Alice needs the same ability when she replaces a device.
What counts as history depends on the purpose of the data (D7).
If the team keeps the minutes of a meeting, Bob should be able to read them even after the secretary loses her laptop.
That gives us no reason to record the call or keep its session keys.
The [team's readership rule](../../architecture.md#security-under-radical-decentralization) covers retained shared work.
A newcomer can also open an upload that lost the race to publish and never entered the shared history, which [we accept](keys-for-kept-work.md#what-it-doesnt-promise).

In one [MinIO run](../../Experiments/sibling_core_divergence/README.md#ninth-round-a-start-that-outlives-a-lost-record-and-checks-before-core-changes-december-16-2026), the sender replaced a key distribution before Bob collected it.
Bob needed the old chain to read an earlier link.
The replacement gave him no way to verify the old chain's signatures.
The experiment's helper could supply individual message keys only to a reader who already had the corresponding chain record.

[Matrix's Megolm](https://spec.matrix.org/v1.19/olm-megolm/megolm/) lets a device share the ability to decrypt a session from a chosen point onward.
Small Sea also needs to explain how a surviving laptop can establish whose session it was.
Trace three things separately through a repair — the content, the keys that open it, and the evidence of who wrote it.
For each device that retains them, ask what someone who later takes control of it can read or sign.

## D5. Participants can legitimately disagree

Suppose Alice and Carol have exactly the same signed records.
Alice may accept an old contribution from Bob after his removal.
Carol may decline to use it.
Neither decision, on its own, entitles Bob to tomorrow's keys.
Getting both devices up to date need not settle their disagreement.

[Git fetch](https://git-scm.com/docs/git-fetch) lets someone obtain another person's commits before deciding whether to merge them.
The Manager's [Core fetch micro tests](../../packages/small-sea-manager/tests/test_core_peer_fetch.py) show a related case.
When Bob's newly published history diverges from the one Alice previously saw, her device keeps a reference to each.
That preserves a choice for Alice.

For each action, say whose view governs it.
A device can fetch evidence, recognize a signing key, accept a particular piece of work, and release fresh keys at different times.
If Alice and Carol never agree, they must be able to [continue separately](../../architecture.md#security-under-radical-decentralization) with the work they hold and fresh keys for their chosen audiences.

## D6. People can resolve exceptional cases

The [micro tests for uploads](../../packages/small-sea-manager/tests/test_uploader_check.py) include a signed publication whose device key the local records associate with two different teammates.
The Hub refuses the read.
The signature alone cannot tell the Hub which person to credit.

[Git merge](https://git-scm.com/docs/git-merge#_true_merge) keeps conflicting versions available for a person to inspect.
At [Small Sea's intended team size](../../architecture.md#human-scale-coordination), Alice may also be able to ask the people involved and compare their evidence.
She may decide to leave the question open indefinitely.

The refusal is the part the micro test demonstrates.
The design question is what Alice should see and what her answer should authorize.
Show both ownership claims and their sources, explain which read is waiting, and let unrelated work continue.
If Alice accepts this contribution, record the scope of her decision separately from the signature check.
Do not silently turn that choice into permission to send the device future keys.

## D7. Different kinds of data need different cryptographic protections

An app can ask the framework which devices the team recognizes.
How does a new device establish whose answer to trust in the first place?

The [Team Constitution](../team-constitution.md#security-claims) preserves signed events and the links between them.
Starting from an anchor Bob has reason to trust, his device needs enough of that evidence to check the events behind a claim of authority.
The Manager applies the relevant policy to decide, for example, whether to send a new key to Alice's laptop.
Using the roster in the downloaded copy as the sole authority for accepting that same copy would be circular.
The [bootstrap transcript](../bootstrap-trust.md) describes how we propose to get started.

Apps can build on those decisions without each reconstructing the team's authority from scratch.
They still need to decide what to protect, for how long, and what a later reader should be able to verify.
Even one meeting app might have all four needs below.

| Team data | What the team might want | What the protocol must then provide |
| --- | --- | --- |
| Approved minutes and amendments | Establish who approved each version and what changed | Keep the versions, signatures, and evidence of the approvers' authority at the time. |
| Letterhead for the minutes | Recover the current template and check who could replace it | Authenticate the current copy and help readers detect a return to an older one without requiring a permanent edit history. |
| Meeting chat | Let someone catch up after a short absence | Specify how far back a reader can go, who gets those keys, and when devices stop retaining them. |
| Live audio and video | Let participants join and leave an unrecorded call | Authenticate participants, change who can decrypt as the audience changes, and discard spent session keys. |

These examples describe choices a team might make.
Discarding a key cannot erase a copy a participant saved.
For each kind of data, ask what the framework can supply and what the app still has to establish.
We can reuse a protocol where the answers coincide.

## Where our protocols came from

We chose most of these mechanisms in early 2026, before we knew much about how comparable systems work.
Treat every choice below as open to question.
Each account names the source, the departures we found, and the alternatives.

| Mechanism | Origin | Account |
| --- | --- | --- |
| X3DH key derivation | Adopted from Signal's specification | [Delivering a key to one device](pairwise-key-delivery.md) |
| X3DH and Double Ratchet as used for key delivery | Adapted; we send one message and never reply, so the ratchet never heals | [Delivering a key to one device](pairwise-key-delivery.md) |
| Sender Keys | Adapted from Signal's design; our cited specification doesn't exist | No longer used: [Encrypting for the team](sender-keys.md) |
| Lasting keys for uploads | Adapted from Keybase and p2panda, with our own list of removals in each key | [How to encrypt work that people keep](keys-for-kept-work.md) |
| Keeping message keys for rereading | Our own addition, no longer used | [Encrypting for the team](sender-keys.md#the-hub-keeps-what-the-ratchet-discards) |
| Live connections between two computers | Iroh, with our existing device keys | [Live sessions and carried posts](live-and-carried.md) |
| Invitations to a live session | Adapted from our key delivery; the envelope doesn't say whom it is for | [Live sessions and carried posts](live-and-carried.md) |
| Identity, device linking, and team admission | Not yet traced | |
| NoteToSelf epochs | Not yet traced | |
| Constitution events and the evidence for team authority | Small Sea spine, with a proposed use of HPKE for delivery | [Who can read the Constitution?](constitution.md), [Settling a disagreement](settling-disagreements.md), and the direction we're testing next, [a simpler Constitution](simplest-constitution.md) |
| Signed Git history and application records | Not yet traced | |

One finding runs through both accounts.
We borrowed tools that protect conversations by forgetting keys, and used them for shared work that people expect to keep.
The [history-sharing comparison](sharing-history.md) asks whether Bob needs the old publication keys at all.
It includes two experiments with Git ancestry and the first fetch after a snapshot.
[How to encrypt work that people keep](keys-for-kept-work.md) says what replaced Sender Keys, and what is still missing.

## What we have established

We have started to write down which security claims we have tested, which we have only argued, and what we haven't examined.
The first account is [What can a returning computer safely do?](returning-computers.md)

## How to explain a protocol choice

Start with the reference protocol, the exact step we borrowed, and the assumptions it makes.
Link to the specification revision or implementation and to the Small Sea code that uses it.
Distinguish a construction we adopted, one we adapted, and an idea that influenced us.
When the origin is uncertain, say so.

For each material departure, cite the relevant D1–D7 requirements and explain why the original approach falls short.
Describe the alternatives, the guarantees we keep or lose, and the evidence behind those claims.
If we cannot justify a departure, reconsider it.
If none of the alternatives looks good yet, record the open question and what would make it worth revisiting.
