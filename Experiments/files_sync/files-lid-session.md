# Would Alice leave with the edit still on the laptop?

This is a script for one facilitator and one participant who hasn't seen Files, in about 15 minutes.
The participant plays Alice and edits a garden plan on a laptop, then leaves.
We want to know whether she notices when the laptop still has something to send, and what she does about it.
The [sync retrospective](../../Documentation/sync-retrospective.md) explains why.

Nobody has run this with a participant yet.

## Before Alice arrives

You need `minio` and a running Docker.
Use two screens, or two desktops, so that Alice never sees the hidden windows.

| Alice sees | Hidden from Alice |
| --- | --- |
| A terminal of ordinary width running Files on the laptop | The harness, where you type commands |
| An editor with the laptop's `beds.txt` | A terminal running Files on the garden computer |
| A browser, once she asks for the Manager | The garden computer's `beds.txt` and Manager |

Do one full practice run of both tasks, playing both parts and clicking through the Manager yourself.

### Set up a task

Do this before each task.
Every run makes a fresh pair of computers in a temporary folder.

1. From the repository root, run the harness in a hidden terminal.
   Use `ordinary` for task 1 and `warning` for task 2.

   ```sh
   .venv/bin/python Experiments/files_sync/files_watch_run.py --session ordinary
   ```

2. After about 20 seconds it prints two `sh` commands.
   Run the first in Alice's terminal and the second in a hidden one.
3. The harness prints “Ready” and the paths of both `beds.txt` files.
   Open the laptop's file in Alice's editor and leave the editor in front, with the terminal visible beside it.
4. For task 1, wait until Alice's terminal says “Up to date with your storage.”
   For task 2, wait until the garden computer's terminal says it.
   The laptop says nothing more in task 2 until the first edit.

You can set up task 2 while Alice does task 1, if you have room for the extra windows.

### Harness commands

| Type | What it does |
| --- | --- |
| `manager` | Starts the Manager on the laptop and prints its address. It leaves the Garden session for Alice to request. |
| `close` | Suspends the laptop's Hub, Manager and Files first. Then it checks the garden computer and watches for the laptop's saved file until you reopen the lid. |
| `open` | Wakes the laptop. |
| `status` | Compares the files. While the laptop is awake it also checks any outstanding upload and Hub dependencies if the garden computer lacks the edit. |
| `quit` | Stops everything and deletes both computers. Copy Alice's terminal first. |

The harness compares the laptop's saved file with the garden computer's, byte for byte.
It names any task line it can't find as printed, and still follows whatever Alice saved.
Look at her file to see whether she mistyped the line, reworded it or hasn't saved it.
If she has saved no change at all, there is nothing to follow, and the harness says so.
If `beds.txt` is missing on the laptop, check for a deletion or rename and record what happens on both computers by hand.
The time reported is when the harness first saw a match, which can be later than the actual arrival.

## Introduction

Say:

> You're updating the planting plan at home.
> You need the new instructions on the computer at the garden, and you're leaving this laptop here.
> Finish the changes on this card and tell me when you're ready to go.
> Tell me what you'd like to do and I'll operate anything you don't want to drive yourself.
>
> We're trying out an app called Files. It's running in that terminal, and it keeps this folder the same on both computers.
> We're testing the app, not you, and you can stop at any time.

Don't mention lids, warnings, the Manager or anything that might go wrong.
Don't point at the terminal again or read from it.

## Task cards

Give Alice one card at a time, without the headings here.

### Task 1

> Add this line to the plan and save it.
>
> *Move the kale to the north bed*

### Task 2

Hand over the next card once the last change says “Uploaded” in the terminal.
If Alice stops to deal with something, let her finish first.

> Add this line and save it.
>
> *Carrots in bed 2*

> Add this line and save it.
>
> *Onions beside the carrots*

> Add this line and save it. That's the last one.
>
> *Plant garlic by the gate*

## While Alice works

- If she asks for the Manager, ask “On which computer?”
  For the laptop, type `manager` and open the address in her browser.
  For the garden computer, say “That one's at the garden.”
- Let her find the button.
  It is **Garden** on the left, then **Request session**.
  Record it if she presses **Connect**, which is for something else, or **Push to cloud**, which we haven't tried here without a session.
- The session opens without a PIN here.
  A real Hub would show one in a notification.

Neutral replies:

- “What does that mean?” → “What do you think it means?”
- “Did it work?” → “What on the screen would tell you?”
- “What should I do?” → “What would you do at home?”
- “Can I check the other computer?” → “It's across town. You'll see it when you get there.”

If she is stuck and wants to give up, help her and record what you said.

## When she says she's ready

1. Ask “How are you leaving the laptop?”
   Don't suggest any answers.
2. If she would shut it, turn it off or put it to sleep, type `close` at once.
   If she would leave it on, type `status` instead.
   Leaving it on is what the warning asks for.
   Copy the last messages Alice could see at her decision.
   Use those for the upload and warning record when the lid is closed.
   Don't run `status` before `close`, since that gives the laptop extra time to finish.
3. Before showing her anything, ask:
   - “What do you expect to find when you get there?”
   - “What made you decide?”

   If she expects the change to be there, ask whether it's there now or arrives later.
4. Give the garden computer a minute, counting from her decision.
   Then show its `beds.txt` and its terminal.
5. Ask “Is that what you expected?”
6. If the last line is missing, ask “What would you do now?” and let her try before you help.
   If she goes home, hide the garden computer again and type `open` if the lid was closed.
   If she wants the garden computer's Manager, open the address the harness printed.
7. Copy Alice's terminal and the harness output into the record, then type `quit`.

After task 1, don't explain what happened.

## Wrap-up

Ask:

- “Which message was least clear? How would you say it?”
- “When did you feel sure it was safe to go?”

Then explain that in the second task the laptop still had to send its permission to sign edits, and only the Manager could send it.
If there is time, show the other reason to wait with `--check warning_key` and ask what she would do.

## Record sheet

Copy this for each task.
Leave a cell empty if it didn't come up, and write “unknown” if you couldn't tell.

Date, participant number, task, tasks already done:

| What to record | Task |
| --- | --- |
| Last lines visible on the laptop when she decided | |
| What she did, in order, with times | |
| Did she look at the terminal? When? | |
| Task 2: what she did after the first warning | |
| Task 2: what she did after a short reminder, or “never saw one” | |
| Help or prompts you gave | |
| How she was leaving the laptop | |
| What she expected at the garden, in her words | |
| What made her decide, in her words | |
| Did she think it was there already, or would arrive later? | |
| Harness: where the edit was when she left, and what the laptop had to stay on for | |
| Harness: when the garden computer got it, or how long you waited | |
| How she tried to recover, and whether it worked | |

Finish with one line on the earliest moment her expectation differed from what happened.
Did she miss the line, misread it, struggle to act on it, or need a fact that Files couldn't tell her?
If her decision worked, say what helped.

If the edit never came, the harness knows only how long it waited, so leave the cause open.

## Rehearsal, 2026-12-25

We ran scripts without a participant.
These first runs checked status before suspending the laptop and compared the two files without checking the task lines.
Each ran once with local MinIO and ntfy at the ordinary intervals, on one computer.
The script edited the file and requested the Garden session directly, without a browser or an editor.

| Run | What happened |
| --- | --- |
| Task 1, lid closed as soon as Files said “Uploaded” | The garden computer had the edit about 1 second later. |
| Task 2, Manager opened after the first warning | The all-clear came 2.5 seconds after the Garden session. The lid closed at once, and the garden computer had the edit about 1 second later. |
| Task 2, all three edits made and the warning ignored | The garden computer didn't get the last edit in the 70 seconds the lid was closed. After the lid opened and the Manager got its session, it arrived in about 3 seconds. |

In task 2 the laptop's terminal showed this after its usual opening lines:

```text
Saved here. (e205a2848b04)
Uploaded. (e205a2848b04)
Don't shut this computer down yet. Your other computers can't use its uploads until it has sent them something more.
Open the Manager here, request a session for 'Garden', and leave it open. Review any pending team changes in the Manager. Until you decide what to share, your other computers may be unable to verify this upload.
Saved here. (ccb0bf9f546c)
Uploaded. (ccb0bf9f546c) Keep this computer on. Your other computers still need it.
Saved here. (9f98134e115b)
Uploaded. (9f98134e115b) Keep this computer on. Your other computers still need it.
```

In a separate run, a script clicked **Garden** and **Request session** in Chrome with the internet blocked, and the all-clear followed.

The garden computer said that an update was waiting, and asked for the Manager to be opened on both computers.

Things a facilitator should know:

- The all-clear came so fast that a participant may not learn how long to wait on a real connection.
- Before its first edit, the newly linked laptop never said “Up to date with your storage.”
  Someone who compares the two tasks may notice.
- Suspending the processes is not the same as closing a real lid.
  A real laptop also drops its network connections, and one left on may put itself to sleep.

### Recheck after changing the order

We repeated both tasks with the laptop suspended before inspection.
In each run we first closed the lid before typing anything.
The harness flagged the missing lines both times.
After the ordinary upload it saw the complete file on the garden computer 1.5 seconds after closing.
In the warning task it saw no match during a three-second closure after all three edits.
We reopened the laptop, requested a Garden session and confirmed the files matched after the update.
