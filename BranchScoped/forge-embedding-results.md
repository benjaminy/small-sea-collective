# Results: the code is cargo

**Bob recovered the exact revision he was asked to review, after Alice had replaced it and gone offline.**
Cod Sync needed no changes.
But to get a 442-byte change, a reader who already had the base project downloaded 527,543 bytes of source, because Alice had since published a large file in B.

These are the results of the [first experiment](forge-embedding.md#first-experiment), run on 2026-12-21 with Git 2.55.0 on macOS.
All 23 checks passed, in about 11 seconds.
To repeat it, run this from the repository root:

    .venv/bin/python BranchScoped/forge_embedding_experiment.py

The [script](forge_embedding_experiment.py) creates everything it needs in a temporary directory.
Signatures and Cod Sync's IDs differ between runs, so some byte counts may move slightly.

## The project we shared

- **H** is the base: two small text files and 1 MiB of seeded random bytes, in two unsigned commits.
- **A** changes one line of a text file.
- **B** changes the same line and adds 512 KiB of random bytes.
  It starts from H and knows nothing of A.
- **A private draft** sits on a third branch and is never published.

Alice publishes H, then A with a comment, then B.
Each revision travels as one Git bundle in her source chain, and her records chain says what each bundle is for.

## What worked

- **Reading the discussion needs no source.**
  From the records chain alone, Bob read the comment, saw that B was current and found A.
- **A replaced revision survives.**
  Bob recovered H, A and B with the same commit IDs and contents as Alice's.
  His own branch, checkout and an uncommitted file did not change.
- **Unsigned project commits can travel inside signed history.**
  Cod Sync's verifier accepted Alice's outer commits and refused A when we handed it the project history directly.
  Alice's signature shows that she shared these commits, not that she wrote them.
- **A reader expecting someone else's key refused both chains.**
- **The draft stayed out of the shared bundles.**
  The same inspection found the draft in an unpublished bundle of a revision built on it.
  So the warning in the sketch is real: sharing a revision shares every private commit beneath it, back to the base.

## What an interruption exposes

We stopped Alice after she published B's source and before she published the record.
A reader who already followed her source chain could open B.
The bundle gave them its files, commit message, author name and parent.
It did not say that B replaces A or that Alice wanted it reviewed.
The review request still named only A.

When Alice resumed, she published just the record.
B became current and A stayed available.

This stop falls between two complete publications.
We did not interrupt one partway through.

## What it costs

All sizes are bytes in local files, with no encryption or network overhead.

| Provider keeps after | Records | Source | Total | Growth |
| --- | --- | --- | --- | --- |
| H | 958 | 1,050,721 | 1,051,679 | 1,051,679 |
| A and a comment | 3,188 | 1,052,158 | 1,055,346 | 3,667 |
| B | 4,348 | 1,578,336 | 1,582,684 | 527,338 |

| Reader downloads | Records | Source |
| --- | --- | --- |
| Newcomer, to get A | 4,130 | 1,578,118 |
| Reader who had H, to get A | 3,318 | 527,543 |
| Same reader, nothing new | 1,160 | 526,178 |

| Size | Bytes |
| --- | --- |
| Project at H, as one Git pack | 1,049,414 |
| Inner bundle H | 1,049,525 |
| Inner bundle A | 442 |
| Inner bundle B | 525,006 |

| Bob's disk after importing H, A and B | Bytes |
| --- | --- |
| Outer records, Git data | 35,297 |
| Outer source, Git data | 1,608,282 |
| Inner project, Git data | 1,607,153 |
| Inner project, checked-out files | 30 |

- **The provider stores the code about once.**
  Publishing A did not upload the base again.
- **Each reader stores it twice**, once in the outer source history and once in the project, as the sketch predicted.
- **Asking for one revision brings all the source the reader lacks.**
  Bob pays for everything Alice has published since he last fetched, whether or not he wants it.
- **Checking the source chain is never free.**
  Cod Sync downloads the newest bundle on every fetch, even when the reader already has it.
  Here that cost 526,178 bytes to learn nothing.

## Recommendation

Keep two chains for the next walkthrough.
Fetch the records chain routinely, and fetch the source chain only when a person asks for a revision they lack.
That avoids paying for the newest bundle on every check.

Try individual bundles when the source a reader does not want would keep them waiting.
At 10 megabits per second, 12 MB of unwanted source adds about ten seconds.
Teams that share photos or other large files could reach that quickly, while teams that share only text may never do so.
We chose B's size, so this run shows the rule and not how often a real team would meet it.

## Not tested

- The Hub, encryption, a real provider or a slow connection.
- Alice's second device, or two people proposing changes at once.
- Many revisions, a real project's history, or deleting old bundles.
- Whether production access controls would keep source from people outside the team.
