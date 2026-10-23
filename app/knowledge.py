"""Gemini embeddings + pgvector, with a portable lexical development fallback."""

import json
import math
import os
from urllib.parse import quote
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.db import db


async def embed(user, text):
    from app.ai import reserve_call

    key = os.getenv("GEMINI_API_KEY")
    model = os.getenv("GEMINI_EMBED_MODEL")
    if not key or not model:
        raise HTTPException(503, "Gemini embedding model/key not configured")
    reserve_call(user)
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{quote(model, safe='')}:embedContent",
                headers={"x-goog-api-key": key},
                json={"model": "models/" + model, "content": {"parts": [{"text": text[:12000]}]}},
            )
        if response.status_code != 200:
            raise HTTPException(502, "Embedding provider failed")
        values = response.json()["embedding"]["values"]
        if (
            not values
            or len(values) > 4096
            or any(not isinstance(v, (float, int)) or not math.isfinite(v) for v in values)
        ):
            raise ValueError("Invalid vector")
        return values
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(502, "Invalid embedding response") from None


async def index(user, document_id):
    if not os.getenv("DATABASE_URL"):
        raise HTTPException(409, "Vector indexing requires PostgreSQL")
    from app.service import enqueue

    with db(write=True) as c:
        chunks = c.execute(
            "SELECT id FROM chunks WHERE user_id=? AND document_id=?", (user, document_id)
        ).fetchall()
        for chunk in chunks:
            enqueue(
                c,
                user,
                "embed_chunk",
                {"chunk_id": chunk["id"]},
                "embed-chunk:" + chunk["id"] + ":" + os.getenv("GEMINI_EMBED_MODEL", ""),
            )
    return {"chunks_queued": len(chunks)}


async def index_chunk(user, chunk_id):
    model = os.getenv("GEMINI_EMBED_MODEL")
    with db() as c:
        chunk = c.execute(
            "SELECT id,text FROM chunks WHERE user_id=? AND id=?", (user, chunk_id)
        ).fetchone()
        if not chunk:
            raise HTTPException(404, "Chunk not found")
        if c.execute(
            "SELECT 1 FROM knowledge_vectors WHERE user_id=? AND chunk_id=? AND model=?",
            (user, chunk_id, model),
        ).fetchone():
            return {"status": "already_indexed"}
    values = await embed(user, chunk["text"])
    with db(write=True) as c:
        c.execute(
            "INSERT INTO knowledge_vectors(id,user_id,chunk_id,model,embedding) VALUES(?,?,?,?,?::vector) ON CONFLICT(user_id,chunk_id,model) DO NOTHING",
            (str(uuid4()), user, chunk_id, model, json.dumps(values)),
        )
    return {"chunk_id": chunk_id}


async def retrieve(user, query, limit=10):
    if os.getenv("DATABASE_URL") and os.getenv("GEMINI_EMBED_MODEL"):
        values = await embed(user, query)
        with db() as c:
            rows = c.execute(
                "SELECT c.id,c.document_id,c.ordinal,c.text FROM knowledge_vectors v JOIN chunks c ON c.id=v.chunk_id AND c.user_id=v.user_id WHERE v.user_id=? AND v.model=? AND vector_dims(v.embedding)=? ORDER BY v.embedding <=> ?::vector LIMIT ?",
                (user, os.getenv("GEMINI_EMBED_MODEL"), len(values), json.dumps(values), limit),
            ).fetchall()
        return {"items": [dict(r) for r in rows], "method": "pgvector"}
    terms = query.casefold().split()
    with db() as c:
        rows = c.execute(
            "SELECT id,document_id,ordinal,text FROM chunks WHERE user_id=? LIMIT 2000", (user,)
        ).fetchall()
    scores = [(sum(t in r["text"].casefold() for t in terms), dict(r)) for r in rows]
    return {
        "items": [r for score, r in sorted(scores, key=lambda x: -x[0])[:limit] if score],
        "method": "lexical",
    }
