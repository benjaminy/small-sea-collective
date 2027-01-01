"""Click CLI for Small Sea Files."""

import datetime
import functools
import pathlib
import shlex

import anyio
import click

from ssc_files import files as files_core
from ssc_files import sync
from ssc_files.watch import FolderWatch, WatchStopped, display_path


def _run(async_fn, *args, **kwargs):
    """Run one async Files operation to completion from a command."""
    return anyio.run(functools.partial(async_fn, *args, **kwargs))


def _config() -> dict:
    return sync.load_config()


def _resolve_common(files_root=None, participant=None):
    cfg = _config()
    return (
        files_root or cfg.get("files_root"),
        participant or cfg.get("participant_hex"),
    )


def _resolve_sync(files_root=None, participant=None, hub_port=None):
    cfg = _config()
    return (
        files_root or cfg.get("files_root"),
        participant or cfg.get("participant_hex"),
        hub_port if hub_port is not None else cfg.get("hub_port", 11437),
    )


def _die(message: str) -> None:
    click.echo(f"Error: {message}", err=True)
    raise SystemExit(1)


def _team_context(files_root: str, participant_hex: str, team_name: str):
    try:
        return sync.resolve_team_context(files_root, participant_hex, team_name)
    except sync.FilesSyncError as exc:
        _die(str(exc))


def _niche_id(files_root, context, niche):
    try:
        return sync.resolve_niche(files_root, context, niche)
    except sync.FilesSyncError as exc:
        _die(str(exc))


@click.group()
def cli():
    """Small Sea Files

    NICHE is a folder's name, or its ID if several folders have that name.
    """


# ---------------------------------------------------------------------------
# serve
# ---------------------------------------------------------------------------


@cli.command("serve")
@click.option("--files-root", default=None, help="Override files root from config")
@click.option("--participant", default=None, help="Override participant hex from config")
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8000, show_default=True)
@click.option("--open/--no-open", "open_browser", default=True, help="Open browser on start")
def serve_cmd(files_root, participant, host, port, open_browser):
    """Start the web UI."""
    import threading
    import webbrowser

    import uvicorn
    from ssc_files.web import create_app

    files_root, participant = _resolve_common(files_root, participant)

    if not files_root or not participant:
        _die(
            "files_root and participant_hex are required.\n"
            f"Set them in {sync.config_path()} or pass --files-root / --participant."
        )

    hub_port = _config().get("hub_port", 11437)
    app = create_app(files_root, participant, hub_port=hub_port)
    url = f"http://{host}:{port}"

    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()

    click.echo(f"Files UI -> {url}")
    uvicorn.run(app, host=host, port=port, timeout_graceful_shutdown=2)


# ---------------------------------------------------------------------------
# login + sync
# ---------------------------------------------------------------------------


@cli.command("login")
@click.argument("team_name")
@click.option("--participant", default=None, help="Override participant hex from config")
@click.option("--hub-port", type=int, default=None, help="Override Hub port from config")
def login_cmd(team_name, participant, hub_port):
    """Open and cache a Hub session for a team."""
    files_root, participant, hub_port = _resolve_sync(None, participant, hub_port)
    try:
        files_root = sync.require_value(files_root, "files_root")
        participant = sync.require_value(participant, "participant_hex")
        result = _run(
            sync.login_team,
            files_root,
            team_name,
            participant,
            hub_port=hub_port,
            pin_reader=lambda _: click.prompt("PIN", prompt_suffix=": "),
        )
    except sync.FilesSyncError as exc:
        _die(str(exc))

    mode = "auto-approved" if result.auto_approved else "confirmed with PIN"
    click.echo(f"Logged into {team_name} ({mode}).")


@cli.command("push")
@click.argument("team_name")
@click.argument("niche")
@click.option("--files-root", default=None, help="Override files root from config")
@click.option("--participant", default=None, help="Override participant hex from config")
@click.option("--hub-port", type=int, default=None, help="Override Hub port from config")
def push_cmd(team_name, niche, files_root, participant, hub_port):
    """Push a niche and its registry through the Hub."""
    files_root, participant, hub_port = _resolve_sync(files_root, participant, hub_port)
    try:
        files_root = sync.require_value(files_root, "files_root")
        participant = sync.require_value(participant, "participant_hex")
        _run(
            sync.push_via_hub,
            files_root,
            participant,
            team_name,
            niche,
            hub_port=hub_port,
        )
    except (sync.FilesSyncError, OSError) as exc:
        _die(str(exc))

    click.echo(f"Pushed niche '{niche}' for team '{team_name}'.")
    try:
        keep_open = _run(sync.keep_open, team_name, hub_port=hub_port)
    except (sync.FilesSyncError, *FolderWatch.RETRY_LATER) as exc:
        click.echo(f"Couldn't check whether your other computers still need this one: {exc}")
    else:
        if keep_open:
            click.echo(sync.keep_open_advice(keep_open, team_name))


@cli.command("watch")
@click.argument("team_name")
@click.argument("niche")
@click.option("--retry", type=click.FloatRange(min=1), default=15, show_default=True,
              help="Seconds to wait before trying again after a failure")
@click.option("--files-root", default=None, help="Override files root from config")
@click.option("--participant", default=None, help="Override participant hex from config")
@click.option("--hub-port", type=int, default=None, help="Override Hub port from config")
def watch_cmd(team_name, niche, retry, files_root, participant, hub_port):
    """Keep one folder in step with your other computers until Ctrl-C.

    Saves and uploads every change in the folder, and applies changes from your
    other computers. Run it on each computer that should take part. It pauses
    when two computers edited the same lines, and when every file disappears.
    Teammates' changes still need 'fetch' and 'merge'.
    """
    files_root, participant, hub_port = _resolve_sync(files_root, participant, hub_port)

    def say(text):
        first, *rest = text.split("\n")
        click.echo(f"{datetime.datetime.now():%H:%M:%S}  {first}")
        for line in rest:
            click.echo(f"          {line}")

    try:
        watch = FolderWatch(
            sync.require_value(files_root, "files_root"),
            sync.require_value(participant, "participant_hex"),
            team_name, niche, hub_port=hub_port, say=say,
        )
        _run(watch.run, retry)
    except KeyboardInterrupt:
        click.echo("Stopped. Changes in this folder now wait for you to push them.")
    except (WatchStopped, OSError, *FolderWatch.RETRY_LATER) as exc:
        _die(str(exc))


@cli.command("fetch")
@click.argument("team_name")
@click.argument("niche", required=False)
@click.option("--from-teammate", "from_teammate", default=None, help="Peer teammate ID hex")
@click.option(
    "--from-self", "from_self", is_flag=True,
    help="Fetch this participant's own cloud chain, published by another of your devices",
)
@click.option("--files-root", default=None, help="Override files root from config")
@click.option("--participant", default=None, help="Override participant hex from config")
@click.option("--hub-port", type=int, default=None, help="Override Hub port from config")
def fetch_cmd(team_name, niche, from_teammate, from_self, files_root, participant, hub_port):
    """Fetch updates without merging.

    Parks fetched content locally. No checkout is required. Use this as the
    first step of the join flow:

      1. fetch --from-teammate PEER_ID   (no checkout needed)
      2. checkout ... PATH             (attach a local directory)
      3. merge --from-teammate PEER_ID   (integrate fetched content)

    With --from-self, fetch the registry and the named niche from your own
    store, then integrate them with 'merge --from-self'. Without a niche name,
    fetch only the registry and list the niches in it. Files publications are unsigned, so a fetched head shows
    what your store held, not which of your devices wrote it.
    """
    if bool(from_teammate) == bool(from_self):
        _die("Specify exactly one of --from-teammate or --from-self.")
    if from_self:
        _fetch_self(team_name, niche, files_root, participant, hub_port)
        return
    if niche is None:
        _die("NICHE is required with --from-teammate.")
    files_root, participant, hub_port = _resolve_sync(files_root, participant, hub_port)
    try:
        files_root = sync.require_value(files_root, "files_root")
        participant = sync.require_value(participant, "participant_hex")
        result = _fetch_from_teammate(
            files_root, participant, team_name, niche, from_teammate, hub_port)
    except (sync.FilesSyncError, OSError) as exc:
        _die(str(exc))

    if result.older_niche:
        return
    if result.niche_sha:
        click.echo(f"Fetched niche updates from {from_teammate} ({result.niche_sha[:8]}). Ready to merge.")
    else:
        click.echo(f"No new niche updates from {from_teammate}.")


def _fetch_from_teammate(files_root, participant, team_name, niche, from_teammate, hub_port):
    """Fetch from a teammate, showing any older-copy warning even if the fetch then fails."""
    try:
        result = _run(
            sync.fetch_via_hub, files_root, participant, team_name, niche, from_teammate,
            hub_port=hub_port)
    except sync.FilesSyncError as exc:
        if exc.older_copy_warning:
            click.echo(exc.older_copy_warning, err=True)
        raise
    if result.older_copy_warning:
        click.echo(result.older_copy_warning, err=True)
    return result


def _die_if_waiting_for_own_computer(exc, team_name):
    advice = sync.advice_for_own_update(exc, team_name, "Then run this command again.")
    if advice:
        _die(f"Can't use what your other computer uploaded yet.\n{advice}")


def _fetch_self(team_name, niche, files_root, participant, hub_port):
    files_root, participant, hub_port = _resolve_sync(files_root, participant, hub_port)
    try:
        files_root = sync.require_value(files_root, "files_root")
        participant = sync.require_value(participant, "participant_hex")
        result = _run(
            sync.fetch_self_via_hub,
            files_root, participant, team_name, niche, hub_port=hub_port
        )
    except sync.SelfFetchPartialError as exc:
        _die_if_waiting_for_own_computer(exc, team_name)
        _die(
            f"Fetched registry {exc.registry_sha[:8]} from your own store and kept it, "
            f"but fetching niche '{niche}' failed: {exc.niche_error}"
        )
    except (sync.FilesSyncError, OSError, *sync.FETCH_ERRORS) as exc:
        _die_if_waiting_for_own_computer(exc, team_name)
        _die(str(exc))

    if niche is None:
        _list_fetched_niches(team_name, files_root, participant, result.registry_sha)
        return
    if result.registry_sha is None:
        click.echo(
            f"Fetched niche '{niche}' {result.niche_sha[:8]} from your own store, "
            f"but the store has no published registry head, so none was fetched. "
            f"A push may have stopped after the niche. "
            f"Run 'merge --from-self' to integrate the niche."
        )
        return
    click.echo(
        f"Fetched registry {result.registry_sha[:8]} and niche '{niche}' "
        f"{result.niche_sha[:8]} from your own store. "
        f"Run 'merge --from-self' to integrate them."
    )


def _list_fetched_niches(team_name, files_root, participant, registry_sha):
    listed = []
    if registry_sha is not None:
        context = _team_context(files_root, participant, team_name)
        try:
            listed = files_core.niches_in_registry(files_root, context, registry_sha)
        except files_core.BadRegistryError as exc:
            _die(str(exc))
    if not listed:
        click.echo(f"Your own store lists no niches for team '{team_name}'.")
        return
    click.echo(f"Niches listed in your own store for team '{team_name}':")
    for niche in listed:
        click.echo(f"  {niche['name']}  [{niche['id']}]")
    click.echo("A niche is listed even if its files have not been uploaded yet.")
    click.echo(f"To get one, run: {shlex.join(['ssc-files', 'fetch', team_name])} NICHE --from-self")


@cli.command("merge")
@click.argument("team_name")
@click.argument("niche")
@click.option("--from-teammate", "from_teammate", default=None, help="Peer teammate ID hex")
@click.option(
    "--from-self", "from_self", is_flag=True,
    help="Integrate this participant's own competing cloud head, parked by a refused push",
)
@click.option("--files-root", default=None, help="Override files root from config")
@click.option("--participant", default=None, help="Override participant hex from config")
@click.option("--hub-port", type=int, default=None, help="Override Hub port from config")
def merge_cmd(team_name, niche, from_teammate, from_self, files_root, participant, hub_port):
    """Merge previously fetched updates into the attached checkout.

    Exactly one source is required. --from-teammate integrates a peer's
    fetched content; --from-self integrates a competing head published by
    another of your own devices, which a refused push parked locally.

    Requires a clean checkout. If the niche has no checkout yet, run
    'checkout' first to attach one.
    """
    if bool(from_teammate) == bool(from_self):
        _die("Specify exactly one of --from-teammate or --from-self.")
    files_root, participant, hub_port = _resolve_sync(files_root, participant, hub_port)
    try:
        files_root = sync.require_value(files_root, "files_root")
        participant = sync.require_value(participant, "participant_hex")
        if from_self:
            self_result = _run(sync.merge_self, files_root, participant, team_name, niche,
                                          hub_port=hub_port)
        else:
            _run(
            sync.merge_via_hub,
                files_root,
                participant,
                team_name,
                niche,
                from_teammate,
                hub_port=hub_port,
            )
    except sync.DirtyCheckoutError as exc:
        click.echo("Merge blocked: checkout has uncommitted changes.", err=True)
        if exc.paths:
            click.echo("Clean up these files before merging:", err=True)
            for path in exc.paths:
                click.echo(f"  {display_path(path)}", err=True)
        raise SystemExit(1)
    except sync.StaleCheckoutError as exc:
        _die(str(exc))
    except sync.NoCheckoutError as exc:
        _die(str(exc))
    except sync.PullConflictError as exc:
        click.echo(f"Merge left unresolved conflicts in the {exc.scope}.", err=True)
        if exc.paths:
            click.echo("Conflicting files:", err=True)
            for path in exc.paths:
                click.echo(f"  {display_path(path)}", err=True)
        raise SystemExit(1)
    except sync.UnauthorizedHistoryError as exc:
        _die(str(exc))
    except (sync.FilesSyncError, OSError) as exc:
        _die(str(exc))

    if not from_self:
        click.echo(f"Merged updates from {from_teammate} into '{niche}'.")
    elif self_result.merged_anything:
        merged = len(self_result.registry_shas) + len(self_result.niche_shas)
        click.echo(
            f"Merged {merged} parked change(s) from your own cloud chain into "
            f"'{niche}'. Push again to publish the result."
        )
    else:
        click.echo(f"No parked changes from your own cloud chain for '{niche}'.")


@cli.command("pull")
@click.argument("team_name")
@click.argument("niche")
@click.option("--from-teammate", "from_teammate", required=True, help="Peer teammate ID hex")
@click.option("--files-root", default=None, help="Override files root from config")
@click.option("--participant", default=None, help="Override participant hex from config")
@click.option("--hub-port", type=int, default=None, help="Override Hub port from config")
def pull_cmd(team_name, niche, from_teammate, files_root, participant, hub_port):
    """Convenience wrapper for fetch + merge (requires an attached checkout).

    For initial join (no checkout yet), use fetch → checkout → merge instead.
    """
    files_root, participant, hub_port = _resolve_sync(files_root, participant, hub_port)
    try:
        files_root = sync.require_value(files_root, "files_root")
        participant = sync.require_value(participant, "participant_hex")
        # Fetch first, so that a merge that fails can't hide what the fetch found.
        _fetch_from_teammate(
            files_root, participant, team_name, niche, from_teammate, hub_port)
        _run(
            sync.merge_via_hub,
            files_root,
            participant,
            team_name,
            niche,
            from_teammate,
            hub_port=hub_port,
        )
    except sync.DirtyCheckoutError as exc:
        click.echo("Pull blocked: checkout has uncommitted changes.", err=True)
        if exc.paths:
            click.echo("Clean up these files before pulling:", err=True)
            for path in exc.paths:
                click.echo(f"  {display_path(path)}", err=True)
        raise SystemExit(1)
    except sync.StaleCheckoutError as exc:
        _die(str(exc))
    except sync.NoCheckoutError as exc:
        _die(str(exc))
    except sync.PullConflictError as exc:
        click.echo(f"Pull left unresolved conflicts in the {exc.scope}.", err=True)
        if exc.paths:
            click.echo("Conflicting files:", err=True)
            for path in exc.paths:
                click.echo(f"  {display_path(path)}", err=True)
        raise SystemExit(1)
    except sync.UnauthorizedHistoryError as exc:
        _die(str(exc))
    except (sync.FilesSyncError, OSError) as exc:
        _die(str(exc))

    click.echo(
        f"Pulled niche '{niche}' for team '{team_name}' from teammate {from_teammate}."
    )


# ---------------------------------------------------------------------------
# files operations
# ---------------------------------------------------------------------------


@cli.command("init")
@click.argument("files_root")
@click.argument("participant_hex")
@click.option("--hub-port", type=int, default=None, help="Port of this computer's Hub, if not 11437")
def init_cmd(files_root, participant_hex, hub_port):
    """Set up Files on this computer, so other commands need only a team name.

    The Manager's first page shows PARTICIPANT_HEX as "Participant ID".
    """
    files_root = str(pathlib.Path(files_root).absolute())
    files_core.init_files(files_root, participant_hex)
    config = _config()
    settings = {"files_root": files_root, "participant_hex": participant_hex}
    if hub_port is not None:
        settings["hub_port"] = hub_port
    if any(config.get(name) != value for name, value in settings.items()):
        config["team_sessions"] = {}  # They belong to the old settings.
    sync.save_config({**config, **settings})
    click.echo(f"Files initialized at {files_root}")
    click.echo(f"Settings saved in {sync.config_path()}. Next, run: ssc-files login TEAM")


@cli.command("create")
@click.argument("files_root")
@click.argument("participant_hex")
@click.argument("team_name")
@click.argument("niche_name")
def create_cmd(files_root, participant_hex, team_name, niche_name):
    """Create a new niche."""
    context = _team_context(files_root, participant_hex, team_name)
    try:
        niche_id = files_core.create_niche(files_root, participant_hex, context, niche_name,
                                           signer=_run(sync.commit_signer, team_name, _resolve_sync()[2]))
    except ValueError as exc:
        _die(str(exc))
    click.echo(f"Created niche '{niche_name}' ({niche_id})")


@cli.command("checkout")
@click.argument("files_root")
@click.argument("participant_hex")
@click.argument("team_name")
@click.argument("niche")
@click.argument("dest_path")
@click.option("--share-existing", is_flag=True,
              help="Attach the folder even if it already holds files, which the next publish shares.")
def checkout_cmd(files_root, participant_hex, team_name, niche, dest_path, share_existing):
    """Attach a checkout of a niche at a filesystem path.

    Each niche may have at most one checkout. Remove the existing checkout
    before attaching a new location.
    """
    context = _team_context(files_root, participant_hex, team_name)
    try:
        files_core.add_checkout(
            files_root, participant_hex, context, _niche_id(files_root, context, niche), dest_path,
            share_existing=share_existing)
    except files_core.FolderNotEmptyError as exc:
        _die(f"{exc} Choose an empty folder, or add --share-existing if you want that.")
    except (ValueError, files_core.LocalFilesInTheWayError) as exc:
        _die(str(exc))
    click.echo(f"Checkout attached at {dest_path}")


@cli.command("list")
@click.argument("files_root")
@click.argument("participant_hex")
@click.argument("team_name")
def list_cmd(files_root, participant_hex, team_name):
    """List all niches for a team."""
    context = _team_context(files_root, participant_hex, team_name)
    niches = files_core.list_niches(files_root, participant_hex, context)
    if not niches:
        click.echo("No niches.")
        return
    for niche in niches:
        residency = niche.get("residency", "")
        checkout = files_core.get_checkout(files_root, participant_hex, context, niche["id"])
        if checkout:
            state_str = f"{checkout}  ({residency})"
        else:
            state_str = f"({residency})"
        click.echo(f"  {niche['name']}  {state_str}  [{niche['id']}]")


@cli.command("status")
@click.argument("files_root")
@click.argument("participant_hex")
@click.argument("team_name")
@click.argument("niche")
@click.argument("checkout_path")
def status_cmd(files_root, participant_hex, team_name, niche, checkout_path):
    """Show working tree status for a niche checkout."""
    context = _team_context(files_root, participant_hex, team_name)
    entries = files_core.status(files_root, participant_hex, context, _niche_id(files_root, context, niche), checkout_path)
    if not entries:
        click.echo("Clean.")
        return
    for entry in entries:
        click.echo(f"  {entry['status']}  {display_path(entry['path'])}")


@cli.command("publish")
@click.argument("files_root")
@click.argument("participant_hex")
@click.argument("team_name")
@click.argument("niche")
@click.argument("checkout_path")
@click.option("-m", "--message", default=None, help="Commit message")
@click.argument("files", nargs=-1)
def publish_cmd(files_root, participant_hex, team_name, niche, checkout_path, message, files):
    """Publish changes from a checkout (stage + commit)."""
    context = _team_context(files_root, participant_hex, team_name)
    try:
        commit_hash = files_core.publish(
            files_root,
            participant_hex,
            context,
            _niche_id(files_root, context, niche),
            checkout_path,
            files=list(files) if files else None,
            message=message,
            signer=_run(sync.commit_signer, team_name, _resolve_sync()[2]),
        )
    except files_core.UnresolvedConflictError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Published: {commit_hash[:8]}")


@cli.command("log")
@click.argument("files_root")
@click.argument("participant_hex")
@click.argument("team_name")
@click.argument("niche")
def log_cmd(files_root, participant_hex, team_name, niche):
    """Show commit log for a niche."""
    context = _team_context(files_root, participant_hex, team_name)
    entries = files_core.log(files_root, participant_hex, context, _niche_id(files_root, context, niche))
    if not entries:
        click.echo("No commits.")
        return
    for entry in entries:
        click.echo(f"  {entry['hash']}  {entry['message']}")


if __name__ == "__main__":
    cli()
