"""Best-effort typing status for authorized private Telegram work."""

import asyncio
import json
import os
import time

from app.db import db
from app.runtime import deployment_mode
from app.security import decrypt

_last = {}


def enabled():
    return (
        os.getenv("KNOWLY_TELEGRAM_TYPING", "1") != "0"
        and deployment_mode() != "local"
        and os.getenv("KNOWLY_OFFLINE") != "1"
    )


def recipient(user, source, channel):
    with db() as c:
        row = c.execute(
            "SELECT s.channels,o.agent_channels,o.enabled,r.mode AS user_mode,k.ciphertext FROM sources s JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id JOIN source_secrets k ON k.source_id=s.id AND k.user_id=s.user_id LEFT JOIN runtime_preferences r ON r.user_id=s.user_id WHERE s.id=? AND s.user_id=? AND s.platform='telegram'",
            (source, user),
        ).fetchone()
    if (
        not row
        or not row["enabled"]
        or row["user_mode"] == "local"
        or channel not in json.loads(row["channels"])
        or channel not in json.loads(row["agent_channels"])
    ):
        return None
    return json.loads(decrypt(row["ciphertext"]))


async def send_typing(user, source, channel):
    if not enabled():
        return {"status": "disabled"}
    key = (user, source, channel)
    now = time.monotonic()
    if now - _last.get(key, 0) < 3:
        return {"status": "throttled"}
    _last[key] = now
    if len(_last) > 256:
        _last.pop(next(iter(_last)))
    try:
        credentials = await asyncio.to_thread(recipient, user, source, channel)
        if not credentials:
            return {"status": "discarded"}
        from app.connectors import request_json
        from app.outbound import outgoing, output_guard

        with output_guard(lambda: recipient(user, source, channel) == credentials):
            async with outgoing(
                {"user_id": user, "platform": "telegram"}, channel, category="typing"
            ):
                await request_json(
                    "POST",
                    f"https://api.telegram.org/bot{credentials['bot_token']}/sendChatAction",
                    json={"chat_id": channel, "action": "typing"},
                    timeout=2.5,
                    _outbound=True,
                )
        return {"status": "sent"}
    except Exception:
        return {"status": "unavailable"}


def active_chats():
    with db() as c:
        message_id = (
            "j.payload::jsonb->>'message_id'"
            if c.postgres
            else "json_extract(j.payload,'$.message_id')"
        )
        chats = [
            dict(row)
            for row in c.execute(
                "SELECT DISTINCT j.user_id,m.source_id,d.channel_id FROM jobs j JOIN messages m ON m.id="
                + message_id
                + " AND m.user_id=j.user_id JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id JOIN sources s ON s.id=m.source_id AND s.user_id=m.user_id WHERE s.platform='telegram' AND d.mode='agent' AND j.kind IN ('chat','attachment','voice_transcribe') AND ((j.status='running' AND j.lease_until>?) OR (j.status='pending' AND j.available_at<=?)) LIMIT 20",
                (time.time(), time.time()),
            ).fetchall()
        ]
        source_id = (
            "j.payload::jsonb->>'source_id'"
            if c.postgres
            else "json_extract(j.payload,'$.source_id')"
        )
        channel_id = (
            "j.payload::jsonb->>'channel_id'"
            if c.postgres
            else "json_extract(j.payload,'$.channel_id')"
        )
        chats.extend(
            dict(row)
            for row in c.execute(
                "SELECT DISTINCT j.user_id,"
                + source_id
                + " AS source_id,"
                + channel_id
                + " AS channel_id FROM jobs j JOIN sources s ON s.id="
                + source_id
                + " AND s.user_id=j.user_id WHERE s.platform='telegram' AND j.kind='study' AND ((j.status='running' AND j.lease_until>?) OR (j.status='pending' AND j.available_at<=?)) LIMIT 20",
                (time.time(), time.time()),
            ).fetchall()
        )
        return list(
            {
                (chat["user_id"], chat["source_id"], chat["channel_id"]): chat for chat in chats
            }.values()
        )[:20]


async def refresh_typing():
    if not enabled():
        return
    chats = await asyncio.to_thread(active_chats)
    semaphore = asyncio.Semaphore(4)

    async def pulse(chat):
        async with semaphore:
            await send_typing(chat["user_id"], chat["source_id"], chat["channel_id"])

    await asyncio.gather(*(pulse(chat) for chat in chats))


async def typing_loop():
    while True:
        started = time.monotonic()
        try:
            await refresh_typing()
        except Exception:
            pass  # Cosmetic status must not stop processing/retries during an outage.
        await asyncio.sleep(max(0.2, 4 - (time.monotonic() - started)))
