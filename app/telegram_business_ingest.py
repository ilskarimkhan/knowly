"""Safe ingestion of permitted Telegram Business updates.

Enforces:
- Private chat restriction (groups/channels are rejected as unsupported).
- Active, unrevoked binding verification with matching connection_hash,
  matching secret_hash, and owner_chat_id in allowed channels.
- Connection disablement handling (auto-revocation on is_enabled=False).
- Decryption and enforcement of user-configured ChatRules (chat_id, direction,
  exclude, include / match_all).
- Deduplication and idempotency on (source_id, event_id).
- Edits retire the stored message and prevent re-ingestion until ordered update
  processing is implemented.
- Deletion handling: purges deleted messages from messages and message_details and
  retires origin so AI/prompts cannot access them.
"""

import hashlib
import json
from datetime import datetime, timezone
from uuid import uuid4

from app.db import changed, db, revision
from app.personal_rules import matches
from app.provenance import retire_origin
from app.security import decrypt, scrub
from app.telegram_business_binding import revoke_for_source
from app.telegram_business_events import parse_business_update


def _event_marker(source_id, event_id):
    # Hash identifiers rather than retaining chat and connection IDs in tombstones.
    return hashlib.sha256(
        json.dumps([source_id, event_id], separators=(",", ":")).encode()
    ).hexdigest()


def _retire_event(c, user, source_id, event_id):
    retire_origin(c, user, "telegram_business_event", _event_marker(source_id, event_id))
    row = c.execute(
        "SELECT id FROM messages WHERE user_id=? AND source_id=? AND event_id=?",
        (user, source_id, event_id),
    ).fetchone()
    if not row:
        return False
    ident = row["id"]
    retire_origin(c, user, "message", ident)
    c.execute("DELETE FROM message_details WHERE message_id=? AND user_id=?", (ident, user))
    c.execute("DELETE FROM messages WHERE id=? AND user_id=?", (ident, user))
    return True


def _collection_permitted():
    """Collection stays closed until per-binding consent and retention are implemented.

    Do not replace this with a process-wide flag: bindings were created with an
    explicit promise that monitoring was disabled. Deletions, edits and connection
    revocations remain processable while collection is closed.
    """
    return False


def process_business_update(c, source, payload):
    try:
        event = parse_business_update(payload)
    except ValueError as e:
        if "Only private business chats are supported" in str(e):
            return {"status": "unsupported_chat_type"}
        return {"status": "discarded"}

    user_id = source["user_id"]
    source_id = source["id"]

    options = c.execute(
        "SELECT enabled, agent_channels FROM source_options WHERE source_id=? AND user_id=?",
        (source_id, user_id),
    ).fetchone()
    if not options or not options["enabled"]:
        return {"status": "discarded"}

    secret_row = c.execute(
        "SELECT ciphertext FROM source_secrets WHERE source_id=? AND user_id=?",
        (source_id, user_id),
    ).fetchone()
    if not secret_row:
        return {"status": "discarded"}
    current_secret_hash = hashlib.sha256(secret_row["ciphertext"].encode()).hexdigest()

    binding = c.execute(
        "SELECT * FROM telegram_business_bindings WHERE user_id=? AND source_id=?",
        (user_id, source_id),
    ).fetchone()
    if not binding or binding["revoked"]:
        return {"status": "binding_not_active"}

    if binding["source_secret_hash"] != current_secret_hash:
        revoke_for_source(c, user_id, source_id)
        changed(c, user_id, "telegram_business.revoked", source_id)
        return {"status": "binding_revoked"}

    try:
        agent_channels = json.loads(options["agent_channels"])
        current_source = c.execute(
            "SELECT channels FROM sources WHERE id=? AND user_id=? AND platform='telegram'",
            (source_id, user_id),
        ).fetchone()
        if not current_source:
            return {"status": "discarded"}
        source_channels = json.loads(current_source["channels"])
        if (
            binding["owner_chat_id"] not in agent_channels
            or binding["owner_chat_id"] not in source_channels
        ):
            raise ValueError()
    except (TypeError, ValueError):
        revoke_for_source(c, user_id, source_id)
        changed(c, user_id, "telegram_business.revoked", source_id)
        return {"status": "owner_unlinked"}

    conn_hash = hashlib.sha256(event.connection_id.encode()).hexdigest()
    if conn_hash != binding["connection_hash"]:
        return {"status": "connection_mismatch"}

    if event.kind == "business_connection":
        if not event.enabled:
            revoke_for_source(c, user_id, source_id)
            changed(c, user_id, "telegram_business.revoked", source_id)
            return {"status": "connection_disabled"}
        if (
            str(event.owner_chat_id) != binding["owner_chat_id"]
            or str(event.owner_telegram_id) != binding["owner_chat_id"]
        ):
            revoke_for_source(c, user_id, source_id)
            changed(c, user_id, "telegram_business.revoked", source_id)
            return {"status": "owner_mismatch"}
        return {"status": "connection_active"}

    if event.kind == "deleted_business_messages":
        deleted_count = 0
        for msg_id in event.message_ids:
            event_id = f"tb:{event.connection_id}:{event.chat_id}:{msg_id}"
            if _retire_event(c, user_id, source_id, event_id):
                deleted_count += 1
        changed(c, user_id, "telegram_business.deleted", source_id)
        return {"status": "deleted", "count": deleted_count}

    # Receiving private messages requires a separate per-binding opt-in; merely
    # configuring a Business connection or rule is not permission to retain them.
    # Edited events still retire existing data while new collection is disabled.
    if event.kind == "business_message" and not _collection_permitted():
        return {"status": "collection_disabled"}

    msg = payload[event.kind]
    if not isinstance(msg, dict):
        return {"status": "discarded"}
    raw_text = msg.get("text") or msg.get("caption") or ""
    if not isinstance(raw_text, str):
        raw_text = ""
    date_val = msg.get("date")
    if isinstance(date_val, int) and date_val > 0:
        occurred_at = datetime.fromtimestamp(date_val, timezone.utc)
    else:
        occurred_at = datetime.now(timezone.utc)
    msg_id = event.message_ids[0]
    event_id = f"tb:{event.connection_id}:{event.chat_id}:{msg_id}"

    # Until edit ordering is durable, discard edited content and invalidate all
    # derived data. A late original or edit must never revive the old message.
    if event.kind == "edited_business_message":
        _retire_event(c, user_id, source_id, event_id)
        changed(c, user_id, "telegram_business.revoked_by_edit", source_id)
        return {"status": "revoked_by_edit"}
    if c.execute(
        "SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind=? AND origin_id=?",
        (user_id, "telegram_business_event", _event_marker(source_id, event_id)),
    ).fetchone():
        return {"status": "retired"}

    try:
        rules = json.loads(decrypt(binding["rules_cipher"]))
    except Exception:
        return {"status": "rule_mismatch"}
    rule = next((r for r in rules if r.get("chat_id") == str(event.chat_id)), None)
    if not rule:
        return {"status": "chat_not_allowed"}

    sender = msg.get("from")
    sender_id = str(sender.get("id")) if isinstance(sender, dict) else None
    outgoing = sender_id == binding["owner_chat_id"]

    matches_rule = matches(rule, raw_text, outgoing)

    if not matches_rule:
        return {"status": "rule_mismatch"}

    existing = c.execute(
        "SELECT id FROM messages WHERE source_id=? AND event_id=?",
        (source_id, event_id),
    ).fetchone()
    if existing:
        return {"id": existing["id"], "status": "duplicate"}

    ident = str(uuid4())
    scrubbed = scrub(raw_text)
    c.execute(
        "INSERT INTO messages VALUES(?,?,?,?,?) ON CONFLICT(source_id,event_id) DO NOTHING",
        (ident, user_id, source_id, event_id, scrubbed),
    )
    saved = c.execute(
        "SELECT id FROM messages WHERE source_id=? AND event_id=?", (source_id, event_id)
    ).fetchone()["id"]
    if saved != ident:
        return {"id": saved, "status": "duplicate"}

    c.execute(
        "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
        (
            ident,
            user_id,
            str(event.chat_id),
            str(msg_id),
            occurred_at.isoformat(),
            "business",
        ),
    )
    changed(c, user_id, "telegram_business.message", source_id)
    return {"id": ident, "status": "accepted"}


def ingest_business_update(source, payload):
    with db(write=True) as c:
        revision(c, source["user_id"])
        return process_business_update(c, source, payload)
