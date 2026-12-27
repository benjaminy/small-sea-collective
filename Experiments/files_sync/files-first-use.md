# First use of automatic sync on two computers

**Alice can set this up with the apps alone.**
After that, both computers stay in step while she just edits files.
Keep both Managers connected until Alice sees the first edit arrive.
Files on the sending computer cannot tell her whether the other computer can verify it yet.

Tried on 2026-12-24 with two Hubs and one local MinIO on a Mac.
A script typed the commands below and sent the requests that the Manager's buttons send.
No person has followed these steps yet.

## What Alice starts with

[`files_first_use.py`](files_first_use.py) prepares this:

- Computers A and B are linked to the same Alice, and both belong to her team, Garden.
- Files is allowed in Garden, and storage is connected on both.
- The Manager on each computer already has its settings.
- MinIO and each computer's Hub are running. Nothing else is.
- Each Hub approves sessions without a PIN. Normally Alice would type a PIN from a desktop notification; these runs did not cover that.

Neither computer has used Files.

## Steps

You need local MinIO, with `minio` on the path.
From the repository root:

```sh
.venv/bin/python Experiments/files_sync/files_first_use.py
```

It prints a `bash --rcfile …` command, a Hub port and a Manager port for each computer.
Open two terminals for A and two for B, using those commands.
The prompt says which computer you are on.
In the commands below, replace the words in capitals.

### 1. On both computers

In the first terminal, start the Manager.
It opens in your browser.

```sh
small-sea-manage serve --port MANAGER_PORT
```

1. Copy the **Participant ID** from the first page.
2. Click **Garden** on the left, then **Request session**. It changes to “Hub session active”.
   The **Connect** button above it is for something else.

In the second terminal, set up Files.

```sh
ssc-files init files PARTICIPANT_ID --hub-port HUB_PORT
ssc-files login Garden
```

### 2. On A

```sh
ssc-files create files PARTICIPANT_ID Garden plans
ssc-files checkout files PARTICIPANT_ID Garden plans plans
ssc-files create files PARTICIPANT_ID Garden budget
ssc-files checkout files PARTICIPANT_ID Garden budget budget
echo "tomatoes by the fence" > plans/beds.txt
echo "seeds 7431" > budget/2026.txt
ssc-files watch Garden plans
```

`budget` stays manual, to check that nothing sends it.
Wait for “Uploaded.”
The watcher says that teammates may read what it uploads, along with the list of folder names.

### 3. On B

```sh
ssc-files fetch Garden --from-self
```

This lists Alice's folders, including `budget`, which she has not uploaded.
If it says it can't use the upload yet, keep both Managers open and run it again after a minute.
Then:

```sh
ssc-files fetch Garden plans --from-self
ssc-files checkout files PARTICIPANT_ID Garden plans plans
ssc-files merge Garden plans --from-self
ssc-files watch Garden plans
```

`plans/beds.txt` on B now has A's line.
Edit it on either computer and watch it change on the other.
Keep both Managers open until B's first edit reaches A.

### 4. Stop

Press Ctrl-C in each terminal, then Enter in the one running the script.
It stops the services and deletes both computers.

## With both Managers open on 2026-12-24

Hubs and Managers used their normal 60-second rounds, and the watchers looked every 15 seconds.

| Step | Time | What Alice saw |
| --- | --- | --- |
| Set up Files on B straight after A | `fetch` worked 62 s after the first try | “Fetched history refused for 2 commit(s): missing_authority: signing key has no delegation in this view” |
| B's first edit reached A | 66 s | B: “Uploaded.” and “Up to date with your storage.” A: “An update is waiting that this computer can't verify (missing_authority). It was not applied. Will keep checking.” |
| A's reply reached B | 18 s | “Updated from another of your computers.” |
| An edit made while B's watcher was stopped, then restarted from another directory | 19 s after the restart | “Changed here, not yet saved: beds.txt”, then “Uploaded.” |

Nothing from `budget` reached storage, and its unsent edit was still there.

## With B's Manager closed on 2026-12-24

**B's first fetch creates its permission to sign for Files.**
In these runs, B's Manager sent that permission to A in its next round.
If the Manager closes before then, A can't verify B's edits.

- **Closed too early.** Alice waited two minutes before the first fetch, so it worked at once, and closed the Manager a second later.
  Her edit had not reached A after 200 seconds.
  B said “Uploaded.” and “Up to date with your storage.”, and nothing else.
  She reopened the Manager and pressed **Request session** for Garden again.
  The same edit reached A 86 seconds later, and 102 seconds later in a repeat, with no other save, push or retry.
- **Closed a little later.** In an earlier run Alice had to retry the fetch for a minute, which gave the Manager time to send the permission.
  She then closed it before her first edit, and the edit still arrived, in 66 seconds.

“Up to date with your storage” is true in the first case, but it would lead Alice to shut the laptop.
Only A shows that anything is wrong, and in these runs it didn't say to open the Manager on B.

## Rerun on 2026-12-25

Files and the Manager now wait for news from the Hub.
The Hubs polled every 60 seconds with no ntfy server.

- **Both Managers open.** B could list the folders 123 seconds after the first attempt.
  Until then B said to keep both Managers open and try again.
  A saw B's first edit after 48 seconds and B saw A's reply after 61 seconds.
  The edit saved while B's watcher was stopped reached A 59 seconds after restarting the watcher from another directory.
- **B's Manager closed before editing.** After waiting 130 seconds before fetching, B got the folder on the first try.
  We stopped B's Manager immediately after setup.
  A applied B's edit 41 seconds after the save, without anyone reopening the Manager.

In both runs the edit in `budget` stayed local.
Each result comes from one run.
Closing the Manager after setup no longer reliably interrupts delivery of the permission.
This run tells us A could verify the edit, but we did not measure exactly when B sent the permission.

## What we changed

- `ssc-files init` now saves its settings, and accepts `--hub-port`.
  Before, `ssc-files login Garden` failed next with “files_root is required”, and had no option to supply it.
- The Manager's first page now shows the whole participant ID.
  Before, it showed at most the first 8 characters.
- `ssc-files fetch Garden --from-self` now lists the folders in Alice's storage.
  In the first runs B said “No niches.” and Alice had to read the name on A.
  We repeated both runs with this change, and she needed nothing from A.
- When a computer can't yet verify an upload from Alice's other computer, `fetch` and the watcher now tell her to keep both Managers open.
  The messages quoted above are the older ones.
- When the watcher pauses for an open merge, it now prints the commands to review it, finish it or undo it.

## Where Alice still needs help

1. **B gave no warning in these runs.**
   Since then [Files has added a warning](files-uploaded-warning.md) on B.
2. **The list of folders includes ones she can't fetch yet.**
   It warns her, but can't say which.
3. **Some commands still ask for the Files directory and participant ID** that `init` has just saved.
   These are `create`, `checkout`, `list`, `status`, `publish` and `log`.

## Repeating the runs without typing

```sh
.venv/bin/python Experiments/files_sync/files_first_use.py --play open
.venv/bin/python Experiments/files_sync/files_first_use.py --play closed
```

Allow several minutes for each run.
They can run at the same time.
