"""Explicit, private iCalendar snapshot of the current study plan."""

from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from icalendar import Calendar, Event

from app.planner import load_schedule, plan_period
from app.provenance import origins_for, require

MAX_EVENTS = 2000


def _instant(value):
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None or result.utcoffset() is None:
            raise ValueError()
        return result.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError, OverflowError):
        raise HTTPException(409, "Plan contains an invalid event time") from None


def build(c, user, *, now=None):
    """Export the same seven-day projection as the Mini App without saving it."""
    now = now or datetime.now(timezone.utc)
    schedule = load_schedule(c, user)
    today = now.astimezone(ZoneInfo(schedule.timezone)).date()
    days = plan_period(c, user, today, count=7, now=now)
    steps = [step for day in days for step in day["steps"]]
    if len(steps) > MAX_EVENTS:
        raise HTTPException(413, "Plan has too many events to export")
    # Authorize each task before disclosing its title outside the application.
    for task_id in {step["task_id"] for step in steps}:
        require(c, user, origins_for(c, user, "task", task_id))
    calendar = Calendar()
    calendar.add("prodid", "-//Knowly//Study Plan//EN")
    calendar.add("version", "2.0")
    calendar.add("calscale", "GREGORIAN")
    for step in steps:
        start, end = _instant(step["start"]), _instant(step["end"])
        title = step.get("title")
        if not isinstance(title, str) or not title.strip() or len(title) > 1000 or start >= end:
            raise HTTPException(409, "Plan contains an invalid event")
        event = Event()
        event.add(
            "uid",
            str(
                uuid5(
                    NAMESPACE_URL,
                    f"knowly:{user}:{step['task_id']}:{start.strftime('%Y%m%dT%H%MZ')}",
                )
            )
            + "@knowly.local",
        )
        event.add("dtstamp", now.astimezone(timezone.utc))
        event.add("dtstart", start)
        event.add("dtend", end)
        event.add("summary", title)
        calendar.add_component(event)
    return calendar.to_ical()


def response(data):
    from fastapi import Response

    return Response(
        content=data,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="knowly-plan.ics"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
