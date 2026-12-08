"""Multimodal attachment extraction for permitted chats (`read_only`, `draft_approve`, `auto_reply`).

Enforces strict opt-in gate before downloading bytes or calling Vision/STT/parsers:
unknown chats are registered as `off`, and `off` chats discard attachments immediately.
"""

from __future__ import annotations

import asyncio
import inspect
import io
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

from app.chat_access_control import (
    ChatIngestionResult,
    aprocess_incoming_chat_message,
    get_chat_permission,
    register_discovered_chat,
)
from app.db import db
from app.pilot_telemetry import record_funnel_event
from app.security import scrub

MAX_CHAT_ATTACHMENT_BYTES = 12 * 1024 * 1024

FetchBytesFn = Callable[[], bytes | Awaitable[bytes]]
ExtractorFn = Callable[..., Any]

_MIME_TO_EXT: dict[str, str] = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "text/plain": "txt",
    "text/markdown": "md",
    "text/vtt": "vtt",
    "application/x-subrip": "srt",
}
_SUPPORTED_DOC_EXTS = frozenset({"pdf", "docx", "pptx", "xlsx", "txt", "md", "vtt", "srt"})


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def check_chat_attachment_permission(
    user_id: str,
    chat_id: str,
    *,
    platform: str = "telegram",
    chat_title: str = "",
    chat_type: str = "group",
    owner_chat_id: str = "",
    c=None,
) -> tuple[bool, dict[str, Any], ChatIngestionResult | None]:
    """Fail-closed access gate run BEFORE downloading or extracting any chat attachment."""
    clean_cid = str(chat_id)
    with db(write=True) if c is None else _noop_ctx(c) as conn:
        perm = get_chat_permission(user_id, clean_cid, platform=platform, c=conn)
        if perm is None:
            new_perm, should_notify = register_discovered_chat(
                user_id,
                clean_cid,
                chat_title=chat_title or clean_cid,
                chat_type=chat_type,
                platform=platform,
                owner_chat_id=owner_chat_id,
                c=conn,
            )
            notif_text, notif_markup = "", None
            if should_notify:
                from app.telegram_chat_controls import format_discovery_notification

                notif_text, notif_markup = format_discovery_notification(new_perm)
            return (
                False,
                new_perm,
                ChatIngestionResult(
                    status="discovered_off",
                    chat_mode="off",
                    permission=new_perm,
                    owner_notification_text=notif_text,
                    owner_notification_markup=notif_markup,
                ),
            )
        if perm["chat_mode"] == "off":
            return (
                False,
                perm,
                ChatIngestionResult(
                    status="ignored_off",
                    chat_mode="off",
                    permission=perm,
                ),
            )
        return True, perm, None


class _noop_ctx:
    def __init__(self, conn):
        self._conn = conn

    def __enter__(self):
        return self._conn

    def __exit__(self, *_exc):
        return False


def _resolve_doc_ext(filename: str, mime_type: str) -> str:
    ext = Path(filename or "").suffix.lstrip(".").lower()
    if not ext and mime_type:
        ext = _MIME_TO_EXT.get(mime_type.split(";")[0].strip().lower(), "")
    return ext


def extract_document_text(content_bytes: bytes, filename: str = "", mime_type: str = "") -> str:
    """Extracts legible text from PDF/DOCX/PPTX/XLSX/TXT/VTT/SRT attachments offline."""
    if not content_bytes:
        return ""
    ext = _resolve_doc_ext(filename, mime_type)
    if ext not in _SUPPORTED_DOC_EXTS:
        # Plain-text fallback when mime starts with text/
        if str(mime_type or "").lower().startswith("text/"):
            return content_bytes.decode("utf-8", errors="ignore").strip()
        return ""

    if ext in ("txt", "md"):
        return content_bytes.decode("utf-8", errors="ignore").strip()

    try:
        from app.documents import parse_bytes

        parsed = parse_bytes(ext, content_bytes)
        text = str((parsed or {}).get("text") or "").strip()
        if text:
            return text
    except Exception:
        pass

    # Clean in-memory fallbacks for minimal/truncated test fixtures
    if ext == "pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(content_bytes))
            return "\n".join((p.extract_text() or "") for p in reader.pages).strip()
        except Exception:
            return ""
    if ext == "docx":
        try:
            from docx import Document

            doc = Document(io.BytesIO(content_bytes))
            return "\n".join(p.text for p in doc.paragraphs if p.text).strip()
        except Exception:
            return ""
    return ""


async def _default_vision_extract(
    raw_bytes: bytes, mime_type: str = "image/jpeg", allow_cloud: bool | None = None
) -> str:
    cloud_ok = (os.getenv("KNOWLY_OFFLINE") != "1") if allow_cloud is None else bool(allow_cloud)
    if not cloud_ok:
        return ""
    from app.ai_router import FreeAIRouter

    data, _meta = await FreeAIRouter().vision_json(
        raw_bytes,
        prompt=(
            "Transcribe all legible homework, tasks, deadlines, schedules, or board/notebook "
            'text verbatim. Return JSON: {"text": "..."}'
        ),
        mime_type=mime_type or "image/jpeg",
    )
    if isinstance(data, dict):
        return str(data.get("text") or "").strip()
    return ""


async def _default_stt_extract(
    raw_bytes: bytes, language: str = "ru", allow_cloud: bool | None = None
) -> str:
    cloud_ok = (os.getenv("KNOWLY_OFFLINE") != "1") if allow_cloud is None else bool(allow_cloud)
    if not cloud_ok:
        return ""
    from app.ai_router import FreeAIRouter

    return str(await FreeAIRouter().speech_to_text(raw_bytes, language=language) or "").strip()


async def aprocess_incoming_chat_attachment(
    *,
    user_id: str,
    chat_id: str,
    attachment_kind: str,
    content_bytes: bytes | None = None,
    fetch_bytes: FetchBytesFn | None = None,
    filename: str = "",
    mime_type: str = "",
    caption: str = "",
    chat_title: str = "",
    chat_type: str = "group",
    platform: str = "telegram",
    sender_name: str = "",
    sender_id: str = "",
    external_message_id: str = "",
    owner_chat_id: str = "",
    allow_cloud: bool | None = None,
    reference_datetime: datetime | None = None,
    tz_name: str = "Asia/Almaty",
    vision_extractor: ExtractorFn | None = None,
    stt_extractor: ExtractorFn | None = None,
    document_extractor: ExtractorFn | None = None,
) -> ChatIngestionResult:
    """Safely gates, extracts text from chat photo/document/voice, and routes through chat pipeline."""
    allowed, perm, early = check_chat_attachment_permission(
        user_id,
        chat_id,
        platform=platform,
        chat_title=chat_title,
        chat_type=chat_type,
        owner_chat_id=owner_chat_id,
    )
    if not allowed and early is not None:
        return early

    raw_bytes = content_bytes
    if raw_bytes is None and fetch_bytes is not None:
        raw_bytes = await _maybe_await(fetch_bytes())
    raw_bytes = raw_bytes or b""
    if len(raw_bytes) > MAX_CHAT_ATTACHMENT_BYTES:
        return ChatIngestionResult(
            status="attachment_too_large",
            chat_mode=perm["chat_mode"],
            permission=perm,
            blocked_reason="max_bytes_exceeded",
        )

    kind = str(attachment_kind or "document").strip().lower()
    extracted = ""
    if raw_bytes:
        if kind == "photo":
            if vision_extractor is not None:
                extracted = str(await _maybe_await(vision_extractor(raw_bytes, mime_type)) or "")
            else:
                extracted = await _default_vision_extract(
                    raw_bytes, mime_type or "image/jpeg", allow_cloud=allow_cloud
                )
            tag = "[Фото]"
        elif kind in ("voice", "audio"):
            if stt_extractor is not None:
                extracted = str(await _maybe_await(stt_extractor(raw_bytes)) or "")
            else:
                extracted = await _default_stt_extract(raw_bytes, allow_cloud=allow_cloud)
            tag = "[Голосовое]"
        else:
            if document_extractor is not None:
                extracted = str(
                    await _maybe_await(document_extractor(raw_bytes, filename, mime_type)) or ""
                )
            else:
                extracted = await asyncio.to_thread(
                    extract_document_text, raw_bytes, filename, mime_type
                )
            label_name = filename.strip() if filename.strip() else "файл"
            tag = f"[Документ: {label_name}]"
    else:
        tag = f"[{kind}]"

    clean_caption = str(caption or "").strip()
    clean_extracted = str(extracted or "").strip()
    parts = [
        p
        for p in (clean_caption, f"{tag} {clean_extracted}".strip() if clean_extracted else "")
        if p
    ]
    combined_text = scrub("\n".join(parts))[:6000].strip()

    if not combined_text:
        return ChatIngestionResult(
            status="attachment_empty",
            chat_mode=perm["chat_mode"],
            permission=perm,
        )

    with db(write=True) as conn:
        record_funnel_event(conn, user_id, "chat_attachments_processed")

    return await aprocess_incoming_chat_message(
        user_id=user_id,
        chat_id=chat_id,
        text=combined_text,
        chat_title=chat_title,
        chat_type=chat_type,
        platform=platform,
        sender_name=sender_name,
        sender_id=sender_id,
        external_message_id=external_message_id,
        owner_chat_id=owner_chat_id,
        allow_cloud=allow_cloud,
        reference_datetime=reference_datetime,
        tz_name=tz_name,
    )


def process_incoming_chat_attachment(**kwargs: Any) -> ChatIngestionResult:
    """Synchronous convenience wrapper around `aprocess_incoming_chat_attachment`."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(aprocess_incoming_chat_attachment(**kwargs))
    raise RuntimeError("Use `await aprocess_incoming_chat_attachment(...)` inside an event loop")


__all__ = [
    "MAX_CHAT_ATTACHMENT_BYTES",
    "aprocess_incoming_chat_attachment",
    "check_chat_attachment_permission",
    "extract_document_text",
    "process_incoming_chat_attachment",
]
