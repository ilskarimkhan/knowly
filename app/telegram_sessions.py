"""Explicit self-reported study time; elapsed clock time never creates progress."""

import hashlib
import re
from uuid import UUID

from fastapi import HTTPException

from app.db import db, revision


def recognizes(action):
    if not isinstance(action, str) or len(action) > 62:
        return False
    parts = action.split(":")
    try:
        if str(UUID(parts[-1])) != parts[-1]:
            return False

        def number(value, maximum):
            return bool(re.fullmatch(r"0|[1-9][0-9]{0,11}", value)) and int(value) <= maximum

        return (
            (len(parts) == 2 and parts[0] == "lp")
            or (len(parts) == 3 and parts[0] == "lh" and number(parts[1], 100000))
            or (len(parts) == 3 and parts[0] == "lv" and number(parts[1], 999999999999))
            or (
                len(parts) == 4
                and parts[0] in ("lm", "lc")
                and number(parts[1], 480)
                and int(parts[1]) > 0
                and number(parts[2], 999999999999)
            )
        )
    except (IndexError, ValueError):
        return False


def navigation(action):
    return recognizes(action) and action.startswith(("lp:", "lh:", "lm:"))


def _progress(value):
    return (
        f"Исходная оценка: {value['estimated_minutes']} мин\n"
        f"Записано занятий: {value['studied_minutes']} мин\n"
        f"Зачтено в объём задачи: {value['credited_minutes']} мин\n"
        f"Осталось по оценке: {value['remaining_minutes']} мин"
    )


def _result(receipt):
    from app.telegram_ui import button, inline

    task = receipt["task_id"]
    voided = receipt["status"] == "voided"
    text = (
        "Запись занятия отменена. План снова учитывает этот объём."
        if voided
        else f"Занятие записано: {receipt['minutes']} мин. В объём задачи зачтено {receipt['credited_minutes']} мин."
    )
    text += "\n\n" + _progress(receipt["progress"])
    if not receipt["progress"]["remaining_minutes"]:
        text += "\n\nОценочный объём исчерпан. Если задача готова, подтвердите выполнение в её карточке."
    rows = []
    if receipt["void_available"]:
        rows.append(
            [
                button(
                    "↩️ Отменить запись занятия",
                    f"lv:{receipt['recorded_revision']}:{receipt['session_id']}",
                )
            ]
        )
    rows.extend(
        [
            [button("Открыть задачу", "t:" + task), button("История занятий", "lh:0:" + task)],
            [button("📅 Обновить план", "today")],
        ]
    )
    return text, inline(*rows)


def handle(user, action, binding, job_id=None):
    from app.privacy import active
    from app.study_sessions import list_sessions, record, void
    from app.tasks import view
    from app.telegram_navigation import access
    from app.telegram_ui import button, inline, local_time, user_zone

    if not recognizes(action):
        raise HTTPException(400, "Unknown study session action")
    parts = action.split(":")
    mutating = parts[0] in ("lc", "lv")
    if mutating and not job_id:
        raise HTTPException(409, "A durable action request is required")
    with db(write=mutating) as c:
        if mutating:
            revision(c, user)
        active(c, user)
        if not binding or not access(c, user, *binding):
            raise HTTPException(403, "Private chat no longer bound")
        if parts[0] == "lv":
            return _result(void(c, user, parts[2], int(parts[1]), binding=binding))
        if parts[0] == "lc":
            # The visible account-bound button is the request identity. Telegram
            # can assign a new callback query ID to a second press of that button.
            key = (
                "telegram-session:"
                + hashlib.sha256(
                    (binding[0] + "\n" + binding[1] + "\n" + action).encode()
                ).hexdigest()
            )
            return _result(
                record(c, user, parts[3], int(parts[1]), int(parts[2]), key, binding=binding)
            )
        task_id = parts[-1]
        task = view(c, user, task_id)
        if parts[0] == "lh":
            listing = list_sessions(c, user, task_id, page=int(parts[1]))
            zone = user_zone(user, c)
            lines = [
                "Занятия · " + task["title"][:150],
                _progress(listing["progress"]),
                "Часовой пояс: " + zone.key,
            ]
            rows = []
            for entry in listing["sessions"]:
                # Self-reported time is logged now, not a fabricated start/end.
                lines.append(
                    f"\n{local_time(entry['created_at'], user, zone)} · {entry['minutes']} мин · зачтено {entry['credited_minutes']} мин"
                    + (" · отменено" if entry["status"] == "voided" else "")
                )
                if entry["void_available"]:
                    rows.append(
                        [
                            button(
                                "↩️ Отменить последнюю запись",
                                f"lv:{entry['recorded_revision']}:{entry['session_id']}",
                            )
                        ]
                    )
            if not listing["history_available"]:
                lines.append(
                    "\nИстория занятий доступна на основном сервере. Здесь виден синхронизированный прогресс."
                )
            elif not listing["sessions"]:
                lines.append("\nЗаписей занятий пока нет.")
            page = listing["page"]
            paging = ([button("←", f"lh:{page - 1}:{task_id}")] if page else []) + (
                [button("→", f"lh:{page + 1}:{task_id}")] if listing["has_more"] else []
            )
            if paging:
                rows.append(paging)
            rows.extend(
                [
                    [button("Записать занятие", "lp:" + task_id)],
                    [button("К задаче", "t:" + task_id)],
                ]
            )
            return "\n".join(lines), inline(*rows)
        if task["status"] != "scheduled":
            return (
                "Занятие можно записать для задачи в работе. История предыдущих записей сохранена.",
                inline(
                    [button("История занятий", "lh:0:" + task_id)],
                    [button("К задаче", "t:" + task_id)],
                ),
            )
        from app.study_progress_sync import require_session_write

        try:
            require_session_write(c, user)
        except HTTPException as error:
            if (
                not isinstance(error.detail, dict)
                or error.detail.get("code") != "STUDY_SESSIONS_CANONICAL_ONLY"
            ):
                raise
            return (
                "Запись занятий доступна на основном сервере. Здесь виден синхронизированный прогресс.",
                inline(
                    [button("История и прогресс", "lh:0:" + task_id)],
                    [button("К задаче", "t:" + task_id)],
                ),
            )
        minutes = 25 if parts[0] == "lp" else int(parts[1])
        if parts[0] == "lm" and task["revision"] != int(parts[2]):
            return "Данные изменились. Откройте запись занятия заново.", inline(
                [button("Открыть заново", "lp:" + task_id)]
            )
        current = task["revision"]
        credited = min(minutes, task["remaining_minutes"])
        text = (
            "⏱ Записать прошедшее занятие\n\n"
            f"Занимался: {minutes} мин\nВ объём задачи будет зачтено: {credited} мин\n"
            f"После записи останется по оценке: {max(0, task['remaining_minutes'] - credited)} мин\n\n"
            "Укажите время, которое действительно потратили. Это ваша запись о занятии, а не оценка освоения темы. Срок сдачи и статус задачи не изменятся."
        )
        controls = [
            button(label, f"lm:{minutes + delta}:{current}:{task_id}")
            for label, delta in (("−5", -5), ("−1", -1), ("+1", 1), ("+5", 5))
            if 1 <= minutes + delta <= 480
        ]
        return text, inline(
            [
                button(f"{value} мин", f"lm:{value}:{current}:{task_id}")
                for value in (15, 25, 45, 60)
            ],
            controls,
            [button(f"Записать {minutes} мин", f"lc:{minutes}:{current}:{task_id}")],
            [button("История занятий", "lh:0:" + task_id), button("Назад", "t:" + task_id)],
        )
