"""Opt-in event reminders with revocation, quiet hours and no ambiguous retries."""

import json
import os
import time
from datetime import datetime, timedelta, timezone
from datetime import time as local_time
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.db import db, revision


def in_quiet(now, timezone_name, quiet_start, quiet_end):
    if not quiet_start or not quiet_end:
        return False
    current = now.astimezone(ZoneInfo(timezone_name)).time().replace(tzinfo=None)
    start, end = local_time.fromisoformat(quiet_start), local_time.fromisoformat(quiet_end)
    return start <= current < end if start < end else current >= start or current < end


def valid_destination(c, user, source_id, channel):
    row = c.execute(
        "SELECT s.channels,o.agent_channels,o.enabled FROM sources s JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id WHERE s.user_id=? AND s.id=?",
        (user, source_id),
    ).fetchone()
    return bool(
        row
        and row["enabled"]
        and channel in json.loads(row["channels"])
        and channel in json.loads(row["agent_channels"])
    )


def configure(user, body, *, binding=None, expected_version=None):
    with db(write=True) as c:
        revision(c, user)
        from app.calendar_sources import require_binding

        require_binding(c, user, binding)
        if binding is not None:
            schedule = c.execute(
                "SELECT timezone FROM schedules WHERE user_id=?", (user,)
            ).fetchone()
            body = body.model_copy(
                update={"timezone": schedule["timezone"] if schedule else "Asia/Qyzylorda"}
            )
        if body.enabled and not valid_destination(c, user, body.source_id, body.channel_id):
            raise HTTPException(403, "Reminder destination must be a linked private agent chat")
        current = c.execute(
            "SELECT version FROM calendar_notifications WHERE user_id=?", (user,)
        ).fetchone()
        if (
            expected_version is not None
            and (current["version"] if current else 0) != expected_version
        ):
            raise HTTPException(409, "Calendar reminders changed; refresh settings")
        version = (current["version"] if current else 0) + 1
        c.execute(
            "INSERT INTO calendar_notifications VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled,source_id=excluded.source_id,channel_id=excluded.channel_id,timezone=excluded.timezone,quiet_start=excluded.quiet_start,quiet_end=excluded.quiet_end,lead_minutes=excluded.lead_minutes,notify_changes=excluded.notify_changes,version=excluded.version",
            (
                user,
                int(body.enabled),
                body.source_id,
                body.channel_id,
                body.timezone,
                body.quiet_start.isoformat() if body.quiet_start else None,
                body.quiet_end.isoformat() if body.quiet_end else None,
                body.lead_minutes,
                int(body.notify_changes),
                version,
            ),
        )
        return {"enabled": body.enabled, "version": version}


def settings(user):
    with db(read_only=True) as c:
        row = c.execute(
            "SELECT enabled,source_id,channel_id,timezone,quiet_start,quiet_end,lead_minutes,notify_changes,version FROM calendar_notifications WHERE user_id=?",
            (user,),
        ).fetchone()
        return dict(row) if row else {"enabled": False}


def disable(user, *, binding=None, expected_version=None):
    with db(write=True) as c:
        revision(c, user)
        from app.calendar_sources import require_binding

        require_binding(c, user, binding)
        current = c.execute(
            "SELECT version FROM calendar_notifications WHERE user_id=?", (user,)
        ).fetchone()
        if (
            expected_version is not None
            and (current["version"] if current else 0) != expected_version
        ):
            raise HTTPException(409, "Calendar reminders changed; refresh settings")
        c.execute(
            "UPDATE calendar_notifications SET enabled=0,version=version+1 WHERE user_id=? AND enabled=1",
            (user,),
        )
    return {"enabled": False}


def due(c, now=None):
    """Schedule once; an ambiguous outbound result never retries automatically."""
    from app.runtime import deployment_mode
    from app.service import enqueue

    if deployment_mode() == "local" or os.getenv("KNOWLY_OFFLINE") == "1":
        return 0

    now = time.time() if now is None else now
    current = datetime.fromtimestamp(now, timezone.utc)
    rows = c.execute(
        "SELECT e.id,e.user_id,e.title,e.start_at,e.fingerprint,e.source_id AS calendar_id,n.source_id,n.channel_id,n.timezone,n.quiet_start,n.quiet_end,n.lead_minutes,n.version FROM calendar_events e JOIN calendar_sources s ON s.id=e.source_id AND s.user_id=e.user_id JOIN calendar_notifications n ON n.user_id=e.user_id LEFT JOIN runtime_preferences r ON r.user_id=e.user_id LEFT JOIN calendar_graph_watch w ON w.user_id=e.user_id AND w.source_id=e.source_id WHERE s.enabled=1 AND n.enabled=1 AND (r.mode IS NULL OR r.mode<>'local') AND (w.source_id IS NULL OR (w.last_error IS NULL AND (w.enabled=0 OR w.last_success_at>=?-CASE WHEN w.interval_minutes*120>3600 THEN w.interval_minutes*120 ELSE 3600 END))) AND e.start_at>? AND e.start_at<=? AND e.start_at - n.lead_minutes*60<=? AND NOT EXISTS(SELECT 1 FROM account_erasure a WHERE a.user_id=e.user_id) AND NOT EXISTS(SELECT 1 FROM jobs j WHERE j.user_id=e.user_id AND j.dedupe_key='calendar-reminder:' || e.id || ':' || e.fingerprint || ':' || CAST(n.version AS TEXT)) ORDER BY e.start_at,e.id LIMIT 10000",
        (now, now, now + 86400, now),
    ).fetchall()
    queued = 0
    for row in rows:
        if in_quiet(
            current, row["timezone"], row["quiet_start"], row["quiet_end"]
        ) or not valid_destination(c, row["user_id"], row["source_id"], row["channel_id"]):
            continue
        display = (
            datetime.fromtimestamp(row["start_at"], timezone.utc)
            .astimezone(ZoneInfo(row["timezone"]))
            .strftime("%d.%m %H:%M")
        )
        payload = {
            "source_id": row["source_id"],
            "channel_id": row["channel_id"],
            "text": f"Событие календаря: {row['title']}\nНачало: {display} ({row['timezone']})",
            "context_origins": [],
            "calendar_reminder": {
                "event_id": row["id"],
                "calendar_id": row["calendar_id"],
                "fingerprint": row["fingerprint"],
                "settings_version": row["version"],
            },
        }
        key = (
            "calendar-reminder:" + row["id"] + ":" + row["fingerprint"] + ":" + str(row["version"])
        )
        c.execute("SAVEPOINT calendar_reminder")
        try:
            enqueue(c, row["user_id"], "reply", payload, key)
            queued += 1
        except HTTPException as error:
            c.execute("ROLLBACK TO SAVEPOINT calendar_reminder")
            if error.status_code not in (403, 429):
                raise
        finally:
            c.execute("RELEASE SAVEPOINT calendar_reminder")
    return queued


def queue_change(c, user, calendar_id, calendar_version, watch_version, counts):
    """Queue a content-free change notice, deferred until quiet hours end."""
    from app.service import enqueue

    row = c.execute(
        "SELECT * FROM calendar_notifications WHERE user_id=? AND enabled=1 AND notify_changes=1",
        (user,),
    ).fetchone()
    if not row or not valid_destination(c, user, row["source_id"], row["channel_id"]):
        return
    now = datetime.now(timezone.utc)
    deliver_at = now
    for _ in range(26 * 60 + 1):
        if not in_quiet(deliver_at, row["timezone"], row["quiet_start"], row["quiet_end"]):
            break
        deliver_at += timedelta(minutes=1)
    else:
        return
    stamp = now.astimezone(ZoneInfo(row["timezone"])).strftime("%d.%m %H:%M")
    payload = {
        "source_id": row["source_id"],
        "channel_id": row["channel_id"],
        "text": f"Изменения календаря ({stamp}): добавлено {counts['added']}, изменено {counts['updated']}, удалено {counts['removed']}.",
        "context_origins": [],
        "calendar_change": {
            "calendar_id": calendar_id,
            "calendar_version": calendar_version,
            "settings_version": row["version"],
            "watch_version": watch_version,
            "created_at": now.timestamp(),
        },
    }
    key = f"calendar-change:{calendar_id}:{calendar_version}:{row['version']}"
    c.execute("SAVEPOINT calendar_change_notice")
    try:
        job = enqueue(c, user, "reply", payload, key)
        c.execute(
            "UPDATE jobs SET available_at=? WHERE user_id=? AND id=? AND status='pending'",
            (deliver_at.timestamp(), user, job),
        )
    except HTTPException as error:
        c.execute("ROLLBACK TO SAVEPOINT calendar_change_notice")
        if error.status_code not in (403, 429):
            raise
    finally:
        c.execute("RELEASE SAVEPOINT calendar_change_notice")


def change_allowed(c, user, payload, now=None):
    marker = payload.get("calendar_change")
    if (
        not isinstance(marker, dict)
        or set(marker)
        != {"calendar_id", "calendar_version", "settings_version", "watch_version", "created_at"}
        or type(marker["created_at"]) not in (int, float)
    ):
        return False
    row = c.execute(
        "SELECT s.enabled AS calendar_enabled,s.version AS calendar_version,n.enabled,n.notify_changes,n.source_id,n.channel_id,n.timezone,n.quiet_start,n.quiet_end,n.version,w.enabled AS watch_enabled,w.version AS watch_version FROM calendar_sources s JOIN calendar_notifications n ON n.user_id=s.user_id JOIN calendar_graph_watch w ON w.user_id=s.user_id AND w.source_id=s.id WHERE s.user_id=? AND s.id=?",
        (user, marker["calendar_id"]),
    ).fetchone()
    now = time.time() if now is None else now
    return bool(
        row
        and row["calendar_enabled"]
        and row["enabled"]
        and row["notify_changes"]
        and row["watch_enabled"]
        and row["calendar_version"] >= marker["calendar_version"]
        and 0 <= now - marker["created_at"] <= 48 * 3600
        and row["version"] == marker["settings_version"]
        and row["watch_version"] == marker["watch_version"]
        and row["source_id"] == payload.get("source_id")
        and row["channel_id"] == payload.get("channel_id")
        and not in_quiet(
            datetime.fromtimestamp(now, timezone.utc),
            row["timezone"],
            row["quiet_start"],
            row["quiet_end"],
        )
        and valid_destination(c, user, row["source_id"], row["channel_id"])
    )


def allowed(c, user, payload, now=None):
    return decision(c, user, payload, now) == "allow"


def decision(c, user, payload, now=None):
    from app.privacy import active

    active(c, user)
    marker = payload.get("calendar_reminder")
    if not isinstance(marker, dict) or set(marker) != {
        "event_id",
        "calendar_id",
        "fingerprint",
        "settings_version",
    }:
        return "discard"
    now = time.time() if now is None else now
    row = c.execute(
        "SELECT e.start_at,e.fingerprint,s.enabled AS calendar_enabled,n.enabled,n.source_id,n.channel_id,n.timezone,n.quiet_start,n.quiet_end,n.version,w.enabled AS watch_enabled,w.last_error,w.last_success_at,w.interval_minutes FROM calendar_events e JOIN calendar_sources s ON s.id=e.source_id AND s.user_id=e.user_id JOIN calendar_notifications n ON n.user_id=e.user_id LEFT JOIN calendar_graph_watch w ON w.user_id=e.user_id AND w.source_id=e.source_id WHERE e.user_id=? AND e.id=? AND s.id=?",
        (user, marker["event_id"], marker["calendar_id"]),
    ).fetchone()
    valid = bool(
        row
        and row["enabled"]
        and row["calendar_enabled"]
        and row["version"] == marker["settings_version"]
        and row["fingerprint"] == marker["fingerprint"]
        and row["start_at"] > now
        and row["source_id"] == payload.get("source_id")
        and row["channel_id"] == payload.get("channel_id")
        and not in_quiet(
            datetime.fromtimestamp(now, timezone.utc),
            row["timezone"],
            row["quiet_start"],
            row["quiet_end"],
        )
        and valid_destination(c, user, row["source_id"], row["channel_id"])
    )
    if not valid:
        return "discard"
    if row["watch_enabled"] is not None and (
        row["last_error"] is not None
        or (
            row["watch_enabled"]
            and row["last_success_at"] < now - max(3600, row["interval_minutes"] * 120)
        )
    ):
        return "defer"
    return "allow"
