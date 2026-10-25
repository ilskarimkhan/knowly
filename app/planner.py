import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.models import Schedule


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
    rows = c.execute(
        "SELECT t.*,d.status,d.subject,d.exam_weight,d.not_before FROM tasks t LEFT JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id WHERE t.user_id=? AND (d.status IS NULL OR d.status NOT IN ('completed','cancelled','needs_review'))",
        (user,),
    ).fetchall()
    return [dict(r) for r in rows if r["status"] not in ("completed", "cancelled", "needs_review")]


def make_plan(schedule, tasks, day, now=None, max_steps=None, exclude=None, reserved=None):
    now = now or datetime.now(timezone.utc)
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
    windows = sorted(subtract(windows, busy))
    steps, unscheduled = [], []

    def priority(t):
        hours = max((datetime.fromisoformat(t["deadline"]) - now).total_seconds() / 3600, 0.25)
        return (-min(4, 24 / hours) - 2 * (t.get("exam_weight") or 0), t["deadline"], t["id"])

    for task in sorted(tasks, key=priority):
        if task["id"] in (exclude or set()):
            continue
        remaining = max(0, task["minutes"] - (reserved or {}).get(task["id"], 0))
        if not remaining:
            continue
        deadline = datetime.fromisoformat(task["deadline"])
        not_before = datetime.fromisoformat(task["not_before"]) if task.get("not_before") else now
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
                            "reason": "deadline_and_exam_priority",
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
            unscheduled.append(
                {
                    "task_id": task["id"],
                    "reason": "deadline_passed"
                    if deadline <= now
                    else "no_capacity_before_deadline_or_step_limit",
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


def plan_period(c, user, day, count=1, now=None, rebuild=None):
    """Current saved days reserve minutes; stale snapshots never reserve work.

    Writes/save/replan take the same per-account revision lock, so concurrent
    daily saves cannot both allocate the same remaining minutes.
    """
    from app.db import revision

    current = revision(c, user)
    schedule, tasks = load_schedule(c, user), tasks_for(c, user)
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo(schedule.timezone)).date()
    saved = {}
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
        content.update(id=row["id"], version=row["version"], persisted=True, revision=current)
        saved[row["plan_date"]] = content
        upcoming = [s for s in content["steps"] if datetime.fromisoformat(s["end"]) > now]
        for ident, minutes in step_minutes(upcoming).items():
            reserved[ident] = reserved.get(ident, 0) + minutes
    days = []
    for offset in range(count):
        target = day + timedelta(days=offset)
        if target.isoformat() in saved:
            days.append(saved[target.isoformat()])
            continue
        result = make_plan(schedule, tasks, target, now=now, reserved=reserved)
        result["revision"] = current
        days.append(result)
        for ident, minutes in step_minutes(result["steps"]).items():
            reserved[ident] = reserved.get(ident, 0) + minutes
    return days
