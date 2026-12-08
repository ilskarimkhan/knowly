import os
import shutil
import time
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from pydantic import Field, field_validator

from app.blocking import run, snapshot
from app.db import changed, db
from app.models import Model
from app.runtime import PURPOSES, deployment_mode, hardware, mode, node_role, preferences
from app.security import owner
from app.telegram_voice_settings import VoiceReplySettings
from app.web_search import SearchConsent

router = APIRouter(prefix="/api/runtime", tags=["local runtime"])


@router.put("/web-search-consent")
async def set_web_search_consent(body: SearchConsent, user=Depends(owner)):
    from app.db import revision
    from app.web_search import consent_locked

    def save():
        with db(write=True) as c:
            revision(c, user)
            return consent_locked(c, user, body)

    return JSONResponse(await run(save), headers={"Cache-Control": "private, no-store"})


@router.put("/page-read-consent")
async def set_page_read_consent(body: SearchConsent, user=Depends(owner)):
    from app.db import revision
    from app.web_search import consent_locked

    def save():
        with db(write=True) as c:
            revision(c, user)
            return consent_locked(c, user, body, provider="web", purpose="page_read")

    return JSONResponse(await run(save), headers={"Cache-Control": "private, no-store"})


@router.put("/youtube-metadata-consent")
async def set_youtube_metadata_consent(body: SearchConsent, user=Depends(owner)):
    from app.db import revision
    from app.web_search import consent_locked

    def save():
        with db(write=True) as c:
            revision(c, user)
            return consent_locked(c, user, body, provider="youtube", purpose="youtube_metadata")

    return JSONResponse(await run(save), headers={"Cache-Control": "private, no-store"})


@router.get("/telegram-latency")
async def telegram_latency(user=Depends(owner)):
    from app.telegram_metrics import TTL, recent

    return {"samples": recent(user), "retention_seconds": TTL, "scope": "api_process"}


@router.get("/diagnostics")
async def diagnostics(user=Depends(owner)):
    """Account queue counts and process capacity, without message data or errors."""

    def queue():
        now = time.time()
        with db(read_only=True) as c:
            rows = c.execute(
                "SELECT kind,status,COUNT(*) AS total,"
                "SUM(CASE WHEN status='pending' AND available_at<=? THEN 1 ELSE 0 END) AS ready,"
                "SUM(CASE WHEN status='running' AND lease_until<=? THEN 1 ELSE 0 END) AS expired_leases,"
                "MIN(CASE WHEN status='pending' AND available_at<=? THEN available_at END) AS oldest_ready "
                "FROM jobs WHERE user_id=? GROUP BY kind,status",
                (now, now, now, user),
            ).fetchall()
            from app.pilot_telemetry import pilot_funnel_snapshot
            from app.queueing import queue_depth_snapshot
            from app.worker_health import status

            workers = status(c)
            queue_depths = queue_depth_snapshot(c)
            pilot_funnel = pilot_funnel_snapshot(c, user)
        jobs = [
            {
                "kind": row["kind"],
                "status": row["status"],
                "total": row["total"],
                "ready": row["ready"],
                "expired_leases": row["expired_leases"],
                "oldest_ready_seconds": round(max(0, now - row["oldest_ready"]), 1)
                if row["oldest_ready"] is not None
                else None,
            }
            for row in rows
        ]
        return jobs, workers, queue_depths, pilot_funnel

    from app import db_metrics
    from app.db_pool import pool_snapshot
    from app.ops_alerts import evaluate_alerts, provider_health_snapshot
    from app.queueing import DEFAULTS, limit

    jobs, workers, queue_depths, pilot_funnel = await run(queue)
    db_snap = db_metrics.snapshot()
    alerts = evaluate_alerts(
        queues=queue_depths,
        worker=workers,
        worker_required=False,
        db_snapshot=db_snap,
        providers=provider_health_snapshot(),
        emit=False,
    )
    return {
        "jobs": jobs,
        "job_scope": "authenticated_account",
        "blocking": snapshot(),
        "database": db_snap,
        "pool": pool_snapshot(),
        "queue_depths": queue_depths,
        "worker_heartbeat": workers,
        "alerts": alerts,
        "pilot_funnel": pilot_funnel,
        "queue_limits": {
            name: {"account": limit(name), "global": limit(name, True)} for name in DEFAULTS
        },
    }


@router.get("/operations")
async def operations(user=Depends(owner)):
    """Alias for runtime operational and pilot funnel diagnostics."""
    return await diagnostics(user)


class Preferences(Model):
    mode: Literal["local", "hybrid", "cloud"]
    age_group: Literal["unknown", "minor", "adult"] = "unknown"
    country: str = Field(default="unknown", pattern=r"^(unknown|[A-Z]{2})$")


@router.get("")
async def runtime(user=Depends(owner)):
    from app.local_ai import status

    return {
        "deployment_mode": deployment_mode(),
        "effective_mode": mode(user),
        "node_role": node_role(),
        "preferences": preferences(user),
        "hardware": hardware(),
        "local_models": {p: await status(p) for p in ("ollama", "llamacpp")},
        "local_tools": {
            "ocr": bool(shutil.which("tesseract")),
            "pdf_rasterizer": bool(shutil.which("pdftoppm")),
            "speech": bool(
                os.getenv("WHISPER_MODEL_PATH")
                and shutil.which(os.getenv("WHISPER_CPP_BIN", "whisper-cli"))
            ),
            "tts": bool(shutil.which("espeak-ng")),
        },
        "parser_isolation": os.getenv("KNOWLY_PARSER_SANDBOX", "limits"),
        "cloud_fallback": "never_automatic",
        "database_encrypted": os.getenv("KNOWLY_SQLITE_CIPHER", "sqlite") == "sqlcipher"
        and node_role() == "device",
    }


@router.put("/preferences")
async def set_preferences(body: Preferences, user=Depends(owner)):
    if deployment_mode() == "local" and body.mode != "local":
        raise HTTPException(409, "Restart the deployment in hybrid/cloud mode first")

    def save():
        with db(write=True) as c:
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET mode=excluded.mode,age_group=excluded.age_group,country=excluded.country",
                (user, body.mode, body.age_group, body.country),
            )
            c.execute("DELETE FROM cloud_grants WHERE user_id=?", (user,))
            changed(c, user, "privacy.preferences")

    if body.mode == "local" or body.age_group != "adult":
        from app.api_personal import manager

        async with manager.lock:
            await run(save)
            session = manager.detach_locked(user)
        await manager.finish_suspend(session)
    else:
        await run(save)
    return preferences(user)


class Consent(Model):
    provider: Literal["groq", "gemini"]
    purposes: list[
        Literal["chat", "extraction", "timetable", "study", "embedding", "voice_stt"]
    ] = Field(min_length=1, max_length=len(PURPOSES))
    expires_in_seconds: int = Field(default=3600, ge=60, le=86400)
    acknowledged_external_processing: Literal[True]

    @field_validator("acknowledged_external_processing", mode="before")
    @classmethod
    def explicit_consent(cls, value):
        if value is not True:
            raise ValueError("Explicit consent is required")
        return value


@router.post("/cloud-consent")
async def consent(body: Consent, user=Depends(owner)):
    from app.runtime import check_provider_policy, require_network

    require_network(user)
    check_provider_policy(user, body.provider)
    expires = time.time() + body.expires_in_seconds
    with db(write=True) as c:
        for purpose in set(body.purposes):
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?) ON CONFLICT(user_id,provider,purpose) DO UPDATE SET expires_at=excluded.expires_at",
                (user, body.provider, purpose, expires),
            )
        changed(c, user, "privacy.cloud-granted")
    return {"expires_at": expires, "provider": body.provider, "purposes": body.purposes}


@router.delete("/cloud-consent")
async def revoke(user=Depends(owner)):
    with db(write=True) as c:
        c.execute("DELETE FROM cloud_grants WHERE user_id=?", (user,))
        changed(c, user, "privacy.cloud-revoked")
    return {"status": "revoked"}


@router.get("/voice-reply/{source_id}")
async def voice_reply_settings(source_id: UUID, user=Depends(owner)):
    from app.telegram_voice_settings import read

    return JSONResponse(
        await run(read, user, source_id), headers={"Cache-Control": "private, no-store"}
    )


@router.put("/voice-reply/{source_id}")
async def update_voice_reply_settings(
    source_id: UUID, body: VoiceReplySettings, user=Depends(owner)
):
    from app.telegram_voice_settings import save

    return JSONResponse(
        await run(save, user, source_id, body), headers={"Cache-Control": "private, no-store"}
    )


@router.post("/ocr")
async def ocr(file: UploadFile = File(...), user=Depends(owner)):
    from app.documents import MAX_BYTES
    from app.local_media import recognize

    return await recognize(file.filename or "image.png", await file.read(MAX_BYTES + 1))


@router.post("/transcribe")
async def transcribe(file: UploadFile = File(...), user=Depends(owner)):
    from app.documents import MAX_BYTES
    from app.local_media import transcribe as speech

    return await speech(await file.read(MAX_BYTES + 1))


class Speech(Model):
    text: str = Field(min_length=1, max_length=4000)


@router.post("/speak")
async def speak(body: Speech, user=Depends(owner)):
    from fastapi.responses import Response

    from app.local_media import speak as tts

    return Response(
        await tts(body.text), media_type="audio/wav", headers={"Cache-Control": "no-store"}
    )
