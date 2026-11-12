"""Opt-in ownership preflight. Does not activate or store business connections."""

import hashlib
import json
import os
import time
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import Field, field_validator

from app import connectors
from app.blocking import run
from app.db import changed, db, revision
from app.models import Model
from app.personal_rules import Rules
from app.privacy import active
from app.runtime import deployment_mode, require_network
from app.security import decrypt, encrypt, owner
from app.service import source_owned
from app.telegram_business_events import parse_business_update

router = APIRouter(prefix="/api/telegram-business", tags=["telegram-business"])


class Preview(Model):
    source_id: UUID
    connection_id: str = Field(min_length=1, max_length=256, pattern=r"^[!-~]+$")


class Bind(Preview):
    expected_version: int = Field(strict=True, ge=0)
    acknowledges_no_monitoring: Literal[True]

    @field_validator("acknowledges_no_monitoring", mode="before")
    @classmethod
    def explicit_acknowledgement(cls, value):
        if value is not True:
            raise ValueError("Explicit acknowledgement required")
        return value


class RuleUpdate(Rules):
    expected_version: int = Field(strict=True, ge=1)


class Version(Model):
    expected_version: int = Field(strict=True, ge=1)


class CollectionConsent(Model):
    expected_binding_version: int = Field(strict=True, ge=1)
    expected_version: int = Field(strict=True, ge=0)
    duration_hours: int = Field(strict=True, ge=1, le=168)
    retention_hours: int = Field(strict=True, ge=1, le=168)
    acknowledges_scope: Literal[True]
    acknowledges_not_active: Literal[True]

    @field_validator("acknowledges_scope", "acknowledges_not_active", mode="before")
    @classmethod
    def explicit_acknowledgement(cls, value):
        if value is not True:
            raise ValueError("Explicit acknowledgement required")
        return value


class CollectionConsentRevoke(Model):
    expected_version: int = Field(strict=True, ge=1)


def require_consent_preview():
    if os.getenv("KNOWLY_TELEGRAM_BUSINESS_CONSENT_PREVIEW") != "1":
        raise HTTPException(404, "Business consent preview disabled")


def snapshot_locked(c, user, source_id):
    active(c, user)
    profile = c.execute("SELECT mode FROM runtime_preferences WHERE user_id=?", (user,)).fetchone()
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


def snapshot(user, source_id):
    require_network(user)
    with db(read_only=True) as c:
        return snapshot_locked(c, user, source_id)


async def verify_connection(body, user):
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
    return before, current_allowed, event


@router.post("/connection-preview")
async def connection_preview(body: Preview, user=Depends(owner)):
    _, _, event = await verify_connection(body, user)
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


def _binding(c, user, source_id):
    source_owned(c, user, source_id)
    row = c.execute(
        "SELECT * FROM telegram_business_bindings WHERE user_id=? AND source_id=?",
        (user, source_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Business connection is not configured")
    return row


def _public(row):
    return {
        "source_id": row["source_id"],
        "version": row["version"],
        "status": "revoked" if row["revoked"] else "configured_not_monitoring",
        "chat_ingestion_enabled": False,
        "provider_status_verified_now": False,
        "provider_chat_access_verified": False,
    }


@router.post("/binding")
async def bind_connection(body: Bind, user=Depends(owner)):
    before, allowed, event = await verify_connection(body, user)
    if not event.enabled:
        raise HTTPException(409, "Telegram Business connection is disabled")
    source_id = str(body.source_id)

    def commit():
        with db(write=True) as c:
            revision(c, user)
            current, current_allowed = snapshot_locked(c, user, source_id)
            if (
                current != before
                or current_allowed != allowed
                or str(event.owner_chat_id) not in current_allowed
            ):
                raise HTTPException(409, "Telegram source changed; retry binding")
            row = c.execute(
                "SELECT version FROM telegram_business_bindings WHERE user_id=? AND source_id=?",
                (user, source_id),
            ).fetchone()
            if (row["version"] if row else 0) != body.expected_version:
                raise HTTPException(409, "Business settings changed; refresh")
            from app.telegram_business_binding import retire_business_messages

            retire_business_messages(c, user, source_id)
            new_version = body.expected_version + 1
            c.execute(
                "INSERT INTO telegram_business_bindings VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,source_id) DO UPDATE SET connection_hash=excluded.connection_hash,connection_cipher=excluded.connection_cipher,rules_cipher=excluded.rules_cipher,owner_chat_id=excluded.owner_chat_id,source_secret_hash=excluded.source_secret_hash,version=excluded.version,revoked=0,updated_at=excluded.updated_at",
                (
                    user,
                    source_id,
                    hashlib.sha256(body.connection_id.encode()).hexdigest(),
                    encrypt(body.connection_id),
                    encrypt("[]"),
                    str(event.owner_chat_id),
                    hashlib.sha256(before[0].encode()).hexdigest(),
                    new_version,
                    0,
                    time.time(),
                ),
            )
            changed(c, user, "telegram_business.configured", source_id)
            return _public(_binding(c, user, source_id))

    return JSONResponse(
        await run(commit), headers={"Cache-Control": "no-store", "Pragma": "no-cache"}
    )


@router.get("/binding/{source_id}")
async def get_binding(source_id: UUID, user=Depends(owner)):
    def load():
        with db(read_only=True) as c:
            active(c, user)
            row = _binding(c, user, str(source_id))
            result = _public(row)
            if not row["revoked"]:
                result["rules"] = json.loads(decrypt(row["rules_cipher"]))
            return result

    return JSONResponse(
        await run(load), headers={"Cache-Control": "no-store", "Pragma": "no-cache"}
    )


@router.put("/binding/{source_id}/rules")
async def save_rules(source_id: UUID, body: RuleUpdate, user=Depends(owner)):
    if os.getenv("KNOWLY_TELEGRAM_BUSINESS_PREVIEW") != "1":
        raise HTTPException(404, "Telegram Business preview disabled")
    if any(
        not rule.chat_id.isascii()
        or not rule.chat_id.isdecimal()
        or not 0 < int(rule.chat_id) <= 2**52
        or str(int(rule.chat_id)) != rule.chat_id
        for rule in body.rules
    ):
        raise HTTPException(422, "Only private chat identifiers are supported")

    def save():
        with db(write=True) as c:
            revision(c, user)
            current, allowed = snapshot_locked(c, user, str(source_id))
            row = _binding(c, user, str(source_id))
            if row["revoked"] or row["version"] != body.expected_version:
                raise HTTPException(409, "Business settings changed or were revoked")
            if (
                row["owner_chat_id"] not in allowed
                or row["source_secret_hash"] != hashlib.sha256(current[0].encode()).hexdigest()
            ):
                raise HTTPException(409, "Business binding requires re-verification")
            rules = [rule.model_dump() for rule in body.rules]
            from app.telegram_business_binding import retire_business_messages

            retire_business_messages(c, user, str(source_id))
            c.execute(
                "UPDATE telegram_business_bindings SET rules_cipher=?,version=version+1,updated_at=? WHERE user_id=? AND source_id=?",
                (encrypt(json.dumps(rules, ensure_ascii=False)), time.time(), user, str(source_id)),
            )
            changed(c, user, "telegram_business.rules", str(source_id))
            return _public(_binding(c, user, str(source_id)))

    return JSONResponse(
        await run(save), headers={"Cache-Control": "no-store", "Pragma": "no-cache"}
    )


@router.post("/binding/{source_id}/revoke")
async def revoke_binding(source_id: UUID, body: Version, user=Depends(owner)):
    def revoke():
        with db(write=True) as c:
            revision(c, user)
            row = _binding(c, user, str(source_id))
            if row["version"] != body.expected_version:
                raise HTTPException(409, "Business settings changed; refresh")
            if not row["revoked"]:
                from app.telegram_business_binding import revoke_for_source

                revoke_for_source(c, user, str(source_id))
                changed(c, user, "telegram_business.revoked", str(source_id))
            return _public(_binding(c, user, str(source_id)))

    return JSONResponse(
        await run(revoke), headers={"Cache-Control": "no-store", "Pragma": "no-cache"}
    )


@router.get("/binding/{source_id}/collection-consent")
async def collection_consent_state(source_id: UUID, user=Depends(owner)):
    require_consent_preview()

    def work():
        from app.telegram_business_consent import state

        with db(read_only=True) as c:
            active(c, user)
            return state(c, user, str(source_id))

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.put("/binding/{source_id}/collection-consent")
async def collection_consent_grant(source_id: UUID, body: CollectionConsent, user=Depends(owner)):
    require_consent_preview()

    def work():
        from app.telegram_business_consent import grant

        with db(write=True) as c:
            revision(c, user)
            return grant(
                c,
                user,
                str(source_id),
                body.expected_binding_version,
                body.expected_version,
                body.duration_hours,
                body.retention_hours,
            )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/binding/{source_id}/collection-consent/revoke")
async def collection_consent_revoke(
    source_id: UUID, body: CollectionConsentRevoke, user=Depends(owner)
):
    require_consent_preview()

    def work():
        from app.telegram_business_consent import revoke

        with db(write=True) as c:
            revision(c, user)
            return revoke(c, user, str(source_id), body.expected_version)

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})
