# How to encrypt work that people keep

**Our answer to [#264](https://github.com/benjaminy/small-sea-collective/issues/264), recommended on December 28, 2026, and partly built by December 29.**
Each computer has one lasting key for everything it uploads for a team, and makes a new key when it stops accepting someone.
When it accepts a newcomer, it sends them its old keys.
We used to use Sender Keys, which come from messaging.

**A newcomer can still be shown old work as if it were current.**
The recommendation had a second half: also tell newcomers the newest commits we know about.
We haven't built that.
[Three questions](#settle-these-before-building-the-reports) matter most before we do.

**A stolen computer keeps its access.**
Our records can remove a person, but not one of their computers.
Until they can, whoever has the computer can open the team's new work, and publish as its owner.

We are amateurs at this, and a specialist should review it before real people depend on it.

## Why change

Messaging apps use Sender Keys because each phone opens a message once and then forgets how.
People reopen stored work for years, so our Hub [saved the keys that the design throws away](sender-keys.md#the-hub-keeps-what-the-ratchet-discards).
We kept the machinery and cancelled its main benefit.

It also got in the way.
[When Alice's phone was lost](../../Experiments/lost_writer/README.md), Bob couldn't open a folder that the phone had uploaded last until another of her computers edited and uploaded that folder.
Now he can open it at once.

## The design

1. **Alice's laptop makes a random secret.**
   From it the laptop derives a key for encrypting uploads, and a public label that says which key an upload needs.
2. **It encrypts everything it uploads for the team with that key.**
   It signs each upload with its own identity key, which it never shares.
   The signature covers the team, the app's storage area, the path, the writer and the key's label.
3. **When it stops accepting a person, it makes a new random secret before its next upload.**
   It sends the new secret to each computer that it still accepts, and keeps the old ones.
4. **When it accepts Bob's computer, it sends one sealed message.**
   The message holds all of the laptop's secrets, and those it has from Alice's other computers.
   It also holds the team's signed records, so Bob can check that the laptop is Alice's even if he hasn't heard of it.
5. **Carol's computers do the same when they accept Bob.**
   Until they do, he can't open what they upload.

**Not built:** step 3 for a single computer, and sending the newest signed upload in each folder along with step 4.

Each computer decides for itself whom to send its keys to, and nobody waits for the others.
Step 4 is what saves the lost phone's work: the laptop still has the phone's keys, so it can pass them on.

Bob checks who wrote something by its signature, not by who gave him the key.
Everyone on the team holds the laptop's key, but only the laptop can sign as the laptop.

### What building it added

- **Each key lists the removals that its computer knew about when it made the key.**
  Before each upload, the Hub compares that list with the removals in force now, and makes a new key if they differ.
  Comparing lists of members [misses someone who came and went](../../Experiments/keys_for_kept_work/REMOVALS.md) while the computer was off.
- **The list travels with the key.**
  A computer never sends a key to someone whose removal it lists.
  If it hasn't heard of a removal that the key lists, it sends that key to nobody yet.
- **The Hub traces the signer's key through the team's signed records, back to its first member.**
  A row in a table isn't enough, because a teammate might have put it there.
- **A computer proves that it belongs to someone.**
  A person's ID in the team is a fingerprint of their first key, and a computer that is linked later signs the link too.
  Without that, any teammate could have signed as Alice, or claimed her computer and so made her uploads unreadable.
- **A computer accepts keys that someone left for it before they were removed.**
  Those keys open both earlier and later uploads made with them.
  Opening isn't accepting: if this computer hadn't seen the work before, the Hub holds it back, and Files asks a person.
- **Nobody uploads everything again when someone joins.**
  There is one exception.
  If Alice's removal of Bob comes into dispute, her Manager uploads all of Core once, because he never gets the key she used while he was out.
  Files doesn't do this for folders yet.

### Where the parts come from

| Part | Borrowed from | What we changed |
|---|---|---|
| Random secrets, with a separate derived key for each job | [Keybase](../history-access-prior-art.md#keybase-how-is-the-old-key-locked-inside-the-new-one) | Each computer has its own secrets, because we have no server to keep one team key in order |
| Sending a newcomer the list of old keys | [p2panda](../history-access-prior-art.md#p2panda-where-is-the-line-between-data-and-messages-and-must-everyone-agree) | The list covers one person's computers, not the whole group |
| Encrypting with a lasting key | Our own NoteToSelf encryption | Uploads for a team are signed, because several people hold the key |
| A list of removals in each key | Our own addition | |
| Telling the newcomer the newest commits | Our own addition, not built | |

Keybase locks each old key inside the next one, and we first planned to copy that.
A list does the same job for a few dozen more bytes per key.
It also avoids storing extra objects that a provider could withhold.

## What it promises

- **A storage provider can't read our work.**
  It can see sizes, times, some names, and which uploads share a key.
- **If your computer shows you Alice's work, one of her computers signed it.**
- **When your computer stops accepting someone, they can't open what it encrypts from then on.**
  They may open an upload that was already encrypted when the news arrived.
- **Nobody who could read something loses access because someone else joined or left.**

The stories and micro tests listed [below](#the-evidence) check these with real Hubs and local storage.
They don't show that the design is secure.

## What it doesn't promise

- **A thief can open everything the stolen computer could read.**
  That includes old copies that a provider kept, and new work from any computer that still accepts the stolen one.
  Today that is all of them, unless the team removes its owner, because no one can remove a single computer.
  We accept the first part, and [the Constitution work](https://github.com/benjaminy/small-sea-collective/issues/329) should fix the second.
- **A removed person may still see your new work through someone else.**
  If Carol's computer hasn't heard, it may merge your work and upload it with a key that they have.
- **A newcomer can open uploads that lost a race**, even when the history leaves them out.
  We accept this too.
- **You may be shown an old copy, or a losing upload, as if it were current.**
  A computer notices only if it already knows of something newer.
  [Issue 265](https://github.com/benjaminy/small-sea-collective/issues/265) covers the rest.
- **Nothing here stops a teammate from passing on what they can read.**
- **A lost computer can leave a gap.**
  If it left you no keys, and none of its owner's other computers knew it, you can't tell whose its uploads were.
  You also can't read later uploads that build on them.

## Settle these before building the reports

### 1. When can Bob check what the inviter tells him?

Alice's laptop could lie and tell Bob that an old commit is the newest.
[We tried this](../../Experiments/keys_for_kept_work/ATTACKS.md) in two ways.

- **If the storage provider is honest**, Bob fetches the newer work himself, and the lie does nothing.
- **If the provider helps the liar**, it shows Bob the matching old copy, and he is fooled.

To catch the second lie, Bob needs a true report from someone else, such as Carol.
That isn't enough by itself: his computer also has to keep her report and compare it with the laptop's, which our model doesn't always do.
The design should say so plainly, and should never tell Bob that he is "up to date" on the inviter's word alone.

### 2. What if two people tell Bob different things?

Our model keeps the first report about a folder and silently drops the rest.
When the laptop lied, Carol told the truth and the provider showed the old copy, the order decided the outcome.
If Carol's report came first, Bob noticed.
If the laptop's came first, he was fooled, although Carol had told him the truth.

**That breaks our rule against silently picking a winner, so the real design must not copy it.**
[We compared four rules](../../Experiments/keys_for_kept_work/REPORTS.md) in the model, and suggest this one:

- Bob's computer keeps every report, and who made it.
- A report carries the signed upload that it's about.
  If that wasn't signed by one of Alice's computers, Bob's computer ignores the report.
- A report is a reason to look, not a fact.
  It is answered once Alice's own folder holds the reported commit.
- Until then, his computer tells him who said what.
  For example: "Carol says there's something newer in Alice's folder, but I can't find it there."
- He can still read what he has.
  Before he publishes to that folder, his computer asks him.

In the model, this caught the laptop's lie whichever report came first.
A teammate who was only behind raised no question.
A teammate who made up a report, or claimed that her own commit was the newest in Alice's folder, had no effect.

**It still has limits.**
If everyone Bob hears from is lying, or was shown the same old copy, he is fooled.
A real upload that lost its race also raises a question, and the computer can't say who is right.
We haven't worked out what the question should say, or what Bob should do if asking people doesn't settle it.

### 3. Who gathers the newest commits?

**The Hub can carry the reports and Cod Sync can compare them, so each app would only have to show the question.**
This comes from reading the code on December 28, 2026.
We haven't built it.

Core, Files and the calendar all publish through Cod Sync.
Each chain has one small object, `latest-link.yaml`, that names its newest commit.
The Hub signs and encrypts that object like any other upload, so it is already the signed proof that a report needs.

The Hub can't do the whole job, because **it can't tell which of two uploads is newer.**
If it kept the last one it saw, a provider that showed an old copy would make it forget the newer one.
Telling them apart takes the Git history, which the app has and the Hub doesn't.

| Step | Who does it |
|---|---|
| Fetch Alice's newest link and check its commits | Cod Sync, as today |
| Say "I accept this link as the newest", but not if it's older than what we hold | Cod Sync tells the Hub, in a new call |
| Keep the signed bytes of that link, for each teammate, app area and path | The Hub |
| Send them to Bob with the keys, in the same sealed message | The Hub and Manager |
| Check that one of Alice's computers signed each link, and open it | Bob's Hub |
| After fetching Alice's folder, ask the Hub for reports about it and compare | Cod Sync, in a new call |
| Show the question, and ask before publishing | The app |

When this computer publishes, its own link becomes the newest as soon as the provider accepts it.
A link that lost its race is never recorded.

**The cost looks small.**
A typical link took 904 bytes once signed and encrypted, in one measurement.
A laptop that knows of 100 folders for each of 4 people would send about 360 KB to admit a newcomer.

What this leaves open:

- **A computer can report only what it has fetched.**
  If Alice never opened the calendar on her laptop, the laptop says nothing about it.
  Bob should be told "nobody has reported on this", not that all is well.
- **Teammates could send each other reports at any time, not only when someone joins.**
  That might help with [issue 265](https://github.com/benjaminy/small-sea-collective/issues/265), and it's a separate design.

## Two smaller choices

- **Should the laptop hand over the keys of a phone that is still in use?**
  It always does.
  Bob can then read what the phone uploads next, before the phone itself has accepted him.
  I'd allow it, because both computers belong to Alice and she chose to invite him.
- **What should an invitation carry?**
  Until December 28, 2026, the [invitation token](pairwise-key-delivery.md#the-invitation-token) held the inviter's keys in readable form.
  With lasting keys, anyone who saw such a token could have opened all of the inviter's past uploads, and future ones until the key changed.
  Now it holds only a key to one copy of Core, made for that invitation.
  Alice's lasting keys reach Bob in a sealed message, after his computer has proved which key is his.

## What would change our minds

- **A specialist finds a flaw** in how the parts fit together.
- **An app needs to share only from some point onward.**
  We have decided that a newcomer may read all the kept work, and this design depends on that.
- **An app needs to forget.**
  A chat that disappears should use something else, perhaps a ratchet.
  This design is only for work that people keep.
- **Opening losing uploads turns out to matter.**
  Then look again at [design E](../../Experiments/keys_for_kept_work/README.md), which sends the newcomer a signed snapshot of the history.
  E keeps those uploads closed.
  In return, its cost grows with the history, and Bob must trust the inviter about what the newest uploads hold.

## Where it is in the code

| | What it does |
|---|---|
| [Cuttlefish](../../packages/cuttlefish/cuttlefish/uploads.py) | Encrypts and signs an upload, and opens one |
| [The Hub](../../packages/small-sea-hub/spec.md#encryption-layer) | Chooses the key, traces the signer, and leaves keys for other computers |
| [The Manager](../../packages/small-sea-manager/small_sea_manager/upload_key_delivery.py) | Decides who gets which keys, and finds one that is missing |

Uploads made with Sender Keys can't be opened by today's code.
The old keys stay on disk, and the code that used them is at commit `9fbf7e6`.

### Two problems nearby

Changing the encryption fixes neither of these.

- **Files didn't mention an old copy from a teammate, and now it does.**
  Cod Sync reports when a fetched copy is older than the one already held, and Files used to drop that report.
  Files still says nothing about an old copy of your own uploads, because Cod Sync doesn't check for one there.
- **A signed commit may not name its folder.**
  From reading the code, Carol could present Alice's commit from one folder as history in another.
  We haven't shown this against Files.

## What to do next

1. Build the reports, and try the laptop's lie and Carol's trick on the real code.
2. Let a team remove a single stolen computer.
3. Ask a specialist to review the design.
4. Try it on real storage providers.
   So far it has run only on local storage.

## The evidence

- [What happens in the real code when the writer is lost, or someone is removed](../../Experiments/lost_writer/README.md)
- [Who can pass off an upload as Alice's](../../packages/small-sea-manager/tests/test_uploader_check.py), and [who gets which keys](../../packages/small-sea-manager/tests/test_upload_key_delivery.py), in micro tests
- [What other projects do](../history-access-prior-art.md#a-closer-reading-for-264)
- [The designs compared in a small model](../../Experiments/keys_for_kept_work/README.md)
- [Our attacks on them](../../Experiments/keys_for_kept_work/ATTACKS.md)
- [When a computer should make a new key](../../Experiments/keys_for_kept_work/REMOVALS.md)
- [Ways to handle conflicting reports](../../Experiments/keys_for_kept_work/REPORTS.md)

The model uses real encryption, but has no Hub, network or Git.
The attacks are our own, so passing them doesn't show that the design is secure.
