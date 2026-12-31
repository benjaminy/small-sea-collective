"""Low-level Git subprocess execution.

Lives below every other Cod Sync module so that repo.py, protocol.py, and
outside callers can share one Git entry point without a dependency cycle.
"""

import logging
import os
import subprocess
from collections.abc import Mapping

logger = logging.getLogger("cod_sync")

_NAME, _EMAIL = "Small Sea", "nobody@small-sea.invalid"
_NOBODY = {
    "GIT_AUTHOR_NAME": _NAME, "GIT_AUTHOR_EMAIL": _EMAIL,
    "GIT_COMMITTER_NAME": _NAME, "GIT_COMMITTER_EMAIL": _EMAIL,
}
# Without these two, Git still reads ~/.config/git/ignore and ~/.config/git/attributes.
_NO_FILES = {"core.excludesFile": "", "core.attributesFile": ""}


def impersonal(env: Mapping[str, str] | None) -> dict[str, str]:
    """Return env (default: this process's), for a Git that ignores the person's own setup.

    Commits are in nobody's name. Otherwise Git would put the person's own name
    and email address in commits that every teammate keeps, and would refuse to
    commit where it knows neither. A commit's signature says which device made it.

    Git also reads none of the person's settings. A developer may ignore *.db
    files, run checks before every commit, or refuse merges that aren't
    fast-forward, and each of those would stop Small Sea from working.
    """
    return _with_config({
        **(os.environ if env is None else env), **_NOBODY,
        "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_ATTR_NOSYSTEM": "1",
    }, _NO_FILES)


def personal_ignores() -> list[str]:
    """Git options that bring back the list of files that the person's own Git ignores."""
    # From the top of the disk, because the current folder may be in some other repository.
    asked = subprocess.run(["git", "-C", os.path.abspath(os.sep), "config", "--path", "core.excludesFile"],
                           capture_output=True, text=True)
    config_home = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    path = asked.stdout.rstrip("\n") if asked.returncode == 0 else os.path.join(config_home, "git", "ignore")
    return ["-c", f"core.excludesFile={path}"]


def _with_config(env: Mapping[str, str], settings: Mapping[str, str]) -> dict[str, str]:
    env = dict(env)
    count = int(env.get("GIT_CONFIG_COUNT", "0"))
    for key, value in settings.items():
        env[f"GIT_CONFIG_KEY_{count}"] = key
        env[f"GIT_CONFIG_VALUE_{count}"] = value
        count += 1
    env["GIT_CONFIG_COUNT"] = str(count)
    return env


class GitCmdFailed(Exception):
    def __init__(self, params, exit_code, out, err):
        self.params = params
        self.exit_code = exit_code
        self.out = out
        self.err = err

    def __str__(self):
        return f"ERROR. git cmd failed. `git {' '.join(self.params)}` => {self.exit_code}. o:'{self.out}' e:'{self.err}'"


def gitCmd(git_params, raise_on_error=True, env=None, input=None):
    return _run(git_params, text=True, raise_on_error=raise_on_error, env=env, input=input)


def gitCmdBinary(git_params, raise_on_error=True, env=None):
    """Run a git command whose stdout must survive as exact bytes.

    Blob contents and path names are not text: decoding them would corrupt a
    SQLite file and mangle a path that is not valid UTF-8. stderr is still
    decoded, because it only ever carries git's own diagnostics.
    """
    return _run(git_params, text=False, raise_on_error=raise_on_error, env=env)


def _run(git_params, *, text, raise_on_error, env, input=None):
    git_cmd = ["git"] + git_params
    result = subprocess.run(git_cmd, capture_output=True, text=text, env=impersonal(env), input=input)
    if result.returncode != 0:
        stderr = result.stderr if text else result.stderr.decode("utf-8", "replace")
        exn = GitCmdFailed(git_params, result.returncode, result.stdout, stderr)
        if raise_on_error:
            raise exn
        else:
            logger.debug(str(exn))
    return result


def signing_git_env(base_env: Mapping[str, str], *, program: str,
                    public_key: str, extra_env: Mapping[str, str] | None = None,
                    signing_key: str | None = None) -> dict[str, str]:
    """Return SSH signing config; signing_key selects an on-disk test key."""
    return _with_config({**base_env, **(extra_env or {})}, {
        "gpg.format": "ssh", "gpg.ssh.program": program,
        "user.signingkey": signing_key or f"key::{public_key}",
        "commit.gpgsign": "true",
    })
