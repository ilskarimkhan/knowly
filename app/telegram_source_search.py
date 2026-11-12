"""Explicit, bounded source search for one linked Telegram agent chat.

This is local lexical matching over already ingested bot-source messages. It
never queries Telegram history or invokes an AI model.
"""

import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timedelta, timezone

from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.db import db
from app.lexical_terms import score, terms
from app.provenance import normalize, origins_for, require
from app.source_message_qa import _load, recent
from app.telegram_navigation import access

MAX_QUERY = 300
MAX_MESSAGE = 900
MAX_RESULTS = 3


def intent(text):
    if not isinstance(text, str):
        return None
    value = text.strip()
    match = re.match(
        r"^(?:/sources(?:@\w+)?|найди\s+в\s+источниках)(?:\s+|$)(.*)$", value, re.I | re.S
    )
    return match.group(1).strip() if match else None


def parse_filters(value):
    """Optional flags must precede the query; invalid flags never broaden search."""
    parts = value.split()
    hours, chat_id, quiet = 24, None, False
    seen = set()
    while parts and parts[0].startswith("--"):
        item = parts.pop(0)
        match = re.fullmatch(r"--(hours|chat|quiet)=([^\s]+)", item)
        if not match or match.group(1) in seen:
            raise ValueError("Invalid source filter")
        name, setting = match.groups()
        seen.add(name)
        if name == "hours":
            if not re.fullmatch(r"(?:[1-9]|1[0-9]|2[0-4])", setting):
                raise ValueError("Invalid source filter")
            hours = int(setting)
        elif name == "chat":
            if not re.fullmatch(r"-?[0-9]{1,20}", setting):
                raise ValueError("Invalid source filter")
            chat_id = setting
        else:
            if setting not in ("0", "1"):
                raise ValueError("Invalid source filter")
            quiet = setting == "1"
    if any(part.startswith("--") for part in parts):
        raise ValueError("Source filters must precede the query")
    return " ".join(parts), hours, chat_id, quiet


def prepare(c, user, source, channel, request_id):
    if not access(c, user, source, channel):
        raise HTTPException(403, "Agent chat is not linked")
    request = c.execute(
        "SELECT m.text,m.source_id,d.channel_id,d.occurred_at,d.mode "
        "FROM messages m JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id "
        "WHERE m.id=? AND m.user_id=?",
        (request_id, user),
    ).fetchone()
    if (
        not request
        or request["source_id"] != source
        or request["channel_id"] != channel
        or request["mode"] != "agent"
    ):
        raise HTTPException(403, "Source request is unavailable")
    try:
        when = datetime.fromisoformat(request["occurred_at"])
        if when.tzinfo is None or not -timedelta(minutes=2) <= datetime.now(
            timezone.utc
        ) - when <= timedelta(minutes=15):
            raise ValueError()
    except (ValueError, TypeError, OverflowError):
        raise HTTPException(409, "Source request expired") from None
    query = intent(request["text"])
    if query is None:
        raise HTTPException(409, "Source request changed")
    request_origins = origins_for(c, user, "message", request_id)
    require(c, user, request_origins)
    raw_query = query
    invalid_filter = False
    try:
        query, hours, chat_id, quiet = parse_filters(query)
    except ValueError:
        query, hours, chat_id, quiet, invalid_filter = "", 24, None, False, True
    query_terms = terms(query) if len(raw_query) <= MAX_QUERY else []
    found = []
    hidden = 0
    seen = set()
    if query_terms:
        rows = c.execute(
            "SELECT m.id,m.text FROM messages m JOIN message_details d "
            "ON d.message_id=m.id AND d.user_id=m.user_id "
            "WHERE m.user_id=? AND m.source_id=? AND d.mode='source' "
            "ORDER BY d.occurred_at DESC,m.id DESC LIMIT 100",
            (user, source),
        ).fetchall()
        ranked = []
        for index, row in enumerate(rows):
            if not isinstance(row["text"], str) or len(row["text"]) > MAX_MESSAGE:
                continue
            relevance = score(query_terms, row["text"])
            if relevance:
                ranked.append((relevance, index, row))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        for relevance, index, row in ranked:
            try:
                message, origins = _load(c, user, source, row["id"])
            except HTTPException as error:
                if error.status_code in (403, 404, 409, 413, 422):
                    continue
                raise
            if message["text"] != row["text"]:
                raise HTTPException(409, "Source message changed during search")
            if chat_id is not None and message["channel_id"] != chat_id:
                continue
            if not recent(message["occurred_at"], hours=hours):
                continue
            if quiet:
                from app.source_triage import low_signal

                if low_signal(message, seen):
                    hidden += 1
                    continue
            found.append((relevance, index, message, origins))
            if len(found) == MAX_RESULTS:
                break
    origins = normalize(request_origins + [origin for item in found for origin in item[3]])
    body = (
        f"Поиск по словам в разрешённых источниках за последние {hours} ч. "
        "(до 100 последних записей). Поиск приблизительный и может пропустить сообщения.\n\n"
    )
    if invalid_filter:
        body += (
            "Неверные фильтры. Пример: /sources --hours=6 --chat=-123 алгебра. Период: 1–24 часа."
        )
    elif not query_terms:
        body += "Укажите тему: например, «Найди в источниках алгебра». До 300 символов."
    elif not found:
        body += "Совпадений в доступной части источников не найдено."
    else:
        for index, (_, _, message, _) in enumerate(found, 1):
            body += (
                f"{index}. Чат {message['channel_id']} · {message['occurred_at']}\n"
                f"{message['text']}\n\n"
            )
        body += "Для вопроса по сообщениям откройте «Материалы» в Mini App."
    if quiet:
        body += (
            f"\nВ проверенной части скрыто коротких ответов и точных повторов: {hidden}. "
            "Они могут быть важны; повторите поиск без --quiet=1, чтобы увидеть их."
        )
    try:
        key = os.getenv("KNOWLY_ENCRYPTION_KEY", "").encode()
        Fernet(key)
    except (ValueError, TypeError):
        raise HTTPException(503, "Source review key unavailable") from None
    guard_data = [
        "telegram-source-search-v1",
        user,
        source,
        channel,
        request_id,
        dict(request),
        found,
    ]
    if quiet:
        guard_data.append(hidden)
    data = json.dumps(
        guard_data,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    token = hmac.new(key, data, hashlib.sha256).hexdigest()
    return {
        "text": body,
        "context_origins": origins,
        "guard": {"request_id": request_id, "token": token},
    }


def enqueue_result(user, source, channel, request_id, job):
    from app.service import enqueue
    from app.worker import owns_lease

    with db(write=True) as c:
        result = prepare(c, user, source, channel, request_id)
        if not owns_lease(c, job, lock=True):
            return {"status": "discarded"}
        enqueue(
            c,
            user,
            "reply",
            {
                "source_id": source,
                "channel_id": channel,
                "text": result["text"],
                "context_origins": result["context_origins"],
                "source_chat_guard": result["guard"],
            },
            "reply:source:" + request_id,
        )
    return {"status": "reply_queued"}


def current(c, user, source, channel, guard):
    if (
        not isinstance(guard, dict)
        or set(guard) != {"request_id", "token"}
        or not isinstance(guard["request_id"], str)
        or not isinstance(guard["token"], str)
        or not re.fullmatch(r"[0-9a-f]{64}", guard["token"])
    ):
        return False
    result = prepare(c, user, source, channel, guard["request_id"])
    return hmac.compare_digest(result["guard"]["token"], guard["token"])
