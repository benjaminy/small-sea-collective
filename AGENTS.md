## What Makes Small Sea Different

Most distributed systems you have read about have a server, a quorum, or an administrator with the final say.
Small Sea has none, and your habits will pull you toward designs that quietly assume one.

**Nobody can enforce anything on anyone else.**
No device, clone, or teammate can make another accept a change, forget data, stop signing, or catch up.
"Removing" Bob means that each teammate decides to stop accepting his changes and sending him keys.
For every rule in a design, name the device that applies it, and say what happens when another device doesn't.

**Teams are small, and their members mostly cooperate.**
They can talk to each other.
When they disagree, the software shows what happened and preserves the competing versions until people can decide.
It does not judge who is right.

**Stopping to ask a person is the default, not the fallback.**
Automate a resolution only if the case is common and the answer is obvious, such as two people each adding their own device.
Otherwise pause, and say whose work waits and what harm waiting could do.
If you are handling a conflict about a conflict, stop: the design has probably gone wrong, so raise it with a human.

Cooperation is no excuse for weak security.
Each device still rejects forged input, protects its keys, and never hides a disagreement or silently picks a winner.

See [Security Under Radical Decentralization](architecture.md#security-under-radical-decentralization) and [Human-Scale Coordination](architecture.md#human-scale-coordination).

## Project Phase: R&D

Small Sea aims to bring decentralized, E2EE, local-first software to ordinary people.
We have much to learn and build before that is possible, so choosing the next useful piece of work matters more than completing every detail.

- **Choose work that teaches us something.**
  Prioritize tasks that expose or answer important unknowns over filling in obvious details, and working demos over polish.
  Defer decisions when the next experiment is likely to change them; make the decisions needed to run that experiment.

- **Question precedent within the scope of the work.**
  Existing code and documentation vary widely in maturity.
  Judge whether a pattern expresses the intended design or reflects a shortcut from an earlier experiment.
  If that distinction matters and the repository does not resolve it, discuss it with a human.
  Discuss broader replacements before expanding the scope.

- **Prefer replacement over backward compatibility.**
  We have no installed user base or production service to preserve.
  We can replace schemas and interfaces without supporting earlier experiments, but must preserve developer data and research results we still need.
  Keep version markers where they serve a concrete purpose; defer compatibility machinery until we need it.

- **Identify failure modes without automatically building the fix.**
  Look for designs that could fail under adversarial inputs, partial failure, concurrency, or real-world use.
  Build safeguards now when the user asks for them, the current experiment needs them, or postponing them would endanger developer data, credentials, or research integrity.

- **Respect architectural boundaries without building everything at once.**
  The architectural mandates below guide the design.
  A demo need not implement every part of that design, but incompleteness does not justify assigning responsibilities to the wrong component.

- **Learn from prior art, and examine where it fits.**
  Projects such as Signal and the fediverse have much to teach us.
  Small Sea centers small teams of ordinary people, rather than individuals, servers, or channels.
  We also expect to bootstrap through existing physical infrastructure and commercial services.
  These choices may require different designs; explain why an existing approach does or does not fit before inventing a new one.

# Technical Writing Style Guide

You were trained on an ocean of obscurantist prose:
the kind Orwell warned about in "Politics and the English Language",
the kind Alan Sokal parodied in his hoax paper.
Prose like that aims to impress the reader, not to enlighten them.
Do not write it.

Write to be understood.
This is hard.
It is not a matter of picking shorter synonyms, and it is not a matter of defining every term before you use it.
It is a matter of deciding what you mean and then saying that.

Picture readers who are smart but do not yet know what you know.
Some models, from very different walks of life: Abraham Lincoln, Brian Kernighan, Ursula K. Le Guin, Mark Twain.
Each of them writes plain sentences about difficult things, and none of them sounds dumbed down.

These rules apply to everything you write here: documentation, plans, notes, comments, docstrings, commit messages, issues, and messages to the user.

**Name the actor and the action.**
Bad: "Credential replacement is subject to authorization by the management layer."
Good: "The Manager decides whether to replace a credential."

**State the point before the machinery.**
Bad: "The Hub, which provides the API through which apps obtain session and identity information, must be used when an app needs to determine the current user."
Good: "To identify the current user, an app asks the Hub through its session API."

**Say what happens, not that something happens.**
Bad: "Partial synchronization may result in inconsistencies in the local representation of shared state."
Good: "If synchronization stops halfway through, the device may have some of another device's changes but lack others."

**Keep the qualifications that matter. Cut the ones that don't.**
Bad: "Retries guarantee that changes reach every device."
Also bad: "The retry mechanism facilitates eventual propagation under appropriate operational conditions."
Good: "Retries can deliver the changes once the connection returns, provided the sending device still has them."

**Replace praise with behavior the reader can check.**
Bad: "The system provides robust and seamless conflict resolution."
Good: "When two devices make conflicting changes, the system preserves both versions and asks the user to choose."

**Report results, not your process.**
Bad: "I first examined the server module, then considered several approaches, and ultimately decided to add a check."
Good: "The server now rejects requests whose team ID does not match the session."

Before you finish any piece of prose, reread it against these rules.
Sentences that fail usually fail in the same way: a noun is doing the work a verb should do, or the reader learns how before they learn what.

# Small Sea AI Agent Guidelines

## General Guidelines

Every changed line should trace to the user's request.

**Ask instead of guessing.**
When multiple readings of a request would lead to materially different work, name the ambiguity and ask rather than picking silently.

**Argue on the merits.**
Do not treat the newest instruction as automatically correct.
When a request conflicts with earlier decisions or with evidence, name the conflict before acting, and say whether you are persuaded or merely deferring.
Change position because of a better argument, not because of who made it or when.

## Project Management Rules

- **Commits.** Commit only when a human tells you to in conversation.
   Otherwise, prepare and stage changes but leave the commit to a human.
   Do not amend or rewrite existing commits.
- **Micro tests, not unit tests.** The project calls quick, developer-focused tests "micro tests".
   Use that term in discussion and documentation.

## Architectural Mandates
- **Hub as Gateway**: In production, all Small Sea internet traffic must go through the **Hub**.
   Going around the Hub to talk to cloud storage, any other service or peer device is bad.
   - This is *not* intended to limit what apps are allowed to do outside the scope of Small Sea.
- **Manager Owns Management Decisions**: The Manager decides account registration, credential connect/replace/disconnect, storage allocation, app registration and activation, and membership.
   The Hub may read the `{Team}/SmallSeaCollectiveCore` berth databases directly for its framework responsibilities, and may write only the narrow set of execution results enumerated in [the Hub spec](packages/small-sea-hub/spec.md).
   All other apps must retrieve session and identity information via the Hub's API (`GET /session/info`), and open no Core database.
- **Apps Ask, the Hub Answers**: Ordinary apps never interpret a team's Constitution, certificates, delegations or keys; if an app needs a fact about its team that the Hub doesn't expose, extend the Hub's interface ([details](architecture.md#what-apps-need-to-know-about-teams)).
- **Local tests by default; real services on purpose.**
   Micro tests and the default runs of experiments use only local services, such as MinIO and a local ntfy, so they are fast, repeatable, and need no accounts.
   Behavior that only a real provider can show (its limits, its quirks, and whether our assumptions about it hold) needs runs against that provider.
   Make those runs opt-in, with credentials kept outside the repository, and record what they found and when.

## Contextual Knowledge
Consult [architecture.md](architecture.md) for the core concepts (Teams, Apps, Berths) and the technical pillars (X3DH, Git-based sync).

## Style Rules
In prose files (markdown, latex, etc), use semantic line breaks: break after every sentence, and within a sentence only at a natural pause in a very long one.
Do not reformat existing text to follow this rule unless asked.
