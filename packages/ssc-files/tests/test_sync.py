import functools
import anyio
from test_support import local_files_signer
import pathlib
import shutil
import subprocess

import pytest
from cod_sync.format import LinkFormatError
from cod_sync.protocol import ChainError, PublicationIntegrationRequiredError, parked_ref_name
from cod_sync.store import LocalFolderStore, StoreTransportError
from ssc_files import files, sync
from ssc_files.files import (
    MergeWouldConflictError,
    NicheResidency,
    _niche_git_dir,
    _registry_git_dir,
    _resolve_ref,
    FilesMaterializationContext,
    add_checkout,
    create_niche,
    fetch_niche,
    fetch_self_niche,
    init_files,
    materialize_team,
    merge_niche,
    merge_self_niche,
    publish,
    push_niche,
    push_registry,
)

PARTICIPANT = "bb" * 16
TEAM_ID = "33" * 16
TEAM = FilesMaterializationContext(PARTICIPANT, TEAM_ID, "22" * 16, "SyncTeam")


def test_sync_niche_between_devices(playground_dir):
    playground = pathlib.Path(playground_dir)
    cloud_dir = playground / "cloud"
    cloud_dir.mkdir()

    # --- Device A: create and populate a niche ---
    root_a = str(playground / "device-a")
    init_files(root_a, PARTICIPANT)
    materialize_team(root_a, TEAM)
    photos_id = create_niche(root_a, PARTICIPANT, TEAM, "photos", signer=local_files_signer(TEAM))
    checkout_a = str(playground / "checkout-a" / "photos")
    add_checkout(root_a, PARTICIPANT, TEAM, photos_id, checkout_a)

    (pathlib.Path(checkout_a) / "sunset.jpg").write_bytes(b"fake-sunset-data")
    (pathlib.Path(checkout_a) / "beach.jpg").write_bytes(b"fake-beach-data")
    publish(root_a, PARTICIPANT, TEAM, photos_id, checkout_a, message="add photos", signer=local_files_signer(TEAM))

    anyio.run(functools.partial(push_niche, root_a, PARTICIPANT, TEAM, photos_id, LocalFolderStore(str(cloud_dir)), signer=local_files_signer(TEAM)))

    # --- Device B: join flow: fetch → attach checkout → merge ---
    root_b = str(playground / "device-b")
    init_files(root_b, PARTICIPANT)
    materialize_team(root_b, TEAM)
    checkout_b = str(playground / "checkout-b" / "photos")

    anyio.run(functools.partial(fetch_niche, root_b, PARTICIPANT, TEAM, photos_id, PARTICIPANT, LocalFolderStore(str(cloud_dir)), signer=local_files_signer(TEAM)))
    add_checkout(root_b, PARTICIPANT, TEAM, photos_id, checkout_b)
    anyio.run(functools.partial(merge_niche, root_b, PARTICIPANT, TEAM, photos_id, PARTICIPANT, signer=local_files_signer(TEAM)))

    # --- Assert both checkouts have the same files ---
    sunset_b = pathlib.Path(checkout_b) / "sunset.jpg"
    beach_b = pathlib.Path(checkout_b) / "beach.jpg"

    assert sunset_b.exists(), "sunset.jpg missing on device B"
    assert beach_b.exists(), "beach.jpg missing on device B"
    assert sunset_b.read_bytes() == b"fake-sunset-data"
    assert beach_b.read_bytes() == b"fake-beach-data"


# ---------------------------------------------------------------------------
# sync-layer NoCheckoutError residency propagation
# ---------------------------------------------------------------------------


def test_merge_via_hub_no_checkout_cached_preserves_residency(playground_dir, monkeypatch):
    """sync.merge_via_hub raises sync.NoCheckoutError with CACHED residency
    when the niche git dir exists locally but no checkout is registered.

    Tests the preflight path in merge_via_hub: it calls files.get_checkout,
    detects None, calls files.niche_residency, and wraps the result in the
    sync-layer exception — so residency survives the files->sync boundary.
    """
    root = str(pathlib.Path(playground_dir) / "files")
    init_files(root, PARTICIPANT)
    materialize_team(root, TEAM)
    create_niche(root, PARTICIPANT, TEAM, "files", signer=local_files_signer(TEAM))
    # No add_checkout: niche git dir exists but no checkout row → CACHED.

    with pytest.raises(sync.NoCheckoutError) as exc_info:
        anyio.run(sync.merge_via_hub, root, PARTICIPANT, TEAM.team_name, "files", "some-peer-id")

    err = exc_info.value
    assert err.residency is NicheResidency.CACHED
    assert "attach" in str(err).lower()


def test_merge_via_hub_no_checkout_remote_only_preserves_residency(playground_dir, monkeypatch):
    """sync.merge_via_hub raises sync.NoCheckoutError with REMOTE_ONLY residency
    when the niche has no local git dir at all.
    """
    root = str(pathlib.Path(playground_dir) / "files")
    init_files(root, PARTICIPANT)
    materialize_team(root, TEAM)
    # No create_niche: no git dir → REMOTE_ONLY.

    with pytest.raises(sync.NoCheckoutError) as exc_info:
        anyio.run(sync.merge_via_hub, root, PARTICIPANT, TEAM.team_name, "ab" * 16, "some-peer-id")

    err = exc_info.value
    assert err.residency is NicheResidency.REMOTE_ONLY
    assert "fetch" in str(err).lower()


# ---------------------------------------------------------------------------
# Self-store integration over parked refs
# ---------------------------------------------------------------------------


def _git(git_dir, *args):
    return subprocess.run(
        ["git", "--git-dir", str(git_dir), *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def _two_device_conflict(playground_dir):
    """Set up two devices of one participant sharing one cloud folder.

    Both devices hold the same niche history and both have local work the
    other has not seen. Returns the pieces the self-store tests need.
    """
    playground = pathlib.Path(playground_dir)
    cloud_dir = playground / "cloud"
    cloud_dir.mkdir()

    root_a = str(playground / "device-a")
    init_files(root_a, PARTICIPANT)
    materialize_team(root_a, TEAM)
    niche = create_niche(root_a, PARTICIPANT, TEAM, "notes", signer=local_files_signer(TEAM))
    checkout_a = pathlib.Path(playground) / "checkout-a"
    add_checkout(root_a, PARTICIPANT, TEAM, niche, str(checkout_a))
    (checkout_a / "shared.txt").write_text("v1\n")
    publish(root_a, PARTICIPANT, TEAM, niche, str(checkout_a), message="v1", signer=local_files_signer(TEAM))
    anyio.run(functools.partial(push_niche, root_a, PARTICIPANT, TEAM, niche, LocalFolderStore(str(cloud_dir)), signer=local_files_signer(TEAM)))

    root_b = str(playground / "device-b")
    init_files(root_b, PARTICIPANT)
    materialize_team(root_b, TEAM)
    checkout_b = pathlib.Path(playground) / "checkout-b"
    anyio.run(functools.partial(fetch_niche, root_b, PARTICIPANT, TEAM, niche, PARTICIPANT, LocalFolderStore(str(cloud_dir)), signer=local_files_signer(TEAM)))
    add_checkout(root_b, PARTICIPANT, TEAM, niche, str(checkout_b))
    anyio.run(functools.partial(merge_niche, root_b, PARTICIPANT, TEAM, niche, PARTICIPANT, signer=local_files_signer(TEAM)))

    return {
        "niche": niche,
        "cloud_dir": cloud_dir,
        "root_a": root_a,
        "checkout_a": checkout_a,
        "root_b": root_b,
        "checkout_b": checkout_b,
    }


def _diverge(env, *, a_text, b_text):
    """Give each device one new commit and let device A win the cloud head."""
    (env["checkout_a"] / "a.txt").write_text(a_text)
    publish(env["root_a"], PARTICIPANT, TEAM, env["niche"], str(env["checkout_a"]), message="a", signer=local_files_signer(TEAM))
    anyio.run(functools.partial(push_niche, env["root_a"], PARTICIPANT, TEAM, env["niche"], LocalFolderStore(str(env["cloud_dir"])), signer=local_files_signer(TEAM)))

    (env["checkout_b"] / "b.txt").write_text(b_text)
    publish(env["root_b"], PARTICIPANT, TEAM, env["niche"], str(env["checkout_b"]), message="b", signer=local_files_signer(TEAM))
    with pytest.raises(PublicationIntegrationRequiredError) as exc_info:
        anyio.run(functools.partial(push_niche, env["root_b"], PARTICIPANT, TEAM, env["niche"], LocalFolderStore(str(env["cloud_dir"])), signer=local_files_signer(TEAM)))
    return exc_info.value


def test_merge_self_integrates_a_parked_sibling_device_head(playground_dir):
    """A refused push parks the competing head; a later call finds it by scan.

    The integration operation is given nothing from the failed publication —
    no link UID, no head, no error object — because in production it runs in a
    separate process. It has to rediscover the outstanding conflict from the
    refs alone.
    """
    env = _two_device_conflict(playground_dir)
    failure = _diverge(env, a_text="from A\n", b_text="from B\n")

    # The refused publication left device B's files untouched.
    assert not (env["checkout_b"] / "a.txt").exists()
    assert (env["checkout_b"] / "b.txt").read_text() == "from B\n"

    # A separate process finds the parked head: it is a ref on disk, not a
    # field on an exception that died with the publishing process.
    git_dir = _niche_git_dir(env["root_b"], TEAM, env["niche"])
    parked = _git(
        git_dir, "rev-parse", "--verify", parked_ref_name(failure.observed_link_uid)
    )
    assert parked == failure.observed_head

    result = anyio.run(sync.merge_self, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])

    assert result.merged_anything
    assert result.niche_shas == [failure.observed_head]
    assert (env["checkout_b"] / "a.txt").read_text() == "from A\n"
    assert (env["checkout_b"] / "b.txt").read_text() == "from B\n"

    # Nothing is outstanding now, and the ref is not merged a second time.
    again = anyio.run(sync.merge_self, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])
    assert again.niche_shas == []
    assert not again.merged_anything


def test_self_conflict_status_tracks_what_merge_self_would_integrate(playground_dir):
    """A surface can offer the integration only while something is outstanding.

    The status is read from the parked refs, not from the publication result,
    so it is still true in the process that renders the page after the one
    that pushed.
    """
    env = _two_device_conflict(playground_dir)
    assert not sync.self_conflict_status(
        env["root_b"], PARTICIPANT, TEAM, env["niche"]
    ).outstanding

    failure = _diverge(env, a_text="from A\n", b_text="from B\n")

    status = sync.self_conflict_status(env["root_b"], PARTICIPANT, TEAM, env["niche"])
    assert status.outstanding
    assert status.niche_shas == [failure.observed_head]

    anyio.run(sync.merge_self, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])
    assert not sync.self_conflict_status(
        env["root_b"], PARTICIPANT, TEAM, env["niche"]
    ).outstanding


def test_web_offers_and_runs_the_self_store_merge(playground_dir, monkeypatch):
    """The web surface's only self-store action is one that exists.

    A refused push names no CLI command in the browser; it points at the
    Merge Changes button the same page renders, and that button runs the
    local integration without contacting the Hub.
    """
    from fastapi.testclient import TestClient
    from ssc_files.web import create_app

    monkeypatch.setenv(
        "SMALL_SEA_FILES_CONFIG", str(pathlib.Path(playground_dir) / "files.toml")
    )
    env = _two_device_conflict(playground_dir)
    failure = _diverge(env, a_text="from A\n", b_text="from B\n")

    async def _refused_push(*_args, **_kwargs):
        raise sync.PushConflictError(
            "niche",
            failure,
            f"`ssc-files merge --from-self {TEAM.team_name} notes`",
        )

    class _NoHubClient:
        def get(self, *_args, **_kwargs):
            raise AssertionError("the local self merge contacted the Hub")

    monkeypatch.setattr(sync, "push_via_hub", _refused_push)

    client = TestClient(
        create_app(env["root_b"], PARTICIPANT, _http_client=_NoHubClient())
    )
    refused = client.post(f"/teams/{TEAM.team_name}/niches/{env['niche']}/push")
    assert refused.status_code == 200
    assert "Merge Changes" in refused.text
    assert "ssc-files merge" not in refused.text

    # A cached session makes peer rendering eligible to use the Hub. The
    # local merge response must defer that separate refresh instead.
    sync.store_session_token(TEAM.team_name, "cached-token")

    merged = client.post(f"/teams/{TEAM.team_name}/niches/{env['niche']}/merge-self")
    assert merged.status_code == 200
    assert "Push again to publish the result." in merged.text
    assert (env["checkout_b"] / "a.txt").read_text() == "from A\n"

    # Nothing is outstanding now, so the action is no longer offered.
    assert "Merge Changes" not in merged.text


def _split_shared_file(env, *, base, a_text, b_text, attributes=None):
    """Give both devices one base, then a different edit each; B parks A's head."""
    def save(device, text, message):
        (env[f"checkout_{device}"] / "shared.txt").write_text(text)
        publish(env[f"root_{device}"], PARTICIPANT, TEAM, env["niche"], str(env[f"checkout_{device}"]),
                message=message, signer=local_files_signer(TEAM))

    def push(device):
        anyio.run(functools.partial(push_niche, env[f"root_{device}"], PARTICIPANT, TEAM, env["niche"],
                                    LocalFolderStore(str(env["cloud_dir"])), signer=local_files_signer(TEAM)))

    if attributes is not None:
        (env["checkout_a"] / ".gitattributes").write_text(attributes)
    save("a", base, "base")
    push("a")
    anyio.run(functools.partial(fetch_self_niche, env["root_b"], PARTICIPANT, TEAM, env["niche"],
                                LocalFolderStore(str(env["cloud_dir"])), signer=local_files_signer(TEAM)))
    anyio.run(sync.merge_self, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])
    save("a", a_text, "a")
    push("a")
    save("b", b_text, "b")
    with pytest.raises(PublicationIntegrationRequiredError) as exc_info:
        push("b")
    return exc_info.value.observed_head


_merge_self_refusing = functools.partial(sync.merge_self, refuse_conflicts=True)


def test_merge_self_refusing_conflicts_combines_separate_lines(playground_dir):
    env = _two_device_conflict(playground_dir)
    base = "one\ntwo\nthree\nfour\nfive\n"
    a_head = _split_shared_file(
        env, base=base, a_text=base.replace("one", "ONE"), b_text=base.replace("five", "FIVE"))

    result = anyio.run(_merge_self_refusing, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])

    assert result.niche_shas == [a_head]
    assert (env["checkout_b"] / "shared.txt").read_text() == "ONE\ntwo\nthree\nfour\nFIVE\n"


@pytest.mark.parametrize("a_text, b_text, attributes", [
    ("from A\n", "from B\n", None),
    # These would combine as text, but the folder says never to.
    ("ONE\n2\n3\n4\nfive\n", "one\n2\n3\n4\nFIVE\n", "*.txt -merge\n"),
])
def test_merge_self_refusing_conflicts_changes_nothing(playground_dir, a_text, b_text, attributes):
    """Neither the niche nor a registry head that would merge on its own moves."""
    env = _two_device_conflict(playground_dir)
    a_head = _split_shared_file(
        env, base="one\n2\n3\n4\nfive\n", a_text=a_text, b_text=b_text, attributes=attributes)
    # B needs a registry with history, and a parked registry head ahead of it.
    create_niche(env["root_b"], PARTICIPANT, TEAM, "other", signer=local_files_signer(TEAM))
    registry_git = _registry_git_dir(env["root_b"], TEAM)
    registry_head = _git(registry_git, "rev-parse", "HEAD")
    _git(registry_git, "update-ref", "refs/cod-sync/parked/registry", _git(
        registry_git, "commit-tree", _git(registry_git, "rev-parse", "HEAD^{tree}"),
        "-p", registry_head, "-m", "parked registry head"))
    niche_git = _niche_git_dir(env["root_b"], TEAM, env["niche"])
    niche_head = _git(niche_git, "rev-parse", "HEAD")

    with pytest.raises(sync.WouldConflictError) as exc_info:
        anyio.run(_merge_self_refusing, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])

    assert exc_info.value.scope == "niche"
    assert exc_info.value.paths == ["shared.txt"]
    assert _git(niche_git, "rev-parse", "HEAD") == niche_head
    assert _resolve_ref(niche_git, "MERGE_HEAD") is None
    assert (env["checkout_b"] / "shared.txt").read_text() == b_text
    assert _git(registry_git, "rev-parse", "HEAD") == registry_head
    status = sync.self_conflict_status(env["root_b"], PARTICIPANT, TEAM, env["niche"])
    assert status.niche_shas == [a_head]

    # Without the option the same merge conflicts, so the refusal was right.
    with pytest.raises(sync.PullConflictError):
        anyio.run(sync.merge_self, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])


def test_registry_refusal_when_niche_also_diverged(playground_dir):
    env = _two_device_conflict(playground_dir)
    _diverge(env, a_text="a", b_text="b")
    root = env["root_b"]
    create_niche(root, PARTICIPANT, TEAM, "other", signer=local_files_signer(TEAM))
    registry = _registry_git_dir(root, TEAM)
    head = _git(registry, "rev-parse", "HEAD")
    tree = _git(registry, "rev-parse", "HEAD^{tree}")
    for name in ("first", "second"):
        parked = _git(registry, "commit-tree", tree, "-p", head, "-m", name)
        _git(registry, "update-ref", f"refs/cod-sync/parked/{name}", parked)

    with pytest.raises(sync.WouldConflictError) as refusal:
        anyio.run(_merge_self_refusing, root, PARTICIPANT, TEAM.team_name, env["niche"])
    assert refusal.value.scope == "registry"
    assert refusal.value.paths == []
    assert _git(registry, "rev-parse", "HEAD") == head
    assert sync.self_conflict_status(root, PARTICIPANT, TEAM, env["niche"]).niche_shas


def test_merge_conflict_reports_the_plain_file_name(playground_dir):
    env = _two_device_conflict(playground_dir)
    name = "caf\u00e9 menu.txt"
    for device, text in (("a", "from A\n"), ("b", "from B\n")):
        (env[f"checkout_{device}"] / name).write_text(text)
    _diverge(env, a_text="a\n", b_text="b\n")

    with pytest.raises(sync.PullConflictError) as exc_info:
        anyio.run(sync.merge_self, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])
    assert exc_info.value.paths == [name]


def test_merge_self_refusing_conflicts_refuses_two_unrelated_heads(playground_dir):
    """Each head merges cleanly with B's work, but the two conflict with each other."""
    env = _two_device_conflict(playground_dir)
    base = "one\ntwo\nthree\nfour\nfive\n"
    b_text = base.replace("five", "FIVE")
    first = _split_shared_file(env, base=base, a_text=base.replace("one", "ONE"), b_text=b_text)

    # Rewind A to the base and change the same line another way.
    a_git = _niche_git_dir(env["root_a"], TEAM, env["niche"])
    _git(a_git, "--work-tree", str(env["checkout_a"]), "reset", "--hard", f"{first}^")
    (env["checkout_a"] / "shared.txt").write_text(base.replace("one", "uno"))
    publish(env["root_a"], PARTICIPANT, TEAM, env["niche"], str(env["checkout_a"]),
            message="another a", signer=local_files_signer(TEAM))
    second = _git(a_git, "rev-parse", "HEAD")
    niche_git = _niche_git_dir(env["root_b"], TEAM, env["niche"])
    _git(niche_git, "fetch", str(a_git), "main:refs/cod-sync/parked/zz-second")
    niche_head = _git(niche_git, "rev-parse", "HEAD")

    def assert_unchanged():
        assert _git(niche_git, "rev-parse", "HEAD") == niche_head
        assert _resolve_ref(niche_git, "MERGE_HEAD") is None
        assert (env["checkout_b"] / "shared.txt").read_text() == b_text
        status = sync.self_conflict_status(env["root_b"], PARTICIPANT, TEAM, env["niche"])
        assert sorted(status.niche_shas) == sorted([first, second])

    with pytest.raises(sync.WouldConflictError) as exc_info:
        anyio.run(_merge_self_refusing, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])
    assert exc_info.value.paths == []
    assert_unchanged()

    # merge_self_niche makes the same promise to a caller that skips the preflight.
    with pytest.raises(MergeWouldConflictError):
        anyio.run(functools.partial(
            merge_self_niche, env["root_b"], PARTICIPANT, TEAM, env["niche"],
            signer=local_files_signer(TEAM), refuse_conflicts=True))
    assert_unchanged()


def test_merge_self_leaves_an_already_integrated_parked_ref_alone(playground_dir):
    """Two parked refs, one already absorbed: only the outstanding one merges.

    Parked refs are immutable and never swept, so by the second conflict the
    namespace holds more than one ref and the ancestry test is the only thing
    that says which conflict is still open.
    """
    env = _two_device_conflict(playground_dir)
    first = _diverge(env, a_text="from A\n", b_text="from B\n")
    anyio.run(sync.merge_self, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])

    # Device B publishes the merge; device A gets ahead again.
    anyio.run(functools.partial(push_niche, env["root_b"], PARTICIPANT, TEAM, env["niche"], LocalFolderStore(str(env["cloud_dir"])), signer=local_files_signer(TEAM)))
    (env["checkout_a"] / "a2.txt").write_text("from A again\n")
    publish(env["root_a"], PARTICIPANT, TEAM, env["niche"], str(env["checkout_a"]), message="a2", signer=local_files_signer(TEAM))
    with pytest.raises(PublicationIntegrationRequiredError):
        # Device A has not seen B's merge commit, so its own push is refused
        # and it parks B's head; pull it in so A can win the race again.
        anyio.run(functools.partial(push_niche, env["root_a"], PARTICIPANT, TEAM, env["niche"], LocalFolderStore(str(env["cloud_dir"])), signer=local_files_signer(TEAM)))
    anyio.run(sync.merge_self, env["root_a"], PARTICIPANT, TEAM.team_name, env["niche"])
    anyio.run(functools.partial(push_niche, env["root_a"], PARTICIPANT, TEAM, env["niche"], LocalFolderStore(str(env["cloud_dir"])), signer=local_files_signer(TEAM)))

    (env["checkout_b"] / "b2.txt").write_text("from B again\n")
    publish(env["root_b"], PARTICIPANT, TEAM, env["niche"], str(env["checkout_b"]), message="b2", signer=local_files_signer(TEAM))
    with pytest.raises(PublicationIntegrationRequiredError) as exc_info:
        anyio.run(functools.partial(push_niche, env["root_b"], PARTICIPANT, TEAM, env["niche"], LocalFolderStore(str(env["cloud_dir"])), signer=local_files_signer(TEAM)))
    second = exc_info.value

    git_dir = _niche_git_dir(env["root_b"], TEAM, env["niche"])
    assert _resolve_ref(git_dir, parked_ref_name(first.observed_link_uid)) is not None
    assert _resolve_ref(git_dir, parked_ref_name(second.observed_link_uid)) is not None

    result = anyio.run(sync.merge_self, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])
    assert result.niche_shas == [second.observed_head]
    assert (env["checkout_b"] / "a2.txt").read_text() == "from A again\n"


def test_merge_self_merges_a_descendant_before_its_parked_ancestor(playground_dir):
    """An older parked head cannot create a conflict its descendant avoids."""
    env = _two_device_conflict(playground_dir)

    (env["checkout_a"] / "shared.txt").write_text("intermediate\n")
    publish(env["root_a"], PARTICIPANT, TEAM, env["niche"], str(env["checkout_a"]), message="a1", signer=local_files_signer(TEAM))
    anyio.run(functools.partial(push_niche, env["root_a"], PARTICIPANT, TEAM, env["niche"], LocalFolderStore(str(env["cloud_dir"])), signer=local_files_signer(TEAM)))

    (env["checkout_b"] / "shared.txt").write_text("resolved\n")
    publish(env["root_b"], PARTICIPANT, TEAM, env["niche"], str(env["checkout_b"]), message="b", signer=local_files_signer(TEAM))
    with pytest.raises(PublicationIntegrationRequiredError) as first_info:
        anyio.run(functools.partial(push_niche, env["root_b"], PARTICIPANT, TEAM, env["niche"], LocalFolderStore(str(env["cloud_dir"])), signer=local_files_signer(TEAM)))

    (env["checkout_a"] / "shared.txt").write_text("resolved\n")
    publish(env["root_a"], PARTICIPANT, TEAM, env["niche"], str(env["checkout_a"]), message="a2", signer=local_files_signer(TEAM))
    anyio.run(functools.partial(push_niche, env["root_a"], PARTICIPANT, TEAM, env["niche"], LocalFolderStore(str(env["cloud_dir"])), signer=local_files_signer(TEAM)))
    with pytest.raises(PublicationIntegrationRequiredError) as second_info:
        anyio.run(functools.partial(push_niche, env["root_b"], PARTICIPANT, TEAM, env["niche"], LocalFolderStore(str(env["cloud_dir"])), signer=local_files_signer(TEAM)))

    first = first_info.value
    second = second_info.value
    git_dir = _niche_git_dir(env["root_b"], TEAM, env["niche"])
    _git(
        git_dir, "merge-base", "--is-ancestor",
        first.observed_head, second.observed_head,
    )

    # Link UIDs are random, so give the ancestor the earlier ref name. A
    # ref-name-ordered implementation would try it first and conflict even
    # though the descendant has the same final content as local HEAD.
    _git(git_dir, "update-ref", "refs/cod-sync/parked/a", first.observed_head)
    _git(git_dir, "update-ref", "refs/cod-sync/parked/z", second.observed_head)
    _git(git_dir, "update-ref", "-d", parked_ref_name(first.observed_link_uid))
    _git(git_dir, "update-ref", "-d", parked_ref_name(second.observed_link_uid))

    status = sync.self_conflict_status(env["root_b"], PARTICIPANT, TEAM, env["niche"])
    assert status.niche_shas == [second.observed_head]

    result = anyio.run(sync.merge_self, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])

    assert result.niche_shas == [second.observed_head]
    assert (env["checkout_b"] / "shared.txt").read_text() == "resolved\n"


def test_merge_self_preflight_blocks_registry_when_niche_git_dir_is_missing(playground_dir):
    """A failed Git status cannot let the registry merge before the niche blocks."""
    playground = pathlib.Path(playground_dir)
    root = str(playground / "device")
    init_files(root, PARTICIPANT)
    materialize_team(root, TEAM)
    create_niche(root, PARTICIPANT, TEAM, "notes", signer=local_files_signer(TEAM))
    checkout = playground / "checkout"
    add_checkout(root, PARTICIPANT, TEAM, "notes", str(checkout))
    (checkout / "shared.txt").write_text("v1\n")
    publish(root, PARTICIPANT, TEAM, "notes", str(checkout), message="v1", signer=local_files_signer(TEAM))

    registry_git = _registry_git_dir(root, TEAM)
    registry_head = _git(registry_git, "rev-parse", "HEAD")
    registry_tree = _git(registry_git, "rev-parse", "HEAD^{tree}")
    parked_registry_head = _git(
        registry_git, "commit-tree", registry_tree,
        "-p", registry_head, "-m", "parked registry head",
    )
    _git(
        registry_git, "update-ref",
        "refs/cod-sync/parked/registry", parked_registry_head,
    )

    shutil.rmtree(_niche_git_dir(root, TEAM, "notes"))
    with pytest.raises(sync.DirtyCheckoutError):
        anyio.run(sync.merge_self, root, PARTICIPANT, TEAM.team_name, "notes")

    assert _git(registry_git, "rev-parse", "HEAD") == registry_head


def test_merge_self_reports_every_unusable_checkout_state(playground_dir):
    """CACHED, stale, and dirty checkouts each get a named result."""
    playground = pathlib.Path(playground_dir)
    root = str(playground / "device")
    init_files(root, PARTICIPANT)
    materialize_team(root, TEAM)

    # No git dir at all.
    with pytest.raises(sync.NoCheckoutError) as exc_info:
        anyio.run(sync.merge_self, root, PARTICIPANT, TEAM.team_name, "ab" * 16)
    assert exc_info.value.residency is NicheResidency.REMOTE_ONLY

    # Local history, no checkout attached.
    notes_id = create_niche(root, PARTICIPANT, TEAM, "notes", signer=local_files_signer(TEAM))
    with pytest.raises(sync.NoCheckoutError) as exc_info:
        anyio.run(sync.merge_self, root, PARTICIPANT, TEAM.team_name, notes_id)
    assert exc_info.value.residency is NicheResidency.CACHED

    checkout = playground / "checkout"
    add_checkout(root, PARTICIPANT, TEAM, notes_id, str(checkout))
    (checkout / "shared.txt").write_text("v1\n")
    publish(root, PARTICIPANT, TEAM, notes_id, str(checkout), message="v1", signer=local_files_signer(TEAM))

    # Dirty checkout.
    (checkout / "shared.txt").write_text("uncommitted\n")
    with pytest.raises(sync.DirtyCheckoutError) as dirty_info:
        anyio.run(sync.merge_self, root, PARTICIPANT, TEAM.team_name, notes_id)
    assert dirty_info.value.paths == ["shared.txt"]
    (checkout / "shared.txt").write_text("v1\n")

    # Registered checkout directory removed from disk.
    shutil.rmtree(checkout)
    with pytest.raises(sync.StaleCheckoutError) as stale_info:
        anyio.run(sync.merge_self, root, PARTICIPANT, TEAM.team_name, notes_id)
    assert stale_info.value.checkout_path == str(checkout)


def test_cli_init_saves_what_login_needs(monkeypatch, tmp_path):
    from click.testing import CliRunner

    from ssc_files.cli import cli

    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(tmp_path / "files.toml"))
    monkeypatch.chdir(tmp_path)
    init = ["init", "files", PARTICIPANT, "--hub-port", "1234"]
    assert CliRunner().invoke(cli, init).exit_code == 0
    config = sync.load_config()
    assert (config["files_root"], config["participant_hex"], config["hub_port"]) == (
        str(tmp_path / "files"), PARTICIPANT, 1234)

    # Running it again keeps a login; changing whose files these are drops it.
    sync.store_session_token("ProjectX", "aa" * 32)
    CliRunner().invoke(cli, init)
    assert sync.cached_session_token("ProjectX") == "aa" * 32
    CliRunner().invoke(cli, ["init", "files", "cc" * 16])
    assert not sync.load_config()["team_sessions"]


def test_cli_merge_requires_exactly_one_source(monkeypatch, tmp_path):
    """--from-teammate and --from-self are mutually exclusive, and one is required."""
    from click.testing import CliRunner

    from ssc_files.cli import cli

    config_file = tmp_path / "files.toml"
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(config_file))
    sync.save_config(
        {"files_root": str(tmp_path / "files"), "participant_hex": PARTICIPANT}
    )

    async def _unreachable(*_args, **_kwargs):
        raise AssertionError("no merge should run without a valid source")

    monkeypatch.setattr(sync, "merge_self", _unreachable)
    monkeypatch.setattr(sync, "merge_via_hub", _unreachable)

    runner = CliRunner()
    neither = runner.invoke(cli, ["merge", "ProjectX", "docs"])
    both = runner.invoke(
        cli, ["merge", "ProjectX", "docs", "--from-self", "--from-teammate", "cc" * 16]
    )

    assert neither.exit_code != 0
    assert both.exit_code != 0
    assert "exactly one" in neither.output
    assert "exactly one" in both.output


def test_cli_status_escapes_control_characters(monkeypatch):
    from click.testing import CliRunner
    from ssc_files import files
    from ssc_files.cli import cli

    name = 'café "menu"\n\x1b[2J.txt'
    plain = 'café "menu".txt'
    monkeypatch.setattr(sync, "resolve_team_context", lambda *_: TEAM)
    monkeypatch.setattr(files, "status", lambda *_: [
        {"status": "M", "path": plain}, {"status": "??", "path": name},
    ])
    result = CliRunner().invoke(cli, ["status", "root", PARTICIPANT, TEAM.team_name, "ab" * 16, "dest"])
    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == [f"  M  {plain}", f"  ??  {name!r}"]


def test_cli_merge_from_self_reports_nothing_parked(monkeypatch, tmp_path):
    config_file = tmp_path / "files.toml"
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(config_file))
    sync.save_config(
        {"files_root": str(tmp_path / "files"), "participant_hex": PARTICIPANT}
    )

    from click.testing import CliRunner

    from ssc_files.cli import cli

    async def _merge_self(*_a, **_k):
        return sync.SelfMergeResult(registry_shas=[], niche_shas=[])

    monkeypatch.setattr(sync, "merge_self", _merge_self)
    result = CliRunner().invoke(cli, ["merge", "ProjectX", "docs", "--from-self"])

    assert result.exit_code == 0, result.output
    assert "No parked changes" in result.output


def _cli_config(monkeypatch, tmp_path):
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(tmp_path / "files.toml"))
    sync.save_config(
        {"files_root": str(tmp_path / "files"), "participant_hex": PARTICIPANT}
    )


def test_cli_fetch_requires_exactly_one_source(monkeypatch, tmp_path):
    from click.testing import CliRunner

    from ssc_files.cli import cli

    _cli_config(monkeypatch, tmp_path)

    async def _unreachable(*_args, **_kwargs):
        raise AssertionError("no fetch should run without a valid source")

    monkeypatch.setattr(sync, "fetch_self_via_hub", _unreachable)
    monkeypatch.setattr(sync, "fetch_via_hub", _unreachable)

    runner = CliRunner()
    neither = runner.invoke(cli, ["fetch", "ProjectX", "docs"])
    both = runner.invoke(
        cli, ["fetch", "ProjectX", "docs", "--from-self", "--from-teammate", "cc" * 16]
    )

    assert neither.exit_code != 0
    assert both.exit_code != 0
    assert "exactly one" in neither.output
    assert "exactly one" in both.output


def test_cli_fetch_from_self_reports_both_heads(monkeypatch, tmp_path):
    from click.testing import CliRunner

    from ssc_files.cli import cli

    _cli_config(monkeypatch, tmp_path)
    calls = []

    async def _fetch(*args, **kwargs):
        calls.append(args)
        return sync.SelfFetchResult(registry_sha="a" * 40, niche_sha="b" * 40)

    monkeypatch.setattr(sync, "fetch_self_via_hub", _fetch)
    result = CliRunner().invoke(cli, ["fetch", "ProjectX", "docs", "--from-self"])

    assert result.exit_code == 0, result.output
    assert calls == [(str(tmp_path / "files"), PARTICIPANT, "ProjectX", "docs")]
    assert "aaaaaaaa" in result.output
    assert "bbbbbbbb" in result.output
    assert "merge --from-self" in result.output


@pytest.mark.parametrize("niche_only", [False, True])
@pytest.mark.parametrize("verdict, helped", [("missing_authority", True), ("bad_signature", False)])
def test_cli_fetch_from_self_says_what_to_do_about_missing_authority(monkeypatch, tmp_path, verdict, helped, niche_only):
    from click.testing import CliRunner

    from ssc_files.cli import cli

    _cli_config(monkeypatch, tmp_path)
    refusals = [{"commit": "c" * 40, "result": verdict, "reason": "why"}]

    async def _refused(*_args, **_kwargs):
        refused = sync.UnauthorizedHistoryError(sync.files.UnauthorizedHistoryError(tmp_path, "c" * 40, refusals))
        raise sync.SelfFetchPartialError("a" * 40, refused) if niche_only else refused

    monkeypatch.setattr(sync, "fetch_self_via_hub", _refused)
    result = CliRunner().invoke(cli, ["fetch", "ProjectX", "docs", "--from-self"])

    assert result.exit_code != 0
    assert ("open the Manager" in result.output) is helped
    assert verdict in result.output


def test_cli_fetch_from_self_partial_failure_says_registry_kept(monkeypatch, tmp_path):
    from click.testing import CliRunner

    from ssc_files.cli import cli

    _cli_config(monkeypatch, tmp_path)

    async def _partial(*_args, **_kwargs):
        raise sync.SelfFetchPartialError("a" * 40, RuntimeError("the store publishes no head"))

    monkeypatch.setattr(sync, "fetch_self_via_hub", _partial)
    result = CliRunner().invoke(cli, ["fetch", "ProjectX", "docs", "--from-self"])

    assert result.exit_code == 1
    assert "Traceback" not in result.output
    assert "aaaaaaaa" in result.output
    assert "kept" in result.output
    assert "niche 'docs' failed" in result.output
    assert "the store publishes no head" in result.output


class _NoWriteStore:
    """LocalFolderStore that fails any write, so a fetch provably writes nothing."""

    def __init__(self, path):
        self._inner = LocalFolderStore(path)

    def __getattr__(self, name):
        if name.startswith("put_"):
            raise AssertionError(f"fetch wrote to the store via {name}")
        return getattr(self._inner, name)


def test_fetch_self_parks_a_sibling_head_without_writing_or_moving_head(playground_dir):
    """Device B fetches device A's newer niche head from their shared own store.

    Local-only witness: LocalFolderStore stands in for the Hub-backed store.
    Files publications are unsigned, so this shows transport and integration,
    not which device authored the head.
    """
    env = _two_device_conflict(playground_dir)
    (env["checkout_a"] / "a.txt").write_text("from A\n")
    publish(env["root_a"], PARTICIPANT, TEAM, env["niche"], str(env["checkout_a"]), message="a", signer=local_files_signer(TEAM))
    anyio.run(functools.partial(push_niche, env["root_a"], PARTICIPANT, TEAM, env["niche"], LocalFolderStore(str(env["cloud_dir"])), signer=local_files_signer(TEAM)))
    a_head = _git(_niche_git_dir(env["root_a"], TEAM, env["niche"]), "rev-parse", "HEAD")

    git_dir_b = _niche_git_dir(env["root_b"], TEAM, env["niche"])
    b_head_before = _git(git_dir_b, "rev-parse", "HEAD")

    fetched = anyio.run(functools.partial(fetch_self_niche, env["root_b"], PARTICIPANT, TEAM, env["niche"], _NoWriteStore(str(env["cloud_dir"])), signer=local_files_signer(TEAM)))

    assert fetched == a_head
    assert _git(git_dir_b, "rev-parse", "HEAD") == b_head_before
    assert not (env["checkout_b"] / "a.txt").exists()

    # A fresh git process sees the parked ref: it is on disk, not in memory.
    parked = _git(git_dir_b, "for-each-ref", "--format=%(objectname)", "refs/cod-sync/parked")
    assert parked == a_head

    # Refetching the same head verifies the immutable ref rather than failing.
    assert anyio.run(functools.partial(fetch_self_niche, env["root_b"], PARTICIPANT, TEAM, env["niche"], _NoWriteStore(str(env["cloud_dir"])), signer=local_files_signer(TEAM))) == a_head

    # A dirty checkout still blocks integration, and the parked head survives.
    (env["checkout_b"] / "shared.txt").write_text("dirty\n")
    with pytest.raises(sync.DirtyCheckoutError):
        anyio.run(sync.merge_self, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])
    assert _git(git_dir_b, "rev-parse", "HEAD") == b_head_before
    (env["checkout_b"] / "shared.txt").write_text("v1\n")

    result = anyio.run(sync.merge_self, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])
    assert result.niche_shas == [a_head]
    assert (env["checkout_b"] / "a.txt").read_text() == "from A\n"


def test_fetch_self_via_hub_keeps_the_registry_when_the_niche_fails(playground_dir, monkeypatch):
    """The registry and niche fetches are separate; a niche failure is reported
    with the registry head already parked, not rolled back or hidden."""
    env = _two_device_conflict(playground_dir)
    registry_cloud = pathlib.Path(playground_dir) / "registry-cloud"
    registry_cloud.mkdir()
    anyio.run(functools.partial(push_registry, env["root_a"], PARTICIPANT, TEAM, LocalFolderStore(str(registry_cloud)), signer=local_files_signer(TEAM)))
    empty_niche_cloud = pathlib.Path(playground_dir) / "empty-niche-cloud"
    empty_niche_cloud.mkdir()

    monkeypatch.setattr(sync, "resolve_team_context", lambda *_a: TEAM)
    monkeypatch.setattr(
        sync, "make_registry_remote", lambda _s: _NoWriteStore(str(registry_cloud))
    )
    monkeypatch.setattr(
        sync, "make_niche_remote", lambda _n, _s: _NoWriteStore(str(empty_niche_cloud))
    )

    with pytest.raises(sync.SelfFetchPartialError) as exc_info:
        anyio.run(sync.fetch_self_via_hub, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])

    registry_git_b = _registry_git_dir(env["root_b"], TEAM)
    parked = _git(
        registry_git_b, "for-each-ref", "--format=%(objectname)", "refs/cod-sync/parked"
    )
    assert parked == exc_info.value.registry_sha


def test_fetch_self_via_hub_can_fetch_registry_for_niche_discovery(playground_dir, monkeypatch, tmp_path):
    """A device can park and list its registry before it knows a niche name."""
    env = _two_device_conflict(playground_dir)
    cloud = pathlib.Path(playground_dir) / "registry-cloud"
    cloud.mkdir()
    plans = create_niche(env["root_a"], PARTICIPANT, TEAM, "plans", signer=local_files_signer(TEAM))
    anyio.run(functools.partial(push_registry, env["root_a"], PARTICIPANT, TEAM, LocalFolderStore(str(cloud)), signer=local_files_signer(TEAM)))

    monkeypatch.setattr(sync, "resolve_team_context", lambda *_a: TEAM)
    monkeypatch.setattr(sync, "make_registry_remote", lambda _s: LocalFolderStore(str(cloud)))
    monkeypatch.setattr(
        sync, "make_niche_remote",
        lambda *_a: pytest.fail("registry-only fetch must not request a niche remote"),
    )

    result = anyio.run(sync.fetch_self_via_hub, env["root_b"], PARTICIPANT, TEAM.team_name)
    assert result.registry_sha
    assert result.niche_sha is None

    # The command shows the names before anything is merged.
    from click.testing import CliRunner

    from ssc_files.cli import cli

    _cli_config(monkeypatch, tmp_path)
    shown = CliRunner().invoke(cli, ["fetch", TEAM.team_name, "--from-self", "--files-root", str(env["root_b"])])
    assert shown.exit_code == 0, shown.output
    assert f"  plans  [{plans}]\n" in shown.output
    assert CliRunner().invoke(cli, ["fetch", TEAM.team_name, "--from-teammate", "cc" * 16]).exit_code != 0

    from ssc_files.files import merge_self_registry

    anyio.run(functools.partial(merge_self_registry, env["root_b"], PARTICIPANT, TEAM, signer=local_files_signer(TEAM)))
    from ssc_files.files import list_niches

    assert "plans" in [
        item["name"] for item in list_niches(env["root_b"], PARTICIPANT, TEAM)
    ]


class _GarbageLatestStore(_NoWriteStore):
    """A store whose registry head exists but does not decode."""

    async def get_latest_link(self):
        return b"not a link", "etag"


def test_fetch_self_via_hub_does_not_treat_a_malformed_registry_as_absent(
    playground_dir, monkeypatch
):
    env = _two_device_conflict(playground_dir)
    niche_cloud = pathlib.Path(playground_dir) / "niche-cloud"
    niche_cloud.mkdir()
    anyio.run(functools.partial(push_niche, env["root_a"], PARTICIPANT, TEAM, env["niche"], LocalFolderStore(str(niche_cloud)), signer=local_files_signer(TEAM)))
    registry_cloud = pathlib.Path(playground_dir) / "registry-cloud"
    registry_cloud.mkdir()

    monkeypatch.setattr(sync, "resolve_team_context", lambda *_a: TEAM)
    monkeypatch.setattr(
        sync, "make_registry_remote", lambda _s: _GarbageLatestStore(str(registry_cloud))
    )
    monkeypatch.setattr(sync, "make_niche_remote", lambda _n, _s: _NoWriteStore(str(niche_cloud)))

    with pytest.raises(Exception) as exc_info:
        anyio.run(sync.fetch_self_via_hub, env["root_b"], PARTICIPANT, TEAM.team_name, env["niche"])
    assert not isinstance(exc_info.value, sync.NoPublishedHeadError)
    # The niche was not fetched behind a registry failure.
    niche_git_b = _niche_git_dir(env["root_b"], TEAM, env["niche"])
    assert _git(niche_git_b, "for-each-ref", "refs/cod-sync/parked") == ""


def test_cli_fetch_from_self_reports_missing_registry(monkeypatch, tmp_path):
    from click.testing import CliRunner

    from ssc_files.cli import cli

    _cli_config(monkeypatch, tmp_path)
    async def _fetch_self(*_a, **_k):
        return sync.SelfFetchResult(registry_sha=None, niche_sha="b" * 40)

    monkeypatch.setattr(sync, "fetch_self_via_hub", _fetch_self)
    result = CliRunner().invoke(cli, ["fetch", "ProjectX", "docs", "--from-self"])

    assert result.exit_code == 0, result.output
    assert "bbbbbbbb" in result.output
    assert "no published registry head" in result.output


def test_cli_fetch_from_self_reports_cod_sync_errors_without_traceback(monkeypatch, tmp_path):
    from click.testing import CliRunner

    from ssc_files.cli import cli

    _cli_config(monkeypatch, tmp_path)

    async def _chain_error(*_a, **_k):
        raise ChainError("injected malformed registry")

    monkeypatch.setattr(sync, "fetch_self_via_hub", _chain_error)
    result = CliRunner().invoke(cli, ["fetch", "ProjectX", "docs", "--from-self"])

    assert result.exit_code == 1
    assert "Traceback" not in result.output
    assert "injected malformed registry" in result.output


def test_cli_fetch_from_self_reports_storage_errors_without_traceback(monkeypatch, tmp_path):
    from click.testing import CliRunner

    from ssc_files.cli import cli

    _cli_config(monkeypatch, tmp_path)

    async def _dropped(*_a, **_k):
        raise StoreTransportError("the connection dropped")

    monkeypatch.setattr(sync, "fetch_self_via_hub", _dropped)
    result = CliRunner().invoke(cli, ["fetch", "ProjectX", "docs", "--from-self"])

    assert result.exit_code == 1 and isinstance(result.exception, SystemExit), result.exception
    assert "the connection dropped" in result.output


@pytest.mark.parametrize("merge_error, shown", [
    (None, "Pulled niche"),
    (sync.DirtyCheckoutError(["draft.txt"]), "draft.txt"),
    (sync.PullConflictError("niche", ["beds.txt"]), "beds.txt"),
])
def test_cli_pull_warns_about_an_older_copy_even_if_the_merge_fails(merge_error, shown, monkeypatch, tmp_path):
    from click.testing import CliRunner

    from ssc_files.cli import cli

    _cli_config(monkeypatch, tmp_path)

    async def _older(*_a, **_k):
        return sync.FetchResult("cc" * 16, "a" * 40, "b" * 40, older_niche=True)

    async def _merge(*_a, **_k):
        if merge_error:
            raise merge_error

    monkeypatch.setattr(sync, "fetch_via_hub", _older)
    monkeypatch.setattr(sync, "merge_via_hub", _merge)
    result = CliRunner().invoke(cli, ["pull", "ProjectX", "docs", "--from-teammate", "cc" * 16])

    assert result.exit_code == (1 if merge_error else 0), result.output
    assert "returned an older copy of this folder" in result.output
    assert shown in result.output


def test_cli_fetch_warns_when_a_teammates_storage_goes_backwards(monkeypatch, tmp_path):
    from click.testing import CliRunner

    from ssc_files.cli import cli

    _cli_config(monkeypatch, tmp_path)

    async def _older(*_a, **_k):
        return sync.FetchResult("cc" * 16, "a" * 40, "b" * 40, older_niche=True)

    monkeypatch.setattr(sync, "fetch_via_hub", _older)
    result = CliRunner().invoke(cli, ["fetch", "ProjectX", "docs", "--from-teammate", "cc" * 16])

    assert result.exit_code == 0, result.output
    assert "returned an older copy of this folder" in result.output
    assert "Ready to merge" not in result.output


@pytest.mark.parametrize("cause, shown", [
    (files.SplitVersionError("b" * 40, "d" * 40),
     ["shows a version of this folder that conflicts", "kept both versions", "b" * 12, "d" * 12]),
    (files.SplitVersionError("b" * 40, "d" * 40, "e" * 40), ["did not keep " + "d" * 12, "e" * 12]),
    (StoreTransportError("the connection dropped"), ["fetch this folder from", "the connection dropped"]),
    (ChainError("a link is missing"), ["a link is missing"]),
    (LinkFormatError("not a link"), ["not a link"]),
])
@pytest.mark.parametrize("way", ["fetch", "pull", "web"])
def test_a_failed_fetch_from_a_teammate_is_explained(way, cause, shown, monkeypatch, tmp_path, playground_dir):
    from click.testing import CliRunner
    from fastapi.testclient import TestClient

    from ssc_files.cli import cli
    from ssc_files.web import create_app

    root, teammate = playground_dir, "cc" * 16
    files.init_files(root, PARTICIPANT)
    files.materialize_team(root, TEAM)
    files.create_niche(root, PARTICIPANT, TEAM, "docs", signer=local_files_signer(TEAM))
    config = tmp_path / "files.toml"
    config.write_text(f'files_root = "{root}"\nparticipant_hex = "{PARTICIPANT}"\n')
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(config))

    async def signer(*_a, **_k):
        return local_files_signer(TEAM)

    async def registry(*_a, **_k):
        return files.PeerFetch("a" * 40, offered_older=True)

    async def fail(*_a, **_k):
        raise cause

    monkeypatch.setattr(sync, "commit_signer", signer)
    monkeypatch.setattr(files, "fetch_registry", registry)
    monkeypatch.setattr(files, "fetch_niche", fail)
    if way == "web":
        response = TestClient(create_app(root, PARTICIPANT)).post(
            f"/teams/{TEAM.team_name}/niches/docs/fetch", data={"from_teammate_id": teammate})
        assert response.status_code == 200
        text = response.text
    else:
        result = CliRunner().invoke(cli, [way, TEAM.team_name, "docs", "--from-teammate", teammate])
        assert result.exit_code == 1 and isinstance(result.exception, SystemExit), result.exception
        text = result.output
    for words in ["returned an older copy of the list of folders", *shown]:
        assert words in text
    assert sync.get_signal_watermark(root, PARTICIPANT, TEAM, teammate) == 0
