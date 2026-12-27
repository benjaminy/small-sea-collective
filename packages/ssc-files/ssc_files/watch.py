"""Automatic sync of one folder on one device, for `ssc-files watch`."""

import contextlib
import fnmatch
import math
import os
import pathlib
import shlex
import time

import anyio
import httpx
from cod_sync.git import GitCmdFailed, gitCmd, gitCmdBinary
from cod_sync.protocol import PARKED_REF_PREFIX, CodSyncError
from cod_sync.repo import Repo
from cod_sync.store import StoreError
from small_sea_client.client import SmallSeaError, SmallSeaHubUnavailable, SmallSeaSession

from ssc_files import files, sync

# Files an editor or file manager leaves beside the real one while it is open.
# Without this, an open editor would send its scratch files to the other
# computer, and would make this checkout look dirty and block updates.
EDITOR_SCRATCH = ["*.swp", "*.swo", "*.swx", "*~", ".#*", "#*#", "~$*", ".~lock.*#", ".DS_Store"]

# How often to look for local edits. This never looks in the store; the Hub
# says when there is something new there.
LOCAL_INTERVAL = 1.0

# How long the Hub may hold one request while there is no news.
HUB_WAIT = 60


class WatchStopped(Exception):
    """The folder is no longer the one the user asked to watch."""


def display_path(path):
    """Keep ordinary names readable and terminal control characters visible."""
    return path if path.isprintable() else repr(path)


def _names(paths, limit=8):
    shown = ", ".join(display_path(path) for path in paths[:limit])
    return shown if len(paths) <= limit else f"{shown} and {len(paths) - limit} more"


class FolderWatch:
    """Keep one checkout in step with the participant's other devices.

    Each poll works out what to do from the checkout, the local history and the
    store, so nothing has to be remembered across a restart.
    """

    # Failures after which trying again later is reasonable.
    RETRY_LATER = (sync.FilesSyncError, files.UnauthorizedHistoryError, StoreError, CodSyncError,
                   SmallSeaError, SmallSeaHubUnavailable, httpx.HTTPError)

    def __init__(self, files_root, participant_hex, team, niche, *, hub_port, say, settle=1.0, http_client=None):
        self.files_root = files_root
        self.participant_hex = participant_hex
        self.team = team
        self.niche = niche
        self.hub = {"hub_port": hub_port, "_http_client": http_client}
        self.say = say
        self.settle = settle
        self.context = sync.resolve_team_context(files_root, participant_hex, team)
        checkout = files.get_checkout(files_root, participant_hex, self.context, niche)
        if checkout is None:
            raise WatchStopped(f"'{niche}' has no folder on this computer. Attach one with `ssc-files checkout` first.")
        self.checkout = pathlib.Path(checkout)
        if not self.checkout.is_absolute():
            raise WatchStopped(f"'{niche}' has a relative checkout path. Reattach it using an absolute path before watching.")
        self.location = self.checkout.resolve()
        if not self.checkout.is_dir():
            raise WatchStopped(f"Stopped: {self.checkout} is missing.")
        self.directory = self.checkout.stat()
        self.niche_repo = Repo(files._niche_git_dir(files_root, self.context, niche))
        files._ensure_registry(files_root, participant_hex, self.context)
        self.registry_repo = Repo(files._registry_git_dir(files_root, self.context))
        self.unsettled = None  # (fingerprint, when first seen)
        self.last_state = None
        self.refreshed_for = None  # the readers marker we last uploaded everything again for
        self.news = True  # whether the store may hold something this watcher hasn't dealt with
        self.keep_open = []  # what the Hub says our other computers still need from this one
        self.warning = None  # the advice the user was last given about that
        self.failed = False  # whether the last exchange failed in a way that only time may fix

    def say_once(self, state, text):
        """Report a lasting condition when it starts, not on every poll."""
        if state != self.last_state:
            self.say(text)
        self.last_state = state

    def record(self, kind, commit, when=None):
        """Called with each save, upload and update, so a harness can measure them."""

    # -- starting -----------------------------------------------------------

    async def start(self):
        """Check that the Hub session is the right one, then say what will happen."""
        async with sync.hub_http(**self.hub) as http:
            info = await SmallSeaSession(http, sync.cached_session_token(self.team)).session_info()
        if files.materialization_context_from_session_info(info) != self.context:
            raise WatchStopped(f"The Files login for {self.team!r} belongs to a different team or participant. "
                               f"Run `ssc-files login {shlex.quote(self.team)}`.")
        self.require_checkout()

        self.say(f"Watching '{self.niche}' in team '{self.team}': {self.checkout}")
        self.say("Until you press Ctrl-C, Files saves every change, new file and deletion in this folder "
                 "and sends it to your other computers. Their changes, including deletions, are applied here.")
        self.say("Uploads go to your team storage, where teammates may read them, along with the list of folder names. "
                 "Your other folders are not sent. Teammates' changes are not fetched.")
        self.say(f"Untracked editor scratch files are left out: {' '.join(EDITOR_SCRATCH)}")
        waiting = self.status()
        for label, wanted in (("New", lambda s: s == "??"), ("Deleted", lambda s: "D" in s),
                              ("Changed", lambda s: s != "??" and "D" not in s)):
            paths = [entry["path"] for entry in waiting if wanted(entry["status"])]
            if paths:
                self.say(f"{label} here, not yet saved: {_names(paths)}")
        unsent = self.unsent_commits()
        if unsent:
            self.say(f"Saved here earlier, perhaps not uploaded: {unsent} commit(s)")

    def unsent_commits(self):
        """Count local commits that this device has no record of uploading or fetching."""
        if not self.niche_repo.head():
            return 0
        known = list(self.niche_repo.list_refs(f"{PARKED_REF_PREFIX}/").values())
        last = files.last_upload(self.files_root, self.participant_hex, self.context, self.niche)
        if last:
            known.append(last["head"])
        return int(gitCmd(["--git-dir", str(self.niche_repo.git_dir),
                           "rev-list", "--count", "HEAD", "--not", *known]).stdout)

    # -- polling ------------------------------------------------------------

    async def run(self, retry):
        """Watch until cancelled, waiting retry seconds before repeating something that failed."""
        await self.start()
        stopped = None
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(self.listen, retry)
            try:
                await self.keep_in_step(retry)
            except Exception as exc:
                stopped = exc  # raised below, because the task group would wrap it
            tasks.cancel_scope.cancel()
        raise stopped

    async def listen(self, retry):
        """Set self.news whenever the Hub reports a push or a change in the team."""
        marker = None
        while True:
            try:
                async with sync.hub_http(**self.hub) as http:
                    while True:
                        session = SmallSeaSession(http, sync.cached_session_token(self.team))
                        reply = await session.watch_notifications(marker, timeout=HUB_WAIT)
                        latest, self.keep_open = reply["marker"], reply["keep_open"]
                        self.news = self.news or latest != marker
                        marker = latest
            except self.RETRY_LATER:
                # Trying an exchange tells the user what is wrong.
                self.news, marker = True, None
                await anyio.sleep(retry)

    async def keep_in_step(self, retry):
        settled, retry_at = None, math.inf
        while True:
            heads = self.niche_repo.head(), self.registry_repo.head()
            # A commit that isn't ours, such as a `publish` by hand, also needs sending.
            look = self.news or heads != settled or time.monotonic() >= retry_at
            self.news = False
            if await self.poll(look):
                # If the exchange moved a head, look once more, in case a
                # person's commit slipped in too.
                settled = heads
                retry_at = time.monotonic() + retry if self.failed else math.inf
            else:
                self.news = self.news or look
            self.report_keep_open()
            await anyio.sleep(LOCAL_INTERVAL)

    async def poll(self, look=True):
        """Save a settled edit. Then, if something was saved or look is set, exchange with the store.

        Return False if the caller should look in the store again soon.
        """
        self.require_checkout()
        try:
            if self.merge_in_progress():
                self.explain_open_merge()
                self.news = True  # undoing the merge moves no head, but Files should try again
                return False
            saved = await self.save_local()
            if saved is None or not (saved or look):
                return False
            return await self.exchange()
        except GitCmdFailed as exc:
            self.say_once(("git", str(exc)), f"Git refused, so nothing moved; will try again: {exc}")
            return False

    def require_checkout(self):
        registered = files.get_checkout(self.files_root, self.participant_hex, self.context, self.niche)
        if registered != str(self.checkout):
            raise WatchStopped(f"Stopped: '{self.niche}' no longer uses {self.checkout}. Nothing more is saved or sent.")
        if not self.checkout.is_dir():
            raise WatchStopped(f"Stopped: {self.checkout} is missing. Its files were not deleted anywhere else.")
        if self.checkout.resolve() != self.location or not os.path.samestat(self.directory, self.checkout.stat()):
            raise WatchStopped(f"Stopped: {self.checkout} now points somewhere else. Nothing more is saved or sent.")

    def merge_in_progress(self):
        return any(repo.resolve_ref("MERGE_HEAD") for repo in (self.niche_repo, self.registry_repo))

    # -- outgoing -----------------------------------------------------------

    def status(self):
        changes = files.status(self.files_root, self.participant_hex, self.context, self.niche,
                               self.checkout, all_untracked=True)
        return [change for change in changes if change["status"] != "??" or not any(
            fnmatch.fnmatchcase(pathlib.Path(change["path"]).name, pattern) for pattern in EDITOR_SCRATCH
        )]

    def clean_checkout(self):
        """Recheck the original directory after the Hub authorizes the incoming commit."""
        self.require_checkout()
        changes = self.status()
        if changes:
            raise files.DirtyCheckoutError([change["path"] for change in changes])
        return self.checkout

    def fingerprint(self):
        """Name, time and size of everything in the checkout, to see when saving has stopped."""
        entries = []
        for path in sorted([self.checkout, *self.checkout.rglob("*")]):
            with contextlib.suppress(FileNotFoundError):
                stat = path.lstat()
                entries.append((str(path), stat.st_mtime_ns, stat.st_size))
        return entries

    def emptied(self, changes):
        """Whether every saved file is gone and nothing has taken their place.

        An unmounted drive can leave an empty directory behind, which looks the
        same as someone deleting everything.
        """
        if not changes or any("D" not in entry["status"] for entry in changes):
            return False
        saved = gitCmdBinary(["--git-dir", str(self.niche_repo.git_dir), "ls-tree", "-r", "-z", "--name-only", "HEAD"])
        return len(changes) == saved.stdout.count(b"\0")

    async def save_local(self):
        """Commit a settled local edit.

        Return True if it committed, False if there was nothing to commit, and
        None if the folder isn't ready to exchange.
        """
        changes = self.status()
        if not changes:
            self.unsettled = None
            return False
        if self.emptied(changes):
            self.unsettled = None
            self.say_once("emptied", (
                "Paused: every file in this folder is gone. Is a drive disconnected?\n"
                "Nothing was deleted on your other computers. Put the files back to resume.\n"
                f"If you meant to delete them all, run: {self.publish_command()}"))
            return None
        seen = self.fingerprint()
        if self.unsettled is None or self.unsettled[0] != seen:
            self.unsettled = (seen, time.monotonic())
        if time.monotonic() - self.unsettled[1] < self.settle:
            return None
        try:
            signer = await sync.commit_signer(self.team, **self.hub)
        except self.RETRY_LATER as exc:
            self.say_once(("unsaved", type(exc)), "Your changes are in the folder, but Files hasn't saved a version of them: "
                                                  f"{self.reason(exc)} Will keep trying.")
            return None
        # The folder may have changed while the Hub answered.
        self.require_checkout()
        if self.merge_in_progress() or self.fingerprint() != seen:
            return None
        self.require_checkout()
        commit = files.publish(self.files_root, self.participant_hex, self.context, self.niche,
                               str(self.checkout), message="Automatic save", signer=signer,
                               new_files=[entry["path"] for entry in changes if entry["status"] == "??"])
        self.unsettled = None
        self.say(f"Saved here. ({commit[:12]})")
        self.record("saved", commit, max(mtime for _path, mtime, _size in seen) / 1e9)
        return True

    # -- exchange -----------------------------------------------------------

    async def exchange(self):
        """Fetch, then apply, combine or send, stopping only where changes overlap.

        Return False if something changed meanwhile, here or in the store, so
        that looking again at once is worthwhile.
        """
        self.failed = False
        try:
            fetched = await self.call(sync.fetch_self_via_hub)
        except sync.SelfFetchNoHeadError:
            fetched = sync.SelfFetchResult(None, None)
        except self.RETRY_LATER as exc:
            self.report_failure("check for changes", exc)
            return True

        self.require_checkout()
        if self.merge_in_progress():
            return False
        outstanding = sync.self_conflict_status(
            self.files_root, self.participant_hex, self.context, self.niche)
        registry = self.compare(self.registry_repo, fetched.registry_sha, outstanding.registry_shas)
        niche = self.compare(self.niche_repo, fetched.niche_sha, outstanding.niche_shas)

        relations = {registry, niche}
        try:
            if relations & {"behind", "split"} and not await self.apply(fetched, niche):
                return True
            if relations & {"ahead", "split"}:
                if not await self.send():
                    return True
            elif not await self.refresh():
                return True
        except sync.DirtyCheckoutError:
            self.say("An update arrived while this folder was being edited. "
                     "Saving the edit first; the update waits.")
            return False
        except sync.PushConflictError:
            self.say("Another of your computers uploaded first. Looking at its changes.")
            return False
        if self.warning and not self.keep_open:
            # Another edit may have landed while we waited for storage.
            self.require_checkout()
            if self.merge_in_progress() or self.status() or self.unsent_commits():
                return False
            self.warning = None
            self.last_state = "in step"
            self.say("Your other computers can now use this computer's uploads without it.")
        elif not self.keep_open:
            self.say_once("in step", "Up to date with your storage.")
        return True

    def compare(self, repo, stored, outstanding):
        """How local history relates to the stored head: same, ahead, behind or split."""
        head = repo.head()
        if outstanding:
            only_new_work = outstanding == [stored] and (head is None or repo.is_ancestor(head, stored))
            return "behind" if only_new_work else "split"
        return "same" if head == stored else "ahead"

    async def apply(self, fetched, niche):
        """Merge what was fetched. Return False if it has to wait; the user has been told why."""
        try:
            await self.call(sync.merge_self, refuse_conflicts=True, recheck=self.clean_checkout)
        except sync.WouldConflictError as exc:
            self.pause_for_person(exc.scope, fetched, exc.paths)
            return False
        except sync.DirtyCheckoutError:
            raise
        except self.RETRY_LATER as exc:
            self.report_failure("apply the update", exc)
            return False
        if niche == "behind":
            self.say(f"Updated from another of your computers. ({fetched.niche_sha[:12]})")
            self.record("applied", fetched.niche_sha)
        elif niche == "split":
            combined = self.niche_repo.head()
            self.say(f"Combined changes made here and on another computer. ({combined[:12]})")
            self.record("combined", combined)
            self.record("applied", fetched.niche_sha)
        return True

    async def send(self):
        """Upload local commits. Return False if that failed; the user has been told why."""
        commit = self.niche_repo.head()
        try:
            await self.call(sync.push_via_hub, only_this_niche=True)
        except sync.NothingToPushError:
            return True
        except sync.PushConflictError:
            raise
        except self.RETRY_LATER as exc:
            self.report_failure("upload", exc)
            return False
        self.say_uploaded(f"Uploaded. ({commit[:12]})")
        self.record("uploaded", commit)
        return True

    async def refresh(self):
        """Upload unchanged work again if someone may be unable to open it. Return False if that failed.

        Tries once for each change of readers: if another device's upload is
        the stored one, it is not ours to replace.
        """
        try:
            marker = await self.call(sync.unreadable_marker)
            if marker is None or marker == self.refreshed_for:
                return True
            await self.call(sync.push_via_hub, only_this_niche=True)
            self.say_uploaded("Uploaded everything again, because who can read this team's files has changed.")
        except sync.NothingToPushError:
            pass
        except sync.PushConflictError:
            raise
        except self.RETRY_LATER as exc:
            self.report_failure("upload", exc)
            return False
        self.refreshed_for = marker
        return True

    def say_uploaded(self, message):
        if self.keep_open and self.warning == sync.keep_open_advice(self.keep_open, self.team):
            message += " Keep this computer on. Your other computers still need it."
        self.say(message)

    def report_keep_open(self):
        """Give full instructions once, and again if the action changes."""
        if not self.keep_open:
            return
        advice = sync.keep_open_advice(self.keep_open, self.team)
        if advice == self.warning or not files.last_upload(
            self.files_root, self.participant_hex, self.context, self.niche
        ):
            return
        self.warning = advice
        self.say(advice)

    async def call(self, operation, **options):
        return await operation(self.files_root, self.participant_hex, self.team, self.niche, **self.hub, **options)

    # -- telling the user ---------------------------------------------------

    def reason(self, exc):
        """One sentence for the user, with the error itself in brackets."""
        if isinstance(exc, sync.LoginRequiredError):
            return str(exc)
        if isinstance(exc, (SmallSeaHubUnavailable, httpx.ConnectError)):
            return "The Small Sea Hub on this computer isn't answering."
        return f"({type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else 'no details'})"

    def report_failure(self, action, exc):
        cause = exc.niche_error if isinstance(exc, sync.SelfFetchPartialError) else exc
        if isinstance(cause, (files.UnauthorizedHistoryError, sync.UnauthorizedHistoryError)):
            reasons = ", ".join(sorted({row["result"] for row in cause.refusals}))
            advice = sync.advice_for_own_update(cause, self.team, "Files will keep checking.")
            if advice:
                self.say_once(("refused", reasons),
                              f"An update from another of your computers is waiting. It was not applied.\n{advice}")
                return
            self.say_once(("refused", reasons),
                          f"An update is waiting that this computer can't verify ({reasons}). "
                          "It was not applied. Will keep checking.")
        else:
            self.failed = True
            self.say_once(("waiting", action, type(cause)),
                          f"Couldn't {action}. Your saved work is here. {self.reason(cause)} Will keep trying.")

    def publish_command(self):
        return shlex.join(["ssc-files", "publish", str(self.files_root), self.participant_hex,
                           self.team, self.niche, str(self.checkout)])

    def explain_open_merge(self):
        if self.niche_repo.resolve_ref("MERGE_HEAD"):
            what, repo, folder = "this folder", self.niche_repo, self.checkout
            finish = ("To keep the result, fix any places marked <<<<<<< and run: " + self.publish_command() + "\n")
        else:
            what, repo = "the list of folders", self.registry_repo
            folder = files._registry_checkout_dir(self.files_root, self.context)
            finish = ""
        git = shlex.join(["git", "--git-dir", str(repo.git_dir), "--work-tree", str(folder)])
        self.say_once(("merging", what), (
            f"Paused: a merge is in progress in {what}. Files won't save or send anything until it is finished or undone.\n"
            f"See what it changes here: {git} status -vv\n"
            f"{finish}"
            f"To undo it, so that Files tries again, run: {git} merge --abort\n"
            "Undoing it also discards any marked places you have already fixed.\n"
            # Git compares file times here, and only `status` brings its record of them up to date.
            "If Git says a file is 'not uptodate', run the first command and undo again. "
            "If it still says so, you have edited that file since the merge began."))

    def pause_for_person(self, scope, fetched, paths):
        if scope == "registry":
            self.say_once(("split", "registry"), "Paused: two of your computers changed the list of folders separately.")
            return
        if not paths:
            self.say_once(("split", "several"), "Paused: several unrelated versions of this folder are waiting.")
            return
        mine = self.niche_repo.head()
        merge = shlex.join(["ssc-files", "merge", "--from-self", self.team, self.niche])
        git = shlex.join(["git", "--git-dir", str(self.niche_repo.git_dir)])
        self.say_once(("split", fetched.niche_sha), (
            f"Paused: two of your computers edited {_names(paths)}. Both versions are here.\n"
            f"This computer's version: {mine[:12]} (what you see in the folder)\n"
            f"The other version:       {fetched.niche_sha[:12]} (kept, not applied)\n"
            f"See the differences:     {git} diff {mine[:12]} {fetched.niche_sha[:12]}\n"
            f"To combine them, run:    {merge}\n"
            f"then edit the marked places and run: {self.publish_command()}\n"
            "Until then, new edits are saved here but not sent."))
