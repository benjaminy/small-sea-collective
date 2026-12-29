# When should a computer make a new key?

**Each key should record the removals that its computer knew about when it made the key.**
If the computer has since heard of another, it makes a new key before its next upload.
In this model that caught every removal, including one that came and went while the computer was off.

**It isn't enough by itself.**
A second computer that hasn't heard yet can pass the new key straight to the person who was removed.
So the list of removals has to travel with the key, and a computer should keep back a key that is ahead of its own news.

This experiment ran on December 28, 2026, before we built [the rule](../../Documentation/crypto/keys-for-kept-work.md#what-building-it-added).
It uses real encryption and signatures, but no Hub, network or Git.

## Three rules for noticing a removal

- **Compare members:** make a new key if someone accepted at the last look isn't accepted now.
  Our Manager did this at the time.
- **Remember people:** each key lists the people who were out when it was made.
- **Remember removals:** each key lists the removals themselves.

"Leaks" means that the person who was removed can open the phone's next upload, although the phone knows they are out.

| What happens | Compare members | Remember people | Remember removals |
|---|---|---|---|
| The phone knew Bob, then hears that he is out | safe | safe | safe |
| Bob comes and goes while the phone is off | **leaks** | safe | safe |
| Carol's tablet comes and goes while the phone is off, and Carol stays | **leaks** | safe | safe |
| Bob is removed, returns with a new computer, and is removed again while the phone is off | **leaks** | **leaks** | safe |

Our records give someone who returns a new ID, so "remember people" would be safe if it used those IDs.
Listing the removals doesn't depend on that.

## The leak we hadn't thought of

The plan has a computer send its keys again whenever its list grows, so that Alice's laptop can pass on her phone's newest key.

1. Alice removes Bob on her phone.
   The phone makes a new key and sends it to her laptop.
2. The laptop gets the key before it hears about Bob.
3. Its list has grown, so it sends the new list to everyone it still accepts, including Bob.

Bob can then open what the phone uploads after removing him.
Alice did nothing wrong, and neither computer broke a rule.

**What fixes it:** the phone sends the list of removals along with the key.
The laptop sees one that it hasn't heard of, and keeps the key back until it has.
In the model Bob got nothing, and the laptop could still read the phone's work.

**Who waits:** a newcomer that the laptop invites in the meantime can't open the phone's newest uploads until the laptop hears.

**Later correction, December 29, 2026:** the real code first kept a key back whenever one of its removals wasn't *in force*.
That also shut out people who had nothing to do with a disputed removal.
It now keeps a key back from everyone only if a removal is unheard of, and otherwise only from the people removed.

## The other results

- **A computer that hasn't heard keeps sharing**, as we expected.
- **A removal that arrives during an upload counts from the next upload.**
- **Two removals heard together cost one new key**, and later uploads cost none.

I wrote every expectation into the test before running it, and all of them held.
The first run failed because the model's computers crashed on mail from someone they hadn't heard of yet.

## What this doesn't show

- **A removal that dies with its computer.**
  Suppose the phone sends its new key and sinks before anyone gets the news about Bob.
  The laptop would keep that key back for good, and only a person could decide to release it.
  Sending the news before the key makes this less likely.
- **Carol's computers, or anyone else's, that haven't heard.**
  They still share their own new work with Bob, which no rule can prevent.
- **A removal that is taken back.**
  Today's records don't allow that.
  If they ever do, this rule needs another look.
- **The real Hub and Manager**, which get keys and news by different routes and at different times.

## Run it

It takes about 3 seconds.

```sh
.venv/bin/python -m pytest -q -s Experiments/keys_for_kept_work/test_removals.py
```
