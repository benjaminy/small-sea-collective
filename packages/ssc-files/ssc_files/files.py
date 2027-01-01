"""Core operations for Small Sea Files.

See spec.md for the design. Key points:

- One Files root per device/participant.
  files_root + participant_hex identify it.
- Niches are shared file trees backed by git repos, synced via Cod Sync.
- The niche registry (which niches exist per team) is itself a git repo
  synced via its own Cod Sync chain. It holds one SQLite file (registry.py).
- A niche's random ID identifies it everywhere: on disk, in storage and in
  checkouts.db. Functions here take an ID, or a name if it means one niche.
- Each niche has at most one local checkout per device, tracked in checkouts.db.
- Bundle temp files always live inside the niche/registry git dir so they
  never appear in user-visible checkout directories.
"""

import enum
import json
import os
import pathlib
import secrets
import shlex
import shutil
import sqlite3
import struct
import sys
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Awaitable, Callable, NamedTuple

import cod_sync.protocol as CS
from cod_sync.protocol import CodSync as _AsyncCodSync
from cod_sync.async_repo import Repo as _AsyncRepo
from cod_sync.git import GitCmdFailed, gitCmd, gitCmdBinary, personal_ignores, signing_git_env
from cod_sync.repo import RefImmutableConflictError, Repo
from cod_sync.work_context import WorkContext, commit_message_with_context

from ssc_files import registry
from ssc_files.registry import BadRegistryError


_APP_NAME = "SmallSeaCollectiveFiles"
CONTENT_PURPOSE = f"{_APP_NAME}/content"
REGISTRY_PURPOSE = f"{_APP_NAME}/registry"
MERGE_PURPOSE = f"{_APP_NAME}/merge"


class NicheResidency(enum.Enum):
    """How much of a niche exists locally on this device.

    Residency is about local materialization, not sync freshness. A niche can
    be CACHED or CHECKED_OUT and still be behind a teammate.

    REMOTE_ONLY  — No niche git dir on this device. The niche may still be
                   known via the shared registry.
    CACHED       — The niche git dir exists locally, possibly with fetched
                   refs or committed history, but no checkout is registered.
    CHECKED_OUT  — The niche git dir exists and a checkout is registered in
                   checkouts.db.
    """

    REMOTE_ONLY = "remote_only"
    CACHED = "cached"
    CHECKED_OUT = "checked_out"


class MergeConflictError(RuntimeError):
    """Raised when a pull leaves unresolved merge conflicts."""

    def __init__(self, paths):
        self.paths = paths
        super().__init__("Merge conflict during pull")


class UnresolvedConflictError(Exception):
    """Raised by publish, before it stages anything, when a file still holds both sides of a conflict."""

    def __init__(self, paths):
        self.paths = paths
        super().__init__(
            f"Both versions are still in: {', '.join(paths)}. Open each file and keep what you want, "
            "removing the lines that start with <<<<<<<, ======= and >>>>>>>. Then publish.")


class MergeWouldConflictError(RuntimeError):
    """Raised, before anything changes, when a merge told to refuse conflicts might have one.

    paths is empty when the merge was refused because several unrelated heads
    are parked, which says nothing about which files conflict.
    """

    def __init__(self, scope, paths):
        self.scope = scope
        self.paths = paths
        super().__init__(
            f"Merging would conflict in: {', '.join(paths)}" if paths
            else "Several unrelated versions are waiting to be merged"
        )


class UnauthorizedHistoryError(RuntimeError):
    """Raised when fetched history contains commits the Hub did not authorize."""

    def __init__(self, git_dir, sha, refusals):
        self.git_dir = git_dir
        self.sha = sha
        self.refusals = refusals
        super().__init__(f"Fetched history at {sha} contains unauthorized commits")


class DuplicateCheckoutError(ValueError):
    """Raised when trying to add a checkout for a niche that already has one.

    Remove the existing checkout before attaching a new location.
    """

    def __init__(self, team_name, niche_name, existing_path):
        self.team_name = team_name
        self.niche_name = niche_name
        self.existing_path = existing_path
        super().__init__(
            f"Niche '{niche_name}' in team '{team_name}' already has a checkout at "
            f"'{existing_path}'. Remove it before attaching a new one."
        )


class DirtyCheckoutError(RuntimeError):
    """Raised when a merge operation finds uncommitted changes in the user's checkout.

    Both tracked modifications and untracked files are treated as dirty.
    The checkout must be fully clean before integrating changes from teammates.
    This is intentional: non-git users should not need to understand the
    tracked/untracked distinction, and hiding untracked files could mask
    path-collision cases during merge.
    """

    def __init__(self, paths):
        self.paths = paths
        super().__init__(
            "Checkout has uncommitted changes. Publish or discard them before merging.\n"
            + "".join(f"  {p}\n" for p in paths)
        )


class LocalFilesInTheWayError(RuntimeError):
    """Raised, before anything changes, when Git would write over files that it isn't tracking."""

    def __init__(self, paths):
        self.paths = paths
        super().__init__(
            "The update would replace files that are already in this folder and that Files hasn't saved: "
            f"{', '.join(paths)}. Nothing changed. Move or rename them, then try again."
        )


class FolderNotEmptyError(RuntimeError):
    """Raised, before anything changes, when a new checkout's folder holds things that publishing would share."""

    def __init__(self, folder, names):
        self.folder = folder
        self.names = names
        first = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        super().__init__(
            f"{folder} already has something in it: {first}. "
            "If you attach it and then publish, all of that goes to your team."
        )


class PreviewOutdatedError(RuntimeError):
    """Raised, before anything changes, when a merge isn't the one that the person was shown."""

    def __init__(self):
        super().__init__(
            "Something changed after this page listed what the merge would do, so nothing was merged. "
            "Look at the new list, then merge if you still want to."
        )


class UnknownNicheError(ValueError):
    """No niche of this name is listed here or in any list fetched so far."""

    def __init__(self, team_name, niche):
        super().__init__(f"Niche '{niche}' does not exist in team '{team_name}'")


class AmbiguousNicheError(ValueError):
    """Several niches have this name, so the caller has to say which one by ID."""

    def __init__(self, niche, ids):
        self.ids = ids
        super().__init__(
            f"{len(ids)} different folders are called '{niche}'. "
            f"Use the ID of the one you mean: {', '.join(ids)}")


class NoCheckoutError(RuntimeError):
    """Raised when a merge operation is attempted but no checkout is attached.

    Fetch can still run without a checkout. Merge requires a checkout to
    exist so that fetched changes can be written to a visible location.

    The ``residency`` field indicates why there is no checkout:
    - NicheResidency.REMOTE_ONLY: no local niche data at all; run
      ``fetch_niche`` first, then attach a checkout.
    - NicheResidency.CACHED: the niche is fetched locally; attach a checkout
      directly, then merge.
    """

    def __init__(self, team_name, niche_name, residency=None):
        self.team_name = team_name
        self.niche_name = niche_name
        self.residency = residency
        if residency is NicheResidency.REMOTE_ONLY:
            detail = (
                "The niche has no local data yet. "
                "Run fetch_niche first to download it, then attach a checkout before merging."
            )
        else:
            detail = "Attach a checkout before merging."
        super().__init__(
            f"Niche '{niche_name}' in team '{team_name}' has no local checkout. {detail}"
        )


class StaleCheckoutError(RuntimeError):
    """Raised when the registered checkout directory no longer exists on disk.

    The checkout registration is still in the database, but the directory it
    points to has been moved or deleted. Remove the stale registration and
    re-attach at the correct path.
    """

    def __init__(self, team_name, niche_name, checkout_path):
        self.team_name = team_name
        self.niche_name = niche_name
        self.checkout_path = checkout_path
        super().__init__(
            f"Registered checkout '{checkout_path}' for niche '{niche_name}' in team "
            f"'{team_name}' no longer exists on disk. "
            "Remove the stale registration and re-attach at the correct path."
        )


@dataclass(frozen=True)
class FilesMaterializationContext:
    """Files-owned local coordinates; berth_id is the Files berth's directory ID."""

    participant_hex: str
    berth_id: str
    team_id: str
    team_name: str
    app_name: str = _APP_NAME

    def __str__(self):
        return self.team_name

    @classmethod
    def from_session_info(cls, info):
        missing = [
            key for key in ("participant_hex", "team_id", "berth_id", "team_name", "app_name")
            if not info.get(key)
        ]
        if missing:
            raise ValueError(
                "Hub session_info missing required Files materialization field(s): "
                + ", ".join(missing)
            )
        if info.get("app_name") != "SmallSeaCollectiveFiles":
            raise ValueError(
                "Hub session_info app_name must be 'SmallSeaCollectiveFiles' for Files "
                f"materialization, got {info.get('app_name')!r}"
            )
        return cls(
            participant_hex=str(info["participant_hex"]),
            berth_id=str(info["berth_id"]),
            team_id=str(info["team_id"]),
            team_name=str(info["team_name"]),
            app_name=str(info["app_name"]),
        )


@dataclass(frozen=True)
class CommitSigner:
    team_id: str
    berth_id: str
    authority_view: bytes
    env: dict[str, str]
    # An async function that asks the Hub to judge every commit reachable
    # from a head. It opens its own Hub connection, so the signer outlives
    # the connection it was built on.
    verify: Callable[[pathlib.Path | str, str], Awaitable[dict]]
    # The Hub session the signer was built from. Verification, signing, and
    # the operation's store all use it, so a later login cannot swap the
    # session out from under an operation. None for test signers that never
    # reach a Hub.
    session_token: str | None = None

    async def verify_history(self, repo, head):
        """Let Cod Sync use the same Hub decision as Files integration."""
        return await _authorize_history(repo.git_dir, head, self)

    @classmethod
    async def from_session(cls, session, hub_url, verify):
        """A signer for the berth of session, an async Hub session.

        verify must judge history under the same session.
        """
        info = await session.session_info()
        program = shutil.which("small-sea-git-sign")
        if program is None:
            raise FileNotFoundError("small-sea-git-sign is not on PATH")
        return cls(
            info["team_id"], info["berth_id"], await session.authority_view(),
            signing_git_env(
                os.environ, program=program, public_key=await session.signing_public_key(),
                extra_env={"SMALL_SEA_HUB_URL": hub_url,
                           "SMALL_SEA_SESSION_TOKEN": session.token},
            ), verify, session.token,
        )

    def message(self, message, purpose):
        return commit_message_with_context(
            message, WorkContext("commit", self.team_id, self.berth_id,
                                 purpose, self.authority_view)
        )


def materialization_context_from_session_info(info):
    return FilesMaterializationContext.from_session_info(info)


def _validate_context(participant_hex, context):
    if not isinstance(context, FilesMaterializationContext):
        raise TypeError(
            "Files operations require a FilesMaterializationContext; "
            f"got {type(context).__name__}"
        )
    if context.participant_hex != participant_hex:
        raise ValueError(
            "Files materialization context participant "
            f"{context.participant_hex!r} does not match requested "
            f"participant {participant_hex!r}"
        )
    return context


def _validate_signer(context, signer):
    if not isinstance(signer, CommitSigner):
        raise TypeError("Files commit operations require a CommitSigner")
    if signer.berth_id != context.berth_id or signer.team_id != context.team_id:
        raise ValueError("Files signer team or berth does not match materialization context")
    return signer


def uuid7():
    """Generate a UUIDv7 (time-ordered, random) as 16 bytes."""
    timestamp_ms = int(time.time() * 1000)
    rand_bytes = secrets.token_bytes(10)
    b = struct.pack(">Q", timestamp_ms)[2:]  # 6 bytes of timestamp
    b += bytes([(0x70 | (rand_bytes[0] & 0x0F)), rand_bytes[1]])  # ver + rand_a
    b += bytes([0x80 | (rand_bytes[2] & 0x3F)]) + rand_bytes[3:10]  # variant + rand_b
    return b


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------

def _participant_dir(files_root, participant_hex):
    return pathlib.Path(files_root) / "participants" / participant_hex


def _checkouts_db_path(files_root, participant_hex):
    return _participant_dir(files_root, participant_hex) / "checkouts.db"


def _team_dir(files_root, context):
    return _participant_dir(files_root, context.participant_hex) / "teams" / context.berth_id


def _team_metadata_path(files_root, context):
    return _team_dir(files_root, context) / "metadata.json"


def _write_team_metadata(files_root, context):
    path = _team_metadata_path(files_root, context)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "berth_id": context.berth_id,
                "team_id": context.team_id,
                "team_name": context.team_name,
                "app_name": context.app_name,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


def materialize_team(files_root, context):
    """Record a team as locally materialized.

    Writes metadata.json for the team so subsequent offline name→id resolution
    can find it. Called once at login time, after the Hub session has supplied
    berth and team IDs via session_info. Idempotent: rewriting with the same content is
    a no-op for path resolvers.
    """
    _validate_context(context.participant_hex, context)
    _write_team_metadata(files_root, context)


def iter_materialized_teams(files_root, participant_hex):
    """Yield FilesMaterializationContext for every team materialized for this participant.

    Entries whose metadata.json is missing, malformed, or fails Files'
    integrity rules (app_name must be SmallSeaCollectiveFiles, berth_id must match the
    directory name, team_name must be non-empty) are skipped silently.
    """
    teams_dir = _participant_dir(files_root, participant_hex) / "teams"
    if not teams_dir.exists():
        return
    for team_dir in sorted(teams_dir.iterdir()):
        metadata_path = team_dir / "metadata.json"
        if not metadata_path.exists():
            continue
        try:
            data = json.loads(metadata_path.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        if data.get("app_name") != "SmallSeaCollectiveFiles":
            continue
        if data.get("berth_id") != team_dir.name:
            continue
        team_name = data.get("team_name")
        if not team_name:
            continue
        yield FilesMaterializationContext(
            participant_hex=participant_hex,
            berth_id=team_dir.name,
            team_id=data.get("team_id"),
            team_name=str(team_name),
            app_name="SmallSeaCollectiveFiles",
        )


def _registry_git_dir(files_root, context):
    return _team_dir(files_root, context) / "registry" / "git"


def _registry_checkout_dir(files_root, context):
    return _team_dir(files_root, context) / "registry" / "checkout"


def _niche_git_dir(files_root, context, niche):
    return _team_dir(files_root, context) / "niches" / resolve_niche(files_root, context, niche) / "git"


# ---------------------------------------------------------------------------
# Reading the registry
# ---------------------------------------------------------------------------

def _own_registry(files_root, context):
    """The bytes of this device's registry file, empty if it lists nothing yet."""
    path = _registry_checkout_dir(files_root, context) / registry.FILENAME
    return path.read_bytes() if path.exists() else b""


def _read_registry(git_dir, sha):
    """The niches listed in one registry commit, such as a fetched one that isn't merged yet.

    The commit must hold the registry file and nothing else. Its files get checked
    out here, and SQLite would act on a journal lying beside the registry.
    """
    prefix = ["--git-dir", str(git_dir)]
    tree = _nul_fields(gitCmdBinary(prefix + ["ls-tree", "-z", sha]))
    if len(tree) != 1 or not tree[0].startswith("100644 blob ") or not tree[0].endswith(f"\t{registry.FILENAME}"):
        raise BadRegistryError("The list of folders isn't one that this version of Files would have written.")
    return registry.rows(gitCmdBinary(prefix + ["show", f"{sha}:{registry.FILENAME}"]).stdout)


def niches_in_registry(files_root, context, sha):
    return _read_registry(_registry_git_dir(files_root, context), sha)


def resolve_niche(files_root, context, niche):
    """The ID of a niche, given its ID or a name.

    A name is looked up in this device's registry, then in the ones fetched but
    not yet merged. Raises UnknownNicheError, or AmbiguousNicheError if the name
    means several niches.
    """
    if registry.is_niche_id(niche):
        return niche
    try:
        name = registry.canonical_name(niche)
    except ValueError:
        raise UnknownNicheError(context.team_name, niche) from None
    ids = [row["id"] for row in registry.rows(_own_registry(files_root, context)) if row["name"] == name]
    git_dir = _registry_git_dir(files_root, context)
    if not ids and git_dir.exists():
        fetched = gitCmd(["--git-dir", str(git_dir), "for-each-ref", "--format=%(objectname)"]).stdout.split()
        found = set()
        for sha in set(fetched):
            try:
                found |= {row["id"] for row in _read_registry(git_dir, sha) if row["name"] == name}
            except BadRegistryError:
                continue  # merging it says what is wrong
        ids = sorted(found)
    if not ids:
        raise UnknownNicheError(context.team_name, niche)
    if len(ids) > 1:
        raise AmbiguousNicheError(name, ids)
    return ids[0]


def niche_label(files_root, context, niche):
    """What to call a niche: its name, and part of its ID if another niche here has the same name."""
    rows = registry.rows(_own_registry(files_root, context))
    name = next((row["name"] for row in rows if row["id"] == niche), None)
    if name is None:
        return niche
    return _label(name, niche, [row["name"] for row in rows].count(name) > 1)


def _label(name, niche_id, shared_name):
    # The start of a UUIDv7 is a time, so the end tells two niches apart better.
    return f"{name} (…{niche_id[-6:]})" if shared_name else name



# ---------------------------------------------------------------------------
# SQLite helpers
# ---------------------------------------------------------------------------

_CHECKOUTS_DB_VERSION = 5

_CHECKOUTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS checkout (
    id            BLOB PRIMARY KEY,
    berth_id      TEXT NOT NULL,
    niche_id    TEXT NOT NULL,
    checkout_path TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    UNIQUE (berth_id, niche_id)
);
CREATE TABLE IF NOT EXISTS peer_sync (
    berth_id         TEXT NOT NULL,
    repo_kind        TEXT NOT NULL,
    niche_id       TEXT NOT NULL,
    teammate_id        TEXT NOT NULL,
    last_fetched_sha TEXT,
    last_merged_sha  TEXT,
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (berth_id, repo_kind, niche_id, teammate_id)
);
CREATE TABLE IF NOT EXISTS peer_signal_watermark (
    berth_id   TEXT NOT NULL,
    teammate_id  TEXT NOT NULL,
    count      INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (berth_id, teammate_id)
);
-- What this device last uploaded. niche_id is '' for the registry.
CREATE TABLE IF NOT EXISTS last_upload (
    berth_id       TEXT NOT NULL,
    niche_id     TEXT NOT NULL,
    head           TEXT NOT NULL,
    PRIMARY KEY (berth_id, niche_id)
);
"""


def _connect_checkouts(files_root, participant_hex):
    db = _checkouts_db_path(files_root, participant_hex)
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row

    # Check schema version; recreate the DB if stale. checkouts.db is
    # device-local and reconstructable, so recreation is safe.
    try:
        row = conn.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
        version = row[0] if row else None
    except sqlite3.OperationalError:
        version = None

    if version != _CHECKOUTS_DB_VERSION:
        conn.close()
        db.unlink(missing_ok=True)
        conn = sqlite3.connect(str(db))
        conn.row_factory = sqlite3.Row

    conn.executescript(_CHECKOUTS_SCHEMA)

    if not conn.execute("SELECT 1 FROM schema_version LIMIT 1").fetchone():
        conn.execute(
            "INSERT INTO schema_version (version) VALUES (?)", (_CHECKOUTS_DB_VERSION,)
        )
        conn.commit()

    return conn


def _niche_key(files_root, context, niche):
    """How checkouts.db refers to a niche. The registry, niche None, is ''."""
    return resolve_niche(files_root, context, niche) if niche else ""


def _record_peer_fetch(
    files_root,
    participant_hex,
    context,
    repo_kind,
    niche,
    teammate_id,
    fetched_sha,
):
    context = _validate_context(participant_hex, context)
    conn = _connect_checkouts(files_root, participant_hex)
    conn.execute(
        """
        INSERT INTO peer_sync (
            berth_id, repo_kind, niche_id, teammate_id,
            last_fetched_sha, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(berth_id, repo_kind, niche_id, teammate_id)
        DO UPDATE SET
            last_fetched_sha = excluded.last_fetched_sha,
            updated_at = excluded.updated_at
        """,
        (
            context.berth_id,
            repo_kind,
            _niche_key(files_root, context, niche),
            teammate_id,
            fetched_sha,
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    conn.commit()
    conn.close()


def _record_peer_merge(
    files_root,
    participant_hex,
    context,
    repo_kind,
    niche,
    teammate_id,
    merged_sha,
):
    context = _validate_context(participant_hex, context)
    conn = _connect_checkouts(files_root, participant_hex)
    conn.execute(
        """
        INSERT INTO peer_sync (
            berth_id, repo_kind, niche_id, teammate_id,
            last_fetched_sha, last_merged_sha, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(berth_id, repo_kind, niche_id, teammate_id)
        DO UPDATE SET
            last_fetched_sha = excluded.last_fetched_sha,
            last_merged_sha = excluded.last_merged_sha,
            updated_at = excluded.updated_at
        """,
        (
            context.berth_id,
            repo_kind,
            _niche_key(files_root, context, niche),
            teammate_id,
            merged_sha,
            merged_sha,
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    conn.commit()
    conn.close()


def _peer_sync_row(files_root, participant_hex, context, repo_kind, niche, teammate_id):
    context = _validate_context(participant_hex, context)
    conn = _connect_checkouts(files_root, participant_hex)
    row = conn.execute(
        """
        SELECT berth_id, repo_kind, niche_id, teammate_id, last_fetched_sha, last_merged_sha
        FROM peer_sync
        WHERE berth_id = ? AND repo_kind = ? AND niche_id = ? AND teammate_id = ?
        """,
        (context.berth_id, repo_kind, _niche_key(files_root, context, niche), teammate_id),
    ).fetchone()
    conn.close()
    return row


def get_peer_signal_watermark(files_root, participant_hex, context, teammate_id):
    context = _validate_context(participant_hex, context)
    conn = _connect_checkouts(files_root, participant_hex)
    row = conn.execute(
        "SELECT count FROM peer_signal_watermark WHERE berth_id = ? AND teammate_id = ?",
        (context.berth_id, teammate_id),
    ).fetchone()
    conn.close()
    return int(row["count"]) if row else 0


def set_peer_signal_watermark(files_root, participant_hex, context, teammate_id, count):
    context = _validate_context(participant_hex, context)
    conn = _connect_checkouts(files_root, participant_hex)
    conn.execute(
        """
        INSERT INTO peer_signal_watermark (berth_id, teammate_id, count, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(berth_id, teammate_id)
        DO UPDATE SET count = excluded.count, updated_at = excluded.updated_at
        """,
        (
            context.berth_id,
            teammate_id,
            int(count),
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    conn.commit()
    conn.close()


def clear_peer_signal_watermark(files_root, participant_hex, context, teammate_id):
    context = _validate_context(participant_hex, context)
    conn = _connect_checkouts(files_root, participant_hex)
    conn.execute(
        "DELETE FROM peer_signal_watermark WHERE berth_id = ? AND teammate_id = ?",
        (context.berth_id, teammate_id),
    )
    conn.commit()
    conn.close()


def last_upload(files_root, participant_hex, context, niche):
    """Return a row with the head of this device's last upload of a niche, or None.

    Pass niche None for the registry.
    """
    context = _validate_context(participant_hex, context)
    conn = _connect_checkouts(files_root, participant_hex)
    row = conn.execute(
        "SELECT head FROM last_upload WHERE berth_id = ? AND niche_id = ?",
        (context.berth_id, _niche_key(files_root, context, niche)),
    ).fetchone()
    conn.close()
    return row


def record_upload(files_root, participant_hex, context, niche, head):
    context = _validate_context(participant_hex, context)
    conn = _connect_checkouts(files_root, participant_hex)
    conn.execute(
        "INSERT OR REPLACE INTO last_upload (berth_id, niche_id, head) VALUES (?, ?, ?)",
        (context.berth_id, _niche_key(files_root, context, niche), head),
    )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Git work tree helpers
# ---------------------------------------------------------------------------

def _has_commits(git_dir):
    r = gitCmd(["--git-dir", str(git_dir), "rev-parse", "HEAD"], raise_on_error=False)
    return r.returncode == 0


def _make_work_tree(git_dir, dest):
    """Create dest and populate it from git_dir if the repo has commits.

    The checkout receives only user files; git metadata stays in git_dir.
    """
    dest = pathlib.Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    if _has_commits(git_dir):
        gitCmd([
            "--git-dir", str(git_dir), "--work-tree", str(dest),
            "checkout", "HEAD", "--", ".",
        ])


def _refresh_work_tree(git_dir, dest):
    """Update dest to match HEAD, leaving untracked files alone.

    Uses 'checkout HEAD -- .' which overwrites tracked files that differ
    from HEAD but does not remove files that HEAD doesn't know about.
    Silently skips if dest does not exist.
    """
    dest = pathlib.Path(dest)
    if not dest.exists():
        return
    gitCmd([
        "--git-dir", str(git_dir), "--work-tree", str(dest),
        "checkout", "HEAD", "--", ".",
    ])


def _is_checkout_clean(checkout_path, git_dir):
    """Return True if the checkout has no tracked or untracked changes.

    Returns False — rather than raising — if the checkout directory does not
    exist on disk or if git exits non-zero for any reason. This prevents a
    missing or unreadable checkout from being mistaken for a clean one.

    Uses 'git status --porcelain' which reports both tracked modifications
    and untracked files. Untracked files block merge operations just as
    tracked changes do — this is intentional: non-git users should not need
    to understand the tracked/untracked distinction, and hiding untracked
    files from the check could mask path-collision cases during merge.

    Always called with the user's checkout_path.
    """
    if not pathlib.Path(checkout_path).exists():
        return False
    result = gitCmd(
        [
            *personal_ignores(), "--git-dir", str(git_dir), "--work-tree", str(checkout_path),
            "status", "--porcelain",
        ],
        raise_on_error=False,
    )
    return result.returncode == 0 and result.stdout.strip() == ""


def _nul_fields(result):
    """Split the output of a Git command run with -z, which leaves file names unquoted."""
    return result.stdout.decode("utf-8", "replace").split("\0")[:-1]


def _conflict_paths(git_dir, work_tree):
    """Return unresolved merge-conflict paths for a git/work tree pair."""
    result = gitCmdBinary(
        [
            "--git-dir", str(git_dir), "--work-tree", str(work_tree),
            "diff", "--name-only", "--diff-filter=U", "-z",
        ],
        raise_on_error=False,
    )
    return _nul_fields(result)


def _unrelated(scope):
    """Let Git merge two registries that began separately, but never two folders.

    People may each add their first folder before seeing the other's registry.
    Its merge driver combines the two lists by folder ID.
    """
    return ["--allow-unrelated-histories"] if scope == "registry" else []


def _driver():
    """Git options that let it run the registry's merge driver.

    Given on each command, because a path stored in the repository would go stale
    if Python moved. Git runs the driver inside the registry's checkout, so -I
    keeps Python from importing anything there.
    """
    program = shlex.join([sys.executable, "-I", registry.__file__])
    return ["-c", f"merge.ssc-files-registry.driver={program} %O %A %B %L"]


def _merged_tree(git_dir, work_tree, sha, scope):
    """The tree that merging sha into HEAD would give, the paths that would conflict, and Git's messages.

    Each message is (paths, type, text). Git keeps the types stable, such as
    "Auto-merging" and "CONFLICT (binary)", so that programs can rely on them.

    Git computes the merge without touching HEAD, the index or the work tree.
    It runs inside the work tree so that it reads the .gitattributes there, as
    the merge itself will.
    """
    command = [
        *_driver(), "-C", str(work_tree), "--git-dir", str(pathlib.Path(git_dir).resolve()), "--work-tree", ".",
        "merge-tree", "--write-tree", "--name-only", "--messages", "-z",
        *_unrelated(scope), "HEAD", sha,
    ]
    result = gitCmdBinary(command, raise_on_error=False)
    if result.returncode not in (0, 1):
        raise GitCmdFailed(command, result.returncode, result.stdout, result.stderr)
    fields = iter(_nul_fields(result))
    tree = next(fields)
    conflicts = list(iter(lambda: next(fields, ""), ""))  # an empty field ends them
    messages = [([next(fields) for _ in range(int(count))], next(fields), next(fields).strip()) for count in fields]
    return tree, conflicts, messages


def _require_no_merge_conflict(git_dir, work_tree, sha, scope):
    """Raise MergeWouldConflictError if merging sha into HEAD would conflict."""
    _tree, conflicts, _messages = _merged_tree(git_dir, work_tree, sha, scope)
    if conflicts:
        raise MergeWouldConflictError(scope, conflicts)


def _tree_paths(git_dir, tree):
    return _nul_fields(gitCmdBinary(["--git-dir", str(git_dir), "ls-tree", "-r", "-z", "--name-only", tree]))


def _files_in_the_way(work_tree, writes, tracked):
    """What is on disk where Git would write one of these paths, but isn't in tracked.

    Git refuses to replace most such files itself, but not ones that a .gitignore
    tells it to ignore, and it never mentions those.
    """
    def key(path):
        return unicodedata.normalize("NFC", path).casefold()

    tracked = set(tracked)
    spellings = {}
    for path in tracked:
        spellings.setdefault(key(path), []).append(path)

    def known(file):
        # Many disks treat Notes.txt and notes.txt as one file, so changing only the
        # case of a tracked file's name puts nothing new in the way. Only the disk knows.
        return file in tracked or any(
            os.path.lexists(work_tree / path)
            and os.path.samestat(os.lstat(work_tree / path), os.lstat(work_tree / file))
            for path in spellings.get(key(file), ()))

    in_the_way = []
    for path in writes:
        parts = pathlib.PurePosixPath(path).parts
        above = next((folder for folder in ("/".join(parts[:n]) for n in range(1, len(parts)))
                      if os.path.lexists(work_tree / folder)
                      and (os.path.islink(work_tree / folder) or not os.path.isdir(work_tree / folder))), None)
        place = above or path
        full = work_tree / place
        if full.is_dir() and not full.is_symlink():
            found = [file.relative_to(work_tree).as_posix() for file in full.rglob("*")
                     if file.is_symlink() or not file.is_dir()]
        else:
            found = [place] if os.path.lexists(full) else []
        in_the_way += [file for file in found if not known(file)]
    return sorted(set(in_the_way))


def _would_replace(git_dir, work_tree, tree):
    """The files here that HEAD doesn't have and that writing tree would replace."""
    tracked = _tree_paths(git_dir, "HEAD") if _has_commits(git_dir) else []
    had = set(tracked)
    writes = [path for path in _tree_paths(git_dir, tree) if path not in had]
    return _files_in_the_way(pathlib.Path(work_tree), writes, tracked)


def _require_nothing_in_the_way(git_dir, work_tree, sha, scope):
    """Raise LocalFilesInTheWayError if merging sha would replace a file that HEAD doesn't have."""
    tree = _merged_tree(git_dir, work_tree, sha, scope)[0] if _has_commits(git_dir) else sha
    in_the_way = _would_replace(git_dir, work_tree, tree)
    if in_the_way:
        raise LocalFilesInTheWayError(in_the_way)


def _require_nothing_replaced(git_dir, dest):
    """Raise LocalFilesInTheWayError if filling dest from HEAD would change something already there."""
    if not dest.exists() or not _has_commits(git_dir):
        return
    prefix = ["--git-dir", str(git_dir), "--work-tree", str(dest)]
    gitCmd(prefix + ["read-tree", "HEAD"])
    # Paths that differ from HEAD, including those that aren't there at all.
    differing = _nul_fields(gitCmdBinary(prefix + ["diff", "--name-only", "-z"]))
    same = set(_tree_paths(git_dir, "HEAD")) - set(differing)
    in_the_way = _files_in_the_way(dest, differing, same)
    if in_the_way:
        raise LocalFilesInTheWayError(in_the_way)


def _not_yet_shared(git_dir, dest):
    """Names in dest that publishing would add. A folder counts as one name, and ends in /."""
    if not dest.exists():
        return []
    status = gitCmdBinary([*personal_ignores(), "--git-dir", str(git_dir), "--work-tree", str(dest),
                           "status", "--porcelain", "-z", "--no-renames", "--untracked-files=normal"])
    return [entry[3:] for entry in _nul_fields(status) if entry.startswith("?? ")]


def _require_at_most_one_head(heads, scope):
    """Raise MergeWouldConflictError if several parked heads need merging.

    Each might merge cleanly into HEAD yet conflict with another, and that
    would only show once the first had already changed the checkout.
    """
    if len(heads) > 1:
        raise MergeWouldConflictError(scope, [])


def _resolve_ref(git_dir, ref_name):
    result = gitCmd(
        ["--git-dir", str(git_dir), "rev-parse", "--verify", ref_name],
        raise_on_error=False,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def _is_ancestor(git_dir, maybe_ancestor, descendant="HEAD"):
    result = gitCmd(
        [
            "--git-dir", str(git_dir),
            "merge-base", "--is-ancestor", maybe_ancestor, descendant,
        ],
        raise_on_error=False,
    )
    return result.returncode == 0


def _peer_ref_name(teammate_id, branch="main"):
    return f"refs/peers/{teammate_id}/{branch}"


async def _merge_parked_self_refs(git_dir, checkout, signer, scope, recheck=None, refuse_conflicts=False):
    """Merge every outstanding parked self-store ref into checkout.

    Returns the SHAs actually merged, in merge order, and an empty list when
    nothing is outstanding. Ancestors of another outstanding parked head are
    omitted before merging: the descendant already contains them, while an
    arbitrary ref-name order could make the ancestor create a conflict that
    merging the descendant directly avoids. Ancestry is still retested before
    each merge because one incomparable merge can absorb another ref.

    With refuse_conflicts, several outstanding heads are refused outright.
    """
    maximal = CS.outstanding_parked_heads(Repo(git_dir))
    if refuse_conflicts:
        _require_at_most_one_head(maximal, scope)

    merged = []
    for ref, sha in maximal:
        if _has_commits(git_dir) and _is_ancestor(git_dir, sha, "HEAD"):
            continue
        await _cod_merge_ref(git_dir, checkout, ref, signer, recheck,
                             scope=scope, refuse_conflicts=refuse_conflicts)
        merged.append(sha)
    return merged


async def _cod_fetch_self(git_dir, remote, signer):
    """Fetch this participant's own store and park its head immutably.

    Uses the same parked-ref name a refused publication would use, so
    merge_self integrates it. Moves no branch and writes nothing to the store.
    Returns the parked SHA.
    """
    repo = _AsyncRepo(git_dir)
    result = await _AsyncCodSync(repo, remote, verifier=signer).fetch()
    await repo.create_ref_immutable(CS.parked_ref_name(result.link_uid), result.observed_head)
    return result.observed_head


# ---------------------------------------------------------------------------
# Registry helpers (internal)
# ---------------------------------------------------------------------------

def _init_git_dir(git_dir):
    """Initialise a git dir that supports attached work trees.

    Uses --bare for the layout (no working tree files at the root) but
    immediately sets core.bare = false so that 'git checkout' and other
    work-tree commands succeed when run from a linked work tree.
    """
    gitCmd(["init", "--bare", "-b", "main", str(git_dir)])
    gitCmd(["--git-dir", str(git_dir), "config", "core.bare", "false"])


def _ensure_registry(files_root, participant_hex, context):
    """Lazily create the registry git repo and checkout for a team."""
    context = _validate_context(participant_hex, context)
    _write_team_metadata(files_root, context)
    git_dir = _registry_git_dir(files_root, context)
    checkout = _registry_checkout_dir(files_root, context)
    if not git_dir.exists():
        git_dir.mkdir(parents=True)
        _init_git_dir(git_dir)
        # Here, and not in a tracked .gitattributes, so that no teammate can change it.
        (git_dir / "info").mkdir(exist_ok=True)
        (git_dir / "info" / "attributes").write_text(f"{registry.FILENAME} merge=ssc-files-registry\n")
    if not checkout.exists():
        _make_work_tree(git_dir, checkout)


# ---------------------------------------------------------------------------
# Cod Sync push/pull primitives
# ---------------------------------------------------------------------------

async def _cod_push(git_dir, remote, signer):
    """Publish git_dir to remote via Cod Sync bundle transfer."""
    return await _AsyncCodSync(_AsyncRepo(git_dir), remote, verifier=signer).publish()


async def _cod_pull(git_dir, checkout, remote, signer, recheck=None, *, scope="niche"):
    """Fetch from remote and merge the observed head into the user checkout.

    The fetch itself needs no work tree and moves no ref; the merge names the
    fetched SHA explicitly. recheck is as in _cod_merge_ref.
    """
    result = await _AsyncCodSync(_AsyncRepo(git_dir), remote, verifier=signer).fetch()
    # _cod_merge_ref decides between merging and adopting the fetched head
    # after authorization, so a commit made during that wait is merged, not
    # discarded.
    await _cod_merge_ref(git_dir, checkout, result.observed_head, signer, recheck, scope=scope)
    return result


class PeerFetch(NamedTuple):
    """What a fetch from a teammate left parked here."""

    sha: str
    # The store offered an older version than the one already parked, which stays.
    offered_older: bool


class SplitVersionError(Exception):
    """A teammate's store shows a version that split from the one already parked.

    Neither builds on the other. The parked version stays, and the one shown is
    kept under its own ref so that people can compare them. If that ref already
    holds a different version, because two uploads used the same ID, the ref
    stays as it is and reused_id_of names the version it holds.
    """

    def __init__(self, parked_sha: str, shown_sha: str, reused_id_of: str | None = None):
        super().__init__(f"{shown_sha} split from the parked version {parked_sha}")
        self.parked_sha = parked_sha
        self.shown_sha = shown_sha
        self.reused_id_of = reused_id_of


async def _cod_fetch(git_dir, remote, pin_to_ref, signer):
    """Fetch from remote and pin the result to a local ref.

    Operates on git_dir directly — no work tree needed for fetch operations.
    Safe to call when no checkout is registered (CACHED state).
    """
    repo = _AsyncRepo(git_dir)
    try:
        result = await _AsyncCodSync(repo, remote, verifier=signer).fetch(pin_to_ref=pin_to_ref)
    except CS.PinIntegrationRequiredError as exc:
        peer = pin_to_ref.rpartition("/")[0]
        reused_id_of = None
        try:
            await repo.create_ref_immutable(f"{peer}/split/{exc.link_uid}", exc.observed_head)
        except RefImmutableConflictError as taken:
            reused_id_of = taken.current_sha
        raise SplitVersionError(exc.current_sha, exc.observed_head, reused_id_of) from exc
    # The pin may be newer than this observation if a later fetch already
    # landed, and callers must record what is actually parked.
    return PeerFetch(result.pinned_head, result.pin_disposition == "stale")


async def _cod_merge_ref(git_dir, checkout, ref_name, signer, recheck=None, *, scope="niche", refuse_conflicts=False):
    """Merge a parked peer ref into the user checkout.

    Uses explicit --git-dir/--work-tree flags throughout.

    Other tasks run while the Hub authorizes the history, and one of them may
    detach the checkout or attach another. recheck, when given, returns the
    checkout to write into or raises; it runs after authorization, with no
    await between it and Git.

    With refuse_conflicts, a merge that would conflict raises
    MergeWouldConflictError and changes nothing. A registry that this app would
    not have written raises BadRegistryError.
    """
    checked_sha = await _authorize_history(git_dir, ref_name, signer)
    if recheck is not None:
        checkout = recheck()
    if scope == "registry":
        _read_registry(git_dir, checked_sha)
    _require_nothing_in_the_way(git_dir, checkout, checked_sha, scope)
    git_prefix = [*_driver(), "--git-dir", str(git_dir), "--work-tree", str(checkout)]
    if _has_commits(git_dir):
        if refuse_conflicts:
            _require_no_merge_conflict(git_dir, checkout, checked_sha, scope)
        command = git_prefix + ["merge", *_unrelated(scope), "-m", signer.message(
            f"Merge {checked_sha}", MERGE_PURPOSE), checked_sha]
        result = gitCmd(command, raise_on_error=False, env=signer.env)
        if result.returncode != 0:
            paths = _conflict_paths(git_dir, checkout)
            if paths:
                raise MergeConflictError(paths)
            raise GitCmdFailed(command, result.returncode, result.stdout, result.stderr)
    else:
        # No local history: initialise the branch from the parked peer ref.
        # Content conflicts are impossible here; GitCmdFailed propagates as-is.
        gitCmd(git_prefix + ["checkout", "-B", "main", checked_sha])


async def _authorize_history(git_dir, ref, signer):
    sha = _resolve_ref(git_dir, ref)
    if sha is None:
        raise ValueError(f"Fetched ref {ref!r} does not resolve to a commit")
    result = await signer.verify(git_dir, sha)
    refusals = [entry for entry in result["commits"] if entry["result"] != "authorized"]
    if refusals:
        raise UnauthorizedHistoryError(git_dir, sha, refusals)
    return sha


def describe_commit(git_dir, sha):
    """Show the change from the first parent, including a merge's resolution."""
    prefix = ["--git-dir", str(git_dir)]
    subject = gitCmdBinary(prefix + ["show", "-s", "--format=%s", sha]).stdout
    diff = prefix + ["diff-tree", "--no-commit-id", "--root", "--diff-merges=first-parent",
                     "--no-ext-diff", "--no-textconv", "-r"]
    paths = gitCmdBinary(diff + ["--name-only", "-z", sha])
    patch = gitCmdBinary(diff + ["-p", "--no-color", sha]).stdout
    return {"subject": subject.decode("utf-8", "replace").strip(),
            "paths": _nul_fields(paths),
            "patch": patch.decode("utf-8", "replace")}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def init_files(files_root, participant_hex):
    """Create the files directory and local checkout registry database."""
    pdir = _participant_dir(files_root, participant_hex)
    pdir.mkdir(parents=True, exist_ok=True)
    conn = _connect_checkouts(files_root, participant_hex)
    conn.close()


def create_niche(files_root, participant_hex, context, niche_name, *, signer):
    """Create a niche and record it in the team's shared registry. Returns its ID.

    Creates the niche git repo locally. The registry entry propagates to
    teammates on the next push_registry call.

    niche_name is canonicalized (NFC + casefold + slug) before use. Raises
    ValueError if this registry already lists a niche of that name. Teammates may
    still each have made one, because neither could see the other's.
    """
    context = _validate_context(participant_hex, context)
    _validate_signer(context, signer)
    name = registry.canonical_name(niche_name)
    _ensure_registry(files_root, participant_hex, context)
    ours = _own_registry(files_root, context)
    if any(row["name"] == name for row in registry.rows(ours)):
        raise ValueError(f"There is already a folder called '{name}' in team '{context.team_name}'.")

    niche_id = uuid7()
    git_dir = _niche_git_dir(files_root, context, niche_id.hex())
    git_dir.mkdir(parents=True)
    _init_git_dir(git_dir)

    checkout = _registry_checkout_dir(files_root, context)
    (checkout / registry.FILENAME).write_bytes(
        registry.with_niche(ours, niche_id, name, datetime.now(timezone.utc).isoformat()))
    git_prefix = ["--git-dir", str(_registry_git_dir(files_root, context)), "--work-tree", str(checkout)]
    gitCmd(git_prefix + ["add", registry.FILENAME])
    gitCmd(git_prefix + ["commit", "-m", signer.message(f"add niche {name}", REGISTRY_PURPOSE)], env=signer.env)

    return niche_id.hex()


def list_niches(files_root, participant_hex, context):
    """List all niches known to this participant for a team.

    Reads from the local registry checkout, which reflects whatever has
    been pulled from the shared registry chain.

    Each returned dict has id, name and created_at, a "label" that tells niches
    of the same name apart, and a "residency" with the string value of the
    niche's NicheResidency on this device, computed on read.
    """
    context = _validate_context(participant_hex, context)
    _ensure_registry(files_root, participant_hex, context)
    rows = registry.rows(_own_registry(files_root, context))
    names = [row["name"] for row in rows]
    return [{**row,
             "label": _label(row["name"], row["id"], names.count(row["name"]) > 1),
             "residency": niche_residency(files_root, participant_hex, context, row["id"]).value}
            for row in rows]


def niches_shared_by(files_root, participant_hex, context, teammate_ids):
    """Niches in teammates' fetched registries that have no checkout on this device.

    Returns ({niche ID: its registry entry plus "teammates", the IDs of those who
    list it}, {teammate ID: why their registry can't be used}), from local refs only.
    """
    context = _validate_context(participant_hex, context)
    shared, unusable = {}, {}
    for teammate_id in teammate_ids:
        sha = _resolve_ref(_registry_git_dir(files_root, context), _peer_ref_name(teammate_id))
        try:
            rows = niches_in_registry(files_root, context, sha) if sha else []
        except BadRegistryError as exc:
            unusable[teammate_id] = exc
            continue
        for row in rows:
            if get_checkout(files_root, participant_hex, context, row["id"]) is None:
                shared.setdefault(row["id"], {**row, "teammates": []})["teammates"].append(teammate_id)
    return dict(sorted(shared.items(), key=lambda item: (item[1]["name"], item[0]))), unusable


def add_checkout(files_root, participant_hex, context, niche, dest_path, *, share_existing=False):
    """Register a local directory as the checkout of a niche.

    Each niche may have at most one checkout on a device. Raises
    DuplicateCheckoutError if one is already registered. Remove the existing
    checkout before attaching a new location.

    If the niche already has commits, dest_path is populated immediately. Raises
    LocalFilesInTheWayError, and changes nothing, if that would replace a file
    there whose contents differ.

    Raises FolderNotEmptyError, and changes nothing, if dest_path holds
    anything that publishing would add to the niche. share_existing=True says
    that the person wants that.
    """
    context = _validate_context(participant_hex, context)
    git_dir = _niche_git_dir(files_root, context, niche)
    if not git_dir.exists():
        raise UnknownNicheError(context.team_name, niche)

    existing = get_checkout(files_root, participant_hex, context, niche)
    if existing is not None:
        raise DuplicateCheckoutError(context.team_name, niche_label(files_root, context, niche), existing)

    dest_path = pathlib.Path(dest_path).absolute()
    _require_nothing_replaced(git_dir, dest_path)
    if not share_existing and (names := _not_yet_shared(git_dir, dest_path)):
        raise FolderNotEmptyError(dest_path, names)
    _make_work_tree(git_dir, dest_path)

    conn = _connect_checkouts(files_root, participant_hex)
    conn.execute(
        "INSERT INTO checkout (id, berth_id, niche_id, checkout_path, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            uuid7(),
            context.berth_id,
            _niche_key(files_root, context, niche),
            str(pathlib.Path(dest_path)),
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    conn.commit()
    conn.close()


def remove_checkout(files_root, participant_hex, context, niche, checkout_path):
    """Unregister a checkout. Does not delete files in the directory."""
    context = _validate_context(participant_hex, context)
    conn = _connect_checkouts(files_root, participant_hex)
    conn.execute(
        "DELETE FROM checkout WHERE berth_id = ? AND niche_id = ? AND checkout_path IN (?, ?)",
        (context.berth_id, _niche_key(files_root, context, niche), str(pathlib.Path(checkout_path)), str(pathlib.Path(checkout_path).absolute())),
    )
    conn.commit()
    conn.close()


def get_checkout(files_root, participant_hex, context, niche):
    """Return the single registered checkout path for a niche, or None."""
    context = _validate_context(participant_hex, context)
    conn = _connect_checkouts(files_root, participant_hex)
    row = conn.execute(
        "SELECT checkout_path FROM checkout WHERE berth_id = ? AND niche_id = ?",
        (context.berth_id, _niche_key(files_root, context, niche)),
    ).fetchone()
    conn.close()
    return row["checkout_path"] if row else None


def list_checkouts(files_root, participant_hex, context, niche):
    """Return list of checkout paths for a niche (at most one element)."""
    checkout = get_checkout(files_root, participant_hex, context, niche)
    return [checkout] if checkout is not None else []


def niche_residency(files_root, participant_hex, context, niche):
    """Return the NicheResidency for a niche on this device.

    REMOTE_ONLY  — no local git dir exists (niche known only from registry).
    CACHED       — local git dir exists but no checkout is registered.
    CHECKED_OUT  — local git dir exists and a checkout is registered.
    """
    context = _validate_context(participant_hex, context)
    git_dir = _niche_git_dir(files_root, context, niche)
    if not git_dir.exists():
        return NicheResidency.REMOTE_ONLY
    checkout = get_checkout(files_root, participant_hex, context, niche)
    if checkout is None:
        return NicheResidency.CACHED
    return NicheResidency.CHECKED_OUT


def _paths_with_conflict_markers(git_dir, checkout):
    """The files that the present merge left in conflict and that still hold Git's markers.

    Looks only at those, so a file may otherwise contain such lines.
    """
    marked = []
    for path in _conflict_paths(git_dir, checkout):
        file = checkout / path
        if file.is_symlink() or not file.is_file():
            continue
        lines = file.read_bytes().splitlines()
        if any(line.startswith(b"<<<<<<< ") for line in lines) and any(
                line.startswith(b">>>>>>> ") for line in lines):
            marked.append(path)
    return marked


def publish(files_root, participant_hex, context, niche, checkout_path,
            files=None, message=None, *, signer, new_files=None):
    """Stage changes in a checkout and commit. Returns commit hash.

    Raises UnresolvedConflictError if a file still has the markers of a conflict.
    """
    context = _validate_context(participant_hex, context)
    _validate_signer(context, signer)
    git_dir = _niche_git_dir(files_root, context, niche)
    checkout = pathlib.Path(checkout_path).resolve()
    marked = _paths_with_conflict_markers(git_dir, checkout)
    if marked:
        raise UnresolvedConflictError(marked)
    git_prefix = [*personal_ignores(), "--git-dir", str(git_dir), "--work-tree", str(checkout)]

    if new_files is not None:
        # Watch saves tracked changes and only the new files it saw settle.
        gitCmd(git_prefix + ["add", "--update"])
        if new_files:
            gitCmd(git_prefix + ["--literal-pathspecs", "add", "--", *new_files])
    elif files:
        for f in files:
            gitCmd(git_prefix + ["add", f])
    else:
        gitCmd(git_prefix + ["add", "--all"])

    purpose = MERGE_PURPOSE if _resolve_ref(git_dir, "MERGE_HEAD") else CONTENT_PURPOSE
    gitCmd(git_prefix + ["commit", "-m", signer.message(
        message or "Published changes", purpose)], env=signer.env)

    result = gitCmd(git_prefix + ["rev-parse", "HEAD"])
    return result.stdout.strip()


def status(files_root, participant_hex, context, niche, checkout_path, *, all_untracked=False):
    """Get git status for a checkout. Returns list of {status, path} dicts.

    A renamed file is listed under its new name only.
    """
    context = _validate_context(participant_hex, context)
    git_dir = _niche_git_dir(files_root, context, niche)
    checkout = pathlib.Path(checkout_path)
    result = gitCmdBinary(
        [*personal_ignores(), "--git-dir", str(git_dir), "--work-tree", str(checkout),
         "status", "--porcelain", "-z", *(["--untracked-files=all"] if all_untracked else [])],
        raise_on_error=all_untracked,
    )
    entries = []
    fields = iter(_nul_fields(result))
    for field in fields:
        code = field[:2].strip()
        entries.append({"status": code, "path": field[3:]})
        if "R" in code or "C" in code:
            next(fields)  # the name it had before
    return entries


def log(files_root, participant_hex, context, niche, limit=20):
    """Get commit log for a niche. Returns list of {hash, message} dicts."""
    context = _validate_context(participant_hex, context)
    git_dir = _niche_git_dir(files_root, context, niche)
    result = gitCmd(
        ["--git-dir", str(git_dir), "log", "--oneline", "-n", str(limit)],
        raise_on_error=False,
    )
    entries = []
    for line in result.stdout.strip().splitlines():
        if line:
            parts = line.split(" ", 1)
            entries.append({"hash": parts[0], "message": parts[1] if len(parts) > 1 else ""})
    return entries


async def push_registry(files_root, participant_hex, context, remote, *, signer):
    """Push the niche registry to cloud storage via Cod Sync."""
    context = _validate_context(participant_hex, context)
    _validate_signer(context, signer)
    _ensure_registry(files_root, participant_hex, context)
    git_dir = _registry_git_dir(files_root, context)
    return await _cod_push(git_dir, remote, signer)


async def pull_registry(files_root, participant_hex, context, remote, *, signer):
    """Pull the niche registry from cloud storage and merge."""
    context = _validate_context(participant_hex, context)
    _validate_signer(context, signer)
    _ensure_registry(files_root, participant_hex, context)
    git_dir = _registry_git_dir(files_root, context)
    checkout = _registry_checkout_dir(files_root, context)
    await _cod_pull(git_dir, checkout, remote, signer, scope="registry")


async def fetch_registry(files_root, participant_hex, context, teammate_id, remote, *, signer):
    """Fetch the registry from a peer and pin it to a durable local ref."""
    context = _validate_context(participant_hex, context)
    _validate_signer(context, signer)
    _ensure_registry(files_root, participant_hex, context)
    git_dir = _registry_git_dir(files_root, context)
    ref_name = _peer_ref_name(teammate_id)
    fetched = await _cod_fetch(git_dir, remote, ref_name, signer)
    _record_peer_fetch(
        files_root, participant_hex, context, "registry", None, teammate_id, fetched.sha
    )
    return fetched


async def fetch_self_registry(files_root, participant_hex, context, remote, *, signer):
    """Fetch the participant's own registry chain and park its head for merge_self."""
    context = _validate_context(participant_hex, context)
    _validate_signer(context, signer)
    _ensure_registry(files_root, participant_hex, context)
    return await _cod_fetch_self(_registry_git_dir(files_root, context), remote, signer)


async def merge_registry(files_root, participant_hex, context, teammate_id, *, signer):
    """Merge a previously parked registry ref from a peer.

    Two people may each list a folder of the same name; both stay. Raises
    MergeWouldConflictError and changes nothing if the registries give different
    details for one folder ID. The registry's checkout is hidden, so nobody
    could finish a merge left open there.
    """
    context = _validate_context(participant_hex, context)
    _validate_signer(context, signer)
    _ensure_registry(files_root, participant_hex, context)
    git_dir = _registry_git_dir(files_root, context)
    checkout = _registry_checkout_dir(files_root, context)
    ref_name = _peer_ref_name(teammate_id)
    parked_sha = _resolve_ref(git_dir, ref_name)
    if parked_sha is None:
        return None
    if _has_commits(git_dir) and _is_ancestor(git_dir, parked_sha, "HEAD"):
        _record_peer_merge(
            files_root, participant_hex, context, "registry", None, teammate_id, parked_sha
        )
        return parked_sha
    await _cod_merge_ref(git_dir, checkout, ref_name, signer, scope="registry", refuse_conflicts=True)
    _record_peer_merge(
        files_root, participant_hex, context, "registry", None, teammate_id, parked_sha
    )
    return parked_sha


async def merge_self_registry(files_root, participant_hex, context, *, signer, refuse_conflicts=False):
    """Integrate parked self-store registry heads into the registry checkout.

    A parked head came from this participant's own registry chain, written by
    another of their devices. Returns the SHAs merged; an empty list means
    nothing was outstanding.
    """
    context = _validate_context(participant_hex, context)
    _validate_signer(context, signer)
    _ensure_registry(files_root, participant_hex, context)
    git_dir = _registry_git_dir(files_root, context)
    checkout = _registry_checkout_dir(files_root, context)
    return await _merge_parked_self_refs(
        git_dir, checkout, signer, "registry", refuse_conflicts=refuse_conflicts)


async def push_niche(files_root, participant_hex, context, niche, remote, *, signer):
    """Push a niche to cloud storage via Cod Sync."""
    context = _validate_context(participant_hex, context)
    _validate_signer(context, signer)
    git_dir = _niche_git_dir(files_root, context, niche)
    return await _cod_push(git_dir, remote, signer)


def _require_clean_checkout(files_root, participant_hex, context, niche):
    """Verify a checkout is attached, exists on disk, and is clean.

    Returns the checkout path. Raises NoCheckoutError, StaleCheckoutError, or
    DirtyCheckoutError as appropriate. Called before any merge step that
    writes into the user checkout.
    """
    context = _validate_context(participant_hex, context)
    git_dir = _niche_git_dir(files_root, context, niche)
    checkout = get_checkout(files_root, participant_hex, context, niche)
    if checkout is None:
        residency = niche_residency(files_root, participant_hex, context, niche)
        raise NoCheckoutError(context.team_name, niche_label(files_root, context, niche), residency)
    if not pathlib.Path(checkout).exists():
        raise StaleCheckoutError(context.team_name, niche_label(files_root, context, niche), checkout)
    if not _is_checkout_clean(checkout, git_dir):
        dirty = [e["path"] for e in status(files_root, participant_hex, context, niche, checkout)]
        raise DirtyCheckoutError(dirty)
    return checkout


def _rechecker(files_root, participant_hex, context, niche):
    """Recheck the niche's registered checkout just before a merge writes to it."""
    return lambda: _require_clean_checkout(files_root, participant_hex, context, niche)


async def pull_niche(files_root, participant_hex, context, niche, remote, *, signer):
    """Pull a niche from cloud storage and merge into the user checkout.

    Requires a checkout to be attached and clean. This keeps pull semantics
    consistent with merge: visible files are only updated through an explicit
    action, never automatically on a subsequent add_checkout call.

    For the initial join flow (no checkout yet), use fetch_niche to park the
    remote content, then add_checkout, then merge_niche.
    """
    context = _validate_context(participant_hex, context)
    _validate_signer(context, signer)
    git_dir = _niche_git_dir(files_root, context, niche)
    if not git_dir.exists():
        git_dir.mkdir(parents=True)
        _init_git_dir(git_dir)

    checkout = _require_clean_checkout(files_root, participant_hex, context, niche)

    await _cod_pull(
        git_dir, checkout, remote, signer,
        _rechecker(files_root, participant_hex, context, niche),
    )


async def fetch_niche(files_root, participant_hex, context, niche, teammate_id, remote, *, signer):
    """Fetch a niche from a peer and pin it to a durable local ref.

    Fetch does not modify the user's checkout, so no clean-checkout guard
    is needed here. The guard fires at merge time.  Works from CACHED state
    (no checkout registered).
    """
    context = _validate_context(participant_hex, context)
    _validate_signer(context, signer)
    git_dir = _niche_git_dir(files_root, context, niche)
    if not git_dir.exists():
        git_dir.mkdir(parents=True)
        _init_git_dir(git_dir)

    ref_name = _peer_ref_name(teammate_id)
    fetched = await _cod_fetch(git_dir, remote, ref_name, signer)
    _record_peer_fetch(
        files_root, participant_hex, context, "niche", niche, teammate_id, fetched.sha
    )
    return fetched


async def fetch_self_niche(files_root, participant_hex, context, niche, remote, *, signer):
    """Fetch the participant's own niche chain and park its head for merge_self.

    Like fetch_niche, this leaves the checkout alone and works without one.
    """
    context = _validate_context(participant_hex, context)
    _validate_signer(context, signer)
    git_dir = _niche_git_dir(files_root, context, niche)
    if not git_dir.exists():
        git_dir.mkdir(parents=True)
        _init_git_dir(git_dir)
    return await _cod_fetch_self(git_dir, remote, signer)


def require_as_shown(files_root, context, niche, teammate_id, shown):
    """Raise PreviewOutdatedError unless shown still names both versions of the niche."""
    if shown is None:
        return
    git_dir = _niche_git_dir(files_root, context, niche)
    theirs = _resolve_ref(git_dir, _peer_ref_name(teammate_id))
    if shown != f"{_resolve_ref(git_dir, 'HEAD') or ''}:{theirs}":
        raise PreviewOutdatedError()


async def merge_niche(files_root, participant_hex, context, niche, teammate_id, *, signer, shown=None):
    """Merge a previously parked niche ref from a peer.

    Requires a checkout to be attached (raises NoCheckoutError if none).
    Requires the checkout to be clean (raises DirtyCheckoutError if not).
    The clean-checkout guard fires before any merge step that writes into
    the user checkout.

    shown is MergePreview.shown, if the person saw a preview. If either version
    has changed since, raises PreviewOutdatedError.
    """
    context = _validate_context(participant_hex, context)
    _validate_signer(context, signer)
    git_dir = _niche_git_dir(files_root, context, niche)
    checkout = _require_clean_checkout(files_root, participant_hex, context, niche)

    ref_name = _peer_ref_name(teammate_id)
    parked_sha = _resolve_ref(git_dir, ref_name)
    if parked_sha is None:
        return None
    require_as_shown(files_root, context, niche, teammate_id, shown)
    if _has_commits(git_dir) and _is_ancestor(git_dir, parked_sha, "HEAD"):
        _record_peer_merge(
            files_root, participant_hex, context, "niche", niche, teammate_id, parked_sha
        )
        return parked_sha
    def recheck():
        require_as_shown(files_root, context, niche, teammate_id, shown)
        return _require_clean_checkout(files_root, participant_hex, context, niche)

    # By ID, because a fetch may move the ref while the Hub checks the history.
    await _cod_merge_ref(git_dir, checkout, parked_sha, signer, recheck)
    _record_peer_merge(
        files_root, participant_hex, context, "niche", niche, teammate_id, parked_sha
    )
    return parked_sha


def self_conflict_status(files_root, participant_hex, context, niche):
    """Return the outstanding parked self-store heads for one niche and its registry.

    Reads exactly what merge_self_* would integrate, so a surface can offer the
    integration only when there is something to integrate. Parked refs are
    durable, so this survives the process that published.
    """
    context = _validate_context(participant_hex, context)
    _ensure_registry(files_root, participant_hex, context)
    registry_git_dir = _registry_git_dir(files_root, context)
    registry_shas = [
        sha for _ref, sha in CS.outstanding_parked_heads(Repo(registry_git_dir))
    ]
    niche_git_dir = _niche_git_dir(files_root, context, niche)
    niche_shas = (
        [sha for _ref, sha in CS.outstanding_parked_heads(Repo(niche_git_dir))]
        if niche_git_dir.exists()
        else []
    )
    return {"registry_shas": registry_shas, "niche_shas": niche_shas}


async def merge_self_niche(files_root, participant_hex, context, niche, *, signer, refuse_conflicts=False, recheck=None):
    """Integrate parked self-store niche heads into the user checkout.

    Same checkout contract as merge_niche: a CACHED niche with no checkout, a
    checkout whose directory is gone, and a dirty checkout each raise before
    any merge writes into the user's files.
    """
    context = _validate_context(participant_hex, context)
    _validate_signer(context, signer)
    git_dir = _niche_git_dir(files_root, context, niche)
    recheck = recheck or _rechecker(files_root, participant_hex, context, niche)
    return await _merge_parked_self_refs(
        git_dir, recheck(), signer, "niche", recheck,
        refuse_conflicts,
    )


def require_self_merge_without_conflicts(files_root, participant_hex, context, niche, checkout):
    """Raise MergeWouldConflictError if merging parked self-store heads might conflict.

    Checks the registry and the niche against local history as it stands now,
    so a caller can refuse both before merging either.
    """
    context = _validate_context(participant_hex, context)
    _ensure_registry(files_root, participant_hex, context)
    for scope, git_dir, work_tree in (
        ("registry", _registry_git_dir(files_root, context), _registry_checkout_dir(files_root, context)),
        ("niche", _niche_git_dir(files_root, context, niche), checkout),
    ):
        heads = CS.outstanding_parked_heads(Repo(git_dir))
        _require_at_most_one_head(heads, scope)
        if _has_commits(git_dir):
            for _ref, sha in heads:
                _require_no_merge_conflict(git_dir, work_tree, sha, scope)


def registry_conflict_paths(files_root, participant_hex, context):
    """Return unresolved conflict paths for the team's registry repo."""
    context = _validate_context(participant_hex, context)
    git_dir = _registry_git_dir(files_root, context)
    checkout = _registry_checkout_dir(files_root, context)
    return _conflict_paths(git_dir, checkout)


def niche_conflict_paths(files_root, participant_hex, context, niche):
    """Return unresolved conflict paths for a niche's user checkout.

    Decision tree:
    1. No git dir (REMOTE_ONLY) → return []
    2. Usable checkout (registered and directory exists) → return conflict paths
    3. No usable checkout (CACHED, or checkout registered-but-deleted):
       - MERGE_HEAD present → raise StaleCheckoutError (stale registration) or
         NoCheckoutError (no registration); user must re-register before resolving
       - No MERGE_HEAD → return []

    Intentional API change: this function can now raise NoCheckoutError or
    StaleCheckoutError when MERGE_HEAD is present but no checkout is available.
    Audit every caller to confirm they handle or never reach these states.
    """
    context = _validate_context(participant_hex, context)
    git_dir = _niche_git_dir(files_root, context, niche)
    if not git_dir.exists():
        return []

    checkout = get_checkout(files_root, participant_hex, context, niche)
    if checkout is not None and pathlib.Path(checkout).exists():
        return _conflict_paths(git_dir, checkout)

    # No usable checkout — check for orphaned merge state in the git dir.
    if _resolve_ref(git_dir, "MERGE_HEAD") is not None:
        if checkout is not None:
            raise StaleCheckoutError(context.team_name, niche_label(files_root, context, niche), checkout)
        raise NoCheckoutError(context.team_name, niche_label(files_root, context, niche), NicheResidency.CACHED)
    return []


def peer_update_status(
    files_root, participant_hex, context, repo_kind, niche, teammate_id
):
    """Return parked-ref status for one peer/repo pair."""
    context = _validate_context(participant_hex, context)
    if repo_kind == "registry":
        _ensure_registry(files_root, participant_hex, context)
        git_dir = _registry_git_dir(files_root, context)
        work_tree = _registry_checkout_dir(files_root, context)
    else:
        git_dir = _niche_git_dir(files_root, context, niche)
        if not git_dir.exists():
            row = _peer_sync_row(
                files_root, participant_hex, context, repo_kind, niche, teammate_id
            )
            return {
                "teammate_id": teammate_id,
                "repo_kind": repo_kind,
                "parked_ref": _peer_ref_name(teammate_id),
                "parked_sha": None,
                "ready_to_merge": False,
                "already_merged": False,
                "last_fetched_sha": row["last_fetched_sha"] if row else None,
                "last_merged_sha": row["last_merged_sha"] if row else None,
            }

    ref_name = _peer_ref_name(teammate_id)
    parked_sha = _resolve_ref(git_dir, ref_name)
    row = _peer_sync_row(files_root, participant_hex, context, repo_kind, niche, teammate_id)
    if parked_sha is None:
        return {
            "teammate_id": teammate_id,
            "repo_kind": repo_kind,
            "parked_ref": ref_name,
            "parked_sha": None,
            "ready_to_merge": False,
            "already_merged": False,
            "last_fetched_sha": row["last_fetched_sha"] if row else None,
            "last_merged_sha": row["last_merged_sha"] if row else None,
        }

    already_merged = _has_commits(git_dir) and _is_ancestor(git_dir, parked_sha, "HEAD")
    return {
        "teammate_id": teammate_id,
        "repo_kind": repo_kind,
        "parked_ref": ref_name,
        "parked_sha": parked_sha,
        "ready_to_merge": not already_merged,
        "already_merged": already_merged,
        "last_fetched_sha": row["last_fetched_sha"] if row else None,
        "last_merged_sha": row["last_merged_sha"] if row else None,
    }
