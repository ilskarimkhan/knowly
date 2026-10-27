"""Explicit, stateless Telegram timetable drafts; only confirmation writes data."""

import json

from fastapi import HTTPException

from app.db import db, revision
from app.models import Schedule
from app.planner import load_schedule
from app.service import save_schedule

ZONES = (
    ("Кызылорда", "Asia/Qyzylorda"),
    ("Алматы / Астана", "Asia/Almaty"),
    ("Москва", "Europe/Moscow"),
    ("Нью-Йорк", "America/New_York"),
    ("Чикаго", "America/Chicago"),
    ("Лос-Анджелес", "America/Los_Angeles"),
)
KEEP_ZONE = len(ZONES)
DAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")


def _parse(action):
    if not isinstance(action, str) or len(("k:" + action).encode()) > 64:
        raise ValueError("Invalid schedule action")
    if action == "schedule":
        return None
    parts = action.split(":")
    if len(parts) != 7 or parts[0] != "sc" or parts[1] not in ("t", "d", "s", "e", "r", "w"):
        raise ValueError("Invalid schedule action")
    if any(
        not value.isascii() or not value.isdecimal() or str(int(value)) != value
        for value in parts[2:]
    ):
        raise ValueError("Invalid schedule action")
    base, zone, mask, start, end = map(int, parts[2:])
    if not (
        0 <= base <= 10**12
        and 0 <= zone <= KEEP_ZONE
        and 0 <= mask <= 127
        and 0 <= start < end <= 1410
        and start % 30 == end % 30 == 0
    ):
        raise ValueError("Invalid schedule state")
    return parts[1], base, zone, mask, start, end


def recognizes(action):
    try:
        _parse(action)
        return True
    except (ValueError, TypeError, UnicodeError):
        return False


def _action(mode, base, zone, mask, start, end):
    return f"sc:{mode}:{base}:{zone}:{mask}:{start}:{end}"


def _clock(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _load(c, user):
    try:
        return load_schedule(c, user)
    except HTTPException as error:
        if error.status_code != 409:
            raise
        return None


def _zone(index, current):
    return (
        ZONES[index][1] if index < KEEP_ZONE else current.timezone if current else "Asia/Qyzylorda"
    )


def _summary(current):
    if current is None:
        return "Учебные окна пока не настроены."
    lines = ["Часовой пояс: " + current.timezone]
    for slot in current.available_windows[:30]:
        lines.append(
            f"{DAYS[slot.weekday]} · {slot.start.strftime('%H:%M')}–{slot.end.strftime('%H:%M')}"
        )
    if not current.available_windows:
        lines.append("Доступных учебных окон нет.")
    if len(current.available_windows) > 30:
        lines.append("Остальные окна также сохранены; замена ниже затронет их все.")
    return "\n".join(lines)


def handle(user, action, binding, job_id=None):
    """Bound user flow. Saving uses the revision carried by the reviewed draft."""
    from app.telegram_ui import bound, button, inline

    try:
        state = _parse(action)
    except (ValueError, TypeError, UnicodeError):
        raise HTTPException(400, "Unknown schedule action") from None
    if not isinstance(binding, (tuple, list)) or len(binding) != 2:
        raise HTTPException(403, "Private chat binding required")
    with db(write=True) as c:
        current_revision = revision(c, user)
        if not bound(c, user, *binding):
            raise HTTPException(403, "Private chat no longer bound")
        current = _load(c, user)
        if state is None:

            def begin(mode, mask=31, start=1020, end=1140):
                return _action(mode, current_revision, KEEP_ZONE, mask, start, end)

            return "Учебное время\n\n" + _summary(current), inline(
                [button("Настроить окна и пояс", begin("t"))],
                [button("Будни 17:00–19:00", begin("r"))],
                [button("Выходные 10:00–12:00", begin("r", 96, 600, 720))],
                [button("Настройки", "settings"), button("Меню", "menu")],
            )
        mode, base, zone, mask, start, end = state
        if mode == "w" and job_id:
            job = c.execute(
                "SELECT result FROM jobs WHERE id=? AND user_id=? AND kind='telegram_ui'",
                (job_id, user),
            ).fetchone()
            if job and job["result"]:
                receipt = json.loads(job["result"])
                if receipt.get("schedule_action") == action and receipt.get("telegram_ui_effect"):
                    return "Учебное время уже сохранено.\n\n" + _summary(current), inline(
                        [button("Учебное время", "schedule")]
                    )
        if base != current_revision:
            raise HTTPException(409, "Timetable or tasks changed; reopen timetable settings")
        zone_name = _zone(zone, current)

        def go(target, *, z=zone, m=mask, s=start, e=end):
            return _action(target, base, z, m, s, e)

        if mode == "t":
            rows = [[button(label, go("d", z=index))] for index, (label, _) in enumerate(ZONES)]
            rows.append([button("Оставить " + _zone(KEEP_ZONE, current), go("d", z=KEEP_ZONE))])
            rows.append([button("Назад", "schedule")])
            return "Выберите часовой пояс для учебного времени.\nСуществующий пояс: " + _zone(
                KEEP_ZONE, current
            ), inline(*rows)
        if mode == "d":
            rows = [
                [button(("✓ " if mask & (1 << day) else "") + label, go("d", m=mask ^ (1 << day)))]
                for day, label in enumerate(DAYS)
            ]
            rows += [
                [
                    button("Будни", go("d", m=31)),
                    button("Выходные", go("d", m=96)),
                    button("Все дни", go("d", m=127)),
                ]
            ]
            if mask:
                rows.append([button("Выбрать начало →", go("s"))])
            rows.append([button("Отмена", "schedule")])
            return "Выберите дни. Пояс: " + zone_name + "\nИзменения ещё не сохранены.", inline(
                *rows
            )
        if mode in ("s", "e"):
            values = range(0, 1381, 60) if mode == "s" else range(start + 30, 1411, 30)
            choices = []
            for value in values:
                if mode == "s":
                    choices.append(
                        button(_clock(value), go("e", s=value, e=min(max(end, value + 60), 1410)))
                    )
                else:
                    choices.append(button(_clock(value), go("r", e=value)))
            rows = [choices[index : index + 4] for index in range(0, len(choices), 4)]
            rows.append(
                [button("Назад", go("d" if mode == "s" else "s")), button("Отмена", "schedule")]
            )
            return (
                "Во сколько начинать?"
                if mode == "s"
                else "Во сколько заканчивать? Начало: " + _clock(start)
            ) + "\nПояс: " + zone_name, inline(*rows)
        if not mask:
            raise HTTPException(422, "Select at least one study day")
        days = ", ".join(label for day, label in enumerate(DAYS) if mask & (1 << day))
        if mode == "r":
            return (
                f"Проверьте учебное время\n\nПояс: {zone_name}\n{days} · {_clock(start)}–{_clock(end)}\n\nЭта настройка заменит все доступные учебные окна. Занятые периоды и исключения сохранят свои местные часы. Время учёбы будет считаться по выбранному поясу; сроки существующих задач не изменятся.\n\nДо подтверждения ничего не сохранено.",
                inline(
                    [button("Сохранить учебное время", go("w"))],
                    [button("Изменить", go("d")), button("Отмена", "schedule")],
                ),
            )
        body = Schedule(
            timezone=zone_name,
            available_windows=[
                {"weekday": day, "start": _clock(start), "end": _clock(end)}
                for day in range(7)
                if mask & (1 << day)
            ],
            blocked_windows=current.blocked_windows if current else [],
            exceptions=current.exceptions if current else [],
        )
        save_schedule(c, user, body)
        if job_id:
            c.execute(
                "UPDATE jobs SET result=? WHERE id=? AND user_id=? AND kind='telegram_ui'",
                (json.dumps({"telegram_ui_effect": True, "schedule_action": action}), job_id, user),
            )
        return "Учебное время сохранено.\n\n" + _summary(body), inline(
            [button("План на сегодня", "today"), button("План на неделю", "week")],
            [button("Учебное время", "schedule")],
        )
