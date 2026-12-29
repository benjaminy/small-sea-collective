"""Storage for the lasting keys that encrypt uploads to a team.

Each computer makes its own keys and uses one at a time. It holds the keys of
everyone whose uploads it can open, filed by team and by the label that each
key's secret produces. Holding a key says nothing about who made an upload:
only the upload's signature does that.

A computer passes on its own keys and those of the same person's other
computers, because one of those may be gone when a newcomer arrives. It never
passes on a teammate's key.

Each of our own keys carries the removals that its maker knew about, by the ID
of each removal's record. That answers two questions:

- Does this computer need a new key? Yes, if the removals in force aren't the
  ones that its key lists. Usually that means it has heard of another. It can
  also mean that one is now disputed, so the person is sent our keys again and
  has to be shut out afresh if the removal is upheld.
- Who may it pass a key on to? Not to anyone whose removal the key lists, even
  if that removal is now disputed: a key can't be taken back. And to no one yet
  if the key lists a removal that it hasn't heard of, because it can't tell who
  was removed and might still be sending that person keys. Otherwise, to
  everyone: a dispute changes nothing for people whom it isn't about.

Experiments/keys_for_kept_work/REMOVALS.md tried these rules in a small model.

Every function takes an open connection to the device-local database, and the
caller owns the transaction. Nothing here deletes a key.
"""

import json
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from cuttlefish.uploads import label_for, new_secret


@dataclass(frozen=True)
class OwnKey:
    """A key made by one of this person's computers."""

    secret: bytes
    removals_known: frozenset[bytes]

    @property
    def label(self) -> bytes:
        return label_for(self.secret)


def start_new_key(conn: sqlite3.Connection, team_id: bytes, removals_heard: Iterable[bytes]) -> OwnKey:
    """Make a key and use it for uploads from now on. Older keys stay readable."""
    key = OwnKey(new_secret(), frozenset(removals_heard))
    save_own_keys(conn, team_id, [key])
    conn.execute(
        "INSERT INTO upload_key_in_use (team_id, label) VALUES (?, ?) "
        "ON CONFLICT (team_id) DO UPDATE SET label = excluded.label",
        (team_id, key.label),
    )
    return key


def key_in_use(conn: sqlite3.Connection, team_id: bytes) -> OwnKey | None:
    row = conn.execute(
        "SELECT secret, removals_known FROM upload_key JOIN upload_key_in_use USING (team_id, label) "
        "WHERE team_id = ?",
        (team_id,),
    ).fetchone()
    return _own_key(*row) if row is not None else None


def needs_new_key(conn: sqlite3.Connection, team_id: bytes, removals_heard: Iterable[bytes]) -> bool:
    """Has this computer no key yet, or have the removals in force changed since it made one?"""
    current = key_in_use(conn, team_id)
    return current is None or frozenset(removals_heard) != current.removals_known


def find_secret(conn: sqlite3.Connection, team_id: bytes, label: bytes) -> bytes | None:
    """Return the secret that an upload names, whoever made it."""
    row = conn.execute(
        "SELECT secret FROM upload_key WHERE team_id = ? AND label = ?", (team_id, label)
    ).fetchone()
    return row[0] if row is not None else None


def labels(conn: sqlite3.Connection, team_id: bytes) -> list[bytes]:
    """The labels of every key held for the team, which change whenever its uploads might open differently."""
    return [row[0] for row in conn.execute(
        "SELECT label FROM upload_key WHERE team_id = ? ORDER BY label", (team_id,))]


def export_all(conn: sqlite3.Connection, team_id: bytes) -> list[dict]:
    """Return every key held for the team, to give to this person's new computer."""
    return [
        {"secret": secret.hex(), "removals_known": None if known is None else json.loads(known)}
        for secret, known in conn.execute(
            "SELECT secret, removals_known FROM upload_key WHERE team_id = ? ORDER BY label", (team_id,))
    ]


def parse_all(exported: list[dict]) -> tuple[list[OwnKey], list[bytes]]:
    """Check what another of our computers exported, and return its own keys and teammates' secrets."""
    own, teammates = [], []
    for item in exported:
        secret, known = bytes.fromhex(item["secret"]), item["removals_known"]
        label_for(secret)  # refuses a secret of the wrong size
        if known is None:
            teammates.append(secret)
        else:
            own.append(OwnKey(secret, frozenset(map(bytes.fromhex, known))))
    return own, teammates


def save_own_keys(conn: sqlite3.Connection, team_id: bytes, keys: Iterable[OwnKey]) -> None:
    """Keep keys from one of this person's own computers.

    If a teammate sent one of them first, it now becomes ours to pass on.
    """
    conn.executemany(
        "INSERT INTO upload_key (team_id, label, secret, removals_known) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (team_id, label) DO UPDATE "
        "SET removals_known = COALESCE(removals_known, excluded.removals_known)",
        [(team_id, key.label, key.secret, json.dumps(sorted(r.hex() for r in key.removals_known)))
         for key in keys],
    )


def save_teammate_secrets(conn: sqlite3.Connection, team_id: bytes, secrets: Iterable[bytes]) -> None:
    """Keep keys that a teammate sent. They never change a key that we already hold."""
    conn.executemany(
        "INSERT INTO upload_key (team_id, label, secret) VALUES (?, ?, ?) "
        "ON CONFLICT (team_id, label) DO NOTHING",
        [(team_id, label_for(secret), secret) for secret in secrets],
    )


def keys_to_pass_on(
    conn: sqlite3.Connection, team_id: bytes, recipient: bytes | None, removals_heard: Mapping[bytes, bytes]
) -> list[OwnKey]:
    """Return this person's keys that a teammate may have, or with None, their own other computers.

    `removals_heard` maps every removal that we have heard of, disputed ones
    included, to the teammate it removes.
    """
    rows = conn.execute(
        "SELECT secret, removals_known FROM upload_key "
        "WHERE team_id = ? AND removals_known IS NOT NULL ORDER BY label",
        (team_id,),
    ).fetchall()
    return [key for key in (_own_key(*row) for row in rows)
            if all(r in removals_heard and removals_heard[r] != recipient for r in key.removals_known)]


def _own_key(secret: bytes, removals_known: str) -> OwnKey:
    return OwnKey(secret, frozenset(bytes.fromhex(r) for r in json.loads(removals_known)))
