"""Explicit, reviewable message drafts and delivery receipts.

A draft is stored in the existing private proposal table. A separate confirmation
is required; the ordinary task proposal endpoint cannot apply these drafts.
"""

import hashlib
import json
import os
import time
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException

from app.db import db, revision
from app.provenance import require, response_origins
from app.security import decrypt, encrypt


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def target(c, user, source_id, channel):
    row = c.execute(
        "SELECT s.id,s.platform,s.channels,o.enabled FROM sources s JOIN source_options o "
        "ON o.source_id=s.id AND o.user_id=s.user_id WHERE s.id=? AND s.user_id=?",
        (source_id, user),
    ).fetchone()
    if not row or not row["enabled"] or channel not in json.loads(row["channels"]):
        raise HTTPException(403, "Destination is not enabled and explicitly allowed")
    return dict(row)


def _load(c, user, ident):
    row = c.execute(
        "SELECT status,actions FROM proposals WHERE id=? AND user_id=?", (ident, user)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Message draft not found")
    try:
        env = json.loads(row["actions"])
        draft = json.loads(decrypt(env["message_draft_ciphertext"]))
        if not isinstance(draft, dict) or digest(draft["content"]) != draft["digest"]:
            raise ValueError()
        return row, draft
    except (KeyError, TypeError, ValueError):
        raise HTTPException(404, "Message draft not found") from None


def _conversation_current(c, user, draft):
    """Revalidate a derived reply without trusting the draft's copy of its sources."""
    content = draft["content"]
    request_id = content.get("conversation_request_id")
    if not request_id:
        return True
    from app.agent import decode_response

    row = c.execute(
        "SELECT response FROM conversations WHERE user_id=? AND request_id=?", (user, request_id)
    ).fetchone()
    if not row:
        return False
    try:
        response = decode_response(row["response"])
        if response.get("reply") != content.get("text"):
            return False
        if "search_sources" in response:
            from app.search_snapshot import current, make

            guard = make(response["search_sources"])
            return draft.get("search_snapshot") == guard and current(c, user, guard)
        return "search_snapshot" not in draft
    except HTTPException as error:
        if error.status_code in (403, 404, 409):
            return False
        raise
    except (ValueError, TypeError, AttributeError):
        return False


def create(user, body, *, binding=None, message_id=None):
    from app.agent import check_context_documents, decode_response

    content = {
        "source_id": body.source_id,
        "channel_id": body.channel_id,
        "text": body.text,
        "conversation_request_id": body.conversation_request_id,
    }
    signature = digest(content)
    ident = str(uuid5(NAMESPACE_URL, "knowly:message-draft:" + user + ":" + body.request_id))
    with db(write=True) as c:
        base = revision(c, user)
        if binding:
            from app.telegram_ui import bound

            if not bound(c, user, *binding) or body.source_id != binding[0]:
                raise HTTPException(403, "Private chat is no longer bound")
        existing = c.execute(
            "SELECT id FROM proposals WHERE id=? AND user_id=?", (ident, user)
        ).fetchone()
        if existing:
            _, saved = _load(c, user, ident)
            if saved["digest"] != signature:
                raise HTTPException(409, "Request ID already used for different draft")
            return view(c, user, ident)
        destination = target(c, user, body.source_id, body.channel_id)
        origins = []
        search_guard = None
        if message_id:
            from app.provenance import origins_for

            message = c.execute(
                "SELECT m.source_id,d.channel_id FROM messages m JOIN message_details d "
                "ON d.message_id=m.id AND d.user_id=m.user_id WHERE m.id=? AND m.user_id=?",
                (message_id, user),
            ).fetchone()
            if (
                not binding
                or not message
                or (message["source_id"], message["channel_id"]) != binding
            ):
                raise HTTPException(403, "Message origin is not bound")
            origins = origins_for(c, user, "message", message_id)
            require(c, user, origins)
        if body.conversation_request_id:
            row = c.execute(
                "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
                (user, body.conversation_request_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Conversation not found")
            response = decode_response(row["response"])
            if response.get("reply") != body.text:
                raise HTTPException(409, "Conversation reply changed or text was edited")
            check_context_documents(c, user, response.get("context_documents"))
            from app.provenance import normalize

            origins = normalize(origins + response_origins(response))
            require(c, user, origins)
            if "search_sources" in response:
                from app.search_snapshot import current, make

                search_guard = make(response["search_sources"])
                if not current(c, user, search_guard):
                    raise HTTPException(409, {"code": "SEARCH_SOURCE_CHANGED"})
        now = time.time()
        draft = {
            "content": content,
            "digest": signature,
            "origins": origins,
            "platform": destination["platform"],
            "created_at": now,
            "expires_at": now + 600,
            **({"search_snapshot": search_guard} if search_guard is not None else {}),
        }
        c.execute(
            "INSERT INTO proposals VALUES(?,?,?,?,?)",
            (
                ident,
                user,
                base,
                json.dumps(
                    {"message_draft_ciphertext": encrypt(json.dumps(draft)), "created_at": now}
                ),
                "pending",
            ),
        )
        return view(c, user, ident)


def _delivery(c, user, draft):
    if not draft.get("job_id"):
        return None
    row = c.execute(
        "SELECT status,result FROM jobs WHERE id=? AND user_id=?", (draft["job_id"], user)
    ).fetchone()
    if not row:
        return None
    try:
        result = json.loads(row["result"]) if row["result"] else None
    except (TypeError, ValueError):
        result = None
    return {"status": row["status"], "result": result}


def _delivery_state(status, draft, delivery):
    """Describe what is known without equating provider acceptance with reading."""
    if status == "pending" and not delivery:
        return "expired" if draft["expires_at"] <= time.time() else "awaiting_confirmation"
    if status == "cancelled":
        return "cancelled" if not delivery or delivery["status"] == "cancelled" else "unknown"
    if status != "applied" or not delivery:
        return "unknown"
    if delivery["status"] == "completed":
        result = delivery.get("result")
        result_status = result.get("status") if isinstance(result, dict) else None
        if result_status == "sent":
            return "accepted_by_provider"
        if result_status == "discarded":
            return "not_sent"
        return "unknown"
    return {
        "pending": "queued",
        "running": "sending",
        "cancelled": "cancelled",
        "failed": "failed",
        "delivery_unknown": "unknown",
    }.get(delivery["status"], "unknown")


def receipt(c, user, ident, *, binding=None):
    """Return only an owner-scoped delivery state even when content is inaccessible."""
    from app.privacy import active

    active(c, user)
    row, draft = _load(c, user, ident)
    if binding:
        from app.telegram_ui import bound

        if not bound(c, user, *binding) or draft["content"]["source_id"] != binding[0]:
            raise HTTPException(403, "Private chat is no longer bound")
    delivery = _delivery(c, user, draft)
    state = _delivery_state(row["status"], draft, delivery)
    return {"id": ident, "status": row["status"], "delivery_state": state, "content_redacted": True}


def view(c, user, ident):
    row, draft = _load(c, user, ident)
    require(c, user, draft["origins"])
    if not _conversation_current(c, user, draft):
        raise HTTPException(409, {"code": "SEARCH_SOURCE_CHANGED"})
    delivery = _delivery(c, user, draft)
    return {
        "id": ident,
        "status": row["status"],
        "digest": draft["digest"],
        "content": draft["content"],
        "platform": draft["platform"],
        "created_at": draft["created_at"],
        "expires_at": draft["expires_at"],
        "context_origins": draft["origins"],
        "delivery": delivery,
        "delivery_state": _delivery_state(row["status"], draft, delivery),
    }


def confirm(user, ident, expected_digest, *, binding=None):
    from app.runtime import require_network
    from app.service import enqueue

    require_network(user)
    with db(write=True) as c:
        revision(c, user)
        row, draft = _load(c, user, ident)
        if binding:
            from app.telegram_ui import bound

            if not bound(c, user, *binding) or binding[0] != draft["content"]["source_id"]:
                raise HTTPException(403, "Private chat is no longer bound")
        if draft["digest"] != expected_digest:
            raise HTTPException(409, "Draft changed; review it again")
        if row["status"] == "applied":
            return view(c, user, ident)
        if row["status"] != "pending" or draft["expires_at"] <= time.time():
            raise HTTPException(409, "Draft expired or cancelled")
        require(c, user, draft["origins"])
        content = draft["content"]
        if not _conversation_current(c, user, draft):
            raise HTTPException(409, {"code": "SEARCH_SOURCE_CHANGED"})
        destination = target(c, user, content["source_id"], content["channel_id"])
        if destination["platform"] != draft["platform"]:
            raise HTTPException(409, "Destination changed; review again")
        compact = os.getenv("KNOWLY_COMPACT_DRAFT_JOBS", "0")
        if compact not in ("0", "1"):
            raise HTTPException(503, "Invalid draft queue configuration")
        payload = (
            {"message_draft_id": ident, "draft_payload_version": 2}
            if compact == "1"
            else {
                "source_id": content["source_id"],
                "channel_id": content["channel_id"],
                "text": content["text"],
                "context_origins": draft["origins"],
                "message_draft_id": ident,
                "reply_markup": {"inline_keyboard": []},
            }
        )
        job = enqueue(
            c,
            user,
            "reply",
            payload,
            "agent-message:" + ident,
        )
        draft["job_id"] = job
        c.execute(
            "UPDATE proposals SET status='applied',actions=? WHERE id=? AND user_id=?",
            (
                json.dumps(
                    {
                        "message_draft_ciphertext": encrypt(json.dumps(draft)),
                        "created_at": draft["created_at"],
                    }
                ),
                ident,
                user,
            ),
        )
        return view(c, user, ident)


def history(user):
    """Recent owner-only receipts. Revoked content is omitted, not re-exposed."""
    with db(read_only=True) as c:
        expr = (
            "actions::jsonb->>'created_at'"
            if c.postgres
            else "json_extract(actions,'$.created_at')"
        )
        marker = (
            "jsonb_exists(actions::jsonb,'message_draft_ciphertext')"
            if c.postgres
            else "json_type(actions,'$.message_draft_ciphertext') IS NOT NULL"
        )
        rows = c.execute(
            "SELECT id,status FROM proposals WHERE user_id=? AND "
            + marker
            + " ORDER BY CAST("
            + expr
            + " AS DOUBLE PRECISION) DESC,id DESC LIMIT 50",
            (user,),
        ).fetchall()
        items = []
        for row in rows:
            try:
                items.append(view(c, user, row["id"]))
            except HTTPException as error:
                if error.status_code not in (403, 409):
                    raise
                items.append(receipt(c, user, row["id"]))
        return {"items": items}


def latest_active(c, user, source_id=None):
    expr = "actions::jsonb->>'created_at'" if c.postgres else "json_extract(actions,'$.created_at')"
    marker = (
        "jsonb_exists(actions::jsonb,'message_draft_ciphertext')"
        if c.postgres
        else "json_type(actions,'$.message_draft_ciphertext') IS NOT NULL"
    )
    rows = c.execute(
        "SELECT id,status FROM proposals WHERE user_id=? AND status IN ('pending', 'applied') AND "
        + marker
        + " ORDER BY CAST("
        + expr
        + " AS DOUBLE PRECISION) DESC,id DESC LIMIT 10",
        (user,),
    ).fetchall()
    for row in rows:
        try:
            _, draft = _load(c, user, row["id"])
            if source_id is None or draft["content"]["source_id"] == source_id:
                return row["id"]
        except Exception:
            continue
    return None


def cancel(user, ident, *, binding=None):
    with db(write=True) as c:
        revision(c, user)
        row, draft = _load(c, user, ident)
        if binding:
            from app.telegram_ui import bound

            if not bound(c, user, *binding) or binding[0] != draft["content"]["source_id"]:
                raise HTTPException(403, "Private chat is no longer bound")
        if row["status"] == "cancelled":
            return {"status": "cancelled"}
        if row["status"] == "applied":
            updated = c.execute(
                "UPDATE jobs SET status='cancelled',payload='{}' WHERE id=? AND user_id=? AND status='pending'",
                (draft.get("job_id"), user),
            )
            if updated.rowcount != 1:
                raise HTTPException(409, "Delivery has started or finished; cannot recall it")
        elif row["status"] != "pending":
            raise HTTPException(409, "Draft cannot be cancelled")
        c.execute("UPDATE proposals SET status='cancelled' WHERE id=? AND user_id=?", (ident, user))
        return {"status": "cancelled"}


def delivery_context(user, payload, job_id):
    """Recheck approval, exact content, provenance and destination before each send."""
    from app.privacy import active
    from app.provenance import allowed
    from app.runtime import require_network
    from app.security import decrypt

    try:
        require_network(user)
        with db(read_only=True) as c:
            active(c, user)
            row, draft = _load(c, user, payload.get("message_draft_id"))
            content = draft["content"]
            compact = "draft_payload_version" in payload
            if compact and (
                type(payload["draft_payload_version"]) is not int
                or payload["draft_payload_version"] != 2
                or set(payload) != {"message_draft_id", "draft_payload_version"}
            ):
                return None
            if (
                row["status"] != "applied"
                or draft.get("job_id") != job_id
                or draft["expires_at"] <= time.time()
                or not allowed(c, user, draft["origins"])
                or not _conversation_current(c, user, draft)
                or (
                    not compact
                    and any(
                        payload.get(key) != content[key]
                        for key in ("source_id", "channel_id", "text")
                    )
                )
                or (not compact and payload.get("context_origins") != draft["origins"])
            ):
                return None
            source = target(c, user, content["source_id"], content["channel_id"])
            if source["platform"] != draft["platform"]:
                return None
            secret = c.execute(
                "SELECT ciphertext FROM source_secrets WHERE user_id=? AND source_id=?",
                (user, source["id"]),
            ).fetchone()
            if not secret:
                return None
            return (
                {
                    "id": source["id"],
                    "user_id": user,
                    "platform": source["platform"],
                    "channels": source["channels"],
                },
                json.loads(decrypt(secret["ciphertext"])),
                {"channel_id": content["channel_id"], "text": content["text"]},
            )
    except HTTPException as error:
        if error.status_code in (403, 404, 409):
            return None
        raise
