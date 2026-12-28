"""What Bob's computer makes of several people's reports. See REPORTS.md.

Each case ends with Bob reading Alice's folder. The outcome says what the
provider showed him (true or old), and what his computer did with it:
  fine      true work, and no question
  asks      true work, but Bob gets a question about it
  refuses   true work, treated as an old copy
  caught    old work, and Bob is told that something is wrong
  fooled    old work, and Bob isn't told
"""

import pytest

from Experiments.keys_for_kept_work.model import OldCopy, OneKeyEachListedWithHeads, pack
from Experiments.keys_for_kept_work.reports import AskFirst, Look, LookWithProof, NewerWins
from Experiments.keys_for_kept_work.test_attacks import make_the_laptop_lie, show_plans_1
from Experiments.keys_for_kept_work.test_story import Team

RULES = {"first": OneKeyEachListedWithHeads, "newer wins": NewerWins,
         "look": Look, "look+proof": LookWithProof}
PLANS, RACE = "Alice/plans/head", "Alice/race/head"


def bob_reads(team, folder, shown_true):
    path = f"Alice/{folder}/head"
    try:
        text = team.bob.read("Alice", folder)
    except OldCopy:
        return "refuses" if shown_true else "caught"
    asked = isinstance(team.bob, Look) and team.bob.questions(path)
    if text == {"plans": "plans 2", "race": "agreed, and settled"}[folder]:
        return "asks" if asked else "fine"
    return "caught" if asked else "fooled"


def introduce(team, *inviters):
    for inviter in inviters:
        team.introduce(inviter, team.bob)


def laptop_lies(team):
    first = show_plans_1(team)
    make_the_laptop_lie(team, first)
    if isinstance(team.laptop, LookWithProof):
        team.laptop.proofs[PLANS] = first


def carol_says(team, path, commit):
    team.carol.newest[path] = commit
    if isinstance(team.carol, LookWithProof):  # the best she can do is sign it herself
        team.carol.proofs[path] = team.carol.encrypt(
            path, pack({"upload": "x", "commit": commit}))


# --- the cases ---


def one_liar_and_the_provider(team):
    laptop_lies(team)
    introduce(team, team.laptop)
    return bob_reads(team, "plans", shown_true=False)


def liar_first_then_the_truth(team):
    laptop_lies(team)
    introduce(team, team.laptop, team.carol)
    return bob_reads(team, "plans", shown_true=False)


def the_truth_first_then_a_liar(team):
    laptop_lies(team)
    introduce(team, team.carol, team.laptop)
    return bob_reads(team, "plans", shown_true=False)


def carol_was_only_behind(team):
    old = team.laptop.commits[team.laptop.heads["plans"]]["body"]["parents"][0]
    first = [data for path, data in team.store.seen if path == PLANS][0]
    team.carol.newest[PLANS] = old
    if isinstance(team.carol, LookWithProof):
        team.carol.proofs[PLANS] = first
    introduce(team, team.carol, team.laptop)
    return bob_reads(team, "plans", shown_true=True)


def carols_trick(team):
    """Carol claims that her own commit, built on Alice's, is the newest in Alice's folder."""
    carol_says(team, PLANS, team.carol.heads["plans"])
    introduce(team, team.carol, team.laptop)
    team.bob.fetch("Carol", "plans")  # so Bob holds her commit and can see what it builds on
    return bob_reads(team, "plans", shown_true=True)


def carol_makes_up_a_commit(team):
    carol_says(team, PLANS, "0" * 64)
    introduce(team, team.carol, team.laptop)
    return bob_reads(team, "plans", shown_true=True)


def carol_was_fooled_by_a_losing_upload(team):
    """Carol is honest, but the provider showed her the loser and shows Bob the winner."""
    winner = team.store.now[RACE]
    team.store.now[RACE] = team.lost_head
    team.carol.read("Alice", "race")
    team.store.now[RACE] = winner
    introduce(team, team.carol, team.laptop)
    return bob_reads(team, "race", shown_true=True)


def an_old_message_comes_back(team):
    """Carol reports twice. The provider delivers the older message again, after the newer one."""
    first = show_plans_1(team)
    true = team.carol.newest[PLANS], getattr(team.carol, "proofs", {}).get(PLANS)
    old = team.carol.commits[true[0]]["body"]["parents"][0]
    bob = team.bob
    team.introduce(team.laptop, bob)
    bob.newest.clear()
    if isinstance(bob, Look):
        bob.reports.clear()  # only Carol's reports matter here
    team.carol.learn_records(bob.records)

    def message(commit, proof):
        team.carol.newest[PLANS] = commit
        if proof is not None:
            team.carol.proofs[PLANS] = proof
        return team.carol.seal(bob.card, team.carol.welcome(bob))

    older, newer = message(old, true[1] and first), message(*true)
    for mail in (older, newer, older):
        bob.receive(mail)
    return bob_reads(team, "plans", shown_true=False)


PREDICTED = {  # first, newer wins, look, look+proof. Written before the first run.
    one_liar_and_the_provider: ("fooled",) * 4,
    liar_first_then_the_truth: ("fooled", "caught", "caught", "caught"),
    the_truth_first_then_a_liar: ("caught",) * 4,
    carol_was_only_behind: ("fine",) * 4,
    carols_trick: ("refuses", "refuses", "asks", "fine"),
    carol_makes_up_a_commit: ("refuses", "asks", "asks", "fine"),
    carol_was_fooled_by_a_losing_upload: ("refuses", "asks", "asks", "asks"),
    an_old_message_comes_back: ("fooled", "caught", "caught", "caught"),
}


@pytest.mark.parametrize("case", PREDICTED, ids=lambda c: c.__name__)
def test_case(case):
    got = tuple(case(Team(rule)) for rule in RULES.values())
    print(f"\n   {case.__name__}: {dict(zip(RULES, got))}")
    assert got == PREDICTED[case]


@pytest.mark.parametrize("rule", [Look, LookWithProof])
def test_a_question_waits_for_a_person_only_before_publishing(rule):
    team = Team(rule)
    laptop_lies(team)
    introduce(team, team.laptop, team.carol)
    bob = team.bob
    assert bob.read("Alice", "plans") == "plans 1"
    assert {who for who, _ in bob.questions(PLANS)} == {"carol-laptop"}
    bob.commit("plans", "Bob adds a line")
    with pytest.raises(AskFirst):
        bob.publish("plans")
    bob.commit("notes", "about something else")
    assert bob.publish("notes")[0]  # other folders aren't held up
    bob.settle(PLANS)
    assert bob.publish("plans")[0]


@pytest.mark.parametrize("rule", [Look, LookWithProof])
def test_a_question_goes_away_when_the_folder_answers_it(rule):
    team = Team(rule)
    now = team.store.now[PLANS]
    show_plans_1(team)
    introduce(team, team.carol, team.laptop)
    team.bob.read("Alice", "plans")
    assert team.bob.questions(PLANS)
    team.store.now[PLANS] = now  # the provider catches up
    team.bob.read("Alice", "plans")
    assert not team.bob.questions(PLANS)


def test_cost_of_the_proof():
    sizes = {}
    for name in ("first", "look", "look+proof"):
        team = Team(RULES[name])
        sent = team.store.sent["alice-laptop"]
        team.introduce(team.laptop, team.bob)
        sizes[name] = team.store.sent["alice-laptop"] - sent, len(team.laptop.newest)
    print("\n   bytes to admit Bob, and folders reported:", sizes)
    assert sizes["first"] == sizes["look"] < sizes["look+proof"]
