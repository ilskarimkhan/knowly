"""Official Telegram Bot API, WhatsApp Cloud API and Graph channel adapters."""

import asyncio
import hashlib
import hmac
import html
import json
import os
import re
import time
from contextvars import Context
from datetime import datetime, timezone
from urllib.parse import quote

import httpx
from fastapi import HTTPException

from app.db import changed, db, revision
from app.http_client import http_client
from app.models import Message
from app.outbound import context, limited_output, output_guard, preflight, rejected
from app.security import decrypt
from app.service import ingest_message, source_owned


def source_credentials(user, source_id):
    with db() as c:
        row = c.execute(
            "SELECT ciphertext FROM source_secrets WHERE source_id=? AND user_id=?",
            (source_id, user),
        ).fetchone()
    if not row:
        raise HTTPException(503, "Source credentials are not configured")
    return json.loads(decrypt(row["ciphertext"]))


async def request_json(method, url, **kwargs):
    from app.runtime import require_network

    require_network()
    is_output = kwargs.pop("_outbound", False)
    try:
        async with http_client() as client:
            await preflight()
            r = await client.request(method, url, timeout=kwargs.pop("timeout", 20), **kwargs)
        await rejected(r)
        if r.status_code >= 400:
            raise HTTPException(502, "Messenger request failed")
        result = r.json()
        if not isinstance(result, dict):
            raise HTTPException(502, "Messenger returned an invalid response")
        if result.get("ok") is False:
            raise HTTPException(502, "Messenger rejected request")
        if is_output and context() is not None:
            context()["sent"] += 1
        return result
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Messenger unavailable") from None


async def graph_token(credentials):
    return (
        await request_json(
            "POST",
            f"https://login.microsoftonline.com/{quote(credentials['tenant_id'], safe='')}/oauth2/v2.0/token",
            data={
                "client_id": credentials["client_id"],
                "client_secret": credentials["client_secret"],
                "grant_type": "client_credentials",
                "scope": "https://graph.microsoft.com/.default",
            },
        )
    )["access_token"]


async def register(source, credentials, public_base):
    from app.runtime import require_network

    require_network(source["user_id"])
    callback = public_base.rstrip("/") + "/hooks/" + source["platform"] + "/" + source["id"]
    if not public_base.startswith("https://"):
        raise HTTPException(422, "Webhook base must be HTTPS")
    if source["platform"] == "telegram":
        await request_json(
            "POST",
            f"https://api.telegram.org/bot{credentials['bot_token']}/setWebhook",
            json={
                "url": callback,
                "secret_token": credentials["webhook_secret"],
                "allowed_updates": [
                    "callback_query",
                    "message",
                    "edited_message",
                    "channel_post",
                    "edited_channel_post",
                ],
            },
        )
        miniapp_url = public_base.rstrip("/") + "/mini/" + source["id"]
        await configure_telegram_menu(credentials, miniapp_url=miniapp_url)
        return {"status": "registered", "callback": callback, "menu_button": "configured"}
    if source["platform"] == "whatsapp":
        return {
            "status": "manual_setup_required",
            "callback": callback,
            "instructions": "Set callback and verify_token in Meta app; subscribe to messages. Use WhatsApp Business Cloud API.",
        }
    token = await graph_token(credentials)
    registered = []
    # Channel-scoped subscriptions only. No tenant-wide scraping.
    for channel in json.loads(source["channels"]):
        if "/" not in channel:
            raise HTTPException(422, "Teams channel format: team_id/channel_id")
        team, chan = channel.split("/", 1)
        result = await request_json(
            "POST",
            "https://graph.microsoft.com/v1.0/subscriptions",
            headers={"Authorization": "Bearer " + token},
            json={
                "changeType": "created,updated",
                "notificationUrl": callback,
                "resource": f"teams/{quote(team, safe='')}/channels/{quote(chan, safe='')}/messages",
                "expirationDateTime": datetime.fromtimestamp(
                    time.time() + 2700, timezone.utc
                ).isoformat(),
                "clientState": credentials["client_state"],
            },
        )
        with db(write=True) as c:
            expiry = datetime.fromisoformat(
                result["expirationDateTime"].replace("Z", "+00:00")
            ).timestamp()
            c.execute(
                "INSERT INTO subscriptions VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET expires_at=excluded.expires_at",
                (result["id"], source["user_id"], source["id"], expiry),
            )
        registered.append({"id": result["id"], "expires_at": result["expirationDateTime"]})
    return {"status": "registered", "subscriptions": registered, "renew_before_expiry": True}


async def renew_teams(credentials, subscription_id):
    token = await graph_token(credentials)
    return await request_json(
        "PATCH",
        "https://graph.microsoft.com/v1.0/subscriptions/" + quote(subscription_id, safe=""),
        headers={"Authorization": "Bearer " + token},
        json={
            "expirationDateTime": datetime.fromtimestamp(
                time.time() + 2700, timezone.utc
            ).isoformat()
        },
    )


TELEGRAM_COMMANDS = [
    {"command": command, "description": label}
    for command, label in (
        ("menu", "Открыть меню"),
        ("tasks", "Мои задачи"),
        ("today", "План на сегодня"),
        ("week", "План на неделю"),
        ("documents", "Учебные документы"),
        ("calendar", "Ближайшие события календаря"),
        ("review", "Повторение карточек"),
        ("find", "Поиск по разрешённым материалам"),
        ("draft", "Подготовить сообщение"),
        ("draftreply", "Подготовить последний ответ агента"),
        ("cancel", "Отменить черновик"),
        ("settings", "Настройки и разрешения ИИ"),
        ("help", "Помощь"),
    )
]


def validate_telegram_bot_token(token: str) -> str:
    cleaned = (token or "").strip()
    if not re.match(r"^\d+:[A-Za-z0-9_-]{8,}$", cleaned):
        raise HTTPException(
            422,
            "Некорректный формат токена Telegram-бота. Токен должен быть получен у @BotFather и иметь вид '123456789:ABCdef...'",
        )
    return cleaned


async def configure_telegram_menu(credentials, miniapp_url=None):
    await request_json(
        "POST",
        f"https://api.telegram.org/bot{credentials['bot_token']}/setMyCommands",
        json={"commands": TELEGRAM_COMMANDS},
    )
    if miniapp_url:
        await request_json(
            "POST",
            f"https://api.telegram.org/bot{credentials['bot_token']}/setChatMenuButton",
            json={
                "menu_button": {
                    "type": "web_app",
                    "text": "Knowly",
                    "web_app": {"url": miniapp_url},
                }
            },
        )
    return True


@limited_output
async def clear_telegram_buttons(source, credentials, channel, message_id):
    async with http_client() as client:
        await preflight()
        response = await client.post(
            f"https://api.telegram.org/bot{credentials['bot_token']}/editMessageReplyMarkup",
            json={
                "chat_id": channel,
                "message_id": message_id,
                "reply_markup": {"inline_keyboard": []},
            },
            timeout=20,
        )
    await rejected(response)
    if response.status_code in (400, 404):
        return {
            "status": "not_editable"
        }  # Already edited/deleted or outside Telegram's edit window.
    if response.status_code >= 400:
        raise HTTPException(502, "Telegram keyboard update failed")
    return {"status": "cleared"}


@limited_output
async def edit_telegram_message(source, credentials, channel, message_id, text, reply_markup):
    """Edit in place. Only a definitively uneditable message permits a new reply."""
    try:
        async with http_client() as client:
            await preflight()
            response = await client.post(
                f"https://api.telegram.org/bot{credentials['bot_token']}/editMessageText",
                json={
                    "chat_id": channel,
                    "message_id": message_id,
                    "text": text[:3900],
                    "reply_markup": reply_markup,
                },
                timeout=5,
            )
        await rejected(response)
        result = response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Telegram screen update unavailable") from None
    if response.status_code == 400:
        description = str(result.get("description", "")).lower()
        if "message is not modified" in description:
            return {"status": "unchanged"}
        if any(
            value in description
            for value in ("message to edit not found", "message can't be edited")
        ):
            return await send_reply(source, credentials, channel, text, reply_markup=reply_markup)
    if response.status_code >= 400 or result.get("ok") is False:
        raise HTTPException(502, "Telegram screen update failed")
    return {"status": "updated"}


@limited_output
async def send_telegram_voice(source, credentials, channel, audio, *, caption=None, before_send):
    """One guarded Telegram audio delivery; uncertain sends must not be replayed."""
    from app.blocking import run
    from app.http_client import ResponseTooLarge, UnexpectedContentEncoding, read_bounded
    from app.outbound import OutputDiscarded

    if (
        source["platform"] != "telegram"
        or not audio.startswith(b"OggS")
        or len(audio) > 4 * 1024 * 1024
    ):
        raise HTTPException(422, "Invalid Telegram voice output")
    try:
        async with http_client() as client:
            await preflight()
            if not await run(before_send):
                raise OutputDiscarded()
            await preflight()
            async with client.stream(
                "POST",
                f"https://api.telegram.org/bot{credentials['bot_token']}/sendVoice",
                headers={"Accept-Encoding": "identity"},
                data={"chat_id": channel, **({"caption": caption} if caption else {})},
                files={"voice": ("knowly.ogg", audio, "audio/ogg")},
                timeout=30,
            ) as response:
                body = await read_bounded(response, 100_000)
                result_response = httpx.Response(
                    response.status_code, headers=response.headers, content=body
                )
                await rejected(result_response)
                if response.status_code >= 400:
                    raise HTTPException(502, "Telegram voice delivery failed")
        result = json.loads(body)
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise HTTPException(502, "Telegram voice delivery failed")
        if context() is not None:
            context()["sent"] += 1
        return {"status": "sent"}
    except (httpx.HTTPError, ValueError, ResponseTooLarge, UnexpectedContentEncoding):
        raise HTTPException(502, "Telegram voice delivery unavailable") from None


@limited_output
async def send_telegram_document(
    source, credentials, channel, file_bytes, filename, *, caption=None, reply_markup=None
):
    """Deliver a study sheet or generated document file directly to a Telegram chat."""
    from app.http_client import ResponseTooLarge, UnexpectedContentEncoding, read_bounded

    if source["platform"] != "telegram":
        raise HTTPException(422, "send_telegram_document only supports Telegram sources")
    if not isinstance(file_bytes, (bytes, bytearray)) or len(file_bytes) > 20 * 1024 * 1024:
        raise HTTPException(422, "Invalid document bytes")

    try:
        async with http_client() as client:
            await preflight()
            data = {"chat_id": channel}
            if caption:
                data["caption"] = caption[:1024]
            if reply_markup is not None:
                data["reply_markup"] = json.dumps(reply_markup)
            files = {
                "document": (
                    filename or "document.txt",
                    bytes(file_bytes),
                    "application/octet-stream",
                )
            }
            async with client.stream(
                "POST",
                f"https://api.telegram.org/bot{credentials['bot_token']}/sendDocument",
                headers={"Accept-Encoding": "identity"},
                data=data,
                files=files,
                timeout=30,
            ) as response:
                body = await read_bounded(response, 100_000)
                result_response = httpx.Response(
                    response.status_code, headers=response.headers, content=body
                )
                await rejected(result_response)
                if response.status_code >= 400:
                    raise HTTPException(502, "Telegram document delivery failed")
        result = json.loads(body)
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise HTTPException(502, "Telegram document delivery failed")
        if context() is not None:
            context()["sent"] += 1
        return {"status": "sent", "message_id": result.get("result", {}).get("message_id")}
    except (httpx.HTTPError, ValueError, ResponseTooLarge, UnexpectedContentEncoding):
        raise HTTPException(502, "Telegram document delivery unavailable") from None


@limited_output
async def send_telegram_photo(
    source, credentials, channel, photo_bytes, *, caption=None, reply_markup=None
):
    """Deliver an infographic or diagram photo directly to a Telegram chat."""
    from app.http_client import ResponseTooLarge, UnexpectedContentEncoding, read_bounded

    if source["platform"] != "telegram":
        raise HTTPException(422, "send_telegram_photo only supports Telegram sources")
    if not isinstance(photo_bytes, (bytes, bytearray)) or len(photo_bytes) > 10 * 1024 * 1024:
        raise HTTPException(422, "Invalid photo bytes")

    try:
        async with http_client() as client:
            await preflight()
            data = {"chat_id": channel}
            if caption:
                data["caption"] = caption[:1024]
            if reply_markup is not None:
                data["reply_markup"] = json.dumps(reply_markup)
            files = {
                "photo": (
                    "infographic.png",
                    bytes(photo_bytes),
                    "image/png",
                )
            }
            async with client.stream(
                "POST",
                f"https://api.telegram.org/bot{credentials['bot_token']}/sendPhoto",
                headers={"Accept-Encoding": "identity"},
                data=data,
                files=files,
                timeout=30,
            ) as response:
                body = await read_bounded(response, 100_000)
                result_response = httpx.Response(
                    response.status_code, headers=response.headers, content=body
                )
                await rejected(result_response)
                if response.status_code >= 400:
                    raise HTTPException(502, "Telegram photo delivery failed")
        result = json.loads(body)
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise HTTPException(502, "Telegram photo delivery failed")
        if context() is not None:
            context()["sent"] += 1
        return {"status": "sent", "message_id": result.get("result", {}).get("message_id")}
    except (httpx.HTTPError, ValueError, ResponseTooLarge, UnexpectedContentEncoding):
        raise HTTPException(502, "Telegram photo delivery unavailable") from None


@limited_output
async def send_telegram_audio(
    source,
    credentials,
    channel,
    audio_bytes,
    *,
    filename="audio_lesson.mp3",
    caption=None,
    title=None,
    performer="Knowly AI",
    reply_markup=None,
):
    """Deliver an MP3 audio explanation, voice lesson or briefing to Telegram."""
    from app.http_client import ResponseTooLarge, UnexpectedContentEncoding, read_bounded

    if source["platform"] != "telegram":
        raise HTTPException(422, "send_telegram_audio only supports Telegram sources")
    if not isinstance(audio_bytes, (bytes, bytearray)) or len(audio_bytes) > 50 * 1024 * 1024:
        raise HTTPException(422, "Invalid audio bytes")

    try:
        async with http_client() as client:
            await preflight()
            data = {"chat_id": channel}
            if caption:
                data["caption"] = caption[:1024]
            if title:
                data["title"] = title[:128]
            if performer:
                data["performer"] = performer[:128]
            if reply_markup is not None:
                data["reply_markup"] = json.dumps(reply_markup)
            files = {
                "audio": (
                    filename,
                    bytes(audio_bytes),
                    "audio/mpeg",
                )
            }
            async with client.stream(
                "POST",
                f"https://api.telegram.org/bot{credentials['bot_token']}/sendAudio",
                headers={"Accept-Encoding": "identity"},
                data=data,
                files=files,
                timeout=45,
            ) as response:
                body = await read_bounded(response, 100_000)
                result_response = httpx.Response(
                    response.status_code, headers=response.headers, content=body
                )
                await rejected(result_response)
                if response.status_code >= 400:
                    raise HTTPException(502, "Telegram audio delivery failed")
        result = json.loads(body)
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise HTTPException(502, "Telegram audio delivery failed")
        if context() is not None:
            context()["sent"] += 1
        return {"status": "sent", "message_id": result.get("result", {}).get("message_id")}
    except (httpx.HTTPError, ValueError, ResponseTooLarge, UnexpectedContentEncoding):
        raise HTTPException(502, "Telegram audio delivery unavailable") from None


@limited_output
async def send_telegram_reaction(
    source, credentials, channel, message_id, emoji="✍️", *, is_big=False
):
    """Set an emoji reaction on a Telegram message."""
    from app.http_client import ResponseTooLarge, UnexpectedContentEncoding

    if source["platform"] != "telegram":
        return {"status": "unsupported"}
    try:
        async with http_client() as client:
            await preflight()
            data = {
                "chat_id": channel,
                "message_id": int(message_id),
                "reaction": [{"type": "emoji", "emoji": emoji}],
                "is_big": is_big,
            }
            r = await client.post(
                f"https://api.telegram.org/bot{credentials['bot_token']}/setMessageReaction",
                json=data,
                timeout=5.0,
            )
            await rejected(r)
            if r.status_code >= 400:
                return {"status": "reaction_failed", "code": r.status_code}
            result = r.json()
            if not isinstance(result, dict) or result.get("ok") is not True:
                return {"status": "reaction_failed"}
            return {"status": "reacted", "emoji": emoji}
    except (httpx.HTTPError, ValueError, ResponseTooLarge, UnexpectedContentEncoding):
        return {"status": "reaction_failed"}


@limited_output
async def send_telegram_chat_action(source, credentials, channel, action="typing"):
    """Send typing, upload_document, record_voice, or upload_photo chat action."""
    from app.http_client import ResponseTooLarge, UnexpectedContentEncoding

    if source["platform"] != "telegram":
        return {"status": "unsupported"}
    try:
        async with http_client() as client:
            await preflight()
            data = {"chat_id": channel, "action": action}
            r = await client.post(
                f"https://api.telegram.org/bot{credentials['bot_token']}/sendChatAction",
                json=data,
                timeout=3.0,
            )
            await rejected(r)
            if r.status_code >= 400:
                return {"status": "action_failed", "code": r.status_code}
            result = r.json()
            if not isinstance(result, dict) or result.get("ok") is not True:
                return {"status": "action_failed"}
            return {"status": "action_sent", "action": action}
    except (httpx.HTTPError, ValueError, ResponseTooLarge, UnexpectedContentEncoding):
        return {"status": "action_failed"}


@limited_output
async def send_telegram_premessage(source, credentials, channel, text):
    """Deliver an immediate acknowledgement premessage."""
    from app.http_client import ResponseTooLarge, UnexpectedContentEncoding

    if source["platform"] != "telegram":
        return None
    try:
        async with http_client() as client:
            await preflight()
            r = await client.post(
                f"https://api.telegram.org/bot{credentials['bot_token']}/sendMessage",
                json={"chat_id": channel, "text": text},
                timeout=3.0,
            )
            await rejected(r)
            if r.status_code >= 400:
                return None
            res = r.json()
            if not isinstance(res, dict) or res.get("ok") is not True:
                return None
            return res.get("result", {}).get("message_id")
    except (httpx.HTTPError, ValueError, ResponseTooLarge, UnexpectedContentEncoding):
        return None


@limited_output
async def send_reply(
    source, credentials, channel, text, reply_markup=None, reset_keyboard=False, entities=None
):
    if source["platform"] == "telegram":
        if reset_keyboard and reply_markup is not None:
            # Telegram cannot remove a reply keyboard and attach inline controls in one call.
            await request_json(
                "POST",
                f"https://api.telegram.org/bot{credentials['bot_token']}/sendMessage",
                _outbound=True,
                json={
                    "chat_id": channel,
                    "text": "Клавиатура скрыта.",
                    "reply_markup": {"remove_keyboard": True},
                },
            )
        sliced_text = text[:4000]
        eff_entities = None
        if entities:
            utf16_limit = len(sliced_text.encode("utf-16-le")) // 2
            clamped = []
            for ent in entities:
                offset = ent.get("offset", 0)
                length = ent.get("length", 0)
                if offset >= utf16_limit:
                    continue
                item = dict(ent)
                if offset + length > utf16_limit:
                    item["length"] = utf16_limit - offset
                if item["length"] > 0:
                    clamped.append(item)
            if clamped:
                eff_entities = clamped

        await request_json(
            "POST",
            f"https://api.telegram.org/bot{credentials['bot_token']}/sendMessage",
            _outbound=True,
            json={
                "chat_id": channel,
                "text": sliced_text,
                **({"entities": eff_entities} if eff_entities else {}),
                **(
                    {"reply_markup": reply_markup}
                    if reply_markup is not None
                    else {"reply_markup": {"remove_keyboard": True}}
                    if reset_keyboard
                    else {}
                ),
            },
        )
    elif source["platform"] == "whatsapp":
        version = os.getenv("META_GRAPH_VERSION")
        if not version or not re.fullmatch(r"v\d+\.\d+", version):
            raise HTTPException(503, "Set META_GRAPH_VERSION to a supported version")
        await request_json(
            "POST",
            f"https://graph.facebook.com/{version}/{quote(credentials['phone_number_id'], safe='')}/messages",
            headers={"Authorization": "Bearer " + credentials["access_token"]},
            _outbound=True,
            json={
                "messaging_product": "whatsapp",
                "to": channel,
                "type": "text",
                "text": {"body": text[:4000]},
            },
        )
    else:
        return await send_teams_bot(source, credentials, channel, text)
    return {"status": "sent"}


def telegram_messages(payload):
    m = next(
        (
            payload.get(k)
            for k in ("edited_message", "message", "edited_channel_post", "channel_post")
            if payload.get(k)
        ),
        None,
    )
    if not m or m.get("from", {}).get("is_bot"):
        return []
    text = m.get("text") or m.get("caption")
    attachment = m.get("document")
    if not text and not attachment:
        return []
    text = text or "Разберите учебные задания из прикреплённого документа. Ответьте по-русски."
    return [
        Message(
            event_id=str(payload["update_id"]),
            external_id=str(m["message_id"]),
            channel_id=str(m["chat"]["id"]),
            text=text,
            occurred_at=datetime.fromtimestamp(m.get("edit_date", m["date"]), timezone.utc),
            attachments=[
                {
                    "file_id": attachment["file_id"],
                    "filename": attachment.get("file_name", "document.pdf"),
                }
            ]
            if attachment
            else [],
        )
    ]


def whatsapp_messages(payload, credentials):
    result = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            if value.get("metadata", {}).get("phone_number_id") != credentials["phone_number_id"]:
                continue
            for m in value.get("messages", []):
                if m.get("type") in ("text", "document"):
                    attachment = m.get("document")
                    result.append(
                        Message(
                            event_id=m["id"],
                            external_id=m["id"],
                            channel_id=m["from"],
                            text=m.get("text", {}).get("body")
                            or (attachment or {}).get("caption")
                            or "Attached study document",
                            occurred_at=datetime.fromtimestamp(int(m["timestamp"]), timezone.utc),
                            attachments=[
                                {
                                    "file_id": attachment["id"],
                                    "filename": attachment.get("filename", "document.pdf"),
                                }
                            ]
                            if attachment
                            else [],
                        )
                    )
    return result


def verify_whatsapp(raw, signature, credentials):
    expected = (
        "sha256=" + hmac.new(credentials["app_secret"].encode(), raw, hashlib.sha256).hexdigest()
    )
    if not hmac.compare_digest(expected, signature or ""):
        raise HTTPException(401, "Invalid webhook signature")


def link_attempt(text):
    words = text.split()
    command = words[0].partition("@")[0] if words else ""
    return command == "/link" or (command == "/start" and len(words) > 1)


def bind_private(source, message):
    words = message.text.split()
    if len(words) != 2 or words[0].partition("@")[0] not in ("/start", "/link"):
        return False
    digest = hashlib.sha256(words[1].encode()).hexdigest()
    with db(write=True) as c:
        # Serialize redemption and channel-set updates across API processes.
        # SQLite uses BEGIN IMMEDIATE; PostgreSQL takes the account revision lock.
        revision(c, source["user_id"])
        row = c.execute(
            "SELECT * FROM link_codes WHERE code_hash=? AND user_id=? AND platform=? AND expires>?",
            (digest, source["user_id"], source["id"], time.time()),
        ).fetchone()
        if not row:
            return False
        current = source_owned(c, source["user_id"], source["id"])
        channels = set(json.loads(current["channels"]))
        channels.add(message.channel_id)
        opts = c.execute(
            "SELECT * FROM source_options WHERE source_id=? AND user_id=?",
            (source["id"], source["user_id"]),
        ).fetchone()
        if not opts or not opts["enabled"]:
            return False
        agent = set(json.loads(opts["agent_channels"]))
        agent.add(message.channel_id)
        c.execute(
            "UPDATE sources SET channels=? WHERE id=?", (json.dumps(sorted(channels)), source["id"])
        )
        c.execute(
            "UPDATE source_options SET agent_channels=? WHERE source_id=? AND user_id=? AND enabled=1",
            (json.dumps(sorted(agent)), source["id"], source["user_id"]),
        )
        c.execute("DELETE FROM link_codes WHERE code_hash=?", (digest,))
        changed(c, source["user_id"], "agent.linked", source["id"])
    return True


def graph_resource(resource):
    # Notifications use either OData entity notation or slash notation.
    matches = re.fullmatch(
        r"teams\('([^']+)'\)/channels\('([^']+)'\)/messages\('([^']+)'\)", resource
    )
    if not matches:
        matches = re.fullmatch(r"teams/([^/]+)/channels/([^/]+)/messages/([^/]+)", resource)
    if not matches:
        raise HTTPException(422, "Unsupported Teams resource")
    return matches.groups()


async def fetch_teams_message(user, payload):
    from app.runtime import require_network

    require_network(user)
    with db() as c:
        source = source_owned(c, user, payload["source_id"])
    team, chan, message_id = graph_resource(payload["resource"])
    channel = team + "/" + chan
    if channel not in json.loads(source["channels"]):
        return {"status": "discarded"}
    with db() as c:
        opts = c.execute(
            "SELECT enabled FROM source_options WHERE source_id=? AND user_id=?",
            (source["id"], user),
        ).fetchone()
        if opts and not opts["enabled"]:
            return {"status": "discarded"}
    credentials = source_credentials(user, source["id"])
    token = await graph_token(credentials)
    path = (
        "/teams/"
        + quote(team, safe="")
        + "/channels/"
        + quote(chan, safe="")
        + "/messages/"
        + quote(message_id, safe="")
    )
    m = await request_json(
        "GET",
        "https://graph.microsoft.com/v1.0" + path,
        headers={"Authorization": "Bearer " + token},
    )
    text = html.unescape(re.sub("<[^>]+>", " ", m["body"]["content"]))
    if not text.strip():
        return {"status": "empty"}
    timestamp = m.get("lastModifiedDateTime") or m["createdDateTime"]
    event_id = hashlib.sha256(json.dumps([channel, message_id, timestamp]).encode()).hexdigest()
    return ingest_message(
        source["id"],
        Message(
            event_id=event_id,
            external_id=message_id,
            channel_id=channel,
            text=text[:20000],
            occurred_at=timestamp,
        ),
        user,
    )


# Teams personal agent chat uses the Bot Connector, independently of Graph ingestion.
_BOT_KEYS = {"expires": 0, "keys": []}
_BOT_REFRESH_COOLDOWN = 60


async def _refresh_bot_keys():
    metadata = await request_json(
        "GET", "https://login.botframework.com/v1/.well-known/openidconfiguration"
    )
    if metadata.get("jwks_uri") != "https://login.botframework.com/v1/.well-known/keys":
        raise HTTPException(502, "Unexpected Bot Connector keys endpoint")
    result = await request_json("GET", metadata["jwks_uri"])
    keys = result.get("keys")
    if (
        not isinstance(keys, list)
        or not 1 <= len(keys) <= 64
        or any(
            not isinstance(k, dict)
            or not isinstance(k.get("kid"), str)
            or not 1 <= len(k["kid"]) <= 256
            for k in keys
        )
        or len({k["kid"] for k in keys}) != len(keys)
    ):
        raise HTTPException(502, "Invalid Bot Connector keys")
    _BOT_KEYS.update(keys=keys, expires=time.time() + 3600)


async def _bot_key(kid):
    if (
        not isinstance(kid, str)
        or not 1 <= len(kid) <= 256
        or not kid.isascii()
        or not kid.isprintable()
    ):
        raise ValueError("Invalid key identifier")

    def cached():
        if time.time() >= _BOT_KEYS["expires"]:
            return None
        return next((key for key in _BOT_KEYS["keys"] if key.get("kid") == kid), None)

    key = cached()
    if key is not None:
        return key
    loop = asyncio.get_running_loop()
    state = getattr(loop, "_knowly_teams_keys", None)
    if state is None:
        state = {"task": None, "next_refresh": 0.0}
        loop._knowly_teams_keys = state
    task = state["task"]
    if task is None or task.done():
        if time.monotonic() < state["next_refresh"]:
            if time.time() >= _BOT_KEYS["expires"]:
                raise HTTPException(503, "Bot Connector keys temporarily unavailable")
            raise ValueError("Unknown key identifier")
        state["next_refresh"] = time.monotonic() + _BOT_REFRESH_COOLDOWN
        # The shared discovery task must not inherit one caller's per-user
        # outbound context or be cancelled when that caller disconnects.
        task = asyncio.create_task(_refresh_bot_keys(), context=Context())
        state["task"] = task

        def completed(work):
            # A disconnected caller must not leave an unobserved task failure.
            if not work.cancelled():
                work.exception()

        task.add_done_callback(completed)
    await asyncio.shield(task)
    key = cached()
    if key is None:
        raise ValueError("Unknown key identifier")
    return key


async def verify_bot_activity(authorization, activity, credentials):
    import jwt

    if (
        not authorization.startswith("Bearer ")
        or len(authorization) > 16384
        or activity.get("channelId") != "msteams"
    ):
        raise HTTPException(401, "Bot authorization required")
    token = authorization[7:]
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256":
            raise ValueError("algorithm")
        key = await _bot_key(header.get("kid"))
        if "msteams" not in key.get("endorsements", []):
            raise ValueError("Missing channel endorsement")
        claims = jwt.decode(
            token,
            jwt.PyJWK.from_dict(key).key,
            algorithms=["RS256"],
            issuer="https://api.botframework.com",
            audience=credentials["client_id"],
            leeway=300,
            options={"require": ["exp", "nbf", "iss", "aud", "serviceurl"]},
        )
        if claims["serviceurl"] != activity.get("serviceUrl"):
            raise ValueError("Service URL mismatch")
        from urllib.parse import urlparse

        parsed = urlparse(activity["serviceUrl"])
        if (
            parsed.scheme != "https"
            or parsed.username
            or parsed.port not in (None, 443)
            or not parsed.hostname
            or not (
                parsed.hostname.endswith(".trafficmanager.net")
                or parsed.hostname.endswith(".botframework.com")
            )
        ):
            raise ValueError("Untrusted service URL")
        if activity.get("channelData", {}).get("tenant", {}).get("id") != credentials["tenant_id"]:
            raise ValueError("Tenant mismatch")
    except (jwt.PyJWTError, ValueError, KeyError, StopIteration):
        raise HTTPException(401, "Invalid Bot Connector token") from None


@limited_output
async def send_teams_bot(source, credentials, channel, text):

    def load_route():
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT service_url FROM bot_routes WHERE source_id=? AND user_id=? AND channel_id=?",
                (source["id"], source["user_id"], channel),
            ).fetchone()
            return dict(row) if row else None

    route = await asyncio.to_thread(load_route)
    if not route:
        raise HTTPException(404, "Verified Teams route not found")
    with output_guard(lambda: load_route() == route):
        token = await request_json(
            "POST",
            f"https://login.microsoftonline.com/{quote(credentials['tenant_id'], safe='')}/oauth2/v2.0/token",
            data={
                "client_id": credentials["client_id"],
                "client_secret": credentials["client_secret"],
                "grant_type": "client_credentials",
                "scope": "https://api.botframework.com/.default",
            },
        )
        await request_json(
            "POST",
            route["service_url"].rstrip("/")
            + "/v3/conversations/"
            + quote(channel, safe="")
            + "/activities",
            headers={"Authorization": "Bearer " + token["access_token"]},
            _outbound=True,
            json={"type": "message", "text": text[:4000]},
        )
    return {"status": "sent"}


async def download_attachment(source, credentials, attachment):
    from app.http_client import ResponseTooLarge, UnexpectedContentEncoding, read_bounded
    from app.runtime import require_network

    require_network(source["user_id"])
    from urllib.parse import urlparse

    from app.documents import MAX_BYTES

    headers = {"Accept-Encoding": "identity"}
    if source["platform"] == "telegram":
        info = await request_json(
            "POST",
            f"https://api.telegram.org/bot{credentials['bot_token']}/getFile",
            json={"file_id": attachment["file_id"]},
        )
        path = info["result"]["file_path"]
        if ".." in path or not re.fullmatch(r"[a-zA-Z0-9_./-]+", path):
            raise HTTPException(422, "Invalid Telegram file path")
        if info["result"].get("file_size", 0) > MAX_BYTES:
            raise HTTPException(413, "File exceeds size limit")
        url = f"https://api.telegram.org/file/bot{credentials['bot_token']}/" + path
    elif source["platform"] == "whatsapp":
        version = os.getenv("META_GRAPH_VERSION", "")
        if not re.fullmatch(r"v\d+\.\d+", version):
            raise HTTPException(503, "Set META_GRAPH_VERSION")
        headers["Authorization"] = "Bearer " + credentials["access_token"]
        info = await request_json(
            "GET",
            f"https://graph.facebook.com/{version}/" + quote(attachment["file_id"], safe=""),
            headers=headers,
            # Meta rejects media that does not belong to this business number.
            params={"phone_number_id": credentials["phone_number_id"]},
        )
        url = info["url"]
        parsed = urlparse(url)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in ("lookaside.fbsbx.com", "lookaside.facebook.com")
            or parsed.port not in (None, 443)
            or parsed.username
        ):
            raise HTTPException(422, "Unexpected media host")
    else:
        raise HTTPException(
            422, "Upload Teams files through the document API; Graph file consent is separate"
        )
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            async with client.stream("GET", url, headers=headers) as response:
                if response.status_code != 200:
                    raise HTTPException(502, "Media download failed")
                return await read_bounded(response, MAX_BYTES)
    except ResponseTooLarge:
        raise HTTPException(413, "File exceeds size limit") from None
    except UnexpectedContentEncoding:
        raise HTTPException(502, "Unexpected media encoding") from None
    except httpx.HTTPError:
        raise HTTPException(502, "Media download unavailable") from None
