"""Periodic reconciliation: stale plan previews and Graph subscription renewal."""

import json
import threading
import time
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException

from app.db import db
from app.service import enqueue

_draft_cleanup_lock = threading.Lock()
_draft_cleanup_next = 0.0


def historical_plan(c, user, row, now=None):
    """Saved past days are immutable, including jobs queued before midnight."""
    try:
        content = json.loads(row["content"])
        if not isinstance(content, dict):
            return True
        zone = content.get("timezone")
        if not zone:
            timetable = c.execute(
                "SELECT timezone FROM schedules WHERE user_id=?", (user,)
            ).fetchone()
            zone = timetable["timezone"] if timetable else None
        if not zone:
            return True  # An unverifiable legacy snapshot must not be overwritten.
        today = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(zone)).date()
        return date.fromisoformat(row["plan_date"]) < today
    except (ValueError, TypeError, KeyError, ZoneInfoNotFoundError):
        return True


def schedule(c, user, kind, payload, key):
    c.execute("SAVEPOINT watch_job")
    try:
        # A failed/discarded reconciliation must not suppress the same source or
        # plan forever. Keep terminal receipts, charge a fresh enqueue, and retry
        # at most once per five minutes after the latest attempt's backoff.
        escaped = key.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        latest = c.execute(
            "SELECT status,available_at FROM jobs WHERE user_id=? AND kind=? AND (dedupe_key=? OR dedupe_key LIKE ? ESCAPE '!') ORDER BY available_at DESC LIMIT 1",
            (user, kind, key, escaped + ":retry:%"),
        ).fetchone()
        if latest:
            if (
                latest["status"] in ("pending", "running")
                or time.time() - latest["available_at"] < 300
            ):
                return
            key += ":retry:" + str(int(time.time()) // 300)
        enqueue(c, user, kind, payload, key)
    except HTTPException as error:
        c.execute("ROLLBACK TO SAVEPOINT watch_job")
        if error.status_code not in (403, 429):
            raise
    finally:
        c.execute("RELEASE SAVEPOINT watch_job")


def purge_expired_oauth(c, now=None):
    # Bound each pass on both databases; the expiry index supports the scan.
    return c.execute(
        "DELETE FROM calendar_oauth_sessions WHERE id IN "
        "(SELECT id FROM calendar_oauth_sessions WHERE expires_at<=? ORDER BY expires_at,id LIMIT 100)",
        (time.time() if now is None else now,),
    ).rowcount


def redact_terminal_drafts(c):
    # Older versions left the plaintext delivery payload after completion.
    # Pending/running and failed jobs remain intact for safe retry and inspection.
    return c.execute(
        "UPDATE jobs SET payload='{}' WHERE kind='reply' "
        "AND status IN ('completed','cancelled','delivery_unknown') "
        "AND substr(dedupe_key,1,14)='agent-message:' AND id IN ("
        "SELECT id FROM jobs WHERE kind='reply' "
        "AND status IN ('completed','cancelled','delivery_unknown') "
        "AND substr(dedupe_key,1,14)='agent-message:' AND payload<>'{}' "
        "ORDER BY available_at,id LIMIT 100)"
    ).rowcount


def retry_staged_cleanup(c, now=None):
    """Requeue exhausted cleanup attempts without bypassing queue capacity."""
    from app.documents import STAGED_CLEANUP_PREFIX
    from app.queueing import is_capacity_error, remaining

    now = time.time() if now is None else now
    rows = c.execute(
        "SELECT j.id,j.user_id FROM jobs j WHERE j.kind='delete_original' "
        "AND j.status='failed' AND j.available_at<=? AND substr(j.dedupe_key,1,?)=? "
        "AND NOT EXISTS(SELECT 1 FROM account_erasure e WHERE e.user_id=j.user_id) "
        "ORDER BY j.available_at,j.id LIMIT 10",
        (now, len(STAGED_CLEANUP_PREFIX), STAGED_CLEANUP_PREFIX),
    ).fetchall()
    count = 0
    for row in rows:
        try:
            if remaining(c, row["user_id"], "delete_original") <= 0:
                # Move a full account behind other candidates so it cannot
                # starve their cleanup indefinitely.
                c.execute(
                    "UPDATE jobs SET available_at=? WHERE id=? AND user_id=? AND status='failed'",
                    (now + 60, row["id"], row["user_id"]),
                )
                continue
        except HTTPException as error:
            if is_capacity_error(error):
                break
            raise
        count += c.execute(
            "UPDATE jobs SET status='pending',attempts=0,error=NULL,available_at=?,"
            "lease_until=NULL,lease_token=NULL WHERE id=? AND user_id=? AND status='failed'",
            (now, row["id"], row["user_id"]),
        ).rowcount
    return count


def draft_cleanup_due():
    global _draft_cleanup_next
    now = time.monotonic()
    with _draft_cleanup_lock:
        if now < _draft_cleanup_next:
            return False
        _draft_cleanup_next = now + 60
        return True


def invalidate_legacy_plans():
    # Run once at new-worker startup. An old worker may have recomputed a plan
    # between the additive DB migration and deployment of the new application.
    with db(write=True) as c:
        purge_expired_oauth(c)
        for row in c.execute(
            "SELECT id,user_id,plan_date,content FROM plans WHERE base_revision<>-1"
        ).fetchall():
            if (
                not historical_plan(c, row["user_id"], row)
                and json.loads(row["content"]).get("engine_version") != 2
            ):
                c.execute("UPDATE plans SET base_revision=-1 WHERE id=?", (row["id"],))


def tick():
    with db(write=True) as c:
        from app.worker_health import clock

        purge_expired_oauth(c)
        if draft_cleanup_due():
            redact_terminal_drafts(c)
            retry_staged_cleanup(c)
        c.execute(
            "DELETE FROM outbound_limits WHERE updated_at<"
            + clock(c)
            + "-86400 AND blocked_until<"
            + clock(c)
        )
        for row in c.execute(
            "SELECT p.id,p.user_id,p.plan_date,p.content,s.revision FROM plans p JOIN user_state s ON s.user_id=p.user_id WHERE p.base_revision<>s.revision AND NOT EXISTS(SELECT 1 FROM account_erasure e WHERE e.user_id=p.user_id) ORDER BY p.user_id,p.plan_date"
        ).fetchall():
            if historical_plan(c, row["user_id"], row):
                continue
            schedule(
                c,
                row["user_id"],
                "replan",
                {"plan_id": row["id"]},
                f"replan:{row['id']}:{row['revision']}",
            )
        rows = c.execute(
            "SELECT s.id,s.user_id,s.source_id,s.expires_at FROM subscriptions s JOIN source_options o ON o.source_id=s.source_id AND o.user_id=s.user_id WHERE o.enabled=1 AND s.expires_at<?",
            (time.time() + 600,),
        ).fetchall()
        for row in rows:
            schedule(
                c,
                row["user_id"],
                "renew",
                {"source_id": row["source_id"], "subscription_id": row["id"]},
                f"renew:{row['id']}:{row['expires_at']}",
            )
        from app.calendar_graph_watch import enqueue_due
        from app.calendar_reminders import due, flush_changes
        from app.learning_reminders import schedule_due
        from app.proactive_agent import tick_proactive

        due(c)
        flush_changes(c)
        enqueue_due(c)
        schedule_due(c)
        tick_proactive(c)
        try:
            c.execute("SAVEPOINT web_watcher_tick")
            from app.web_watcher import poll_due_watch_targets

            poll_due_watch_targets(c)
            c.execute("RELEASE SAVEPOINT web_watcher_tick")
        except Exception:
            c.execute("ROLLBACK TO SAVEPOINT web_watcher_tick")
