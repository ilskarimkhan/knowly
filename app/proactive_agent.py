"""Proactive Telegram chat briefings and deadline proximity alerts."""

import json
import os
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.calendar_reminders import in_quiet
from app.service import enqueue
from app.telegram_ui import button, inline

MORNING_START_HOUR = 8
MORNING_END_HOUR = 12


def user_timezone(c, user):
    timetable = c.execute("SELECT timezone FROM schedules WHERE user_id=?", (user,)).fetchone()
    if timetable and timetable["timezone"]:
        try:
            return ZoneInfo(timetable["timezone"])
        except ZoneInfoNotFoundError:
            pass
    reminder = c.execute(
        "SELECT timezone FROM learning_reminders WHERE user_id=?", (user,)
    ).fetchone()
    if reminder and reminder["timezone"]:
        try:
            return ZoneInfo(reminder["timezone"])
        except ZoneInfoNotFoundError:
            pass
    return ZoneInfo("Asia/Qyzylorda")


def quiet_hours(c, user):
    row = c.execute(
        "SELECT quiet_start, quiet_end FROM learning_reminders WHERE user_id=?", (user,)
    ).fetchone()
    if row and row["quiet_start"] and row["quiet_end"]:
        return row["quiet_start"], row["quiet_end"]
    return "22:00", "08:00"


def primary_destination(c, user):
    from app.provenance import source_allowed

    row = c.execute(
        "SELECT s.id AS source_id, o.agent_channels "
        "FROM sources s "
        "JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id "
        "WHERE s.user_id=? AND s.platform='telegram' AND o.enabled=1",
        (user,),
    ).fetchone()
    if not row or not row["agent_channels"]:
        return None, None
    try:
        channels = json.loads(row["agent_channels"])
        if channels and isinstance(channels, list):
            for ch in channels:
                ch_str = str(ch)
                if source_allowed(c, user, row["source_id"], ch_str, "agent"):
                    return row["source_id"], ch_str
    except (ValueError, TypeError):
        pass
    return None, None


def record_proactive_sent(c, user, kind, ident):
    key = f"proactive-{kind}:{ident}"
    c.execute(
        "INSERT INTO jobs VALUES(?,?,'reply','{}','completed',0,0,NULL,NULL,'{\"status\":\"sent\"}',NULL,?) "
        "ON CONFLICT(user_id,dedupe_key) DO NOTHING",
        (str(time.time()), user, key),
    )


def morning_briefing_due(c, user, now=None):
    stamp = time.time() if now is None else now
    tz = user_timezone(c, user)
    now_dt = datetime.fromtimestamp(stamp, tz=timezone.utc)
    q_start, q_end = quiet_hours(c, user)
    if in_quiet(now_dt, str(tz), q_start, q_end):
        return False
    local_dt = now_dt.astimezone(tz)
    if not (MORNING_START_HOUR <= local_dt.hour < MORNING_END_HOUR):
        return False
    day_str = local_dt.date().isoformat()
    key = f"proactive-briefing:{day_str}"
    existing = c.execute(
        "SELECT 1 FROM jobs WHERE user_id=? AND dedupe_key=?", (user, key)
    ).fetchone()
    return existing is None


def build_morning_briefing(c, user, now=None):
    from app.provenance import Reader, normalize

    stamp = time.time() if now is None else now
    tz = user_timezone(c, user)
    local_dt = datetime.fromtimestamp(stamp, tz=timezone.utc).astimezone(tz)

    tasks = c.execute(
        "SELECT t.id, t.title, t.minutes AS duration_minutes, t.deadline, d.subject "
        "FROM tasks t "
        "JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id "
        "WHERE t.user_id=? AND d.status='scheduled' "
        "ORDER BY t.deadline ASC LIMIT 10",
        (user,),
    ).fetchall()

    reader = Reader(c, user)
    today_tasks = []
    today_origins = []
    total_minutes = 0
    for t in tasks:
        t_origins = reader.for_task(t["id"])
        if not reader.allowed(t_origins):
            continue
        try:
            dl_dt = datetime.fromisoformat(t["deadline"])
            if dl_dt.tzinfo is None:
                dl_dt = dl_dt.replace(tzinfo=tz)
            else:
                dl_dt = dl_dt.astimezone(tz)
            if dl_dt.date() == local_dt.date():
                today_tasks.append((t, dl_dt))
                today_origins.extend(t_origins)
                total_minutes += t["duration_minutes"] or 45
        except (ValueError, TypeError):
            pass

    proposals_count = c.execute(
        "SELECT COUNT(*) FROM proposals WHERE user_id=? AND status='pending'", (user,)
    ).fetchone()[0]

    date_formatted = local_dt.strftime("%d.%m")
    text_lines = [f"🌅 Доброе утро! План на сегодня ({date_formatted}):\n"]

    if today_tasks:
        text_lines.append(
            f"📋 Запланировано задач: {len(today_tasks)} (всего ~{total_minutes} мин)"
        )
        for idx, (t, dl_dt) in enumerate(today_tasks[:5], 1):
            time_str = dl_dt.strftime("%H:%M")
            dur = f"{t['duration_minutes']} мин" if t["duration_minutes"] else "45 мин"
            sub = f"[{t['subject']}] " if t["subject"] and t["subject"] != "Общее" else ""
            text_lines.append(f"{idx}. {sub}{t['title']} — {dur} (дедлайн {time_str})")
        if len(today_tasks) > 5:
            text_lines.append(f"  ...и ещё {len(today_tasks) - 5} задач.")
    else:
        text_lines.append(
            "На сегодня нет горящих дедлайнов — отличный день, чтобы разобрать материалы или отдохнуть!"
        )

    if proposals_count > 0:
        text_lines.append(
            f"\n⚡ Есть {proposals_count} неразобранных заданий из чатов, ожидающих подтверждения."
        )

    # 3. Spaced repetition breakfast cards (Phase 3.2)
    buttons = []
    try:
        from app.learning import due_fsrs_review_summary

        fsrs_info = due_fsrs_review_summary(c, user, now_ts=stamp)
        if fsrs_info and fsrs_info.get("due_count", 0) > 0:
            text_lines.append(
                f"\n💡 **Интервальное повторение за завтраком:** {fsrs_info['due_count']} карточек по теме «{fsrs_info['topic']}» (~{fsrs_info['recommended_minutes']} мин)."
            )
            buttons.append(button("🧠 Повторить", "review"))
    except Exception:
        pass

    text_lines.append("\nХорошего и продуктивного учебного дня!")

    if proposals_count > 0:
        buttons.append(button("⚡ Предложения", "menu"))
    buttons.append(button("📋 Задачи", "tasks"))
    buttons.append(button("📅 План", "today"))

    return {
        "text": "\n".join(text_lines),
        "reply_markup": inline(buttons),
        "context_origins": normalize(today_origins),
    }


def deadline_alerts_due(c, user, now=None, horizon_hours=2):
    from app.provenance import Reader

    stamp = time.time() if now is None else now
    tz = user_timezone(c, user)
    now_dt = datetime.fromtimestamp(stamp, tz=timezone.utc)
    q_start, q_end = quiet_hours(c, user)
    if in_quiet(now_dt, str(tz), q_start, q_end):
        return []

    horizon_stamp = stamp + horizon_hours * 3600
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
            if stamp < dl_stamp <= horizon_stamp:
                key = f"proactive-deadline:{r['id']}:{dl_dt.date().isoformat()}"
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


def build_deadline_alert(task, timezone_name, now=None):
    stamp = time.time() if now is None else now
    try:
        tz = ZoneInfo(timezone_name) if isinstance(timezone_name, str) else timezone_name
    except ZoneInfoNotFoundError:
        tz = ZoneInfo("UTC")

    dl_dt = datetime.fromisoformat(task["deadline"])
    if dl_dt.tzinfo is None:
        dl_dt = dl_dt.replace(tzinfo=tz)
    else:
        dl_dt = dl_dt.astimezone(tz)

    left_minutes = max(1, int((dl_dt.timestamp() - stamp) / 60))
    hours_left = left_minutes // 60
    mins_left = left_minutes % 60
    if hours_left > 0:
        time_left_str = f"~{hours_left} ч {mins_left} мин"
    else:
        time_left_str = f"~{mins_left} мин"

    sub = f"[{task['subject']}] " if task.get("subject") and task["subject"] != "Общее" else ""
    dur = f"{task['duration_minutes']} мин" if task.get("duration_minutes") else "45 мин"

    text = (
        f"⏰ Скоро дедлайн: {sub}«{task['title']}»\n"
        f"📅 Срок сдачи: {dl_dt.strftime('%H:%M')} (осталось {time_left_str})\n"
        f"⏱ Оценка времени: {dur}\n\n"
        "Отметьте результат, когда закончите:"
    )

    task_id = str(task["id"])
    markup = inline(
        [
            button("✅ Сделано", f"tc:{task_id}"),
            button("⏰ +1 час", f"tp:{task_id}"),
        ]
    )

    return {
        "text": text,
        "reply_markup": markup,
    }


def tick_proactive(c, now=None):
    if os.getenv("KNOWLY_PROACTIVE", "1") == "0":
        return 0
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
        sp_name = f"proactive_user_{user.replace('-', '_')}"
        c.execute(f"SAVEPOINT {sp_name}")
        try:
            source_id, channel_id = primary_destination(c, user)
            if not source_id or not channel_id:
                c.execute(f"RELEASE SAVEPOINT {sp_name}")
                continue

            tz = user_timezone(c, user)
            local_dt = datetime.fromtimestamp(stamp, tz=timezone.utc).astimezone(tz)

            # 1. Check Morning Briefing
            if morning_briefing_due(c, user, now=stamp):
                briefing = build_morning_briefing(c, user, now=stamp)
                day_str = local_dt.date().isoformat()
                key = f"proactive-briefing:{day_str}"
                formatted_text, entities = format_reply(briefing["text"])
                enqueue(
                    c,
                    user,
                    "reply",
                    {
                        "source_id": source_id,
                        "channel_id": channel_id,
                        "text": formatted_text,
                        "entities": entities,
                        "reply_markup": briefing["reply_markup"],
                        "context_origins": briefing.get("context_origins", []),
                    },
                    key,
                )
                enqueued += 1

            # 2. Check Deadline Proximity Alerts
            alerts = deadline_alerts_due(c, user, now=stamp, horizon_hours=2)
            for task in alerts:
                alert = build_deadline_alert(task, tz, now=stamp)
                dl_dt = datetime.fromisoformat(task["deadline"])
                if dl_dt.tzinfo is None:
                    dl_dt = dl_dt.replace(tzinfo=tz)
                else:
                    dl_dt = dl_dt.astimezone(tz)
                key = f"proactive-deadline:{task['id']}:{dl_dt.date().isoformat()}"
                formatted_text, entities = format_reply(alert["text"])
                enqueue(
                    c,
                    user,
                    "reply",
                    {
                        "source_id": source_id,
                        "channel_id": channel_id,
                        "text": formatted_text,
                        "entities": entities,
                        "reply_markup": alert["reply_markup"],
                        "context_origins": task.get("context_origins", []),
                    },
                    key,
                )
                enqueued += 1

            c.execute(f"RELEASE SAVEPOINT {sp_name}")
        except Exception as exc:
            c.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
            import logging

            logging.getLogger(__name__).warning("tick_proactive failed for user %s: %s", user, exc)

    # 3. Check Goal Follow-ups and Evening Digest (Phase 3.1 & 3.2)
    try:
        from app.followup_engine import tick_followups

        enqueued += tick_followups(c, now=stamp)
    except Exception:
        pass

    return enqueued
