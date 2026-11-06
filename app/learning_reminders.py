"""Explicit daily recall reminders, guarded again immediately before delivery."""

import json
import os
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.calendar_reminders import in_quiet, valid_destination
from app.db import db, revision
from app.privacy import active

MAX_DISCARDED_RETRIES = 3


def reminder_key(c, user, day):
    """Retry only a proven pre-send discard; never retry an ambiguous delivery."""
    base = "learning-reminder:" + day
    for attempt in range(MAX_DISCARDED_RETRIES + 1):
        key = base if not attempt else f"{base}:retry:{attempt}"
        job = c.execute(
            "SELECT status,result FROM jobs WHERE user_id=? AND dedupe_key=?", (user, key)
        ).fetchone()
        if not job:
            return key, False
        if job["status"] in ("pending", "running"):
            return None, True
        if job["status"] != "completed":
            return None, False
        try:
            result = json.loads(job["result"])
        except (ValueError, TypeError):
            return None, False
        if result != {"status": "discarded"}:
            return None, False
    return None, False


def settings(user):
    with db(read_only=True) as c:
        active(c, user)
        row = c.execute(
            "SELECT enabled,source_id,channel_id,timezone,reminder_time,quiet_start,quiet_end,version FROM learning_reminders WHERE user_id=?",
            (user,),
        ).fetchone()
        return dict(row) if row else {"enabled": False, "version": 0}


def configure(
    user,
    source_id,
    channel_id,
    timezone_name,
    reminder_time,
    quiet_start,
    quiet_end,
    expected_version,
    binding=None,
):
    with db(write=True) as c:
        revision(c, user)
        if binding is not None:
            from app.telegram_navigation import access

            if not access(c, user, *binding) or (source_id, channel_id) != binding:
                raise HTTPException(403, "Private chat is no longer bound")
        if not valid_destination(c, user, source_id, channel_id):
            raise HTTPException(403, "Reminder destination must be a linked private agent chat")
        row = c.execute(
            "SELECT version FROM learning_reminders WHERE user_id=?", (user,)
        ).fetchone()
        old_version = row["version"] if row else 0
        if old_version != expected_version:
            raise HTTPException(409, "Reminder settings changed; reload them")
        version = old_version + 1
        c.execute(
            "INSERT INTO learning_reminders VALUES(?,1,?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET enabled=1,source_id=excluded.source_id,channel_id=excluded.channel_id,timezone=excluded.timezone,reminder_time=excluded.reminder_time,quiet_start=excluded.quiet_start,quiet_end=excluded.quiet_end,version=excluded.version,next_check=excluded.next_check",
            (
                user,
                source_id,
                channel_id,
                timezone_name,
                reminder_time,
                quiet_start,
                quiet_end,
                version,
                time.time(),
            ),
        )
        c.execute("DELETE FROM learning_reminder_scans WHERE user_id=?", (user,))
        return {"enabled": True, "version": version}


def disable(user, expected_version, binding=None):
    with db(write=True) as c:
        revision(c, user)
        if binding is not None:
            from app.telegram_navigation import access

            if not access(c, user, *binding):
                raise HTTPException(403, "Private chat is no longer bound")
        row = c.execute(
            "SELECT version,enabled FROM learning_reminders WHERE user_id=?", (user,)
        ).fetchone()
        old = row["version"] if row else 0
        if old != expected_version:
            raise HTTPException(409, "Reminder settings changed; reload them")
        c.execute("DELETE FROM learning_reminder_scans WHERE user_id=?", (user,))
        if not row:
            return {"enabled": False, "version": 0}
        if row["enabled"]:
            c.execute(
                "UPDATE learning_reminders SET enabled=0,version=version+1 WHERE user_id=? AND version=?",
                (user, old),
            )
            old += 1
        return {"enabled": False, "version": old}


def schedule_due(c, now=None):
    """At most one notice per local day, with bounded work and fair polling."""
    from app.learning_linked import scan_due
    from app.runtime import deployment_mode
    from app.service import enqueue

    if deployment_mode() == "local" or os.getenv("KNOWLY_OFFLINE") == "1":
        return 0
    now = time.time() if now is None else now
    rows = c.execute(
        "SELECT n.* FROM learning_reminders n LEFT JOIN runtime_preferences r ON r.user_id=n.user_id WHERE n.enabled=1 AND n.next_check<=? AND (r.mode IS NULL OR r.mode<>'local') AND NOT EXISTS(SELECT 1 FROM account_erasure e WHERE e.user_id=n.user_id) AND EXISTS(SELECT 1 FROM learning_cards k WHERE k.user_id=n.user_id AND k.archived=0 AND k.due_at<=?) ORDER BY n.next_check,n.user_id LIMIT 20",
        (now, now),
    ).fetchall()
    count = 0
    for row in rows:
        update = c.execute(
            "UPDATE learning_reminders SET next_check=? WHERE user_id=? AND enabled=1 AND version=? AND next_check<=?",
            (now + 300, row["user_id"], row["version"], now),
        )
        if not update.rowcount:
            continue
        local = datetime.fromtimestamp(now, timezone.utc).astimezone(ZoneInfo(row["timezone"]))
        if (
            local.strftime("%H:%M") < row["reminder_time"]
            or in_quiet(local, row["timezone"], row["quiet_start"], row["quiet_end"])
            or not valid_destination(c, row["user_id"], row["source_id"], row["channel_id"])
        ):
            continue
        day = local.date().isoformat()
        key, pending = reminder_key(c, row["user_id"], day)
        if not key:
            c.execute("DELETE FROM learning_reminder_scans WHERE user_id=?", (row["user_id"],))
            c.execute(
                "UPDATE learning_reminders SET next_check=? WHERE user_id=? AND version=?",
                (now + (30 if pending else 3600), row["user_id"], row["version"]),
            )
            continue
        cursor = c.execute(
            "SELECT settings_version,local_day,scan_until,after_due,after_id FROM learning_reminder_scans WHERE user_id=?",
            (row["user_id"],),
        ).fetchone()
        if (
            cursor
            and cursor["settings_version"] == row["version"]
            and cursor["local_day"] == day
            and cursor["scan_until"] <= now
        ):
            scan_until = cursor["scan_until"]
            after = (cursor["after_due"], cursor["after_id"])
        else:
            scan_until, after = now, None
        result = scan_due(c, row["user_id"], scan_until, after)
        if result["card"] is None:
            if result["after"]:
                end = result["after"]
                c.execute(
                    "INSERT INTO learning_reminder_scans VALUES(?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET settings_version=excluded.settings_version,local_day=excluded.local_day,scan_until=excluded.scan_until,after_due=excluded.after_due,after_id=excluded.after_id",
                    (row["user_id"], row["version"], day, scan_until, end["due_at"], end["id"]),
                )
                c.execute(
                    "UPDATE learning_reminders SET next_check=? WHERE user_id=? AND version=?",
                    (now + 5, row["user_id"], row["version"]),
                )
            else:
                c.execute("DELETE FROM learning_reminder_scans WHERE user_id=?", (row["user_id"],))
            continue
        card = result["card"]
        payload = {
            "source_id": row["source_id"],
            "channel_id": row["channel_id"],
            "text": "📖 Есть карточки для повторения. Откройте раздел «Повторение», когда будет удобно.",
            "context_origins": [],
            "reply_markup": {
                "inline_keyboard": [[{"text": "📖 Повторение", "callback_data": "k:review"}]]
            },
            "learning_reminder": {"day": day, "settings_version": row["version"]},
            "learning_reminder_card": {"id": card["id"], "version": card["version"]},
        }
        c.execute("SAVEPOINT learning_reminder_job")
        try:
            enqueue(c, row["user_id"], "reply", payload, key)
            c.execute("DELETE FROM learning_reminder_scans WHERE user_id=?", (row["user_id"],))
            c.execute(
                "UPDATE learning_reminders SET next_check=? WHERE user_id=? AND version=?",
                (now + 30, row["user_id"], row["version"]),
            )
            count += 1
        except HTTPException as error:
            c.execute("ROLLBACK TO SAVEPOINT learning_reminder_job")
            if error.status_code not in (403, 429):
                raise
        finally:
            c.execute("RELEASE SAVEPOINT learning_reminder_job")
    return count


def allowed(c, user, payload, now=None):
    from app.learning_linked import has_due, resolve

    marker = payload.get("learning_reminder")
    if (
        not isinstance(marker, dict)
        or set(marker) != {"day", "settings_version"}
        or not isinstance(marker["day"], str)
        or type(marker["settings_version"]) is not int
    ):
        return False
    row = c.execute("SELECT * FROM learning_reminders WHERE user_id=?", (user,)).fetchone()
    if (
        not row
        or not row["enabled"]
        or row["version"] != marker["settings_version"]
        or row["source_id"] != payload.get("source_id")
        or row["channel_id"] != payload.get("channel_id")
    ):
        return False
    now = time.time() if now is None else now
    local = datetime.fromtimestamp(now, timezone.utc).astimezone(ZoneInfo(row["timezone"]))
    if (
        local.date().isoformat() != marker["day"]
        or local.strftime("%H:%M") < row["reminder_time"]
        or in_quiet(local, row["timezone"], row["quiet_start"], row["quiet_end"])
    ):
        return False
    if not valid_destination(c, user, row["source_id"], row["channel_id"]):
        return False
    if "learning_reminder_card" not in payload:
        return has_due(c, user, now)  # An older queued reminder, created before this build.
    selected = payload["learning_reminder_card"]
    if (
        not isinstance(selected, dict)
        or set(selected) != {"id", "version"}
        or not isinstance(selected["id"], str)
        or not 1 <= len(selected["id"]) <= 100
        or type(selected["version"]) is not int
        or selected["version"] < 1
    ):
        return False
    card = c.execute(
        "SELECT * FROM learning_cards WHERE user_id=? AND id=? AND archived=0 AND due_at<=? AND version=?",
        (user, selected["id"], now, selected["version"]),
    ).fetchone()
    if not card:
        return False
    try:
        resolve(c, user, card)
    except HTTPException as error:
        if error.status_code in (403, 404, 409):
            return False
        raise
    return True
