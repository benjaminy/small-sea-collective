# Two devices, one Drive berth

What happens when two of a participant's devices put the same team's Core berth on Google Drive before either has heard from the other?

Drive allocations carry a folder ID and an index ID that Drive generated before the allocation was written.
A shared allocation therefore gives every device the same folder and index.
But nothing stops two devices from each allocating on their own while their NoteToSelf replicas are apart, and then each has its own IDs.
This experiment shows what the rest of Small Sea does with that.

## How it runs

`test_drive_two_devices.py` gives Alice two devices, A and B.
Each has its own installation root and its own in-process Hub.
One stateful fake of Drive (`packages/small-sea-hub/tests/fake_google_drive.py`) serves both Hubs, and NoteToSelf travels between the devices through a local MinIO, so the test decides exactly when each device learns what the other did.
B joins as a linked device; the team is created after B joins, and B gets the team's Core through the linked-device bootstrap.
The Drive account is registered first, so team creation picks it and, being offline, leaves the Core berth unallocated.

```
uv run pytest -q Experiments/drive_two_devices
```

It needs MinIO and no real accounts.

## Findings (December 12, 2026, against the fake Drive)

**Independent allocations end in a pause, as on other providers.**
A and B each ran `reconcile_team_route` on the Drive account and published.
Each got its own IDs, so Drive held two folders, each with its own index and its own chain.
After NoteToSelf went each way, both devices held both allocation rows and paused the berth, naming both folders and their index IDs as candidates.
This is the existing check for more than one live allocation; nothing Drive-specific was needed.

**Both candidates can be inspected through the Hub, given the sibling's sender key.**
A read its own folder and, once it had B's sender key, B's folder.
Without B's key, inspecting B's folder failed with `PeerSenderKeyUnavailableError`.
The test exchanges keys by hand, as `test_linked_device_bootstrap` does.
Whether the real flow gets B's key to A while the berth is paused is untested; B's redistribution artifacts would live in B's own folder, the one in dispute.

**Resolution works, deletes nothing on Drive, and each device must resolve.**
A kept its own folder.
B adopted A's deletion of B's row but stayed paused, as the Manager spec requires: a sibling's decision is not this device's decision.
B then resolved the same way.
Both folders are still on Drive afterwards.

**B can't publish to the chosen folder afterwards. This isn't about Drive.**
- `push_team` on B returned `already_present`, without asking the Hub, because B's push marker names the head B published to its own folder.
- With the marker removed, B's Hub refused with `announcement_missing`: B's chain announces B's folder.
- After `reconcile_team_route` re-announced A's folder from B, Cod Sync refused with `integration_required`, because B's chain diverges from A's.
- `integrate_core_sources` copied A's rows into B's `core.db`, but made no Git merge, so the next push diverged again.

Cod Sync compares Git heads and doesn't consult the provider, so I expect the same on any provider, though only Drive was run.
Two sibling devices whose Core chains diverge have no step that joins them.
[sibling_core_divergence](../sibling_core_divergence/README.md) shows the same on MinIO with no storage dispute.

**A shared allocation gives one folder and one index.**
With A's allocation synced to B first, B's setup asked Drive to create the same folder and index, Drive refused both creates (409), and setup accepted the existing files.
Drive held one folder and one index.

## Not tested

- Real Drive.
- Two devices running setup at the same moment; the shared-allocation run is sequential.
- A teammate reading Alice's berth while it is paused or after the resolution.
