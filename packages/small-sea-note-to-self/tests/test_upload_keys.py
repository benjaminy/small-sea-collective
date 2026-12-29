"""Micro tests for storing the lasting keys that encrypt uploads."""

import sqlite3
from contextlib import closing

import pytest
from cuttlefish.uploads import label_for, new_secret
from small_sea_note_to_self.db import initialize_device_local_db
from small_sea_note_to_self.upload_keys import (
    OwnKey,
    find_secret,
    key_in_use,
    keys_to_pass_on,
    needs_new_key,
    save_own_keys,
    save_teammate_secrets,
    start_new_key,
)

TEAM, OTHER_TEAM = b"team", b"other team"
BOB, CAROL, DAVE = b"bob", b"carol", b"dave"
BOB_OUT, DAVE_OUT = b"b" * 32, b"d" * 32
HEARD = {BOB_OUT: BOB, DAVE_OUT: DAVE}


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "local.db"
    initialize_device_local_db(path)
    return path


@pytest.fixture
def conn(db_path):
    with closing(sqlite3.connect(db_path)) as conn:
        yield conn


def test_a_new_key_is_used_from_now_on_and_old_ones_still_open_uploads(conn, db_path):
    assert key_in_use(conn, TEAM) is None
    first = start_new_key(conn, TEAM, [])
    second = start_new_key(conn, TEAM, [BOB_OUT])
    conn.commit()
    with closing(sqlite3.connect(db_path)) as later:
        assert key_in_use(later, TEAM) == second != first
        for key in (first, second):
            assert find_secret(later, TEAM, key.label) == key.secret
        assert find_secret(later, TEAM, label_for(new_secret())) is None


def test_teams_are_separate(conn):
    key = start_new_key(conn, TEAM, [])
    assert key_in_use(conn, OTHER_TEAM) is None
    assert find_secret(conn, OTHER_TEAM, key.label) is None
    assert keys_to_pass_on(conn, OTHER_TEAM, CAROL, {}) == []
    other = start_new_key(conn, OTHER_TEAM, [])
    assert key_in_use(conn, TEAM) == key and key_in_use(conn, OTHER_TEAM) == other


def test_a_removal_calls_for_one_new_key(conn):
    assert needs_new_key(conn, TEAM, [])  # there is none yet
    start_new_key(conn, TEAM, [BOB_OUT])
    assert not needs_new_key(conn, TEAM, [BOB_OUT])
    assert needs_new_key(conn, TEAM, [BOB_OUT, DAVE_OUT])
    start_new_key(conn, TEAM, [BOB_OUT, DAVE_OUT])
    assert not needs_new_key(conn, TEAM, [DAVE_OUT, BOB_OUT])


def test_a_removal_that_is_disputed_and_then_upheld_calls_for_new_keys(conn):
    """While it is disputed, Bob is sent our keys again, so the first key can't be used after."""
    before = start_new_key(conn, TEAM, [BOB_OUT])
    assert needs_new_key(conn, TEAM, [])
    during = start_new_key(conn, TEAM, [])
    assert needs_new_key(conn, TEAM, [BOB_OUT])
    after = start_new_key(conn, TEAM, [BOB_OUT])
    assert len({before, during, after}) == 3


def test_another_computers_key_is_passed_on_but_never_used_for_uploads(conn):
    mine = start_new_key(conn, TEAM, [])
    phones = OwnKey(new_secret(), frozenset())
    save_own_keys(conn, TEAM, [phones])
    assert key_in_use(conn, TEAM) == mine
    assert set(keys_to_pass_on(conn, TEAM, CAROL, {})) == {mine, phones}


def test_a_key_ahead_of_our_news_is_kept_back_but_still_opens_uploads(conn):
    mine = start_new_key(conn, TEAM, [])
    phones = OwnKey(new_secret(), frozenset([BOB_OUT]))
    save_own_keys(conn, TEAM, [phones])
    assert keys_to_pass_on(conn, TEAM, CAROL, {}) == [mine]
    assert keys_to_pass_on(conn, TEAM, CAROL, {DAVE_OUT: DAVE}) == [mine]
    assert find_secret(conn, TEAM, phones.label) == phones.secret
    assert set(keys_to_pass_on(conn, TEAM, CAROL, {BOB_OUT: BOB})) == {mine, phones}


def test_a_key_made_after_a_removal_goes_to_everyone_but_the_person_removed(conn):
    """Whether the removal is in force or disputed makes no difference."""
    key = start_new_key(conn, TEAM, [BOB_OUT])
    assert keys_to_pass_on(conn, TEAM, CAROL, HEARD) == [key]
    assert keys_to_pass_on(conn, TEAM, None, HEARD) == [key]  # our own laptop
    assert keys_to_pass_on(conn, TEAM, BOB, HEARD) == []


def test_our_own_computers_get_a_key_that_lists_our_own_removal(conn):
    """Bob's computer heard that he was removed, and uploaded anyway."""
    key = start_new_key(conn, TEAM, [BOB_OUT])
    assert keys_to_pass_on(conn, TEAM, None, {BOB_OUT: BOB}) == [key]
    assert keys_to_pass_on(conn, TEAM, None, {}) == []


def test_a_teammates_key_opens_uploads_and_is_not_passed_on(conn):
    secret = new_secret()
    save_teammate_secrets(conn, TEAM, [secret])
    assert find_secret(conn, TEAM, label_for(secret)) == secret
    assert keys_to_pass_on(conn, TEAM, CAROL, {BOB_OUT: BOB}) == []


@pytest.mark.parametrize("carol_first", [False, True])
def test_a_teammate_cannot_change_how_we_treat_our_own_key(conn, carol_first):
    """Carol holds the phone's key too, and may send it to the laptop before the phone does."""
    phones = OwnKey(new_secret(), frozenset([BOB_OUT]))
    steps = [lambda: save_teammate_secrets(conn, TEAM, [phones.secret]),
             lambda: save_own_keys(conn, TEAM, [phones])]
    for step in steps if carol_first else reversed(steps):
        step()
    assert keys_to_pass_on(conn, TEAM, CAROL, {}) == []
    assert keys_to_pass_on(conn, TEAM, CAROL, {BOB_OUT: BOB}) == [phones]


def test_receiving_the_same_keys_again_changes_nothing(conn):
    mine = start_new_key(conn, TEAM, [BOB_OUT])
    theirs = new_secret()
    for _ in range(2):
        save_own_keys(conn, TEAM, [mine])
        save_teammate_secrets(conn, TEAM, [theirs])
    assert conn.execute("SELECT COUNT(*) FROM upload_key").fetchone() == (2,)
    assert key_in_use(conn, TEAM) == mine


def test_a_keys_removals_stay_as_its_maker_wrote_them(conn):
    phones = OwnKey(new_secret(), frozenset([BOB_OUT]))
    save_own_keys(conn, TEAM, [phones])
    save_own_keys(conn, TEAM, [OwnKey(phones.secret, frozenset())])
    assert keys_to_pass_on(conn, TEAM, CAROL, {}) == []


def test_the_caller_can_take_everything_back(conn):
    before = start_new_key(conn, TEAM, [])
    conn.commit()
    start_new_key(conn, TEAM, [BOB_OUT])
    save_teammate_secrets(conn, TEAM, [new_secret()])
    conn.rollback()
    assert key_in_use(conn, TEAM) == before
    assert conn.execute("SELECT COUNT(*) FROM upload_key").fetchone() == (1,)


def test_a_malformed_secret_is_refused(conn):
    for secret in (b"", b"short", bytes(33)):
        with pytest.raises(ValueError, match="32 bytes"):
            save_teammate_secrets(conn, TEAM, [secret])
        with pytest.raises(ValueError, match="32 bytes"):
            save_own_keys(conn, TEAM, [OwnKey(secret, frozenset())])
    assert conn.execute("SELECT COUNT(*) FROM upload_key").fetchone() == (0,)
