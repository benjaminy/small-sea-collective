# A full publication from Alice: results for Core

*Run on 2026-12-23 with local MinIO, on branch `sync-ux-patterns`.*

This answers the Core part of [Can Alice make her next update readable by everyone?](forge-fresh-chain.md)
The forge comparison has not been run.

**Yes. Alice sent her full Core history once, and Bob read it with an ordinary fetch.**
Carol's computer was away and her storage server had stopped.
Bob needed no copy, no keeper and no commit ID from anyone.
He and Dave then read Alice's next, ordinary update directly.

**It cost Alice about 24 KB more upload, once.**
Dave, who already had most of the history, downloaded about 21 KB more than he otherwise would have.

**It need not go with something new.**
If C3 has already gone up the ordinary way, Cod Sync can upload it again in full, and Bob gets in without waiting for C4.
In the first version of this experiment Cod Sync couldn't do that; we added support for repeating a publication when Files needed it.

## What I recommend

**For Core, send full history the first time Alice publishes after someone joins.**
Her Manager decides this without asking her, because the cost is small and there is nothing for her to weigh.

**Update, later the same day: the Manager now does this.**
[The automatic choice](#the-automatic-choice) says how it decides.

**Don't send full history every time.**
It works, but every later upload and download carries the whole history again, and the history keeps growing.

**Keep a teammate's copy as the way out when Alice never comes back.**
Relayed records are enough if Bob only needs what she signed.
He needs a copy only to read her own Core.
We have no measure of how often that happens, so I would defer building copy search into the Manager.

What would change this advice: teams that admit people often, or a Core that grows much larger than these.
Either makes a full upload after each admission cost more.

## What happened

To repeat all nine cases, in under two minutes, run this from the repository root:

    .venv/bin/python BranchScoped/forge_fresh_chain_experiment.py

To repeat one, append its name: `ordinary`, `fresh`, `ordinary-skip`, `fresh-skip`, `always`, `late`, `auto`, `auto-early` or `auto-replaced`.
The last three are described under [The automatic choice](#the-automatic-choice).

Alice published C1, which Carol and Dave fetched, then C2, which nobody fetched.
Bob joined, and Alice published C3 and later C4.
Each added one signed record.
Bytes are encrypted objects as stored, and leave out the small signal file.
They vary by up to about 100 bytes from run to run.

| Case | Alice uploads C3 | Bob gets C3 | Dave gets C3 | Alice uploads C4 | Bob gets C4 | Dave gets C4 |
| --- | --- | --- | --- | --- | --- | --- |
| `ordinary` | 9.0 KB | Stuck at C2 | 11.3 KB | 4.1 KB | Stuck at C2 | 3.2 KB |
| `fresh` | **33.1 KB** | 32.3 KB | 32.3 KB | 4.1 KB | 3.2 KB | 3.2 KB |
| `ordinary-skip` | 9.1 KB | Stuck at C2 | Away | 4.1 KB | Stuck at C2 | 14.6 KB |
| `fresh-skip` | **33.0 KB** | 32.2 KB | Away | 4.1 KB | 3.2 KB | 35.4 KB |
| `always` | **33.1 KB** | 32.2 KB | 32.2 KB | **34.1 KB** | 33.3 KB | 33.3 KB |
| `late` | 9.0 KB, then **33.1 KB** | Stuck at C2, then 32.2 KB | 11.3 KB | 4.1 KB | 3.2 KB | 3.2 KB |

Bold marks an upload of full history.
Every upload was 3 requests.
A successful fetch was 2 requests in the full-history runs, except Dave's from C1 to C4, which was 4.
In the ordinary runs, Dave needed 4 to get C3 and 6 to go from C1 to C4.

- **Stuck** means that Bob's Manager named C2 as the commit it lacked, and nothing it already had changed.
- **A fetch by itself** changed only the reader's ref for Alice's Core. Main, the adopted anchor, signed events, teammates and roles changed only when the Manager integrated.
- **After integrating,** each reader had the records from every publication so far, and the same anchor, teammates and roles as Alice.
- **Dave went from C1 to C4** in `fresh-skip` without reading C2's link or bundle.

Before C3, Bob already had 11 of the 12 signed events in C2, because Carol's Core had passed them on.
What he lacked was the event that C2 added, and the commits needed to read Alice's own Core.

### The latest bundle is downloaded again and again

Cod Sync downloads the latest bundle on every fetch and before every publication, even when the commits are already there.
A full bundle makes that dearer until the next ordinary publication replaces it as the latest.

| While C3 is the latest | Ordinary | Full history |
| --- | --- | --- |
| Dave fetches again, with nothing new | 8.1 KB | 32.3 KB |
| Alice downloads her own C3 before sending C4 | 9.0 KB | 33.1 KB |

That hardly matters for Core.
In a forge with a 2 MB photo, I would expect each of these to cost about 2 MB, though that has not been measured.

### How the uploads grow

After C4, Alice published ten more records in `ordinary` and `always`.

| Upload | Ordinary | Always full |
| --- | --- | --- |
| C5 | 4.0 KB | 35.2 KB |
| C14 | 4.1 KB | 44.7 KB |
| All ten | 40 KB | 399 KB |

An ordinary upload stayed the same size.
A full one grew by about 1 KB for each record.

### Compared with getting help from a teammate

All of these were measured after the upload-size fix.

| Way | Who must act | Uploaded | What Bob gets |
| --- | --- | --- | --- |
| Carol relays the records in [her own Core](forge-reusable-copies-results.md#the-same-location-for-the-managers-core) | Carol | 5 KB | Alice's records, but not her next Core |
| Carol shares a copy | Carol, once she has fetched C3 | 33 KB | The records, and Alice's next Core directly |
| Alice sends full history | Alice, when she next publishes | 33 KB in place of 9 KB | The records, and Alice's next Core directly |

## What each person would see

These are proposed words. No screen shows them yet.

When it works, nobody does anything special:

> Alice: *Published.*
>
> Bob: *You have Alice's latest changes.*

When Alice hasn't been back since Bob joined:

> Bob: *I can’t open Alice’s earlier work yet. A fresh upload from Alice may help.*

## Asking after the update has gone up

In `late`, C3 went up the ordinary way and then Alice asked for full history.
Her Manager did nothing, because its marker already named C3.
Asked directly, with the ID of the stored C3 link, Cod Sync uploaded C3 again with its full history (33 KB), and Bob got in.
C4 could then go up the ordinary way.

Cod Sync still uploads nothing if the store is ahead of what Alice has.

The Manager doesn't need this for a newcomer, because it learns about them from a change to Core, and that change is itself something new to publish.

## The automatic choice

In these runs the Manager kept a list of recipient devices and sender keys covered by its full publications.
It now saves one opaque [readers marker](../packages/small-sea-hub/spec.md), using the same calculation as the Hub.
A change to the recipient devices or sender chain triggers a full upload on the next Core publication.
The Manager saves the marker only when it confirms that its own link reached storage.
If another writer's increment wins, the next new publication still needs full history.

**Alice does not have to wait until Bob has her key.**
I first thought she did.
But before each encrypted upload, the Hub saves where every current recipient's key must start, so a key sent later still opens it.

| Case | What Alice did | Alice uploads C2, C3, C4 | Bob |
| --- | --- | --- | --- |
| `auto` | Published as usual | Ordinary, full (33 KB), ordinary | Read C3 and C4 with ordinary fetches |
| `auto-early` | Published C3 before her Hub had prepared Bob's key | The same | The same, once her Hub had sent the key |

Carol was gone before Bob's first fetch in both.

The marker accounts for each device, so linking a second device should have the same effect.
Everyone on the team sends full history once after each admission, about 33 KB each for a Core of this size.
That includes the inviter, although the newcomer already has the inviter's history.

### When Alice's key is replaced

Removing someone gives Alice a new sender key.
If Bob hasn't collected the old one by then, he never gets it, and can't open anything she sent under it.
Her Manager can't tell whether he collected it, so it sends full history again after every replacement.

In `auto-replaced`, Alice sent full history for Bob and then removed Dave before Bob had collected her key.
Her next publication, C4, carried full history (35 KB), and Bob read everything from it with one ordinary fetch.

**Trying this turned up an older bug, now fixed.**
Removing Dave replaced the key twice: once in the Manager, and again when the Hub's watcher next ran.
Nobody was ever sent the key in between, so nobody could open what Alice published between the two.
`remove_teammate` now records that it has dealt with the removal, and the watcher keeps its key.

**Someone who learns of a removal from another teammate may have nothing new to send.**
Their Hub replaces the key after their Manager has taken in the removal, and they may already have published that change.
The full history then waits for their next change to Core.

**Files also checks this marker** through the Hub on each push, as described in [its spec](../packages/ssc-files/spec.md#when-someone-may-be-unable-to-open-earlier-uploads).
The forge still sends only what changed after a key is replaced.

## What changed in the code

Pass `full_history=True` to `CodSync.publish` for a full upload.
To repeat an unchanged publication, also supply `refresh_link_uid` with the ID of the link to replace.
Cod Sync skips the repeat if another link has taken its place.
The upload then names no previous link and holds everything, but the write still depends on the head that Cod Sync just read.

Micro tests cover a full upload followed by an increment, asking when the commit is already stored, asking when the store is ahead, and losing a race.
In the race, the winner had published the same commit as an ordinary increment.
The winner stayed in place and the loser got `already_present`.
So `already_present` does not mean that the full bundle is stored, unless the stored link is the one this call uploaded.

The Manager's `push_team` uses it as described above.
Micro tests cover a failed upload, one that another writer beat, the full upload that follows, and the ordinary one after that.
Others cover a key replaced before the reader collected it, and a removal that replaces the key only once.

The experiments that measured ordinary uploads turn the Manager's choice off, in `start_team`.

## Not tested

- The forge, with its 2 MB photo.
- A real race between two devices through a Hub. The micro test simulates one.
- A second newcomer joining after the full publication. The Manager should send full history again; the micro test covers one new device after the first full publication, not two.
- A newly linked device, for the automatic choice.
- Someone who learns of a removal from another teammate, as described above.
- Removing old objects. The full upload leaves the old links and bundles in place, though nobody who starts from it needs them.
