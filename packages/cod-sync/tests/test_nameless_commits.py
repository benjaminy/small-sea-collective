"""Micro tests: Small Sea's commits carry nobody's name, whatever Git knows."""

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
