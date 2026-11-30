"""Two people, one device each, each on their own storage account.

Alice invites Bob; then each publishes a Files change that the other reads.

Without configuration, each person gets a separate local MinIO server.
To use real providers, point SMALL_SEA_REAL_PROVIDERS at a TOML file:

    [alice]
    endpoint = "https://..."
    access_key = "..."
    secret_key = "..."

    [bob]
    endpoint = "https://..."
    access_key = "..."
    secret_key = "..."

A section for Cloudflare R2 names the protocol and gives the R2 API token
instead of the S3 key pair; the Hub derives the key pair from the token:

    [bob]
    protocol = "r2"
    endpoint = "https://<account>.<jurisdiction>.r2.cloudflarestorage.com"
    api_token = "..."

    [ntfy]            # optional
    url = "https://ntfy.sh"

Keep that file outside the repository or under Scratch/, which Git ignores.
Each run creates two new buckets and does not delete them.
The test writes report.json, one entry per step, to its temporary directory
and prints it, so a failing run shows which operation failed and what the
provider said.
"""

import functools
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import time
import tomllib
import traceback
from contextlib import contextmanager

import anyio
import sqlalchemy
import httpx
import small_sea_manager.provisioning as provisioning
from small_sea_manager.manager import TeamManager, _CORE_APP
from ssc_files import files, sync
from test_support import (
    accept_and_export,
    acceptance_record_from_courier,
    minio_server_gen,
    reserve_ports,
)


TEAM = "ProjectX"
CONFIG_ENV = "SMALL_SEA_REAL_PROVIDERS"
NTFY_PUSH_LINE = "ntfy push received"


def _providers(minio_server_gen):
    path = os.environ.get(CONFIG_ENV)
    if not path:
        return minio_server_gen(), minio_server_gen(), None
    config = tomllib.loads(pathlib.Path(path).read_text())
    ntfy_url = config.get("ntfy", {}).get("url")
    return config["alice"], config["bob"], ntfy_url


class Report:
    def __init__(self, path):
        self.path = path
        self.steps = []

    @contextmanager
    def step(self, name):
        entry = {"step": name}
        self.steps.append(entry)
        try:
            yield entry
        except BaseException as exn:
            entry["ok"] = False
            entry["error"] = f"{type(exn).__name__}: {exn}"
            entry["traceback"] = traceback.format_exc(limit=8)
            raise
        else:
            entry["ok"] = True
        finally:
            self.path.write_text(json.dumps(self.steps, indent=2))


def _start_hub(root, port):
    env = os.environ.copy()
    env.update(
        SMALL_SEA_ROOT_DIR=str(root),
        SMALL_SEA_PORT=str(port),
        SMALL_SEA_AUTO_APPROVE_SESSIONS="true",
        # A long interval means a prompt watcher pass came from ntfy, not polling.
        SMALL_SEA_WATCHER_INTERVAL="3600",
    )
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "small_sea_hub.server:app", "--host", "127.0.0.1", "--port", str(port)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    client = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            if client.get("/").status_code == 200:
                return process, client
        except httpx.HTTPError:
            pass
        if process.poll() is not None:
            raise RuntimeError(f"Hub exited with {process.returncode}")
        time.sleep(0.05)
    process.terminate()
    raise RuntimeError("Hub did not start")


def _stop(process, client):
    client.close()
    process.terminate()
    process.wait(timeout=5)


def _session(client, participant, team, app_name=sync.HUB_APP_NAME, mode="encrypted"):
    response = client.post("/sessions/request", json={
        "participant": participant,
        "app": app_name,
        "team": team,
        "client": "real-providers",
        "mode": mode,
    })
    response.raise_for_status()
    return response.json()["token"]


def _berth(client, token):
    response = client.get("/session/info", headers={"Authorization": f"Bearer {token}"})
    response.raise_for_status()
    return response.json()["berth_id"]


def _setup_cloud(root, participant, provider):
    if provider.get("protocol") == "r2":
        return provisioning.add_cloud_storage(
            root,
            participant,
            protocol="r2",
            url=provider["endpoint"],
            access_token=provider["api_token"],
        )
    return provisioning.add_cloud_storage(
        root,
        participant,
        protocol="s3",
        url=provider["endpoint"],
        access_key=provider["access_key"],
        secret_key=provider["secret_key"],
    )


def _cloud_setup(client, token, entry):
    """Create the berth's bucket, recording which provider operation refused, if any."""
    response = client.post("/cloud/setup", headers={"Authorization": f"Bearer {token}"})
    entry["http_status"] = response.status_code
    entry["response"] = response.json()
    response.raise_for_status()
    status = entry["response"].get("status")
    assert status in ("materialized", "materialized_with_locator"), entry["response"]


def _allocate_berth(root, participant, client, token, cloud, entry):
    berth = _berth(client, token)
    provisioning.get_workhorse_signing_key(root, participant, berth)
    # Let the Manager pick the bucket name: team members share the berth ID,
    # and S3 bucket names can be global across accounts.
    allocation = provisioning.add_berth_cloud_allocation_by_berth_id(root, participant, berth, cloud)
    entry["location"] = allocation["location"]
    _cloud_setup(client, token, entry)
    return berth


def _push_core(client, root, token, participant):
    from cod_sync.protocol import CodSync
    from cod_sync.async_repo import Repo
    from cod_sync.store import SmallSeaStore

    repo_path = pathlib.Path(root) / "Participants" / participant / TEAM / "Sync"

    async def publish():
        async with httpx.AsyncClient(base_url=str(client.base_url), timeout=client.timeout) as http:
            await CodSync(Repo(repo_path / ".git", repo_path), SmallSeaStore(token, http)).publish()

    anyio.run(publish)


def _hub_log_lines(root, needle):
    log = pathlib.Path(root) / "Logging" / "small_sea_hub.log"
    if not log.exists():
        return []
    return [line for line in log.read_text().splitlines() if needle in line]


def _wait_until(probe, timeout=30):
    """Poll until probe() returns something truthy; return its last value."""
    deadline = time.monotonic() + timeout
    while True:
        value = probe()
        if value or time.monotonic() >= deadline:
            return value
        time.sleep(0.5)


def _wait_for_ntfy_push(root, before):
    return _wait_until(lambda: _hub_log_lines(root, NTFY_PUSH_LINE)[before:])


def _selected_route_id(root, participant, teammate_id, berth_id):
    """The announcement ID this participant's Hub would choose for a teammate's berth."""
    team_id, _self = provisioning._team_row(root, participant, TEAM)
    engine = sqlalchemy.create_engine(f"sqlite:///{provisioning._team_db_path(root, participant, TEAM)}")
    try:
        with engine.connect() as conn:
            selection = provisioning.selected_teammate_berth_storage_announcement(
                conn, teammate_id, berth_id, team_id=team_id)
    finally:
        engine.dispose()
    return None if selection.announcement_id is None else selection.announcement_id.hex()


def _device_local_rows(root, participant, sql, params=()):
    path = provisioning.device_local_db_path(root, participant)
    with sqlite3.connect(str(path)) as conn:
        return conn.execute(sql, params).fetchall()


def test_two_people_on_their_own_storage(tmp_path, minio_server_gen, monkeypatch):
    report = Report(tmp_path / "report.json")
    alice_provider, bob_provider, ntfy_url = _providers(minio_server_gen)
    alice_root = tmp_path / "alice-home"
    bob_root = tmp_path / "bob-home"
    alice_port, bob_port = reserve_ports([None, None])

    alice = provisioning.create_new_participant(alice_root, "Alice")
    bob = provisioning.create_new_participant(bob_root, "Bob")
    for root, participant in ((alice_root, alice), (bob_root, bob)):
        provisioning.register_app_for_participant(root, participant, sync.HUB_APP_NAME)
        if ntfy_url:
            provisioning.add_notification_service(root, participant, "ntfy", ntfy_url)

    alice_process, alice_http = _start_hub(alice_root, alice_port)
    try:
        bob_process, bob_http = _start_hub(bob_root, bob_port)
    except Exception:
        _stop(alice_process, alice_http)
        raise
    try:
        _session(alice_http, "Alice", "NoteToSelf", mode="passthrough")
        alice_cloud = _setup_cloud(alice_root, alice, alice_provider)
        _session(bob_http, "Bob", "NoteToSelf", mode="passthrough")
        bob_cloud = _setup_cloud(bob_root, bob, bob_provider)

        with report.step("alice creates team and her bucket") as entry:
            team = provisioning.create_team(alice_root, alice, TEAM)
            provisioning.activate_app_for_team(alice_root, alice, TEAM, sync.HUB_APP_NAME)
            alice_token = _session(alice_http, "Alice", TEAM)
            alice_berth = _allocate_berth(alice_root, alice, alice_http, alice_token, alice_cloud, entry)
            alice_manager = TeamManager(alice_root, alice, _http_client=alice_http)
            alice_manager.publish_teammate_berth_storage_announcement(
                TEAM,
                alice_berth,
                provisioning.get_berth_cloud_allocation_for_berth(alice_root, alice, alice_berth),
            )

        with report.step("alice publishes Core and an invitation") as entry:
            alice_core = _session(alice_http, "Alice", TEAM, app_name=_CORE_APP)
            # create_team announced Core before any setup, and nothing later
            # runs explicit setup for a route that already counts as ready.
            # On R2, only explicit setup turns on public reads, so do it here
            # and announce the read URL it records.
            _cloud_setup(alice_http, alice_core, entry)
            alice_core_berth = _berth(alice_http, alice_core)
            alice_manager.publish_teammate_berth_storage_announcement(
                TEAM,
                alice_core_berth,
                provisioning.get_berth_cloud_allocation_for_berth(alice_root, alice, alice_core_berth),
            )
            _push_core(alice_http, alice_root, alice_core, alice)
            invitation = provisioning.create_invitation(
                alice_root, alice, TEAM,
                {"protocol": alice_provider.get("protocol", "s3"), "url": alice_provider["endpoint"]},
                invitee_label="Bob",
            )
            _push_core(alice_http, alice_root, alice_core, alice)

        with report.step("bob accepts the invitation"):
            bob_manager = TeamManager(bob_root, bob, _http_client=bob_http)
            acceptance = accept_and_export(bob_manager, invitation)
            bob_teammate = acceptance_record_from_courier(acceptance)["author_teammate_id"]

        with report.step("bob creates his bucket") as entry:
            bob_token = _session(bob_http, "Bob", TEAM)
            bob_berth = _allocate_berth(bob_root, bob, bob_http, bob_token, bob_cloud, entry)

        with report.step("alice completes the admission and bob imports it"):
            completion = provisioning.complete_invitation_acceptance(alice_root, alice, TEAM, acceptance)
            assert bob_manager.import_admission_package(TEAM, completion["admission_package"])

        with report.step("bob publishes his Files storage route") as entry:
            entry["report"] = anyio.run(functools.partial(
                bob_manager.reconcile_team_route, TEAM, app_name=sync.HUB_APP_NAME))
            assert entry["report"]["route"] == "ready", entry["report"]
            bob_files_route = _selected_route_id(bob_root, bob, bob_teammate, bob_berth)
            entry["announcement_id"] = bob_files_route
            assert bob_files_route, "Bob's own Core has no Files route for him"

        alice_files = tmp_path / "alice-files"
        bob_files = tmp_path / "bob-files"
        alice_checkout = tmp_path / "alice-checkout"
        bob_checkout = tmp_path / "bob-checkout"
        files.init_files(alice_files, alice)
        files.init_files(bob_files, bob)

        bob_pushes_before = len(_hub_log_lines(bob_root, NTFY_PUSH_LINE))

        with report.step("alice publishes a Files change"):
            monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(tmp_path / "alice-files.toml"))
            alice_login = anyio.run(functools.partial(sync.login_team, alice_files, TEAM, alice, _http_client=alice_http, pin_reader=lambda _: ""))
            alice_context = files.materialization_context_from_session_info(alice_login.session_info)
            alice_signer = anyio.run(functools.partial(sync.commit_signer, TEAM, alice_port, _http_client=alice_http))
            files.create_niche(alice_files, alice, alice_context, "docs", signer=alice_signer)
            files.add_checkout(alice_files, alice, alice_context, "docs", alice_checkout)
            from_alice = "written by alice\n"
            (alice_checkout / "alice.txt").write_text(from_alice)
            files.publish(alice_files, alice, alice_context, "docs", alice_checkout,
                          message="alice's note", signer=alice_signer)
            anyio.run(functools.partial(sync.push_via_hub, alice_files, alice, TEAM, "docs", _http_client=alice_http))

        if ntfy_url:
            with report.step("bob's Hub hears alice's push through ntfy") as entry:
                entry["log_lines"] = _wait_for_ntfy_push(bob_root, bob_pushes_before)
                assert entry["log_lines"], "no ntfy push reached Bob's Hub"

        with report.step("bob reads alice's change"):
            monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(tmp_path / "bob-files.toml"))
            bob_login = anyio.run(functools.partial(sync.login_team, bob_files, TEAM, bob, _http_client=bob_http, pin_reader=lambda _: ""))
            bob_context = files.materialization_context_from_session_info(bob_login.session_info)
            # Bob must integrate Alice's Core authority events before his Hub
            # can authorize Alice's signed Files history.
            _push_core(alice_http, alice_root, alice_core, alice)
            anyio.run(bob_manager.fetch_teammate_core, TEAM, team["teammate_id_hex"])
            outcomes = bob_manager.integrate_core_sources(TEAM)
            assert [o["outcome"] for o in outcomes] == ["integrated"], outcomes
            anyio.run(functools.partial(sync.fetch_via_hub, bob_files, bob, TEAM, "docs", team["teammate_id_hex"], _http_client=bob_http))
            files.add_checkout(bob_files, bob, bob_context, "docs", bob_checkout)
            anyio.run(functools.partial(sync.merge_via_hub, bob_files, bob, TEAM, "docs", team["teammate_id_hex"], hub_port=bob_port, _http_client=bob_http))
            assert (bob_checkout / "alice.txt").read_text() == from_alice

        with report.step("alice goes offline"):
            _stop(alice_process, alice_http)

        with report.step("bob's Hub prepares his sender-key distribution") as entry:
            # A Hub reconciles runtime state on its first watcher pass, which
            # runs promptly after startup; the interval is an hour otherwise.
            _stop(bob_process, bob_http)
            bob_process, bob_http = _start_hub(bob_root, bob_port)
            bob_manager = TeamManager(bob_root, bob, _http_client=bob_http)
            delivered = _wait_until(lambda: _device_local_rows(
                bob_root, bob, "SELECT target_device_key_id FROM redistribution_delivery"))
            entry["deliveries"] = [row[0].hex() for row in delivered]
            assert delivered, "Bob's Hub uploaded no sender-key distribution"

        with report.step("bob publishes a Files change and his Core"):
            bob_signer = anyio.run(functools.partial(sync.commit_signer, TEAM, bob_port, _http_client=bob_http))
            from_bob = "written by bob\n"
            (bob_checkout / "bob.txt").write_text(from_bob)
            files.publish(bob_files, bob, bob_context, "docs", bob_checkout,
                          message="bob's note", signer=bob_signer)
            anyio.run(functools.partial(sync.push_via_hub, bob_files, bob, TEAM, "docs", _http_client=bob_http))
            bob_core = _session(bob_http, "Bob", TEAM, app_name=_CORE_APP)
            _push_core(bob_http, bob_root, bob_core, bob)

        with report.step("alice comes back and her Hub picks up bob's sender key") as entry:
            alice_process, alice_http = _start_hub(alice_root, alice_port)
            alice_manager = TeamManager(alice_root, alice, _http_client=alice_http)
            _private, bob_device_public = provisioning.get_current_team_device_key(bob_root, bob, TEAM)
            bob_device_key_id = provisioning.key_id_from_public(bob_device_public)
            held = _wait_until(lambda: _device_local_rows(
                alice_root, alice,
                "SELECT chain_id FROM peer_sender_key WHERE sender_device_key_id = ?",
                (bob_device_key_id,),
            ))
            entry["bob_chains_held_by_alice"] = [row[0].hex() for row in held]
            assert held, "Alice's Hub did not receive Bob's sender key"

        with report.step("alice fetches and integrates bob's Core") as entry:
            anyio.run(alice_manager.fetch_teammate_core, TEAM, bob_teammate)
            outcomes = alice_manager.integrate_core_sources(TEAM)
            assert outcomes and all(o["outcome"] == "integrated" for o in outcomes), outcomes
            entry["alice_selects"] = _selected_route_id(alice_root, alice, bob_teammate, bob_berth)
            assert entry["alice_selects"] == bob_files_route, (
                f"Alice selects {entry['alice_selects']} for Bob's Files berth, "
                f"but Bob published {bob_files_route}"
            )

        with report.step("alice reads bob's change and her Hub accepts his signed commit") as entry:
            monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(tmp_path / "alice-files.toml"))
            anyio.run(functools.partial(sync.fetch_via_hub, alice_files, alice, TEAM, "docs", bob_teammate, _http_client=alice_http))
            anyio.run(functools.partial(sync.merge_via_hub, alice_files, alice, TEAM, "docs", bob_teammate, hub_port=alice_port, _http_client=alice_http))
            assert (alice_checkout / "bob.txt").read_text() == from_bob
            git_dir = files._niche_git_dir(alice_files, alice_context, "docs")
            head = subprocess.run(
                ["git", "--git-dir", str(git_dir), "rev-parse", "HEAD"],
                check=True, capture_output=True, text=True,
            ).stdout.strip()
            verify = sync.hub_verifier(sync.cached_session_token(TEAM), alice_port, _http_client=alice_http)
            verdicts = anyio.run(verify, git_dir, head)["commits"]
            entry["verdicts"] = {v["commit"][:12]: v["result"] for v in verdicts}
            assert verdicts and {v["result"] for v in verdicts} == {"authorized"}, verdicts
    finally:
        print(json.dumps(report.steps, indent=2))
        _stop(alice_process, alice_http)
        _stop(bob_process, bob_http)
