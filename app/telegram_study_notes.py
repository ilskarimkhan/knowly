"""Interactive in-chat flashcards and study notes Telegram callback handlers."""

import json
from uuid import UUID

from fastapi import HTTPException

from app.db import db
from app.telegram_ui import bound, button, inline


def recognizes(action):
    if not isinstance(action, str) or not action.startswith("fc:"):
        return False
    parts = action.split(":")
    # fc:q:<doc_id>:<idx>, fc:a:<doc_id>:<idx>, fc:done:<doc_id>
    if len(parts) == 3 and parts[1] == "done":
        try:
            return str(UUID(parts[2])) == parts[2]
        except ValueError:
            return False
    if len(parts) == 4 and parts[1] in ("q", "a"):
        try:
            return str(UUID(parts[2])) == parts[2] and parts[3].isdigit()
        except ValueError:
            return False
    return False


def handle(user, action, binding, job_id=None):
    if not recognizes(action):
        raise HTTPException(400, "Unknown flashcard action")

    with db(read_only=True) as c:
        if not binding or not bound(c, user, *binding):
            raise HTTPException(403, "Private chat no longer bound")

        parts = action.split(":")
        kind = parts[1]
        doc_id = parts[2]

        row = c.execute(
            "SELECT name, preview FROM documents WHERE id=? AND user_id=?",
            (doc_id, user),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Study note document not found")

        meta = json.loads(row["preview"]) if row["preview"] else {}
        cards = meta.get("cards", [])
        if not cards:
            return (
                f"В конспекте «{row['name']}» нет карточек для самопроверки.",
                inline([button("📋 Документы", "documents")]),
            )

        total = len(cards)

        if kind == "done":
            text = (
                f"🎉 **Отлично!**\n"
                f"Вы повторили все {total} карточек по теме «{row['name']}».\n"
                f"Материал усвоен!"
            )
            markup = inline(
                [button("🔄 Начать сначала", f"fc:q:{doc_id}:0")],
                [button("📋 Мои задачи", "tasks"), button("📎 Документы", "documents")],
            )
            return text, markup

        idx = int(parts[3])
        if idx >= total:
            idx = total - 1
        card = cards[idx]

        if kind == "q":
            text = (
                f"🗂 **Карточка {idx + 1} из {total}**\n\n"
                f"❓ **Вопрос:**\n{card['q']}"
            )
            markup = inline(
                [button("👀 Показать ответ", f"fc:a:{doc_id}:{idx}")],
                [button("✕ Закончить", f"fc:done:{doc_id}")],
            )
            return text, markup

        if kind == "a":
            text = (
                f"🗂 **Карточка {idx + 1} из {total}**\n\n"
                f"❓ **Вопрос:**\n{card['q']}\n\n"
                f"💡 **Ответ:**\n{card['a']}"
            )
            if idx + 1 < total:
                rows = [
                    [
                        button("🟢 Запомнил (Далее)", f"fc:q:{doc_id}:{idx + 1}"),
                        button("🔴 Повторить", f"fc:q:{doc_id}:{idx}"),
                    ],
                    [button("✕ Закончить", f"fc:done:{doc_id}")],
                ]
            else:
                rows = [
                    [button("🎉 Завершить повторение", f"fc:done:{doc_id}")],
                ]
            return text, inline(*rows)

    raise HTTPException(400, "Invalid flashcard state")
