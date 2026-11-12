"""Loopback-only API for the disabled-by-default personal Telegram experiment."""

import asyncio
import ipaddress
import os
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field, SecretStr, field_validator

from app.models import Model
from app.personal_rules import PersonalRules
from app.personal_telegram import PersonalTelegram
from app.runtime import require_network
from app.security import owner

router = APIRouter(prefix="/api/personal/telegram", tags=["personal-source"])
manager = PersonalTelegram()


async def local_owner(request: Request, user=Depends(owner)):
    if os.getenv("KNOWLY_PERSONAL_QR_EXPERIMENT") != "1":
        raise HTTPException(404, "Personal session experiment is disabled")
    if (
        os.getenv("KNOWLY_NODE_ROLE") != "device"
        or os.getenv("KNOWLY_AUTH_MODE", "local") != "local"
    ):
        raise HTTPException(403, "Personal sessions require local device authentication")
    try:
        client = ipaddress.ip_address(request.client.host)
        listener = ipaddress.ip_address(request.scope["server"][0])
        if not client.is_loopback or not listener.is_loopback:
            raise ValueError()
    except (AttributeError, KeyError, TypeError, ValueError):
        raise HTTPException(403, "Personal sessions require direct loopback access") from None
    return user


def private(data):
    return JSONResponse(data, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


class Login(Model):
    api_id: int = Field(strict=True, ge=1, le=2147483647)
    api_hash: SecretStr
    acknowledges_personal_session: Literal[True]
    acknowledges_no_ai_or_cloud_sync: Literal[True]

    @field_validator("api_hash")
    @classmethod
    def valid_hash(cls, value):
        if not re.fullmatch(r"[0-9a-fA-F]{32}", value.get_secret_value()):
            raise ValueError("Invalid API hash")
        return value


class Password(Model):
    password: SecretStr

    @field_validator("password")
    @classmethod
    def valid_password(cls, value):
        if not 1 <= len(value.get_secret_value()) <= 512:
            raise ValueError("Invalid password")
        return value


class Selection(Model):
    chat_ids: list[str] = Field(max_length=30)

    @field_validator("chat_ids")
    @classmethod
    def valid_chats(cls, value):
        if len(value) != len(set(value)) or any(
            not re.fullmatch(r"-?[0-9]{1,20}", item) for item in value
        ):
            raise ValueError("Invalid chat identifiers")
        return value


class Monitoring(Model):
    enabled: bool = Field(strict=True)
    acknowledges_rights_and_platform_terms: Literal[True] | None = None


class CatchUp(Model):
    acknowledges_account_wide: bool = Field(strict=True)
    acknowledges_unverified: bool = Field(strict=True)


class DismissEvent(Model):
    buffer_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    sequence: int = Field(strict=True, ge=1, le=2**63 - 1)


class ContextEvent(DismissEvent):
    context_sequence: int = Field(strict=True, ge=1, le=2**63 - 1)


class BufferSearch(Model):
    query: SecretStr = Field(min_length=2, max_length=120)
    chat_id: str | None = Field(default=None, pattern=r"^-?[0-9]{1,20}$")
    topic: Literal["study", "work", "leisure", "competitions", "other"] | None = None

    @field_validator("query")
    @classmethod
    def valid_query(cls, value):
        query = value.get_secret_value().strip()
        if not 2 <= len(query) <= 120 or re.search(r"[\x00-\x1f\x7f]", query):
            raise ValueError("Search must be 2–120 printable characters")
        return SecretStr(query)


@router.get("/status")
async def status(user=Depends(local_owner)):
    return private(manager.status(user))


@router.post("/login")
async def login(body: Login, user=Depends(local_owner)):
    await asyncio.to_thread(require_network, user)
    return private(await manager.begin(user, body.api_id, body.api_hash.get_secret_value()))


@router.get("/qr")
async def qr(user=Depends(local_owner)):
    return private(manager.qr(user))


@router.get("/qr/matrix")
async def qr_matrix(user=Depends(local_owner)):
    from urllib.parse import parse_qs, urlsplit

    data = manager.qr(user)
    uri = data["auth_uri"]
    try:
        parsed = urlsplit(uri)
        query = parse_qs(parsed.query, strict_parsing=True)
    except ValueError:
        raise HTTPException(502, "Invalid Telegram QR login") from None
    if (
        len(uri) > 1024
        or parsed.scheme != "tg"
        or parsed.netloc != "login"
        or parsed.path
        or parsed.fragment
        or set(query) != {"token"}
        or len(query["token"]) != 1
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,512}", query["token"][0])
    ):
        raise HTTPException(502, "Invalid Telegram QR login")
    try:
        import qrcode
    except ImportError:
        raise HTTPException(503, "Install the optional personal Telegram dependencies") from None
    code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=4)
    code.add_data(uri)
    code.make(fit=True)
    return private({"matrix": code.get_matrix(), "expires_at": data["expires_at"]})


@router.post("/qr/refresh")
async def refresh_qr(user=Depends(local_owner)):
    return private(await manager.refresh(user))


@router.post("/password")
async def password(body: Password, user=Depends(local_owner)):
    await asyncio.to_thread(require_network, user)
    return private(await manager.password(user, body.password.get_secret_value()))


@router.post("/restore")
async def restore(user=Depends(local_owner)):
    await asyncio.to_thread(require_network, user)
    return private(await manager.restore(user))


@router.get("/chats")
async def chats(user=Depends(local_owner)):
    await asyncio.to_thread(require_network, user)
    return private(await manager.dialogs(user))


@router.put("/chats")
async def select(body: Selection, user=Depends(local_owner)):
    return private(await manager.select(user, body.chat_ids))


@router.put("/monitoring")
async def monitoring(body: Monitoring, user=Depends(local_owner)):
    if body.enabled:
        if not body.acknowledges_rights_and_platform_terms:
            raise HTTPException(422, "Confirm permission and applicable platform terms")
    return private(await manager.monitoring(user, body.enabled))


@router.get("/rules")
async def read_rules(user=Depends(local_owner)):
    return private(await manager.rules(user))


@router.post("/catch-up")
async def catch_up(body: CatchUp, user=Depends(local_owner)):
    if not body.acknowledges_account_wide or not body.acknowledges_unverified:
        raise HTTPException(422, "Confirm account-wide scope and unverified coverage")
    return private(await manager.request_catch_up(user))


@router.put("/rules")
async def update_rules(body: PersonalRules, user=Depends(local_owner)):
    return private(await manager.set_rules(user, [rule.model_dump() for rule in body.rules]))


@router.get("/events")
async def events(user=Depends(local_owner)):
    return private(await manager.read(user))


@router.get("/events/index")
async def event_index(user=Depends(local_owner)):
    return private(await manager.index(user))


@router.post("/events/search")
async def search_events(body: BufferSearch, user=Depends(local_owner)):
    return private(
        await manager.search(
            user, body.query.get_secret_value(), chat_id=body.chat_id, topic=body.topic
        )
    )


@router.post("/events/preview")
async def preview_event(body: DismissEvent, user=Depends(local_owner)):
    return private(await manager.preview(user, body.buffer_id, body.sequence))


@router.post("/events/context")
async def preview_context(body: ContextEvent, user=Depends(local_owner)):
    return private(
        await manager.context(user, body.buffer_id, body.sequence, body.context_sequence)
    )


@router.post("/events/dismiss")
async def dismiss_event(body: DismissEvent, user=Depends(local_owner)):
    return private(await manager.dismiss(user, body.buffer_id, body.sequence))


@router.delete("/session")
async def disconnect(user=Depends(local_owner)):
    # Removal remains available offline; provider revocation can then be unconfirmed.
    from app.runtime import mode

    allow_network = await asyncio.to_thread(mode, user) != "local"
    return private(await manager.disconnect(user, allow_network=allow_network))
