"""Micro tests: Small Sea's Git works the same for everyone, whatever their own Git is set up to do."""

import subprocess

import anyio
import pytest
from cod_sync import async_git, git
from cod_sync.repo import Repo


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("run", [
    lambda *args: git.gitCmd(list(args)),
    lambda *args: anyio.run(async_git.git_cmd, list(args)),
])
def test_commits_are_in_nobodys_name(tmp_path, monkeypatch, run, known):
    config = tmp_path / "gitconfig"
    config.write_text("[user]\n  name = Alice Liddell\n  email = alice@example.org\n" if known
                      else "[user]\n  useConfigOnly = true\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    if known:
        monkeypatch.setenv("GIT_AUTHOR_EMAIL", "alice@example.org")
    Repo.init(tmp_path / "repo.git")
    where = ["--git-dir", str(tmp_path / "repo.git"), "--work-tree", str(tmp_path)]
    run(*where, "commit", "--allow-empty", "-m", "hello")
    raw = subprocess.run(["git", *where, "cat-file", "commit", "HEAD"],
                         capture_output=True, text=True, check=True).stdout
    assert "Alice" not in raw and "alice@" not in raw
    assert raw.count("Small Sea <nobody@small-sea.invalid>") == 2


@pytest.fixture
def fussy(tmp_path, monkeypatch):
    """A person whose own Git would refuse most of what Small Sea does."""
    home = tmp_path / "home"
    (home / ".config/git").mkdir(parents=True)
    (home / ".config/git/ignore").write_text("*.db\n")
    (home / ".config/git/attributes").write_text("* text eol=crlf\n")
    (home / "hooks").mkdir()
    for hook in ("pre-commit", "commit-msg", "pre-merge-commit"):
        (home / "hooks" / hook).write_text("#!/bin/sh\nexit 1\n")
        (home / "hooks" / hook).chmod(0o755)
    (home / ".gitconfig").write_text(
        f'[core]\n hooksPath = "{home / "hooks"}"\n[merge]\n ff = only\n'
        "[commit]\n gpgsign = true\n[gpg]\n format = ssh\n[user]\n signingKey = /nowhere\n")
    monkeypatch.setenv("HOME", str(home))
    for name in ("GIT_CONFIG_GLOBAL", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(name, raising=False)
    return home


def test_a_persons_own_settings_stop_nothing(tmp_path, fussy):
    work = tmp_path / "work"
    work.mkdir()
    Repo.init(work / ".git")
    repo = Repo(work / ".git", work)

    def commit(name):
        (work / name).write_bytes(b"one\ntwo\n")
        repo.stage([name])
        return repo.commit(name)

    first = commit("core.db")
    ours = commit("ours.db")
    git.gitCmd(["-C", str(work), "checkout", "-q", "--detach", first])
    theirs = commit("theirs.db")
    (work / "core.db").unlink()
    git.gitCmd(["-C", str(work), "checkout", "core.db"])
    assert (work / "core.db").read_bytes() == b"one\ntwo\n"
    git.gitCmd(["-C", str(work), "merge", "-m", "both", ours])
    assert git.gitCmd(["-C", str(work), "log", "-1", "--format=%P"]).stdout.split() == [theirs, ours]


@pytest.mark.parametrize("configured", [True, False])
def test_a_persons_ignored_files_can_be_brought_back(tmp_path, fussy, configured):
    if configured:
        (fussy / "mine").write_text("*.log\n")
        with open(fussy / ".gitconfig", "a") as config:
            config.write("[core]\n excludesFile = ~/mine\n")
    work = tmp_path / "work"
    work.mkdir()
    Repo.init(work / ".git")
    for name in ("a.db", "a.log"):
        (work / name).touch()
    status = ["-C", str(work), "status", "--porcelain"]
    assert git.gitCmd(status).stdout == "?? a.db\n?? a.log\n"
    assert git.gitCmd([*git.personal_ignores(), *status]).stdout == ("?? a.db\n" if configured else "?? a.log\n")
