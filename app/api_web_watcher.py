"""app/api_web_watcher.py - FastAPI Routes for Autonomous Web Watcher (Phase 5).

Exposes:
  - POST /api/watcher/targets: Registers a target URL and selector to monitor.
  - GET /api/watcher/targets: Lists active web monitoring subscriptions.
  - POST /api/watcher/targets/{target_id}/check: Triggers an immediate check for changes.
  - DELETE /api/watcher/targets/{target_id}: Removes an observation target.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.blocking import run
from app.db import db
from app.security import owner
from app.web_watcher import (
    check_target_for_changes,
    create_watch_target,
    delete_watch_target,
    list_watch_targets,
)

router = APIRouter(prefix="/api/watcher", tags=["web-watcher"])


class TargetCreateRequest(BaseModel):
    url: str = Field(min_length=5, max_length=1000)
    title: str | None = Field(default=None, max_length=200)
    selector: str = Field(default="", max_length=200)
    interval_hours: int = Field(default=24, ge=1, le=168)


@router.post("/targets", status_code=201)
async def create_target(body: TargetCreateRequest, user: str = Depends(owner)):
    """Registers a new web observation target."""

    def _work():
        with db(write=True) as c:
            c.execute(
                "INSERT INTO user_state (user_id, revision) VALUES (?, 0) "
                "ON CONFLICT(user_id) DO NOTHING",
                (user,),
            )
            try:
                return create_watch_target(
                    c,
                    user_id=user,
                    url=body.url,
                    title=body.title,
                    selector=body.selector,
                    interval_hours=body.interval_hours,
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc

    return await run(_work)


@router.get("/targets")
async def get_targets(user: str = Depends(owner)):
    """Lists all monitored targets for the user."""

    def _work():
        with db(read_only=True) as c:
            return list_watch_targets(c, user_id=user)

    targets = await run(_work)
    return {"targets": targets}


@router.post("/targets/{target_id}/check")
async def check_target(
    target_id: str,
    user: str = Depends(owner),
):
    """Triggers an on-demand check for changes."""

    def _work():
        with db(write=True) as c:
            try:
                return check_target_for_changes(c, user_id=user, target_id=target_id)
            except ValueError as exc:
                raise HTTPException(404, str(exc)) from exc

    return await run(_work)


@router.delete("/targets/{target_id}")
async def remove_target(
    target_id: str,
    user: str = Depends(owner),
):
    """Deletes an observation target."""

    def _work():
        with db(write=True) as c:
            return delete_watch_target(c, user_id=user, target_id=target_id)

    return await run(_work)
