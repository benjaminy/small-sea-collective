# Script: Rendezvous between two laptops

One laptop is at home and stays open.
The other is away, on a different network, and reaches the home one over Tailscale.
Storage and notifications run on the home laptop, and they always go over Tailscale.
What changes from round to round is how the live session itself may travel.

We did rounds A to E on December 31, 2026, and [the README has the results](README.md#findings-between-two-laptops).
B2 and the longer session are still to do, and [#331](https://github.com/benjaminy/small-sea-collective/issues/331) says why they matter.

Allow about an hour for all of it.
You can stop after any round.

**Claude can do everything marked "Home".** Then you only type on the laptop that's away.

## Get ready, once

Away:

```
cd ~/Repos/small-sea-collective          # or wherever it is
git switch main && git pull
uv sync --all-packages --all-extras
export PATH="$PWD/.venv/bin:$PATH"
export HOME_MAC=...                      # the home laptop's name in Tailscale; `tailscale status` lists it
ssh $HOME_MAC true && echo ok            # if this fails, turn on Remote Login on the home laptop
```

It needs `uv` and Git, but not Docker or MinIO.
If the two laptops have different account names, write `HOME_MAC=name@laptop`.

On both, check in Tailscale's menu that no exit node is in use.
Otherwise ordinary traffic goes through Tailscale too, and the logs can't tell.
Write down what network the away laptop is on: a café, a phone's hotspot, someone's house.

macOS may ask whether Python can accept incoming connections. Allow it.

## Each round

Every round uses the same five steps. Only the options change.

1. **Home:** start it, with the round's options.

   ```
   export PATH="$PWD/.venv/bin:$PATH"
   caffeinate -is python Experiments/rendezvous/try_it.py start --away bob --ntfy --address "$(tailscale ip -4)" OPTIONS
   ```

   In a second terminal: `python Experiments/rendezvous/try_it.py open alice`

2. **Away:** fetch Bob, and start his Hub.
   `--relay` is only ever for the home laptop, so the relay's key never leaves it.

   ```
   scp $HOME_MAC:Repos/small-sea-collective/Scratch/rendezvous/bob.tar.gz Scratch/
   python Experiments/rendezvous/try_it.py join Scratch/bob.tar.gz OPTIONS-WITHOUT-RELAY-OR-LOOKUP
   ```

   In a second terminal: `python Experiments/rendezvous/try_it.py open bob`

3. **Three times:** at home, `share bob`. Away, when the invitation appears, `see alice`.
   Count the seconds until her position shows, or give up after three minutes.
   Then at home, `stop bob`.
4. **Both:** `quit`, then Ctrl-C where the Hub runs. That deletes the people and copies the logs.
5. **Both:** keep the logs before the next round overwrites them: `mv Scratch/rendezvous Scratch/round-A`

Bob's file holds private keys, so use it only for these made-up people.

## The rounds

| Round | Options | What it tells us | Our guess |
| --- | --- | --- | --- |
| A | none | That the logs notice Tailscale | Under a second, over Tailscale |
| B | `--avoid-tailscale` | Whether two real routers let them connect with nothing extra | It may well fail |
| B2 | `--avoid-tailscale --lookup stun:stun.cloudflare.com:3478` | Whether knowing their public addresses is all that B lacked | Directly over the internet, in about 17 seconds, as in C |
| C | `--avoid-tailscale --relay ~/.config/small-sea/providers.toml` | What a relay adds, and what it hears if they connect directly anyway | If B worked, the same as B. If not, about 11 seconds, over the relay |
| D | C's options and `--relay-only` | That Cloudflare's relay works between two real places | About 11 seconds, over the relay |
| E | `--away alice`, with D's options | That it doesn't matter who brings the relay | About 12 seconds |

B2 needs no account and no key. Like `--relay`, `--lookup` is only for the home laptop: Bob's Hub learns of it from the invitation.
Cloudflare sees both laptops' internet addresses, as in C, D and E.
B2 counts only if both logs say `without a relay, and knows our public address`.

In E, Alice is on the laptop that's away and Bob is at home, so `scp` and `join` use `alice.tar.gz`, and the relay is Bob's.
It has to be D's options, because otherwise a direct connection could hide the answer.

After each round, look in both Hubs' logs:

```
grep "Live session" Scratch/round-*/*-hub.log
```

- `goes over ...` is the path it used. If B, C, D or E says Tailscale, that round doesn't count.
- `a relay has heard from us` means that Cloudflare saw this laptop's internet address, even if the session then went directly.

If the invitation never shows up, the away laptop can't reach storage. That's Tailscale's problem, not the live session's.

## Then, one longer session

Use C's options, and `share bob 40`.
After each step, note what both screens say, and how long until the position is fresh again.

| Away laptop | Our guess |
| --- | --- |
| Turn Wi-Fi off for 10 seconds | Her position gets older, then catches up |
| Turn it off for 2 minutes | "Trying to reconnect" within about 30 seconds, then back within a minute of Wi-Fi returning |
| Close the lid for 5 minutes | The same, from when it opens |
| Move to another network, such as a phone's hotspot | Back within a minute, without Bob accepting again |
| Close the lid, and stop sharing at home while it's closed | He learns that the invitation is gone, usually within 30 seconds of opening it |

Turning Wi-Fi off also cuts Tailscale, so storage and notifications go too. That's what would really happen.
If you're typing at home over `ssh`, that connection drops as well, so run the home side in `tmux`, or let Claude run it.

## Write down

- The away network, and how many of the three tries worked in each round, with the seconds.
- Any guess that was wrong.
- Any moment when a screen said something untrue.

Send the away laptop's logs home: `scp -r Scratch/round-* $HOME_MAC:Repos/small-sea-collective/Scratch/away/` (make that folder first).
They hold no positions, but they do name the home laptop's Tailscale address, where storage and notifications are.
