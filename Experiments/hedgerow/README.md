# One post travels through three teams

Can people pass a post from team to team by hand, and choose whether to be named beyond their own team?
This tries [the story](../../packages/the-hedgerow/two-arrivals.md) with real Hubs.

`hedgerow.py` is the app, without a screen.
Alice writes in School Parents, Bob and Dee each carry her post into Book Club, and Jo carries Dee's into Gardeners.
`test_hedgerow.py` runs a real Hub process for each of them and for two readers, with MinIO as storage.

```
.venv/bin/python -m pytest -q -s Experiments/hedgerow
```

It needs MinIO and no accounts.
Run it with `-s` to read the cards.

## Findings (December 29, 2026)

**Today's Hub is enough.**
We added nothing to it.
Each card is a file in an ordinary signed commit, and the Hub says which teammate signed it.
Everything earlier on the card is that teammate's word, and the card says so.

**Leaving a name out works, as far as software can make it.**
We tried all four combinations of Alice and Dee taking credit.
Then we searched everything Jo's app published in Gardeners, with Alice and Dee both left out.
We looked for their names, their IDs, two of their keys, both earlier teams' names and IDs, and Bob, and found none of them.
Two choices made that easy:

- Each team has its own Git repository, so nothing from Book Club's history comes along.
- The app sets the author of its commits itself.
  Git would otherwise add the name and email address that this computer uses for other work.

**What still travels:** the post's random ID, how many people passed it on, and the time of Jo's commit to the second.
Anyone who sees two copies can match them.
The README for The Hedgerow asks for coarser dates, and we haven't done that.

**Carrying starts from one arrival.**
The function that makes the outgoing card is given Dee's arrival and nothing else, so it can't fill in a name from Bob's.

**A signature by a teammate isn't enough.**
The Hub accepts a commit if any teammate signed it.
So Bob could publish Dee's signed work as part of his own, and an app that checked only that would say "bob brought this".
The app has to compare the signer with the teammate whose storage it read.
Files and Tide Table don't need this, because there people merge each other's work.
Any app that credits one person does.

**Nobody can tell that Dee made Alice up.**
We knew this, and the test records it.

**The code that gets commits signed is now shared.**
The app first borrowed it from Files, and Tide Table turned out to have its own copy.
It now lives in [`small_sea_client/signing.py`](../../packages/small-sea-client/small_sea_client/signing.py).

## What we haven't tried

Nobody outside the project has seen these cards.
Two computers that belong to one person can't both write here yet: the second would be refused until it merged.
Bob's copying is the only dishonest act we tried with real Hubs.
