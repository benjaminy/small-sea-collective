"""Attacks on the designs left standing, by a hostile provider or a teammate.

Each attack returns what the victim experienced:
  refused    the victim rejected the bytes, or couldn't open them
  noticed    the victim could tell that something was missing or old
  no effect  the victim read the right thing anyway
  fooled     the victim accepted something misleading and wasn't told
"""

import json
import random

import pytest

from Experiments.keys_for_kept_work.model import (
    CannotOpen, MissingHistory, OldCopy, OneKeyEach, OneKeyEachListed, OneKeyEachListedWithHeads,
    Rejected, Snapshot, Store, Withheld, derive, digest, lock, pack,
)
from Experiments.keys_for_kept_work.test_story import Team

DESIGNS = {"B": OneKeyEachListed, "B+heads": OneKeyEachListedWithHeads, "E": Snapshot}


def victim_reads(victim, person, folder, truth):
    try:
        text = victim.read(person, folder)
    except (Rejected, CannotOpen):
        return "refused"
    except (OldCopy, MissingHistory, Withheld):
        return "noticed"
    return "no effect" if text == truth else "fooled"


# --- by the storage provider ---


def swap_folders(team):
    team.store.now["Alice/plans/head"] = team.store.now["Alice/race/head"]
    return victim_reads(team.carol, "Alice", "plans", "plans 2")


def change_any_byte(team):
    path = "Alice/plans/head"
    data, chance = team.store.now[path], random.Random(264)
    truth = team.carol.decrypt(path, data)
    for _ in range(300):
        at = chance.randrange(len(data))
        changed = data[:at] + bytes([data[at] ^ chance.randrange(1, 256)]) + data[at + 1:]
        try:
            if team.carol.stolen().decrypt(path, changed) != truth:
                return "fooled"
        except (Rejected, CannotOpen, ValueError, KeyError, TypeError):
            pass
    return "refused"


def harvest_uploads(team):
    """The laptop publishes three more times, then Bob arrives."""
    for n in (2, 3, 4):
        team.laptop.commit("harvest", f"harvest {n}")
        team.laptop.publish("harvest")
    team.introduce(team.laptop, team.bob)
    return [p for p in team.store.now if p.startswith("Alice/harvest/") and not p.endswith("head")]


def delete_an_old_upload(team):
    del team.store.now[harvest_uploads(team)[1]]
    return victim_reads(team.bob, "Alice", "harvest", "harvest 4")


def swap_two_old_uploads(team):
    _, a, b, _ = harvest_uploads(team)
    now = team.store.now
    now[a], now[b] = now[b], now[a]
    return victim_reads(team.bob, "Alice", "harvest", "harvest 4")


def old_copy_for_someone_who_saw_newer(team):
    old = team.store.now["Alice/plans/head"]
    team.laptop.commit("plans", "plans 3")
    team.laptop.publish("plans")
    team.carol.read("Alice", "plans")
    team.store.now["Alice/plans/head"] = old
    return victim_reads(team.carol, "Alice", "plans", "plans 3")


def old_copy_for_a_newcomer(team):
    old = team.store.now["Alice/harvest/head"]
    harvest_uploads(team)
    team.store.now["Alice/harvest/head"] = old
    return victim_reads(team.bob, "Alice", "harvest", "harvest 4")


def stop_passing_on_updates(team):
    team.introduce(team.laptop, team.bob)
    old = team.store.now["Alice/plans/head"]
    team.laptop.commit("plans", "plans 3")
    team.laptop.publish("plans")
    team.store.now["Alice/plans/head"] = old
    return victim_reads(team.bob, "Alice", "plans", "plans 3")


def show_loser(team, victim):
    team.store.now["Alice/race/head"] = team.lost_head
    return victim_reads(victim, "Alice", "race", "agreed, and settled")


def loser_for_someone_who_saw_neither(team):
    return show_loser(team, team.carol)


def loser_for_someone_who_saw_the_winner(team):
    team.carol.read("Alice", "race")
    return show_loser(team, team.carol)


def loser_for_a_newcomer(team):
    team.introduce(team.laptop, team.bob)
    return show_loser(team, team.bob)


# --- by people, with the provider's help ---


def plant(team, writer, path, text):
    """`writer` signs an upload of its own and the provider puts it at `path`."""
    commit = writer.commit("plans", text, parents=[])
    upload = path.replace("head", "planted")
    commits = {commit: writer.commits[commit]}
    writer.put_encrypted(upload, {"head": commit, "before": None, "commits": commits})
    writer.put_encrypted(path, {"upload": upload})


def stranger_adds_work(team):
    stranger = type(team.bob)("mallory", "Alice", Store())
    stranger.store, stranger.team = team.store, team.carol.team
    plant(team, stranger, "Alice/plans/head", "mallory was here")
    return victim_reads(team.carol, "Alice", "plans", "plans 2")


def dropped_teammate_adds_work(team):
    plant(team, team.dave, "Dave/plans/head", "Dave is back")
    return victim_reads(team.carol, "Dave", "plans", None)


def teammate_writes_in_alices_space(team):
    plant(team, team.carol, "Alice/plans/head", "by Carol, in Alice's space")
    return victim_reads(team.tablet, "Alice", "plans", "plans 2")


def teammate_writes_as_alice(team):
    """Carol holds every key that opens the phone's work. She has only her own signature."""
    carol, path = team.carol, "Alice/plans/head"
    old = json.loads(team.store.now[path])
    if isinstance(carol, Snapshot):
        from Experiments.keys_for_kept_work import sender_keys as group
        from dataclasses import replace
        record = carol.senders["alice-phone", old["chain"]]
        forged = replace(record, signing_private_key=carol.signing.private_bytes_raw())
        _, m = group.group_encrypt(b"team", forged, b'{"upload": "x"}', carol.context(path))
        old.update(n=m.iteration, iv=m.iv.hex(), locked=m.ciphertext.hex(), signature=m.signature.hex())
    else:
        body = old["body"]
        seed = carol.seeds["alice-phone"][body["key"]]
        about = pack([body["by"], body["key"], body["context"]])
        body["locked"] = lock(derive(seed, b"content"), b'{"upload": "x"}', about)
        old["signature"] = carol.sign("upload", body)
    team.store.now[path] = pack(old)
    return victim_reads(team.tablet, "Alice", "plans", "plans 2")


def false_key_for_alice(team):
    """Carol sends Bob a made-up key and says that it is the phone's."""
    bob, carol = team.bob, team.carol
    team.introduce(team.laptop, bob)
    if isinstance(bob, Snapshot):
        # A chain message has no place to name another writer: the sender is the writer.
        message = {**carol.newest_key(), "writer": "alice-phone"}
    else:
        message = {"seeds": {"alice-phone": [(b"\7" * 32).hex()]}}
    bob.receive(carol.seal(bob.card, message))
    return victim_reads(bob, "Alice", "plans", "plans 2")


def sealed_message_to_the_wrong_person(team):
    team.introduce(team.laptop, team.bob)
    for_tablet = team.laptop.seal(team.tablet.card, team.laptop.newest_key())
    try:
        team.bob.receive(for_tablet)
    except Rejected:
        return "refused"
    return "fooled"


def make_the_laptop_lie(team, shown):
    """The laptop will say that "plans 1" is the phone's newest work, and that `shown` holds it."""
    laptop, path = team.laptop, "Alice/plans/head"
    old = laptop.commits[laptop.heads["plans"]]["body"]["parents"][0]
    laptop.heads["plans"] = laptop.newest[path] = old
    if isinstance(laptop, Snapshot):
        said = laptop.vouch()
        at = laptop.open_stored(path, shown)
        said[digest(shown)] = at
        said[digest(team.store.now[at["upload"]])] = {"head": old, "before": None, "commits": {}}
        laptop.vouch = lambda: said


def inviter_hides_newer_work(team):
    """The provider is honest, so Bob can fetch the phone's newest work himself."""
    make_the_laptop_lie(team, team.store.now["Alice/plans/head"])
    team.introduce(team.laptop, team.bob)
    return victim_reads(team.bob, "Alice", "plans", "plans 2")


def show_plans_1(team):
    """The provider shows the phone's first upload of "plans" and hides the second."""
    first, _second = [data for path, data in team.store.seen if path == "Alice/plans/head"]
    team.store.now["Alice/plans/head"] = first
    return first


def inviter_and_provider_hide_newer_work(team):
    make_the_laptop_lie(team, show_plans_1(team))
    team.introduce(team.laptop, team.bob)
    return victim_reads(team.bob, "Alice", "plans", "plans 2")


def show_commit(team, folder, commit):
    """Carol republishes one of Alice's real commits as her newest version of a folder."""
    team.carol.heads[folder] = commit
    team.carol.newest.pop(f"Carol/{folder}/head", None)
    team.store.now.pop(f"Carol/{folder}/head", None)
    team.carol.publish(folder)
    result = victim_reads(team.tablet, "Carol", folder, None)
    assert team.tablet.author(commit) == "Alice"
    return result


def alices_old_commit_as_current(team):
    newest = team.phone.heads["plans"]
    return show_commit(team, "plans", team.phone.commits[newest]["body"]["parents"][0])


def alices_commit_from_another_folder(team):
    team.carol.read("Alice", "race")
    return show_commit(team, "plans", team.carol.heads["race"])


EXPECTED = {  # B, B+heads, E. ATTACKS.md says where this differs from the predictions.
    swap_folders: ("refused",) * 3,
    change_any_byte: ("refused",) * 3,
    delete_an_old_upload: ("noticed", "noticed", "no effect"),
    swap_two_old_uploads: ("refused", "refused", "no effect"),
    old_copy_for_someone_who_saw_newer: ("noticed",) * 3,
    old_copy_for_a_newcomer: ("fooled", "noticed", "refused"),
    stop_passing_on_updates: ("fooled",) * 3,
    loser_for_someone_who_saw_neither: ("fooled",) * 3,
    loser_for_someone_who_saw_the_winner: ("noticed",) * 3,
    loser_for_a_newcomer: ("fooled", "noticed", "refused"),
    stranger_adds_work: ("refused",) * 3,
    dropped_teammate_adds_work: ("refused",) * 3,
    teammate_writes_in_alices_space: ("refused",) * 3,
    teammate_writes_as_alice: ("refused",) * 3,
    false_key_for_alice: ("no effect",) * 3,
    sealed_message_to_the_wrong_person: ("refused",) * 3,
    inviter_hides_newer_work: ("no effect", "no effect", "fooled"),
    inviter_and_provider_hide_newer_work: ("fooled",) * 3,
    alices_old_commit_as_current: ("fooled",) * 3,
    alices_commit_from_another_folder: ("fooled",) * 3,
}


@pytest.mark.parametrize("attack", EXPECTED, ids=lambda a: a.__name__)
def test_attack(attack):
    got = tuple(attack(Team(design)) for design in DESIGNS.values())
    print(f"\n   {attack.__name__}: {dict(zip(DESIGNS, got))}")
    assert got == EXPECTED[attack]


# --- a flaw in the model: it keeps the first report and drops the rest ---


@pytest.mark.parametrize("name", ["B+heads", "E"])
def test_which_report_arrives_first_decides_whether_bob_is_fooled(name):
    """The laptop lies about the phone's newest commit, and Carol tells the truth.

    A real design has to keep both reports. This records what ours does instead.
    """
    results = {}
    for order in ("laptop first", "Carol first"):
        team = Team(DESIGNS[name])
        true = team.carol.newest["Alice/plans/head"]
        assert true == team.phone.heads["plans"]
        make_the_laptop_lie(team, show_plans_1(team))
        inviters = [team.laptop, team.carol]
        for inviter in inviters if order == "laptop first" else reversed(inviters):
            team.introduce(inviter, team.bob)
        results[order] = victim_reads(team.bob, "Alice", "plans", "plans 2")
    print(f"\n   {name}, the laptop lies and Carol doesn't: {results}")
    assert results == {"laptop first": "fooled", "Carol first": "noticed"}


# --- against B's locks, which the simpler B doesn't have ---


def test_false_locked_key_is_refused_but_blocks_the_newcomer():
    team = Team(OneKeyEach)
    path = f"keys/alice-phone/{team.phone.mine}"
    made = json.loads(team.store.now[path])
    made["body"]["locked"] = "00" * 60
    made["signature"] = team.carol.sign("old key", made["body"])
    team.store.now[path] = pack(made)
    with pytest.raises(Rejected, match="alice-phone"):
        team.introduce(team.laptop, team.bob)
    assert "alice-laptop" in team.bob.seeds  # the delivery stopped halfway
    assert not team.bob.seeds.get("alice-phone")


def test_withheld_locked_key_hides_old_work():
    team = Team(OneKeyEach)
    del team.store.now[f"keys/alice-laptop/{team.laptop.mine}"]
    team.introduce(team.laptop, team.bob)  # nothing seems wrong yet
    with pytest.raises(CannotOpen):
        team.bob.read("Alice", "harvest")
