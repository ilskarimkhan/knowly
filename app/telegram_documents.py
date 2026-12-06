"""Bound Telegram document continuation, with policy carried to delivery."""

import hashlib
import json
from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.continuation import digest
from app.continuation_agent import extract_next
from app.db import db, revision
from app.models import Chat
from app.provenance import document_agent_origins, require


def context(c, user, source_id, channel, document_id):
    from app.telegram_ui import bound

    if not bound(c, user, source_id, channel):
        raise HTTPException(403, "Private chat no longer bound")
    row = c.execute(
        "SELECT d.text,p.source_id,p.channel_id FROM documents d JOIN document_policy p ON p.document_id=d.id AND p.user_id=d.user_id WHERE d.id=? AND d.user_id=?",
        (document_id, user),
    ).fetchone()
    # A callback cannot move an attachment into another bot/channel, including
    # another bot owned by the same account. API uploads have no bot binding.
    if not row or row["source_id"] != source_id or row["channel_id"] != channel:
        raise HTTPException(403, "Document does not belong to this private chat")
    require(c, user, document_agent_origins(c, user, document_id))
    return row


check = context


def token(c, user, document_id):
    row = c.execute(
        "SELECT text FROM documents WHERE id=? AND user_id=?", (document_id, user)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    current_digest = digest(row["text"])
    spans = [
        dict(r)
        for r in c.execute(
            "SELECT start_offset,end_offset,status,lease_token,request_id FROM extraction_spans WHERE user_id=? AND document_id=? AND digest=? ORDER BY start_offset,end_offset",
            (user, document_id, current_digest),
        ).fetchall()
    ]
    receipts = [
        dict(r)
        for r in c.execute(
            "SELECT r.request_id,r.outcome,r.proposal_id,p.status FROM extraction_receipts r LEFT JOIN proposals p ON p.id=r.proposal_id AND p.user_id=r.user_id WHERE r.user_id=? AND r.document_id=? AND r.digest=? ORDER BY r.request_id",
            (user, document_id, current_digest),
        ).fetchall()
    ]
    value = json.dumps([current_digest, spans, receipts], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def continuation_button(c, user, document_id):
    from app.telegram_ui import button

    document_id = str(UUID(document_id))
    require(c, user, document_agent_origins(c, user, document_id))
    row = c.execute(
        "SELECT text FROM documents WHERE id=? AND user_id=?", (document_id, user)
    ).fetchone()
    if not row:
        return None
    current_digest = digest(row["text"])
    pending = c.execute(
        "SELECT 1 FROM extraction_receipts r JOIN proposals p ON p.id=r.proposal_id AND p.user_id=r.user_id WHERE r.user_id=? AND r.document_id=? AND r.digest=? AND p.status='pending'",
        (user, document_id, current_digest),
    ).fetchone()
    span = c.execute(
        "SELECT status FROM extraction_spans WHERE user_id=? AND document_id=? AND digest=? AND status<>'split' AND status<>'completed' ORDER BY start_offset,end_offset LIMIT 1",
        (user, document_id, current_digest),
    ).fetchone()
    if pending or not span or span["status"] != "pending":
        return None
    return button("Продолжить чтение", f"n:{document_id}:{token(c, user, document_id)}")


def continuation_markup(c, user, proposal_id, markup):
    row = c.execute(
        "SELECT actions,status FROM proposals WHERE id=? AND user_id=?", (proposal_id, user)
    ).fetchone()
    if not row or row["status"] == "pending":
        return markup
    envelope = json.loads(row["actions"])
    if (
        not isinstance(envelope, dict)
        or not envelope.get("continuation")
        or not envelope.get("document_id")
    ):
        return markup
    try:
        item = continuation_button(c, user, envelope["document_id"])
    except HTTPException:
        return markup
    if not item:
        return markup
    rows = [list(row) for row in markup.get("inline_keyboard", [])]
    rows.append([item])
    return {"inline_keyboard": rows}


def _date(value, zone):
    if not value:
        return "уточните срок"
    return (
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        .astimezone(ZoneInfo(zone))
        .strftime("%d.%m.%Y %H:%M")
    )


async def run(user, source_id, channel, document_id, request_id):
    from app.agent import action_issues, proposal_view
    from app.telegram_ui import button, inline

    with db(write=True) as c:
        revision(c, user)
        context(c, user, source_id, channel, document_id)
    result = await extract_next(
        user,
        document_id,
        Chat(text="Продолжить чтение", request_id=request_id),
        binding=(source_id, channel),
    )
    with db(write=True) as c:
        revision(c, user)
        context(c, user, source_id, channel, document_id)
        proposal_id = result.get("proposal_id")
        view = proposal_view(c, user, proposal_id) if proposal_id else None
        schedule = c.execute("SELECT timezone FROM schedules WHERE user_id=?", (user,)).fetchone()
        zone = schedule["timezone"] if schedule else "Asia/Qyzylorda"
        if view and view["status"] == "pending":
            lines = ["Проверьте задачи из текущей части документа:"]
            for index, action in enumerate(view["actions"], 1):
                if view["action_states"][index - 1] != "pending":
                    continue
                task = action["task"]
                duration = (
                    f"{task['duration_minutes']} мин"
                    if task.get("duration_minutes")
                    else "уточните длительность"
                )
                lines.append(
                    f"{index}. {task['title'][:130]} — {duration}; до {_date(task.get('deadline'), zone)}"
                )
                if action.get("evidence"):
                    lines.append("Источник: «" + action["evidence"][:180] + "»")
            lines.append("Часовой пояс: " + zone)
            lines.append("Сначала подтвердите или отмените этот набор, затем продолжите чтение.")
            pending = [
                action
                for index, action in enumerate(view["actions"])
                if view["action_states"][index] == "pending"
            ]
            if any(action_issues(action) for action in pending):
                lines.append(
                    "Уточните недостающие данные: отмените предложение и отправьте запрос заново."
                )
                markup = inline([button("✖️ Отменить", "c:" + proposal_id)])
            else:
                markup = inline(
                    [
                        button("✅ Подтвердить", "a:" + proposal_id),
                        button("✖️ Отменить", "c:" + proposal_id),
                    ]
                )
        else:
            status = result["status"]
            lines = [
                {
                    "split": "В этой части много заданий. Разделил её на меньшие фрагменты — продолжите чтение.",
                    "unresolved": "Эту часть не удалось надёжно разобрать. Отправьте её отдельно читаемым текстом.",
                    "busy": "Этот документ уже обрабатывается. Дождитесь результата.",
                    "scanned": "Весь доступный текст просмотрен. Проверьте результат: это не гарантирует, что ИИ нашёл все задания.",
                    "completed": "Текущая часть просмотрена. Новых предложений нет.",
                    "needs_review": "Предыдущее предложение уже обработано.",
                }.get(status, "Проверьте состояние документа.")
            ]
            item = continuation_button(c, user, document_id)
            markup = inline(*([[item]] if item else []))
        progress = result.get("progress")
        if progress:
            lines.append(
                f"Просмотрено текста: {progress['examined_chars']} из {progress['total_chars']} символов. Полноту извлечения ИИ нужно проверить."
            )
        if result.get("coverage", {}).get("coverage") == "unknown":
            lines.append("Полнота исходного разбора файла не проверена.")
        if proposal_id and view and view["status"] == "pending" and len("\n\n".join(lines)) > 3700:
            lines = [
                "Предложение слишком длинное для проверки в чате. Отмените его и отправьте часть документа отдельно."
            ]
            markup = inline([button("✖️ Отменить", "c:" + proposal_id)])
        return {
            "text": "\n\n".join(lines)[:3900],
            "reply_markup": markup,
            "context_origins": document_agent_origins(c, user, document_id),
        }
