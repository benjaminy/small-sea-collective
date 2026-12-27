# What should we take back to the garden club?

Bob helps two groups maintain the same report generator.
On Friday he wants to bring a printing fix back from School Gardens.
He wants to leave the school's pupil list, its changes to the report layout and its review conversation behind.

Try giving Bob a private view of the two projects side by side.
**What has changed since I last carried something across, and which of those changes would help the other group?**
The second trip is where the forge might earn its keep over emailing a patch.

This is a paper walkthrough that extends the [garden club review](forge-review.md).
Each team has its own forge berth, reviews and releases.
Only Bob needs access to both for this example.
Like a [Hedgerow carrier](../../packages/the-hedgerow/two-arrivals.md), Bob chooses what to bring and explains why.
The resemblance ends at consent.
Committing code to a private team gives Bob no reason to assume he may share it elsewhere.

## Monday · Give the school a starting point

The club has agreed to share the source of release 1.1 with School Gardens.
An old commit includes a volunteer directory that the club has since removed.
Bob opens the release and chooses **Offer a copy to another team**.

> **Garden Club → School Gardens**\
> Start a new project from the files in Garden report 1.1.\
> Include the source, tests, licence and credits.\
> Leave behind earlier revisions, issues, reviews and installers.\
> **Inspect all files** · **Offer to School Gardens**

A normal clone would let the school inspect the old directory.
For this trial Bob reviews a fresh snapshot, including the contents of the tests.
If the club wanted to share the entire history, a fork would be simpler and would preserve ancestry.
The two choices make different promises about what leaves the club.

Sam accepts the snapshot as the first revision of the school's project.
Sam can maintain it even if Bob leaves tomorrow.
Bob's forge remembers the club revision and the school revision together on his device.
It can compare the files to check that they started alike even though the commits have different parents.

## Friday · Bring one fix back

Sam changed the headings, fixed a blank last page and added a pupil list for testing.
Alice has meanwhile changed how the club sorts beds.
Sam agrees that Bob can share the printing fix and credit Sam by name.
Bob opens **Compare my copies**.

> **Garden report · Changes since Monday**\
> Garden Club only — Sort beds by name.\
> School Gardens only — Class headings, blank page fix, pupil list.\
> Both changed the report generator.\
> **Try a change in Garden Club**

These summaries come from the histories Bob can read in the two sessions.
Nobody in the club gets a feed of the school's commits.
Bob selects Sam's printing fix and tries it against Alice's exact revision in a scratch checkout.
The fix happens to include a regression test that names pupils.
Even a clean cherry-pick would bring those names along.

Bob rewrites the test with invented names.
He reviews the complete outgoing change, including new files, message and credits.
He can inspect removed lines too.
A patch can disclose information in the lines around an edit.

> **Offer to Garden Club · Based on Alice's sort change**\
> Fix the blank last page when the final row fills the sheet.\
> Printing fix by Sam. I rewrote the test with sample data.\
> Two files changed — report.py and test_report.py.\
> **Read outgoing diff** · **Review message and credits** · **Send for review**

The forge creates a new commit whose only parent is Alice's revision.
It publishes the proposal through Bob's Garden Club Hub session using only club history and the reviewed changes.
It must build the [Git payload](forge-embedding.md) from those objects alone.
Hiding the school branch in the interface would do little good if the uploaded pack still contained it.

Alice sees Bob's signed proposal and his credit to Sam.
She can check the exact change against her sort revision.
She has Bob's word about Sam's contribution.
She learns nothing from the forge about Sam's membership or the school's review.
Alice can ask for a revision, use it herself or leave it for later.
Her answer stays in the club unless someone deliberately carries it back.

## Next Friday · Did we already take that one?

Alice rewrote Bob's test again before merging.
Sam has fixed a second printing bug.
Bob opens the comparison again.

> **School Gardens → Garden Club**\
> Blank last page — You offered a version of this fix. Alice merged a revision with a different test. **Compare**\
> Cropped footer — New since your last look. **Try in Garden Club**\
> Class headings — You left this here. **Reconsider**

Bob needs two kinds of memory.
The last school revision he inspected lets him find new work.
For each change he acted on, he also needs his choice and a link to any resulting proposal.
Advancing the first bookmark must leave the old choices available.
Record the merge here only if the club review explicitly connects Alice's revision to Bob's proposal.
If Alice copied the idea independently, show Bob the two versions and let him decide whether the problem is solved.

Keep those links private to Bob for the trial.
Another teammate in both groups could offer the fix again.
Let Alice point the second proposal at the first.
Sharing Bob's whole comparison history to prevent duplicates would tell both groups about changes he chose to keep apart.

## Try it with two people

Give Bob both histories and Alice only the club's.
Ask Bob to bring back the printing fix, then have Alice describe what she received and whose assurances she relies on.
Give Bob the second week's work and ask which fixes still need attention.
Try the same task with a patch and an ordinary review.

If Bob mostly needs to move code once, keep the ordinary review.
If he keeps reconstructing which fixes crossed, which ones changed on arrival and which he meant to revisit, prototype the private comparison view.

Before trying real private repos, run the exchange with invented data and a distinctive marker in the old directory, pupil list and private discussion.
Inspect everything the destination can recover, including Git objects outside the checkout.
A clean working tree alone cannot answer what crossed.
