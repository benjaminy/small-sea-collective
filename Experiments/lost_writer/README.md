# Can Alice's laptop invite Bob after her phone is lost?

**Yes, since the switch to lasting keys.**
Bob reads every folder as soon as his Hub collects the laptop's delivery, including the one that only the phone had uploaded.
[Our account of the design](../../Documentation/crypto/keys-for-kept-work.md) says how, and [an earlier run](#what-happened-before-at-9fbf7e6) shows what he couldn't read before.

This is part of the evidence behind [our recommendation](../../Documentation/crypto/keys-for-kept-work.md) for [issue 264](https://github.com/benjaminy/small-sea-collective/issues/264).
Each computer has its own Hub, Manager and Files in one test process, and storage is local MinIO.

## What should happen

"At once" means after Bob's Hub collects the laptop's delivery, before anyone edits or pushes a folder.
I wrote these expectations on December 28, 2026, before changing the code.
Each line that failed did so for the reason I predicted, and all of them work now.

| What Bob reads at once | With Sender Keys | Now |
|---|---|---|
| Core | works | works |
| The list of folders, last uploaded by the laptop | failed: the laptop's key started too late | works |
| `harvest` and both race folders, last uploaded by the laptop | failed: the laptop's key started too late | works |
| `plans`, last uploaded by the phone | failed: Bob had no key from the phone | works |
| The losing upload in each race folder | failed: the laptop's key started too late | works, which [we accept](../../Documentation/crypto/keys-for-kept-work.md#what-it-doesnt-promise) |

The rest of the story worked before, and still does:

- Nobody uploads any part of a folder for Bob's sake.
- After the laptop edits `plans`, Bob can read every folder.
  That upload carries only the edit, not the whole history.
- The laptop reads Bob's first edit.
- Carol can read everything before and after, including both losing uploads.
- Bob and Carol hold a losing commit only where the history names it.

**This doesn't prove everything.**
The story checks who signed the commits, but nobody in it tries to upload something as somebody else.
[Other micro tests](../../packages/small-sea-manager/tests/test_uploader_check.py) cover that.

## What happened before, at `9fbf7e6`

An earlier version of this story ran on December 28, 2026, and recorded what the code did then.
To run that version, check out `9fbf7e6`.

### What Bob could read

I wrote the prediction column before the first run, and every prediction held.

| What Bob reads | Prediction | Result |
|---|---|---|
| Core | works | works |
| The registry, last uploaded by the laptop | works, and names every folder | works, after the laptop pushes any folder |
| `harvest`, last uploaded by the laptop | works | works, after the laptop pushes any folder |
| `plans`, last uploaded by the phone | Bob fetches the bytes but can't open them | as predicted: "Missing sender key" |
| `plans`, after the laptop edits and pushes it | works, because that push carries the full history | works |
| The losing upload in either race folder | can't be opened, because the laptop gives Bob its key from the current position onward | as predicted |
| The losing commit in Git history | present only where the laptop's resolution names both parents | as predicted |

"Works" means that Bob fetched the folder, decrypted it, had his Hub accept the author of every commit, and merged it.
Bob's first edit then reached the laptop.
Carol, who was there all along, could read everything before and after, including both losing uploads.

### What this told us

- **The gap is folders that the lost computer uploaded last and nobody has edited since.**
  Editing the folder closes the gap, but nothing tells Alice to do that.
- **The laptop leaves such folders alone on purpose.**
  Anyone who doesn't have the laptop's key yet could otherwise lose access to a folder that they can read now.
- **Bob sees no folders at all until the laptop pushes one.**
  That push uploads the laptop's other folders again too.
  From reading the code, `ssc-files watch` pushes without being asked, but only the folder it watches.
- **Bob can check who wrote the phone's old commits without the phone.**
  His Hub accepted them from the signatures and the records in Core.
  It names Alice, not which of her computers.
- **Reading a losing upload and seeing its wording are separate questions.**
  Bob couldn't decrypt either losing upload.
  He still received the discarded wording where the resolution named the losing commit as a parent.
- **The laptop could announce its own storage route after the phone was gone.**
  It had to do that before it could invite anyone.

## What happens when Alice removes Bob?

**Once a computer has heard, Bob can't open anything that it encrypts from then on.**
A computer that hasn't heard goes on sharing with him.
An upload that was already encrypted when the news arrived can still finish, and he can open it.
[A micro test](../../packages/small-sea-hub/tests/test_publication_routes.py) shows that last case.

A [second story](test_removal.py) ran on December 29, 2026, with the same kind of setup.
Alice's laptop is asleep while her phone invites Bob and then removes him.
I wrote down what I expected before each run.

| What happens | Result |
|---|---|
| The phone uploads a folder's bundle, Alice removes Bob, and the phone uploads the link | Bob can't open the link; Carol opens both, though they have different keys |
| The laptop uploads before it hears | Bob can open it |
| The laptop uploads after it hears, though it never knew that Bob had joined | Bob can't open it, and Carol can |
| Carol uploads before she hears, and again after | Bob opens the first and not the second |
| Bob keeps working after his removal | the phone can open his new upload, but asks Alice before taking anything in |
| The phone looks again at what Bob did while on the team | still accepted, without asking |
| The laptop, which heard of Bob only after he was gone, looks in his storage | it can open what he uploaded before and after his removal, but asks Alice about both |

This story can't show whether a computer that knows Bob, but hasn't heard that he is out, would pass him a new key.
[A micro test](../../packages/small-sea-manager/tests/test_upload_key_delivery.py) shows that it doesn't.

**Three things I hadn't expected:**

- **At first, Alice's laptop couldn't open anything in Bob's own storage, though her phone could.**
  Before he was removed, Bob had left his keys there for the laptop.
  By the time it looked, it knew that he was out, so it refused them.
  Now it takes them: the delivery only has to come from a computer that was his.
  To see the old result, run this story at `ca4de95`.
- **The laptop couldn't finish a push until it had heard who Bob was.**
  He had added a folder to the list that all of Alice's computers share, and the laptop couldn't tell whose signature that was.
  The folder that it was pushing had already gone up.
- **Then it asked Alice about that change, though her phone had already taken it in.**
  Until she answers, the laptop can't finish a push.
  [The design note](../../Documentation/removed-teammate-work.md#questions-this-leaves-open) had predicted the second question, but not that it would hold up her own work.

## What this doesn't show

- Whether a dishonest laptop could mislead Bob about what the phone wrote.
- What happens if the laptop never downloaded the phone's folder.
- Whether Carol could invite Bob after all of Alice's computers are gone.
- How the cost grows, since each folder held only a few small commits.

The key replacement came before both races.
So the losing uploads were encrypted with the same key chain that Bob later received, at positions before his starting point.

## Run it

The two stories take about three minutes together, and need only the `minio` program.

```sh
GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 .venv/bin/python -m pytest -q -s Experiments/lost_writer
```

It prints everything that it recorded.
