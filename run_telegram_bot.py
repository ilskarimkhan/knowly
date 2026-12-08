"""run_telegram_bot.py - Direct long-polling runner for Knowly Agent testing in Telegram."""

import asyncio
import html
import json
import logging
import os
import re
import sys
import time
from pathlib import Path

import dotenv
import httpx

# Ensure knowly root is in sys.path
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

dotenv.load_dotenv(ROOT / ".env")

from app.ai_router import FreeAIRouter  # noqa: E402
from app.brain_orchestrator import (  # noqa: E402
    apply_staged_proposal,
    process_user_request,
    reject_staged_proposal,
)
from app.chat_access_control import (  # noqa: E402
    aprocess_incoming_chat_attachment,
    aprocess_incoming_chat_message,
    find_chat_owners,
    get_active_editing_draft,
    list_chat_permissions,
    mark_discovery_notified,
    register_discovered_chat,
)
from app.db import db  # noqa: E402
from app.session_context import (  # noqa: E402
    consume_pending_clarification,
    get_user_session,
    record_conversation_turn,
    record_uploaded_file,
)
from app.telegram_chat_controls import (  # noqa: E402
    clear_pending_public_note,
    format_chats_menu,
    format_discovery_notification,
    handle_chat_control_callback,
    handle_pending_draft_edit_text,
    handle_pending_public_note_text,
)
from app.telegram_format import _math, format_telegram_html  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("telegram_runner")

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
if not BOT_TOKEN:
    raise SystemExit("TELEGRAM_BOT_TOKEN не задан в .env")

TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"


async def tg_post(client: httpx.AsyncClient, method: str, **kwargs) -> dict:
    """Send a request to Telegram Bot API with automatic error handling."""
    url = f"{TELEGRAM_API}/{method}"
    try:
        resp = await client.post(url, **kwargs)
        data = resp.json()
        if not data.get("ok"):
            logger.warning("Telegram %s error: %s", method, data.get("description"))
        return data
    except Exception as exc:
        logger.error("Telegram %s request failed: %s", method, exc)
        return {"ok": False, "error": str(exc)}


def _split_telegram_chunks(text: str, limit: int = 3800) -> list[str]:
    """Splits long chat replies along paragraph/line boundaries so Telegram never rejects with MESSAGE_TOO_LONG."""
    raw = str(text or "")
    if len(raw) <= limit:
        return [raw]
    chunks: list[str] = []
    cur = ""
    for para in raw.split("\n\n"):
        sep = "\n\n" if cur else ""
        if len(cur) + len(sep) + len(para) <= limit:
            cur = f"{cur}{sep}{para}"
        else:
            if cur:
                chunks.append(cur)
                cur = ""
            if len(para) <= limit:
                cur = para
            else:
                for line in para.split("\n"):
                    lsep = "\n" if cur else ""
                    if len(cur) + len(lsep) + len(line) <= limit:
                        cur = f"{cur}{lsep}{line}"
                    else:
                        if cur:
                            chunks.append(cur)
                        while len(line) > limit:
                            chunks.append(line[:limit])
                            line = line[limit:]
                        cur = line
    if cur:
        chunks.append(cur)
    return chunks or [raw[:limit]]


async def send_smart_message(
    client: httpx.AsyncClient,
    chat_id: int,
    text: str,
    reply_markup: dict | None = None,
    *,
    already_html: bool = False,
):
    """Sends text message with rich Telegram HTML formatting, chunking >3800 chars safely and disabling huge link previews."""
    raw_chunks = _split_telegram_chunks(text, limit=3600)
    disable_preview = "http://" in text or "https://" in text

    for idx, raw_chunk in enumerate(raw_chunks):
        is_last = idx == len(raw_chunks) - 1
        html_text = raw_chunk if already_html else format_telegram_html(raw_chunk)
        payload: dict = {
            "chat_id": chat_id,
            "text": html_text,
            "parse_mode": "HTML",
        }
        if disable_preview:
            payload["disable_web_page_preview"] = True
        if is_last and reply_markup:
            payload["reply_markup"] = reply_markup

        res = await tg_post(client, "sendMessage", json=payload)
        if not res.get("ok"):
            logger.warning(
                "Telegram HTML parse rejected for chat %s: %s. Falling back to plain text.",
                chat_id,
                res.get("description", res),
            )
            plain = (
                re.sub(r"</?(?:b|i|code|pre|u|s|a\b[^>]*)>", "", raw_chunk)
                if already_html
                else _math(raw_chunk)
            )
            payload["text"] = plain
            payload.pop("parse_mode", None)
            await tg_post(client, "sendMessage", json=payload)


async def send_smart_photo(
    client: httpx.AsyncClient,
    chat_id: int,
    photo_bytes: bytes,
    filename: str = "diagram.png",
    caption: str = "",
    reply_markup: dict | None = None,
):
    """Sends a photo with HTML formatting in caption."""
    html_caption = ""
    if caption:
        html_caption = format_telegram_html(caption)

    files = {"photo": (filename, photo_bytes, "image/png")}
    data = {
        "chat_id": str(chat_id),
        "caption": html_caption[:1024] if html_caption else "",
        "parse_mode": "HTML",
    }
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup)

    res = await tg_post(client, "sendPhoto", data=data, files=files)
    if not res.get("ok"):
        data.pop("parse_mode", None)
        data["caption"] = _math(caption)[:1024] if caption else ""
        files = {"photo": (filename, photo_bytes, "image/png")}
        await tg_post(client, "sendPhoto", data=data, files=files)


async def send_smart_document(
    client: httpx.AsyncClient,
    chat_id: int,
    file_bytes: bytes,
    filename: str,
    caption: str = "",
    reply_markup: dict | None = None,
):
    """Sends document file with HTML formatted caption."""
    html_caption = ""
    if caption:
        html_caption = format_telegram_html(caption)

    files = {"document": (filename, file_bytes, "application/octet-stream")}
    data = {
        "chat_id": str(chat_id),
        "caption": html_caption[:1024] if html_caption else "",
        "parse_mode": "HTML",
    }
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup)

    res = await tg_post(client, "sendDocument", data=data, files=files)
    if not res.get("ok"):
        data.pop("parse_mode", None)
        data["caption"] = _math(caption)[:1024] if caption else ""
        files = {"document": (filename, file_bytes, "application/octet-stream")}
        await tg_post(client, "sendDocument", data=data, files=files)


async def send_smart_video(
    client: httpx.AsyncClient,
    chat_id: int,
    video_bytes: bytes,
    filename: str = "video.mp4",
    caption: str = "",
    width: int | None = None,
    height: int | None = None,
    duration: int | float | None = None,
    reply_markup: dict | None = None,
    *,
    already_html: bool = False,
):
    """Sends MP4 video with streaming enabled, optional dimensions, HTML caption, and fallback."""
    html_caption = (
        (caption if already_html else format_telegram_html(caption))[:1024] if caption else ""
    )
    data: dict[str, str] = {
        "chat_id": str(chat_id),
        "supports_streaming": "true",
    }
    if html_caption:
        data["caption"] = html_caption
        data["parse_mode"] = "HTML"
    if width and int(width) > 0:
        data["width"] = str(int(width))
    if height and int(height) > 0:
        data["height"] = str(int(height))
    if duration and int(duration) > 0:
        data["duration"] = str(int(duration))
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup)

    files = {"video": (filename, video_bytes, "video/mp4")}
    res = await tg_post(client, "sendVideo", data=data, files=files)
    if res.get("ok"):
        return

    # Retry without HTML parse_mode first
    if "parse_mode" in data:
        data.pop("parse_mode", None)
        if caption:
            data["caption"] = _math(caption)[:1024]
        files = {"video": (filename, video_bytes, "video/mp4")}
        res2 = await tg_post(client, "sendVideo", data=data, files=files)
        if res2.get("ok"):
            return

    # Ultimate fallback as document
    await send_smart_document(
        client,
        chat_id,
        video_bytes,
        filename=filename,
        caption=caption,
        reply_markup=reply_markup,
    )


async def _ingest_telegram_file(
    client: httpx.AsyncClient, msg: dict, user_id: str, update_id: int
) -> tuple[str | None, str]:
    """Downloads an uploaded document or photo from Telegram, extracts preview text, and records in session memory."""
    doc = msg.get("document")
    photos = msg.get("photo")
    video = msg.get("video")
    if doc:
        file_id = doc.get("file_id", "")
        raw_name = str(doc.get("file_name") or f"document_{update_id}.bin")
        file_size = int(doc.get("file_size") or 0)
    elif photos:
        best = photos[-1]
        file_id = best.get("file_id", "")
        raw_name = f"photo_{update_id}.jpg"
        file_size = int(best.get("file_size") or 0)
    elif video:
        file_id = video.get("file_id", "")
        raw_name = str(video.get("file_name") or f"video_{update_id}.mp4")
        file_size = int(video.get("file_size") or 0)
    else:
        return None, ""

    if not file_id or file_size > 12 * 1024 * 1024:
        return None, "Файл слишком большой (макс. 12 МБ)."

    f_res = await tg_post(client, "getFile", json={"file_id": file_id})
    if not f_res.get("ok"):
        return None, "Не удалось получить файл от Telegram."

    tg_path = f_res["result"]["file_path"]
    dl_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{tg_path}"
    resp = await client.get(dl_url)
    resp.raise_for_status()
    file_bytes = resp.content

    safe_uid = re.sub(r"[^a-zA-Z0-9_-]", "_", str(user_id))[:40] or "user"
    safe_name = re.sub(r"[^\w.\-() ]", "_", raw_name).strip("._") or f"upload_{update_id}"
    ext = os.path.splitext(safe_name)[1].lstrip(".").lower()
    if not ext and "." in tg_path:
        ext = os.path.splitext(tg_path)[1].lstrip(".").lower()
        safe_name = f"{safe_name}.{ext}" if ext else safe_name

    upload_dir = ROOT / "work" / "uploads" / safe_uid
    upload_dir.mkdir(parents=True, exist_ok=True)
    dest_path = upload_dir / f"{int(time.time())}_{safe_name}"
    await asyncio.to_thread(dest_path.write_bytes, file_bytes)

    preview_text = (msg.get("caption") or "").strip()
    if ext in ("pdf", "docx", "pptx", "xlsx", "txt", "vtt", "srt", "md"):
        try:
            from app.documents import parse_bytes

            parse_ext = "txt" if ext == "md" else ext
            parsed = await asyncio.to_thread(parse_bytes, parse_ext, file_bytes)
            extracted = str((parsed or {}).get("text") or "").strip()
            if not extracted and ext in ("txt", "md"):
                extracted = file_bytes.decode("utf-8", errors="ignore").strip()
            if extracted:
                preview_text = f"{preview_text}\n{extracted}".strip() if preview_text else extracted
        except Exception as exc:
            logger.debug("Attachment parse preview skipped for %s: %s", safe_name, exc)
            if ext in ("txt", "md") and not preview_text:
                preview_text = file_bytes.decode("utf-8", errors="ignore").strip()

    record_uploaded_file(
        user_id,
        filename=safe_name,
        path=str(dest_path),
        ext=ext or "bin",
        preview_text=preview_text[:1600],
    )
    return safe_name, preview_text


async def _resolve_external_chat_targets(chat_id: str, sender_id: str, *, is_business: bool):
    """Finds registered Knowly owners for a group/business chat (or linked DM owner fallback)."""
    owners = find_chat_owners(chat_id, platform="telegram")
    if owners:
        return [(str(o["user_id"]), str(o.get("owner_chat_id") or o["user_id"])) for o in owners]
    with db(read_only=True) as conn:
        if is_business:
            rows = conn.execute(
                "SELECT user_id, owner_chat_id FROM telegram_business_bindings WHERE revoked=0"
            ).fetchall()
            if rows:
                return [(str(r["user_id"]), str(r["owner_chat_id"])) for r in rows]
        if sender_id:
            opt_rows = conn.execute(
                "SELECT user_id, agent_channels FROM source_options WHERE enabled=1"
            ).fetchall()
            matched = []
            for row in opt_rows:
                try:
                    chans = json.loads(row["agent_channels"] or "[]")
                except (TypeError, ValueError):
                    chans = []
                if sender_id in chans:
                    matched.append((str(row["user_id"]), sender_id))
            if matched:
                return matched
    return []


async def _handle_external_chat_message(
    client: httpx.AsyncClient,
    msg: dict,
    *,
    is_business: bool = False,
) -> None:
    """Routes group/channel/business messages through strict per-chat access control."""
    chat = msg.get("chat") or {}
    chat_id = str(chat.get("id") or "")
    if not chat_id:
        return
    from_obj = msg.get("from") or {}
    if from_obj.get("is_bot"):
        return
    sender_id = str(from_obj.get("id") or "")
    sender_name = (
        str(from_obj.get("first_name") or "") or str(from_obj.get("username") or "") or "Участник"
    )
    text = (msg.get("text") or msg.get("caption") or "").strip()
    doc = msg.get("document")
    photos = msg.get("photo")
    voice = msg.get("voice") or msg.get("audio")
    has_attachment = bool(doc or photos or voice)
    if not text and not has_attachment:
        return
    chat_title = str(chat.get("title") or chat.get("first_name") or chat_id)
    chat_type = "business_private" if is_business else str(chat.get("type") or "group")
    ext_msg_id = str(msg.get("message_id") or "")

    targets = await _resolve_external_chat_targets(chat_id, sender_id, is_business=is_business)
    if not targets:
        return

    attachment_kind = ""
    file_id = ""
    filename = ""
    mime_type = ""
    file_size = 0
    if photos:
        best = photos[-1]
        attachment_kind = "photo"
        file_id = str(best.get("file_id") or "")
        filename = f"photo_{ext_msg_id or 'chat'}.jpg"
        mime_type = "image/jpeg"
        file_size = int(best.get("file_size") or 0)
    elif voice:
        attachment_kind = "voice"
        file_id = str(voice.get("file_id") or "")
        filename = str(voice.get("file_name") or f"voice_{ext_msg_id or 'chat'}.ogg")
        mime_type = str(voice.get("mime_type") or "audio/ogg")
        file_size = int(voice.get("file_size") or 0)
    elif doc:
        attachment_kind = "document"
        file_id = str(doc.get("file_id") or "")
        filename = str(doc.get("file_name") or f"document_{ext_msg_id or 'chat'}.bin")
        mime_type = str(doc.get("mime_type") or "")
        file_size = int(doc.get("file_size") or 0)

    cached_bytes: bytes | None = None

    async def _fetch_attachment_bytes() -> bytes:
        nonlocal cached_bytes
        if cached_bytes is not None:
            return cached_bytes
        if not file_id or file_size > 12 * 1024 * 1024:
            return b""
        f_res = await tg_post(client, "getFile", json={"file_id": file_id})
        if not f_res.get("ok"):
            return b""
        tg_path = f_res["result"]["file_path"]
        dl_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{tg_path}"
        resp = await client.get(dl_url)
        resp.raise_for_status()
        cached_bytes = resp.content
        return cached_bytes

    for owner_uid, owner_dm_id in targets:
        if has_attachment and file_id:
            res = await aprocess_incoming_chat_attachment(
                user_id=owner_uid,
                chat_id=chat_id,
                attachment_kind=attachment_kind,
                fetch_bytes=_fetch_attachment_bytes,
                filename=filename,
                mime_type=mime_type,
                caption=text,
                chat_title=chat_title,
                chat_type=chat_type,
                platform="telegram",
                sender_name=sender_name,
                sender_id=sender_id,
                external_message_id=ext_msg_id,
                owner_chat_id=owner_dm_id,
            )
        else:
            res = await aprocess_incoming_chat_message(
                user_id=owner_uid,
                chat_id=chat_id,
                text=text,
                chat_title=chat_title,
                chat_type=chat_type,
                platform="telegram",
                sender_name=sender_name,
                sender_id=sender_id,
                external_message_id=ext_msg_id,
                owner_chat_id=owner_dm_id,
            )
        if (
            res.status == "discovered_off"
            and res.owner_notification_text
            and owner_dm_id.lstrip("-").isdigit()
        ):
            await send_smart_message(
                client,
                int(owner_dm_id),
                res.owner_notification_text,
                reply_markup=res.owner_notification_markup,
                already_html=True,
            )
            mark_discovery_notified(owner_uid, chat_id, platform="telegram")
            continue

        if res.extracted_proposals and owner_dm_id.lstrip("-").isdigit():
            from app.session_context import update_working_memory

            for prop in res.extracted_proposals:
                update_working_memory(
                    owner_uid,
                    active_proposal_id=str(prop.get("id") or ""),
                    active_task_title=str(prop.get("title") or ""),
                    active_chat_id=str(chat_id),
                    active_chat_title=str(chat_title),
                )
                dl_note = (
                    f" (срок: <code>{html.escape(str(prop['deadline']))}</code>)"
                    if prop.get("deadline")
                    else " (срок не уточнён)"
                )
                prop_kb = {
                    "inline_keyboard": [
                        [
                            {
                                "text": "✅ Добавить в задачи",
                                "callback_data": f"k:prop:apply:{prop['id']}",
                            },
                            {
                                "text": "❌ Отклонить",
                                "callback_data": f"k:prop:reject:{prop['id']}",
                            },
                        ]
                    ]
                }
                await send_smart_message(
                    client,
                    int(owner_dm_id),
                    (
                        f"📌 <b>Кандидат задачи из чата «{html.escape(chat_title)}»</b>\n"
                        f"• {html.escape(str(prop['title']))}{dl_note}"
                    ),
                    reply_markup=prop_kb,
                    already_html=True,
                )

        if res.merged_duplicates and owner_dm_id.lstrip("-").isdigit():
            for merged in res.merged_duplicates:
                src_note = (
                    f" (источников: {merged['source_count']})"
                    if merged.get("source_count")
                    else " (привязано к активной задаче)"
                )
                await send_smart_message(
                    client,
                    int(owner_dm_id),
                    (
                        f"🔗 <b>Подтверждён дубль из чата «{html.escape(chat_title)}»</b>\n"
                        f"• {html.escape(str(merged.get('title') or ''))}{src_note}"
                    ),
                    already_html=True,
                )

        if (
            res.status == "draft_created"
            and res.owner_notification_text
            and owner_dm_id.lstrip("-").isdigit()
        ):
            from app.session_context import update_working_memory

            draft_obj = res.reply_draft or {}
            if draft_obj.get("id"):
                update_working_memory(
                    owner_uid,
                    active_draft_id=str(draft_obj["id"]),
                    active_chat_id=str(chat_id),
                    active_chat_title=str(chat_title),
                )
            await send_smart_message(
                client,
                int(owner_dm_id),
                res.owner_notification_text,
                reply_markup=res.owner_notification_markup,
                already_html=True,
            )

        if res.status == "auto_reply_ready" and res.auto_reply_text:
            payload: dict = {
                "chat_id": int(chat_id) if chat_id.lstrip("-").isdigit() else chat_id,
                "text": res.auto_reply_text,
            }
            if is_business and msg.get("business_connection_id"):
                payload["business_connection_id"] = msg["business_connection_id"]
            await tg_post(client, "sendMessage", json=payload)


async def handle_update(client: httpx.AsyncClient, update: dict):
    """Process a single incoming Telegram update."""
    update_id = update.get("update_id", 0)
    logger.debug("Processing update %s", update_id)

    # 0. Handle Bot added to / updated in a Group/Channel (`my_chat_member`)
    if "my_chat_member" in update:
        mcm = update["my_chat_member"]
        chat = mcm.get("chat") or {}
        new_status = str((mcm.get("new_chat_member") or {}).get("status") or "")
        from_user = mcm.get("from") or {}
        if chat.get("type") in ("group", "supergroup", "channel") and new_status in (
            "member",
            "administrator",
        ):
            owner_id = str(from_user.get("id") or "")
            if owner_id:
                perm, should_notify = register_discovered_chat(
                    owner_id,
                    str(chat["id"]),
                    chat_title=str(chat.get("title") or chat["id"]),
                    chat_type=str(chat.get("type") or "group"),
                    platform="telegram",
                    owner_chat_id=owner_id,
                )
                if should_notify and owner_id.lstrip("-").isdigit():
                    notif_text, notif_markup = format_discovery_notification(perm)
                    await send_smart_message(
                        client,
                        int(owner_id),
                        notif_text,
                        reply_markup=notif_markup,
                        already_html=True,
                    )
                    mark_discovery_notified(owner_id, str(chat["id"]), platform="telegram")
        return

    # 0.5. Handle Telegram Business messages via strict per-chat access control
    if "business_message" in update:
        await _handle_external_chat_message(client, update["business_message"], is_business=True)
        return

    # 1. Handle Message
    if "message" in update:
        msg = update["message"]
        chat_type = str(msg.get("chat", {}).get("type") or "private")
        if chat_type != "private":
            await _handle_external_chat_message(client, msg, is_business=False)
            return
        chat_id = msg["chat"]["id"]
        user_id = str(chat_id)
        first_name = msg.get("from", {}).get("first_name", "Студент")

        # Check for Voice note or Audio
        if "voice" in msg or "audio" in msg:
            audio_obj = msg.get("voice") or msg.get("audio")
            file_id = audio_obj["file_id"]
            logger.info(
                "[VOICE from %s (%s)]: duration %ss",
                first_name,
                user_id,
                audio_obj.get("duration", 0),
            )

            await tg_post(
                client, "sendChatAction", json={"chat_id": chat_id, "action": "record_voice"}
            )

            f_res = await tg_post(client, "getFile", json={"file_id": file_id})
            if not f_res.get("ok"):
                await send_smart_message(
                    client, chat_id, "⚠️ Не удалось загрузить голосовое сообщение из Telegram."
                )
                return

            file_path = f_res["result"]["file_path"]
            dl_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}"
            try:
                audio_resp = await client.get(dl_url)
                audio_resp.raise_for_status()
                audio_bytes = audio_resp.content

                transcription = await FreeAIRouter().speech_to_text(audio_bytes)
                if not transcription:
                    await send_smart_message(
                        client,
                        chat_id,
                        "⚠️ Голос не распознан. Попробуйте записать чётче или напишите текстом.",
                    )
                    return

                await send_smart_message(client, chat_id, f"🎙 *Вы сказали:* «_{transcription}_»")
                text = transcription
            except Exception as exc:
                logger.exception("Voice STT error: %s", exc)
                await send_smart_message(client, chat_id, f"⚠️ Ошибка транскрибации речи: {exc}")
                return
        elif "document" in msg or "photo" in msg or "video" in msg:
            try:
                await tg_post(
                    client, "sendChatAction", json={"chat_id": chat_id, "action": "typing"}
                )
                uploaded_name, preview_txt = await _ingest_telegram_file(
                    client, msg, user_id, update_id
                )
            except Exception as exc:
                logger.exception("File ingest error: %s", exc)
                await send_smart_message(client, chat_id, f"⚠️ Не удалось обработать файл: {exc}")
                return

            if not uploaded_name:
                await send_smart_message(
                    client, chat_id, f"⚠️ {preview_txt or 'Не удалось загрузить файл.'}"
                )
                return

            text = (msg.get("caption") or "").strip()
            if not text:
                from app.video_agent.intake import (
                    has_active_intake_session,
                    process_intake_message,
                )

                sess_uploads = get_user_session(user_id).uploaded_files or []
                last_up = sess_uploads[-1] if sess_uploads else None
                media_exts = {"png", "jpg", "jpeg", "webp", "svg", "mp4", "mov", "webm"}
                if (
                    has_active_intake_session(user_id)
                    and last_up is not None
                    and str(last_up.ext or "").lower() in media_exts
                    and last_up.path
                ):
                    await process_intake_message(user_id, "", attachments=[last_up.path])
                    from app.telegram_ui import button, inline

                    kb_vid = inline(
                        [
                            button("🚀 Запустить рендер", "video_intake_approve"),
                            button("✖️ Отмена / заново", "video_intake_cancel"),
                        ]
                    )
                    await send_smart_message(
                        client,
                        chat_id,
                        (
                            f"📎 Медиафайл «<b>{html.escape(uploaded_name)}</b>» добавлен в ваш видео-проект! "
                            "Можете отправить ещё файлы или нажать «🚀 Запустить рендер»."
                        ),
                        reply_markup=kb_vid,
                        already_html=True,
                    )
                    return

                record_conversation_turn(user_id, "user", f"[Загружен файл: {uploaded_name}]")
                snippet = f"\n\nФрагмент текста: _{preview_txt[:220]}..._" if preview_txt else ""
                reply_txt = (
                    f"📎 Файл «**{uploaded_name}**» сохранён в память диалога.{snippet}\n\n"
                    "Напиши, что сделать (например: *«сделай конспект по этому файлу»*), или выбери действие ниже:"
                )
                record_conversation_turn(user_id, "assistant", reply_txt)
                kb = {
                    "inline_keyboard": [
                        [
                            {"text": "📄 PDF конспект", "callback_data": "clarify_doc:pdf"},
                            {"text": "📊 PPTX презентация", "callback_data": "clarify_doc:pptx"},
                        ],
                        [
                            {
                                "text": "📝 Разобрать / объяснить",
                                "callback_data": "clarify_doc:explain",
                            },
                            {"text": "✖️ Закрыть", "callback_data": "clarify_cancel"},
                        ],
                    ]
                }
                await send_smart_message(client, chat_id, reply_txt, reply_markup=kb)
                return
        else:
            text = (msg.get("text") or msg.get("caption") or "").strip()

        if not text:
            await send_smart_message(
                client,
                chat_id,
                "👋 Привет! Я учебный агент Knowly. Отправь мне задачу, вопрос голосом, тему для конспекта или график для отрисовки.",
            )
            return

        logger.info("[MSG from %s (%s)]: %s", first_name, user_id, text[:80])

        if text == "/start":
            welcome = (
                f"👋 **Привет, {first_name}! Я твой учебный помощник Knowly.**\n\n"
                "Вот что я умею:\n"
                "• 🧠 **Разбор задач по шагам (Сократ)**: отправь задачу текстом или надиктуй голосовым сообщением!\n"
                "• 📐 **Инфографика и формулы**: напиши *«нарисуй график затухающих колебаний»* или *«схему фотосинтеза»*.\n"
                "• 📊 **Сравнение вариантов**: напиши *«сравни варианты: Python, Rust, Go»* — пришлю цветную таблицу `.xlsx`.\n"
                "• 📝 **Конспекты и слайды**: напиши *«конспект по теме фотосинтез в pptx»* — сделаю презентацию.\n"
                "• 🎙 **Голосовые сообщения**: отправь мне голосовую заметку, и я её разберу.\n"
                "• 🌐 **Веб-мониторинг**: напиши *«следи за страницей https://... селектор #table»*.\n"
                "• 📋 **Расписание**: *«создай задачу подготовиться к экзамену завтра в 16:00 на 60 мин»*.\n\n"
                "_Попробуй отправить мне любой запрос текстом или голосом прямо сейчас!_"
            )
            quick_kb = {
                "inline_keyboard": [
                    [
                        {"text": "🧠 Решить задачу по физике", "callback_data": "quick:physics"},
                        {"text": "📐 Нарисовать график", "callback_data": "quick:graph"},
                    ],
                    [
                        {"text": "📊 Сравнить варианты (Excel)", "callback_data": "quick:mcda"},
                        {"text": "📝 Презентация PowerPoint", "callback_data": "quick:pptx"},
                    ],
                    [
                        {"text": "📦 Учебный набор (ZIP)", "callback_data": "quick:pack"},
                        {"text": "🔌 Плагины и MCP-серверы", "callback_data": "quick:plugins"},
                    ],
                    [
                        {"text": "💬 Управление чатами", "callback_data": "chats:menu"},
                    ],
                ]
            }
            await send_smart_message(client, chat_id, welcome, reply_markup=quick_kb)
            return

        if text.startswith("/chats"):
            chats = list_chat_permissions(user_id)
            chats_text, chats_kb = format_chats_menu(chats)
            await send_smart_message(
                client, chat_id, chats_text, reply_markup=chats_kb, already_html=True
            )
            return

        if text.startswith(("/pack", "/bundle")):
            parts = text.split(maxsplit=1)
            topic = parts[1].strip() if len(parts) > 1 else "Закон сохранения энергии"
            await tg_post(
                client, "sendChatAction", json={"chat_id": chat_id, "action": "upload_document"}
            )
            await send_smart_message(
                client,
                chat_id,
                f"📦 <i>Генерирую полный учебный набор по теме «{topic}» (PPTX, PDF, HTML, XLSX, 300 DPI постер)...</i>",
            )
            from app.study_pack import build_study_pack_bundle

            pack_res = await build_study_pack_bundle(topic=topic, user_id=user_id)
            await send_smart_document(
                client,
                chat_id,
                pack_res.zip_bytes,
                filename=pack_res.zip_filename,
                caption=pack_res.summary_text,
            )
            return

        if text.startswith("/add_mcp"):
            parts = text.split()
            if len(parts) < 3:
                await send_smart_message(
                    client,
                    chat_id,
                    "⚠️ Формат команды: <code>/add_mcp &lt;name&gt; &lt;url&gt;</code>\n"
                    "Например: <code>/add_mcp weather http://localhost:8000/sse</code>",
                )
                return
            m_name, m_url = parts[1].strip(), parts[2].strip()
            from app.universal_plugins import global_plugin_registry

            try:
                await global_plugin_registry.add_remote_sse_mcp(m_name, m_url)
                await send_smart_message(
                    client,
                    chat_id,
                    f"✅ <b>MCP-сервер «{m_name}» успешно подключен!</b>\n"
                    f"URL: <code>{m_url}</code>\n"
                    f"Все его инструменты добавлены в каталог агента ReAct.",
                )
            except Exception as e:
                await send_smart_message(
                    client, chat_id, f"⚠️ Не удалось подключиться к MCP-серверу: {e}"
                )
            return

        if text.startswith("/tool"):
            parts = text.split(maxsplit=2)
            if len(parts) < 2:
                await send_smart_message(
                    client,
                    chat_id,
                    "⚠️ Формат команды: <code>/tool &lt;tool_name&gt; [json_args]</code>\n"
                    "Список инструментов доступен в команде <code>/plugins</code>.",
                )
                return
            t_name = parts[1].strip()
            args_raw = parts[2].strip() if len(parts) > 2 else "{}"
            try:
                args_dict = json.loads(args_raw) if args_raw else {}
            except Exception:
                args_dict = {"query": args_raw}
            from app.universal_plugins import global_plugin_registry

            call_res = await global_plugin_registry.execute_tool(t_name, args_dict)
            out_text = "".join(c.get("text", "") for c in call_res.content)
            status_emoji = "⚠️" if call_res.is_error else "✅"
            await send_smart_message(
                client,
                chat_id,
                f"{status_emoji} <b>Результат выполнения {t_name}:</b>\n\n{out_text}",
            )
            return

        if text.startswith("/add_webhook"):
            parts = text.split(maxsplit=3)
            if len(parts) < 3:
                await send_smart_message(
                    client,
                    chat_id,
                    "⚠️ Формат команды: <code>/add_webhook &lt;name&gt; &lt;url&gt; [POST|GET]</code>\n"
                    "Например: <code>/add_webhook zapier https://hooks.zapier.com/hooks/catch/123/abc POST</code>",
                )
                return
            w_name = parts[1].strip()
            w_url = parts[2].strip()
            w_method = parts[3].strip().upper() if len(parts) > 3 else "POST"
            from app.universal_plugins import global_plugin_registry

            plugin = await global_plugin_registry.add_custom_webhook(w_name, w_url, method=w_method)
            await send_smart_message(
                client,
                chat_id,
                f"✅ <b>Вебхук-плагин «{plugin.name}» успешно зарегистрирован!</b>\n"
                f"URL: <code>{w_url}</code> ({w_method})\n"
                f"Инструмент <code>{plugin.name}_dispatch</code> добавлен в каталог агента.",
            )
            return

        if text.startswith("/cancel"):
            from app.video_agent.intake import clear_intake_session

            clear_intake_session(user_id)
            consume_pending_clarification(user_id)
            clear_pending_public_note(user_id)
            editing = get_active_editing_draft(user_id)
            if editing:
                with db(write=True) as conn:
                    conn.execute(
                        "UPDATE chat_reply_drafts SET status='pending', updated_at=? WHERE id=? AND user_id=?",
                        (time.time(), editing["id"], user_id),
                    )
            await send_smart_message(
                client,
                chat_id,
                "👌 Сессия сброшена. Можешь сразу написать новую идею или задачу!",
            )
            return

        if text.startswith(("/plugins", "/mcp")):
            from app.universal_plugins import global_plugin_registry

            plugins_text = global_plugin_registry.format_plugins_dashboard()
            kb = global_plugin_registry.get_plugins_inline_keyboard()
            await send_smart_message(client, chat_id, plugins_text, reply_markup=kb)
            return

        pending_edit = handle_pending_draft_edit_text(user_id, text)
        if pending_edit:
            await send_smart_message(
                client,
                chat_id,
                pending_edit["text"],
                reply_markup=pending_edit.get("reply_markup"),
                already_html=bool(pending_edit.get("already_html", True)),
            )
            return

        pending_pub_note = handle_pending_public_note_text(user_id, text)
        if pending_pub_note:
            await send_smart_message(
                client,
                chat_id,
                pending_pub_note["text"],
                reply_markup=pending_pub_note.get("reply_markup"),
                already_html=bool(pending_pub_note.get("already_html", True)),
            )
            return

        status_msg_id = None
        last_status_time = 0.0

        async def _on_status_update(status_text: str) -> None:
            nonlocal status_msg_id, last_status_time
            now = asyncio.get_event_loop().time()
            if status_msg_id is not None and now - last_status_time < 0.6:
                return
            last_status_time = now
            try:
                if status_msg_id is None:
                    resp = await tg_post(
                        client,
                        "sendMessage",
                        json={
                            "chat_id": chat_id,
                            "text": f"🤖 <b>Knowly:</b>\n⏳ <i>{status_text}</i>",
                            "parse_mode": "HTML",
                        },
                    )
                    if isinstance(resp, dict) and resp.get("ok"):
                        status_msg_id = resp.get("result", {}).get("message_id")
                else:
                    await tg_post(
                        client,
                        "editMessageText",
                        json={
                            "chat_id": chat_id,
                            "message_id": status_msg_id,
                            "text": f"🤖 <b>Knowly:</b>\n⏳ <i>{status_text}</i>",
                            "parse_mode": "HTML",
                        },
                    )
            except Exception:
                pass

        # Send immediate acknowledgment so the user never sees silence
        await _on_status_update("Принято в работу! Анализирую задачу...")

        stop_typing = asyncio.Event()

        async def _typing_loop():
            try:
                while not stop_typing.is_set():
                    await tg_post(
                        client, "sendChatAction", json={"chat_id": chat_id, "action": "typing"}
                    )
                    try:
                        await asyncio.wait_for(stop_typing.wait(), timeout=4.0)
                    except asyncio.TimeoutError:
                        pass
            except Exception:
                pass

        try:
            typing_task = asyncio.create_task(_typing_loop())
            try:
                res = await process_user_request(
                    text=text, user_id=user_id, on_status=_on_status_update
                )
            finally:
                stop_typing.set()
                typing_task.cancel()

            if status_msg_id:
                try:
                    await tg_post(
                        client,
                        "deleteMessage",
                        json={"chat_id": chat_id, "message_id": status_msg_id},
                    )
                except Exception:
                    pass

            # Check if there is a photo attachment
            if res.photo_bytes:
                await tg_post(
                    client, "sendChatAction", json={"chat_id": chat_id, "action": "upload_photo"}
                )
                await send_smart_photo(
                    client,
                    chat_id,
                    res.photo_bytes,
                    filename=res.photo_filename or "diagram.png",
                    caption=res.text,
                    reply_markup=res.reply_markup,
                )
                return

            # Check if there is a raw file attachment (.mp4, .xlsx, .pptx, .pdf)
            if res.file_bytes and res.filename:
                is_video = (res.format == "mp4") or res.filename.lower().endswith(".mp4")
                is_html = bool((res.metadata or {}).get("parse_mode") == "HTML")
                if is_video:
                    await tg_post(
                        client,
                        "sendChatAction",
                        json={"chat_id": chat_id, "action": "upload_video"},
                    )
                    meta = res.metadata or {}
                    caption = res.text if (res.text and len(res.text) <= 900) else ""
                    if res.text and not caption:
                        await send_smart_message(client, chat_id, res.text, already_html=is_html)
                    await send_smart_video(
                        client,
                        chat_id,
                        res.file_bytes,
                        filename=res.filename,
                        caption=caption or f"🎬 {res.filename}",
                        width=meta.get("width"),
                        height=meta.get("height"),
                        duration=meta.get("duration_sec"),
                        reply_markup=res.reply_markup,
                        already_html=is_html,
                    )
                    return

                # First send the textual explanation
                if res.text:
                    await send_smart_message(client, chat_id, res.text, already_html=is_html)
                await tg_post(
                    client,
                    "sendChatAction",
                    json={"chat_id": chat_id, "action": "upload_document"},
                )
                await send_smart_document(
                    client,
                    chat_id,
                    res.file_bytes,
                    filename=res.filename,
                    caption=f"📎 {res.filename}",
                    reply_markup=res.reply_markup,
                )
                return

            # Otherwise send text response
            send_to_chat = (res.metadata or {}).get("send_to_chat")
            if (
                isinstance(send_to_chat, dict)
                and send_to_chat.get("chat_id")
                and send_to_chat.get("text")
            ):
                target_cid = str(send_to_chat["chat_id"])
                await tg_post(
                    client,
                    "sendMessage",
                    json={
                        "chat_id": int(target_cid)
                        if target_cid.lstrip("-").isdigit()
                        else target_cid,
                        "text": str(send_to_chat["text"]),
                    },
                )
            is_html = bool((res.metadata or {}).get("parse_mode") == "HTML")
            await send_smart_message(
                client, chat_id, res.text, reply_markup=res.reply_markup, already_html=is_html
            )

        except Exception as exc:
            logger.exception("Error processing request from %s: %s", user_id, exc)
            await send_smart_message(
                client,
                chat_id,
                f"⚠️ Произошла ошибка при обработке: {exc}\nПопробуйте переформулировать запрос.",
            )

    # 2. Handle Callback Query (Buttons)
    elif "callback_query" in update:
        cq = update["callback_query"]
        cq_id = cq["id"]
        chat_id = cq["message"]["chat"]["id"]
        user_id = str(chat_id)
        data = cq.get("data", "")
        logger.info("[CALLBACK from %s]: %s", user_id, data)

        # Acknowledge button click
        await tg_post(client, "answerCallbackQuery", json={"callback_query_id": cq_id})

        if data.startswith(("chats:", "chatdraft:")):

            async def _send_to_target_chat(target_cid: str, reply_txt: str) -> None:
                parsed_cid = int(target_cid) if target_cid.lstrip("-").isdigit() else target_cid
                await tg_post(
                    client, "sendMessage", json={"chat_id": parsed_cid, "text": reply_txt}
                )

            ctrl = await handle_chat_control_callback(
                user_id, data, send_to_chat=_send_to_target_chat
            )
            if ctrl:
                await send_smart_message(
                    client,
                    chat_id,
                    ctrl["text"],
                    reply_markup=ctrl.get("reply_markup"),
                    already_html=bool(ctrl.get("already_html", True)),
                )
            return

        # Quick starter buttons
        if data == "quick:physics":
            prompt = "Помоги решить задачу по физике: камень брошен горизонтально со скоростью 10 м/с с высоты 20 м"
            res = await process_user_request(text=prompt, user_id=user_id)
            await send_smart_message(client, chat_id, res.text, reply_markup=res.reply_markup)
            return

        if data == "quick:graph":
            prompt = "Нарисуй график затухающих колебаний"
            res = await process_user_request(text=prompt, user_id=user_id)
            if res.photo_bytes:
                await send_smart_photo(
                    client,
                    chat_id,
                    res.photo_bytes,
                    filename=res.photo_filename,
                    caption=res.text,
                    reply_markup=res.reply_markup,
                )
            else:
                await send_smart_message(client, chat_id, res.text, reply_markup=res.reply_markup)
            return

        if data == "quick:mcda":
            prompt = "сравни варианты: Python, Rust, Go"
            res = await process_user_request(text=prompt, user_id=user_id)
            if res.text:
                await send_smart_message(client, chat_id, res.text)
            if res.file_bytes and res.filename:
                await send_smart_document(
                    client,
                    chat_id,
                    res.file_bytes,
                    filename=res.filename,
                    caption=f"📎 {res.filename}",
                    reply_markup=res.reply_markup,
                )
            return

        if data == "quick:pptx":
            prompt = "Сделай конспект по теме фотосинтез в pptx"
            res = await process_user_request(text=prompt, user_id=user_id)
            if res.text:
                await send_smart_message(client, chat_id, res.text)
            if res.file_bytes and res.filename:
                await send_smart_document(
                    client,
                    chat_id,
                    res.file_bytes,
                    filename=res.filename,
                    caption=f"📎 {res.filename}",
                    reply_markup=res.reply_markup,
                )
            return

        if data == "quick:pack":
            topic = "Закон сохранения энергии"
            await tg_post(
                client, "sendChatAction", json={"chat_id": chat_id, "action": "upload_document"}
            )
            await send_smart_message(
                client,
                chat_id,
                f"📦 <i>Генерирую полный учебный комплект по теме «{topic}» (PPTX, PDF, HTML, XLSX, 300 DPI постер)...</i>",
            )
            from app.study_pack import build_study_pack_bundle

            pack_res = await build_study_pack_bundle(topic=topic, user_id=user_id)
            await send_smart_document(
                client,
                chat_id,
                pack_res.zip_bytes,
                filename=pack_res.zip_filename,
                caption=pack_res.summary_text,
            )
            return

        if data == "quick:plugins":
            from app.universal_plugins import global_plugin_registry

            plugins_text = global_plugin_registry.format_plugins_dashboard()
            kb = global_plugin_registry.get_plugins_inline_keyboard()
            await send_smart_message(client, chat_id, plugins_text, reply_markup=kb)
            return

        if data.startswith("plugin:"):
            p_name = data.split(":", 1)[1]
            from app.universal_plugins import global_plugin_registry

            card_text, card_kb = global_plugin_registry.get_plugin_card(p_name)
            await send_smart_message(client, chat_id, card_text, reply_markup=card_kb)
            return

        if data == "quick:add_mcp_help":
            help_text = (
                "🔌 <b>Как подключить любой внешний сервис или MCP-сервер:</b>\n\n"
                "1. <b>Удалённый MCP-сервер (SSE/HTTP):</b>\n"
                "   <code>/add_mcp &lt;имя&gt; &lt;sse_url&gt;</code>\n"
                "   <i>Пример:</i> <code>/add_mcp weather http://localhost:8000/sse</code>\n\n"
                "2. <b>Кастомный Webhook (Zapier, Make, Slack, Discord, n8n):</b>\n"
                "   <code>/add_webhook &lt;имя&gt; &lt;url&gt; [POST|GET]</code>\n"
                "   <i>Пример:</i> <code>/add_webhook zapier https://hooks.zapier.com/hooks/catch/123/abc POST</code>\n\n"
                "3. <b>Конфигурационный файл (автозагрузка при старте):</b>\n"
                "   Запишите параметры в <code>config/mcp_servers.json</code>."
            )
            back_kb = {
                "inline_keyboard": [
                    [{"text": "◀️ Назад ко всем плагинам", "callback_data": "quick:plugins"}]
                ]
            }
            await send_smart_message(client, chat_id, help_text, reply_markup=back_kb)
            return

        if data.startswith("testtool:"):
            tool_to_test = data.split(":", 1)[1]
            from app.universal_plugins import global_plugin_registry

            await send_smart_message(
                client, chat_id, f"🚀 <i>Выполняю тестовый запуск инструмента {tool_to_test}...</i>"
            )
            call_res = await global_plugin_registry.execute_tool(tool_to_test, {})
            out_text = "".join(c.get("text", "") for c in call_res.content)
            status_emoji = "⚠️" if call_res.is_error else "✅"
            await send_smart_message(
                client,
                chat_id,
                f"{status_emoji} <b>Результат {tool_to_test}:</b>\n\n{out_text}",
            )
            return
        if data == "k:soc:hint":
            res = await process_user_request(text="подскажи пожалуйста", user_id=user_id)
            await send_smart_message(client, chat_id, res.text, reply_markup=res.reply_markup)
            return

        if data == "k:soc:escape":
            res = await process_user_request(text="покажи полное решение", user_id=user_id)
            await send_smart_message(client, chat_id, res.text, reply_markup=res.reply_markup)
            return

        if data == "k:soc:cancel":
            res = await process_user_request(text="закончи разбор задачи", user_id=user_id)
            await send_smart_message(client, chat_id, res.text, reply_markup=res.reply_markup)
            return

        # Save study notes
        if data == "k:sn:save":
            await send_smart_message(
                client, chat_id, "✅ Материал и конспект успешно сохранены в ваши учебные наборы!"
            )
            return

        # Interactive Flashcards Repeat
        if data.startswith("k:fc:") or data.startswith("fc:"):
            action = data.removeprefix("k:")
            parts = action.split(":")
            if len(parts) >= 3:
                kind = parts[1]
                doc_id = parts[2]
                with db() as c:
                    row = c.execute(
                        "SELECT name, preview FROM documents WHERE id=?", (doc_id,)
                    ).fetchone()
                if row:
                    meta = json.loads(row["preview"]) if row["preview"] else {}
                    cards = meta.get("cards", [])
                    total = len(cards)
                    if cards:
                        if kind == "done":
                            done_text = f"🎉 **Отлично!**\nВы повторили все {total} карточек по теме «{row['name']}».\nМатериал усвоен!"
                            done_kb = {
                                "inline_keyboard": [
                                    [
                                        {
                                            "text": "🔄 Начать сначала",
                                            "callback_data": f"k:fc:q:{doc_id}:0",
                                        }
                                    ]
                                ]
                            }
                            await send_smart_message(
                                client, chat_id, done_text, reply_markup=done_kb
                            )
                            return
                        idx = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
                        idx = max(0, min(idx, total - 1))
                        card = cards[idx]
                        if kind == "q":
                            q_text = f"🗂 **Карточка {idx + 1} из {total}**\n\n❓ **Вопрос:**\n{card['q']}"
                            q_kb = {
                                "inline_keyboard": [
                                    [
                                        {
                                            "text": "👀 Показать ответ",
                                            "callback_data": f"k:fc:a:{doc_id}:{idx}",
                                        }
                                    ],
                                    [
                                        {
                                            "text": "✕ Закончить",
                                            "callback_data": f"k:fc:done:{doc_id}",
                                        }
                                    ],
                                ]
                            }
                            await send_smart_message(client, chat_id, q_text, reply_markup=q_kb)
                            return
                        if kind == "a":
                            a_text = f"🗂 **Карточка {idx + 1} из {total}**\n\n❓ **Вопрос:**\n{card['q']}\n\n💡 **Ответ:**\n{card['a']}"
                            if idx + 1 < total:
                                rows = [
                                    [
                                        {
                                            "text": "🟢 Запомнил (Далее)",
                                            "callback_data": f"k:fc:q:{doc_id}:{idx + 1}",
                                        },
                                        {
                                            "text": "🔴 Повторить",
                                            "callback_data": f"k:fc:q:{doc_id}:{idx}",
                                        },
                                    ],
                                    [
                                        {
                                            "text": "✕ Закончить",
                                            "callback_data": f"k:fc:done:{doc_id}",
                                        }
                                    ],
                                ]
                            else:
                                rows = [
                                    [
                                        {
                                            "text": "🎉 Завершить повторение",
                                            "callback_data": f"k:fc:done:{doc_id}",
                                        }
                                    ]
                                ]
                            await send_smart_message(
                                client, chat_id, a_text, reply_markup={"inline_keyboard": rows}
                            )
                            return

        if data in ("clarify_cancel", "video_intake_cancel"):
            from app.video_agent.intake import clear_intake_session

            clear_intake_session(user_id)
            consume_pending_clarification(user_id)
            await send_smart_message(
                client, chat_id, "👌 Хорошо, отменил. Напиши новый вопрос или тему."
            )
            return

        if data == "video_intake_approve":
            await tg_post(
                client, "sendChatAction", json={"chat_id": chat_id, "action": "upload_video"}
            )
            st_msg_id = None
            last_st_text = ""
            last_st_ts = 0.0
            try:
                st_resp = await tg_post(
                    client,
                    "sendMessage",
                    json={
                        "chat_id": chat_id,
                        "text": "🤖 <b>Knowly:</b>\n⏳ <i>Запускаю генерацию Product Launch видео...</i>",
                        "parse_mode": "HTML",
                    },
                )
                if isinstance(st_resp, dict) and st_resp.get("ok"):
                    st_msg_id = st_resp.get("result", {}).get("message_id")
            except Exception:
                pass

            async def _on_approve_status(status_text: str) -> None:
                nonlocal last_st_text, last_st_ts
                if not st_msg_id or not status_text:
                    return
                now = time.monotonic()
                if status_text == last_st_text or (now - last_st_ts < 1.2):
                    return
                last_st_text = status_text
                last_st_ts = now
                try:
                    await tg_post(
                        client,
                        "editMessageText",
                        json={
                            "chat_id": chat_id,
                            "message_id": st_msg_id,
                            "text": f"🤖 <b>Knowly:</b>\n⏳ <i>{html.escape(status_text)}</i>",
                            "parse_mode": "HTML",
                        },
                    )
                except Exception:
                    pass

            try:
                res = await process_user_request(
                    text="да, запускай", user_id=user_id, on_status=_on_approve_status
                )
            finally:
                if st_msg_id:
                    try:
                        await tg_post(
                            client,
                            "deleteMessage",
                            json={"chat_id": chat_id, "message_id": st_msg_id},
                        )
                    except Exception:
                        pass

            is_html = bool((res.metadata or {}).get("parse_mode") == "HTML")
            if res.file_bytes and res.filename:
                meta = res.metadata or {}
                await send_smart_video(
                    client,
                    chat_id,
                    res.file_bytes,
                    filename=res.filename,
                    caption=res.text or f"🎬 {res.filename}",
                    width=meta.get("width"),
                    height=meta.get("height"),
                    duration=meta.get("duration_sec"),
                    reply_markup=res.reply_markup,
                    already_html=is_html,
                )
            elif res.text:
                await send_smart_message(
                    client, chat_id, res.text, reply_markup=res.reply_markup, already_html=is_html
                )
            return

        if data == "video_edit_scenes":
            from app.video_agent.intake import format_rendered_scenes_menu, get_last_rendered_video

            last_render = get_last_rendered_video(user_id)
            if last_render and last_render.get("scenes"):
                await send_smart_message(
                    client,
                    chat_id,
                    format_rendered_scenes_menu(last_render),
                    already_html=True,
                )
            else:
                await send_smart_message(
                    client,
                    chat_id,
                    "🎬 Не нашёл недавно сгенерированный ролик для правки. Напиши идею — и сделаю новый!",
                )
            return

        if data.startswith(("k:cq:", "chat_quick:")):
            action_key = data.split(":")[-1]
            from app.brain_orchestrator import resolve_chat_quick_prompt

            prompt, resolved_topic = resolve_chat_quick_prompt(user_id, action_key)
            if not prompt:
                await send_smart_message(
                    client,
                    chat_id,
                    "📝 Не нашёл активную тему в диалоге. Напиши тему текстом — и я сразу выполню действие!",
                )
                return

            action_kind = (
                "upload_photo"
                if action_key == "visual"
                else (
                    "upload_video"
                    if action_key == "genvideo"
                    else ("upload_document" if action_key in ("pdf", "pptx") else "typing")
                )
            )
            await tg_post(
                client, "sendChatAction", json={"chat_id": chat_id, "action": action_kind}
            )
            st_msg_id = None
            try:
                st_resp = await tg_post(
                    client,
                    "sendMessage",
                    json={
                        "chat_id": chat_id,
                        "text": f"🤖 <b>Knowly:</b>\n⏳ <i>Готовлю материал по теме «{resolved_topic}»...</i>",
                        "parse_mode": "HTML",
                    },
                )
                if isinstance(st_resp, dict) and st_resp.get("ok"):
                    st_msg_id = st_resp.get("result", {}).get("message_id")
            except Exception:
                pass

            async def _on_cq_status(status_text: str) -> None:
                if not st_msg_id:
                    return
                try:
                    await tg_post(
                        client,
                        "editMessageText",
                        json={
                            "chat_id": chat_id,
                            "message_id": st_msg_id,
                            "text": f"🤖 <b>Knowly:</b>\n⏳ <i>{status_text}</i>",
                            "parse_mode": "HTML",
                        },
                    )
                except Exception:
                    pass

            res = await process_user_request(text=prompt, user_id=user_id, on_status=_on_cq_status)
            if st_msg_id:
                try:
                    await tg_post(
                        client,
                        "deleteMessage",
                        json={"chat_id": chat_id, "message_id": st_msg_id},
                    )
                except Exception:
                    pass

            if res.photo_bytes:
                await send_smart_photo(
                    client,
                    chat_id,
                    res.photo_bytes,
                    filename=res.photo_filename or "diagram.png",
                    caption=res.text,
                    reply_markup=res.reply_markup,
                )
            elif res.file_bytes and res.filename:
                is_video = (res.format == "mp4") or res.filename.lower().endswith(".mp4")
                is_html = bool((res.metadata or {}).get("parse_mode") == "HTML")
                if is_video:
                    meta = res.metadata or {}
                    caption = res.text if (res.text and len(res.text) <= 900) else ""
                    if res.text and not caption:
                        await send_smart_message(client, chat_id, res.text, already_html=is_html)
                    await send_smart_video(
                        client,
                        chat_id,
                        res.file_bytes,
                        filename=res.filename,
                        caption=caption or f"🎬 {res.filename}",
                        width=meta.get("width"),
                        height=meta.get("height"),
                        duration=meta.get("duration_sec"),
                        reply_markup=res.reply_markup,
                        already_html=is_html,
                    )
                else:
                    if res.text:
                        await send_smart_message(client, chat_id, res.text, already_html=is_html)
                    await send_smart_document(
                        client,
                        chat_id,
                        res.file_bytes,
                        filename=res.filename,
                        caption=f"📎 {res.filename}",
                        reply_markup=res.reply_markup,
                    )
            else:
                is_html = bool((res.metadata or {}).get("parse_mode") == "HTML")
                await send_smart_message(
                    client, chat_id, res.text, reply_markup=res.reply_markup, already_html=is_html
                )
            return

        if data.startswith("clarify_doc:"):
            mode_key = data.split(":", 1)[1]
            prompts_map = {
                "pdf": "Сделай конспект по этому загруженному файлу в формате pdf",
                "pptx": "Сделай презентацию по этому загруженному файлу в формате pptx",
                "explain": "Кратко объясни главные идеи и тезисы из загруженного файла",
            }
            prompt = prompts_map.get(mode_key, prompts_map["explain"])
            await tg_post(
                client,
                "sendChatAction",
                json={
                    "chat_id": chat_id,
                    "action": "upload_document" if mode_key in ("pdf", "pptx") else "typing",
                },
            )
            res = await process_user_request(text=prompt, user_id=user_id)
            if res.text:
                await send_smart_message(
                    client,
                    chat_id,
                    res.text,
                    reply_markup=None if res.file_bytes else res.reply_markup,
                )
            if res.file_bytes and res.filename:
                await send_smart_document(
                    client,
                    chat_id,
                    res.file_bytes,
                    filename=res.filename,
                    caption=f"📎 {res.filename}",
                    reply_markup=res.reply_markup,
                )
            return

        # Proposal confirmations (Human-in-the-Loop)
        if data.startswith("k:prop:apply:") or data.startswith("k:task:create:"):
            prop_id = data.split(":")[-1]
            try:
                with db() as c:
                    apply_result = apply_staged_proposal(c, user_id, prop_id)
                if apply_result and apply_result.get("text"):
                    await send_smart_message(client, chat_id, apply_result["text"])
                else:
                    await send_smart_message(
                        client, chat_id, "ℹ️ Действие уже было подтверждено ранее или устарело."
                    )
            except Exception as exc:
                logger.exception("Error applying proposal %s: %s", prop_id, exc)
                await send_smart_message(client, chat_id, f"⚠️ Ошибка подтверждения: {exc}")
            return

        if data.startswith("k:prop:reject:"):
            prop_id = data.split(":")[-1]
            with db(write=True) as c:
                reject_result = reject_staged_proposal(c, user_id, prop_id)
            if reject_result and reject_result.get("text"):
                await send_smart_message(client, chat_id, reject_result["text"])
            else:
                await send_smart_message(
                    client, chat_id, "ℹ️ Предложение уже было обработано ранее или устарело."
                )
            return


async def main():
    logger.info("==================================================")
    logger.info("🚀 Knowly Telegram Bot Runner запущен!")
    logger.info("🤖 Бот: @knowlytesting_bot")
    logger.info("==================================================")

    async with httpx.AsyncClient(timeout=httpx.Timeout(35.0, connect=10.0)) as client:
        # Check bot identity
        me_res = await tg_post(client, "getMe")
        if not me_res.get("ok"):
            logger.error("Не удалось подключиться к Telegram: %s", me_res)
            return
        bot_info = me_res["result"]
        logger.info("Авторизован как @%s (%s)", bot_info["username"], bot_info["first_name"])

        # Clear any lingering webhook
        await tg_post(client, "deleteWebhook", json={"drop_pending_updates": False})

        offset = 0
        logger.info("Ожидание входящих сообщений в Telegram (Long Polling)...")

        while True:
            try:
                resp = await client.get(
                    f"{TELEGRAM_API}/getUpdates",
                    params={
                        "offset": offset,
                        "timeout": 20,
                        "allowed_updates": [
                            "message",
                            "callback_query",
                            "my_chat_member",
                            "business_message",
                        ],
                    },
                )
                if resp.status_code != 200:
                    logger.warning("getUpdates status %d: %s", resp.status_code, resp.text)
                    await asyncio.sleep(2)
                    continue

                data = resp.json()
                if not data.get("ok"):
                    logger.warning("getUpdates not ok: %s", data)
                    await asyncio.sleep(2)
                    continue

                updates = data.get("result", [])
                for upd in updates:
                    offset = max(offset, upd["update_id"] + 1)
                    asyncio.create_task(handle_update(client, upd))

            except asyncio.CancelledError:
                logger.info("Остановка бота...")
                break
            except Exception as exc:
                logger.error("Ошибка в цикле long-polling: %s", exc)
                await asyncio.sleep(2)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Бот остановлен пользователем.")
