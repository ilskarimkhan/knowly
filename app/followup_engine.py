"""app/followup_engine.py - Proactive Goal Follow-ups and Daily Digests (Phase 3.1 & 3.2).

Features:
  1. Goal & Task Progress Follow-up (Phase 3.1):
     - Monitors scheduled study tasks after planned completion time.
     - Reaches out supportively: "Ты планировал разобрать конспект по {subject} до {time}.
       Удалось позаниматься? Нужна помощь с формулами?"
     - Respects user timezone and quiet_hours.
     - Provides 1-click interactive action buttons:
       [✅ Да, всё сделал!] [⏰ Перенести на завтра] [❓ Помоги разобраться] [📝 Конспект]
  2. Evening Digest (Phase 3.2):
     - Dispatched at 20:30-21:59 (prior to 22:00 quiet hours).
     - Summarizes today's accomplishments, productivity score, and remaining tasks.
     - 1-click rollover for uncompleted tasks with workload balance adjustment.
     - Reviews FSRS spaced repetition retention status.
  3. Interactive callback actions for Telegram:
     - fp:resched:{task_id} -> moves deadline to tomorrow.
     - fp:socratic:{task_id} -> launches step-by-step Socratic tutor.
     - fp:rollover:today -> moves all uncompleted tasks of today to tomorrow.
     - fp:tomorrow -> previews tomorrow's schedule and due cards.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.calendar_reminders import in_quiet
from app.db import changed, revision
from app.proactive_agent import primary_destination, quiet_hours, user_timezone
from app.service import enqueue
from app.telegram_ui import button, inline

logger = logging.getLogger("knowly.followup_engine")

EVENING_START_HOUR = 20
EVENING_END_HOUR = 22


def followup_alerts_due(
    c,
    user: str,
    now: float | None = None,
    delay_minutes: int = 15,
    max_delay_hours: int = 4,
) -> list[dict]:
    """Finds uncompleted tasks whose deadline passed between delay_minutes and max_delay_hours ago.

    Avoids sending during quiet hours and deduplicates per task per day.
    """
    stamp = time.time() if now is None else now
    tz = user_timezone(c, user)
    now_dt = datetime.fromtimestamp(stamp, tz=timezone.utc)
    q_start, q_end = quiet_hours(c, user)
    if in_quiet(now_dt, str(tz), q_start, q_end):
        return []

    from app.provenance import Reader

    min_past_stamp = stamp - max_delay_hours * 3600
    max_past_stamp = stamp - delay_minutes * 60

    rows = c.execute(
        "SELECT t.id, t.title, t.minutes AS duration_minutes, t.deadline, d.subject "
        "FROM tasks t "
        "JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id "
        "WHERE t.user_id=? AND d.status='scheduled'",
        (user,),
    ).fetchall()

    reader = Reader(c, user)
    due = []
    for r in rows:
        t_origins = reader.for_task(r["id"])
        if not reader.allowed(t_origins):
            continue
        try:
            dl_dt = datetime.fromisoformat(r["deadline"])
            if dl_dt.tzinfo is None:
                dl_dt = dl_dt.replace(tzinfo=tz)
            else:
                dl_dt = dl_dt.astimezone(tz)

            dl_stamp = dl_dt.timestamp()
            if min_past_stamp <= dl_stamp <= max_past_stamp:
                day_str = dl_dt.date().isoformat()
                key = f"proactive-followup:{r['id']}:{day_str}"
                sent = c.execute(
                    "SELECT 1 FROM jobs WHERE user_id=? AND dedupe_key=?", (user, key)
                ).fetchone()
                if not sent:
                    item = dict(r)
                    item["context_origins"] = t_origins
                    due.append(item)
        except (ValueError, TypeError):
            pass

    return due


def build_followup_message(
    task: dict, timezone_name: str | ZoneInfo, now: float | None = None
) -> dict:
    """Builds a polite, motivating progress check message with interactive options."""
    try:
        tz = ZoneInfo(timezone_name) if isinstance(timezone_name, str) else timezone_name
    except ZoneInfoNotFoundError:
        tz = ZoneInfo("UTC")

    dl_dt = datetime.fromisoformat(task["deadline"])
    if dl_dt.tzinfo is None:
        dl_dt = dl_dt.replace(tzinfo=tz)
    else:
        dl_dt = dl_dt.astimezone(tz)

    time_str = dl_dt.strftime("%H:%M")
    sub = f"[{task['subject']}] " if task.get("subject") and task["subject"] != "Общее" else ""
    task_id = str(task["id"])

    text = (
        f"👋 **Как успехи с учебой?**\n\n"
        f"Ты планировал позаниматься: {sub}«{task['title']}» (план был до {time_str}).\n"
        f"Удалось разобраться с материалом? Нужна помощь с формулами или разбором задач?"
    )

    markup = inline(
        [
            button("✅ Да, всё сделал!", f"tc:{task_id}"),
            button("⏰ На завтра", f"fp:resched:{task_id}"),
        ],
        [
            button("❓ Помоги с задачей", f"fp:socratic:{task_id}"),
            button("📝 Конспект", f"sn:{task_id}"),
        ],
    )

    return {
        "text": text,
        "reply_markup": markup,
    }


def evening_digest_due(c, user: str, now: float | None = None) -> bool:
    """Checks whether the evening reflection digest is due today."""
    stamp = time.time() if now is None else now
    tz = user_timezone(c, user)
    now_dt = datetime.fromtimestamp(stamp, tz=timezone.utc)
    q_start, q_end = quiet_hours(c, user)
    if in_quiet(now_dt, str(tz), q_start, q_end):
        return False

    local_dt = now_dt.astimezone(tz)
    if not (EVENING_START_HOUR <= local_dt.hour < EVENING_END_HOUR):
        return False

    day_str = local_dt.date().isoformat()
    key = f"proactive-evening:{day_str}"
    existing = c.execute(
        "SELECT 1 FROM jobs WHERE user_id=? AND dedupe_key=?", (user, key)
    ).fetchone()
    return existing is None


def build_evening_digest(c, user: str, now: float | None = None) -> dict:
    """Builds evening study reflection digest: completed tasks, rollovers, and memory retention."""
    from app.provenance import Reader, normalize

    stamp = time.time() if now is None else now
    tz = user_timezone(c, user)
    local_dt = datetime.fromtimestamp(stamp, tz=timezone.utc).astimezone(tz)
    today_date = local_dt.date()

    rows = c.execute(
        "SELECT t.id, t.title, t.minutes AS duration_minutes, t.deadline, d.subject, d.status "
        "FROM tasks t "
        "JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id "
        "WHERE t.user_id=?",
        (user,),
    ).fetchall()

    reader = Reader(c, user)
    today_completed = []
    today_uncompleted = []
    today_origins = []

    for r in rows:
        t_origins = reader.for_task(r["id"])
        if not reader.allowed(t_origins):
            continue
        try:
            dl_dt = datetime.fromisoformat(r["deadline"])
            if dl_dt.tzinfo is None:
                dl_dt = dl_dt.replace(tzinfo=tz)
            else:
                dl_dt = dl_dt.astimezone(tz)

            if dl_dt.date() == today_date:
                if r["status"] == "completed":
                    today_completed.append(r)
                    today_origins.extend(t_origins)
                elif r["status"] == "scheduled":
                    today_uncompleted.append(r)
                    today_origins.extend(t_origins)
        except (ValueError, TypeError):
            pass

    date_str = local_dt.strftime("%d.%m")
    lines = [f"🌙 **Итоги учебного дня ({date_str}):**\n"]

    if today_completed and not today_uncompleted:
        lines.append(
            f"🎉 **Великолепно!** Все запланированные задачи ({len(today_completed)}) выполнены!"
        )
        lines.append(
            "Твой учебный стрик растет, а материал надежно закреплен. Время заслуженного отдыха 🌟"
        )
    elif today_completed and today_uncompleted:
        lines.append(
            f"⚡ **Продуктивный день:** выполнено {len(today_completed)} из {len(today_completed) + len(today_uncompleted)} задач."
        )
        lines.append(f"Осталось невыполненных задач: **{len(today_uncompleted)}**.")
        for _idx, t in enumerate(today_uncompleted[:3], 1):
            sub = f"[{t['subject']}] " if t["subject"] and t["subject"] != "Общее" else ""
            lines.append(f"  • {sub}{t['title']}")
        if len(today_uncompleted) > 3:
            lines.append(f"  • ...и еще {len(today_uncompleted) - 3}")
        lines.append(
            "\nТы можешь перенести их на завтра в один клик, чтобы плавно распределить нагрузку 👇"
        )
    elif today_uncompleted:
        lines.append(f"📋 На сегодня оставалось задач: **{len(today_uncompleted)}**.")
        for _idx, t in enumerate(today_uncompleted[:3], 1):
            sub = f"[{t['subject']}] " if t["subject"] and t["subject"] != "Общее" else ""
            lines.append(f"  • {sub}{t['title']}")
        if len(today_uncompleted) > 3:
            lines.append(f"  • ...и еще {len(today_uncompleted) - 3}")
        lines.append(
            "\nЕсли сегодня не удалось позаниматься — ничего страшного, главное регулярность!"
        )
        lines.append("Перенеси задачи на завтра, чтобы сохранить фокус 👇")
    else:
        lines.append(
            "Сегодня не было запланированных задач. Отличный день для отдыха и перезагрузки!"
        )

    # Check FSRS flashcards retention
    try:
        from app.learning import due_fsrs_review_summary

        fsrs_info = due_fsrs_review_summary(c, user, now_ts=stamp)
        if fsrs_info and fsrs_info.get("due_count", 0) > 0:
            lines.append(
                f"\n🧠 **Интервальное повторение:** к завтрашнему дню созреет {fsrs_info['due_count']} карточек по теме «{fsrs_info['topic']}»."
            )
    except Exception:
        pass

    buttons = []
    if today_uncompleted:
        buttons.append([button("🔄 Перенести всё на завтра", "fp:rollover:today")])
    buttons.append([button("📅 План на завтра", "fp:tomorrow"), button("🧠 Повторить", "review")])

    return {
        "text": "\n".join(lines),
        "reply_markup": inline(*buttons),
        "context_origins": normalize(today_origins),
    }


def handle_followup_callback(
    c, user: str, action: str, now: float | None = None
) -> tuple[str, dict] | None:
    """Handles Telegram callback clicks for follow-up actions."""
    if not action.startswith("fp:"):
        return None

    parts = action.split(":")
    verb = parts[1] if len(parts) > 1 else ""
    param = parts[2] if len(parts) > 2 else ""

    tz = user_timezone(c, user)
    stamp = time.time() if now is None else now
    now_dt = datetime.fromtimestamp(stamp, tz=timezone.utc).astimezone(tz)
    today_date = now_dt.date()

    if verb == "resched" and param:
        task_id = param
        task_row = c.execute(
            "SELECT t.title, t.deadline, d.subject FROM tasks t "
            "JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id "
            "WHERE t.user_id=? AND t.id=?",
            (user, task_id),
        ).fetchone()
        if not task_row:
            return "Задача не найдена или уже удалена.", inline([button("📋 Задачи", "tasks")])

        try:
            cur_dl = datetime.fromisoformat(task_row["deadline"])
            if cur_dl.tzinfo is None:
                cur_dl = cur_dl.replace(tzinfo=tz)
            else:
                cur_dl = cur_dl.astimezone(tz)
        except Exception:
            cur_dl = now_dt

        new_dl = cur_dl + timedelta(days=1)
        c.execute(
            "UPDATE tasks SET deadline=? WHERE user_id=? AND id=?",
            (new_dl.isoformat(), user, task_id),
        )
        revision(c, user)
        changed(c, user, "task.updated", task_id)

        time_str = new_dl.strftime("%H:%M")
        date_str = new_dl.strftime("%d.%m")
        text = (
            f"📅 **Задача перенесена на завтра!**\n\n"
            f"«{task_row['title']}» запланирована на **{date_str} в {time_str}**.\n"
            f"Отдыхай сегодня со спокойной совестью 🌙"
        )
        markup = inline(
            [
                button("✅ Выполнил сейчас", f"tc:{task_id}"),
                button("📋 Все задачи", "tasks"),
            ]
        )
        return text, markup

    elif verb == "socratic" and param:
        task_id = param
        task_row = c.execute(
            "SELECT t.title, d.subject FROM tasks t "
            "JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id "
            "WHERE t.user_id=? AND t.id=?",
            (user, task_id),
        ).fetchone()
        if not task_row:
            return "Задача не найдена.", inline([button("📋 Задачи", "tasks")])

        from app.provenance import allowed as origins_allowed
        from app.provenance import origins_for

        if not origins_allowed(c, user, origins_for(c, user, "task", task_id)):
            return (
                "Доступ к материалам этой задачи отозван.",
                inline([button("📋 Задачи", "tasks")]),
            )

        from app.session_context import use_session_db
        from app.socratic_tutor import handle_socratic_turn

        with use_session_db(c):
            socr = handle_socratic_turn(
                user_id=user,
                user_text=f"Помоги с темой {task_row['title']}",
                subject=task_row["subject"] or "Физика",
                problem_text=task_row["title"],
            )
        return socr["text"], socr.get("reply_markup") or inline([button("📋 Задачи", "tasks")])

    elif verb == "rollover" and param == "today":
        rows = c.execute(
            "SELECT t.id, t.deadline FROM tasks t "
            "JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id "
            "WHERE t.user_id=? AND d.status='scheduled'",
            (user,),
        ).fetchall()

        rolled = 0
        for r in rows:
            try:
                dl = datetime.fromisoformat(r["deadline"])
                if dl.tzinfo is None:
                    dl = dl.replace(tzinfo=tz)
                else:
                    dl = dl.astimezone(tz)
                if dl.date() <= today_date or dl.timestamp() < stamp:
                    new_dl = dl + timedelta(days=1)
                    c.execute(
                        "UPDATE tasks SET deadline=? WHERE user_id=? AND id=?",
                        (new_dl.isoformat(), user, r["id"]),
                    )
                    rolled += 1
            except Exception:
                pass

        if rolled > 0:
            revision(c, user)
            changed(c, user, "task.updated", "rollover")
            text = f"🔄 **Успешно перенесено задач на завтра: {rolled}**.\nНагрузка плавно перераспределена на следующий день!"
        else:
            text = "Все задачи уже актуальны и запланированы на будущие даты."

        return text, inline(
            [button("📅 План на завтра", "fp:tomorrow"), button("📋 Задачи", "tasks")]
        )

    elif verb == "tomorrow":
        tomorrow_dt = now_dt + timedelta(days=1)
        tomorrow_date = tomorrow_dt.date()

        rows = c.execute(
            "SELECT t.id, t.title, t.minutes AS duration_minutes, t.deadline, d.subject "
            "FROM tasks t "
            "JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id "
            "WHERE t.user_id=? AND d.status='scheduled' "
            "ORDER BY t.deadline ASC",
            (user,),
        ).fetchall()

        tomorrow_tasks = []
        for r in rows:
            try:
                dl = datetime.fromisoformat(r["deadline"])
                if dl.tzinfo is None:
                    dl = dl.replace(tzinfo=tz)
                else:
                    dl = dl.astimezone(tz)
                if dl.date() == tomorrow_date:
                    tomorrow_tasks.append((r, dl))
            except Exception:
                pass

        # If no tasks exactly on tomorrow_date, check if there are any future scheduled tasks
        if not tomorrow_tasks and rows:
            for r in rows:
                try:
                    dl = datetime.fromisoformat(r["deadline"])
                    if dl.tzinfo is None:
                        dl = dl.replace(tzinfo=tz)
                    else:
                        dl = dl.astimezone(tz)
                    if dl.date() >= tomorrow_date:
                        tomorrow_tasks.append((r, dl))
                        break
                except Exception:
                    pass

        date_str = tomorrow_date.strftime("%d.%m")
        if tomorrow_tasks:
            lines = [f"📅 **План занятий на завтра ({date_str}):**\n"]
            for idx, (t, dl) in enumerate(tomorrow_tasks, 1):
                sub = f"[{t['subject']}] " if t["subject"] and t["subject"] != "Общее" else ""
                lines.append(f"{idx}. {sub}{t['title']} — {dl.strftime('%H:%M')}")
        else:
            lines = [
                f"📅 **На завтра ({date_str}) пока нет задач.**",
                "Отличный повод спланировать темы заранее или отдохнуть!",
            ]

        return "\n".join(lines), inline(
            [button("➕ Добавить задачу", "taskhelp"), button("📋 Все задачи", "tasks")]
        )

    return None


def tick_followups(c, now: float | None = None) -> int:
    """Periodic tick for follow-up alerts and evening digests."""
    stamp = time.time() if now is None else now
    users = c.execute(
        "SELECT DISTINCT s.user_id "
        "FROM sources s "
        "JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id "
        "WHERE s.platform='telegram' AND o.enabled=1"
    ).fetchall()

    enqueued = 0
    from app.telegram_format import format_reply

    for row in users:
        user = row["user_id"]
        sp_name = f"followup_user_{user.replace('-', '_')}"
        c.execute(f"SAVEPOINT {sp_name}")
        try:
            source_id, channel_id = primary_destination(c, user)
            if not source_id or not channel_id:
                c.execute(f"RELEASE SAVEPOINT {sp_name}")
                continue

            tz = user_timezone(c, user)
            local_dt = datetime.fromtimestamp(stamp, tz=timezone.utc).astimezone(tz)

            # 1. Check Goal & Task Follow-ups (Phase 3.1)
            followups = followup_alerts_due(c, user, now=stamp)
            for task in followups:
                msg = build_followup_message(task, tz, now=stamp)
                dl_dt = datetime.fromisoformat(task["deadline"])
                if dl_dt.tzinfo is None:
                    dl_dt = dl_dt.replace(tzinfo=tz)
                else:
                    dl_dt = dl_dt.astimezone(tz)
                key = f"proactive-followup:{task['id']}:{dl_dt.date().isoformat()}"
                formatted_text, entities = format_reply(msg["text"])
                enqueue(
                    c,
                    user,
                    "reply",
                    {
                        "source_id": source_id,
                        "channel_id": channel_id,
                        "text": formatted_text,
                        "entities": entities,
                        "reply_markup": msg["reply_markup"],
                        "context_origins": task.get("context_origins", []),
                    },
                    key,
                )
                enqueued += 1

            # 2. Check Evening Reflection Digest (Phase 3.2)
            if evening_digest_due(c, user, now=stamp):
                digest = build_evening_digest(c, user, now=stamp)
                day_str = local_dt.date().isoformat()
                key = f"proactive-evening:{day_str}"
                formatted_text, entities = format_reply(digest["text"])
                enqueue(
                    c,
                    user,
                    "reply",
                    {
                        "source_id": source_id,
                        "channel_id": channel_id,
                        "text": formatted_text,
                        "entities": entities,
                        "reply_markup": digest["reply_markup"],
                        "context_origins": digest.get("context_origins", []),
                    },
                    key,
                )
                enqueued += 1

            c.execute(f"RELEASE SAVEPOINT {sp_name}")
        except Exception as exc:
            c.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
            import logging

            logging.getLogger(__name__).warning("tick_followups failed for user %s: %s", user, exc)

    return enqueued
