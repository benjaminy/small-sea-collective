# Results: restoring a release after Alice leaves

**Carol restored release 1.1 on an empty device, using only her own storage and Bob's.**
Alice's storage had been deleted and Bob was offline.
Carol recovered the exact source revision, its whole history and the exact installer, and could check that Alice had published the release.
Cod Sync needed no changes.

This is a local version of the question at the end of the [availability walkthrough](forge-availability.md#what-to-test-next), run on 2026-12-22 with Git 2.55.0 on macOS.
It used plain folders, with no Hub and no encryption.
**It shows that the records and copies fit together, and leaves open whether Carol could decrypt them.**

All 19 checks passed in about 26 seconds on 2026-12-22, including the follow-up runs with two keepers and a stale offer.
To repeat it, run this from the repository root:

    .venv/bin/python BranchScoped/forge_restore_experiment.py

## What each person kept

- **Alice** published a 1 MiB base project, an unrelated 512 KiB simulator, a one-line change that became release 1.1, and a 2 MiB installer.
- **Bob** fetched the release and put his own copy of the source and installer in his storage.
- **Carol** kept only the records.

We then deleted Alice's storage, moved Bob's device out of reach and gave Carol a new device holding only the three public keys and the locations of the team's storage.

## The records that made it work

The [first experiment](forge-embedding-results.md) named a bundle in Alice's storage whenever it named a revision.
That record means nothing once her storage is gone, so this run separates two statements.

- **What the release is.**
  Alice's record gives the version, the full commit ID and a checksum for each file.
  It says nothing about where to get them.
- **Who has a copy.**
  Each keeper publishes their own record of what they hold and where it is in their storage.
  Alice makes the same statement about her own copy, so the original gets no special treatment.

Bob repacked the source as one bundle.
Its bytes differ from the bundles Alice uploaded, but Git confirms that the commit and its history are the same.

**This run also makes a choice the walkthrough implied: everyone stores everyone's records.**
Bob and Carol each took in Alice's signed records history and republished it.
That is why her announcement outlived her storage.
Each person writes only under their own name.
A reader accepts a record only if it was written once, in a commit signed by the person it is filed under.

## When something is wrong

| What we did | What Carol's device did |
| --- | --- |
| Bob kept only the source | Restored the source and named the missing installer |
| Dave supplied only the installer after Carol recovered Bob's source | Verified the installer and credited Dave only for the installer |
| Bob advertised both items and then removed the installer from his current tree | Restored the source and identified the missing installer despite Bob's earlier offer |
| Bob's storage held a different installer | Refused it, because it did not match Alice's checksum |
| Bob rewrote Alice's record in his copy | Refused that record; Carol's own copy still read correctly |
| Bob announced a 1.2 in Alice's name | Refused it, because Alice had not signed it |

In the stale offer run the installer still exists in an earlier Git commit.
Carol checks the advertised path at the verified head.
The run does not try to recover an earlier copy or simulate losing a bundle from the provider.

**Carol still needs Alice's public key after Alice leaves.**
Bob's source could be checked with only Bob's and Carol's keys.
The records could not, because they contain commits Alice signed.
The Hub's `/session/verify` already accepts commits a removed teammate signed earlier, but we did not run it here.
It cannot tell whether such a commit was made before or after the removal, so a departed Alice could sign something new that still looks valid.

## What it costs

All sizes are bytes in local files, with no encryption or network overhead.

| What | Bytes |
| --- | --- |
| Alice's storage, before she left | 3,678,151 |
| Bob downloads to keep 1.1 | 3,677,715 |
| Bob's storage | 3,150,838 |
| Carol's storage (records only) | 1,693 |
| Carol downloads: records | 3,656 |
| Carol downloads: Bob's source | 3,148,437 |
| Installer | 2,097,152 |
| Release source as one whole bundle | 1,049,462 |
| Release source as a change to the base | 452 |

- **Keeping the records costs almost nothing.**
- **Bob downloads more than he keeps.**
  He had to fetch Alice's simulator too, though his copy leaves it out.
  Carol's download from Bob contains only the release.
- **A copy that stands alone repeats the whole project.**
  If Bob kept 1.0 and 1.1 this way, he would store the 1 MiB base twice to save a 452-byte change.
  Storing 1.1 as a change to 1.0 avoids that, but then he cannot drop 1.0.

## What to try next

Run the same story through the Hub with local MinIO, starting with a device that already holds the team's keys.
Then try November's scene, where the replacement computer is new and both laptops are closed.
We expect that to be the hard one: the new computer needs keys for things Bob uploaded before it existed.

## Not tested

- The Hub, encryption, real providers or a Manager handling Alice's departure.
- How a new device learns the team's keys and storage locations. Here we handed them over.
- Two people adding records at the same time. Here each person took in a history that was simply ahead of their own.
- An interrupted copy or a provider losing part of a signed history.
- Whether Bob's statement is true before someone fetches it. It is only his word until then.
