"""Telegram Mini App authenticated per request with signed initData."""

import hashlib
import hmac
import json
import re
import secrets
import time
from urllib.parse import parse_qsl
from uuid import UUID

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import Field

from app.blocking import run
from app.db import db
from app.models import Model
from app.privacy import active
from app.security import decrypt

router = APIRouter(tags=["telegram-miniapp"])


class RequestData(Model):
    init_data: str = Field(min_length=1, max_length=8192)
    page: int = Field(default=0, strict=True, ge=0, le=1000)


class TaskAction(RequestData):
    task_id: UUID
    expected_revision: int = Field(strict=True, ge=0)
    request_id: str = Field(min_length=1, max_length=200)


class CardAction(RequestData):
    card_id: UUID
    expected_version: int = Field(strict=True, ge=1)
    rating: str = Field(pattern="^(again|hard|good|easy)$")
    request_id: str = Field(min_length=1, max_length=200)


class CardRead(RequestData):
    card_id: UUID


class CardCreate(RequestData):
    subject: str = Field(min_length=1, max_length=120)
    topic: str = Field(min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=2000)
    answer: str = Field(min_length=1, max_length=4000)
    request_id: str = Field(min_length=1, max_length=100)


class ProposalApply(RequestData):
    proposal_id: UUID
    expected_version: int = Field(strict=True, ge=0)
    indices: list[int] = Field(min_length=1, max_length=8)


class ProposalEdit(RequestData):
    proposal_id: UUID
    expected_version: int = Field(strict=True, ge=0)
    index: int = Field(strict=True, ge=0, le=7)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    duration_minutes: int | None = Field(default=None, strict=True, ge=5, le=480)
    deadline: str | None = Field(default=None, max_length=100)


class ConsentAction(RequestData):
    enabled: bool = Field(strict=True)
    confirms_data_processing: bool = Field(strict=True)


class ReminderAction(RequestData):
    enabled: bool = Field(strict=True)
    expected_version: int = Field(strict=True, ge=0)


def authenticate(c, source_id, data):
    from app.runtime import deployment_mode
    from app.telegram_navigation import access

    if deployment_mode() == "local":
        raise HTTPException(403, "Network access disabled")
    row = c.execute(
        "SELECT s.user_id,k.ciphertext FROM sources s JOIN source_secrets k ON k.source_id=s.id AND k.user_id=s.user_id WHERE s.id=? AND s.platform='telegram'",
        (source_id,),
    ).fetchone()
    if not row:
        raise HTTPException(401, "Invalid Telegram authentication")
    try:
        token = json.loads(decrypt(row["ciphertext"]))["bot_token"]
        channel = verify(data, token)
    except (KeyError, ValueError, TypeError):
        raise HTTPException(401, "Invalid Telegram authentication") from None
    user = row["user_id"]
    active(c, user)
    if not access(c, user, source_id, channel):
        raise HTTPException(403, "Telegram chat is not linked")
    return user, channel


def verify(data, token, now=None):
    try:
        pairs = parse_qsl(data, keep_blank_values=True, strict_parsing=True, max_num_fields=40)
        fields = dict(pairs)
        if len(fields) != len(pairs) or not re.fullmatch(r"[0-9a-f]{64}", fields.get("hash", "")):
            raise ValueError()
        signature = fields.pop("hash")
        stamp = int(fields["auth_date"])
        now = time.time() if now is None else now
        if not 0 <= now - stamp <= 3600:
            raise ValueError()
        check = "\n".join(k + "=" + v for k, v in sorted(fields.items()))
        key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        expected = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise ValueError()
        person = json.loads(fields["user"])
        if not isinstance(person, dict) or type(person.get("id")) is not int or person["id"] <= 0:
            raise ValueError()
        return str(person["id"])
    except (KeyError, ValueError, TypeError, json.JSONDecodeError):
        raise HTTPException(401, "Invalid or expired Telegram authentication") from None


def snapshot(source_id, data, page=0):
    from app.telegram_navigation import access
    from app.telegram_reads import TASKS

    with db(read_only=True) as c:
        user, channel = authenticate(c, source_id, data)
        rows = c.execute(TASKS, (user, page * 5)).fetchall()
        tasks = [dict(item) for item in rows[:5]]
        version = c.execute("SELECT revision FROM user_state WHERE user_id=?", (user,)).fetchone()
        zone = c.execute("SELECT timezone FROM schedules WHERE user_id=?", (user,)).fetchone()
        cards = [
            dict(item)
            for item in c.execute(
                "SELECT id,prompt,due_at,version FROM learning_cards WHERE user_id=? AND archived=0 AND due_at<=? ORDER BY due_at,id LIMIT 5",
                (user, time.time()),
            ).fetchall()
        ]
        events = [
            dict(item)
            for item in c.execute(
                "SELECT e.title,e.start_at,s.timezone FROM calendar_events e JOIN calendar_sources s ON s.id=e.source_id AND s.user_id=e.user_id WHERE e.user_id=? AND s.enabled=1 AND e.end_at>? ORDER BY e.start_at,e.id LIMIT 5",
                (user, time.time()),
            ).fetchall()
        ]
        active(c, user)
        if not access(c, user, source_id, channel):
            raise HTTPException(403, "Telegram chat is not linked")
        return {
            "tasks": tasks,
            "cards": cards,
            "events": events,
            "revision": version["revision"] if version else 0,
            "page": page,
            "has_next": len(rows) > 5,
            "timezone": zone["timezone"] if zone else "Asia/Qyzylorda",
        }


@router.post("/mini/{source_id}/data")
async def data(source_id: UUID, body: RequestData):
    return JSONResponse(
        await run(snapshot, str(source_id), body.init_data, body.page),
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/mini/{source_id}/task/complete")
async def complete_task(source_id: UUID, body: TaskAction):
    def work():
        from app.limits import paired
        from app.task_actions import perform

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            return perform(
                c,
                user,
                str(body.task_id),
                "complete",
                body.expected_revision,
                body.request_id,
                binding=(str(source_id), channel),
            )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/card")
async def card_read(source_id: UUID, body: CardRead):
    def work():
        from app.learning import owned

        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            item = owned(c, user, "learning_cards", str(body.card_id))
            if item["archived"]:
                raise HTTPException(404, "Card unavailable")
            return {key: item[key] for key in ("id", "prompt", "answer", "note", "version")}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/card/create")
async def create_card(source_id: UUID, body: CardCreate):
    def work():
        from app.learning import create_from_telegram
        from app.limits import paired

        values = (body.subject, body.topic, body.prompt, body.answer)
        if any("|" in value or not value.strip() for value in values):
            raise HTTPException(422, "Card fields cannot be empty or contain |")
        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
        return create_from_telegram(
            user, (str(source_id), channel), "mini:" + body.request_id, " | ".join(values)
        )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/card/review")
async def card_review(source_id: UUID, body: CardAction):
    def work():
        from app.api_review import Review
        from app.learning import review
        from app.limits import paired

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
        return review(
            user,
            str(body.card_id),
            Review(
                rating=body.rating,
                expected_version=body.expected_version,
                request_id=body.request_id,
            ),
            binding=(str(source_id), channel),
        )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/plan")
async def plan(source_id: UUID, body: RequestData):
    def work():
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo

        from app.planner import load_schedule, plan_period

        with db(write=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            schedule = load_schedule(c, user)
            today = datetime.now(timezone.utc).astimezone(ZoneInfo(schedule.timezone)).date()
            return {"timezone": schedule.timezone, "days": plan_period(c, user, today, count=7)}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/proposals")
async def proposals(source_id: UUID, body: RequestData):
    def work():
        from app.agent import proposal_view

        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            rows = c.execute(
                "SELECT id FROM proposals WHERE user_id=? AND status='pending' ORDER BY id LIMIT 20",
                (user,),
            ).fetchall()
            result = []
            for row in rows:
                try:
                    result.append(proposal_view(c, user, row["id"]))
                except HTTPException as error:
                    if error.status_code not in (403, 404, 409):
                        raise
            return {"items": result}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/proposal/apply")
async def apply_proposal(source_id: UUID, body: ProposalApply):
    def work():
        from app.agent import apply_proposal as apply
        from app.agent import proposal_view
        from app.limits import paired

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            proposal = proposal_view(c, user, str(body.proposal_id))
            if (
                proposal["version"] != body.expected_version
                or any(i not in proposal["pending_indices"] for i in body.indices)
                or any(
                    proposal["actions"][i]["tool"] != "create_task" or proposal["issues"][i]
                    for i in body.indices
                )
                or proposal["duplicate_suggestions"]
            ):
                raise HTTPException(409, "Review proposal details in the chat")
        return apply(
            user,
            str(body.proposal_id),
            binding=(str(source_id), channel),
            indices=body.indices,
            expected_version=body.expected_version,
        )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/proposal/edit")
async def edit_proposal(source_id: UUID, body: ProposalEdit):
    def work():
        from app.agent import edit_proposal as edit
        from app.db import revision
        from app.limits import paired
        from app.telegram_navigation import access

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            revision(c, user)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            fields = body.model_dump(
                exclude_unset=True, include={"title", "duration_minutes", "deadline"}
            )
            return edit(c, user, str(body.proposal_id), body.index, body.expected_version, fields)

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/settings")
async def settings(source_id: UUID, body: RequestData):
    def work():
        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            grants = c.execute(
                "SELECT purpose,expires_at FROM cloud_grants WHERE user_id=? AND provider='groq' AND purpose IN ('chat','extraction')",
                (user,),
            ).fetchall()
            reminder = c.execute(
                "SELECT enabled,version,timezone,reminder_time,quiet_start,quiet_end FROM learning_reminders WHERE user_id=?",
                (user,),
            ).fetchone()
            schedule = c.execute(
                "SELECT timezone FROM schedules WHERE user_id=?", (user,)
            ).fetchone()
            return {
                "grants": {
                    row["purpose"]: row["expires_at"]
                    for row in grants
                    if row["expires_at"] > time.time()
                },
                "reminder": dict(reminder) if reminder else {"enabled": False, "version": 0},
                "timezone": schedule["timezone"] if schedule else "Asia/Qyzylorda",
            }

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/settings/consent")
async def consent(source_id: UUID, body: ConsentAction):
    def work():
        from app.db import changed, revision
        from app.limits import paired
        from app.telegram_navigation import access

        if body.enabled and not body.confirms_data_processing:
            raise HTTPException(422, "Explicit consent is required")
        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            revision(c, user)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            if body.enabled:
                # Recheck profile in this transaction after obtaining the user lock.
                profile = c.execute(
                    "SELECT mode,age_group,country FROM runtime_preferences WHERE user_id=?",
                    (user,),
                ).fetchone()
                if (
                    not profile
                    or profile["mode"] == "local"
                    or profile["age_group"] != "adult"
                    or profile["country"] == "unknown"
                ):
                    raise HTTPException(403, "Adult cloud profile required")
                expiry = time.time() + 3600
                for purpose in ("chat", "extraction"):
                    c.execute(
                        "INSERT INTO cloud_grants VALUES(?,?,?,?) ON CONFLICT(user_id,provider,purpose) DO UPDATE SET expires_at=excluded.expires_at",
                        (user, "groq", purpose, expiry),
                    )
                changed(c, user, "privacy.cloud-granted")
            else:
                c.execute("DELETE FROM cloud_grants WHERE user_id=? AND provider='groq'", (user,))
                changed(c, user, "privacy.cloud-revoked")
        return {"enabled": body.enabled}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/settings/reminder")
async def reminder(source_id: UUID, body: ReminderAction):
    def work():
        from app.learning_reminders import configure, disable

        with db(read_only=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            schedule = c.execute(
                "SELECT timezone FROM schedules WHERE user_id=?", (user,)
            ).fetchone()
        binding = (str(source_id), channel)
        if body.enabled:
            return configure(
                user,
                *binding,
                schedule["timezone"] if schedule else "Asia/Qyzylorda",
                "09:00",
                "22:00",
                "08:00",
                body.expected_version,
                binding,
            )
        return disable(user, body.expected_version, binding)

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.get("/mini/{source_id}")
async def page(source_id: UUID):
    nonce = secrets.token_urlsafe(20)
    from app.miniapp_shell import render

    html = render(nonce)
    return HTMLResponse(
        html,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )
