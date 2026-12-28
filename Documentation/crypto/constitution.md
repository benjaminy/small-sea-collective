# Who can read the Constitution?

## Current design direction

Let any teammate give another current teammate a complete, verifiable copy of the Constitution they follow.
Encrypt a separate copy for each receiving device.
Keep each author's signature intact.
When Alice removes Bob, she can show him the decision without giving him a key to anything she writes next.

Each device has a separate Ed25519 signing key and X25519 encryption key for this team.
Record both public keys in genesis or in the signed device addition.
The Manager selects recipients from the Constitution it follows.
The sender signs each delivery and seals it with single-shot HPKE to the recipient's current encryption key.
The Hub transports the sealed copy.
Replace encryption keys through explicit constitutional changes.

For ordinary Constitution delivery, omit the separate prekey directory, one-time prekey pool, X3DH, Double Ratchet, and Sender Keys.
The public encryption key in the Constitution already lets someone send to an offline device.
The [existing redistribution path](pairwise-key-delivery.md) skips one-time prekeys and sends no ratchet reply.
It gives us no automatic recovery after compromise to preserve.
We do give up the protection that [X3DH §4.6](https://signal.org/docs/specifications/x3dh/) describes when a recipient uses and erases a one-time private key.
We accept that tradeoff for retained constitutional evidence, subject to the [compromise limits below](#what-to-promise-after-a-device-compromise).

This decision leaves [first contact and enrollment](../bootstrap-trust.md) open.
Apps can choose protocols suited to [what they need to retain](README.md#d7-different-kinds-of-data-need-different-cryptographic-protections).

### Implementation status

We take the [Constitution spine](../../packages/small-sea-manager/small_sea_manager/spine/README.md) as the design.
The spine already handles signatures, concurrent decisions, and local choices.
The [first local experiment](#first-experiment) ran these deliveries with real encryption and an in-memory store.
The [second experiment](#second-experiment) lets devices find one another's encryption keys in the Constitution.
They apply to the Constitution alone, even when the same Git repository carries other data.

## Trust teammates with the history

Suppose Carol asks Alice what the team decided.
Alice should be able to answer for the team, show Carol the evidence, and help her recover a lost copy without rounding up the other members.
Bob can do the same.
Ordinarily every teammate can inspect the whole history behind a decision, including an alternative that the team rejected.

**Any teammate can speak for the team in their own name.**
A recipient should be able to tell the difference between “Alice says this is our decision”, “Bob signed this event”, and “everyone agreed”.
Give Alice her own signing key.
Sharing a team signing key would make it hard to tell who said what.
The [spine's demo policy](../../packages/small-sea-manager/small_sea_manager/spine/policy.py) already gives members considerable latitude.
One member can reconcile a split, but Alice can add a device only for herself, and Carol can decline to follow Alice's reconciliation.

If Alice and Carol routinely need to keep decisions from Bob, give them a [separate team](../linked-teams.md#private-conversations-and-shared-history).
Link the teams if they want to acknowledge the relationship.
That choice deserves care because the link itself can reveal who works with whom.
We need no private sections of a single Constitution for this experiment.

## What survives a change of encryption keys?

The spine separates the evidence from the copy that delivers it.

- Each device pins the ID of the unsigned founding record, or genesis, through an authenticated introduction.
  A bundle cannot establish its own origin.
- A device signs an ordinary event or a reconciliation with its own Ed25519 key.
  The signed body identifies the origin and a single parent.
  The verifier checks the path to genesis and evaluates authority at the state the spine specifies for that action.
- A compatible set of concurrent changes can produce an unsigned join.
  Anyone can recompute it from the evidence.
  A reconciliation instead records a member's choice and carries copies of the alternatives, including rejected events.
- A [bundle](../../packages/small-sea-manager/small_sea_manager/spine/device.py) contains the evidence needed to check one tip.
  Follow the parent links, the tips a join names, and the copies inside a reconciliation.
  A device can [verify that bundle](../../packages/small-sea-manager/small_sea_manager/spine/verify.py) given the origin alone.
  It cannot establish that the sender disclosed every branch or that the tip is current.

A surviving device can encrypt the same evidence for a replacement laptop even after the original writers disappear.
Keep old public verification keys and the evidence of their standing.
The recipient needs neither the writers' private keys nor the keys that opened the original cloud objects.
If all readable copies disappear, the origin alone cannot recover the history.

## Send one complete bundle per device

Start with a device that has authenticated the origin and can verify the history behind its choice of recipients.

1. **Choose what to share.**
   The sender's Manager names the tip, exports its bundle, and selects recipients under the rules below.
   Send only the spine evidence.
   Leave out local choices, credentials, app keys, and the rest of the Core database.
2. **Check the destination.**
   Require a binding from the recognized device signing key to its encryption public key for this origin and purpose.
   For a new device, check possession of the keys during linking and authenticate the binding before sending history.
   If two bindings conflict or a replacement is uncertain, pause that delivery.
   The [second experiment](#second-experiment) shows how the phone and its sibling sign the binding.
3. **Seal a copy.**
   Have the sending device sign a delivery statement covering the protocol version and purpose, origin, tip, exact bundle digest, sender, recipient device, and recipient encryption key.
   Include the request ID when answering a request.
   Encrypt the statement, signature, and bundle together for that device using a library's [HPKE single-shot API](https://www.rfc-editor.org/rfc/rfc9180.html#section-6.1).
   Use a distinct protocol label for these deliveries.
   The Hub carries the sealed copy through storage.
4. **Check it locally.**
   Bound the input, open the copy, check the destination and delivery signature, and verify the bundle against the pinned origin.
   Evaluate the courier's standing separately from the authors' authority.
   A notice from a departed teammate can still contain valid historical evidence.
   Feed verified evidence into the local spine view, preserving the followed head and refusals.
   A duplicate, old copy, or courier's choice of tip cannot by itself reset those choices.

This uses the [one-way delivery pattern](pairwise-key-delivery.md) for a complete copy.
There is no standing team decryption key to rotate, no per-sender conversation to resume, and no requirement that two devices invent the same new secret when they independently construct the same join.
The encrypted copies may differ while the join bytes agree.

A device that missed a delivery can ask any willing current teammate to send another copy to its currently recognized key.
With competing tips, offer a bundle for each tip the recipient may see.
A fresh device must decide which history to follow.
It cannot infer its owner's earlier refusals from another person's export.
The [current linking code](../../packages/small-sea-manager/small_sea_manager/spine/bootstrap.py) still refuses histories containing reconciliations.
Verifying an export and restoring a working device are separate milestones.

## Who gets a copy when the team splits?

Try two rules.
For ordinary updates, send to devices recognized in the resulting state the sender follows.
When the spine pauses, also pause automatic grants of history to disputed devices.
Never use the fallback state at the common ancestor as a fresh mailing list.
It can still contain the person whose removal is in dispute.

For a decision about someone's standing, allow a **notice to the affected person**.
Send the exact decision and its verification evidence to a device recognized before the dispute.
This exception is a proposed disclosure policy.
It lets Bob inspect and contest his removal.
It grants no right to receive later changes.

### Alice removes Bob while Bob adds a device

The [existing story](../../packages/small-sea-manager/small_sea_manager/spine/scenario.py) gives us a precise test.

| Step | Who learns what |
| --- | --- |
| Carol adds phone `c2` at P | Alice and Bob receive P. Once Carol verifies the phone's encryption key, she can give it the same history. |
| Alice removes Bob at X | Alice shares X with Carol and sends the removal notice to Bob's original device. She stops addressing ordinary updates to Bob. |
| Bob independently adds `b2` at Y | Bob can share Y with Alice and Carol. Before hearing of X, he may already have given `b2` the history he holds. Nobody can retract that copy. |
| Carol follows Y, then learns X | All three see the conflict. Carol's attempt to add tablet `c3` pauses. A duplicate X has no new effect. |
| Alice signs R adopting X and rejecting Y | Carol and Bob both get R, including the copies of X and Y. Bob's original device already had the common history and both changes in this run. |
| Carol accepts R and Bob refuses | Carol and Alice continue together. Bob retains the evidence and his disagreement. His refusal cannot oblige them to send another copy. |
| Carol adds `c3` | Send the new history to Alice and Carol's recognized devices. Neither Bob device gets it. A fresh verifier can check Carol's export, including Bob's earlier signed action. |

**The hard case is a later reconciliation.**
Suppose Alice added a device after removing Bob, then learned of Bob's competing branch.
A reconciliation could carry the new device's details inside its required evidence.
Sending Bob that reconciliation could disclose precisely the update Alice meant to withhold.
Inspect the entire bundle before expanding its audience.
If the evidence goes beyond the dispute the sender is willing to disclose, pause the notice and show the sender what Bob would learn.
Omitting signed evidence would prevent Bob from verifying the decision.
In that case we may have to live with Bob being unable to verify the later reconciliation.

For two compatible device additions, each side can send its branch to the original participants and independently compute the same join.
Once the join establishes both additions, either side can supply the full bundle to the new devices.
For competing reconciliations, an anchored reconciliation, or too many changes to join automatically, apply the same disclosure check to each proposed copy.
A pause in Constitution publishing alone need not stop apps.

## What we give up

- **Privacy within the team.** A newcomer can read old disputes in the history they receive.
  A teammate can forward the whole copy.
  The provider can still observe timing, sizes, and potentially who receives deliveries.
- **Instant exclusion.** A device that has not learned of a removal may still send to Bob.
  Recheck queued recipients before uploading.
  Once the provider has Bob's sealed copy, assume Bob can obtain it.
- **Protection of old deliveries after device compromise.** [HPKE §9.7](https://www.rfc-editor.org/rfc/rfc9180.html#section-9.7) supplies neither replay prevention nor forward secrecy against compromise of the recipient key.
  Recorded deliveries can expose even branches the device never installed.
  Replacing a compromised encryption key requires authenticating its successor.
  If the signing key was compromised too, its signature alone cannot settle the replacement.
- **Cheap distribution at scale.** The cost of one update grows with both history size and device count.
  In one local run at `837fe3b`, the spine exported 2,647 bytes for P, 3,620 for X, 3,800 for Y, 8,432 for R, and 9,589 for `c3`.
  All five verified against the origin.
  These are plaintext sizes for a short story.
  Measure a longer history before deciding whether to encrypt once and wrap a fresh bundle key separately for each device.

## What to promise after a device compromise

**Proposed promises for the Constitution.**
Carol should be able to tell her teammates that she lost her phone, stop them sending it more history, and continue with her laptop.
She should not need the phone's cooperation.
The experiments establish parts of this story, including encryption key replacement.
They do not yet establish recovery from a stolen signing key.

### What might already be exposed?

Assume the provider kept every sealed copy.
If Carol cannot tell what someone took from an unlocked phone, plan for the last row.

| What someone obtained | What Carol should assume |
| --- | --- |
| Only the private encryption key | They can open every available packet addressed to that key, including undelivered copies and later sends to a stale address. They cannot sign as the phone with that key alone. |
| Only the private signing key | They can sign as the phone wherever a reader still recognizes its authority. They cannot directly decrypt old packets, but they may persuade a teammate to send the full history to a device or key they control. |
| A readable copy of the device | They may have all locally held history, local decisions, and both capabilities above. Treat any other secrets stored there separately, including credentials and app keys. |

Even perfect erasure of yesterday's delivery keys would leave a readable copy of the history on a working phone.
And a single later bundle can contain that same history again.
We should promise no secrecy for retained history against someone who obtains such a copy.
We should also tell Carol that an archive may contain branches her phone no longer holds.

### When does protection resume?

**For a copied encryption key alone**, Carol can use a trustworthy device that still controls the signing key to authorize a fresh encryption key.
Once Alice's Manager follows the replacement, it should recheck queued deliveries and stop releasing copies to the retired address, including retries and notices.
If an old notice would use that address, hold it for review.
The [replacement experiment](#what-happens-when-the-phone-changes-keys) demonstrates the change for fresh ordinary sends.
It also shows that Bob may continue sending to the retired key while he is offline or behind.

**For a lost device or suspect signing key**, ask a harder question.
Suppose the phone added another device before Alice learned of the theft.
Removing the phone alone would leave that other device on the list for the next complete bundle.
Alice should be able to suspend delivery to the phone immediately and hold grants that depend on disputed actions while she and Carol review them.
They need an independent reason to trust the surviving laptop or a replacement, such as an earlier enrollment they still accept and a fresh comparison with Carol.
A signature from the suspect phone cannot settle the dispute.

Keep the old signatures and each device's evidence of what it had already accepted.
A signed timestamp cannot distinguish an action Carol took yesterday from one someone signed today with yesterday's date.
Let Alice keep earlier work she accepts without granting its signer continuing authority.
If they cannot agree on safe recipients, they can [continue in a fresh team](../../architecture.md#security-under-radical-decentralization) with new keys and the evidence they choose to carry.

Describe recovery **per sender**.
Alice can report which devices she stopped addressing, which replacement she accepted, and which deliveries she released under the old view.
She cannot report that every teammate has caught up or that anyone erased earlier copies.
The promise assumes that the attacker no longer controls a device the survivors trust.
It covers future Constitution deliveries only.

### Retiring a phone while it adds a tablet

**Both events verify, but the spine cannot join them automatically.**
In the [encrypted experiment](../../Experiments/encrypted_spine/test_delivery.py), Carol's laptop retired her phone while the phone enrolled a tablet.
Both signed events named the same parent, where both signers had authority.
Replaying the addition first leaves the tablet active after the phone retires.
Replaying retirement first leaves the phone without authority to add anything.
The spine requires every permitted replay order to succeed and agree before it joins concurrent changes.

The [experiment policy](../../packages/small-sea-manager/small_sea_manager/spine/policy.py) lets a device retire a different active device belonging to the same member.
It preserves the member, records the retired signing key so it cannot be enrolled again on that history, and leaves other devices active.
An already accepted tablet therefore needs its own retirement if Carol no longer trusts it.
The encrypted harness refuses to send a departure notice to the retired phone.

Alice saw the retirement first.
Bob saw the addition first and prepared encrypted copies for both phone and tablet before learning of the retirement.
Once they saw both events, Alice, Bob, and Carol's laptop all paused ordinary distribution.
Carol signed a reconciliation from her laptop.
We ran the story twice.

| Carol's decision | What the other devices did | Who could open Bob's next change? |
| --- | --- | --- |
| Retire the phone and reject its addition | Alice followed the decision. Bob had followed the addition, so his device waited for him to accept. | Carol's laptop could. Neither phone nor tablet could. |
| Keep the addition, then retire the phone | Alice and Bob both followed the decision. It rejected neither event. | Carol's laptop and the tablet could. The phone could not. |

In both runs a fresh verification of the exported history confirmed both original actions at their parent.
Bob's queued copies stayed local during the conflict and became stale when he followed the reconciliation.
The harness checked his current head again before release.
We tried both device keys against every packet in the archive, including evidence nested inside other bundles.
The phone had already given the tablet the earlier history before anyone saw the conflict.
Rejecting the addition could not undo that disclosure.

**What if the phone retires the laptop too?**
We ran that case with both devices acting on the same parent.
Each device excluded the other from its distribution, so neither learned of the competing retirement in that exchange.
Alice and Bob received both decisions in opposite orders.
Both saw a conflict and paused distribution.
They need evidence beyond the two signatures to decide which device Carol still controls.
This is a limit of the sibling rule, especially if the only person who could explain the conflict has lost access to both devices.
The [recovery policy TODO](../configurable-team-policies.md#todo--recovery-when-people-lose-access) covers the wider question of who can help when the remaining evidence is insufficient.

### Alice calls Carol

**Alice can bring the laptop back into the exchange without the phone's cooperation.**
The [encrypted micro test](../../Experiments/encrypted_spine/test_delivery.py) assumes Alice knows she is speaking to Carol and they identify which enrolled device is the laptop.
The test supplies that judgment.
The signed history records Alice's decision, but cannot establish what happened on the call.

Alice's device had authority at the common parent of the two retirements.
She signed a reconciliation keeping the laptop's decision to retire the phone and rejecting the phone's decision to retire the laptop.
This worked even when Alice had followed the phone's decision first.
The experiment used the resulting state to find the laptop's encryption key.
The laptop received its first copy of the competing retirement inside Alice's sealed bundle.
It followed the reconciliation immediately because Alice kept the decision it had followed.
Carol kept her original membership and laptop keys throughout.

Carol then enrolled a tablet from the laptop and sent the new history to Alice and Bob.
Bob followed automatically if he had seen the laptop's decision first.
If he had followed the phone's decision first, he could receive the tablet update while deciding whether to accept Alice's reconciliation.
After he accepted, refreshing his view picked up the update without another download.
Alice, Bob, and Carol's laptop exported identical histories in both runs.

The phone could open only the earlier delivery that enrolled it, even with the entire archive.
It still followed its own decision to retire the laptop.
The others could continue without making the phone agree.

### Bob backs the phone, then calls Carol

**With local choices alone, Alice and Bob each have to dismiss Bob's decision.**
In the [encrypted micro test](../../Experiments/encrypted_spine/test_delivery.py), Alice and Bob each settled the same split before seeing the other's decision.
Alice kept the laptop and sent it her reconciliation.
Bob kept the phone and sent it his.
Both devices followed the decision they received.
The phone could read Bob's bundle, and nothing the team did later took that history back.

After Carol confirmed the laptop, Bob tried to build on Alice's reconciliation and reject his own.
The spine refused because a reconciliation can only adopt or reject ordinary events.
Bob could accept Alice's decision locally, but that left his own decision blocking publication.
Once he also refused his own decision, he could enroll a new device and send the update to Alice and the laptop.

Alice had to refuse Bob's original decision herself.
Even when it first arrived after she had followed his new update, it still paused publication.
Once she refused it, another delivery of the same decision left her on the agreed history.
The laptop never received Bob's original decision and needed no intervention.
All three exported identical histories, and the phone could not read the new update.

Alice and Bob still held Bob's original signed decision locally.
The identical bundles they exported omitted that decision and said nothing about why Bob changed his mind.

### Bob signs a withdrawal

**Alice can resume without another choice once her device receives Bob's withdrawal.**
Each device decides what to follow from the evidence it holds and its owner's choices.
When we say devices agree here, we mean they exported identical bundles at a particular point in the experiment.
No device can infer from its bundle that everyone has seen it or that no other branch exists.

In the second run, Bob's device signed a withdrawal that builds on Alice's reconciliation and carries his original signed reconciliation.
A reader can verify both decisions, see which retirement each kept, and check that Bob's device signed the switch.
The withdrawal preserves the membership and device list that follow from Alice's decision.
It records Bob's change of mind but says nothing about the call.

- Alice had already backed the laptop.
  If she received Bob's original decision first, her device paused publication until the withdrawal arrived.
  If the withdrawal arrived first, the original decision arriving separately did not reopen the split.
- Carol's laptop still followed Alice's earlier decision while Bob and Alice followed the withdrawal.
  Bob then enrolled another device.
  The laptop and the new device learned of the disagreement and withdrawal from that update alone.
  After delivery, all four devices exported identical bundles.
- The phone still followed Bob's original decision.
  It could read that earlier delivery, but neither the withdrawal nor the later enrollment.
  In a separate run it enrolled a tablet on its own branch.
  When Bob received that update, his device showed both heads and paused again.

The [spine rules](../../packages/small-sea-manager/small_sea_manager/spine/README.md) deliberately cover a narrow case.
Only the original signing device can withdraw its decision.
It needs no authority under the decision it now backs, so someone whom that decision removes can still agree to it.
A reader who followed Bob first still has to choose whether to accept Alice's decision.
Withdrawing a decision stops it competing on its own.
It gives Bob no power to discard someone else's later work.

### Bob rejects the tablet enrollment

**Bob can settle the split for devices that followed the laptop without asking Alice to act again.**
His withdrawal alone left the phone's later work unresolved.
Bob signed a second reconciliation that builds on his withdrawal and explicitly rejects the tablet enrollment.

The first attempt failed because the spine tried to include Bob's original reconciliation among the ordinary events to decide.
The withdrawal already carries that signed decision.
The spine now leaves it out of the list of events to decide when Bob builds on the withdrawal.
Building directly on Alice's decision still fails because it lacks that evidence.

The tablet enrollment was valid where the phone signed it.
Bob could verify it there, but he could not replay it on the laptop's branch because the phone had lost authority there.
Rejecting it preserved the signed enrollment as evidence and left the device list unchanged.

In one [encrypted run](../../Experiments/encrypted_spine/test_delivery.py), Alice's device received the withdrawal and then paused when the tablet enrollment arrived.
Bob's new reconciliation cleared the pause.
In the other run, Alice learned of the withdrawal and enrollment together from Bob's new reconciliation.
The phone's later delivery of the enrollment did not reopen the split.
In both runs Alice, Bob and the laptop exported identical bundles and could follow Bob's next device addition.

The phone and tablet still followed the enrollment.
Neither could open Bob's reconciliation or his next update.
Bob's decision could not make those devices stop using their branch.

## First experiment

**Result at `37c3701` with the experimental transport added.**
The [encrypted story](../../Experiments/encrypted_spine/test_delivery.py) and the [original story](../../packages/small-sea-manager/tests/test_spine_scenario.py) gave Alice, Bob, and Carol identical views and receipts after every step.
Their two runs produced byte-for-byte identical final exports.
We fixed the event clock for this comparison so timestamps would agree.
Encryption keys and ciphertexts were fresh.

Run the current micro tests from the repository root.
They need no accounts or network services.
Commit `8f50052` preserves the first experiment with its separate directory.

```sh
.venv/bin/python -m pytest -q Experiments/encrypted_spine
```

The [delivery code](../../Experiments/encrypted_spine/delivery.py) uses PyCryptodome's HPKE with X25519 and AES-256-GCM.
Each device signs its encryption address with its spine Ed25519 key.
On publication, the harness seals a signed copy for each other device in the resulting state and any explicitly approved notice recipient.
It controls delivery order separately.
The recipient checks the courier signature and runs the existing bundle verifier, then feeds the missing dependencies and tip through the spine's ordinary receive path.
It leaves copies embedded in reconciliations.

### What each device could read

The store held 16 sealed copies totaling 90,368 bytes in one run, excluding routing information.
Each copy added 144 bytes to the exported bundle.
Both Bob devices tried to decrypt every packet with their own keys, ignoring the addresses on the store.

| Publication | Copies | Bob's original device | Bob's new device |
| --- | ---: | --- | --- |
| P, Carol adds her phone | 3 | Opened | No |
| X, Alice removes Bob | 3 | Opened | No |
| Y, Bob adds his device | 4 | Wrote it, no copy to self | Opened |
| R, Alice resolves the conflict | 3 | Opened | No |
| c3, Carol adds the tablet | 3 | No | No |

These are results for individual deliveries.
Bob's new device learned P through Y, and Bob could always give it whatever he learned himself.
Neither device obtained the tablet event, even inside another bundle.
Carol's phone and tablet each reconstructed the final export from the pinned genesis and a single sealed copy.

### Where the choices matter

**An offline device remembers what it followed.**
Carol restarted from disk and received R without first receiving X.
If she had already followed Y, she had to choose whether to accept R.
If she had missed Y too, she followed R immediately.
Delivering Y afterward did not undo R.
Replaying R to Bob did not undo his refusal.

**An automatic join needs no shared encryption state.**
Bob and Carol independently added devices and produced identical join bytes.
Alice and the new devices could start with either sender's complete evidence.
Alice and Bob's new device received Bob's copy first, while Carol's new device received Carol's first.
Each reader treated the second join as a duplicate.

**A departure notice can disclose later work.**
Alice added another device at Z after removing Bob but before hearing of Y.
Her reconciliation contained Z among its signed copies.
The harness compared every included event ID with a manually approved list for Bob, including IDs nested in the reconciliation.
It stopped the notice and named Z.
Carol could verify the full reconciliation, while Bob could still open X but could no longer check the resolution.
This tradeoff remains a human decision.

**The first missing input is the new device's encryption address.**
When we withheld the signed address of Carol's phone, the spine still accepted P.
Alice and Bob get their copies, but the phone has no delivery.
Once the harness supplied the address, Alice could send the same history to the phone with Carol's original device offline.
The tests also rejected a substituted address, damaged ciphertext, and an unexpected courier.

### What remains open

The first harness started with pinned genesis records, known courier identities, public demo signing seeds, and a directory of signed encryption addresses.
It keeps the test devices' private encryption keys in one process.
The archive contains ciphertext and exposes sender, recipient, and tip IDs.
The tests exercise the library and spine together, without testing device isolation, real Hub transport, enrollment, or a production disclosure policy.
Import applies one object at a time and the experiment caps packets at 1 MiB.
We did not test interrupted imports or long histories.

## Second experiment

**Alice can address Carol's phone from her own copy of the Constitution.**
After Alice learned of the phone at P, we closed Carol's original device and reopened Alice's SQLite database.
Alice used an empty mailbox, with no old packets, separate address directory, or access to the phone's private key.
She sent P to the phone, which reproduced Alice's exact bundle.

### Where the keys come from

The experimental [spine policy](../../packages/small-sea-manager/small_sea_manager/spine/policy.py) is called `spine-delivery-1`.
The original demo and the Manager's existing enrollment flow still use `spine-demo-1`.

1. **At founding**, each device supplies an X25519 public encryption key alongside its Ed25519 signing key.
   Pinning the genesis ID commits to both.
   The experiment assumes the founders checked that initial list.
2. **At linking**, Carol's original device sends a fresh random challenge encrypted to the phone's proposed address.
   The phone opens it and signs the challenge together with the purpose, origin, and both public keys.
   Carol checks the response before publishing the addition.
3. **In the Constitution**, the phone signs a [binding](../../packages/small-sea-manager/small_sea_manager/spine/encoding.py) of the team origin, member, signing key, and encryption key for this purpose.
   Carol's original device signs the whole addition, including that binding.
   Alice can check both signatures offline.
   Only Carol witnessed the live challenge.
   Alice relies on Carol to have performed it and to have linked the intended phone.
4. **At delivery**, the sender reads addresses from the state it follows.
   For an approved departure notice, it uses the affected device's address at the decision's parent.
   Finding a key in rejected history gives no permission to use it.

The [micro tests](../../Experiments/encrypted_spine/test_delivery.py) also check a challenge addressed to the wrong key, a substituted address, and a binding copied from another origin.
The original story still gave identical views and receipts in the plaintext and encrypted runs with the new policy.
Its 16 packets totaled 114,310 bytes, up from 90,368.
The full copies repeat the new evidence, including inside reconciliations.

### What happens when the phone changes keys?

For this experiment a device can sign `replace_encryption_key` for itself while it still controls its signing key.
The event names the old and new encryption keys.
The old one must match the device's entry in the parent state.
This lets the spine evaluate the change during replay without trusting a clock.

| Delivery order | Observed result |
| --- | --- |
| Alice missed P and received the replacement bundle first | The bundle carried P. A delayed copy of P left the replacement in effect. The old key could still open P but none of the subsequent removal packets. |
| Bob added a device before learning of the replacement | His packet opened with the old key alone. Once Bob learned of the replacement, the two changes joined and the phone recovered Bob's addition from the new bundle. |
| Two restored copies of the same phone chose different successors | Alice and Bob received the changes in opposite orders. Both saw a conflict and paused distribution. |

The Constitution tells a sender which key to use **given the history the sender has**.
An offline or isolated sender can still disclose new work to a retired key.
Recovering missed history through a later join cannot undo that disclosure.
We have not established recovery from a compromised signing key.

The harness still supplies the pinned origin, the expected courier's identity, a direct link for the challenge, and a way to deliver packets.
Device encryption secrets live in memory.
The next question is how a returning writer should refresh its view before releasing new evidence, especially when the only reachable peer may itself be behind.
