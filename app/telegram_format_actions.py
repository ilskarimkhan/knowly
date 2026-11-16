"""On-demand document download and infographic format callback handlers."""

from uuid import UUID

from fastapi import HTTPException

from app.db import db
from app.telegram_ui import bound, button, inline


class FormatScreen(tuple):
    """Screen carrying document, photo or audio export payloads across UI boundaries."""

    def __new__(cls, text, markup, *, document_export=None, photo_export=None, audio_export=None):
        inst = super().__new__(cls, (text, markup))
        inst.document_export = document_export
        inst.photo_export = photo_export
        inst.audio_export = audio_export
        return inst


def recognizes(action):
    if not isinstance(action, str) or not action.startswith("dl:"):
        return False
    parts = action.split(":")
    # dl:<format>:<doc_id>
    if len(parts) != 3:
        return False
    fmt, doc_id = parts[1], parts[2]
    if fmt not in ("pdf", "docx", "pptx", "xlsx", "html", "img", "audio"):
        return False
    try:
        return str(UUID(doc_id)) == doc_id
    except ValueError:
        return False


def format_buttons(doc_id: str) -> dict:
    return inline(
        [
            button("🗂 Карточки (тест)", f"fc:q:{doc_id}:0"),
            button("📊 Инфографика", f"dl:img:{doc_id}"),
            button("🎧 Аудио", f"dl:audio:{doc_id}"),
        ],
        [
            button("📄 PDF", f"dl:pdf:{doc_id}"),
            button("📝 DOCX", f"dl:docx:{doc_id}"),
            button("📊 PPTX", f"dl:pptx:{doc_id}"),
        ],
        [
            button("📈 XLSX", f"dl:xlsx:{doc_id}"),
            button("🌐 HTML", f"dl:html:{doc_id}"),
        ],
        [
            button("📋 Задачи", "tasks"),
            button("📎 Документы", "documents"),
        ],
    )


def handle(user, action, binding, job_id=None):
    if not recognizes(action):
        raise HTTPException(400, "Unknown format action")

    with db(read_only=True) as c:
        if not binding or not bound(c, user, *binding):
            raise HTTPException(403, "Private chat no longer bound")

        parts = action.split(":")
        fmt = parts[1]
        doc_id = parts[2]

        row = c.execute(
            "SELECT name, preview FROM documents WHERE id=? AND user_id=?",
            (doc_id, user),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Study note document not found")

        doc_name = row["name"]
        markup = format_buttons(doc_id)

        if fmt == "img":
            text = (
                f"📊 **Инфографика по теме «{doc_name}»**\nОтправляю схему и визуальные формулы..."
            )
            return FormatScreen(text, markup, photo_export={"doc_id": doc_id})

        if fmt == "audio":
            text = (
                f"🎧 **Аудио-конспект по теме «{doc_name}»**\n"
                "Генерирую голосовой урок с естественным нейронным голосом..."
            )
            return FormatScreen(text, markup, audio_export={"doc_id": doc_id})

        format_names = {
            "pdf": ("PDF", "📄"),
            "docx": ("Word (.docx)", "📝"),
            "pptx": ("PowerPoint (.pptx)", "📊"),
            "xlsx": ("Excel (.xlsx)", "📈"),
            "html": ("интерактивном HTML", "🌐"),
        }
        name_label, emoji = format_names.get(fmt, (fmt.upper(), "📎"))
        text = f"{emoji} **Конспект в {name_label}**\nГотовлю файл по теме «{doc_name}»..."
        return FormatScreen(text, markup, document_export={"doc_id": doc_id, "format": fmt})
