import json
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import Field

from app.blocking import run as run_blocking
from app.db import changed, db, revision
from app.models import Model
from app.runtime import node_role, require_network
from app.security import owner
from app.sync import PROTOCOL, Operation, apply_data, dumps, receive, remember, run, seed, state

router = APIRouter(prefix="/api/sync", tags=["sync"])


def server(user, protocol=None, negotiate=False):
    if node_role() != "server":
        raise HTTPException(409, "This endpoint belongs to the canonical server")
    require_network(user)
    if not negotiate and protocol != str(PROTOCOL):
        raise HTTPException(409, {"code": "SYNC_PROTOCOL_UPGRADE_REQUIRED", "protocol": PROTOCOL})


@router.get("/identity")
async def identity(user=Depends(owner)):
    await run_blocking(server, user, negotiate=True)
    return {"user_id": user, "protocol": PROTOCOL, "capabilities": ["study_preview_v1"]}


@router.post("/push")
async def push(
    body: Operation, user=Depends(owner), x_knowly_sync_protocol: str | None = Header(default=None)
):
    await run_blocking(server, user, x_knowly_sync_protocol)
    if body.entity_type == "resource":
        raise HTTPException(409, {"code": "SYNC_STUDY_MATERIAL_TRANSFER_DISABLED"})
    return await receive(user, body)


@router.get("/pull")
async def pull(
    after: int = Query(default=0, ge=0),
    user=Depends(owner),
    x_knowly_sync_protocol: str | None = Header(default=None),
):
    return await run_blocking(_pull, user, after, x_knowly_sync_protocol)


def _pull(user, after, x_knowly_sync_protocol):
    server(user, x_knowly_sync_protocol)
    with db(write=True) as c:
        revision(c, user)
        seed(c, user)
        rows = c.execute(
            "SELECT * FROM sync_entities WHERE user_id=? AND seq>? AND entity_type IN ('task','timetable','document','subject','topic','card') ORDER BY seq LIMIT 101",
            (user, after),
        ).fetchall()
        items, size = [], 0
        for row in rows[:100]:
            item = {k: row[k] for k in ("entity_type", "entity_id", "version", "seq")}
            item.update(payload=json.loads(row["payload"]), deleted=bool(row["deleted"]))
            size += len(dumps(item).encode())
            if size > 8 * 1024 * 1024:
                break
            items.append(item)
    return {
        "items": items,
        "next_cursor": items[-1]["seq"] if items else after,
        "has_more": len(rows) > len(items),
    }


@router.get("/study-previews")
async def study_previews(
    response: Response,
    after: str | None = Query(default=None, max_length=36),
    user=Depends(owner),
    x_knowly_sync_protocol: str | None = Header(default=None),
):
    from app.sync_study_preview import page

    await run_blocking(server, user, x_knowly_sync_protocol)
    response.headers["Cache-Control"] = "private, no-store"
    return await run_blocking(page, user, after)


class PreviewSettings(Model):
    enabled: bool = Field(strict=True)
    acknowledge_offline_copy: bool = Field(default=False, strict=True)
    clear_cached: bool = Field(default=False, strict=True)


@router.put("/study-previews/settings")
async def preview_settings(body: PreviewSettings, user=Depends(owner)):
    from app.sync_preview_cache import configure

    return await run_blocking(
        configure, user, body.enabled, body.acknowledge_offline_copy, body.clear_cached
    )


@router.get("/study-previews/status")
async def preview_status(response: Response, user=Depends(owner)):
    from app.sync_preview_cache import status

    response.headers["Cache-Control"] = "private, no-store"
    return await run_blocking(status, user)


@router.get("/study-previews/cache/{task_id}")
async def preview_cache(task_id: UUID, response: Response, user=Depends(owner)):
    from app.sync_preview_cache import read

    response.headers["Cache-Control"] = "private, no-store"
    return await run_blocking(read, user, str(task_id))


class Settings(Model):
    enabled: bool
    remote_user_id: UUID


@router.put("/settings")
async def settings(body: Settings, user=Depends(owner)):
    return await run_blocking(_settings, body, user)


def _settings(body, user):
    if node_role() != "device":
        raise HTTPException(409, "Settings belong to a device")
    with db(write=True) as c:
        revision(c, user)
        old = c.execute("SELECT * FROM sync_settings WHERE user_id=?", (user,)).fetchone()
        if old and old["remote_user_id"] != str(body.remote_user_id):
            raise HTTPException(409, "Use a separate local profile for a different cloud account")
        if body.enabled or old is None:
            from app.study_progress_sync import guard_enable

            guard_enable(c, user)
        if old is not None and bool(old["enabled"]) != body.enabled:
            from app.sync_preview_cache import invalidate_for_sync_change

            invalidate_for_sync_change(c, user)
        c.execute(
            "INSERT INTO sync_settings(user_id,enabled,remote_user_id) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled",
            (user, int(body.enabled), str(body.remote_user_id)),
        )
        if body.enabled:
            seed(c, user)
    return {"enabled": body.enabled, "remote_user_id": str(body.remote_user_id)}


@router.get("/status")
async def status(user=Depends(owner)):
    return await run_blocking(_status, user)


def _status(user):
    with db() as c:
        settings_row = c.execute("SELECT * FROM sync_settings WHERE user_id=?", (user,)).fetchone()
        deferred = c.execute(
            "SELECT count(*) AS n FROM sync_inbox WHERE user_id=?", (user,)
        ).fetchone()["n"]
        pending = c.execute(
            "SELECT count(*) AS n FROM sync_outbox WHERE user_id=?", (user,)
        ).fetchone()["n"]
        actionable = c.execute(
            "SELECT count(*) AS n FROM sync_outbox WHERE user_id=? AND entity_type IN ('task','timetable','document','subject','topic','card')",
            (user,),
        ).fetchone()["n"]
        blocked_resources = c.execute(
            "SELECT count(*) AS n FROM sync_outbox WHERE user_id=? AND entity_type='resource'",
            (user,),
        ).fetchone()["n"]
        blocked_deferred = c.execute(
            "SELECT count(*) AS n FROM sync_inbox WHERE user_id=? AND entity_type='resource'",
            (user,),
        ).fetchone()["n"]
        conflicts = c.execute(
            "SELECT entity_type,entity_id,remote FROM sync_conflicts WHERE user_id=?", (user,)
        ).fetchall()
    return {
        "settings": dict(settings_row) if settings_row else None,
        "pending": actionable,
        "pending_total": pending,
        "deferred": deferred,
        "blocked_resource_pending": blocked_resources,
        "blocked_unsupported_pending": pending - actionable - blocked_resources,
        "blocked_resource_deferred": blocked_deferred,
        "study_material_sync": "disabled",
        "study_preview_sync": "opt_in",
        "learning_data_sync": "active",
        "conflicts": [
            {
                **dict(r),
                "remote": {"content_withheld": True}
                if r["entity_type"] == "resource"
                else json.loads(r["remote"]),
            }
            for r in conflicts
        ],
    }


class Run(Model):
    access_token: str = Field(min_length=1, max_length=10000)


@router.post("/run")
async def synchronize(body: Run, user=Depends(owner)):
    return await run(user, body.access_token)


class Resolution(Model):
    entity_type: Literal["task", "timetable", "document", "resource", "subject", "topic", "card"]
    entity_id: str = Field(max_length=100)
    keep: Literal["local", "remote"]


@router.post("/resolve")
async def resolve(body: Resolution, user=Depends(owner)):
    return await run_blocking(_resolve, body, user)


def _resolve(body, user):
    if body.entity_type == "resource":
        raise HTTPException(409, {"code": "SYNC_STUDY_MATERIAL_TRANSFER_DISABLED"})
    with db(write=True) as c:
        revision(c, user)
        args = (user, body.entity_type, body.entity_id)
        row = c.execute(
            "SELECT * FROM sync_conflicts WHERE user_id=? AND entity_type=? AND entity_id=?", args
        ).fetchone()
        if not row:
            raise HTTPException(404, "Conflict not found")
        remote = json.loads(row["remote"])
        if state(c, user, body.entity_type, body.entity_id)["version"] > remote["version"]:
            raise HTTPException(409, "Conflict superseded; synchronize again")
        if body.keep == "remote" and body.entity_type == "document" and not remote["deleted"]:
            # Download in a normal sync pass before making a remote document authoritative.
            c.execute(
                "DELETE FROM sync_outbox WHERE user_id=? AND entity_type=? AND entity_id=?", args
            )
            c.execute("UPDATE sync_settings SET cursor=0 WHERE user_id=?", (user,))
            c.execute(
                "DELETE FROM sync_entities WHERE user_id=? AND entity_type=? AND entity_id=?", args
            )
        elif body.keep == "remote":
            apply_data(
                c, user, body.entity_type, body.entity_id, remote["payload"], remote["deleted"]
            )
            from app.study_progress_sync import apply_progress

            apply_progress(c, user, remote)
            remember(c, user, remote)
            c.execute(
                "DELETE FROM sync_outbox WHERE user_id=? AND entity_type=? AND entity_id=?", args
            )
        else:
            remember(c, user, remote)
            c.execute(
                "UPDATE sync_outbox SET id=?,base_version=? WHERE user_id=? AND entity_type=? AND entity_id=?",
                (str(uuid4()), remote["version"], *args),
            )
        c.execute(
            "DELETE FROM sync_conflicts WHERE user_id=? AND entity_type=? AND entity_id=?", args
        )
        changed(c, user, "sync.resolved", body.entity_id)
    return {"status": "resolved", "keep": body.keep}
