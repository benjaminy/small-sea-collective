# What happens to work a removed teammate signed?

*Design note, 2026-12-22.*
*Option C is built in the Hub, and the Files web page asks its user. Tide Table and the Files command line do not ask yet.*

Carol removes Alice from the team.
Alice's old work should stay good.
What about work Alice signs the next day?

**Before we built option C, Carol's Hub accepted it and did not tell her that it was new.**
In a local run, Alice signed a record after Carol removed her.
Bob had not heard of the removal, so his app copied the record as usual.
Carol fetched Bob's copy, and her Hub called it authorized work by Alice.
Carol's Hub refuses to read Alice's own storage after the removal, so late work reaches Carol only through someone else.

## Why the Hub cannot simply check

Nothing in a commit proves when it was signed.
Alice sets her own clock.
Git order shows what a commit builds on, not when it was made, and Alice can build on old work.
A commit also names the authority view its signer was using, but [Alice can name an old one](bootstrap-trust.md#b8--decide-about-historical-authorship).

Carol's device does know one useful thing: which commits it saw before it learned of the removal.
Those must have been signed before then.
Any other commit from Alice might be honest work that arrived late, or might not.

## What we already decided

[Step B8](bootstrap-trust.md#b8--decide-about-historical-authorship) of the bootstrap design covers a newcomer who meets work by someone removed before they joined.
Their device pauses and asks.
Accepting covers an exact set of commits, and never Alice's future work.
This note proposes the same rule for people who were already on the team.

Teammates [may legitimately disagree](crypto/README.md#d5-participants-can-legitimately-disagree) about such work, so one person's answer need not bind another.

## The options

| Option | What Carol experiences | Main cost |
| --- | --- | --- |
| **A. Accept everything** (the old behavior) | Nothing; late work looks like old work | Removal does not stop Alice's work from arriving |
| **B. Accept, but flag it** | Whatever each app chooses to show | Every app must handle it well, and one that ignores the flag behaves like A |
| **C. Ask about unseen work** | A question when Alice's unseen work arrives | Honest late work waits, and so does anything built on it |
| **D. Let a current teammate vouch** | Nothing, if Bob has signed a commit on top of Alice's | Bob may not know about the removal when he does it |
| **E. Refuse unseen work** | An error, with no way to proceed | Honest late work is lost, along with anything built on it |

**We suggest trying C first.**
It follows B8 and the project's preference for [asking a person](../architecture.md#human-scale-coordination) when evidence runs out.

## How C could work

1. **The Hub remembers what it has seen.**
   Whenever it judges a commit authorized under the current view, it notes the commit ID and berth in its own local database.
   It already judges every commit an app fetches or publishes, so apps need do nothing new.
2. **After a removal, the Hub consults that list.**
   If Alice's commit is on it, the answer is `authorized`, as now.
   If not, the answer is a new result, `needs_decision`, with Alice's teammate ID.
3. **The app asks its user.**
   It shows what Alice wrote and how it arrived, and Carol can accept it or leave it waiting.
4. **The app tells the Hub which commits Carol accepted.**
   The Hub adds exactly those IDs to its list, so it does not ask again.

The Hub keeps the list because [apps should not have to work out team history themselves](../architecture.md#what-apps-need-to-know-about-teams).
The list is an observation, not a membership decision, so it does not take over the Manager's role.
Carol's answer is about a piece of app work, which is why the app asks the question.

Files and Tide Table already refuse any history that contains a commit whose result is not `authorized`.
They therefore stop at `needs_decision` rather than let the work through.
Files names the source of the history and shows the signer, changed paths and Git patch for each waiting commit.
For a merge it shows what changed from the first parent.
Git marks binary changes without displaying the contents.
Files keeps the commit IDs on the server and accepts only the latest review for that folder and session.
The Hub checks that every ID still awaits a decision in that session.
After a restart, Carol can repeat the operation to get a fresh review.
Tide Table gives her no way to accept the commits yet.

If the Hub loses its list, it asks again about work it had already seen.
That is annoying, but it does not let anything through.

### What waiting blocks

**The pause can hold up Bob's work as well as Alice's.**
Suppose Bob merges Alice's late commit and then writes ten more.
Carol cannot take Bob's ten without the history beneath them, so all of Bob's later work in that repository waits for her answer.
Her own work continues.

**Carol cannot take Bob's work and leave out Alice's commit.**
Published history only moves forward.
If she does not want what Alice wrote, she can accept the commit into the history and then undo its changes, or keep waiting and talk to Bob.
The app should say so, because "accept" will otherwise sound like approval.

## Questions this leaves open

- **Must every teammate answer?**
  If Carol accepts Alice's commit and merges it, Dave's Hub will ask him the same question.
  In a small team that may be fine.
  If it is tiresome, D could apply when the person vouching is known to have taken in the removal.
- **What about Carol's other computer?**
  It has its own list, so it may ask her again.
  [A run on December 29](../Experiments/lost_writer/README.md#what-happens-when-alice-removes-bob) showed that this also stops the other computer from finishing a push, if the removed person had changed the list of folders.
  Sharing her answers between her devices would fix that.
- **What does a new device do?**
  Its list is empty, so all of Alice's work is unseen.
  It should ask one question about Alice's whole history, not one for each commit.
- **How much must Carol see to decide?**
  The time the commit arrived and who passed it on may matter more than its contents.

## Left for later

- Putting the commits the remover had seen into the signed removal record, so that the whole team starts from one list.
  The Manager does not know what apps have fetched, and the record would show every teammate how far the remover had got.
- Restoring Carol's ability to read Alice's old work from Alice's own storage.
  **Mostly done, December 29:** removal no longer deletes the key.
  A computer that never had the key still needs another copy.
- Removals that the team disputes.

## What would change our minds

- **Toward A or B:** in realistic use, nearly every question is about honest work and people click "accept" without reading.
- **Toward D:** the same commit makes several teammates answer, one after another.
- **Toward E:** a team removes someone because their computer was stolen, and wants nothing further signed by it.
  This may deserve its own kind of removal.

## What we tested

The forge experiment's late-work case confirms all of these, with three people's separate Hubs and local storage.
The test answers for Carol, since there is no screen.

- Alice's release from before the removal is still `authorized`, even when Carol's forge starts with nothing.
- Alice's late record, arriving through Bob, gets `needs_decision`.
- A commit of Bob's on top of it waits too.
- After Carol accepts that one commit, Bob's work goes through, and the next commit Alice signs still waits.
