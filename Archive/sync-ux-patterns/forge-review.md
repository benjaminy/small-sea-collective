# Who merged the garden report?

Bob can merge Alice's change while her laptop is closed.
Carol can later verify that Bob's branch includes it without changing a single file in her checkout.
Whether she calls that “merged into the project” depends on whose branch she follows.

This is a paper walkthrough for [issue 322](https://github.com/benjaminy/small-sea-collective/issues/322).
The screens describe a proposed forge.
Only the Git ancestry example below has been tried locally.

Alice, Bob and Carol maintain the garden club's report generator.
They share encrypted storage through their Hubs and run no forge server.
Each person publishes their own [history](../../architecture.md#no-team-server).
The forge checks who signed each request, comment, approval and branch update before attributing it to a teammate.
A notification merely prompts a check.

Borrow [Radicle's idea](../../Documentation/related-work.md#3-radicle) of keeping discussion and reviews in versioned records that people can exchange.
For this experiment, let the forge fetch those records separately from source so Bob can read an issue on a slow connection.
Leave the choice of whose branch to follow with each reader.

## 1. Alice saves a draft

Alice commits a change to sort beds by name.
We call the commit A.
The screens use short labels for readability.
The records identify the repository and full commit IDs.

> **Alice · Laptop**\
> Saved A on this laptop.\
> Keep on my devices · Share with the club

The local commit succeeded.
Alice has no evidence yet that her other device can open it.

**Could she keep A private across devices?**
In principle, use the forge's personal NoteToSelf berth with encryption for Alice's devices.
The [Manager distinguishes personal registration from team activation](../../packages/small-sea-manager/spec.md#app-management).
A hidden branch in the club's berth would still have the [club as its audience](../../architecture.md#core-concepts).

The missing demonstration is an encrypted round trip through the personal berth and a deliberate copy into the club berth.
Until that works, offer local drafts only.
Keep private objects and draft titles out of the club's uploads.
If A has private ancestors, sharing its history would expose them too.
For this example A's only parent is the club's existing commit H.

> **Alice · Second device, if the private fetch succeeds**\
> Draft A is available here.\
> You haven’t shared it from this device.

This device has verified A in Alice's personal history.
It cannot rule out a share from the laptop since its last check.

## 2. Bob hears about the change before he fetches it

Alice chooses **Share with the club** and requests Bob's review.
Bob is the reviewer.
Everyone in the club can read the request and source.

> **Alice · Laptop**\
> Uploaded A and review request #12.\
> I can’t tell whether Bob can open A.

Alice's Hub reported both uploads succeeded.
She closes the laptop.
Assume Bob can obtain the necessary keys and signing evidence from storage.
Whether Alice could tell that before leaving is the [same open question as in Files](../../Experiments/files_sync/files-handoff-comparison.md#the-smallest-missing-fact).

> **Bob · Inbox**\
> Alice requested your review of A in #12.\
> Carol commented on issue #8 · “Can we ignore capital letters too?”\
> Source for A hasn’t been downloaded.\
> **Fetch A**

Bob's forge automatically fetched and verified the request and comment.
Neither proves that storage will serve A.
Bob can reply to Carol now, even if the source fetch fails.

> **Bob · Review #12, after Fetch A**\
> Comparing A with H.\
> Your checkout is still on main at P.\
> **Approve A** · **Request changes**

Bob's forge verified A and its parent H and read the diff directly from Git.
Bob's main already includes an unrelated printing change P.
Reviewing the diff tells him nothing about whether the combined program works.
He approves A for this comparison and merges that exact commit locally.

## 3. Carol checks “merged”

> **Bob · Laptop**\
> Merged A into your main at M.\
> You haven’t published M from this laptop.\
> **Publish main**

Bob's local main points to merge M with parents P and A.
His forge has no successful upload for M yet.
It cannot say Carol has it.

> **Carol · Before Bob publishes**\
> Bob’s main at last check · P\
> A is outside that history.\
> Your main · H

Carol has Bob's earlier signed branch update and the history through P.
She cannot distinguish “Bob hasn't merged” from “Bob merged locally” or “I haven't checked since he published.”

Bob publishes main.
Carol's next automatic check retrieves his signed branch update.
She still chooses when to download source.

> **Carol · After the update arrives**\
> Bob published main at M.\
> Haven’t checked whether it includes A.\
> **Fetch M**

Bob's update names M.
That name alone cannot establish ancestry.

> **Carol · After Fetch M**\
> Bob’s main at M includes A.\
> Your main is still at H.\
> **Update my main to M**

Carol verified the history from M back to A.
That fact remains true if Bob later moves his branch or reverts the change.
It cannot establish that today's program still sorts the beds or that anyone else adopted M.

**When could Carol say “merged into the project”?**
Suppose the club agrees that Bob maintains the release branch and Carol chooses to follow Bob's main for releases.
She can now say “A is in the club’s release branch at M.”
Without that agreement, keep Bob's name on the screen.
A successful upload, a Manager role or a majority of matching checkouts cannot supply that agreement.
Alice's offline laptop still shows her last observation until it checks again.

## 4. Replay with a second revision

Rewind to Bob viewing A.
Alice publishes B, a child of A that also ignores case, before Bob shares his approval.
Bob has yet to receive B.
He publishes his approval of A and the same merge M.

> **Carol · Review #12**\
> Alice proposed B after A.\
> Bob approved A against H.\
> Bob’s main at M includes A and leaves out B.\
> No approval for B seen here.\
> **Request review of B**

Carol has both proposals, Bob's approval naming A and H, and the histories through B and M.
She can reach the same conclusion whichever record arrived first.
Until she fetches the histories, she can report the named revisions and leave inclusion unchecked.
She cannot infer that Bob rejected B or even saw it.
Bob can review the extra change, and the club can decide whether to ship A now or wait for B.

A local Git check with this history confirmed that A is an ancestor of M and B is not.

```text
H ── P ── M    Bob’s main
 ╲       ╱
  A ────┘
   ╲
    B          Alice’s second proposal
```

## What Files missed

The [Files demo](../../Experiments/files_sync/files-handoff-demo.md) has Alice waiting for one edit on another device.
The forge has several legitimate answers to “Which version do you want?”
Bob can know about B, fetch A, approve A and deliberately keep P checked out.
A single “up to date” flag would erase those choices.
Files already separates fetching from applying.
The forge must keep a particular proposed revision available after the author advances the branch.

**One question worth testing in code** is whether Bob can fetch A by its review request after Alice has replaced it with a B that does **not** descend from A and gone offline.
Cod Sync would refuse to publish B if Alice's code history were the synced history, because it only moves a published branch forward.
[The code is cargo](forge-embedding.md) proposes carrying the code repository inside a synced record instead, and its [first experiment](forge-embedding.md#first-experiment) tests this question that way.

Leave the choice of forge implementation and any framework changes open.
