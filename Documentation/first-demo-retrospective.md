# Can two people share a folder using only the screens?

[The guide](first-demo.md) · [Issue 336](https://github.com/benjaminy/small-sea-collective/issues/336) · 2027-01-01

**The software can do it. We don't know yet whether people can.**
On January 1, 2027 a script took two new people from nothing to a shared folder on one Mac, with Alice on a real Dropbox and Bob on a real Google Drive.
They made a team, sent a change each way, and settled a conflict, using the buttons on the screens.
A person did only the sign-ins.
Nobody has followed the guide by hand, or on two computers.

## What the first rehearsal taught us

On December 31, 2026 the same demo was impossible from the screens, though the micro tests for each part passed.
The tests had been doing by hand what no screen offered.

- Nothing gave Files any storage, or told teammates where it was.
- Nobody took in a teammate's changes to the team, so Alice never learned where Bob kept his files.
- A person who reloaded the page in the middle of an invitation lost their place.
- A developer's own Git settings could break Small Sea. Someone who ignored `*.db` files couldn't create a person.
- Commits that Small Sea made could carry the person's own Git name and email address to teammates.

We fixed these.
**Rehearsing from empty folders, using only the screens, found what the tests had hidden.**

A page that did nothing visible for 20 seconds looked broken, and people click again when a page looks broken.
Now the button turns off and the page says that it is working.

We left some problems alone. They are in [issue 337](https://github.com/benjaminy/small-sea-collective/issues/337).

## How long things take

With Alice on Dropbox and Bob on MinIO, each timed once:

| Alice's step | Seconds |
| --- | --- |
| Connect the new team | 34 |
| Create an invitation | 31 |
| Complete Bob's acceptance | 21 |
| Add a folder | 16 |
| First push of a folder | 55 |
| A later push | 21 |

Bob's steps on MinIO took from under a second to 3 seconds. His reads from Alice's Dropbox took 5 to 6.

With both on real services, a push from Files took 17 to 27 seconds on Google Drive and 22 to 50 on Dropbox.
The first push was the slowest on each.
[December's trials](../Experiments/real_providers/README.md#providers) measured about 7 and 16 seconds for one publication, and a push makes more than one.

**A Hub that waits for storage must still answer others.**
At first the Hub answered nobody during an upload to Dropbox, for up to 13 seconds at a time, and the Manager's wait for team news timed out.
Requests to Dropbox and Google Drive now let others run.
We uploaded three small files to Dropbox and asked the Hub a small question every 0.1 seconds, twice with each version.
The old Hub took up to 8.6 seconds to answer, and the new one at most 0.07.
The uploads took 6 to 9 seconds each either way.
During a 17-second push to Google Drive, the slowest answer took 0.06 seconds.
S3 and R2 can still hold up the Hub.

## Choices about merging

Files lists what a merge would do before the person agrees to it, an idea from [Unison](../packages/ssc-files/NOTES.md#unison).
We left out two others:

- **Arrows.** Unison makes two copies match in one step.
  In Files, bringing in Alice's changes doesn't send her yours, and an arrow might suggest that it does.
- **Choosing file by file.** A Git merge records that you took in all of Alice's version, so Git wouldn't offer a skipped file again.

## Our apps with Dropbox and Google

A person on the project registers one Small Sea app with each service, so nobody else needs a developer account.
No secret that we could ship would protect anything, since anyone could extract it. Both sign-ins use PKCE.
See [the Manager's spec](../packages/small-sea-manager/spec.md#cloud-storage-accounts) for how signing in works.

**Dropbox** ([App Console](https://www.dropbox.com/developers/apps)):

- Scoped access, **App folder**, and a name that people will recognize, since Dropbox shows it to them.
- Allow public clients (PKCE).
- Redirect URIs, each exactly: `http://localhost:8001/cloud-storage/dropbox/done`, and the same with ports 8011 and 8021, which `small-sea` uses when the first are taken.
- Permissions: `files.metadata.read`, `files.content.read`, `files.content.write`, `sharing.read` and `sharing.write`.
- A new app may have [up to 500 users](https://docs.dropboxapi.com/dropbox-api/docs/developer-resources/developer-guide). Once 50 have connected, Dropbox wants a review within two weeks.
- It answers a revoked or made-up sign-in with HTTP 400 and `invalid_grant`. Renewing without a secret works.

**Google Drive:**

- A Desktop app. Google accepted any address on this computer for it, and refused one elsewhere.
- It asks only for `drive.file`, which covers the files that our app makes.
  Google calls that scope ["non-sensitive"](https://developers.google.com/workspace/drive/api/guides/api-specific-auth), so we expect only a light review if we publish the app. We haven't tried.
- The app is in testing. Sign-ins [last seven days](https://support.google.com/cloud/answer/15549945), and only the 100 people or fewer that we list can sign in.
  That is enough for people we know.
- Google's [rules](https://developers.google.com/identity/protocols/oauth2/policies) say never to commit an app's credentials to a public repository, so each computer that connects Google Drive needs them in `~/.config/small-sea/providers.toml`.
  Issue 336 describes a way that might avoid this.
- To notice two computers writing at once, our Drive adapter relies on an older version of Google's interface.
  We know of no plan to end it, and it's a risk.

**Not now:**

- **OneDrive** looks possible. We don't know whether it can stop two computers from overwriting each other, or make a public link from our app's folder.
  An afternoon of probes, like those for Dropbox and Drive, would tell us.
- **iCloud Drive:** we found no way for a program like ours to use it.
