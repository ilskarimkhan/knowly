import json
from datetime import date, datetime, time, timedelta, timezone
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


def available_intervals(schedule, day, now, occupied=()):
    """Return disjoint schedule windows after clipping all busy intervals."""
    zone = ZoneInfo(schedule.timezone)
    windows = [
        (max(wall(day, slot.start, zone), now), wall(day, slot.end, zone))
        for slot in schedule.available_windows
        if slot.weekday == day.weekday()
    ]
    windows = [window for window in windows if window[0] < window[1]]
    busy = [
        (wall(day, slot.start, zone), wall(day, slot.end, zone))
        for slot in schedule.blocked_windows
        if slot.weekday == day.weekday()
    ]
    busy += [
        (wall(day, item.start, zone), wall(day, item.end, zone))
        for item in schedule.exceptions
        if item.date == day
    ]
    return sorted(subtract(windows, busy + list(occupied)))


def interval_minutes(intervals):
    return sum(int((end - start).total_seconds() // 60) for start, end in intervals)


def make_plan(
    schedule,
    tasks,
    day,
    now=None,
    max_steps=None,
    exclude=None,
    reserved=None,
    occupied=None,
    max_daily_minutes=None,
    chunk_counts=None,
    existing_daily_minutes=0,
):
    now = _parse_utc(now, datetime.now(timezone.utc))
    windows = available_intervals(schedule, day, now, occupied or ())
    steps, unscheduled = [], []
    if chunk_counts is None:
        chunk_counts = {}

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
        full_task_minutes = task.get("remaining_minutes", task["minutes"])
        task_chunks_est = max(1, (full_task_minutes + 44) // 45)
        prior_reserved = (reserved or {}).get(task["id"], 0)

        for left, right in windows:
            while remaining and (max_steps is None or len(steps) < max_steps):
                if max_daily_minutes is not None:
                    day_spent = existing_daily_minutes + sum(s["duration_minutes"] for s in steps)
                    if day_spent >= max_daily_minutes:
                        break
                start = max(left, not_before)
                capacity = int((min(right, deadline) - start).total_seconds() // 60)
                minutes = min(remaining, 45, capacity)
                if max_daily_minutes is not None:
                    day_remaining = max(
                        0,
                        max_daily_minutes
                        - existing_daily_minutes
                        - sum(s["duration_minutes"] for s in steps),
                    )
                    minutes = min(minutes, day_remaining)
                if minutes <= 0 or (minutes < 5 and minutes < remaining):
                    break
                end = start + timedelta(minutes=minutes)
                if end <= min(right, deadline):
                    prior_chunks = chunk_counts.get(task["id"], 0)
                    chunk_idx = prior_chunks + 1
                    chunk_counts[task["id"]] = chunk_idx
                    is_final = (remaining - minutes) == 0
                    is_continuation = prior_reserved > 0 or prior_chunks > 0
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
                            "chunk_index": chunk_idx,
                            "total_chunks_estimated": task_chunks_est,
                            "is_continuation": is_continuation,
                            "is_final_chunk": is_final,
                            "task_deadline": deadline.isoformat(),
                            "task_remaining_minutes": max(0, remaining - minutes),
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
            day_spent = existing_daily_minutes + sum(s["duration_minutes"] for s in steps)
            zone = ZoneInfo(schedule.timezone)
            day_end = wall(day + timedelta(days=1), time.min, zone)

            if max_daily_minutes is not None and day_spent >= max_daily_minutes:
                reason = "daily_pacing_limit"
                detail_code = "daily_pacing_limit"
                explanation = f"Достигнут дневной лимит занятий ({max_daily_minutes} мин); оставшаяся часть задачи переносится"
            elif deadline <= now:
                reason = "deadline_passed"
                detail_code = "deadline_passed"
                explanation = "Срок сдачи уже прошёл"
            elif not_before >= deadline:
                reason = "no_capacity_before_deadline_or_step_limit"
                detail_code = "start_after_deadline"
                explanation = "Время начала (перенос) позже срока сдачи"
            elif not_before >= day_end:
                reason = "no_capacity_before_deadline_or_step_limit"
                detail_code = "not_before_in_future"
                not_before_local = not_before.astimezone(zone).strftime("%Y-%m-%d %H:%M")
                explanation = (
                    f"Время начала (перенос) позже этого дня: отложено до {not_before_local}"
                )
            elif scheduled > 0:
                reason = "no_capacity_before_deadline_or_step_limit"
                detail_code = "partial_capacity_exhausted"
                explanation = f"Частично запланировано ({scheduled} мин), не хватило окон на оставшиеся {remaining} мин"
            elif not any(w[0] < min(w[1], deadline) for w in windows):
                reason = "no_capacity_before_deadline_or_step_limit"
                detail_code = "no_windows_before_deadline"
                explanation = "В этот день нет доступных учебных окон до срока сдачи"
            else:
                reason = "no_capacity_before_deadline_or_step_limit"
                detail_code = "windows_occupied"
                explanation = "Учебные окна до срока сдачи заняты другими задачами"

            unscheduled.append(
                {
                    "task_id": task["id"],
                    "title": task.get("title", ""),
                    "deadline": deadline.isoformat(),
                    "reason": reason,
                    "detail_code": detail_code,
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


def plan_period(
    c,
    user,
    day,
    count=1,
    now=None,
    rebuild=None,
    max_daily_minutes=None,
    *,
    _locked_snapshot=None,
    _capacity_windows=None,
):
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
    now = _parse_utc(now, datetime.now(timezone.utc))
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
    chunk_counts = {}
    for content in saved.values():
        for step in content.get("steps", []):
            t_id = step.get("task_id")
            c_idx = step.get("chunk_index", 1)
            if t_id and c_idx > chunk_counts.get(t_id, 0):
                chunk_counts[t_id] = c_idx
    for offset in range(count):
        target = day + timedelta(days=offset)
        existing = saved.get(target.isoformat())
        windows = available_intervals(schedule, target, now, calendar_busy)
        if _capacity_windows is not None:
            _capacity_windows[target.isoformat()] = windows
        occupied = calendar_busy + (
            [
                (datetime.fromisoformat(step["start"]), datetime.fromisoformat(step["end"]))
                for step in existing["steps"]
            ]
            if existing
            else []
        )
        result = make_plan(
            schedule,
            tasks,
            target,
            now=now,
            reserved=reserved,
            occupied=occupied,
            max_daily_minutes=max_daily_minutes,
            chunk_counts=chunk_counts,
            existing_daily_minutes=sum(step_minutes(existing["steps"]).values()) if existing else 0,
        )
        result["revision"] = current
        for ident, minutes in step_minutes(result["steps"]).items():
            reserved[ident] = reserved.get(ident, 0) + minutes

        avail_capacity = interval_minutes(windows)
        scheduled_mins = sum(s["duration_minutes"] for s in result["steps"])
        occupied_steps = [(_parse_utc(s["start"]), _parse_utc(s["end"])) for s in result["steps"]]
        free_minutes = interval_minutes(subtract(windows, occupied_steps))

        # Integrate FSRS spaced repetition into free daytime windows
        if target == today and free_minutes >= 10:
            from app.learning import due_fsrs_review_summary

            fsrs_summary = due_fsrs_review_summary(c, user, now.timestamp())
            if fsrs_summary and fsrs_summary["due_count"] > 0:
                free_intervals = subtract(windows, occupied_steps)
                for left_free, right_free in free_intervals:
                    slot_mins = int((right_free - left_free).total_seconds() // 60)
                    if slot_mins >= 10:
                        review_mins = min(fsrs_summary["recommended_minutes"], slot_mins, 25)
                        review_start = left_free
                        review_end = left_free + timedelta(minutes=review_mins)
                        result["steps"].append(
                            {
                                "task_id": "fsrs_review",
                                "title": f"Повторение FSRS: {fsrs_summary['topic']} ({fsrs_summary['due_count']} карт.)",
                                "subject": fsrs_summary["subject"],
                                "start": review_start.isoformat(),
                                "end": review_end.isoformat(),
                                "step_order": len(result["steps"]) + 1,
                                "status": "scheduled",
                                "duration_minutes": review_mins,
                                "reason": "fsrs_spaced_repetition_scheduled",
                                "kind": "fsrs_review",
                                "cards_count": fsrs_summary["due_count"],
                                "target_retention": 0.90,
                            }
                        )
                        result["steps"] = sorted(result["steps"], key=lambda s: s["start"])
                        for idx, step_item in enumerate(result["steps"], 1):
                            step_item["step_order"] = idx
                        scheduled_mins = sum(s["duration_minutes"] for s in result["steps"])
                        occupied_steps = [
                            (_parse_utc(s["start"]), _parse_utc(s["end"])) for s in result["steps"]
                        ]
                        free_minutes = interval_minutes(subtract(windows, occupied_steps))
                        break

        utilization = (
            round((avail_capacity - free_minutes) / avail_capacity, 4) if avail_capacity else 0.0
        )
        pacing_limited = bool(max_daily_minutes is not None and scheduled_mins >= max_daily_minutes)
        pacing_over_limit = bool(
            max_daily_minutes is not None and scheduled_mins > max_daily_minutes
        )
        unsched_items = result.get("unscheduled", [])
        is_overloaded = bool(
            pacing_over_limit
            or scheduled_mins > avail_capacity
            or (avail_capacity > 0 and free_minutes == 0 and len(unsched_items) > 0)
        )
        result["daily_metrics"] = {
            "window_capacity_minutes": avail_capacity,
            "scheduled_minutes": scheduled_mins,
            "free_minutes": free_minutes,
            "utilization_rate": utilization,
            "steps_count": len(result["steps"]),
            "unscheduled_count": len(unsched_items),
            "pacing_limited": pacing_limited,
            "pacing_over_limit": pacing_over_limit,
            "is_overloaded": is_overloaded,
            "unplaced_reasons": sorted(
                list({u["explanation"] for u in unsched_items if u.get("explanation")})
            ),
            "unplaced_detail_codes": sorted(
                list(
                    {
                        u.get("detail_code", u.get("reason"))
                        for u in unsched_items
                        if u.get("detail_code") or u.get("reason")
                    }
                )
            ),
        }

        if existing:
            if (
                not result["steps"]
                and target.isoformat() not in expired_days
                and result["unscheduled"] == existing.get("unscheduled", [])
            ):
                if "daily_metrics" not in existing:
                    existing["daily_metrics"] = result["daily_metrics"]
                days.append(existing)
                continue
            # Keep the user's remaining saved sessions in place, and refill only
            # free capacity. This projection does not overwrite persisted history.
            result["steps"] = sorted(existing["steps"] + result["steps"], key=lambda s: s["start"])
            for index, step in enumerate(result["steps"], 1):
                step["step_order"] = index
            result.update(id=existing["id"], version=existing["version"], active_projection=True)
            scheduled_mins = sum(s["duration_minutes"] for s in result["steps"])
            occupied_steps = [
                (_parse_utc(s["start"]), _parse_utc(s["end"])) for s in result["steps"]
            ]
            free_minutes = interval_minutes(subtract(windows, occupied_steps))
            utilization = (
                round((avail_capacity - free_minutes) / avail_capacity, 4)
                if avail_capacity
                else 0.0
            )
            pacing_limited = bool(
                max_daily_minutes is not None and scheduled_mins >= max_daily_minutes
            )
            pacing_over_limit = bool(
                max_daily_minutes is not None and scheduled_mins > max_daily_minutes
            )
            is_overloaded = bool(
                pacing_over_limit
                or scheduled_mins > avail_capacity
                or (avail_capacity > 0 and free_minutes == 0 and len(unsched_items) > 0)
            )
            result["daily_metrics"].update(
                scheduled_minutes=scheduled_mins,
                free_minutes=free_minutes,
                utilization_rate=utilization,
                steps_count=len(result["steps"]),
                pacing_limited=pacing_limited,
                pacing_over_limit=pacing_over_limit,
                is_overloaded=is_overloaded,
            )
        days.append(result)
    return days


HORIZON_INTERPRETATION = "multi_day_capacity_balanced_heuristic"


def plan_horizon(
    c,
    user,
    start_date=None,
    days=7,
    max_daily_minutes=None,
    now=None,
    *,
    _locked_snapshot=None,
):
    """Compute a multi-day planning horizon with task chunking, daily capacity metrics,

    cross-day allocations and deadline bottleneck alerts.
    """
    if days < 1 or days > 30:
        raise HTTPException(422, "Days must be between 1 and 30")
    if max_daily_minutes is not None and (max_daily_minutes < 30 or max_daily_minutes > 720):
        raise HTTPException(422, "Max daily minutes must be between 30 and 720")

    from app.db import revision

    if _locked_snapshot is None:
        current = revision(c, user)
        schedule, tasks = load_schedule(c, user), tasks_for(c, user)
    else:
        current, schedule, tasks = _locked_snapshot

    now = _parse_utc(now, datetime.now(timezone.utc))
    zone = ZoneInfo(schedule.timezone)

    if start_date is None:
        start_day = now.astimezone(zone).date()
    elif isinstance(start_date, str):
        try:
            start_day = date.fromisoformat(start_date)
        except ValueError:
            raise HTTPException(422, "Invalid ISO start date format") from None
    else:
        start_day = start_date

    capacity_windows = {}
    day_plans = plan_period(
        c,
        user,
        start_day,
        count=days,
        now=now,
        max_daily_minutes=max_daily_minutes,
        _locked_snapshot=(current, schedule, tasks),
        _capacity_windows=capacity_windows,
    )

    # Compute daily metrics for each day plan
    for d in day_plans:
        windows = capacity_windows[d["plan_date"]]
        avail_capacity = interval_minutes(windows)
        scheduled_mins = sum(s["duration_minutes"] for s in d["steps"])
        occupied = [(_parse_utc(s["start"]), _parse_utc(s["end"])) for s in d["steps"]]
        free_minutes = interval_minutes(subtract(windows, occupied))
        utilization = (
            round((avail_capacity - free_minutes) / avail_capacity, 4) if avail_capacity else 0.0
        )

        pacing_limited = bool(max_daily_minutes is not None and scheduled_mins >= max_daily_minutes)
        pacing_over_limit = bool(
            max_daily_minutes is not None and scheduled_mins > max_daily_minutes
        )
        unsched_items = d.get("unscheduled", [])
        is_overloaded = bool(
            pacing_over_limit
            or scheduled_mins > avail_capacity
            or (avail_capacity > 0 and free_minutes == 0 and len(unsched_items) > 0)
        )
        d["daily_metrics"] = {
            "window_capacity_minutes": avail_capacity,
            "scheduled_minutes": scheduled_mins,
            "free_minutes": free_minutes,
            "utilization_rate": utilization,
            "steps_count": len(d["steps"]),
            "unscheduled_count": len(unsched_items),
            "pacing_limited": pacing_limited,
            "pacing_over_limit": pacing_over_limit,
            "is_overloaded": is_overloaded,
            "unplaced_reasons": sorted(
                list({u["explanation"] for u in unsched_items if u.get("explanation")})
            ),
            "unplaced_detail_codes": sorted(
                list(
                    {
                        u.get("detail_code", u.get("reason"))
                        for u in unsched_items
                        if u.get("detail_code") or u.get("reason")
                    }
                )
            ),
        }

    # Cross-day task allocations
    task_allocations = []
    task_steps_map = {}
    for d in day_plans:
        for s in d["steps"]:
            tid = s["task_id"]
            if tid not in task_steps_map:
                task_steps_map[tid] = []
            task_steps_map[tid].append(
                {
                    "plan_date": d["plan_date"],
                    "step_order": s["step_order"],
                    "start": s["start"],
                    "end": s["end"],
                    "duration_minutes": s["duration_minutes"],
                    "chunk_index": s.get("chunk_index", 1),
                    "total_chunks_estimated": s.get("total_chunks_estimated", 1),
                    "is_continuation": s.get("is_continuation", False),
                    "is_final_chunk": s.get("is_final_chunk", True),
                }
            )

    for t in sorted(
        tasks, key=lambda x: (_parse_utc(x["deadline"]), -(x.get("exam_weight") or 0), x["id"])
    ):
        t_id = t["id"]
        req_min = t.get("remaining_minutes", t["minutes"])
        matched = task_steps_map.get(t_id, [])
        alloc_min = sum(s["duration_minutes"] for s in matched)
        rem_unsched = max(0, req_min - alloc_min)
        sched_days = sorted(list({s["plan_date"] for s in matched}))
        task_allocations.append(
            {
                "task_id": t_id,
                "title": t["title"],
                "subject": t.get("subject") or "General",
                "deadline": t["deadline"],
                "required_minutes": req_min,
                "allocated_minutes": alloc_min,
                "remaining_unscheduled": rem_unsched,
                "completed_in_horizon": rem_unsched == 0,
                "sessions_count": len(matched),
                "scheduled_days": sched_days,
                "steps": matched,
            }
        )

    # Deadline bottleneck alerts
    deadline_alerts = []
    horizon_end_dt = wall(start_day + timedelta(days=days), time.min, zone)
    for a in task_allocations:
        if a["remaining_unscheduled"] > 0:
            dl_dt = _parse_utc(a["deadline"])
            if dl_dt <= horizon_end_dt:
                deficit = a["remaining_unscheduled"]
                deadline_alerts.append(
                    {
                        "task_id": a["task_id"],
                        "title": a["title"],
                        "deadline": a["deadline"],
                        "deficit_minutes": deficit,
                        "allocated_minutes": a["allocated_minutes"],
                        "reason": "deadline_capacity_deficit",
                        "explanation": f"До срока сдачи не хватает {deficit} мин учебных окон в горизонте планирования",
                    }
                )

    # Summary metrics across the horizon
    total_scheduled = sum(a["allocated_minutes"] for a in task_allocations)
    avg_daily = round(total_scheduled / days, 1)
    busiest_day = (
        max(day_plans, key=lambda d: d["daily_metrics"]["scheduled_minutes"]) if day_plans else None
    )
    peak_date = busiest_day["plan_date"] if busiest_day else None
    peak_minutes = busiest_day["daily_metrics"]["scheduled_minutes"] if busiest_day else 0

    fully_sched = sum(1 for a in task_allocations if a["completed_in_horizon"])
    partially_sched = sum(
        1 for a in task_allocations if not a["completed_in_horizon"] and a["allocated_minutes"] > 0
    )
    unsched = sum(1 for a in task_allocations if a["allocated_minutes"] == 0)

    horizon_metrics = {
        "start_date": start_day.isoformat(),
        "end_date": (start_day + timedelta(days=days - 1)).isoformat(),
        "horizon_days": days,
        "total_study_minutes": total_scheduled,
        "average_daily_study_minutes": avg_daily,
        "peak_day": peak_date,
        "busiest_day_minutes": peak_minutes,
        "tasks_fully_scheduled": fully_sched,
        "tasks_partially_scheduled": partially_sched,
        "tasks_unscheduled": unsched,
        "deadline_alerts_count": len(deadline_alerts),
        "max_daily_minutes_limit": max_daily_minutes,
    }

    return {
        "horizon_metrics": horizon_metrics,
        "days": day_plans,
        "task_allocations": task_allocations,
        "deadline_alerts": deadline_alerts,
        "revision": current,
        "interpretation": HORIZON_INTERPRETATION,
    }
