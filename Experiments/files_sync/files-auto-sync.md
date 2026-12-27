# Automatic sync for one folder

`files_auto_sync_demo.py` keeps one folder in step on two of Alice's computers while she edits with her own editor.
An edit takes about 5 seconds to arrive.
On 2026-12-23 the decisions moved into Files as [`ssc-files watch`](files-watch-results.md), and this demo now runs that code.
**If both computers changed something, Files combines the changes by itself when they don't overlap.**
When they do overlap, one computer pauses until a person merges the two versions.

## Running it

From the repository root, with `minio` on the path:

```sh
GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 .venv/bin/python Experiments/files_sync/files_auto_sync_demo.py
```

Setup takes about 15 seconds, then the demo prints the two directories.
Both are temporary, and everything saved in them is shared automatically until the demo stops.
Edit `beds.txt` in either one.

Lines marked `[A]` and `[B]` are what Files on that computer knows.
Lines marked `[demo]` come from the harness.
Type `offline B`, `online B`, `status` or `quit` to control the demonstration.
`offline B` makes B's Hub fail to connect to storage; the Hub itself keeps running, so B can still sign.

Add `--check` to run the checks below without a person, or name some of them, such as `--check outage conflict`.
Checks named in separate commands can run at the same time.

## What happened, 2026-12-21

All runs used local MinIO on one Mac.

| Check | Name | Observation |
| --- | --- | --- |
| Edit on B, then on A | `both_ways` | Each edit arrived with the same commit and bytes. |
| Leave both alone | `idle` | Heads stayed put and nothing was uploaded. Each computer made 12 storage requests and downloaded about 7 KB per poll. |
| Save on B without storage, then reconnect | `outage` | B committed locally. A got that same commit after the reconnect, with no further edit. |
| Change different lines of one file on both while offline | `separate_edits` | One computer combined the changes and sent the result. Both settled on one commit that holds both edits, with both original commits in its history, and no further commits followed. |
| Change the same line on both while offline | `conflict` | One computer uploaded first. The other kept both commits, left its checkout alone and paused. |
| Merge by hand while paused | `conflict` | The loop never committed the conflict markers. It resumed once the resolution was published. |
| Edit A while it fetches B's change | `edit_during_fetch` | A left its checkout alone, saved its own edit, then combined it with B's, which was in a different file. |
| Leave an editor's scratch file open on A | `open_editor` | A still updated, and the scratch file stayed on A. |
| Stop the demo | every run | MinIO stopped and the temporary directories were gone. |

One further run drove the live demo through a terminal.
Edits made with real `vim` arrived in both directions, a deleted file disappeared from the other computer, and Ctrl-C stopped everything.
No person has tried it.

### How long an edit takes

With the default settings, nine edits took 4.7 to 6.7 seconds from the save to the other checkout changing.
One second of that is waiting for the save to settle.
Cutting the settling time from 1 to 0.3 seconds and the gap between polls from 0.5 to 0.1 gave 4.0 and 4.5 seconds.
Most of the time therefore goes to the operations, not to waiting.

These times overstate the software's own cost and leave out a real network.
The two computers take turns in one process, and the harness inspects the call stack on every database open.

## What setup drove by hand

After B's first edit, the harness ran these steps, in order:

1. B's Hub ran a watcher pass, which uploaded its sender key for A.
2. B's Manager pushed Core, which holds B's permission to sign.
3. A's Hub ran a watcher pass, which collected the key.
4. A's Manager fetched and integrated B's Core.

A's reply needed no extra steps, and neither did any later edit.

## Where the existing APIs got in the way

- **The other computer cannot tell that anything is wrong.**
  The first computer to upload carries on as normal.
  Only the other knows there is a choice to make.
- **An open editor makes the folder look changed.**
  `vim` leaves a scratch file beside the real one.
  Files would commit it and send it, and would refuse updates while it existed.
  The harness added common scratch names to the folder's Git exclude file.
  On 2026-12-23 the watcher took over that job.
  Since 2026-12-24 it skips untracked scratch files without changing what Git ignores.
- **`files.status` can report the wrong name.**
  It drops the first letter of the first path when that file was modified, so `beds.txt` becomes `eds.txt`.
  The loop ignores the names, but the “checkout is not clean” message uses them.
  This was fixed on 2026-12-22.
- **Asking “anything new?” costs as much as fetching.**
  Every poll downloads the latest bundle of the folder and of the registry, even when nothing has changed.
- **The Hub sets up the bucket before every read.**
  Eight of the 12 requests per idle poll were `CreateBucket` and `PutBucketPolicy`.
  A real provider may charge for or limit these; we have not tried one.

## What changed in Files

In the first run, the loop paused whenever both computers had a change the other lacked, even in different files.
Files could only attempt a merge, which leaves conflict markers in the checkout when it fails.

`merge_self` now accepts `refuse_conflicts=True`.
Git first works out the merge without touching the checkout.
If the changes overlap, Files raises `WouldConflictError`, names the files, and changes neither the folder nor the list of folders.
Only this demo uses the option; the command line and web app merge as before.

Git decides what overlaps, by comparing lines.
It treats edits to neighbouring lines as overlapping.
It can also combine two edits that contradict each other, such as a total on one line and an amount on another.
A folder can tell Git never to combine some kinds of file with a `.gitattributes` line such as `*.csv -merge`, and Files respects it.

## The smallest change worth trying next

**Tell the other computer when one has paused.**
Overlapping edits now need a person, and that person may be sitting at the computer that shows nothing wrong.

Faster polling can wait.
If we want it, first stop the Hub from setting up the bucket on each read, and check for a new head before downloading its bundle.

## Limits

- An editor could write to a file at the moment Git replaces it.
  The clean check narrows that window but does not close it.
  Do not point this at anyone's working files.
- An editor that keeps an old copy open and saves it later would overwrite an update that arrived in between.
  We have not tried it.
- A folder that never stops changing for the settling time is never saved or sent.
- The two computers take turns, so they never combine the same split at the same moment.
  Cod Sync should refuse the second upload and the next poll should combine again, but we have not tried it.
- Sleeping during an upload and key rotation are untested.
  The [later run](files-watch-results.md) covers a restart and a newly linked device.
