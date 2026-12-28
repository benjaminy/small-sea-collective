"""Micro tests for the fixed spine-demo-1 policy on hand-built states."""

import itertools
import random

import pytest

from small_sea_manager.spine import encoding, policy

TIME = 1_760_000_000  # the author's claimed time; no check reads it

BASE = "base"
A2, A3, B3, C2 = [encoding.public_key(bytes([i]) * 32) for i in range(10, 14)]


@pytest.fixture
def state():
    return {
        "retired_devices": {},
        "members": {
            "alice": {"member_id": "alice", "name": "Alice"},
            "bob": {"member_id": "bob", "name": "Bob"},
            "carol": {"member_id": "carol", "name": "Carol"},
        },
        "devices": {
            "a": {"device_key": "a", "member_id": "alice", "label": "laptop"},
            "b": {"device_key": "b", "member_id": "bob", "label": "laptop"},
            "b2": {"device_key": "b2", "member_id": "bob", "label": "phone"},
            "c": {"device_key": "c", "member_id": "carol", "label": "laptop"},
        },
        "policy": {"name": "spine-demo-1", "settings": {}},
    }


def add(member, key, label="phone"):
    return {"op": "add_device", "member_id": member, "device_key": key, "label": label}


def event(event_id, parent, signer, payload):
    return {"id": event_id, "body": {
        "parents": [parent], "author": signer, "payload": payload,
    }}


def test_initial_state_decodes_genesis_and_keys_tables():
    data = encoding.make_genesis("00" * 32, [
        {"member_id": "alice", "name": "Alice"},
        {"member_id": "bob", "name": "Bob"},
    ], [
        {"device_key": "aa" * 32, "member_id": "alice", "label": "laptop"},
        {"device_key": "bb" * 32, "member_id": "bob", "label": "phone"},
    ], time=TIME)
    assert policy.initial_state(data) == {
        "retired_devices": {},
        "members": {
            "alice": {"member_id": "alice", "name": "Alice"},
            "bob": {"member_id": "bob", "name": "Bob"},
        },
        "devices": {
            "aa" * 32: {"device_key": "aa" * 32, "member_id": "alice", "label": "laptop"},
            "bb" * 32: {"device_key": "bb" * 32, "member_id": "bob", "label": "phone"},
        },
        "policy": {"name": "spine-demo-1", "settings": {}},
    }
    with pytest.raises(encoding.EncodingError):
        policy.initial_state(data.replace(b'"spine-demo-1"', b'"wrong-policy"'))


def test_add_device_adds_own_row_without_mutating_input(state):
    result, reason = policy.apply_ordinary(state, "a", add("alice", A2, "tablet"))
    assert reason is None
    assert result["devices"][A2] == {
        "device_key": A2, "member_id": "alice", "label": "tablet",
    }
    assert A2 not in state["devices"]
    result["policy"]["settings"]["extra"] = "x"
    assert state["policy"]["settings"] == {}


@pytest.mark.parametrize(("signer", "payload", "reason"), [
    ("a", add("bob", B3), "cannot add a device for another member"),
    ("a", add("alice", "b"), "device key already exists"),
    ("a", {"op": "retire_device", "device_key": "a"}, "cannot retire self"),
    ("a", {"op": "retire_device", "device_key": "b"}, "cannot retire another member's device"),
    ("a", {"op": "retire_device", "device_key": "absent"}, "device is not active"),
    ("a", {"op": "remove_member", "member_id": "alice"}, "cannot remove self"),
    ("a", {"op": "remove_member", "member_id": "dave"}, "member does not exist"),
    ("absent", add("alice", A2), "signer is not a device"),
])
def test_ordinary_refusals(state, signer, payload, reason):
    before = {"members": dict(state["members"]), "devices": dict(state["devices"]), "retired_devices": {},
              "policy": {"name": "spine-demo-1", "settings": {}}}
    assert policy.apply_ordinary(state, signer, payload) == (None, reason)
    assert state == before


def test_adding_the_same_device_again_changes_nothing(state):
    linked, _ = policy.apply_ordinary(state, "b", add("bob", B3))
    assert policy.apply_ordinary(linked, "b2", add("bob", B3)) == (linked, None)
    assert policy.apply_ordinary(linked, "b2", add("bob", B3, "tablet")) == (
        None, "device key already exists")


def test_retired_device_cannot_act_or_rejoin_under_the_same_key(state):
    linked, _ = policy.apply_ordinary(state, "a", add("alice", A2))
    after, reason = policy.apply_ordinary(linked, "a", {"op": "retire_device", "device_key": A2})
    assert reason is None
    assert after["members"] == state["members"]
    assert after["devices"] == state["devices"]
    assert after["retired_devices"] == {A2: linked["devices"][A2]}
    assert policy.apply_ordinary(after, A2, add("alice", A3)) == (None, "signer is not a device")
    assert policy.apply_ordinary(after, "a", add("alice", A2)) == (None, "device key was retired")


def test_remove_member_removes_all_its_devices(state):
    result, reason = policy.apply_ordinary(
        state, "a", {"op": "remove_member", "member_id": "bob"})
    assert reason is None
    assert result["members"] == {
        "alice": {"member_id": "alice", "name": "Alice"},
        "carol": {"member_id": "carol", "name": "Carol"},
    }
    assert sorted(result["devices"]) == ["a", "c"]
    assert sorted(state["devices"]) == ["a", "b", "b2", "c"]


def test_independent_additions_merge(state):
    events = [event("x", BASE, "a", add("alice", A2)),
              event("y", BASE, "c", add("carol", C2))]
    merged, reason = policy.merge(state, events)
    assert reason is None
    assert sorted(merged["devices"]) == sorted(["a", "b", "b2", "c", A2, C2])
    assert sorted(state["devices"]) == ["a", "b", "b2", "c"]


def test_remove_bob_conflicts_with_bob_adding_device(state):
    events = [event("x", BASE, "a", {"op": "remove_member", "member_id": "bob"}),
              event("y", BASE, "b", add("bob", B3))]
    assert policy.merge(state, events) == (None, "some order fails or the orders disagree")


def test_merge_respects_parent_links(state):
    events = [event("x", BASE, "a", add("alice", A2)),
              event("y", "x", A2, add("alice", A3))]
    assert policy.merge(state, events)[1] is None


def additions(count, parent=BASE, first=20):
    """Events that each add a device, all with the same parent."""
    return [event(f"{first + i}", parent, "a", add("alice", encoding.public_key(bytes([first + i]) * 32)))
            for i in range(count)]


def test_merge_takes_in_many_events_that_do_not_touch_each_other(state):
    merged, reason = policy.merge(state, additions(200))
    assert reason is None
    assert len(merged["devices"]) == 204


def test_merge_refuses_a_group_with_too_many_combinations(state):
    # Approvals of one device all touch its row, so they are checked together.
    approvals = [event(str(i), BASE, "a", add("alice", A2)) for i in range(11)]
    assert policy.merge(state, approvals[:10])[1] is None
    assert policy.merge(state, approvals) == (None, policy.TOO_MANY)


def test_a_removed_members_key_may_be_added_again_beside_an_unrelated_event(state):
    # The removal deletes the row that the later addition writes, so the two belong together.
    state, _ = policy.apply_ordinary(state, "b", add("bob", B3))
    remove = event("x", BASE, "a", {"op": "remove_member", "member_id": "bob"})
    again = event("y", "x", "a", add("alice", B3))
    unrelated = event("z", BASE, "c", add("carol", C2))
    for order in itertools.permutations([remove, again, unrelated]):
        merged, reason = policy.merge(state, list(order))
        assert reason is None
        assert merged["devices"][B3]["member_id"] == "alice"


def test_a_conflict_is_found_among_many_unrelated_events(state):
    clash = [event("x", BASE, "a", {"op": "remove_member", "member_id": "bob"}),
             event("y", BASE, "b", add("bob", B3))]
    assert policy.merge(state, [*additions(50), *clash]) == (
        None, "some order fails or the orders disagree")


def test_merge_takes_in_a_long_branch_made_while_a_device_was_offline(state):
    branch = additions(100)
    for earlier, later in zip(branch, branch[1:]):
        later["body"]["parents"] = [earlier["id"]]
    merged, reason = policy.merge(state, [*branch, *additions(1, first=150)])
    assert reason is None
    assert len(merged["devices"]) == 105


def _try_every_order(base, events, joined):
    """What merge must agree with: replay the events in full in every allowed order."""
    ids = {e["id"] for e in events}
    before = {e["id"]: ids & {e["body"]["parents"][0], *joined.get(e["body"]["parents"][0], ())} for e in events}
    results = []
    for order in itertools.permutations(events):
        done, state = set(), base
        for e in order:
            if not before[e["id"]] <= done:
                break
            state, reason = policy.apply_ordinary(state, e["body"]["author"], e["body"]["payload"])
            if reason:
                return None
            done.add(e["id"])
        else:
            if state not in results:
                results.append(state)
    return results[0] if len(results) == 1 else None


def test_merge_agrees_with_trying_every_order_on_random_events(state):
    """Every event is valid on its own branch; some build on a join of earlier events,
    and some add a device key that the team already had at the start."""
    for signer, member, key in (("b", "bob", B3), ("c", "carol", C2)):
        state, _ = policy.apply_ordinary(state, signer, add(member, key))
    outcomes = {(merges, join): 0 for merges in (True, False) for join in (True, False)}
    for seed in range(1000):
        rng = random.Random(seed)
        branches, events, joined = [(BASE, state)], [], {}
        while len(events) < 5:
            parent, there = rng.choice(branches)
            signer = rng.choice(sorted(there["devices"]))
            member = there["devices"][signer]["member_id"]
            payload = rng.choice([
                add(member, rng.choice([A2, A3, B3, C2])),
                add(member, rng.choice([A2, A3, B3, C2])),
                add(member, rng.choice([A2, A3, B3, C2]), "tablet"),
                {"op": "retire_device", "device_key": rng.choice(sorted(there["devices"]))},
                {"op": "remove_member", "member_id": rng.choice(["alice", "bob", "carol"])},
                {"op": "remove_member", "member_id": rng.choice(["alice", "bob", "carol"])},
            ])
            after, reason = policy.apply_ordinary(there, signer, payload)
            if reason:
                continue
            events.append(event(f"e{len(events)}", parent, signer, payload))
            branches.append((events[-1]["id"], after))
            together = _try_every_order(state, events, joined) if len(events) in (2, 3) else None
            if together:
                joined[f"j{len(events)}"] = [e["id"] for e in events]
                branches.append((f"j{len(events)}", together))
        rng.shuffle(events)
        expected = _try_every_order(state, events, joined)
        assert policy.merge(state, events, joined)[0] == expected, seed
        on_join = any(e["body"]["parents"][0] in joined for e in events)
        outcomes[expected is not None, on_join] += 1
    assert min(outcomes.values()) >= 20, outcomes
