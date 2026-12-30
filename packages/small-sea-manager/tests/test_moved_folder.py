"""A person's whole folder still works after it moves, as when they rename their home folder."""

import sqlite3

from small_sea_manager import provisioning as p


def test_keys_are_found_after_a_move(tmp_path):
    old, new, older_style = tmp_path / "old", tmp_path / "new", tmp_path / "older"
    old.mkdir()
    alice = p.create_new_participant(old, "Alice")
    p.create_team(old, alice, "Garden")
    key = p.get_current_team_device_key(old, alice, "Garden")
    old.rename(new)
    assert p.get_current_team_device_key(new, alice, "Garden") == key

    # Databases made before December 30, 2026 hold full paths.
    with sqlite3.connect(p.device_local_db_path(new, alice)) as conn:
        conn.execute("UPDATE team_device_key_secret SET private_key_ref = ? || private_key_ref", (f"{old}/x/",))
    new.rename(older_style)
    assert p.get_current_team_device_key(older_style, alice, "Garden") == key
