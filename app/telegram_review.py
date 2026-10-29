"""Bound private recall screens; ratings are durable, versioned actions."""

import hashlib
import re
import time
from uuid import UUID

from fastapi import HTTPException

from app.db import db

RATINGS = {"a": "again", "h": "hard", "g": "good", "e": "easy"}


def recognizes(action):
    if action in ("review", "reviewhelp"):
        return True
    if not isinstance(action, str):
        return False
    parts = action.split(":")
    try:
        if len(parts) == 3 and parts[0] in ("lq", "la"):
            version, ident = parts[1:]
        elif len(parts) == 4 and parts[0] == "lg" and parts[1] in RATINGS:
            version, ident = parts[2:]
        else:
            return False
        return bool(re.fullmatch(r"[1-9][0-9]{0,11}", version)) and str(UUID(ident)) == ident
    except (ValueError, TypeError):
        return False


def navigation(action):
    return recognizes(action) and not action.startswith("lg:")


def screen_allowed(c, user, snapshot):
    if not isinstance(snapshot, dict) or set(snapshot) != {"id", "version"}:
        return False
    row = c.execute(
        "SELECT version,archived FROM learning_cards WHERE user_id=? AND id=?",
        (user, snapshot["id"]),
    ).fetchone()
    return bool(row and not row["archived"] and row["version"] == snapshot["version"])


def handle(user, action, binding, job_id=None):
    from app.privacy import active
    from app.telegram_navigation import access
    from app.telegram_ui import DraftScreen, button, inline

    if not recognizes(action):
        raise HTTPException(400, "Unknown review action")
    parts = action.split(":")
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
        active(c, user)
        if not binding or not access(c, user, *binding):
            raise HTTPException(403, "Private chat no longer bound")
        if action == "review":
            row = c.execute(
                "SELECT * FROM learning_cards WHERE user_id=? AND archived=0 AND due_at<=? ORDER BY due_at,id LIMIT 1",
                (user, time.time()),
            ).fetchone()
            if not row:
                return (
                    "📖 Повторение\n\nСейчас нет карточек к повторению. Создайте карточки в Knowly.",
                    inline(
                        [button("➕ Новая карточка", "reviewhelp")], [button("🏠 Меню", "menu")]
                    ),
                )
            reveal = False
        else:
            row = c.execute(
                "SELECT * FROM learning_cards WHERE user_id=? AND id=?", (user, parts[2])
            ).fetchone()
            if not row or row["archived"] or row["version"] != int(parts[1]):
                raise HTTPException(409, "Card changed")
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

            def grade(code):
                return f"lg:{code}:{row['version']}:{row['id']}"

            rows = [
                [button("Не помню", grade("a")), button("Сложно", grade("h"))],
                [button("Хорошо", grade("g")), button("Легко", grade("e"))],
            ]
        return DraftScreen(
            text, inline(*rows, [button("🏠 Меню", "menu")]), [], learning_snapshot=snapshot
        )
