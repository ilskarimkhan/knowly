"""Deterministic conflict detection for agent proposals and task actions.

Ensures proposed agent actions do not corrupt user-confirmed plans, violate hard deadlines,
collide within a single batch, or overlap with blocked schedule/calendar intervals.
"""

import json
from datetime import datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.models import Action, Model
from app.planner import load_schedule


class Conflict(Model):
    conflict_type: Literal[
        "intra_batch_collision",
        "inactive_task",
        "deadline_unreachable",
        "schedule_overlap",
        "calendar_overlap",
        "plan_disruption",
        "revision_mismatch",
    ]
    severity: Literal["error", "warning"] = "error"
    action_index: int | None = None
    task_id: str | None = None
    code: str
    message: str


class ConflictReport(Model):
    has_errors: bool = False
    has_warnings: bool = False
    conflicts: list[Conflict] = []


def _to_action(item: Action | dict) -> Action:
    if isinstance(item, Action):
        return item
    return Action(**item)


def detect_intra_batch_conflicts(actions: list[Action | dict]) -> list[Conflict]:
    """Detect collisions where multiple actions in one batch manipulate the same task or create identical tasks."""
    conflicts: list[Conflict] = []
    task_id_actions: dict[str, list[int]] = {}
    created_titles: dict[str, list[int]] = {}

    for idx, raw in enumerate(actions):
        act = _to_action(raw)
        if act.task_id:
            task_id_actions.setdefault(act.task_id, []).append(idx)
        if act.tool == "create_task" and act.task and act.task.title:
            normalized_title = act.task.title.strip().lower()
            created_titles.setdefault(normalized_title, []).append(idx)

    # 1. Contradictory mutating actions targeting the same existing task in one batch
    for tid, indices in task_id_actions.items():
        if len(indices) > 1:
            tools = [
                actions[i]["tool"] if isinstance(actions[i], dict) else actions[i].tool
                for i in indices
            ]
            has_cancel = "cancel_task" in tools
            has_complete = "complete_task" in tools
            has_duplicate_tool = len(tools) != len(set(tools))
            if has_cancel or (has_complete and len(tools) > 1) or has_duplicate_tool:
                for idx in indices:
                    conflicts.append(
                        Conflict(
                            conflict_type="intra_batch_collision",
                            severity="error",
                            action_index=idx,
                            task_id=tid,
                            code="CONTRADICTORY_ACTIONS_SAME_TASK",
                            message=f"Contradictory actions in batch targeting task {tid}: {tools}",
                        )
                    )

    # 2. Duplicate create_task in the same batch
    for title, indices in created_titles.items():
        if len(indices) > 1:
            for idx in indices[1:]:
                conflicts.append(
                    Conflict(
                        conflict_type="intra_batch_collision",
                        severity="warning",
                        action_index=idx,
                        code="DUPLICATE_CREATE_IN_BATCH",
                        message=f"Multiple tasks with title '{title}' created in the same batch",
                    )
                )

    return conflicts


def detect_task_state_conflicts(c, user: str, actions: list[Action | dict]) -> list[Conflict]:
    """Detect actions targeting non-existent or inactive tasks (completed/cancelled)."""
    from app.tasks import view

    conflicts: list[Conflict] = []
    for idx, raw in enumerate(actions):
        act = _to_action(raw)
        if not act.task_id or act.tool == "create_task":
            continue
        try:
            task = view(c, user, act.task_id)
        except HTTPException as err:
            conflicts.append(
                Conflict(
                    conflict_type="inactive_task",
                    severity="error",
                    action_index=idx,
                    task_id=act.task_id,
                    code="TASK_NOT_FOUND",
                    message=f"Target task {act.task_id} not found: {err.detail}",
                )
            )
            continue

        status = task.get("status")
        if status == "completed":
            conflicts.append(
                Conflict(
                    conflict_type="inactive_task",
                    severity="error",
                    action_index=idx,
                    task_id=act.task_id,
                    code="TASK_ALREADY_COMPLETED",
                    message=f"Task {act.task_id} is already completed; cannot apply {act.tool}",
                )
            )
        elif status == "cancelled":
            conflicts.append(
                Conflict(
                    conflict_type="inactive_task",
                    severity="error",
                    action_index=idx,
                    task_id=act.task_id,
                    code="TASK_ALREADY_CANCELLED",
                    message=f"Task {act.task_id} is cancelled; cannot apply {act.tool}",
                )
            )
    return conflicts


def detect_deadline_conflicts(
    c, user: str, actions: list[Action | dict], now: datetime | None = None
) -> list[Conflict]:
    """Detect impossible deadlines or durations exceeding time left."""
    from app.tasks import view

    if now is None:
        now = datetime.now(timezone.utc)
    conflicts: list[Conflict] = []

    for idx, raw in enumerate(actions):
        act = _to_action(raw)
        if act.tool == "create_task":
            if not act.task:
                continue
            deadline = act.task.deadline
            duration = act.task.duration_minutes
            if deadline and deadline <= now:
                conflicts.append(
                    Conflict(
                        conflict_type="deadline_unreachable",
                        severity="warning",
                        action_index=idx,
                        code="DEADLINE_IN_PAST",
                        message=f"Deadline {deadline.isoformat()} is in the past",
                    )
                )
            elif deadline and duration and now + timedelta(minutes=duration) > deadline:
                conflicts.append(
                    Conflict(
                        conflict_type="deadline_unreachable",
                        severity="warning",
                        action_index=idx,
                        code="DURATION_EXCEEDS_DEADLINE",
                        message=f"Duration of {duration}m cannot fit before deadline {deadline.isoformat()}",
                    )
                )

        elif act.tool == "move_task":
            if not act.task_id or not act.not_before:
                continue
            try:
                task = view(c, user, act.task_id)
            except HTTPException:
                continue
            if act.not_before <= now:
                conflicts.append(
                    Conflict(
                        conflict_type="deadline_unreachable",
                        severity="error",
                        action_index=idx,
                        task_id=act.task_id,
                        code="START_IN_PAST",
                        message=f"Start constraint {act.not_before.isoformat()} is in the past",
                    )
                )
            deadline = datetime.fromisoformat(task["deadline"].replace("Z", "+00:00"))
            remaining = task.get("remaining_minutes", task.get("minutes", 0))
            if act.not_before + timedelta(minutes=remaining) > deadline:
                conflicts.append(
                    Conflict(
                        conflict_type="deadline_unreachable",
                        severity="error",
                        action_index=idx,
                        task_id=act.task_id,
                        code="MOVE_EXCEEDS_DEADLINE",
                        message=f"Moved start plus remaining duration {remaining}m exceeds deadline {deadline.isoformat()}",
                    )
                )

        elif act.tool == "update_task":
            if not act.task_id:
                continue
            try:
                task = view(c, user, act.task_id)
            except HTTPException:
                continue
            deadline = (
                act.deadline
                if act.deadline is not None
                else datetime.fromisoformat(task["deadline"].replace("Z", "+00:00"))
            )
            duration = (
                act.duration_minutes
                if act.duration_minutes is not None
                else task.get("remaining_minutes", task.get("minutes", 30))
            )
            if act.deadline is not None and act.deadline <= now:
                conflicts.append(
                    Conflict(
                        conflict_type="deadline_unreachable",
                        severity="warning",
                        action_index=idx,
                        task_id=act.task_id,
                        code="DEADLINE_IN_PAST",
                        message=f"Updated deadline {act.deadline.isoformat()} is in the past",
                    )
                )
            if task.get("not_before"):
                nb = datetime.fromisoformat(task["not_before"].replace("Z", "+00:00"))
                if nb >= deadline:
                    conflicts.append(
                        Conflict(
                            conflict_type="deadline_unreachable",
                            severity="error",
                            action_index=idx,
                            task_id=act.task_id,
                            code="START_AFTER_DEADLINE",
                            message=f"Task start {nb.isoformat()} is after or equal to deadline {deadline.isoformat()}",
                        )
                    )
                elif nb + timedelta(minutes=duration) > deadline:
                    conflicts.append(
                        Conflict(
                            conflict_type="deadline_unreachable",
                            severity="error",
                            action_index=idx,
                            task_id=act.task_id,
                            code="WORK_EXCEEDS_DEADLINE",
                            message=f"Task duration {duration}m starting at {nb.isoformat()} exceeds deadline {deadline.isoformat()}",
                        )
                    )
            elif now + timedelta(minutes=duration) > deadline:
                conflicts.append(
                    Conflict(
                        conflict_type="deadline_unreachable",
                        severity="warning",
                        action_index=idx,
                        task_id=act.task_id,
                        code="UPDATED_DURATION_EXCEEDS_DEADLINE",
                        message=f"Task duration {duration}m cannot fit before deadline {deadline.isoformat()}",
                    )
                )

    return conflicts


def detect_schedule_and_calendar_conflicts(
    c, user: str, actions: list[Action | dict], now: datetime | None = None
) -> list[Conflict]:
    """Detect if proposed start constraints or task moves fall into blocked windows or calendar busy events."""
    if now is None:
        now = datetime.now(timezone.utc)
    conflicts: list[Conflict] = []

    try:
        schedule = load_schedule(c, user)
        zone = ZoneInfo(schedule.timezone)
    except HTTPException:
        schedule = None
        zone = timezone.utc

    # Query calendar busy events in window
    calendar_rows = c.execute(
        "SELECT e.start_at,e.end_at FROM calendar_events e JOIN calendar_sources s "
        "ON s.id=e.source_id AND s.user_id=e.user_id WHERE e.user_id=? AND s.enabled=1 "
        "AND e.end_at>? LIMIT 500",
        (user, now.timestamp()),
    ).fetchall()
    calendar_intervals = [
        (
            datetime.fromtimestamp(r["start_at"], timezone.utc),
            datetime.fromtimestamp(r["end_at"], timezone.utc),
        )
        for r in calendar_rows
    ]

    for idx, raw in enumerate(actions):
        act = _to_action(raw)
        check_time = None
        if act.tool == "move_task" and act.not_before:
            check_time = act.not_before
        elif act.not_before:
            check_time = act.not_before

        if not check_time:
            continue

        # Check calendar events overlap
        for cal_start, cal_end in calendar_intervals:
            if cal_start <= check_time < cal_end:
                conflicts.append(
                    Conflict(
                        conflict_type="calendar_overlap",
                        severity="warning",
                        action_index=idx,
                        task_id=act.task_id,
                        code="CALENDAR_EVENT_COLLISION",
                        message=f"Proposed time {check_time.isoformat()} falls within calendar event ({cal_start.isoformat()} - {cal_end.isoformat()})",
                    )
                )
                break

        # Check schedule blocked windows
        if schedule:
            local_time = check_time.astimezone(zone)
            weekday = local_time.weekday()
            wall_time = local_time.time()
            for b_slot in schedule.blocked_windows:
                if b_slot.weekday == weekday and b_slot.start <= wall_time < b_slot.end:
                    conflicts.append(
                        Conflict(
                            conflict_type="schedule_overlap",
                            severity="warning",
                            action_index=idx,
                            task_id=act.task_id,
                            code="SCHEDULE_BLOCKED_WINDOW",
                            message=f"Proposed time {check_time.isoformat()} falls in blocked timetable window on weekday {weekday}",
                        )
                    )
                    break

    return conflicts


def detect_plan_conflicts(
    c, user: str, actions: list[Action | dict], now: datetime | None = None
) -> list[Conflict]:
    """Detect if actions cancel or disrupt tasks already locked in today's confirmed plan or active study sessions."""
    from app.tasks import view

    if now is None:
        now = datetime.now(timezone.utc)
    conflicts: list[Conflict] = []

    # Check today's active plan
    today_iso = now.date().isoformat()
    plan_row = c.execute(
        "SELECT content FROM plans WHERE user_id=? AND plan_date=? ORDER BY version DESC LIMIT 1",
        (user, today_iso),
    ).fetchone()
    planned_task_ids = set()
    if plan_row:
        try:
            content = json.loads(plan_row["content"])
            for step in content.get("steps", []):
                if datetime.fromisoformat(step["end"]) > now:
                    planned_task_ids.add(step["task_id"])
        except Exception:
            pass

    for idx, raw in enumerate(actions):
        act = _to_action(raw)
        if not act.task_id:
            continue

        if act.task_id in planned_task_ids and act.tool in ("cancel_task", "move_task"):
            conflicts.append(
                Conflict(
                    conflict_type="plan_disruption",
                    severity="warning",
                    action_index=idx,
                    task_id=act.task_id,
                    code="DISRUPTS_TODAYS_PLAN",
                    message=f"Task {act.task_id} has scheduled upcoming steps in today's active plan",
                )
            )

        # Check study sessions reduction conflict
        if act.tool in ("update_task", "resize_task"):
            try:
                task = view(c, user, act.task_id)
                studied = task.get("studied_minutes", 0)
                new_duration = act.duration_minutes
                if new_duration is not None and new_duration < studied:
                    conflicts.append(
                        Conflict(
                            conflict_type="plan_disruption",
                            severity="error",
                            action_index=idx,
                            task_id=act.task_id,
                            code="DURATION_LESS_THAN_STUDIED",
                            message=f"Proposed duration {new_duration}m is less than already studied {studied}m",
                        )
                    )
            except Exception:
                pass

    return conflicts


def detect_all_conflicts(
    c, user: str, actions: list[Action | dict], now: datetime | None = None
) -> ConflictReport:
    """Run all deterministic conflict detection passes and assemble structured report."""
    conflicts: list[Conflict] = []
    conflicts.extend(detect_intra_batch_conflicts(actions))
    conflicts.extend(detect_task_state_conflicts(c, user, actions))
    conflicts.extend(detect_deadline_conflicts(c, user, actions, now=now))
    conflicts.extend(detect_schedule_and_calendar_conflicts(c, user, actions, now=now))
    conflicts.extend(detect_plan_conflicts(c, user, actions, now=now))

    has_errors = any(c.severity == "error" for c in conflicts)
    has_warnings = any(c.severity == "warning" for c in conflicts)
    return ConflictReport(
        has_errors=has_errors,
        has_warnings=has_warnings,
        conflicts=conflicts,
    )
