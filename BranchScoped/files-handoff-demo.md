# Files handoff demo

`files_handoff_driver.py` lets a demonstrator stop laptop B partway through handing an edit to phone A, then shows what A can get from storage alone.

## Running it

From the repository root, with `minio` on the path:

```sh
GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 .venv/bin/python BranchScoped/files_handoff_driver.py
```

Setup takes a few seconds.
After each of B's steps, the driver asks whether to stop B there.
Answer `y` to stop B; press Enter to go on.
To choose the stopping point without prompts, pass `--stop upload`, `--stop watcher` or `--stop core`.

Lines marked `[Files]` are what the Files app could tell Alice.
Lines marked `[driver]` are the demonstrator's controls and observations, including which Hub contacted MinIO.

## Running a session with a person

Add `--session automatic` or `--session manual` to put a person in Alice's place.
`--stop` still chooses where B stops on the first edit, and defaults to `upload`.
Alice interacts at every stop.

```sh
GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 .venv/bin/python BranchScoped/files_handoff_driver.py --session manual --stop upload
```

The screen shows one device at a time: the plan, a one-line status and a **History** action.
The commit IDs, errors, provider traffic and simulated steps go to a trace, which the driver prints when the session ends, even after Ctrl-C.
The trace also records each status shown, each choice, the History entries Alice opens and each typed answer.
The driver saves nothing, so copy the trace from the terminal if you want to keep it.

| Moment | `automatic` | `manual` |
| --- | --- | --- |
| The laptop reconnects | The upload starts. | The upload waits for **Send**. |
| The phone reconnects | The folder check starts. | The folder check waits for **Fetch**. |
| The phone has verified a change | The change waits for **Apply**. | The change waits for **Apply**. |

The driver simulates the connections, the notification about the Recipes folder, and the timing of the Hub watcher passes and the Manager's Core exchange.
In manual mode, if Alice leaves without sending, the driver also withholds B's watcher pass and Core push.
A real Hub and Manager could run them without her.
On the phone, **Fetch** also runs the watcher pass and Core fetch that the first edit needs.

### Session script

This script is for one facilitator and one participant, “Alice”, using the `upload` stop.
The facilitator works the keyboard.
Alice reads the screen and says what to do.

#### Before Alice arrives

1. Do a full practice run in the terminal you will use.
2. Pick a mode.
   Someone who has done one mode already knows how the first edit turns out, so use a different person for the other mode, or note which mode came first.
3. Start the driver with the command above and wait for “Ready”.

#### Introduction

Say:

> You keep a garden plan on your laptop and your phone.
> You've just added a line on the laptop, and you're about to leave for the garden.
> This screen stands in for both devices, one at a time.
>
> Tell me what you think is going on and what you'd like to do.
> We're testing the app's wording, not you.
> If something is confusing, that's what I want to hear.

Do not mention keys, uploading, permissions or the planned failure.
Press Enter.

#### First edit

At each `??`, read the question aloud and type Alice's answer in Alice's own words.
At each `>>`, read out the choices and let Alice pick.
`h` opens **History** at any `>>`.

| Screen | Say | Keys | Listen for |
| --- | --- | --- | --- |
| Laptop, offline: “Saved on this laptop…” | “You have no connection right now.” | Enter carries on. Automatic also offers `c`, **Continue on my phone**. | Does Alice know the edit is only on the laptop? |
| Laptop, online (manual only) | “The laptop is connected now.” | `s` sends. Enter leaves without sending. | Does Alice notice **Send** without help? |
| Laptop: “Uploaded.” | In automatic, first say “The laptop is connected now.” | `p` asks about the phone. Automatic also offers `c`. Enter closes the laptop. | **The key moment.** Does Alice think the phone has the edit? |
| Phone, offline | “You're at the garden with your phone.” | None; two questions follow. | Does the Recipes notification change the second answer? |
| Phone reconnects | “Your phone has a connection now.” | Manual: `f` fetches. Automatic: Enter. | Does Alice expect to have to fetch? |
| Phone: “Couldn’t open the update…” | Only the question on screen. | `f` (manual) or `r` (automatic) tries again. Enter goes back to the laptop. | Does Alice blame the phone, the connection or the laptop? |
| Laptop again | “You're back at the laptop, and it's connected.” | Enter closes it. | Does Alice notice that the status hasn't changed? |
| Phone again | “You're back at the garden.” | Manual: `f`. Automatic: Enter. | What does Alice expect this time? |
| Phone: “Update ready to review…” | Only the question on screen. | `a` applies. | Does Alice know this is still the old copy? |
| Phone: “Updated on this phone.” | “Is that what you expected?” | Enter carries on. | Any surprise. |

If Alice keeps retrying on the phone, allow two or three tries, note it, then say “Let's say you go back to the laptop.”

If Alice leaves without sending, let it happen.
The phone will say “No newer changes found”.
Alice can choose **Send** back at the laptop.
When she first sends, ask the closing question at “Uploaded” and continue from that row in the table.
The selected stop still applies.

#### Second edit

Say “You've added another line on the laptop.”
Once Alice sends the edit, the phone's first check should work.
Listen for whether Alice trusts “Uploaded” more or less than before.

#### Neutral replies

- “What does that mean?” → “What do you think it means?”
- “Did it work?” → “What on the screen would tell you?”
- “What should I do?” → “What would you do if I weren't here?”

Type these exchanges into the next answer, because the driver has no separate place for notes.

#### Wrap-up

1. The driver asks when Alice wanted an interruption, and what Alice expected **Send** or **Continue on my phone** to guarantee.
2. In the last answer, also type Alice's replies to these questions:
   - “Which message was least clear? How would you say it?”
   - If Alice opened **History**: “What were you looking for? Did you find it?”
3. Press Enter to show the trace, and copy it before closing the terminal.
4. Explain what happened: the first time, the laptop had more to send after “Uploaded”, and the app couldn't tell.

#### What to record

Add these to “Results from people” in [the comparison](files-handoff-comparison.md):

- the mode, the stop and whether this was Alice's first session
- what Alice predicted at the first “Uploaded”, and what happened
- what Alice tried after the failure
- what Alice predicted at the second “Uploaded”
- any message Alice misread, with the app's exact words and Alice's

## What the driver does

1. Sets up A and B as in the signed Files micro test, without B's watcher pass before the edit.
2. With both devices offline, B edits the plan and commits it locally.
3. B reconnects and runs three steps in order, and the demonstrator may stop B after any of them:
   the Files upload, a Hub watcher pass that uploads B's sender key for A, and the Manager's Core push holding B's signing delegation.
4. A reconnects.
   Its Hub runs a watcher pass, its Manager fetches and integrates B's Core, and Files fetches the folder.
5. If the fetch fails, B reconnects for its remaining steps, goes offline again, and A retries.
6. When the fetch succeeds, the driver shows A's unchanged copy and waits before applying the change.
7. For the next edit, B commits offline again, uploads with Files only, and goes offline.
   A asks Files to fetch, without a watcher pass or Core fetch.

## What "offline" means here

The driver simulates loss of storage access by never asking an offline device to do anything that contacts storage, including watcher passes.
The network stays available.
Both Hubs keep running, because `files.publish` signs through the local Hub.
This works only because each Hub runs inside a `TestClient`, which never starts the Hub's background watch loop.
The driver does not simulate a closed laptop: B's Hub, databases and stores remain in place.
The micro test still covers B's Hub restart and A's isolation from B's stores.

## Observed outcomes, 2026-12-21

These runs used local MinIO: one for each stopping point, plus an interactive run that stopped after the watcher pass.
In each, B's commits contacted MinIO zero times, and only A's Hub contacted MinIO while A fetched.
Failed fetches left A's folder refs and checkout unchanged.

| Where B stopped | A's first attempt |
| --- | --- |
| After the Files upload | Fetched the registry; the folder fetch failed with `Missing sender key`. A's Hub held no sender key from B. |
| After the watcher pass | A's Hub held B's sender key. Files refused B's exact commit with `missing_authority`. |
| After the Core push | Fetched, verified and applied B's exact commit. |

After either early stop, B's remaining steps let A's retry fetch, verify and apply the exact commit.

On the next edit, the Files upload alone sufficed.
A fetched, verified and applied B's second commit using the key and delegation it already had.
This run kept the same sender chain and signing key; rotation and a newly added device remain untested.

The session mode has been run only with scripted answers.
The [comparison](files-handoff-comparison.md) lists those runs.
