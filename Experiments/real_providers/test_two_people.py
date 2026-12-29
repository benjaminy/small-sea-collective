"""Two people, each on their own storage account.

Alice invites Bob; then each publishes a Files change that the other reads.
Then Alice links a second device, which publishes a change Bob reads.
In the bob-online run, Bob learns about the second device before it publishes;
in the bob-offline run, Bob is away from before the link until the second
device has published everything, and Alice's first device is offline when he
returns, so the second device's sender-key distribution must introduce it.
Finally, with everyone online, Bob links a second device too, and the two
second devices each read a change the other published.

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

A section can instead name a Google Drive or Dropbox section, as the other
tests in this directory describe them, which holds the OAuth credentials.
To keep the [alice] and [bob] sections for another run, give the sections
other names and name them in SMALL_SEA_PEOPLE (Alice's first):

    [alice_drive]
    provider = "gdrive"

    [bob_dropbox]
    provider = "dropbox"

    SMALL_SEA_PEOPLE=alice_drive,bob_dropbox

A second device signs in with the same OAuth credentials unless the
person's section names another provider section for it, holding a refresh
token from a second sign-in to the same app:

    [alice_drive]
    provider = "gdrive"
    second_device = "gdrive_laptop"   # a section with its own refresh_token;
                                      # other values come from [gdrive]

Without an [ntfy] section, the Hubs use a local ntfy server in Docker.

Keep that file outside the repository or under Scratch/, which Git ignores.
Each run creates two new buckets and does not delete them.
The test writes report.json, one entry per step, to its temporary directory
and prints it, so a failing run shows which operation failed and what the
provider said. Each step records its duration and the provider calls the
Hubs logged during it ("provider call: ..." lines, timed by the Hub), and
a summary totals the calls by Hub, operation and kind of object.
"""

import functools
import json
import os
import pathlib
import re
import sqlite3
import subprocess
import sys
import time
import tomllib
import traceback
from contextlib import contextmanager
from datetime import datetime

import anyio
import pytest
import sqlalchemy
import httpx
import small_sea_manager.provisioning as provisioning
from small_sea_manager.manager import TeamManager, _CORE_APP
from ssc_files import files, sync
from small_sea_manager.manager import create_identity_join_request, bootstrap_existing_identity
from test_support import (
    accept_and_export,
    acceptance_record_from_courier,
    minio_server_gen,
    ntfy_server,  # noqa: F401  (pytest fixture, started on demand)
    reserve_ports,
    upload_invitations,
)


TEAM = "ProjectX"
CONFIG_ENV = "SMALL_SEA_REAL_PROVIDERS"
PEOPLE_ENV = "SMALL_SEA_PEOPLE"
NTFY_PUSH_LINE = "ntfy push received"


def _providers(minio_server_gen, request):
    path = os.environ.get(CONFIG_ENV)
    config = tomllib.loads(pathlib.Path(path).read_text()) if path else {}
    ntfy_url = config.get("ntfy", {}).get("url")
    if not ntfy_url:
        # Started only when needed, so a configured ntfy server doesn't need Docker.
        ntfy_url = request.getfixturevalue("ntfy_server")["url"]
    if not path:
        return minio_server_gen(), minio_server_gen(), ntfy_url
    alice, bob = os.environ.get(PEOPLE_ENV, "alice,bob").split(",")
    return _provider(config, alice), _provider(config, bob), ntfy_url


#: The URL the Manager records for an OAuth account; the adapters don't use it.
OAUTH_PROVIDER_URLS = {
    "gdrive": "https://www.googleapis.com/drive/v3",
    "dropbox": "https://api.dropboxapi.com/2",
}


def _provider(config, person):
    section = config[person]
    if "provider" not in section:
        return section
    name = section["provider"]
    provider = {**config[name], "protocol": name, "endpoint": OAUTH_PROVIDER_URLS[name]}
    # The second device's section need give only what differs, such as its refresh token.
    second = {}
    if "second_device" in section:
        if section["second_device"] not in config:
            raise ValueError(f"[{person}] names second_device = {section['second_device']!r}, "
                             f"but the providers file has no such section")
        second = config[section["second_device"]]
    provider["second_device_credentials"] = {**config[name], **second}
    return provider


def _connect_second_device(manager, account_id, provider):
    """Give a person's second device its own credentials for their account."""
    if _indexed(provider):
        # The account row, with its client ID, came over in NoteToSelf.
        credentials = provider["second_device_credentials"]
        manager.connect_cloud_storage_credentials(
            account_id, client_secret=credentials.get("client_secret"),
            refresh_token=credentials.get("refresh_token"),
            access_token=credentials.get("access_token"))
    elif provider.get("protocol") == "r2":
        manager.connect_cloud_storage_credentials(account_id, access_token=provider["api_token"])
    else:
        manager.connect_cloud_storage_credentials(
            account_id, access_key=provider["access_key"], secret_key=provider["secret_key"])


def _indexed(provider):
    return provider.get("protocol") in OAUTH_PROVIDER_URLS


class Report:
    def __init__(self, path):
        self.path = path
        self.steps = []

    @contextmanager
    def step(self, name):
        entry = {"step": name}
        self.steps.append(entry)
        # Wall-clock bounds, at the Hub log's one-second resolution, so
        # provider calls can be attributed to the step they happened in.
        entry["_started"] = datetime.now().replace(microsecond=0)
        started = time.monotonic()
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
            entry["seconds"] = round(time.monotonic() - started, 1)
            entry["_ended"] = datetime.now().replace(microsecond=0)
            self.write()

    def write(self):
        self.path.write_text(json.dumps(self.public_steps(), indent=2))

    def public_steps(self):
        return [{k: v for k, v in entry.items() if not k.startswith("_")} for entry in self.steps]

    def attribute_provider_calls(self, hubs):
        """Add each step's provider calls, and a summary per Hub, from the Hubs' logs.

        `hubs` maps a name to its installation root. A call belongs to the
        first step whose bounds hold its log time; calls between steps belong
        to none. The log and the bounds have one-second resolution, so a call
        logged in the second one step ends and the next begins goes to the
        earlier step, which may be the wrong one, but it is counted once.
        """
        calls = [(name, *call) for name, root in hubs.items() for call in _provider_calls(root)]
        by_step = {}
        for call in calls:
            entry = next((e for e in self.steps
                          if "_started" in e and e["_started"] <= call[1] <= e["_ended"]), None)
            if entry is not None:
                by_step.setdefault(id(entry), []).append(call)
        for entry in self.steps:
            mine = by_step.get(id(entry))
            if mine:
                entry["provider_seconds"] = round(sum(c[4] for c in mine), 1)
                entry["provider_calls"] = _summarize(mine)
        self.summary = {"provider_calls": _summarize(calls),
                        "total_seconds": round(sum(e.get("seconds", 0) for e in self.steps), 1)}
        self.path.write_text(json.dumps({"steps": self.public_steps(), "summary": self.summary}, indent=2))


PROVIDER_CALL = re.compile(
    r"^(?P<at>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \[DEBUG\] small_sea_hub\.provider_timing: "
    r"provider call: (?P<who>.+) (?P<op>\S+) (?P<path>\S+) (?P<s>\d+\.\d+) s (?P<outcome>ok|failed)$")


def _provider_calls(root):
    """(log time, "who op", path kind, seconds, ok) for each provider call in a Hub's log."""
    log = pathlib.Path(root) / "Logging" / "small_sea_hub.log"
    if not log.exists():
        return []
    calls = []
    for line in log.read_text().splitlines():
        m = PROVIDER_CALL.match(line)
        if m:
            calls.append((datetime.strptime(m["at"], "%Y-%m-%d %H:%M:%S"), f"{m['who']} {m['op']}",
                          _path_kind(m["path"]), float(m["s"]), m["outcome"] == "ok"))
    return calls


def _path_kind(path):
    """Group object names: every link is L-*.yaml and every bundle B-*.bundle."""
    name = path.rsplit("/", 1)[-1]
    if name.startswith("L-"):
        return "link"
    if name.startswith("B-"):
        return "bundle"
    return path.split("/", 1)[0] + "/*" if "/" in path else path


def _summarize(calls):
    """Count, total and slowest seconds for each (Hub, operation, path kind)."""
    groups = {}
    for hub, _at, op, kind, seconds, ok in calls:
        g = groups.setdefault(f"{hub}: {op} {kind}", {"count": 0, "failed": 0, "seconds": 0.0, "slowest": 0.0})
        g["count"] += 1
        g["failed"] += 0 if ok else 1
        g["seconds"] += seconds
        g["slowest"] = max(g["slowest"], seconds)
    return {k: {**g, "seconds": round(g["seconds"], 2), "slowest": round(g["slowest"], 2)}
            for k, g in sorted(groups.items(), key=lambda kv: -kv[1]["seconds"])}


def _ensure_dir(path):
    path = pathlib.Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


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
        # Kept so a Hub's 500 can be traced; appended across restarts.
        stderr=open(_ensure_dir(root) / "hub-stderr.log", "ab"),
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
    if _indexed(provider):
        return provisioning.add_cloud_storage(
            root,
            participant,
            protocol=provider["protocol"],
            url=provider["endpoint"],
            client_id=provider.get("client_id"),
            client_secret=provider.get("client_secret"),
            refresh_token=provider.get("refresh_token"),
            access_token=provider.get("access_token"),
        )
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


def _allocate_berth(root, participant, nickname, client, token, cloud, entry):
    berth = _berth(client, token)
    provisioning.get_workhorse_signing_key(root, participant, berth)
    # Let the Manager pick the bucket name: team members share the berth ID,
    # and S3 bucket names can be global across accounts.
    try:
        allocation = provisioning.add_berth_cloud_allocation_by_berth_id(root, participant, berth, cloud)
    except provisioning.DriveIdsRequired:
        # As the Manager does: Drive generates the folder's and index's IDs,
        # through the Hub, before the allocation is written.
        manager_token = _session(client, nickname, TEAM, app_name=_CORE_APP)
        response = client.post(f"/manager/cloud_storage/{cloud}/drive_ids",
                               headers={"Authorization": f"Bearer {manager_token}"})
        response.raise_for_status()
        allocation = provisioning.add_berth_cloud_allocation_by_berth_id(
            root, participant, berth, cloud, drive_ids={"cloud_storage_id": cloud, **response.json()})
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


def _ntfy_push_line(berth_id_hex):
    return f"{NTFY_PUSH_LINE} on ss-{berth_id_hex}"


def _wait_for_ntfy_push(root, berth_id_hex, before):
    return _wait_until(lambda: _hub_log_lines(root, _ntfy_push_line(berth_id_hex))[before:])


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


@pytest.mark.parametrize("bob_offline", [
    pytest.param(False, id="bob-online"),
    pytest.param(True, id="bob-offline"),
])
def test_two_people_on_their_own_storage(tmp_path, minio_server_gen, monkeypatch, request, bob_offline):
    report = Report(tmp_path / "report.json")
    alice_provider, bob_provider, ntfy_url = _providers(minio_server_gen, request)
    alice_root = tmp_path / "alice-home"
    bob_root = tmp_path / "bob-home"
    alice_port, bob_port, alice2_port, bob2_port = reserve_ports([None, None, None, None])
    alice2_root = tmp_path / "alice-second-device"
    bob2_root = tmp_path / "bob-second-device"
    alice2_process = alice2_http = None
    bob2_process = bob2_http = None

    alice = provisioning.create_new_participant(alice_root, "Alice")
    bob = provisioning.create_new_participant(bob_root, "Bob")
    for root, participant in ((alice_root, alice), (bob_root, bob)):
        provisioning.register_app_for_participant(root, participant, sync.HUB_APP_NAME)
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
            alice_berth = _allocate_berth(alice_root, alice, "Alice", alice_http, alice_token, alice_cloud, entry)
            alice_manager = TeamManager(alice_root, alice, _http_client=alice_http)
            alice_manager.publish_teammate_berth_storage_announcement(
                TEAM,
                alice_berth,
                provisioning.get_berth_cloud_allocation_for_berth(alice_root, alice, alice_berth),
            )

        with report.step("alice publishes Core and an invitation") as entry:
            # create_team is local; this sets up Alice's Core storage and then
            # announces it, read URL included.
            entry["report"] = anyio.run(alice_manager.reconcile_team_route, TEAM)
            assert entry["report"]["route"] == "ready", entry["report"]
            alice_core = _session(alice_http, "Alice", TEAM, app_name=_CORE_APP)
            _push_core(alice_http, alice_root, alice_core, alice)
            invitation = provisioning.create_invitation(
                alice_root, alice, TEAM,
                {"protocol": alice_provider.get("protocol", "s3"), "url": alice_provider["endpoint"]},
                invitee_label="Bob",
            )
            _push_core(alice_http, alice_root, alice_core, alice)
            upload_invitations(alice_http, alice_root, alice, TEAM)

        with report.step("bob accepts the invitation"):
            bob_manager = TeamManager(bob_root, bob, _http_client=bob_http)
            acceptance = accept_and_export(bob_manager, invitation)
            bob_teammate = acceptance_record_from_courier(acceptance)["author_teammate_id"]

        with report.step("bob creates his bucket") as entry:
            bob_token = _session(bob_http, "Bob", TEAM)
            bob_berth = _allocate_berth(bob_root, bob, "Bob", bob_http, bob_token, bob_cloud, entry)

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
            # Counted just before the push, and only on the Files berth's topic,
            # so an earlier push, such as a Core change, doesn't count.
            bob_pushes_before = len(_hub_log_lines(bob_root, _ntfy_push_line(alice_berth)))
            anyio.run(functools.partial(sync.push_via_hub, alice_files, alice, TEAM, "docs", _http_client=alice_http))

        with report.step("bob's Hub hears alice's push through ntfy") as entry:
            entry["log_lines"] = _wait_for_ntfy_push(bob_root, alice_berth, bob_pushes_before)
            assert entry["log_lines"], "no ntfy push reached Bob's Hub"

        with report.step("bob reads alice's change"):
            monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(tmp_path / "bob-files.toml"))
            bob_login = anyio.run(functools.partial(sync.login_team, bob_files, TEAM, bob, _http_client=bob_http, pin_reader=lambda _: ""))
            bob_context = files.materialization_context_from_session_info(bob_login.session_info)
            # Bob must integrate Alice's Core authority events before his Hub
            # can authorize Alice's signed Files history.
            _push_core(alice_http, alice_root, alice_core, alice)
            assert _wait_until(lambda: _device_local_rows(
                alice_root, alice, "SELECT 1 FROM redistribution_delivery")), "Alice's Hub left Bob no sender key"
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

        # ---- Alice's second device ----

        def bob_learns_about_second_device():
            with report.step("bob learns about alice's second device") as entry:
                _private, alice2_device_public = provisioning.get_current_team_device_key(alice2_root, alice, TEAM)
                alice2_device_key_id_hex = provisioning.key_id_from_public(alice2_device_public).hex()
                # In the bob-offline run, Alice's Core ends in links under the
                # second device's sender key, which Bob's Hub has not fetched:
                # it fetches only from devices Bob trusts. The failed read names
                # the device, and Bob's Manager fetches its distribution, which
                # introduces the device, then reads again.
                anyio.run(bob_manager.fetch_teammate_core, TEAM, team["teammate_id_hex"])
                outcomes = bob_manager.integrate_core_sources(TEAM)
                entry["core_outcomes"] = [o["outcome"] for o in outcomes]
                entry["second_device_key_id"] = alice2_device_key_id_hex
                trusted_by_bob = provisioning.get_current_recipient_device_keys_by_teammate(bob_root, bob, TEAM)
                assert alice2_device_public in trusted_by_bob.get(bytes.fromhex(team["teammate_id_hex"]), []), (
                    "Bob does not trust the second device's team-device key")

        if bob_offline:
            with report.step("bob goes offline"):
                _stop(bob_process, bob_http)

        with report.step("alice's second device joins her identity"):
            alice2_process, alice2_http = _start_hub(alice2_root, alice2_port)
            join = create_identity_join_request(alice2_root, device_label="alice-laptop")
            welcome = anyio.run(
                alice_manager.authorize_identity_join, join["join_request_artifact"], join["auth_string"])
            anyio.run(functools.partial(
                bootstrap_existing_identity, alice2_root, welcome["welcome_bundle"], _http_client=alice2_http))

        with report.step("alice's second device connects her storage credentials"):
            alice2_manager = TeamManager(alice2_root, alice, _http_client=alice2_http)
            [account] = alice2_manager.list_cloud_storage()
            _connect_second_device(alice2_manager, account["id"], alice_provider)

        with report.step("alice's second device joins the team") as entry:
            anyio.run(alice2_manager.refresh_note_to_self)
            prepared = alice2_manager.prepare_linked_device_team_join(TEAM)
            created = alice_manager.create_linked_device_bootstrap(TEAM, prepared["join_request_bundle"])
            alice2_manager.finalize_linked_device_bootstrap(TEAM, created["bootstrap_bundle"])

        with report.step("alice's first device publishes Core with the second device's link"):
            # Authorizing the second device signed its link into this Core;
            # publishing it now, before the second device publishes anything,
            # lets Bob learn about the device while he can still read the Core.
            alice_core = _session(alice_http, "Alice", TEAM, app_name=_CORE_APP)
            _push_core(alice_http, alice_root, alice_core, alice)

        if not bob_offline:
            bob_learns_about_second_device()

        with report.step("alice's second device prepares its routes") as entry:
            for app_name in (_CORE_APP, sync.HUB_APP_NAME):
                report_ = anyio.run(functools.partial(
                    alice2_manager.reconcile_team_route, TEAM, app_name=app_name))
                entry[f"route_{app_name}"] = report_
                assert report_["route"] == "ready", report_

        with report.step("alice's second device's Hub prepares her sender-key distribution") as entry:
            # As for Bob above: a restart runs the first watcher pass promptly.
            _stop(alice2_process, alice2_http)
            alice2_process, alice2_http = _start_hub(alice2_root, alice2_port)
            alice2_manager = TeamManager(alice2_root, alice, _http_client=alice2_http)
            _private, bob_device_public = provisioning.get_current_team_device_key(bob_root, bob, TEAM)
            bob_device_key_id = provisioning.key_id_from_public(bob_device_public)
            _wait_until(lambda: _device_local_rows(
                alice2_root, alice, "SELECT 1 FROM redistribution_delivery WHERE target_device_key_id = ?",
                (bob_device_key_id,)))
            delivered = _device_local_rows(
                alice2_root, alice, "SELECT target_device_key_id FROM redistribution_delivery")
            entry["deliveries"] = [row[0].hex() for row in delivered]
            assert bob_device_key_id in [row[0] for row in delivered], (
                "Alice's second device uploaded no sender-key distribution for Bob's device")

        with report.step("alice's second device publishes Core"):
            # Only after the distributions: a distribution hands over the chain
            # at its current position, so a link encrypted earlier is one Bob
            # could never decrypt.
            alice2_core = _session(alice2_http, "Alice", TEAM, app_name=_CORE_APP)
            _push_core(alice2_http, alice2_root, alice2_core, alice)

        alice2_files = tmp_path / "alice2-files"
        alice2_checkout = tmp_path / "alice2-checkout"

        with report.step("alice's second device publishes a Files change"):
            monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(tmp_path / "alice2-files.toml"))
            files.init_files(alice2_files, alice)
            alice2_login = anyio.run(functools.partial(
                sync.login_team, alice2_files, TEAM, alice, _http_client=alice2_http, pin_reader=lambda _: ""))
            alice2_context = files.materialization_context_from_session_info(alice2_login.session_info)
            anyio.run(functools.partial(
                sync.fetch_self_via_hub, alice2_files, alice, TEAM, "docs", _http_client=alice2_http))
            files.add_checkout(alice2_files, alice, alice2_context, "docs", alice2_checkout)
            anyio.run(functools.partial(
                sync.merge_self, alice2_files, alice, TEAM, "docs", hub_port=alice2_port, _http_client=alice2_http))
            # Alice's first device merged Bob's change but never pushed it, so
            # her own storage holds only her note.
            assert (alice2_checkout / "alice.txt").read_text() == from_alice
            alice2_signer = anyio.run(functools.partial(
                sync.commit_signer, TEAM, alice2_port, _http_client=alice2_http))
            from_alice2 = "written on alice's second device\n"
            (alice2_checkout / "alice2.txt").write_text(from_alice2)
            files.publish(alice2_files, alice, alice2_context, "docs", alice2_checkout,
                          message="alice's second device", signer=alice2_signer)
            anyio.run(functools.partial(
                sync.push_via_hub, alice2_files, alice, TEAM, "docs", _http_client=alice2_http))
            # As for Alice's first device: signing the Files commit recorded the
            # second device's key delegation, which Bob needs from Core.
            _push_core(alice2_http, alice2_root, alice2_core, alice)

        if bob_offline:
            with report.step("alice's first device goes offline"):
                _stop(alice_process, alice_http)
                alice_process = None
            with report.step("bob comes back"):
                bob_process, bob_http = _start_hub(bob_root, bob_port)
                bob_manager = TeamManager(bob_root, bob, _http_client=bob_http)
            bob_learns_about_second_device()

        with report.step("bob's Hub picks up the sender key of alice's second device") as entry:
            monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(tmp_path / "bob-files.toml"))
            _stop(bob_process, bob_http)
            bob_process, bob_http = _start_hub(bob_root, bob_port)
            bob_manager = TeamManager(bob_root, bob, _http_client=bob_http)
            _private, alice2_device_public = provisioning.get_current_team_device_key(alice2_root, alice, TEAM)
            alice2_device_key_id = provisioning.key_id_from_public(alice2_device_public)
            held = _wait_until(lambda: _device_local_rows(
                bob_root, bob,
                "SELECT chain_id FROM peer_sender_key WHERE sender_device_key_id = ?",
                (alice2_device_key_id,),
            ))
            entry["chains_held_by_bob"] = [row[0].hex() for row in held]
            assert held, "Bob's Hub did not receive the sender key of Alice's second device"

        with report.step("bob reads the change from alice's second device") as entry:
            anyio.run(bob_manager.fetch_teammate_core, TEAM, team["teammate_id_hex"])
            outcomes = bob_manager.integrate_core_sources(TEAM)
            entry["core_outcomes"] = [o["outcome"] for o in outcomes]
            anyio.run(functools.partial(
                sync.fetch_via_hub, bob_files, bob, TEAM, "docs", team["teammate_id_hex"], _http_client=bob_http))
            anyio.run(functools.partial(
                sync.merge_via_hub, bob_files, bob, TEAM, "docs", team["teammate_id_hex"],
                hub_port=bob_port, _http_client=bob_http))
            assert (bob_checkout / "alice2.txt").read_text() == from_alice2

        # ---- Bob's second device ----
        # Each person's devices write into one bucket, so a reader walks links
        # from both of that person's devices and needs both their sender keys.

        if alice_process is None:
            with report.step("alice's first device comes back"):
                alice_process, alice_http = _start_hub(alice_root, alice_port)
                alice_manager = TeamManager(alice_root, alice, _http_client=alice_http)

        with report.step("bob's second device joins his identity"):
            bob2_process, bob2_http = _start_hub(bob2_root, bob2_port)
            join = create_identity_join_request(bob2_root, device_label="bob-laptop")
            welcome = anyio.run(
                bob_manager.authorize_identity_join, join["join_request_artifact"], join["auth_string"])
            anyio.run(functools.partial(
                bootstrap_existing_identity, bob2_root, welcome["welcome_bundle"], _http_client=bob2_http))

        with report.step("bob's second device connects his storage credentials"):
            bob2_manager = TeamManager(bob2_root, bob, _http_client=bob2_http)
            [account] = bob2_manager.list_cloud_storage()
            _connect_second_device(bob2_manager, account["id"], bob_provider)

        with report.step("bob's second device joins the team"):
            anyio.run(bob2_manager.refresh_note_to_self)
            prepared = bob2_manager.prepare_linked_device_team_join(TEAM)
            created = bob_manager.create_linked_device_bootstrap(TEAM, prepared["join_request_bundle"])
            bob2_manager.finalize_linked_device_bootstrap(TEAM, created["bootstrap_bundle"])

        with report.step("bob's first device publishes Core with the second device's link"):
            bob_core = _session(bob_http, "Bob", TEAM, app_name=_CORE_APP)
            _push_core(bob_http, bob_root, bob_core, bob)

        with report.step("bob's second device prepares its routes") as entry:
            for app_name in (_CORE_APP, sync.HUB_APP_NAME):
                report_ = anyio.run(functools.partial(
                    bob2_manager.reconcile_team_route, TEAM, app_name=app_name))
                entry[f"route_{app_name}"] = report_
                assert report_["route"] == "ready", report_

        def device_key_id(root, participant):
            _private, public = provisioning.get_current_team_device_key(root, participant, TEAM)
            return public, provisioning.key_id_from_public(public)

        alice_key = device_key_id(alice_root, alice)
        alice2_key = device_key_id(alice2_root, alice)
        bob_key = device_key_id(bob_root, bob)
        bob2_key = device_key_id(bob2_root, bob)

        def delivered(root, participant, target):
            return _device_local_rows(
                root, participant, "SELECT 1 FROM redistribution_delivery WHERE target_device_key_id = ?",
                (target[1],))

        def holds(root, participant, sender):
            return _device_local_rows(
                root, participant, "SELECT 1 FROM peer_sender_key WHERE sender_device_key_id = ?",
                (sender[1],))

        def wait_for_all(entry, needed, probe):
            for label, (root, participant, key) in needed.items():
                entry[label] = bool(_wait_until(lambda: probe(root, participant, key)))
            assert all(entry[label] for label in needed), entry

        with report.step("bob's second device's Hub prepares his sender-key distributions") as entry:
            # As above: a restart runs the first watcher pass promptly.
            _stop(bob2_process, bob2_http)
            bob2_process, bob2_http = _start_hub(bob2_root, bob2_port)
            bob2_manager = TeamManager(bob2_root, bob, _http_client=bob2_http)
            wait_for_all(entry, {
                "bob2 -> alice": (bob2_root, bob, alice_key),
                "bob2 -> alice2": (bob2_root, bob, alice2_key),
            }, delivered)

        with report.step("bob's second device publishes Core"):
            # Only after the distributions, as for Alice's second device. This
            # Core carries the device's prekey bundle, which Alice's devices
            # need before they can send it their sender keys.
            bob2_core = _session(bob2_http, "Bob", TEAM, app_name=_CORE_APP)
            _push_core(bob2_http, bob2_root, bob2_core, bob)

        with report.step("alice's devices learn about bob's second device") as entry:
            for name, manager, root in (("first", alice_manager, alice_root), ("second", alice2_manager, alice2_root)):
                anyio.run(manager.fetch_teammate_core, TEAM, bob_teammate)
                outcomes = manager.integrate_core_sources(TEAM)
                entry[f"core_outcomes_{name}"] = [o["outcome"] for o in outcomes]
                trusted = provisioning.get_current_recipient_device_keys_by_teammate(root, alice, TEAM)
                assert bob2_key[0] in trusted.get(bytes.fromhex(bob_teammate), []), (
                    f"Alice's {name} device does not trust Bob's second device")

        with report.step("alice's devices' Hubs prepare distributions for bob's second device") as entry:
            _stop(alice_process, alice_http)
            alice_process, alice_http = _start_hub(alice_root, alice_port)
            alice_manager = TeamManager(alice_root, alice, _http_client=alice_http)
            _stop(alice2_process, alice2_http)
            alice2_process, alice2_http = _start_hub(alice2_root, alice2_port)
            alice2_manager = TeamManager(alice2_root, alice, _http_client=alice2_http)
            wait_for_all(entry, {
                "alice -> bob2": (alice_root, alice, bob2_key),
                "alice2 -> bob2": (alice2_root, alice, bob2_key),
                "bob -> alice2": (bob_root, bob, alice2_key),
            }, delivered)

        bob2_files = tmp_path / "bob2-files"
        bob2_checkout = tmp_path / "bob2-checkout"

        with report.step("bob's second device publishes a Files change"):
            monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(tmp_path / "bob2-files.toml"))
            files.init_files(bob2_files, bob)
            bob2_login = anyio.run(functools.partial(
                sync.login_team, bob2_files, TEAM, bob, _http_client=bob2_http, pin_reader=lambda _: ""))
            bob2_context = files.materialization_context_from_session_info(bob2_login.session_info)
            anyio.run(functools.partial(
                sync.fetch_self_via_hub, bob2_files, bob, TEAM, "docs", _http_client=bob2_http))
            files.add_checkout(bob2_files, bob, bob2_context, "docs", bob2_checkout)
            anyio.run(functools.partial(
                sync.merge_self, bob2_files, bob, TEAM, "docs", hub_port=bob2_port, _http_client=bob2_http))
            assert (bob2_checkout / "bob.txt").read_text() == from_bob
            bob2_signer = anyio.run(functools.partial(
                sync.commit_signer, TEAM, bob2_port, _http_client=bob2_http))
            from_bob2 = "written on bob's second device\n"
            (bob2_checkout / "bob2.txt").write_text(from_bob2)
            files.publish(bob2_files, bob, bob2_context, "docs", bob2_checkout,
                          message="bob's second device", signer=bob2_signer)
            anyio.run(functools.partial(
                sync.push_via_hub, bob2_files, bob, TEAM, "docs", _http_client=bob2_http))
            _push_core(bob2_http, bob2_root, bob2_core, bob)

        with report.step("the second devices pick up each other's sender keys") as entry:
            _stop(alice2_process, alice2_http)
            alice2_process, alice2_http = _start_hub(alice2_root, alice2_port)
            alice2_manager = TeamManager(alice2_root, alice, _http_client=alice2_http)
            _stop(bob2_process, bob2_http)
            bob2_process, bob2_http = _start_hub(bob2_root, bob2_port)
            bob2_manager = TeamManager(bob2_root, bob, _http_client=bob2_http)
            wait_for_all(entry, {
                "alice2 holds bob": (alice2_root, alice, bob_key),
                "alice2 holds bob2": (alice2_root, alice, bob2_key),
                "bob2 holds alice": (bob2_root, bob, alice_key),
                "bob2 holds alice2": (bob2_root, bob, alice2_key),
            }, holds)

        with report.step("alice's second device reads the change from bob's second device") as entry:
            monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(tmp_path / "alice2-files.toml"))
            anyio.run(alice2_manager.fetch_teammate_core, TEAM, bob_teammate)
            entry["core_outcomes"] = [o["outcome"] for o in alice2_manager.integrate_core_sources(TEAM)]
            anyio.run(functools.partial(
                sync.fetch_via_hub, alice2_files, alice, TEAM, "docs", bob_teammate, _http_client=alice2_http))
            anyio.run(functools.partial(
                sync.merge_via_hub, alice2_files, alice, TEAM, "docs", bob_teammate,
                hub_port=alice2_port, _http_client=alice2_http))
            assert (alice2_checkout / "bob2.txt").read_text() == from_bob2

        with report.step("bob's second device reads the change from alice's second device") as entry:
            monkeypatch.setenv("SMALL_SEA_FILES_CONFIG", str(tmp_path / "bob2-files.toml"))
            anyio.run(bob2_manager.fetch_teammate_core, TEAM, team["teammate_id_hex"])
            entry["core_outcomes"] = [o["outcome"] for o in bob2_manager.integrate_core_sources(TEAM)]
            anyio.run(functools.partial(
                sync.fetch_via_hub, bob2_files, bob, TEAM, "docs", team["teammate_id_hex"], _http_client=bob2_http))
            anyio.run(functools.partial(
                sync.merge_via_hub, bob2_files, bob, TEAM, "docs", team["teammate_id_hex"],
                hub_port=bob2_port, _http_client=bob2_http))
            assert (bob2_checkout / "alice2.txt").read_text() == from_alice2
    finally:
        report.attribute_provider_calls({
            name: root for name, root in (("alice", alice_root), ("bob", bob_root),
                                          ("alice2", alice2_root), ("bob2", bob2_root))
            if root.exists()})
        print(json.dumps({"steps": report.public_steps(), "summary": report.summary}, indent=2))
        if bob2_process is not None:
            _stop(bob2_process, bob2_http)
        if alice2_process is not None:
            _stop(alice2_process, alice2_http)
        if alice_process is not None:
            _stop(alice_process, alice_http)
        _stop(bob_process, bob_http)
