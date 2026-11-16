"""Bound private recall screens; ratings are durable, versioned actions."""

import hashlib
import re
import time
from uuid import UUID

from fastapi import HTTPException

from app.db import db

RATINGS = {"a": "again", "h": "hard", "g": "good", "e": "easy"}


def recognizes(action):
    if action in ("review", "reviewhelp", "rn", "rs"):
        return True
    if not isinstance(action, str):
        return False
    parts = action.split(":")
    try:
        if len(parts) == 3 and parts[0] == "re" and parts[1] in ("on", "off"):
            return bool(re.fullmatch(r"0|[1-9][0-9]{0,11}", parts[2]))
        if len(parts) == 3 and parts[0] in ("lq", "la", "rv"):
            version, ident = parts[1:]
        elif len(parts) == 4 and parts[0] == "lg" and parts[1] in RATINGS:
            version, ident = parts[2:]
        else:
            return False
        return bool(re.fullmatch(r"[1-9][0-9]{0,11}", version)) and str(UUID(ident)) == ident
    except (ValueError, TypeError):
        return False


def navigation(action):
    return recognizes(action) and not action.startswith(("lg:", "re:"))


def screen_allowed(c, user, snapshot):
    from app.learning_linked import resolve

    if not isinstance(snapshot, dict) or set(snapshot) != {"id", "version"}:
        return False
    row = c.execute(
        "SELECT * FROM learning_cards WHERE user_id=? AND id=?",
        (user, snapshot["id"]),
    ).fetchone()
    if not row or row["archived"] or row["version"] != snapshot["version"]:
        return False
    try:
        resolve(c, user, row)
    except HTTPException as error:
        if error.status_code in (403, 404, 409):
            return False
        raise
    return True


def handle(user, action, binding, job_id=None):
    from app.privacy import active
    from app.telegram_navigation import access
    from app.telegram_ui import DraftScreen, button, inline

    if not recognizes(action):
        raise HTTPException(400, "Unknown review action")
    parts = action.split(":")
    if parts[0] == "re":
        if not job_id or not binding:
            raise HTTPException(409, "A durable action request is required")
        from app.learning_reminders import configure, disable

        if parts[1] == "off":
            disable(user, int(parts[2]), binding)
        else:
            with db(read_only=True) as c:
                if not access(c, user, *binding):
                    raise HTTPException(403, "Private chat no longer bound")
                saved = c.execute(
                    "SELECT timezone FROM schedules WHERE user_id=?", (user,)
                ).fetchone()
                zone = saved["timezone"] if saved else "Asia/Qyzylorda"
            configure(user, *binding, zone, "09:00", "22:00", "08:00", int(parts[2]), binding)
        return handle(user, "rn", binding)
    if action == "rs":
        from app.learning import activity_report

        with db(read_only=True) as c:
            active(c, user)
            if not binding or not access(c, user, *binding):
                raise HTTPException(403, "Private chat no longer bound")
        report = activity_report(user)
        ratings = report["ratings"]
        text = (
            f"📊 За последние 30 дней: {report['review_count']} повторений.\n"
            f"Не помню: {ratings['again']} · сложно: {ratings['hard']}\n"
            f"Хорошо: {ratings['good']} · легко: {ratings['easy']}\n\n"
            "Это ваши самооценки, а не оценка знаний или доказательство эффективности."
        )
        if report["truncated"]:
            text += "\nПоказаны последние 5000 повторений."
        if report["imported_count"]:
            text += f"\nИз файла: {report['imported_count']}."
        return text, inline([button("📖 Повторение", "review")], [button("🏠 Меню", "menu")])
    if action == "rn":
        with db(read_only=True) as c:
            active(c, user)
            if not binding or not access(c, user, *binding):
                raise HTTPException(403, "Private chat no longer bound")
            row = c.execute("SELECT * FROM learning_reminders WHERE user_id=?", (user,)).fetchone()
            version = row["version"] if row else 0
            if row and row["enabled"]:
                text = f"🔔 Напоминания включены: после {row['reminder_time']} ({row['timezone']}). Не больше одного в день, если есть карточки."
                option = button("🔕 Выключить", f"re:off:{version}")
            else:
                saved = c.execute(
                    "SELECT timezone FROM schedules WHERE user_id=?", (user,)
                ).fetchone()
                zone = saved["timezone"] if saved else "Asia/Qyzylorda"
                text = f"🔕 Напоминания выключены. Можно включить одно сообщение после 09:00 ({zone}); тихие часы 22:00–08:00."
                option = button("🔔 Включить", f"re:on:{version}")
            return text, inline(
                [option], [button("📖 Повторение", "review")], [button("🏠 Меню", "menu")]
            )
    if action == "reviewhelp":
        return (
            "➕ Новая карточка\n\nОтправьте одним сообщением:\n/card Предмет | Тема | Вопрос | Ответ\n\nНапример: /card Математика | Сложение | 2 + 2? | 4\n\nКарточка сохранится в аккаунте, ИИ не вызывается.",
            inline([button("📖 Повторение", "review")], [button("🏠 Меню", "menu")]),
        )
    if parts[0] == "lg":
        if not job_id:
            raise HTTPException(409, "A durable action request is required")
        from app.api_review import Review
        from app.learning import review

        key = hashlib.sha256((binding[0] + "\n" + binding[1] + "\n" + action).encode()).hexdigest()
        review(
            user,
            parts[3],
            Review(
                rating=RATINGS[parts[1]],
                expected_version=int(parts[2]),
                request_id="telegram-review:" + key,
            ),
            binding,
        )
        return (
            "✅ Повторение записано. Срок следующего повторения обновлён.",
            inline([button("📖 Следующая карточка", "review")], [button("🏠 Меню", "menu")]),
        )
    with db(read_only=True) as c:
        from app.learning_linked import resolve, scan_due

        active(c, user)
        if not binding or not access(c, user, *binding):
            raise HTTPException(403, "Private chat no longer bound")
        if action == "review" or parts[0] == "rv":
            now = time.time()
            after = None
            if parts[0] == "rv":
                cursor = c.execute(
                    "SELECT due_at,version FROM learning_cards WHERE user_id=? AND id=? AND archived=0 AND due_at<=?",
                    (user, parts[2], now),
                ).fetchone()
                if not cursor or cursor["version"] != int(parts[1]):
                    return (
                        "Очередь повторения изменилась. Откройте её заново.",
                        inline([button("📖 Повторение", "review")]),
                    )
                after = (cursor["due_at"], parts[2])
            result = scan_due(c, user, now, after)
            row, origins = result["card"], result["origins"]
            if not row:
                if result["after"]:
                    cursor = result["after"]
                    return (
                        "Проверена часть очереди; источники этих карточек сейчас недоступны. Можно проверить следующие карточки.",
                        inline(
                            [
                                button(
                                    "Проверить следующие", f"rv:{cursor['version']}:{cursor['id']}"
                                )
                            ],
                            [button("📖 С начала", "review"), button("🏠 Меню", "menu")],
                        ),
                    )
                return (
                    (
                        "📖 Повторение\n\nДо конца текущей очереди доступных карточек не найдено. Список мог измениться; при необходимости проверьте его заново."
                        if after
                        else "📖 Повторение\n\nСейчас нет доступных карточек к повторению. Источники некоторых карточек могут быть недоступны."
                    ),
                    inline(
                        *([[button("📖 С начала", "review")]] if after else []),
                        [button("➕ Новая карточка", "reviewhelp")],
                        [button("🔔 Напоминания", "rn"), button("📊 Статистика", "rs")],
                        [button("🏠 Меню", "menu")],
                    ),
                )
            reveal = False
        else:
            row = c.execute(
                "SELECT * FROM learning_cards WHERE user_id=? AND id=?", (user, parts[2])
            ).fetchone()
            if not row or row["archived"] or row["version"] != int(parts[1]):
                raise HTTPException(409, "Card changed")
            row, origins = resolve(c, user, row)
            reveal = parts[0] == "la"
        snapshot = {"id": row["id"], "version": row["version"]}
        text = "📖 Повторение\n\n" + row["prompt"][:1400]
        if len(row["prompt"]) > 1400:
            text += "\n… Полный текст доступен в Knowly."
        if not reveal:
            rows = [[button("Показать ответ", f"la:{row['version']}:{row['id']}")]]
        else:
            text += "\n\nОтвет: " + row["answer"][:1400]
            if len(row["answer"]) > 1400:
                text += "\n… Полный ответ доступен в Knowly."
            text += "\n\nКак легко удалось вспомнить?"

            from app.fsrs import intervals_preview
            from app.learning_fsrs_guard import state as get_fsrs_state

            prev_row = c.execute(
                "SELECT result FROM learning_reviews WHERE user_id=? AND card_id=? ORDER BY reviewed_at DESC, id DESC LIMIT 1",
                (user, row["id"]),
            ).fetchone()
            prev_fsrs, _ = get_fsrs_state(c, user, row, prev_row)
            preview = intervals_preview(prev_fsrs, time.time())

            def fmt_interval(days: float) -> str:
                if days < 0.02:
                    return "10м"
                if days < 1.0:
                    hours = int(round(days * 24))
                    return f"{hours}ч"
                d = int(round(days))
                return f"{d}д"

            def grade(code):
                return f"lg:{code}:{row['version']}:{row['id']}"

            lbl_a = f"Не помню ({fmt_interval(preview['again'])})"
            lbl_h = f"Сложно ({fmt_interval(preview['hard'])})"
            lbl_g = f"Хорошо ({fmt_interval(preview['good'])})"
            lbl_e = f"Легко ({fmt_interval(preview['easy'])})"

            rows = [
                [button(lbl_a, grade("a")), button(lbl_h, grade("h"))],
                [button(lbl_g, grade("g")), button(lbl_e, grade("e"))],
            ]
        return DraftScreen(
            text,
            inline(
                *rows,
                [button("🔔 Напоминания", "rn"), button("📊 Статистика", "rs")],
                [button("🏠 Меню", "menu")],
            ),
            origins,
            study_resource=row.get("_study_reference"),
            learning_snapshot=snapshot,
        )
