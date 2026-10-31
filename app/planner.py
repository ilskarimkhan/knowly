import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.models import Schedule
from app.study_progress import SELECT_FIELDS as PROGRESS_FIELDS


def wall(day, value, zone):
    naive = datetime.combine(day, value)
    aware = naive.replace(tzinfo=zone)
    # Reject DST gaps and repeated hours rather than quietly choosing a fold.
    if (
        aware.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) != naive
        or aware.utcoffset() != aware.replace(fold=1).utcoffset()
    ):
        raise HTTPException(
            422, "Ambiguous or nonexistent local timetable time; use a different interval"
        )
    return aware.astimezone(timezone.utc)


def subtract(windows, busy):
    for left, right in busy:
        result = []
        for start, end in windows:
            if right <= start or left >= end:
                result.append((start, end))
                continue
            if start < left:
                result.append((start, left))
            if right < end:
                result.append((right, end))
        windows = result
    return windows


def load_schedule(c, user):
    row = c.execute(
        "SELECT s.*,d.blocked,d.exceptions FROM schedules s LEFT JOIN schedule_details d ON d.user_id=s.user_id WHERE s.user_id=?",
        (user,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "Configure timetable first")
    return Schedule(
        timezone=row["timezone"],
        available_windows=json.loads(row["slots"]),
        blocked_windows=json.loads(row["blocked"]) if row["blocked"] else [],
        exceptions=json.loads(row["exceptions"]) if row["exceptions"] else [],
    )


def tasks_for(c, user):
    from app.study_progress_sync import require_known_progress

    require_known_progress(c, user)
    rows = c.execute(
        "SELECT t.*,"
        + PROGRESS_FIELDS
        + ",d.status,d.subject,d.exam_weight,d.not_before FROM tasks t LEFT JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id WHERE t.user_id=? AND (d.status IS NULL OR d.status NOT IN ('completed','cancelled','needs_review'))",
        (user,),
    ).fetchall()
    return [dict(r) for r in rows if r["status"] not in ("completed", "cancelled", "needs_review")]


def _parse_utc(value, fallback=None):
    if not value:
        return fallback
    dt = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def make_plan(
    schedule, tasks, day, now=None, max_steps=None, exclude=None, reserved=None, occupied=None
):
    now = _parse_utc(now, datetime.now(timezone.utc))
    zone = ZoneInfo(schedule.timezone)
    windows = [
        (max(wall(day, s.start, zone), now), wall(day, s.end, zone))
        for s in schedule.available_windows
        if s.weekday == day.weekday()
    ]
    windows = [w for w in windows if w[0] < w[1]]
    busy = [
        (wall(day, s.start, zone), wall(day, s.end, zone))
        for s in schedule.blocked_windows
        if s.weekday == day.weekday()
    ]
    busy += [
        (wall(day, s.start, zone), wall(day, s.end, zone))
        for s in schedule.exceptions
        if s.date == day
    ]
    windows = sorted(subtract(windows, busy + list(occupied or ())))
    steps, unscheduled = [], []

    def priority(t):
        # A soft exam preference must not consume capacity needed by an earlier
        # hard deadline. Compare UTC instants across timezones.
        return (_parse_utc(t["deadline"]), -(t.get("exam_weight") or 0), t["id"])

    for task in sorted(tasks, key=priority):
        if task["id"] in (exclude or set()):
            continue
        remaining = max(
            0,
            task.get("remaining_minutes", task["minutes"]) - (reserved or {}).get(task["id"], 0),
        )
        if not remaining:
            continue
        deadline = _parse_utc(task["deadline"])
        not_before = _parse_utc(task.get("not_before"), now)
        scheduled = 0
        free = []
        for left, right in windows:
            while remaining and (max_steps is None or len(steps) < max_steps):
                start = max(left, not_before)
                capacity = int((min(right, deadline) - start).total_seconds() // 60)
                minutes = min(remaining, 45, capacity)
                if minutes <= 0 or (minutes < 5 and minutes < remaining):
                    break
                end = start + timedelta(minutes=minutes)
                if end <= min(right, deadline):
                    steps.append(
                        {
                            "task_id": task["id"],
                            "title": task["title"],
                            "subject": task.get("subject") or "General",
                            "start": start.isoformat(),
                            "end": end.isoformat(),
                            "step_order": len(steps) + 1,
                            "status": "scheduled",
                            "duration_minutes": minutes,
                            "reason": "deadline_then_exam_priority",
                        }
                    )
                    # Retain the prefix for other tasks with an earlier not_before.
                    if left < start:
                        free.append((left, start))
                    left = end
                    remaining -= minutes
                    scheduled += minutes
            if left < right:
                free.append((left, right))
        windows = free
        if remaining:
            if deadline <= now:
                reason = "deadline_passed"
                explanation = "Срок сдачи уже прошёл"
            elif not_before >= deadline:
                reason = "no_capacity_before_deadline_or_step_limit"
                explanation = "Время начала (перенос) позже срока сдачи"
            elif scheduled > 0:
                reason = "no_capacity_before_deadline_or_step_limit"
                explanation = f"Частично запланировано ({scheduled} мин), не хватило окон на оставшиеся {remaining} мин"
            elif not any(w[0] < min(w[1], deadline) for w in windows):
                reason = "no_capacity_before_deadline_or_step_limit"
                explanation = "В этот день нет доступных учебных окон до срока сдачи"
            else:
                reason = "no_capacity_before_deadline_or_step_limit"
                explanation = "Учебные окна до срока сдачи заняты другими задачами"

            unscheduled.append(
                {
                    "task_id": task["id"],
                    "title": task.get("title", ""),
                    "deadline": deadline.isoformat(),
                    "reason": reason,
                    "explanation": explanation,
                    "remaining_minutes": remaining,
                    "scheduled_minutes": scheduled,
                }
            )
    steps.sort(key=lambda s: s["start"])
    for i, s in enumerate(steps):
        s["step_order"] = i + 1
    return {
        "plan_date": day.isoformat(),
        "timezone": schedule.timezone,
        "steps": steps,
        "unscheduled": unscheduled,
        "persisted": False,
        "max_session_minutes": 45,
        "engine_version": 2,
    }


def step_minutes(steps):
    result = {}
    for step in steps:
        minutes = int(
            (
                datetime.fromisoformat(step["end"]) - datetime.fromisoformat(step["start"])
            ).total_seconds()
            // 60
        )
        result[step["task_id"]] = result.get(step["task_id"], 0) + max(0, minutes)
    return result


def plan_period(c, user, day, count=1, now=None, rebuild=None, *, _locked_snapshot=None):
    """Current saved days reserve minutes; stale snapshots never reserve work.

    Writes/save/replan take the same per-account revision lock, so concurrent
    daily saves cannot both allocate the same remaining minutes.
    """
    from app.db import revision

    if _locked_snapshot is None:
        current = revision(c, user)
        schedule, tasks = load_schedule(c, user), tasks_for(c, user)
    else:
        # Internal optimization only: caller must already hold the account
        # revision lock on this same transaction and supply unfiltered tasks.
        current, schedule, tasks = _locked_snapshot
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo(schedule.timezone)).date()
    stale = c.execute(
        "SELECT s.id FROM calendar_sources s JOIN calendar_graph_watch w ON w.source_id=s.id AND w.user_id=s.user_id "
        "WHERE s.user_id=? AND s.enabled=1 AND (w.last_error IS NOT NULL OR "
        "(w.enabled=1 AND w.last_success_at<?-CASE WHEN w.interval_minutes*120>3600 THEN w.interval_minutes*120 ELSE 3600 END)) LIMIT 1",
        (user, now.timestamp()),
    ).fetchone()
    if stale:
        raise HTTPException(409, {"code": "CALENDAR_STALE", "calendar_id": stale["id"]})
    from app.security import decrypt

    window_start = wall(day, datetime.min.time(), ZoneInfo(schedule.timezone)).timestamp()
    window_end = wall(
        day + timedelta(days=count), datetime.min.time(), ZoneInfo(schedule.timezone)
    ).timestamp()
    graph_states = c.execute(
        "SELECT s.id,g.ciphertext FROM calendar_sources s JOIN calendar_graph_state g "
        "ON g.user_id=s.user_id AND g.source_id=s.id WHERE s.user_id=? AND s.enabled=1",
        (user,),
    ).fetchall()
    for item in graph_states:
        try:
            graph = json.loads(decrypt(item["ciphertext"]))
            if type(graph.get("start_at")) not in (int, float) or type(graph.get("end_at")) not in (
                int,
                float,
            ):
                raise ValueError()
            if window_start < graph["start_at"] or window_end > graph["end_at"]:
                raise HTTPException(
                    409, {"code": "CALENDAR_OUTSIDE_WINDOW", "calendar_id": item["id"]}
                )
        except (ValueError, TypeError):
            raise HTTPException(
                409, {"code": "CALENDAR_WINDOW_INVALID", "calendar_id": item["id"]}
            ) from None
    # Fixed UTC bounds include all timezone offsets; subtract() clips to each day.
    start_bound = datetime.combine(day, datetime.min.time(), timezone.utc) - timedelta(days=2)
    end_bound = start_bound + timedelta(days=count + 4)
    calendar_rows = c.execute(
        "SELECT e.start_at,e.end_at FROM calendar_events e JOIN calendar_sources s "
        "ON s.id=e.source_id AND s.user_id=e.user_id WHERE e.user_id=? AND s.enabled=1 "
        "AND e.end_at>? AND e.start_at<? LIMIT 10001",
        (user, start_bound.timestamp(), end_bound.timestamp()),
    ).fetchall()
    if len(calendar_rows) > 10000:
        raise HTTPException(413, "Calendar window exceeds planning limit")
    calendar_busy = [
        (
            datetime.fromtimestamp(row["start_at"], timezone.utc),
            datetime.fromtimestamp(row["end_at"], timezone.utc),
        )
        for row in calendar_rows
    ]
    saved = {}
    expired_days = set()
    reserved = {}
    for row in c.execute(
        "SELECT * FROM plans WHERE user_id=? AND base_revision=? AND plan_date>=? ORDER BY plan_date",
        (user, current, today.isoformat()),
    ).fetchall():
        if row["plan_date"] in (rebuild or set()):
            continue
        content = json.loads(row["content"])
        if content.get("engine_version") != 2:
            continue
        upcoming = [s for s in content["steps"] if datetime.fromisoformat(s["end"]) > now]
        if len(upcoming) != len(content["steps"]):
            expired_days.add(row["plan_date"])
        # Stored plans are history; active previews must not present ended
        # sessions as future work. Passing time alone does not complete a task.
        content.update(
            id=row["id"], version=row["version"], persisted=True, revision=current, steps=upcoming
        )
        saved[row["plan_date"]] = content
        for ident, minutes in step_minutes(upcoming).items():
            reserved[ident] = reserved.get(ident, 0) + minutes
    days = []
    for offset in range(count):
        target = day + timedelta(days=offset)
        existing = saved.get(target.isoformat())
        occupied = calendar_busy + (
            [
                (datetime.fromisoformat(step["start"]), datetime.fromisoformat(step["end"]))
                for step in existing["steps"]
            ]
            if existing
            else []
        )
        result = make_plan(schedule, tasks, target, now=now, reserved=reserved, occupied=occupied)
        result["revision"] = current
        for ident, minutes in step_minutes(result["steps"]).items():
            reserved[ident] = reserved.get(ident, 0) + minutes
        if existing:
            if not result["steps"] and target.isoformat() not in expired_days:
                days.append(existing)
                continue
            # Keep the user's remaining saved sessions in place, and refill only
            # free capacity. This projection does not overwrite persisted history.
            result["steps"] = sorted(existing["steps"] + result["steps"], key=lambda s: s["start"])
            for index, step in enumerate(result["steps"], 1):
                step["step_order"] = index
            result.update(id=existing["id"], version=existing["version"], active_projection=True)
        days.append(result)
    return days
