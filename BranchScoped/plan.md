# Get the crypto right

## Proposed stopping point for this branch

**Alice can edit a file on her newly linked laptop immediately, close it after sync, and pick up the edit on her phone.**
Neither Alice nor the app needs to know when the Hub runs its background work.
Make this work for one signed, versioned Files folder through encrypted Cod Sync.
Then take a break from crypto.

### Why this case

The [Constitution experiments](../Documentation/crypto/constitution.md) gave us a way to talk precisely about whose device recognizes whom and on what evidence.
They also gave us several examples where devices legitimately disagree.
Start with two devices of one participant that recognize each other in one team.
Use the existing linked-device flow and name the authority checks it actually makes.
We can test the app contract without first putting the experimental Constitution delivery protocol into production.

The [Files demonstration](../tests/test_files_two_device_capstone.py) already has two installations, two Hubs, signed Git history and local MinIO.
This command reproduced both outcomes at `4738c54`.

```sh
GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 .venv/bin/python -m pytest -q tests/test_files_two_device_capstone.py -k signed_files_two_device_flow -rxX
```

When the laptop's Hub prepared its sender key distribution before the edit, the phone read the edit and published a reply.
When the Hub first did that work after the push, the phone received the key but could not decrypt even the latest link.
The test records that outcome as an expected failure under [#280](https://github.com/benjaminy/small-sea-collective/issues/280).
The [real-provider run](../Experiments/real_providers/test_two_people.py) restarts Hubs to prompt that work before publishing.

This is a small piece of [#264](https://github.com/benjaminy/small-sea-collective/issues/264) with a useful distinction.
The phone already had permission when the laptop wrote the edit.
Getting that edit to an offline reader should not require deciding what a future teammate may read.

### The experiment

1. Keep the phone offline while the laptop edits and pushes.
   Run both watcher orders above.
   Trace the first encrypted upload, when the framework captures the key material the phone needs, and when the phone can actually collect it.
   Include the registry, the folder and the Core evidence needed to verify the signing device.
2. First try preparing what the authorized reader will need before encryption advances the sender chain.
   Let the Hub deliver it later.
   Check that a device outside the approved set receives no grant even if it can read every uploaded object.
   Compare this with [what Sender Keys do today](../Documentation/crypto/sender-keys.md).
   Record what else the recipient could decrypt with those bytes, including other uploads on the same chain.
   If this requires granting more history or a wider audience than intended, stop and describe the conflict before widening access.
3. Interrupt the laptop after the file upload but before the background delivery finishes.
   Restart it and let the framework retry.
   Distinguish a saved local edit, an uploaded file whose key is still pending, and a sync that no longer needs the laptop online.
   The app needs to know when it is safe to close the laptop.
4. Once the laptop reports that last state, shut it down.
   Bring the phone back, fetch through its Hub, verify the signed change, open the file and push a reply.
   Check the exact commit and contents.
   Keep the existing checks that reject bad history.
   Withhold the key delivery in a control run and check that the phone preserves its checkout and can retry.

### What an app developer should get

Write down the shortest working Files call sequence for publishing, fetching, verifying and integrating a change.
Point to the code a second app could reuse and identify any remaining Files-specific work.
Files owns the edit and merge behavior.
The Manager decides who may receive keys using the evidence that device has accepted.
The Hub handles network traffic and retries.
The app should never have to move keys, open Core databases, start a watcher or sleep in hopes that one ran.
Use this example to decide whether a small client helper would remove real work for the next app.

### When to stop

Retire the expected failure when both orders and the interrupted run pass locally without hand-carried keys or a prescribed watcher order.
Leave one runnable demonstration, the app example, and a short account of the evidence behind one successful read and one delayed read.
If the framework cannot tell the app when the writer can safely disappear, identify the missing evidence and leave a reproducer before considering a broader redesign.

The next cloud sync run can then try dropping the pre-publication restarts.
Defer a general app crypto API, replacing Sender Keys or pairwise delivery wholesale, more Constitution conflict cases, and protocols for replaceable documents, chat and meetings.
Return to [sharing retained history](../Documentation/crypto/sharing-history.md) when we tackle a reader who joins after the original publisher disappears.

## Research agenda beyond the milestone

The original questions below explain the design constraints and suggest future experiments.
Sections 1 and 2 have working accounts in the [crypto notes](../Documentation/crypto/README.md).
Sections 3–5 describe the broader investigation, including admission, loss of a publisher and removal.
They can wait beyond this branch.

## How to make decisions on this branch

**Revisit the premises.**
The prototypes now tell us a great deal about what people will need from Small Sea.
Nobody depends on it for daily work yet.
We can replace any part of the implementation, change a policy, or reconsider any of the seven requirements below if we find a better approach.
Preserve developer data and the evidence that taught us what to change.

**Allow an awkward special case when it makes the system work better.**
Ask how often people will encounter it, what harm it can cause, what their devices can record, and how they can recover.
For example, could senders choose at random from a pool of prekey bundles and recover when two honest senders pick the same one?
This illustrates the kind of compromise worth considering.
We can leave that particular question open.
Evaluate deliberate interference separately from accidental collisions.

**Leave a decision open when the options are poor.**
If nobody needs an answer yet and another experiment is unlikely to change our minds, record what we learned and what would make the question worth reopening.
Move on to something we can learn from now.

## 1. Document what distinguishes Small Sea

Open `Documentation/crypto/README.md` with these seven requirements.
Keep the identifiers stable so a protocol decision can cite the requirement that motivated it.
For each, give a concrete case from the prototypes and identify which other systems face the same problem.
Whether any individual idea or combination is novel remains a research question.

### D1. No central Small Sea service

Devices can rent storage and use notification services.
They cannot count on a Small Sea service to authenticate a first contact, allocate a one-time prekey, order membership changes, or deliver a rotation to everyone.
For every job a reference protocol gives a server, name who does it here and what happens if nobody does.
The [two senders sharing a prekey bundle](../Documentation/prekey-collision.md) give us a first case.

### D2. Security policies vary and evolve

Teams may require different evidence for admission and recovery.
Device owners may set different conditions for accepting history, and either policy can change over time.
Record which policy a device applied and what it knew when it acted so a later reader can reassess the decision.
Keep verification rules explicit across policies.
No policy can make an invalid signature valid.
Follow [Configurable Team Policies](../Documentation/configurable-team-policies.md) and use one explicit policy per demo while we learn which choices matter.

### D3. Preserve evidence when prevention would cost too much coordination

Two administrators working offline may each authorize an admission without seeing the other's decision.
Where the consequences are acceptable, let them proceed and preserve signed evidence of what each authorized and which prior events each cited.
Explain what a reviewer can reconstruct, what a participant could withhold, and what the evidence cannot establish about intent.
For every such choice, name the harm that could occur before anyone notices.
Check authority before releasing a secret because later review cannot undo disclosure.
Use the [Constitution's security claims](../Documentation/team-constitution.md#security-claims) as the starting point.

### D4. Retained shared history must outlive its publisher

A newcomer or a replacement device needs the history the team still shares, even if the original writer is gone.
First identify what the framework or app intends to retain and why.
Recovering meeting minutes need not require keeping the call or its session keys.
Identify who retains the content, decryption keys, and evidence of authorship.
Explain what a later compromise of each holder exposes.
The [sibling Core runs](../Experiments/sibling_core_divergence/README.md) show why a current sender key alone can be insufficient.

### D5. Participants can legitimately disagree

Even if every device receives the same evidence, Alice may accept a history that Carol declines to adopt.
The [no team server design](../architecture.md#no-team-server) lets them continue separately.
Distinguish fetching evidence, accepting past work, recognizing a teammate, and sending that teammate future keys.
For each decision, name whose view governs it and what happens if the views never converge.

### D6. People can resolve exceptional cases

At [Small Sea's intended team size](../architecture.md#human-scale-coordination), a person can sometimes resolve conflicting claims that software cannot safely settle.
For example, if two devices disagree about who owns a signing key, preserve both claims.
Say whose work pauses, what can continue, what evidence the person sees, and what their choice authorizes.
Record a human judgment separately from the facts the device verified.

### D7. Different kinds of data need different cryptographic protections

Trace the Constitution separately from the app data that depends on it.
Show how a new device gets from an independently trusted anchor to verified events and how the Manager uses them to decide who may receive a key.
Then identify which decisions an app can rely on and what it must verify for itself.

Compare four cases from [the requirements](../Documentation/crypto/README.md#d7-different-kinds-of-data-need-different-cryptographic-protections).
Consider minutes with signed amendments, replaceable letterhead, short-lived chat, and an unrecorded call.
For each, ask what a newcomer can read, what a replacement device must recover, what evidence must survive, and when devices can discard keys.
One app may handle all four.
Use the answers to decide where a common protocol fits and where it would retain too much or prove too little.

## 2. Trace the ancestry of the running protocols

Build an index in the same README and link it to the detailed accounts under `Documentation/crypto/`.
Start from a named revision of the running code.
Use [related work](../Documentation/related-work.md), [history access prior art](../Documentation/history-access-prior-art.md), and the [Cuttlefish notes](../packages/cuttlefish/README.md) as leads.
Check each attribution against primary sources and the code that calls the protocol.

| Start with | Question for the account |
| --- | --- |
| Identity, device linking, and team admission | What does the human authenticate, and how does that evidence reach the first trusted device key and Constitution anchor? |
| Cuttlefish prekeys, X3DH, and Double Ratchet | Which parts of Signal's specifications run during a distribution? Does the exchange continue long enough to support the recovery claims we make? |
| Sender Keys, redistribution, and Hub publications | Where did the chain, signature, and distribution rules come from? Which keys do we retain, export, or discard on each path? |
| NoteToSelf epochs and shared history | Which decisions have documented origins? Compare Matrix Megolm, Keybase teams, Secure Scuttlebutt, and p2panda as alternatives where they address the same requirement. |
| Constitution events and team authority | Which evidence lets a newcomer check the roster without first trusting it? Which policy authorizes a key release? |
| Signed Git history and application records | What does the publisher sign, what does the author sign, and which evidence must survive a merge or republication for this app? |

Classify each mechanism separately.
**Adopted** means we follow the cited construction.
**Adapted** means we can identify what we borrowed and changed.
**Influenced by** means we have evidence that a design informed ours.
List similar systems separately as comparisons when the historical connection is unknown.
Mark gaps in provenance explicitly.

For every material departure, give a reader enough information to challenge it.

1. Cite the source revision and section, or a pinned reference implementation if no specification covers the behavior.
   State the problem it solves, the assumptions it makes, and the property we want.
2. Link to the Small Sea implementation and its callers.
   Describe the actual message sequence, authenticated fields, state changes, key lifetimes, and failure behavior.
   Label proposed changes separately.
3. Identify the difference and cite the relevant D1–D7 requirements.
   Explain why the original approach falls short and what alternatives we considered.
   If we find no justification, flag the departure for reconsideration.
4. State which guarantees still hold, which we give up, and which remain uncertain.
   Link each claim to an argument, a published analysis with matching assumptions, a micro test, or an experiment.
   Say what each piece of evidence establishes.

### First two departures to document

**Prekey allocation (D1, D2).**
Compare [X3DH §§3.3 and 4.6](https://signal.org/docs/specifications/x3dh/) with [the Manager's redistribution path](../packages/small-sea-manager/small_sea_manager/provisioning.py).
X3DH allows a run without a one-time prekey.
Our Manager deliberately omits one even when the bundle lists one because two senders can fetch the same bundle.
Distinguish that deployment choice from changes to the algorithm.
Document how long a recipient retains the relevant private keys and what that means for recorded distributions.

**Rereading publications (D3, D4, D5).**
Trace one message key from encryption through upload, head publication, rereading, invitation, and rotation.
Identify when the Hub keeps a key that a messaging client could discard.
Compare the result with [Megolm's history sharing](https://spec.matrix.org/latest/olm-megolm/megolm/) and the shared stores in the prior-art note.
Can a survivor pass on exactly the history it accepts and preserve independent evidence of who wrote it?

Before choosing a replacement, use these accounts to trace one read and one key release across component boundaries.
At each step, name the evidence the next component needs and check whether the previous one actually supplies it.
Turn the first unsupported assumption into a question for the experiment.

## 3. Test the design against the loss of a publisher

Use Core and an app that deliberately retains versions and authorship.
This experiment tests recovery of shared history (D4).
It leaves the choice of protocols for replaceable documents, chat, and live calls open (D7).

Can Alice admit Bob from her surviving laptop after her phone disappears for good?
Bob should be able to read the history the team still shares, tell who wrote it, and publish work the other members can verify.
If the team later removes Bob, Alice should still be able to read his old work without giving him the keys to her next edit.

### What we owe the team

Start with [the team's readership and integrity rules](../architecture.md#security-under-radical-decentralization).

- A new teammate gets the shared history the application retains.
  A new device of an existing teammate also needs that history, but linking a personal device and admitting a teammate require different evidence.
  Neither act gives a teammate access to someone else's NoteToSelf.
- A reader can distinguish the author of a change, the device that published a copy, and the device that supplied a decryption key.
  Repair must preserve the evidence for each claim.
- A device can stop sharing future work once it learns of a removal.
  Record exactly when each writer learns, changes keys, and resumes publishing.
  A disconnected writer may still be sharing with the old audience.
  No one can take back keys or plaintext Bob already has.
- A provider can retain every upload, withhold objects, replay an old view, or show two readers different views.
  Give Bob copies of the ciphertext even after removal.
  A failed download says nothing about whether Bob has a usable key.
- Assume at least one willing current device holds a complete readable copy and the evidence it used to accept it.
  If some evidence is missing, identify whose work pauses and what could resolve it.
  No protocol can recover the only copy from a device that disappeared.

**Open question for the team.**
When two devices upload changes and only one advances the shared head, did the losing device share its contribution?
Keep that upload separate from both private drafts and retained history throughout the experiment.
Measure who can read it before deciding what to promise.
Include a later merge that deliberately shares the contribution.

### Run the same scenario for each design

Extend the [sibling Core experiment](../Experiments/sibling_core_divergence/README.md) on local MinIO.
Its recovery helper asks the original publisher for individual message keys.
That worked when Bob already had the old chain's verification key.
It failed when rotation replaced the distribution before Bob collected it.
Republishing a head under a sibling's key also stranded an existing reader.
Keep the original ciphertext and the existing reader in the test.

1. Alice's phone publishes a Core link and an app object.
   Arrange a successful upload that loses the head race between two retained publications on the same chain.
   Rotate the phone's sender key and publish again.
   Alice's laptop reads both generations.
   Carol reads them independently and goes offline.
2. Remove the phone from the harness.
   Keep no test shortcut to its private state.
   Start Bob with an empty store and invite him from the laptop.
   Save what Bob receives at offer, acceptance, finalization, and first sync separately.
   At each point test what the delivered bytes let him decrypt, even if the normal importer discards fields.
3. Have Bob fetch and authenticate both generations, restart, and read them again.
   Compare object digests, Git ancestry, signatures, and expected publishers with Carol's records.
   Bring Carol back and repeat her reads without giving her replacement keys.
   Try a wrong berth, a substituted verification key, and a valid older head.
   Distinguish a forgery from an authentic view whose freshness the reader cannot establish.
4. Have Bob publish something the team keeps.
   Remove Bob while Carol is offline.
   Publish from Alice, then reconnect Carol with an unsent edit.
   Check what Carol does before she publishes and whether both survivors can still read Bob's contribution.
   Give Bob all subsequent ciphertext and delayed deliveries.
   Check each writer separately, including a write made before that writer learned of removal.
5. Copy the laptop's state at each boundary and try to read the provider's archive with that copy alone.
   Separate plaintext already on disk, keys that unlock older objects, keys that predict later reads, and signing authority.
   Include abandoned uploads, old invitations, recorded key deliveries, and retired prekeys.
   Repeat after rotation with no continuing access to the laptop.

Run today's code first.
When a step fails, record the first missing fact or secret.
Use an explicitly labelled manual handoff to study later steps independently.
Keep the run without assistance as the baseline.

### Compare two ways to supply history

**Keep Sender Keys and make retention explicit.**
Have the laptop supply the keys for retained iterations and evidence binding the old chain's signing key to the phone.
Try a whole receiver record as a control.
Check whether skipped keys cover the losing upload and whether a chain key grants additional future reads.
Can Bob verify the phone's binding independently of the laptop's word?
Measure the bytes and database writes per upload and per join.

**Use keys for stored objects.**
Try a fresh content key per object and carry the keys for retained objects in an authenticated history index.
Protect access to the index with fresh key material when the audience changes.
Keep publisher signatures and logical object coordinates independently verifiable.
Test whether the provider's old copies of the index or key envelopes defeat selective sharing.
Use [NoteToSelf's epoch encryption](../packages/small-sea-hub/small_sea_hub/crypto.py) as a simpler control.
One shared key opens every object under it and by itself cannot identify which device wrote one.

For each run, record the commit, command, intervention, and a table with one row per reader, event, and object.
Record whether the reader could obtain bytes, decrypt, verify authorship, and accept the result, with the evidence for each answer.
Count the objects and keys a survivor must retain and what a join transfers.
Compare the same histories at two sizes.

Reject a design that needs the lost phone, breaks Carol's reads, lets a key courier silently replace the author, or gives Bob fresh keys after a writer has acted on removal.
If the designs differ on abandoned uploads, bring that result to the team before choosing.
If neither works, rerun the smallest failing case only if it could teach us why or suggest another approach.

## 4. Check how the protocols work together

Use the first run to locate the next failure.
For each handoff below, write down who makes the decision, which bytes they authenticate, where the verification key came from, and what survives a crash.
Keep observed behavior separate from the [proposed bootstrap transcript](../Documentation/bootstrap-trust.md#five-decisions-not-one).

| Handoff | What to check next |
| --- | --- |
| Human to first device, then sibling | Trace the comparison through identity recognition, NoteToSelf epoch delivery, and enrollment in each team. Substitute a request from another attempt. Check that recognizing a sibling alone cannot authorize team access. |
| Invitation to admitted reader | Compare the token with the signed proposal and the final admission decision. Try an expired, revoked, and never-completed invitation. Find the earliest point at which its holder can read team data. |
| Accepted Constitution to key recipient | Start from the adopted anchor. Trace device ownership and authority for the berth and action through a disputed or stale view. Evaluate historical authorship separately from permission to receive the next key. |
| Device to device | Trace a signed prekey through X3DH, the ratchet message, and installation. Replay an old valid bundle, rotate before pickup, and deliver conflicting records in both orders. Check retries after a crash and what a later prekey compromise reveals. |
| Hub to storage and back | Trace session authorization, expected publisher, team, berth, path, and ciphertext through Cod Sync to signed commits and application records. Lose the response after a successful write, restart, and race a second writer. Check for reused key state, lost evidence, and silent rollback. |
| Removal to continued work | Repeat the departure with one lost sibling and with an entire teammate. Check pending deliveries, backups, and a restored device. If the old provider refuses writes, demonstrate what the survivors can carry to a fresh team and what authority they must establish anew. |

Three places to check first on the starting commit `5f0b811`:

- [Manager provisioning](../packages/small-sea-manager/small_sea_manager/provisioning.py) puts the inviter's serialized sender record into a base64 token.
  [The serializer](../packages/small-sea-note-to-self/small_sea_note_to_self/sender_keys.py) includes saved message keys.
  The distribution parser used at acceptance ignores them.
  Test the token itself before treating admission as the moment of disclosure.
- [The Hub](../packages/small-sea-hub/small_sea_hub/backend.py) saves advanced sender state after the provider reports success.
  A successful object upload and winning the shared head are separate events.
  [The receiver](../packages/cuttlefish/cuttlefish/group.py) also derives keys for skipped iterations, even when it never fetched those objects.
- The Manager's `remove_teammate` deletes local receiver rows for the removed devices and rotates the local sender key.
  Check a cold read of Bob's old publication after removal.
  A warm Git checkout can hide the loss of a decryption key.

## 5. Decide whether to adopt a design

1. Record the baseline and comparison alongside the experiment.
   Review the readership decision, the evidence a survivor must keep, and the cost of compromise before changing shared formats.
   If no option earns adoption, document the reasons to defer and stop here.
2. If we choose a design, demonstrate it through one Core history and one app berth.
   The Manager decides membership and key release.
   The Hub handles network traffic and enforces local access.
   Repeat with real Hub delivery, fresh stores, and no manual transfer beyond the intended human ceremony.
3. Turn each discovered failure into a local micro test at the component that makes the decision.
   Keep one end-to-end run that covers admission, rereading, removal, and return from offline.
   Document which failures require a human choice and preserve both alternatives.
4. Update the protocol accounts and affected specifications with the claims the run supports, remaining assumptions, and counterexamples.
   For every material departure we keep, link the source, the requirement, the decision, and the evidence in both the design and the working demonstration.
   Summarize what each participant can read, forge, or prevent at each step.
   Have a reviewer trace one accepted read and one denied key release from the recorded evidence.
   A passing demo alone cannot establish protocol security.

Related work covers [newcomer reads](https://github.com/benjaminy/small-sea-collective/issues/280), [sibling divergence](https://github.com/benjaminy/small-sea-collective/issues/319), and [conflicting chain records](https://github.com/benjaminy/small-sea-collective/issues/320).
For delivery and rotation, revisit the [shared prekey decision](../Documentation/prekey-collision.md), [stale bundles](https://github.com/benjaminy/small-sea-collective/issues/273), [NoteToSelf lifecycle](https://github.com/benjaminy/small-sea-collective/issues/270), and [periodic rotation](https://github.com/benjaminy/small-sea-collective/issues/73) against the same compromise cases.
