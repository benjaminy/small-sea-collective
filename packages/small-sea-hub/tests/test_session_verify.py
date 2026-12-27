"""Session history verification micro tests with real git signatures."""

import dataclasses
import pathlib
import subprocess

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from cod_sync.repo import Repo
from cod_sync.work_context import WorkContext, commit_message_with_context
from small_sea_hub.backend import SmallSeaBackend
from small_sea_hub.server import app
import small_sea_manager.provisioning as provisioning
from small_sea_manager.berth_authority import MissingAuthorityAnchor, sign_workhorse_delegation


@pytest.fixture()
def verify_env(playground_dir, tmp_path):
    backend = SmallSeaBackend(root_dir=playground_dir)
    participant = provisioning.create_new_participant(playground_dir, "alice")
    provisioning.create_team(playground_dir, participant, "ProjectX")
    provisioning.register_app_for_participant(playground_dir, participant, "SmallSeaCollectiveFiles")
    provisioning.activate_app_for_team(playground_dir, participant, "ProjectX", "SmallSeaCollectiveFiles")
    token = backend.open_session("alice", "SmallSeaCollectiveFiles", "ProjectX", "Smoke Tests").hex()
    session = backend._lookup_session(token)
    provisioning.delegate_workhorse_key(playground_dir, participant, "ProjectX", session.berth_id)
    view = provisioning.load_transitional_authority_view(playground_dir, participant, "ProjectX")
    key = provisioning.get_workhorse_signing_key(playground_dir, participant, session.berth_id)
    app.state.backend = backend
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Alice")
    _git(repo, "config", "user.email", "alice@test")
    _git(repo, "config", "gpg.format", "ssh")
    _set_key(repo, tmp_path / "known.key", key)
    return backend, TestClient(app), token, session, view, repo


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def _set_key(repo, path, key):
    path.write_bytes(Ed25519PrivateKey.from_private_bytes(key).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
        serialization.NoEncryption()))
    path.chmod(0o600)
    _git(repo, "config", "user.signingkey", str(path))


def _commit(repo, session, view, name, *, berth_id=None, purpose="SmallSeaCollectiveFiles/content", sign=True):
    (repo / name).write_text(name)
    _git(repo, "add", name)
    context = WorkContext("commit", session.team_id.hex(), berth_id or session.berth_id.hex(),
                          purpose, view.identifier)
    _git(repo, "-c", f"commit.gpgsign={'true' if sign else 'false'}", "commit", "-q",
         "-m", commit_message_with_context(name, context))
    return _git(repo, "rev-parse", "HEAD")


def _verify(client, token, repo, head):
    return client.post("/session/verify", headers={"Authorization": f"Bearer {token}"},
                       json={"git_dir": str(repo / ".git"), "head": head})


def test_verify_authorized_history(verify_env):
    _backend, client, token, session, view, repo = verify_env
    first = _commit(repo, session, view, "first")
    _git(repo, "checkout", "-q", "-b", "side")
    side = _commit(repo, session, view, "side")
    _git(repo, "checkout", "-q", "master")
    main = _commit(repo, session, view, "main")
    context = WorkContext("commit", session.team_id.hex(), session.berth_id.hex(),
                          "SmallSeaCollectiveFiles/content", view.identifier)
    _git(repo, "-c", "commit.gpgsign=true", "merge", "-q", "--no-ff", "side",
         "-m", commit_message_with_context("merge", context))
    head = _git(repo, "rev-parse", "HEAD")
    result = _verify(client, token, repo, head)
    assert result.status_code == 200, result.text
    assert {row["commit"] for row in result.json()["commits"]} == {first, side, main, head}
    assert {row["result"] for row in result.json()["commits"]} == {"authorized"}
    authority = client.get("/session/authority_view", headers={"Authorization": f"Bearer {token}"})
    assert result.json()["view_identifier"] == authority.json()["authority_view"]
    (delegation,) = view.delegations
    assert {row["teammate_id"] for row in result.json()["commits"]} == {
        delegation.delegator_teammate_id.hex()}


def test_verify_names_no_one_when_a_removed_teammate_vouched_for_the_same_key(verify_env, monkeypatch):
    _backend, client, token, session, view, repo = verify_env
    head = _commit(repo, session, view, "first")
    removed = sign_workhorse_delegation(
        team_id=session.team_id, berth_id=session.berth_id,
        workhorse_public_key=view.delegations[0].workhorse_public_key,
        delegator_teammate_id=b"r" * 16,
        delegator_private_key=Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()))
    with_removed = dataclasses.replace(view, delegations=(*view.delegations, removed))
    monkeypatch.setattr(provisioning, "load_transitional_authority_view",
                        lambda *args, ignore_removals=False: with_removed if ignore_removals else view)
    (row,) = _verify(client, token, repo, head).json()["commits"]
    assert (row["result"], row["teammate_id"]) == ("authorized", None)


def _remove_signer(monkeypatch, view):
    current = dataclasses.replace(view, delegations=())
    monkeypatch.setattr(provisioning, "load_transitional_authority_view",
                        lambda *args, ignore_removals=False: view if ignore_removals else current)


def _results(response):
    assert response.status_code == 200, response.text
    return {row["commit"]: row["result"] for row in response.json()["commits"]}


def test_unseen_commit_by_removed_teammate_needs_a_decision(verify_env, monkeypatch):
    _backend, client, token, session, view, repo = verify_env
    before = _commit(repo, session, view, "before")
    assert _results(_verify(client, token, repo, before)) == {before: "authorized"}
    _remove_signer(monkeypatch, view)
    late = _commit(repo, session, view, "late")
    response = _verify(client, token, repo, late)
    assert _results(response) == {before: "authorized", late: "needs_decision"}
    assert {row["teammate_id"] for row in response.json()["commits"]} == {
        view.delegations[0].delegator_teammate_id.hex()}
    # Asking is not accepting.
    assert _results(_verify(client, token, repo, late))[late] == "needs_decision"


def test_accepting_covers_only_the_named_commits(verify_env, monkeypatch):
    _backend, client, token, session, view, repo = verify_env
    _remove_signer(monkeypatch, view)
    late = _commit(repo, session, view, "late")
    later = _commit(repo, session, view, "later")
    accept = lambda commits: client.post(
        "/session/accept_commits", headers={"Authorization": f"Bearer {token}"}, json={"commits": commits})
    assert accept(["main"]).status_code == 422
    assert accept([late]).status_code == 409
    assert _results(_verify(client, token, repo, late))[late] == "needs_decision"
    other = _backend.open_session("alice", "SmallSeaCollectiveFiles", "ProjectX", "Smoke Tests").hex()
    assert client.post("/session/accept_commits", headers={"Authorization": f"Bearer {other}"},
                       json={"commits": [late]}).status_code == 409
    assert accept([late, later]).status_code == 409
    assert accept([late]).status_code == 200
    assert accept([late]).status_code == 409
    assert _results(_verify(client, token, repo, later)) == {late: "authorized", later: "needs_decision"}


def test_accepting_does_not_authorize_a_refused_commit(verify_env):
    _backend, client, token, session, view, repo = verify_env
    unsigned = _commit(repo, session, view, "unsigned", sign=False)
    assert _results(_verify(client, token, repo, unsigned)) == {unsigned: "bad_signature"}
    response = client.post("/session/accept_commits", headers={"Authorization": f"Bearer {token}"},
                           json={"commits": [unsigned]})
    assert response.status_code == 409
    assert _results(_verify(client, token, repo, unsigned)) == {unsigned: "bad_signature"}


def _record_checks(monkeypatch):
    checks, original = [], Repo.signature_report

    def report(self, rev, signers, only=None):
        checks.append(only)
        return original(self, rev, signers, only)

    monkeypatch.setattr(Repo, "signature_report", report)
    return checks


def test_verify_checks_each_signature_once(verify_env, monkeypatch):
    _backend, client, token, session, view, repo = verify_env
    checks = _record_checks(monkeypatch)
    first = _commit(repo, session, view, "first")
    assert _results(_verify(client, token, repo, first)) == {first: "authorized"}
    unsigned = _commit(repo, session, view, "unsigned", sign=False)
    last = _commit(repo, session, view, "last")
    expected = {first: "authorized", unsigned: "bad_signature", last: "authorized"}
    assert _results(_verify(client, token, repo, last)) == expected
    assert _results(_verify(client, token, repo, last)) == expected
    # A commit that did not check out is not remembered.
    assert checks == [[first], [last, unsigned], [unsigned]]


def test_cached_context_comes_from_the_same_original_commit_as_the_signature(verify_env):
    _backend, client, token, session, view, repo = verify_env
    original = _commit(repo, session, view, "first")
    other = _commit(repo, session, view, "elsewhere", berth_id="ab" * 16)
    _git(repo, "replace", original, other)
    assert _results(_verify(client, token, repo, original)) == {original: "authorized"}
    _git(repo, "replace", "-d", original)
    assert _results(_verify(client, token, repo, original)) == {original: "authorized"}


def test_a_remembered_signature_does_not_outlive_its_authority(verify_env, monkeypatch):
    _backend, client, token, session, view, repo = verify_env
    head = _commit(repo, session, view, "first")
    assert _results(_verify(client, token, repo, head)) == {head: "authorized"}
    nobody = dataclasses.replace(view, delegations=())
    monkeypatch.setattr(provisioning, "load_transitional_authority_view",
                        lambda *args, ignore_removals=False: nobody)
    assert _results(_verify(client, token, repo, head)) == {head: "missing_authority"}
    # The key is still delegated here, but only for another berth.
    elsewhere = dataclasses.replace(view, delegations=tuple(
        dataclasses.replace(d, berth_id=b"x" * 16) for d in view.delegations))
    monkeypatch.setattr(provisioning, "load_transitional_authority_view",
                        lambda *args, ignore_removals=False: elsewhere)
    assert _results(_verify(client, token, repo, head)) == {head: "wrong_scope"}


def test_verify_refuses_a_head_that_reaches_nothing(verify_env):
    _backend, client, token, session, view, repo = verify_env
    _commit(repo, session, view, "first")
    assert _verify(client, token, repo, "--max-count=0").status_code == 400


def test_verify_reports_unsigned_and_bad(verify_env, tmp_path):
    _backend, client, token, session, view, repo = verify_env
    unsigned = _commit(repo, session, view, "unsigned", sign=False)
    _set_key(repo, tmp_path / "other.key", Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()))
    head = _commit(repo, session, view, "other")
    response = _verify(client, token, repo, head)
    assert response.status_code == 200, response.text
    results = {row["commit"]: row["result"] for row in response.json()["commits"]}
    assert results == {unsigned: "bad_signature", head: "missing_authority"}
    assert {row["teammate_id"] for row in response.json()["commits"]} == {None}


def test_verify_wrong_scope(verify_env):
    _backend, client, token, session, view, repo = verify_env
    other_berth = _commit(repo, session, view, "other-berth", berth_id="ab" * 16)
    head = _commit(repo, session, view, "other-app", purpose="AnotherApp/content")
    response = _verify(client, token, repo, head)
    assert response.status_code == 200, response.text
    assert {row["commit"]: row["result"] for row in response.json()["commits"]} == {
        other_berth: "wrong_scope", head: "wrong_scope"}


def test_verify_refuses_small_sea_paths(verify_env, tmp_path):
    backend, client, token, _session, _view, repo = verify_env
    inside = pathlib.Path(backend.root_dir) / "inside"
    inside.mkdir()
    link = tmp_path / "link"
    link.symlink_to(inside, target_is_directory=True)
    for path in (inside, link):
        response = client.post("/session/verify", headers={"Authorization": f"Bearer {token}"},
                               json={"git_dir": str(path), "head": "deadbeef"})
        assert response.status_code == 400
        assert response.json()["detail"] == {"code": "path_not_allowed"}


def test_verify_without_anchor(verify_env, monkeypatch):
    _backend, client, token, session, view, repo = verify_env
    head = _commit(repo, session, view, "first")

    def absent(*args):
        raise MissingAuthorityAnchor("no adopted anchor")

    monkeypatch.setattr(provisioning, "load_transitional_authority_view", absent)
    response = _verify(client, token, repo, head)
    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "authority_anchor_absent"}


def test_verify_invalid_repository(verify_env):
    _backend, client, token, _session, _view, repo = verify_env
    response = _verify(client, token, repo, "deadbeef")
    assert response.status_code == 400
    assert response.json()["detail"] == {"code": "invalid_repository"}
