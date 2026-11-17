"""app/api_web_watcher.py - FastAPI Routes for Autonomous Web Watcher (Phase 5).

Exposes:
  - POST /api/watcher/targets: Registers a target URL and selector to monitor.
  - GET /api/watcher/targets: Lists active web monitoring subscriptions.
  - POST /api/watcher/targets/{target_id}/check: Triggers an immediate check for changes.
  - DELETE /api/watcher/targets/{target_id}: Removes an observation target.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.db import db
from app.web_watcher import (
    check_target_for_changes,
    create_watch_target,
    delete_watch_target,
    list_watch_targets,
)

router = APIRouter(prefix="/api/watcher", tags=["web-watcher"])


class TargetCreateRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=100)
    url: str = Field(min_length=5, max_length=1000)
    title: str | None = Field(default=None, max_length=200)
    selector: str = Field(default="", max_length=200)
    interval_hours: int = Field(default=24, ge=1, le=168)


@router.post("/targets", status_code=201)
async def create_target(body: TargetCreateRequest):
    """Registers a new web observation target."""
    with db(write=True) as c:
        try:
            target = create_watch_target(
                c,
                user_id=body.user_id,
                url=body.url,
                title=body.title,
                selector=body.selector,
                interval_hours=body.interval_hours,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    return target


@router.get("/targets")
async def get_targets(user_id: str = Query(..., min_length=1, max_length=100)):
    """Lists all monitored targets for the user."""
    with db(read_only=True) as c:
        targets = list_watch_targets(c, user_id=user_id)
    return {"targets": targets}


@router.post("/targets/{target_id}/check")
async def check_target(
    target_id: str,
    user_id: str = Query(..., min_length=1, max_length=100),
):
    """Triggers an on-demand check for changes."""
    with db(write=True) as c:
        try:
            res = check_target_for_changes(c, user_id=user_id, target_id=target_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
    return res


@router.delete("/targets/{target_id}")
async def remove_target(
    target_id: str,
    user_id: str = Query(..., min_length=1, max_length=100),
):
    """Deletes an observation target."""
    with db(write=True) as c:
        res = delete_watch_target(c, user_id=user_id, target_id=target_id)
    return res
