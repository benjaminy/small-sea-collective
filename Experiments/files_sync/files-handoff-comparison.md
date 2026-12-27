# Automatic and manual exchange compared

**No one has tried either mode yet.**
The sessions below used scripted choices and no typed predictions.
They show which messages appear and what evidence supports them, not whether anyone understands them.
[The demo notes](files-handoff-demo.md) explain how to run a session with a person.

## What the scripted runs showed, 2026-12-21

| Where B stopped on the first edit | Laptop status | Phone's first check |
| --- | --- | --- |
| `upload` | “Uploaded.” | “Couldn’t open the update. You can still edit this copy.” |
| `watcher` | “Uploaded.” | “Couldn’t open the update. You can still edit this copy.” |
| `core` | “Uploaded.” | “Update ready to review. Your copy hasn’t changed.” |
| `upload`, on the second edit | “Uploaded.” | “Update ready to review. Your copy hasn’t changed.” |

- **Both modes gave these results at every stop.**
  In every run, both edits reached the phone with the exact commit and contents, after a retry where the first check failed.
- **The laptop showed the same status before success and failure.**
  Neither mode gives Files a better reason to say Alice can leave.
- **Continue on my phone changed the wording, not the work.**
  With one folder waiting, the upload was already the next step.
  The action added “I can’t tell yet whether your phone can open this edit.” to the status, and Files could not remove that sentence even after B had finished every step.
- **Manual reconnection alone moved nothing.**
  Neither Hub contacted MinIO between a reconnect and Alice's **Send** or **Fetch**.
- **Manual mode adds one more way to arrive without the edit.**
  When Alice left without sending, the phone correctly said “No newer changes found” while the laptop still held the edit.

## Messages and their evidence

All of these are for Alice, on the device named.

| Message | Device and edit | Evidence Files has | What could make it stale or misleading |
| --- | --- | --- | --- |
| “Saved on this laptop. Waiting for a connection.” | Laptop, this edit (automatic) | The local commit succeeded. | The laptop reconnects. |
| “Saved on this laptop. Choose Send when online.” | Laptop, this edit (manual) | The local commit succeeded. | Alice sends it. |
| “Saved on this laptop. Choose Send to upload this edit.” | Laptop, this edit (manual, online) | The local commit succeeded, and no upload has run for it. | Alice sends it. |
| “Saved on this laptop. This edit will upload first when there’s a connection.” | Laptop, this edit (after **Continue on my phone**) | The local commit succeeded, and Alice made the request. | The laptop closes before it reconnects. |
| “Uploaded.” | Laptop, this edit | `push_via_hub` succeeded for the folder and registry. | A new edit. Alice may also read it as “ready on my phone”. |
| “I can’t tell yet whether your phone can open this edit.” | Laptop, this edit | Files has no evidence about the phone. | It stays on screen after the phone has the edit, because the laptop never hears back. |
| “Showing the copy on this phone. Haven’t checked for changes this session.” | Phone, the folder | This checkout, and no completed folder check. | The next check. |
| “Showing the copy on this phone. Last checked at …” | Phone, the folder | The last folder fetch that finished. | Any later upload from the laptop. |
| “Couldn’t open the update. You can still edit this copy.” | Phone, the folder | The folder fetch failed, and the checkout did not change. | The laptop finishes its steps. If the fetch failed for lack of a connection, there may be no update at all; we did not test that. |
| “No newer changes found. Last checked at …” | Phone, the folder | The fetched head equals the phone's own head. | Any later upload. The laptop may also hold an edit it has not sent. |
| “Update ready to review. Your copy hasn’t changed.” | Phone, the fetched change | Files fetched and verified a new head, and did not merge it. | A newer upload. |
| “Updated on this phone.” | Phone, the fetched change | The merge moved the checkout. | A newer upload. |

History separates the two failures: “This phone doesn’t have the key to open it” and “This phone can’t yet confirm that the device that made the change was allowed to.”
For the missing key, Files has only the error's text to go on, so the driver matches the words `Missing sender key`.
A real app would need an error it can recognize without reading that text.
Neither reason tells Alice what to do, which is to open the laptop again.

## The smallest missing fact

At the `upload` stop, the laptop lacked this fact: “This laptop's Hub has not yet uploaded the sender key that your phone needs for this edit.”
At the `watcher` stop, the key was uploaded, and the missing fact was: “This laptop's Manager has not yet published the permission to sign.”

**Asking the Hub about the key would not be enough on its own.**
At the `watcher` stop, it would have supported a wrong “your phone has what it needs”.
It could support a warning when the answer is no.
A positive message needs both facts, for this commit and this phone.

The [later Files warning](files-uploaded-warning.md) checks both obligations across Alice's devices.
The [participant session](files-lid-session.md) tries that warning in the real command.

## Implementer predictions, not observations

Claude wrote these after seeing the runs, so they are guesses to test and not evidence.

| Moment | Prediction |
| --- | --- |
| “Uploaded.”, before closing the laptop | Most people will say the edit is ready on the phone, in both modes. |
| The same moment, manual mode | **Send** may strengthen that belief, because sending a message usually means it arrives. |
| After **Continue on my phone** | The added sentence will make people hesitate, but they won't know what to wait for. |
| The notification about Recipes | Some people will take it as a sign that the plan was checked too. |
| “Couldn’t open the update.” | People will try again on the phone before thinking of the laptop. |
| “Update ready to review.” | Most people will know that they are still editing the old copy. |
| The second edit | After a failure on the first edit, people will trust “Uploaded” less, although this time it is enough. |

## Results from people

None yet.
For each session, record the mode, the stop, the exact wording shown, the person's prediction, the outcome and any misunderstanding.
