"""Build a user-authored, source-backed proposal without invoking a model."""

import hashlib
import hmac
import json
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException

from app.db import db, revision
from app.models import Action, TaskDraft
from app.source_message_qa import _authorize, _load, review_token


def create(user, binding, message_id, seen_token, request_id, title, quote):
    source, channel, init_data = binding
    ident = str(uuid5(NAMESPACE_URL, f"knowly:manual-source-proposal:{user}:{request_id}"))
    fingerprint = hashlib.sha256(
        json.dumps(
            [source, channel, message_id, seen_token, title, quote],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    with db(write=True) as c:
        base_revision = revision(c, user)
        _authorize(c, user, source, channel, init_data)
        message, origins = _load(c, user, source, message_id)
        if not hmac.compare_digest(review_token(user, binding, message, origins), seen_token):
            raise HTTPException(409, {"code": "SOURCE_MESSAGE_CHANGED"})
        if not quote.strip() or quote not in message["text"]:
            raise HTTPException(422, {"code": "INVALID_SOURCE_EVIDENCE"})
        existing = c.execute(
            "SELECT user_id,actions,status FROM proposals WHERE id=?", (ident,)
        ).fetchone()
        if existing:
            try:
                old = json.loads(existing["actions"])
            except (TypeError, ValueError):
                raise HTTPException(409, "Request ID is unavailable") from None
            if (
                existing["user_id"] != user
                or not isinstance(old, dict)
                or old.get("manual_request_hash") != fingerprint
            ):
                raise HTTPException(409, "Request ID already used with different input")
            return {"proposal_id": ident, "status": existing["status"], "reused": True}
        draft = TaskDraft(title=title, subject="Общее")
        action = Action(
            tool="create_task",
            task=draft,
            evidence=quote,
            uncertain_fields=["deadline", "duration_minutes"],
        )
        envelope = {
            "document_id": None,
            "source_message_id": message_id,
            "source_text_sha256": hashlib.sha256(message["text"].encode()).hexdigest(),
            "context_documents": sorted({o["id"] for o in origins if o["kind"] == "document"}),
            "context_origins": origins,
            "actions": [action.model_dump(mode="json")],
            "corrections": {},
            "source_values": draft.model_dump(mode="json"),
            "deadline_spans": [],
            "manual_request_hash": fingerprint,
        }
        c.execute(
            "INSERT INTO proposals VALUES(?,?,?,?,?)",
            (ident, user, base_revision, json.dumps(envelope), "pending"),
        )
        c.execute(
            "INSERT INTO proposal_details(proposal_id,user_id,version) VALUES(?,?,0)",
            (ident, user),
        )
        return {"proposal_id": ident, "status": "pending", "reused": False}
