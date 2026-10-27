import hashlib
import json
from datetime import datetime, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.ai import ai
from app.db import changed, db, revision
from app.extraction_prompts import AGENT_INSTRUCTION, agent_payload
from app.models import Action, AgentReply, Task, TaskDraft
from app.planner import load_schedule, tasks_for
from app.provenance import (
    Reader,
    add_origins,
    document_origin,
    normalize,
    origins_for,
    response_origins,
)
from app.provenance import (
    allowed as origins_allowed,
)
from app.provenance import (
    require as require_origins,
)
from app.security import scrub
from app.service import add_task, owned_task, preview, set_status


def permitted_documents(c, user):
    return {
        row["id"]
        for row in c.execute("SELECT id FROM documents WHERE user_id=?", (user,)).fetchall()
        if origins_allowed(c, user, [document_origin(row["id"])])
    }


def request_fingerprint(body, document_id):
    return hashlib.sha256(
        json.dumps(
            {"text": body.text, "provider": body.provider, "document_id": document_id},
            ensure_ascii=False,
            sort_keys=True,
        ).encode()
    ).hexdigest()


def check_context_documents(c, user, related):
    if not isinstance(related, list) or not all(isinstance(i, str) for i in related):
        raise HTTPException(409, "Stored response provenance cannot be verified")
    require_origins(c, user, [document_origin(ident, "source") for ident in related])


def cached_response(c, user, value, fingerprint):
    result = json.loads(value)
    if result.get("request_fingerprint", fingerprint) != fingerprint:
        raise HTTPException(409, "Request ID already used for different input")
    related = result.get("context_documents")
    # Old responses without provenance cannot safely be replayed after revocation.
    check_context_documents(c, user, related)
    require_origins(c, user, response_origins(result))
    return result


def valid_evidence(quote, text):
    return bool(quote and quote.strip() and quote in text)


def document_context(c, user, document_id, *, allow_long=False):
    row = c.execute(
        "SELECT name,text,preview FROM documents WHERE id=? AND user_id=?",
        (document_id, user),
    ).fetchone()
    if not row:
        raise HTTPException(403, {"code": "DOCUMENT_PERMISSION_REQUIRED"})
    require_origins(c, user, [document_origin(document_id)])
    from app.document_coverage import require_complete

    require_complete(json.loads(row["preview"]))
    if len(row["text"]) > (200000 if allow_long else 20000):
        raise HTTPException(413, "Document too long for agent extraction")
    return {"name": row["name"], "text": row["text"]}


async def chat(user, body, document_id=None, message_id=None):
    document = None
    fingerprint = request_fingerprint(body, document_id)
    with db() as c:
        if document_id:
            document = document_context(c, user, document_id)
        existing = c.execute(
            "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
            (user, body.request_id),
        ).fetchone()
        if existing:
            return cached_response(c, user, existing["response"], fingerprint)
        base = revision(c, user)
        policies = Reader(c, user)
        tasks = tasks_for(c, user)
        origins = {t["id"]: policies.for_task(t["id"]) for t in tasks}
        tasks = [t for t in tasks if policies.allowed(origins[t["id"]])]
        tasks_omitted = max(0, len(tasks) - 60)
        tasks = sorted(tasks, key=lambda task: task["deadline"])[:60]
        visible = {t["id"] for t in tasks}
        context_origins = [o for t in tasks for o in origins[t["id"]]]
        if document_id:
            context_origins.append(document_origin(document_id))
        if message_id:
            context_origins.extend(origins_for(c, user, "message", message_id))
            policies.require(context_origins)
        try:
            schedule = load_schedule(c, user)
            day = datetime.now(timezone.utc).astimezone(ZoneInfo(schedule.timezone)).date()
            plan = preview(c, user, day)
            plan["steps"] = [s for s in plan["steps"] if s["task_id"] in visible]
            plan["unscheduled"] = [s for s in plan["unscheduled"] if s["task_id"] in visible]
        except HTTPException:
            plan = None
        zone = schedule.timezone if plan is not None else "Asia/Qyzylorda"
        history = c.execute(
            "SELECT c.response,t.request_text FROM conversation_turns t JOIN conversations c ON c.id=t.conversation_id AND c.user_id=t.user_id WHERE t.user_id=? ORDER BY t.turn_number DESC LIMIT 5",
            (user,),
        ).fetchall()
        filtered_history = []
        for row in history:
            related = response_origins(json.loads(row["response"]))
            if policies.allowed(related):
                try:
                    normalize(context_origins + related)
                except HTTPException:
                    continue
                filtered_history.append(row)
                context_origins.extend(related)
        history = filtered_history
        context_origins = normalize(context_origins)
        context_documents = {o["id"] for o in context_origins if o["kind"] == "document"}
    response = await ai.generate(
        user,
        body.provider,
        AgentReply,
        AGENT_INSTRUCTION,
        agent_payload(
            scrub(body.text),
            tasks,
            tasks_omitted,
            plan,
            [
                {
                    "user": h["request_text"][:1200],
                    "assistant": json.loads(h["response"])["reply"][:1200],
                }
                for h in reversed(history)
            ],
            datetime.now(timezone.utc).astimezone(ZoneInfo(zone)).isoformat(),
            zone,
            document,
        ),
        purpose="extraction" if document else "chat",
    )
    with db(write=True) as c:
        revision(c, user)
        Reader(c, user).require(context_origins)
        if document_id:
            current_document = document_context(c, user, document_id)
            if current_document != document:
                raise HTTPException(409, "Document changed; request extraction again")
        existing = c.execute(
            "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
            (user, body.request_id),
        ).fetchone()
        if existing:
            return cached_response(c, user, existing["response"], fingerprint)
        for action in response.actions:
            if document and action.tool != "create_task":
                raise HTTPException(422, "Document extraction may only propose new tasks")
            if action.tool != "create_task":
                owned_task(c, user, action.task_id)
            elif action.task.message_id:
                raise HTTPException(422, "Agent cannot assign source message IDs")
            if document and not valid_evidence(action.evidence, document["text"]):
                raise HTTPException(502, {"code": "INVALID_DOCUMENT_EVIDENCE"})
        result = {
            "reply": response.reply,
            "proposal_id": None,
            "base_revision": base,
            "actions": [a.model_dump(mode="json") for a in response.actions],
            "context_documents": sorted(context_documents),
            "context_origins": context_origins,
            "request_fingerprint": fingerprint,
        }
        if response.actions:
            ident = str(uuid4())
            result["proposal_id"] = ident
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (
                    ident,
                    user,
                    base,
                    json.dumps(
                        {
                            "document_id": document_id,
                            "context_documents": sorted(context_documents),
                            "context_origins": context_origins,
                            "actions": result["actions"],
                            "corrections": {},
                        }
                    ),
                    "pending",
                ),
            )
            c.execute(
                "INSERT INTO proposal_details(proposal_id,user_id,version) VALUES(?,?,0)",
                (ident, user),
            )
            view = proposal_view(c, user, ident)
            # Similar-task hints are policy-filtered dynamically on GET. Caching
            # them here would outlive permission revocation for their origins.
            result.update(
                {key: value for key, value in view.items() if key != "duplicate_suggestions"}
            )
        conversation_id = str(uuid4())
        c.execute(
            "INSERT INTO conversations VALUES(?,?,?,?)",
            (conversation_id, user, body.request_id, json.dumps(result)),
        )
        number = c.execute(
            "SELECT COALESCE(MAX(turn_number),0)+1 AS n FROM conversation_turns WHERE user_id=?",
            (user,),
        ).fetchone()["n"]
        c.execute(
            "INSERT INTO conversation_turns VALUES(?,?,?,?,?)",
            (
                conversation_id,
                user,
                scrub(body.text),
                datetime.now(timezone.utc).isoformat(),
                number,
            ),
        )
        return result


def apply_proposal(user, proposal_id, binding=None):
    with db(write=True) as c:
        current = revision(c, user)
        if binding:
            from app.telegram_ui import bound

            if not bound(c, user, *binding):
                raise HTTPException(403, "Private chat no longer bound")
        proposal = c.execute(
            "SELECT * FROM proposals WHERE id=? AND user_id=?", (proposal_id, user)
        ).fetchone()
        if not proposal:
            raise HTTPException(404, "Proposal not found")
        if proposal["status"] == "applied":
            details = c.execute(
                "SELECT applied_task_ids FROM proposal_details WHERE proposal_id=? AND user_id=?",
                (proposal_id, user),
            ).fetchone()
            return {
                "status": "applied",
                "revision": current,
                "task_ids": json.loads(details["applied_task_ids"]) if details else [],
            }
        if proposal["status"] != "pending":
            raise HTTPException(409, "Proposal cancelled")
        if current != proposal["base_revision"]:
            raise HTTPException(409, "Plan changed; request a new proposal")
        envelope = proposal_envelope(proposal["actions"])
        inherited_origins = check_proposal_context(c, user, proposal_id, envelope)
        document_id = envelope.get("document_id")
        document = proposal_document(c, user, envelope) if document_id else None
        source = source_proposal_context(c, user, envelope)
        actions = envelope["actions"]
        if any(action_issues(raw) for raw in actions):
            raise HTTPException(
                422,
                {"code": "PROPOSAL_NEEDS_REVIEW", "issues": [action_issues(a) for a in actions]},
            )
        created = []
        for index, raw in enumerate(actions):
            action = Action(**raw)
            if (document or source) and action.tool != "create_task":
                raise HTTPException(422, "Document extraction may only propose new tasks")
            if action.tool == "create_task":
                if action.task.message_id:
                    raise HTTPException(422, "Agent cannot assign source message IDs")
                if document and not valid_evidence(action.evidence, document["evidence_text"]):
                    raise HTTPException(422, {"code": "INVALID_DOCUMENT_EVIDENCE"})
                locator = (
                    evidence_locator(c, user, document_id, action.evidence) if document else None
                )
                if document and envelope.get("continuation"):
                    meta = envelope["continuation"]
                    offsets = meta.get("evidence_offsets")
                    if (
                        not isinstance(offsets, list)
                        or index >= len(offsets)
                        or type(offsets[index]) is not int
                    ):
                        raise HTTPException(422, {"code": "INVALID_DOCUMENT_EVIDENCE"})
                    position = offsets[index]
                    if (
                        not meta["start"] <= position < meta["end"]
                        or position + len(action.evidence) > meta["end"]
                        or document["text"][position : position + len(action.evidence)]
                        != action.evidence
                    ):
                        raise HTTPException(422, {"code": "INVALID_DOCUMENT_EVIDENCE"})
                    locator = f"Текст, символ {position + 1}"
                if source and not valid_evidence(action.evidence, source["text"]):
                    raise HTTPException(422, {"code": "INVALID_SOURCE_EVIDENCE"})
                task = Task(
                    **{**action.task.model_dump(), "message_id": source["id"] if source else None}
                )
                ident = add_task(
                    c,
                    user,
                    task,
                    "needs_review" if source else "scheduled",
                    envelope.get("confidence", 1),
                )
                created.append(ident)
                add_origins(c, user, "task", ident, inherited_origins)
                if source:
                    from app.source_evidence import save

                    save(
                        c,
                        user,
                        ident,
                        source["id"],
                        action.evidence,
                        proposal_id,
                        envelope.get("corrections", {}).get(str(index), []),
                    )
                    set_status(c, user, ident, "scheduled")
                changed(c, user, "task.updated", ident)
                if document:
                    c.execute("INSERT INTO task_lineage VALUES(?,?,?)", (ident, user, document_id))
                    c.execute(
                        "INSERT INTO task_evidence VALUES(?,?,?,?,?,?,?)",
                        (
                            ident,
                            user,
                            document_id,
                            proposal_id,
                            action.evidence,
                            locator,
                            json.dumps(envelope.get("corrections", {}).get(str(index), [])),
                        ),
                    )
            else:
                task = owned_task(c, user, action.task_id)
                add_origins(c, user, "task", action.task_id, inherited_origins)
                if action.tool == "resize_task":
                    c.execute(
                        "UPDATE tasks SET minutes=? WHERE id=? AND user_id=?",
                        (action.duration_minutes, action.task_id, user),
                    )
                if action.tool == "move_task":
                    if action.not_before >= datetime.fromisoformat(task["deadline"]):
                        raise HTTPException(422, "Move would pass deadline")
                    c.execute(
                        "UPDATE task_details SET not_before=? WHERE task_id=? AND user_id=?",
                        (
                            action.not_before.astimezone(timezone.utc).isoformat(),
                            action.task_id,
                            user,
                        ),
                    )
                if action.tool == "complete_task":
                    set_status(c, user, action.task_id, "completed")
                else:
                    changed(c, user, "task.updated", action.task_id)
        c.execute(
            "UPDATE proposals SET status='applied' WHERE id=? AND user_id=?", (proposal_id, user)
        )
        c.execute(
            "INSERT INTO proposal_details VALUES(?,?,0,?) ON CONFLICT(proposal_id) DO UPDATE SET applied_task_ids=excluded.applied_task_ids",
            (proposal_id, user, json.dumps(created)),
        )
        return {"status": "applied", "revision": revision(c, user), "task_ids": created}


def proposal_envelope(value):
    raw = json.loads(value)
    return raw if isinstance(raw, dict) else {"actions": raw, "corrections": {}}


def proposal_document(c, user, envelope):
    continuation = envelope.get("continuation")
    document = document_context(c, user, envelope["document_id"], allow_long=bool(continuation))
    text = document["text"]
    if continuation:
        if (
            not isinstance(continuation, dict)
            or continuation.get("digest") != hashlib.sha256(text.encode()).hexdigest()
            or type(continuation.get("start")) is not int
            or type(continuation.get("end")) is not int
            or not 0 <= continuation["start"] < continuation["end"] <= len(text)
            or continuation["end"] - continuation["start"] > 6000
        ):
            raise HTTPException(409, "Document or extraction range changed; request a new proposal")
        document["evidence_text"] = text[continuation["start"] : continuation["end"]]
    else:
        document["evidence_text"] = text
    return document


def source_proposal_context(c, user, envelope):
    ident = envelope.get("source_message_id")
    if not ident:
        return None
    from app.source_revisions import require_current_message

    message = c.execute(
        "SELECT id,text FROM messages WHERE id=? AND user_id=?", (ident, user)
    ).fetchone()
    if not message or hashlib.sha256(message["text"].encode()).hexdigest() != envelope.get(
        "source_text_sha256"
    ):
        raise HTTPException(409, "Source message changed; request extraction again")
    require_current_message(c, user, ident)
    origins = normalize(envelope.get("context_origins"))
    if not any(o["kind"] == "message" and o["id"] == ident for o in origins):
        raise HTTPException(409, "Source proposal provenance cannot be verified")
    require_origins(c, user, origins_for(c, user, "message", ident))
    return dict(message)


def check_proposal_context(c, user, ident, envelope):
    resolved = response_origins(envelope)
    related = envelope.get("context_documents")
    if related is None:
        # Recover provenance for pre-hardening drafts from their account-owned chat.
        proposal_field = (
            "response::jsonb->>'proposal_id'"
            if c.postgres
            else "json_extract(response,'$.proposal_id')"
        )
        conversation = c.execute(
            "SELECT response FROM conversations WHERE user_id=? AND " + proposal_field + "=?",
            (user, ident),
        ).fetchone()
        if conversation:
            saved = json.loads(conversation["response"])
            related = saved.get("context_documents")
            resolved = response_origins(saved)
        else:
            related = []
    check_context_documents(c, user, related)
    require_origins(c, user, resolved)
    return resolved


def action_issues(raw):
    action = Action(**raw)
    if action.tool != "create_task":
        return []
    return sorted(
        set(action.uncertain_fields)
        | {name for name in ("deadline", "duration_minutes") if getattr(action.task, name) is None}
    )


def evidence_locator(c, user, document_id, quote):
    row = c.execute(
        "SELECT preview,text FROM documents WHERE id=? AND user_id=?", (document_id, user)
    ).fetchone()
    for page_number, page in enumerate(json.loads(row["preview"]).get("pages", []), 1):
        for block_number, block in enumerate(page.get("blocks", []), 1):
            text = block.get("text") or "\n".join("\t".join(r) for r in block.get("rows", []))
            if quote in text:
                return f"{page.get('title') or page_number}, блок {block_number}"
    return f"Текст, символ {row['text'].find(quote) + 1}"


def proposal_view(c, user, ident):
    from app.duplicates import suggestions

    row = c.execute("SELECT * FROM proposals WHERE id=? AND user_id=?", (ident, user)).fetchone()
    if not row:
        raise HTTPException(404, "Proposal not found")
    details = c.execute(
        "SELECT version FROM proposal_details WHERE proposal_id=? AND user_id=?", (ident, user)
    ).fetchone()
    envelope = proposal_envelope(row["actions"])
    check_proposal_context(c, user, ident, envelope)
    source_proposal_context(c, user, envelope)
    document_id = envelope.get("document_id")
    if document_id:
        proposal_document(c, user, envelope)
    return {
        "proposal_id": ident,
        "status": row["status"],
        "version": details["version"] if details else 0,
        "actions": envelope["actions"],
        "issues": [action_issues(a) for a in envelope["actions"]],
        "duplicate_suggestions": suggestions(c, user, envelope["actions"]),
        "document_id": document_id,
        "corrected_fields": envelope.get("corrections", {}),
        "original_values": envelope.get("original_values", {}),
        **(
            {
                "source_message_id": envelope["source_message_id"],
                "source_values": envelope.get("source_values"),
                "deadline_spans": envelope.get("deadline_spans", []),
                "corrected_fields": envelope.get("corrections", {}),
            }
            if envelope.get("source_message_id")
            else {}
        ),
    }


def edit_proposal(c, user, ident, index, expected_version, fields):
    revision(c, user)
    view = proposal_view(c, user, ident)
    if view["status"] != "pending" or view["version"] != expected_version:
        raise HTTPException(409, "Proposal changed; refresh it")
    if not 0 <= index < len(view["actions"]):
        raise HTTPException(404, "Action not found")
    action = Action(**view["actions"][index])
    if (
        action.tool != "create_task"
        or not fields
        or not set(fields) <= {"title", "subject", "duration_minutes", "deadline"}
    ):
        raise HTTPException(422, "Only task draft fields can be corrected")
    action.task = TaskDraft(**{**action.task.model_dump(), **fields})
    action.uncertain_fields = [f for f in action.uncertain_fields if f not in fields]
    row = c.execute(
        "SELECT actions FROM proposals WHERE id=? AND user_id=?", (ident, user)
    ).fetchone()
    envelope = proposal_envelope(row["actions"])
    envelope.setdefault("original_values", {}).setdefault(
        str(index), envelope["actions"][index].get("task")
    )
    envelope["actions"][index] = action.model_dump(mode="json")
    corrected = envelope.setdefault("corrections", {})
    corrected[str(index)] = sorted(set(corrected.get(str(index), [])) | set(fields))
    c.execute(
        "UPDATE proposals SET actions=? WHERE id=? AND user_id=?",
        (json.dumps(envelope), ident, user),
    )
    c.execute(
        "INSERT INTO proposal_details(proposal_id,user_id,version) VALUES(?,?,?) ON CONFLICT(proposal_id) DO UPDATE SET version=excluded.version",
        (ident, user, expected_version + 1),
    )
    return proposal_view(c, user, ident)
