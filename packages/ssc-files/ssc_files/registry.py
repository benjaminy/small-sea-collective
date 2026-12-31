"""The list of a team's shared folders: one SQLite file, and how two copies of it merge.

Each folder ("niche") is a row, and its random ID is what identifies it. A name
is only what people see, so two people may each make a folder called "docs".

Teammates write the copies that arrive here, so nothing opens one by its path,
where SQLite would also act on any journal file beside it. `load` reads the bytes
in memory and refuses a file whose tables aren't exactly ours. `rows` skips
entries that this app would not have written.

Git runs this module as its merge driver, `registry.py %O %A %B %L`, with the
base, ours and theirs versions, and expects the result written over ours.
"""

import re
import sqlite3
import sys
import unicodedata

from splice_merge.core import apply_delta, compute_delta, reconcile_deltas, sqlite_to_json

FILENAME = "registry.db"
_SCHEMA = "CREATE TABLE niche (id BLOB PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL)"
_DEFAULT_MARKER_SIZE = 7
FATAL = 255  # Git abandons the whole merge if the driver exits above 128


class BadRegistryError(ValueError):
    """A list of folders isn't one that this app would have written."""


def is_niche_id(text):
    return re.fullmatch(r"[0-9a-f]{32}", text) is not None


def canonical_name(name):
    """Normalise a niche name to NFC + casefold + slug characters only.

    Raises ValueError if the result is empty or contains invalid characters.
    Allowed: ASCII letters, digits, hyphens, underscores. A name that looks like
    a niche ID is refused, because commands accept either.
    """
    name = unicodedata.normalize("NFC", name).casefold()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name) or is_niche_id(name):
        raise ValueError(
            f"Niche name {name!r} is invalid after canonicalization. "
            "Use letters, digits, hyphens, and underscores only."
        )
    return name


def load(data):
    """An in-memory copy of a list, from the bytes of its file. No bytes is an empty list."""
    conn = sqlite3.connect(":memory:")
    if not data:
        conn.execute(_SCHEMA)
        conn.commit()
        return conn
    try:
        conn.deserialize(data)
        schema = conn.execute("SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL").fetchall()
        sound = schema == [(_SCHEMA,)] and conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    except sqlite3.Error:
        sound = False
    if not sound:
        conn.close()
        raise BadRegistryError("The list of folders is damaged, or a different version of Files wrote it.")
    return conn


def rows(data):
    """The folders in a list, by name and then ID, as dicts with id (hex), name and created_at."""
    conn = load(data)
    try:
        found = conn.execute("SELECT id, name, created_at FROM niche ORDER BY name, id").fetchall()
    except sqlite3.Error as exc:  # such as text that isn't UTF-8
        raise BadRegistryError("The list of folders can't be read.") from exc
    finally:
        conn.close()
    return [{"id": id_.hex(), "name": name, "created_at": created_at}
            for id_, name, created_at in found if _usable(id_, name, created_at)]


def _usable(id_, name, created_at):
    try:
        return (isinstance(id_, bytes) and len(id_) == 16 and isinstance(created_at, str)
                and isinstance(name, str) and canonical_name(name) == name)
    except ValueError:
        return False


def with_niche(data, id_, name, created_at):
    """The bytes of a list with one more folder."""
    conn = load(data)
    try:
        conn.execute("INSERT INTO niche VALUES (?, ?, ?)", (id_, name, created_at))
        conn.commit()
        return conn.serialize()
    finally:
        conn.close()


def merge(base, ours, theirs):
    """Merge theirs into ours by row, all as bytes. Returns (merged bytes, conflicts)."""
    conn = load(ours)
    try:
        exports = [sqlite_to_json(load(base)), sqlite_to_json(conn), sqlite_to_json(load(theirs))]
        incoming, conflicts = reconcile_deltas(compute_delta(exports[0], exports[1]),
                                               compute_delta(exports[0], exports[2]))
        apply_delta(conn, incoming)
        conn.commit()
        return conn.serialize(), conflicts
    finally:
        conn.close()


def main(base_path, ours_path, theirs_path, marker_size):
    sides = []
    for path in (base_path, ours_path, theirs_path):
        with open(path, "rb") as file:
            sides.append(file.read())
    merged, conflicts = merge(*sides)
    if conflicts:
        # A larger marker size means Git is merging two bases first. There it would
        # take exit 1 as leave to use one side, quietly settling the disagreement.
        sys.exit(FATAL if int(marker_size) > _DEFAULT_MARKER_SIZE else 1)
    with open(ours_path, "wb") as file:
        file.write(merged)


if __name__ == "__main__":
    try:
        main(*sys.argv[1:5])
    except BadRegistryError as exc:
        print(exc, file=sys.stderr)
        sys.exit(FATAL)
