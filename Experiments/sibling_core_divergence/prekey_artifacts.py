"""Research code: get a device's prekey bundle without reading its encrypted Core.

A device can give a teammate device its sender key only once it holds that
device's signed prekey bundle. Today the bundle travels inside Core, which is
encrypted with the sender keys the two devices are trying to exchange, so two
devices can each wait for the other (README.md, third and fourth rounds).

Here each device also leaves its own signed bundle, unencrypted, at a fixed
path in its member's berth, the way a Hub leaves sender-key distributions.
A reader fetches it and stores it only if it verifies against the device key
the reader already trusts from its Core. The bundle holds public keys only.

The calls go to the Hub backend's methods directly, as the tests' stand-in for
the watcher does; the Hub has no endpoint for this.
"""

import anyio

from small_sea_manager import provisioning
from wrasse_trust.keys import key_id_from_public


def _path(device_key_id):
    return f"prekeys-{device_key_id.hex()}.json"


def _session_token(manager, team_name):
    async def open_session():
        async with manager._hub_http() as http:
            return (await manager._hub_session(http, team_name)).token
    return anyio.run(open_session)


def _own(manager, team_name):
    """(team ID, this device's key ID, its public key, its current bundle JSON)."""
    team_id, _ = provisioning._team_row(manager.root_dir, manager.participant_hex, team_name)
    _private, public = provisioning.get_current_team_device_key(
        manager.root_dir, manager.participant_hex, team_name)
    device_key_id = key_id_from_public(public)
    engine = provisioning._sqlite_engine(
        provisioning._team_db_path(manager.root_dir, manager.participant_hex, team_name))
    try:
        with engine.connect() as conn:
            [bundle_json] = conn.exec_driver_sql(
                "SELECT prekey_bundle_json FROM device_prekey_bundle WHERE device_key_id = ?",
                (device_key_id,)).fetchone()
    finally:
        engine.dispose()
    return team_id, device_key_id, public, bundle_json


def observe_own_prekeys(manager, backend, team_name):
    """(generation, etag) of the bundle at this device's path; (0, "*") if there is none.

    A bundle that doesn't verify against this device's key counts as generation
    0, so a forged high generation can't stop the device from writing.
    """
    team_id, device_key_id, public, _bundle_json = _own(manager, team_name)
    ok, data, etag = backend.download_runtime_artifact_from_cloud(
        _session_token(manager, team_name), _path(device_key_id))
    if not ok:
        return 0, "*"
    try:
        _bundle, generation = provisioning._verified_device_prekey_bundle(
            data.decode(), device_key_id, team_id=team_id, trusted_public_key=public)
    except (UnicodeDecodeError, ValueError):
        generation = 0
    return generation, etag


def publish_own_prekeys(manager, backend, team_name, *, bundle_json=None, observed=None):
    """Leave this device's signed prekey bundle in its member's berth, unless a newer one is there.

    Returns "written", "kept" (the path already holds this generation or a
    newer one), or "lost" (the path changed since it was observed). bundle_json
    defaults to the bundle in this device's Core; observed defaults to a fresh
    observe_own_prekeys. The tests pass both to stage a late write.
    """
    team_id, device_key_id, public, current_json = _own(manager, team_name)
    bundle_json = bundle_json or current_json
    _bundle, generation = provisioning._verified_device_prekey_bundle(
        bundle_json, device_key_id, team_id=team_id, trusted_public_key=public)
    stored_generation, etag = observed or observe_own_prekeys(manager, backend, team_name)
    if stored_generation >= generation:
        return "kept"
    ok, _etag, _msg = backend.upload_runtime_artifact(
        _session_token(manager, team_name), _path(device_key_id), bundle_json.encode(),
        expected_etag=etag)
    return "written" if ok else "lost"


def take_teammate_prekeys(manager, backend, team_name, teammate_id_hex, device_key_id) -> bool:
    """Fetch one teammate device's bundle from that teammate's berth. True if it was stored."""
    ok, data, _etag = backend.download_runtime_artifact_from_peer(
        _session_token(manager, team_name), teammate_id_hex, _path(device_key_id))
    if not ok:
        return False
    try:
        bundle_json = data.decode()
    except UnicodeDecodeError:
        return False
    team_id, _ = provisioning._team_row(manager.root_dir, manager.participant_hex, team_name)
    engine = provisioning._sqlite_engine(
        provisioning._team_db_path(manager.root_dir, manager.participant_hex, team_name))
    try:
        with engine.begin() as conn:
            trusted = {
                key_id_from_public(k): k
                for keys in provisioning._anchored_trusted_keys(
                    conn, manager.root_dir, manager.participant_hex, team_id).values()
                for k in keys
            }
            if device_key_id not in trusted:
                return False
            return provisioning._merge_device_prekey_bundle(
                conn, device_key_id, bundle_json, team_id=team_id,
                trusted_public_key=trusted[device_key_id])
    finally:
        engine.dispose()
