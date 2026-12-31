"""Shared test-support helpers.

Lives at the repo root so it ships in zero runtime distributions and is
importable from any package's tests via the root `pyproject.toml`'s
`pythonpath = ["."]`.
"""

import anyio
import contextlib
from functools import lru_cache
import os
import secrets
import shutil
import socket
import subprocess
import tempfile
import time

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError
from botocore.parsers import ResponseParserError
import pytest


@lru_cache(maxsize=1)
def _files_signing_key():
    directory = tempfile.mkdtemp(prefix="files-test-signing-")
    key_path = os.path.join(directory, "key")
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key_path],
                   check=True)
    with open(key_path + ".pub") as public_file:
        return key_path, public_file.read().strip()


def publish_main(repo, store, **kwargs):
    """Publish a sync Repo's main through an async store, from sync test code.

    Runs the async CodSync in its own event loop, so a caller already inside
    one must await cod_sync.protocol.CodSync itself.
    """
    import functools

    from cod_sync.protocol import CodSync
    from cod_sync.async_repo import Repo as AsyncRepo

    cod = CodSync(AsyncRepo(repo.git_dir, repo.work_tree, env=repo.env), store, verifier=kwargs.pop("verifier", None))
    return anyio.run(functools.partial(cod.publish, **kwargs))


def fetch_main(repo, store, **kwargs):
    """Fetch a store's head into a sync Repo with the async CodSync; see publish_main."""
    import functools

    from cod_sync.protocol import CodSync
    from cod_sync.async_repo import Repo as AsyncRepo

    cod = CodSync(AsyncRepo(repo.git_dir, repo.work_tree, env=repo.env), store, verifier=kwargs.pop("verifier", None))
    return anyio.run(functools.partial(cod.fetch, **kwargs))


def async_hub_client(test_client):
    """An httpx.AsyncClient that reaches the same Hub as a sync test client.

    It uses the test client's base URL, or http://testserver if that is
    empty, both to pick the transport and for its own requests. For a
    TestClient it calls the app in process, so it holds no connection and
    needs no closing.
    """
    import httpx
    from small_sea_client.client import async_transport_for

    base_url = str(test_client.base_url) or "http://testserver"
    return httpx.AsyncClient(
        transport=async_transport_for(test_client, base_url), base_url=base_url
    )


def bootstrap_on_own_hub(root_dir, welcome_bundle_b64):
    """Bootstrap a joining installation through its own Hub backend.

    The Hub's FastAPI app holds one backend at a time. Only the joining
    installation's Hub can decrypt its first fetch, because only it has the
    pending join and the key from the welcome bundle. This points the app at
    a backend for `root_dir`, then restores the previous backend.
    """
    import functools

    from fastapi.testclient import TestClient
    from small_sea_hub.backend import SmallSeaBackend
    from small_sea_hub.server import app
    from small_sea_manager.manager import bootstrap_existing_identity

    previous = getattr(app.state, "backend", None)
    app.state.backend = SmallSeaBackend(root_dir=str(root_dir), auto_approve_sessions=True)
    try:
        return anyio.run(functools.partial(
            bootstrap_existing_identity, root_dir, welcome_bundle_b64, _http_client=TestClient(app)
        ))
    finally:
        app.state.backend = previous


def local_files_signer(context):
    """Sign Files micro test commits with an on-disk SSH key.

    Test-only: its verifier approves every fetched history without asking a Hub.
    """
    from cod_sync.git import signing_git_env
    from ssc_files.files import CommitSigner

    key_path, public_key = _files_signing_key()
    env = signing_git_env(
        os.environ, program=shutil.which("ssh-keygen"), public_key=public_key,
        signing_key=key_path,
        extra_env={"GIT_AUTHOR_NAME": "Files Test", "GIT_AUTHOR_EMAIL": "files@test",
                   "GIT_COMMITTER_NAME": "Files Test", "GIT_COMMITTER_EMAIL": "files@test"},
    )
    async def approve_history(git_dir, sha):
        commits = subprocess.check_output(
            ["git", "--git-dir", str(git_dir), "rev-list", sha], text=True
        ).splitlines()
        return {
            "commits": [
                {"commit": commit, "result": "authorized", "reason": "test verifier"}
                for commit in commits
            ],
            "view_identifier": "test",
        }

    return CommitSigner(context.team_id, context.berth_id,
                        b"test-authority-view", env, approve_history)


def publish_storage_announcement_for_session(backend, session_hex) -> dict | None:
    """Publish this session's own-storage announcement.

    For NoteToSelf sessions this is a no-op (returns None) — that team
    has no shared storage to announce.

    `backend` must expose `.root_dir` and `._lookup_session(session_hex)`
    returning a `SmallSeaSession`.  Duck-typed so this module can stay
    free of hub/files imports.
    """
    import small_sea_manager.provisioning as provisioning

    ss_session = backend._lookup_session(session_hex)
    if ss_session.team_name == "NoteToSelf":
        return None
    allocation = provisioning.get_berth_cloud_allocation_for_berth(
        backend.root_dir,
        ss_session.participant_id.hex(),
        ss_session.berth_id,
    )
    assert allocation is not None
    team_id, self_teammate_id = provisioning._team_row(
        backend.root_dir,
        ss_session.participant_id.hex(),
        ss_session.team_name,
    )
    assert team_id == ss_session.team_id
    return provisioning.publish_teammate_berth_storage_announcement(
        backend.root_dir,
        ss_session.participant_id.hex(),
        ss_session.team_name,
        self_teammate_id,
        ss_session.berth_id,
        allocation,
    )


def announce_core_route(root_dir, participant_hex, team_name) -> dict | None:
    """Announce this device's Core allocation, as route preparation does after
    storage setup. create_team is local and announces nothing, and invitations
    need an announced route. Returns None when the team has no allocation."""
    import small_sea_manager.provisioning as provisioning

    state = provisioning.derive_team_join_state(root_dir, participant_hex, team_name)
    if state["allocation"] is None:
        return None
    return provisioning.publish_teammate_berth_storage_announcement(
        root_dir,
        participant_hex,
        team_name,
        state["self_in_team"],
        state["core_berth_id"],
        state["allocation"],
    )


def acceptance_record_from_courier(courier_b64: str) -> dict:
    """Decode the `admission_acceptance` record out of a courier token."""
    import base64
    import json

    import small_sea_manager.provisioning as provisioning

    payload = json.loads(base64.b64decode(courier_b64).decode())
    if payload.get("envelope") != provisioning.ACCEPTANCE_COURIER_ENVELOPE:
        return payload
    return json.loads(base64.b64decode(payload["admission_acceptance"]).decode())


def route_sidecar_from_courier(courier_b64: str) -> dict | None:
    """Decode the route attached beside the acceptance, if any."""
    import base64
    import json

    payload = json.loads(base64.b64decode(courier_b64).decode())
    return payload.get("route")


def upload_invitations(http, root, participant_hex, team_name):
    """What the inviter's Manager does after creating an invitation, for tests that push Core themselves."""
    from small_sea_manager.manager import TeamManager

    anyio.run(TeamManager(root, participant_hex, _http_client=http).upload_invitation_snapshots, team_name)


def hand_over_upload_key(from_root, from_hex, to_root, to_hex, team_name):
    """Give one device the key that another encrypts with now, as if its delivery had arrived.

    For tests about something else. A real newcomer collects a list of keys
    that the teammate's Hub leaves after the admission.
    """
    import sqlite3

    from small_sea_manager import provisioning, upload_key_delivery
    from small_sea_note_to_self import upload_keys

    key = upload_key_delivery.current_key(from_root, from_hex, team_name)
    team_id, _teammate = provisioning._team_row(to_root, to_hex, team_name)
    with contextlib.closing(sqlite3.connect(provisioning.device_local_db_path(to_root, to_hex))) as conn, conn:
        upload_keys.save_teammate_secrets(conn, team_id, [key.secret])


def link_device(root, participant_hex, team_name, device_private_key):
    """Link a device to this person as if it had asked to join, and return the certificate."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from small_sea_manager import provisioning

    public_key = Ed25519PrivateKey.from_private_bytes(device_private_key).public_key().public_bytes_raw()
    signature = provisioning.sign_device_link(
        device_private_key, *provisioning._team_row(root, participant_hex, team_name))
    return provisioning.issue_device_link_for_teammate(root, participant_hex, team_name, public_key, signature)


def replace_upload_key(root, participant_hex, team_name):
    """Make a device encrypt with a new key from now on, as a removal would."""
    import sqlite3

    from small_sea_manager import provisioning, upload_key_delivery
    from small_sea_note_to_self import upload_keys

    removals = upload_key_delivery.current_key(root, participant_hex, team_name).removals_known
    team_id, _teammate = provisioning._team_row(root, participant_hex, team_name)
    with contextlib.closing(sqlite3.connect(provisioning.device_local_db_path(root, participant_hex))) as conn, conn:
        upload_keys.start_new_key(conn, team_id, removals)


def accept_and_export(manager, token_b64: str) -> str:
    """Accept an invitation and export the courier token in one step.

    Asserts the route landed, so a test that means to exercise the happy path
    fails at the point the route went pending rather than later.
    """
    import base64
    import json

    team_name = json.loads(base64.b64decode(token_b64).decode())["team_name"]
    report = anyio.run(manager.accept_invitation, token_b64)
    assert report["route"] == "ready", report
    assert report["acceptance"] == "exportable", report
    exported = manager.export_admission_acceptance(team_name)
    assert exported["acceptance_token"] is not None, exported
    return exported["acceptance_token"]


# ---------------------------------------------------------------------------
# Local service ports and MinIO test servers
# ---------------------------------------------------------------------------

def reserve_ports(requested):
    """Bind the requested TCP ports at once and return the chosen numbers.

    Each entry is either an explicit port number or None, meaning "any free
    port".  All sockets stay bound until every port has been selected, so the
    returned ports cannot collide with each other.  They are released before
    the service binds them, so allocation against other processes is advisory:
    concurrent runs passing this check is evidence, not proof, of race freedom.

    An explicit port that is already occupied raises here, so a caller that
    insists on a fixed port fails loudly instead of silently talking to
    whatever else is listening there.
    """
    sockets = []
    try:
        for port in requested:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sockets.append(sock)
            try:
                sock.bind(("127.0.0.1", 0 if port is None else port))
            except OSError as exc:
                raise RuntimeError(f"Port {port} is not available: {exc}") from exc
        return [sock.getsockname()[1] for sock in sockets]
    finally:
        for sock in sockets:
            sock.close()


def _wait_for_minio_ready(proc, endpoint, access_key, secret_key, startup_timeout=15.0):
    """Wait for S3 readiness using credentials unique to this launch.

    A health response cannot distinguish this child from another listener
    that took the port after reservation.  An authenticated bucket listing
    rejects other MinIO instances, including concurrent test servers.
    """
    deadline = time.monotonic() + startup_timeout
    with contextlib.closing(boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name="us-east-1",
        config=BotoConfig(
            signature_version="s3v4",
            connect_timeout=0.25,
            read_timeout=0.25,
            retries={"total_max_attempts": 1},
            proxies={},
        ),
    )) as client:
        while True:
            if proc.poll() is not None:
                raise RuntimeError(f"MinIO exited early (code {proc.returncode})")
            with contextlib.suppress(BotoCoreError, ClientError, ResponseParserError):
                response = client.list_buckets()
                if "Buckets" in response:
                    return
            if time.monotonic() >= deadline:
                raise RuntimeError(f"MinIO at {endpoint} did not become ready within {startup_timeout}s")
            time.sleep(0.05)


@pytest.fixture(scope="session")
def minio_server_gen():
    """Start real MinIO servers on dynamically allocated ports.

    Imported by each package's `conftest.py`; this is the only implementation.
    Pass `port` only when a test needs a specific one.  The console port is
    always allocated separately: deriving it as `port + 1` collides with the
    next server's API port.
    """
    servers = []

    def start_server(root_dir=None, port=None, host="127.0.0.1"):
        root_dir_created = False
        if root_dir is None:
            root_dir = tempfile.mkdtemp()
            root_dir_created = True

        def discard_root_dir():
            if root_dir_created:
                shutil.rmtree(root_dir, ignore_errors=True)

        try:
            port, console_port = reserve_ports([port, None])
        except RuntimeError:
            discard_root_dir()
            raise

        env = os.environ.copy()
        access_key = secrets.token_hex(16)
        secret_key = secrets.token_hex(32)
        env["MINIO_ROOT_USER"] = access_key
        env["MINIO_ROOT_PASSWORD"] = secret_key
        proc = subprocess.Popen(
            [
                "minio",
                "server",
                root_dir,
                "--address",
                f"{host}:{port}",
                "--console-address",
                f"127.0.0.1:{console_port}",
            ],
            env=env,
        )
        endpoint = f"http://{host}:{port}"
        try:
            _wait_for_minio_ready(proc, endpoint, access_key, secret_key)
        except Exception:
            _shut_down(proc)
            discard_root_dir()
            raise

        servers.append({"proc": proc, "root_dir": root_dir, "root_created": root_dir_created})
        return {
            "port": port,
            "endpoint": endpoint,
            "access_key": access_key,
            "secret_key": secret_key,
            "process": proc,
        }

    yield start_server

    for server in servers:
        _shut_down(server["proc"])
        if server["root_created"]:
            shutil.rmtree(server["root_dir"], ignore_errors=True)


def _shut_down(proc):
    """Terminate a test service subprocess, killing it if it will not exit."""
    if proc.poll() is None:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


@pytest.fixture(scope="session")
def ntfy_server():
    with ntfy_running() as server:
        yield server


@contextlib.contextmanager
def ntfy_running(host="127.0.0.1"):
    import httpx

    (port,) = reserve_ports([None])
    container_name = f"ntfy-test-{os.getpid()}"

    # A container already holding this name is not ours to delete: the teardown
    # below removes the one we start, so a survivor came from an earlier run that
    # crashed and happened to share our pid.  Fail rather than destroy it.
    existing = subprocess.run(
        ["docker", "ps", "-aq", "--filter", f"name=^{container_name}$"],
        capture_output=True,
        text=True,
        check=True,
    )
    if existing.stdout.strip():
        raise RuntimeError(
            f"Container {container_name} already exists; remove it and rerun"
        )

    try:
        subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                container_name,
                "-p",
                f"{host}:{port}:80",
                # ntfy allows 60 requests per client address before refilling
                # slowly, and every Hub in a test run shares one address.
                "-e",
                "NTFY_VISITOR_REQUEST_LIMIT_BURST=10000",
                "binwiederhier/ntfy",
                "serve",
            ],
            check=True,
        )
    except subprocess.CalledProcessError:
        # A `docker run` that fails to start the container still leaves it created.
        subprocess.run(["docker", "rm", "-f", container_name])
        raise

    url = f"http://{host}:{port}"

    # Health check — wait up to 15 seconds
    for _ in range(30):
        time.sleep(0.5)
        try:
            resp = httpx.get(f"{url}/v1/health", timeout=2)
            if resp.status_code == 200:
                break
        except Exception:
            pass
    else:
        subprocess.run(["docker", "rm", "-f", container_name])
        raise RuntimeError("ntfy server failed to start")

    try:
        yield {"port": port, "url": url}
    finally:
        subprocess.run(["docker", "rm", "-f", container_name])


@contextlib.contextmanager
def coturn_running():
    """A relay (TURN) on this computer. Yields its port and the secret that makes passwords."""
    (port,) = reserve_ports([None])
    name, secret = f"coturn-test-{os.getpid()}-{port}", secrets.token_hex(16)
    try:
        subprocess.run(
            ["docker", "run", "-d", "--name", name,
             "-p", f"127.0.0.1:{port}:3478/udp", "-p", f"127.0.0.1:{port}:3478/tcp",
             "coturn/coturn", "-n", "--log-file=stdout", "--no-cli", "--realm=test",
             "--use-auth-secret", f"--static-auth-secret={secret}"],
            check=True, stdout=subprocess.DEVNULL)
        question = bytes.fromhex("000100002112a442") + secrets.token_bytes(12)  # what's my address? (RFC 8489)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("127.0.0.1", port))
            probe.settimeout(0.5)
            for _ in range(30):
                with contextlib.suppress(OSError):
                    probe.send(question)
                    probe.recv(1000)
                    break
                time.sleep(0.2)  # it may be refused at once
            else:
                raise RuntimeError("coturn failed to start")
        yield port, secret
    finally:
        subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL)
