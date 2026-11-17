"""Knowly application entrypoint; endpoint modules share domain services."""

import asyncio
import os
import re
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app import (
    api_auth_hub,
    api_calendar,
    api_core,
    api_hooks,
    api_learning,
    api_news,
    api_personal,
    api_plans,
    api_review,
    api_runtime,
    api_sync,
    api_telegram_business,
    api_voice,
    api_web_watcher,
    miniapp,
)
from app.db import db as db
from app.documents import MAX_BYTES
from app.ingress import IngressGuard


class BodyLimit:
    def __init__(self, app):
        self.app = app
        from app.db_policy import number

        maximum = number("KNOWLY_MAX_HTTP_INFLIGHT", 16, 1, 256, integer=True)
        configured = number("KNOWLY_MAX_BODY_INFLIGHT", 8, 1, 128, integer=True)
        self.max_readers = min(configured, max(1, maximum - 1))
        self.max_per_peer = number("KNOWLY_MAX_BODY_PER_PEER", 4, 1, 128, integer=True)
        self.max_buffered = number(
            "KNOWLY_HTTP_BODY_BUDGET_BYTES",
            64 * 1024 * 1024,
            20 * 1024 * 1024,
            512 * 1024 * 1024,
            integer=True,
        )
        self.timeout = number("KNOWLY_HTTP_BODY_TIMEOUT_SECONDS", 30, 0.05, 300)
        self.upload_timeout = number("KNOWLY_HTTP_UPLOAD_TIMEOUT_SECONDS", 90, 0.05, 300)
        self.readers, self.buffered, self.peers = 0, 0, {}

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") in ("GET", "OPTIONS"):
            return await self.app(scope, receive, send)
        limit = 1024 * 1024 if scope["path"].startswith("/hooks/") else MAX_BYTES + 1024 * 1024
        if scope["path"] == "/api/calendar/microsoft/callback" or scope["path"].startswith(
            "/api/calendar/microsoft/launch/"
        ):
            limit = 16384
        if scope["path"] == "/api/sync/push":
            limit = 20 * 1024 * 1024
        peer = (scope.get("client") or ("unknown",))[0]
        if self.readers >= self.max_readers or self.peers.get(peer, 0) >= self.max_per_peer:
            return await JSONResponse(
                {"detail": "Request body capacity exceeded"},
                status_code=429,
                headers={"Retry-After": "1"},
            )(scope, receive, send)
        headers = dict(scope.get("headers", []))
        upload = headers.get(b"content-type", b"").lower().startswith(b"multipart/form-data")
        upload = upload or scope["path"] == "/api/sync/push"
        self.readers += 1
        self.peers[peer] = self.peers.get(peer, 0) + 1
        chunks, size = [], 0
        try:
            try:
                async with asyncio.timeout(self.upload_timeout if upload else self.timeout):
                    while True:
                        message = await receive()
                        if message["type"] == "http.disconnect":
                            return
                        part = message.get("body", b"")
                        if size + len(part) > limit:
                            return await JSONResponse(
                                {"detail": "Request body too large"}, status_code=413
                            )(scope, receive, send)
                        if self.buffered + len(part) > self.max_buffered:
                            return await JSONResponse(
                                {"detail": "Request body capacity exceeded"},
                                status_code=503,
                                headers={"Retry-After": "1"},
                            )(scope, receive, send)
                        size += len(part)
                        self.buffered += len(part)
                        chunks.append(part)
                        if not message.get("more_body"):
                            break
            except TimeoutError:
                return await JSONResponse({"detail": "Request body timed out"}, status_code=408)(
                    scope, receive, send
                )
            finally:
                self.readers -= 1
                self.peers[peer] -= 1
                if not self.peers[peer]:
                    del self.peers[peer]
            body = b"".join(chunks)
            chunks.clear()
            sent = False

            async def replay():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

            await self.app(scope, replay, send)
        finally:
            self.buffered -= size


@asynccontextmanager
async def lifespan(app):
    try:
        from app.schema_guard import check_server_schema

        await asyncio.to_thread(check_server_schema)
        yield
    finally:
        await api_personal.manager.close()
        from app.db_pool import close_pools
        from app.http_client import close_http_client

        await close_http_client()
        await asyncio.to_thread(close_pools)


app = FastAPI(
    lifespan=lifespan,
    title="Knowly Backend",
    version="0.3.0",
    description="API, durable worker, Supabase, typed AI, planning and messenger adapters. Configure providers before live use.",
)
app.add_middleware(BodyLimit)
app.add_middleware(IngressGuard)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("KNOWLY_CORS_ORIGINS", "http://localhost:3000").split(","),
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


for module in (
    api_auth_hub,
    api_core,
    api_plans,
    api_learning,
    api_news,
    api_voice,
    api_hooks,
    api_runtime,
    api_telegram_business,
    api_review,
    api_sync,
    api_personal,
    api_calendar,
    api_web_watcher,
    miniapp,
):
    app.include_router(module.router)


@app.get("/health")
async def health():
    build = os.getenv("KNOWLY_BUILD_REVISION", "")
    return {
        "status": "ok",
        "version": "0.3.0",
        "build_revision": build if re.fullmatch(r"[0-9a-f]{40}", build) else None,
        "features": {
            "agent_documents": True,
            "telegram_ui": True,
            "telegram_inline_navigation": True,
            "telegram_batched_reads": True,
            "responsive_worker": True,
            "telegram_typing": True,
            "task_sessions": True,
            "document_evidence": True,
            "proposal_corrections": True,
        },
    }


@app.get("/ready", tags=["operations"])
async def ready():
    from app.readiness import probe

    result = await probe()
    return JSONResponse(
        result,
        status_code=200 if result["status"] == "ready" else 503,
        headers={"Cache-Control": "no-store"},
    )


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    return JSONResponse(
        {
            "detail": [
                {"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()
            ]
        },
        status_code=422,
    )


@app.exception_handler(ValidationError)
async def webhook_validation_error(request, exc):
    return JSONResponse({"detail": "Invalid provider payload"}, status_code=422)
