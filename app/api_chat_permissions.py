"""REST API endpoints for per-chat access permissions and `Draft & Approve` reply drafts."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field

from app.blocking import run
from app.chat_access_control import (
    CHAT_MODES,
    MODE_BADGES,
    REPLY_SCOPES,
    add_chat_public_note,
    approve_reply_draft,
    delete_chat_public_note,
    get_chat_permission,
    list_chat_permissions,
    list_chat_public_notes,
    list_reply_drafts,
    reject_reply_draft,
    set_chat_permission,
)
from app.db import db
from app.models import Model
from app.privacy import active
from app.security import owner

router = APIRouter(prefix="/api/chats", tags=["chats"])


class ChatPermissionUpdate(Model):
    chat_mode: Literal["off", "read_only", "draft_approve", "auto_reply"]
    reply_scope: Literal["schedule_and_tasks", "study_qa", "all_chat_context"] | None = None
    max_replies_per_hour: int | None = Field(default=None, ge=0, le=60)
    allow_public_notes: bool | None = None
    chat_title: str | None = Field(default=None, max_length=200)
    chat_type: str | None = Field(default=None, max_length=32)
    platform: Literal["telegram", "whatsapp", "ms_teams"] = "telegram"
    source_id: str | None = Field(default=None, max_length=128)
    owner_chat_id: str | None = Field(default=None, max_length=64)


class DraftApproveRequest(Model):
    edited_text: str | None = Field(default=None, min_length=1, max_length=4000)


class ChatPublicNoteCreate(Model):
    title: str = Field(min_length=1, max_length=160)
    content: str = Field(min_length=1, max_length=4000)
    platform: Literal["telegram", "whatsapp", "ms_teams"] = "telegram"
    scope: Literal["chat", "global"] = "chat"
    document_id: str | None = Field(default=None, max_length=128)


@router.get("")
async def list_chats(
    platform: Literal["telegram", "whatsapp", "ms_teams"] | None = Query(default=None),
    user: str = Depends(owner),
):
    """Lists discovered/configured chats and their current access modes for the owner."""

    def work():
        with db(read_only=True) as c:
            active(c, user)
            chats = list_chat_permissions(user, platform=platform, c=c)
        return {
            "chats": chats,
            "modes": list(CHAT_MODES),
            "reply_scopes": list(REPLY_SCOPES),
            "badges": MODE_BADGES,
        }

    return await run(work)


@router.get("/drafts")
async def list_drafts(
    status: Literal["pending", "editing", "sent", "rejected", "blocked"] | None = Query(
        default=None
    ),
    chat_id: str | None = Query(default=None, max_length=128),
    user: str = Depends(owner),
):
    """Lists chat reply drafts (`Draft & Approve` cards and `Auto-Reply` audit records)."""

    def work():
        with db(read_only=True) as c:
            active(c, user)
            return {"drafts": list_reply_drafts(user, status=status, chat_id=chat_id, c=c)}

    return await run(work)


@router.post("/drafts/{draft_id}/approve")
async def approve_draft(
    draft_id: str,
    body: DraftApproveRequest | None = None,
    user: str = Depends(owner),
):
    """Approves (and optionally edits) a pending `Draft & Approve` chat reply draft."""

    def work():
        with db(write=True) as c:
            active(c, user)
            sent = approve_reply_draft(
                user,
                draft_id,
                edited_text=body.edited_text if body else None,
                c=c,
            )
        if not sent:
            raise HTTPException(
                404, "Draft not found, already closed, or chat access is currently off"
            )
        return {"draft": sent, "approved": True}

    return await run(work)


@router.post("/drafts/{draft_id}/reject")
async def reject_draft(draft_id: str, user: str = Depends(owner)):
    """Rejects and cancels a pending `Draft & Approve` chat reply draft."""

    def work():
        with db(write=True) as c:
            active(c, user)
            rejected = reject_reply_draft(user, draft_id, c=c)
        if not rejected:
            raise HTTPException(404, "Draft not found or already closed")
        return {"draft": rejected, "rejected": True}

    return await run(work)


@router.get("/{chat_id}")
async def get_chat(
    chat_id: str,
    platform: Literal["telegram", "whatsapp", "ms_teams"] = Query(default="telegram"),
    user: str = Depends(owner),
):
    """Returns permission details and safety settings for a single chat."""

    def work():
        with db(read_only=True) as c:
            active(c, user)
            chat = get_chat_permission(user, chat_id, platform=platform, c=c)
        if not chat:
            raise HTTPException(404, "Chat permission not found")
        return {"chat": chat}

    return await run(work)


@router.put("/{chat_id}/permission")
async def update_chat_permission(
    chat_id: str,
    body: ChatPermissionUpdate,
    user: str = Depends(owner),
):
    """Sets or updates `chat_mode` (`off`/`read_only`/`draft_approve`/`auto_reply`) and safeguards."""

    def work():
        with db(write=True) as c:
            active(c, user)
            chat = set_chat_permission(
                user,
                chat_id,
                chat_mode=body.chat_mode,
                reply_scope=body.reply_scope,
                max_replies_per_hour=body.max_replies_per_hour,
                allow_public_notes=body.allow_public_notes,
                chat_title=body.chat_title,
                chat_type=body.chat_type,
                platform=body.platform,
                source_id=body.source_id,
                owner_chat_id=body.owner_chat_id,
                c=c,
            )
        return {"chat": chat}

    return await run(work)


@router.get("/{chat_id}/public-notes")
async def get_public_notes(
    chat_id: str,
    platform: Literal["telegram", "whatsapp", "ms_teams"] = Query(default="telegram"),
    include_global: bool = Query(default=True),
    user: str = Depends(owner),
):
    """Lists explicitly enabled public class notes available for `chat_id`."""

    def work():
        with db(read_only=True) as c:
            active(c, user)
            chat = get_chat_permission(user, chat_id, platform=platform, c=c)
            notes = list_chat_public_notes(
                user, chat_id=chat_id, platform=platform, include_global=include_global, c=c
            )
        return {
            "notes": notes,
            "allow_public_notes": bool(chat and chat.get("allow_public_notes")),
        }

    return await run(work)


@router.post("/{chat_id}/public-notes")
async def create_public_note(
    chat_id: str,
    body: ChatPublicNoteCreate,
    user: str = Depends(owner),
):
    """Adds a public reference note bound to `chat_id` (or global) for isolated chat replies."""

    def work():
        with db(write=True) as c:
            active(c, user)
            try:
                note = add_chat_public_note(
                    user,
                    body.title,
                    body.content,
                    chat_id="" if body.scope == "global" else chat_id,
                    platform=body.platform,
                    document_id=body.document_id or "",
                    c=c,
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
        return {"note": note}

    return await run(work)


@router.delete("/{chat_id}/public-notes/{note_id}")
async def remove_public_note(
    chat_id: str,
    note_id: str,
    user: str = Depends(owner),
):
    """Deletes a public class note and records an origin tombstone."""

    def work():
        with db(write=True) as c:
            active(c, user)
            deleted = delete_chat_public_note(user, note_id, c=c)
        if not deleted:
            raise HTTPException(404, "Public note not found")
        return {"deleted": True, "note_id": note_id, "chat_id": chat_id}

    return await run(work)
