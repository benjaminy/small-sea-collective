# Related Work

Two questions guide the comparison.

- Can a team keep its identity and history as it changes applications, providers and eventually every founding member?
- Can teammates use different services they already subscribe to and still find working together as easy as joining a hosted application?

Small Sea bets that it can do both without asking anyone to operate an application server.
The Constitution preserves evidence of common ancestry even if people disagree about who continues the team.
The ordinary aim is [agreement on the shared parts of each app](../architecture.md#what-teammates-aim-to-agree-on).
A split is an exceptional outcome.

## What to study next

### Can people bring their own infrastructure?

Start with **Delta Chat and Webxdc**.
[Webxdc](https://webxdc.org/docs/) lets people use an app together in a chat.
The messenger supplies identity and carries updates, much as the Hub does for Small Sea apps.
Try a shared checklist, then have someone leave the group and edit it.
The [update API](https://webxdc.org/docs/spec/sendUpdate.html) describes cases where the app can call it but the messenger sends nothing.
What could the app honestly tell the person who made the edit?

Delta Chat works across email providers, yet its [provider guide](https://providers.delta.chat/) recommends Chatmail relays.
Its [account of the change](https://delta.chat/en/2024-05-31-instant-onboarding) explains what purpose-built email configurations bought in signup time and delivery speed.
Which conveniences can we deliver when neither teammate changes providers?

[Unhosted](https://unhosted.org/book/) and [remoteStorage.js](https://github.com/remotestorage/remotestorage.js) start with a person's choice of storage.
The library can sync app data with Dropbox or Google Drive.
Small Sea also needs Alice on Drive and Bob on Dropbox to read each other's work.
Our [four-device runs](../Experiments/real_providers/README.md) showed that this works.
One timed run took 455 seconds and 1,532 provider calls.
That measures a scripted sequence, including device setup.
Watch two people connect their own accounts unaided and measure how long each waits to see the other's first edit.

[Sandstorm's Powerbox](https://docs.sandstorm.io/en/latest/developing/powerbox/) offers a related lesson about the app interface.
Study how an app asks for a resource and the user chooses what to grant.
In Small Sea the Manager makes allocation decisions and the Hub mediates access.

### What should happen when teammates disagree?

Start with [Local-first Auth](https://github.com/local-first-web/auth), formerly Taco.
It derives team membership, roles and device information from signed actions.
Compare two ways of reaching agreement after concurrent changes.
[p2panda](https://docs.rs/p2panda-auth/latest/p2panda_auth/) lets developers choose rules for invalidating conflicting operations and defaults to strong removal.
[Aranya](https://aranya-project.github.io/core-concepts/graph) puts commands in a deterministic order before applying policy.

Try the [Constitution spine scenario](../packages/small-sea-manager/small_sea_manager/spine/README.md) in each model.
Alice removes Bob while Bob adds a device.
Carol has already accepted the device when she learns of the removal.
Can she tell what changed, who decided and which work can continue while she considers the evidence?
Compare the cost of waiting for Carol with the consequences of automatically reversing a decision she has acted on.

### Can the team carry on after the founder leaves?

[Keybase Teams](https://book.keybase.io/teams) gives people experience of one team across chat, files and Git.
Study what a successor needs to take over those activities.
[Radicle](#3-radicle) addresses who can speak for a project.
[git-annex](https://git-annex.branchable.com/copies/) addresses who still has its contents.
Its [rules for dropping copies](https://git-annex.branchable.com/git-annex-mincopies/) are especially relevant when two keepers might delete their copies concurrently.

In the [encrypted restore experiment](../Archive/sync-ux-patterns/forge-hub-restore-results.md), Carol recovered Alice's release from Bob's storage after Alice's storage disappeared.
Carol's device already held the keys.
The [clone experiment](../Archive/sync-ux-patterns/forge-history-recovery-results.md) showed how a newcomer could find a missing piece of history in a teammate's copy.
Try the whole succession with two apps and a new teammate.
Can they establish which release the team accepted, find a surviving copy and read it without help from the founder?

## Earlier comparisons

The following April 2026 notes ask how contributors to other projects might challenge Small Sea's claims.
The numbers identify entries in that survey, without ranking today's research priorities.

Terminology is not settled.
This document uses **Team** in the repository's current protocol sense, but a deferred design direction may generalize that substrate to **constitutional groups** and reserve **Team** for the UI treatment of groups with durable social identity.
The comparisons below should not be read as a decision against that direction.

Small Sea can expose observed equivocation but cannot prove the absence of a hidden fork or provide global uniqueness for rivalrous state without additional authority or consensus.
Its wager is that human-scale teams already resolve continuity and legitimacy by spending social capital, so the protocol should preserve evidence and ambiguity rather than counterfeit consensus.

---

## 1. Jazz (Garden Computing)

<https://jazz.tools/>

**What they do.**
A toolkit for building apps with distributed state, built around CoValues (custom CRDTs) and explicit Groups & Accounts as permission/identity primitives.
Every CoValue is owned by either an Account (private) or a Group (shared); cryptographic permissions are handled by local crypto.
Documentation explicitly states that Groups are how Jazz controls who gets access and what they can do.
Active development through 2026; Jazz appeared at Local-First Conf 2024.

**What they would say.**
"We have first-class Groups in our type system.
We have had this for years.
What is novel here?"

**Differentiation.**

- Jazz Groups are *permissions on data* — a scoping mechanism for who can read/write a CoValue.
  Small Sea's current Teams combine a signed constitutional history, per-context identity, app berths, and a social continuity boundary rather than serving only as an access-control attribute.
  If Small Sea generalizes that substrate, the distinction must rest on those mechanics rather than on reserving the word "group."
- Jazz also permits Groups to be members of Groups, with inherited roles and cascading permissions and removal.
  That is useful prior art for the obvious hierarchical design and a warning about what it imports: transitive authority, role precedence, and key rotation coupled to a group graph.
  Reference: <https://jazz.tools/docs/react-native/permissions-and-sharing/cascading-permissions>
- Jazz uses Jazz Cloud (a hosted sync mesh) by default, even though it is self-hostable.
  Small Sea's "no bespoke services even for sync" rule is a sharper constraint than Jazz adopts.
- Jazz is CRDT-centric (CoValues are CRDTs); Small Sea's bet on version-control-style history with 3-way merge is explicitly the alternative path on the longevity-vs-immediacy axis.
- Accounts in Jazz are global to the Jazz substrate.
  Small Sea identity is per-team-scoped by default.

**Risk.**
This is the strongest territorial claim in the landscape.
Any public Small Sea pitch should engage Jazz by name rather than ignore it.

---

## 2. Earthstar

<https://earthstar-project.org/>

**What they do.**
A local-first, peer-to-peer protocol and library for small-scale decentralized apps.
Each *share* (their group concept) has an address and a secret; knowledge of the secret grants write access.
Storage is offline-first, syncing happens between trusted peers via append-only feeds.
Active maintainer (Cinnamon Bun) with standing in the local-first community.
Recent versions added local-network peer discovery via DNS-SD.

**What they would say.**
"We have been doing local-first decentralized groups since before this conversation started."

**Differentiation.**

- Earthstar shares are intentionally minimal — knowledge of a share secret equals access.
  Small Sea separates a content-addressed signed Constitution event DAG from versioned identity, admission, integration, and encryption extensions.
  Earthstar is "bring your own group concept"; Small Sea provides a small interoperable history core without fixing one governance structure.
- Earthstar treats one keypair as one author across all shares; Small Sea defaults to per-team-scoped identity, so the same person presents separately in different teams unless they deliberately link.
- Earthstar is intentionally small-scope.
  Small Sea is also small-scope but expects to host meaningful applications (file stores, structured data, the social bridging app) rather than primarily journals and chats.
- Earthstar's insistence that workspaces remain independent and self-sufficient is positive evidence for the many-groups side of Small Sea's design.
  It also makes the operational question unavoidable: creating a new cryptographic group must remain cheap enough that conversations and temporary workspaces do not become administrative objects.
  Reference: <https://github.com/earthstar-project/earthstar-docs/blob/main/docs/intro/rules-of-earthstar.md>

**Risk.**
Real but limited.
Earthstar's stance is sufficiently minimalist that the differentiation on governance and identity scoping is genuine, not cosmetic.

---

## 3. Radicle

<https://radicle.dev/>

**What they do.**
Local-first, peer-to-peer code collaboration on Git.
Each participant runs a node; nodes gossip and replicate Git repositories via a peer-to-peer network.
Their *Collaborative Objects* (COBs) put issues, code reviews, and discussions inside the repo, replicated alongside source.
Active in 2026 (v1.8.0), well-funded, two FOSDEM 2026 talks.

**What they would say.**
"Code review is teamwork.
We have been doing local-first peer-to-peer team collaboration on Git for years."

**Differentiation.**

- Radicle is code-collaboration-specific (project teams of developers).
  Small Sea is a general framework for diverse team types — families, neighborhoods, hobby groups, professional circles — most of which never touch a code repository.
- Radicle nodes gossip directly between peers.
  Small Sea routes communication through users' generic cloud storage and notification services, not bespoke nodes.
- Identity in Radicle is one keypair per developer, used across all repositories.
  Small Sea is per-team-scoped.
- A Radicle repository's stable identifier derives from its initial identity document while signed delegate state can evolve afterward.
  That is a useful separation between technical origin and current recognized continuation, even though Small Sea declines Radicle's delegate-selected canonical state.
  Reference: <https://radicle.dev/guides/protocol>

**What the forge work changes.**
Radicle is now a close comparison for how a team maintains a shared project while each person publishes independently.
Compare its [patch revisions](https://radicle.dev/guides/user) with our [review walkthrough](../Archive/sync-ux-patterns/forge-review.md) when Alice rebases code Bob is reviewing.
Its [canonical references](https://radicle.dev/2025/08/12/canonical-references) give delegates a way to agree on a default branch.
Which decisions need that much coordination, and which branches can each teammate follow independently?

---

## 4. Spritely Institute

<https://spritely.institute/> · <https://spritely.institute/goblins/>

**What they do.**
A nonprofit research institute building Goblins, a distributed object-capability programming environment, as the substrate for secure decentralized applications.
The full institute name is "Spritely Networked Communities Institute"; their stated mission centers on communities organizing, governing, and protecting their teammates.
Christine Lemmer-Webber (co-author of ActivityPub) is the lead.
Active in 2026, presenting at QCon London.

**What they would say.**
"Communities are the entire point of our institute.
We have been thinking about decentralized communities at the foundational layer for years."

**Differentiation.**

- Spritely operates at the *programming environment* layer (object capabilities, distributed objects, OCapN protocols).
  Small Sea operates at the *application framework* layer (apps backed by user-owned cloud storage).
  Different abstraction levels, potentially complementary.
- Spritely's "communities" are a research target framed in capability-secure terms.
  Small Sea's teams are concrete deployment artifacts with file-level semantics, governance roles, and a specific admission protocol.
- Spritely's worked examples grant concrete capabilities such as guest posting, reviewing, and restricted editing rather than a broad organizational relationship.
  That supports defining cross-group links as specific verbs and keeping application authority narrower than group recognition.
  Reference: <https://files.spritely.institute/papers/spritely-core.pdf>

**Risk.**
Branding-adjacent rather than design-adjacent, but the visibility of the Spritely team in the decentralized-web scene means they should be named and credited explicitly when the conversation turns to community-scale decentralized infrastructure.

---

## 5. Adjacent but More Distant

These projects are part of the surrounding conversation but do not directly contest the "local-first teams" ground.

- **Secure Scuttlebutt / Manyverse / Patchwork.**
  Friend-graph rather than team-graph.
  Treated in detail in `packages/the-hedgerow/README.md`.
  Loud, recognizable community; worth citing whenever the social-data topic arises.
- **Briar.**
  Peer-to-peer encrypted messaging with private groups.
  Surveillance-resistant focus.
  Different threat model and different social primitive (contact rather than team).
- **Iroh (n0-computer).**
  Substrate-level peer-to-peer networking.
  Not group-centric, but used to build group-shaped things.
  Relevant if Small Sea ever revisits direct peer transports.
- **Matrix P2P / Pinecone.**
  Federated chat with experimental local-first variants.
  Rooms are team-shaped but the primary deployment model is homeserver-federated.
- **MLS (Messaging Layer Security) ecosystem (Wire, parts of Webex).**
  Defines a group key-agreement protocol; useful as a comparison for Cuttlefish's group-message handling, less so for the social architecture.

For how Signal, Matrix, MLS, Keybase, Secure Scuttlebutt, p2panda and Keyhive let new members read history encrypted before they joined, see [history-access-prior-art.md](history-access-prior-art.md).
- **OrbitDB, Berty, Holepunch/Pears.**
  Each lives in the decentralized-collaboration neighborhood with various group concepts; none clearly contests the team-as-primitive framing.
