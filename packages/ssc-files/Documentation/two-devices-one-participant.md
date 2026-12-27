# One Participant, Two Devices

This note describes how one person's second device joins a team and reads and writes the same Files niche as the first.
The [signed Files micro test](../../../tests/test_files_two_device_capstone.py) runs exactly this path, with two installations, two Hubs, and one MinIO standing in for the person's cloud provider.
Manager-side details live in the [Manager spec](../../small-sea-manager/spec.md); this note links there instead of repeating them.

## Who does what

The Manager makes every management decision: the cloud account, the team, Files registration and activation, and the storage routes for the Core and Files berths.
Files never opens a Manager-owned database.
It learns its team, berth, and identity from the Hub's session API.
Each device's Hub makes all of that device's cloud calls; the test checks that every provider call came from the right device's Hub.

The only things a person carries between devices are four artifacts: the identity-join request and welcome, and the linked-team join request and bootstrap response.

## What NoteToSelf shares, and what stays on each device

Shared NoteToSelf (`NoteToSelf/Sync/core.db`) carries the participant, their devices, the list of teams, registered apps, cloud account locators (protocol and URL), berth allocations, and the public team-device keys.
After device B refreshes NoteToSelf, it knows the team exists but has not joined it locally.

Cloud credentials do not travel.
They live in the device-local database (`NoteToSelf/Local/device_local.db`), so B must enroll its own credentials for the synced account with `connect_cloud_storage_credentials`.
Each device keeps its own private signing keys and sender chain locally.
When B joins, its Manager records where A's access to that chain begins.
B's Hub can then upload a distribution for A even after B has started publishing.
See the [Manager spec](../../small-sea-manager/spec.md) for the full table lists.

## How the team baseline reaches device B

B cannot decrypt Core history that was published before B was authorized (#280).
So device A sends the baseline directly.
A's signed, encrypted bootstrap response names the Core berth and Core head, and carries a git bundle of Core `main` at that head.
B checks the signer against the team-device keys in NoteToSelf, imports the bundle into a fresh clone, and discards the clone if its head, berth, or certificates disagree with what A signed.
This is a cold start, not Core integration.
The details are in [Linked-device team bootstrap](../../small-sea-manager/spec.md#linked-device-team-bootstrap-into-an-existing-team).

## Self-store refresh versus teammate fetch

Both devices act as the same teammate, so they share one Files store in the cloud.
B reads it with `fetch_self_via_hub`, not the teammate fetch `fetch_via_hub`.

- `fetch_self_via_hub` reads the participant's own registry and, if named, one niche. It parks the fetched heads and leaves the checkout alone. `merge_self` then integrates them.
- `fetch_via_hub` reads another teammate's registry and niche, named by `from_teammate_id`, and `merge_via_hub` integrates them.

On a fresh device, B first fetches only its own registry, merges it to discover the niche names, and then fetches the niche.
After B publishes and pushes a change, A picks it up with the same `fetch_self_via_hub` and `merge_self`, and A's next publish proceeds without a conflict.

## When can Alice close the laptop?

**After `push_via_hub` succeeds, Files can say “Uploaded.”**
Alice's phone A may still need her laptop B to publish a key distribution or evidence of signing authority.
The Hub now [tells Files what must keep running](../../../Experiments/files_sync/files-uploaded-warning.md) for Alice's other devices.
That answer covers the app in this berth across her devices.
It does not certify a particular edit for a particular phone.

In the [signed demo](../../../tests/test_files_two_device_capstone.py), B makes its first edit in a folder that A already knows.
Both devices use the same participant's storage.
The restart run checks three stages of the handoff.

| What B has published | What A can do |
| --- | --- |
| Files folder and registry only | Fetch the registry, then stop at the folder's encrypted link because A lacks B's sender key. |
| Files and the distribution for A | Decrypt the change, then refuse the exact commit with `missing_authority`. A lacks the delegation for B's Files signing key. |
| Files, the distribution and the Core history containing that delegation | Collect the evidence from storage, verify the commit, merge the edit and publish a reply with B offline. |

The first two fetches leave the folder's Git refs and checked-out file unchanged.
A retries the same fetch after its Manager integrates Core.
The test checks the exact commit ID and file contents.
In two other runs A waits until B is offline to collect anything from B.
Both work, whether B's Hub prepares the distribution before the edit or after the push.

The test closes B's in-process Hub client after the push and recreates the Hub and Manager from disk before running the watcher.
It explicitly asks B's Manager to publish Core.
To simulate closing the laptop for good, it closes the client, moves both temporary stores out of reach and checks that only A's Hub contacts MinIO.
This exercises a restart between operations.
It does not exercise a crash during a write or show that a background task will publish Core unaided.

### What Files asks the framework to do

With an existing checkout and a cached team session on each device, these are the successful app calls in the [Files sync module](../ssc_files/sync.py) and [local repository code](../ssc_files/files.py).
Each device supplies its own local paths and session context.

```python
# Laptop B
signer = await sync.commit_signer(team)
commit = files.publish(root, participant, context, niche, checkout, signer=signer)
await sync.push_via_hub(root, participant, team, niche)

# Phone A, once its Hub has collected B's key and its Manager has integrated Core
fetched = await sync.fetch_self_via_hub(root, participant, team, niche)
await sync.merge_self(root, participant, team, niche)
```

The [push](../ssc_files/sync.py) covers two Cod Sync publications, the folder and its registry.
The Hub separately records a successful distribution upload for a particular recipient and sender chain.
The Manager separately publishes Core.
Only the test inspects the delivery record directly.
Files must not read the Manager's database or schedule the Hub's watcher.

A useful future answer from the framework would be “This laptop has finished uploading what this phone needs for this edit.”
It would have to tie the published commit to the keys covering its objects and the published evidence authorizing its signatures.
The phone need not be online for that answer.
It still depends on storage serving those objects and the phone accepting that evidence.
Only the phone can confirm it actually opened the edit.

Run all three orders from the repository root.

```sh
GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 .venv/bin/python -m pytest -q tests/test_files_two_device_capstone.py -k signed_files_two_device_flow
```

## Known gaps

- #190's signed-history verification of the bootstrap baseline is not wired up. B checks who signed the head, but not who authored the commits behind it.
- This demo starts with a phone that authorized the laptop's link.
  It leaves history access for a teammate who joins later open (#280).
- Nothing bounds the size of the Core bundle in the bootstrap response.
