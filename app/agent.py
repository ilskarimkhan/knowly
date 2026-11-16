import hashlib
import json
import logging
import re
import time
from datetime import datetime, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import ValidationError

from app.ai import ai, pre_wire_guard
from app.blocking import run
from app.db import changed, db, revision
from app.extraction_prompts import AGENT_INSTRUCTION, agent_payload
from app.knowledge import fragment_fingerprint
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

SEARCH_SCAN_LIMIT = 20000
SEARCH_PAGE_SIZE = 500


def simple_help_question(text):
    """Recognize a narrow capability question; never suppress explicit task changes."""
    value = text.strip().lower().replace("ё", "е")
    pattern = r"(?:а\s+)?(?:ты\s+)?(?:можешь|можете|умеешь|умеете)\s+(?:мне\s+)?помочь(?:\s+мне)?\s+(?:с|по|в)\s+[\w-]+(?:\s+[\w-]+){0,2}\s*[?.!]*"
    if not re.fullmatch(pattern, value):
        return False
    return not re.search(
        r"(?:созда|добав|планир|задач|состав|перен|удал|отмен|измен|напомин|заплан)", value
    )


async def timed_stage(stage, operation):
    """Record elapsed time only; never log user text, IDs, or provider output."""
    started = time.monotonic()
    try:
        return await operation
    finally:
        logging.getLogger("knowly.performance").info(
            "agent stage=%s elapsed_ms=%d", stage, int((time.monotonic() - started) * 1000)
        )


def permitted_documents(c, user):
    return {
        row["id"]
        for row in c.execute("SELECT id FROM documents WHERE user_id=?", (user,)).fetchall()
        if origins_allowed(c, user, [document_origin(row["id"])])
    }


def request_fingerprint(body, document_id):
    return hashlib.sha256(
        json.dumps(
            {
                "text": body.text,
                "provider": body.provider,
                "document_id": document_id,
                **({"search_documents": True} if body.search_documents else {}),
            },
            ensure_ascii=False,
            sort_keys=True,
        ).encode()
    ).hexdigest()


def check_context_documents(c, user, related):
    if not isinstance(related, list) or not all(isinstance(i, str) for i in related):
        raise HTTPException(409, "Stored response provenance cannot be verified")
    require_origins(c, user, [document_origin(ident, "source") for ident in related])


def cached_response(c, user, value, fingerprint, *, expect_search=False):
    result = decode_response(value)
    if result.get("request_fingerprint", fingerprint) != fingerprint:
        raise HTTPException(409, "Request ID already used for different input")
    related = result.get("context_documents")
    # Old responses without provenance cannot safely be replayed after revocation.
    check_context_documents(c, user, related)
    require_origins(c, user, response_origins(result))
    if expect_search or "search_sources" in result:
        from app.search_snapshot import current, make

        if not current(c, user, make(result.get("search_sources"))):
            raise HTTPException(409, {"code": "SEARCH_SOURCE_CHANGED"})
    return result


def decode_response(value):
    result = json.loads(value)
    if isinstance(result, dict) and set(result) == {"encrypted_search_response"}:
        from app.security import decrypt

        return json.loads(decrypt(result["encrypted_search_response"]))
    return result


def valid_evidence(quote, text):
    return bool(quote and quote.strip() and quote in text)


def document_context(c, user, document_id, *, allow_long=False, allow_partial=False):
    row = c.execute(
        "SELECT name,text,preview FROM documents WHERE id=? AND user_id=?",
        (document_id, user),
    ).fetchone()
    if not row:
        raise HTTPException(403, {"code": "DOCUMENT_PERMISSION_REQUIRED"})
    require_origins(c, user, [document_origin(document_id)])
    from app.document_coverage import require_complete, summary

    preview = json.loads(row["preview"])
    if not allow_partial:
        require_complete(preview)
    if len(row["text"]) > (200000 if allow_long else 20000):
        raise HTTPException(413, "Document too long for agent extraction")
    return {"name": row["name"], "text": row["text"], "coverage": summary(preview)}


def search_context(c, user, query, policies):
    """Bounded lexical search; document permission is checked before exposure."""
    from app.lexical_terms import score as lexical_score
    from app.lexical_terms import terms as lexical_terms

    terms = lexical_terms(query)
    if not terms:
        return [], False
    scored, cursor, scanned, truncated = [], "", 0, False
    while scanned < SEARCH_SCAN_LIMIT:
        size = min(SEARCH_PAGE_SIZE, SEARCH_SCAN_LIMIT - scanned)
        rows = c.execute(
            "SELECT ch.id,ch.document_id,ch.ordinal,ch.text,d.name FROM chunks ch "
            "JOIN documents d ON d.id=ch.document_id AND d.user_id=ch.user_id "
            "WHERE ch.user_id=? AND ch.id>? ORDER BY ch.id LIMIT ?",
            (user, cursor, size + 1),
        ).fetchall()
        page = rows[:size]
        for row in page:
            score = lexical_score(terms, row["text"])
            if score and policies.allowed([document_origin(row["document_id"])]):
                scored.append((score, dict(row)))
        scored.sort(key=lambda item: (-item[0], item[1]["id"]))
        del scored[4:]
        scanned += len(page)
        if len(rows) <= size:
            break
        cursor = page[-1]["id"]
        if scanned == SEARCH_SCAN_LIMIT:
            truncated = True
    items = [item for _, item in scored]
    if items:
        document_ids = sorted({item["document_id"] for item in items})
        marks = ",".join("?" for _ in document_ids)
        rows = c.execute(
            "SELECT id,preview FROM documents WHERE user_id=? AND id IN (" + marks + ")",
            (user, *document_ids),
        ).fetchall()
        coverage = {row["id"]: source_coverage(row["preview"]) for row in rows}
        for item in items:
            if item["document_id"] not in coverage:
                raise HTTPException(409, "Search material changed; retry request")
            item["coverage"] = coverage[item["document_id"]]
    return items, truncated


def search_context_semantic(c, user, query_vector, profile, policies, limit=4, threshold=None):
    """Semantic search against local_vectors/knowledge_vectors, respecting permissions."""
    from app.knowledge import cosine, eligible_documents

    if not any(query_vector):
        return [], False
    allowed = eligible_documents(c, user)
    if not allowed:
        return [], False

    model_ident = profile[1]
    scores, cursor, scanned, truncated = [], "", 0, False

    if getattr(c, "postgres", False):
        query_sql = (
            "SELECT c.id,c.document_id,c.ordinal,c.text,d.name,d.preview "
            "FROM knowledge_vectors v "
            "JOIN chunks c ON c.id=v.chunk_id AND c.user_id=v.user_id "
            "JOIN documents d ON d.id=c.document_id AND d.user_id=c.user_id "
            "WHERE v.user_id=? AND v.model=? AND vector_dims(v.embedding)=? "
            "AND (v.embedding <#> v.embedding) < 0 AND c.document_id=ANY(?::text[])"
        )
        params = (user, model_ident, len(query_vector), sorted(allowed))
        if threshold is not None:
            query_sql += " AND (v.embedding <=> ?::vector) <= ?"
            params += (json.dumps(query_vector), 1 - threshold)
        query_sql += " ORDER BY v.embedding <=> ?::vector,c.id LIMIT ?"
        rows = c.execute(query_sql, params + (json.dumps(query_vector), limit)).fetchall()
        items = []
        for r in rows:
            if policies.allowed([document_origin(r["document_id"])]):
                item = dict(r)
                item["coverage"] = source_coverage(item.pop("preview"))
                items.append(item)
        return items, False

    authorized = json.dumps(sorted(allowed))
    while scanned < SEARCH_SCAN_LIMIT:
        size = min(SEARCH_PAGE_SIZE, SEARCH_SCAN_LIMIT - scanned)
        rows = c.execute(
            "SELECT c.id,c.document_id,c.ordinal,c.text,d.name,d.preview,v.embedding "
            "FROM local_vectors v "
            "JOIN chunks c ON c.id=v.chunk_id AND c.user_id=v.user_id "
            "JOIN documents d ON d.id=c.document_id AND d.user_id=c.user_id "
            "WHERE v.user_id=? AND v.model=? AND c.document_id IN (SELECT value FROM json_each(?)) "
            "AND c.id>? ORDER BY c.id LIMIT ?",
            (user, model_ident, authorized, cursor, size + 1),
        ).fetchall()
        page = rows[:size]
        for row in page:
            if not policies.allowed([document_origin(row["document_id"])]):
                continue
            vector = json.loads(row["embedding"])
            if len(vector) == len(query_vector) and any(vector):
                sim = cosine(query_vector, vector)
                if threshold is not None and sim < threshold:
                    continue
                item = {k: row[k] for k in ("id", "document_id", "ordinal", "text", "name")}
                item["coverage"] = source_coverage(row["preview"])
                scores.append((sim, item))
        scores.sort(key=lambda item: (-item[0], item[1]["id"]))
        del scores[limit:]
        scanned += len(page)
        if len(rows) <= size:
            break
        cursor = page[-1]["id"]
        if scanned == SEARCH_SCAN_LIMIT:
            truncated = True
    return [item for _, item in scores], truncated


def source_coverage(preview):
    from app.document_coverage import summary

    try:
        value = json.loads(preview)
    except (TypeError, ValueError):
        return "unknown"
    return summary(value)["coverage"] if isinstance(value, dict) else "unknown"


def search_fragment(row):
    item = dict(row)
    item["coverage"] = source_coverage(item.pop("preview"))
    return item


def require_search_snapshot(c, user, excerpts):
    if not excerpts:
        return
    ids = sorted({item["id"] for item in excerpts})
    marks = ",".join("?" for _ in ids)
    rows = c.execute(
        "SELECT ch.id,ch.document_id,ch.ordinal,ch.text,d.name,d.preview FROM chunks ch "
        "JOIN documents d ON d.id=ch.document_id AND d.user_id=ch.user_id "
        "WHERE ch.user_id=? AND ch.id IN (" + marks + ")",
        (user, *ids),
    ).fetchall()
    current = {row["id"]: search_fragment(row) for row in rows}
    for item in excerpts:
        if current.get(item["id"]) != item:
            raise HTTPException(409, "Search material changed; retry request")


async def chat(user, body, document_id=None, message_id=None):
    document = None
    if body.search_documents and document_id:
        raise HTTPException(422, "Search and document extraction are separate requests")
    if body.search_documents:
        from app.security import encrypt

        try:
            encrypt("")
        except ValueError:
            raise HTTPException(503, "Search requires a valid encryption key") from None
    fingerprint = request_fingerprint(body, document_id)

    search_method = "lexical"
    query_vector = None
    embed_profile = None
    semantic_threshold = None
    if body.search_documents and not document_id:
        from app.knowledge import embedding_input, embedding_profile, similarity_threshold
        from app.runtime import mode

        embed_profile = embedding_profile(user)
        if embed_profile and embed_profile[0] == "gemini" and mode(user) == "local":
            embed_profile = None
        if embed_profile:
            semantic_threshold = similarity_threshold(embed_profile)
            try:
                from app.knowledge import embed

                query_vector = await embed(user, embedding_input(embed_profile, body.text, "query"))
                search_method = "semantic"
            except HTTPException as err:
                if err.status_code in (403, 429, 502, 503, 504):
                    embed_profile = None
                    query_vector = None
                    search_method = "lexical"
                else:
                    raise

    if not document_id and not body.search_documents:
        from app.session_context import get_socratic_state
        from app.socratic_tutor import (
            handle_socratic_turn,
            is_escape_hatch,
            is_socratic_trigger,
        )

        soc = get_socratic_state(user)
        if (
            (soc and soc.is_active)
            or is_socratic_trigger(body.text)
            or (soc and soc.step > 0 and is_escape_hatch(body.text))
        ):
            socr_res = handle_socratic_turn(user, body.text)
            if socr_res and socr_res.get("text"):

                def persist_socratic():
                    with db(write=True) as c:
                        existing = c.execute(
                            "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
                            (user, body.request_id),
                        ).fetchone()
                        if existing:
                            return cached_response(c, user, existing["response"], fingerprint)
                        base = revision(c, user)
                        result = {
                            "reply": socr_res["text"],
                            "proposal_id": None,
                            "base_revision": base,
                            "actions": [],
                            "context_documents": [],
                            "context_origins": [],
                            "request_fingerprint": fingerprint,
                            "socratic_step": socr_res.get("step"),
                            "socratic_status": socr_res.get("status"),
                        }
                        conversation_id = str(uuid4())
                        stored_response = json.dumps(result, ensure_ascii=False)
                        c.execute(
                            "INSERT INTO conversations VALUES(?,?,?,?)",
                            (conversation_id, user, body.request_id, stored_response),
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

                return await timed_stage("socratic_save", run(persist_socratic))

    def prepare():
        document = None
        message_snapshot = None
        message_origins = None
        with db() as c:
            if document_id:
                document = document_context(c, user, document_id)
            existing = c.execute(
                "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
                (user, body.request_id),
            ).fetchone()
            if existing:
                return {
                    "cached": cached_response(
                        c,
                        user,
                        existing["response"],
                        fingerprint,
                        expect_search=body.search_documents,
                    )
                }
            base = revision(c, user)
            policies = Reader(c, user)
            planning_tasks = tasks_for(c, user)
            origins = {t["id"]: policies.for_task(t["id"]) for t in planning_tasks}
            tasks = [t for t in planning_tasks if policies.allowed(origins[t["id"]])]
            tasks_omitted = max(0, len(tasks) - 60)
            tasks = sorted(tasks, key=lambda task: task["deadline"])[:60]
            visible = {t["id"] for t in tasks}
            context_origins = [o for t in tasks for o in origins[t["id"]]]
            if body.search_documents and not document_id:
                if query_vector is not None and embed_profile is not None:
                    excerpts, search_truncated = search_context_semantic(
                        c,
                        user,
                        query_vector,
                        embed_profile,
                        policies,
                        limit=4,
                        threshold=semantic_threshold,
                    )
                else:
                    excerpts, search_truncated = search_context(c, user, body.text, policies)
            else:
                excerpts, search_truncated = [], False
            context_origins.extend(document_origin(item["document_id"]) for item in excerpts)
            if document_id:
                context_origins.append(document_origin(document_id))
            if message_id:
                context_origins.extend(origins_for(c, user, "message", message_id))
                policies.require(context_origins)
                message_snapshot = c.execute(
                    "SELECT m.text,m.source_id,d.channel_id,d.occurred_at,d.mode FROM messages m JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id WHERE m.id=? AND m.user_id=?",
                    (message_id, user),
                ).fetchone()
                message_snapshot = dict(message_snapshot) if message_snapshot else None
                message_origins = origins_for(c, user, "message", message_id)
            try:
                schedule = load_schedule(c, user)
                day = datetime.now(timezone.utc).astimezone(ZoneInfo(schedule.timezone)).date()
                plan = preview(c, user, day, _locked_snapshot=(base, schedule, planning_tasks))
                plan["steps"] = [
                    s
                    for s in plan["steps"]
                    if s["task_id"] in visible or s.get("kind") == "fsrs_review"
                ]
                plan["unscheduled"] = [
                    s
                    for s in plan["unscheduled"]
                    if s["task_id"] in visible or s.get("kind") == "fsrs_review"
                ]
            except HTTPException:
                plan = None
            zone = schedule.timezone if plan is not None else "Asia/Qyzylorda"
            history = c.execute(
                "SELECT c.id,c.response,t.request_text FROM conversation_turns t JOIN conversations c ON c.id=t.conversation_id AND c.user_id=t.user_id WHERE t.user_id=? ORDER BY t.turn_number DESC LIMIT 5",
                (user,),
            ).fetchall()
            filtered_history = []
            for row in history:
                stored = json.loads(row["response"])
                if (
                    not body.search_documents
                    and isinstance(stored, dict)
                    and "encrypted_search_response" in stored
                ):
                    continue
                related = response_origins(decode_response(row["response"]))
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

        return {
            "document": document,
            "base": base,
            "tasks": tasks,
            "tasks_omitted": tasks_omitted,
            "origins": origins,
            "context_origins": context_origins,
            "excerpts": excerpts,
            "search_truncated": search_truncated,
            "message_snapshot": message_snapshot,
            "message_origins": message_origins,
            "history": history,
            "zone": zone,
            "context_documents": context_documents,
            "plan": plan,
        }

    prepared = await timed_stage("context", run(prepare))
    if "cached" in prepared:
        return prepared["cached"]
    document = prepared["document"]
    base = prepared["base"]
    tasks = prepared["tasks"]
    tasks_omitted = prepared["tasks_omitted"]
    origins = prepared["origins"]
    context_origins = prepared["context_origins"]
    excerpts = prepared["excerpts"]
    search_truncated = prepared["search_truncated"]
    message_snapshot = prepared["message_snapshot"]
    message_origins = prepared["message_origins"]
    history = prepared["history"]
    zone = prepared["zone"]
    context_documents = prepared["context_documents"]
    plan = prepared["plan"]

    def check_pre_wire():
        from app.privacy import active

        with db() as c:
            active(c, user)
            current_policies = Reader(c, user)
            current_policies.require(context_origins)
            require_search_snapshot(c, user, excerpts)
            current_tasks = {task["id"]: task for task in tasks_for(c, user)}
            if any(
                current_tasks.get(task["id"]) != task
                or current_policies.for_task(task["id"]) != origins[task["id"]]
                for task in tasks
            ):
                raise HTTPException(409, "Task context changed; retry request")
            if document_id and document_context(c, user, document_id) != document:
                raise HTTPException(409, "Document changed; request extraction again")
            if message_id:
                current = c.execute(
                    "SELECT m.text,m.source_id,d.channel_id,d.occurred_at,d.mode FROM messages m JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id WHERE m.id=? AND m.user_id=?",
                    (message_id, user),
                ).fetchone()
                if (
                    not current
                    or dict(current) != message_snapshot
                    or origins_for(c, user, "message", message_id) != message_origins
                ):
                    raise HTTPException(409, "Message context changed; retry request")
            if history:
                marks = ",".join("?" for _ in history)
                rows = c.execute(
                    "SELECT c.id,c.response,t.request_text FROM conversation_turns t "
                    "JOIN conversations c ON c.id=t.conversation_id AND c.user_id=t.user_id "
                    "WHERE c.user_id=? AND c.id IN (" + marks + ")",
                    (user, *(turn["id"] for turn in history)),
                ).fetchall()
                current_history = {row["id"]: row for row in rows}
            else:
                current_history = {}
            for turn in history:
                current = current_history.get(turn["id"])
                if not current or any(
                    current[key] != turn[key] for key in ("response", "request_text")
                ):
                    raise HTTPException(409, "Conversation context changed; retry request")

    with pre_wire_guard(check_pre_wire):
        from app.session_context import get_session_summary_for_llm

        session_summary = get_session_summary_for_llm(user)
        agent_instruction = (
            f"{AGENT_INSTRUCTION}\n\n{session_summary}" if session_summary else AGENT_INSTRUCTION
        )
        response = await timed_stage(
            "provider_and_guard",
            ai.generate(
                user,
                body.provider,
                AgentReply,
                agent_instruction,
                agent_payload(
                    scrub(body.text),
                    tasks,
                    tasks_omitted,
                    plan,
                    [
                        {
                            "user": h["request_text"][:1200],
                            "assistant": decode_response(h["response"])["reply"][:1200],
                        }
                        for h in reversed(history)
                    ],
                    datetime.now(timezone.utc).astimezone(ZoneInfo(zone)).isoformat(),
                    zone,
                    document,
                    [
                        {
                            "document_id": item["document_id"],
                            "name": item["name"],
                            "fragment": item["ordinal"] + 1,
                            "text": item["text"][:1200],
                            "coverage": item["coverage"],
                        }
                        for item in excerpts
                    ],
                    body.search_documents,
                    search_scan_truncated=search_truncated,
                    search_method=search_method if body.search_documents else None,
                ),
                purpose="extraction" if document else "chat",
            ),
        )

    if document:
        from app.extraction_uncertainty import protect_action

        response = response.model_copy(
            update={"actions": [protect_action(action) for action in response.actions]}
        )

    if not document and simple_help_question(body.text):
        response = response.model_copy(update={"actions": []})

    def persist():
        with db(write=True) as c:
            revision(c, user)
            Reader(c, user).require(context_origins)
            require_search_snapshot(c, user, excerpts)
            if document_id:
                current_document = document_context(c, user, document_id)
                if current_document != document:
                    raise HTTPException(409, "Document changed; request extraction again")
            existing = c.execute(
                "SELECT response FROM conversations WHERE user_id=? AND request_id=?",
                (user, body.request_id),
            ).fetchone()
            if existing:
                return cached_response(
                    c, user, existing["response"], fingerprint, expect_search=body.search_documents
                )
            if body.search_documents and response.actions:
                raise HTTPException(
                    422, "Document search is read-only; request task changes separately"
                )
            for action in response.actions:
                if document and action.tool not in ("create_task", "update_task"):
                    raise HTTPException(
                        422, "Document extraction may only propose create or update tasks"
                    )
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
                **(
                    {
                        "search_sources": [
                            {
                                "document_id": item["document_id"],
                                "name": item["name"],
                                "fragment": item["ordinal"] + 1,
                                "context_characters": len(item["text"][:1200]),
                                "coverage": item["coverage"],
                                "chunk_id": item["id"],
                                "fingerprint": fragment_fingerprint(
                                    item["document_id"], item["ordinal"], item["text"]
                                ),
                            }
                            for item in excerpts
                        ],
                        "search_scan_truncated": search_truncated,
                        "search_method": search_method,
                        "search_status": (
                            "scan_incomplete"
                            if search_truncated
                            else "matches_found"
                            if excerpts
                            else "no_matches_found"
                        ),
                        "semantic_support_verified": False,
                    }
                    if body.search_documents
                    else {}
                ),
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
                # The chat response does not contain duplicate hints or review
                # snapshots. Compute those only when a user opens the review.
                view = proposal_view(c, user, ident, include_review=False)
                # Similar-task hints are policy-filtered dynamically on GET. Caching
                # them here would outlive permission revocation for their origins.
                result.update(
                    {
                        key: value
                        for key, value in view.items()
                        if key not in {"duplicate_suggestions", "action_targets", "review_tokens"}
                    }
                )
            conversation_id = str(uuid4())
            stored_response = json.dumps(result)
            if body.search_documents:
                from app.security import encrypt

                stored_response = json.dumps(
                    {"encrypted_search_response": encrypt(stored_response)}
                )
            c.execute(
                "INSERT INTO conversations VALUES(?,?,?,?)",
                (conversation_id, user, body.request_id, stored_response),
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

    return await timed_stage("save", run(persist))


def proposal_action_states(envelope, status="pending"):
    """Stable original indices are retained for citations and continuation offsets."""
    decisions = envelope.get("action_decisions", {})
    if not isinstance(decisions, dict):
        raise HTTPException(409, "Stored proposal decisions cannot be verified")
    count = len(envelope["actions"])
    for key, value in decisions.items():
        if (
            key not in {str(i) for i in range(count)}
            or not isinstance(value, dict)
            or value.get("status") not in ("applied", "rejected")
        ):
            raise HTTPException(409, "Stored proposal decisions cannot be verified")
    return [
        decisions.get(str(i), {}).get(
            "status",
            "applied"
            if status == "applied"
            else "rejected"
            if status == "cancelled"
            else "pending",
        )
        for i in range(count)
    ]


def proposal_result(c, user, proposal_id, proposal, envelope):
    details = c.execute(
        "SELECT version,applied_task_ids FROM proposal_details WHERE proposal_id=? AND user_id=?",
        (proposal_id, user),
    ).fetchone()
    states = proposal_action_states(envelope, proposal["status"])
    return {
        "status": proposal["status"],
        "revision": revision(c, user),
        "version": details["version"] if details else 0,
        "task_ids": json.loads(details["applied_task_ids"]) if details else [],
        "action_states": states,
        "pending_indices": [i for i, value in enumerate(states) if value == "pending"],
        "action_decisions": envelope.get("action_decisions", {}),
    }


def apply_proposal(
    user,
    proposal_id,
    binding=None,
    *,
    indices=None,
    expected_version=None,
    review_token=None,
    review_tokens=None,
    acknowledge_duplicates=False,
):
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
        envelope = proposal_envelope(proposal["actions"])
        states = proposal_action_states(envelope, proposal["status"])
        details = c.execute(
            "SELECT version,applied_task_ids FROM proposal_details WHERE proposal_id=? AND user_id=?",
            (proposal_id, user),
        ).fetchone()
        version = details["version"] if details else 0
        explicit = indices is not None
        if explicit:
            if (
                not isinstance(indices, list)
                or not indices
                or len(indices) > 8
                or any(type(i) is not int or not 0 <= i < len(states) for i in indices)
                or len(set(indices)) != len(indices)
                or type(expected_version) is not int
                or expected_version < 0
            ):
                raise HTTPException(422, "Selected action indices and proposal version required")
            if any(states[i] == "rejected" for i in indices):
                raise HTTPException(409, "Selected action was rejected")
            # A stale repeat of an already applied subset is a receipt, not a
            # second mutation. It does not rebase the remaining proposal.
            if all(states[i] == "applied" for i in indices):
                return proposal_result(c, user, proposal_id, proposal, envelope)
        if proposal["status"] == "applied":
            return proposal_result(c, user, proposal_id, proposal, envelope)
        if proposal["status"] != "pending":
            raise HTTPException(409, "Proposal cancelled")
        if expected_version is not None and (
            type(expected_version) is not int or expected_version != version
        ):
            raise HTTPException(409, "Proposal changed; refresh it")
        if current != proposal["base_revision"]:
            raise HTTPException(409, "Plan changed; request a new proposal")
        inherited_origins = check_proposal_context(c, user, proposal_id, envelope)
        document_id = envelope.get("document_id")
        document = proposal_document(c, user, envelope) if document_id else None
        source = source_proposal_context(c, user, envelope)
        actions = envelope["actions"]
        selected = [
            i for i in (indices if explicit else range(len(actions))) if states[i] == "pending"
        ]
        needs_duplicates = any(actions[i]["tool"] == "create_task" for i in selected)
        reviewed = (
            proposal_view(c, user, proposal_id)
            if review_token is not None or review_tokens is not None or needs_duplicates
            else None
        )
        if reviewed and any(
            d["action_index"] in selected for d in reviewed["duplicate_suggestions"]
        ):
            if (
                review_token is None
                and review_tokens is None
                and acknowledge_duplicates is not True
            ):
                raise HTTPException(409, {"code": "DUPLICATE_REVIEW_REQUIRED"})
        if review_token is not None:
            if len(selected) != 1:
                raise HTTPException(422, "Review one action at a time")
            index = selected[0]
            if reviewed["review_tokens"][index] != review_token:
                raise HTTPException(409, "Proposal or task changed; review again")
            if any(d["action_index"] == index for d in reviewed["duplicate_suggestions"]):
                if acknowledge_duplicates is not True:
                    raise HTTPException(409, "Review and acknowledge similar tasks")
            if actions[index]["tool"] != "create_task" and not reviewed["action_targets"][index]:
                raise HTTPException(409, "Task is unavailable for review")
        elif review_tokens is not None:
            for index in selected:
                tok = (
                    review_tokens.get(index) or review_tokens.get(str(index))
                    if isinstance(review_tokens, dict)
                    else (review_tokens[index] if index < len(review_tokens) else None)
                )
                if tok and reviewed and reviewed["review_tokens"][index] != tok:
                    raise HTTPException(409, "Proposal or task changed; review again")
                if (
                    actions[index]["tool"] != "create_task"
                    and reviewed
                    and not reviewed["action_targets"][index]
                ):
                    raise HTTPException(409, "Task is unavailable for review")
        if any(action_issues(actions[i]) for i in selected):
            raise HTTPException(
                422,
                {
                    "code": "PROPOSAL_NEEDS_REVIEW",
                    "issues": [action_issues(actions[i]) for i in selected],
                    "indices": selected,
                },
            )

        from app.conflict_detector import detect_all_conflicts

        conflict_report = detect_all_conflicts(c, user, [actions[i] for i in selected])
        batch_or_state_errors = [
            item
            for item in conflict_report.conflicts
            if item.severity == "error"
            and item.conflict_type in ("intra_batch_collision", "inactive_task", "plan_disruption")
        ]
        if batch_or_state_errors:
            raise HTTPException(
                409,
                {
                    "code": "ACTION_CONFLICT",
                    "conflicts": [item.model_dump() for item in batch_or_state_errors],
                },
            )
        created = json.loads(details["applied_task_ids"]) if details else []
        decisions = envelope.setdefault("action_decisions", {})
        for index in selected:
            raw = actions[index]
            action = Action(**raw)
            if document and action.tool not in ("create_task", "update_task"):
                raise HTTPException(
                    422, "Document extraction may only propose create or update tasks"
                )
            if source and action.tool not in ("create_task", "update_task", "cancel_task"):
                raise HTTPException(
                    422, "Source extraction may only propose create, update, or cancel tasks"
                )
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
                existing_for_msg = (
                    c.execute(
                        "SELECT 1 FROM tasks WHERE user_id=? AND message_id=?",
                        (user, source["id"]),
                    ).fetchone()
                    if source
                    else None
                )
                msg_id_for_task = source["id"] if (source and not existing_for_msg) else None
                task = Task(**{**action.task.model_dump(), "message_id": msg_id_for_task})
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
                from app.task_actions import record_proposal_action_receipt
                from app.tasks import view as task_view

                after_task = task_view(c, user, ident)
                action_receipt_id = record_proposal_action_receipt(
                    c, user, ident, action.tool, None, after_task, f"proposal:{proposal_id}:{index}"
                )
                decisions[str(index)] = {
                    "status": "applied",
                    "task_id": ident,
                    "action_id": action_receipt_id,
                }
            else:
                task = owned_task(c, user, action.task_id)
                from app.tasks import view as task_view

                before_task = task_view(c, user, action.task_id)
                require_origins(c, user, origins_for(c, user, "task", action.task_id))
                add_origins(c, user, "task", action.task_id, inherited_origins)
                if action.tool == "resize_task":
                    from app.tasks import TaskCorrection, correct, view

                    if view(c, user, action.task_id)["status"] != "scheduled":
                        raise HTTPException(409, "Task is not scheduled")
                    correct(
                        c,
                        user,
                        action.task_id,
                        TaskCorrection(
                            expected_revision=revision(c, user),
                            duration_minutes=action.duration_minutes,
                        ),
                    )
                if action.tool == "move_task":
                    from datetime import timedelta

                    from app.tasks import TaskCorrection, correct, view

                    current_task = view(c, user, action.task_id)
                    if (
                        current_task["status"] != "scheduled"
                        or action.not_before <= datetime.now(timezone.utc)
                        or action.not_before + timedelta(minutes=current_task["remaining_minutes"])
                        > datetime.fromisoformat(task["deadline"])
                    ):
                        raise HTTPException(422, "Remaining work must fit before the deadline")
                    correct(
                        c,
                        user,
                        action.task_id,
                        TaskCorrection(
                            expected_revision=revision(c, user), not_before=action.not_before
                        ),
                    )
                if (
                    source
                    and action.evidence
                    and not valid_evidence(action.evidence, source["text"])
                ):
                    raise HTTPException(422, {"code": "INVALID_SOURCE_EVIDENCE"})
                if action.tool == "complete_task":
                    from app.tasks import view

                    if view(c, user, action.task_id)["status"] != "scheduled":
                        raise HTTPException(409, "Task is not scheduled")
                    set_status(c, user, action.task_id, "completed")
                if action.tool == "cancel_task":
                    from app.tasks import view

                    current_task = view(c, user, action.task_id)
                    if current_task["status"] not in ("scheduled", "needs_review"):
                        raise HTTPException(409, "Task is not active")
                    set_status(c, user, action.task_id, "cancelled")
                    changed(c, user, "task.updated", action.task_id)
                if action.tool == "update_task":
                    from app.tasks import TaskCorrection, correct, view

                    current_task = view(c, user, action.task_id)
                    if current_task["status"] not in ("scheduled", "needs_review"):
                        raise HTTPException(409, "Task is not active")
                    correction_kwargs = {"expected_revision": revision(c, user)}
                    if action.deadline is not None:
                        correction_kwargs["deadline"] = action.deadline
                    if action.duration_minutes is not None:
                        correction_kwargs["duration_minutes"] = action.duration_minutes
                    if action.task and action.task.title:
                        correction_kwargs["title"] = action.task.title
                    if action.task and "subject" in envelope.get("corrections", {}).get(
                        str(index), []
                    ):
                        correction_kwargs["subject"] = action.task.subject
                    correct(c, user, action.task_id, TaskCorrection(**correction_kwargs))
                    changed(c, user, "task.updated", action.task_id)
                    if document:
                        locator = (
                            evidence_locator(c, user, document_id, action.evidence)
                            if action.evidence
                            else None
                        )
                        c.execute(
                            "INSERT INTO task_lineage VALUES(?,?,?) ON CONFLICT DO NOTHING",
                            (action.task_id, user, document_id),
                        )
                        if action.evidence:
                            c.execute(
                                "INSERT INTO task_evidence VALUES(?,?,?,?,?,?,?)",
                                (
                                    action.task_id,
                                    user,
                                    document_id,
                                    proposal_id,
                                    action.evidence,
                                    locator,
                                    json.dumps(envelope.get("corrections", {}).get(str(index), [])),
                                ),
                            )
                from app.task_actions import record_proposal_action_receipt
                from app.tasks import view as task_view

                after_task = task_view(c, user, action.task_id)
                action_receipt_id = record_proposal_action_receipt(
                    c,
                    user,
                    action.task_id,
                    action.tool,
                    before_task,
                    after_task,
                    f"proposal:{proposal_id}:{index}",
                )
                decisions[str(index)] = {
                    "status": "applied",
                    "task_id": action.task_id,
                    "action_id": action_receipt_id,
                }
        status = (
            "pending"
            if any(value == "pending" for value in proposal_action_states(envelope))
            else "applied"
        )
        c.execute(
            "UPDATE proposals SET status=?,actions=?,base_revision=? WHERE id=? AND user_id=?",
            (status, json.dumps(envelope), revision(c, user), proposal_id, user),
        )
        c.execute(
            "INSERT INTO proposal_details VALUES(?,?,?,?) ON CONFLICT(proposal_id) DO UPDATE SET version=excluded.version,applied_task_ids=excluded.applied_task_ids",
            (proposal_id, user, version + 1, json.dumps(created)),
        )
        return proposal_result(c, user, proposal_id, {"status": status}, envelope)


def discard_proposal_action(user, proposal_id, index, expected_version, binding=None):
    """Decline a candidate without applying it, including after source revocation."""
    with db(write=True) as c:
        revision(c, user)
        if binding:
            from app.telegram_ui import bound

            if not bound(c, user, *binding):
                raise HTTPException(403, "Private chat no longer bound")
        row = c.execute(
            "SELECT * FROM proposals WHERE id=? AND user_id=?", (proposal_id, user)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Proposal not found")
        envelope = proposal_envelope(row["actions"])
        states = proposal_action_states(envelope, row["status"])
        if (
            type(index) is not int
            or not 0 <= index < len(states)
            or type(expected_version) is not int
            or expected_version < 0
        ):
            raise HTTPException(422, "Action index and version required")
        if states[index] == "rejected":
            return proposal_result(c, user, proposal_id, row, envelope)
        if row["status"] != "pending" or states[index] != "pending":
            raise HTTPException(409, "Action is no longer pending")
        details = c.execute(
            "SELECT version FROM proposal_details WHERE proposal_id=? AND user_id=?",
            (proposal_id, user),
        ).fetchone()
        if expected_version != (details["version"] if details else 0):
            raise HTTPException(409, "Proposal changed; refresh it")
        envelope.setdefault("action_decisions", {})[str(index)] = {"status": "rejected"}
        remaining = proposal_action_states(envelope)
        status = (
            "pending"
            if "pending" in remaining
            else "applied"
            if "applied" in remaining
            else "cancelled"
        )
        c.execute(
            "UPDATE proposals SET actions=?,status=? WHERE id=? AND user_id=?",
            (json.dumps(envelope), status, proposal_id, user),
        )
        c.execute(
            "INSERT INTO proposal_details(proposal_id,user_id,version) VALUES(?,?,?) ON CONFLICT(proposal_id) DO UPDATE SET version=excluded.version",
            (proposal_id, user, expected_version + 1),
        )
        return proposal_result(c, user, proposal_id, {"status": status}, envelope)


def proposal_envelope(value):
    raw = json.loads(value)
    if isinstance(raw, dict) and "message_draft_ciphertext" in raw:
        raise HTTPException(409, "Use the message draft endpoint")
    return raw if isinstance(raw, dict) else {"actions": raw, "corrections": {}}


def proposal_document(c, user, envelope):
    continuation = envelope.get("continuation")
    document = document_context(
        c,
        user,
        envelope["document_id"],
        allow_long=bool(continuation),
        allow_partial=bool(continuation),
    )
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
            saved = decode_response(conversation["response"])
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
        return sorted(set(action.uncertain_fields))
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


def proposal_view(c, user, ident, *, include_review=True):
    from app.duplicates import proposal_suggestions, suggestions
    from app.tasks import view as task_view

    row = c.execute("SELECT * FROM proposals WHERE id=? AND user_id=?", (ident, user)).fetchone()
    if not row:
        raise HTTPException(404, "Proposal not found")
    details = c.execute(
        "SELECT version,applied_task_ids FROM proposal_details WHERE proposal_id=? AND user_id=?",
        (ident, user),
    ).fetchone()
    envelope = proposal_envelope(row["actions"])
    check_proposal_context(c, user, ident, envelope)
    source_proposal_context(c, user, envelope)
    document_id = envelope.get("document_id")
    if document_id:
        proposal_document(c, user, envelope)
    states = proposal_action_states(envelope, row["status"])
    issues = [
        action_issues(action) if states[index] == "pending" else []
        for index, action in enumerate(envelope["actions"])
    ]
    duplicates = (
        [
            item
            for item in suggestions(c, user, envelope["actions"])
            if states[item["action_index"]] == "pending"
        ]
        if include_review
        else []
    )
    conflicts = []
    if include_review:
        duplicates += proposal_suggestions(envelope["actions"], states)
        from app.conflict_detector import detect_all_conflicts

        pending_actions = [envelope["actions"][i] for i, s in enumerate(states) if s == "pending"]
        if pending_actions:
            report = detect_all_conflicts(c, user, pending_actions)
            conflicts = [item.model_dump() for item in report.conflicts]
    targets = []
    reader = (
        Reader(c, user)
        if include_review
        and any(
            states[i] == "pending" and action.get("tool") != "create_task"
            for i, action in enumerate(envelope["actions"])
        )
        else None
    )
    for index, action in enumerate(envelope["actions"]):
        target = None
        if reader and states[index] == "pending" and action.get("tool") != "create_task":
            task_id = action.get("task_id")
            try:
                if task_id and reader.allowed(reader.for_task(task_id)):
                    task = task_view(c, user, task_id)
                    target = {
                        key: task[key]
                        for key in (
                            "id",
                            "title",
                            "subject",
                            "minutes",
                            "deadline",
                            "status",
                            "not_before",
                            "remaining_minutes",
                        )
                    }
            except HTTPException as error:
                if error.status_code not in (403, 404, 409):
                    raise
        targets.append(target)
    version = details["version"] if details else 0
    tokens = [
        hashlib.sha256(
            json.dumps(
                {
                    "proposal_id": ident,
                    "version": version,
                    "base_revision": row["base_revision"],
                    "index": index,
                    "action": action,
                    "target": targets[index],
                    "duplicates": [d for d in duplicates if d["action_index"] == index],
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        if include_review and states[index] == "pending"
        else None
        for index, action in enumerate(envelope["actions"])
    ]
    return {
        "proposal_id": ident,
        "status": row["status"],
        "version": version,
        "actions": envelope["actions"],
        "issues": issues,
        "remaining_issues": [
            {"index": index, "issues": issues[index]}
            for index, state in enumerate(states)
            if state == "pending" and issues[index]
        ],
        "action_states": states,
        "pending_indices": [index for index, state in enumerate(states) if state == "pending"],
        "applied_task_ids": json.loads(details["applied_task_ids"]) if details else [],
        "duplicate_suggestions": duplicates,
        "conflicts": conflicts,
        "action_targets": targets,
        "review_tokens": tokens,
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
    if view["action_states"][index] != "pending":
        raise HTTPException(409, "Action is no longer pending")
    action = Action(**view["actions"][index])
    if not fields or not set(fields) <= {"title", "subject", "duration_minutes", "deadline"}:
        raise HTTPException(422, "Only task fields can be corrected")
    if any(value is None for value in fields.values()):
        raise HTTPException(422, "Corrected task fields cannot be null")
    values = action.model_dump(mode="python")
    try:
        if action.tool == "create_task":
            values["task"] = TaskDraft(**{**action.task.model_dump(), **fields})
        elif action.tool == "update_task":
            for field in ("deadline", "duration_minutes"):
                if field in fields:
                    values[field] = fields[field]
            if "title" in fields or "subject" in fields:
                from app.tasks import view as task_view

                target = task_view(c, user, action.task_id)
                base_draft = (
                    action.task.model_dump()
                    if action.task
                    else {"title": target["title"], "subject": target["subject"]}
                )
                for field in ("title", "subject"):
                    if field in fields:
                        base_draft[field] = fields[field]
                values["task"] = TaskDraft(**base_draft)
        else:
            raise HTTPException(422, "Only task draft and update actions can be corrected")
        values["uncertain_fields"] = [f for f in action.uncertain_fields if f not in fields]
        action = Action.model_validate(values)
    except ValidationError:
        raise HTTPException(422, "Invalid task correction") from None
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
