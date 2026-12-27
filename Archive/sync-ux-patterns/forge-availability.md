# Can Alice close her storage account?

In the [first Files demo](../../Experiments/files_sync/files-handoff-demo.md), Alice wants to close her laptop.
Now she’s leaving the garden club.
The account she pays for holds the club’s release files.
Can she close that too?

This is a paper walkthrough.
The screens and successful restores below are proposals to test.
The [local embedding experiment](forge-embedding-results.md) recovered an old revision from its original store.
Here we take the original store away.

## A familiar front door

The club has activated one forge berth.
For this walkthrough the Manager gives all three teammates read-write access.
Anyone can create a repository, publish their own work in any repository and choose whose changes to adopt.
There’s no list of collaborators to maintain for each project.

```text
Garden Club                                  Alice  Bob  Carol
Repositories    Issues    Reviews    Releases

garden-report           Print bed lists                 [Watch ▾]
irrigation-controller   Run the watering schedule       [Watch ▾]
volunteer-website       Sign up for Saturday            [Watch ▾]
```

For this trial, each person keeps a copy of the small directory and shared discussion in their cloud storage.
Their devices fetch the parts they follow.
A phone can show an issue on the bus without downloading a year of builds.
Bob can clone a project on his laptop without taking on a storage bill for the club.

| What I want | Where I go | What changes |
| --- | --- | --- |
| Hear about new releases | Watch → Releases | My notifications |
| Work on a train | Clone | The working copy on this device |
| Help the club keep a release | Releases → Keep a copy for the club | My cloud storage, once the copy succeeds |

Only the last action needs a new explanation.
Try putting it beside the ordinary download link.
Leave the storage details folded away until a person asks or a copy is at risk.

## April · Alice experiments

Alice publishes a watering simulator in `irrigation-controller`.
Bob reads the proposal, downloads the code and tries it.
He closes the review and removes his temporary clone.
Carol follows the discussion on her phone.

> **Review #18 · Simulate a dry summer**\
> Closed by Alice · “Let’s come back to this after the season.”\
> **Fetch revision** · **Copies**

Bob opens **Copies**.

> Alice shared this revision from her storage.\
> I haven’t seen anyone else offer to keep it.\
> **Keep a copy for the club**

Bob leaves it alone.
The club accepts that the experiment might disappear.
The review discussion can outlive the code.
A past download gives the forge no reason to promise a future one.

## May · A change the club depends on

The club adopts D, the [two print options](forge-positions.md) in `garden-report`.
All three faces are on D.
Alice publishes release 1.0 with a ready-to-run installer.
Bob has the code on his laptop.
Carol runs the installer at the front desk.

> **garden-report · Releases · 1.0**\
> Source at D · 8 MB **Download**\
> Desk installer · 42 MB **Download**\
> Alice’s storage is the only source I know for the installer.\
> **Keep a copy for the club**

Three faces tell Carol which version people chose.
They tell her nothing about where to get a replacement installer if the desk computer fails.

Carol has little space on her laptop and plenty in her cloud account.
She opens the offer.

```text
Keep garden-report 1.0 for the club?

Use my cloud storage for                         50 MB
  Source and Git history through D                  8 MB
  Desk installer                                  42 MB

This covers 1.0 only. You can close your laptop after copying.
You don’t need a working copy on this device.

                                      [Cancel]  [Keep 1.0]
```

Sizes are illustrative.
The forge names the exact revision and installer in the release record.
The 50 MB describes what Carol agrees to keep.
The [two-chain prototype](forge-embedding-results.md#what-it-costs) could make her download considerably more to get it.
The Manager controls the storage allocation.
Carol’s Hub can transfer the data through her laptop in stages and discard temporary files.
This design assumes no direct transfer between providers.
How much temporary disk space the transfer needs remains to be measured.

Carol closes the laptop after the source finishes.

> **Carol · Release 1.0**\
> Source copied. Installer pending.\
> **Resume**

Alice still sees a warning about the installer.
Carol’s offer alone cannot clear it.
When Carol resumes, her Hub finishes the upload and her forge publishes a statement naming the items it copied.
Bob checks the result from a device without a cached copy with Alice’s store unavailable.

> **Bob · Copies of 1.0**\
> Carol reported copying both items on May 12.\
> I retrieved the source and installer from Carol on May 13.\
> **Check again**

Bob’s check includes opening and verifying both items.
His device can report what worked on May 13.
Alice learns about that check only if Bob shares the result.
Nobody can guarantee that Carol’s provider will still serve those bytes in October.

## August · One release later

Alice publishes 1.1 to fix a printer bug.
Bob adopts the new source and offers to keep it.
He has no need for the installer on his development machine.
Carol is on holiday.
Her commitment to 1.0 still stands.

```text
garden-report  /  Releases  /  Copies known to Bob

                  Source and history         Installer
1.1               Alice, Bob                 Alice
1.0               Alice, Carol               Alice, Carol

[Show dates and checks]               [Keep the 1.1 installer]
```

The names describe copies people have reported for these items.
They do not grant anyone access or appoint a maintainer.
Bob can keep source for 1.1 without volunteering for every future release.
If the club wants someone to keep new releases automatically, that would be a separate, continuing commitment.

## October · Alice leaves

Alice tells the club she’ll close her storage account on Friday.
The Manager handles her departure.
The forge can help the club decide what to keep while she’s still available.
Alice shares the following list with Bob and Carol.

```text
Garden Club  /  What still depends on my storage?

garden-report            1.1 installer       No other copy reported
irrigation-controller    Review #18          No other copy reported

Other copies reported
garden-report            1.1 source          Bob
garden-report            1.0                 Carol

Last checked Wednesday 16:20 · Volunteer website check failed
                                              [Try again]
```

The failed check stays visible.
An incomplete inventory cannot justify “It’s safe to close your account.”
The team retries the website check and confirms that Bob already keeps the site.

Carol offers to keep the 1.1 installer.
Her first attempt runs out of allocated space.
She tells Bob in the release discussion.
Bob chooses **Keep the 1.1 installer** instead.
He can do that without taking over Alice’s identity, account or repository.

Before Friday, Carol tries a restore on a fresh club device.
She disables access to Alice’s store for the check, fetches the release record from her own storage and retrieves both 1.1 items from Bob’s.
She verifies the exact Git revision, the installer against the release record and the evidence attributing the release to Alice.
She shares the result.

> **Carol on 1.1** · I restored the source and installer from Bob’s copy on Thursday with Alice’s storage disconnected.\
> **Alice** · Does anyone want to keep the simulator?\
> **Bob** · I’m happy to let it go.\
> **Carol** · Same here.

Alice leaves and closes her account.
The club keeps her name on the releases.
Bob supplied the copy and Alice published the release.
Neither action makes Bob the person who decides what ships next.

## November · The desk computer fails

Bob and Carol both have their laptops closed.
Carol has already linked the replacement computer to the club through the Manager.
She opens **Releases → 1.1 → Download**.
Her Hub retrieves the installer from Bob’s cloud storage.
Bob doesn’t have to come online.
The ordinary download screen is the payoff.

The club also asks about the dry summer proposal.
Carol finds the discussion and chooses **Fetch revision**.

> **Review #18 · Source unavailable**\
> Alice’s storage no longer responds. I don’t know of another copy.\
> **Ask the team** · **Try again**

Someone may still have a clone or a cached bundle.
The [embedding experiment](forge-embedding-results.md#what-it-costs) showed that fetching one revision can bring others along.
The forge can ask for the exact commit and verify a recovered copy.
If nobody has it, the club has lost the source.

### Replay October without warning

Take Alice’s account away before Bob copies the installer.
Bob can still supply the 1.1 source.
Carol can still supply the 1.0 installer.
Offer the older version by name and keep the missing 1.1 download visibly unavailable.
A rebuild from Bob’s source is a new artifact unless the club can verify an exact match.
Nobody needs Alice’s permission to continue the project with what they hold.

## What we borrowed

| Precedent | Familiar behavior to keep | Where the club needs a different choice |
| --- | --- | --- |
| [Haxy](https://github.com/xit-vcs/haxy#1-store-project-metadata-issues-patches-and-discussions-in-the-repo) | Open issues and discussions locally and push edits later. Haxy stores events on a dedicated Git branch. | Keep a review readable even when its source is unavailable. Fetching the conversation should be cheap on a phone. |
| [Radicle](https://radicle.dev/guides/user) | People can help distribute a project. Cloning updates the node’s seeding policy, and the node stores a copy separately from the checkout. | Let Carol volunteer cloud space without cloning. Let Bob clone without committing cloud space. |
| [Gitea mirrors](https://docs.gitea.com/usage/repository/repo-mirror/) | Show what a mirror covers and offer an immediate sync alongside scheduled updates. Gitea mirrors branches, tags and commits. | A copy of one release has a fixed scope. A Git mirror alone tells Carol nothing about a separately uploaded installer. |
| [GitLab notifications](https://docs.gitlab.com/user/profile/notifications/) and [releases](https://docs.gitlab.com/user/project/releases/) | Choose notifications per project and download assets from a named release. | Keep these familiar controls. Add a way to keep someone else’s release available and a warning when the last known source is leaving. |

## What to test next

A [local run](forge-restore-results.md) on 2026-12-22 restored 1.1 from Bob's copy using plain folders, with no Hub or encryption.
It settles what the records must say.
The questions below about keys, new devices and membership remain open.

**Can Carol restore 1.1 from Bob’s storage after Alice leaves, with neither Alice nor Bob online?**
The [history-sharing notes](../../Documentation/crypto/sharing-history.md) explain why retaining encrypted bytes alone might fail.
The reader needs a way to discover the copy, open it and check its origin.
The [architecture](../../architecture.md#security-under-radical-decentralization) also lets the remaining teammates continue without recovering everything.

Start with one release, three existing teammates and local MinIO through the Hubs.
Use separate storage accounts and one installer that Git cannot supply.
Let Bob keep the release and Carol keep its record.
Remove Alice’s storage from reach and stop Bob’s Hub.
Give Carol a provisioned device with no cached release objects.
Check the exact source history, installer and original release attribution.
Repeat with just the installer missing.
Record which screen Carol could justify in each case and which step first needs a capability we lack.

Compare that with a blind copy of Alice’s encrypted objects.
If it fails, identify which dependency on Alice survived the copy.
Keep the distinction between losing a storage account and changing membership explicit.
A run that disconnects storage alone leaves the post-departure restore unproven.

Before adding more controls, give someone the May and August screens.
Ask “If Alice leaves today, what could you reinstall? What would you need to download before a train trip? Who has promised to keep 1.2?”
If people can answer those questions, leave the storage machinery out of the everyday view.
