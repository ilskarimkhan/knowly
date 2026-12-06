"""Explicit, resumable document extraction API; each provider call is one span.

This API reports text coverage, not model recall. It does not auto-apply tasks.
"""

import hashlib
import json
import time
from datetime import datetime, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.agent import cached_response, document_context, proposal_view, valid_evidence
from app.ai import ai, pre_wire_guard
from app.continuation import digest, finalize, release, reserve
from app.db import db, revision
from app.document_coverage import summary
from app.extraction_prompts import AGENT_INSTRUCTION, agent_payload
from app.models import AgentReply
from app.planner import load_schedule
from app.provenance import document_agent_origins
from app.runtime import CLOUD_PROVIDERS, choose_provider, preferences, require_cloud_grant


def request_fingerprint(document_id, document, coverage, provider):
    raw = json.dumps(
        {
            "operation": "document_extract_next",
            "document_id": document_id,
            "digest": digest(document["text"]),
            "document_name": document["name"],
            "coverage": coverage,
            "provider": provider,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def source(c, user, document_id):
    document = document_context(c, user, document_id, allow_long=True)
    row = c.execute(
        "SELECT preview FROM documents WHERE id=? AND user_id=?", (document_id, user)
    ).fetchone()
    return document, summary(json.loads(row["preview"]))


def _cached(c, user, stored, fingerprint):
    result = json.loads(stored)
    if (
        result.get("continuation_request") is not True
        or result.get("request_fingerprint") != fingerprint
    ):
        raise HTTPException(409, "Request ID already used for different input")
    return cached_response(c, user, stored, fingerprint)


def _reply(c, user, request_id, result):
    c.execute(
        "INSERT INTO conversations VALUES(?,?,?,?)",
        (str(uuid4()), user, request_id, json.dumps(result, ensure_ascii=False)),
    )


def require_binding(c, user, document_id, binding):
    if binding is None:
        return
    from app.telegram_navigation import access

    if not access(c, user, *binding):
        raise HTTPException(403, "Telegram chat is not linked")
    policy = c.execute(
        "SELECT source_id,channel_id FROM document_policy WHERE user_id=? AND document_id=?",
        (user, document_id),
    ).fetchone()
    if not policy or (
        policy["source_id"] is not None
        and (policy["source_id"], policy["channel_id"]) != tuple(binding)
    ):
        raise HTTPException(403, "Document is not available in this chat")


async def extract_next(user, document_id, body, *, binding=None):
    with db(write=True) as c:
        base = revision(c, user)
        require_binding(c, user, document_id, binding)
        document, coverage = source(c, user, document_id)
        fingerprint = request_fingerprint(document_id, document, coverage, body.provider)
        existing = c.execute(
            "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
            (user, body.request_id),
        ).fetchone()
        if existing:
            return _cached(c, user, existing["response"], fingerprint)
        pending = c.execute(
            "SELECT p.id FROM extraction_receipts r JOIN extraction_sessions s ON s.user_id=r.user_id AND s.document_id=r.document_id AND s.digest=r.digest JOIN proposals p ON p.id=r.proposal_id AND p.user_id=r.user_id WHERE r.user_id=? AND r.document_id=? AND r.digest=? AND p.status='pending' ORDER BY r.start_offset LIMIT 1",
            (user, document_id, digest(document["text"])),
        ).fetchone()
        if pending:
            return {
                "status": "needs_review",
                "proposal_id": pending["id"],
                "message": "Сначала проверьте, подтвердите или отмените предыдущее предложение.",
                "coverage": coverage,
                "recall_verified": False,
            }
        lease = reserve(
            c, user, document_id, document["text"], body.request_id, fingerprint=fingerprint
        )
        if lease["status"] in ("completed", "split") and lease.get("replayed"):
            # A receipt without its atomic response indicates inconsistent data.
            raise HTTPException(409, "Saved extraction response is unavailable")
        if lease["status"] != "leased":
            return {**lease, "coverage": coverage, "recall_verified": False}
        try:
            zone = load_schedule(c, user).timezone
        except HTTPException:
            zone = "Asia/Qyzylorda"

    complete = False
    try:
        provider = choose_provider(user, body.provider, "extraction")
        profile = preferences(user) if provider in CLOUD_PROVIDERS else None

        def check_pre_wire():
            from app.privacy import active

            with db() as c:
                active(c, user)
                require_binding(c, user, document_id, binding)
                current_document, current_coverage = source(c, user, document_id)
                current = c.execute(
                    "SELECT revision FROM user_state WHERE user_id=?", (user,)
                ).fetchone()
                if (
                    not current
                    or current["revision"] != base
                    or current_document != document
                    or current_coverage != coverage
                ):
                    raise HTTPException(409, "Document or plan changed; retry extraction")

        with pre_wire_guard(check_pre_wire):
            model_reply = await ai.generate(
                user,
                provider,
                AgentReply,
                AGENT_INSTRUCTION,
                agent_payload(
                    "Извлеки учебные задания из этого фрагмента документа.",
                    [],
                    0,
                    None,
                    [],
                    datetime.now(timezone.utc).astimezone(ZoneInfo(zone)).isoformat(),
                    zone,
                    {
                        "name": document["name"],
                        "text": lease["text"],
                        "coverage": coverage,
                    },
                ),
                purpose="extraction",
            )
        from app.extraction_uncertainty import protect_action

        model_reply = model_reply.model_copy(
            update={"actions": [protect_action(action) for action in model_reply.actions]}
        )
        offsets = []
        if len(model_reply.actions) < 8:
            for action in model_reply.actions:
                if action.tool not in ("create_task", "update_task") or (
                    action.tool == "create_task" and action.task.message_id
                ):
                    raise HTTPException(
                        422, "Document extraction can only propose create or update tasks"
                    )
                if not valid_evidence(action.evidence, lease["text"]):
                    raise HTTPException(502, {"code": "INVALID_DOCUMENT_EVIDENCE"})
                relative = lease["text"].find(action.evidence)
                if lease["text"].find(action.evidence, relative + 1) >= 0:
                    raise HTTPException(422, {"code": "AMBIGUOUS_DOCUMENT_EVIDENCE"})
                offsets.append(lease["start"] + relative)

        if profile is not None:
            require_cloud_grant(user, provider, "extraction")

        with db(write=True) as c:
            current = revision(c, user)
            require_binding(c, user, document_id, binding)
            if profile is not None:
                current_profile = c.execute(
                    "SELECT * FROM runtime_preferences WHERE user_id=?", (user,)
                ).fetchone()
                grant = c.execute(
                    "SELECT expires_at FROM cloud_grants WHERE user_id=? AND provider=? AND purpose='extraction'",
                    (user, provider),
                ).fetchone()
                if (
                    not current_profile
                    or dict(current_profile) != profile
                    or not grant
                    or grant["expires_at"] <= time.time()
                ):
                    raise HTTPException(403, {"code": "CLOUD_CONSENT_REQUIRED"})
            current_doc, current_coverage = source(c, user, document_id)
            if current != base or current_doc != document or current_coverage != coverage:
                raise HTTPException(409, "Document or plan changed; retry extraction")
            existing = c.execute(
                "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
                (user, body.request_id),
            ).fetchone()
            if existing:
                return _cached(c, user, existing["response"], fingerprint)
            proposal_id = None
            actions = [action.model_dump(mode="json") for action in model_reply.actions]
            origins = document_agent_origins(c, user, document_id)
            if 0 < len(actions) < 8:
                proposal_id = str(uuid4())
                envelope = {
                    "document_id": document_id,
                    "context_documents": [document_id],
                    "context_origins": origins,
                    "actions": actions,
                    "corrections": {},
                    "continuation": {
                        "digest": lease["digest"],
                        "start": lease["start"],
                        "end": lease["end"],
                        "evidence_offsets": offsets,
                    },
                }
                c.execute(
                    "INSERT INTO proposals VALUES(?,?,?,?,?)",
                    (proposal_id, user, base, json.dumps(envelope, ensure_ascii=False), "pending"),
                )
                c.execute(
                    "INSERT INTO proposal_details(proposal_id,user_id,version) VALUES(?,?,0)",
                    (proposal_id, user),
                )
            state = finalize(
                c,
                user,
                document_id,
                document["text"],
                body.request_id,
                lease,
                len(actions),
                proposal_id,
            )
            if state["status"] != "completed":
                actions = []
            result = {
                "status": state["status"],
                "reply": model_reply.reply
                if state["status"] == "completed"
                else "Этот фрагмент слишком плотный. Продолжите обработку уменьшенных частей.",
                "actions": actions,
                "proposal_id": proposal_id,
                "base_revision": base,
                "range": {"start": lease["start"], "end": lease["end"]},
                "progress": state["progress"],
                "coverage": coverage,
                "recall_verified": False,
                "context_documents": [document_id],
                "context_origins": origins,
                "request_fingerprint": fingerprint,
                "continuation_request": True,
            }
            if proposal_id:
                proposal = proposal_view(c, user, proposal_id)
                result.update(
                    proposal_status=proposal["status"],
                    proposal_version=proposal["version"],
                    issues=proposal["issues"],
                )
            _reply(c, user, body.request_id, result)
        complete = True
        return result
    finally:
        if not complete:
            with db(write=True) as c:
                release(c, user, document_id, body.request_id, lease["token"])
