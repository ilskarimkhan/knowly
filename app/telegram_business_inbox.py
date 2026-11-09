"""Owner-only review of already received Telegram Business messages.

This does not fetch Telegram history, grant AI access, or create derived data.
"""

import hashlib
import hmac
import json

from fastapi import HTTPException

from app.api_telegram_business import snapshot_locked
from app.personal_rules import Rules
from app.provenance import allowed, origins_for
from app.security import decrypt
from app.telegram_business_ingest import _event_marker


def context(c, user, source_id, channel, expected_version=None):
    snapshot, owners = snapshot_locked(c, user, source_id)
    binding = c.execute(
        "SELECT * FROM telegram_business_bindings WHERE user_id=? AND source_id=?",
        (user, source_id),
    ).fetchone()
    if (
        not binding
        or binding["revoked"]
        or binding["owner_chat_id"] != channel
        or channel not in owners
    ):
        raise HTTPException(403, "Business connection unavailable")
    if expected_version is not None and binding["version"] != expected_version:
        raise HTTPException(409, "Business settings changed; reopen messages")
    secret_hash = hashlib.sha256(snapshot[0].encode()).hexdigest()
    if not hmac.compare_digest(secret_hash, binding["source_secret_hash"]):
        raise HTTPException(403, "Business connection unavailable")
    try:
        connection = decrypt(binding["connection_cipher"])
        if not connection or not hmac.compare_digest(
            hashlib.sha256(connection.encode()).hexdigest(), binding["connection_hash"]
        ):
            raise ValueError()
        rules = Rules.model_validate({"rules": json.loads(decrypt(binding["rules_cipher"]))}).rules
    except Exception:
        raise HTTPException(403, "Business connection unavailable") from None
    return binding["version"], connection, {rule.chat_id: rule.topic for rule in rules}


def visible(c, user, source_id, connection, topics, row):
    chat = row["channel_id"]
    event_id = f"tb:{connection}:{chat}:{row['external_id']}"
    if chat not in topics or not hmac.compare_digest(row["event_id"], event_id):
        return False
    if c.execute(
        "SELECT 1 FROM origin_tombstones WHERE user_id=? AND ((origin_kind=? AND origin_id=?) OR (origin_kind=? AND origin_id=?))",
        (user, "message", row["id"], "telegram_business_event", _event_marker(source_id, event_id)),
    ).fetchone():
        return False
    extra = [
        o
        for o in origins_for(c, user, "message", row["id"])
        if not (o["kind"] == "message" and o["id"] == row["id"] and o["scope"] == "source")
    ]
    return allowed(c, user, extra)


def inbox(c, user, source_id, connection, topics, page):
    if not topics:
        return {"items": [], "has_more": False}
    placeholders = ",".join("?" for _ in topics)
    rows = c.execute(
        "SELECT m.id,m.event_id,d.channel_id,d.external_id,d.occurred_at "
        "FROM messages m JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id "
        "WHERE m.user_id=? AND m.source_id=? AND d.mode='business' AND d.channel_id IN ("
        + placeholders
        + ") "
        "ORDER BY d.occurred_at DESC,m.id DESC LIMIT ? OFFSET ?",
        (user, source_id, *topics, 21, page * 20),
    ).fetchall()
    items = [
        {
            "id": row["id"],
            "chat_id": row["channel_id"],
            "occurred_at": row["occurred_at"],
            "topic": topics[row["channel_id"]],
        }
        for row in rows[:20]
        if visible(c, user, source_id, connection, topics, row)
    ]
    return {"items": items, "has_more": len(rows) > 20}


def preview(c, user, source_id, connection, topics, ident):
    row = c.execute(
        "SELECT m.id,m.event_id,m.text,d.channel_id,d.external_id,d.occurred_at "
        "FROM messages m JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id "
        "WHERE m.id=? AND m.user_id=? AND m.source_id=? AND d.mode='business'",
        (ident, user, source_id),
    ).fetchone()
    if not row or not visible(c, user, source_id, connection, topics, row):
        raise HTTPException(404, "Message unavailable")
    return {
        "text": row["text"],
        "chat_id": row["channel_id"],
        "occurred_at": row["occurred_at"],
        "topic": topics[row["channel_id"]],
    }
