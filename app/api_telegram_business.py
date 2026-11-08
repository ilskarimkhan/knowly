"""Opt-in ownership preflight. Does not activate or store business connections."""

import json
import os
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import Field

from app import connectors
from app.blocking import run
from app.db import db
from app.models import Model
from app.privacy import active
from app.runtime import deployment_mode, require_network
from app.security import decrypt, owner
from app.service import source_owned
from app.telegram_business_events import parse_business_update

router = APIRouter(prefix="/api/telegram-business", tags=["telegram-business"])


class Preview(Model):
    source_id: UUID
    connection_id: str = Field(min_length=1, max_length=256, pattern=r"^[!-~]+$")


def snapshot(user, source_id):
    require_network(user)
    with db(read_only=True) as c:
        active(c, user)
        profile = c.execute(
            "SELECT mode FROM runtime_preferences WHERE user_id=?", (user,)
        ).fetchone()
        if (
            deployment_mode() == "local"
            or os.getenv("KNOWLY_OFFLINE") == "1"
            or (profile and profile["mode"] == "local")
        ):
            raise HTTPException(403, {"code": "OFFLINE_MODE"})
        source = source_owned(c, user, source_id)
        if source["platform"] != "telegram":
            raise HTTPException(404, "Telegram source not found")
        options = c.execute(
            "SELECT enabled,agent_channels FROM source_options WHERE source_id=? AND user_id=?",
            (source_id, user),
        ).fetchone()
        secret = c.execute(
            "SELECT ciphertext FROM source_secrets WHERE source_id=? AND user_id=?",
            (source_id, user),
        ).fetchone()
        if not options or not options["enabled"] or not secret:
            raise HTTPException(403, "Enabled and linked Telegram source required")
        try:
            channels = json.loads(source["channels"])
            agents = json.loads(options["agent_channels"])
            if not isinstance(channels, list) or not isinstance(agents, list):
                raise ValueError()
            allowed = frozenset(x for x in agents if isinstance(x, str) and x in channels)
            if not allowed:
                raise ValueError()
        except (ValueError, TypeError):
            raise HTTPException(403, "Enabled and linked Telegram source required") from None
        state = c.execute("SELECT revision FROM user_state WHERE user_id=?", (user,)).fetchone()
        return (
            secret["ciphertext"],
            source["channels"],
            options["agent_channels"],
            state["revision"] if state else 0,
        ), allowed


@router.post("/connection-preview")
async def connection_preview(body: Preview, user=Depends(owner)):
    if os.getenv("KNOWLY_TELEGRAM_BUSINESS_PREVIEW") != "1":
        raise HTTPException(404, "Telegram Business preview disabled")
    source_id = str(body.source_id)
    before, allowed = await run(snapshot, user, source_id)
    try:
        credentials = json.loads(decrypt(before[0]))
        token = connectors.validate_telegram_bot_token(credentials["bot_token"])
    except (ValueError, TypeError, KeyError):
        raise HTTPException(503, "Telegram source credentials unavailable") from None
    result = await connectors.request_json(
        "POST",
        f"https://api.telegram.org/bot{token}/getBusinessConnection",
        json={"business_connection_id": body.connection_id},
    )
    if result.get("ok") is not True:
        raise HTTPException(502, "Invalid Telegram Business connection")
    after, current_allowed = await run(snapshot, user, source_id)
    if before != after or allowed != current_allowed:
        raise HTTPException(409, "Telegram source changed; retry preview")
    try:
        event = parse_business_update({"update_id": 0, "business_connection": result.get("result")})
    except (TypeError, ValueError):
        raise HTTPException(502, "Invalid Telegram Business connection") from None
    if (
        event.connection_id != body.connection_id
        or str(event.owner_chat_id) not in current_allowed
        or str(event.owner_telegram_id) != str(event.owner_chat_id)
    ):
        raise HTTPException(403, "Business connection is not linked to this account")
    return JSONResponse(
        {
            "verified_owner": True,
            "provider_enabled": event.enabled,
            "can_reply": event.can_reply,
            "can_mark_messages_read": event.can_mark_read,
            "preview_only": True,
            "chat_ingestion_enabled": False,
            "chat_selection_available": False,
        },
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )
