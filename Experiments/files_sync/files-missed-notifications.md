# When the news of an upload goes missing

**A now finds an edit even when B's Hub stored it but failed to raise the upload count.**
Every five minutes the Hub tells waiting apps to look in storage, whether or not it has heard any news.
Before that, A never looked, even though its Hub kept polling, and B still told Alice “Uploaded.”

These runs on 2026-12-25 tested whether [Files](files-watch-results.md) can find an edit after the sender goes away.
Two Hubs, two watchers and MinIO ran on one Mac, with the Managers closed unless we say otherwise.

## With the Hub's occasional look

The Hub's marker, which Files and the Manager wait on, now also changes every `SMALL_SEA_LOOK_INTERVAL` seconds.
Each app then runs its ordinary exchange.
In every trial B's Hub failed to raise the count, and B was killed as soon as it reported the upload.

| Trial | Looking every | A had B's exact commit |
| --- | --- | --- |
| Hubs polling every 5 seconds | 10 seconds | 5.5 seconds after the save |
| ntfy alone, no polling | 10 seconds | 10.6 seconds after the save |
| Storage down at A's next look, then back | 20 seconds | 17.5 seconds after the save |

Each time is from one run, and depends mostly on when the next look fell due.
A's Hub still knew only the old count at the end, so the look and nothing else brought the edit.
A applied it once, and one more look changed nothing.
After the failed look, Files' own retry found the edit about two seconds after storage came back.
The command's normal retry is 15 seconds; the harness uses 2.

### A newly linked B whose permission goes missing

This time both Managers were open and B's Hub failed to raise the count for Core, the team's shared database.
B's Manager had uploaded B's permission to sign for Files, but no Hub could report it.
A already had B's sender key.
B then made a second edit, whose own count did rise, and went away.

| Looking every | What A did |
| --- | --- |
| never | A's Files looked, refused both edits for lack of the permission, and still had the original line 30 seconds later. Nothing woke A's Manager. |
| 10 seconds | A had both edits within 5.5 seconds of the second save, in each of three runs. |

So the Hub's look is enough here, and the Manager needs no timer of its own.
Without the look, restarting A's Manager brought both edits in 2.5 seconds.

### What a look costs

We measured with ntfy, no polling and looks every 10 seconds, where two idle computers otherwise make no requests at all.

| One look by | Requests | Downloaded |
| --- | --- | --- |
| Files, for one watched folder | 4 | about 6 KB |
| the Manager, for one team | 2 | about 14 KB |

The Manager reads the team's Core, so that size will depend on the team.
From these numbers we estimate, for each computer with one watched folder and an open Manager:

| Looking every | Requests a day | Downloaded a day | Longest wait for a missed edit |
| --- | --- | --- | --- |
| 5 minutes | 1,700 | 6 MB | about 5 minutes |
| 1 hour | 140 | 0.5 MB | about an hour |

The Hub's ordinary polling already makes about 10,000 requests a day on each computer.
**We chose five minutes**, because it adds under a fifth to that and an hour is a long time to miss an edit.
With ntfy and no polling, the looks would be the only idle traffic.

## When only the ntfy message goes missing

B's Hub raised the count, but the harness dropped its message.
With Hubs polling every 10 seconds and no look, A had the edit 11.4 seconds after the save, in one run.
At the default settings that wait would be up to about a minute.
With polling off, the look is the only backup.

## If B stays on

B's Hub now keeps trying to raise a count it failed to raise.
In one run with ntfy alone and no look, the Hub had tried 15 times when the harness let the write through.
A had the edit 3.9 seconds later and the count had risen once.
The Hub forgets this work when it stops.

## What “Uploaded” can promise

**“Uploaded” means the edit is in storage, and Alice's other computers can find it without this one.**
With both backups working, a computer that is online and already trusts this one gets it at once if the news arrives, and otherwise within about five minutes.
It doesn't mean that another computer has it, or can verify it yet.

B still has to come back when:

- its Manager had not yet uploaded a new permission to sign for Files.
- its Hub had not yet delivered a sender key that A lacks.
- the edit was saved but not uploaded, which B says.

We tried the first of these [earlier](files-first-use.md#with-bs-manager-closed-on-2026-12-24); the second follows from how keys are delivered.
B now [warns Alice about both](files-uploaded-warning.md).

## Before the look

In every run A already had B's sender key and permission to sign, and storage was quiet.
B edited one line of `plans/beds.txt`.
As soon as B reported the upload, the harness killed B's watcher and Hub.

| Trial | What A's Hub relied on | What changed in storage | Did A get the edit? |
| --- | --- | --- | --- |
| Ordinary | polling every 5 seconds | the folder's head and the count | Yes, 7.4 seconds after the save |
| Ordinary | ntfy alone | the folder's head and the count | Yes, 4.7 seconds after the save |
| Missed counter | polling every 5 seconds | only the folder's head | No |

Each time is from one run.
We ran the missed-counter trial twice, with the same outcome.

In the second of those runs, B's Hub tried five times to write the count and then gave up.
A's Hub knew of 7 uploads before the edit and still knew of 7 when we looked 35 seconds after the save.
It made 36 reads in the last 20 of those seconds, so it was polling, but the count it reads had not changed.
A's watcher printed nothing in that time.
We then restarted only A's watcher, and A had B's exact commit 1.3 seconds later, with B still gone.
An unsent edit in the manual folder stayed local throughout.

## Where the fault goes

The harness starts B's Hub with a small wrapper.
While a marker file exists, that Hub's writes to `signals.yaml` fail, or its messages to ntfy vanish, depending on what the file says.
All its other requests work.
The harness creates the file just before B's edit, or just before B's Manager opens in the Core trial.
After the upload it compares every stored head and count with a copy from before, to check that only the folder's head moved.

## What this doesn't show

- How often a real provider fails this way.
  The Hub makes its five attempts without pausing, so a short outage just after the head write might be enough.
- What happens if B's Hub stops between the two writes.
  The count would stay behind in the same way, but we haven't tried it.
- What a look costs with a long history, a large team or a real provider.

## Run it

Install MinIO, and have Docker running for `--ntfy`.
Each takes one to two minutes, and they can run at the same time.
The harness turns the occasional look off unless you pass `--look-every`.

```sh
.venv/bin/python Experiments/files_sync/files_watch_run.py --check leave_after_upload
.venv/bin/python Experiments/files_sync/files_watch_run.py --check leave_after_upload --ntfy
.venv/bin/python Experiments/files_sync/files_watch_run.py --check missed_counter
.venv/bin/python Experiments/files_sync/files_watch_run.py --check missed_counter --look-every 10
.venv/bin/python Experiments/files_sync/files_watch_run.py --check missed_counter --look-every 10 --ntfy
.venv/bin/python Experiments/files_sync/files_watch_run.py --check missed_counter_and_storage --look-every 20
.venv/bin/python Experiments/files_sync/files_watch_run.py --check missed_core_count
.venv/bin/python Experiments/files_sync/files_watch_run.py --check missed_core_count --look-every 10
.venv/bin/python Experiments/files_sync/files_watch_run.py --check missed_announcement --ntfy --keep-polling --hub-interval 10
.venv/bin/python Experiments/files_sync/files_watch_run.py --check late_counter --ntfy
.venv/bin/python Experiments/files_sync/files_watch_run.py --check quiet_looks --look-every 10 --ntfy
```

Without `--look-every`, `missed_counter` and `missed_core_count` pass when A stays behind.
