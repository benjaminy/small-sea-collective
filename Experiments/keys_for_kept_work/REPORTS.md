# What should Bob believe when people say what's newest?

**Bob's computer should keep every report and treat each as a reason to look, not as a fact.**
If each report also carries the signed upload that it's about, a teammate can't make Alice's true work look doubtful by inventing something newer.

When Alice's laptop accepts Bob, it tells him the newest commit it knows of in each folder.
Carol's computer does the same.
[The attacks](ATTACKS.md) showed that keeping only the first report lets a liar win by being early.
This experiment compares four rules, and ran on December 28, 2026.

## The rules

- **First:** keep the first report about each folder and drop the rest.
- **Newer wins:** keep them all, and if one commit builds on another, believe the newer one.
  This was our first suggestion.
- **Look:** keep them all.
  A report is answered when Alice's own folder holds the reported commit.
  Until then Bob can read, but his computer has a question for him.
- **Look, with proof:** the same, but a report carries Alice's signed upload instead of only a commit's name.
  A report without a valid upload by one of Alice's computers is ignored.

## Results

"Asks" means that Bob gets the true work, with a question about it.
"Refuses" means that his computer treats Alice's true work as an old copy.
"Caught" means that the provider showed him old work and he was told something was wrong.

| What happens | First | Newer wins | Look | Look, with proof |
|---|---|---|---|---|
| The laptop lies, the provider helps, and nobody else reports | **fooled** | **fooled** | **fooled** | **fooled** |
| The same, then Carol tells the truth | **fooled** | caught | caught | caught |
| Carol tells the truth, then the laptop lies | caught | caught | caught | caught |
| The provider delivers Carol's older report again, after her newer one | **fooled** | caught | caught | caught |
| Carol was only behind | fine | fine | fine | fine |
| Carol says that her own commit, built on Alice's, is newest in Alice's folder | **refuses** | **refuses** | asks | fine |
| Carol makes up a commit | **refuses** | asks | asks | fine |
| Carol was honestly fooled by a losing upload | **refuses** | asks | asks | asks |

I wrote a prediction for each of these 32 results before the first run, and all of them held.

## What this tells us

- **Carol's trick is real.**
  It beats "newer wins", as we had worked out on paper.
- **An honest teammate who is behind causes no questions.**
  Her older commit is already in Alice's folder, so the report answers itself.
- **The last row is a useful question, not a false alarm.**
  The provider had shown Carol and Bob different things.
  Comparing what they saw is how Bob finds out, although it can't tell him who is right.
- **Nothing helps if everyone Bob hears from is lying or was shown the same old copy.**
- **Keeping every report also handles an old message that is delivered twice.**
- **The proof costs about seven times as much as a commit's name.**
  In our wasteful format, three folders took 3,930 bytes instead of 526.
  That grows with the number of folders, not with their history.

## What went wrong

My first version asked Bob about folders that his computer hadn't looked at yet, and stopped him publishing.
Now a report raises a question only after his computer has looked at the folder.

## When Bob is asked

Reading never waits.
Only publishing to the disputed folder does, and other folders carry on.
The question goes away if Alice's folder later holds the reported commit, or when Bob says that he has dealt with it.

## What this doesn't show

- What the question should say, or whether people would understand it.
- What Bob should do if he can't settle it by asking Alice and Carol.
- Whether Carol could annoy Bob with many signed uploads that lost their races.
- How apps would supply these reports.
- Reports between people who are already teammates.
  The same comparison might help with [issue 265](https://github.com/benjaminy/small-sea-collective/issues/265), but we tried it only for a newcomer.

## Run it

It takes about 10 seconds.

```sh
.venv/bin/python -m pytest -q -s Experiments/keys_for_kept_work/test_reports.py
```
