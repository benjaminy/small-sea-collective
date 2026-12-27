# Can one copy serve the team?

Bob joins the garden club and clicks **Clone**.
Alice wrote the code.
Carol has kept the full history and Dave has an older copy.
Carol’s laptop is closed.
What is the least the club needs to do for Bob to get started?

[The last experiment](forge-history-recovery-results.md) worked by publishing a new copy and a signed offer for Bob.
That made Carol’s storage useful while her laptop was closed, but she first had to do something specifically for Bob.
Start by seeing how much of that work we can leave out.

**Build a local comparison, then recommend the simplest version you would keep.**
A reasonable answer might be “ask any teammate to share a fresh copy once.”
Say who would be blocked, for how long, and what they could do while waiting.
Do not assume every clone must finish unattended.

## Start with a real repository and four people

Put `forge_reusable_copies_experiment.py` and dated `forge-reusable-copies-results.md` beside this file.
Give commands for individual cases and the whole run.
Keep [the previous driver](forge_history_recovery_experiment.py) as the control.
Reuse its temporary homes, Hubs, local MinIO servers, traffic log, signed commits and checks.
Use fresh teams to prevent one comparison from supplying history to another.

1. Carol creates the club, turns on the forge and admits Alice and Dave.
   Let them exchange Core, routes and keys normally.
   Alice publishes A1 and Dave fetches it.
   Alice publishes A2 on the same chain.
   Carol fetches A2.
   Include a file large enough to make the cost of full copies visible.
2. Admit Bob **after** A2.
   Make sure he has neither commit.
   Use a new chain from Alice to check his route, current key and ability to verify her work.
   Alice publishes A3 on top of A2.
   Have Bob try the old chain and record the missing commit his forge learns.
   Stop using Alice’s computer after publication, leaving her storage available.
3. Keep the harness’s expected IDs and bytes out of Bob’s forge.
   Bob selects Alice and the repository.
   His forge can ask its Hub for peers and use the missing ID from Cod Sync.
   All transfers go through Hubs.
   The Manager handles membership and key distribution.
   Never give Bob a key, route, Git object or database through the harness.

## Compare three ways to help

| Method | What to do | Question |
| --- | --- | --- |
| Existing control | Repeat the earlier per-reader offer with one good keeper | What does Bob gain for the extra upload and offer? |
| Alice shares once | While Alice is still available, publish the full original history through A2 under a fresh prefix | Would one explicit action by the author solve the ordinary case? |
| Any keeper shares once | Let Carol and Dave each publish the history they actually hold | Can Bob finish without asking Alice or choosing a keeper? |

For the last two, try one convention for locating a full snapshot under the publisher’s own storage.
Use a fresh Cod Sync chain whose location depends on the repository, original writer and head.
Leave out the reader ID.
End the location with a number that goes up each time the keeper shares that head again: `copies/{writer}/{repository}/{head}/1`, then `/2`.
Without the number a keeper cannot share the same head twice: Cod Sync finds it already stored and uploads nothing, so someone who joined since the first upload still cannot open it.
A reader tries the numbers in order, skips copies its device cannot open, and stops at the first number that is not there.
The [experimental Core copy](forge_history_recovery_experiment.py) already uses an exact commit ID for lookup.
Start without an offer list, a new database, a server or a new Hub endpoint.
A lookup that misses a later snapshot containing A2 is an acceptable limitation to measure.

A teammate who clicks **Share a copy** publishes the original Git history through their Hub.
Keep their own main and normal publication intact.
Do not invent a new commit containing identical files.
Bob must check the publisher, required commit, original history and signatures before keeping the copy.
Retry Alice directly and confirm A3, then have Alice return and publish A4.
Bob should fetch A4 without either keeper and send a signed device receipt.

## Change one thing at a time

| Case | What changes | What to establish |
| --- | --- | --- |
| Two readers | Carol publishes A2 once after Bob’s key exchange. Dave starts with A1 and Bob starts empty | Both recover from the same stored objects. Count Carol’s uploads and check there was no second publication. |
| Already stored | Carol published A2 before Bob joined. She participates in admission and key exchange but never republishes the snapshot | Can Bob open it? Compare Dave, who was already a teammate. |
| Stale first | Bob tries Dave, who kept A1, before Carol, who kept A2 | An unsuccessful lookup leaves Bob free to try Carol. Reverse the order in another run. |
| Wrong history | Dave puts a commit of his own, with the same files, where A2 belongs | Bob refuses it, keeps nothing from it, and takes Carol's copy. |
| Location without the head | Carol has fetched A3 before she shares, and shares once at each kind of location | Bob asks for A2. Dave cannot reach Alice's storage, so he does not know which commit to ask for. Which location serves them? |
| Laptop closed | Stop driving Carol’s device after sharing, leaving her server up | Can Bob finish without any further action by Carol? |
| Store gone | Stop Carol’s server too. Dave still has only A1 | Preserve Bob’s draft and pins. Show what he can do, then let one person share the needed snapshot and retry. |
| Other keeper | Give Dave A2 as well, then take Carol’s storage away | Can a keeper who did not found the team supply the same history? |

For Two readers, take Alice’s store offline while Dave retrieves Carol’s snapshot.
Dave already belonged to the club when Alice published A2, so he could otherwise fetch it directly.
Restore Alice’s store for the direct retry.

For Already stored, first use a location without the number, to confirm that sharing again uploads nothing.
Do not equate knowing the path with being able to decrypt the bytes.
If Dave can read them and Bob cannot, try a single fresh publication after Bob joins.
Measure its cost and whether it also serves Dave.
Report separately whether one copy serves today’s teammates and whether it survives the next admission.
Do not change readership rules or distribute old message keys to make a case succeed.

If the ordinary author action works, include a harder comparison with Alice unavailable to share.
If both keepers lack the required commit, stop and ask a person.
If a keeper supplies a wrong history, refuse it and try the other.
Do not silently substitute another version or advance Alice’s pin from a keeper’s claim.
A verified copy may still be useful when Alice’s own publication cannot be checked.
Show Bob which one he has.

## What to hand back

- Give a table of successful clones, usable copies, uploads and downloads in bytes, storage requests, people who had to act, and which devices and stores had to stay available.
  Separate initial sharing from each additional reader.
  Check actual object paths and writes before calling a copy reusable.
- Show the shortest transcript for a normal clone and for the case where Bob needs help.
  Keep technical IDs in diagnostics.
  Distinguish a failed check, an unavailable store and an unsuccessful search.
- Keep Bob’s draft and all existing refs intact on refusal.
  Check the exact commits, bytes, signer and subsequent direct fetch on success.
  Unexpected errors fail the run.
  Close all fixtures and keep secrets out of logs.
- Recommend what to remove from the earlier design.
  If a remaining problem is rare and a person can solve it in one step, describe that step before proposing automation.

Keep this first comparison in the forge.
If the result would change the Manager’s Core copy design, name the single Core case worth repeating next.
