import functools
import anyio
from test_support import local_files_signer
import json
import pathlib
import shutil
import subprocess

import pytest

from cod_sync.protocol import NoPublishedHeadError
from ssc_files.files import (
    DirtyCheckoutError,
    DuplicateCheckoutError,
    NicheResidency,
    NoCheckoutError,
    FilesMaterializationContext,
    add_checkout,
    create_niche,
    fetch_niche,
    get_checkout,
    init_files,
    list_checkouts,
    list_niches,
    log,
    merge_niche,
    niche_residency,
    publish,
    remove_checkout,
    status,
)

PARTICIPANT = "aa" * 16
TEAM_NAME = "TestTeam"
TEAM_ID = "11" * 16
TEAM = FilesMaterializationContext(PARTICIPANT, TEAM_ID, "22" * 16, TEAM_NAME)


def _team_for(participant_hex):
    return FilesMaterializationContext(participant_hex, TEAM_ID, "22" * 16, TEAM_NAME)


def _init(playground_dir):
    init_files(playground_dir, PARTICIPANT)


def test_create_niche(playground_dir):
    _init(playground_dir)
    niche_id = create_niche(playground_dir, PARTICIPANT, TEAM, "photos", signer=local_files_signer(TEAM))

    assert len(niche_id) == 32  # 16 bytes -> 32 hex chars

    # Git dir exists in the new layout
    git_dir = (
        pathlib.Path(playground_dir)
        / "participants"
        / PARTICIPANT
        / "teams"
        / TEAM_ID
        / "niches"
        / niche_id
        / "git"
    )
    assert git_dir.is_dir()
    assert (git_dir / "HEAD").exists()
    assert "SmallSeaCollectiveFiles" not in str(git_dir)

    # Niche appears in the registry
    niches = list_niches(playground_dir, PARTICIPANT, TEAM)
    assert any(n["name"] == "photos" for n in niches)


def test_same_friendly_name_different_teams_do_not_share_storage(playground_dir):
    _init(playground_dir)
    alpha = FilesMaterializationContext(PARTICIPANT, "11" * 16, "22" * 16, TEAM_NAME)
    beta = FilesMaterializationContext(PARTICIPANT, "22" * 16, "22" * 16, TEAM_NAME)

    docs_a = create_niche(playground_dir, PARTICIPANT, alpha, "docs", signer=local_files_signer(alpha))
    docs_b = create_niche(playground_dir, PARTICIPANT, beta, "docs", signer=local_files_signer(beta))

    root = pathlib.Path(playground_dir) / "participants" / PARTICIPANT / "teams"
    assert (root / alpha.berth_id / "registry" / "git").is_dir()
    assert (root / beta.berth_id / "registry" / "git").is_dir()
    assert (root / alpha.berth_id / "niches" / docs_a / "git").is_dir()
    assert (root / beta.berth_id / "niches" / docs_b / "git").is_dir()
    assert not (pathlib.Path(playground_dir) / "participants" / PARTICIPANT / TEAM_NAME).exists()
    metadata = json.loads((root / alpha.berth_id / "metadata.json").read_text())
    assert metadata["team_name"] == TEAM_NAME

    checkout_a = pathlib.Path(playground_dir) / "checkout-a"
    checkout_b = pathlib.Path(playground_dir) / "checkout-b"
    add_checkout(playground_dir, PARTICIPANT, alpha, docs_a, str(checkout_a))
    add_checkout(playground_dir, PARTICIPANT, beta, docs_b, str(checkout_b))

    assert get_checkout(playground_dir, PARTICIPANT, alpha, docs_a) == str(checkout_a)
    assert get_checkout(playground_dir, PARTICIPANT, beta, docs_b) == str(checkout_b)

    from ssc_files import files as files_module

    teammate_id = "ff" * 16
    files_module._record_peer_fetch(
        playground_dir, PARTICIPANT, alpha, "niche", docs_a, teammate_id, "alpha-sha"
    )
    files_module._record_peer_fetch(
        playground_dir, PARTICIPANT, beta, "niche", docs_b, teammate_id, "beta-sha"
    )
    alpha_status = files_module.peer_update_status(
        playground_dir, PARTICIPANT, alpha, "niche", docs_a, teammate_id
    )
    beta_status = files_module.peer_update_status(
        playground_dir, PARTICIPANT, beta, "niche", docs_b, teammate_id
    )
    assert alpha_status["last_fetched_sha"] == "alpha-sha"
    assert beta_status["last_fetched_sha"] == "beta-sha"

    files_module.set_peer_signal_watermark(playground_dir, PARTICIPANT, alpha, teammate_id, 7)
    files_module.set_peer_signal_watermark(playground_dir, PARTICIPANT, beta, teammate_id, 9)
    assert files_module.get_peer_signal_watermark(
        playground_dir, PARTICIPANT, alpha, teammate_id
    ) == 7
    assert files_module.get_peer_signal_watermark(
        playground_dir, PARTICIPANT, beta, teammate_id
    ) == 9


def test_context_participant_mismatch_raises(playground_dir):
    _init(playground_dir)
    wrong_participant = FilesMaterializationContext("bb" * 16, TEAM_ID, "22" * 16, TEAM_NAME)

    with pytest.raises(ValueError, match="participant"):
        create_niche(playground_dir, PARTICIPANT, wrong_participant, "docs", signer=local_files_signer(wrong_participant))


def test_session_info_rejects_non_files_app_name():
    with pytest.raises(ValueError, match="app_name"):
        FilesMaterializationContext.from_session_info(
            {
                "participant_hex": PARTICIPANT,
                "team_id": "22" * 16,
                "berth_id": TEAM_ID,
                "team_name": TEAM_NAME,
                "app_name": "OtherApp",
            }
        )


def test_iter_materialized_teams_skips_invalid_metadata(playground_dir):
    """Stale or tampered metadata.json must not yield a context that points elsewhere."""
    from ssc_files.files import iter_materialized_teams, materialize_team

    _init(playground_dir)
    good_id = "11" * 16
    bad_app_id = "22" * 16
    mismatched_id = "33" * 16
    no_name_id = "44" * 16
    malformed_id = "55" * 16

    materialize_team(
        playground_dir,
        FilesMaterializationContext(PARTICIPANT, good_id, "22" * 16, "GoodTeam"),
    )

    teams_dir = (
        pathlib.Path(playground_dir) / "participants" / PARTICIPANT / "teams"
    )

    # app_name mismatch — must be skipped
    (teams_dir / bad_app_id).mkdir(parents=True)
    (teams_dir / bad_app_id / "metadata.json").write_text(
        json.dumps(
            {"berth_id": bad_app_id, "team_name": "WrongApp", "app_name": "SomeOtherApp"}
        )
    )

    # berth_id mismatch — metadata says one id but lives in a different directory
    (teams_dir / mismatched_id).mkdir(parents=True)
    (teams_dir / mismatched_id / "metadata.json").write_text(
        json.dumps(
            {
                "berth_id": "ff" * 16,
                "team_name": "Mismatched",
                "app_name": "SmallSeaCollectiveFiles",
            }
        )
    )

    # empty team_name
    (teams_dir / no_name_id).mkdir(parents=True)
    (teams_dir / no_name_id / "metadata.json").write_text(
        json.dumps({"berth_id": no_name_id, "team_name": "", "app_name": "SmallSeaCollectiveFiles"})
    )

    # malformed JSON
    (teams_dir / malformed_id).mkdir(parents=True)
    (teams_dir / malformed_id / "metadata.json").write_text("{not json")

    contexts = list(iter_materialized_teams(playground_dir, PARTICIPANT))
    assert len(contexts) == 1
    assert contexts[0].berth_id == good_id
    assert contexts[0].team_name == "GoodTeam"


def test_add_checkout(playground_dir):
    _init(playground_dir)
    create_niche(playground_dir, PARTICIPANT, TEAM, "docs", signer=local_files_signer(TEAM))

    dest = pathlib.Path(playground_dir) / "checkout" / "docs"
    add_checkout(playground_dir, PARTICIPANT, TEAM, "docs", str(dest))

    # Checkout contains no files/git bookkeeping files
    assert not (dest / ".git").exists()

    # Checkout is tracked in checkouts.db
    checkouts = list_checkouts(playground_dir, PARTICIPANT, TEAM, "docs")
    assert str(dest) in checkouts


def test_add_checkout_twice_raises(playground_dir):
    """A second add_checkout for the same niche raises DuplicateCheckoutError."""
    _init(playground_dir)
    create_niche(playground_dir, PARTICIPANT, TEAM, "notes", signer=local_files_signer(TEAM))

    dest_a = pathlib.Path(playground_dir) / "checkout-a"
    dest_b = pathlib.Path(playground_dir) / "checkout-b"
    add_checkout(playground_dir, PARTICIPANT, TEAM, "notes", str(dest_a))

    with pytest.raises(DuplicateCheckoutError) as exc_info:
        add_checkout(playground_dir, PARTICIPANT, TEAM, "notes", str(dest_b))

    assert str(dest_a) in exc_info.value.existing_path

    # Only the first checkout is registered
    checkouts = list_checkouts(playground_dir, PARTICIPANT, TEAM, "notes")
    assert len(checkouts) == 1
    assert str(dest_a) in checkouts


def test_get_checkout(playground_dir):
    """get_checkout returns the path or None."""
    _init(playground_dir)
    create_niche(playground_dir, PARTICIPANT, TEAM, "notes", signer=local_files_signer(TEAM))

    assert get_checkout(playground_dir, PARTICIPANT, TEAM, "notes") is None

    dest = pathlib.Path(playground_dir) / "checkout"
    add_checkout(playground_dir, PARTICIPANT, TEAM, "notes", str(dest))
    assert get_checkout(playground_dir, PARTICIPANT, TEAM, "notes") == str(dest)

    remove_checkout(playground_dir, PARTICIPANT, TEAM, "notes", str(dest))
    assert get_checkout(playground_dir, PARTICIPANT, TEAM, "notes") is None


def test_publish_and_log(playground_dir):
    _init(playground_dir)
    create_niche(playground_dir, PARTICIPANT, TEAM, "notes", signer=local_files_signer(TEAM))
    dest = pathlib.Path(playground_dir) / "checkout" / "notes"
    add_checkout(playground_dir, PARTICIPANT, TEAM, "notes", str(dest))

    (dest / "hello.txt").write_text("hello world")
    commit_hash = publish(
        playground_dir, PARTICIPANT, TEAM, "notes", str(dest), message="first note"
    , signer=local_files_signer(TEAM))

    assert len(commit_hash) >= 7

    entries = log(playground_dir, PARTICIPANT, TEAM, "notes")
    assert len(entries) == 1
    assert "first note" in entries[0]["message"]


def test_status(playground_dir):
    _init(playground_dir)
    create_niche(playground_dir, PARTICIPANT, TEAM, "pics", signer=local_files_signer(TEAM))
    dest = pathlib.Path(playground_dir) / "checkout" / "pics"
    add_checkout(playground_dir, PARTICIPANT, TEAM, "pics", str(dest))

    # Create a file — should show as untracked
    (dest / "cat.jpg").write_bytes(b"not really a jpeg")
    entries = status(playground_dir, PARTICIPANT, TEAM, "pics", str(dest))
    assert any(e["path"] == "cat.jpg" for e in entries)

    # Publish it — status should be clean
    publish(playground_dir, PARTICIPANT, TEAM, "pics", str(dest), message="add cat", signer=local_files_signer(TEAM))
    entries = status(playground_dir, PARTICIPANT, TEAM, "pics", str(dest))
    assert len(entries) == 0

    # Git marks an edited file with a leading space, which must not shift the path
    (dest / "cat.jpg").write_bytes(b"still not a jpeg")
    (dest / "dog.jpg").write_bytes(b"nor is this")
    entries = status(playground_dir, PARTICIPANT, TEAM, "pics", str(dest))
    assert entries == [{"status": "M", "path": "cat.jpg"}, {"status": "??", "path": "dog.jpg"}]


def test_status_reports_plain_file_names(playground_dir):
    """Spaces, accents and quotes come back as typed, and a rename as its new name."""
    from ssc_files import files as files_module

    _init(playground_dir)
    create_niche(playground_dir, PARTICIPANT, TEAM, "pics", signer=local_files_signer(TEAM))
    dest = pathlib.Path(playground_dir) / "checkout" / "pics"
    add_checkout(playground_dir, PARTICIPANT, TEAM, "pics", str(dest))
    (dest / "old name.txt").write_text("the same contents under both names\n")
    (dest / "caf\u00e9.txt").write_text("v1\n")
    publish(playground_dir, PARTICIPANT, TEAM, "pics", str(dest), message="add", signer=local_files_signer(TEAM))

    (dest / "caf\u00e9.txt").write_text("v2\n")
    (dest / 'my "best" photo.jpg').write_bytes(b"not really a jpeg")
    git = ["--git-dir", str(files_module._niche_git_dir(playground_dir, TEAM, "pics")),
           "--work-tree", str(dest)]
    files_module.gitCmd(git + ["mv", str(dest / "old name.txt"), str(dest / "new name.txt")])

    entries = status(playground_dir, PARTICIPANT, TEAM, "pics", str(dest))
    assert sorted((e["status"], e["path"]) for e in entries) == [
        ("??", 'my "best" photo.jpg'), ("M", "caf\u00e9.txt"), ("R", "new name.txt"),
    ]


def test_selective_publish(playground_dir):
    _init(playground_dir)
    create_niche(playground_dir, PARTICIPANT, TEAM, "mixed", signer=local_files_signer(TEAM))
    dest = pathlib.Path(playground_dir) / "checkout" / "mixed"
    add_checkout(playground_dir, PARTICIPANT, TEAM, "mixed", str(dest))

    (dest / "a.txt").write_text("aaa")
    (dest / "b.txt").write_text("bbb")

    publish(
        playground_dir, PARTICIPANT, TEAM, "mixed", str(dest),
        files=["a.txt"], message="only a",
     signer=local_files_signer(TEAM))

    entries = status(playground_dir, PARTICIPANT, TEAM, "mixed", str(dest))
    paths = [e["path"] for e in entries]
    assert "b.txt" in paths
    assert "a.txt" not in paths


def test_schema_version_recreates_db(playground_dir):
    """checkouts.db is recreated when the schema version does not match."""
    import sqlite3
    from ssc_files.files import _CHECKOUTS_DB_VERSION, _checkouts_db_path

    _init(playground_dir)
    create_niche(playground_dir, PARTICIPANT, TEAM, "photos", signer=local_files_signer(TEAM))
    dest = pathlib.Path(playground_dir) / "checkout"
    add_checkout(playground_dir, PARTICIPANT, TEAM, "photos", str(dest))

    # Corrupt the schema version to simulate a stale DB
    db_path = _checkouts_db_path(playground_dir, PARTICIPANT)
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE schema_version SET version = ?", (_CHECKOUTS_DB_VERSION - 1,))
    conn.commit()
    conn.close()

    # Next connection should recreate the DB; stale checkout row is gone
    assert get_checkout(playground_dir, PARTICIPANT, TEAM, "photos") is None


# ---------------------------------------------------------------------------
# merge_niche guard tests
# These verify that the clean-checkout guard fires on the user's checkout
# before any merge step that writes into it.
# ---------------------------------------------------------------------------

PARTICIPANT_B = "bb" * 16


def _two_files_setup(playground_dir):
    """Set up alice (PARTICIPANT) and bob (PARTICIPANT_B) filess sharing a niche."""
    from cod_sync.store import LocalFolderStore
    from ssc_files.files import (
        fetch_niche,
        push_niche,
    )

    playground = pathlib.Path(playground_dir)

    # Alice creates niche, writes a file, and pushes
    _init(playground_dir)
    niche = create_niche(playground_dir, PARTICIPANT, TEAM, "shared", signer=local_files_signer(TEAM))
    alice_co = playground / "checkout-alice"
    add_checkout(playground_dir, PARTICIPANT, TEAM, niche, str(alice_co))
    (alice_co / "hello.txt").write_text("hello\n")
    publish(playground_dir, PARTICIPANT, TEAM, niche, str(alice_co), message="init", signer=local_files_signer(TEAM))

    cloud = playground / "cloud"
    cloud.mkdir()
    anyio.run(functools.partial(push_niche, playground_dir, PARTICIPANT, TEAM, niche, LocalFolderStore(str(cloud)), signer=local_files_signer(TEAM)))

    # Bob gets an empty files and fetches from alice
    bob_root = playground / "files-bob"
    init_files(str(bob_root), PARTICIPANT_B)
    anyio.run(functools.partial(fetch_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, PARTICIPANT, LocalFolderStore(str(cloud)), signer=local_files_signer(_team_for(PARTICIPANT_B))))

    bob_co = playground / "checkout-bob"
    add_checkout(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, str(bob_co))

    return playground, bob_root, bob_co, niche


def test_merge_without_checkout_raises(playground_dir):
    """merge_niche raises NoCheckoutError when no checkout is attached."""
    from cod_sync.store import LocalFolderStore
    from ssc_files.files import fetch_niche, push_niche

    playground = pathlib.Path(playground_dir)
    _init(playground_dir)
    stuff_id = create_niche(playground_dir, PARTICIPANT, TEAM, "stuff", signer=local_files_signer(TEAM))
    alice_co = playground / "checkout-alice"
    add_checkout(playground_dir, PARTICIPANT, TEAM, stuff_id, str(alice_co))
    (alice_co / "a.txt").write_text("a\n")
    publish(playground_dir, PARTICIPANT, TEAM, stuff_id, str(alice_co), message="init", signer=local_files_signer(TEAM))

    cloud = playground / "cloud"
    cloud.mkdir()
    anyio.run(functools.partial(push_niche, playground_dir, PARTICIPANT, TEAM, stuff_id, LocalFolderStore(str(cloud)), signer=local_files_signer(TEAM)))

    bob_root = playground / "files-bob"
    init_files(str(bob_root), PARTICIPANT_B)
    anyio.run(functools.partial(fetch_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), stuff_id, PARTICIPANT, LocalFolderStore(str(cloud)), signer=local_files_signer(_team_for(PARTICIPANT_B))))

    # Bob has a fetched ref but no checkout — merge must fail clearly
    with pytest.raises(NoCheckoutError):
        anyio.run(functools.partial(merge_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), stuff_id, PARTICIPANT, signer=local_files_signer(_team_for(PARTICIPANT_B))))


def test_merge_dirty_tracked_file_raises(playground_dir):
    """merge_niche raises DirtyCheckoutError when the user's checkout has a modified tracked file."""
    playground, bob_root, bob_co, niche = _two_files_setup(playground_dir)

    # Bob has a fetched ref parked (from _two_files_setup).
    # Dirty a tracked file in bob's checkout — this is what must block the merge.
    (bob_co / "hello.txt").write_text("modified\n")

    with pytest.raises(DirtyCheckoutError) as exc_info:
        anyio.run(functools.partial(merge_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, PARTICIPANT, signer=local_files_signer(_team_for(PARTICIPANT_B))))

    assert "hello.txt" in exc_info.value.paths


def test_merge_dirty_untracked_file_raises(playground_dir):
    """merge_niche raises DirtyCheckoutError for untracked files too.

    Untracked files are treated as dirty to avoid path-collision cases and
    to keep the UX rule simple: the folder must be completely clean.
    """
    playground, bob_root, bob_co, niche = _two_files_setup(playground_dir)

    # Drop an untracked file into bob's checkout
    (bob_co / "untracked.txt").write_text("surprise\n")

    with pytest.raises(DirtyCheckoutError) as exc_info:
        anyio.run(functools.partial(merge_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, PARTICIPANT, signer=local_files_signer(_team_for(PARTICIPANT_B))))

    assert "untracked.txt" in exc_info.value.paths


def test_merge_clean_checkout_succeeds(playground_dir):
    """merge_niche succeeds and refreshes the checkout when it is clean."""
    playground, bob_root, bob_co, niche = _two_files_setup(playground_dir)

    # Bob's checkout is clean; merge should succeed and deliver alice's file
    result_sha = anyio.run(functools.partial(merge_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, PARTICIPANT, signer=local_files_signer(_team_for(PARTICIPANT_B))))

    assert result_sha is not None
    assert (bob_co / "hello.txt").exists()
    assert (bob_co / "hello.txt").read_text() == "hello\n"


# ---------------------------------------------------------------------------
# Niche residency
# ---------------------------------------------------------------------------


def test_residency_remote_only(playground_dir):
    """A niche that exists in the registry but has no local git dir is REMOTE_ONLY."""
    _init(playground_dir)
    photos_id = create_niche(playground_dir, PARTICIPANT, TEAM, "photos", signer=local_files_signer(TEAM))

    # Simulate a second participant who has the registry but not the niche git dir.
    other = "bb" * 16
    init_files(playground_dir, other)
    # Manually write a registry entry so list_niches knows about "photos" without
    # a local niche git dir existing for `other`.
    import pathlib as _pl
    from ssc_files.files import _registry_checkout_dir, _ensure_registry
    import json
    _ensure_registry(playground_dir, other, _team_for(other))
    reg_co = _registry_checkout_dir(playground_dir, _team_for(other))
    (reg_co / "photos.json").write_text(json.dumps({"id": "x" * 32, "name": "photos"}))

    assert niche_residency(playground_dir, other, _team_for(other), photos_id) is NicheResidency.REMOTE_ONLY


def test_residency_cached(playground_dir):
    """A niche whose git dir exists but has no checkout registered is CACHED."""
    _init(playground_dir)
    create_niche(playground_dir, PARTICIPANT, TEAM, "docs", signer=local_files_signer(TEAM))
    # create_niche creates the git dir but no checkout row.
    assert niche_residency(playground_dir, PARTICIPANT, TEAM, "docs") is NicheResidency.CACHED


def test_residency_checked_out(playground_dir):
    """A niche with a registered checkout is CHECKED_OUT."""
    _init(playground_dir)
    create_niche(playground_dir, PARTICIPANT, TEAM, "notes", signer=local_files_signer(TEAM))
    dest = pathlib.Path(playground_dir) / "co-notes"
    add_checkout(playground_dir, PARTICIPANT, TEAM, "notes", str(dest))
    assert niche_residency(playground_dir, PARTICIPANT, TEAM, "notes") is NicheResidency.CHECKED_OUT


def test_residency_cached_after_remove_checkout(playground_dir):
    """remove_checkout transitions a niche from CHECKED_OUT back to CACHED."""
    _init(playground_dir)
    create_niche(playground_dir, PARTICIPANT, TEAM, "archive", signer=local_files_signer(TEAM))
    dest = pathlib.Path(playground_dir) / "co-archive"
    add_checkout(playground_dir, PARTICIPANT, TEAM, "archive", str(dest))
    assert niche_residency(playground_dir, PARTICIPANT, TEAM, "archive") is NicheResidency.CHECKED_OUT

    remove_checkout(playground_dir, PARTICIPANT, TEAM, "archive", str(dest))
    assert niche_residency(playground_dir, PARTICIPANT, TEAM, "archive") is NicheResidency.CACHED


def test_list_niches_includes_residency(playground_dir):
    """list_niches includes a 'residency' key in each niche dict."""
    _init(playground_dir)
    create_niche(playground_dir, PARTICIPANT, TEAM, "alpha", signer=local_files_signer(TEAM))
    create_niche(playground_dir, PARTICIPANT, TEAM, "beta", signer=local_files_signer(TEAM))

    dest = pathlib.Path(playground_dir) / "co-alpha"
    add_checkout(playground_dir, PARTICIPANT, TEAM, "alpha", str(dest))

    niches = {n["name"]: n for n in list_niches(playground_dir, PARTICIPANT, TEAM)}
    assert niches["alpha"]["residency"] == NicheResidency.CHECKED_OUT.value
    assert niches["beta"]["residency"] == NicheResidency.CACHED.value


def test_no_checkout_error_cached_message(playground_dir):
    """NoCheckoutError for a CACHED niche tells the user to attach a checkout."""
    _init(playground_dir)
    create_niche(playground_dir, PARTICIPANT, TEAM, "stuff", signer=local_files_signer(TEAM))

    with pytest.raises(NoCheckoutError) as exc_info:
        anyio.run(functools.partial(merge_niche, playground_dir, PARTICIPANT, TEAM, "stuff", "some-peer-id", signer=local_files_signer(TEAM)))

    err = exc_info.value
    assert err.residency is NicheResidency.CACHED
    # Message should not mention fetching since the niche is already local.
    assert "fetch" not in str(err).lower()
    assert "attach" in str(err).lower()


def test_no_checkout_error_remote_only_message(playground_dir):
    """NoCheckoutError from merge_niche for a REMOTE_ONLY niche says to fetch first.

    A REMOTE_ONLY niche has no local git dir. _require_clean_checkout detects
    this via niche_residency() and raises NoCheckoutError(residency=REMOTE_ONLY).
    """
    _init(playground_dir)
    # Files is initialised but this niche was never fetched —
    # there is no git dir, so residency is REMOTE_ONLY.
    with pytest.raises(NoCheckoutError) as exc_info:
        anyio.run(functools.partial(merge_niche, playground_dir, PARTICIPANT, TEAM, "ab" * 16, "some-peer-id", signer=local_files_signer(TEAM)))

    err = exc_info.value
    assert err.residency is NicheResidency.REMOTE_ONLY
    assert "fetch" in str(err).lower()
    assert "attach" in str(err).lower()


def test_cli_list_shows_residency_labels(playground_dir, monkeypatch):
    """sfv list reports the correct residency label for all three states."""
    from click.testing import CliRunner
    from ssc_files.cli import cli

    monkeypatch.setenv(
        "SMALL_SEA_FILES_CONFIG", str(pathlib.Path(playground_dir) / "files.toml")
    )
    _init(playground_dir)
    from ssc_files.files import materialize_team
    materialize_team(playground_dir, TEAM)
    create_niche(playground_dir, PARTICIPANT, TEAM, "alpha", signer=local_files_signer(TEAM))   # will be CHECKED_OUT
    create_niche(playground_dir, PARTICIPANT, TEAM, "beta", signer=local_files_signer(TEAM))    # stays CACHED

    dest = pathlib.Path(playground_dir) / "co-alpha"
    add_checkout(playground_dir, PARTICIPANT, TEAM, "alpha", str(dest))

    runner = CliRunner()
    result = runner.invoke(cli, ["list", playground_dir, PARTICIPANT, TEAM_NAME])
    assert result.exit_code == 0, result.output

    assert "checked_out" in result.output
    assert "cached" in result.output
    # Checkout path is still visible alongside the residency label.
    assert str(dest) in result.output


# ---------------------------------------------------------------------------
# Issue-82 micro tests: transit work tree removal
# ---------------------------------------------------------------------------

PARTICIPANT_C = "cc" * 16


def _full_sync_setup(playground_dir):
    """Alice creates + publishes + pushes a niche. Returns (playground, cloud, bob_root, niche)."""
    from cod_sync.store import LocalFolderStore
    from ssc_files.files import push_niche

    playground = pathlib.Path(playground_dir)
    _init(playground_dir)
    niche = create_niche(playground_dir, PARTICIPANT, TEAM, "sync", signer=local_files_signer(TEAM))
    alice_co = playground / "co-alice"
    add_checkout(playground_dir, PARTICIPANT, TEAM, niche, str(alice_co))
    (alice_co / "file.txt").write_text("v1\n")
    publish(playground_dir, PARTICIPANT, TEAM, niche, str(alice_co), message="v1", signer=local_files_signer(TEAM))

    cloud = playground / "cloud"
    cloud.mkdir()
    anyio.run(functools.partial(push_niche, playground_dir, PARTICIPANT, TEAM, niche, LocalFolderStore(str(cloud)), signer=local_files_signer(TEAM)))

    bob_root = playground / "files-bob"
    init_files(str(bob_root), PARTICIPANT_B)

    return playground, cloud, bob_root, niche


def test_no_transit_dir_ever_created(playground_dir):
    """No transit/ directory is created anywhere in the files tree across the full lifecycle."""
    from cod_sync.store import LocalFolderStore
    from ssc_files.files import push_niche

    playground, cloud, bob_root, niche = _full_sync_setup(playground_dir)

    # Bob: fetch → add_checkout → merge
    anyio.run(functools.partial(fetch_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, PARTICIPANT, LocalFolderStore(str(cloud)), signer=local_files_signer(_team_for(PARTICIPANT_B))))
    bob_co = playground / "co-bob"
    add_checkout(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, str(bob_co))
    anyio.run(functools.partial(merge_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, PARTICIPANT, signer=local_files_signer(_team_for(PARTICIPANT_B))))

    # Walk every files directory and assert no transit/ dir exists
    for files_root in [pathlib.Path(playground_dir), bob_root]:
        for path in files_root.rglob("transit"):
            if path.is_dir():
                raise AssertionError(f"Unexpected transit dir: {path}")


def test_fetch_without_checkout_pins_ref(playground_dir):
    """fetch_niche on a CACHED niche (no checkout) pins the parked ref to the expected SHA."""
    from cod_sync.store import LocalFolderStore
    playground, cloud, bob_root, niche = _full_sync_setup(playground_dir)

    fetched_sha = anyio.run(functools.partial(fetch_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, PARTICIPANT, LocalFolderStore(str(cloud)), signer=local_files_signer(_team_for(PARTICIPANT_B)))).sha

    assert fetched_sha is not None
    # The niche is CACHED (no checkout registered)
    assert niche_residency(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche) is NicheResidency.CACHED

    # The parked ref resolves to the fetched SHA — validates _resolve_ref without a checkout
    from ssc_files.files import _niche_git_dir, _peer_ref_name, _resolve_ref
    git_dir = _niche_git_dir(str(bob_root), _team_for(PARTICIPANT_B), niche)
    resolved = _resolve_ref(git_dir, _peer_ref_name(PARTICIPANT))
    assert resolved == fetched_sha


def test_fetch_says_when_the_store_offers_an_older_version(playground_dir):
    from cod_sync.store import LocalFolderStore
    from ssc_files.files import PeerFetch, push_niche

    playground, cloud, bob_root, niche = _full_sync_setup(playground_dir)
    team = _team_for(PARTICIPANT_B)

    def fetch():
        return anyio.run(functools.partial(
            fetch_niche, str(bob_root), PARTICIPANT_B, team, niche, PARTICIPANT,
            LocalFolderStore(str(cloud)), signer=local_files_signer(team)))

    first = fetch()
    assert not first.offered_older
    head = cloud / "latest-link.yaml"
    old_head = head.read_bytes()
    checkout = playground / "co-alice"
    (checkout / "later.txt").write_text("later\n")
    publish(playground_dir, PARTICIPANT, TEAM, niche, str(checkout), message="later", signer=local_files_signer(TEAM))
    anyio.run(functools.partial(push_niche, playground_dir, PARTICIPANT, TEAM, niche, LocalFolderStore(str(cloud)), signer=local_files_signer(TEAM)))
    newer = fetch()
    assert newer.sha != first.sha and not newer.offered_older

    head.write_bytes(old_head)
    assert fetch() == PeerFetch(newer.sha, offered_older=True)


def test_fetch_keeps_both_versions_when_the_store_shows_a_split(playground_dir, monkeypatch):
    from cod_sync.store import LocalFolderStore
    from ssc_files.files import SplitVersionError, _niche_git_dir, _peer_ref_name, _resolve_ref, push_niche

    playground, cloud, bob_root, niche = _full_sync_setup(playground_dir)
    team, checkout = _team_for(PARTICIPANT_B), playground / "co-alice"
    # Separate copies of the store stand in for a provider that shows conflicting uploads.
    other_cloud, third_cloud = playground / "other-cloud", playground / "third-cloud"
    shutil.copytree(cloud, other_cloud)
    shutil.copytree(cloud, third_cloud)
    alice_git = _niche_git_dir(playground_dir, TEAM, niche)

    def push(store, text):
        (checkout / "file.txt").write_text(text)
        publish(playground_dir, PARTICIPANT, TEAM, niche, str(checkout), message=text, signer=local_files_signer(TEAM))
        anyio.run(functools.partial(push_niche, playground_dir, PARTICIPANT, TEAM, niche, LocalFolderStore(str(store)), signer=local_files_signer(TEAM)))
        return _resolve_ref(alice_git, "HEAD")

    def fetch(store):
        return anyio.run(functools.partial(
            fetch_niche, str(bob_root), PARTICIPANT_B, team, niche, PARTICIPANT,
            LocalFolderStore(str(store)), signer=local_files_signer(team)))

    start = _resolve_ref(alice_git, "HEAD")
    first = push(cloud, "first version")
    go_back = ["git", "--git-dir", str(alice_git), "--work-tree", str(checkout), "reset", "--hard", start]
    subprocess.run(go_back, check=True)
    monkeypatch.setattr("cod_sync.protocol.new_uid", lambda: "ab" * 8)
    second = push(other_cloud, "second version")
    subprocess.run(go_back, check=True)
    third = push(third_cloud, "third version, reusing the second's ID")

    assert fetch(cloud).sha == first
    for _ in range(2):  # seeing it again is no different
        with pytest.raises(SplitVersionError) as caught:
            fetch(other_cloud)
        assert (caught.value.parked_sha, caught.value.shown_sha) == (first, second)
        assert caught.value.reused_id_of is None
    with pytest.raises(SplitVersionError) as caught:
        fetch(third_cloud)
    assert (caught.value.shown_sha, caught.value.reused_id_of) == (third, second)
    bob_git = _niche_git_dir(str(bob_root), team, niche)
    assert _resolve_ref(bob_git, _peer_ref_name(PARTICIPANT)) == first
    kept = subprocess.run(["git", "--git-dir", str(bob_git), "for-each-ref", "--format=%(objectname)", f"refs/peers/{PARTICIPANT}/split/"],
                          capture_output=True, text=True, check=True).stdout.split()
    assert kept == [second]
    assert fetch(cloud).sha == first


def test_peer_update_status_cached_resolve_ref_path(playground_dir):
    """peer_update_status reports a valid parked_sha and ready_to_merge=True for a CACHED niche."""
    from cod_sync.store import LocalFolderStore
    from ssc_files.files import peer_update_status

    playground, cloud, bob_root, niche = _full_sync_setup(playground_dir)
    anyio.run(functools.partial(fetch_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, PARTICIPANT, LocalFolderStore(str(cloud)), signer=local_files_signer(_team_for(PARTICIPANT_B))))

    status_info = peer_update_status(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), "niche", niche, PARTICIPANT)
    assert status_info["parked_sha"] is not None
    assert status_info["ready_to_merge"] is True
    assert status_info["already_merged"] is False


def test_peer_update_status_cached_is_ancestor_path(playground_dir):
    """peer_update_status exercises _is_ancestor for a CACHED niche with local commit history."""
    from cod_sync.store import LocalFolderStore
    from ssc_files.files import peer_update_status, push_niche

    playground = pathlib.Path(playground_dir)
    _init(playground_dir)
    history_id = create_niche(playground_dir, PARTICIPANT, TEAM, "history", signer=local_files_signer(TEAM))
    alice_co = playground / "co-alice"
    add_checkout(playground_dir, PARTICIPANT, TEAM, history_id, str(alice_co))

    # Alice: commit A, push
    (alice_co / "a.txt").write_text("a\n")
    publish(playground_dir, PARTICIPANT, TEAM, history_id, str(alice_co), message="A", signer=local_files_signer(TEAM))
    cloud = playground / "cloud"
    cloud.mkdir()
    anyio.run(functools.partial(push_niche, playground_dir, PARTICIPANT, TEAM, history_id, LocalFolderStore(str(cloud)), signer=local_files_signer(TEAM)))

    # Bob: fetch A, add checkout, merge A (creates local HEAD at A), then unregister checkout
    bob_root = playground / "files-bob"
    init_files(str(bob_root), PARTICIPANT_B)
    anyio.run(functools.partial(fetch_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), history_id, PARTICIPANT, LocalFolderStore(str(cloud)), signer=local_files_signer(_team_for(PARTICIPANT_B))))
    bob_co = playground / "co-bob"
    add_checkout(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), history_id, str(bob_co))
    anyio.run(functools.partial(merge_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), history_id, PARTICIPANT, signer=local_files_signer(_team_for(PARTICIPANT_B))))
    remove_checkout(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), history_id, str(bob_co))
    # Bob's niche is now CACHED with HEAD at A

    # Alice: commit B, push
    (alice_co / "b.txt").write_text("b\n")
    publish(playground_dir, PARTICIPANT, TEAM, history_id, str(alice_co), message="B", signer=local_files_signer(TEAM))
    anyio.run(functools.partial(push_niche, playground_dir, PARTICIPANT, TEAM, history_id, LocalFolderStore(str(cloud)), signer=local_files_signer(TEAM)))

    # Bob: fetch B — parked_sha is B, HEAD is A, so _is_ancestor is exercised
    sha_B = anyio.run(functools.partial(fetch_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), history_id, PARTICIPANT, LocalFolderStore(str(cloud)), signer=local_files_signer(_team_for(PARTICIPANT_B)))).sha
    status_info = peer_update_status(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), "niche", history_id, PARTICIPANT)
    assert status_info["parked_sha"] == sha_B
    assert status_info["already_merged"] is False
    assert status_info["ready_to_merge"] is True

    # Bob re-registers, merges B, removes checkout again → already_merged=True
    add_checkout(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), history_id, str(bob_co))
    anyio.run(functools.partial(merge_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), history_id, PARTICIPANT, signer=local_files_signer(_team_for(PARTICIPANT_B))))
    remove_checkout(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), history_id, str(bob_co))

    status_info = peer_update_status(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), "niche", history_id, PARTICIPANT)
    assert status_info["already_merged"] is True
    assert status_info["ready_to_merge"] is False


def test_initial_history_pull(playground_dir):
    """pull_niche on a fresh local git dir (no prior commits) populates the checkout."""
    from cod_sync.store import LocalFolderStore
    from ssc_files.files import pull_niche

    playground, cloud, bob_root, niche = _full_sync_setup(playground_dir)

    # Bob: create a fresh niche git dir and attach a checkout — no prior commits
    from ssc_files.files import _niche_git_dir, _init_git_dir
    git_dir = _niche_git_dir(str(bob_root), _team_for(PARTICIPANT_B), niche)
    git_dir.mkdir(parents=True)
    _init_git_dir(git_dir)
    bob_co = playground / "co-bob"
    add_checkout(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, str(bob_co))

    anyio.run(functools.partial(pull_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, LocalFolderStore(str(cloud)), signer=local_files_signer(_team_for(PARTICIPANT_B))))

    assert (bob_co / "file.txt").exists()
    assert (bob_co / "file.txt").read_text() == "v1\n"


def test_initial_history_merge(playground_dir):
    """fetch_niche + add_checkout + merge_niche on a fresh git dir populates the checkout."""
    from cod_sync.store import LocalFolderStore
    playground, cloud, bob_root, niche = _full_sync_setup(playground_dir)

    anyio.run(functools.partial(fetch_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, PARTICIPANT, LocalFolderStore(str(cloud)), signer=local_files_signer(_team_for(PARTICIPANT_B))))
    bob_co = playground / "co-bob"
    add_checkout(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, str(bob_co))
    anyio.run(functools.partial(merge_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, PARTICIPANT, signer=local_files_signer(_team_for(PARTICIPANT_B))))

    assert (bob_co / "file.txt").exists()
    assert (bob_co / "file.txt").read_text() == "v1\n"


def test_merge_conflict_paths_in_user_checkout(playground_dir):
    """niche_conflict_paths returns conflicted filenames after a merge conflict."""
    from cod_sync.store import LocalFolderStore
    from ssc_files.files import MergeConflictError, niche_conflict_paths, push_niche

    playground = pathlib.Path(playground_dir)

    # Alice and Bob both start from the same base commit
    _init(playground_dir)
    conflict_id = create_niche(playground_dir, PARTICIPANT, TEAM, "conflict", signer=local_files_signer(TEAM))
    alice_co = playground / "co-alice"
    add_checkout(playground_dir, PARTICIPANT, TEAM, conflict_id, str(alice_co))
    (alice_co / "shared.txt").write_text("base\n")
    publish(playground_dir, PARTICIPANT, TEAM, conflict_id, str(alice_co), message="base", signer=local_files_signer(TEAM))

    cloud = playground / "cloud"
    cloud.mkdir()
    anyio.run(functools.partial(push_niche, playground_dir, PARTICIPANT, TEAM, conflict_id, LocalFolderStore(str(cloud)), signer=local_files_signer(TEAM)))

    bob_root = playground / "files-bob"
    init_files(str(bob_root), PARTICIPANT_B)
    anyio.run(functools.partial(fetch_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), conflict_id, PARTICIPANT, LocalFolderStore(str(cloud)), signer=local_files_signer(_team_for(PARTICIPANT_B))))
    bob_co = playground / "co-bob"
    add_checkout(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), conflict_id, str(bob_co))
    anyio.run(functools.partial(merge_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), conflict_id, PARTICIPANT, signer=local_files_signer(_team_for(PARTICIPANT_B))))

    # Both Alice and Bob modify the same file divergently and push/re-fetch
    (alice_co / "shared.txt").write_text("alice edit\n")
    publish(playground_dir, PARTICIPANT, TEAM, conflict_id, str(alice_co), message="alice", signer=local_files_signer(TEAM))
    anyio.run(functools.partial(push_niche, playground_dir, PARTICIPANT, TEAM, conflict_id, LocalFolderStore(str(cloud)), signer=local_files_signer(TEAM)))

    (bob_co / "shared.txt").write_text("bob edit\n")
    publish(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), conflict_id, str(bob_co), message="bob", signer=local_files_signer(_team_for(PARTICIPANT_B)))

    anyio.run(functools.partial(fetch_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), conflict_id, PARTICIPANT, LocalFolderStore(str(cloud)), signer=local_files_signer(_team_for(PARTICIPANT_B))))

    with pytest.raises(MergeConflictError):
        anyio.run(functools.partial(merge_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), conflict_id, PARTICIPANT, signer=local_files_signer(_team_for(PARTICIPANT_B))))

    conflict_files = niche_conflict_paths(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), conflict_id)
    assert "shared.txt" in conflict_files

    # Publishing now would send Bob's teammates the conflict markers.
    from ssc_files.files import UnresolvedConflictError
    save = functools.partial(
        publish, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), conflict_id, str(bob_co),
        signer=local_files_signer(_team_for(PARTICIPANT_B)))
    with pytest.raises(UnresolvedConflictError, match="Both versions are still in: shared.txt"):
        save()
    assert niche_conflict_paths(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), conflict_id) == conflict_files
    (bob_co / "shared.txt").write_text("both edits\n")
    (bob_co / "git-notes.txt").write_text("<<<<<<< HEAD\nhow a conflict looks\n>>>>>>> theirs\n")
    save()
    assert not niche_conflict_paths(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), conflict_id)


def test_stale_bundle_guard(playground_dir):
    """pull_niche raises RuntimeError when the remote has no content, leaving the checkout unchanged."""
    from cod_sync.store import LocalFolderStore
    from ssc_files.files import pull_niche

    playground, cloud, bob_root, niche = _full_sync_setup(playground_dir)

    # Bob: initial pull succeeds
    from ssc_files.files import _niche_git_dir, _init_git_dir
    git_dir = _niche_git_dir(str(bob_root), _team_for(PARTICIPANT_B), niche)
    git_dir.mkdir(parents=True)
    _init_git_dir(git_dir)
    bob_co = playground / "co-bob"
    add_checkout(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, str(bob_co))
    anyio.run(functools.partial(pull_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, LocalFolderStore(str(cloud)), signer=local_files_signer(_team_for(PARTICIPANT_B))))
    assert (bob_co / "file.txt").read_text() == "v1\n"

    # Now point pull at an empty store, which publishes no head at all.
    empty_cloud = playground / "cloud-empty"
    empty_cloud.mkdir()
    with pytest.raises(NoPublishedHeadError):
        anyio.run(functools.partial(pull_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, LocalFolderStore(str(empty_cloud)), signer=local_files_signer(_team_for(PARTICIPANT_B))))

    # Checkout is unchanged
    assert (bob_co / "file.txt").read_text() == "v1\n"


def test_niche_conflict_paths_stale_and_cached(playground_dir):
    """niche_conflict_paths follows the unified policy for all no-checkout cases."""
    import shutil
    from ssc_files.files import (
        MergeConflictError,
        StaleCheckoutError,
        _niche_git_dir,
        niche_conflict_paths,
    )

    playground = pathlib.Path(playground_dir)
    _init(playground_dir)
    cptest_id = create_niche(playground_dir, PARTICIPANT, TEAM, "cptest", signer=local_files_signer(TEAM))
    co = playground / "co-cptest"
    add_checkout(playground_dir, PARTICIPANT, TEAM, cptest_id, str(co))
    (co / "f.txt").write_text("x\n")
    publish(playground_dir, PARTICIPANT, TEAM, cptest_id, str(co), message="init", signer=local_files_signer(TEAM))
    git_dir = _niche_git_dir(playground_dir, TEAM, cptest_id)

    # Grab a valid commit SHA to use as a synthetic MERGE_HEAD
    from cod_sync.git import gitCmd
    sha = gitCmd(["--git-dir", str(git_dir), "rev-parse", "HEAD"]).stdout.strip()

    # Sub-case A — CACHED, no MERGE_HEAD: remove_checkout → []
    remove_checkout(playground_dir, PARTICIPANT, TEAM, cptest_id, str(co))
    assert niche_conflict_paths(playground_dir, PARTICIPANT, TEAM, cptest_id) == []

    # Sub-case B — CACHED, MERGE_HEAD present → NoCheckoutError
    (git_dir / "MERGE_HEAD").write_text(sha + "\n")
    with pytest.raises(NoCheckoutError):
        niche_conflict_paths(playground_dir, PARTICIPANT, TEAM, cptest_id)
    (git_dir / "MERGE_HEAD").unlink()

    # Re-register checkout for the stale cases
    add_checkout(playground_dir, PARTICIPANT, TEAM, cptest_id, str(co))

    # Sub-case C — stale (dir deleted), no MERGE_HEAD → []
    shutil.rmtree(str(co))
    assert niche_conflict_paths(playground_dir, PARTICIPANT, TEAM, cptest_id) == []

    # Sub-case D — stale (dir deleted), MERGE_HEAD present → StaleCheckoutError
    (git_dir / "MERGE_HEAD").write_text(sha + "\n")
    with pytest.raises(StaleCheckoutError):
        niche_conflict_paths(playground_dir, PARTICIPANT, TEAM, cptest_id)


def test_cwd_preserved_across_files_operations(playground_dir):
    """os.getcwd() is identical before and after every files operation that touches git."""
    import os
    from cod_sync.store import LocalFolderStore
    from ssc_files.files import (
        merge_registry,
        push_niche,
        pull_niche,
        push_registry,
    )

    playground = pathlib.Path(playground_dir)
    _init(playground_dir)
    niche = create_niche(playground_dir, PARTICIPANT, TEAM, "cwdtest", signer=local_files_signer(TEAM))
    alice_co = playground / "co-alice"
    add_checkout(playground_dir, PARTICIPANT, TEAM, niche, str(alice_co))
    (alice_co / "cwd.txt").write_text("cwd\n")
    publish(playground_dir, PARTICIPANT, TEAM, niche, str(alice_co), message="init", signer=local_files_signer(TEAM))

    cloud_niche = playground / "cloud-niche"
    cloud_niche.mkdir()
    cloud_reg = playground / "cloud-reg"
    cloud_reg.mkdir()

    cwd_before = os.getcwd()

    anyio.run(functools.partial(push_niche, playground_dir, PARTICIPANT, TEAM, niche, LocalFolderStore(str(cloud_niche)), signer=local_files_signer(TEAM)))
    assert os.getcwd() == cwd_before

    anyio.run(functools.partial(push_registry, playground_dir, PARTICIPANT, TEAM, LocalFolderStore(str(cloud_reg)), signer=local_files_signer(TEAM)))
    assert os.getcwd() == cwd_before

    bob_root = playground / "files-bob"
    init_files(str(bob_root), PARTICIPANT_B)

    anyio.run(functools.partial(fetch_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, PARTICIPANT, LocalFolderStore(str(cloud_niche)), signer=local_files_signer(_team_for(PARTICIPANT_B))))
    assert os.getcwd() == cwd_before

    bob_co = playground / "co-bob"
    add_checkout(str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, str(bob_co))
    anyio.run(functools.partial(merge_niche, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), niche, PARTICIPANT, signer=local_files_signer(_team_for(PARTICIPANT_B))))
    assert os.getcwd() == cwd_before

    # pull_niche (initial pull path)
    bob2_root = playground / "files-bob2"
    init_files(str(bob2_root), PARTICIPANT_C)
    from ssc_files.files import _niche_git_dir, _init_git_dir
    git_dir2 = _niche_git_dir(str(bob2_root), _team_for(PARTICIPANT_C), niche)
    git_dir2.mkdir(parents=True)
    _init_git_dir(git_dir2)
    bob2_co = playground / "co-bob2"
    add_checkout(str(bob2_root), PARTICIPANT_C, _team_for(PARTICIPANT_C), niche, str(bob2_co))
    anyio.run(functools.partial(pull_niche, str(bob2_root), PARTICIPANT_C, _team_for(PARTICIPANT_C), niche, LocalFolderStore(str(cloud_niche)), signer=local_files_signer(_team_for(PARTICIPANT_C))))
    assert os.getcwd() == cwd_before

    # merge_registry (covers _cod_merge_ref via registry path)
    from ssc_files.files import fetch_registry
    anyio.run(functools.partial(fetch_registry, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), PARTICIPANT, LocalFolderStore(str(cloud_reg)), signer=local_files_signer(_team_for(PARTICIPANT_B))))
    assert os.getcwd() == cwd_before
    anyio.run(functools.partial(merge_registry, str(bob_root), PARTICIPANT_B, _team_for(PARTICIPANT_B), PARTICIPANT, signer=local_files_signer(_team_for(PARTICIPANT_B))))
    assert os.getcwd() == cwd_before

    # Failure path: pull_niche on an empty store raises but leaves CWD unchanged
    empty_cloud = playground / "cloud-empty"
    empty_cloud.mkdir()
    with pytest.raises(NoPublishedHeadError):
        anyio.run(functools.partial(pull_niche, str(bob2_root), PARTICIPANT_C, _team_for(PARTICIPANT_C), niche, LocalFolderStore(str(empty_cloud)), signer=local_files_signer(_team_for(PARTICIPANT_C))))
    assert os.getcwd() == cwd_before
