"""Bounded iCalendar parser. Unsupported recurrence fails the entire import."""

import hashlib
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil import rrule
from icalendar import Calendar

MAX_INPUT = 1024 * 1024
MAX_COMPONENTS = 500
MAX_OCCURRENCES = 2000


def aware(value, zone):
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=zone)
    elif isinstance(value, date):
        value = datetime.combine(value, time.min, zone)
    else:
        raise ValueError("Invalid calendar date")
    # Floating times and TZID times in DST folds/gaps need explicit review.
    wall = value.replace(tzinfo=None)
    if value.astimezone(timezone.utc).astimezone(value.tzinfo).replace(tzinfo=None) != wall:
        raise ValueError("Nonexistent local time")
    if value.utcoffset() != value.replace(fold=1).utcoffset():
        raise ValueError("Ambiguous local time")
    return value


def field(component, name, required=False):
    value = component.get(name)
    if isinstance(value, list) or (required and value is None):
        raise ValueError("Missing or repeated calendar field")
    return value


def property_time(prop, zone):
    if not prop or not hasattr(prop, "dt"):
        raise ValueError("Invalid event time")
    tzid = prop.params.get("TZID")
    if tzid:
        try:
            zone = ZoneInfo(str(tzid))
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Unknown calendar timezone") from None
        dt = prop.dt
        if not isinstance(dt, datetime):
            raise ValueError("TZID on date value")
        return aware(dt.replace(tzinfo=None).replace(tzinfo=zone), zone)
    return aware(prop.dt, zone)


def recurrence(event, begin, start, end):
    rule = field(event, "RRULE")
    if not rule:
        return [begin]
    allowed = {"FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY"}
    if not set(rule) <= allowed or any(
        len(values) != 1 for key, values in rule.items() if key != "BYDAY"
    ):
        raise ValueError("Unsupported recurrence")
    freq = str(rule.get("FREQ", [""])[0]).upper()
    if freq not in ("DAILY", "WEEKLY"):
        raise ValueError("Unsupported recurrence frequency")
    interval = int(rule.get("INTERVAL", [1])[0])
    count = int(rule["COUNT"][0]) if "COUNT" in rule else None
    if not 1 <= interval <= 52 or (count is not None and not 1 <= count <= 10000):
        raise ValueError("Recurrence exceeds limit")
    if begin < start - timedelta(days=3660):
        raise ValueError("Recurrence starts too far in the past")
    names = {
        "MO": rrule.MO,
        "TU": rrule.TU,
        "WE": rrule.WE,
        "TH": rrule.TH,
        "FR": rrule.FR,
        "SA": rrule.SA,
        "SU": rrule.SU,
    }
    days = [str(day).upper() for day in rule.get("BYDAY", [])]
    if days and (freq != "WEEKLY" or len(days) > 7 or any(day not in names for day in days)):
        raise ValueError("Unsupported weekday recurrence")
    until = rule.get("UNTIL", [None])[0]
    if until is not None:
        until = aware(until, begin.tzinfo).astimezone(timezone.utc)
    result = rrule.rrule(
        rrule.DAILY if freq == "DAILY" else rrule.WEEKLY,
        dtstart=begin,
        interval=interval,
        count=count,
        until=until,
        byweekday=[names[day] for day in days] if days else None,
    )
    # Include events that start shortly before the window and overlap it.
    items = []
    for current in result.xafter(start - timedelta(days=7), count=MAX_OCCURRENCES + 1, inc=True):
        if current >= end:
            break
        items.append(aware(current, begin.tzinfo))
        if len(items) > MAX_OCCURRENCES:
            raise ValueError("Too many recurring events")
    return items


def parse(data, start, end, zone_name):
    if not isinstance(data, bytes) or len(data) > MAX_INPUT:
        raise ValueError("Calendar exceeds size limit")
    zone = ZoneInfo(zone_name)
    start = datetime.fromisoformat(start).astimezone(timezone.utc)
    end = datetime.fromisoformat(end).astimezone(timezone.utc)
    if end <= start or end - start > timedelta(days=94):
        raise ValueError("Calendar window exceeds limit")
    calendar = Calendar.from_ical(data)
    if calendar.name != "VCALENDAR" or calendar.errors:
        raise ValueError("Invalid iCalendar")
    components = calendar.walk("VEVENT")
    if len(components) > MAX_COMPONENTS:
        raise ValueError("Too many calendar events")
    occurrences, seen, seen_uids = [], set(), set()
    for event in components:
        if event.errors or field(event, "RECURRENCE-ID") or field(event, "RDATE"):
            raise ValueError("Unsupported event override or recurrence")
        uid = str(field(event, "UID", True))
        if not 1 <= len(uid) <= 255 or any(ord(ch) < 32 for ch in uid):
            raise ValueError("Invalid event UID")
        uid_hash = hashlib.sha256(uid.encode()).hexdigest()
        if uid_hash in seen_uids:
            raise ValueError("Duplicate event UID or unsupported override")
        seen_uids.add(uid_hash)
        if str(field(event, "STATUS") or "").upper() == "CANCELLED":
            continue
        if str(field(event, "TRANSP") or "").upper() == "TRANSPARENT":
            continue
        start_prop = field(event, "DTSTART", True)
        begin = property_time(start_prop, zone)
        end_prop, duration = field(event, "DTEND"), field(event, "DURATION")
        if end_prop and duration:
            raise ValueError("Event has conflicting end times")
        if end_prop:
            finish = property_time(end_prop, zone)
            if isinstance(start_prop.dt, datetime) != isinstance(end_prop.dt, datetime):
                raise ValueError("Mixed date and date-time fields")
            if finish.tzinfo != begin.tzinfo:
                raise ValueError("Different start and end timezones are unsupported")
        elif duration and isinstance(duration.dt, timedelta):
            finish = begin + duration.dt
        elif isinstance(start_prop.dt, date) and not isinstance(start_prop.dt, datetime):
            finish = begin + timedelta(days=1)
        else:
            raise ValueError("Event end is required")
        wall_duration = finish.replace(tzinfo=None) - begin.replace(tzinfo=None)
        if not timedelta(0) < wall_duration <= timedelta(days=7):
            raise ValueError("Invalid event duration")
        title = (
            re.sub(r"[\x00-\x1f\x7f]", " ", str(field(event, "SUMMARY") or "Busy")).strip()[:200]
            or "Busy"
        )
        exceptions = event.get("EXDATE", [])
        if not isinstance(exceptions, list):
            exceptions = [exceptions]
        excluded = {
            property_time(item, zone).astimezone(timezone.utc).timestamp()
            for group in exceptions
            for item in group.dts
        }
        is_recurring = bool(field(event, "RRULE"))
        for occurrence in recurrence(event, begin, start, end):
            occ_end = aware(occurrence + wall_duration, occurrence.tzinfo)
            left, right = (
                occurrence.astimezone(timezone.utc).timestamp(),
                occ_end.astimezone(timezone.utc).timestamp(),
            )
            if left in excluded or right <= start.timestamp() or left >= end.timestamp():
                continue
            instance = str(int(left)) if is_recurring else "single"
            key = (uid_hash, instance)
            if key in seen:
                raise ValueError("Duplicate event instance")
            seen.add(key)
            occurrences.append(
                {
                    "uid_hash": uid_hash,
                    "instance": instance,
                    "start_at": left,
                    "end_at": right,
                    "title": title,
                }
            )
            if len(occurrences) > MAX_OCCURRENCES:
                raise ValueError("Too many calendar occurrences")
    return sorted(occurrences, key=lambda item: (item["start_at"], item["uid_hash"]))
