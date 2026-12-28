"""State changes for spine-demo-1 and the encrypted delivery experiment."""

from copy import deepcopy

from . import encoding


def initial_state(genesis_bytes: bytes) -> dict:
    """Build keyed tables from a canonically decoded genesis."""
    body = encoding.decode_genesis(genesis_bytes)["body"]
    return {
        "members": {row["member_id"]: dict(row) for row in body["members"]},
        "devices": {row["device_key"]: dict(row) for row in body["devices"]},
        "retired_devices": {},
        "policy": deepcopy(body["policy"]),
    }


def _copy(state: dict) -> dict:
    """An independent copy; rows are flat dicts of strings, so dict() copies them fully."""
    return {
        "members": {key: dict(row) for key, row in state["members"].items()},
        "devices": {key: dict(row) for key, row in state["devices"].items()},
        "retired_devices": {key: dict(row) for key, row in state["retired_devices"].items()},
        "policy": deepcopy(state["policy"]),
    }


def apply_ordinary(state: dict, signer: str, payload: dict) -> tuple[dict | None, str | None]:
    """Return the new state, or (None, reason) when the operation is refused.

    An operation that changes nothing returns the state it was given.
    """
    device = state["devices"].get(signer)
    if device is None:
        return None, "signer is not a device"
    actor = device["member_id"]
    op = payload["op"]
    delivery = state["policy"] == encoding.DELIVERY_POLICY
    if op == "retire_device":
        target = payload["device_key"]
        if target == signer:
            return None, "cannot retire self"
        if target not in state["devices"]:
            return None, "device is not active"
        if state["devices"][target]["member_id"] != actor:
            return None, "cannot retire another member's device"
        result = _copy(state)
        result["retired_devices"][target] = result["devices"].pop(target)
        return result, None
    if op == "add_device":
        if delivery != ("encryption_key" in payload):
            return None, "device address does not match team policy"
        if payload["member_id"] != actor:
            return None, "cannot add a device for another member"
        row = {key: payload[key] for key in ("device_key", "member_id", "label")}
        if delivery:
            row["encryption_key"] = payload["encryption_key"]
        held = state["devices"].get(row["device_key"])
        if held is not None:
            # Two of a member's devices may approve the same request.
            return (state, None) if held == row else (None, "device key already exists")
        if not encoding.public_key_allowed(payload["device_key"]):
            return None, "disallowed device key"
        if payload["device_key"] in state["retired_devices"]:
            return None, "device key was retired"
        result = _copy(state)
        result["devices"][row["device_key"]] = row
        return result, None
    if op == "replace_encryption_key" and delivery:
        if device["encryption_key"] != payload["previous"]:
            return None, "encryption key has already changed"
        if payload["encryption_key"] == payload["previous"]:
            return None, "replacement must change the key"
        result = _copy(state)
        result["devices"][signer]["encryption_key"] = payload["encryption_key"]
        return result, None
    if op == "remove_member":
        target = payload["member_id"]
        if target == actor:
            return None, "cannot remove self"
        if target not in state["members"]:
            return None, "member does not exist"
        result = _copy(state)
        del result["members"][target]
        result["devices"] = {
            key: row for key, row in result["devices"].items()
            if row["member_id"] != target
        }
        return result, None
    return None, "unknown operation"


MERGE_LIMIT = 1024  # combinations of events and states checked for one group
TOO_MANY = "too many combinations to check"


def merge(base_state: dict, events: list[dict], joined=None) -> tuple[dict | None, str | None]:
    """Return the state after the branch events together, or (None, reason).

    The events merge when every order allowed by their parent links applies
    cleanly and all orders reach equal tables.
    joined maps the ID of each join among the branches to the events it covers;
    an event built on a join comes after all of them.

    Events that touch different rows cannot affect one another, so each group
    of events that might is checked by itself. A group that needs more than
    MERGE_LIMIT combinations is refused. Every device must group and count
    alike, or one could accept a join that another refuses.
    Any replacement rule must stay pure, agree with replaying the events in every
    such order, and not depend on how the events are grouped into branches.
    """
    before = _events_before(events, joined or {})
    state = base_state
    for group in _groups(base_state, events):
        state, reason = _merge_group(state, group, before)
        if reason:
            return None, reason
    return state, None


def _events_before(events, joined):
    """Each event's ID -> the IDs of all the events that must come before it."""
    ids = {event["id"] for event in events}
    direct = {}
    for event in events:
        parent = event["body"]["parents"][0]
        direct[event["id"]] = ids & {parent, *joined.get(parent, ())}
    before = {}
    for start in direct:
        waiting = [start]
        while waiting:
            missing = [e for e in direct[waiting[-1]] if e not in before]
            if missing:
                waiting.extend(missing)
            else:
                event_id = waiting.pop()
                before[event_id] = direct[event_id].union(*(before[e] for e in direct[event_id]))
    return before


def _groups(base_state, events):
    """Split the events so that no event writes a row that one in another group uses."""
    members = {}  # device key -> the members it may act for
    for key, row in base_state["devices"].items():
        members.setdefault(key, set()).add(row["member_id"])
    for event in events:
        payload = event["body"]["payload"]
        if payload["op"] == "add_device":
            members.setdefault(payload["device_key"], set()).add(payload["member_id"])

    users, written = {}, set()  # row -> positions of the events that use it; rows some event writes
    for i, event in enumerate(events):
        signer, payload = event["body"]["author"], event["body"]["payload"]
        reads = {("device", signer), *(("member", m) for m in members.get(signer, ()))}
        if payload["op"] == "remove_member":
            # Also deletes the rows of the member's devices.
            changed = {("member", payload["member_id"]),
                       *(("device", key) for key, owners in members.items()
                         if payload["member_id"] in owners)}
        elif payload["op"] == "replace_encryption_key":
            changed = {("device", signer)}
        else:
            changed = {("device", payload["device_key"])}
        written |= changed
        for row in reads | changed:
            users.setdefault(row, []).append(i)

    group_of = list(range(len(events)))  # position -> a position in its group; a group's first points to itself

    def first(i):
        while group_of[i] != i:
            i = group_of[i]
        return i

    for row in written:
        for i in users[row][1:]:
            a, b = first(users[row][0]), first(i)
            group_of[max(a, b)] = min(a, b)
    groups = {}
    for i, event in enumerate(events):
        groups.setdefault(first(i), []).append(event)
    return list(groups.values())


def _merge_group(base_state, events, before):
    """merge for one group.

    Orders that have applied the same events and reached the same state continue
    alike, so each such combination is checked once.
    """
    bit = {event["id"]: 1 << i for i, event in enumerate(events)}
    needs = [sum(bit.get(e, 0) for e in before[event["id"]]) for event in events]

    checked = 1
    level = {0: [base_state]}  # bits of the events applied so far -> the states they can lead to
    for _step in events:
        following = {}
        for applied, states in level.items():
            for i, event in enumerate(events):
                if applied >> i & 1 or needs[i] & ~applied:
                    continue
                reached = following.setdefault(applied | 1 << i, [])
                for state in states:
                    state, reason = apply_ordinary(
                        state, event["body"]["author"], event["body"]["payload"])
                    if reason:
                        return None, "some order fails or the orders disagree"
                    if state not in reached:
                        reached.append(state)
                        checked += 1
                        if checked > MERGE_LIMIT:
                            return None, TOO_MANY
        level = following
    (final_states,) = level.values()
    if len(final_states) != 1:
        return None, "some order fails or the orders disagree"
    return final_states[0], None
