# The Hedgerow

**Status:** concept-stage app.
This package currently contains only enough metadata to be a valid workspace teammate; it does not implement the app yet.
"The Hedgerow" is a working name (replacing an earlier placeholder, "Word of Mouth") pending namespace and trademark collision checks; see Challenging Question 2.
Current Product Shape lists the load-bearing hypotheses that have emerged with the name: stronger than brainstorms, weaker than final requirements.
Where the naming discussion exposed real design tensions, this document preserves the tension rather than pretending it has been settled.

The Hedgerow is a Small Sea answer to public social media's discovery problem.
It is the *beyond-one-team* app: explicitly about carrying things out of one team context and into another.
Other Small Sea apps cover private and intimate communication; this one is not trying to.
But "beyond one team" does not mean "to the whole world."
The core idea is that posts do not broadcast directly.
They travel from team to team because someone with standing in two teams deliberately carries a post between them.
Everyone in a team knows who brought a post to that team.
Each person who wrote or carried it chooses whether their name goes any further.

That path matters:

- It makes propagation socially meaningful.
  A specific person, in a specific pair of teams, decided this should cross.
- It gives recipients context for why the post reached them and through whom.
- It gives a reader somebody to ask, one step at a time, without a central platform, global account registry, or universal feed index.

The structure is bipartite: people on one side, teams on the other.
The social act that matters is one person — with standing in two teams — choosing to carry something across.
That is not a "friend of a friend" graph.
It is a membership-overlap bridge, and the carrier's standing in *both* team contexts is what gives the relay weight.

The product question is whether the experience can feel less like shouting into a crowd and more like, "Someone in our book club brought this in from their kid's school parents group."
Note what that sentence does not say: it claims no friendship and asserts no graph distance.
It names two contexts and the person who bridged them.
That is the social object The Hedgerow tries to make first-class.

## The Metaphor

A hedgerow is the dense edge ecosystem that sits between cultivated plots: old, organic, hosting disproportionate biodiversity, and quietly doing the work of connecting otherwise separate patches of habitat.
A team's working space is an **allotment** — the cultivated plot.
The Hedgerow is what surrounds, separates, and connects the allotments.
Things that matter across more than one allotment travel through the hedgerow, because someone with standing in two allotments deliberately carries them across.
The point is not just transit.
Like ecological edges, hedgerows keep neighboring communities from becoming sealed monocultures: they are where outside ideas, weak ties, and local surprises can cross without turning every field into the same field.

The definite article ("*The* Hedgerow") gestures at a single emergent fabric made of many overlapping team-allotments, in the same shape "The Internet" gestures at a single thing made of many local networks.
The metaphor lines up with the engineering: every relay is a signed, intentional, *bridging* act, not a broadcast.

One important caveat sharpened the metaphor: a hedgerow is a boundary, not a room.
That would be awkward if the product were framed as "each team has its own Hedgerow."
The current leaning is different: The Hedgerow is the mixed edge habitat where a person sees items from all the team contexts present in their local view, with provenance made explicit.
Teams remain the provenance and meaning contexts; they are not the primary navigation rooms.
This is a design hypothesis, not a settled UI specification.

## Current Product Shape

The rest of this document refines these four hypotheses, challenges them, and records open edges.
Specific UI/UX choices — vocabulary, provenance rendering, notification model, feed ranking — remain exploratory.

1. **The Hedgerow's job is the connective tissue between teams**, not the inside of any single team.
   Team-internal chat, files, structured data, and notes belong in other Small Sea apps.
   The Hedgerow is the *between*.
   Naming the connective system rather than any team's space is the same move "The Internet" made; it puts the product's emphasis on the value it uniquely creates.

2. **The primary user surface is a single mixed feed**, not per-team channels.
   Posts from many teams arrive in one place.
   Provenance — which team a post originated in, who carried it onward, how it reached this user — is rendered prominently on every post.
   Teams stay visible in the UI, but as Hedgerow-facing origin/destination profiles and filters, not as channels you navigate into.

3. **Every propagation is a deliberate human act.**
   Posts do not auto-broadcast across overlapping memberships, even when the membership graph would technically permit it.
   A person with standing in two teams must choose to carry a post from one to the other.
   The Hedgerow is meant to be a slow place with a high signal-to-noise ratio: each relay is someone deciding that the post is worth a team's attention.

4. **There should probably be no escape hatch.**
   The Hedgerow has no DMs, no private team mode, and no "post only to my team" flag.
   Hedgerow-native posts are born relayable; content meant to stay inside a single team lives in a different Small Sea app — likely the in-team chat-equivalent, not here.
   Keeping a single, focused job for The Hedgerow is what prevents it from collapsing back into "group chat with a forward button."

## Sacred Invariant

The central primitive is a **membership-overlap bridge**:

> A person who is a teammate of Team A and Team B signs an intentional act of carrying a Hedgerow post from Team A into Team B.

That bridge is the atom.
Not follower edges.
Not friends-of-friends.
Not server federation.
Not algorithmic recommendations.
A longer path is just a chain of these overlap bridges, where each hop is locally meaningful because the carrier has standing in the source context and the destination context.

This gives the app a different social geometry from ordinary social networking:

- **People are carriers, not audiences.**
  The important action is not that Bob follows Alice; it is that Bob belongs to two teams and chooses to spend some of his standing in one team by bringing something from another.
- **Teams are contexts, not channels.**
  A team is not a topic subscription or feed bucket.
  It is the social setting that makes a bridge intelligible.
  In The Hedgerow specifically, teams do not appear as navigable rooms; they are origin and destination profiles on every relay.
- **Edges are deliberate, not ambient.**
  The app should not infer a relay because two teams overlap.
  The overlap creates the possibility; the signed carrying act creates the propagation.
- **Local meaning beats global reach.**
  A relay that matters to one receiving team is more successful than a relay that spreads widely but loses the reason it was carried.

## The Shape

The Hedgerow lives between private team chat and broadcast social media.

Every Hedgerow item is anchored in a source team context.
It is a Hedgerow post: user-authored content stored in a Hedgerow berth.
When a teammate with standing in another team decides the item should cross, they relay it: a signed carrying act that takes the item from the source team into the destination team's Hedgerow-visible set.
It can then appear in mixed feeds produced from participants' local views of that destination team.
The receiving team can engage with it, ignore it, annotate it, or relay it onward.
Each relay adds a signed propagation hop.

The intended social units are existing Small Sea teams: families, projects, clubs, neighborhood groups, small professional circles, and other groups where membership has some real-world meaning.
A team is not a hashtag, subreddit, server, or algorithmic audience segment.
It is a group of people with a shared local history and a reason to trust each other at least a little.

The interesting object is the *carrying act*, not the post by itself.
The thing being carried may quote, summarize, reference, or paste material from elsewhere, but The Hedgerow does not need a special import protocol for that.
If another app wants to create a Hedgerow post, it can request a Hedgerow berth session through the Hub like any other app.
The thing The Hedgerow uniquely creates is the relay: the signed, stance-bearing act of carrying a Hedgerow post into a new team where the carrier has standing.
Designing around the relay (not the post) is what keeps this from collapsing into "group chat with a forward button."

## Core Loop

1. Alice writes a Hedgerow-native post in Team A.
2. Bob, also in Team A and a teammate of Team B, thinks Team B should see it.
3. Bob relays the post into Team B with a carrier stance and, optionally, a note explaining why.
4. Team B sees that Bob brought it, with his stance and note.
   It sees Alice's name and team only if she [took credit](#credit-beyond-your-own-team).
5. Someone in Team B may relay it onward, extending the path.

## Open UI/UX Ideas

These are strong leanings and live tensions, not commitments.

### Vocabulary candidates

The hedgerow metaphor has obvious verbs and nouns; some may end up in the product copy, some may stay metaphor-only.
Whether to lean hard into the ecological vocabulary or treat it as background tone is itself a design choice.

- **Plant**, **sow**, **tuck**, **leave** — author or place a post directly into The Hedgerow.
  "Sow" is the strongest ecological verb; "plant" and "leave" are plainer; "tuck" has a local, note-in-a-wall feel that may be too cute or may be exactly right.
- **Pollinate** (or *carry*, *relay*, *pass along*, *bring through*) — bring a post across a membership-overlap bridge into another team.
  "Relay" stays the protocol word; "carry" is likely the clearest human-facing verb.
- **Cutting** — a relayable thing carried into a new context while preserving its origin.
  This is thematically rich, but it may imply mutability or propagation-by-cloning more strongly than the protocol should.
- **Stile** — the connection point a carrier crosses; possibly an in-product affordance ("met them at a stile").
- **Gap**, **gate**, **crossing** — plainer alternatives to "stile."
  "Gap" can sound like a security flaw; "gate" can sound like approval bureaucracy; "crossing" is broadly legible.
- **Pleach**, **quickset** — beautiful hedge-specific words that may be useful as internal language but are probably too obscure for primary UI copy.
- **Allotment** — a team's space when the metaphor is being surfaced; in most UI text, "team" is probably still the user-facing word.
- **Forage**, **glean**, **browse** — reading verbs.
- **Tend**, **nest**, **roost** — staying-with-a-thread verbs.

The protocol-level word stays **relay** (a signed, verifiable propagation hop).

### Mixed feed vs. team-first surface

Earlier sketches foregrounded teams the way most Small Sea thinking does: pick a team, then read that team's space.
The Hedgerow name makes a different surface plausible.
If the hedgerow is the living boundary between cultivated plots, the primary experience may be a single mixed feed across all of the user's relevant teams: "walk the edge where my worlds overlap."

That shift solves one metaphor problem and creates several product questions.
It solves the awkwardness of "our Hedgerow" by making The Hedgerow the connective system rather than any team's own room.
It raises new questions about discussion context, moderation ownership, and whether a mixed feed can avoid becoming ordinary social media with better provenance.
Current leaning: posts arrive in a personal mixed feed, while replies and local moderation still happen in a specific team context.
That split needs design proof.

### Provenance rendering

"Easy to see who said this and where it came from" is a baseline for every post.
The harder question is *how much path* to show.
Floor: who brought it to this team, and the words.
Earlier names and teams appear only where [people took credit](#credit-beyond-your-own-team).
Open: whether to render the full upstream chain back to origin (richer "why me?" context but visual noise) or only the most recent hop (cleaner but loses upstream detail).
Likely needs UI invention — neither a citation list nor a simple breadcrumb is quite right.

The mixed-feed hypothesis makes provenance more important, not less.
If teams are not the navigation tree, then every post needs to explain why it belongs in this user's view: source team profile, receiving team profile, carrier profile, carrier stance, optional note, and whatever [credit](#credit-beyond-your-own-team) earlier people took.
Only the last carrier's word can be checked by a reader who knows nobody further back.

### How teams stay visible without being navigation

Since the primary surface is a mixed feed, teams cannot be the navigation tree.
They probably appear as: prominent Hedgerow-facing profiles on every post, optional facets/filters, a sidebar listing the user's own teams, and per-team filtering shortcuts.

### Forwarding with vs. without commentary

Two extremes are coherent products with very different cultures.
A silent forward keeps the "trust the post itself" energy and reads as pure word-of-mouth ("hey, look at this").
A required substantive note pushes the carrier into curator/editor stance, which is more deliberate but heavier — heavy enough, in a sparse early network, to suppress relays that should happen.

Current leaning is a middle floor: every relay must carry at least a single-emoji **carrier stance** — funny, interesting, confusing, infuriating, useful, beautiful, etc. (palette TBD) — with an optional note layered on top.
A longer stapled commentary is fully supported and reads as curatorial work; minimal-commentary-with-stance is the default tone.
Pure mute reshare is not allowed.

The stance is the carrier's read of the relay act, not a reaction to the post itself.
That framing keeps it from drifting into reaction-counter territory and keeps it useful as raw per-edge context (see Challenging Question 7): "Bob's last five carries into us were all 🤔" is honest, eyeballable, and not farmable into a global score.
The UI may present stance through a very large emoji palette, potentially including one- or two-emoji combinations rather than a tiny reaction strip.
At the same time, the default visible options should probably be carry-reason-shaped rather than knee-jerk-emotion-shaped: useful reference, worth discussing, question, concern, opportunity, local warning, delight, etc.
The exact glyphs are UI; the underlying stance may need a stable semantic label so future clients can render the same carry intent differently without changing the signed meaning.

Two tensions worth naming.
First, the emoji palette is itself an editorial choice; whatever sits in the set is what the product is telling carriers their stance vocabulary should be, and an "infuriating"-shaped option invites relays the product may not want to encourage.
Second, an emoji answers "what's the carrier's vibe?" but never "why *this* team?"; the latter still depends on the optional note plus Q7-style raw context, not on the floor itself.
The floor is tuned deliberately low because cricket risk dominates firehose risk in the early phase, and because the single-team-per-relay rule (see Asymmetric friction) carries most of the anti-firehose load that mandatory notes would otherwise have to carry.

### Notification model

Slow + deliberate cuts hard against per-post push.
A daily or weekly digest is plausibly the right default, with push reserved for mentions inside relays or carries that name a specific recipient.
Engagement metrics like daily active users will mislead — The Hedgerow succeeds if people open it occasionally and find good stuff, not constantly.

### Feed ranking

Probably chronological.
Algorithmic ranking solves a volume/noise problem this app has already designed away, and unranked feeds resist the engagement-game dynamics this app exists to escape.
But "probably" is not "definitely" — there may be a place for receiver-side per-edge prioritization that does not look like a global score.

### Asymmetric friction

Slow propagation, fast forwarding.
Pollination is the central act and the most common action; it has to be one click/tap from the feed view.
Friction on a *new post being created* or on *something propagating automatically* is fine; friction on *a person deciding to forward* is bad.
This asymmetry is worth keeping as a north star when specific UI decisions come up.

The asymmetry has a sharper sub-rule: **fast per-relay, slow on fan-out.**
A single relay action targets exactly one destination team.
Relaying the same post into a second team is a second deliberate act — not a checkbox-list multi-select.
Each individual forward stays one-tap; carrying something to many places stays expensive in human attention rather than in clicks.
This puts the natural cap on broadcast-style behavior at the UI layer instead of asking content-floor rules (mandatory notes, length minimums) to do that work.

### Cold start

Cross-pollination only works once there is enough density of teams, teammates, and overlap.
In a young Hedgerow with few users, deliberate-only propagation means almost nothing propagates and the feed looks dead even when the protocol is working.
Launching into an already-dense seed community (Small Sea Collective teammates, a deliberately recruited cohort) is probably how this gets off the ground; "open it up and watch it grow" will not work for a slow-by-design feed.
See also Challenging Question 13.

## What This Is Not

The easy contrast cases:

- It is not a global Twitter/X clone.
- It is not a firehose protocol.
- It is not a popularity contest built around follower counts.
- It is not a generic ActivityPub server.
- It is not a DM app, a private-team mode, or a substitute for in-team chat.
  Those jobs belong to other Small Sea apps.
- It is not a moderation-free public square.

The harder adjacencies — the things users will actually mistake this for:

- It is not "group chat with a forward button."
  The carrying act is signed, stance-bearing, destination-specific, and intentional, not a context-free reshare.
- It is not Slack Connect or a cross-org channel.
  Relays are bridge events, not a persistent shared room between two teams.
- It is not a mailing-list digest or a Facebook-Group crosspost.
  There is no global publishing surface, and subscribing is not the act that pulls content in — a teammate carrying it in is.

## Why Small Sea Specifically

The reason this app needs Small Sea, rather than any other substrate, is that team membership is itself a real, decentralized, cryptographic thing in Small Sea — not a server's opinion.
That is what makes a relay authenticatable as a *team-internal act* without a platform vouching for the team.
"Bob, who really is a teammate of Team A, really did decide to carry this into Team B" is a statement that Team B can check here in a way it cannot on ActivityPub, AT Protocol, or Nostr, as far as "Bob is our teammate and sent this."
That he also belongs to Team A is his word.

Everything else Small Sea provides — local-first storage, signed identity, Hub-mediated transport, human-repair-over-false-certainty — is shared with every other Small Sea app, necessary but not distinctive to this one.

## Comparison Points

None of these projects is the model; they are mirrors.
Briar and Secure Scuttlebutt take social trust, local storage, and peer-to-peer propagation seriously, but both organize around individual-to-individual graphs; The Hedgerow organizes around team-to-team bridges.
Nostr, ActivityPub, AT Protocol, and Farcaster are mostly contrast cases — they show how quickly "social protocol" turns into public infrastructure, global identity, firehoses, and moderation pressure.

### Secure Scuttlebutt

[Secure Scuttlebutt](https://scuttlebot.io/more/protocols/secure-scuttlebutt.html) shares the local-first, signed-feed instincts, but it is structurally a *follow graph between individuals* with friends-of-friends propagation.
The Hedgerow is bipartite: people × teams, with bridging acts as the propagation event.
Different math, different politics, different failure modes.
SSB is useful as a substrate inspiration; it is not the social model.

Borrow:

- Signed local-first social data.
- Socially bounded replication instead of universal indexing.

Reject or rethink:

- The Hedgerow is team-mediated, not individual-follow mediated.
- A global-ish gossip network of individual feeds is the wrong shape for the bipartite team-bridging model.

### Nostr

[Nostr](https://nips.nostr.com/1) is useful because it is radically simple: signed events are published to relays, and clients subscribe by filters.

Borrow:

- A small, inspectable signed event envelope.
- The idea that relays can be dumb transport/storage infrastructure.
- Cryptographic event identity.

Reject or rethink:

- Public relays are the wrong trust shape for Small Sea.
- Nostr's global key identity is too account-centric for team-mediated context.
- Relay shopping should not bypass the local Hub.

### ActivityPub and Mastodon

[ActivityPub](https://www.w3.org/TR/activitypub/) is the standard comparison for federated social networking: actors publish to outboxes and servers deliver activities to inboxes.

Borrow:

- Clear verbs for social actions: create, announce, reply, like, delete, block.
- Separation between client-to-server and server-to-server concerns.
- Lessons from Mastodon moderation and federation failure modes.

Reject or rethink:

- Server-instance identity is not the right primitive; Small Sea teams are.
- Inbox delivery to arbitrary remote actors is broader than the desired first slice.
- Public web addressing creates discovery, moderation, and takedown pressures that The Hedgerow may not want at this stage.

### Bluesky AT Protocol

[AT Protocol](https://docs.bsky.app/docs/advanced-guides/atproto) is a strong comparison for portable identity, signed repositories, and separable app views.

Borrow:

- Signed data repositories as a durable user-data substrate.
- The distinction between raw protocol data and app-specific views.
- Account portability as a product value.

Reject or rethink:

- AT Protocol is built for large public networks; The Hedgerow is not.
- Big relays and firehose services would distort the team-bridging premise.
- Domain-based public identity is not the same as Small Sea team membership.

### Briar

[Briar](https://briarproject.org/how-it-works/) is a comparison for resilient peer-to-peer communication.

Borrow:

- Direct, encrypted, device-to-device instincts.
- Offline and intermittent connectivity as normal.

Reject or rethink:

- The Hedgerow is not primarily a crisis-messaging or surveillance-resistant app.
  Containment is not its design center; accountable sharing outward is.
- Small Sea already routes communication through the Hub abstraction, so The Hedgerow should not choose transports directly.
- Contact-to-contact sync is a different social object than team-to-team relay.

### Farcaster

[Farcaster](https://docs.neynar.com/farcaster/learn/what-is-farcaster/messages) is useful as a contrast case: signed social messages propagate through hubs and eventually form a public social graph.

Borrow:

- Compact signed message types.
- Separation between custody identity and app signing keys.

Reject or rethink:

- Public global graph replication is not a Small Sea goal.
- Blockchain-backed identity and storage quotas are unnecessary here.
- "Hub" means something different in Farcaster; in Small Sea, the Hub is the local gateway and policy boundary.

## Privacy and Side Channels

The Hedgerow is for sharing across teams, not for keeping things inside one.
That asymmetry shapes what privacy means here.
The product has no DMs and no "post only to my team" flag (see hypothesis 4).
Anyone who posts into The Hedgerow is accepting that the post may be carried across bridges to teams the author cannot enumerate in advance.
In the team-internal Small Sea apps, privacy is about containment; in The Hedgerow, it is about not leaking information about bystanders who never agreed to be visible.

That distinction gives three load-bearing principles.

### Three principles

1. **The Hedgerow's machinery says nothing about people outside the system.**
   If Alice does not use The Hedgerow at all, the protocol data, proofs,
   app-managed records, and cryptographic machinery should not make claims
   about her.
   A user can still type Alice's name into a post; no protocol can prevent
   ordinary human mention.
   The point is that The Hedgerow itself must not authenticate, infer, or
   leak non-participant identity as a side effect of relay verification.
   Other Small Sea apps are not expected to provide Hedgerow export hooks, and The Hedgerow should not pretend to police copy-paste from those contexts.
   Privacy for other apps remains those apps' responsibility plus the team's social norms.
   The Hedgerow's responsibility is narrower: make circulation inside The Hedgerow accountable.

2. **Posting into The Hedgerow is the consent gesture.**
   There is no per-post relayability toggle, no "Hedgerow-only" envelope flag, no opt-in dialogue at relay time.
   The choice to author here, instead of in the team-internal apps, is the consent.
   This is consistent with hypothesis 4: there is no escape hatch *within* The Hedgerow.
   Subsequent relays are part of the social object the author signed up for.

3. **Bridge certifications reveal exactly carriers and bridges — and nothing else.**
   When Bob carries a post from Team A to Team B, the social object that needs to be authenticatable is "Bob signed this bridge act, and each side's local bridge policy recognizes him for this purpose."
   Everything beyond that is bystander information that should not leak through the certification: who else is in Team A, what Team A's membership looked like before or after the relay, when Carol joined, how big the team is.
   This principle constrains the data model now, even before fancier cryptography is in play.

### What the third principle rules out

If we ever certify a path to strangers, this principle rules out several tempting data-model shapes:

- **Membership snapshots in the relay record.**
  A "snapshot of Team A at time T" is a roster of every teammate.
  Even if a verifier only checks Bob's path through it, the snapshot itself leaks size, structure, and — across multiple relays from the same team — join/leave events.
- **Merkle membership proofs in their naive form.**
  An inclusion proof for Bob exposes tree structure; depth implies size; comparing proofs across relays leaks membership rotation over time.
  Better: anonymous-credential-shaped primitives (BBS+, Idemix, accumulator-based membership).
  Issuing such a credential against a team-level public key would require an explicitly delegated issuer or a future threshold team-voice model that Small Sea does not currently have.
  Any candidate proof must name the technical origin, relevant event head, and bridge policy under which the issuer and Bob were recognized without exposing the whole teammate list.
- **Carrier history baked into the certification.**
  The Q7 "Bob's last five carries into us" context is a *receiver-side* computation over relays the receiver already has — not a packet attached to each new relay.
  If it were attached, downstream receivers could profile arbitrary upstream carriers and teams they have no business knowing about.
- **Naming fan-out destinations in the certification.**
  A shared session tag could link two carries a reader already sees.
  A reader who sees only one carry learns nothing about other destinations from that tag alone.
  Leave it out of the first experiment.
- **Fine-grained signed timestamps.**
  Per-second timestamps in any verifiable or exportable form double as fine-grained activity logs for teams that have done nothing wrong.
  The default signed granularity should be coarse (per-day) unless a specific use case requires otherwise.

### Credit beyond your own team

People can answer to their teammates without being named to everyone their words eventually reach.
So everyone knows who wrote or carried something into their own team, and each person says how to describe them beyond it.

> **If someone passes this along**
>
> ● Leave my name out\
> ○ Give me credit
>
> Your teammates will always know this came from you.
> We ask them to respect your choice when they pass it along.

- **The next carrier's app applies the choice.**
  That carrier is always a teammate of the person who made it.
  If Dee's app ignores Alice's choice, Alice's name travels and she can't call it back, but she knows whom to talk to.
- **Leaving out a name also leaves out the team.**
  "Someone in Parents of Transgender Children" may be as good as a name.
  The [Chatham House Rule](https://www.chathamhouse.org/about-us/chatham-house-rule) protects a speaker's identity and affiliation together, for the same reason.
- **Leaving it out is the default.**
  A name can be added later but not taken back.
  And if credit were the default, "Someone" would tell readers that a person had asked to be left out.
- **Nothing else that identifies the person travels either**, such as a signature, a key, a profile or an ID made from one.
- **A carrier may always leave out more than they were asked to**, including an earlier note.
  They can't remove what the words themselves give away without changing them, so their app shows the outgoing copy first.

We don't call this anonymity: teammates know, and anyone may repeat it.
Telegram's similar setting [unlinks the name but still shows it](https://telegram.org/blog/unsend-privacy-emoji?setln=be), which would not be enough here.

The cost is that a post can arrive as "Someone → Someone → Jo", which is how rumors travel.
Questions and corrections go back one person at a time, and stop at anyone who has left or forgotten.
A reader decides whether Jo's word is enough.

### Hedgerow-facing team names

Source and destination technical origins and living-continuation context have to be visible enough for receivers to understand the bridge and the basis on which its participants were recognized.
But the internal team name may itself reveal more than the bridge requires: "Cancer Support Group," "Union Organizing Committee," or "Lincoln Elementary IEP Dispute Group" carry more private context than "Caregivers Circle," "Local Tenant Organizers," or "Neighborhood Parents."

The likely middle ground is an optional **Hedgerow-facing team name** or profile.
It is not anonymity and not a secret relay route.
It matters only when someone takes credit, because [otherwise the team isn't named](#credit-beyond-your-own-team).
The rendered name can be chosen for this semi-public medium instead of
blindly exposing the internal Small Sea team label.
The product norm should be contextual disclosure: discreet enough to avoid
unnecessary leakage, honest enough that recipients can evaluate the bridge.

### Hedgerow-facing person profiles

The same contextual-disclosure idea probably applies to people.
When Alice takes [credit](#credit-beyond-your-own-team), readers don't need every piece of identity her own team knows:
legal name, family relationship, workplace role, email address, internal
nickname, or the sensitive reason Alice belongs to a team.

The likely shape is an optional **Hedgerow-facing person profile**: display name, avatar, short bio, and possibly per-team presentation choices.
The credit choice may turn out to be enough without it.
A profile would let participants choose what human-readable information crosses the
hedgerow with them, within policy limits.
Some teams or niches may require stronger disclosure before a post can be
carried.

### Side channels worth naming

Several side channels do not fall directly out of the relay record but will need explicit decisions:

- **Cross-certification correlation.**
  Two relays from the same team, verified against the same membership-state pointer, let an outside observer detect when that pointer changed — i.e., when someone joined or left the team.
  Mitigation is to choose primitives where individual credentials do not carry a global state reference that updates on every membership change.
  Some accumulator schemes manage this; some do not.
- **Receipts.**
  "Team B saw this" must stay strictly local.
  If receipts propagate upstream, the source team gets a readership signal it should not have.
- **Local moderation actions.**
  Hide, pin, quarantine, and block decisions are local.
  They must not propagate.
- **Per-edge throttling policy.**
  Team B's policy stance about Team A is internal to Team B.
  A neighboring team should not learn that B is throttling A.
- **Accumulated receiver-side profiling.**
  Even with no aggregate score and minimal certification leakage, a receiver who tracks "how often does Bob carry from Team A" is building a model of Team A's tempo over time.
  This is partly intentional — Q7 wants this signal locally — and partly a leak surface as it accumulates.
  It becomes uncomfortable if the same context is exported, summarized, or made queryable across teams.

### Out-of-system rebroadcast

Posting to The Hedgerow is consent to *Hedgerow-style* circulation: deliberate, accountable, team-bridged.
It is not consent to be screenshotted into Twitter, Reddit, or a public mailing list.
Technical enforcement of "do not re-broadcast" is impossible, so the levers are cultural and UX:

- **Provenance is part of the post.**
  Source/destination team profiles, carrier profile, and stance are visible by default.
  A post stripped of that context and tweeted is visibly missing its skin and reads as decontextualized — the same way screenshotting a Slack DM reads as a violation independent of the content.
- **No first-class share-to-social affordance.**
  The product never invites re-export.
- **Norm-setting in onboarding and product copy.**
  "Bridges *want* to be visible" is a within-system claim; the same visibility flips from social capital to creep when it leaves the system.
  Product copy needs to make that flip legible.

### Open questions

The principles above leave several questions unsettled:

- How is the upstream chain rendered to receivers? (See Q4.)
  A receiver takes the last carrier's word for everything earlier, and sees the names of those who took credit.
- How are membership credentials revoked when someone leaves a team, without producing a side channel that signals their departure?
  This intersects with Q5 (deletion) and the cross-certification correlation problem above.
- Should authors be able to limit a post's *carrier set* — for example, "anyone in Team A may carry this" vs. "only certain teammates"?
  The current model says no, on hypothesis-4 grounds and on the consent-by-posting principle, but a future use case may push back.
- Which protocol fields are useful for verification but inappropriate to show in the feed?
  Some signed metadata may be necessary for cryptographic correctness while still being socially noisy or revealing if rendered as user-visible context.

## Challenging Questions

These are not polish questions.
The answers could change the first real implementation.
The first one is the gate; nothing downstream can be answered generically.

1. **What is the first niche?**
   Mutual-aid updates, neighborhood alerts, small professional referrals, reading-group discoveries, event invitations, trusted classifieds — these want opposite tradeoffs on consent, visible context, deletion, and anti-spam.
   Pick one and the rest of these questions sharpen; defer it and they stay generic.
   Currently deferred — but flag any feature debate that would be settled by a niche choice.
2. **Is "The Hedgerow" the final name?**
   It is the working name, chosen to put the social object — a dense edge ecosystem connecting otherwise separate patches — directly into the brand.
   The article ("*The* Hedgerow") parallels "The Internet" as the singular emergent thing made of overlapping local pieces.
   The naming search moved through several adjacent metaphors:

   - *The Mangrove* had a strong marine/ecosystem feel, but Mangrove DAO already has a real developer-facing crypto footprint.
     Even if the product categories differ, the name risks search confusion and accidental Web3/DAO associations.
   - *The Tidepool* captured bounded local worlds connected by a larger sea.
     It is warm, inspectable, and very Small Sea, but may sound too gentle or nature-app-like if the surrounding product language gets cute.
   - *The Eddies*, *The Shoals*, *The Sound*, and *The Third Places* each captured part of the desired shape: local circulation, gathering, signal/place, and semi-public social pockets.
     None captured the living edge between bounded teams as directly as hedgerow.
   - *The Hedgerow* became more compelling once the UI hypothesis shifted from "each team has a channel" to "the user walks one mixed edge feed where many team contexts overlap."

   What still needs to settle: namespace and trademark collisions (GitHub orgs, npm/PyPI, `.org` domains, USPTO).
   Known collision notes so far: Hedgerow Software appears to be a real software company in the environmental-health/regulatory domain; Healthy Hedgerows appears to be a conservation app; Hedgerow Theatre, Hedgerow Farms, and The Hedgerow Group occupy unrelated cultural, agricultural, or consulting space.
   Also check whether *hedge*-as-finance pollutes the brand for some audiences.
   Until those checks come back clean, treat the name as promising but revocable.
3. **Who consents to a relay?**
   Authoring in The Hedgerow is the consent gesture; subsequent relays are part of the medium.
   If someone copies or summarizes material from another Small Sea app into a Hedgerow post, that is a social concern and possibly a source-app concern, not a special Hedgerow import category.
   Other apps may request Hedgerow berth sessions through the normal Hub process; The Hedgerow does not need a bespoke cross-app export contract.
   Whatever the policy, it must compose with Small Sea's existing Steward/Contributor roles, not ignore them.
4. **How is the path shown?**
   The Hedgerow is not the containment-focused app, but "make bridges visible" is the invariant, not "make every upstream detail visible in every context."
   Bridges *want* to be visible: being a known bridge between two communities is the social product.
   Receivers always see who brought the post to their own team, with that carrier's stance and note.
   Everyone further back [chooses](#credit-beyond-your-own-team) whether to be named.
5. **What does deletion mean?**
   Once a post has crossed team boundaries, revocation cannot be magic.
   But "I posted something wrong, embarrassing, or dangerous, please get it back" is a practical floor, not a research question.
   Whatever ships needs a credible deletion story before the first real slice: tombstone, request, key rotation, local moderation — likely all of these in different layers.
6. **What prevents laundering?**
   A harmful post could gain legitimacy by passing through a respected team.
   Recipients need to see each relay's stance, optional commentary, and dissent, not just the path.
   Cryptographic provenance (who signed what) and social provenance (why this carries weight here) must be distinguished in the UI; conflating them recreates the blockchain pitch's "we proved a hash, therefore trust it" failure mode.
7. **How does meaning emerge without a score?**
   A relay through a small, normally-quiet team should feel more meaningful than one through a big, chatty team that forwards everything.
   The trap is to compute a "team weight" — any aggregate becomes farmable, becomes a leaderboard, and recreates the engagement game this app exists to escape.
   Instead, surface the raw conditions per relay and let the receiver eyeball them:

   - The carrier's history of relays into *this* team (last N, with timestamps and carrier stances).
   - The carrier's recent fan-out — did they carry this same post into other teams in the same session or day?
     Since each relay targets a single team (see Asymmetric friction), fan-out is a temporal pattern, not a per-act count: the question is "is this a considered carry or a sweep?"
     This context is privacy-sensitive: naming the other destination teams may leak the carrier's memberships or other teams' existence.
     Can a receiver learn even “also carried elsewhere today” without asking the carrier to disclose it?
   - The carrier's stance emoji and any optional note.
     A team that forwards everything will not write personalized notes; when a note is present, its substance is itself a scarcity signal, and unlike a counter it cannot be farmed.
     Even without a note, the stance pattern over time is honest local context.
   - The source team's recent traffic into this receiver, drawn from what is already locally visible and rendered through the source team's Hedgerow-facing profile.

   No global aggregation, no global ranking score.
   The "rare relay from a tight team" reads as one entry in eight months with a real note; the "firehose team" reads as seven entries this week, all with the same stance and no notes.
   As a companion lever, receiver-side per-edge budgets ("more than 3 relays/week from Team A goes to a review queue") let receivers throttle locally without anyone having to compute a global metric.

8. **What is the anti-spam primitive?**
   Social scarcity is the layered answer: only team teammates can relay into their teams; each relay targets one team, so fan-out costs human attention rather than clicks; every relay carries at least a carrier-stance emoji, with optional substantive notes layered on top; and the receiver-side per-edge budgets from question 7 let teams throttle locally.
   That stack may be enough without quotas, allowlists, or quarantine states.
   The stance-floor is deliberately lighter than a mandatory-note floor would be, because the single-team rule already does most of the anti-firehose work and because cricket risk dominates firehose risk in the early phase.
9. **Can a team refuse a relay before it lands?**
   If Team B gets a post because Bob is a teammate, does it appear immediately, or does it enter a review queue?
   Is the answer different for read-write teammates and contributors?
   Receiver-side budgets push some of this into a configurable per-edge policy.
10. **What counts as authorship?**
    An optional relay note can change meaning dramatically.
    Is a relay-with-comment a new post that cites the old one, or the same post with attached commentary?
11. **Can teams survive being routing infrastructure?**
    If a team becomes valuable as a bridge to another audience, social pressure may change the group itself.
    Does the app need receiver-side queues, post categories, or team policy knobs so one family or club does not become a news distribution hub?
    Any answer has to preserve the no-team-channel hypothesis rather than smuggling channel navigation back in under a different name.
12. **How does a recipient know "why me"?**
    The card says who brought the post.
    It does not necessarily answer why it reached *this* team.
    The carrier-stance emoji is a low-cost partial answer (the carrier's read of the carry); a substantive optional note is the high-cost honest one.
    Only the stance is mandatory.
    The question gets sharper as the network grows out of the cricket phase, and the floor may need to rise.

13. **How does The Hedgerow bootstrap?**
    Cross-pollination needs density: enough teams, enough teammates, enough membership overlap that posts have somewhere to go and reasons to be carried.
    In a sparse early network, deliberate-only propagation produces a near-empty feed, which reads as broken even when the protocol is working.
    The first real deployment likely needs a deliberately recruited seed community rather than open signup.
    The commentary floor (see Forwarding) is deliberately tuned low — single-emoji stance, optional note — for the same reason: every additional unit of activation energy on the carry action is a relay that does not happen, and in a sparse network the cost of one missing relay is much higher than the cost of one light-touch one.
    Open: how to graduate from seeded into self-sustaining without diluting the trust properties that make deliberate propagation meaningful in the first place — which may include raising the floor as density rises.

## First Data Model Sketch

This is intentionally provisional.
The unique data type is the relay; the thing carried is a Hedgerow post.

- `relay`: the central object.
  Signer, destination, post reference, the earlier contributions as the carrier passes them on, carrier stance, optional relay note, coarse date, and the signer's credit choice.
  The signature is the destination team's ordinary signed commit.
  If we ever offer proof to strangers, the Hub would also need evidence of standing on both sides.
  The third privacy principle applies to references to that evidence too.
  Raw reusable policy-basis digests would reveal correlation and changes across Bob's relays, so a future design must either document that limited leak or use scoped, blinded, or unlinkable presentations.
  This sketch does not choose that cryptographic mechanism yet.
- `post`: Hedgerow-native authored content with a random ID, optional body/attachments/references, and the author's credit choice.
- `hedgerow_team_profile`: optional team presentation metadata for this
  semi-public medium: Hedgerow-facing name, short description, and maybe
  display image.
  This is neither the technical team origin nor Constitution-core authority; it is the name/profile rendered in paths and feed cards when policy permits.
- `hedgerow_person_profile`: optional participant presentation metadata for
  this semi-public medium: display name, avatar, short bio, and maybe
  per-team presentation preferences.
  This is not a substitute for the signing key or continuation-scoped standing proof; it is the human-readable identity rendered for authors and carriers.
- `path`: the earlier contributions in order, each with the words, and a person and team only where that person took credit.
  The last carrier vouches for all of it.
- `local_moderation`: team-local hide, pin, annotate, quarantine, or block decisions.
  These are not global truth.
- `receipt`: local record that a team saw a post/path, useful for dedupe and future sync.

The important design constraint is that app-visible session scope, technical team identifiers, and presentation metadata must come through the Hub API, not direct reads from Manager databases.

## Possible First Slice

Try [one post reaching the book club twice](two-arrivals.md).
Bob and Dee carry the same offer with different advice.
Jo wants to pass one of their notes on to Gardeners.
Can Jo predict exactly what will travel, and can a gardener tell whose word they are taking?

Start with cards.
The Hub can already tell a gardener who signed a Gardeners commit.
For the earlier steps, a gardener has only the word of whoever carried them, unless they also belong to one of those teams.

## Micro Test Ideas

When real code starts, the first micro tests should make the social/protocol boundary hard to blur:

- A name, team or key that someone asked to leave out appears nowhere in the outgoing copy.
- Each person's credit choice applies from the next team onward.
- A carry includes the selected path and leaves other paths and team-local annotations behind.
- A recipient team can hide or quarantine a post without mutating the origin post or the signed relay path.
- Receiver-side per-edge budgets correctly route over-budget relays into a review queue.
- The app obtains session/team information via the Hub API only.
- Tests use local fixtures or mocked Hub services, never internet services.

## Open Product Bets

The app is worth pursuing only if at least one of these bets is true:

- People want social discovery through accountable human relays, not opaque recommendation systems.
- Being a known bridge between two communities is itself a positive social identity — bridges *want* to be visible.
- The light friction of carrier stance, optional substantive notes, and team-scoped sharing improves quality more than it reduces participation.
- Meaning can be surfaced without being scored: receivers will read raw context (carrier history, fan-out pattern, stance pattern, optional note substance) more honestly than they would read a number.
- Small groups can be bridges without being consumed by the dynamics of public platforms.

If those bets are false, The Hedgerow should stay a sketch rather than becoming another social feed with better cryptography and the same old problems.
