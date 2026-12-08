"""Telegram Mini App authenticated per request with signed initData."""

import asyncio
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import time
from contextlib import nullcontext
from datetime import date, datetime, timezone
from typing import Annotated, Literal
from urllib.parse import parse_qsl
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import Field, field_validator, model_validator

from app.api_calendar import CalendarCreate
from app.blocking import run
from app.db import db
from app.document_qa import DocumentQuestion
from app.models import Model, Schedule
from app.personal_rules import ChatRule
from app.security import decrypt, encrypt
from app.telegram_voice_settings import VoiceReplySettings

router = APIRouter(tags=["telegram-miniapp"])


class RequestData(Model):
    init_data: str = Field(min_length=1, max_length=8192)
    page: int = Field(default=0, strict=True, ge=0, le=1000)


class MiniSourceList(RequestData):
    query: str | None = Field(default=None, min_length=2, max_length=120)
    hours: int = Field(default=24, strict=True, ge=1, le=24)
    chat_id: str | None = Field(default=None, pattern=r"^-?[0-9]{1,20}$")
    hide_low_signal: bool = Field(default=False, strict=True)

    @field_validator("query", mode="before")
    @classmethod
    def clean_query(cls, value):
        return " ".join(value.split()) if isinstance(value, str) else value


class MiniYoutubeMetadata(RequestData):
    url: str = Field(min_length=1, max_length=1000)
    confirms_request: bool = Field(strict=True)

    @field_validator("url")
    @classmethod
    def valid_url(cls, value):
        from app.youtube_metadata import video_id

        video_id(value)
        return value


class MiniMicrosoftStart(RequestData):
    calendar_id: UUID
    start: date
    end_exclusive: date
    acknowledges_calendar_access: Literal[True]
    background: bool = Field(strict=True)
    acknowledges_background_access: bool = Field(default=False, strict=True)
    interval_minutes: int = Field(default=15, strict=True, ge=15, le=1440)
    reset_cursor: bool = Field(default=False, strict=True)


class MiniMicrosoftCalendar(RequestData):
    calendar_id: UUID


class MiniMicrosoftSession(RequestData):
    session_id: UUID


class MiniMicrosoftApply(MiniMicrosoftSession):
    confirm_import: Literal[True]


class MiniGraphWindow(RequestData):
    calendar_id: UUID
    enabled: bool = Field(strict=True)
    expected_watch_version: int = Field(strict=True, ge=1)
    expected_policy_version: int = Field(strict=True, ge=0)
    acknowledges_expanded_access: bool = Field(default=False, strict=True)


class TaskAction(RequestData):
    task_id: UUID
    expected_revision: int = Field(strict=True, ge=0)
    request_id: str = Field(min_length=1, max_length=200)


class MiniIntegrations(RequestData):
    pass


class MiniIntegrationStart(RequestData):
    provider: Literal["google", "notion", "github"]
    redirect_uri: str | None = Field(default=None, max_length=500)


class MiniIntegrationDisconnect(RequestData):
    provider: Literal["google", "notion", "github"]


class MiniTaskUndo(RequestData):
    action_id: UUID
    expected_revision: int = Field(strict=True, ge=0)


class TaskCreate(RequestData):
    title: str = Field(min_length=1, max_length=300)
    duration_minutes: int = Field(ge=5, le=480)
    deadline: str = Field(min_length=1, max_length=100)
    subject: str = Field(default="Общее", max_length=100)
    exam_weight: float = Field(default=0.0, ge=0.0, le=1.0)
    expected_revision: int | None = Field(default=None, ge=0)
    request_id: str = Field(min_length=1, max_length=200)


class TaskPostpone(TaskAction):
    not_before: str = Field(min_length=1, max_length=100)


class MiniTaskRead(RequestData):
    task_id: UUID


class MiniTaskCorrect(MiniTaskRead):
    expected_revision: int = Field(strict=True, ge=0)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    subject: str | None = Field(default=None, min_length=1, max_length=100)
    duration_minutes: int | None = Field(default=None, strict=True, ge=5, le=480)
    deadline: datetime | None = None
    deadline_local: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def valid_changes(self):
        fields = self.model_fields_set & {
            "title",
            "subject",
            "duration_minutes",
            "deadline",
            "deadline_local",
        }
        if not fields or any(getattr(self, field) is None for field in fields):
            raise ValueError("Provide non-null changes")
        if any(not getattr(self, field).strip() for field in fields & {"title", "subject"}):
            raise ValueError("Text cannot be blank")
        if "deadline" in fields and "deadline_local" in fields:
            raise ValueError("Provide only one deadline")
        if self.deadline is not None and (
            self.deadline.tzinfo is None or self.deadline.utcoffset() is None
        ):
            raise ValueError("Deadline requires timezone")
        return self


class StudyHistory(RequestData):
    task_id: UUID


class StudyRecord(TaskAction):
    minutes: int = Field(strict=True, ge=1, le=480)


class StudyVoid(RequestData):
    session_id: UUID
    expected_revision: int = Field(strict=True, ge=0)


class MiniPackRead(StudyHistory):
    resource_id: UUID | None = None


class MiniPackRegenerate(StudyHistory):
    expected_resource: UUID
    request_id: str = Field(min_length=1, max_length=200)
    confirm_regeneration: Literal[True]


class MiniPackGenerate(StudyHistory):
    request_id: str = Field(min_length=1, max_length=200)
    confirm_generation: Literal[True]


class MiniStudyJob(RequestData):
    job_id: UUID


class MiniDrillAnswer(StudyHistory):
    expected_resource: UUID
    question_id: str = Field(max_length=10000)
    answer_index: int = Field(strict=True, ge=0, le=5)
    request_id: str = Field(min_length=1, max_length=200)


class MiniMistake(StudyHistory):
    expected_resource: UUID
    question_id: str = Field(min_length=1, max_length=200)


class MiniLinkedCard(MiniMistake):
    subject: str = Field(min_length=1, max_length=120)
    topic: str = Field(min_length=1, max_length=120)
    request_id: str = Field(min_length=1, max_length=180)
    confirm_creation: Literal[True]


class CardAction(RequestData):
    card_id: UUID
    expected_version: int = Field(strict=True, ge=1)
    rating: str = Field(pattern="^(again|hard|good|easy)$")
    request_id: str = Field(min_length=1, max_length=200)


class CardRead(RequestData):
    card_id: UUID


class CardPage(RequestData):
    after_due: float | None = Field(default=None, strict=True, ge=0, allow_inf_nan=False)
    after_id: UUID | None = None

    @model_validator(mode="after")
    def valid_cursor(self):
        if (self.after_due is None) != (self.after_id is None):
            raise ValueError("Both card cursor fields are required")
        return self


class CardArchive(CardRead):
    expected_version: int = Field(strict=True, ge=1)
    archived: bool = Field(default=True, strict=True)


class CardManagePage(CardPage):
    archived: bool = Field(default=False, strict=True)


class CardEdit(CardRead):
    expected_version: int = Field(strict=True, ge=1)
    prompt: str = Field(min_length=1, max_length=2000)
    answer: str = Field(min_length=1, max_length=4000)
    note: str = Field(default="", max_length=4000)

    @field_validator("prompt", "answer")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Text cannot be blank")
        return value


class CardDelete(CardRead):
    expected_version: int = Field(strict=True, ge=1)
    confirm_delete: bool = Field(strict=True)

    @model_validator(mode="after")
    def confirmed(self):
        if not self.confirm_delete:
            raise ValueError("Confirm permanent card deletion")
        return self


class CardCreate(RequestData):
    subject: str = Field(min_length=1, max_length=120)
    topic: str = Field(min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=2000)
    answer: str = Field(min_length=1, max_length=4000)
    request_id: str = Field(min_length=1, max_length=100)


class ProposalApply(RequestData):
    proposal_id: UUID
    expected_version: int = Field(strict=True, ge=0)
    indices: list[Annotated[int, Field(strict=True, ge=0, le=7)]] = Field(
        min_length=1, max_length=8
    )
    review_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    review_tokens: dict[int, str] | None = None
    acknowledge_duplicates: bool = Field(default=False, strict=True)


class ProposalDiscard(RequestData):
    proposal_id: UUID
    expected_version: int = Field(strict=True, ge=0)
    index: int = Field(strict=True, ge=0, le=7)


class ProposalEdit(RequestData):
    proposal_id: UUID
    expected_version: int = Field(strict=True, ge=0)
    index: int = Field(strict=True, ge=0, le=7)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    subject: str | None = Field(default=None, max_length=100)
    duration_minutes: int | None = Field(default=None, strict=True, ge=5, le=480)
    deadline: str | None = Field(default=None, max_length=100)


class ConsentAction(RequestData):
    enabled: bool = Field(strict=True)
    confirms_data_processing: bool = Field(strict=True)


class MiniVoiceReplySettings(RequestData, VoiceReplySettings):
    pass


class ReminderAction(RequestData):
    enabled: bool = Field(strict=True)
    expected_version: int = Field(strict=True, ge=0)


class ScheduleAction(RequestData):
    expected_revision: int = Field(strict=True, ge=0)
    schedule: Schedule


class DocumentRead(RequestData):
    document_id: UUID


class DocumentExtract(DocumentRead):
    request_id: str = Field(min_length=1, max_length=180)


class DocumentAsk(DocumentRead, DocumentQuestion):
    pass


class MiniSourceMessage(RequestData):
    message_id: UUID
    query: str | None = None
    hours: int = Field(default=24, ge=1, le=24)
    chat_id: str | None = None


class MiniSourceQuestion(MiniSourceMessage, DocumentQuestion):
    confirms_rights: bool = Field(strict=True)
    review_token: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def confirmed(self):
        if not self.confirms_rights:
            raise ValueError("Confirm rights to process this message")
        return self


class MiniSourceProposal(MiniSourceMessage):
    review_token: str = Field(pattern=r"^[0-9a-f]{64}$")
    request_id: UUID
    title: str = Field(min_length=1, max_length=300)
    quote: str = Field(min_length=1, max_length=1000)
    confirms_rights: bool = Field(strict=True)

    @field_validator("title")
    @classmethod
    def clean_title(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Title cannot be blank")
        return value

    @model_validator(mode="after")
    def confirmed(self):
        if not self.confirms_rights:
            raise ValueError("Confirm rights to use the message")
        return self


class MiniProposalList(RequestData):
    proposal_id: UUID | None = None


class MiniPlanHorizon(RequestData):
    days: int = Field(default=7, strict=True, ge=1, le=30)
    max_daily_minutes: int | None = Field(default=None, strict=True, ge=30, le=720)


class ReviewedSource(Model):
    message_id: UUID
    review_token: str = Field(pattern=r"^[0-9a-f]{64}$")


class MiniSourcesQuestion(RequestData, DocumentQuestion):
    messages: list[ReviewedSource] = Field(min_length=1, max_length=3)
    confirms_rights: bool = Field(strict=True)

    @model_validator(mode="after")
    def confirmed(self):
        if not self.confirms_rights:
            raise ValueError("Confirm rights to process the selected messages")
        if len({item.message_id for item in self.messages}) != len(self.messages):
            raise ValueError("Select each message only once")
        return self


class DocumentMutation(DocumentRead):
    expected_revision: int = Field(strict=True, ge=0)


class DocumentPermission(DocumentMutation):
    ai_allowed: bool = Field(strict=True)


class MiniCalendarCreate(RequestData):
    calendar: CalendarCreate


class MiniCalendarApply(RequestData):
    calendar_id: UUID
    preview_id: UUID
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class MiniCalendarToggle(RequestData):
    calendar_id: UUID
    expected_version: int = Field(strict=True, ge=0)
    enabled: bool = Field(strict=True)


class MiniWatchDisable(RequestData):
    calendar_id: UUID
    expected_version: int = Field(strict=True, ge=0)


class MiniCalendarReminder(RequestData):
    enabled: bool = Field(strict=True)
    expected_version: int = Field(strict=True, ge=0)
    lead_minutes: int = Field(default=15, strict=True, ge=5, le=1440)
    notify_changes: bool = Field(default=False, strict=True)


class MiniBusinessRules(RequestData):
    expected_version: int = Field(strict=True, ge=1)
    rules: list[ChatRule] = Field(max_length=30)

    @model_validator(mode="after")
    def unique_chats(self):
        if len({rule.chat_id for rule in self.rules}) != len(self.rules):
            raise ValueError("Each chat can have only one rule")
        return self


class MiniBusinessRevoke(RequestData):
    expected_version: int = Field(strict=True, ge=1)


class MiniBusinessConsent(RequestData):
    expected_binding_version: int = Field(strict=True, ge=1)
    expected_version: int = Field(strict=True, ge=0)
    duration_hours: int = Field(strict=True, ge=1, le=168)
    retention_hours: int = Field(strict=True, ge=1, le=168)
    acknowledges_scope: Literal[True]
    acknowledges_not_active: Literal[True]

    @model_validator(mode="before")
    @classmethod
    def explicit_acknowledgements(cls, value):
        if not isinstance(value, dict) or any(
            value.get(key) is not True for key in ("acknowledges_scope", "acknowledges_not_active")
        ):
            raise ValueError("Explicit acknowledgement required")
        return value


class MiniBusinessConsentRevoke(RequestData):
    expected_version: int = Field(strict=True, ge=1)


class MiniBusinessMessage(RequestData):
    message_id: UUID
    expected_version: int = Field(strict=True, ge=1)


class MiniSourceToggle(RequestData):
    target_source_id: UUID
    expected_revision: int = Field(strict=True, ge=0)
    enabled: bool = Field(strict=True)


class MiniSourceChannels(RequestData):
    target_source_id: UUID
    expected_revision: int = Field(strict=True, ge=0)
    channels: list[str] = Field(max_length=100)


class MiniMessageCreate(RequestData):
    channel_id: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=4000)
    request_id: str = Field(min_length=1, max_length=180)


class MiniMessageDecision(RequestData):
    draft_id: UUID


class MiniMessageConfirm(MiniMessageDecision):
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class MiniChatPermissionUpdate(RequestData):
    chat_id: str = Field(min_length=1, max_length=128)
    chat_mode: Literal["off", "read_only", "draft_approve", "auto_reply"]
    reply_scope: Literal["schedule_and_tasks", "study_qa", "all_chat_context"] | None = None
    max_replies_per_hour: int | None = Field(default=None, strict=True, ge=0, le=60)
    allow_public_notes: bool | None = Field(default=None, strict=True)
    platform: Literal["telegram", "whatsapp", "ms_teams"] = "telegram"
    chat_title: str | None = Field(default=None, max_length=200)


class MiniChatDraftsRequest(RequestData):
    status: Literal["pending", "editing", "sent", "rejected", "blocked"] | None = None
    chat_id: str | None = Field(default=None, max_length=128)


class MiniChatDraftApprove(RequestData):
    draft_id: str = Field(min_length=1, max_length=128)
    edited_text: str | None = Field(default=None, min_length=1, max_length=4000)


class MiniChatDraftReject(RequestData):
    draft_id: str = Field(min_length=1, max_length=128)


class MiniChatPublicNotesList(RequestData):
    chat_id: str | None = Field(default=None, max_length=128)
    platform: Literal["telegram", "whatsapp", "ms_teams"] = "telegram"
    include_global: bool = True


class MiniChatPublicNoteCreate(RequestData):
    chat_id: str = Field(default="", max_length=128)
    title: str = Field(min_length=1, max_length=160)
    content: str = Field(min_length=1, max_length=4000)
    platform: Literal["telegram", "whatsapp", "ms_teams"] = "telegram"
    document_id: str | None = Field(default=None, max_length=128)


class MiniChatPublicNoteDelete(RequestData):
    note_id: str = Field(min_length=1, max_length=128)


class MiniByobCredentials(RequestData):
    bot_token: str = Field(min_length=10, max_length=200)
    webhook_secret: str | None = Field(
        default=None, min_length=32, max_length=200, pattern=r"^[A-Za-z0-9_-]+$"
    )


def authenticate(c, source_id, data):
    from app.runtime import deployment_mode
    from app.telegram_navigation import row_allowed

    if deployment_mode() == "local":
        raise HTTPException(403, "Network access disabled")
    row = c.execute(
        "SELECT s.user_id,s.channels,k.ciphertext,o.agent_channels,o.enabled,"
        "r.mode,e.user_id AS erasing FROM sources s "
        "JOIN source_secrets k ON k.source_id=s.id AND k.user_id=s.user_id "
        "LEFT JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id "
        "LEFT JOIN runtime_preferences r ON r.user_id=s.user_id "
        "LEFT JOIN account_erasure e ON e.user_id=s.user_id "
        "WHERE s.id=? AND s.platform='telegram'",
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
    if row["erasing"]:
        raise HTTPException(403, {"code": "ACCOUNT_ERASURE_REQUESTED"})
    if not row_allowed(row, channel):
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
    from app.learning_linked import QUEUE_PAGE, present_due_page
    from app.telegram_navigation import row_allowed
    from app.telegram_reads import ACCESS, TASKS

    with db(read_only=True) as c:
        user, channel = authenticate(c, source_id, data)
        now = time.time()
        queries = [
            (TASKS, (user, page * 5)),
            ("SELECT revision FROM user_state WHERE user_id=?", (user,)),
            ("SELECT timezone FROM schedules WHERE user_id=?", (user,)),
            (
                QUEUE_PAGE
                + "WHERE k.user_id=? AND k.archived=0 AND k.due_at<=? ORDER BY k.due_at,k.id LIMIT 6",
                (user, now),
            ),
            (
                "SELECT e.title,e.start_at,s.timezone FROM calendar_events e JOIN calendar_sources s ON s.id=e.source_id AND s.user_id=e.user_id WHERE e.user_id=? AND s.enabled=1 AND e.end_at>? ORDER BY e.start_at,e.id LIMIT 5",
                (user, now),
            ),
        ]
        pipeline = nullcontext()
        if c.postgres:
            from psycopg import Pipeline

            if Pipeline.is_supported():
                pipeline = c.raw.pipeline()
        with pipeline:
            cursors = [c.execute(sql, args) for sql, args in queries]
        rows, version_rows, zone_rows, card_rows, event_rows = [
            cursor.fetchall() for cursor in cursors
        ]
        from app.provenance import Reader

        reader = Reader(c, user)
        tasks = [dict(item) for item in rows[:5] if reader.allowed(reader.for_task(item["id"]))]
        tasks_hidden = len(tasks) != len(rows[:5])
        version = version_rows[0] if version_rows else None
        zone = zone_rows[0] if zone_rows else None
        card_page = present_due_page(c, user, card_rows)
        events = [dict(item) for item in event_rows]
        pending_props = c.execute(
            "SELECT count(*) AS n FROM proposals WHERE user_id=? AND status='pending'",
            (user,),
        ).fetchone()
        latest = c.execute(ACCESS, (source_id, user)).fetchone()
        if latest and latest["erasing"]:
            raise HTTPException(403, {"code": "ACCOUNT_ERASURE_REQUESTED"})
        if not row_allowed(latest, channel):
            raise HTTPException(403, "Telegram chat is not linked")
        return {
            "tasks": tasks,
            "tasks_hidden": tasks_hidden,
            "cards": card_page["items"],
            "cards_next_cursor": card_page["next_cursor"],
            "events": events,
            "revision": version["revision"] if version else 0,
            "page": page,
            "has_next": len(rows) > 5,
            "timezone": zone["timezone"] if zone else "Asia/Qyzylorda",
            "pending_proposals_count": pending_props["n"] if pending_props else 0,
        }


@router.post("/mini/{source_id}/data")
async def data(source_id: UUID, body: RequestData):
    return JSONResponse(
        await run(snapshot, str(source_id), body.init_data, body.page),
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/mini/{source_id}/cards/page")
async def mini_card_page(source_id: UUID, body: CardPage):
    def work():
        from app.learning_linked import due_page
        from app.telegram_navigation import access

        with db(read_only=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            after = (body.after_due, str(body.after_id)) if body.after_id is not None else None
            result = due_page(c, user, time.time(), after)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Private chat no longer bound")
            return result

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


async def task_action(source_id: UUID, body: TaskAction, kind: str, not_before=None):
    def work():
        from app.limits import paired
        from app.task_actions import perform

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            from app.db import revision
            from app.provenance import origins_for, require

            revision(c, user)
            require(c, user, origins_for(c, user, "task", str(body.task_id)))
            return perform(
                c,
                user,
                str(body.task_id),
                kind,
                body.expected_revision,
                body.request_id,
                not_before=not_before,
                binding=(str(source_id), channel),
            )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/task/complete")
async def complete_task(source_id: UUID, body: TaskAction):
    return await task_action(source_id, body, "complete")


@router.post("/mini/{source_id}/task/restore")
async def restore_task(source_id: UUID, body: TaskAction):
    return await task_action(source_id, body, "restore")


@router.post("/mini/{source_id}/task/cancel")
async def cancel_task(source_id: UUID, body: TaskAction):
    return await task_action(source_id, body, "cancel")


@router.post("/mini/{source_id}/task/cancelled")
async def cancelled_mini_tasks(source_id: UUID, body: RequestData):
    def work():
        from app.provenance import Reader
        from app.tasks import view
        from app.telegram_navigation import access

        with db(read_only=True) as c:
            source = str(source_id)
            user, channel = authenticate(c, source, body.init_data)
            rows = c.execute(
                "SELECT t.id FROM tasks t JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id WHERE t.user_id=? AND d.status='cancelled' ORDER BY t.deadline,t.id LIMIT 6 OFFSET ?",
                (user, body.page * 5),
            ).fetchall()
            reader = Reader(c, user)
            items = []
            for row in rows[:5]:
                reader.require(reader.for_task(row["id"]))
                item = view(c, user, row["id"])
                if item["status"] != "cancelled":
                    raise HTTPException(409, "Task status changed; refresh")
                items.append({key: item[key] for key in ("id", "title", "deadline", "revision")})
            if not access(c, user, source, channel):
                raise HTTPException(403, "Private chat no longer bound")
            return {"items": items, "page": body.page, "has_next": len(rows) > 5}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/task/undo")
async def undo_mini_task(source_id: UUID, body: MiniTaskUndo):
    def work():
        from app.db import revision
        from app.limits import paired
        from app.provenance import origins_for, require
        from app.task_actions import undo
        from app.telegram_navigation import access

        with db(write=True) as c:
            source = str(source_id)
            user, channel = authenticate(c, source, body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            revision(c, user)
            if not access(c, user, source, channel):
                raise HTTPException(403, "Private chat no longer bound")
            receipt = c.execute(
                "SELECT task_id FROM task_action_receipts WHERE id=? AND user_id=?",
                (str(body.action_id), user),
            ).fetchone()
            if not receipt:
                raise HTTPException(404, "Task action not found")
            require(c, user, origins_for(c, user, "task", receipt["task_id"]))
            return undo(
                c, user, str(body.action_id), body.expected_revision, binding=(source, channel)
            )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


def task_deadline_utc(raw, user_tz):
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except (ValueError, TypeError):
        raise HTTPException(422, "Неверный формат срока сдачи задачи") from None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc)
    try:
        zone = ZoneInfo(user_tz)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(422, "Проверьте часовой пояс учебного расписания") from None
    candidates = {
        dt.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
        for fold in (0, 1)
        if dt.replace(tzinfo=zone, fold=fold)
        .astimezone(timezone.utc)
        .astimezone(zone)
        .replace(tzinfo=None)
        == dt
    }
    if len(candidates) != 1:
        raise HTTPException(422, {"code": "INVALID_LOCAL_TASK_TIME"})
    return candidates.pop()


@router.post("/mini/{source_id}/task/create", status_code=201)
async def create_mini_task(source_id: UUID, body: TaskCreate):
    def work():
        from uuid import NAMESPACE_URL, uuid5

        from app.db import revision
        from app.limits import paired
        from app.models import Task
        from app.service import add_task

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            current = revision(c, user)
            receipt_id = "mini-task-create:" + hashlib.sha256(body.request_id.encode()).hexdigest()
            fingerprint = hashlib.sha256(
                json.dumps(
                    [
                        str(source_id),
                        channel,
                        body.title.strip(),
                        body.subject.strip() or "Общее",
                        body.duration_minutes,
                        body.deadline.strip(),
                        body.exam_weight,
                        body.expected_revision,
                    ],
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            receipt = c.execute(
                "SELECT fingerprint,response FROM sync_receipts WHERE user_id=? AND operation_id=?",
                (user, receipt_id),
            ).fetchone()
            if receipt:
                if receipt["fingerprint"] != fingerprint:
                    raise HTTPException(409, "Action request ID already used for different input")
                try:
                    saved_id = json.loads(receipt["response"])["task_id"]
                except (KeyError, TypeError, ValueError):
                    raise HTTPException(409, "Stored task receipt is invalid") from None
                prior = c.execute(
                    "SELECT t.id,t.title,d.status FROM tasks t JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id WHERE t.id=? AND t.user_id=?",
                    (saved_id, user),
                ).fetchone()
                if not prior:
                    raise HTTPException(409, "Task from this request no longer exists")
                from app.provenance import origins_for, require

                require(c, user, origins_for(c, user, "task", saved_id))
                return {
                    "id": prior["id"],
                    "title": prior["title"],
                    "status": prior["status"],
                    "revision": current,
                }
            if body.expected_revision is not None and body.expected_revision != current:
                raise HTTPException(409, {"code": "TASK_REVISION_CONFLICT", "revision": current})

            schedule_row = c.execute(
                "SELECT timezone FROM schedules WHERE user_id=?", (user,)
            ).fetchone()
            user_tz = (
                schedule_row["timezone"]
                if schedule_row and schedule_row["timezone"]
                else "Asia/Qyzylorda"
            )
            deadline_utc = task_deadline_utc(body.deadline, user_tz)
            if deadline_utc <= datetime.now(timezone.utc):
                raise HTTPException(422, "Срок сдачи задачи должен быть в будущем")

            deterministic_id = str(
                uuid5(NAMESPACE_URL, f"knowly:mini-task:{user}:{body.request_id}")
            )
            prior = c.execute("SELECT id FROM tasks WHERE id=?", (deterministic_id,)).fetchone()
            if prior:
                raise HTTPException(
                    409, "Legacy task request cannot be verified; inspect existing tasks"
                )

            task_model = Task(
                title=body.title.strip(),
                duration_minutes=body.duration_minutes,
                deadline=deadline_utc,
                subject=body.subject.strip() or "Общее",
                exam_weight=body.exam_weight,
            )
            ident = add_task(c, user, task_model, status="scheduled", task_id=deterministic_id)
            c.execute(
                "INSERT INTO sync_receipts VALUES(?,?,?,?)",
                (user, receipt_id, fingerprint, json.dumps({"task_id": ident})),
            )
            return {
                "id": ident,
                "title": task_model.title,
                "status": "scheduled",
                "revision": revision(c, user),
            }

    return JSONResponse(
        await run(work), status_code=201, headers={"Cache-Control": "private, no-store"}
    )


@router.post("/mini/{source_id}/task/postpone")
async def postpone_task(source_id: UUID, body: TaskPostpone):
    return await task_action(source_id, body, "postpone", body.not_before)


@router.post("/mini/{source_id}/task/clear-postpone")
async def clear_task_postponement(source_id: UUID, body: TaskAction):
    from app.db import revision
    from app.limits import paired
    from app.provenance import origins_for, require
    from app.task_actions import perform

    def work():
        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            revision(c, user)
            require(c, user, origins_for(c, user, "task", str(body.task_id)))
            return perform(
                c,
                user,
                str(body.task_id),
                "clear_postpone",
                body.expected_revision,
                body.request_id,
                binding=(str(source_id), channel),
            )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/task/details")
async def mini_task_details(source_id: UUID, body: MiniTaskRead):
    def work():
        from app.provenance import origins_for, require
        from app.tasks import view
        from app.telegram_navigation import access

        with db(read_only=True) as c:
            source = str(source_id)
            user, channel = authenticate(c, source, body.init_data)
            item = view(c, user, str(body.task_id))
            require(c, user, origins_for(c, user, "task", item["id"]))
            if not access(c, user, source, channel):
                raise HTTPException(403, "Private chat no longer bound")
            return {
                key: item[key]
                for key in (
                    "id",
                    "title",
                    "subject",
                    "minutes",
                    "deadline",
                    "not_before",
                    "revision",
                    "status",
                    "study_materials_may_be_outdated",
                )
            }

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/task/correct")
async def mini_task_correct(source_id: UUID, body: MiniTaskCorrect):
    def work():
        from app.db import revision
        from app.limits import paired
        from app.provenance import origins_for, require
        from app.tasks import TaskCorrection, correct
        from app.telegram_navigation import access

        with db(write=True) as c:
            source = str(source_id)
            user, channel = authenticate(c, source, body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            revision(c, user)
            if not access(c, user, source, channel):
                raise HTTPException(403, "Private chat no longer bound")
            require(c, user, origins_for(c, user, "task", str(body.task_id)))
            fields = body.model_dump(
                exclude_unset=True,
                include={"expected_revision", "title", "subject", "duration_minutes", "deadline"},
            )
            if "deadline_local" in body.model_fields_set:
                row = c.execute(
                    "SELECT timezone FROM schedules WHERE user_id=?", (user,)
                ).fetchone()
                zone = row["timezone"] if row and row["timezone"] else "Asia/Qyzylorda"
                fields["deadline"] = task_deadline_utc(body.deadline_local, zone)
            item = correct(c, user, str(body.task_id), TaskCorrection(**fields))
            return {
                key: item[key]
                for key in (
                    "id",
                    "title",
                    "subject",
                    "minutes",
                    "deadline",
                    "not_before",
                    "revision",
                    "status",
                    "study_materials_may_be_outdated",
                )
            }

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/study/history")
async def study_history(source_id: UUID, body: StudyHistory):
    def work():
        from app.study_sessions import list_sessions

        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            return list_sessions(c, user, str(body.task_id), body.page)

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/study/record", status_code=201)
async def study_record(source_id: UUID, body: StudyRecord):
    def work():
        from app.limits import paired
        from app.study_sessions import record

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            return record(
                c,
                user,
                str(body.task_id),
                body.minutes,
                body.expected_revision,
                body.request_id,
                binding=(str(source_id), channel),
            )

    return JSONResponse(
        await run(work), status_code=201, headers={"Cache-Control": "private, no-store"}
    )


@router.post("/mini/{source_id}/study/void")
async def study_void(source_id: UUID, body: StudyVoid):
    def work():
        from app.limits import paired
        from app.study_sessions import void

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            return void(
                c,
                user,
                str(body.session_id),
                body.expected_revision,
                binding=(str(source_id), channel),
            )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/study/pack")
async def mini_study_pack(source_id: UUID, body: MiniPackRead):
    def work():
        from app.runtime import node_role
        from app.study_station import load, review_question_ids
        from app.study_versions import list_archived, public_archive, public_content
        from app.tasks import view
        from app.telegram_navigation import access

        with db(read_only=True) as c:
            source = str(source_id)
            user, channel = authenticate(c, source, body.init_data)
            task = str(body.task_id)
            view(c, user, task)
            if body.resource_id:
                result = public_archive(c, user, task, str(body.resource_id), body.page)
            else:
                current = c.execute(
                    "SELECT id FROM resources WHERE user_id=? AND task_id=?", (user, task)
                ).fetchone()
                result = {"status": "pending"}
                if current:
                    data = load(c, user, task)
                    result = {
                        "status": "ready",
                        "resource_id": data["resource_id"],
                        "stale": data["stale"],
                        "content": public_content(data["pack"]),
                        "sources": data["sources"],
                        "review_question_ids": review_question_ids(c, user, data),
                    }
                result["history"] = (
                    list_archived(c, user, task, body.page) if node_role() == "server" else None
                )
            if not access(c, user, source, channel):
                raise HTTPException(403, "Private chat no longer bound")
            return result

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/study/pack/regenerate", status_code=202)
async def mini_study_regenerate(source_id: UUID, body: MiniPackRegenerate):
    def work():
        from app.api_learning import Regenerate, queue_regeneration
        from app.limits import paired

        with db(write=True) as c:
            source = str(source_id)
            user, channel = authenticate(c, source, body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            from app.db import revision

            revision(c, user)
            require_study_grant(c, user)
            request = Regenerate(
                provider="groq",
                expected_resource=body.expected_resource,
                request_id=body.request_id,
                confirm_regeneration=body.confirm_regeneration,
            )
            return queue_regeneration(
                c, user, str(body.task_id), request, (source, channel), mini_app=True
            )

    return JSONResponse(
        await run(work), status_code=202, headers={"Cache-Control": "private, no-store"}
    )


def require_study_grant(c, user):
    profile = c.execute(
        "SELECT mode,age_group,country FROM runtime_preferences WHERE user_id=?", (user,)
    ).fetchone()
    if (
        not profile
        or profile["mode"] == "local"
        or profile["age_group"] != "adult"
        or profile["country"] == "unknown"
    ):
        raise HTTPException(403, {"code": "CLOUD_PROFILE_REQUIRED"})
    grant = c.execute(
        "SELECT expires_at FROM cloud_grants WHERE user_id=? AND provider='groq' AND purpose='study'",
        (user,),
    ).fetchone()
    if not grant or grant["expires_at"] <= time.time():
        raise HTTPException(403, {"code": "CLOUD_CONSENT_REQUIRED"})


@router.post("/mini/{source_id}/study/pack/generate", status_code=202)
async def mini_study_generate(source_id: UUID, body: MiniPackGenerate):
    def work():
        from app.db import revision
        from app.limits import paired
        from app.provenance import origins_for, require
        from app.service import enqueue, owned_task
        from app.telegram_navigation import access

        with db(write=True) as c:
            source = str(source_id)
            user, channel = authenticate(c, source, body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            revision(c, user)
            if not access(c, user, source, channel):
                raise HTTPException(403, "Private chat no longer bound")
            require_study_grant(c, user)
            task = str(body.task_id)
            owned_task(c, user, task)
            require(c, user, origins_for(c, user, "task", task))
            key = "mini-study-generate:" + hashlib.sha256(body.request_id.encode()).hexdigest()
            payload = {
                "task_id": task,
                "provider": "groq",
                "source_id": source,
                "channel_id": channel,
                "mini_app": True,
            }
            old = c.execute(
                "SELECT id,payload FROM jobs WHERE user_id=? AND dedupe_key=?", (user, key)
            ).fetchone()
            if old:
                original = json.loads(old["payload"])
                original.pop("requested_at", None)
                if original != payload:
                    raise HTTPException(
                        409, "Generation request ID already used for another request"
                    )
                return {"job_id": old["id"]}
            if c.execute(
                "SELECT 1 FROM resources WHERE user_id=? AND task_id=?", (user, task)
            ).fetchone():
                raise HTTPException(409, "Study materials already exist")
            payload["requested_at"] = time.time()
            return {"job_id": enqueue(c, user, "study", payload, key)}

    return JSONResponse(
        await run(work), status_code=202, headers={"Cache-Control": "private, no-store"}
    )


@router.post("/mini/{source_id}/study/pack/job")
async def mini_study_job(source_id: UUID, body: MiniStudyJob):
    def work():
        with db(read_only=True) as c:
            source = str(source_id)
            user, channel = authenticate(c, source, body.init_data)
            row = c.execute(
                "SELECT status,payload FROM jobs WHERE id=? AND user_id=? AND kind='study'",
                (str(body.job_id), user),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Study job not found")
            payload = json.loads(row["payload"])
            if (
                not payload.get("mini_app")
                or payload.get("source_id") != source
                or payload.get("channel_id") != channel
            ):
                raise HTTPException(404, "Study job not found")
            return {"status": row["status"]}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/study/pack/answer")
async def mini_study_answer(source_id: UUID, body: MiniDrillAnswer):
    def work():
        from app.db import revision
        from app.limits import paired
        from app.study_station import submit
        from app.telegram_navigation import access

        with db(write=True) as c:
            source = str(source_id)
            user, channel = authenticate(c, source, body.init_data)
            revision(c, user)
            if not access(c, user, source, channel):
                raise HTTPException(403, "Private chat no longer bound")
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            return submit(
                c,
                user,
                str(body.task_id),
                body.question_id,
                body.answer_index,
                body.request_id,
                str(body.expected_resource),
            )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/study/pack/mistake")
async def mini_mistake_preview(source_id: UUID, body: MiniMistake):
    def work():
        from app.learning_linked import preview
        from app.telegram_navigation import access

        with db(read_only=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            result = preview(
                c, user, str(body.task_id), str(body.expected_resource), body.question_id
            )
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Private chat no longer bound")
            return result

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/card/from-mistake", status_code=201)
async def mini_card_from_mistake(source_id: UUID, body: MiniLinkedCard):
    def work():
        from app.learning_linked import create
        from app.limits import paired
        from app.telegram_navigation import access

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Private chat no longer bound")
            return create(
                c,
                user,
                str(body.task_id),
                str(body.expected_resource),
                body.question_id,
                body.subject,
                body.topic,
                body.request_id,
            )

    return JSONResponse(
        await run(work), status_code=201, headers={"Cache-Control": "private, no-store"}
    )


@router.post("/mini/{source_id}/card")
async def card_read(source_id: UUID, body: CardRead):
    def work():
        from app.learning import owned
        from app.learning_linked import resolve

        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            item, _ = resolve(c, user, owned(c, user, "learning_cards", str(body.card_id)))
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


@router.post("/mini/{source_id}/card/archive")
async def card_archive(source_id: UUID, body: CardArchive):
    def work():
        from app.learning import archive
        from app.limits import paired

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
        return archive(
            user, str(body.card_id), body.expected_version, body.archived, (str(source_id), channel)
        )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/cards/manage")
async def cards_manage(source_id: UUID, body: CardManagePage):
    def work():
        from app.learning_linked import LINKED_PROMPT, UNAVAILABLE, listed
        from app.telegram_navigation import access

        with db(read_only=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            where = ""
            args = [user, int(body.archived)]
            if body.after_id is not None:
                where = " AND (k.due_at>? OR (k.due_at=? AND k.id>?))"
                args.extend((body.after_due, body.after_due, str(body.after_id)))
            rows = c.execute(
                "SELECT k.id,k.topic_id,k.kind,k.prompt,k.due_at,k.box,k.version,k.archived,"
                "t.name AS topic,s.name AS subject,"
                "EXISTS(SELECT 1 FROM learning_linked_cards l WHERE l.user_id=k.user_id AND l.card_id=k.id) AS is_linked "
                "FROM learning_cards k JOIN learning_topics t ON t.id=k.topic_id AND t.user_id=k.user_id "
                "JOIN learning_subjects s ON s.id=t.subject_id AND s.user_id=t.user_id "
                "WHERE k.user_id=? AND k.archived=?" + where + " ORDER BY k.due_at,k.id LIMIT 6",
                tuple(args),
            ).fetchall()
            items = []
            for row in rows[:5]:
                linked = bool(row["is_linked"]) or row["prompt"] == LINKED_PROMPT
                if row["is_linked"] and row["prompt"] != LINKED_PROMPT:
                    item = dict(row)
                    item.update(prompt=UNAVAILABLE, source_unavailable=True)
                else:
                    item = listed(c, user, row)
                item.pop("answer", None)
                item.pop("note", None)
                item.pop("is_linked", None)
                item["linked"] = linked
                items.append(item)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Private chat no longer bound")
            next_cursor = (
                {"after_due": rows[4]["due_at"], "after_id": rows[4]["id"]}
                if len(rows) > 5
                else None
            )
            return {"items": items, "next_cursor": next_cursor}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/card/manage")
async def card_manage(source_id: UUID, body: CardRead):
    def work():
        from app.learning import owned
        from app.learning_linked import LINKED_PROMPT, resolve
        from app.telegram_navigation import access

        with db(read_only=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            row = owned(c, user, "learning_cards", str(body.card_id))
            linked = row["prompt"] == LINKED_PROMPT or bool(
                c.execute(
                    "SELECT 1 FROM learning_linked_cards WHERE user_id=? AND card_id=?",
                    (user, str(body.card_id)),
                ).fetchone()
            )
            if linked and row["prompt"] != LINKED_PROMPT:
                raise HTTPException(403, "Linked card source cannot be verified")
            item, _ = resolve(c, user, row)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Private chat no longer bound")
            return {
                **{
                    key: item[key]
                    for key in ("id", "prompt", "answer", "note", "version", "archived")
                },
                "linked": linked,
            }

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/card/edit")
async def card_edit(source_id: UUID, body: CardEdit):
    def work():
        from app.api_review import EditCard
        from app.learning import owned, update_card
        from app.limits import paired

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            original = owned(c, user, "learning_cards", str(body.card_id))
            edit = EditCard(
                topic_id=original["topic_id"],
                kind=original["kind"],
                prompt=body.prompt,
                answer=body.answer,
                note=body.note,
                expected_version=body.expected_version,
            )
        return update_card(user, str(body.card_id), edit, binding=(str(source_id), channel))

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/card/delete")
async def card_delete(source_id: UUID, body: CardDelete):
    def work():
        from app.learning import delete_card
        from app.limits import paired

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
        return delete_card(
            user, str(body.card_id), body.expected_version, binding=(str(source_id), channel)
        )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


def require_plan_sources(c, user, task_ids):
    from app.provenance import Reader

    reader = Reader(c, user)
    for task_id in task_ids:
        if not reader.allowed(reader.for_task(task_id)):
            raise HTTPException(403, {"code": "PLAN_SOURCE_UNAVAILABLE"})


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
            days = plan_period(c, user, today, count=7)
            task_ids = {step["task_id"] for day in days for step in day["steps"]}
            task_ids.update(item["task_id"] for day in days for item in day.get("unscheduled", []))
            require_plan_sources(c, user, task_ids)
            pending = days[-1].get("unscheduled", []) if days else []
            names = {}
            if pending:
                names = {
                    row["id"]: row["title"]
                    for row in c.execute(
                        "SELECT id,title FROM tasks WHERE user_id=?", (user,)
                    ).fetchall()
                }
            unplanned = [
                {
                    **item,
                    "title": names.get(item["task_id"], item.get("title") or "Задача недоступна"),
                    "detail_code": item.get("detail_code", item.get("reason")),
                    "explanation": item.get("explanation", ""),
                }
                for item in pending[:50]
            ]
            has_overloaded = any(
                day.get("daily_metrics", {}).get("is_overloaded", False) for day in days
            )
            return {
                "timezone": schedule.timezone,
                "days": days,
                "unplanned": unplanned,
                "unplanned_count": len(pending),
                "has_overloaded_days": has_overloaded,
            }

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/plan/horizon")
async def mini_plan_horizon(source_id: UUID, body: MiniPlanHorizon):
    def work():
        from app.limits import paired
        from app.planner import load_schedule, plan_horizon
        from app.telegram_navigation import access

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            paired(c, "mini_plan_horizon", user, 20, 200, seconds=60)
            schedule = load_schedule(c, user)
            result = plan_horizon(c, user, days=body.days, max_daily_minutes=body.max_daily_minutes)
            task_ids = {item["task_id"] for item in result["task_allocations"]}
            task_ids.update(step["task_id"] for day in result["days"] for step in day["steps"])
            require_plan_sources(c, user, task_ids)
            alerts = result["deadline_alerts"]
            return {
                "timezone": schedule.timezone,
                "revision": result["revision"],
                "horizon_metrics": result["horizon_metrics"],
                "days": [
                    {"plan_date": day["plan_date"], **day["daily_metrics"]}
                    for day in result["days"]
                ],
                "deadline_alerts": [
                    {
                        key: item[key]
                        for key in (
                            "task_id",
                            "title",
                            "deadline",
                            "deficit_minutes",
                            "allocated_minutes",
                        )
                    }
                    for item in alerts[:20]
                ],
                "deadline_alerts_truncated": len(alerts) > 20,
                "interpretation": result["interpretation"],
            }

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post(
    "/mini/{source_id}/plan/export.ics",
    response_class=Response,
    responses={
        200: {"content": {"text/calendar": {"schema": {"type": "string", "format": "binary"}}}}
    },
)
async def mini_export_plan(source_id: UUID, body: RequestData):
    from app.plan_export import build, response
    from app.telegram_navigation import access

    def work():
        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            return build(c, user)

    return response(await run(work))


@router.post("/mini/{source_id}/schedule")
async def schedule(source_id: UUID, body: RequestData):
    def work():
        from app.planner import load_schedule

        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            row = c.execute("SELECT revision FROM user_state WHERE user_id=?", (user,)).fetchone()
            try:
                current = load_schedule(c, user)
            except HTTPException as error:
                if error.status_code != 409:
                    raise
                current = None
            return {
                "revision": row["revision"] if row else 0,
                "schedule": current.model_dump(mode="json") if current else None,
            }

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/schedule/save")
async def save_mini_schedule(source_id: UUID, body: ScheduleAction):
    def work():
        from app.db import revision
        from app.limits import paired
        from app.planner import load_schedule
        from app.service import save_schedule
        from app.telegram_navigation import access

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            current_revision = revision(c, user)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            if current_revision != body.expected_revision:
                raise HTTPException(409, "Schedule has changed; reload before saving")
            try:
                current = load_schedule(c, user)
            except HTTPException as error:
                if error.status_code != 409:
                    raise
                current = None
            value = Schedule(
                timezone=body.schedule.timezone,
                available_windows=body.schedule.available_windows,
                blocked_windows=current.blocked_windows if current else [],
                exceptions=current.exceptions if current else [],
            )
            return {"revision": save_schedule(c, user, value)}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


def calendar_identity(source_id, init_data, write=False):
    from app.limits import paired

    with db(write=write) as c:
        user, channel = authenticate(c, source_id, init_data)
        if write:
            paired(c, "mini_write", user, 120, 1200, seconds=60)
        return user, (source_id, channel)


@router.post("/mini/{source_id}/calendars")
async def calendars(source_id: UUID, body: RequestData):
    def work():
        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            rows = c.execute(
                "SELECT s.id,s.name,s.timezone,s.version,s.enabled,w.enabled AS watch_enabled,"
                "w.version AS watch_version,w.last_success_at AS watch_last_success_at,"
                "w.interval_minutes AS watch_interval_minutes,"
                "w.last_error AS watch_last_error,w.ciphertext AS watch_credentials,g.ciphertext AS graph_state,"
                "x.settings_version AS notice_settings_version,x.watch_version AS notice_watch_version,"
                "x.created_at AS notice_created_at FROM calendar_sources s "
                "LEFT JOIN calendar_graph_watch w ON w.user_id=s.user_id AND w.source_id=s.id "
                "LEFT JOIN calendar_graph_state g ON g.user_id=s.user_id AND g.source_id=s.id "
                "LEFT JOIN calendar_change_outbox x ON x.user_id=s.user_id AND x.source_id=s.id "
                "WHERE s.user_id=? ORDER BY s.created_at,s.id",
                (user,),
            ).fetchall()
            reminder = c.execute(
                "SELECT enabled,version,timezone,quiet_start,quiet_end,lead_minutes,notify_changes FROM calendar_notifications WHERE user_id=?",
                (user,),
            ).fetchone()
            items = []
            now = time.time()
            for row in rows:
                item = dict(row)
                from app.calendar_window import get_policy, policy_version

                watch_credentials = item.pop("watch_credentials")
                item["window_policy"] = None
                item["window_policy_version"] = 0
                item["window_policy_error"] = False
                if item["watch_enabled"]:
                    try:
                        credentials = json.loads(decrypt(watch_credentials))
                        item["window_policy"] = get_policy(credentials)
                        item["window_policy_version"] = policy_version(credentials)
                    except (HTTPException, TypeError, ValueError):
                        item["window_policy_error"] = True
                item["watch_stale"] = bool(
                    item["watch_enabled"]
                    and item["watch_last_success_at"]
                    < now - max(item["watch_interval_minutes"] * 120, 3600)
                )
                notice_settings = item.pop("notice_settings_version")
                notice_watch = item.pop("notice_watch_version")
                notice_created = item.pop("notice_created_at")
                item["change_notice_pending"] = bool(
                    reminder
                    and reminder["enabled"]
                    and reminder["notify_changes"]
                    and reminder["version"] == notice_settings
                    and item["watch_enabled"]
                    and item["watch_version"] == notice_watch
                    and notice_created is not None
                    and 0 <= now - notice_created <= 48 * 3600
                )
                encrypted = item.pop("graph_state")
                item["graph_connected"] = encrypted is not None
                item["graph_window"] = None
                if encrypted:
                    try:
                        state = json.loads(decrypt(encrypted))
                        start, end = state["start_at"], state["end_at"]
                        if (
                            type(start) not in (int, float)
                            or type(end) not in (int, float)
                            or abs(start) > 8.64e12
                            or abs(end) > 8.64e12
                            or not math.isfinite(start)
                            or not math.isfinite(end)
                            or start >= end
                        ):
                            raise ValueError()
                        item["graph_window"] = {"start_at": start, "end_at": end}
                    except (HTTPException, KeyError, TypeError, ValueError):
                        pass
                items.append(item)
            return {
                "items": items,
                "reminder": dict(reminder) if reminder else {"enabled": False, "version": 0},
            }

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/calendar/create", status_code=201)
async def calendar_create(source_id: UUID, body: MiniCalendarCreate):
    from app.calendar_sources import create_source

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    value = await run(
        create_source, user, body.calendar.name, body.calendar.timezone, binding=binding
    )
    return JSONResponse(value, status_code=201, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/calendar/microsoft/start", status_code=201)
async def mini_microsoft_start(source_id: UUID, body: MiniMicrosoftStart):
    from app.api_calendar import MicrosoftStart
    from app.calendar_oauth import start

    checked = MicrosoftStart(
        start=body.start,
        end_exclusive=body.end_exclusive,
        acknowledges_calendar_access=body.acknowledges_calendar_access,
        background=body.background,
        acknowledges_background_access=body.acknowledges_background_access,
        interval_minutes=body.interval_minutes,
        reset_cursor=body.reset_cursor,
    )
    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    value = await run(
        start,
        user,
        str(body.calendar_id),
        checked.start,
        checked.end_exclusive,
        checked.background,
        checked.interval_minutes,
        binding,
        checked.reset_cursor,
    )
    return JSONResponse(value, status_code=201, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/calendar/microsoft/current")
async def mini_microsoft_current(source_id: UUID, body: MiniMicrosoftCalendar):
    from app.calendar_oauth import current

    user, binding = await run(calendar_identity, str(source_id), body.init_data)
    return JSONResponse(
        await run(current, user, str(body.calendar_id), binding),
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/mini/{source_id}/calendar/microsoft/preview")
async def mini_microsoft_preview(source_id: UUID, body: MiniMicrosoftSession):
    from app.calendar_oauth import preview

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    return JSONResponse(
        await preview(user, str(body.session_id), binding),
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/mini/{source_id}/calendar/microsoft/apply")
async def mini_microsoft_apply(source_id: UUID, body: MiniMicrosoftApply):
    from app.calendar_oauth import apply

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    return JSONResponse(
        await run(apply, user, str(body.session_id), binding),
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/mini/{source_id}/calendar/microsoft/cancel")
async def mini_microsoft_cancel(source_id: UUID, body: MiniMicrosoftSession):
    from app.calendar_oauth import cancel

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    return JSONResponse(
        await run(cancel, user, str(body.session_id), binding),
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/mini/{source_id}/calendar/toggle")
async def calendar_toggle(source_id: UUID, body: MiniCalendarToggle):
    from app.calendar_sources import toggle

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    value = await run(
        toggle,
        user,
        str(body.calendar_id),
        body.enabled,
        binding=binding,
        expected_version=body.expected_version,
    )
    return JSONResponse(value, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/calendar/watch/disable")
async def calendar_watch_disable(source_id: UUID, body: MiniWatchDisable):
    from app.calendar_graph_watch import disable

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    value = await run(
        disable,
        user,
        str(body.calendar_id),
        binding=binding,
        expected_version=body.expected_version,
    )
    return JSONResponse(value, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/calendar/watch/window")
async def mini_graph_window(source_id: UUID, body: MiniGraphWindow):
    from app.api_calendar import GraphWindow
    from app.calendar_window import set_policy

    checked = GraphWindow(
        enabled=body.enabled,
        expected_watch_version=body.expected_watch_version,
        expected_policy_version=body.expected_policy_version,
        acknowledges_expanded_access=body.acknowledges_expanded_access,
    )
    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    value = await run(
        set_policy,
        user,
        str(body.calendar_id),
        checked.enabled,
        checked.expected_watch_version,
        checked.expected_policy_version,
        checked.lookback_days,
        checked.ahead_days,
        checked.trigger_days,
        binding,
    )
    return JSONResponse(value, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/calendar/reminders")
async def calendar_reminders(source_id: UUID, body: MiniCalendarReminder):
    from app.calendar_reminders import configure, disable

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    if not body.enabled:
        value = await run(disable, user, binding=binding, expected_version=body.expected_version)
    else:
        from app.api_calendar import ReminderSettings

        settings = ReminderSettings(
            enabled=True,
            source_id=binding[0],
            channel_id=binding[1],
            timezone="Asia/Qyzylorda",
            quiet_start="22:00",
            quiet_end="08:00",
            lead_minutes=body.lead_minutes,
            notify_changes=body.notify_changes,
        )
        value = await run(
            configure, user, settings, binding=binding, expected_version=body.expected_version
        )
    return JSONResponse(value, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/calendar/preview", status_code=201)
async def calendar_preview(
    source_id: UUID,
    init_data: str = Form(min_length=1, max_length=8192),
    calendar_id: UUID = Form(),
    start: date = Form(),
    end_exclusive: date = Form(),
    mode: Literal["merge", "replace_range"] = Form("merge"),
    file: UploadFile = File(...),
):
    from app.calendar_parse import MAX_INPUT
    from app.calendar_sources import prepare

    if not (file.filename or "").lower().endswith(".ics"):
        raise HTTPException(415, "Choose an .ics calendar file")
    user, binding = await run(calendar_identity, str(source_id), init_data, True)
    value = await prepare(
        user, str(calendar_id), await file.read(MAX_INPUT + 1), start, end_exclusive, mode, binding
    )
    return JSONResponse(value, status_code=201, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/calendar/apply")
async def calendar_apply(source_id: UUID, body: MiniCalendarApply):
    from app.calendar_sources import apply

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    value = await run(
        apply,
        user,
        str(body.calendar_id),
        str(body.preview_id),
        body.digest,
        binding=binding,
    )
    return JSONResponse(value, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/documents")
async def documents(source_id: UUID, body: RequestData):
    def work():
        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            revision_row = c.execute(
                "SELECT revision FROM user_state WHERE user_id=?", (user,)
            ).fetchone()
            rows = c.execute(
                "SELECT d.id,d.name,d.kind,p.ai_allowed FROM documents d "
                "LEFT JOIN document_policy p ON p.document_id=d.id AND p.user_id=d.user_id "
                "WHERE d.user_id=? ORDER BY d.id LIMIT 21 OFFSET ?",
                (user, body.page * 20),
            ).fetchall()
            return {
                "items": [dict(row) for row in rows[:20]],
                "has_next": len(rows) > 20,
                "revision": revision_row["revision"] if revision_row else 0,
            }

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/document/upload", status_code=201)
async def document_upload(
    source_id: UUID,
    init_data: str = Form(min_length=1, max_length=8192),
    file: UploadFile = File(...),
    index_document: bool = Form(default=True),
    confirmed_caption_rights: bool = Form(default=False),
):
    from app.documents import (
        MAX_BYTES,
        delete_original,
        parse_async,
        require_caption_rights,
        store_original,
    )
    from app.limits import parse_attempt

    def authenticate_upload():
        from app.limits import paired

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            return user, channel

    user, channel = await run(authenticate_upload)
    name = (file.filename or "document").replace("\\", "/").split("/")[-1][:200]
    require_caption_rights(name, confirmed_caption_rights)
    await run(parse_attempt, user)
    data = await file.read(MAX_BYTES + 1)
    parsed = await parse_async(name, data)
    if name.rsplit(".", 1)[-1].lower() in ("vtt", "srt"):
        parsed["caption_rights_confirmed"] = True
    if parsed["needs_ocr"]:
        raise HTTPException(422, {"code": "OCR_REQUIRED", "fields": ["file"]})
    ident = str(uuid4())
    ext = name.rsplit(".", 1)[-1].lower()

    def save():
        from app.db import changed, revision
        from app.knowledge import embedding_configured
        from app.limits import register_document
        from app.security import scrub
        from app.service import enqueue
        from app.telegram_navigation import access

        with db(write=True) as c:
            authenticated, current_channel = authenticate(c, str(source_id), init_data)
            if authenticated != user or current_channel != channel:
                raise HTTPException(403, "Telegram chat is not linked")
            revision(c, user)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (
                    ident,
                    user,
                    name,
                    ext,
                    json.dumps({k: v for k, v in parsed.items() if k != "text"}),
                    scrub(parsed["text"]),
                ),
            )
            register_document(c, user, ident, len(data))
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (user, ident),
            )
            for i in range(0, len(parsed["text"]), 1500):
                c.execute(
                    "INSERT INTO chunks VALUES(?,?,?,?,?)",
                    (str(uuid4()), user, ident, i // 1500, scrub(parsed["text"][i : i + 1700])),
                )
            changed(c, user, "document.created", ident)
            if index_document and embedding_configured():
                enqueue(c, user, "embed", {"document_id": ident}, "embed:" + ident)

    async def store_and_save():
        try:
            await store_original(user, ident, ext, data)
            await run(save)
        except BaseException:
            await delete_original(user, ident, ext)
            raise

    # A cancelled request must not delete the original while its database thread
    # can still commit. Keep ownership of the entire transaction/cleanup task.
    operation = asyncio.create_task(store_and_save())
    try:
        await asyncio.shield(operation)
    except asyncio.CancelledError:
        while not operation.done():
            try:
                await asyncio.shield(operation)
            except asyncio.CancelledError:
                if operation.cancelled():
                    break
            except Exception:
                break
        if not operation.cancelled():
            operation.exception()
        raise
    from app.document_coverage import summary

    return JSONResponse(
        {"id": ident, **summary(parsed)},
        status_code=201,
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/mini/{source_id}/document")
async def document(source_id: UUID, body: DocumentRead):
    def work():
        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            row = c.execute(
                "SELECT name,preview FROM documents WHERE user_id=? AND id=?",
                (user, str(body.document_id)),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Document not found")
            return {"name": row["name"], "preview": json.loads(row["preview"])}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/document/extract")
async def document_extract(source_id: UUID, body: DocumentExtract):
    from app.continuation_agent import extract_next, require_binding, source
    from app.models import Chat

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    result = await extract_next(
        user,
        str(body.document_id),
        Chat(text="Извлечь задания", request_id="mini-extract:" + body.request_id),
        binding=binding,
    )

    def check():
        with db(read_only=True) as c:
            authenticated, channel = authenticate(c, str(source_id), body.init_data)
            if authenticated != user or (str(source_id), channel) != binding:
                raise HTTPException(403, "Telegram chat is not linked")
            require_binding(c, user, str(body.document_id), binding)
            source(c, user, str(body.document_id))

    await run(check)
    return JSONResponse(
        {
            key: result.get(key)
            for key in ("status", "proposal_id", "progress", "coverage", "recall_verified")
        },
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/mini/{source_id}/document/ask")
async def document_ask(source_id: UUID, body: DocumentAsk):
    from app.document_qa import answer

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    result = await answer(
        user,
        str(body.document_id),
        DocumentQuestion(question=body.question, provider=body.provider),
        binding=(*binding, body.init_data),
    )
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/youtube-metadata")
async def mini_youtube_metadata(source_id: UUID, body: MiniYoutubeMetadata):
    from app.youtube_metadata import VideoRequest, perform

    if not body.confirms_request:
        raise HTTPException(422, "Explicit request confirmation required")
    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    result = await perform(user, VideoRequest(url=body.url), (*binding, body.init_data))
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/document/excerpts")
async def document_excerpts(source_id: UUID, body: DocumentAsk):
    from app.document_qa import excerpts

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    result = await excerpts(
        user,
        str(body.document_id),
        DocumentQuestion(question=body.question),
        binding=(*binding, body.init_data),
    )
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/source-messages")
async def source_messages(source_id: UUID, body: MiniSourceList):
    from app.source_message_qa import listing

    user, binding = await run(calendar_identity, str(source_id), body.init_data)
    result = await run(
        listing,
        user,
        (*binding, body.init_data),
        body.query,
        body.hours,
        body.chat_id,
        body.hide_low_signal,
    )
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/source-message")
async def source_message(source_id: UUID, body: MiniSourceMessage):
    from app.source_message_qa import message_with_context

    user, binding = await run(calendar_identity, str(source_id), body.init_data)
    bound = (*binding, body.init_data)
    result = await run(
        message_with_context,
        user,
        str(body.message_id),
        bound,
        body.query,
        body.hours,
        body.chat_id,
    )
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/source-message/ask")
async def source_message_ask(source_id: UUID, body: MiniSourceQuestion):
    from app.source_message_qa import answer

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    result = await answer(
        user,
        str(body.message_id),
        body.question,
        body.provider,
        (*binding, body.init_data),
        body.review_token,
    )
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/source-message/proposal")
async def source_message_proposal(source_id: UUID, body: MiniSourceProposal):
    from app.source_message_proposal import create

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    result = await run(
        create,
        user,
        (*binding, body.init_data),
        str(body.message_id),
        body.review_token,
        str(body.request_id),
        body.title,
        body.quote,
    )
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/source-messages/ask")
async def source_messages_ask(source_id: UUID, body: MiniSourcesQuestion):
    from app.source_message_qa import answer_selected

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    result = await answer_selected(
        user,
        [(str(item.message_id), item.review_token) for item in body.messages],
        body.question,
        body.provider,
        (*binding, body.init_data),
    )
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


def document_write(c, source_id, body):
    from app.db import revision
    from app.limits import paired
    from app.telegram_navigation import access

    user, channel = authenticate(c, source_id, body.init_data)
    paired(c, "mini_write", user, 120, 1200, seconds=60)
    current = revision(c, user)
    if not access(c, user, source_id, channel):
        raise HTTPException(403, "Telegram chat is not linked")
    if current != body.expected_revision:
        raise HTTPException(409, "Documents changed; reload before saving")
    row = c.execute(
        "SELECT kind FROM documents WHERE user_id=? AND id=?", (user, str(body.document_id))
    ).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    return user, row


@router.post("/mini/{source_id}/document/permission")
async def document_permission(source_id: UUID, body: DocumentPermission):
    def work():
        from app.db import changed

        with db(write=True) as c:
            user, _ = document_write(c, str(source_id), body)
            ident = str(body.document_id)
            if (
                body.ai_allowed
                and c.execute(
                    "SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind='document' AND origin_id=?",
                    (user, ident),
                ).fetchone()
            ):
                raise HTTPException(409, "Document ID retired; upload it again")
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,?) "
                "ON CONFLICT(document_id) DO UPDATE SET ai_allowed=excluded.ai_allowed",
                (user, ident, int(body.ai_allowed)),
            )
            return {"revision": changed(c, user, "document.permissions", ident)}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/document/delete")
async def document_delete(source_id: UUID, body: DocumentMutation):
    def work():
        from app.db import changed
        from app.documents import original_generation
        from app.service import enqueue
        from app.sync import apply_data

        with db(write=True) as c:
            user, row = document_write(c, str(source_id), body)
            ident = str(body.document_id)
            generation = original_generation(c, user, ident)
            apply_data(c, user, "document", ident, {}, True)
            c.execute(
                "DELETE FROM document_policy WHERE user_id=? AND document_id=?", (user, ident)
            )
            value = changed(c, user, "document.deleted", ident)
            enqueue(
                c,
                user,
                "delete_original",
                {"document_id": ident, "kind": row["kind"], "generation": generation},
                "delete-original:" + ident + ":" + str(generation),
            )
            return {"revision": value, "original_cleanup": "queued"}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/proposals")
async def proposals(source_id: UUID, body: MiniProposalList):
    def work():
        from app.agent import proposal_view

        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            marker = (
                "jsonb_exists(actions::jsonb,'message_draft_ciphertext')"
                if c.postgres
                else "json_type(actions,'$.message_draft_ciphertext') IS NOT NULL"
            )
            sql = (
                "SELECT id FROM proposals WHERE user_id=? AND status='pending' AND NOT ("
                + marker
                + ")"
            )
            proposal_id = getattr(body, "proposal_id", None)
            if proposal_id is not None:
                rows = c.execute(sql + " AND id=?", (user, str(proposal_id))).fetchall()
            else:
                rows = c.execute(sql + " ORDER BY id LIMIT 20", (user,)).fetchall()
            result = []
            for row in rows:
                try:
                    result.append(proposal_view(c, user, row["id"]))
                except HTTPException as error:
                    if error.status_code not in (403, 404, 409):
                        raise
            return {"items": result}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/message-drafts")
async def message_drafts(source_id: UUID, body: RequestData):
    def work():
        from app.agent_message_tools import _load, receipt, view

        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            source = c.execute(
                "SELECT channels FROM sources WHERE id=? AND user_id=?", (str(source_id), user)
            ).fetchone()
            marker = (
                "jsonb_exists(actions::jsonb,'message_draft_ciphertext')"
                if c.postgres
                else "json_type(actions,'$.message_draft_ciphertext') IS NOT NULL"
            )
            created = (
                "actions::jsonb->>'created_at'"
                if c.postgres
                else "json_extract(actions,'$.created_at')"
            )
            rows = c.execute(
                "SELECT id FROM proposals WHERE user_id=? AND "
                + marker
                + " ORDER BY CAST("
                + created
                + " AS DOUBLE PRECISION) DESC,id DESC LIMIT 100",
                (user,),
            ).fetchall()
            items = []
            for row in rows:
                try:
                    _, draft = _load(c, user, row["id"])
                    if draft["content"]["source_id"] == str(source_id):
                        try:
                            items.append(view(c, user, row["id"]))
                        except HTTPException as error:
                            if error.status_code not in (403, 409):
                                raise
                            items.append(receipt(c, user, row["id"]))
                except HTTPException as error:
                    if error.status_code not in (403, 404, 409):
                        raise
            return {"channels": json.loads(source["channels"]), "items": items}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/message-draft/create")
async def create_mini_message(source_id: UUID, body: MiniMessageCreate):
    from app.agent_message_tools import create
    from app.api_core import MessageDraft

    if not body.text.strip() or not body.channel_id.strip() or not body.request_id.strip():
        raise HTTPException(422, "Message, destination and request ID must not be blank")
    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    draft = MessageDraft(
        request_id="mini:" + body.request_id,
        source_id=str(source_id),
        channel_id=body.channel_id,
        text=body.text,
    )
    value = await run(create, user, draft, binding=binding)
    return JSONResponse(value, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/message-draft/confirm")
async def confirm_mini_message(source_id: UUID, body: MiniMessageConfirm):
    from app.agent_message_tools import confirm

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    value = await run(confirm, user, str(body.draft_id), body.digest, binding=binding)
    return JSONResponse(value, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/message-draft/cancel")
async def cancel_mini_message(source_id: UUID, body: MiniMessageDecision):
    from app.agent_message_tools import cancel

    user, binding = await run(calendar_identity, str(source_id), body.init_data, True)
    value = await run(cancel, user, str(body.draft_id), binding=binding)
    return JSONResponse(value, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/proposal/apply")
async def apply_proposal(source_id: UUID, body: ProposalApply):
    def work():
        from app.agent import apply_proposal as apply
        from app.limits import paired

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
        return apply(
            user,
            str(body.proposal_id),
            binding=(str(source_id), channel),
            indices=body.indices,
            expected_version=body.expected_version,
            review_token=body.review_token,
            review_tokens=body.review_tokens,
            acknowledge_duplicates=body.acknowledge_duplicates,
        )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/proposal/discard")
async def discard_proposal(source_id: UUID, body: ProposalDiscard):
    def work():
        from app.agent import discard_proposal_action
        from app.limits import paired

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
        return discard_proposal_action(
            user,
            str(body.proposal_id),
            body.index,
            body.expected_version,
            (str(source_id), channel),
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
                exclude_unset=True, include={"title", "subject", "duration_minutes", "deadline"}
            )
            return edit(c, user, str(body.proposal_id), body.index, body.expected_version, fields)

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/settings")
async def settings(source_id: UUID, body: RequestData):
    def work():
        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            grants = c.execute(
                "SELECT purpose,expires_at FROM cloud_grants WHERE user_id=? AND "
                "((provider='groq' AND purpose IN ('chat','extraction','study','voice_stt')) "
                "OR (provider='brave' AND purpose='web_search') "
                "OR (provider='youtube' AND purpose='youtube_metadata') "
                "OR (provider='web' AND purpose='page_read'))",
                (user,),
            ).fetchall()
            reminder = c.execute(
                "SELECT enabled,version,timezone,reminder_time,quiet_start,quiet_end FROM learning_reminders WHERE user_id=?",
                (user,),
            ).fetchone()
            schedule = c.execute(
                "SELECT timezone FROM schedules WHERE user_id=?", (user,)
            ).fetchone()
            sources = c.execute(
                "SELECT s.id,s.platform,s.channels,o.enabled,COALESCE(st.revision,0) AS snapshot_revision FROM sources s JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id LEFT JOIN user_state st ON st.user_id=s.user_id WHERE s.user_id=? ORDER BY s.id LIMIT 101",
                (user,),
            ).fetchall()
            from app.telegram_voice_settings import get as voice_reply_settings
            from app.youtube_metadata import enabled as youtube_enabled

            try:
                youtube_enabled()
                youtube_available = True
            except HTTPException:
                youtube_available = False

            return {
                "youtube_metadata_available": youtube_available,
                "voice_reply": voice_reply_settings(c, user, str(source_id)),
                "grants": {
                    row["purpose"]: row["expires_at"]
                    for row in grants
                    if row["expires_at"] > time.time()
                },
                "reminder": dict(reminder) if reminder else {"enabled": False, "version": 0},
                "timezone": schedule["timezone"] if schedule else "Asia/Qyzylorda",
                "revision": sources[0]["snapshot_revision"] if sources else 0,
                "sources": [
                    {
                        "id": row["id"],
                        "platform": row["platform"],
                        "channels": json.loads(row["channels"]),
                        "enabled": row["enabled"],
                    }
                    for row in sources[:100]
                ],
                "sources_truncated": len(sources) > 100,
            }

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/settings/source")
async def source_toggle(source_id: UUID, body: MiniSourceToggle):
    def work():
        from app.db import changed, revision
        from app.limits import paired
        from app.telegram_navigation import access

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            current = revision(c, user)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            if current != body.expected_revision:
                raise HTTPException(409, "Sources changed; refresh settings")
            target = c.execute(
                "SELECT enabled FROM source_options WHERE source_id=? AND user_id=?",
                (str(body.target_source_id), user),
            ).fetchone()
            if not target:
                raise HTTPException(404, "Source not found")
            if bool(target["enabled"]) != body.enabled:
                if not body.enabled:
                    from app.telegram_business_binding import revoke_for_source

                    revoke_for_source(c, user, str(body.target_source_id))
                c.execute(
                    "UPDATE source_options SET enabled=? WHERE source_id=? AND user_id=?",
                    (int(body.enabled), str(body.target_source_id), user),
                )
                c.execute(
                    "DELETE FROM link_codes WHERE user_id=? AND platform=?",
                    (user, str(body.target_source_id)),
                )
                current = changed(c, user, "source.updated", str(body.target_source_id))
            return {"enabled": body.enabled, "revision": current}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/settings/source-channels")
async def source_channels(source_id: UUID, body: MiniSourceChannels):
    def work():
        from app.db import changed, revision
        from app.limits import paired
        from app.telegram_navigation import access

        if any(
            not value.strip() or len(value) > 200 or value != value.strip()
            for value in body.channels
        ):
            raise HTTPException(422, "Invalid channel ID")
        channels = sorted(set(body.channels))
        target_id = str(body.target_source_id)
        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            current = revision(c, user)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            if current != body.expected_revision:
                raise HTTPException(409, "Sources changed; refresh settings")
            row = c.execute(
                "SELECT s.channels,o.agent_channels FROM sources s JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id WHERE s.id=? AND s.user_id=?",
                (target_id, user),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Source not found")
            if sorted(set(json.loads(row["channels"]))) != channels:
                agents = set(json.loads(row["agent_channels"])) & set(channels)
                binding = c.execute(
                    "SELECT owner_chat_id FROM telegram_business_bindings WHERE user_id=? AND source_id=? AND revoked=0",
                    (user, target_id),
                ).fetchone()
                if binding and binding["owner_chat_id"] not in agents:
                    from app.telegram_business_binding import revoke_for_source

                    revoke_for_source(c, user, target_id)
                c.execute(
                    "UPDATE sources SET channels=? WHERE id=? AND user_id=?",
                    (json.dumps(channels), target_id, user),
                )
                c.execute(
                    "UPDATE source_options SET agent_channels=? WHERE source_id=? AND user_id=?",
                    (json.dumps(sorted(agents)), target_id, user),
                )
                c.execute(
                    "DELETE FROM link_codes WHERE user_id=? AND platform=?", (user, target_id)
                )
                current = changed(c, user, "source.updated", target_id)
            return {"revision": current}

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


@router.post("/mini/{source_id}/settings/study-consent")
async def study_consent(source_id: UUID, body: ConsentAction):
    def work():
        from app.db import changed, revision
        from app.limits import paired
        from app.telegram_navigation import access

        if body.enabled and not body.confirms_data_processing:
            raise HTTPException(422, "Explicit consent is required")
        with db(write=True) as c:
            source = str(source_id)
            user, channel = authenticate(c, source, body.init_data)
            revision(c, user)
            if not access(c, user, source, channel):
                raise HTTPException(403, "Telegram chat is not linked")
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            if body.enabled:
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
                    raise HTTPException(403, {"code": "CLOUD_PROFILE_REQUIRED"})
                c.execute(
                    "INSERT INTO cloud_grants VALUES(?,?,?,?) ON CONFLICT(user_id,provider,purpose) DO UPDATE SET expires_at=excluded.expires_at",
                    (user, "groq", "study", time.time() + 3600),
                )
                changed(c, user, "privacy.cloud-granted")
            else:
                c.execute(
                    "DELETE FROM cloud_grants WHERE user_id=? AND provider='groq' AND purpose='study'",
                    (user,),
                )
                changed(c, user, "privacy.cloud-revoked")
            return {"enabled": body.enabled}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/settings/voice-consent")
async def voice_consent(source_id: UUID, body: ConsentAction):
    def work():
        from app.db import changed, revision
        from app.limits import paired
        from app.telegram_navigation import access

        if body.enabled and not body.confirms_data_processing:
            raise HTTPException(422, "Explicit consent is required")
        with db(write=True) as c:
            source = str(source_id)
            user, channel = authenticate(c, source, body.init_data)
            revision(c, user)
            if not access(c, user, source, channel):
                raise HTTPException(403, "Telegram chat is not linked")
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            if body.enabled:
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
                    raise HTTPException(403, {"code": "CLOUD_PROFILE_REQUIRED"})
                c.execute(
                    "INSERT INTO cloud_grants VALUES(?,?,?,?) ON CONFLICT(user_id,provider,purpose) DO UPDATE SET expires_at=excluded.expires_at",
                    (user, "groq", "voice_stt", time.time() + 3600),
                )
                changed(c, user, "privacy.cloud-granted")
            else:
                c.execute(
                    "DELETE FROM cloud_grants WHERE user_id=? AND provider=? AND purpose=?",
                    (user, "groq", "voice_stt"),
                )
                changed(c, user, "privacy.cloud-revoked")
        return {"enabled": body.enabled}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/settings/web-search-consent")
async def web_search_consent(source_id: UUID, body: ConsentAction):
    def work():
        from app.db import revision
        from app.limits import paired
        from app.telegram_navigation import access
        from app.web_search import SearchConsent, consent_locked

        with db(write=True) as c:
            source = str(source_id)
            user, channel = authenticate(c, source, body.init_data)
            revision(c, user)
            if not access(c, user, source, channel):
                raise HTTPException(403, "Telegram chat is not linked")
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            return consent_locked(
                c,
                user,
                SearchConsent(
                    enabled=body.enabled, confirms_data_processing=body.confirms_data_processing
                ),
            )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/settings/page-read-consent")
async def page_read_consent(source_id: UUID, body: ConsentAction):
    def work():
        from app.db import revision
        from app.limits import paired
        from app.telegram_navigation import access
        from app.web_search import SearchConsent, consent_locked

        with db(write=True) as c:
            source = str(source_id)
            user, channel = authenticate(c, source, body.init_data)
            revision(c, user)
            if not access(c, user, source, channel):
                raise HTTPException(403, "Telegram chat is not linked")
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            return consent_locked(
                c,
                user,
                SearchConsent(
                    enabled=body.enabled, confirms_data_processing=body.confirms_data_processing
                ),
                provider="web",
                purpose="page_read",
            )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/settings/youtube-metadata-consent")
async def youtube_metadata_consent(source_id: UUID, body: ConsentAction):
    def work():
        from app.db import revision
        from app.limits import paired
        from app.telegram_navigation import access
        from app.web_search import SearchConsent, consent_locked

        with db(write=True) as c:
            source = str(source_id)
            user, channel = authenticate(c, source, body.init_data)
            revision(c, user)
            if not access(c, user, source, channel):
                raise HTTPException(403, "Telegram chat is not linked")
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            return consent_locked(
                c,
                user,
                SearchConsent(
                    enabled=body.enabled, confirms_data_processing=body.confirms_data_processing
                ),
                provider="youtube",
                purpose="youtube_metadata",
            )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/settings/voice-reply")
async def mini_voice_reply_settings(source_id: UUID, body: MiniVoiceReplySettings):
    def work():
        from app.db import revision
        from app.limits import paired
        from app.telegram_navigation import access
        from app.telegram_voice_settings import save_locked

        with db(write=True) as c:
            source = str(source_id)
            user, channel = authenticate(c, source, body.init_data)
            revision(c, user)
            if not access(c, user, source, channel):
                raise HTTPException(403, "Telegram chat is not linked")
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            return save_locked(c, user, source, body)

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


@router.post("/mini/{source_id}/telegram-business")
async def mini_telegram_business(source_id: UUID, body: RequestData):
    def work():
        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            row = c.execute(
                "SELECT * FROM telegram_business_bindings WHERE user_id=? AND source_id=?",
                (user, str(source_id)),
            ).fetchone()
            if not row:
                return {
                    "configured": False,
                    "status": "not_configured",
                    "version": 0,
                    "rules": [],
                    "owner_chat_id": "",
                    "chat_ingestion_enabled": False,
                    "provider_chat_access_verified": False,
                }
            rules = []
            if not row["revoked"] and row["rules_cipher"]:
                try:
                    rules = json.loads(decrypt(row["rules_cipher"]))
                except Exception:
                    rules = []
            return {
                "configured": True,
                "status": "revoked" if row["revoked"] else "configured_not_monitoring",
                "version": row["version"],
                "rules": rules,
                "owner_chat_id": row["owner_chat_id"] if not row["revoked"] else "",
                "chat_ingestion_enabled": False,
                "provider_chat_access_verified": False,
                "review_available": os.getenv("KNOWLY_TELEGRAM_BUSINESS_PREVIEW") == "1"
                and not row["revoked"],
                "consent_preview_available": os.getenv("KNOWLY_TELEGRAM_BUSINESS_CONSENT_PREVIEW")
                == "1"
                and not row["revoked"],
            }

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/telegram-business/collection-consent")
async def mini_business_consent_state(source_id: UUID, body: RequestData):
    from app.api_telegram_business import _binding, require_consent_preview

    require_consent_preview()

    def work():
        from app.telegram_business_consent import state

        with db(read_only=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            binding = _binding(c, user, str(source_id))
            if binding["revoked"] or binding["owner_chat_id"] != channel:
                raise HTTPException(403, "Business connection unavailable")
            return state(c, user, str(source_id))

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/telegram-business/collection-consent/grant")
async def mini_business_consent_grant(source_id: UUID, body: MiniBusinessConsent):
    from app.api_telegram_business import require_consent_preview

    require_consent_preview()

    def work():
        from app.db import revision
        from app.telegram_business_consent import grant

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            revision(c, user)
            return grant(
                c,
                user,
                str(source_id),
                body.expected_binding_version,
                body.expected_version,
                body.duration_hours,
                body.retention_hours,
                channel,
            )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/telegram-business/collection-consent/revoke")
async def mini_business_consent_revoke(source_id: UUID, body: MiniBusinessConsentRevoke):
    from app.api_telegram_business import require_consent_preview

    require_consent_preview()

    def work():
        from app.db import revision
        from app.telegram_business_consent import revoke

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            revision(c, user)
            return revoke(c, user, str(source_id), body.expected_version, channel)

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/telegram-business/inbox")
async def mini_telegram_business_inbox(source_id: UUID, body: RequestData):
    if os.getenv("KNOWLY_TELEGRAM_BUSINESS_PREVIEW") != "1":
        raise HTTPException(404, "Telegram Business preview disabled")

    def work():
        from app.db import revision
        from app.telegram_business_inbox import context, inbox

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            revision(c, user)
            version, connection, topics = context(c, user, str(source_id), channel)
            result = inbox(c, user, str(source_id), connection, topics, body.page)
            return {**result, "version": version}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/telegram-business/message")
async def mini_telegram_business_message(source_id: UUID, body: MiniBusinessMessage):
    if os.getenv("KNOWLY_TELEGRAM_BUSINESS_PREVIEW") != "1":
        raise HTTPException(404, "Telegram Business preview disabled")

    def work():
        from app.db import revision
        from app.telegram_business_inbox import context, preview

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            revision(c, user)
            _, connection, topics = context(c, user, str(source_id), channel, body.expected_version)
            return preview(c, user, str(source_id), connection, topics, str(body.message_id))

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/telegram-business/rules")
async def mini_telegram_business_rules(source_id: UUID, body: MiniBusinessRules):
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

    def work():
        from app.db import changed, revision

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            revision(c, user)
            row = c.execute(
                "SELECT * FROM telegram_business_bindings WHERE user_id=? AND source_id=?",
                (user, str(source_id)),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Business connection is not configured")
            if row["revoked"] or row["version"] != body.expected_version:
                raise HTTPException(409, "Business settings changed or were revoked")
            secret_row = c.execute(
                "SELECT ciphertext FROM source_secrets WHERE source_id=? AND user_id=?",
                (str(source_id), user),
            ).fetchone()
            if (
                not secret_row
                or row["source_secret_hash"]
                != hashlib.sha256(secret_row["ciphertext"].encode()).hexdigest()
            ):
                raise HTTPException(409, "Business binding requires re-verification")
            rules = [rule.model_dump() for rule in body.rules]
            new_version = row["version"] + 1
            from app.telegram_business_binding import retire_business_messages

            retire_business_messages(c, user, str(source_id))
            c.execute(
                "UPDATE telegram_business_bindings SET rules_cipher=?,version=?,updated_at=? WHERE user_id=? AND source_id=?",
                (
                    encrypt(json.dumps(rules, ensure_ascii=False)),
                    new_version,
                    time.time(),
                    user,
                    str(source_id),
                ),
            )
            changed(c, user, "telegram_business.rules", str(source_id))
            return {
                "configured": True,
                "status": "configured_not_monitoring",
                "version": new_version,
                "rules": rules,
                "owner_chat_id": row["owner_chat_id"],
                "chat_ingestion_enabled": False,
                "provider_chat_access_verified": False,
            }

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/telegram-business/revoke")
async def mini_telegram_business_revoke(source_id: UUID, body: MiniBusinessRevoke):
    def work():
        from app.db import changed, revision

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            revision(c, user)
            row = c.execute(
                "SELECT * FROM telegram_business_bindings WHERE user_id=? AND source_id=?",
                (user, str(source_id)),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Business connection is not configured")
            if row["version"] != body.expected_version:
                raise HTTPException(409, "Business settings changed; refresh")
            new_version = row["version"] + 1
            if not row["revoked"]:
                from app.telegram_business_binding import revoke_for_source

                revoke_for_source(c, user, str(source_id))
                changed(c, user, "telegram_business.revoked", str(source_id))
            return {
                "configured": True,
                "status": "revoked",
                "version": new_version if not row["revoked"] else row["version"],
                "rules": [],
                "owner_chat_id": "",
                "chat_ingestion_enabled": False,
                "provider_chat_access_verified": False,
            }

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/integrations")
async def mini_integrations(source_id: UUID, body: MiniIntegrations):
    def work():
        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            from app.auth_hub import list_user_integrations

            items = list_user_integrations(c, user)
            return {"integrations": items}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/integrations/start")
async def mini_integration_start(source_id: UUID, body: MiniIntegrationStart):
    def work():
        with db(write=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            from app.auth_hub import start_oauth_flow

            result = start_oauth_flow(
                c, user_id=user, provider=body.provider, redirect_uri=body.redirect_uri
            )
            return result

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/integrations/disconnect")
async def mini_integration_disconnect(source_id: UUID, body: MiniIntegrationDisconnect):
    def work():
        with db(write=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            from app.auth_hub import disconnect_user_integration

            result = disconnect_user_integration(c, user_id=user, provider=body.provider)
            return result

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/chats")
async def mini_chats_list(source_id: UUID, body: RequestData):
    def work():
        from app.chat_access_control import (
            CHAT_MODES,
            MODE_BADGES,
            REPLY_SCOPES,
            list_chat_permissions,
        )

        with db(read_only=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            from app.telegram_navigation import access

            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            chats = list_chat_permissions(user, c=c)
        return {
            "chats": chats,
            "modes": list(CHAT_MODES),
            "reply_scopes": list(REPLY_SCOPES),
            "badges": MODE_BADGES,
        }

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/chats/permission")
async def mini_chats_update_permission(source_id: UUID, body: MiniChatPermissionUpdate):
    def work():
        from app.chat_access_control import set_chat_permission
        from app.db import revision
        from app.limits import paired
        from app.telegram_navigation import access

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            revision(c, user)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            chat = set_chat_permission(
                user,
                body.chat_id,
                chat_mode=body.chat_mode,
                reply_scope=body.reply_scope,
                max_replies_per_hour=body.max_replies_per_hour,
                allow_public_notes=body.allow_public_notes,
                chat_title=body.chat_title,
                platform=body.platform,
                source_id=str(source_id),
                owner_chat_id=channel,
                c=c,
            )
            return {"chat": chat}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/chats/drafts")
async def mini_chats_drafts(source_id: UUID, body: MiniChatDraftsRequest):
    def work():
        from app.chat_access_control import list_reply_drafts
        from app.telegram_navigation import access

        with db(read_only=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            drafts = list_reply_drafts(user, status=body.status, chat_id=body.chat_id, c=c)
        return {"drafts": drafts}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/chats/draft/approve")
async def mini_chats_draft_approve(source_id: UUID, body: MiniChatDraftApprove):
    def work():
        from app.chat_access_control import approve_reply_draft
        from app.db import revision
        from app.limits import paired
        from app.telegram_navigation import access

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            revision(c, user)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            sent = approve_reply_draft(user, body.draft_id, edited_text=body.edited_text, c=c)
            if not sent:
                raise HTTPException(
                    404, "Draft not found, already closed, or chat access is currently off"
                )
            return {"draft": sent, "approved": True}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/chats/draft/reject")
async def mini_chats_draft_reject(source_id: UUID, body: MiniChatDraftReject):
    def work():
        from app.chat_access_control import reject_reply_draft
        from app.db import revision
        from app.limits import paired
        from app.telegram_navigation import access

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            revision(c, user)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            rejected = reject_reply_draft(user, body.draft_id, c=c)
            if not rejected:
                raise HTTPException(404, "Draft not found or already closed")
            return {"draft": rejected, "rejected": True}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/chats/public-notes")
async def mini_chats_public_notes_list(source_id: UUID, body: MiniChatPublicNotesList):
    def work():
        from app.chat_access_control import list_chat_public_notes
        from app.telegram_navigation import access

        with db(read_only=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            notes = list_chat_public_notes(
                user,
                chat_id=body.chat_id,
                platform=body.platform,
                include_global=body.include_global,
                c=c,
            )
            return {"notes": notes}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/chats/public-notes/add")
async def mini_chats_public_notes_add(source_id: UUID, body: MiniChatPublicNoteCreate):
    def work():
        from app.chat_access_control import add_chat_public_note
        from app.db import revision
        from app.limits import paired
        from app.telegram_navigation import access

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            revision(c, user)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            try:
                note = add_chat_public_note(
                    user,
                    body.title,
                    body.content,
                    chat_id=body.chat_id,
                    platform=body.platform,
                    document_id=body.document_id or "",
                    c=c,
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
            return {"note": note}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/chats/public-notes/delete")
async def mini_chats_public_notes_delete(source_id: UUID, body: MiniChatPublicNoteDelete):
    def work():
        from app.chat_access_control import delete_chat_public_note
        from app.db import revision
        from app.limits import paired
        from app.telegram_navigation import access

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            revision(c, user)
            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            paired(c, "mini_write", user, 120, 1200, seconds=60)
            deleted = delete_chat_public_note(user, body.note_id, c=c)
            if not deleted:
                raise HTTPException(404, "Public note not found")
            return {"deleted": True, "note_id": body.note_id}

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/onboarding/byob")
async def mini_byob_onboarding_status(source_id: UUID, body: RequestData):
    def work():
        from app.byob_onboarding import build_byob_onboarding_status

        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            return build_byob_onboarding_status(c, user, str(source_id))

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/onboarding/byob/credentials")
async def mini_byob_save_credentials(source_id: UUID, body: MiniByobCredentials):
    def work():
        from app.byob_onboarding import save_byob_credentials
        from app.limits import paired

        with db(write=True) as c:
            user, channel = authenticate(c, str(source_id), body.init_data)
            from app.telegram_navigation import access

            if not access(c, user, str(source_id), channel):
                raise HTTPException(403, "Telegram chat is not linked")
            paired(c, "mini_write", user, 30, 300, seconds=60)
            return save_byob_credentials(
                c,
                user,
                str(source_id),
                body.bot_token,
                webhook_secret=body.webhook_secret,
            )

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/onboarding/byob/verify")
async def mini_byob_verify_webhook(source_id: UUID, body: RequestData):
    def _auth():
        with db(read_only=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            return user

    user = await run(_auth)
    from app.byob_onboarding import verify_byob_webhook

    result = await verify_byob_webhook(user, str(source_id))
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


@router.post("/mini/{source_id}/onboarding/byob/link-code")
async def mini_byob_link_code(source_id: UUID, body: RequestData):
    def work():
        from app.db import revision
        from app.limits import paired
        from app.service import source_owned

        with db(write=True) as c:
            user, _ = authenticate(c, str(source_id), body.init_data)
            revision(c, user)
            paired(c, "mini_write", user, 30, 300, seconds=60)
            source = source_owned(c, user, str(source_id))
            options = c.execute(
                "SELECT enabled FROM source_options WHERE source_id=? AND user_id=?",
                (str(source_id), user),
            ).fetchone()
            if not options or not options["enabled"]:
                raise HTTPException(409, "Enable this source before creating a link code")
            code = secrets.token_urlsafe(24)
            c.execute(
                "DELETE FROM link_codes WHERE user_id=? AND platform=?", (user, str(source_id))
            )
            c.execute(
                "INSERT INTO link_codes VALUES(?,?,?,?)",
                (
                    hashlib.sha256(code.encode()).hexdigest(),
                    user,
                    str(source_id),
                    time.time() + 600,
                ),
            )
            return {
                "code": code,
                "expires_in_seconds": 600,
                "command": ("/start " if source["platform"] == "telegram" else "/link ") + code,
            }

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
