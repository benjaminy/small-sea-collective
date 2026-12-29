# What each app would ask its Hub

The Rendezvous calls exist, and were corrected on December 29, 2026, after two Hubs first talked.
The Hedgerow's work with [Jo's word alone](../Experiments/hedgerow/README.md); the two calls for original signatures are still guesses.
Every call carries the app's session token, which already fixes the person, team and app.

## Rendezvous

A *live session* sends one app's bytes from one person to another until an end time.
The Hub never looks inside them.

| The app asks | The Hub answers |
| --- | --- |
| `GET /session/peers` (exists) | The teammates, by name |
| Open a WebSocket at `/live`, send `{to: <teammate>, until}` | State `offered`, then `connected`, then `ended` |
| Open a WebSocket at `/live`, send `{accept: <id>}` | State `connecting`, then `connected`, then `ended` |
| Send bytes on it | Nothing if sent, or `not_sent` with a reason; never "delivered" |
| Read from it | Bytes that arrived, or the session's new state |
| Close it | The session ends |
| `GET /live` | This app's open sessions, and offers waiting for an answer |
| `POST /notifications/watch` (exists) | Also wakes when an offer arrives or a session changes |

We guessed six separate calls.
One WebSocket replaced them, because holding it open also tells the Hub that the app is alive.

What the Hub says about a session:

- `with`: the teammate's ID
- `direction`: `outgoing` or `incoming`
- `state`: `offered`, `connecting`, `connected`, `interrupted` or `ended`.
- `ended_because`: `stopped_here`, `stopped_there`, `time_ran_out`, `removed`, `answered_elsewhere`, `refused`, `unreachable`, `offer_gone`, or why it couldn't start
- `until`, by the sender's clock, and `seconds_left`, which is the one to show

**The Hub decides** whose device it is, whether they're still a teammate, when time is up, and when to reconnect.
**The app decides** what a position is, which one is newer, and what to show.
The app author never sees a key, a device certificate or an address.

If the app forgets the end time, the Hub still stops.
If the app crashes, its WebSocket closes and the Hub stops too.

## The Hedgerow

With only Jo's word, nothing here is new:

| The app asks | The Hub answers |
| --- | --- |
| `GET /session/info` on both sessions (exists) | The same participant, in two teams |
| Fetch and publish through each session (exists) | Commits |
| `POST /session/verify` on the Gardeners session (exists) | Jo signed this commit |

The app must also check that Jo is the teammate whose storage it read, because the Hub accepts a commit that any teammate signed.

We've [put off](plan.md#4-carry-one-post-across-three-teams) letting the original signatures travel.
If they ever do, two calls are missing:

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
