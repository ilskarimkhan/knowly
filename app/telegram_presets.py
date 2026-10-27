"""Explicit draft corrections. Date buttons carry an instant and timezone guard."""

import hashlib
import json
import re
from datetime import datetime, time, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException

from app.agent import edit_proposal, proposal_view
from app.db import db, revision
from app.planner import wall

MINUTES = (15, 30, 45, 60)
MAX_VERSION = 999999


def _parse(action):
    if not isinstance(action, str) or len(("k:" + action).encode()) > 64:
        return None
    parts = action.split(":")
    if len(parts) not in (5, 6) or parts[0] not in ("h", "q") or parts[1] not in ("m", "d"):
        return None
    if (parts[0] == "h") != (len(parts) == 5):
        return None
    kind, field, index = parts[:3]
    value = None if kind == "h" else parts[3]
    version, ident = parts[-2:]
    if not re.fullmatch(r"[0-7]", index) or not re.fullmatch(r"0|[1-9][0-9]{0,5}", version):
        return None
    try:
        if str(UUID(ident)) != ident:
            return None
    except (ValueError, TypeError):
        return None
    if kind == "q":
        if field == "m" and value not in tuple(str(v) for v in MINUTES):
            return None
        if field == "d" and not re.fullmatch(r"[0-9a-z]{1,6}\.[0-9a-f]{4}", value):
            return None
    return kind, field, int(index), value, int(version), ident


def recognizes(action):
    try:
        return _parse(action) is not None
    except UnicodeError:
        return False


def _base36(value):
    alphabet = "0123456789abcdefghijklmnopqrstuvwxyz"
    result = ""
    while value:
        value, digit = divmod(value, 36)
        result = alphabet[digit] + result
    return result or "0"


def _zone_guard(zone):
    return hashlib.sha256(zone.key.encode()).hexdigest()[:4]


def entry(field, index, version, ident):
    action = f"h:{field}:{index}:{version}:{ident}"
    if not recognizes(action):
        raise HTTPException(409, "Draft changed; reopen the task")
    return action


def handle(user, action, binding, job_id=None):
    from app.telegram_ui import (
        DraftScreen,
        bound,
        button,
        draft_card,
        inline,
        proposal_origins,
        remember_effect,
        user_zone,
    )

    parsed = _parse(action)
    if parsed is None:
        raise HTTPException(400, "Unknown preset action")
    kind, field, index, value, version, ident = parsed
    with db(write=kind == "q") as c:
        if kind == "q":
            revision(c, user)
        if not binding or not bound(c, user, *binding):
            raise HTTPException(403, "Private chat no longer bound")
        view = proposal_view(c, user, ident)
        if view["status"] != "pending" or not 0 <= index < len(view["actions"]):
            raise HTTPException(409, "Draft changed; reopen the task")
        raw = view["actions"][index]
        if raw["tool"] != "create_task":
            raise HTTPException(422, "Only task drafts support presets")
        completed = None
        if kind == "q" and job_id:
            receipt = c.execute(
                "SELECT result FROM jobs WHERE id=? AND user_id=? AND kind='telegram_ui'",
                (job_id, user),
            ).fetchone()
            completed = (
                receipt
                and receipt["result"]
                and json.loads(receipt["result"]).get("telegram_ui_effect")
            )
        if not completed and view["version"] != version:
            raise HTTPException(409, "Draft changed; reopen the task")
        zone = user_zone(user, c)
        origins = proposal_origins(c, user, ident)
        if kind == "h":
            if field == "m":
                rows = [
                    [
                        button(f"{minutes} мин", f"q:m:{index}:{minutes}:{version}:{ident}")
                        for minutes in MINUTES
                    ]
                ]
                label = "Выберите оценку длительности. Это ваша оценка, а не время, указанное преподавателем."
            else:
                now = datetime.now(timezone.utc)
                today = now.astimezone(zone).date()
                rows = []
                for days, name in (
                    (0, "Сегодня"),
                    (1, "Завтра"),
                    (3, "Через 3 дня"),
                    (7, "Через неделю"),
                ):
                    day = today + timedelta(days=days)
                    instant = wall(day, time(18), zone)
                    if instant <= now:
                        continue
                    encoded = _base36(int(instant.timestamp()) // 60) + "." + _zone_guard(zone)
                    choice = f"q:d:{index}:{encoded}:{version}:{ident}"
                    if not recognizes(choice):
                        raise HTTPException(409, "Draft changed; reopen the task")
                    rows.append([button(f"{name} · {day:%d.%m.%Y} 18:00", choice)])
                label = (
                    "Выберите свой срок: 18:00 по часовому поясу "
                    + zone.key
                    + ". Исходная цитата сохраняется; задача добавится после подтверждения."
                )
            rows.append(
                [button("Ввести вручную", f"{'m' if field == 'm' else 'd'}:{index}:{ident}")]
            )
            rows.append([button("Назад к заданию", f"e:{index}:{ident}")])
            return DraftScreen(label, inline(*rows), origins)
        if not completed:
            if field == "m":
                fields = {"duration_minutes": int(value)}
            else:
                timestamp, expected_zone = value.split(".")
                if expected_zone != _zone_guard(zone):
                    raise HTTPException(409, "Timezone changed; choose the date again")
                try:
                    deadline = datetime.fromtimestamp(int(timestamp, 36) * 60, timezone.utc)
                except (ValueError, OverflowError, OSError):
                    raise HTTPException(422, "Invalid date preset") from None
                if deadline <= datetime.now(timezone.utc):
                    raise HTTPException(409, "Date preset expired; choose the date again")
                local = deadline.astimezone(zone)
                if local.time().replace(tzinfo=None) != time(18) or local.date() > datetime.now(
                    timezone.utc
                ).astimezone(zone).date() + timedelta(days=7):
                    raise HTTPException(422, "Invalid date preset")
                fields = {"deadline": deadline.isoformat()}
            edit_proposal(c, user, ident, index, version, fields)
            remember_effect(c, user, job_id)
    return draft_card(user, ident, index)


picker = handle
