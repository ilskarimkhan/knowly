"""Local embeddings/cosine search, pgvector on the server, and offline lexical search."""

import hashlib
import json
import math
import os
import time
from urllib.parse import quote
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.blocking import run
from app.db import db
from app.http_client import http_client
from app.runtime import choose_provider, mode, require_cloud_grant

LEXICAL_SCAN_LIMIT = 20000
LEXICAL_PAGE_SIZE = 500
SEMANTIC_SCAN_LIMIT = 20000
SEMANTIC_PAGE_SIZE = 500


def fragment_fingerprint(document_id, ordinal, text):
    value = json.dumps([document_id, ordinal, text], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def embedding_profile(user=None):
    provider = os.getenv("KNOWLY_EMBED_PROVIDER", "auto")
    if provider == "auto":
        if mode(user) == "cloud" and os.getenv("GEMINI_EMBED_MODEL"):
            provider = "gemini"
        elif os.getenv("OLLAMA_EMBED_MODEL"):
            provider = "ollama"
        elif os.getenv("LLAMACPP_EMBED_MODEL"):
            provider = "llamacpp"
        else:
            return None
    model = os.getenv(
        {
            "gemini": "GEMINI_EMBED_MODEL",
            "ollama": "OLLAMA_EMBED_MODEL",
            "llamacpp": "LLAMACPP_EMBED_MODEL",
        }.get(provider, ""),
        "",
    )
    if not model:
        return None
    embedding_format = os.getenv("KNOWLY_EMBED_FORMAT", "plain")
    if embedding_format not in ("plain", "e5"):
        raise HTTPException(503, "Invalid embedding format")
    if embedding_format == "e5":
        if provider not in ("ollama", "llamacpp"):
            raise HTTPException(503, "E5 format requires a local embedding provider")
        return provider, "e5-v1:" + provider + ":" + model
    return provider, model if provider == "gemini" else provider + ":" + model


def embedding_input(profile, text, kind):
    if profile[0] in ("ollama", "llamacpp") and profile[1].startswith("e5-v1:" + profile[0] + ":"):
        return ("query: " if kind == "query" else "passage: ") + text
    return text


def embedding_configured():
    return embedding_profile() is not None


async def embed(user, text):
    from app.ai import check_pre_wire_guards, finish_call_async, rates, reserve_call_async
    from app.ai_router import get_ai_router
    from app.limits import embedding_request

    profile = await run(embedding_profile, user)
    if not profile:
        raise HTTPException(503, "No embedding model configured")
    provider, model = profile
    await run(choose_provider, user, provider, "embedding")
    token_estimate = max(1, len(text[:12000].encode("utf-8")) // 4)
    if provider != "gemini":
        from app.local_ai import embed as local_embed

        await run(embedding_request, user, token_estimate)
        started = time.monotonic()
        values = await local_embed(provider, text)
        get_ai_router().record_embedding_usage(
            provider,
            model,
            token_estimate,
            int((time.monotonic() - started) * 1000),
            fallback=True,
        )
        return values
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise HTTPException(503, "Gemini embedding key not configured")
    rates(provider)  # Reject invalid configured prices before a billable request.
    await run(embedding_request, user, token_estimate)
    body = {"model": "models/" + model, "content": {"parts": [{"text": text[:12000]}]}}
    # Byte count is a conservative upper bound for input tokens, including JSON
    # framing. Unknown usage remains reserved rather than inventing token counts.
    token_bound = len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    usage_id = await reserve_call_async(user, provider, model, "embedding", token_bound)
    response, status = None, "failed"
    started = time.monotonic()

    def before_send():
        require_cloud_grant(user, provider, "embedding")
        check_pre_wire_guards()

    try:
        async with http_client() as client:
            await run(before_send)
            response = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{quote(model, safe='')}:embedContent",
                headers={"x-goog-api-key": key},
                json=body,
                timeout=httpx.Timeout(30, connect=10),
            )
        if response.status_code == 429:
            raise HTTPException(503, "Gemini embedding rate limited; retry later")
        if response.status_code != 200:
            raise HTTPException(502, f"Gemini embedding request failed ({response.status_code})")
        if len(response.content) > 500000:
            raise ValueError("Oversized embedding response")
        values = response.json()["embedding"]["values"]
        if (
            not isinstance(values, list)
            or not 1 <= len(values) <= 4096
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in values)
        ):
            raise ValueError("Invalid vector")
        status = "ok"
        get_ai_router().record_embedding_usage(
            provider,
            model,
            token_estimate,
            int((time.monotonic() - started) * 1000),
            fallback=False,
        )
        return values
    except httpx.TimeoutException:
        raise HTTPException(504, "Gemini embedding timed out") from None
    except httpx.HTTPError:
        raise HTTPException(502, "Gemini embedding network unavailable") from None
    except (ValueError, KeyError, TypeError, OverflowError):
        raise HTTPException(502, "Invalid embedding response") from None
    finally:
        await finish_call_async(usage_id, provider, response, status)


async def index(user, document_id, after=""):
    profile = await run(embedding_profile, user)
    if not profile:
        raise HTTPException(503, "No embedding model configured")

    def queue_chunks():
        from app.queueing import capacity_error, enqueue_work_batch, remaining

        try:
            batch_size = max(1, min(32, int(os.getenv("KNOWLY_EMBED_BATCH_SIZE", "16"))))
        except ValueError:
            raise HTTPException(503, "Invalid embedding batch configuration") from None
        with db(write=True) as c:
            if document_id not in eligible_documents(c, user):
                return {"chunks_queued": 0, "status": "discarded"}
            room = remaining(c, user, "embed_chunk")
            if room < 1:
                raise capacity_error("work")
            # Reserve a slot for a continuation when there is more work. It is
            # queued after its children and claims the same account compute lane.
            batch_size = min(batch_size, max(1, room - 1))
            chunks = c.execute(
                "SELECT ch.id FROM chunks ch WHERE ch.user_id=? AND ch.document_id=? AND ch.id>? "
                "AND NOT EXISTS(SELECT 1 FROM jobs j WHERE j.user_id=ch.user_id "
                "AND j.dedupe_key='embed-chunk:' || ch.id || ?) "
                "ORDER BY ch.id LIMIT ?",
                (user, document_id, after, ":" + profile[1], batch_size + 1),
            ).fetchall()
            if len(chunks) > batch_size and room < 2:
                raise capacity_error("work")
            selected = chunks[:batch_size]
            items = [
                (
                    "embed_chunk",
                    {"chunk_id": chunk["id"]},
                    "embed-chunk:" + chunk["id"] + ":" + profile[1],
                )
                for chunk in selected
            ]
            continuation = len(chunks) > batch_size
            if continuation:
                cursor = selected[-1]["id"]
                items.append(
                    (
                        "embed",
                        {"document_id": document_id, "after": cursor},
                        "embed-page:" + document_id + ":" + profile[1] + ":" + cursor,
                    )
                )
            ids = enqueue_work_batch(c, user, items) if items else []
            continuation = ids[-1] if continuation else None
        return {"chunks_queued": len(selected), "continuation_job_id": continuation}

    return await run(queue_chunks)


def eligible_documents(c, user):
    from app.provenance import allowed, document_origin

    rows = c.execute(
        "SELECT d.id,p.ai_allowed,p.source_id,p.channel_id FROM documents d LEFT JOIN document_policy p ON p.document_id=d.id AND p.user_id=d.user_id WHERE d.user_id=?",
        (user,),
    ).fetchall()
    result = set()
    for row in rows:
        if not allowed(c, user, [document_origin(row["id"], "source")]):
            continue
        if row["ai_allowed"] == 0:
            continue
        if row["source_id"]:
            source = c.execute(
                "SELECT s.channels,o.enabled FROM sources s JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id WHERE s.id=? AND s.user_id=?",
                (row["source_id"], user),
            ).fetchone()
            if (
                not source
                or not source["enabled"]
                or row["channel_id"] not in json.loads(source["channels"])
            ):
                continue
        result.add(row["id"])
    return result


async def index_chunk(user, chunk_id):
    from app.ai import pre_wire_guard

    profile = await run(embedding_profile, user)
    if not profile:
        raise HTTPException(503, "No embedding model configured")
    model = profile[1]

    def load_chunk():
        with db() as c:
            row = c.execute(
                "SELECT * FROM chunks WHERE user_id=? AND id=?", (user, chunk_id)
            ).fetchone()
            if not row:
                raise HTTPException(404, "Chunk not found")
            if row["document_id"] not in eligible_documents(c, user):
                return None, {"status": "discarded"}
            if c.execute(
                "SELECT 1 FROM local_vectors WHERE user_id=? AND chunk_id=? AND model=?",
                (user, chunk_id, model),
            ).fetchone():
                return None, {"status": "already_indexed"}
            return dict(row), None

    chunk, existing = await run(load_chunk)
    if existing is not None:
        return existing

    class DiscardedChunk(Exception):
        pass

    def valid_chunk(c):
        if chunk["document_id"] not in eligible_documents(c, user):
            return False
        current = c.execute(
            "SELECT document_id,ordinal,text FROM chunks WHERE user_id=? AND id=?",
            (user, chunk_id),
        ).fetchone()
        return bool(current) and all(
            current[key] == chunk[key] for key in ("document_id", "ordinal", "text")
        )

    def before_send():
        from app.db import revision

        with db(write=True) as c:
            revision(c, user)
            if not valid_chunk(c):
                raise DiscardedChunk()

    try:
        with pre_wire_guard(before_send):
            values = await embed(user, embedding_input(profile, chunk["text"], "passage"))
    except DiscardedChunk:
        return {"status": "discarded"}

    def save_vector():
        with db(write=True) as c:
            from app.db import revision

            # Serialize the recheck with document policy and content mutations.
            revision(c, user)
            if not valid_chunk(c):
                return {"status": "discarded"}
            c.execute(
                "INSERT INTO local_vectors VALUES(?,?,?,?) ON CONFLICT(user_id,chunk_id,model) DO NOTHING",
                (user, chunk_id, model, json.dumps(values)),
            )
            if c.postgres:
                c.execute(
                    "INSERT INTO knowledge_vectors VALUES(?,?,?,?,?::vector) ON CONFLICT(user_id,chunk_id,model) DO NOTHING",
                    (str(uuid4()), user, chunk_id, model, json.dumps(values)),
                )
        return {"chunk_id": chunk_id}

    return await run(save_vector)


def cosine(a, b):
    if len(a) != len(b):
        return -1
    length = math.sqrt(sum(x * x for x in a) * sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / length if length else -1


def similarity_threshold(profile):
    raw = os.getenv("KNOWLY_SEMANTIC_MIN_SIMILARITY", "").strip()
    if not raw:
        return None
    try:
        threshold = float(raw)
    except ValueError:
        raise HTTPException(503, "Invalid semantic similarity threshold") from None
    if not math.isfinite(threshold) or not -1 <= threshold <= 1:
        raise HTTPException(503, "Invalid semantic similarity threshold")
    if os.getenv("KNOWLY_SEMANTIC_THRESHOLD_MODEL", "") != profile[1]:
        raise HTTPException(503, "Semantic similarity threshold model mismatch")
    return threshold


async def retrieve(user, query, limit=10):
    profile = await run(embedding_profile, user)
    if profile:
        # A local mode must not query a cloud embedding service even if its env is present.
        if profile[0] == "gemini" and await run(mode, user) == "local":
            profile = None
    semantic_error = None
    if profile:
        threshold = similarity_threshold(profile)
        try:
            values = await embed(user, embedding_input(profile, query, "query"))
        except HTTPException as error:
            if error.status_code not in (403, 429, 502, 503, 504):
                raise
            semantic_error = error.status_code
            profile = None

    def semantic_search():
        with db() as c:
            allowed = eligible_documents(c, user)
            if not any(values):
                return {
                    "items": [],
                    "method": "pgvector" if c.postgres else "local_cosine",
                    "scan_truncated": False,
                    "query_vector_unusable": True,
                }
            if not allowed:
                return {
                    "items": [],
                    "method": "pgvector" if c.postgres else "local_cosine",
                    "scan_truncated": False,
                }
            if c.postgres:
                query_sql = "SELECT c.id,c.document_id,c.ordinal,c.text FROM knowledge_vectors v JOIN chunks c ON c.id=v.chunk_id AND c.user_id=v.user_id WHERE v.user_id=? AND v.model=? AND vector_dims(v.embedding)=? AND (v.embedding <#> v.embedding) < 0 AND c.document_id=ANY(?::text[])"
                params = (user, profile[1], len(values), sorted(allowed))
                if threshold is not None:
                    query_sql += " AND (v.embedding <=> ?::vector) <= ?"
                    params += (json.dumps(values), 1 - threshold)
                query_sql += " ORDER BY v.embedding <=> ?::vector,c.id LIMIT ?"
                rows = c.execute(query_sql, params + (json.dumps(values), limit)).fetchall()
                return {
                    "items": [dict(r) for r in rows],
                    "method": "pgvector",
                    "scan_truncated": False,
                }
            scores, cursor, scanned, usable, truncated = [], "", 0, 0, False
            authorized = json.dumps(sorted(allowed))
            while scanned < SEMANTIC_SCAN_LIMIT:
                size = min(SEMANTIC_PAGE_SIZE, SEMANTIC_SCAN_LIMIT - scanned)
                rows = c.execute(
                    "SELECT c.id,c.document_id,c.ordinal,c.text,v.embedding FROM local_vectors v JOIN chunks c ON c.id=v.chunk_id AND c.user_id=v.user_id WHERE v.user_id=? AND v.model=? AND c.document_id IN (SELECT value FROM json_each(?)) AND c.id>? ORDER BY c.id LIMIT ?",
                    (user, profile[1], authorized, cursor, size + 1),
                ).fetchall()
                page = rows[:size]
                for row in page:
                    vector = json.loads(row["embedding"])
                    if len(vector) == len(values) and any(vector):
                        usable += 1
                        similarity = cosine(values, vector)
                        if threshold is not None and similarity < threshold:
                            continue
                        scores.append(
                            (
                                similarity,
                                {k: row[k] for k in ("id", "document_id", "ordinal", "text")},
                            )
                        )
                scores.sort(key=lambda item: (-item[0], item[1]["id"]))
                del scores[limit:]
                scanned += len(page)
                if len(rows) <= size:
                    break
                cursor = page[-1]["id"]
                if scanned == SEMANTIC_SCAN_LIMIT:
                    truncated = True
        if scores:
            return {
                "items": [row for _, row in scores],
                "method": "local_cosine",
                "scan_truncated": truncated,
            }
        if scanned:
            return {
                "items": [],
                "method": "local_cosine",
                "scan_truncated": truncated,
                "no_usable_vectors": not usable,
                "threshold_filtered": bool(usable and threshold is not None),
            }
        return None

    if profile:
        result = await run(semantic_search)
        if result is not None:
            return result

    def lexical_search():
        from app.lexical_terms import score as lexical_score
        from app.lexical_terms import terms as lexical_terms

        terms = lexical_terms(query)
        scores = []
        scanned = 0
        cursor = ""
        truncated = False
        with db() as c:
            allowed = eligible_documents(c, user)
            while terms and allowed and scanned < LEXICAL_SCAN_LIMIT:
                size = min(LEXICAL_PAGE_SIZE, LEXICAL_SCAN_LIMIT - scanned)
                rows = c.execute(
                    "SELECT id,document_id,ordinal,text FROM chunks WHERE user_id=? AND id>? ORDER BY id LIMIT ?",
                    (user, cursor, size + 1),
                ).fetchall()
                page = rows[:size]
                for row in page:
                    if row["document_id"] in allowed:
                        score = lexical_score(terms, row["text"])
                        if score:
                            scores.append((score, dict(row)))
                scores.sort(key=lambda item: (-item[0], item[1]["id"]))
                del scores[limit:]
                scanned += len(page)
                if len(rows) <= size:
                    break
                cursor = page[-1]["id"]
                if scanned == LEXICAL_SCAN_LIMIT:
                    truncated = True
        return {
            "items": [row for _, row in scores],
            "method": "lexical",
            "semantic_unavailable": semantic_error is not None,
            "scan_truncated": truncated,
        }

    return await run(lexical_search)
