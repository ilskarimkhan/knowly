"""Internal parser container: no database, provider keys or public ingress."""

import os
import secrets

from fastapi import FastAPI, HTTPException, Request

from app.documents import MAX_BYTES, MIMES, parse_async
from app.ingress import IngressGuard

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(IngressGuard)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/parse/{ext}")
async def parse(ext: str, request: Request):
    expected = os.getenv("KNOWLY_PARSER_TOKEN", "")
    token = request.headers.get("X-Knowly-Parser-Token", "")
    if not expected or not secrets.compare_digest(expected.encode(), token.encode()):
        raise HTTPException(401, "Unauthorized")
    if os.getenv("KNOWLY_PARSER_URL") or ext not in MIMES:
        raise HTTPException(503, "Invalid parser configuration")
    parts, size = [], 0
    async for part in request.stream():
        size += len(part)
        if size > MAX_BYTES:
            raise HTTPException(413, "File too large")
        parts.append(part)
    return await parse_async("input." + ext, b"".join(parts))
