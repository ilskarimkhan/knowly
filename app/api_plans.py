import json
from datetime import date, datetime, timezone
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from pydantic import Field

from app.ai import UNTRUSTED, ai
from app.blocking import run
from app.db import db, revision
from app.documents import MAX_BYTES, parse_async
from app.models import Model, Provider, Schedule, TimetableExtraction
from app.planner import load_schedule, plan_period
from app.security import owner, scrub
from app.service import (
    preview,
    save_schedule,
)

router = APIRouter()


@router.get("/api/timetable")
async def get_timetable(user=Depends(owner)):
    def work():
        with db() as c:
            return load_schedule(c, user)

    return await run(work)


@router.put("/api/timetable")
async def timetable(body: Schedule, user=Depends(owner)):
    def work():
        with db(write=True) as c:
            value = save_schedule(c, user, body)
        return {**body.model_dump(), "revision": value}

    return await run(work)


class TextParse(Model):
    text: str = Field(min_length=1, max_length=20000)
    provider: Provider = "auto"


@router.post("/api/timetable/parse-text")
async def parse_schedule(body: TextParse, user=Depends(owner)):
    result = await ai.generate(
        user,
        body.provider,
        TimetableExtraction,
        UNTRUSTED
        + " Extract available study windows, busy periods and timezone. Ask for review on ambiguous times; this is a draft and must not be saved automatically.",
        {"text": scrub(body.text)},
        purpose="timetable",
    )
    if result.confidence < 0.6:
        raise HTTPException(422, {"code": "LOW_CONFIDENCE", "fields": result.uncertain_fields})
    return {"draft": result.model_dump(), "requires_confirmation": True}


@router.post("/api/timetable/parse")
async def parse_schedule_file(file: UploadFile = File(...), user=Depends(owner)):
    if (file.filename or "").rsplit(".", 1)[-1].lower() in ("vtt", "srt"):
        raise HTTPException(415, "Upload captions as a document with rights confirmation")
    from app.limits import parse_attempt

    await run(parse_attempt, user)
    data = await file.read(MAX_BYTES + 1)
    name = file.filename or ""
    parsed = await parse_async(name, data)
    if parsed["needs_ocr"]:
        raise HTTPException(422, {"code": "OCR_REQUIRED", "fields": ["file"]})
    from app.document_coverage import require_complete

    require_complete(parsed)
    result = await ai.generate(
        user,
        "auto",
        TimetableExtraction,
        UNTRUSTED + " Extract timetable as a draft; do not guess unreadable fields.",
        {"text": scrub(parsed["text"])},
        purpose="timetable",
    )
    if result.confidence < 0.6:
        raise HTTPException(422, {"code": "LOW_CONFIDENCE", "fields": result.uncertain_fields})
    return {"draft": result.model_dump(), "requires_confirmation": True}


@router.get("/api/plan/today")
async def plan(
    plan_date: date | None = None,
    view: Literal["day", "week"] = "day",
    days: int | None = Query(default=None, ge=1, le=30),
    user=Depends(owner),
):
    def work():
        with db(write=True) as c:
            schedule = load_schedule(c, user)
            day = (
                plan_date
                or datetime.now(timezone.utc).astimezone(ZoneInfo(schedule.timezone)).date()
            )
            if view == "day" and days is None:
                return preview(c, user, day)
            count = days if days is not None else 7
            day_plans = plan_period(c, user, day, count=count)
            return {"days": day_plans, "revision": revision(c, user)}

    return await run(work)


@router.get("/api/plan/horizon")
async def plan_horizon_endpoint(
    response: Response,
    start_date: date | None = None,
    days: int = Query(default=7, ge=1, le=30),
    max_daily_minutes: int | None = Query(default=None, ge=30, le=720),
    user=Depends(owner),
):
    from app.planner import plan_horizon

    def work():
        with db(write=True) as c:
            return plan_horizon(
                c,
                user,
                start_date=start_date,
                days=days,
                max_daily_minutes=max_daily_minutes,
            )

    response.headers["Cache-Control"] = "private, no-store"
    return await run(work)


@router.get(
    "/api/plan/export.ics",
    response_class=Response,
    responses={
        200: {"content": {"text/calendar": {"schema": {"type": "string", "format": "binary"}}}}
    },
)
async def export_plan(user=Depends(owner)):
    from app.plan_export import build, response

    def work():
        with db(write=True) as c:
            return build(c, user)

    return response(await run(work))


class SavePlan(Model):
    plan_date: date
    expected_version: int = Field(ge=0)
    expected_revision: int = Field(ge=0)


@router.post("/api/plan/save")
async def save_plan(body: SavePlan, user=Depends(owner)):
    def work():
        with db(write=True) as c:
            current = revision(c, user)
            if current != body.expected_revision:
                raise HTTPException(409, "Tasks or timetable changed; refresh preview")
            old = c.execute(
                "SELECT * FROM plans WHERE user_id=? AND plan_date=?",
                (user, body.plan_date.isoformat()),
            ).fetchone()
            if (old["version"] if old else 0) != body.expected_version:
                raise HTTPException(409, "Plan version conflict")
            result = preview(c, user, body.plan_date)
            ident = old["id"] if old else str(uuid4())
            version = body.expected_version + 1
            result.update(persisted=True, version=version, id=ident)
            c.execute(
                "INSERT INTO plans VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,plan_date) DO UPDATE SET version=excluded.version,base_revision=excluded.base_revision,content=excluded.content",
                (ident, user, body.plan_date.isoformat(), version, current, json.dumps(result)),
            )
        return result

    return await run(work)


@router.get("/api/plan/saved/{plan_date}")
async def saved_plan(plan_date: date, user=Depends(owner)):
    def work():
        with db() as c:
            row = c.execute(
                "SELECT * FROM plans WHERE user_id=? AND plan_date=?", (user, plan_date.isoformat())
            ).fetchone()
            if not row:
                raise HTTPException(404, "Saved plan not found")
            result = json.loads(row["content"])
            result["stale"] = (
                row["base_revision"] != revision(c, user) or result.get("engine_version") != 2
            )
        return result

    return await run(work)


@router.get("/api/changes")
async def changes(after: int = Query(default=0, ge=0), user=Depends(owner)):
    def work():
        with db() as c:
            rows = c.execute(
                "SELECT revision,kind,created_at,entity_id FROM changes WHERE user_id=? AND revision>? ORDER BY revision LIMIT 100",
                (user, after),
            ).fetchall()
        items = [dict(r) for r in rows]
        return {"items": items, "next_cursor": items[-1]["revision"] if items else after}

    return await run(work)
