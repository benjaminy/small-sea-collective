# Can Alice and Bob exchange keys before their first Core push? Results

*Run three times on 2026-12-22 with local MinIO, on branch `sync-ux-patterns`. All three gave the same table.*

**Update, later the same day: the Manager now saves where each teammate's sender key must start before it publishes Core.**
With that change, After works as well as Before: both read everything, from message 0.
Baseline still fails, because without a prekey no sender key can be sent.
So the prekey is needed, but the order no longer matters.

**Update: the acceptance now carries the prekey.**
The Manager code that was experimental here is in `complete_invitation_acceptance` and `export_admission_acceptance`, and the driver uses it.
The harness now takes the prekey out for Baseline.
The checks on bad bundles moved to the Manager's micro tests.
The inviter stores the prekey only if completing the acceptance also finalizes the admission.
In a team that requires more endorsements, teammates still wait for the prekey in the invitee's own Core.
The rest of this page describes the Manager before the change.

**Update, 2026-12-23.**
The Hub now records the start for each known recipient before any encrypted team upload.
In `app-first`, Alice uploaded a forge note before either invitee pushed Core or ran a watcher.
Bob’s key covered message 0.
Once he integrated Alice’s Core and learned her route, he fetched the exact original note and a second commit on the same chain.
The earlier results below describe the original three cases.

This answers part 1 of [Can teammates read history without relying on the inviter?](forge-history-handoff.md)

**Yes. In the successful run each acceptance carried the invitee’s signed public prekey and each device held the other’s sender key before the first Core pushes.**
Alice and Bob then read each other's Core and forge directly, both ways, with Carol's computer and storage gone.
Carol never read either Core.

**The prekey alone is not enough.**
When both published Core first and sent keys second, neither could read the other's Core or notes.
In that run the Hubs first prepared the distributions after publication, so neither key covered the first Core push.

Carol's last necessary step was to publish her own Core after both admissions, and for Alice and Bob to take it.

## What arrived

To run all four cases side by side, run this from the repository root:

    .venv/bin/python BranchScoped/forge_early_keys_experiment.py

To repeat one, append `baseline`, `before`, `after` or `app-first`.

In every run Carol's computer and storage went away after both admissions and before either invitee had published Core.

| Run | Acceptance carried a prekey | First action |
| --- | --- | --- |
| Baseline | No | Each watcher runs, then its owner publishes Core |
| Before | Yes | Both watchers run twice, then both publish Core |
| After | Yes | Both publish Core, then both watchers run twice |

| Run | Direction | Sender key opens from | First Core fetched and integrated | Forge route known | First note | Signed receipt | New signed record | Second note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Baseline | Alice reads Bob | No key | No | No | No | Not sent | No | No |
| Baseline | Bob reads Alice | No key | No | No | No | Not sent | No | No |
| Before | Alice reads Bob | Message 0 | Yes | Yes | Yes | Yes | Yes | Yes |
| Before | Bob reads Alice | Message 0 | Yes | Yes | Yes | Yes | Yes | Yes |
| After | Alice reads Bob | Message 3 | No | No | No | Not sent | No | No |
| After | Bob reads Alice | Message 3 | No | No | No | Not sent | No | No |

On a further run, the driver checked the receiving device immediately before each writer’s first Core push.
In Before each reader already held the writer’s sender key.
In Baseline and After neither did.
The “Sender key opens from” column describes the later check just before the first fetch.

The driver recorded fetching and integrating Core separately.
Every fetch that worked was followed by an integration that worked.
"New signed record" means the reader's Manager holds the exact record ID that the writer signed between the two notes.
Failed fetches of Core and of the first note were tried again after another watcher round, and failed the same way.

## Why the order matters

Each publication takes three messages: the bundle, its link and the latest link.
A sender key opens messages only from the point where the sender hands it over.
Everyone's first Core publication was messages 0 to 2.

**Before:** Alice had Bob's key from message 0, so she could open all of it.

    latest-link.yaml       message 2    opened
    B-….bundle             message 0    opened

**After:** Bob sent his key once he had already used messages 0 to 2, so it started at 3.

    latest-link.yaml       message 2    No skipped key for iteration 2 (current iteration: 3)

After Bob published again, Alice could open the new link and bundle, but not the older link at message 1.

**Baseline:** Alice had no key for Bob at all, because his Hub had no prekey for her.

The notes failed in Baseline and After for want of a route.
Bob's forge route is in Bob's Core, so whoever cannot read his Core does not know where his notes are.

| Run | What was missing first |
| --- | --- |
| Baseline | The prekey, so no sender key was sent |
| After | Readable history: the key came too late for the first publication |

Neither invitee had encrypted anything or sent a key before Carol left, in any run.

## Can Carol trust the bundle?

The prekey travels beside the signed acceptance, the way the Core route already does.
The acceptance's signed bytes and record ID do not change.
Carol's Manager finishes the admission first, then stores the bundle only if the device it just admitted signed it for this team.

The Before run tried each bad bundle twice for each invitee: once before the good one arrived, and once after.
The second time it carried a newer number, which would have let it replace the good one if only its age were checked.

| Bundle offered as the invitee's | Result |
| --- | --- |
| Another device's own bundle | Refused |
| The invitee's bundle, signed by another device | Refused |
| A bundle for another team | Refused |
| A damaged signature | Refused |
| No bundle | Admission works as it does now |

The admission package makes the invitee's device publish a prekey bundle of its own.
It publishes the same prekey, so a sender key sent to the early one still opens.
Both bundles are numbered generation 1, although their dates and signatures differ.
That did no harm here, because the keys in them are the same.

## What the harness did

The experimental Manager code is `export_with_bundle` and `take_bundle` in the driver.
No package code changed.

The driver chose the order.
Before and After changed when the Hub prepared the distribution, uploaded it and the recipient collected it.
These runs cannot tell us which of those steps must precede publication.

Only the harness can see message numbers, which storage each Hub asked, and which keys a device holds.

## What to do next

[Test delayed sender-key delivery](forge-delayed-delivery.md) before making the Manager wait for an upload.
In [Manager provisioning](../packages/small-sea-manager/small_sea_manager/provisioning.py), `_distribution_start` records the earliest iteration to cover for a particular sender chain and receiving device.
It does so while preparing the distribution, before the Hub uploads it.
On a later attempt `redistribute_sender_key` includes retained message keys from that point.
If the first upload fails, preparing the distribution before publication might therefore suffice.
We have yet to test this across an interrupted upload or a restart.

The current path skips a device with no usable prekey before recording a start.
A teammate who [joins after Alice has published](forge-late-join-results.md) poses a separate history problem.
