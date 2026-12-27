# What the forge taught us about sync

*2026-12-23 · Closing the exploration for issue 322*

Alice can close her laptop while Bob reviews her change.
Bob can even recover an earlier revision after Alice has replaced it.
What makes that work is fairly specific.
Someone still has to serve the right bytes, Bob has to be able to open and verify them, and the review has to say which revision Alice meant.

That gives us a useful way to think about Files.
When Alice asks whether she can leave for the garden, she cares about a particular edit on a particular phone.
A report about the laptop’s last upload answers only part of her question.

## Where people need a choice

In the [review walkthrough](../Archive/sync-ux-patterns/forge-review.md), Bob wanted new comments to arrive while the code under review stayed put.
In the [week of disagreement](../Archive/sync-ux-patterns/forge-positions.md), Alice merged two branches and the disagreement survived the merge.
Bob’s face marked the revision he said he was using.
A receipt from his laptop would have meant something different.

These are paper designs.
We have yet to see whether people understand the faces.
The lesson worth trying in Files is to let receiving an update and replacing a working copy happen at different times.
Automatic delivery can still leave a person in charge of applying a change.

The [availability walkthrough](../Archive/sync-ux-patterns/forge-availability.md) separated three decisions the team can make independently.

| Decision | Garden club example |
| --- | --- |
| What do we agree on? | Release 1.1 names this revision and installer. |
| What do I want here? | Dave follows the release discussion on his phone and downloads the installer on his laptop. |
| Who will keep it available? | Bob keeps a copy in his storage before Alice leaves. |

[The architecture guide](../architecture.md#what-teammates-aim-to-agree-on) now makes this distinction.
Knowing which release the team chose says little about who can recover it next year.

## What we demonstrated

The first experiment used local Git repositories.
The encrypted runs used separate homes and Hubs with local MinIO.
These were scripted situations, with outages and the order of events controlled by the harness.

| Question | Result | Limit |
| --- | --- | --- |
| Can Bob review the original change after a rebase? | [He recovered the exact revision](../Archive/sync-ux-patterns/forge-embedding-results.md) from the history Alice published. | Her storage was still up. A branch name alone would have been ambiguous. |
| What if Alice’s storage disappears too? | [Carol recovered the source and installer](../Archive/sync-ux-patterns/forge-hub-restore-results.md) from Bob, even after removing Alice. | Carol’s existing device already held the keys. Starting with an empty forge differs from starting with a new device. |
| Can Alice and Bob continue after Carol disappears? | [They exchanged signed work](../Archive/sync-ux-patterns/forge-independent-peers-results.md) and fetched each other’s Core after learning of both admissions through Carol. | They still needed each other’s storage routes. We did not demonstrate succession across all apps. |
| Can Alice publish before the first key delivery? | [Bob read her first note](../Archive/sync-ux-patterns/forge-early-keys-results.md) once the key and route arrived. | The Hub already knew Bob’s device when Alice uploaded. |
| Can a late arrival catch up? | [One copy served two readers](../Archive/sync-ux-patterns/forge-reusable-copies-results.md) after admission. A newer bad copy hid a usable older one until Carol shared again. | A stored copy can predate the next reader’s key. Looking in the right place does not grant access. |

Several experiments deliberately turned off automatic full Core uploads to reproduce the original problem.
Read their results as comparisons with the earlier behavior.

## The simplification worth keeping

Carol’s ordinary Core already relayed Alice’s signed records.
What Bob still lacked was a way to read Alice’s **next** publication without Carol.
We tried offers addressed to Bob, shared copies and finally [one full upload from Alice at the usual location](../Archive/sync-ux-patterns/forge-fresh-chain-results.md).

That last change let Bob use an ordinary fetch.
Alice kept the original signed Git history and sent it in a bundle that needed no previous bundle.
Her following publication was incremental again.
For this small Core, Alice uploaded about 24 KB extra and Dave downloaded about 21 KB extra.
Even an unchanged fetch downloaded the latest bundle again.
Those measurements give us no basis for prescribing full uploads for large folders.

The framework now does several things that the early experiments had to arrange by hand.

- An invitee supplies a prekey with the acceptance.
  The Hub records where each known recipient’s sender key needs to start before an encrypted team upload, and retries failed distribution uploads.
- Cod Sync can publish full history in place while retaining the conditional write that protects a competing publication.
  To refresh an unchanged head, the caller identifies the exact stored link it intends to replace.
- The Manager and Files use the same readers marker to notice a change in recipient devices or the sender key.
  The Manager sends full history on its next Core publication.
  Files checks on push and can refresh unchanged folders this device published.
  It skips other folders with local changes and leaves a sibling device’s replacement link alone.

The marker tells the sender when to reconsider old uploads.
It cannot say whether Bob collected a key, accepted a signature or used the result.

## Where we stop

Keep the walkthroughs and results as research material.
Leave the forge UI, Gitea or GitLab integration, automatic keeper search, independent encryption chains and the large-repository comparison open.
We have no evidence yet that the cost of searching old copies is justified, or that someone will always be around to click **Share again**.

Revisit availability when a real app needs to survive the loss of its last active publisher.
Revisit full uploads when a real workload makes their cost visible.
For now, [return to Files](sync-retrospective.md).
Find out what Alice thinks “Uploaded” promises before giving her another status to interpret.
