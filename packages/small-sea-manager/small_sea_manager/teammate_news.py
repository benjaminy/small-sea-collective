"""Tell which of a teammate's Core changes this device may take in without asking its person.

What teammates say about themselves is ordinary news from anyone: where they
keep their files, their keys, their own added devices. So is a new teammate
and their first roles, if whoever signed that is in automatic mode on Core.
A removal, a change to someone's role, a decision by a proposal-only teammate,
or decisions that conflict wait for a person.

What counts is who signed a decision, not whose copy of Core it came in.
"""

import contextlib
import logging
import re
import sqlite3
from dataclasses import dataclass, replace

from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from small_sea_manager.berth_authority import Standing
from small_sea_manager.constitution_projection import check_event, decode_certificate, mode_changes, store_and_project
from small_sea_manager.own_devices import _database
from small_sea_manager.spine import bootstrap, encoding
from wrasse_trust.events import decode_event
from wrasse_trust.identity import CertType

_LOG = logging.getLogger(__name__)
_ORDINARY_OPS = {"add_device", "replace_encryption_key"}


@dataclass(frozen=True)
class Change:
    """One thing for a person to look at.

    kind is 'removal', 'admission', 'role', 'device_removal', 'disagreement'
    or 'unknown'. Among the choices of a disagreement it can also be
    'add_device' or 'replace_encryption_key'.
    """
    kind: str
    by: bytes | None = None      # the teammate who signed it, if this device knows the key
    about: bytes | None = None   # the teammate it concerns
    berth: bytes | None = None   # the app that a role is for
    detail: str | None = None    # the new mode, or the computer's label
    takes_effect: bool = True    # False if this device could record it but not act on it
    choices: tuple = ()          # for a disagreement, the newest decision on each side


def can_accept(changes) -> bool:
    """Whether agreeing to these changes does what they say, so that a page may offer it.

    Taking in a disagreement would keep every side of it, and the Manager has
    no way yet to settle one. Nobody can judge a kind of change they can't read.
    A role change that this device can't act on, such as one that leaves nobody
    with a say, would leave it unsure of whose work to trust. A removal that it
    can't act on does no harm, and accepting it lets the person's other news in.
    """
    return not any(
        change.kind in ("disagreement", "unknown") or (change.kind == "role" and not change.takes_effect)
        for change in changes)


def review(conn, origin, repo, heads, authority):
    """Say what in each of these fetched Core commits waits for a person.

    Returns {head: [Change]} in the order given. An empty list means that all
    of it is ordinary news, or that this device already has it. Commits are
    compared with each other as well as with what this device holds, so that
    which of two conflicting decisions is taken in never depends on their order.
    A commit that fails a check is left out, with a warning in the log.

    conn is open on this device's own Core. authority(conn) returns the
    authority view of a Core (or None), its Core berth, and the teammate that
    each device key belongs to, including anyone since removed.
    """
    stored, found = {}, {}
    for head in heads:
        try:
            stored[head] = _read(repo, head)
            found[head] = _waiting(conn, origin, stored[head], authority, repo)
        except Exception as exc:
            _LOG.warning("Ignored the Core in %s: %s", head[:12], exc)
            stored.pop(head, None)
    for first in stored if len(stored) > 1 else ():
        with _with_stored(conn, origin, stored[first]) as after_first:
            for head in stored:
                if head != first:
                    found[head] = _add_conflicts(
                        found[head], after_first, origin, stored[head], authority, repo)
    return found


def _add_conflicts(alone, after_other, origin, stored, authority, repo):
    """Add what waits only because another fetched Core says something different."""
    try:
        later = _waiting(after_other, origin, stored, authority, repo)
    except Exception as exc:
        _LOG.warning("Two fetched Cores don't fit together: %s", exc)
        return list(dict.fromkeys([*alone, Change("disagreement")]))
    extra = []
    for change in later:
        # A removal that works by itself, but not beside another one.
        if change.kind == "removal" and replace(change, takes_effect=True) in alone and not change.takes_effect:
            extra.append(Change("disagreement", choices=(change,)))
        elif change.kind != "removal":
            extra.append(change)
    return list(dict.fromkeys([*alone, *extra]))


def _read(repo, head):
    """The Constitution events and spine rows stored in a Core commit."""
    try:
        with _database(repo, head) as source:
            events = source.execute("SELECT event_id, encoded FROM constitution_event").fetchall()
            spine = source.execute("SELECT object_id, kind, encoded FROM spine_object").fetchall()
    except sqlite3.DatabaseError as exc:
        raise ValueError("The stored Core is not a readable database") from exc
    decoded = {event_id: decode_event(encoded) for event_id, encoded in events}
    for event in decoded.values():
        check_event(event)
    return decoded, spine


@contextlib.contextmanager
def _with_stored(conn, origin, stored):
    """A copy of this Core, in memory, that has also taken in what was stored elsewhere."""
    copy = sqlite3.connect(":memory:", check_same_thread=False)
    conn.connection.driver_connection.backup(copy)
    engine = create_engine("sqlite://", creator=lambda: copy, poolclass=StaticPool)
    try:
        with engine.begin() as after:
            events, spine = stored
            for event in events.values():
                store_and_project(after, event)
            bootstrap.merge_objects(after, origin, spine)
        # Only now, since SQLite can't copy this again while a write is unfinished.
        with engine.begin() as after:
            yield after
    finally:
        engine.dispose()


def _unheard_role(repo, changes):
    """An opposite role that the signer of the newest role may not have known of, or None.

    changes is what mode_changes returned. Each signed role names the Core
    commit that its signer was working from, so what that commit holds is what
    they knew. If this device lacks the commit, it can't tell.
    """
    newest, *older = changes
    opposite = [change for change in older if change.mode != newest.mode]
    if not opposite:
        return None
    try:
        # A teammate wrote this name, and Git must not take it for anything but a commit's.
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", newest.anchor_commit or ""):
            raise ValueError("it names no commit")
        with _database(repo, newest.anchor_commit) as source:
            known = {key for key, in source.execute("SELECT record_id FROM integration_mode_change")}
    except Exception as exc:
        _LOG.info("Can't tell what the signer of a role knew: %s", exc)
        known = set()
    return next((change for change in opposite if change.record_id not in known), None)


def _waiting(conn, origin, stored, authority, repo):
    events, spine = stored
    held_events = set(conn.execute(text("SELECT event_id FROM constitution_event")).scalars())
    events = {key: event for key, event in events.items() if key not in held_events}
    new_modes = {bytes.fromhex(event.payload["record_id"]): event.signer_public_key for event in events.values()
                 if event.event_type == "integration_mode_change"}
    held = bootstrap.objects(conn)
    new = {key: raw for key, _kind, raw in spine if key not in held}
    if not events and not new:
        return []

    # Someone admitted in the same Core may have signed some of it, so judge
    # each signer by what the team looks like with all of it taken in.
    with _with_stored(conn, origin, stored) as after:
        view, core, owners = authority(after)
        recorded = {pair: mode_changes(after, *pair) for pair in {
            _role_pair(event) for event in events.values() if event.event_type == "integration_mode_change"}}
    # A role that someone already has isn't part of their joining any more.
    roles = set(conn.execute(text("SELECT teammate_id, berth_id FROM berth_role")).tuples())
    roles |= set(conn.execute(text("SELECT teammate_id, berth_id FROM integration_mode_change")).tuples())
    waiting = []
    for key, event in events.items():
        by = owners.get(event.signer_public_key)

        def decides(berth):
            return view is not None and by is not None and view.holds(by, berth) is Standing.HELD

        if event.event_type == "teammate_removed":
            waiting.append(Change("removal", by, bytes.fromhex(event.payload["teammate_id"]),
                                  takes_effect=view is not None and key in view.effective_removals))
        elif event.event_type == "key_certificate":
            cert = decode_certificate(event.payload)[0]
            if cert.cert_type == CertType.MEMBERSHIP:
                if not decides(core):
                    try:
                        about = bytes.fromhex(cert.claims.get("teammate_id"))
                    except (TypeError, ValueError):
                        about = None
                    waiting.append(Change("admission", by, about))
            elif cert.cert_type != CertType.DEVICE_LINK:
                waiting.append(Change("unknown", by))
        elif event.event_type == "integration_mode_change":
            teammate, berth = _role_pair(event)
            mode = event.payload["mode"]
            changes = recorded[teammate, berth]
            unheard = _unheard_role(repo, changes)
            if unheard is not None:
                # What is fetched comes first, then what this device already had.
                sides = sorted((changes[0], unheard), key=lambda c: c.record_id not in new_modes)
                waiting.append(Change("disagreement", choices=tuple(
                    Change("role", owners.get(new_modes[c.record_id]) if c.record_id in new_modes
                           else c.author_teammate_id, teammate, berth, c.mode) for c in sides)))
            elif (teammate, berth) in roles or not decides(core):
                # The newest by the clock is the one used, and their clock may be slow.
                used = changes[0]
                in_use = used.mode == mode or used.record_id in new_modes
                waiting.append(Change("role", by, teammate, berth, mode, decides(berth) and in_use))
            roles.add((teammate, berth))
        elif event.event_type != "workhorse_delegation":
            waiting.append(Change("unknown", by))

    everything = held | new
    for raw in new.values():
        body = encoding.decode_object(raw)["body"]
        if body["kind"] == "join" or (body["kind"] == "ordinary" and body["payload"]["op"] in _ORDINARY_OPS):
            continue
        waiting.append(_spine_change(body, everything, owners))
    if new:
        result = bootstrap.checked_view(everything, origin)
        if len(result["heads"]) > 1 and result["join"] is None:
            waiting.append(Change("disagreement", choices=tuple(
                _spine_change(encoding.decode_object(everything[head])["body"], everything, owners)
                for head in result["heads"])))
    return list(dict.fromkeys(waiting))


def _role_pair(event):
    return bytes.fromhex(event.payload["teammate_id"]), bytes.fromhex(event.payload["berth_id"])


def _spine_change(body, objects, owners):
    """Who did what to whose computer, in one spine object."""
    by = owners.get(bytes.fromhex(body["author"])) if "author" in body else None
    payload = body["payload"]
    op = payload.get("op") if body["kind"] == "ordinary" else None
    if op == "add_device":
        return Change(op, by, bytes.fromhex(payload["member_id"]), detail=payload["label"] or None)
    if op == "replace_encryption_key":
        return Change(op, by, by)
    if op != "retire_device":
        return Change("unknown", by)
    for raw in objects.values():
        added = encoding.decode_object(raw)["body"]
        devices = added["devices"] if added["kind"] == "genesis" else [added["payload"]]
        for device in devices:
            if device.get("device_key") == payload["device_key"] and "member_id" in device:
                return Change("device_removal", by, bytes.fromhex(device["member_id"]),
                              detail=device["label"] or None)
    return Change("device_removal", by)
