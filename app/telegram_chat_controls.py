"""Telegram inline UI formatters and callback handlers for per-chat permissions & reply drafts."""

from __future__ import annotations

import html
from typing import Any, Awaitable, Callable

from app.chat_access_control import (
    CHAT_MODES,
    MODE_BADGES,
    approve_reply_draft,
    get_active_editing_draft,
    get_chat_permission_by_id,
    list_chat_permissions,
    reject_reply_draft,
    set_chat_permission,
    start_editing_reply_draft,
    update_reply_draft_text,
)

SendToChatFn = Callable[[str, str], Awaitable[Any]]


def _inline(*rows: list[dict[str, str]]) -> dict[str, Any]:
    return {"inline_keyboard": [r for r in rows if r]}


def _btn(text: str, callback_data: str) -> dict[str, str]:
    return {"text": text, "callback_data": callback_data}


def format_discovery_notification(chat: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Builds the owner DM prompt when a new group/business chat is discovered (`off` by default)."""
    title = html.escape(str(chat.get("chat_title") or chat.get("chat_id") or "Чат"))
    rec_id = str(chat["id"])
    text = (
        f'🆕 Обнаружен новый чат "{title}". '
        "Сейчас доступ выключен (<code>Off</code>). "
        "Нажмите, чтобы разрешить чтение задач или черновики ответов."
    )
    markup = _inline(
        [
            _btn("👁 Read-Only", f"chats:mode:{rec_id}:read_only"),
            _btn("📝 Draft & Approve", f"chats:mode:{rec_id}:draft_approve"),
        ],
        [
            _btn("🤖 Auto-Reply", f"chats:mode:{rec_id}:auto_reply"),
            _btn("🚫 Оставить Off", f"chats:mode:{rec_id}:off"),
        ],
    )
    return text, markup


def format_chats_menu(chats: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """Formats the `/chats` dashboard showing all registered chats and one-tap open buttons."""
    if not chats:
        text = (
            "💬 <b>Управление чатами и правами доступа</b>\n\n"
            "Пока нет подключённых групповых чатов или диалогов Telegram Business.\n"
            "Когда вы добавите бота в группу или подключите диалог, он появится здесь в режиме "
            "<code>🚫 Off</code> (строго opt-in)."
        )
        return text, _inline([_btn("🔄 Обновить список", "chats:menu")])

    lines = ["💬 <b>Управление чатами и правами доступа</b>", ""]
    rows: list[list[dict[str, str]]] = []
    for ch in chats[:15]:
        mode = str(ch.get("chat_mode") or "off")
        badge = MODE_BADGES.get(mode, "🚫 Off")
        title_raw = str(ch.get("chat_title") or ch.get("chat_id") or "Чат")
        title_html = html.escape(title_raw[:60])
        scope = html.escape(str(ch.get("reply_scope") or "schedule_and_tasks"))
        limit = int(ch.get("max_replies_per_hour", 3))
        lines.append(
            f"• <b>{title_html}</b> — {badge} "
            f"(тема: <code>{scope}</code>, лимит: <code>{limit}/ч</code>)"
        )
        rows.append([_btn(f"{badge} · {title_raw[:28]}", f"chats:open:{ch['id']}")])

    rows.append([_btn("🔄 Обновить список", "chats:menu")])
    return "\n".join(lines), _inline(*rows)


def format_chat_detail_menu(chat: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Formats a single chat control card with 4 one-tap mode buttons."""
    rec_id = str(chat["id"])
    mode = str(chat.get("chat_mode") or "off")
    badge = MODE_BADGES.get(mode, "🚫 Off")
    title = html.escape(str(chat.get("chat_title") or chat.get("chat_id") or "Чат"))
    scope = html.escape(str(chat.get("reply_scope") or "schedule_and_tasks"))
    limit = int(chat.get("max_replies_per_hour", 3))
    public_notes = "вкл" if chat.get("allow_public_notes") else "выкл"

    text = (
        f"💬 <b>Чат «{title}»</b>\n"
        f"• Платформа: <code>{html.escape(str(chat.get('platform') or 'telegram'))}</code> "
        f"(ID: <code>{html.escape(str(chat.get('chat_id')))}</code>)\n"
        f"• Текущий режим: <b>{badge}</b>\n"
        f"• Темы ответов: <code>{scope}</code>\n"
        f"• Лимит автоответов: <code>{limit}/ч</code>\n"
        f"• Публичные заметки: <code>{public_notes}</code>\n\n"
        "Выберите режим доступа одним нажатием:"
    )

    def _m_btn(target_mode: str) -> dict[str, str]:
        prefix = "✅ " if mode == target_mode else ""
        return _btn(f"{prefix}{MODE_BADGES[target_mode]}", f"chats:mode:{rec_id}:{target_mode}")

    markup = _inline(
        [_m_btn("off"), _m_btn("read_only")],
        [_m_btn("draft_approve"), _m_btn("auto_reply")],
        [_btn("◀️ Все чаты", "chats:menu")],
    )
    return text, markup


def format_draft_approval_card(draft: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Formats an owner DM card for `Draft & Approve` confirmation."""
    draft_id = str(draft["id"])
    title = html.escape(str(draft.get("chat_title") or draft.get("chat_id") or "Чат"))
    sender = html.escape(str(draft.get("trigger_sender") or "Участник"))
    trigger = html.escape(str(draft.get("trigger_text") or "")[:350])
    reply_txt = html.escape(str(draft.get("draft_text") or "")[:1200])

    text = (
        f"📝 <b>Черновик ответа для чата «{title}»</b>\n"
        f"👤 <b>От:</b> {sender}\n"
        f"❓ <b>Вопрос:</b> <i>{trigger}</i>\n\n"
        f"💬 <b>Предлагаемый ответ:</b>\n"
        f"<blockquote>{reply_txt}</blockquote>\n\n"
        "<i>Контекст строго изолирован: только сообщения этого чата.</i>"
    )
    markup = _inline(
        [
            _btn("✅ Отправить", f"chatdraft:send:{draft_id}"),
            _btn("✏️ Изменить", f"chatdraft:edit:{draft_id}"),
        ],
        [_btn("❌ Отклонить", f"chatdraft:reject:{draft_id}")],
    )
    return text, markup


async def handle_chat_control_callback(
    user_id: str,
    data: str,
    *,
    send_to_chat: SendToChatFn | None = None,
) -> dict[str, Any] | None:
    """Processes `chats:*` and `chatdraft:*` inline callback actions."""
    if not data.startswith(("chats:", "chatdraft:")):
        return None

    if data == "chats:menu":
        chats = list_chat_permissions(user_id)
        text, markup = format_chats_menu(chats)
        return {"text": text, "reply_markup": markup, "already_html": True}

    if data.startswith("chats:open:"):
        rec_id = data.split(":", 2)[2]
        chat = get_chat_permission_by_id(user_id, rec_id)
        if not chat:
            return {
                "text": "⚠️ Чат не найден или уже удалён.",
                "reply_markup": _inline([_btn("◀️ Все чаты", "chats:menu")]),
                "already_html": True,
            }
        text, markup = format_chat_detail_menu(chat)
        return {"text": text, "reply_markup": markup, "already_html": True}

    if data.startswith("chats:mode:"):
        parts = data.split(":")
        if len(parts) != 4:
            return {"text": "⚠️ Некорректная команда режима.", "already_html": True}
        _, _, rec_id, target_mode = parts
        if target_mode not in CHAT_MODES:
            return {"text": "⚠️ Неизвестный режим доступа.", "already_html": True}
        existing = get_chat_permission_by_id(user_id, rec_id)
        if not existing:
            return {
                "text": "⚠️ Чат не найден.",
                "reply_markup": _inline([_btn("◀️ Все чаты", "chats:menu")]),
                "already_html": True,
            }
        updated = set_chat_permission(
            user_id,
            existing["chat_id"],
            chat_mode=target_mode,
            platform=existing.get("platform") or "telegram",
        )
        text, markup = format_chat_detail_menu(updated)
        return {
            "text": f"✅ Режим обновлён на <b>{MODE_BADGES[target_mode]}</b>.\n\n{text}",
            "reply_markup": markup,
            "chat": updated,
            "already_html": True,
        }

    if data.startswith("chatdraft:send:"):
        draft_id = data.split(":", 2)[2]
        sent = approve_reply_draft(user_id, draft_id)
        if not sent:
            return {
                "text": "⚠️ Черновик недоступен (уже отправлен/отклонён или чат переключён в Off).",
                "already_html": True,
            }
        if send_to_chat is not None:
            await send_to_chat(str(sent["chat_id"]), str(sent["draft_text"]))
        title = html.escape(str(sent.get("chat_title") or sent["chat_id"]))
        return {
            "text": (
                f"✅ Ответ отправлен в чат «<b>{title}</b>»:\n"
                f"<blockquote>{html.escape(sent['draft_text'])}</blockquote>"
            ),
            "draft": sent,
            "already_html": True,
        }

    if data.startswith("chatdraft:edit:"):
        draft_id = data.split(":", 2)[2]
        draft = start_editing_reply_draft(user_id, draft_id)
        if not draft:
            return {
                "text": "⚠️ Черновик не найден или уже обработан.",
                "already_html": True,
            }
        title = html.escape(str(draft.get("chat_title") or draft["chat_id"]))
        return {
            "text": (
                f"✏️ Отправьте следующим сообщением новый текст ответа для чата «<b>{title}</b>».\n\n"
                f"Текущий текст:\n<blockquote>{html.escape(draft['draft_text'])}</blockquote>"
            ),
            "reply_markup": _inline(
                [_btn("❌ Отклонить черновик", f"chatdraft:reject:{draft_id}")]
            ),
            "draft": draft,
            "already_html": True,
        }

    if data.startswith("chatdraft:reject:"):
        draft_id = data.split(":", 2)[2]
        rejected = reject_reply_draft(user_id, draft_id)
        if not rejected:
            return {"text": "ℹ️ Черновик уже был закрыт ранее.", "already_html": True}
        title = html.escape(str(rejected.get("chat_title") or rejected["chat_id"]))
        return {
            "text": f"❌ Черновик ответа для чата «<b>{title}</b>» отклонён.",
            "draft": rejected,
            "already_html": True,
        }

    return None


def handle_pending_draft_edit_text(user_id: str, text: str) -> dict[str, Any] | None:
    """Completes draft text editing when the owner sends replacement text in DM."""
    clean = str(text or "").strip()
    if not clean or clean.startswith("/"):
        return None
    editing = get_active_editing_draft(user_id)
    if not editing:
        return None
    updated = update_reply_draft_text(user_id, editing["id"], clean)
    if not updated:
        return None
    card_text, card_markup = format_draft_approval_card(updated)
    return {
        "text": f"✏️ <b>Текст черновика обновлён!</b>\n\n{card_text}",
        "reply_markup": card_markup,
        "draft": updated,
        "already_html": True,
    }
