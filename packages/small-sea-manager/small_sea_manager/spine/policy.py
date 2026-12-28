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


TOO_MANY = "more than six events"


def merge(base_state: dict, events: list[dict], joined=None) -> tuple[dict | None, str | None]:
    """Return the state after the branch events together, or (None, reason).

    The events merge when every order allowed by their parent links applies
    cleanly and all orders reach equal tables. More than six events are refused.
    joined maps the ID of each join among the branches to the events it covers;
    an event built on a join comes after all of them.
    Any replacement rule must stay pure, agree with replaying the events in every
    such order, and not depend on how the events are grouped into branches.
    """
    if len(events) > 6:
        return None, TOO_MANY
    by_id = {event["id"]: event for event in events}
    joined = joined or {}
    final_state = None
    found_order = False

    def visit(state, remaining):
        nonlocal final_state, found_order
        if not remaining:
            found_order = True
            if final_state is None:
                final_state = state
            return state == final_state
        for event_id in remaining:
            event = by_id[event_id]
            parent = event["body"]["parents"][0]
            if parent in remaining or not remaining.isdisjoint(joined.get(parent, ())):
                continue
            next_state, reason = apply_ordinary(
                state, event["body"]["author"], event["body"]["payload"]
            )
            if reason or not visit(next_state, remaining - {event_id}):
                return False
        return True

    if not (visit(base_state, set(by_id)) and found_order):
        return None, "some order fails or the orders disagree"
    return final_state, None

