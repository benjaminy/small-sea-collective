# What each app would ask its Hub

These are guesses made on December 29, 2026, before building anything.
Come back and correct both after Rendezvous works, and again after The Hedgerow does.
Every call carries the app's session token, which already fixes the person, team and app.

## Rendezvous

A *live session* sends one app's bytes from one person to another until an end time.
The Hub never looks inside them.

| The app asks | The Hub answers |
| --- | --- |
| `GET /session/peers` (exists) | The teammates, by name |
| `POST /live` `{to: <teammate>, until}` | An ID, state `offered` |
| `POST /live/{id}/accept` | State `connecting` |
| `POST /live/{id}/send` `{data}` | `sent` or `not_connected`; never "delivered" |
| `POST /live/{id}/receive` | Waits, then returns bytes that arrived, or the session's new state |
| `POST /live/{id}/stop` | State `ended` |
| `GET /live` | Every session that this app has open, both ways |
| `POST /notifications/watch` (exists) | Also wakes when an offer arrives or a session changes |

Each entry in `GET /live`:

- `with`: the teammate, and whether this is the same computer of theirs as before
- `direction`: `outgoing` or `incoming`
- `state`: `offered`, `connecting`, `connected`, `interrupted` or `ended`
- `ended_because`: `stopped_here`, `stopped_there`, `time_ran_out`, `removed` or `answered_elsewhere`
- `until`

**The Hub decides** whose device it is, whether they're still a teammate, when time is up, and when to reconnect.
**The app decides** what a position is, which one is newer, and what to show.
The app author never sees a key, a device certificate or an address.

If the app forgets the end time, the Hub still stops.
If the app crashes, the Hub stops too, since nobody is left to press Stop.
How it can tell is a question for step 2: an app with no call waiting may have crashed, or may only be busy.

## The Hedgerow

With only Jo's word, nothing here is new:

| The app asks | The Hub answers |
| --- | --- |
| `GET /session/info` on both sessions (exists) | The same participant, in two teams |
| Fetch and publish through each session (exists) | Commits |
| `POST /session/verify` on the Gardeners session (exists) | Jo signed this commit |

If the original signatures travel too, two calls are missing:

| The app asks | The Hub answers |
| --- | --- |
| `POST /session/sign_statement` `{purpose, statement}` | A signature by this device for this team, which can't be mistaken for a commit's or any other app's |
| `POST /session/check_statement` `{statement, signature}` | One of the answers below, for this session's team only |

- `by_teammate`, with the teammate
- `by_removed_teammate`, with the teammate
- `unknown_signer`: good signature, but no key that this team knows
- `bad_signature`

The app asks each of its sessions in turn.
A reader who is only in Gardeners gets `unknown_signer` for Alice and Dee.
A reader who is also in School Parents gets `by_teammate` for Alice.

**The Hub decides** whose key it is.
**The app decides** what a carry is, whether its path matches, and how to word a card.

`unknown_signer` is the dangerous answer.
An app author could easily show it as "verified", because the signature is good.

## What they have in common

Both ask the same question of the Hub: which teammate is this key, in this team, as far as you know?
Kept work asks it too.
Both need the answer as a person and never as a key.
So far that is all they share.
Neither needs the other's calls.
