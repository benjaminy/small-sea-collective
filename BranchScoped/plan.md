# Can a developer friend go from a clone to a shared folder?

Two people, each on their own computer and with their own storage, put a file in a shared folder and see each other's changes.
They follow a written guide, without our help.

The hard parts exist.
In December [two people shared files](../Experiments/real_providers/README.md#providers) on R2, and on Google Drive with Dropbox.
But test code created every Small Sea person so far, and nobody has done it by hand.

On December 31, 2026 we cloned the repository afresh and tried.
Installing went smoothly on a Mac that already had the packages cached.
Then the Manager asked for a participant ID, and nothing makes one.

What we want to learn:

1. Where does a capable newcomer get stuck, and is it the software, the words or the waiting?
2. Is ordinary storage, such as Dropbox or Drive, good enough for a first try?
3. How much do the three pasted codes and the PINs hurt?
4. How far is Small Sea's shared folder from the one people have in mind?
   People may expect one folder that keeps itself the same everywhere.
   Ours is a copy each, which each person publishes, and into which each decides what to merge.

## The order

1. Build the one command.
2. Go through the whole guide on one computer, as two people with local storage (MinIO), using only the real screens.
   Claude does this, to find what is broken. Claude knows the code, so it can't tell us what is confusing.
   Use a team whose name has a space, such as Book Club, and share two folders before the other person opens either.
3. Show what a merge would do before it happens ([below](#show-what-a-merge-would-do)).
4. Connect Dropbox, and repeat on two laptops. The person doing this is our first real test.
5. The friend.

The two laptops use one Dropbox account and one Google Drive account.
Two people on different services sharing a folder is the point of Small Sea, so it's the better demo.
December's trials already showed Drive and Dropbox working together.

## What the first rehearsal found

On December 31 Claude went through setup, an invitation and two shared folders as Alice and Bob, each with their own Small Sea, MinIO and browser.
**Two people can't share a folder yet using only the screens.**
Claude got past the first two problems below by running steps by hand that no screen offers.
With those, both folders opened, changes went both ways, and a conflict was settled.

### What stops everyone

1. **Files never gets any storage.**
   Nothing in the Manager gives an app a storage location or tells teammates where it is.
   Every test that shared a folder did this in test code. ([#139](https://github.com/benjaminy/small-sea-collective/issues/139))
   Push then does nothing visible, or says "push again", which never helps.
2. **Nobody takes in a teammate's team changes.**
   The Manager can do it, but it only does so for a person's own computers.
   So Alice never learns where Bob keeps his files, and can't get his changes.
3. **Files must be turned on before anyone is invited.**
   A person gets signed permission for each app only when they join.
   When Alice turned on Files after Bob joined, his Manager never heard of it.
   Even with the IDs copied across by hand, his changes were refused: "signing key has no delegation in this view".
4. **Bob can lose his place in the invitation.**
   If he reloads the page, his acceptance code and the box for Alice's reply are gone, and pasting the invitation again says that the team "already exists".
   The Manager still has everything. Asking it for the code again by hand brought both back.

### What would mislead someone

- **Publish sends conflict markers.**
  Alice clicked Publish with `<<<<<<<` still in a file, and Bob got the file like that. Nobody was warned.
- **The page never says that a teammate has something new.**
  Bob's Hub knew within about 24 seconds. The page hides the hint from anyone who has already merged the last change they fetched, which is the usual state.
- **Alice's first screen in Files shows a red error about Bob,** whose only fault is that he hasn't set up Files yet.
- **After a folder is attached, there is a Push button and no Publish.** Publish appears only after clicking Detail again.
- **Creating an invitation fails at first,** and the error names a terminal command. The way through is Request session, a PIN, then "Reconcile route".
- **PINs appear with nowhere to type them.**
  When the Manager needs a team session that it doesn't have, it asks the Hub for one and gives up. In one setup, three PINs for one team came up and only the last worked.
- Step 3 of the invitation is above step 1.
- The Manager still says "Connect to Hub above" after connecting, until the page is reloaded.
- `Meeting Notes` isn't allowed as a folder name, and `Recipes` becomes `recipes`.
- A few messages name a teammate by ID, and Bob's own row in the team list has no name.
- If a Files request fails inside, the page shows nothing at all.

### What went well

- Going from the first command to a named person with storage took a few clicks and one PIN.
- Bob saw both folders with Alice's name on them, and opened each with one click. A team name with a space caused no trouble.
- After a restart, Alice's Files picked up where it left off without a PIN.
- When Alice settled a conflict and published it, Bob received the result without having to settle it again.

Each person needed three PINs that they could use: the Manager, the team and Files.

### What we did about it

We fixed the four that stop everyone and the first two misleading ones, then rehearsed again from empty folders the same day.
**Alice and Bob now get from nothing to a shared folder, and pass changes both ways, using only the screens.**
Nothing was done by hand, and neither of them clicked "Reconcile route", "Retry" or "Push to cloud".

- **Storage.** The Manager gives each app its storage and announces it, when a team is made or connected and when an app is turned on.
  Files is on in every team that the `small-sea` command makes.
- **Teammates' team changes.** The Manager takes in ordinary news by itself.
  A removal, a change of someone's role, or a conflicting decision waits on the team page for the person to accept.
- **The invitation** stays on the team page until it is finished, and the acceptance code appears as soon as Bob connects the team.
- **Publish** refuses a file that still has conflict markers, and names it.
- **"Has changes since your last fetch"** showed on Alice's open page 11 seconds after Bob pushed.

The second rehearsal also found that a new app's signing key reached teammates only when its owner clicked "Push to cloud", so their first changes were refused.
The Manager now sends such keys by itself.

Still open:

- **Turning on an app after someone has joined** still leaves them without permission to use it.
  This matters as soon as a team wants a second app.
- **Anything that waits for "Push to cloud" also holds back the key that an app has just made,** and teammates refuse the app's work until they have it.
  On January 1, Alice first used Files after inviting Bob, and he couldn't open her folders until she clicked it.
  What a person does about an invitation on the team page is now published at once, so that order works.
  Something else that waits, such as a removal or an invitation made before connecting the team, would still hold the key back.
- The rest of the misleading list above, except the steps that are gone, the fourth PIN, and the order of the invitation steps.
- **Conflicting decisions can't be settled yet.** The Manager shows them and asks people to talk.
  Until then, other news in those teammates' copies waits too.
- **Changing someone's role needs a design before it gets a button.**
  Only tests do it today. Once a teammate has been given both roles, our authority check calls their standing ambiguous, and giving the first role back doesn't clear it.
  The team page would then say "automatic" while the check holds back that teammate's work.
  Until then, opposite roles set by two people who hadn't heard of each other's choice count as a conflict, and nobody can accept either.
- **Demoting the founder** leaves a computer unable to tell who has a say, because everyone's comes from the founder's. The page shows such a change but offers no button.

A review then found that conflicting decisions fetched together were both taken in silently, and that anyone's signature could add a teammate, even a proposal-only teammate's.
Both are fixed: see "Taking in teammates' Core" in the Manager's spec.

## 1. One command

**Built, and tried on a Mac and on Linux** (December 31, in a container with no desktop, from a clean copy).
See [its README](../packages/small-sea-start/README.md).
Trying it from outside our usual setup turned up two problems, now fixed.

- Creating a person failed where Git had never been told a name.
- Where Git did know one, every commit that Small Sea made carried the person's own name and email address, and teammates received them.
  This can still happen when someone finishes a merge by hand with their own Git.

Still open:

- The page after the name shows five cards and doesn't say what to do first. The rehearsal should settle the order.
- Commands such as `ssc-files watch` don't know about the folder that this command uses.
- No tests run on GitHub yet, and we haven't tried Linux with a desktop.

The original goals:

`uv sync`, then one command that starts the Hub, the Manager and Files, and opens the Manager in a browser.
The first time, the Manager asks for a name and creates the person.
After that, the same command picks up where they left off.

- Nobody writes a settings file or copies a participant ID.
- One Ctrl-C stops everything. If one part fails to start, the command says which and why.
- Everything the person makes is in one folder, and the command says where, so they can start over.
- If a desktop notification can't be shown, the PIN needs another way to reach the person.
  The Hub only writes it to its log today, which a newcomer won't find.
- The command must work for two people on one computer, each with their own folder and ports, because that's how we'll test it.

**Mac and Linux, with Python, `uv` and Git.**

- Make `pyobjus` a Mac-only requirement. Without it, the Hub's and Files' other packages all come ready-made for Linux and Windows.
- Try Linux from the start, notifications included.
- Windows waits unless the friend uses it.
  Our code locks files in a way only Unix has (`fcntl`, in Cod Sync and the Manager), and stops Git in a Unix way. Expect other surprises.
- We have no automatic tests on GitHub. A small run on Linux, and later Windows, would catch most of this.
  It should install from a clean clone, start the command and create a person.

## 2. The shared folder

**Built:** the Files page now lists the folders that teammates have shared, and one button opens a copy.
Before, a newcomer saw only "No niches yet" and a box to add one.

If each person added a folder before seeing the other's, neither could ever receive anything from the other, even when the names differed.
Git refused to combine two lists of folders that began separately. That's fixed.

The list of folders is now a SQLite file, and a random ID identifies each folder.
If both people chose the same name, the page shows both folders, says that they are separate, and lets each person open either.
Files still has no way to rename or forget a folder.

Opening one of a teammate's folders used to hide the rest of theirs. That's fixed too.
So is a worse problem: bringing in a change could silently replace a file that the person's own Git settings ignore.
Files now stops and names the file.

A developer's own Git settings could also break Small Sea.
Someone who ignores `*.db` files saw "Internal Server Error" as soon as they typed their name.
Small Sea's Git commands no longer read those settings, except that Files still asks which files the person ignores.

Still to do or find out:

- **Leave the four clicks alone for now.**
  The writer clicks Publish and Push; the reader clicks Check For Updates and Merge Changes.
  `ssc-files watch` does the writer's half, and never merges a teammate's work.
- **Find out whether each person can tell** that something is waiting for them, whose turn it is, and when they are finished.
- The page looks for new folders when it loads or when asked, and doesn't notice one that arrives later.
- It says "niche" and "checkout" in some places and "folder" in others. Choose after the rehearsal shows which words confuse people.
- **Publish leaves out files that the person's own Git settings ignore, and doesn't say so.**
  Ignoring those settings would share clutter such as `.DS_Store`. Decide after the rehearsal.
- If the list of folders includes work by someone since removed from the team, a newcomer may have to accept it first, and this page doesn't offer that yet.
- **Seeing a folder in a teammate's list doesn't mean that they have a copy.**
  Carol shares `recipes`, and Alice takes in Carol's list without opening the folder.
  Bob's page says that both shared it, tries Alice first and fails, though Carol has it.
  It takes three people, so it can wait. One fix is a button for each teammate, since only trying shows who has a copy.
- **Ask before passing on the deletion of everything.**
  Only `ssc-files watch` pauses when every file has disappeared. Publish and Merge Changes should ask too, as Unison does.
  Decide after the rehearsal.

### Show what a merge would do

**Built.** As [Unison](../packages/ssc-files/NOTES.md#unison) does, the page lists every file that would change, and how, before the person clicks Merge Changes.
See [the spec](../packages/ssc-files/spec.md#seeing-what-a-merge-would-do).

- The list says "If you merge Alice's version", not "Alice added `soup.txt`", because her version may hold Carol's changes too.
- It warns about conflicts that leave no markers, such as two people changing the same photo.
  Without the warning, Publish would keep one version and nobody would know.
- The merge does only what was listed. If anything has changed since, it stops and shows a new list.
- An unfinished merge stays at the top of the page until the person publishes it.
  Before January 1, checking for updates in the middle of one hid the warning about a photo that both had changed.

Still open:

- **Nobody can choose the teammate's photo.** The page says whose version stays, and offers no way to take the other.
  Git already has one (`git checkout --theirs`), so this needs a button and no merge code of ours.
- The command line has no preview, nor do merges from a person's own other computers.

We left out two of Unison's ideas:

- **Arrows.** Unison makes two copies match in one step. In Files, bringing in Alice's changes doesn't send her yours, and an arrow might suggest that it does.
- **Choosing file by file.** A Git merge records that you took in all of Alice's version, so Git wouldn't offer a skipped file again.

## 3. Connect your storage

**Dropbox sign-in works.** On January 1, 2027 a person on the project started `small-sea` in a new folder and connected a real Dropbox account.
The check passed: writing, reading, and reading as a teammate. Renewing the sign-in without a secret worked too.
The Manager sends the browser to Dropbox and stores the credentials; the Hub swaps the one-time code for them.
See [the Manager's spec](../packages/small-sea-manager/spec.md#cloud-storage-accounts).

**The app's settings** ([Dropbox App Console](https://www.dropbox.com/developers/apps)):

- Scoped access, **App folder**, and a name that people will recognize, since Dropbox shows it to them.
- Allow public clients (PKCE).
- Redirect URIs, each exactly: `http://localhost:8001/cloud-storage/dropbox/done`, and the same with ports 8011 and 8021, which `small-sea` uses when the first are taken.
- Permissions: `files.metadata.read`, `files.content.read`, `files.content.write`, `sharing.read` and `sharing.write`.
  The check used all of them but `files.metadata.read`, which the Hub needs only to finish a file that it, or another device, stopped partway through making.

The app key is `DROPBOX_APP_KEY` in `storage_sign_in.py`. To try another app, set `SMALL_SEA_DROPBOX_APP_KEY` in the environment.
It is the same app as December's trials used.

On January 1, 2027 we asked Dropbox's token service a few questions with December's test app.
It answers a revoked or made-up sign-in with HTTP 400 and `invalid_grant`.
December's own token can't be renewed without the app's secret, so everyone has to sign in again the new way.

Still to do here: R2 on the same screen, and [#321](https://github.com/benjaminy/small-sea-collective/issues/321)'s messages in Files, which sees the Hub's reason but doesn't explain it.

### What the Dropbox rehearsal found

On January 1, 2027, Alice on real Dropbox and Bob on MinIO went through the whole demo on one computer, using only the screens:
a team, an invitation, a shared folder, changes on both sides, a conflict, and Bob's settled version back to Alice.
Both folders ended up the same. A person did Alice's Dropbox sign-in, and a script clicked the rest.

Bob's steps on MinIO took from under a second to 3 seconds. Alice's on Dropbox took much longer:

| Alice's step | Seconds |
| --- | --- |
| Connect the new team | 34 |
| Create an invitation | 31 |
| Complete Bob's acceptance | 21 |
| Add a folder | 16 |
| First push of a folder | 55 |
| A later push | 21 |

Each was timed once. Bob's reads from Alice's Dropbox took 5 to 6 seconds.

- **The page looks dead while it works.** In five of Alice's six slow steps, nothing on the page had changed after 4 seconds.
  A person would click again or reload.
  **Fixed.** The button turns off and the page says "Working…", then after 5 seconds "Still working. Cloud storage can take a minute or more."
  In a real browser over Dropbox, clicking twice made one invitation and one push.
  A push finished after Alice reloaded the page, but the new page didn't say that it was still going.
- **The Hub answers nobody while it waits for Dropbox.** During Alice's pushes it was silent for up to 13 seconds at a time.
  Its request handlers wait for Dropbox without letting other requests run.
  It also caused one real failure: the Manager's wait for team news timed out and logged an error.
  **Fixed for Dropbox.** While a request waits for Dropbox, the Hub answers others.
  Over real Dropbox, on January 1, 2027, we uploaded three small files and asked the Hub a small question every 0.1 seconds, twice with each version.
  The old Hub took up to 8.6 seconds to answer, and the new one at most 0.07. The uploads took 6 to 9 seconds each either way.
  We haven't repeated the whole demo. S3 and R2 can still hold up the Hub.
  Google Drive's requests now go the same way: see [the run with both](#dropbox-and-google-drive-together).
- **A successful push shows a warning.** Until Bob had published something, Alice saw "Couldn't fetch the list of folders from Bob: latest-link.yaml: No peer found…".
  Nothing was wrong: a teammate's storage for Files is unknown until they turn Files on and the news arrives.
  **Fixed.** The page now says so calmly, by name, and keeps the red warning for real failures.
- **A wrong or expired PIN shows "HTTP 500: Internal Server Error".** Anyone can mistype a PIN.
  **Fixed.** The page says which it was. After a wrong PIN they can try again, and after an expired one, "Resend PIN" gets a new one.
  In Files that button used to fail once the PIN had expired.
- **A new file costs several requests.** The Hub makes an empty file, adds it to the index, reads it back and then fills it, one after another.
  That order keeps two devices from overwriting each other, so look for savings with care.

What we set out to build:

In the Manager, a person chooses **Dropbox**, signs in with their browser, and comes back connected.
**Google Drive** works the same way.
The storage adapters existed, but the Manager couldn't sign anyone in to either ([#10](https://github.com/benjaminy/small-sea-collective/issues/10)).
We started with Dropbox because it needs no review to begin.

- **One Small Sea app per provider,** which a person on the project registers.
  Nobody else should need a developer account. The app's public ID ships with the code.
- **No shipped secret does any protecting.** Anyone could extract it.
  Use PKCE, which is made for programs like ours.
  Google still has a secret for desktop programs, and says it "is obviously not treated as a secret".
  But its [rules](https://developers.google.com/identity/protocols/oauth2/policies) say never to commit an app's credentials to a public repository, and make no exception for desktop programs.
  So ours stays in `~/.config/small-sea/providers.toml`, and each computer that connects Google Drive needs it there.
  Google's [page for desktop programs](https://developers.google.com/identity/protocols/oauth2/native-app) calls the secret "optional", both for signing in and for renewing.
  We haven't tried leaving it out. If both work, nobody needs a secret from us. Trying takes one more sign-in by a person, and the two laptops needn't wait for it.
- **Ask for the least.** On Dropbox, only our app's own folder. On Drive, only files that our app made (`drive.file`).
- **Who does what?** The Manager decides which accounts are connected and stores the credentials.
  The exchange with Dropbox is internet traffic, so it goes through the Hub.
- **Check before saying "connected".** Write, read back, and read as a teammate would.
  If something fails, say what to do: sign in again, wait, or free some space ([#321](https://github.com/benjaminy/small-sea-collective/issues/321)).
- **R2 goes in the same screen,** as an extra for people who have it.
  Keep the S3 form for local testing, and check that it works, because #10 says that it broke.

What we read on December 31, 2026:

- Dropbox lets a new app have [up to 500 users](https://docs.dropboxapi.com/dropbox-api/docs/developer-resources/developer-guide). Once 50 have connected, it wants a review within two weeks.
- Google's sign-ins [expire after 7 days](https://support.google.com/cloud/answer/15549945) while an app is in testing, and only the 100 people or fewer that we list can sign in.
  That's enough for the two laptops and the friend, so we leave it in testing.
  `drive.file` is ["non-sensitive"](https://developers.google.com/workspace/drive/api/guides/api-specific-auth), so we expect only a light review when we do publish. We haven't tried.
- Our Drive adapter relies on an older version of Google's interface to notice two computers writing at once. We know of no plan to end it, and it's a risk.

**It will be slow.** In December, publishing one change took about 16 seconds on Dropbox and 7 on Drive.
Say so on the screen while it happens.
Speeding it up is separate work, unless it spoils the demo.

**Not now:**

- **OneDrive** looks possible, but we don't know whether it can stop two computers from overwriting each other, or make a public link from our app's folder.
  An afternoon of probes, like those for Dropbox and Drive, would tell us.
- **iCloud Drive:** we found no way for a program like ours to use it.

### Dropbox and Google Drive together

On January 1, 2027, a script went through a whole demo on one Mac, with Alice on a real Dropbox and Bob on a real Google Drive.
A person did the Google sign-in, and the script did the rest with the screens' own buttons.
They made a team, shared a folder, sent a change each way, and settled a clash in one line of a file.

- A push from Files took 17 to 27 seconds on Google Drive, and 22 to 50 on Dropbox. The first was the slowest on each.
  December's 7 and 16 seconds were for one publication, and a push makes more than one. The screens now say usually 20 to 30 for both, and sometimes a minute.
- While Bob pushed to Google Drive, we asked his Hub a small question every 0.1 seconds. The slowest answer took 0.06 seconds, while the push took 17.
- Google says the sign-in lasts 7 days, so our app is still in testing.

## 4. The guide

**Written on January 1, 2027**, as [`Documentation/first-demo.md`](../Documentation/first-demo.md), one link from the README.
A script followed its steps with two new people on local storage, using the words on the screens.
Nobody has followed it by hand, or on two computers.

Three things got in the way, and are fixed:

- The invited person's first try at Files failed, and sent them to the Manager to register it.
- Typing `~/recipes` as the folder's place made a folder named `~`, inside this repository.
- Files refused the other person's first changes with "missing_authority" when they came before the news of their signing key.
  It now says to wait a minute and try again.

1. Install, and run the command.
2. Say who you are, and connect storage.
3. One person makes a team and invites the other.
4. Make a shared folder, and both open it.
5. Change a file on each side, publish it, and bring in the other person's change.
6. What to do when it doesn't, and how to delete everything.

Say plainly near the top that this is research, that the encryption hasn't been reviewed by a specialist, and that nobody should put anything precious or private in it.

Every command in the guide should be one that a test runs.

## 5. One person, as two people

One person on the project sets up two laptops as two different people, one with a Dropbox account and the other with a Google Drive account, using only the guide.
Claude watches the logs and doesn't help until asked.

Before they start:

- Until this branch is merged, the guide's first command gets a version without this work.
  Use `git clone -b ready-for-a-friend https://github.com/benjaminy/small-sea-collective.git` instead.
- Another Small Sea on the same laptop can stay, because the guide's has its own folder and picks free ports the first time.
  If the other one is running, its pages look the same, so check the address.
- On the Google Drive laptop, put our app's two values in `providers.toml`. The account must be on the app's list of test users.
- If either storage account also holds someone's real Small Sea data, don't delete anything there afterward.

Our guesses, to check afterward:

- The invitation is the worst part. Three codes go back and forth, and it's easy to lose track of whose turn it is.
- Each person types about three PINs, and misses at least one notification.
- Without a notification server, someone thinks it's broken while a Hub waits up to a minute to look.
- The first change takes over a minute to arrive.
- After publishing, someone waits for the other person's folder to change by itself.

**Record each wait, and what the person thinks is happening.**

- Small Sea is working, and they know it.
- Small Sea is working, and they think it's broken.
- Small Sea is waiting for them, and they think it's working.

Faster storage won't fix the third, so watch for it most.

Write down each place where the guide or a screen was wrong, and fix those first.
Shorten the invitation or drop a PIN only if this shows that we should, because both protect something.

## 6. The friend

The same guide on their computer, with someone from the project beside them or on a call, saying as little as possible.
Note where they hesitate, what they expected, what they ask, and the same three kinds of waiting.
Then ask what they'd want to use it for.

We're done when they have shared a folder and we know the three things most worth fixing.

## What we need from a person

- **Put the friend on our Google app's list of test users,** if they use Google Drive, and send them its two values privately.
  Publishing the app can wait until we offer Small Sea to people we don't know.
- **Choose a license.** The repository has none, and a developer may ask what they're allowed to do.
- **Ask the friend** what computer they have, and which storage.
- **Two laptops, a Dropbox account and a Google Drive account** for the rehearsal, and an hour or two.
  Two people sharing one account wouldn't be a fair test.

## Leave for later

Installers and app stores, phones, a second computer for one person, choosing a notification server together ([#314](https://github.com/benjaminy/small-sea-collective/issues/314)), Rendezvous between real people, and Tide Table.

Rendezvous would be a good second demo.
Today only made-up people can run it, but a person made in step 1 may be most of what it needs.
