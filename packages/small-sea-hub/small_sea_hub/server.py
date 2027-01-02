#

import base64
import binascii
import collections
import functools
import hashlib
import json
import math
import os
import sys
import time
from contextlib import asynccontextmanager, closing
from typing import Annotated, Optional, Union

import pathlib
import sqlite3

import anyio
import pydantic
from fastapi import (Depends, FastAPI, Form, Header, HTTPException, Request, WebSocket,
                     WebSocketDisconnect)
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.templating import Jinja2Templates
from small_sea_manager import admission_events as AdmissionEvents
import small_sea_manager.provisioning as Provisioning
from small_sea_manager import live_offers, upload_key_delivery
from small_sea_note_to_self import upload_keys
from small_sea_hub.adapters.ntfy import SmallSeaNtfyAdapter
from small_sea_hub.backend import (
    SmallSeaBackendExn,
    NoteToSelfPlaintextWriteExn,
    SmallSeaAppBootstrapRequiredExn,
    SmallSeaBackend,
    PinExpiredExn,
    PinUsedUpExn,
    SmallSeaNotFoundExn,
    TooManyWrongPinsExn,
    WrongPinExn,
    SmallSeaSessionNotFoundExn,
    SigningPurposeNotAllowedError,
    PUSH_TITLE,
)
from small_sea_manager.provisioning import SigningSetupRefusedError
from small_sea_manager.berth_authority import MissingAuthorityAnchor
from small_sea_manager.berth_authority import AuthorityDecision, AuthorityResult, evaluate
from cod_sync.repo import Repo, RepoError
from cod_sync.verify import (
    ACCEPTED_STATUS, SignatureEvidence, SignatureEvidenceKind, SshCommitVerifier, VerificationUnavailableError)
from cuttlefish import envelope
from cod_sync.work_context import WorkContextError, context_from_commit
from small_sea_hub.cloud_errors import CloudStorageRequiredExn
from small_sea_hub.crypto import (PublicationExn, PublicationNotAuthenticExn,
                                  PublicationPendingExn)
from small_sea_hub.config import Settings
from small_sea_hub.live import LiveRefused, LiveSessions
from small_sea_hub import relay
from small_sea_hub.waiting import without_blocking

_templates = Jinja2Templates(directory=str(pathlib.Path(__file__).parent / "templates"))

PEER_WATCHER_INTERVAL = 60  # seconds between poll rounds; 0 never polls
NTFY_RECONNECT_DELAY = 5  # seconds
# Seconds to wait before each retry of a push that could not be counted or announced.
PUSH_RETRY_DELAYS = (1, 2, 5, 15, 30, 60)


async def _in_thread(func, *args, **kwargs):
    """Run a blocking call in a worker thread.

    A cancelled caller stops waiting at once. The thread runs on until the
    call returns, and its result is dropped.
    """
    return await anyio.to_thread.run_sync(
        functools.partial(func, *args, **kwargs), abandon_on_cancel=True
    )


def _pulse_berth_event(app: FastAPI, berth_id_hex: str):
    """Wake all waiters on a berth by replacing its Event and setting the old one."""
    events = getattr(app.state, "peer_signal_events", None)
    if events is None:
        return  # Watcher state not yet initialized
    old_event = events.get(berth_id_hex)
    events[berth_id_hex] = anyio.Event()
    if old_event:
        old_event.set()


def _pulse_all_berths(app: FastAPI):
    """Have every waiter work out whether anything it reports has changed."""
    for berth_id_hex in list(getattr(app.state, "peer_signal_events", None) or ()):
        _pulse_berth_event(app, berth_id_hex)


def _refresh_session_peers(app: FastAPI, session_hex: str):
    """Re-read the team DB peer list for a session and sync watched_peers.

    Adds new peers (pulsing the berth event so waiters wake and re-enumerate)
    and removes peers that are no longer in the DB.
    """
    import sqlite3 as _sqlite3

    session_info = app.state.watched_sessions.get(session_hex)
    if session_info is None:
        return
    if session_info.get("watch_self_only"):
        return

    berth_id_hex = session_info["berth_id_hex"]
    team_db_path = session_info["team_db_path"]
    self_in_team = session_info.get("self_in_team")

    try:
        conn = _sqlite3.connect(team_db_path)
        try:
            rows = conn.execute(
                "SELECT id FROM teammate WHERE id != ?",
                (bytes.fromhex(self_in_team),),
            ).fetchall()
        finally:
            conn.close()
    except Exception as exc:
        app.state.logger.warning(f"_refresh_session_peers: DB read failed: {exc}")
        return

    current_teammate_ids = {row[0].hex() for row in rows}
    existing_teammate_ids = {
        mid for (sid, mid) in app.state.watched_peers if sid == session_hex
    }

    new_teammates = current_teammate_ids - existing_teammate_ids
    removed_teammates = existing_teammate_ids - current_teammate_ids

    for teammate_id_hex in new_teammates:
        key = (session_hex, teammate_id_hex)
        app.state.watched_peers[key] = {
            "etag": None,
            "signals": {},
            "berth_id_hex": berth_id_hex,
        }
        app.state.logger.info(
            f"Watcher: new peer {teammate_id_hex[:8]} on berth {berth_id_hex[:8]}"
        )

    for teammate_id_hex in removed_teammates:
        app.state.watched_peers.pop((session_hex, teammate_id_hex), None)

    if new_teammates:
        _pulse_berth_event(app, berth_id_hex)


def _sender_already_told(app: FastAPI, ss_session, moved: dict) -> bool:
    """Whether the teammate's own ntfy messages for these new counts reached this person's topics.

    moved maps berth_id_hex to its new count. Counts don't name their sender, so
    two teammates reaching the same count on one berth can hide one alert.
    """
    try:
        adapter = app.state.backend._make_notification_adapter(ss_session)
    except SmallSeaNotFoundExn:
        return False
    if not isinstance(adapter, SmallSeaNtfyAdapter):
        return False
    heard = getattr(app.state, "heard_pushes", {})
    return all(count in heard.get((adapter.base_url, berth), ()) for berth, count in moved.items())


async def _send_peer_notification(app: FastAPI, session_hex: str, berth_id_hex: str, logger):
    """Fire a push notification when a peer's signal count increases.

    The sender may use a different server. Send plain text through the
    recipient's service so this alert never starts another watcher pass.
    Errors are logged as warnings and do not affect watcher operation.
    """
    from small_sea_hub.backend import SmallSeaNotFoundExn as _NotFound
    try:
        ok, _, err = await _in_thread(
            app.state.backend.send_notification,
            session_hex,
            PUSH_TITLE,
            title="Small Sea",
        )
        if not ok:
            logger.warning(
                f"Push notification failed for berth {berth_id_hex[:8]}: {err}"
            )
    except _NotFound:
        pass  # no notification service configured — normal
    except Exception as exc:
        logger.warning(
            f"Push notification error for berth {berth_id_hex[:8]}: {exc}"
        )


async def _send_linked_device_notification(app: FastAPI, session_hex: str, team_name: str, candidate, logger):
    """Fire a push notification for a newly visible teammate linked-device event.

    Returns True only when the adapter publish succeeds. Missing adapters and
    transient publish failures leave the event eligible for later watcher ticks.
    """
    summary = candidate.summary.replace("`", "")
    message = (
        f"{team_name}: {summary} "
        "Open Manager admission events for details."
    )
    try:
        ok, _msg_id, err = await _in_thread(
            app.state.backend.send_notification,
            session_hex,
            message,
            title=candidate.title,
        )
        if not ok:
            logger.warning(
                "Linked-device notification failed for %s: %s",
                candidate.artifact_id_hex[:8],
                err,
            )
            return False
        return True
    except SmallSeaNotFoundExn:
        return False
    except Exception as exc:
        logger.warning(
            "Linked-device notification error for %s: %s",
            candidate.artifact_id_hex[:8],
            exc,
        )
        return False


async def _notify_linked_device_events_for_session(app: FastAPI, session_hex: str, ss_session) -> bool:
    session_info = app.state.watched_sessions.get(session_hex)
    if session_info is None:
        return False
    self_teammate_id_hex = session_info.get("self_in_team")
    try:
        candidates = AdmissionEvents.list_linked_device_notification_candidates(
            app.state.backend.root_dir,
            ss_session.participant_id.hex(),
            ss_session.team_name,
            self_teammate_id_hex=self_teammate_id_hex,
        )
    except Exception as exc:
        app.state.logger.warning(
            "Linked-device candidate enumeration failed for %s: %s",
            ss_session.team_name,
            exc,
        )
        # A broken helper/schema path should not force a noisy retry loop on
        # every watcher tick. Later team-DB changes will naturally try again.
        return False

    retry_needed = False
    for candidate in candidates:
        if not await _send_linked_device_notification(
            app,
            session_hex,
            ss_session.team_name,
            candidate,
            app.state.logger,
        ):
            retry_needed = True
            continue
        Provisioning.mark_admission_event_notified(
            app.state.backend.root_dir,
            ss_session.participant_id.hex(),
            ss_session.team_name,
            AdmissionEvents.AdmissionEventType.LINKED_DEVICE.value,
            candidate.artifact_id_hex,
        )
    return retry_needed


def _team_db_revision(team_db_path: str):
    stat = pathlib.Path(team_db_path).stat()
    return (stat.st_mtime_ns, stat.st_size)


async def _run_runtime_reconciliation_for_session(app: FastAPI, session_hex: str):
    session_info = app.state.watched_sessions.get(session_hex)
    if session_info is None:
        return False
    if session_info.get("watch_self_only"):
        return False
    try:
        revision = _team_db_revision(session_info["team_db_path"])
    except FileNotFoundError:
        return False
    team_db_revision = session_info.get("team_db_revision")
    linked_device_notification_revision = session_info.get("linked_device_notification_revision")
    linked_device_retry_needed = bool(session_info.get("linked_device_notification_retry_needed"))
    revision_changed = revision != team_db_revision
    ss_session = app.state.backend._lookup_session(session_hex)
    # Another of our devices may have sent us a key to pass on.
    with closing(sqlite3.connect(
        Provisioning.device_local_db_path(app.state.backend.root_dir, ss_session.participant_id.hex())
    )) as conn:
        key_labels = upload_keys.labels(conn, ss_session.team_id)
    should_run_reconciliation = (
        revision_changed
        or key_labels != session_info.get("reconciled_key_labels")
        or bool(session_info.get("delivery_retry_needed"))
    )
    should_run_notifications = (
        revision != linked_device_notification_revision
        or linked_device_retry_needed
    )
    if not should_run_reconciliation and not should_run_notifications:
        return False

    upload_failed = False
    if should_run_reconciliation:
        team = (app.state.backend.root_dir, ss_session.participant_id.hex(), ss_session.team_name)
        try:
            for delivery in upload_key_delivery.prepare_deliveries(*team):
                ok, _etag, msg = await _in_thread(
                    app.state.backend.upload_runtime_artifact,
                    session_hex,
                    delivery.path,
                    delivery.payload,
                )
                if ok:
                    upload_key_delivery.mark_delivered(*team, delivery)
                else:
                    upload_failed = True
                    app.state.logger.warning(
                        "Could not leave our upload keys for %s: %s",
                        delivery.target_device_key_id.hex()[:8],
                        msg,
                    )
        except upload_key_delivery.HistoryForgotten as exc:
            # Go on reading what others sent, which may be how this gets settled.
            upload_failed = True
            app.state.logger.warning("Left nobody our upload keys: %s", exc)
    if should_run_notifications:
        retry_needed = await _notify_linked_device_events_for_session(app, session_hex, ss_session)
        session_info["linked_device_notification_revision"] = revision
        session_info["linked_device_notification_retry_needed"] = retry_needed
    if should_run_reconciliation:
        # Record the revision read before reconciling, not a fresh stat: the team DB
        # can change during the uploads above, and that change still needs a pass.
        # When reconciliation itself writes the team DB, the next pass re-runs and
        # finds nothing left to deliver.
        # The same goes for the keys.
        session_info["team_db_revision"] = revision
        session_info["reconciled_key_labels"] = key_labels
        # A failed upload needs another pass even if the team DB stays the same.
        # Kept apart from the revision so that a retry does not wake the berth.
        session_info["delivery_retry_needed"] = upload_failed
    return revision_changed


async def _process_runtime_inbox_from_teammate(
    app: FastAPI,
    session_hex: str,
    teammate_id_hex: str,
    *,
    use_local_bucket: bool,
) -> bool:
    """Take in the upload keys that this teammate's devices left for us.

    Returns False if a download failed for a reason other than absence, so
    the caller keeps the signal it saw pending and checks again next pass.
    """
    ss_session = app.state.backend._lookup_session(session_hex)
    root_dir = app.state.backend.root_dir
    participant_hex = ss_session.participant_id.hex()
    team_name = ss_session.team_name
    team_id, self_in_team = Provisioning._team_row(root_dir, participant_hex, team_name)
    _local_private_key, local_team_device_public_key = Provisioning.get_current_team_device_key(
        root_dir,
        participant_hex,
        team_name,
    )
    local_device_key_id = Provisioning.key_id_from_public(local_team_device_public_key)
    trusted_public_keys_by_teammate = Provisioning.get_trusted_device_keys_by_teammate(
        root_dir,
        participant_hex,
        team_name,
    )
    teammate_id = bytes.fromhex(teammate_id_hex)
    if teammate_id not in trusted_public_keys_by_teammate:
        return True

    complete = True
    for public_key in trusted_public_keys_by_teammate[teammate_id]:
        sender_device_key_id = Provisioning.key_id_from_public(public_key)
        if sender_device_key_id == local_device_key_id:
            continue
        artifact_path = upload_key_delivery.delivery_path(
            local_device_key_id,
            sender_device_key_id,
        )
        if use_local_bucket:
            ok, data, etag = await _in_thread(
                app.state.backend.download_runtime_artifact_from_cloud,
                session_hex,
                artifact_path,
            )
        else:
            ok, data, etag = await _in_thread(
                app.state.backend.download_runtime_artifact_from_peer,
                session_hex,
                teammate_id_hex,
                artifact_path,
            )
        if not ok:
            if not etag.absent:
                complete = False
            continue
        try:
            upload_key_delivery.receive_delivery(
                root_dir, participant_hex, team_name, data, expected_teammate_id=teammate_id
            )
        except ValueError as exc:
            app.state.logger.warning(
                "Did not accept the upload keys from %s: %s", sender_device_key_id.hex()[:8], exc
            )
    if not use_local_bucket:
        return await _look_for_live_offers(app, session_hex, teammate_id) and complete
    return complete


async def _look_for_live_offers(app: FastAPI, session_hex: str, teammate_id: bytes) -> bool:
    """Read what live sessions this teammate's computers are offering or answering. Return False to try again later."""
    live = getattr(app.state, "live", None)
    if live is None:
        return True  # the lifespan is not running (e.g. tests that skip it)
    ss_session = app.state.backend._lookup_session(session_hex)
    team = (app.state.backend.root_dir, ss_session.participant_id.hex(), ss_session.team_name)
    complete = True
    for public_key in live_offers.trusted_devices(*team).get(teammate_id, ()):
        ok, data, failure = await _in_thread(
            app.state.backend.download_runtime_artifact_from_peer, session_hex, teammate_id.hex(),
            live_offers.live_path(Provisioning.key_id_from_public(public_key)))
        found = [], []
        if ok:
            try:
                found = live_offers.unseal(
                    *team, data, sender=public_key, sender_teammate_id=teammate_id)
            except ValueError as exc:
                app.state.logger.warning(
                    "Did not accept the live offers from %s: %s", public_key.hex()[:8], exc)
        elif not failure.absent:
            complete = False
            continue
        live.took_in(ss_session, public_key, *found)
    return complete


async def _refresh_local_runtime_signal(app: FastAPI, session_hex: str):
    session_info = app.state.watched_sessions.get(session_hex)
    if session_info is None:
        return
    if session_info.get("watch_self_only"):
        return
    # Our other devices deliver to our shared Core, whichever berth this
    # session watches, so Core's signal is the one to follow.
    etag = await _in_thread(app.state.backend.get_own_core_signal_etag, session_hex)
    if etag is None:
        return
    if etag == session_info.get("own_core_signal_etag"):
        return
    ss_session = app.state.backend._lookup_session(session_hex)
    try:
        team_id, self_in_team = Provisioning._team_row(
            app.state.backend.root_dir,
            ss_session.participant_id.hex(),
            ss_session.team_name,
        )
    except Exception:
        return
    if await _process_runtime_inbox_from_teammate(
        app,
        session_hex,
        self_in_team.hex(),
        use_local_bucket=True,
    ):
        session_info["own_core_signal_etag"] = etag


def _own_count_key(ss_session):
    """Two participants on one Hub can share a team's berth, so the berth alone is not enough."""
    return ss_session.participant_id.hex(), ss_session.berth_id.hex()


async def _refresh_own_count(app: FastAPI, session_hex: str, already_read: set):
    """Learn how often this participant's devices have uploaded to the session's berth."""
    ss_session = app.state.backend._lookup_session(session_hex)
    key = _own_count_key(ss_session)
    if key in already_read:
        return
    already_read.add(key)
    try:
        signals, _etag = await _in_thread(app.state.backend.get_local_signal, session_hex)
    except CloudStorageRequiredExn:
        return  # nobody can have uploaded yet
    if signals is None:
        return
    _raise_own_count(app, key, int(signals.get(key[1], 0)))


def _raise_own_count(app: FastAPI, key, count: int):
    """Take in a count of this participant's uploads, and wake whoever waits on the berth if it is news.

    A lower count than the one we have comes from an old copy of the file, or
    from an upload whose reply arrived after a later upload's.
    """
    if count > app.state.own_counts.get(key, 0):
        app.state.own_counts[key] = count
        _pulse_berth_event(app, key[1])


async def _watcher_pass(app: FastAPI):
    """Single poll round: refresh peer lists and check all peer signals for changes.

    Called from both the polling loop (_peer_watcher_loop) and the ntfy push
    listener (_ntfy_listener_loop) so that a push event triggers an immediate
    signal check without waiting for the next poll interval.
    Those callers go through _run_watcher_pass, so that two passes never interleave.

    Calls that reach cloud storage or a notification service run in worker
    threads, so a slow or unreachable service does not stall other requests.
    Watcher state changes and local SQLite reads stay on the event loop.
    """
    logger = app.state.logger

    own_counts_read: set = set()
    # Refresh peer lists for all active sessions before polling signals.
    # One session's failure must not stop the others, so each gets its own
    # handler, like each peer below.
    for session_hex in list(app.state.watched_sessions):
        try:
            _refresh_session_peers(app, session_hex)
            if await _run_runtime_reconciliation_for_session(app, session_hex):
                berth_id_hex = app.state.watched_sessions.get(session_hex, {}).get("berth_id_hex")
                if berth_id_hex:
                    _pulse_berth_event(app, berth_id_hex)
            await _refresh_local_runtime_signal(app, session_hex)
            await _refresh_own_count(app, session_hex, own_counts_read)
        except SmallSeaSessionNotFoundExn:
            _forget_session(app, session_hex)
            logger.info(f"Removed expired session {session_hex[:8]} from watcher")
        except Exception as exc:
            logger.warning(f"Watcher error for session {session_hex[:8]}: {exc}")

    peers = getattr(app.state, "watched_peers", {})
    # Each participant chooses a notification service, even on a shared Hub.
    notified = set()
    for key, state in list(peers.items()):
        session_hex, teammate_id_hex = key
        berth_id_hex = state.get("berth_id_hex")
        # Runtime deliveries arrive in the teammate's Core, whichever berth this
        # session watches, so a change there means checking the inbox without
        # waking or notifying the watched berth. A failure here must not stop
        # the watched berth's own check below.
        try:
            core_etag = await _in_thread(
                app.state.backend.get_peer_core_signal_etag, session_hex, teammate_id_hex
            )
            if core_etag is not None and core_etag != state.get("core_etag"):
                if await _process_runtime_inbox_from_teammate(
                    app,
                    session_hex,
                    teammate_id_hex,
                    use_local_bucket=False,
                ):
                    state["core_etag"] = core_etag
        except Exception as exc:
            logger.warning(f"Peer Core watcher error for {teammate_id_hex[:8]}: {exc}")

        try:
            signals, etag = await _in_thread(
                app.state.backend.get_peer_signal, session_hex, teammate_id_hex
            )
            if signals is None:
                continue

            changed = False
            moved = {}
            first_look = state.get("etag") is None  # these pushes may be old
            if etag != state.get("etag"):
                prev = state.get("signals", {})
                for bid, count in signals.items():
                    if bid == "version":
                        continue
                    if count > prev.get(bid, 0):
                        # Key by the watching berth (berth_id_hex) so that
                        # /notifications/watch _check() can find it by session.
                        peer_key = (berth_id_hex, teammate_id_hex)
                        if count > app.state.peer_counts.get(peer_key, 0):
                            app.state.peer_counts[peer_key] = count
                        changed = True
                        moved[bid] = count
                        logger.info(
                            f"Peer {teammate_id_hex[:8]} berth {bid[:8]}: count={count}"
                        )

                state["etag"] = etag
                state["signals"] = {k: v for k, v in signals.items() if k != "version"}

            # The inbox scan stays pending until it finishes, separately from
            # the etag, so a failed read is retried without notifying again.
            # It runs before the pulse so a woken app finds the upload keys.
            if changed and berth_id_hex:
                state["inbox_pending"] = True
            if state.get("inbox_pending"):
                if await _process_runtime_inbox_from_teammate(
                    app,
                    session_hex,
                    teammate_id_hex,
                    use_local_bucket=False,
                ):
                    state["inbox_pending"] = False

            if changed and berth_id_hex:
                _pulse_berth_event(app, berth_id_hex)
                ss_session = app.state.backend._lookup_session(session_hex)
                recipient = _own_count_key(ss_session)
                if not (first_look or recipient in notified or _sender_already_told(app, ss_session, moved)):
                    notified.add(recipient)
                    await _send_peer_notification(app, session_hex, berth_id_hex, logger)

        except SmallSeaSessionNotFoundExn:
            _forget_session(app, session_hex)
            logger.info(f"Removed expired session {session_hex[:8]} from watcher")
        except SmallSeaNotFoundExn:
            pass  # we have yet to learn where this teammate stores the berth
        except Exception as exc:
            logger.warning(f"Peer watcher error for {teammate_id_hex[:8]}: {exc}")

    live = getattr(app.state, "live", None)
    if live is not None:
        live.check_all()  # someone may have been removed

    # The pass may have received keys, and the Manager may have changed the
    # team meanwhile.
    _pulse_all_berths(app)


def _forget_session(app: FastAPI, session_hex: str):
    """Remove an expired session and all its peers from the watcher."""
    app.state.watched_sessions.pop(session_hex, None)
    stale_keys = [k for k in app.state.watched_peers if k[0] == session_hex]
    for k in stale_keys:
        app.state.watched_peers.pop(k, None)


async def _run_watcher_pass(app: FastAPI):
    """Return once a watcher pass that began after this call has finished.

    Passes run one at a time, and callers waiting for the next one share it.
    """
    started_before = app.state.watcher_passes_started
    async with app.state.watcher_lock:
        if app.state.watcher_passes_started == started_before:
            app.state.watcher_passes_started += 1
            await _watcher_pass(app)
    # A pass can deliver upload keys, which announces a push to Core.
    _retry_announcements(app)


def _retry_announcements(app: FastAPI):
    """Start retrying counts this Hub could not raise and push messages ntfy did not accept, if there are any."""
    task_group = getattr(app.state, "task_group", None)
    if task_group is None:
        return  # the lifespan is not running (e.g. tests that skip it)
    backend = app.state.backend
    if (backend.unraised_counts or backend.unsent_pushes) and not app.state.retrying_pushes:
        app.state.retrying_pushes = True
        task_group.start_soon(_push_retry_loop, app)


async def _push_retry_loop(app: FastAPI):
    """Retry until every push is announced or the delays run out.

    Giving up on a message is safe when the ntfy server itself is down: teammates'
    Hubs lose their connections too, and check for changes when they reconnect.
    An unraised count is kept, and the next watcher pass starts this again,
    because until it rises no Hub can tell that anything was uploaded.
    """
    backend = app.state.backend
    unsent = backend.unsent_pushes
    try:
        for delay in PUSH_RETRY_DELAYS:
            await anyio.sleep(delay)
            for ss_session, session_hex in list(backend.unraised_counts.values()):
                try:
                    count = await _in_thread(backend._bump_berth_signal, ss_session, session_hex)
                except Exception as exc:
                    app.state.logger.warning(f"could not raise a push count, will retry: {exc}")
                    continue
                if count is not None:
                    _own_push_counted(app, ss_session, count)
            for destination, push in list(unsent.items()):
                adapter, message = push
                ok, _, _err = await _in_thread(adapter.publish, message, title=PUSH_TITLE)
                if ok and unsent.get(destination) is push:
                    del unsent[destination]
            if not (backend.unraised_counts or unsent):
                return
        if unsent:
            app.state.logger.warning(f"gave up on {len(unsent)} ntfy push messages")
            unsent.clear()
    finally:
        app.state.retrying_pushes = False


def _own_push_counted(app: FastAPI, ss_session, count: int):
    """Tell this Hub's other sessions on the berth, such as a second browser tab, of an upload from here."""
    if hasattr(app.state, "own_counts"):
        _raise_own_count(app, _own_count_key(ss_session), count)


def _is_push(event: dict) -> bool:
    """Whether an ntfy event says that someone pushed, rather than being text for a person."""
    try:
        body = json.loads(event.get("message", ""))
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("event") == "push"


async def _peer_watcher_loop(app: FastAPI):
    """Background task: poll registered peers' signal files for changes.

    On each round, re-reads the peer list for every active session so that
    membership changes (new or removed peers) are picked up automatically.
    New peers cause an immediate event pulse so any waiting long-pollers wake
    and can re-enumerate the current teammate list.

    When a signal count changes, updates peer_counts or own_counts and pulses
    the berth event to wake /notifications/watch waiters.

    The first pass runs immediately (no initial sleep) so that peer_counts is
    populated quickly after startup rather than after the full interval.
    An interval of 0 stops after that pass, leaving only the ntfy listeners.
    """
    while True:
        await _run_watcher_pass(app)
        interval = getattr(app.state, "watcher_interval", PEER_WATCHER_INTERVAL)
        if not interval:
            return
        await anyio.sleep(interval)


async def _ntfy_listener_loop(app: FastAPI, ntfy_url: str, berth_id_hex: str):
    """Async task: subscribe to ntfy SSE for a berth and trigger watcher passes on push.

    Also runs a pass each time it connects, for pushes announced while it was
    not listening. Reconnects after NTFY_RECONNECT_DELAY if the connection ends,
    fails or falls silent. Runs until cancelled (e.g. on Hub shutdown).
    """
    logger = app.state.logger
    topic = f"ss-{berth_id_hex}"
    logger.info(f"ntfy listener starting: {ntfy_url}/{topic}")
    adapter = SmallSeaNtfyAdapter(ntfy_url, topic)
    while True:
        try:
            async for event in adapter.subscribe():
                if event["event"] == "open":
                    logger.debug(f"ntfy listening on {topic}, running watcher pass")
                elif _is_push(event):
                    logger.debug(f"ntfy push received on {topic}, running watcher pass")
                    app.state.heard_pushes.setdefault(
                        (ntfy_url, berth_id_hex), collections.deque(maxlen=100)
                    ).append(json.loads(event["message"]).get("count"))
                else:
                    continue
                await _run_watcher_pass(app)
            logger.info(f"ntfy closed the connection ({topic}), reconnecting")
        except Exception as exc:
            logger.warning(f"ntfy listener error ({topic}), reconnecting: {exc!r}")
        await anyio.sleep(NTFY_RECONNECT_DELAY)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not hasattr(app.state, "backend"):
        settings = Settings()
        app.state.backend = SmallSeaBackend(
            root_dir=settings.get_root_dir(),
            auto_approve_sessions=settings.auto_approve_sessions,
            sandbox_mode=settings.sandbox_mode,
            print_pins=settings.print_pins,
            log_level=settings.log_level,
        )
    if not hasattr(app.state, "watched_sessions"):
        app.state.watched_sessions = {}   # session_hex → {berth_id_hex, team_db_path}
    if not hasattr(app.state, "watched_peers"):
        app.state.watched_peers = {}      # (session_hex, teammate_id_hex) → state
    if not hasattr(app.state, "peer_counts"):
        app.state.peer_counts = {}        # (berth_id_hex, teammate_id_hex) → int
    if not hasattr(app.state, "own_counts"):
        app.state.own_counts = {}         # (participant_hex, berth_id_hex) → int
    if not hasattr(app.state, "peer_signal_events"):
        app.state.peer_signal_events = {}  # berth_id_hex → anyio.Event
    if not hasattr(app.state, "watcher_interval"):
        app.state.watcher_interval = Settings().watcher_interval
    if not hasattr(app.state, "look_interval"):
        app.state.look_interval = Settings().look_interval
    app.state.started_at = time.time()  # the wall clock, because the other one may stop while a computer sleeps
    # Berths with an ntfy listener running. Fresh each startup, because the
    # listeners stop with the task group below.
    app.state.ntfy_listener_berths = set()
    app.state.heard_pushes = {}  # (server, berth_id_hex) → counts recently announced there
    app.state.watcher_lock = anyio.Lock()
    app.state.watcher_passes_started = 0
    app.state.retrying_pushes = False
    settings = Settings()
    app.state.live = LiveSessions(
        app.state.backend, lambda berth: _pulse_berth_event(app, berth),
        on_network=settings.live_on_network, tailscale=not settings.live_avoid_tailscale,
        relay=relay.configured(settings.live_relay, app.state.backend.logger),
        lookup=relay.configured_lookup(settings.live_lookup, app.state.backend.logger))
    app.state.logger = app.state.backend.logger
    logger = app.state.backend.logger
    logger.info("Starting up...")

    # The watcher and the ntfy listeners run in this task group, and shutdown
    # cancels them all. Session routes start listeners through
    # app.state.task_group, so it must be set before sessions are registered.
    async with anyio.create_task_group() as task_group:
        app.state.task_group = task_group
        try:
            # Rebuild watcher state from persisted sessions so a Hub restart does not
            # require apps to re-open their sessions or wait for the first watcher round.
            for token_hex in app.state.backend.all_session_tokens():
                await without_blocking(_register_session_peers, token_hex)

            task_group.start_soon(_peer_watcher_loop, app)
            task_group.start_soon(app.state.live.clear_ended)

            yield
        finally:
            app.state.task_group = None
            task_group.cancel_scope.cancel()
            logger.info("Shutting down...")


app = FastAPI(lifespan=lifespan)


def _object_response(data: bytes, etag: Optional[str]):
    headers = {"ETag": etag} if etag is not None else {}
    return Response(content=data, media_type="application/octet-stream", headers=headers)


@app.exception_handler(SmallSeaNotFoundExn)
async def not_found_handler(request: Request, exc: SmallSeaNotFoundExn):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(upload_key_delivery.HistoryForgotten)
async def history_forgotten_handler(request: Request, exc: upload_key_delivery.HistoryForgotten):
    return JSONResponse(status_code=409, content={"error": "history_forgotten", "detail": str(exc)})


@app.exception_handler(TooManyWrongPinsExn)
async def too_many_wrong_pins_handler(request: Request, exc: TooManyWrongPinsExn):
    return JSONResponse(status_code=429, content={"error": "too_many_wrong_pins", "detail": str(exc)})


@app.exception_handler(SmallSeaSessionNotFoundExn)
async def session_not_found_handler(request: Request, exc: SmallSeaSessionNotFoundExn):
    return JSONResponse(status_code=401, content={"detail": str(exc)})


@app.get("/", response_class=HTMLResponse)
async def hub_status(request: Request):
    backend = app.state.backend
    return _templates.TemplateResponse(
        request,
        "status.html",
        {
            "request": request,
            "pending": backend.list_pending_sessions_safe(),
            "active_count": backend.count_active_sessions(),
        },
    )


@app.post("/sessions/{pending_id}/resend-notification")
async def resend_notification(pending_id: str):
    """Re-fire the OS notification for a pending session request.

    Safe to expose without authentication: the PIN never appears in the
    response. Any process on localhost can call this, but the worst outcome
    is the user seeing a repeated notification — not a PIN leak.
    """
    app.state.backend.resend_notification(pending_id)
    return {"ok": True}


# ---- Authorization ----


def _require_session(authorization: Optional[str] = Header(None)):
    if authorization is None or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401, detail="Missing or invalid Authorization header"
        )
    return authorization[7:]


def _require_bootstrap_session(authorization: str = Header(...)):
    if not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401, detail="Missing or invalid Authorization header"
        )
    return authorization[7:]


# ---- Session management ----


class SessionRequestReq(pydantic.BaseModel):
    participant: str
    app: str
    team: str
    client: str
    mode: str = "encrypted"


def _maybe_start_ntfy_listener(app: FastAPI, ss_session, berth_id_hex: str):
    """Start an ntfy SSE listener task for a berth if ntfy is configured and not already running."""
    task_group = getattr(app.state, "task_group", None)
    if task_group is None:
        return  # the lifespan is not running (e.g. tests that skip it)
    try:
        adapter = app.state.backend._make_notification_adapter(ss_session)
    except Exception:
        return  # no ntfy configured — polling only
    if not isinstance(adapter, SmallSeaNtfyAdapter):
        return
    subscription = (adapter.base_url, berth_id_hex)
    if subscription in app.state.ntfy_listener_berths:
        return
    task_group.start_soon(_ntfy_listener_loop, app, *subscription)
    app.state.ntfy_listener_berths.add(subscription)
    app.state.logger.info(f"ntfy listener task started for berth {berth_id_hex[:8]}")


def _register_session_peers(session_hex: str):
    """Register a session with the watcher after it is confirmed.

    Records the team DB path and berth so the watcher can re-read the peer
    list on every round, picking up membership changes automatically.
    No-ops silently if the watcher state has not been initialized yet (e.g.
    in tests that do not run the full lifespan).
    """
    watched_sessions = getattr(app.state, "watched_sessions", None)
    if watched_sessions is None:
        return  # Watcher state not yet initialized
    try:
        ss_session = app.state.backend._lookup_session(session_hex)
        berth_id_hex = ss_session.berth_id.hex()
        if ss_session.team_name == "NoteToSelf":
            # The Manager asks for this count as soon as it has a session.
            try:
                signals, _etag = app.state.backend.get_local_signal(session_hex)
            except CloudStorageRequiredExn:
                signals = None  # storage isn't set up yet; later passes look again
            _raise_own_count(app, _own_count_key(ss_session), int((signals or {}).get(berth_id_hex, 0)))
            watched_sessions[session_hex] = {
                "berth_id_hex": berth_id_hex,
                "team_db_path": None,
                "team_db_revision": None,
                "linked_device_notification_revision": None,
                "linked_device_notification_retry_needed": False,
                "watch_self_only": True,
            }
            app.state.peer_signal_events.setdefault(berth_id_hex, anyio.Event())
            _maybe_start_ntfy_listener(app, ss_session, berth_id_hex)
            return
        team_db_path = str(
            ss_session.participant_path / ss_session.team_name / "Sync" / "core.db"
        )
        watched_sessions[session_hex] = {
            "berth_id_hex": berth_id_hex,
            "team_db_path": team_db_path,
            "team_db_revision": None,
            "reconciled_key_labels": None,
            "delivery_retry_needed": False,
            "linked_device_notification_revision": None,
            "linked_device_notification_retry_needed": False,
            "own_core_signal_etag": None,
            "self_in_team": Provisioning._team_row(
                app.state.backend.root_dir,
                ss_session.participant_id.hex(),
                ss_session.team_name,
            )[1].hex(),
            "watch_self_only": False,
        }
        app.state.peer_signal_events.setdefault(berth_id_hex, anyio.Event())
        # Do an immediate peer refresh so watched_peers is populated now rather
        # than waiting for the first watcher round.
        _refresh_session_peers(app, session_hex)
        # Start ntfy listeners for this berth, and for Core, where teammates
        # deliver upload keys, unless they are already running.
        _maybe_start_ntfy_listener(app, ss_session, berth_id_hex)
        core_view = app.state.backend._core_berth_view(ss_session)
        _maybe_start_ntfy_listener(app, core_view, core_view.berth_id.hex())
    except Exception as exc:
        logger = getattr(app.state, "logger", None)
        if logger:
            logger.warning(f"_register_session_peers failed: {exc}")


@app.post("/sessions/request")
async def request_session(req: SessionRequestReq):
    small_sea = app.state.backend
    # When auto-approving, skip OS notifications by presenting as "Smoke Tests".
    effective_client = (
        "Smoke Tests"
        if app.state.backend.auto_approve_sessions
        else req.client
    )
    try:
        pending_id_hex, pin = small_sea.request_session(
            req.participant, req.app, req.team, effective_client, mode=req.mode
        )
    except SmallSeaAppBootstrapRequiredExn as exc:
        return JSONResponse(
            status_code=409,
            content={
                "error": "app_bootstrap_required",
                "reason": exc.reason,
                "app": exc.app_name,
                "team": exc.team_name,
            },
        )
    if app.state.backend.auto_approve_sessions:
        token = small_sea.confirm_session(pending_id_hex, pin)
        token_hex = token.hex()
        await without_blocking(_register_session_peers, token_hex)
        return {"token": token_hex}
    result = {"pending_id": pending_id_hex}
    if small_sea.returns_pin_to(req.client):
        result["pin"] = pin
    return result


class SessionConfirmReq(pydantic.BaseModel):
    pending_id: str
    pin: str


@app.post("/sessions/confirm")
async def confirm_session(req: SessionConfirmReq):
    small_sea = app.state.backend
    try:
        token = small_sea.confirm_session(req.pending_id, req.pin)
    except WrongPinExn as exn:
        return JSONResponse(status_code=400, content={"error": "wrong_pin", "detail": str(exn)})
    except PinUsedUpExn as exn:
        return JSONResponse(status_code=404, content={"error": "pin_used_up", "detail": str(exn)})
    except PinExpiredExn as exn:
        return JSONResponse(status_code=404, content={"error": "pin_expired", "detail": str(exn)})
    token_hex = token.hex()
    await without_blocking(_register_session_peers, token_hex)
    return token_hex


class BootstrapSessionCreateReq(pydantic.BaseModel):
    # Either a location, or the participant and the secret of its pending
    # identity join attempt, which supplies the location and context for
    # decrypted reads.
    protocol: Optional[str] = None
    url: Optional[str] = None
    bucket: Optional[str] = None
    expires_at: Optional[str] = None
    participant_hex: Optional[str] = None
    attempt_secret: Optional[str] = None


@app.post("/bootstrap/sessions")
async def create_bootstrap_session(req: BootstrapSessionCreateReq):
    try:
        attempt_secret = None if req.attempt_secret is None else bytes.fromhex(req.attempt_secret)
    except ValueError:
        raise HTTPException(status_code=400, detail="attempt_secret must be hex") from None
    token = app.state.backend.create_bootstrap_session(
        protocol=req.protocol,
        url=req.url,
        bucket=req.bucket,
        expires_at_iso=req.expires_at,
        participant_hex=req.participant_hex,
        attempt_secret=attempt_secret,
    )
    return {"token": token.hex()}


def _require_manager_session_hex(session_hex: str = Depends(_require_session)) -> str:
    """Require a Manager/Core session and return its token.

    The one place the Manager-only auth shape is written, so it cannot drift
    between the endpoints that want the session object and the ones that want
    the token to pass back into the backend.
    """
    ss_session = app.state.backend._lookup_session(session_hex)
    if ss_session.app_name != Settings().app_name:
        raise HTTPException(status_code=403, detail="Manager session required")
    return session_hex


def _require_manager_session(session_hex: str = Depends(_require_manager_session_hex)):
    """Resolve the session and require it to be a Manager/Core session.

    Shared by GET /sightings, POST /sightings/clear, and POST /sightings/prune-stale
    so the auth shape cannot drift between the read and the cleanup endpoints.
    """
    return app.state.backend._lookup_session(session_hex)


@app.get("/sightings")
async def list_unknown_app_sightings(
    ss_session=Depends(_require_manager_session),
):
    return app.state.backend.list_unknown_app_sightings(
        participant_hex=ss_session.participant_id.hex()
    )


class ClearSightingReq(pydantic.BaseModel):
    app_name: str
    team_name: str
    client_name: str
    last_seen_at: str


@app.post("/sightings/clear")
async def clear_unknown_app_sighting(
    req: ClearSightingReq,
    ss_session=Depends(_require_manager_session),
):
    deleted = app.state.backend.delete_unknown_app_sighting(
        participant_hex=ss_session.participant_id.hex(),
        app_name=req.app_name,
        team_name=req.team_name,
        client_name=req.client_name,
        last_seen_at=req.last_seen_at,
    )
    return {"deleted_count": deleted}


@app.post("/sightings/prune-stale")
async def prune_stale_unknown_app_sightings(
    request: Request,
    ss_session=Depends(_require_manager_session),
):
    # Accept either no body or `{}` — some clients always send JSON.
    body = await request.body()
    if body:
        try:
            parsed = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Body must be empty or {}")
        if parsed not in ({}, None):
            raise HTTPException(status_code=400, detail="Body must be empty or {}")
    pruned = app.state.backend.prune_stale_unknown_app_sightings(
        participant_hex=ss_session.participant_id.hex()
    )
    return {"pruned_count": pruned}


@app.get("/sessions/pending")
async def list_pending_sessions():
    """List pending sessions with PINs.

    Only available when the Hub is started with SMALL_SEA_SANDBOX_MODE=1.
    Exposing PINs over HTTP is unsafe in production; this endpoint is
    intended solely for the sandbox dashboard.
    """
    if not app.state.backend.sandbox_mode:
        raise HTTPException(status_code=404, detail="Not found")
    return app.state.backend.list_pending_sessions()


@app.get("/session/info")
async def session_info(session_hex: str = Depends(_require_session)):
    """Return metadata for the current session.

    Allows apps to discover their berth_id and team context from a session
    token, without reading the SmallSeaCollectiveCore SQLite database directly.
    `teammate_id` is this participant's own ID in the team, or null for NoteToSelf.
    """
    backend = app.state.backend
    ss_session = backend._lookup_session(session_hex)
    teammate_id = (None if ss_session.team_name == "NoteToSelf"
                   else backend._self_teammate_id_for_session(ss_session))
    return {
        "session_id": ss_session.id.hex(),
        "participant_hex": ss_session.participant_id.hex(),
        "team_name": ss_session.team_name,
        "team_id": ss_session.team_id.hex(),
        "teammate_id": teammate_id.hex() if teammate_id else None,
        "app_name": ss_session.app_name,
        "berth_id": ss_session.berth_id.hex(),
        "client": ss_session.client,
        "mode": ss_session.mode,
    }


def _require_note_to_self_session(session_hex: str = Depends(_require_session)):
    """Require the caller's own session to be on NoteToSelf.

    Dev shortcut (issue #282): only a participant's NoteToSelf session may
    list or delete that participant's confirmed sessions.
    """
    ss_session = app.state.backend._lookup_session(session_hex)
    if ss_session.team_name != "NoteToSelf":
        raise HTTPException(status_code=403, detail={"code": "session_admin_not_allowed"})
    return ss_session


@app.get("/sessions/confirmed")
async def list_confirmed_sessions(ss_session=Depends(_require_note_to_self_session)):
    return app.state.backend.list_confirmed_sessions(ss_session.participant_id)


@app.get("/apps/granted")
async def list_granted_apps(ss_session=Depends(_require_note_to_self_session)):
    return app.state.backend.list_granted_apps(ss_session.participant_id)


@app.delete("/sessions/confirmed/{session_id}")
async def delete_confirmed_session(
    session_id: str, ss_session=Depends(_require_note_to_self_session)
):
    deleted = app.state.backend.delete_confirmed_session(
        ss_session.participant_id, session_id
    )
    if not deleted:
        raise HTTPException(status_code=404, detail={"code": "session_not_found"})
    return {"ok": True}


class SignCommitReq(pydantic.BaseModel):
    purpose: str
    payload: str


class VerifyHistoryReq(pydantic.BaseModel):
    git_dir: str
    head: str


class AcceptCommitsReq(pydantic.BaseModel):
    commits: list[Annotated[str, pydantic.Field(pattern=r"^([0-9a-f]{40}|[0-9a-f]{64})$")]]


def _allowed_app_directory(path: str, root_dir: pathlib.Path) -> pathlib.Path:
    try:
        candidate = pathlib.Path(path)
        if not candidate.is_absolute():
            raise ValueError("path is not absolute")
        resolved = candidate.resolve(strict=True)
        if not resolved.is_dir() or resolved.is_relative_to(pathlib.Path(root_dir).resolve(strict=True)):
            raise ValueError("path is not allowed")
        return resolved
    except (OSError, ValueError):
        raise HTTPException(status_code=400, detail={"code": "path_not_allowed"})


@app.get("/session/signing_key")
async def session_signing_key(session_hex: str = Depends(_require_session)):
    try:
        private_bytes = app.state.backend.signing_key(session_hex)
    except SigningSetupRefusedError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code})
    _pulse_all_berths(app)  # as in session_sign
    from cod_sync.sshsig import public_key_from_private
    return {"public_key": public_key_from_private(private_bytes)}


@app.get("/session/authority_view")
async def session_authority_view(session_hex: str = Depends(_require_session)):
    backend = app.state.backend
    session = backend._lookup_session(session_hex)
    try:
        view = Provisioning.load_transitional_authority_view(
            backend.root_dir, session.participant_id.hex(), session.team_name
        )
    except MissingAuthorityAnchor:
        raise HTTPException(status_code=409, detail={"code": "authority_anchor_absent"})
    return {"authority_view": base64.urlsafe_b64encode(view.identifier).decode("ascii").rstrip("=")}


@app.post("/session/sign")
async def session_sign(req: SignCommitReq, session_hex: str = Depends(_require_session)):
    try:
        payload = base64.b64decode(req.payload, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(status_code=400, detail={"code": "invalid_commit"})
    try:
        signature, public_key = app.state.backend.sign_commit(session_hex, req.purpose, payload)
    except SigningPurposeNotAllowedError:
        raise HTTPException(status_code=403, detail={"code": "purpose_not_allowed"})
    except WorkContextError:
        raise HTTPException(status_code=400, detail={"code": "invalid_commit"})
    except SigningSetupRefusedError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code})
    # The first signature on a berth adds this device's key to Core, and the
    # Manager waits to hear of that so it can publish the key.
    _pulse_all_berths(app)
    return {"signature": signature, "public_key": public_key}


def _signed_history(signed_commits, repo, head, verifier):
    """Return (commit, signature evidence, signed context) for every commit head reaches.

    Git runs several processes to check one commit, so each commit signed by
    one of the verifier's keys goes into signed_commits and is not checked again.
    """
    commits = repo.reachable_commits(head)
    if not commits:
        raise VerificationUnavailableError("no commits to judge", commit=head)

    def remembered(commit):
        fingerprint, _context = signed_commits.get(commit, (None, None))
        return fingerprint in verifier.fingerprints

    unchecked = [commit for commit in commits if not remembered(commit)]
    checked = verifier.signature_evidence(repo, head, unchecked) if unchecked else {}
    history = []
    for commit in commits:
        if commit not in checked:
            fingerprint, context = signed_commits[commit]
            evidence = SignatureEvidence(commit, SignatureEvidenceKind.KNOWN_KEY, fingerprint, ACCEPTED_STATUS)
        else:
            evidence = checked[commit]
            try:
                context = context_from_commit(repo, commit)
            except WorkContextError:
                context = None
            if evidence.kind is SignatureEvidenceKind.KNOWN_KEY:
                signed_commits[commit] = evidence.fingerprint, context
        history.append((commit, evidence, context))
    return history


@app.post("/session/verify")
async def session_verify(req: VerifyHistoryReq, session_hex: str = Depends(_require_session)):
    """Judge every commit reachable from a head, and name who signed each authorized one.

    `teammate_id` is the teammate whose device vouched for the signing key. It is null
    when the commit is refused, or when more than one teammate vouched for the key.

    `needs_decision` means that a removed teammate signed the commit and this Hub had not
    seen it before it learned of the removal. The app asks its user, then reports what
    they accepted to /session/accept_commits.
    """
    backend = app.state.backend
    session = backend._lookup_session(session_hex)
    git_dir = _allowed_app_directory(req.git_dir, backend.root_dir)
    try:
        view = Provisioning.load_transitional_authority_view(
            backend.root_dir, session.participant_id.hex(), session.team_name
        )
    except MissingAuthorityAnchor:
        raise HTTPException(status_code=409, detail={"code": "authority_anchor_absent"})
    repo = Repo(git_dir)
    try:
        # Removing a teammate stops their future commits, not the ones they made
        # before. A key whose delegation the current view lacks gets a second look
        # under the same records with removals ignored. Git order cannot show which
        # side of the removal a commit falls on, so a commit that passes only the
        # second look must be one this Hub already knows.
        history_view = Provisioning.load_transitional_authority_view(
            backend.root_dir, session.participant_id.hex(), session.team_name,
            ignore_removals=True,
        )
        keys = sorted(set(view.workhorse_public_keys()) | set(history_view.workhorse_public_keys()))
        history = _signed_history(backend.signed_commits, repo, req.head, SshCommitVerifier(keys))
    except (RepoError, VerificationUnavailableError):
        raise HTTPException(status_code=400, detail={"code": "invalid_repository"})
    commits, seen = [], []
    for commit, evidence, context in history:
        decision = evaluate(view, context, evidence, team_id=session.team_id,
                            berth_id=session.berth_id, purpose=context.purpose if context else "")
        past = evaluate(history_view, context, evidence, team_id=session.team_id,
                        berth_id=session.berth_id, purpose=context.purpose if context else "")
        by_removed = (decision.result is AuthorityResult.MISSING_AUTHORITY
                      and past.result is AuthorityResult.AUTHORIZED)
        if by_removed:
            decision = AuthorityDecision(past.result, view.identifier, past.reason,
                                         past.delegation_ids)
        # A context is trustworthy only once its signature and delegation check out.
        if (decision.result is AuthorityResult.AUTHORIZED
                and not backend.session_allows_purpose(session, context.purpose)):
            decision = AuthorityDecision(AuthorityResult.WRONG_SCOPE, view.identifier,
                                         "work purpose belongs to another app")
        # Ignoring removals here keeps a teammate from claiming a removed teammate's work
        # by vouching for the same key.
        signers = {d.delegator_teammate_id for d in history_view.delegations
                   if d.record_id in past.delegation_ids}
        authorized = decision.result is AuthorityResult.AUTHORIZED
        named = authorized and len(signers) == 1
        result, reason = decision.result.value, decision.reason
        if authorized and not by_removed:
            seen.append(commit)
        elif authorized and not backend.knows_commit(session, commit):
            result = "needs_decision"
            reason = "signed by a removed teammate, and not seen here before the removal"
        commits.append({"commit": commit, "result": result, "reason": reason,
                        "teammate_id": signers.pop().hex() if named else None})
    backend.remember_commits(session, seen)
    pending = backend.pending_commits.setdefault(session.id, set())
    for row in commits:
        if row["result"] == "needs_decision":
            pending.add(row["commit"])
        else:
            pending.discard(row["commit"])
    return {"view_identifier": base64.urlsafe_b64encode(view.identifier).decode("ascii").rstrip("="),
            "commits": commits}


@app.post("/session/accept_commits")
async def session_accept_commits(req: AcceptCommitsReq, session_hex: str = Depends(_require_session)):
    """Record that this session's user accepted exactly these commits by a removed teammate."""
    backend = app.state.backend
    session = backend._lookup_session(session_hex)
    pending = backend.pending_commits.get(session.id, set())
    if not req.commits or not pending.issuperset(req.commits):
        raise HTTPException(status_code=409, detail="Verify these commits again before accepting them.")
    backend.remember_commits(session, req.commits)
    pending.difference_update(req.commits)
    return {"ok": True}


@app.get("/session/peers")
async def session_peers(session_hex: str = Depends(_require_session)):
    """Return peers visible to the current team session."""
    small_sea = app.state.backend
    ss_session = small_sea._lookup_session(session_hex)
    berth_id_hex = ss_session.berth_id.hex()
    peer_counts = getattr(app.state, "peer_counts", {})
    peers = []
    for peer in small_sea.list_peers(session_hex):
        teammate_id_hex = peer["teammate_id"]
        name = peer.get("name")
        peers.append(
            {
                "teammate_id": teammate_id_hex,
                "name": name,
                "label": name or f"Teammate {teammate_id_hex[:8]}...",
                "status": peer["status"],
                "signal_count": peer_counts.get((berth_id_hex, teammate_id_hex), 0),
            }
        )
    return {"peers": peers}


# ---- Cloud storage ----


def _cloud_storage_required_response(exn: CloudStorageRequiredExn):
    return JSONResponse(
        status_code=409,
        content={
            "error": "cloud_storage_required",
            "reason": exn.reason,
            **getattr(exn, "details", {}),
        },
    )


def _download_failure_response(path: str, failure):
    """Turn a download failure into a response that preserves what it was.

    Only a provider-confirmed absent object becomes 404. Everything else is a
    failed read whose object may well exist, so it gets a distinct status: a
    client that treated it as absence would conclude a chain is empty when the
    provider was merely unreachable.
    """
    if getattr(failure, "absent", False):
        raise HTTPException(status_code=404, detail=str(failure))
    return JSONResponse(
        status_code=502,
        content={
            "error": "cloud_provider_failure",
            "path": path,
            "detail": str(failure),
        },
    )


def _publication_failure_response(
    exn: PublicationPendingExn | PublicationNotAuthenticExn,
):
    """Report a refused publication as neither success nor absence.

    A pending prerequisite is 409: the bytes arrived, this device just cannot
    judge them yet, and the condition resolves when the missing evidence does.
    Anything else is 502: the provider handed back something this object's
    publication contract rejects.
    """
    if isinstance(exn, PublicationPendingExn):
        content = {"error": exn.error_code, "detail": str(exn)}
        if exn.key_label is not None:
            # So the Manager can look for what is missing without parsing the detail text.
            content["writer_device_key_id"] = exn.writer_device_key_id.hex()
            content["key_label"] = exn.key_label.hex()
        return JSONResponse(status_code=409, content=content)
    return JSONResponse(
        status_code=502,
        content={
            "error": exn.error_code,
            "reason": exn.reason,
            "detail": str(exn),
        },
    )


class CloudUploadReq(pydantic.BaseModel):
    path: str
    data: str  # base64-encoded
    expected_etag: Optional[str] = None
    notify: bool = False  # bump signals.yaml and notify teammates after upload


@app.post("/cloud_file")
async def upload_to_cloud(
    req: CloudUploadReq, session_hex: str = Depends(_require_session)
):
    import base64

    small_sea = app.state.backend
    decoded_data = base64.b64decode(req.data)
    try:
        ss_session = small_sea._lookup_session(session_hex)  # it may be closed while we wait
        ok, etag, msg = await without_blocking(
            small_sea.upload_to_cloud, session_hex, req.path, decoded_data, expected_etag=req.expected_etag
        )
    except CloudStorageRequiredExn as exn:
        return _cloud_storage_required_response(exn)
    except PublicationPendingExn as exn:
        return _publication_failure_response(exn)
    except MissingAuthorityAnchor as exn:  # so we can't tell who mustn't read this
        return JSONResponse(
            status_code=409, content={"error": "authority_anchor_absent", "detail": str(exn)})
    except NoteToSelfPlaintextWriteExn as exn:
        return JSONResponse(
            status_code=403,
            content={"error": "note_to_self_requires_encryption", "detail": str(exn)},
        )
    if not ok:
        if getattr(msg, "cas_conflict", False):
            return JSONResponse(
                status_code=409,
                content={"error": "cas_conflict", "detail": str(msg)},
            )
        if req.expected_etag is not None:
            if getattr(msg, "never_applied", False):
                return JSONResponse(
                    status_code=502,
                    content={"error": "write_never_applied", "detail": str(msg)},
                )
            if getattr(msg, "outcome_unknown", False):
                return JSONResponse(
                    status_code=504,
                    content={"error": "write_outcome_unknown", "detail": str(msg)},
                )
        raise HTTPException(status_code=500, detail=str(msg))
    if req.notify:
        _logger = getattr(app.state, "logger", None)
        try:
            new_count = await without_blocking(small_sea._bump_berth_signal, ss_session, session_hex)
        except Exception as exc:
            new_count = None
            if _logger:
                _logger.warning(f"_bump_berth_signal failed: {exc}")
        _retry_announcements(app)
        if new_count is not None:
            _own_push_counted(app, ss_session, new_count)
    return {"ok": True, "etag": etag, "message": msg}


@app.get("/cloud_file")
async def download_from_cloud(path: str, session_hex: str = Depends(_require_session)):
    small_sea = app.state.backend
    try:
        ok, data, etag = await without_blocking(small_sea.download_from_cloud, session_hex, path)
    except CloudStorageRequiredExn as exn:
        return _cloud_storage_required_response(exn)
    except PublicationExn as exn:
        return _publication_failure_response(exn)
    if not ok:
        return _download_failure_response(path, etag)
    return _object_response(data, etag)


@app.get("/berth_source/inspect")
async def inspect_berth_source_candidate(
    candidate_key: str,
    path: str,
    session_hex: str = Depends(_require_manager_session_hex),
):
    """Read one object from a retained candidate location of a paused berth.

    Manager-only, because deciding which locations are worth inspecting is a
    management question. The candidate is named by key and its route is read
    from this device's own retained evidence, so this endpoint cannot be
    pointed at a location nobody announced.
    """
    small_sea = app.state.backend
    try:
        ok, data, etag = await without_blocking(
            small_sea.inspect_berth_source_candidate, session_hex, candidate_key, path
        )
    except CloudStorageRequiredExn as exn:
        return _cloud_storage_required_response(exn)
    except PublicationExn as exn:
        return _publication_failure_response(exn)
    if not ok:
        return _download_failure_response(path, etag)
    return _object_response(data, etag)


@app.post("/cloud/setup")
async def cloud_setup(session_hex: str = Depends(_require_session)):
    try:
        outcome = await without_blocking(app.state.backend.materialize_for_session, session_hex)
    except CloudStorageRequiredExn as exn:
        return _cloud_storage_required_response(exn)
    return {
        "status": outcome.status,
        "location": outcome.final_location,
    }


@app.post("/manager/cloud_storage/{cloud_storage_id}/drive_ids")
async def manager_drive_ids(
    cloud_storage_id: str, session_hex: str = Depends(_require_manager_session_hex)
):
    """Two IDs from Google Drive for an allocation the Manager is about to write."""
    try:
        bytes.fromhex(cloud_storage_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="cloud_storage_id must be hex")
    try:
        return await _in_thread(
            app.state.backend.generate_drive_ids, session_hex, cloud_storage_id
        )
    except CloudStorageRequiredExn as exn:
        return _cloud_storage_required_response(exn)
    except SmallSeaNotFoundExn:
        raise
    except SmallSeaBackendExn as exn:
        raise HTTPException(status_code=400, detail=str(exn))


class FinishSignInReq(pydantic.BaseModel):
    protocol: str
    client_id: str
    client_secret: str | None = None
    code: str
    code_verifier: str
    redirect_uri: str


@app.post("/manager/cloud_sign_in")
async def manager_finish_sign_in(
    req: FinishSignInReq, session_hex: str = Depends(_require_manager_session_hex)
):
    """Swap a sign-in code for the credentials that the Manager will store on this device."""
    try:
        return await _in_thread(
            app.state.backend.finish_sign_in, session_hex, req.protocol, req.client_id,
            req.client_secret, req.code, req.code_verifier, req.redirect_uri,
        )
    except CloudStorageRequiredExn as exn:
        return _cloud_storage_required_response(exn)
    except SmallSeaBackendExn as exn:
        raise HTTPException(status_code=400, detail=str(exn))


@app.post("/manager/cloud_storage/{cloud_storage_id}/check")
async def manager_check_cloud_storage(
    cloud_storage_id: str, session_hex: str = Depends(_require_manager_session_hex)
):
    """Find out whether an account works for sharing, by writing and reading a small file."""
    try:
        bytes.fromhex(cloud_storage_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="cloud_storage_id must be hex")
    try:
        return await _in_thread(app.state.backend.check_cloud_storage, session_hex, cloud_storage_id)
    except CloudStorageRequiredExn as exn:
        return _cloud_storage_required_response(exn)
    except SmallSeaNotFoundExn:
        raise
    except SmallSeaBackendExn as exn:
        raise HTTPException(status_code=400, detail=str(exn))


@app.post("/manager/berths/{berth_id}/cloud/setup")
async def manager_berth_cloud_setup(
    berth_id: str, session_hex: str = Depends(_require_manager_session_hex)
):
    """Set up provider storage for another berth of the Manager session's team."""
    try:
        bytes.fromhex(berth_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="berth_id must be hex")
    try:
        outcome = await without_blocking(
            app.state.backend.materialize_berth_for_manager, session_hex, berth_id)
    except CloudStorageRequiredExn as exn:
        return _cloud_storage_required_response(exn)
    except SmallSeaAppBootstrapRequiredExn as exc:
        return JSONResponse(
            status_code=409,
            content={
                "error": "app_bootstrap_required",
                "reason": exc.reason,
                "app": exc.app_name,
                "team": exc.team_name,
            },
        )
    return {
        "status": outcome.status,
        "location": outcome.final_location,
    }


@app.get("/peer_cloud_file")
async def download_peer_cloud_file(
    teammate_id: str,
    path: str,
    expect_present: bool = False,
    session_hex: str = Depends(_require_session),
):
    small_sea = app.state.backend
    try:
        ok, data, etag = await _in_thread(
            small_sea._download_peer_file, session_hex, teammate_id, path, expect_present
        )
        if ok:
            data = small_sea.accept_peer_download(session_hex, teammate_id, path, data)
    except SmallSeaNotFoundExn as exn:
        # No known storage for this peer is a routing gap, not an absent
        # object: the peer may well have published.
        return JSONResponse(
            status_code=409,
            content={"error": "peer_storage_unknown", "detail": str(exn)},
        )
    except PublicationExn as exn:
        return _publication_failure_response(exn)
    if not ok:
        return _download_failure_response(path, etag)
    return _object_response(data, etag)


class InvitationSnapshotReq(pydantic.BaseModel):
    proposal_id: str
    data: str


@app.post("/manager/invitation_snapshot")
async def upload_invitation_snapshot(
    req: InvitationSnapshotReq, session_hex: str = Depends(_require_manager_session_hex)
):
    """Store the copy of Core that an invitation points to, which the Manager has already locked.

    The newcomer holds no team key, so the Hub can't encrypt this as it does
    the team's other uploads. It accepts only an object in that format, at the
    one path for the invitation.
    """
    try:
        proposal_id = bytes.fromhex(req.proposal_id)
        if len(proposal_id) != 16:
            raise ValueError("Proposal ID must be 16 bytes of hex")
        data = base64.b64decode(req.data, validate=True)
        envelope.unpack(envelope.INVITATION_SNAPSHOT_FORMAT, data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    ok, _etag, msg = await _in_thread(
        app.state.backend.upload_invitation_snapshot, session_hex,
        Provisioning.invitation_snapshot_path(proposal_id), data,
    )
    if not ok:
        raise HTTPException(status_code=502, detail=f"Could not store the invitation: {msg}")
    return {"ok": True}


@app.get("/manager/upload_key_delivery")
async def download_upload_key_delivery(
    teammate_id: str,
    sender_device_key_id: str,
    session_hex: str = Depends(_require_manager_session_hex),
):
    """Fetch the upload keys that one teammate device left for this device.

    The Hub builds the path from the session's own device and the named
    sender, and reads it from the teammate's Core storage. It does not judge
    the delivery; the Manager does.
    """
    try:
        bytes.fromhex(teammate_id)
        sender = bytes.fromhex(sender_device_key_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="IDs must be hex")
    small_sea = app.state.backend
    ss_session = small_sea._lookup_session(session_hex)
    _private, own_public_key = Provisioning.get_current_team_device_key(
        small_sea.root_dir, ss_session.participant_id.hex(), ss_session.team_name
    )
    path = upload_key_delivery.delivery_path(
        Provisioning.key_id_from_public(own_public_key), sender
    )
    try:
        ok, data, etag = await _in_thread(
            small_sea.download_runtime_artifact_from_peer, session_hex, teammate_id, path
        )
    except SmallSeaNotFoundExn as exn:
        return JSONResponse(
            status_code=409,
            content={"error": "peer_storage_unknown", "detail": str(exn)},
        )
    if not ok:
        return _download_failure_response(path, etag)
    return {"delivery": base64.b64encode(data).decode("ascii")}


@app.get("/cloud_proxy")
async def proxy_cloud_file(
    protocol: str,
    url: str,
    bucket: str,
    path: str,
    read_url: str = "",
    expect_present: bool = False,
    session_hex: str = Depends(_require_session),
):
    """Proxy a file download from an arbitrary cloud location.

    Requires a NoteToSelf session. Allows Bob's Manager to clone Alice's team
    repo during invitation acceptance, before any peer relationship exists.
    Hub authenticates and uses its own credentials — the client never talks to
    cloud storage directly.
    """
    small_sea = app.state.backend
    ok, data, etag = await _in_thread(
        small_sea.proxy_cloud_file, session_hex, protocol, url, bucket, path,
        read_url=read_url, expect_present=expect_present,
    )
    if not ok:
        return _download_failure_response(path, etag)
    return _object_response(data, etag)


@app.get("/bootstrap/cloud_file")
async def bootstrap_cloud_file(
    path: str,
    expect_present: bool = False,
    session_hex: str = Depends(_require_bootstrap_session),
):
    try:
        ok, data, etag = await _in_thread(
            app.state.backend.bootstrap_cloud_file, session_hex, path, expect_present
        )
    except PublicationExn as exn:
        return _publication_failure_response(exn)
    if not ok:
        return _download_failure_response(path, etag)
    return _object_response(data, etag)


@app.get("/peer_signal")
async def get_peer_signal(
    teammate_id: str,
    session_hex: str = Depends(_require_session),
    if_none_match: Optional[str] = Header(default=None),
):
    small_sea = app.state.backend
    signals, etag = await _in_thread(small_sea.get_peer_signal, session_hex, teammate_id)
    if signals is None:
        raise HTTPException(status_code=404, detail="No signal file found for peer")
    if if_none_match and etag == if_none_match:
        from fastapi.responses import Response
        return Response(status_code=304)
    return {"version": signals.get("version", 1), "berths": {
        k: v for k, v in signals.items() if k != "version"
    }, "etag": etag}


# ---- Notifications ----


class WatchNotificationsReq(pydantic.BaseModel):
    since: Optional[str] = None  # the marker from the last reply this app acted on
    timeout: int = 30


def _looks() -> tuple[int, float]:
    """How many times so far apps were due to look in storage without any news, and seconds until the next.

    News can go missing: a push whose signal count never rose is invisible to
    the watcher. This is the backup, for every app that waits on the Hub.
    """
    interval = getattr(app.state, "look_interval", 0)
    if not interval:
        return 0, math.inf
    looks, since_last = divmod(time.time() - app.state.started_at, interval)
    return int(looks), interval - since_last


def _watch_marker(ss_session, keep_open: list) -> str:
    """An opaque value that changes when anything /notifications/watch reports does."""
    berth_id_hex = ss_session.berth_id.hex()
    return hashlib.sha256(json.dumps([
        sorted((teammate, count) for (berth, teammate), count in getattr(app.state, "peer_counts", {}).items()
               if berth == berth_id_hex),
        getattr(app.state, "own_counts", {}).get(_own_count_key(ss_session), 0),
        app.state.backend.team_facts(ss_session),
        keep_open,
        [(s["id"], s["state"]) for s in _live_listing(ss_session)],
        _looks()[0],
    ]).encode()).hexdigest()


@app.post("/notifications/watch")
async def watch_notifications(
    req: WatchNotificationsReq,
    session_hex: str = Depends(_require_session),
):
    """Wait until something this session can see differs from what `since` stood for, or until timeout.

    Without `since`, or with a timeout of 0, answers at once. Because the marker
    describes a state and not an event, a change between two calls is not missed.
    """
    ss_session = app.state.backend._lookup_session(session_hex)
    berth_id_hex = ss_session.berth_id.hex()
    keep_open = app.state.backend.keep_open(ss_session)
    marker = _watch_marker(ss_session, keep_open)
    if req.timeout > 0:
        with anyio.move_on_after(req.timeout):
            while marker == req.since:
                with anyio.move_on_after(_looks()[1]):
                    # _pulse_berth_event sets this event and puts a new one in its place.
                    await app.state.peer_signal_events.setdefault(berth_id_hex, anyio.Event()).wait()
                keep_open = app.state.backend.keep_open(ss_session)
                marker = _watch_marker(ss_session, keep_open)
    peer_counts = getattr(app.state, "peer_counts", {})
    return {
        "marker": marker,
        "peers": {
            peer["teammate_id"]: peer_counts.get((berth_id_hex, peer["teammate_id"]), 0)
            for peer in app.state.backend.list_peers(session_hex)
        },
        "own_count": getattr(app.state, "own_counts", {}).get(_own_count_key(ss_session), 0),
        "keep_open": keep_open,
    }


# ---- Live sessions ----


def _live_listing(ss_session) -> list:
    live = getattr(app.state, "live", None)
    return live.listing(ss_session) if live is not None else []


@app.get("/live")
async def list_live_sessions(session_hex: str = Depends(_require_session)):
    """List this berth's open live sessions, and offers waiting for an answer."""
    return {"live": _live_listing(app.state.backend._lookup_session(session_hex))}


@app.websocket("/live")
async def live_session(ws: WebSocket):
    """Hold one live session. It lasts until either side closes, or the time runs out.

    The app's first message is {"to": teammate ID, "until": seconds since 1970}
    to offer a session, or {"accept": ID}. After that, each binary message is
    one piece of the app's data, and each JSON message from the Hub says how the
    session is doing, or that something could not be sent.
    """
    scheme, _, session_hex = ws.headers.get("authorization", "").partition(" ")
    try:
        if scheme != "Bearer":
            raise SmallSeaSessionNotFoundExn("Missing or invalid Authorization header")
        app.state.backend._lookup_session(session_hex)
    except SmallSeaSessionNotFoundExn:
        await ws.close(code=1008)
        return
    await ws.accept()

    async def attach(session, incoming=None):
        async def from_app():
            try:
                while True:
                    message = await ws.receive()
                    if message["type"] == "websocket.disconnect":
                        break
                    data = message.get("bytes")
                    problem = "not_bytes" if data is None else (
                        live.send(session, data) if session.outgoing else "receiving_only")
                    if problem:
                        await ws.send_json({"not_sent": problem})
            except (WebSocketDisconnect, RuntimeError):
                pass  # it closed while we were answering
            session.end("stopped_here")

        async def to_app():
            async for data in incoming:
                await ws.send_bytes(data)

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(from_app)
            if incoming is not None:
                tasks.start_soon(to_app)
            while session.ended_because is None:  # the last state is sent below
                changed = session.changed
                await ws.send_json(live.describe(session))
                await changed.wait()

    live = app.state.live
    try:
        request = await ws.receive_json()
        if "accept" in request:
            last = await live.accept(session_hex, str(request["accept"]), attach)
        else:
            to = bytes.fromhex(request["to"]).hex()
            last = await live.offer(session_hex, to, float(request["until"]), attach)
    except WebSocketDisconnect:
        return
    except (KeyError, TypeError, ValueError):
        last = {"state": "ended", "ended_because": "malformed_request"}
    except (LiveRefused, CloudStorageRequiredExn) as exn:
        because = str(exn) if isinstance(exn, LiveRefused) else "cloud_storage_required"
        last = {"state": "ended", "ended_because": because}
    try:
        await ws.send_json(last)
        await ws.close()
    except (WebSocketDisconnect, RuntimeError):
        pass  # the app has gone


@app.post("/manager/team_changed")
async def manager_team_changed(session_hex: str = Depends(_require_manager_session_hex)):
    """Check for changes now, because the Manager has changed what this device knows of a team.

    New facts can make a teammate's earlier push readable, and apps may be
    waiting for them. Answers before the check has finished.
    """
    task_group = getattr(app.state, "task_group", None)
    if task_group is not None:  # else the lifespan is not running (e.g. tests that skip it)
        task_group.start_soon(_run_watcher_pass, app)
    return {"ok": True}
