import functools
import anyio
from dataclasses import replace
import pathlib
import subprocess

import pytest
from cod_sync.store import LocalFolderStore
from ssc_files import files, sync
from test_support import local_files_signer

PARTICIPANT = "aa" * 16
PEER = "bb" * 16
TEAM = files.FilesMaterializationContext(PARTICIPANT, "11" * 16, "22" * 16, "VerifyTeam")
PEER_TEAM = files.FilesMaterializationContext(PEER, "11" * 16, "22" * 16, "VerifyTeam")


def _history(result="authorized", reason="ok"):
    async def verify(_git_dir, sha):
        return {"commits": [{"commit": sha, "result": result, "reason": reason}],
                "view_identifier": "test"}
    return verify


def _setup(playground_dir):
    root = pathlib.Path(playground_dir)
    source = root / "source"
    files.init_files(str(source), PARTICIPANT)
    files.materialize_team(str(source), TEAM)
    files.create_niche(str(source), PARTICIPANT, TEAM, "docs", signer=local_files_signer(TEAM))
    source_checkout = root / "source-checkout"
    files.add_checkout(str(source), PARTICIPANT, TEAM, "docs", str(source_checkout))
    (source_checkout / "source.txt").write_text("source\n")
    files.publish(str(source), PARTICIPANT, TEAM, "docs", str(source_checkout), message="source",
                  signer=local_files_signer(TEAM))
    cloud = root / "cloud"
    cloud.mkdir()
    anyio.run(functools.partial(files.push_niche, str(source), PARTICIPANT, TEAM, "docs", LocalFolderStore(str(cloud)), signer=local_files_signer(TEAM)))

    dest = root / "dest"
    files.init_files(str(dest), PEER)
    files.materialize_team(str(dest), PEER_TEAM)
    files.create_niche(str(dest), PEER, PEER_TEAM, "docs", signer=local_files_signer(PEER_TEAM))
    checkout = root / "dest-checkout"
    files.add_checkout(str(dest), PEER, PEER_TEAM, "docs", str(checkout))
    fetched = anyio.run(functools.partial(files.fetch_niche, str(dest), PEER, PEER_TEAM, "docs", PARTICIPANT, LocalFolderStore(str(cloud)), signer=local_files_signer(PEER_TEAM))).sha
    return root, source, dest, checkout, cloud, fetched


def _verifying_signer(context, verify):
    return replace(local_files_signer(context), verify=verify)


def _head(git_dir):
    result = subprocess.run(["git", "--git-dir", str(git_dir), "rev-parse", "--verify", "HEAD"],
                            text=True, capture_output=True)
    return result.stdout.strip() if result.returncode == 0 else None


def test_merge_refuses_unsigned_history_and_leaves_branch_unchanged(playground_dir):
    _, _, dest, checkout, _, fetched = _setup(playground_dir)
    git_dir = files._niche_git_dir(str(dest), PEER_TEAM, "docs")
    before = _head(git_dir)
    signer = _verifying_signer(PEER_TEAM, _history("unsigned", "no signature"))
    with pytest.raises(files.UnauthorizedHistoryError) as caught:
        anyio.run(functools.partial(files.merge_niche, str(dest), PEER, PEER_TEAM, "docs", PARTICIPANT, signer=signer))
    assert caught.value.sha == fetched
    assert caught.value.refusals[0]["result"] == "unsigned"
    assert _head(git_dir) == before
    assert not (checkout / "source.txt").exists()


def test_merge_refuses_missing_authority(playground_dir):
    _, _, dest, _, _, _ = _setup(playground_dir)
    signer = _verifying_signer(PEER_TEAM, _history("missing_authority", "no authority"))
    with pytest.raises(files.UnauthorizedHistoryError) as caught:
        anyio.run(functools.partial(files.merge_niche, str(dest), PEER, PEER_TEAM, "docs", PARTICIPANT, signer=signer))
    assert caught.value.refusals[0]["result"] == "missing_authority"


def test_merge_accepts_fully_authorized_history(playground_dir):
    _, _, dest, checkout, _, fetched = _setup(playground_dir)
    signer = _verifying_signer(PEER_TEAM, _history())
    assert anyio.run(functools.partial(files.merge_niche, str(dest), PEER, PEER_TEAM, "docs", PARTICIPANT, signer=signer)) == fetched
    assert (checkout / "source.txt").read_text() == "source\n"


def test_first_adopt_refuses_unauthorized_head(playground_dir):
    _, source, dest, checkout, cloud, fetched = _setup(playground_dir)
    target_git = files._niche_git_dir(str(dest), PEER_TEAM, "docs")
    subprocess.run(["git", "--git-dir", str(target_git), "update-ref", "-d", "refs/peers/" + PARTICIPANT + "/main"], check=True)
    # A fresh repository exercises _cod_pull's unborn branch adoption.
    target_git2 = pathlib.Path(playground_dir) / "unborn.git"
    target_git2.mkdir()
    files._init_git_dir(target_git2)
    checkout2 = pathlib.Path(playground_dir) / "unborn-checkout"
    checkout2.mkdir()
    with pytest.raises(files.UnauthorizedHistoryError):
        anyio.run(files._cod_pull, target_git2, checkout2, LocalFolderStore(str(cloud)), _verifying_signer(PEER_TEAM, _history("bad_signature", "bad sig")))
    assert subprocess.run(["git", "--git-dir", str(target_git2), "rev-parse", "--verify", "HEAD"],
                          capture_output=True).returncode != 0
    assert not (checkout2 / "source.txt").exists()


def test_merge_self_refuses_unauthorized_parked_head(playground_dir, monkeypatch):
    _, _, dest, checkout, _, fetched = _setup(playground_dir)
    git_dir = files._niche_git_dir(str(dest), PEER_TEAM, "docs")
    # Move the fetched peer head to the self-store parked namespace.
    from cod_sync.protocol import parked_ref_name
    ref = parked_ref_name("self")
    subprocess.run(["git", "--git-dir", str(git_dir), "update-ref", ref, fetched], check=True)
    monkeypatch.setattr(files.CS, "outstanding_parked_heads", lambda _repo: [(ref, fetched)])
    with pytest.raises(files.UnauthorizedHistoryError):
        anyio.run(files._merge_parked_self_refs, git_dir, checkout, _verifying_signer(PEER_TEAM, _history("wrong_scope", "wrong scope")), "niche")
    assert _head(git_dir) is None


def test_merge_uses_checked_sha_not_moved_ref(playground_dir):
    _, _, dest, checkout, _, fetched = _setup(playground_dir)
    git_dir = files._niche_git_dir(str(dest), PEER_TEAM, "docs")
    extra = pathlib.Path(playground_dir) / "alternate"
    extra.mkdir()
    subprocess.run(["git", "init", str(extra)], check=True, capture_output=True)
    (extra / "alternate.txt").write_text("alternate\n")
    subprocess.run(["git", "-C", str(extra), "-c", "user.name=T", "-c", "user.email=t@t",
                    "add", "."], check=True)
    subprocess.run(["git", "-C", str(extra), "-c", "user.name=T", "-c", "user.email=t@t",
                    "commit", "-m", "alternate"], check=True, capture_output=True)
    alternate = subprocess.check_output(["git", "-C", str(extra), "rev-parse", "HEAD"], text=True).strip()
    subprocess.run(["git", "--git-dir", str(git_dir), "fetch", str(extra), alternate], check=True, capture_output=True)
    ref = files._peer_ref_name(PARTICIPANT)
    async def move_during_verify(_git_dir, sha):
        assert sha == fetched
        subprocess.run(["git", "--git-dir", str(git_dir), "update-ref", ref, alternate], check=True)
        return {"commits": [{"commit": sha, "result": "authorized", "reason": "ok"}], "view_identifier": "test"}
    anyio.run(functools.partial(files.merge_niche, str(dest), PEER, PEER_TEAM, "docs", PARTICIPANT, signer=_verifying_signer(PEER_TEAM, move_during_verify)))
    assert _head(git_dir) == fetched
    assert (checkout / "source.txt").exists()
    assert not (checkout / "alternate.txt").exists()


def test_refusal_leaves_parked_ref_in_place(playground_dir):
    _, _, dest, _, _, fetched = _setup(playground_dir)
    git_dir = files._niche_git_dir(str(dest), PEER_TEAM, "docs")
    ref = files._peer_ref_name(PARTICIPANT)
    with pytest.raises(files.UnauthorizedHistoryError):
        anyio.run(functools.partial(files.merge_niche, str(dest), PEER, PEER_TEAM, "docs", PARTICIPANT, signer=_verifying_signer(PEER_TEAM, _history("ambiguous_authority", "ambiguous"))))
    assert files._resolve_ref(git_dir, ref) == fetched


def test_sync_merge_via_hub_surfaces_refusal(playground_dir, monkeypatch):
    _, _, dest, _, _, _ = _setup(playground_dir)
    monkeypatch.setattr(sync, "resolve_team_context", lambda *_: PEER_TEAM)
    async def _signer(*_args, **_kwargs):
        return _verifying_signer(PEER_TEAM, _history("unsigned", "no signature"))

    monkeypatch.setattr(sync, "commit_signer", _signer)
    with pytest.raises(sync.UnauthorizedHistoryError, match="1 commit.*unsigned: no signature"):
        anyio.run(sync.merge_via_hub, str(dest), PEER, "VerifyTeam", "docs", PARTICIPANT)


def test_refusal_offers_a_decision_only_when_every_commit_needs_one(playground_dir):
    _, _, _, _, _, sha = _setup(playground_dir)
    git_dir = files._niche_git_dir(str(pathlib.Path(playground_dir) / "dest"), PEER_TEAM, "docs")
    late = {"commit": sha, "result": "needs_decision", "reason": "late", "teammate_id": "ab"}
    bad = {**late, "result": "bad_signature", "teammate_id": None}
    asked = sync.UnauthorizedHistoryError(files.UnauthorizedHistoryError(git_dir, sha, [late]))
    assert [(w["commit"], w["teammate_id"], w["paths"]) for w in asked.waiting] == [(sha, "ab", ["source.txt"])]
    refused = sync.UnauthorizedHistoryError(files.UnauthorizedHistoryError(git_dir, sha, [late, bad]))
    assert refused.waiting == []


@pytest.mark.parametrize("operation", ["fetch_via_hub", "fetch_self_via_hub", "push_via_hub"])
def test_sync_transfers_surface_refusals(monkeypatch, operation):
    async def refuse(*_args, **_kwargs):
        raise files.UnauthorizedHistoryError(None, "ab", [
            {"commit": "ab", "result": "unsigned", "reason": "no signature", "teammate_id": None}])

    async def nothing(*_args, **_kwargs):
        return None

    async def _signer(*_args, **_kwargs):
        return local_files_signer(PEER_TEAM)

    monkeypatch.setattr(sync, "resolve_team_context", lambda *_: PEER_TEAM)
    monkeypatch.setattr(sync, "commit_signer", _signer)
    monkeypatch.setattr(sync.SmallSeaSession, "ensure_cloud_ready", nothing)
    monkeypatch.setattr(sync.SmallSeaSession, "readers_marker", nothing)
    monkeypatch.setattr(files, "last_upload", lambda *_: None)
    for step in ("fetch_registry", "fetch_self_registry", "push_niche"):
        monkeypatch.setattr(files, step, refuse)
    peer = [PARTICIPANT] if operation == "fetch_via_hub" else []
    with pytest.raises(sync.UnauthorizedHistoryError, match="unsigned: no signature"):
        anyio.run(getattr(sync, operation), "root", PEER, "VerifyTeam", "docs", *peer)


@pytest.mark.parametrize("operation", ["fetch", "fetch_self", "publish"])
@pytest.mark.parametrize("verdict", ["unsigned", "bad_signature", "missing_authority"])
def test_files_transfer_refuses_unaccepted_history(playground_dir, operation, verdict):
    from cod_sync.repo import Repo

    root, source, dest, _, cloud, _ = _setup(playground_dir)
    source_git = files._niche_git_dir(str(source), TEAM, "docs")
    dest_git = files._niche_git_dir(str(dest), PEER_TEAM, "docs")
    before = Repo(dest_git).list_refs("refs/")
    signer = _verifying_signer(PEER_TEAM, _history(verdict, "refused"))
    with pytest.raises(files.UnauthorizedHistoryError):
        if operation == "fetch":
            anyio.run(files._cod_fetch, dest_git, LocalFolderStore(str(cloud)), "refs/peers/new/main", signer)
        elif operation == "fetch_self":
            anyio.run(files._cod_fetch_self, dest_git, LocalFolderStore(str(cloud)), signer)
        else:
            unpublished = root / "unpublished"
            unpublished.mkdir()
            anyio.run(files._cod_push, source_git, LocalFolderStore(str(unpublished)), signer)
    assert Repo(dest_git).list_refs("refs/") == before
    if operation == "publish":
        assert not list(unpublished.iterdir())


def test_merge_writes_into_the_checkout_registered_after_authorization(playground_dir):
    """Another request may detach the checkout and attach another while the Hub judges."""
    root, _, dest, old_checkout, _, fetched = _setup(playground_dir)
    git_dir = files._niche_git_dir(str(dest), PEER_TEAM, "docs")
    new_checkout = root / "new-checkout"

    async def reattach_during_verify(_git_dir, sha):
        files.remove_checkout(str(dest), PEER, PEER_TEAM, "docs", str(old_checkout))
        files.add_checkout(str(dest), PEER, PEER_TEAM, "docs", str(new_checkout))
        return {"commits": [{"commit": sha, "result": "authorized", "reason": "ok"}],
                "view_identifier": "test"}

    anyio.run(functools.partial(
        files.merge_niche, str(dest), PEER, PEER_TEAM, "docs", PARTICIPANT,
        signer=_verifying_signer(PEER_TEAM, reattach_during_verify)))
    assert _head(git_dir) == fetched
    assert (new_checkout / "source.txt").read_text() == "source\n"
    assert not (old_checkout / "source.txt").exists()


def test_merge_stops_when_the_checkout_is_detached_during_authorization(playground_dir):
    _, _, dest, checkout, _, _ = _setup(playground_dir)
    git_dir = files._niche_git_dir(str(dest), PEER_TEAM, "docs")

    async def detach_during_verify(_git_dir, sha):
        files.remove_checkout(str(dest), PEER, PEER_TEAM, "docs", str(checkout))
        return {"commits": [{"commit": sha, "result": "authorized", "reason": "ok"}],
                "view_identifier": "test"}

    with pytest.raises(files.NoCheckoutError):
        anyio.run(functools.partial(
            files.merge_niche, str(dest), PEER, PEER_TEAM, "docs", PARTICIPANT,
            signer=_verifying_signer(PEER_TEAM, detach_during_verify)))
    assert _head(git_dir) is None
    assert not (checkout / "source.txt").exists()


def test_first_pull_keeps_a_commit_made_during_authorization(playground_dir):
    """main may be born while the Hub judges; the pull must not reset it."""
    _, _, dest, checkout, cloud, _ = _setup(playground_dir)
    git_dir = files._niche_git_dir(str(dest), PEER_TEAM, "docs")
    calls = []
    made = []

    async def commit_during_verify(_git_dir, sha):
        calls.append(sha)
        # The fetch verifies first; commit during the pull's own authorization.
        if len(calls) == 2:
            (checkout / "local.txt").write_text("local\n")
            files.publish(str(dest), PEER, PEER_TEAM, "docs", str(checkout), message="local",
                          signer=local_files_signer(PEER_TEAM))
            made.append(_head(git_dir))
        return {"commits": [{"commit": sha, "result": "authorized", "reason": "ok"}],
                "view_identifier": "test"}

    with pytest.raises(files.GitCmdFailed, match="unrelated histories"):
        anyio.run(functools.partial(
            files.pull_niche, str(dest), PEER, PEER_TEAM, "docs", LocalFolderStore(str(cloud)),
            signer=_verifying_signer(PEER_TEAM, commit_during_verify)))
    assert _head(git_dir) == made[0]
    assert (checkout / "local.txt").read_text() == "local\n"


def _token_recording_hub(seen, marker=None):
    import base64
    import httpx

    def handler(request):
        seen.append((request.url.path, request.headers["Authorization"]))
        if request.url.path == "/session/info":
            return httpx.Response(200, json={"team_id": "11" * 16, "berth_id": "22" * 16})
        if request.url.path == "/session/authority_view":
            return httpx.Response(200, json={"authority_view": base64.urlsafe_b64encode(b"view").decode()})
        if request.url.path == "/session/signing_key":
            return httpx.Response(200, json={"public_key": "ssh-ed25519 AAAA test"})
        if request.url.path == "/session/readers_marker":
            return httpx.Response(200, json={"readers_marker": marker})
        if request.url.path == "/session/verify":
            return httpx.Response(200, json={"commits": [], "view_identifier": "dGVzdA"})
        return httpx.Response(200, json={})

    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://127.0.0.1:5299")


def test_signer_keeps_the_session_it_was_built_from(tmp_path, monkeypatch):
    """A later login must not change which session judges an operation in flight."""
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(tmp_path / "files.toml"))
    monkeypatch.setattr(files.shutil, "which", lambda _name: "/bin/true")
    seen = []
    http = _token_recording_hub(seen)
    sync.store_session_token("VerifyTeam", "first-token")
    signer = anyio.run(functools.partial(sync.commit_signer, "VerifyTeam", 5299, _http_client=http))

    sync.store_session_token("VerifyTeam", "second-token")
    anyio.run(signer.verify, tmp_path, "0" * 40)

    assert signer.session_token == "first-token"
    assert seen[-1] == ("/session/verify", "Bearer first-token")


@pytest.mark.parametrize("settled", [False, True])
def test_push_uses_the_signers_session_and_recognizes_its_own_settled_write(tmp_path, monkeypatch, settled):
    monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(tmp_path / "files.toml"))
    sync.store_session_token("VerifyTeam", "second-token")
    seen = []
    http = _token_recording_hub(seen)

    async def signer(*_args, **_kwargs):
        return replace(local_files_signer(TEAM), session_token="first-token")

    class _Pushed:
        # A lost response can leave our link stored with an already_present result.
        disposition = "already_present" if settled else "published"
        attempted_head = "0" * 40
        observed_link_uid = attempted_link_uid = "link"

    async def fake_push(*_args, **_kwargs):
        return _Pushed()

    files.init_files(str(tmp_path), PARTICIPANT)
    monkeypatch.setattr(sync, "resolve_team_context", lambda *_: TEAM)
    monkeypatch.setattr(sync, "commit_signer", signer)
    monkeypatch.setattr(files, "push_niche", fake_push)
    monkeypatch.setattr(files, "push_registry", fake_push)
    anyio.run(functools.partial(
        sync.push_via_hub, str(tmp_path), PARTICIPANT, "VerifyTeam", "docs", _http_client=http))

    assert files.last_upload(str(tmp_path), PARTICIPANT, TEAM, "docs")["link_uid"] == "link"
    assert seen == [("/cloud/setup", "Bearer first-token"), ("/session/readers_marker", "Bearer first-token")]


def test_refresh_leaves_another_devices_publication_alone(playground_dir, monkeypatch):
    root, source, _, _, cloud, _ = _setup(playground_dir)
    registry = root / "registry"
    registry.mkdir()
    store = LocalFolderStore(str(cloud))
    signer = replace(local_files_signer(TEAM), session_token="token")

    async def sign(*args, **kwargs):
        return signer

    monkeypatch.setattr(sync, "resolve_team_context", lambda *_: TEAM)
    monkeypatch.setattr(sync, "commit_signer", sign)
    monkeypatch.setattr(sync, "make_niche_remote", lambda *_: store)
    monkeypatch.setattr(sync, "make_registry_remote", lambda *_: LocalFolderStore(str(registry)))

    def push(marker):
        anyio.run(functools.partial(sync.push_via_hub, str(source), PARTICIPANT, "VerifyTeam", "docs",
                                    _http_client=_token_recording_hub([], marker)))

    # Another device uploaded the current main. This one previously uploaded an older version.
    files.record_upload(str(source), PARTICIPANT, TEAM, "docs", "old-head", "old-link", "before")
    before = anyio.run(store.get_latest_link)
    push("after")  # The registry still needs to go up.
    assert anyio.run(store.get_latest_link) == before
    assert files.last_upload(str(source), PARTICIPANT, TEAM, "docs")["link_uid"] == "old-link"
    with pytest.raises(sync.NothingToPushError):
        push("after")


def test_review_shows_what_a_merge_added(tmp_path):
    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(tmp_path), "-c", "user.name=T", "-c", "user.email=t@test", *args],
            text=True,
        ).strip()

    git("init", "-q", "-b", "main")
    git("commit", "--allow-empty", "-qm", "base")
    git("checkout", "-qb", "side")
    (tmp_path / "side.txt").write_text("from the side branch\n")
    git("add", "side.txt")
    git("commit", "-qm", "side")
    git("checkout", "-q", "main")
    git("merge", "--no-ff", "-qm", "merge", "side")
    review = files.describe_commit(tmp_path / ".git", git("rev-parse", "HEAD"))
    assert review["paths"] == ["side.txt"]
    assert "+from the side branch" in review["patch"]
