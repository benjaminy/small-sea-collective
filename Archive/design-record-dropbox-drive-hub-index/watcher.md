# The Hub's watcher reads signals too often

**Observations from December 18, 2026.** Follow-up work is tracked in [#318](https://github.com/benjaminy/small-sea-collective/issues/318).
Found during the Dropbox and Drive work (branch `mass-market-storage-providers`), which left it alone because it doesn't depend on the storage provider.

## What we saw

- On local MinIO (one bob-online run of `Experiments/real_providers/test_two_people.py`), with the watcher interval set to an hour, Bob's Hub ran 84 watcher passes in about 40 seconds.
  An ntfy push started each one.
  Each pass read between 16 and 42 `signals.yaml` files, often the same file several times.
  Bob's Hub read Alice's signals 822 times and its own 708 times.
- On the real Drive and Dropbox (one timed four-device run), the four Hubs spent 600 of their 1,220 seconds of provider calls reading `signals.yaml`: 939 reads, at 0.55 to 0.8 seconds each.
  Passes run one at a time under `watcher_lock` (`small_sea_hub/server.py`), so slow reads delay the next pass too.

Details are in the [real-provider experiment's README](../../Experiments/real_providers/README.md) ("Where a Drive and Dropbox run's time goes", and "A Hub reads signals far more often than its watcher interval suggests").

## Open questions

- Why does one pass read the same file several times?
  One read per watched session is a guess, not checked.
- Should every ntfy push start a full pass, or only a read of the berth the push names?
- Can pushes that arrive during a pass be merged into one following pass?
- Does a Hub need to read its own `signals.yaml` from the provider at all, when it wrote the last version?

## Measuring a fix

The timed two-person run already reports provider calls by Hub, operation and kind of object.
Run it before and after a change, on MinIO for the count of reads and on the real providers for their time.
