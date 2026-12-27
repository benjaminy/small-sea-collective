# The code is cargo

Alice should be able to rebase a change that Bob is reviewing.
Cod Sync would refuse to publish the result if the forge used Alice's code history as the synced history.
So let Cod Sync carry a record of the forge, and put the code repository inside that record.

This is a design sketch for the forge in the [review](forge-review.md) and [positions](forge-positions.md) walkthroughs.
It comes from reading the Cod Sync and Files code on 2026-12-21.
We ran the [first experiment](#first-experiment) the same day, and the [results](forge-embedding-results.md) cover only what it tested.

## Where the direct approach breaks

[Cod Sync](../../packages/cod-sync/cod_sync/protocol.py) carries one branch, `main`, and moves it only forward.
If Alice's new `main` does not descend from the one she already published, `publish` parks the stored head and raises `PublicationIntegrationRequiredError`.

The walkthroughs never hit this, because everyone's history happens to move forward.
Ordinary forge work often does not:

- Alice rebases a change under review.
- Alice has two unrelated changes open at once.
- Alice abandons a proposal and starts again from H.

The question at the end of the [review walkthrough](forge-review.md#what-files-missed) has the same problem.
It has Alice replace A with a B that does not descend from A, and Cod Sync would refuse to publish B.

## Two histories

Call the history that Cod Sync carries the **outer** history, and the project's own code history the **inner** one.

- An outer commit says “Alice shared this.”
  It records where Alice's branches point, her proposals, comments and shared position, or it adds code objects.
  The outer history only grows.
- The inner history is an ordinary Git repository.
  Alice can rebase, abandon or delete a branch there.
  The outer history records each change as a new entry in the branch list.

The outer history also answers a question the code alone cannot answer.
When Bob taps Alice's face in the [positions walkthrough](forge-positions.md), he can see her choices over time.

```text
Thursday    Shared D as the version she uses
Thursday    Commented on Carol's proposal D
Wednesday   Shared M as the version she uses
Monday      Shared N as the version she uses
```

Alice can later return to N by adding a new statement.
Rebasing a proposal leaves her earlier choices intact.
Only a statement about which version she uses moves her face.
A comment, a proposal and a code upload each say something different.

Each person publishes their own outer history, as Small Sea already expects.
Every device runs Git on its own copy.
A forge server also gives a team one always-on place that decides where `main` points.
This design has no such place, and the walkthroughs suggest that a small team may not need one.

## How to carry the code

| | Code as files | Code as ancestry |
| --- | --- | --- |
| **How** | An outer commit adds a Git bundle as an ordinary file. | An outer commit names the branch tips as extra parents, so Git carries their objects along. |
| **After a rebase** | The old commits stay in their old bundle. | The old commits stay reachable from an older outer commit. |
| **Signatures** | Cod Sync checks the outer commits. The forge decides which inner commits to accept. | Cod Sync's verifier checks every reachable commit and rejects any that no teammate's key signed. |
| **Cost** | Each device stores the code twice: in the bundles and in the working repository. The forge has to manage the bundles. | No second copy. The two histories are tangled together. |

**Start with code as files.**
Most existing projects contain commits that no Small Sea key signed.
Importing one as ancestry would mean loosening the [verifier](../../packages/cod-sync/cod_sync/verify.py).
Keeping the layers apart also keeps two claims apart: Alice shared this commit, and Alice wrote it.
The forge must show the difference, because a valid outer signature says nothing about who wrote the code inside.

We would reconsider if the second copy turns out to be too large, or if forges only ever hold new, signed projects.

## Several chains, fetched on demand

Fetching a Cod Sync chain brings everything the reader lacks, up to its head.
If comments and code share a chain, Bob cannot read a comment without downloading the code published before it.
The walkthroughs need the opposite: discussion arrives by itself, and Bob chooses when to fetch source.

Files already uses several chains in one berth: one for its registry and one for each folder.
A forge could divide its chains in several ways:

| Chains per person | What Bob can fetch separately | What it costs |
| --- | --- | --- |
| One for records, one for all source | Discussion without code | Fetching one proposal brings all of that person's new source. |
| One for records, one for the base project, one per proposal | A single proposal | Many small chains to find and eventually clean up. |
| One for records, one per time period of source | Recent code without older code | A proposal may need objects from several periods. |

**Start with the first row.**
It is the smallest division that supports the walkthroughs.
If fetching one proposal brings too much unrelated source, compare the second row with another option.
Keep the records chain and let it name individual immutable Git bundles stored through the Hub.
Bob could request just the bundle for A and any prerequisites he lacks.
The forge would have to tell him how to find and check those objects and decide how long to keep them.
We have yet to establish what the Hub can provide for that design.
Measure the two-chain version first.

In the designs in the table the records chain is the index.
It names the other chains, as the Files registry names folders, and says which commit each branch or proposal means.

Separate chains bring one new problem: **nothing updates two chains at once.**
Alice should publish the source first and the record that names it second.
An interruption can then leave code without a proposal.
Files already publishes a folder before its registry.
Bob may still see a record whose source he cannot fetch or open, so “Source for A hasn’t been downloaded” remains a normal state.

**Alice shares the code as soon as she makes it available in the team's source chain.**
Bob may already know where to fetch that chain from an earlier record.
Even if the new record never appears, he can read the bundle.
Ask Alice to choose the audience and confirm what she wants to share before the first source upload.

Build the bundle from the selected revision and its required history.
A private branch tip can stay out of the bundle while an earlier private commit reachable from the selected revision still goes in.
If Alice wants to share only the final change, she needs to prepare a revision on a shareable base and review what it includes.
Deleting the record later cannot take the bytes back.

## What this does not settle

- **Alice's two devices.**
  Both write to Alice's chains, so their outer histories can diverge.
  Cod Sync reports that but does not merge it.
  Separate files for each record would avoid most conflicts.
  Two devices moving the same branch is a real disagreement for Alice to resolve.
- **Deleting things.**
  An abandoned proposal stays in the outer history.
  A deleted bundle does too, so removing a large file or a leaked password from the inner history does not remove it from storage.
- **Gitea or GitLab.**
  We could not simply sync one of their databases, because each expects a single server to write it.
  Running one on each laptop as a viewer for the inner repository may still work.

## First experiment

**Can Bob recover the exact revision he was asked to review after Alice replaces it and goes offline?**
Also check what Bob downloads to read a comment, what he can see during an interrupted publication and what it costs to fetch one old revision.

The [results](forge-embedding-results.md) describe what happened when we ran the following experiment locally.
Use plain Git and two [LocalFolderStore](../../packages/cod-sync/cod_sync/store.py) directories.
Leave Cod Sync unchanged.
Defer the forge screens, Hub, encryption, real providers and Alice's second device.
The run tests Git history and storage behavior.
It cannot establish that production access controls keep drafts private.

### Set up two histories

Start with the [Cod Sync round trip](../../packages/cod-sync/tests/test_roundtrip.py) and [signing helpers](../../packages/cod-sync/tests/cod_sync_test_helpers.py).
Use fresh temporary directories, isolated Git configuration and a throwaway SSH signing key.
Use the [async `SshCommitVerifier`](../../packages/cod-sync/cod_sync/async_verify.py) with Alice's public key on both outer chains.
Check once that a reader with an unrelated key refuses an outer history before the forge uses it.

1. Create a small, repeatable unsigned Git project ending at H.
   Include a stable file large enough to notice if every upload repeats the base.
   Fill it with seeded random bytes, because compression could hide repeated copies of ordinary text.
   Record its size and how to recreate it.
2. Prepare two alternative edits A and B for Alice with H as their only parent.
   Make each change easy to recognize in the recovered files.
   Keep A small and give B a large new file of random bytes, so that fetching B unnecessarily has a visible cost.
   Keep an unrelated local draft with a unique harmless marker on a third branch.
3. Give Alice separate signed outer repositories for records and source.
   Each publishes its own `main` to its own store.
   As each revision is published, add one bundle file to the source repository.
   Bundle H with its history, then bundle A and B separately with H as their prerequisite.
   Neither revision needs the other to build its checkout.
4. In the records repository, give one review request a stable name.
   Append entries for A and B only as each revision is announced.
   Include the full inner commit ID, the source chain, the bundle path and the prerequisites needed to recover each revision.
   Keep the original request addressable after B becomes current.

### Run the replacement and recovery

1. Publish H's source and then its record.
   Have a returning reader fetch both chains, pin their verified heads and import H.
   Keep this reader at H until B is published.
2. Publish A's source and its review request.
   Add a comment to the records chain alone.
   Replace A with B on Alice's working branch, publish B's source and append the replacement record.
   Confirm the inner branch moved sideways while both outer heads advanced through descendants.
3. Put Alice's repositories out of reach.
   Give Bob empty outer repositories, the records store location and Alice's verification key.
   Give him an independent inner repository with a local branch and a recognizable checkout.
   He starts without H, A or B.
   Take expected IDs and contents from the fixture only when checking results.
4. Fetch records alone.
   Bob must be able to read the comment, see B as current and find A through the original request.
   Check that he made zero reads from the source store and has no inner commits from Alice.
5. Ask for A.
   Fetch the source chain with verification enabled and record which bundles arrived, including B if it arrived too.
   Import H and A from the verified files and compare the recovered commit ID and contents with the original.
   Recover B separately and repeat the comparison.
   Keep imported revisions under separate local refs.
   Check that Bob's branch tip and checkout stayed unchanged throughout.
6. Inspect the shared bundles for the draft commit and its unique blob.
   Neither should be present, even in a bundle Bob did not need for A.
   Unpack each bundle before looking, because Git compresses the contents and a search of the raw bytes could miss the draft.
   Then bundle a revision that was built on the draft, without publishing it, and confirm that the same inspection finds the leak.
   Confirm that Bob accepted signed outer history containing unsigned project commits.
   The report should attribute publication to Alice without claiming she authored those commits.

### Interrupt publication

Repeat from the point where A and its record are available.
Use a reader who already knows the source chain.
Stop Alice after the source store accepts B but before she publishes the replacement record.

- Fetch records alone.
  The request should still name A.
- Fetch the known source chain directly.
  Check whether the reader can recover B already.
  Record what the reader learned from the bundle and what still requires Alice's statement about the review.
- Resume by publishing only the missing record.
  Check that B becomes current, A remains recoverable and the source head stays put.

### Measure storage and transfer separately

Report byte counts for the same fixture and Git settings.
Use the original project's Git object size at H as a baseline.
Keep the interruption run separate from the normal measurements.

| Question | What to count |
| --- | --- |
| How much does the provider retain? | Sum stored file lengths separately for each store after H, A and B. Include links and bundles. Report totals and growth. |
| What does a newcomer pay? | For Bob after B, count bytes read for records alone, then additional bytes read to get A. Report the inner B bundle size separately as a measure of unrelated content before outer compression. |
| What does a returning reader pay? | Repeat Bob's requests with the reader who pinned both chains at H. Exclude the initial H setup. Repeat once more with no new publication. |
| How much disk does a reader use? | After import, report the two outer repositories and the inner repository separately. Distinguish Git data from checked-out files and exclude temporary downloads. |

Count bytes returned by `get_latest_link` and `get_link` and the size of each file delivered by `download_bundle`.
Count repeated reads each time.
These are payload bytes from local stores, with no network or encryption overhead.
[Cod Sync's fetch](../../packages/cod-sync/cod_sync/protocol.py) downloads the latest bundle even when its head is already present.
A count of new commits would miss that cost.

### Hand back

Leave the command, fixture description, dated results and measurement table beside the experiment.
Make the command fail if either recovered revision differs, Bob’s branch or checkout changes, the forge uses unverified outer history, the draft leaks or a records fetch reads source.
If a check fails, identify the first failing operation and preserve the evidence in the note.

State what fetching A costs as a rule that covers more than this fixture.
We expect Bob to download all of Alice's source that he lacks, whether she published it before A or after it.
We chose the size of B, so its cost here cannot by itself decide between two chains and individual bundles.
Say how much unrelated source would make individual bundles worth trying.
A small fixture can reveal repeated transfers and storage growth.
It cannot tell us what a real team would consider affordable.
