"""Telegram controls. Every action is scoped to a bound private chat and account."""

import asyncio
import json
import time
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app import telegram_reads as reads
from app.blocking import run
from app.db import changed, db, revision
from app.planner import load_schedule, plan_period
from app.service import enqueue, owned_task, set_status


def button(text, action):
    return {"text": text, "callback_data": "k:" + action}


def inline(*rows):
    return {"inline_keyboard": list(rows)}


MENU = inline(
    [button("📋 Задачи", "tasks"), button("📅 Сегодня", "today")],
    [button("📆 Неделя", "week"), button("📎 Документы", "documents")],
    [button("🗓 Календарь", "calendar"), button("📖 Повторение", "review")],
    [button("🕒 Учебные окна", "schedule")],
    [button("↩️ Последнее действие", "last")],
    [button("⚙️ Настройки", "settings"), button("❓ Помощь", "help")],
)


class DraftScreen(tuple):
    """Keep draft provenance with its rendered text through queue/await boundaries."""

    def __new__(
        cls,
        text,
        markup,
        origins,
        study_resource=None,
        calendar_snapshot=None,
        learning_snapshot=None,
    ):
        from app.provenance import normalize

        screen = super().__new__(cls, (text, markup))
        screen.context_origins = normalize(origins)
        screen.study_resource = study_resource
        screen.calendar_snapshot = calendar_snapshot
        screen.learning_snapshot = learning_snapshot
        return screen


def delivery_allowed(user, screen, connection=None):
    if not isinstance(screen, DraftScreen):
        return True
    from app.provenance import allowed

    with nullcontext(connection) if connection is not None else db(read_only=True) as c:
        if screen.calendar_snapshot is not None:
            from app.calendar_sources import screen_allowed

            if not screen_allowed(c, user, screen.calendar_snapshot):
                return False
        if screen.learning_snapshot is not None:
            from app.telegram_review import screen_allowed

            if not screen_allowed(c, user, screen.learning_snapshot):
                return False
        if screen.study_resource and not study_resource_current(c, user, screen.study_resource):
            return False
        return allowed(c, user, screen.context_origins)


def study_resource_current(c, user, reference):
    from app.provenance import allowed, normalize, origins_for

    exists = bool(
        isinstance(reference, dict)
        and set(reference) == {"task_id", "resource_id"}
        and isinstance(reference["task_id"], str)
        and isinstance(reference["resource_id"], str)
        and c.execute(
            "SELECT 1 FROM resources WHERE user_id=? AND task_id=? AND id=? AND NOT EXISTS(SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind='resource' AND origin_id=?)",
            (user, reference["task_id"], reference["resource_id"], user, reference["resource_id"]),
        ).fetchone()
    )
    if not exists:
        return False
    current = origins_for(c, user, "resource", reference["resource_id"])
    return bool(current) and allowed(
        c, user, normalize(current + origins_for(c, user, "task", reference["task_id"]))
    )


def legacy_draft_reply(payload):
    """Old draft screens are recognizable by their proposal/edit controls."""
    if "context_origins" in payload:
        return False
    markup = payload.get("reply_markup")
    rows = markup.get("inline_keyboard", []) if isinstance(markup, dict) else []
    for row in rows:
        if not isinstance(row, list):
            continue
        for item in row:
            action = parse_action(item.get("callback_data")) if isinstance(item, dict) else None
            if action and action.startswith(("a:", "c:", "e:", "d:", "m:", "h:", "q:")):
                return True
    return False


def proposal_origins(c, user, ident):
    from app.agent import check_proposal_context, proposal_envelope

    row = c.execute(
        "SELECT actions FROM proposals WHERE id=? AND user_id=?", (ident, user)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Proposal not found")
    return check_proposal_context(c, user, ident, proposal_envelope(row["actions"]))


def navigation_action(action):
    from app.telegram_review import navigation as review_navigation

    if review_navigation(action):
        return True
    from app.telegram_sessions import navigation as session_navigation

    if session_navigation(action):
        return True
    from app.telegram_study import navigation

    if navigation(action):
        return True
    if action and action.startswith(("p:", "mv:", "fc:")) or action == "last":
        return True
    if action == "schedule" or (
        action and (action.startswith(("sc:t:", "sc:d:", "sc:s:", "sc:e:", "sc:r:", "h:")))
    ):
        return True
    return action in (
        "menu",
        "today",
        "week",
        "settings",
        "help",
        "documents",
        "consent",
        "calendar",
    ) or (action is not None and action.startswith(("tasks", "t:", "e:")))


def callback_target(source, query, action, channel):
    """Writes retain durable deduplication and authorization before enqueue."""
    from app.telegram_navigation import access

    with db(write=True) as c:
        if not access(c, source["user_id"], source["id"], channel):
            return None
        if action.startswith("n:"):
            from app.db import revision
            from app.telegram_documents import context, token

            _, document_id, expected = action.split(":")
            revision(c, source["user_id"])
            try:
                context(c, source["user_id"], source["id"], channel, document_id)
            except HTTPException as error:
                if error.status_code in (403, 404, 409):
                    return None
                raise
            if token(c, source["user_id"], document_id) != expected:
                return None
            field = (
                "payload::jsonb->>'document_id'"
                if c.postgres
                else "json_extract(payload,'$.document_id')"
            )
            failures = c.execute(
                "SELECT count(*) AS n FROM jobs WHERE user_id=? AND kind='document_next' AND status='failed' AND "
                + field
                + "=?",
                (source["user_id"], document_id),
            ).fetchone()["n"]
            job = enqueue(
                c,
                source["user_id"],
                "document_next",
                {
                    "source_id": source["id"],
                    "channel_id": channel,
                    "document_id": document_id,
                    "requested_at": time.time(),
                },
                "document-next:"
                + source["id"]
                + ":"
                + channel
                + ":"
                + document_id
                + ":"
                + expected
                + ":"
                + str(failures),
            )
            return {"status": "accepted", "job_id": job}
        job = enqueue(
            c,
            source["user_id"],
            "telegram_ui",
            {
                "source_id": source["id"],
                "channel_id": channel,
                "action": action,
                "message_id": query["message"]["message_id"],
                "requested_at": time.time(),
            },
            "telegram-ui:" + source["id"] + ":" + query["id"],
        )
    return {"status": "accepted", "job_id": job}


def proposal_buttons(ident, actions=None, states=None):
    ident = str(UUID(ident))
    pending = [
        index for index in range(len(actions or [])) if not states or states[index] == "pending"
    ]
    rows = (
        [[button("✅ Подтвердить", "a:" + ident), button("✖️ Отменить", "c:" + ident)]]
        if states is None or pending
        else []
    )
    for index, action in enumerate(actions or []):
        if action["tool"] == "create_task" and (states is None or states[index] == "pending"):
            rows.append(
                [button(f"✏️ Задание {index + 1}: проверить / исправить", f"e:{index}:{ident}")]
            )
    rows.append([button("Обзор заданий", "p:" + ident)])
    rows.append([button("Оставить на потом · меню", "menu")])
    return inline(*rows)


def bound(c, user, source, channel):
    row = c.execute(
        "SELECT s.channels,o.agent_channels,o.enabled FROM sources s JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id WHERE s.id=? AND s.user_id=? AND s.platform='telegram'",
        (source, user),
    ).fetchone()
    return bool(
        row
        and row["enabled"]
        and channel in json.loads(row["channels"])
        and channel in json.loads(row["agent_channels"])
    )


def parse_action(data):
    if not isinstance(data, str) or not data.startswith("k:"):
        return None
    try:
        if len(data.encode()) > 64:
            return None
    except UnicodeError:
        return None
    action = data[2:]
    from app.telegram_review import recognizes as review_action

    if review_action(action):
        return action
    from app.telegram_sessions import recognizes as session_action

    if session_action(action):
        return action
    from app.telegram_study import recognizes as study_action

    if study_action(action):
        return action
    from app.telegram_study_notes import recognizes as flashcard_action

    if flashcard_action(action):
        return action
    from app.telegram_format_actions import recognizes as format_action

    if format_action(action):
        return action
    from app.telegram_task_actions import recognizes as task_action

    if task_action(action):
        return action
    from app.telegram_proposals import recognizes as proposal_action

    if proposal_action(action):
        return action
    from app.telegram_presets import recognizes as preset_action
    from app.telegram_schedule import recognizes as schedule_action

    if schedule_action(action) or preset_action(action):
        return action
    if action in (
        "welcome",
        "menu",
        "today",
        "week",
        "settings",
        "help",
        "documents",
        "calendar",
        "consent",
        "grant",
        "revoke",
        "cancel_edit",
    ):
        return action
    parts = action.split(":")
    try:
        if (
            len(parts) == 3
            and parts[0] == "n"
            and str(UUID(parts[1])) == parts[1]
            and len(parts[2]) == 16
            and all(char in "0123456789abcdef" for char in parts[2])
        ):
            return action
        if (
            len(parts) == 3
            and parts[0] in ("e", "d", "m")
            and parts[1].isdigit()
            and 0 <= int(parts[1]) < 8
            and str(UUID(parts[2])) == parts[2]
        ):
            return action
        if parts[0] == "tasks" and (
            len(parts) == 1
            or (len(parts) == 2 and parts[1].isdigit() and 0 <= int(parts[1]) <= 100000)
        ):
            return action
        if (
            len(parts) == 2
            and parts[0] in ("a", "c", "t", "done", "restore", "md", "mx", "ms")
            and str(UUID(parts[1])) == parts[1]
        ):
            return action
    except ValueError:
        pass
    return None


async def receive_callback(source, credentials, query, timings=None):
    from app.connectors import request_json

    if not isinstance(query, dict):
        return {"status": "discarded"}
    message = query.get("message", {})
    if (
        not isinstance(message, dict)
        or not isinstance(message.get("chat"), dict)
        or not isinstance(query.get("from"), dict)
    ):
        return {"status": "discarded"}
    channel = str(message.get("chat", {}).get("id", ""))
    action = parse_action(query.get("data"))
    valid = (
        action is not None
        and message.get("chat", {}).get("type") == "private"
        and not query.get("from", {}).get("is_bot")
        and str(query.get("from", {}).get("id", "")) == channel
        and isinstance(message.get("message_id"), int)
        and message["message_id"] > 0
        and isinstance(query.get("id"), str)
        and 0 < len(query["id"]) <= 256
    )
    target = None
    overloaded = False
    if valid:
        from app.queueing import is_capacity_error

        try:
            target = (
                {"status": "direct"}
                if navigation_action(action)
                else await run(callback_target, source, query, action, channel)
            )
        except HTTPException as error:
            detail = error.detail if isinstance(error.detail, dict) else {}
            if not is_capacity_error(error) and detail.get("code") != "QUOTA_EXCEEDED":
                raise
            overloaded = True

    async def acknowledge():
        started = time.perf_counter()
        if not isinstance(query.get("id"), str) or not 0 < len(query["id"]) <= 256:
            return
        try:
            await request_json(
                "POST",
                f"https://api.telegram.org/bot{credentials['bot_token']}/answerCallbackQuery",
                json={
                    "callback_query_id": query["id"],
                    **(
                        {}
                        if target
                        else {
                            "text": "Сейчас много запросов. Повторите нажатие позже."
                            if overloaded
                            else "Кнопка недоступна. Откройте меню в подключённом личном чате."
                        }
                    ),
                },
                timeout=2.5,
            )
        except HTTPException:
            pass  # The durable action remains queued if acknowledging Telegram fails.
        finally:
            if timings is not None:
                timings["ack_ms"] = (time.perf_counter() - started) * 1000

    if target and target["status"] == "direct":
        from app.telegram_navigation import open_screen

        # Rendering and delivery do not wait for Telegram's callback acknowledgement.
        _, result = await asyncio.gather(
            acknowledge(),
            open_screen(
                source, credentials, channel, message["message_id"], action, timings=timings
            ),
        )
        if result.get("status") == "rate_limited":
            try:
                await request_json(
                    "POST",
                    f"https://api.telegram.org/bot{credentials['bot_token']}/answerCallbackQuery",
                    json={
                        "callback_query_id": query["id"],
                        "text": "Слишком частые нажатия. Повторите чуть позже.",
                    },
                    timeout=2.5,
                )
            except HTTPException:
                pass
        return result
    await acknowledge()
    return target or {"status": "busy" if overloaded else "discarded"}


def command_action(text):
    value = text.strip()
    if value.startswith("/apply "):
        return parse_action("k:a:" + value[7:].strip())
    if value.startswith("/cancel ") and value[7:].strip():
        return "cancel_draft:" + value[7:].strip()
    labels = {
        "📋 Задачи": "tasks",
        "📅 План на сегодня": "today",
        "📆 План на неделю": "week",
        "📎 Документы": "documents",
        "⚙️ Настройки": "settings",
        "❓ Помощь": "help",
    }
    commands = {
        "/start": "welcome",
        "/menu": "menu",
        "/tasks": "tasks",
        "/today": "today",
        "/week": "week",
        "/documents": "documents",
        "/calendar": "calendar",
        "/review": "review",
        "/cancel": "cancel_edit",
        "/settings": "settings",
        "/help": "help",
    }
    return labels.get(value) or commands.get(value.split("@", 1)[0])


def user_zone(user, connection=None):
    with nullcontext(connection) if connection is not None else db() as c:
        row = c.execute(reads.ZONE, (user,)).fetchone()
        return ZoneInfo(row["timezone"] if row else "Asia/Qyzylorda")


def local_time(value, user, zone=None):
    return (
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        .astimezone(zone or user_zone(user))
        .strftime("%d.%m.%Y %H:%M")
    )


def render(user, action, connection=None):
    def store(write=False):
        return nullcontext(connection) if connection is not None else db(write=write)

    nav = inline(
        [button("📋 Задачи", "tasks"), button("📅 Сегодня", "today")], [button("🏠 Меню", "menu")]
    )
    if action == "welcome":
        return (
            "Привет! Напишите мне вопрос или пришлите учебный документ. Открыть Knowly можно через кнопку меню Telegram.",
            None,
        )
    if action == "menu":
        return (
            "Knowly\n\nСначала настройте учебные окна: когда вам удобно заниматься. Затем напишите агенту или пришлите учебный документ. Изменения задач подтверждаются отдельно.",
            MENU,
        )
    if action == "help":
        return (
            "Как пользоваться Knowly\n\n• Напишите вопрос или попросите подготовить задачу.\n• Пришлите TXT, DOCX, PPTX или текстовый PDF.\n• Проверьте предложения и нажмите «Подтвердить» или «Отменить».\n• В «Задачах» можно завершить задачу и вернуть её в работу.\n• «Настройки» показывают разрешения ИИ.\n\nМеню, задачи и план работают без обращения к ИИ. Для чата и разбора документов нужно действующее разрешение. /menu открывает меню заново.",
            nav,
        )
    if action.startswith("tasks"):
        zone = user_zone(user, connection)
        page = int(action.partition(":")[2] or "0")
        with store() as c:
            if not isinstance(c, reads.ReadFrame):
                from app.study_progress_sync import require_known_progress

                require_known_progress(c, user)
            rows = c.execute(
                reads.TASKS,
                (user, page * 5),
            ).fetchall()
        text, buttons = ["📋 Ваши задачи · страница " + str(page + 1)], []
        for row in rows[:5]:
            mark = (
                "✅"
                if row["status"] == "completed"
                else ("❌" if row["status"] == "cancelled" else "▫️")
            )
            duration = (
                "Выполнено"
                if row["status"] == "completed"
                else (
                    "Отменено"
                    if row["status"] == "cancelled"
                    else f"Осталось по оценке: {row['remaining_minutes']} мин"
                )
            )
            text.append(
                f"\n{mark} {row['title'][:160]}\n{duration} · сдать до {local_time(row['deadline'], user, zone)}"
            )
            buttons.append([button(mark + " " + row["title"][:45], "t:" + row["id"])])
        if not rows:
            text.append(
                "\nЗадач пока нет. Напишите агенту задание, пришлите документ с заданиями или задайте учебное время."
            )
            buttons.append([button("🕒 Учебные окна", "schedule")])
        paging = ([button("← Назад", f"tasks:{page - 1}")] if page else []) + (
            [button("Далее →", f"tasks:{page + 1}")] if len(rows) > 5 else []
        )
        if paging:
            buttons.append(paging)
        buttons.append([button("Обновить", f"tasks:{page}"), button("🏠 Меню", "menu")])
        return "\n".join(text), inline(*buttons)
    if action.startswith("t:"):
        zone = user_zone(user, connection)
        ident = action.partition(":")[2]
        with store() as c:
            if not isinstance(c, reads.ReadFrame):
                from app.study_progress_sync import require_known_progress

                require_known_progress(c, user, ident)
            task = c.execute(reads.TASK_SNAPSHOT, (ident, user)).fetchone()
            if not task:
                raise HTTPException(404, "Task not found")
            details = c.execute(reads.STATUS, (ident, user)).fetchone()
            evidence = c.execute(
                reads.EVIDENCE,
                (ident, user),
            ).fetchone()
            evidence_origins = []
            if isinstance(c, reads.ReadFrame):
                evidence, evidence_origins = c.evidence, c.evidence_origins
            elif evidence:
                from app.provenance import document_origin, require

                evidence_origins = [document_origin(evidence["document_id"])]
                require(c, user, evidence_origins)
            if not evidence and not isinstance(c, reads.ReadFrame):
                from app.source_evidence import read as read_source_evidence

                evidence = read_source_evidence(c, user, ident)
                if evidence:
                    from app.provenance import origins_for

                    evidence_origins = origins_for(c, user, "message", evidence["message_id"])
        complete = details and details["status"] == "completed"
        cancelled = details and details["status"] == "cancelled"
        status_label = "✅ Выполнено" if complete else ("❌ Отменено" if cancelled else "📌 Задача")
        studied = task["studied_minutes"] if "studied_minutes" in task.keys() else 0
        remaining = task["remaining_minutes"] if "remaining_minutes" in task.keys() else 0
        not_before = details["not_before"] if (details and "not_before" in details.keys()) else None
        progress_text = (
            f"Оценка длительности: {task['minutes']} мин\n"
            + (f"Записано занятий: {studied} мин\n" if studied else "")
            + (f"Осталось по оценке: {remaining} мин\n" if not complete and not cancelled else "")
        )
        not_before_text = ""
        if not_before:
            not_before_text = f"\nНачать не ранее: {local_time(not_before, user, zone)}"
        source_text = ""
        if evidence:
            source_text = f"\n\nИсточник: {evidence['name'][:120]}\n{evidence['locator']}\n«{evidence['quote'][:500]}»"
            corrected = (
                evidence["corrected_fields"]
                if isinstance(evidence["corrected_fields"], list)
                else json.loads(evidence["corrected_fields"])
            )
            if corrected:
                source_text += "\nПоля уточнены пользователем."
        if complete or cancelled:
            primary_action = [
                button(
                    "↩️ Вернуть в работу",
                    f"ts:r:{task['revision']}:{ident}",
                )
            ]
        else:
            primary_action = [
                button(
                    "✅ Завершить задачу",
                    f"ts:c:{task['revision']}:{ident}",
                ),
                button(
                    "❌ Отменить задачу",
                    f"ts:x:{task['revision']}:{ident}",
                ),
            ]
        text_and_buttons = (
            f"{status_label}\n{task['title']}\n\n{progress_text}Срок сдачи (дедлайн): {local_time(task['deadline'], user, zone)}"
            + not_before_text
            + f"\nЧасовой пояс: {zone.key}"
            + (
                "\n\nОценочный объём исчерпан. Подтвердите выполнение отдельно, если задача готова."
                if not complete and not cancelled and not task["remaining_minutes"]
                else ""
            )
            + source_text,
            inline(
                primary_action,
                *(
                    [[button("Перенести занятие", "mv:" + ident)]]
                    if not complete and not cancelled
                    else []
                ),
                *(
                    [[button("⏱ Записать занятие", "lp:" + ident)]]
                    if not complete and not cancelled
                    else []
                ),
                [button("История занятий", "lh:0:" + ident)],
                [button("📚 Учебные материалы", "st:" + ident)],
                [button("📋 К списку", "tasks")],
            ),
        )
        return (
            DraftScreen(*text_and_buttons, evidence_origins)
            if evidence_origins
            else text_and_buttons
        )
    if action in ("today", "week"):
        with store(write=True) as c:
            try:
                schedule = load_schedule(c, user)
            except HTTPException:
                return (
                    "Учебные окна пока не настроены. Выберите время для занятий, затем откройте план.",
                    inline(
                        [button("🕒 Настроить учебные окна", "schedule")],
                        [button("🏠 Меню", "menu")],
                    ),
                )
            today = datetime.now(timezone.utc).astimezone(ZoneInfo(schedule.timezone)).date()
            try:
                days = plan_period(c, user, today, count=7 if action == "week" else 1)
            except HTTPException as error:
                if isinstance(error.detail, dict) and error.detail.get("code") in (
                    "CALENDAR_STALE",
                    "CALENDAR_OUTSIDE_WINDOW",
                    "CALENDAR_WINDOW_INVALID",
                ):
                    return (
                        "Данные календаря устарели или не покрывают выбранные даты. Обновите календарь либо временно отключите его в настройках Knowly.",
                        inline([button("🏠 Меню", "menu")]),
                    )
                raise
        zone = ZoneInfo(schedule.timezone)
        today = datetime.now(timezone.utc).astimezone(zone).date()
        text = [
            "📆 План на неделю" if action == "week" else "📅 План на сегодня",
            "Часовой пояс: " + zone.key,
            "Ниже — время занятий. Сроки сдачи указаны в задачах.",
        ]
        for offset, plan in enumerate(days):
            text.append("\n" + (today + timedelta(days=offset)).strftime("%d.%m"))
            for step in plan["steps"]:
                start = datetime.fromisoformat(step["start"]).astimezone(zone).strftime("%H:%M")
                end = datetime.fromisoformat(step["end"]).astimezone(zone).strftime("%H:%M")
                text.append(f"{start}–{end} · {step['title'][:65]}")
            if not plan["steps"]:
                text.append("Нет запланированных шагов.")
            if plan.get("unscheduled"):
                text.append("⚠️ Не хватило времени в расписании:")
                for item in plan["unscheduled"][:3]:
                    title = item.get("title") or item["task_id"][:8]
                    rem = item["remaining_minutes"]
                    expl = item.get("explanation") or (
                        "срок сдачи уже прошёл"
                        if item.get("reason") == "deadline_passed"
                        else "нет свободных окон до дедлайна"
                    )
                    text.append(f"• {title[:40]} ({rem} мин) — {expl}")
        return "\n".join(text), inline(
            [button("🕒 Учебные окна и часовой пояс", "schedule")],
            [
                button("Обновить", action),
                button(
                    "Сегодня" if action == "week" else "Неделя",
                    "today" if action == "week" else "week",
                ),
            ],
            [button("📋 Задачи", "tasks"), button("🏠 Меню", "menu")],
        )
    if action == "documents":
        with store() as c:
            rows = c.execute(reads.DOCUMENTS, (user,)).fetchall()
            total = c.execute(reads.DOCUMENT_COUNT, (user,)).fetchone()["n"]
        text = "Документы\n\nПришлите небольшой TXT, DOCX, PPTX или текстовый PDF без пароля как файл. Для извлечения задач нужно разрешение ИИ."
        text += f"\n\nВ аккаунте: {total}." + (
            "\nПримеры:\n" + "\n".join("• " + r["name"][:120] for r in rows) if rows else ""
        )
        return text, inline([button("Разрешения ИИ", "settings")], [button("🏠 Меню", "menu")])
    if action == "calendar":
        with store() as c:
            rows = c.execute(
                "SELECT e.id,e.title,e.start_at,e.end_at,e.fingerprint,s.id AS source_id "
                "FROM calendar_events e JOIN calendar_sources s ON s.id=e.source_id AND s.user_id=e.user_id "
                "WHERE e.user_id=? AND s.enabled=1 AND e.end_at>? AND e.start_at<? ORDER BY e.start_at,e.id LIMIT 6",
                (user, time.time(), time.time() + 14 * 86400),
            ).fetchall()
        zone = user_zone(user, connection)
        lines = ["🗓 Календарь · ближайшие события", "Часовой пояс: " + zone.key]
        for item in rows[:5]:
            begin = (
                datetime.fromtimestamp(item["start_at"], timezone.utc)
                .astimezone(zone)
                .strftime("%d.%m %H:%M")
            )
            lines.append(f"\n{begin} · {item['title'][:100]}")
        if not rows:
            lines.append("\nСобытий пока нет. Подключите календарь в Knowly.")
        elif len(rows) > 5:
            lines.append("\nПоказаны первые 5 событий.")
        snapshot = [
            {"id": item["id"], "source_id": item["source_id"], "fingerprint": item["fingerprint"]}
            for item in rows[:5]
        ]
        return DraftScreen(
            "\n".join(lines),
            inline([button("🔄 Обновить", "calendar")], [button("🏠 Меню", "menu")]),
            [],
            calendar_snapshot=snapshot,
        )
    if action == "settings":
        from app.runtime import deployment_mode

        with store() as c:
            grants = c.execute(
                reads.GRANTS,
                (user, connection.now if isinstance(connection, reads.ReadFrame) else time.time()),
            ).fetchall()
            profile = c.execute(reads.PROFILE, (user,)).fetchone()
        expiry = {r["purpose"]: r["expires_at"] for r in grants}
        text = [
            "Настройки ИИ",
            "Режим: " + (profile["mode"] if profile else deployment_mode()),
            "Провайдер: Groq",
            "Часовой пояс: " + user_zone(user, connection).key,
        ]
        for purpose, label in (
            ("chat", "Чат"),
            ("extraction", "Извлечение задач из документов"),
            ("study", "Учебные материалы"),
        ):
            remaining = max(0, int((expiry.get(purpose, 0) - time.time()) / 60))
            text.append(
                label
                + (
                    f": разрешено, осталось около {remaining} мин"
                    if purpose in expiry
                    else ": разрешение отсутствует или истекло"
                )
            )
        return "\n".join(text), inline(
            [button("Разрешить / продлить на час", "consent")],
            [button("🕒 Учебные окна и часовой пояс", "schedule")],
            [button("Отозвать разрешения Groq", "revoke")],
            [button("🏠 Меню", "menu")],
        )
    if action == "consent":
        return (
            "Разрешить обработку в Groq на 1 час?\n\nGroq получит текст ваших сообщений и присланных документов, задачи, план и последние ответы аккаунта. Разрешение касается чата и извлечения задач; embeddings не включаются. Можно отозвать разрешение в настройках. Обработка расходует квоту ИИ.\n\nНажмите «Разрешаю» только если согласны.",
            inline([button("Разрешаю на 1 час", "grant")], [button("Назад", "settings")]),
        )
    raise HTTPException(400, "Unknown Telegram action")


def check_binding(c, user, binding):
    if binding and not bound(c, user, *binding):
        raise HTTPException(403, "Private chat no longer bound")


def remember_effect(c, user, job_id):
    if job_id:
        c.execute(
            "UPDATE jobs SET result=? WHERE id=? AND user_id=? AND kind='telegram_ui'",
            (json.dumps({"telegram_ui_effect": True}), job_id, user),
        )


def draft_card(user, ident, index, connection=None):
    from app.agent import proposal_view
    from app.provenance import origins_for

    with nullcontext(connection) if connection is not None else db() as c:
        view = proposal_view(c, user, ident)
        origins = proposal_origins(c, user, ident)
        duplicates = [d for d in view["duplicate_suggestions"] if d["action_index"] == index]
        for duplicate in duplicates:
            if duplicate["task_id"]:
                origins.extend(origins_for(c, user, "task", duplicate["task_id"]))
    if view["status"] != "pending" or not 0 <= index < len(view["actions"]):
        raise HTTPException(409, "Proposal no longer pending")
    if view["action_states"][index] != "pending":
        raise HTTPException(409, "This candidate was already resolved")
    raw = view["actions"][index]
    task = raw.get("task")
    if not task:
        raise HTTPException(422, "Not a task draft")
    deadline = (
        local_time(task["deadline"], user, user_zone(user, connection))
        if task.get("deadline")
        else "не указан"
    )
    corrected = set(view.get("corrected_fields", {}).get(str(index), []))
    duration_label = (
        "Ваша оценка длительности"
        if "duration_minutes" in corrected
        else "Длительность в черновике"
    )
    deadline_label = "Срок, указанный вами" if "deadline" in corrected else "Срок в черновике"
    text = f"Задание {index + 1}: {task['title']}\n{duration_label}: {task.get('duration_minutes') or 'не указана'} мин\n{deadline_label}: {deadline}\nЧасовой пояс: {user_zone(user, connection).key}"
    if raw.get("evidence"):
        text += "\n\nИсточник: «" + raw["evidence"][:700] + "»"
    if duplicates:
        text += "\n\n⚠️ Найдены похожие задачи или предложения:"
        for duplicate in duplicates:
            label = (
                f"Предложение {duplicate['proposal_action_index'] + 1}: "
                if duplicate.get("proposal_action_index") is not None
                else "Задача: "
            )
            text += "\n• " + label + duplicate["title"][:100]
            text += " · до " + local_time(duplicate["deadline"], user, user_zone(user, connection))
        text += "\nПроверьте, не повторяется ли задание."
    if view["issues"][index]:
        text += "\n\nПеред подтверждением уточните срок или длительность отмеченных заданий."
    return DraftScreen(
        text,
        inline(
            [
                button(
                    "✅ Добавить несмотря на совпадение"
                    if duplicates
                    else "✅ Добавить только это",
                    f"{'pd' if duplicates else 'pa'}:{index}:{view['version']}:{ident}",
                ),
                button("Не добавлять", f"pr:{index}:{view['version']}:{ident}"),
            ],
            [
                button("📅 Выбрать срок", f"h:d:{index}:{view['version']}:{ident}"),
                button("⏱ Выбрать минуты", f"h:m:{index}:{view['version']}:{ident}"),
            ],
            *proposal_buttons(ident, view["actions"], states=view["action_states"])[
                "inline_keyboard"
            ],
        ),
        origins,
    )


def act(user, action, binding=None, job_id=None, requested_at=None, text=None):
    if action.startswith(("md:", "mx:", "ms:")):
        from app.agent_message_tools import cancel, confirm, receipt, view

        ident = action[3:]
        if action.startswith("mx:"):
            cancel(user, ident, binding=binding)
            return "Черновик отменён.", MENU
        if not binding:
            raise HTTPException(403, "Private chat is no longer bound")
        if action.startswith("ms:"):
            with db(read_only=True) as c:
                result = receipt(c, user, ident, binding=binding)
        else:
            with db(read_only=True) as c:
                draft = view(c, user, ident)
            if binding[0] != draft["content"]["source_id"]:
                raise HTTPException(403, "Draft belongs to another source")
            result = confirm(user, ident, draft["digest"], binding=binding)
        state = result["delivery_state"]
        label = {
            "awaiting_confirmation": "ожидает подтверждения",
            "expired": "срок подтверждения истёк",
            "queued": "ожидает отправки",
            "sending": "отправляется",
            "accepted_by_provider": "провайдер принял отправку; прочтение не подтверждено",
            "not_sent": "не отправлено: условия изменились или проверка не пройдена",
            "unknown": "результат неизвестен — проверьте чат перед повтором",
            "cancelled": "отменено",
            "failed": "ошибка — проверьте чат перед повтором",
        }.get(state, "результат неизвестен — проверьте чат перед повтором")
        return f"Статус сообщения: {label}.", inline(
            [button("🔄 Обновить статус", "ms:" + ident)], [button("🏠 Меню", "menu")]
        )
    from app.telegram_review import handle as review_handle
    from app.telegram_review import recognizes as review_action

    if review_action(action):
        return review_handle(user, action, binding, job_id)
    from app.telegram_sessions import handle as session_handle
    from app.telegram_sessions import recognizes as session_action

    if session_action(action):
        return session_handle(user, action, binding, job_id)
    from app.telegram_study import handle as study_handle
    from app.telegram_study import recognizes as study_action

    if study_action(action):
        return study_handle(user, action, binding, job_id, requested_at)
    from app.telegram_task_actions import handle as task_handle
    from app.telegram_task_actions import recognizes as task_action

    if task_action(action):
        return task_handle(user, action, binding, job_id)
    from app.telegram_study_notes import handle as flashcard_handle
    from app.telegram_study_notes import recognizes as flashcard_action

    if flashcard_action(action):
        return flashcard_handle(user, action, binding, job_id)
    from app.telegram_format_actions import handle as format_handle
    from app.telegram_format_actions import recognizes as format_action

    if format_action(action):
        return format_handle(user, action, binding, job_id)
    from app.telegram_proposals import handle as proposal_handle
    from app.telegram_proposals import recognizes as proposal_action

    if proposal_action(action):
        return proposal_handle(user, action, binding, job_id)
    from app.telegram_presets import handle as preset_handle
    from app.telegram_presets import recognizes as preset_action
    from app.telegram_schedule import handle as schedule_handle
    from app.telegram_schedule import recognizes as schedule_action

    if schedule_action(action):
        return schedule_handle(user, action, binding, job_id)
    if preset_action(action):
        return preset_handle(user, action, binding, job_id)
    if action == "cancel_edit" or action.startswith("cancel_draft:"):
        with db(write=True) as c:
            revision(c, user)
            if not bound(c, user, *binding):
                raise HTTPException(403, "Private chat no longer bound")
            deleted = c.execute(
                "DELETE FROM telegram_edits WHERE user_id=? AND source_id=? AND channel_id=?",
                (user, *binding),
            ).rowcount
            remember_effect(c, user, job_id)
        if deleted and action == "cancel_edit":
            return "Редактирование отменено.", MENU
        from app.agent_message_tools import cancel as cancel_draft
        from app.agent_message_tools import latest_active

        ident = action.partition(":")[2] if action.startswith("cancel_draft:") else None
        if not ident:
            with db(read_only=True) as c:
                ident = latest_active(c, user, binding[0] if binding else None)
        if ident:
            try:
                cancel_draft(user, ident, binding=binding)
                return "Черновик отменён.", MENU
            except HTTPException as error:
                return "Не удалось отменить черновик: " + str(error.detail), MENU
        return "Нет активного черновика для отмены.", MENU
    if action.startswith(("e:", "d:", "m:")):
        from app.agent import proposal_view

        kind, raw_index, ident = action.split(":")
        index = int(raw_index)
        if kind == "e":
            return draft_card(user, ident, index)
        with db(write=True) as c:
            revision(c, user)
            if not bound(c, user, *binding):
                raise HTTPException(403, "Private chat no longer bound")
            view = proposal_view(c, user, ident)
            if view["status"] != "pending" or not 0 <= index < len(view["actions"]):
                raise HTTPException(409, "Proposal changed")
            field = "deadline" if kind == "d" else "duration_minutes"
            c.execute(
                "INSERT INTO telegram_edits VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(user_id,source_id,channel_id) DO UPDATE SET proposal_id=excluded.proposal_id,action_index=excluded.action_index,field=excluded.field,version=excluded.version,expires_at=excluded.expires_at",
                (user, *binding, ident, index, field, view["version"], time.time() + 600),
            )
            remember_effect(c, user, job_id)
        prompt = (
            "Введите срок в формате ГГГГ-ММ-ДД ЧЧ:ММ. Часовой пояс: " + user_zone(user).key
            if kind == "d"
            else "Введите длительность в минутах: целое число от 5 до 480."
        )
        return prompt + "\nДля отмены: /cancel", MENU
    if action == "edit_input":
        from app.agent import edit_proposal
        from app.planner import wall

        with db(write=True) as c:
            revision(c, user)
            if not bound(c, user, *binding):
                raise HTTPException(403, "Private chat no longer bound")
            pending = c.execute(
                "SELECT * FROM telegram_edits WHERE user_id=? AND source_id=? AND channel_id=?",
                (user, *binding),
            ).fetchone()
            if not pending or pending["expires_at"] <= time.time():
                return "Время редактирования истекло. Откройте задание заново.", MENU
            try:
                if pending["field"] == "duration_minutes":
                    value = int(text.strip())
                    if not 5 <= value <= 480:
                        raise ValueError()
                else:
                    value = datetime.fromisoformat(text.strip())
                    if value.tzinfo is None:
                        value = wall(value.date(), value.time(), user_zone(user))
                    value = value.isoformat()
            except (ValueError, TypeError):
                return (
                    "Не удалось прочитать значение. Срок: ГГГГ-ММ-ДД ЧЧ:ММ; длительность: 5–480 минут. /cancel — отмена.",
                    MENU,
                )
            edit_proposal(
                c,
                user,
                pending["proposal_id"],
                pending["action_index"],
                pending["version"],
                {pending["field"]: value},
            )
            c.execute(
                "DELETE FROM telegram_edits WHERE user_id=? AND source_id=? AND channel_id=?",
                (user, *binding),
            )
            remember_effect(c, user, job_id)
        return draft_card(user, pending["proposal_id"], pending["action_index"])
    if action.startswith(("a:", "c:")):
        from app.agent import apply_proposal, proposal_view

        kind, ident = action.split(":")
        if kind == "a":
            with db() as c:
                check_binding(c, user, binding)
                row = c.execute(
                    "SELECT status FROM proposals WHERE user_id=? AND id=?", (user, ident)
                ).fetchone()
                if row and row["status"] == "pending":
                    view = proposal_view(c, user, ident)
                    duplicate = next(iter(view["duplicate_suggestions"]), None)
                    if duplicate:
                        return draft_card(user, ident, duplicate["action_index"], c)
            apply_proposal(user, ident, binding=binding)
            return "✅ Изменения применены. Задачи доступны в списке.", inline()
        with db(write=True) as c:
            revision(c, user)
            check_binding(c, user, binding)
            row = c.execute(
                "SELECT status FROM proposals WHERE id=? AND user_id=?"
                + (" FOR UPDATE" if c.postgres else ""),
                (ident, user),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Proposal not found")
            if row["status"] == "applied":
                return (
                    "Это предложение уже применено. Изменить задачи можно через список.",
                    inline(),
                )
            c.execute(
                "UPDATE proposals SET status='cancelled' WHERE id=? AND user_id=?", (ident, user)
            )
            remember_effect(c, user, job_id)
        return "Предложение отменено. Уже добавленные задачи сохраняются.", inline()
    if action.startswith(("done:", "restore:")):
        kind, ident = action.split(":")
        target = "completed" if kind == "done" else "scheduled"
        with db(write=True) as c:
            revision(c, user)
            check_binding(c, user, binding)
            owned_task(c, user, ident)
            row = c.execute(
                "SELECT status FROM task_details WHERE task_id=? AND user_id=?", (ident, user)
            ).fetchone()
            if row and row["status"] not in ("completed", "scheduled"):
                raise HTTPException(409, "Task requires review")
            if not row or row["status"] != target:
                set_status(c, user, ident, target)
            remember_effect(c, user, job_id)
        return render(user, "t:" + ident)
    if action in ("grant", "revoke"):
        from app.runtime import check_provider_policy, require_network

        if action == "grant":
            if (
                not isinstance(requested_at, (int, float))
                or not 0 <= time.time() - requested_at < 3600
            ):
                return (
                    "Этот запрос разрешения истёк. Откройте настройки и подтвердите новое разрешение.",
                    inline([button("Настройки", "settings")]),
                )
            require_network(user)
            check_provider_policy(user, "groq")
        with db(write=True) as c:
            revision(c, user)
            check_binding(c, user, binding)
            if action == "revoke":
                c.execute("DELETE FROM cloud_grants WHERE user_id=? AND provider='groq'", (user,))
                changed(c, user, "privacy.cloud-revoked")
            else:
                profile = c.execute(
                    "SELECT mode,age_group,country FROM runtime_preferences WHERE user_id=?",
                    (user,),
                ).fetchone()
                if (
                    not profile
                    or profile["mode"] == "local"
                    or profile["age_group"] != "adult"
                    or profile["country"] == "unknown"
                ):
                    raise HTTPException(403, "Adult cloud profile required")
                for purpose in ("chat", "extraction"):
                    c.execute(
                        "INSERT INTO cloud_grants VALUES(?,?,?,?) ON CONFLICT(user_id,provider,purpose) DO UPDATE SET expires_at=excluded.expires_at",
                        (user, "groq", purpose, requested_at + 3600),
                    )
                changed(c, user, "privacy.cloud-granted")
            remember_effect(c, user, job_id)
        return render(user, "settings")
    return render(user, action)


def process(user, payload, key):
    from app.telegram_sessions import recognizes as session_action
    from app.telegram_study import recognizes as study_action

    channel, source = payload["channel_id"], payload["source_id"]
    action = parse_action("k:" + payload["action"])
    if payload["action"] == "edit_input":
        action = "edit_input"
    with db() as c:
        if not action or not bound(c, user, source, channel):
            return {"status": "discarded"}
        receipt = c.execute(
            "SELECT result FROM jobs WHERE id=? AND user_id=? AND kind='telegram_ui'", (key, user)
        ).fetchone()
        applied = bool(
            receipt
            and receipt["result"]
            and json.loads(receipt["result"]).get("telegram_ui_effect")
        )
    try:
        if applied:
            view = (
                "settings"
                if action in ("grant", "revoke")
                else "t:" + action.partition(":")[2]
                if action.startswith(("done:", "restore:"))
                else "menu"
            )
            screen = render(user, view)
        else:
            screen = act(
                user,
                action,
                binding=(source, channel),
                job_id=key,
                requested_at=payload.get("requested_at"),
                text=payload.get("text"),
            )
        text, markup = screen
        if action.startswith(("a:", "c:")):
            from app.telegram_documents import continuation_markup

            with db() as c:
                markup = continuation_markup(c, user, action[2:], markup)
            screen = (
                DraftScreen(text, markup, screen.context_origins)
                if isinstance(screen, DraftScreen)
                else (text, markup)
            )
    except HTTPException as error:
        messages = {
            403: "Действие недоступно. Проверьте разрешения и настройки аккаунта.",
            404: "Запись не найдена или недоступна этому аккаунту.",
            409: "Предложение отменено или план изменился. Откройте актуальные задачи и запросите новое предложение.",
            422: "Сначала уточните недостающий срок или длительность через «Проверить / исправить», затем подтвердите предложение.",
        }
        text, markup = (
            messages.get(
                error.status_code,
                "Не удалось выполнить действие. Откройте меню и попробуйте снова.",
            ),
            inline([button("🏠 Меню", "menu")]),
        )
        if study_action(action):
            text = {
                403: "Учебные материалы недоступны. Проверьте доступ к источникам и отдельное разрешение на генерацию.",
                404: "Учебные материалы не найдены. Откройте актуальную карточку задачи.",
                409: "Данные изменились или запрос устарел. Откройте учебный экран заново.",
                422: "Вопрос или вариант ответа недоступен. Откройте учебный экран заново.",
            }.get(
                error.status_code,
                "Не удалось выполнить учебное действие. Откройте карточку задачи и попробуйте снова.",
            )
            markup = inline([button("📋 Задачи", "tasks"), button("⚙️ Настройки", "settings")])
        if session_action(action):
            text = {
                403: "Запись занятия недоступна. Проверьте подключение бота и аккаунт.",
                404: "Задача или запись занятия недоступна. Откройте актуальный список.",
                409: "Данные изменились. Откройте карточку задачи заново; прежняя запись не изменена.",
                422: "Не удалось записать занятие. Укажите целое число минут от 1 до 480.",
            }.get(
                error.status_code,
                "Не удалось сохранить занятие. Откройте карточку задачи и повторите запрос.",
            )
            markup = inline([button("📋 Задачи", "tasks")])
        screen = (text, markup)
        if error.status_code == 422 and action.startswith("a:"):
            # Keep correction controls when an incomplete proposal is confirmed.
            from app.agent import proposal_view

            with db() as c:
                view = proposal_view(c, user, action[2:])
                origins = proposal_origins(c, user, action[2:])
            markup = proposal_buttons(action[2:], view["actions"], states=view["action_states"])
            screen = DraftScreen(text, markup, origins)
    with db(write=True) as c:
        if not bound(c, user, source, channel) or not delivery_allowed(user, screen, c):
            return {"status": "discarded"}
        enqueue(
            c,
            user,
            "reply",
            {
                "source_id": source,
                "channel_id": channel,
                "text": text[:3900],
                "reply_markup": markup,
                **(
                    {"ai_response": True, "context_origins": screen.context_origins}
                    if isinstance(screen, DraftScreen)
                    else {}
                ),
                **(
                    {"study_resource": screen.study_resource}
                    if isinstance(screen, DraftScreen) and screen.study_resource
                    else {}
                ),
                **(
                    {"learning_screen": screen.learning_snapshot}
                    if isinstance(screen, DraftScreen) and screen.learning_snapshot is not None
                    else {}
                ),
                **(
                    {"calendar_screen": screen.calendar_snapshot}
                    if isinstance(screen, DraftScreen) and screen.calendar_snapshot is not None
                    else {}
                ),
                **(
                    {"document_export": screen.document_export}
                    if hasattr(screen, "document_export") and screen.document_export
                    else {}
                ),
                **(
                    {"photo_export": screen.photo_export}
                    if hasattr(screen, "photo_export") and screen.photo_export
                    else {}
                ),
                **(
                    {"audio_export": screen.audio_export}
                    if hasattr(screen, "audio_export") and screen.audio_export
                    else {}
                ),
                **({"message_id": payload["message_id"]} if payload.get("message_id") else {}),
                **(
                    {"reset_keyboard": True}
                    if action in ("menu", "welcome") and not payload.get("message_id")
                    else {}
                ),
            },
            "ui-reply:" + key,
        )
    return {"status": "reply_queued"}
