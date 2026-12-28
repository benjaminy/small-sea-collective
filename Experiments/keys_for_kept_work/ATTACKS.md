# Attacking the designs

One key for each computer held up as well as the snapshot design did, once a newcomer is also told the newest commit in each folder.
No attack changed anyone's work or made it look like someone else's.
**Every attack that fooled someone showed them real work at the wrong time or in the wrong place.**

These attacks ran on December 28, 2026, and they inform [our recommendation](../../Documentation/crypto/keys-for-kept-work.md).
The attacker is the storage provider, a teammate, or both together.
These are our own attacks on [a small model](README.md), not a security review.

## The designs

- **B** is one key for each computer, and a newcomer gets the list of old keys.
- **B+heads** also tells the newcomer the newest commit that the inviter knows of in each folder.
- **E** is the snapshot design with Sender Keys.

In all three, each computer remembers the newest commit it has seen in each folder.

## Results

"Refused" means that the victim rejected the bytes or couldn't open them.
"Noticed" means that the victim could tell something was missing or old.
"Fooled" means that the victim accepted something misleading and got no warning.

| Attack | B | B+heads | E |
|---|---|---|---|
| Put one folder's upload in another's place | refused | refused | refused |
| Change a byte (300 random tries) | refused | refused | refused |
| Swap two old uploads, for a newcomer | refused | refused | no effect |
| Delete an old upload, for a newcomer | noticed | noticed | no effect |
| A stranger adds work | refused | refused | refused |
| A dropped teammate adds work | refused | refused | refused |
| Carol puts her work in Alice's space | refused | refused | refused |
| Carol uses Alice's key to write as Alice | refused | refused | refused |
| Carol gives Bob a false key for Alice | no effect | no effect | no effect |
| Send a sealed key to the wrong person | refused | refused | refused |
| Show an old copy to someone who saw a newer one | noticed | noticed | noticed |
| Show an old copy to a newcomer | **fooled** | noticed | refused |
| Show a losing upload to someone who saw the winner | noticed | noticed | noticed |
| Show a losing upload to a newcomer | **fooled** | noticed | refused |
| Show a losing upload to someone who saw neither | **fooled** | **fooled** | **fooled** |
| Stop passing on updates | **fooled** | **fooled** | **fooled** |
| The inviter hides newer work from Bob, and the provider is honest | no effect | no effect | **fooled** |
| The inviter hides newer work, and the provider shows Bob the matching old copy | **fooled** | **fooled** | **fooled** |
| Carol presents Alice's old commit as current | **fooled** | **fooled** | **fooled** |
| Carol presents Alice's commit from another folder | **fooled** | **fooled** | **fooled** |

## What this tells us

- **Telling a newcomer the newest commits is cheap and stops two attacks.**
  It costs one short ID for each folder.
- **B lets Bob check the inviter's story, but only if the provider is honest or someone else tells him more.**
  In B, Bob opens the stored uploads for himself, so he finds newer work that the inviter left out.
  In E, he has only the laptop's word for what they hold.
  If the provider works with the inviter and shows a matching old copy, every design fools him.
- **The model silently picks between two reports, and it shouldn't.**
  Suppose Alice's laptop lies about the phone's newest commit, Carol tells the truth, and the provider shows the old copy.
  B+heads and E both keep whichever report came first.
  If Carol's came first, Bob notices.
  If the laptop's came first, he is fooled, although Carol told him the truth.
  A real design has to keep both reports and tell Bob when they conflict.
  [A later experiment](REPORTS.md) tries that.
- **A provider can still make a losing upload look like the winner.**
  It works on any teammate who hasn't yet seen that folder's later work.
  Alice really did write it, so no signature can catch this.
  Encryption can't fix it either.
  Teammates would have to compare what they have seen, which is [issue 265](https://github.com/benjaminy/small-sea-collective/issues/265).
- **Two rules did much of the work, and neither is encryption.**
  Only Alice's computers may write in Alice's space, and a dropped computer's newest upload is refused.
  When I switched those checks off, the dropped teammate fooled every design.
- **The locks depend on the provider.**
  Each one is an extra stored object, and when the provider withheld one, Bob couldn't open the old work.
  Nothing seemed wrong until he tried.
  B without locks has nothing to withhold.
  One false lock also left Bob with half a delivery, but that is a bug in the model and not a cost of locks.

## What this suggests about today's code

I read the code for these and didn't run the attacks against it.

- **A signed commit doesn't name its folder.**
  It names the team, the app's area and a purpose such as `files/content`.
  So Carol could probably present Alice's commit from one Files folder as history in another.
  Alice's words would be real, but the setting would be false.
- **Files may not mention an old copy.**
  Cod Sync has a way to report that a fetched head is older than the one already held.
  Files dropped that report: the newer copy survived, but nobody was told.
  It now warns about a teammate's old copy.
- **The Hub already refuses work in Alice's space that isn't signed by her computers.**

## Predictions

I wrote a prediction for each of the first 19 attacks on each design before running them.
Of those 57, two were wrong, both for E.
I expected a newcomer to notice an old copy, but he couldn't open it at all.
I expected a false key for Alice to be refused, but it was harmless.

The first model didn't check who may write where.
I added those checks after reading what our Hub does, before running any attack.

A teammate's review then led to two more: the inviter and provider working together, and the two conflicting reports.

## What this doesn't show

- Attacks on the encryption itself, on the pairwise messages that carry keys, or on the team's records.
- A newcomer whose inviter doesn't say who has been dropped.
  The model has the inviter pass that on.
- Anything that a specialist would think of and we didn't.
