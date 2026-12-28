"""Micro test: computers that exchange Constitutions in random orders end up with the same one."""

import random

import pytest
from sqlalchemy import create_engine, text

from small_sea_manager.spine import bootstrap, encoding

# Two of Alice's computers, which can approve the same request, and one of Bob's.
MEMBERS = ("alice", "alice", "bob")


def _run(seed):
    """Link computers and exchange at random. Return what the settled Constitution contains."""
    rng = random.Random(seed)
    seeds = [rng.randbytes(32) for _ in MEMBERS]
    genesis = encoding.make_genesis(
        "00" * 32, [{"member_id": m, "name": m} for m in sorted(set(MEMBERS))],
        [{"device_key": encoding.public_key(s), "member_id": m, "label": ""}
         for s, m in zip(seeds, MEMBERS)], time=1)
    origin = encoding.decode_object(genesis)["id"]
    engines = [create_engine("sqlite://") for _ in MEMBERS]
    conns = [engine.connect() for engine in engines]
    for conn in conns:
        conn.execute(text("CREATE TABLE spine_object (object_id TEXT PRIMARY KEY, kind TEXT, encoded BLOB)"))
        conn.execute(text("INSERT INTO spine_object VALUES (:id, 'genesis', :raw)"), {"id": origin, "raw": genesis})

    def rows(i):
        return [tuple(row) for row in conns[i].execute(text("SELECT * FROM spine_object"))]

    def exchange(source, target):
        return bootstrap.merge_objects(conns[target], origin, rows(source))

    approvals = []  # (member, device key)
    wanted = rng.randint(2, 12)
    while len(approvals) < wanted or rng.random() < 0.5:
        if len(approvals) < wanted and rng.random() < 0.5:
            i = rng.randrange(len(MEMBERS))
            earlier = [key for member, key in approvals if member == MEMBERS[i]]
            if earlier and rng.random() < 0.5:
                key = rng.choice(earlier)  # Does nothing if this computer already knows it.
            else:
                key = encoding.public_key(rng.randbytes(32))
            bootstrap.add_device(conns[i], origin, MEMBERS[i], seeds[i], key)
            approvals.append((MEMBERS[i], key))
        else:
            exchange(*rng.sample(range(len(MEMBERS)), 2))

    pairs = [(i, j) for i in range(len(MEMBERS)) for j in range(len(MEMBERS)) if i != j]
    for _round in range(6):
        if not sum(exchange(i, j) for i, j in pairs):
            break
    else:
        pytest.fail("the computers never settle")
    assert len({frozenset(rows(i)) for i in range(len(MEMBERS))}) == 1
    devices = bootstrap.linked_view(bootstrap.objects(conns[0]), origin)["acting_state"]["devices"]
    assert {(row["member_id"], key) for key, row in devices.items()} == set(approvals) | {
        (m, encoding.public_key(s)) for m, s in zip(MEMBERS, seeds)}

    held = [encoding.decode_object(raw) for _id, _kind, raw in rows(0)]
    for conn, engine in zip(conns, engines):
        conn.close()
        engine.dispose()
    joins = {obj["id"] for obj in held if obj["body"]["kind"] == "join"}
    added = [obj["body"]["payload"]["device_key"] for obj in held if obj["body"]["kind"] == "ordinary"]
    return {
        "join": bool(joins),
        "event built on a join": any(obj["body"].get("parents", [None])[0] in joins for obj in held),
        "request approved twice": len(added) > len(set(added)),
    }


def test_random_schedules_settle_on_one_constitution():
    found = [_run(seed) for seed in range(60)]
    # The schedules are only worth running if they reach the cases that matter.
    for case in found[0]:
        assert sum(result[case] for result in found) >= 5, case
