"""Explicit postponement changes the start constraint, never the submission deadline."""

import re
from datetime import datetime, time, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException

from app.db import db
from app.planner import wall
from app.task_actions import latest, perform, undo
from app.tasks import view


def recognizes(action):
    if action == "last":
        return True
    if not isinstance(action, str) or len(action) > 62:
        return False
    parts = action.split(":")
    try:
        if len(parts) == 2 and parts[0] == "mv":
            return str(UUID(parts[1])) == parts[1]
        if len(parts) == 4 and parts[0] == "ts":
            return (
                parts[1] in ("c", "r", "x")
                and bool(re.fullmatch(r"0|[1-9][0-9]{0,11}", parts[2]))
                and str(UUID(parts[3])) == parts[3]
            )
        if len(parts) in (3, 4) and parts[0] in ("mt", "u"):
            return (
                (
                    (parts[0] == "u" and len(parts) == 3)
                    or (
                        parts[0] == "mt"
                        and len(parts) == 4
                        and bool(re.fullmatch(r"[0-9a-z]{1,7}", parts[2]))
                    )
                )
                and bool(re.fullmatch(r"0|[1-9][0-9]{0,11}", parts[1]))
                and str(UUID(parts[-1])) == parts[-1]
            )
    except ValueError:
        pass
    return False


def _base36(value):
    text = ""
    while value:
        value, digit = divmod(value, 36)
        text = "0123456789abcdefghijklmnopqrstuvwxyz"[digit] + text
    return text or "0"


def handle(user, action, binding, job_id=None):
    from app.telegram_ui import bound, button, inline, user_zone

    if not recognizes(action):
        raise HTTPException(400, "Unknown task action")
    with db(write=action.startswith(("mt:", "ts:", "u:"))) as c:
        if not binding or not bound(c, user, *binding):
            raise HTTPException(403, "Private chat no longer bound")
        parts = action.split(":")
        if action == "last":
            receipt = latest(c, user)
            if not receipt or not receipt["undo_available"]:
                return (
                    "Последнее действие уже нельзя отменить: данные изменились или отмена выполнена.",
                    inline([button("📋 Задачи", "tasks")]),
                )
        elif parts[0] == "mv":
            task = view(c, user, parts[1])
            if task["status"] != "scheduled":
                raise HTTPException(409, "Only scheduled tasks can be postponed")
            zone = user_zone(user, c)
            now = datetime.now(timezone.utc)
            choices = [("Через час", (now + timedelta(hours=1)).replace(second=0, microsecond=0))]
            for days in (1, 3, 7):
                try:
                    choices.append(
                        (
                            f"Через {days} дн.",
                            wall(
                                now.astimezone(zone).date() + timedelta(days=days), time(16), zone
                            ),
                        )
                    )
                except HTTPException:
                    continue
            rows = [
                [
                    button(
                        f"{label} · {instant.astimezone(zone):%d.%m %H:%M}",
                        f"mt:{task['revision']}:{_base36(int(instant.timestamp()) // 60)}:{task['id']}",
                    )
                ]
                for label, instant in choices
                if now < instant < datetime.fromisoformat(task["deadline"])
            ]
            text = (
                "Выберите, когда можно начать заниматься. Срок сдачи не изменится.\nПояс: "
                + zone.key
            )
            if not rows:
                text += "\nДо срока сдачи нет подходящего варианта переноса."
            rows.append([button("Назад к задаче", "t:" + task["id"])])
            return text, inline(*rows)
        elif parts[0] == "u":
            receipt = undo(c, user, parts[2], int(parts[1]), binding)
            return (
                "Последнее действие отменено. Срок сдачи и исходные материалы сохранены.",
                inline(
                    [
                        button("Открыть задачу", "t:" + receipt["task_id"]),
                        button("📋 Задачи", "tasks"),
                    ]
                ),
            )
        else:
            if not job_id:
                raise HTTPException(409, "A durable action request is required")
            if parts[0] == "mt":
                try:
                    instant = datetime.fromtimestamp(int(parts[2], 36) * 60, timezone.utc)
                except (ValueError, OverflowError, OSError):
                    raise HTTPException(422, "Invalid postponement time") from None
                receipt = perform(
                    c, user, parts[3], "postpone", int(parts[1]), job_id, instant, binding
                )
            else:
                action_kind = (
                    "complete"
                    if parts[1] == "c"
                    else ("cancel" if parts[1] == "x" else "restore")
                )
                receipt = perform(
                    c,
                    user,
                    parts[3],
                    action_kind,
                    int(parts[2]),
                    job_id,
                    binding=binding,
                )
        rows = [[button("Открыть задачу", "t:" + receipt["task_id"]), button("📋 Задачи", "tasks")]]
        if receipt["undo_available"]:
            rows.insert(
                0,
                [
                    button(
                        "↩️ Отменить действие",
                        f"u:{receipt['after_revision']}:{receipt['action_id']}",
                    )
                ],
            )
        text = (
            "Действие сохранено. Срок сдачи не изменён."
            if action != "last"
            else "Можно отменить последнее действие с задачей."
        )
        return text, inline(*rows)
