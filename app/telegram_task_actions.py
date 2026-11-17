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
    if action.startswith(("fp:", "tr:", "ww:")):
        return True
    if bool(re.fullmatch(r"(?:task|prop):(?:create|apply|edit):[0-9a-f]{6,16}", action)):
        return True
    parts = action.split(":")
    try:
        if len(parts) == 2 and parts[0] in ("tc", "tp", "tx", "tu", "sn"):
            return str(UUID(parts[1])) == parts[1]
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
    with db(
        write=action.startswith(
            (
                "mt:",
                "ts:",
                "u:",
                "tc:",
                "tp:",
                "tx:",
                "tu:",
                "sn:",
                "fp:",
                "tr:",
                "ww:",
                "task:",
                "prop:",
            )
        )
    ) as c:
        if not binding or not bound(c, user, *binding):
            raise HTTPException(403, "Private chat no longer bound")
        if action.startswith(("task:", "prop:")):
            from app.brain_orchestrator import handle_proposal_callback

            res = handle_proposal_callback(c, user, action)
            if res:
                return res
            raise HTTPException(400, "Invalid proposal action")
        if action.startswith("fp:"):
            from app.followup_engine import handle_followup_callback

            res = handle_followup_callback(c, user, action)
            if res:
                return res
            raise HTTPException(400, "Invalid followup action")
        if action.startswith("tr:"):
            from app.travel_module import handle_travel_callback

            res = handle_travel_callback(c, user, action)
            if res:
                return res
            raise HTTPException(400, "Invalid travel action")
        if action.startswith("ww:"):
            from app.web_watcher import handle_web_watcher_callback

            res = handle_web_watcher_callback(c, user, action)
            if res:
                return res
            raise HTTPException(400, "Invalid web watcher action")
        parts = action.split(":")
        if parts[0] in ("tc", "tp", "tx", "tu", "sn"):
            from app.db import changed, revision

            task_id = parts[1]
            task_row = c.execute(
                "SELECT t.id, t.title, t.deadline, d.status, d.subject FROM tasks t JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id WHERE t.id=? AND t.user_id=?",
                (task_id, user),
            ).fetchone()
            if not task_row:
                raise HTTPException(404, "Task not found")

            title = task_row["title"]
            if parts[0] == "sn":
                from app.study_notes import generate_study_notes

                notes = generate_study_notes(
                    c, user, title, subject=task_row["subject"], task_id=task_id
                )
                text = (
                    f"📚 **{notes['title']}**\n\n"
                    f"{notes['summary_text']}\n\n"
                    "📄 Документ конспекта прикреплён к вашим материалам."
                )
                markup = inline(
                    [button("🗂 Карточки для самопроверки", f"fc:q:{notes['document_id']}:0")],
                    [button("📋 К задаче", f"t:{task_id}")],
                )
                return text, markup
            if parts[0] == "tc":
                c.execute(
                    "UPDATE task_details SET status='completed' WHERE user_id=? AND task_id=?",
                    (user, task_id),
                )
                revision(c, user)
                changed(c, user, "task.completed", task_id)
                text = f"🎉 Отлично! Задача «{title}» выполнена."
                markup = inline(
                    [button("↩️ Вернуть в план", f"tu:{task_id}"), button("📋 Задачи", "tasks")]
                )
                return text, markup
            elif parts[0] == "tp":
                try:
                    cur_dl = datetime.fromisoformat(task_row["deadline"])
                except Exception:
                    cur_dl = datetime.now(timezone.utc)
                new_dl = cur_dl + timedelta(hours=1)
                c.execute(
                    "UPDATE tasks SET deadline=? WHERE user_id=? AND id=?",
                    (new_dl.isoformat(), user, task_id),
                )
                revision(c, user)
                changed(c, user, "task.updated", task_id)
                zone = user_zone(user, c)
                new_time_str = new_dl.astimezone(zone).strftime("%H:%M")
                text = f"⏰ Срок сдачи задачи «{title}» перенесён на 1 час (до {new_time_str})."
                markup = inline(
                    [
                        button("✅ Завершить", f"tc:{task_id}"),
                        button("⏰ Ещё +1 час", f"tp:{task_id}"),
                        button("📋 Задачи", "tasks"),
                    ]
                )
                return text, markup
            elif parts[0] == "tx":
                c.execute(
                    "UPDATE task_details SET status='cancelled' WHERE user_id=? AND task_id=?",
                    (user, task_id),
                )
                revision(c, user)
                changed(c, user, "task.cancelled", task_id)
                text = f"❌ Задача «{title}» отменена."
                markup = inline(
                    [button("↩️ Восстановить", f"tu:{task_id}"), button("📋 Задачи", "tasks")]
                )
                return text, markup
            elif parts[0] == "tu":
                c.execute(
                    "UPDATE task_details SET status='scheduled' WHERE user_id=? AND task_id=?",
                    (user, task_id),
                )
                revision(c, user)
                changed(c, user, "task.scheduled", task_id)
                text = f"↩️ Задача «{title}» возвращена в план."
                markup = inline(
                    [
                        button("✅ Завершить", f"tc:{task_id}"),
                        button("⏰ +1 час", f"tp:{task_id}"),
                        button("📋 Задачи", "tasks"),
                    ]
                )
                return text, markup
        elif action == "last":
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
                    "complete" if parts[1] == "c" else ("cancel" if parts[1] == "x" else "restore")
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
