"""Micro tests: people who settle one split the same way have made one decision."""

import itertools
import random

import pytest

from small_sea_manager.spine import encoding, verify, view
from small_sea_manager.spine.device import Device
from test_spine_view import OK, SEEDS, World, add, oid, remove, tables

BOB_OUT = {"alice": ["a"], "carol": ["c", "c2"]}


class Team(World):
    """Alice removes Bob (X) while he adds a device (Y). Alice (R) and both of
    Carol's devices (RC, RD) each keep X and reject Y; Bob (RB) does the opposite."""

    def __init__(self):
        super().__init__()
        self.objects = {"R": self.R}
        for name, signer, keep, reject in (
                ("RC", "c", "X", "Y"), ("RD", "c2", "X", "Y"), ("RB", "b", "Y", "X")):
            self.objects[name] = self.r(
                name, self.proposal([keep], [reject], signer=signer), [self.X, self.Y])


@pytest.fixture
def w():
    return Team()


def event(w, name, signer, parent, payload):
    w.objects[name] = w.event(name, signer, w.id(parent), payload)


def withdraw(w, name, signer, old, new):
    w.objects[name] = w.event(name, signer, w.id(new), {"copies": [w.objects[old].hex()]}, "withdrawal")


def look(w, *names, **choices):
    return w.view(w.P, w.X, w.Y, *[w.objects[n] for n in names], **choices)


def raw_view(w, *names):
    return view.compute_view([w.P, w.X, w.Y, *[w.objects[n] for n in names]], w.g_bytes)


def test_two_identical_settlements_are_one_decision(w):
    v = look(w, "R", "RC")
    assert v["classification"] == "followed" and len(v["heads"]) == 1
    assert v["tables"] == BOB_OUT
    assert v["objects"]["R"] == v["objects"]["RC"] == OK


def test_work_built_on_each_settlement_survives(w):
    event(w, "A2", "a", "R", add("alice", "a2"))
    event(w, "C3", "c", "RC", add("carol", "c3"))
    held = ["R", "RC", "A2", "C3"]
    both = {"alice": ["a", "a2"], "carol": ["c", "c2", "c3"]}
    v = look(w, *held)
    assert (v["classification"], v["tables"]) == ("split awaiting join", both)

    # Every device builds the same join, whatever it heard first or holds besides.
    joins = {view.compute_view(list(order), w.g_bytes)["join"] for order in itertools.permutations(
        [w.P, w.R, *[w.objects[n] for n in held[1:]]])}
    joins.add(raw_view(w, *held, "RD")["join"])
    (join,) = joins
    w.named("J", join)
    w.objects["J"] = join
    event(w, "A3", "a2", "J", add("alice", "a3"))
    v = look(w, *held, "J", "A3", "RD", followed="A3")
    assert (v["classification"], v["heads"]) == ("followed", ["A3"])

    bundle = encoding.make_bundle(w.g, w.id("A3"), [
        w.g_bytes, w.P, *[w.objects[n] for n in ("R", "RC", "A2", "C3", "J", "A3")]])
    assert verify.verify(bundle, w.g)["status"] == "valid"


def test_a_late_identical_settlement_interrupts_nothing(w):
    event(w, "A2", "a", "R", add("alice", "a2"))
    v = look(w, "R", "A2", "RC", followed="A2")
    assert (v["classification"], v["heads"]) == ("followed", ["A2"])


def test_a_later_disagreement_leaves_the_first_decision_standing(w):
    event(w, "noCarol", "a", "R", remove("carol"))
    event(w, "C3", "c", "RC", add("carol", "c3"))
    held = ["R", "RC", "noCarol", "C3"]
    v = look(w, *held)
    assert (v["classification"], v["tables"]) == ("conflict", BOB_OUT)
    # Settling it means deciding only about the two later events, on either parent.
    for name, base in (("S1", "R"), ("S2", "RC")):
        w.objects[name] = w.r(name, w.proposal(["C3"], ["noCarol"], tips=("noCarol", "C3"), base=base),
                              [w.objects["noCarol"], w.objects["C3"]])
    v = look(w, *held, "S1", "S2")
    assert v["classification"] == "followed"
    assert v["tables"] == {"alice": ["a"], "carol": ["c", "c2", "c3"]}


def test_the_same_team_with_a_different_record_is_a_different_decision(w):
    w.objects["both"] = w.r("both", w.proposal(["Y", "X"], [], signer="c"), [w.X, w.Y])
    v = look(w, "R", "both")
    assert (v["classification"], v["heads"]) == ("conflict", ["R", "both"])


def test_refusing_a_settlement_refuses_identical_ones(w):
    v = look(w, "R", "RC", followed="Y", refused=["R"])
    assert v["heads"] == ["X", "Y"]
    assert v["objects"]["RC"] == ("invalid", "refused by this device's owner", [])


def test_withdrawing_leaves_another_persons_identical_settlement(w):
    withdraw(w, "WC", "c", "RC", "RB")
    v = look(w, "R", "RC", "RB", "WC", followed="R")
    assert (v["classification"], v["heads"]) == ("owner must choose", ["R", "WC"])


def test_two_people_can_withdraw_for_the_same_settlement(w):
    withdraw(w, "WC", "c", "RC", "RB")
    withdraw(w, "WA", "a", "R", "RB")
    held = ["R", "RC", "RB", "WC", "WA"]
    v = look(w, *held)
    assert v["classification"] == "followed" and len(v["heads"]) == 1
    # Bob had already built on his settlement, and Alice builds on her withdrawal.
    event(w, "B3", "b", "RB", add("bob", "b3"))
    event(w, "A2", "a", "WA", add("alice", "a2"))
    v = look(w, *held, "B3", "A2")
    assert v["classification"] == "split awaiting join"
    assert v["tables"] == {"alice": ["a", "a2"], "bob": ["b", "b2", "b3"], "carol": ["c", "c2"]}


def test_a_device_can_withdraw_after_someone_else_did(w, tmp_path):
    withdraw(w, "WC", "c", "RC", "RB")
    alice = Device.create(tmp_path / "a.db", SEEDS["a"], w.g_bytes)
    for raw in (w.P, w.X, w.R, w.Y, w.objects["RB"]):
        alice.receive(raw)
    assert alice.followed() == w.id("R")
    alice.receive(w.objects["WC"])
    alice.publish_withdrawal(w.id("R"), w.id("RB"))
    assert alice.view()["classification"] == "followed"
    alice.close()


def test_a_withdrawal_waits_for_the_base_of_the_settlement_it_withdraws(w):
    # Two later settlements of one split, built on Alice's and Carol's identical ones.
    event(w, "noCarol", "a", "R", remove("carol"))
    event(w, "C3", "c", "RC", add("carol", "c3"))
    copies = [w.objects["noCarol"], w.objects["C3"]]
    tips = ("noCarol", "C3")
    old = w.r("old", w.proposal(["noCarol"], ["C3"], tips=tips, base="RC", signer="a"), copies)
    new = w.r("new", w.proposal(["C3"], ["noCarol"], tips=tips, base="R", signer="c"), copies)
    w.objects.update(old=old, new=new)
    withdraw(w, "W", "a", "old", "new")
    assert look(w, "R", "RC", *tips, "new", "W")["objects"]["W"] == OK
    assert look(w, "R", "new", "W")["objects"]["W"][0] == "pending"


def _device(w, tmp_path, name, *raws):
    device = Device.create(tmp_path / f"{name}.db", SEEDS[name], w.g_bytes)
    for raw in raws:
        device.receive(raw)
    return device


@pytest.mark.parametrize("keep_laptop", [False, True])
def test_a_removed_person_can_withdraw_and_the_others_go_on(w, tmp_path, keep_laptop):
    if keep_laptop:  # Remove Bob, but keep the record that the laptop was his.
        w.objects["R"] = w.r("R", w.proposal(["Y", "X"], []), [w.X, w.Y])
    removal = oid(w.objects["R"])
    both = (w.P, w.X, w.Y, w.objects["R"], w.objects["RB"])
    bob = _device(w, tmp_path, "b", w.P, w.Y, w.X)
    kept = bob.publish_reconciliation([w.id("X"), w.id("Y")], [w.id("Y")], [w.id("X")])
    alice = _device(w, tmp_path, "a", *both[:4], kept)
    assert alice.view()["classification"] == "owner must choose"

    bob.receive(w.objects["R"])
    withdrawal = bob.publish_withdrawal(oid(kept), removal)
    alice.receive(withdrawal)
    v = alice.view()
    assert v["classification"] == "followed"
    assert tables(v["acting_state"]) == BOB_OUT
    alice.publish(add("alice", "a2"))

    found = verify.verify(alice.export_bundle(), w.g)
    assert found["status"] == "valid"
    assert any(step["description"].startswith("Bob (device b) withdraws") for step in found["chain"])
    alice.close()
    bob.close()


def test_a_removed_person_can_only_withdraw(w):
    """Their old standing lets them take back their word, and nothing else."""
    withdraw(w, "WB", "b", "RB", "R")
    event(w, "B3", "b", "WB", add("bob", "b3"))
    withdraw(w, "WC", "b", "RC", "RB")
    v = look(w, "R", "RB", "RC", "WB", "B3", "WC")
    assert v["objects"]["WB"] == OK
    assert v["objects"]["B3"][:2] == ("invalid", "signer is not a device")
    assert v["objects"]["WC"][:2] == ("invalid", "only the original signer can withdraw")
    assert v["classification"] == "followed" and v["tables"] == BOB_OUT


def test_a_withdrawal_needs_a_different_decision(w):
    withdraw(w, "W", "c", "RC", "R")
    assert look(w, "R", "RC", "W")["objects"]["W"][:2] == (
        "invalid", "the two decisions are the same")


def test_two_people_who_each_withdraw_for_the_other_must_still_choose(w, tmp_path):
    withdraw(w, "WB", "b", "RB", "R")
    alice = _device(w, tmp_path, "a", w.P, w.X, w.R, w.Y, w.objects["RB"])
    alice.publish_withdrawal(w.id("R"), w.id("RB"))
    alice.receive(w.objects["WB"])
    assert alice.view()["classification"] == "owner must choose"
    alice.accept(w.id("R"))
    alice.refuse(w.id("RB"))
    v = alice.view()
    assert (v["classification"], tables(v["acting_state"])) == ("followed", BOB_OUT)
    alice.close()


def _schedule(seed):
    """Alice's and Carol's devices settle, add devices and exchange at random."""
    rng, w = random.Random(seed), Team()
    signers = {"a": "alice", "c": "carol", "c2": "carol"}
    held = {s: {oid(raw): raw for raw in (w.P, w.X, w.Y)} for s in signers}
    followed, added, settlements = dict.fromkeys(signers), set(), 0

    def look_at(s):
        v = view.compute_view(list(held[s].values()), w.g_bytes, followed[s])
        if v["join"]:
            held[s][oid(v["join"])] = v["join"]
            return look_at(s)
        if v["classification"] == "followed":
            followed[s] = v["heads"][0]
        return v

    for step in range(rng.randint(8, 25)):
        s = rng.choice(list(signers))
        v, act = look_at(s), rng.random()
        raw = None
        if v["classification"] == "conflict" and act < 0.5:
            raw = w.r(f"R{step}", w.proposal(["X"], ["Y"], signer=s), [w.X, w.Y])
            settlements += 1
        elif v["classification"] == "followed" and act < 0.4:
            key = encoding.public_key(rng.randbytes(32))
            added.add(key)
            raw = w.event(f"+{step}", s, v["heads"][0], {
                "op": "add_device", "member_id": signers[s], "device_key": key, "label": ""})
        if raw:
            held[s][oid(raw)] = raw
            followed[s] = oid(raw)
        held[rng.choice(list(signers))].update(held[s])
    for _round in range(3):
        for s, t in itertools.permutations(signers, 2):
            held[t].update(held[s])
            look_at(t)
    assert len({frozenset(objects) for objects in held.values()}) == 1, seed
    if settlements:
        v = look_at("a")
        assert v["classification"] == "followed", seed
        assert "bob" not in v["acting_state"]["members"]
        assert added <= set(v["acting_state"]["devices"])
    return settlements


def test_random_schedules_with_identical_settlements_always_settle():
    counts = [_schedule(seed) for seed in range(25)]
    assert sum(count > 1 for count in counts) >= 10
