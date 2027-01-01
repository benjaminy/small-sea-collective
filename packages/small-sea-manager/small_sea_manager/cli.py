"""Click CLI for the Small Sea Manager."""

import base64
import functools
import json
import pathlib
import sys
import tomllib

import anyio
import click

from small_sea_manager.manager import TeamManager

_CONFIG_PATH = pathlib.Path.home() / ".config" / "small-sea" / "manager.toml"


def _load_config() -> dict:
    if _CONFIG_PATH.exists():
        with open(_CONFIG_PATH, "rb") as f:
            return tomllib.load(f)
    return {}


@click.group()
@click.option(
    "--hub-port", type=int, default=None,
    help="Port for the local Small Sea Hub (default: 11437)",
)
@click.option(
    "--root-dir", default=None,
    help=f"Participant root directory (or set in {_CONFIG_PATH})",
)
@click.option(
    "--participant-hex", default=None,
    help=f"Participant hex ID (or set in {_CONFIG_PATH})",
)
@click.pass_context
def cli(ctx, hub_port, root_dir, participant_hex):
    """Small Sea Manager"""
    cfg = _load_config()
    ctx.ensure_object(dict)
    ctx.obj["root_dir"] = root_dir or cfg.get("root_dir")
    ctx.obj["participant_hex"] = participant_hex or cfg.get("participant_hex")
    ctx.obj["hub_port"] = hub_port or cfg.get("hub_port", 11437)


def _make_manager(ctx) -> TeamManager:
    root_dir = ctx.obj["root_dir"]
    participant_hex = ctx.obj["participant_hex"]
    if not root_dir or not participant_hex:
        click.echo(
            f"Error: --root-dir and --participant-hex are required "
            f"(or set them in {_CONFIG_PATH}).",
            err=True,
        )
        sys.exit(1)
    return TeamManager(root_dir, participant_hex, ctx.obj["hub_port"])


# ---------------------------------------------------------------------------
# serve
# ---------------------------------------------------------------------------

@cli.command("serve")
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8001, show_default=True)
@click.option("--open/--no-open", "open_browser", default=True,
              help="Open browser on start")
@click.option("--new-team-app", "new_team_apps", multiple=True,
              help="Turn this app on in every team made here, and be ready to use it in any team joined (repeatable)")
@click.pass_context
def serve_cmd(ctx, host, port, open_browser, new_team_apps):
    """Start the Manager web UI."""
    import threading
    import webbrowser

    import uvicorn

    from small_sea_manager.web import create_app

    root_dir = ctx.obj["root_dir"]
    participant_hex = ctx.obj["participant_hex"]
    hub_port = ctx.obj["hub_port"]

    if not root_dir or not participant_hex:
        click.echo(
            f"Error: --root-dir and --participant-hex are required "
            f"(or set them in {_CONFIG_PATH}).",
            err=True,
        )
        sys.exit(1)

    app = create_app(root_dir, participant_hex, hub_port, new_team_apps=new_team_apps)
    url = f"http://{host}:{port}"

    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()

    click.echo(f"Manager UI → {url}")
    uvicorn.run(app, host=host, port=port, timeout_graceful_shutdown=2)


@cli.command("setup")
@click.option("--port", default=8001, show_default=True)
@click.option("--open/--no-open", "open_browser", default=True,
              help="Open browser on start")
@click.pass_context
def setup_cmd(ctx, port, open_browser):
    """Ask who you are on a web page, create you, and print your participant ID."""
    import threading
    import webbrowser

    from small_sea_manager.setup import ask_for_new_participant

    root_dir = ctx.obj["root_dir"]
    if not root_dir:
        raise click.UsageError("--root-dir is required.")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    participant_hex = ask_for_new_participant(root_dir, port)
    if participant_hex is None:
        sys.exit(1)
    click.echo(participant_hex)


# ---------------------------------------------------------------------------
# team operations
# ---------------------------------------------------------------------------

@cli.command("create")
@click.argument("team_name")
@click.pass_context
def create_team(ctx, team_name):
    """Create a new team."""
    manager = _make_manager(ctx)
    manager.create_team(team_name)
    click.echo(f"Created team '{team_name}'")
    # Setup, then the first announcement: the route may need the read URL
    # that storage setup produces.
    _report_route(anyio.run(manager.reconcile_team_route, team_name), team_name)


@cli.command("list")
@click.pass_context
def list_teams(ctx):
    """List teams you belong to."""
    manager = _make_manager(ctx)
    teams = manager.list_teams()
    if not teams:
        click.echo("No teams found.")
        return
    for team in teams:
        click.echo(f"  {team['name']}")


@cli.command("teammates")
@click.argument("team_name")
@click.pass_context
def list_teammates(ctx, team_name):
    """List teammates of a team."""
    manager = _make_manager(ctx)
    teammates = manager.list_teammates(team_name)
    if not teammates:
        click.echo(f"No teammates in '{team_name}'.")
        return
    for teammate in teammates:
        roles = teammate.get("berth_roles", [])
        role_str = roles[0]["role"] if roles else "no role"
        click.echo(f"  {teammate['id'][:12]}…  {teammate['status']}  {role_str}")


@cli.command("invite")
@click.argument("team_name")
@click.option("--label", default=None, help="Human note for who this invitation is for")
@click.option(
    "--role",
    default="steward",
    type=click.Choice(["steward", "contributor"]),
    help="Role to grant on acceptance (default: steward)",
)
@click.pass_context
def invite(ctx, team_name, label, role):
    """Create an invitation token for a team. Prints the token to stdout."""
    manager = _make_manager(ctx)
    token = manager.create_invitation(team_name, invitee_label=label, role=role)
    try:
        anyio.run(manager.upload_invitation_snapshots, team_name)
    except Exception as exc:
        click.echo("This invitation won't work until you push the team. "
                   f"Uploading it now failed: {str(exc) or 'the Hub did not answer'}", err=True)
    click.echo(token)


@cli.command("invitations")
@click.argument("team_name")
@click.pass_context
def list_invitations(ctx, team_name):
    """List invitations for a team."""
    manager = _make_manager(ctx)
    invitations = manager.list_invitations(team_name)
    if not invitations:
        click.echo(f"No invitations for '{team_name}'.")
        return
    for inv in invitations:
        label = inv.get("invitee_label") or "(unlabelled)"
        click.echo(f"  {inv['id'][:12]}…  {inv['status']}  {label}  ({inv.get('role', '?')})")


_ROUTE_HELP = {
    "storage_not_configured": "Add cloud storage, then retry.",
    "location_missing": (
        "The Core berth has no cloud location yet; reconciling creates one."
    ),
    "credentials_missing": (
        "The selected account has no credentials saved on this device. Connect "
        "it in the Manager under Cloud Storage, then retry."
    ),
    "hub_session_unavailable": "Open a session for this team, then retry.",
    "sign_in_required": "The storage provider no longer accepts this device's sign-in. Sign in again in the Manager.",
    "sign_in_unavailable": "The storage provider's sign-in service didn't answer. Retry later.",
    "user_action_required": "The storage provider needs your attention, then retry.",
    "materialization_failed": "Setting up cloud storage failed. Retry.",
    "allocation_conflict": "The cloud location changed underneath. Retry.",
    "route_preparation_error": "Route preparation failed. Retry.",
    "storage_choice_required": (
        "Pick one of the accounts from `cloud-storage` with --cloud-storage-id."
    ),
    "current_device_untrusted": (
        "This device's team key is not trusted, so a route it signs cannot help "
        "peers. Finish admission or use a trusted device."
    ),
    "berth_source_paused": (
        "Two of this participant's devices chose different cloud locations for "
        "this berth, so this device stopped using either. Review both and "
        "choose one; retrying will not clear it."
    ),
    "berth_source_ambiguous": (
        "This berth has more than one cloud location on this device and none of "
        "them was chosen. Review the placement question and choose."
    ),
}


def _report_join_state(report, team_name):
    """Print a join-state report to stderr. Never touches stdout."""
    click.echo(
        f"join: {report['join']}  admission: {report['admission']}  "
        f"route: {report['route']}",
        err=True,
    )
    reason = report["route_reason"]
    if reason is not None:
        click.echo(
            f"Route pending ({reason}). {_ROUTE_HELP.get(reason, 'Retry.')} "
            f"Retry with: manager prepare-route {team_name}",
            err=True,
        )
    if report["acceptance"] != "exportable":
        click.echo(
            f"Acceptance withheld ({report['acceptance_reason']}).",
            err=True,
        )


def _echo_export(report, team_name):
    """Print the courier token alone on stdout, or explain the withholding."""
    _report_join_state(report, team_name)
    if report.get("acceptance_token"):
        click.echo(report["acceptance_token"])


@cli.command("accept")
@click.argument("token_b64")
@click.pass_context
def accept_invitation(ctx, token_b64):
    """Accept an invitation token (invitee side). Prints the acceptance token to stdout.

    The token is withheld until a storage route is prepared; use
    `prepare-route` and `export-acceptance` to finish a pending join.
    """
    manager = _make_manager(ctx)
    team_name = json.loads(base64.b64decode(token_b64))["team_name"]
    report = anyio.run(manager.accept_invitation, token_b64)
    if report["acceptance"] == "exportable":
        report = manager.export_admission_acceptance(team_name)
    _echo_export(report, team_name)


@cli.command("prepare-route")
@click.argument("team_name")
@click.pass_context
def prepare_route(ctx, team_name):
    """Retry storage route preparation for a pending join."""
    manager = _make_manager(ctx)
    _report_join_state(anyio.run(manager.prepare_team_route, team_name), team_name)


def _report_route(report, team_name):
    """Print a route-only report to stderr. Never touches stdout."""
    click.echo(f"route: {report['route']}", err=True)
    reason = report["route_reason"]
    if reason is not None:
        click.echo(
            f"Route pending ({reason}). {_ROUTE_HELP.get(reason, 'Retry.')} "
            f"Retry with: manager reconcile-route {team_name}",
            err=True,
        )


@cli.command("cloud-storage")
@click.pass_context
def list_cloud_storage(ctx):
    """List registered cloud storage accounts and their IDs."""
    manager = _make_manager(ctx)
    providers = manager.list_cloud_storage()
    if not providers:
        click.echo("No cloud storage configured.", err=True)
        return
    for provider in providers:
        status = (
            "connected on this device" if provider["credentials_on_this_device"]
            else "no credentials on this device"
        )
        click.echo(f"{provider['id']}  {provider['protocol']}  {provider['url']}  {status}")


@cli.command("reconcile-route")
@click.argument("team_name")
@click.option(
    "--cloud-storage-id", default=None,
    help="Registered account to publish Core storage on (see `cloud-storage`)",
)
@click.option(
    "--new-location", is_flag=True,
    help="Generate a fresh location on the selected account",
)
@click.pass_context
def reconcile_route(ctx, team_name, cloud_storage_id, new_location):
    """Reconcile and publish this device's Core storage route for a team.

    Retry a pending result with `reconcile-route TEAM` alone: repeating
    --new-location asks for another rotation rather than resuming this one.
    """
    manager = _make_manager(ctx)
    try:
        report = anyio.run(
            functools.partial(
                manager.reconcile_team_route,
                team_name,
                cloud_storage_id=cloud_storage_id,
                new_location=new_location,
            )
        )
    except ValueError as exc:
        # Invalid input, not route state: nothing was changed.
        raise click.UsageError(str(exc)) from exc
    _report_route(report, team_name)


@cli.command("export-acceptance")
@click.argument("team_name")
@click.pass_context
def export_acceptance(ctx, team_name):
    """Print the courier token for a prepared join to stdout."""
    manager = _make_manager(ctx)
    _echo_export(manager.export_admission_acceptance(team_name), team_name)


@cli.command("complete-acceptance")
@click.argument("team_name")
@click.argument("acceptance_b64")
@click.pass_context
def complete_acceptance(ctx, team_name, acceptance_b64):
    """Complete an acceptance (inviter side), given the acceptance token from the invitee."""
    manager = _make_manager(ctx)
    result = manager.complete_invitation_acceptance(team_name, acceptance_b64)
    click.echo(f"Acceptance complete for team '{team_name}'")
    if result["route_delivery"] != "imported":
        click.echo(
            f"No storage route recorded for this teammate "
            f"({result['route_delivery']}: {result['route_reason']}).",
            err=True,
        )


@cli.command("revoke")
@click.argument("team_name")
@click.argument("invitation_id")
@click.pass_context
def revoke_invitation(ctx, team_name, invitation_id):
    """Revoke a pending invitation."""
    manager = _make_manager(ctx)
    manager.revoke_invitation(team_name, invitation_id)
    click.echo(f"Revoked invitation '{invitation_id}'")


@cli.command("remove-teammate")
@click.argument("team_name")
@click.argument("teammate")
@click.pass_context
def remove_teammate(ctx, team_name, teammate):
    """Remove a teammate from a team."""
    manager = _make_manager(ctx)
    result = manager.remove_teammate(team_name, teammate)
    click.echo(json.dumps(result, indent=2, sort_keys=True))


@cli.command("set-role")
@click.argument("team_name")
@click.argument("teammate")
@click.argument("role", type=click.Choice(["steward", "contributor"]))
@click.pass_context
def set_role(ctx, team_name, teammate, role):
    """Set a teammate's role in a team."""
    manager = _make_manager(ctx)
    manager.set_teammate_role(team_name, teammate, role)
    click.echo(f"Set '{teammate}' role to '{role}' in '{team_name}'")


@cli.command("set-notification-service")
@click.argument("protocol", type=click.Choice(["ntfy", "gotify"]))
@click.argument("url")
@click.option("--access-key", default=None, help="Auth token (ntfy) or app token (gotify)")
@click.option("--access-token", default=None, help="Client token (gotify subscribe)")
@click.pass_context
def set_notification_service(ctx, protocol, url, access_key, access_token):
    """Configure a push notification service (replaces any existing entry of the same protocol)."""
    manager = _make_manager(ctx)
    ns_id = manager.set_notification_service(
        protocol, url, access_key=access_key, access_token=access_token
    )
    click.echo(f"Notification service ({protocol}) set: {ns_id[:12]}…")


if __name__ == "__main__":
    cli()
