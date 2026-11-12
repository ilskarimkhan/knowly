"""Private Telegram voice input with explicit cloud consent and bounded work."""

import hashlib
import json
import re
import time
from datetime import datetime, timezone
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.blocking import run
from app.db import db, revision
from app.provenance import allowed, origins_for
from app.security import decrypt, encrypt, scrub
from app.service import enqueue
from app.telegram_navigation import access

MAX_AUDIO = 10 * 1024 * 1024
MAX_SECONDS = 180
PLACEHOLDER = "Голосовое сообщение обрабатывается."


def document_search_query(text):
    """Recognize only a direct, single-line spoken request for the user's materials."""
    if not isinstance(text, str) or "\n" in text or "\r" in text:
        return None
    match = re.fullmatch(
        r"\s*(?:найди|найдите|поищи|поищите)\s+(?:пожалуйста\s+)?"
        r"(?:в\s+моих\s+(?:материалах|документах)|по\s+моим\s+(?:материалам|документам))"
        r"[\s,:]+(.+?)\s*",
        text,
        re.IGNORECASE,
    )
    return match.group(1).strip() if match and match.group(1).strip() else None


def parse(payload):
    """Return only a new private voice note addressed to the chat owner."""
    update = payload.get("update_id")
    message = payload.get("message")
    if not isinstance(message, dict) or "voice" not in message:
        return None
    voice, chat, sender = message.get("voice"), message.get("chat"), message.get("from")
    if not all(isinstance(item, dict) for item in (voice, chat, sender)):
        return None
    chat_id, sender_id, message_id, date = (
        chat.get("id"),
        sender.get("id"),
        message.get("message_id"),
        message.get("date"),
    )
    if (
        type(update) is not int
        or not 0 <= update <= 2**52
        or type(chat_id) is not int
        or not 0 < chat_id <= 2**52
        or type(sender_id) is not int
        or sender_id != chat_id
        or sender.get("is_bot") is True
        or chat.get("type") != "private"
        or type(message_id) is not int
        or message_id <= 0
        or type(date) is not int
        or not 0 < date <= 2**32
        or any(key in message for key in ("document", "photo", "video", "audio"))
    ):
        return None
    file_id, duration, size = voice.get("file_id"), voice.get("duration"), voice.get("file_size")
    if not isinstance(file_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,512}", file_id):
        return None
    if (
        type(duration) is not int
        or duration < 0
        or (size is not None and (type(size) is not int or size < 0))
    ):
        return None
    caption = message.get("caption", "")
    if not isinstance(caption, str) or len(caption) > 1024:
        return None
    return {
        "caption": caption.strip(),
        "event_id": str(update),
        "external_id": str(message_id),
        "channel": str(chat_id),
        "occurred_at": datetime.fromtimestamp(date, timezone.utc).isoformat(),
        "file_id": file_id,
        "too_large": duration > MAX_SECONDS or (size is not None and size > MAX_AUDIO),
    }


def accept(source, event):
    user, source_id, channel = source["user_id"], source["id"], event["channel"]
    with db(write=True) as c:
        current_revision = revision(c, user)
        if not access(c, user, source_id, channel):
            return {"status": "discarded"}
        if event["too_large"]:
            enqueue(
                c,
                user,
                "reply",
                {
                    "source_id": source_id,
                    "channel_id": channel,
                    "text": "Голосовое слишком длинное или большое. Отправьте запись до 3 минут и 10 МиБ.",
                },
                "voice-limit:" + source_id + ":" + event["event_id"],
            )
            return {"status": "too_large"}
        secret = c.execute(
            "SELECT ciphertext FROM source_secrets WHERE source_id=? AND user_id=?",
            (source_id, user),
        ).fetchone()
        if not secret:
            return {"status": "discarded"}
        ident = str(uuid4())
        c.execute(
            "INSERT INTO messages VALUES(?,?,?,?,?) ON CONFLICT(source_id,event_id) DO NOTHING",
            (ident, user, source_id, event["event_id"], PLACEHOLDER),
        )
        saved = c.execute(
            "SELECT id FROM messages WHERE source_id=? AND event_id=?",
            (source_id, event["event_id"]),
        ).fetchone()["id"]
        if saved != ident:
            return {"id": saved, "status": "duplicate"}
        c.execute(
            "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
            (ident, user, channel, event["external_id"], event["occurred_at"], "agent"),
        )
        grant = c.execute(
            "SELECT expires_at FROM cloud_grants WHERE user_id=? AND provider='groq' AND purpose='voice_stt' AND expires_at>?",
            (user, time.time()),
        ).fetchone()
        payload = {
            "message_id": ident,
            "source_id": source_id,
            "channel_id": channel,
            "file_cipher": encrypt(event["file_id"]),
            "caption_cipher": encrypt(event["caption"]) if event["caption"] else None,
            "secret_hash": hashlib.sha256(secret["ciphertext"].encode()).hexdigest(),
            "provider": "groq" if grant else "local",
            "grant_expires": grant["expires_at"] if grant else None,
            "state_revision": current_revision,
            "requested_at": time.time(),
        }
        job_id = enqueue(c, user, "voice_transcribe", payload, "voice:" + ident)
        from app.telegram_activity import enabled

        if enabled():
            enqueue(
                c,
                user,
                "telegram_typing",
                {"source_id": source_id, "channel_id": channel},
                "typing:" + ident,
            )
        return {"id": ident, "status": "accepted", "job_id": job_id}


def _current(c, user, payload, job):
    if not 0 <= time.time() - payload["requested_at"] < 900:
        return None
    row = c.execute(
        "SELECT m.text,d.mode,k.ciphertext FROM messages m JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id JOIN source_secrets k ON k.source_id=m.source_id AND k.user_id=m.user_id WHERE m.id=? AND m.user_id=? AND m.source_id=? AND d.channel_id=?",
        (payload["message_id"], user, payload["source_id"], payload["channel_id"]),
    ).fetchone()
    lease = c.execute(
        "SELECT 1 FROM jobs WHERE id=? AND user_id=? AND kind='voice_transcribe' AND status='running' AND lease_token=? AND lease_until>?",
        (job["id"], user, job["lease_token"], time.time()),
    ).fetchone()
    state = c.execute("SELECT revision FROM user_state WHERE user_id=?", (user,)).fetchone()
    if payload.get("provider") == "groq":
        grant = c.execute(
            "SELECT expires_at FROM cloud_grants WHERE user_id=? AND provider='groq' AND purpose='voice_stt'",
            (user,),
        ).fetchone()
        if (
            not grant
            or grant["expires_at"] != payload.get("grant_expires")
            or grant["expires_at"] <= time.time()
        ):
            return None
    if (
        not state
        or state["revision"] != payload.get("state_revision")
        or not row
        or row["text"] != PLACEHOLDER
        or row["mode"] != "agent"
        or not lease
        or hashlib.sha256(row["ciphertext"].encode()).hexdigest() != payload["secret_hash"]
        or not access(c, user, payload["source_id"], payload["channel_id"])
        or not allowed(c, user, origins_for(c, user, "message", payload["message_id"]))
    ):
        return None
    return json.loads(decrypt(row["ciphertext"]))


def current(user, payload, job):
    with db(read_only=True) as c:
        return _current(c, user, payload, job)


def discarded(user, payload, job):
    """Report stale work only while this worker still owns a linked private chat."""
    try:
        with db(write=True) as c:
            revision(c, user)
            lease = c.execute(
                "SELECT 1 FROM jobs WHERE id=? AND user_id=? AND kind='voice_transcribe' AND status='running' AND lease_token=? AND lease_until>?",
                (job["id"], user, job["lease_token"], time.time()),
            ).fetchone()
            if lease and access(c, user, payload["source_id"], payload["channel_id"]):
                enqueue(
                    c,
                    user,
                    "reply",
                    {
                        "source_id": payload["source_id"],
                        "channel_id": payload["channel_id"],
                        "text": "Обработка голосового остановлена: настройки или срок разрешения изменились. Проверьте доступ и отправьте запись заново.",
                    },
                    "voice-discarded:" + payload["message_id"],
                )
    except HTTPException:
        pass  # A revoked account or a full notification queue must not revive work.
    return {"status": "discarded"}


def charge(user):
    from app.limits import paired

    with db(write=True) as c:
        revision(c, user)
        paired(c, "voice_stt_calls", user, 30, 300)


def mark_groq_started(user, payload, job, credentials):
    """Persist uncertain delivery before upload, so a crash cannot resend audio."""
    with db(write=True) as c:
        revision(c, user)
        if _current(c, user, payload, job) != credentials:
            return False
        stored = c.execute(
            "SELECT payload FROM jobs WHERE id=? AND user_id=? AND lease_token=? AND status='running'",
            (job["id"], user, job["lease_token"]),
        ).fetchone()
        if not stored or json.loads(stored["payload"]) != payload or payload.get("groq_started"):
            return False
        marked = {**payload, "groq_started": True}
        c.execute(
            "UPDATE jobs SET payload=? WHERE id=? AND user_id=? AND lease_token=? AND status='running'",
            (json.dumps(marked), job["id"], user, job["lease_token"]),
        )
        return True


async def groq_transcribe(user, data, check, mark):
    import os

    from app.http_client import (
        ResponseTooLarge,
        UnexpectedContentEncoding,
        http_client,
        read_bounded,
    )
    from app.runtime import require_cloud_grant

    await run(require_cloud_grant, user, "groq", "voice_stt")
    key = os.getenv("GROQ_API_KEY")
    if not key:
        raise HTTPException(503, {"code": "VOICE_PROVIDER_NOT_CONFIGURED"})
    model = os.getenv("GROQ_STT_MODEL", "whisper-large-v3-turbo")
    if model not in ("whisper-large-v3-turbo", "whisper-large-v3"):
        raise HTTPException(503, {"code": "VOICE_PROVIDER_NOT_CONFIGURED"})
    await run(charge, user)
    await run(require_cloud_grant, user, "groq", "voice_stt")
    if not await run(mark) or not await run(check):
        raise HTTPException(403, {"code": "SOURCE_CONTEXT_CHANGED"})
    try:
        async with http_client() as client:
            async with client.stream(
                "POST",
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers={"Authorization": "Bearer " + key, "Accept-Encoding": "identity"},
                data={"model": model, "response_format": "json", "temperature": "0"},
                files={"file": ("voice.ogg", data, "audio/ogg")},
                timeout=httpx.Timeout(90, connect=10),
            ) as response:
                if response.status_code != 200:
                    raise HTTPException(422, {"code": "VOICE_TRANSCRIPTION_FAILED"})
                raw = await read_bounded(response, 100000)
        value = json.loads(raw)
        text = value.get("text") if isinstance(value, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            raise ValueError()
        return text.strip()
    except (httpx.HTTPError, ResponseTooLarge, UnexpectedContentEncoding, ValueError, TypeError):
        # Do not automatically retry a potentially billable request after ambiguous delivery.
        raise HTTPException(422, {"code": "VOICE_TRANSCRIPTION_FAILED"}) from None


async def process(user, payload, job):
    from app.connectors import download_attachment
    from app.runtime import require_cloud_grant

    if payload.get("provider") == "groq" and payload.get("groq_started") is True:
        raise HTTPException(409, {"code": "VOICE_DELIVERY_UNKNOWN"})
    creds = await run(current, user, payload, job)
    if not creds:
        return await run(discarded, user, payload, job)
    if payload["provider"] == "groq":
        await run(require_cloud_grant, user, "groq", "voice_stt")
    elif payload["provider"] != "local":
        return {"status": "discarded"}
    source = {"id": payload["source_id"], "user_id": user, "platform": "telegram"}
    data = await download_attachment(source, creds, {"file_id": decrypt(payload["file_cipher"])})
    if not 0 < len(data) <= MAX_AUDIO:
        raise HTTPException(415, {"code": "VOICE_UNSUPPORTED"})
    from app.ogg_opus import validate

    await run(validate, data, MAX_SECONDS)
    if await run(current, user, payload, job) != creds:
        return await run(discarded, user, payload, job)
    if payload["provider"] == "groq":
        text = await groq_transcribe(
            user,
            data,
            lambda: current(user, payload, job) == creds,
            lambda: mark_groq_started(user, payload, job, creds),
        )
    else:
        from app.local_media import transcribe

        result = await transcribe(data)
        text = result.get("text") if isinstance(result, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            raise HTTPException(422, {"code": "VOICE_TRANSCRIPTION_FAILED"})
        text = text.strip()
    if payload["provider"] == "groq":
        await run(require_cloud_grant, user, "groq", "voice_stt")
    if payload.get("caption_cipher"):
        text = decrypt(payload["caption_cipher"]) + "\n\n" + text
        if len(text) > 8000:
            raise HTTPException(422, {"code": "VOICE_TRANSCRIPTION_FAILED"})

    def commit():
        with db(write=True) as c:
            revision(c, user)
            if _current(c, user, payload, job) != creds:
                return {"status": "discarded"}
            if payload["provider"] == "groq":
                grant = c.execute(
                    "SELECT 1 FROM cloud_grants WHERE user_id=? AND provider='groq' AND purpose='voice_stt' AND expires_at>?",
                    (user, time.time()),
                ).fetchone()
                if not grant:
                    return {"status": "discarded"}
            c.execute(
                "UPDATE messages SET text=? WHERE id=? AND user_id=? AND text=?",
                (scrub(text), payload["message_id"], user, PLACEHOLDER),
            )
            enqueue(
                c,
                user,
                "chat",
                {"message_id": payload["message_id"], "voice_input": True},
                "message:" + payload["message_id"],
            )
            return {"status": "transcribed"}

    result = await run(commit)
    if result["status"] == "discarded":
        return await run(discarded, user, payload, job)
    return result
