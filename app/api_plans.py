import json
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import Field

from app.ai import UNTRUSTED, ai
from app.db import db, revision
from app.documents import MAX_BYTES, parse_async
from app.models import Model, Schedule, TimetableExtraction
from app.planner import load_schedule, make_plan, tasks_for
from app.security import owner, scrub
from app.service import (
    preview,
    save_schedule,
)

router = APIRouter()


@router.get("/api/timetable")
async def get_timetable(user=Depends(owner)):
    with db() as c:
        return load_schedule(c, user)


@router.put("/api/timetable")
async def timetable(body: Schedule, user=Depends(owner)):
    with db(write=True) as c:
        value = save_schedule(c, user, body)
    return {**body.model_dump(), "revision": value}


class TextParse(Model):
    text: str = Field(min_length=1, max_length=20000)
    provider: Literal["groq", "gemini"] = "groq"


@router.post("/api/timetable/parse-text")
async def parse_schedule(body: TextParse, user=Depends(owner)):
    result = await ai.generate(
        user,
        body.provider,
        TimetableExtraction,
        UNTRUSTED
        + " Extract available study windows, busy periods and timezone. Ask for review on ambiguous times; this is a draft and must not be saved automatically.",
        {"text": scrub(body.text)},
    )
    if result.confidence < 0.6:
        raise HTTPException(422, {"code": "LOW_CONFIDENCE", "fields": result.uncertain_fields})
    return {"draft": result.model_dump(), "requires_confirmation": True}


@router.post("/api/timetable/parse")
async def parse_schedule_file(file: UploadFile = File(...), user=Depends(owner)):
    data = await file.read(MAX_BYTES + 1)
    name = file.filename or ""
    if name.lower().endswith((".png", ".jpg", ".jpeg")):
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "Maximum size 10 MiB")
        mime = (
            "image/png"
            if data.startswith(b"\x89PNG\r\n\x1a\n")
            else "image/jpeg"
            if data.startswith(b"\xff\xd8\xff")
            else None
        )
        if not mime:
            raise HTTPException(415, "Invalid image signature")
        result = await ai.generate(
            user,
            "gemini",
            TimetableExtraction,
            UNTRUSTED
            + " Extract timetable into explicit available and blocked windows. Do not guess unreadable fields.",
            {"request": "Extract timetable draft"},
            image=(mime, data),
        )
    else:
        parsed = await parse_async(name, data)
        if parsed["needs_ocr"]:
            raise HTTPException(422, {"code": "OCR_REQUIRED", "fields": ["file"]})
        result = await ai.generate(
            user,
            "gemini",
            TimetableExtraction,
            UNTRUSTED + " Extract timetable as a draft.",
            {"text": scrub(parsed["text"])},
        )
    if result.confidence < 0.6:
        raise HTTPException(422, {"code": "LOW_CONFIDENCE", "fields": result.uncertain_fields})
    return {"draft": result.model_dump(), "requires_confirmation": True}


@router.get("/api/plan/today")
async def plan(
    plan_date: date | None = None, view: Literal["day", "week"] = "day", user=Depends(owner)
):
    with db(write=True) as c:
        schedule = load_schedule(c, user)
        day = plan_date or datetime.now(timezone.utc).astimezone(ZoneInfo(schedule.timezone)).date()
        if view == "day":
            return preview(c, user, day)
        tasks = tasks_for(c, user)
        used = set()
        days = []
        for i in range(7):
            p = make_plan(schedule, tasks, day + timedelta(days=i), exclude=used)
            used.update(s["task_id"] for s in p["steps"])
            days.append(p)
        return {"days": days, "revision": revision(c, user)}


class SavePlan(Model):
    plan_date: date
    expected_version: int = Field(ge=0)
    expected_revision: int = Field(ge=0)


@router.post("/api/plan/save")
async def save_plan(body: SavePlan, user=Depends(owner)):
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


@router.get("/api/plan/saved/{plan_date}")
async def saved_plan(plan_date: date, user=Depends(owner)):
    with db() as c:
        row = c.execute(
            "SELECT * FROM plans WHERE user_id=? AND plan_date=?", (user, plan_date.isoformat())
        ).fetchone()
        if not row:
            raise HTTPException(404, "Saved plan not found")
        result = json.loads(row["content"])
        result["stale"] = row["base_revision"] != revision(c, user)
    return result


@router.get("/api/changes")
async def changes(after: int = Query(default=0, ge=0), user=Depends(owner)):
    with db() as c:
        rows = c.execute(
            "SELECT revision,kind,created_at,entity_id FROM changes WHERE user_id=? AND revision>? ORDER BY revision LIMIT 100",
            (user, after),
        ).fetchall()
    items = [dict(r) for r in rows]
    return {"items": items, "next_cursor": items[-1]["revision"] if items else after}
