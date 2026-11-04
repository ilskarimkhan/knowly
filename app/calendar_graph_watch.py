"""Explicit delegated Graph polling with encrypted refresh credentials."""

import json
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx
from fastapi import HTTPException

from app.blocking import run
from app.calendar_sources import source
from app.db import db, revision
from app.http_client import http_client
from app.security import decrypt, encrypt


def require_watch(c, user, ident, version):
    from app.privacy import active

    active(c, user)
    row = c.execute(
        "SELECT * FROM calendar_graph_watch WHERE user_id=? AND source_id=?", (user, ident)
    ).fetchone()
    if not row or not row["enabled"] or row["version"] != version:
        raise HTTPException(403, "Calendar monitoring was revoked or changed")
    return row


def configure(user, ident, body):
    with db(write=True) as c:
        return configure_in_transaction(c, user, ident, body)


def configure_in_transaction(c, user, ident, body, *, binding=None, expected_version=None):
    revision(c, user)
    from app.calendar_sources import require_binding

    require_binding(c, user, binding)
    parent = source(c, user, ident)
    state = c.execute(
        "SELECT ciphertext FROM calendar_graph_state WHERE user_id=? AND source_id=?",
        (user, ident),
    ).fetchone()
    if not parent["enabled"] or not state:
        raise HTTPException(409, "Connect and confirm a Graph calendar first")
    graph = json.loads(decrypt(state["ciphertext"]))
    if type(graph.get("synced_at")) not in (int, float):
        raise HTTPException(409, "Graph synchronization time is unavailable")
    old = c.execute(
        "SELECT version FROM calendar_graph_watch WHERE user_id=? AND source_id=?",
        (user, ident),
    ).fetchone()
    old_version = old["version"] if old else 0
    if expected_version is not None and old_version != expected_version:
        raise HTTPException(409, "Calendar monitoring changed; restart connection")
    version = old_version + 1
    credentials = {
        "client_id": str(body.client_id),
        "tenant": body.tenant,
        "refresh_token": body.refresh_token.get_secret_value(),
        "client_secret": body.client_secret.get_secret_value() if body.client_secret else None,
    }
    c.execute(
        "INSERT INTO calendar_graph_watch VALUES(?,?,?,?,?,?,?,?,NULL) ON CONFLICT(user_id,source_id) DO UPDATE SET enabled=1,ciphertext=excluded.ciphertext,version=excluded.version,next_poll=excluded.next_poll,interval_minutes=excluded.interval_minutes,last_success_at=excluded.last_success_at,last_error=NULL",
        (
            user,
            ident,
            1,
            encrypt(json.dumps(credentials)),
            version,
            time.time(),
            body.interval_minutes,
            graph["synced_at"],
        ),
    )
    return {"enabled": True, "version": version, "interval_minutes": body.interval_minutes}


def disable(user, ident, *, binding=None, expected_version=None):
    with db(write=True) as c:
        revision(c, user)
        from app.calendar_sources import require_binding

        require_binding(c, user, binding)
        source(c, user, ident)
        current = c.execute(
            "SELECT version FROM calendar_graph_watch WHERE user_id=? AND source_id=?",
            (user, ident),
        ).fetchone()
        if (
            expected_version is not None
            and (current["version"] if current else 0) != expected_version
        ):
            raise HTTPException(409, "Calendar monitoring changed; refresh it")
        c.execute(
            "UPDATE calendar_graph_watch SET enabled=0,ciphertext='',version=version+1,last_error=NULL WHERE user_id=? AND source_id=? AND (enabled=1 OR last_error IS NOT NULL)",
            (user, ident),
        )
        c.execute(
            "DELETE FROM calendar_oauth_sessions WHERE user_id=? AND source_id=? AND status<>'applied'",
            (user, ident),
        )
    return {"enabled": False}


def status(user, ident):
    with db(read_only=True) as c:
        source(c, user, ident)
        row = c.execute(
            "SELECT enabled,version,next_poll,interval_minutes,last_success_at,last_error,ciphertext FROM calendar_graph_watch WHERE user_id=? AND source_id=?",
            (user, ident),
        ).fetchone()
        if not row:
            return {"enabled": False}
        result = dict(row)
        credentials = result.pop("ciphertext")
        from app.calendar_window import get_policy, policy_version

        settings = json.loads(decrypt(credentials)) if row["enabled"] else {}
        result["window_policy"] = get_policy(settings)
        result["window_policy_version"] = policy_version(settings)
        state = c.execute(
            "SELECT ciphertext FROM calendar_graph_state WHERE user_id=? AND source_id=?",
            (user, ident),
        ).fetchone()
        if state:
            graph = json.loads(decrypt(state["ciphertext"]))
            result["coverage_start"] = graph.get("start_at")
            result["coverage_end_exclusive"] = graph.get("end_at")
        result["stale"] = bool(
            row["last_error"]
            or (
                row["enabled"]
                and time.time() - row["last_success_at"] > max(3600, row["interval_minutes"] * 120)
            )
        )
        return result


def enqueue_due(c, now=None):
    import os

    from app.runtime import deployment_mode
    from app.service import enqueue

    if deployment_mode() == "local" or os.getenv("KNOWLY_OFFLINE") == "1":
        return 0
    now = time.time() if now is None else now
    rows = c.execute(
        "SELECT w.user_id,w.source_id,w.version,w.interval_minutes FROM calendar_graph_watch w JOIN calendar_sources s ON s.id=w.source_id AND s.user_id=w.user_id LEFT JOIN runtime_preferences r ON r.user_id=w.user_id WHERE w.enabled=1 AND s.enabled=1 AND w.next_poll<=? AND (r.mode IS NULL OR r.mode<>'local') AND NOT EXISTS(SELECT 1 FROM account_erasure e WHERE e.user_id=w.user_id) ORDER BY w.next_poll,w.user_id LIMIT 100",
        (now,),
    ).fetchall()
    queued = 0
    for row in rows:
        c.execute("SAVEPOINT calendar_graph_schedule")
        try:
            updated = c.execute(
                "UPDATE calendar_graph_watch SET next_poll=? WHERE user_id=? AND source_id=? AND enabled=1 AND version=? AND next_poll<=?",
                (
                    now + row["interval_minutes"] * 60,
                    row["user_id"],
                    row["source_id"],
                    row["version"],
                    now,
                ),
            )
            if updated.rowcount:
                enqueue(
                    c,
                    row["user_id"],
                    "calendar_graph_poll",
                    {"source_id": row["source_id"], "watch_version": row["version"]},
                    f"calendar-graph:{row['source_id']}:{row['version']}:{int(now // 60)}",
                )
                queued += 1
        except HTTPException as error:
            c.execute("ROLLBACK TO SAVEPOINT calendar_graph_schedule")
            if error.status_code not in (403, 429):
                raise
            c.execute(
                "UPDATE calendar_graph_watch SET next_poll=? WHERE user_id=? AND source_id=? AND enabled=1 AND version=?",
                (now + 60, row["user_id"], row["source_id"], row["version"]),
            )
        finally:
            c.execute("RELEASE SAVEPOINT calendar_graph_schedule")
    return queued


def snapshot(user, ident, version):
    from app.runtime import require_network

    require_network(user)
    with db(read_only=True) as c:
        parent = source(c, user, ident)
        row = require_watch(c, user, ident, version)
        if not parent["enabled"]:
            raise HTTPException(403, "Calendar monitoring is disabled")
        state = c.execute(
            "SELECT ciphertext FROM calendar_graph_state WHERE user_id=? AND source_id=?",
            (user, ident),
        ).fetchone()
        if not state:
            raise HTTPException(409, "Graph calendar is not connected")
        return (
            json.loads(decrypt(row["ciphertext"])),
            json.loads(decrypt(state["ciphertext"])),
            parent["timezone"],
            parent["version"],
        )


def rotate(user, ident, version, new_refresh):
    with db(write=True) as c:
        revision(c, user)
        row = require_watch(c, user, ident, version)
        credentials = json.loads(decrypt(row["ciphertext"]))
        credentials["refresh_token"] = new_refresh
        c.execute(
            "UPDATE calendar_graph_watch SET ciphertext=? WHERE user_id=? AND source_id=? AND version=? AND enabled=1",
            (encrypt(json.dumps(credentials)), user, ident, version),
        )


def stop_for_reauthorization(user, ident, version, reason, source_version):
    with db(write=True) as c:
        revision(c, user)
        parent = source(c, user, ident)
        # A queued request must not erase credentials after the user paused or
        # changed the calendar, even if it was enabled again in the meantime.
        if not parent["enabled"] or parent["version"] != source_version:
            return
        c.execute(
            "UPDATE calendar_graph_watch SET enabled=0,ciphertext='',version=version+1,last_error=? WHERE user_id=? AND source_id=? AND enabled=1 AND version=?",
            (reason, user, ident, version),
        )


async def refresh(user, ident, version, credentials):
    await run(snapshot, user, ident, version)
    token_url = "https://login.microsoftonline.com/" + credentials["tenant"] + "/oauth2/v2.0/token"
    form = {
        "client_id": credentials["client_id"],
        "grant_type": "refresh_token",
        "refresh_token": credentials["refresh_token"],
        "scope": "offline_access https://graph.microsoft.com/User.Read https://graph.microsoft.com/Calendars.Read",
    }
    if credentials.get("client_secret"):
        form["client_secret"] = credentials["client_secret"]
    try:
        async with http_client() as client:
            await run(snapshot, user, ident, version)
            async with client.stream(
                "POST", token_url, data=form, follow_redirects=False, timeout=15
            ) as response:
                return await _read_refresh_response(response, user, ident, version)

    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Microsoft authorization is unavailable") from None


async def _read_refresh_response(response, user, ident, version):
    if response.status_code in (400, 401, 403):
        raise HTTPException(
            403,
            {
                "code": "MICROSOFT_AUTH_INVALID",
                "detail": "Microsoft authorization expired; reconnect the calendar",
            },
        )
    if response.status_code != 200:
        raise HTTPException(502, "Microsoft authorization is unavailable")
    data, size = [], 0
    async for part in response.aiter_bytes():
        size += len(part)
        if size > 65536:
            raise HTTPException(502, "Microsoft authorization response is invalid")
        data.append(part)
    value = json.loads(b"".join(data))
    if (
        not isinstance(value, dict)
        or not isinstance(value.get("access_token"), str)
        or not isinstance(value.get("refresh_token"), str)
        or not 10 <= len(value["access_token"]) <= 8192
        or not 10 <= len(value["refresh_token"]) <= 16384
        or any(ch.isspace() for ch in value["access_token"] + value["refresh_token"])
    ):
        raise ValueError()
    await run(rotate, user, ident, version, value["refresh_token"])
    return value["access_token"]


async def execute(user, payload):
    from app.calendar_graph import prepare
    from app.calendar_sources import apply
    from app.calendar_window import next_window, policy_version, require_policy

    ident, version = payload["source_id"], payload["watch_version"]
    source_version = None
    try:
        credentials, state, zone, source_version = await run(snapshot, user, ident, version)
        rolling = next_window(state, zone, credentials)
        policy_revision = policy_version(credentials)
        token = await refresh(user, ident, version, credentials)
        local = ZoneInfo(zone)
        start = datetime.fromtimestamp(state["start_at"], timezone.utc).astimezone(local).date()
        end = datetime.fromtimestamp(state["end_at"], timezone.utc).astimezone(local).date()
        if rolling:
            start, end = rolling

        def guard(c):
            require_policy(c, user, ident, version, policy_revision)

        draft = await prepare(
            user,
            ident,
            token,
            start,
            end,
            watch_version=version,
            extra_guard=guard if rolling else None,
            reset_cursor=bool(rolling),
            replace_window=bool(rolling),
        )
        result = await run(
            apply,
            user,
            ident,
            draft["id"],
            draft["digest"],
            version,
            None,
            guard if rolling else None,
        )
        if rolling:
            result["window_advanced"] = True
            result["coverage_start"] = start.isoformat()
            result["coverage_end_exclusive"] = end.isoformat()
        return result
    except TimeoutError:
        raise HTTPException(504, "Graph calendar request timed out") from None
    except HTTPException as error:
        code = error.detail.get("code") if isinstance(error.detail, dict) else None
        if source_version is not None and code in (
            "GRAPH_AUTH_INVALID",
            "MICROSOFT_AUTH_INVALID",
            "GRAPH_CURSOR_EXPIRED",
        ):
            try:
                await run(
                    stop_for_reauthorization,
                    user,
                    ident,
                    version,
                    "cursor_expired"
                    if code == "GRAPH_CURSOR_EXPIRED"
                    else "reauthorization_required",
                    source_version,
                )
            except HTTPException:
                pass
        raise
