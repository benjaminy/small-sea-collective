# Encrypting for the team with Sender Keys

**This is history.**
The project stopped using Sender Keys on December 29, 2026, in favor of [one lasting key for each computer](keys-for-kept-work.md).
Everything below describes the old code, in the words we used then.
The Hub's half of it last ran at `9fbf7e6`, and the chain itself lives on in [a small model](../../Experiments/keys_for_kept_work/sender_keys.py).

Signal built Sender Keys for messages that each phone receives once and then forgets how to decrypt.
Small Sea uses them for stored work that people read again, sometimes years later and on new devices.
To make that possible, our Hub saves the very keys the design exists to discard.

This account describes commit `488cd8c` (December 19, 2026).
It records what the code does, where it came from, and which choices look worth reopening.
It changes nothing.

## Sources

**Signal publishes no Sender Keys specification that we could find.**
The address cited in [the code](../../Experiments/keys_for_kept_work/sender_keys.py), `signal.org/docs/specifications/senderkey/`, returns 404.
[Signal's documentation index](https://signal.org/docs/) doesn't list one either (both checked December 19, 2026).
The citation arrived with the package skeleton (`64367a2`, March 21), before there was any code to cite for.

We compared our code with Signal's own implementation instead:
[libsignal at `8e12b15`](https://github.com/signalapp/libsignal/tree/8e12b1526f34313ca1d5a59dcea355e47caecde8/rust/protocol/src), dated December 18, 2026, in `sender_keys.rs`, `group_cipher.rs`, `protocol.rs`, and `consts.rs`.

For analysis, start with Balbás, Collins, and Gajland, ["WhatsUpp with Sender Keys?"](https://eprint.iacr.org/2023/1385).
Their abstract describes the first formal analysis of the protocol, says it satisfies "a weak notion of security", and proposes improvements called Sender Keys+.
We haven't yet checked whether their model fits our use.

## How it works

Each device has its own chain for each team.
The chain starts from a random key and steps forward once per upload.
Each step produces one message key, and no one can run the chain backward.
A teammate who receives the chain at step 40 can open upload 40 and everything after it, but not upload 39.

Each chain also has its own signing key.
Teammates hold the chain, so any of them could encrypt under it.
Only the device that owns it can sign.

## Compared with libsignal

| | libsignal | Cuttlefish |
| --- | --- | --- |
| Chain step | HMAC-SHA256 with `0x01` for the message key and `0x02` for the next chain key | Same |
| Signing key | New for each chain | Same, using Ed25519 |
| Cipher | AES-256-CBC, with key and IV derived from the message key | AES-256-GCM, with the message key used directly and a random nonce |
| Signature covers | Version, distribution ID, chain ID, iteration, ciphertext | Team, device, chain, iteration, object context, nonce, ciphertext |
| Where the message belongs | Not part of the signed message beyond the distribution ID | Team, berth, and path are authenticated |
| Used message keys | Deleted | Deleted by Cuttlefish, then saved again by the Hub |
| Longest jump ahead | 25,000 steps | No limit |
| Stored message keys | 2,000 per chain | No limit |
| Chains kept per sender | 5 | All, until the sender's teammate is removed |

**Classification.**
The chain and signature design is *adapted* from Signal's.
The match is too close for coincidence, but nothing records which text or code it was written from.
Binding each message to its team, berth, and path is our own addition (`c9a3634`, September 12).
Retaining the keys is also ours.

Our code comment says we use AES-GCM "instead of AES-256-CBC + HMAC-SHA256".
In the libsignal revision we read, the group cipher has no HMAC and relies on the signature.
The comment describes the Double Ratchet's recommended cipher instead.

## The Hub keeps what the ratchet discards

After Cuttlefish decrypts a message, it drops the message key.
The [Hub](../../packages/small-sea-hub/small_sea_hub/crypto.py) then derives the key again and saves it, so the same object can be read later.
It also saves the key for every object it uploads, and Cuttlefish keeps the key for every step a reader skips.

The retention dates from the first working team encryption (`2654efa`, April 5).
An [April plan](../../Archive/branch-plan-note-to-self-shared-device-local-split.md) gives a reason for the sender's half: a newcomer needs keys for older objects.
We found no recorded reason for the reader's half, though the need is easy to see.

This has three consequences.

**Copying a device exposes the past (D4).**
The thief gets every retained message key and can open the matching ciphertext wherever a provider still has it.
A ratchet normally prevents that.
The thief also gets the current chain keys, and so future uploads until each sender rotates.

**Skipped steps become retained keys too.**
A reader that jumps from step 40 to step 60 stores the keys for the steps between.
It may never have fetched those objects, and some may be uploads that lost the race to publish.
[#264](https://github.com/benjaminy/small-sea-collective/issues/264) asks whether the team has shared those.

**The cost grows with every upload.**
All of a chain's retained keys live in one JSON value, and each read or upload rewrites the whole value.
[Earlier notes](../../.IN_PROGRESS/issue-280-newcomer-read/key-state.md) estimate 80 bytes per key.
We haven't measured when this starts to hurt.

## The reason for a one-way chain has changed (D4)

In March, the [Cuttlefish README](../../packages/cuttlefish/README.md) said a team should rotate its sender keys whenever someone joins, "so the new member cannot read pre-join history".
A chain that only runs forward serves that goal well.

In April we reversed the goal.
The README now says rotation is "never used to admit a new party".
D4 says a newcomer should be able to read the history the team still shares.

We kept the mechanism.
So the property we once wanted is now the obstacle:
a newcomer who receives the current step can't open earlier work.
Resends that carry extra keys, invitation tokens that carry whole records, and the experiments' key-recovery helper all work around it.

The chain still does one useful thing.
Alice can give Bob access from a chosen step onward without exposing earlier uploads.
We should find out whether any team needs that for stored work.

The per-chain signature is a separate matter.
It shows which device published an object, which D3 and D4 both need, and it doesn't depend on the ratchet.

## Limits

A single message can make a reader step the chain forward any number of times and store a key at each step.
Cuttlefish checks the signature first, so only a device whose sender key the reader has accepted can do this.
A faulty or hostile teammate's device still could.

We can't simply copy libsignal's numbers.
Its cap of 2,000 stored keys discards the oldest, which for us would mean losing the ability to read old work.

## What we know, and how

| Claim | Evidence |
| --- | --- |
| Cuttlefish alone refuses to open the same message twice | Probe, December 19 |
| Changed headers and contexts are rejected | Micro tests in `packages/cuttlefish/tests/test_group.py`, last present at `32ed4d6` |
| A reader accepts a jump of 30,000 steps | Probe, December 19: it walked the whole distance before decryption was tried |
| The Hub saves used keys | Read in the code |
| A newcomer can't read work from before its key | Micro test `test_delivered_sender_key_cannot_read_a_link_published_before_it`, in the Manager |
| Published analysis of Sender Keys applies to our version | **Unknown** |

## Choices worth reopening

We chose Sender Keys in March because Signal uses them for groups.
[The prior-art note](../history-access-prior-art.md) later found that systems for stored, shared data made a different choice.
None of them ratchets per message over data that members read again.
These are possibilities, not recommendations.

**Keep Sender Keys and say what they give us.**
Treat retained keys as part of the design, with limits, a better storage layout, and an honest statement about stolen devices.
This is the smallest change, and it keeps the machinery whose benefits we mostly cancel.

**Use a new key for each object.**
Keep the signature and drop the chain.
An encrypted index would carry the keys for the history the team still shares.
This gives the most control over what a newcomer can open, including abandoned uploads.
The index then becomes the thing to protect.

**Use one key per period of membership.**
Change it when someone leaves, as Keybase and p2panda's data scheme do.
[NoteToSelf](../../packages/small-sea-hub/small_sea_hub/crypto.py) already works in a similar way.
Newcomers need far fewer keys.
One stolen key opens a whole period, and two administrators working offline may start different periods at once (D1, D5).

**Link each key to the one before.**
In Keyhive, opening one chunk of history yields the keys to the chunks it builds on.
That resembles how Cod Sync already walks backward through links.
It would also make it hard to share recent work without sharing everything before it.

The proposed [lost-publisher experiment](sharing-history.md#compare-ways-to-supply-history) compares the first two approaches and uses the third as a control.
These findings suggest three more questions for it:

- Does any team need to share stored work "from here on" without what came before?
- What should a person be able to make their devices forget?
- If retained keys stay, what does the chain still protect that a random key per object would not?
