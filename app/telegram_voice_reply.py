"""Optional voice after confirmed text delivery, with revocation and no replay."""

import hashlib
import json
import re
import time

from fastapi import HTTPException

from app.blocking import run
from app.db import db, revision
from app.outbound import OutboundDeferred, output_guard
from app.provenance import allowed, normalize
from app.security import decrypt, encrypt
from app.service import enqueue
from app.telegram_navigation import access
from app.telegram_voice_settings import get as get_settings

MAX_CHARS = 700
MAX_WAIT = 600


def _search_current(c, user, payload):
    if "document_search" in payload and (
        payload["document_search"] is not True or "search_snapshot" not in payload
    ):
        return False
    if "search_snapshot" in payload:
        from app.search_snapshot import current

        return current(c, user, payload["search_snapshot"])
    return True


def requested(text):
    text = text.casefold().replace("ё", "е")
    return bool(
        re.search(
            r"\bозвучь\b|\b(?:ответь|объясни|расскажи|прочитай)\b[^\n.!?]{0,80}\b(?:голосом|голосовым|вслух)\b",
            text,
        )
    )


def wants(mode, is_voice, asked):
    return (
        mode == "always"
        or (mode == "voice" and is_voice is True)
        or (mode == "request" and asked is True)
    )


def speech(text):
    # The complete answer remains visible in text; never vocalize URLs as code.
    value = re.sub(r"https?://\S+", "ссылка в тексте", text)
    value = value.replace("`", "").strip()
    if len(value) <= MAX_CHARS:
        return value, False
    prefix = value[: MAX_CHARS - 1]
    boundary = prefix.rfind(" ")
    if boundary >= MAX_CHARS // 2:
        prefix = prefix[:boundary]
    return prefix.rstrip() + "…", True


def _lease(c, user, job):
    return c.execute(
        "SELECT payload FROM jobs WHERE id=? AND user_id=? AND kind=? AND status='running' AND lease_token=? AND lease_until>?",
        (job["id"], user, job["kind"], job["lease_token"], time.time()),
    ).fetchone()


def schedule(user, payload, reply_job, credentials):
    """After a successful text send, persist optional work without audio or plaintext."""
    source, channel = payload["source_id"], payload["channel_id"]
    with db(write=True) as c:
        rev = revision(c, user)
        if not _lease(c, user, reply_job) or not access(c, user, source, channel):
            return None
        if not allowed(c, user, payload.get("context_origins", [])) or not _search_current(
            c, user, payload
        ):
            return None
        if "web_search_guard" in payload:
            from app.web_search import check as check_web

            try:
                check_web(c, user, expected=payload["web_search_guard"])
            except HTTPException:
                return None
        if "page_read_guard" in payload:
            from app.page_reader import check_page

            try:
                check_page(c, user, expected=payload["page_read_guard"])
            except HTTPException:
                return None
        row = c.execute(
            "SELECT s.platform,k.ciphertext FROM sources s JOIN source_secrets k ON k.source_id=s.id AND k.user_id=s.user_id WHERE s.user_id=? AND s.id=?",
            (user, source),
        ).fetchone()
        if (
            not row
            or row["platform"] != "telegram"
            or json.loads(decrypt(row["ciphertext"])) != credentials
        ):
            return None
        prefs = get_settings(c, user, source)
        meta = payload["voice_request"]
        if not wants(prefs["mode"], meta.get("is_voice") is True, meta.get("asked") is True):
            return None
        text, partial = speech(payload["text"])
        if not text:
            return None
        work = {
            "source_id": source,
            "guard_version": 1,
            "channel_id": channel,
            "parent_id": reply_job["id"],
            "text_cipher": encrypt(text),
            "partial": partial,
            "context_origins": normalize(payload.get("context_origins", [])),
            "settings": prefs,
            "state_revision": rev,
            "secret_hash": hashlib.sha256(row["ciphertext"].encode()).hexdigest(),
            "requested_at": time.time(),
            **(
                {"document_search": payload["document_search"]}
                if "document_search" in payload
                else {}
            ),
            **(
                {"search_snapshot": payload["search_snapshot"]}
                if "search_snapshot" in payload
                else {}
            ),
            **(
                {"web_search_guard": payload["web_search_guard"]}
                if "web_search_guard" in payload
                else {}
            ),
            **(
                {"page_read_guard": payload["page_read_guard"]}
                if "page_read_guard" in payload
                else {}
            ),
        }
        return enqueue(c, user, "voice_reply", work, "voice-reply:" + reply_job["id"])


def _current(c, user, payload, job):
    # Legacy jobs did not preserve the document search guard; never replay them.
    if type(payload.get("guard_version")) is not int or payload["guard_version"] != 1:
        return None
    if not 0 <= time.time() - payload["requested_at"] < MAX_WAIT or not _lease(c, user, job):
        return None
    parent = c.execute(
        "SELECT status,result FROM jobs WHERE id=? AND user_id=? AND kind='reply'",
        (payload["parent_id"], user),
    ).fetchone()
    if not parent:
        return None
    if parent["status"] in ("pending", "running"):
        raise OutboundDeferred(1)
    try:
        if (
            parent["status"] != "completed"
            or json.loads(parent["result"] or "{}").get("status") != "sent"
        ):
            return None
    except (ValueError, AttributeError):
        return None
    state = c.execute("SELECT revision FROM user_state WHERE user_id=?", (user,)).fetchone()
    if (
        not state
        or state["revision"] != payload["state_revision"]
        or not _search_current(c, user, payload)
    ):
        return None
    if "web_search_guard" in payload:
        from app.web_search import check as check_web

        try:
            check_web(c, user, expected=payload["web_search_guard"])
        except HTTPException:
            return None
    if "page_read_guard" in payload:
        from app.page_reader import check_page

        try:
            check_page(c, user, expected=payload["page_read_guard"])
        except HTTPException:
            return None
    source, channel = payload["source_id"], payload["channel_id"]
    if not access(c, user, source, channel) or not allowed(c, user, payload["context_origins"]):
        return None
    row = c.execute(
        "SELECT s.platform,k.ciphertext FROM sources s JOIN source_secrets k ON k.source_id=s.id AND k.user_id=s.user_id WHERE s.id=? AND s.user_id=?",
        (source, user),
    ).fetchone()
    if (
        not row
        or row["platform"] != "telegram"
        or hashlib.sha256(row["ciphertext"].encode()).hexdigest() != payload["secret_hash"]
    ):
        return None
    if get_settings(c, user, source) != payload["settings"]:
        return None
    return (
        {"id": source, "user_id": user, "platform": "telegram"},
        json.loads(decrypt(row["ciphertext"])),
    )


def current(user, payload, job):
    with db(read_only=True) as c:
        return _current(c, user, payload, job)


def mark_started(user, payload, job, expected):
    with db(write=True) as c:
        revision(c, user)
        if _current(c, user, payload, job) != expected:
            return False
        row = _lease(c, user, job)
        if not row or json.loads(row["payload"]) != payload or payload.get("delivery_started"):
            return False
        c.execute(
            "UPDATE jobs SET payload=? WHERE id=? AND user_id=? AND lease_token=? AND status='running'",
            (
                json.dumps({**payload, "delivery_started": True}),
                job["id"],
                user,
                job["lease_token"],
            ),
        )
        return True


async def process(user, payload, job):
    if payload.get("delivery_started") is True:
        raise HTTPException(409, {"code": "VOICE_DELIVERY_UNKNOWN"})
    context = await run(current, user, payload, job)
    if not context:
        return {"status": "discarded"}
    from app.local_media import speak_ogg

    settings = payload["settings"]
    text = decrypt(payload["text_cipher"])
    audio = await speak_ogg(text, settings["language"], settings["variant"], settings["speed"])
    if await run(current, user, payload, job) != context:
        return {"status": "discarded"}
    from app.connectors import send_telegram_voice

    with output_guard(lambda: current(user, payload, job) == context):
        return await send_telegram_voice(
            context[0],
            context[1],
            payload["channel_id"],
            audio,
            caption="Озвучена часть ответа; полный текст выше." if payload["partial"] else None,
            before_send=lambda: mark_started(user, payload, job, context),
        )
