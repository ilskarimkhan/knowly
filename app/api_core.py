import hashlib
import json
import os
import secrets
import time
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import Field, field_validator

from app import connectors
from app.agent import apply_proposal, chat, edit_proposal, proposal_view
from app.blocking import run
from app.db import changed, db, revision
from app.models import Chat, Message, Model, Source, Task
from app.page_reader import PageRequest
from app.security import encrypt, owner
from app.service import add_task, ingest_message, set_status, source_owned
from app.tasks import TaskCorrection
from app.web_search import SearchRequest
from app.youtube_metadata import VideoRequest

router = APIRouter()


class ErasureConfirmation(Model):
    confirmation: Literal["DELETE MY KNOWLY DATA"]


@router.post("/api/privacy/erase", status_code=202)
async def erase_data(body: ErasureConfirmation, user=Depends(owner)):
    def work():
        from app.privacy import request_erasure

        with db(write=True) as c:
            return request_erasure(c, user)

    if os.getenv("KNOWLY_NODE_ROLE") == "device":
        from app.api_personal import manager
        from app.runtime import mode

        async with manager.lock:
            allow_network = await run(mode, user) != "local"
            result = await run(work)
            session = manager.detach_locked(user)
        try:
            result["personal_session"] = await manager.finish_disconnect(
                user, session, allow_network=allow_network
            )
        except HTTPException:
            result["personal_session"] = {"local_removed": False, "provider_revoked": False}
        return result
    return await run(work)


@router.get("/api/privacy/erasure")
async def erasure_status(user=Depends(owner)):
    def work():
        with db() as c:
            row = c.execute(
                "SELECT status,requested_at,completed_at FROM account_erasure WHERE user_id=?",
                (user,),
            ).fetchone()
            return dict(row) if row else {"status": "not_requested"}

    return await run(work)


@router.get("/api/usage")
async def usage(user=Depends(owner)):
    def work():
        with db() as c:
            rows = c.execute(
                "SELECT substr(started_at,1,10) AS day,provider,model,count(*) AS requests,sum(reserved_tokens) AS reserved_tokens,sum(input_tokens) AS input_tokens,sum(output_tokens) AS output_tokens,sum(cost_usd) AS estimated_cost_usd FROM ai_usage WHERE user_id=? GROUP BY substr(started_at,1,10),provider,model ORDER BY day DESC LIMIT 60",
                (user,),
            ).fetchall()
            return {"usage": [dict(r) for r in rows], "cost_is_estimate": True}

    return await run(work)


@router.get("/api/capabilities")
async def capabilities(user=Depends(owner)):
    from app.runtime import mode, node_role
    from app.sync import PROTOCOL

    return {
        "mode": await run(mode, user),
        "node_role": node_role(),
        "local_inference": ["ollama", "llamacpp"],
        "offline": ["documents", "planner", "preview", "search", "agent_with_installed_model"],
        "sync_protocol": PROTOCOL,
        "database": "postgresql"
        if node_role() == "server" and os.getenv("DATABASE_URL")
        else "sqlite",
        "auth": os.getenv("KNOWLY_AUTH_MODE", "local"),
        "ai": {
            p: bool(os.getenv(k) and os.getenv(m))
            for p, k, m in [
                ("groq", "GROQ_API_KEY", "GROQ_MODEL"),
                ("gemini", "GEMINI_API_KEY", "GEMINI_MODEL"),
            ]
        },
        "storage": "local" if node_role() == "device" else os.getenv("KNOWLY_STORAGE", "local"),
        "preview": {
            "docx": True,
            "pptx": True,
            "fullscreen_data": True,
            "pixel_perfect_office": False,
        },
        "voice_tutor": True,
        "socratic_tutor": True,
        "news_crawler": False,
        "curated_news_feed": True,
    }


@router.post("/api/sources", status_code=201)
async def create_source(body: Source, user=Depends(owner)):
    def work():
        if body.agent_channels:
            raise HTTPException(422, "Bind private agent chats with a one-time link code")
        ident = str(uuid4())
        with db(write=True) as c:
            revision(c, user)
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (ident, user, body.platform, json.dumps(sorted(set(body.allowed_channels)))),
            )
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (ident, user, "[]"))
        return {"id": ident, "status": "configured", **body.model_dump()}

    return await run(work)


@router.get("/api/sources")
async def sources(user=Depends(owner)):
    def work():
        with db() as c:
            rows = c.execute(
                "SELECT s.*,o.agent_channels,o.enabled FROM sources s JOIN source_options o ON o.source_id=s.id WHERE s.user_id=?",
                (user,),
            ).fetchall()
        return [
            {
                **dict(s),
                "channels": json.loads(s["channels"]),
                "agent_channels": json.loads(s["agent_channels"]),
            }
            for s in rows
        ]

    return await run(work)


@router.get("/api/sources/{source_id}")
async def get_source(source_id: str, user=Depends(owner)):
    def work():
        with db(read_only=True) as c:
            source = source_owned(c, user, source_id)
            options = c.execute(
                "SELECT agent_channels, enabled FROM source_options WHERE source_id=? AND user_id=?",
                (source_id, user),
            ).fetchone()
            secrets = c.execute(
                "SELECT 1 FROM source_secrets WHERE source_id=? AND user_id=?",
                (source_id, user),
            ).fetchone()
        return {
            "id": source["id"],
            "platform": source["platform"],
            "channels": json.loads(source["channels"]),
            "agent_channels": json.loads(options["agent_channels"]) if options else [],
            "enabled": bool(options["enabled"]) if options else True,
            "credentials_configured": bool(secrets),
        }

    return await run(work)


@router.get("/api/sources/{source_id}/status")
async def get_source_status(source_id: str, user=Depends(owner)):
    def work():
        with db(read_only=True) as c:
            source = source_owned(c, user, source_id)
            options = c.execute(
                "SELECT agent_channels, enabled FROM source_options WHERE source_id=? AND user_id=?",
                (source_id, user),
            ).fetchone()
            secrets = c.execute(
                "SELECT 1 FROM source_secrets WHERE source_id=? AND user_id=?",
                (source_id, user),
            ).fetchone()
        enabled = bool(options["enabled"]) if options else True
        has_credentials = bool(secrets)
        channels = json.loads(source["channels"])
        agent_channels = json.loads(options["agent_channels"]) if options else []

        if not enabled:
            status = "disabled"
        elif not has_credentials:
            status = "credentials_missing"
        else:
            status = "ready"

        return {
            "id": source["id"],
            "platform": source["platform"],
            "enabled": enabled,
            "status": status,
            "credentials_configured": has_credentials,
            "allowed_channels": channels,
            "agent_channels": agent_channels,
            "channels_count": len(channels),
            "agent_channels_count": len(agent_channels),
            "webhook_path": f"/hooks/{source['platform']}/{source['id']}",
            "qr_policy": {
                "personal_qr_connected_to_ai": False,
                "notice": "Personal QR sessions are local preview only and strictly never connected to server AI or cloud processors",
            },
            "isolation": {
                "tenant_and_account_bound": True,
                "unauthorized_channels_policy": "discarded",
                "replay_protection": "idempotent_event_deduplication",
                "signature_verification": "enforced_timing_safe",
            },
        }

    return await run(work)


@router.get("/api/sources/{source_id}/onboarding")
async def get_source_onboarding(source_id: str, user=Depends(owner)):
    """Returns guided BYOB onboarding steps and real diagnostics for a source."""

    def work():
        from app.byob_onboarding import build_byob_onboarding_status

        with db(read_only=True) as c:
            return build_byob_onboarding_status(c, user, source_id)

    return await run(work)


@router.post("/api/sources/{source_id}/verify-webhook")
async def verify_source_webhook(source_id: str, user=Depends(owner)):
    """Verifies bot token format and webhook readiness (live or offline diagnostic)."""
    from app.byob_onboarding import verify_byob_webhook

    return await verify_byob_webhook(user, source_id)


class SourceUpdate(Model):
    allowed_channels: list[str] = Field(max_length=100)
    enabled: bool = True


@router.put("/api/sources/{source_id}")
async def update_source(source_id: str, body: SourceUpdate, user=Depends(owner)):
    def work():
        with db(write=True) as c:
            revision(c, user)
            source_owned(c, user, source_id)
            options = c.execute(
                "SELECT agent_channels FROM source_options WHERE source_id=? AND user_id=?",
                (source_id, user),
            ).fetchone()
            agents = set(json.loads(options["agent_channels"])) if options else set()
            binding = c.execute(
                "SELECT owner_chat_id FROM telegram_business_bindings WHERE user_id=? AND source_id=? AND revoked=0",
                (user, source_id),
            ).fetchone()
            if binding and (
                not body.enabled
                or binding["owner_chat_id"] not in set(body.allowed_channels) & agents
            ):
                from app.telegram_business_binding import revoke_for_source

                revoke_for_source(c, user, source_id)
            c.execute(
                "UPDATE sources SET channels=? WHERE id=? AND user_id=?",
                (json.dumps(sorted(set(body.allowed_channels))), source_id, user),
            )
            c.execute(
                "UPDATE source_options SET enabled=?,agent_channels=? WHERE source_id=? AND user_id=?",
                (
                    int(body.enabled),
                    json.dumps(sorted(agents & set(body.allowed_channels))),
                    source_id,
                    user,
                ),
            )
            c.execute("DELETE FROM link_codes WHERE user_id=? AND platform=?", (user, source_id))
            changed(c, user, "source.updated", source_id)
        return {"status": "updated"}

    return await run(work)


class Credentials(Model):
    bot_token: str | None = None
    webhook_secret: str | None = Field(
        default=None, min_length=32, max_length=200, pattern=r"^[A-Za-z0-9_-]+$"
    )
    access_token: str | None = None
    phone_number_id: str | None = None
    app_secret: str | None = None
    verify_token: str | None = Field(default=None, min_length=32)
    tenant_id: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    client_state: str | None = Field(default=None, min_length=32)


@router.put("/api/sources/{source_id}/credentials")
async def credentials(source_id: str, body: Credentials, user=Depends(owner)):
    def work():
        with db(write=True) as c:
            revision(c, user)
            source = source_owned(c, user, source_id)
            required = {
                "telegram": ["bot_token", "webhook_secret"],
                "whatsapp": ["access_token", "phone_number_id", "app_secret", "verify_token"],
                "ms_teams": ["tenant_id", "client_id", "client_secret", "client_state"],
            }[source["platform"]]
            data = body.model_dump(exclude_none=True)
            if any(not data.get(k) for k in required):
                raise HTTPException(422, "Required fields: " + ", ".join(required))
            if source["platform"] == "telegram" and "bot_token" in data:
                data["bot_token"] = connectors.validate_telegram_bot_token(data["bot_token"])
            ciphertext = encrypt(json.dumps(data))
            from app.telegram_business_binding import revoke_for_source

            revoked = revoke_for_source(c, user, source_id)
            c.execute(
                "INSERT INTO source_secrets VALUES(?,?,?) ON CONFLICT(source_id) DO UPDATE SET ciphertext=excluded.ciphertext",
                (source_id, user, ciphertext),
            )
            if revoked:
                changed(c, user, "telegram_business.revoked", source_id)
        return {"status": "stored"}

    return await run(work)


@router.post("/api/sources/{source_id}/register")
async def register_source(source_id: str, user=Depends(owner)):
    def prepare():
        with db() as c:
            source = source_owned(c, user, source_id)
        return source, connectors.source_credentials(user, source_id)

    source, credentials = await run(prepare)
    return await connectors.register(source, credentials, os.getenv("KNOWLY_PUBLIC_BASE_URL", ""))


@router.post("/api/sources/{source_id}/subscriptions/{subscription_id}/renew")
async def renew(source_id: str, subscription_id: str, user=Depends(owner)):
    def prepare():
        with db() as c:
            source = source_owned(c, user, source_id)
            if source["platform"] != "ms_teams":
                raise HTTPException(422, "Teams source required")
            if not c.execute(
                "SELECT 1 FROM subscriptions WHERE id=? AND source_id=? AND user_id=?",
                (subscription_id, source_id, user),
            ).fetchone():
                raise HTTPException(404, "Subscription not found")
        return connectors.source_credentials(user, source_id)

    credentials = await run(prepare)
    # Caller supplies a subscription belonging to the configured Entra application.
    return await connectors.renew_teams(credentials, subscription_id)


@router.post("/api/sources/{source_id}/link-code")
async def link_code(source_id: str, user=Depends(owner)):
    def work():
        with db(write=True) as c:
            revision(c, user)
            source = source_owned(c, user, source_id)
            options = c.execute(
                "SELECT enabled FROM source_options WHERE source_id=? AND user_id=?",
                (source_id, user),
            ).fetchone()
            if not options or not options["enabled"]:
                raise HTTPException(409, "Enable this source before creating a link code")
            code = secrets.token_urlsafe(24)
            c.execute("DELETE FROM link_codes WHERE user_id=? AND platform=?", (user, source_id))
            c.execute(
                "INSERT INTO link_codes VALUES(?,?,?,?)",
                (hashlib.sha256(code.encode()).hexdigest(), user, source_id, time.time() + 600),
            )
        return {
            "code": code,
            "expires_in_seconds": 600,
            "command": ("/start " if source["platform"] == "telegram" else "/link ") + code,
        }

    return await run(work)


@router.post("/api/sources/{source_id}/messages")
async def ingest(source_id: str, body: Message, user=Depends(owner)):
    return await run(ingest_message, source_id, body, user)


@router.post("/api/tasks", status_code=201)
async def create_task(body: Task, user=Depends(owner)):
    def work():
        with db(write=True) as c:
            ident = add_task(c, user, body)
        return {"id": ident, **body.model_dump()}

    return await run(work)


@router.get("/api/tasks")
async def list_tasks(user=Depends(owner)):
    from app.study_progress import SELECT_FIELDS
    from app.study_progress_sync import require_known_progress

    def read():
        with db(read_only=True) as c:
            require_known_progress(c, user)
            rows = c.execute(
                "SELECT t.*,d.status,d.subject,d.confidence,"
                + SELECT_FIELDS
                + " FROM tasks t LEFT JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id WHERE t.user_id=? ORDER BY deadline LIMIT 500",
                (user,),
            ).fetchall()
        return [dict(r) for r in rows]

    return await run(read)


@router.delete("/api/tasks/{task_id}")
async def delete_task(task_id: str, user=Depends(owner)):
    def work():
        from app.service import owned_task
        from app.sync import apply_data

        with db(write=True) as c:
            owned_task(c, user, task_id)
            apply_data(c, user, "task", task_id, {}, True)
            changed(c, user, "resources.deleted", task_id)
            changed(c, user, "task.deleted", task_id)
        return {"status": "deleted"}

    return await run(work)


@router.get("/api/tasks/{task_id}")
async def task_detail(task_id: str, user=Depends(owner)):
    from app.tasks import view

    def read():
        with db() as c:
            return view(c, user, task_id)

    return await run(read)


@router.patch("/api/tasks/{task_id}")
async def correct_task(task_id: str, body: TaskCorrection, user=Depends(owner)):
    from app.tasks import correct

    def write():
        with db(write=True) as c:
            return correct(c, user, task_id, body)

    return await run(write)


class Status(Model):
    status: Literal["scheduled", "completed", "cancelled"]


@router.patch("/api/tasks/{task_id}/status")
async def task_status(task_id: str, body: Status, user=Depends(owner)):
    def work():
        with db(write=True) as c:
            set_status(c, user, task_id, body.status)
        return {"status": body.status}

    return await run(work)


@router.post("/api/agent/chat")
async def agent_chat(
    body: Chat,
    document_id: str | None = None,
    message_id: str | None = None,
    user=Depends(owner),
):
    return await chat(user, body, document_id=document_id, message_id=message_id)


@router.post("/api/agent/web-search")
async def agent_web_search(body: SearchRequest, user=Depends(owner)):
    from app.web_search import perform

    result = await perform(user, body)
    return JSONResponse(
        {key: value for key, value in result.items() if key not in ("guard", "context_origins")},
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/api/agent/read-page")
async def agent_read_page(body: PageRequest, user=Depends(owner)):
    from app.page_reader import perform

    result = await perform(user, body)
    return JSONResponse(
        {key: value for key, value in result.items() if key not in ("guard", "context_origins")},
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/api/agent/youtube-metadata")
async def youtube_video_metadata(body: VideoRequest, user=Depends(owner)):
    from app.youtube_metadata import perform

    return JSONResponse(await perform(user, body), headers={"Cache-Control": "private, no-store"})


class LiteralEvidenceRequest(Model):
    conversation_request_id: str = Field(min_length=1, max_length=200)
    chunk_id: str = Field(min_length=1, max_length=200)
    claim: str = Field(min_length=1, max_length=6000)
    quote: str = Field(min_length=1, max_length=1200)


@router.post("/api/agent/search-evidence/verify")
async def verify_search_evidence(body: LiteralEvidenceRequest, user=Depends(owner)):
    from app.evidence_check import verify

    def read():
        with db(read_only=True) as c:
            return verify(
                c, user, body.conversation_request_id, body.chunk_id, body.claim, body.quote
            )

    return JSONResponse(await run(read), headers={"Cache-Control": "private, no-store"})


class MessageDraft(Model):
    request_id: str = Field(min_length=1, max_length=200)
    source_id: str = Field(min_length=1, max_length=128)
    channel_id: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=4000)
    conversation_request_id: str | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("text", "channel_id", "request_id")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Value must not be blank")
        return value


class MessageConfirmation(Model):
    digest: str = Field(pattern="^[0-9a-f]{64}$")


@router.post("/api/agent/message-drafts", status_code=201)
async def create_message_draft(body: MessageDraft, user=Depends(owner)):
    from app.agent_message_tools import create

    return await run(create, user, body)


@router.get("/api/agent/message-drafts")
async def message_history(user=Depends(owner)):
    from app.agent_message_tools import history

    return await run(history, user)


@router.get("/api/agent/message-drafts/{draft_id}")
async def get_message_draft(draft_id: str, user=Depends(owner)):
    from app.agent_message_tools import view

    def read():
        with db(read_only=True) as c:
            return view(c, user, draft_id)

    return await run(read)


@router.get("/api/agent/message-drafts/{draft_id}/receipt")
async def message_draft_receipt(draft_id: str, user=Depends(owner)):
    from app.agent_message_tools import receipt

    def read():
        with db(read_only=True) as c:
            return receipt(c, user, draft_id)

    return JSONResponse(await run(read), headers={"Cache-Control": "private, no-store"})


@router.post("/api/agent/message-drafts/{draft_id}/confirm")
async def confirm_message_draft(draft_id: str, body: MessageConfirmation, user=Depends(owner)):
    from app.agent_message_tools import confirm

    return await run(confirm, user, draft_id, body.digest)


@router.post("/api/agent/message-drafts/{draft_id}/cancel")
async def cancel_message_draft(draft_id: str, user=Depends(owner)):
    from app.agent_message_tools import cancel

    return await run(cancel, user, draft_id)


@router.post("/api/plan/write-changes")
async def write_changes(body: Chat, user=Depends(owner)):
    return await chat(user, body)


@router.post("/api/agent/proposals/{proposal_id}/apply")
async def apply(proposal_id: str, user=Depends(owner)):
    return await run(apply_proposal, user, proposal_id)


class ProposalVersion(Model):
    expected_version: int = Field(ge=0)


class ProposalSelection(ProposalVersion):
    indices: list[Annotated[int, Field(strict=True, ge=0, le=7)]] = Field(
        min_length=1, max_length=8
    )
    review_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    review_tokens: dict[int, str] | None = None
    acknowledge_duplicates: bool = Field(default=False, strict=True)


@router.post("/api/agent/proposals/{proposal_id}/apply-selected")
async def apply_selected(proposal_id: str, body: ProposalSelection, user=Depends(owner)):
    return await run(
        apply_proposal,
        user,
        proposal_id,
        indices=body.indices,
        expected_version=body.expected_version,
        review_token=body.review_token,
        review_tokens=body.review_tokens,
        acknowledge_duplicates=body.acknowledge_duplicates,
    )


@router.post("/api/agent/proposals/{proposal_id}/actions/{index}/reject")
async def reject_action(proposal_id: str, index: int, body: ProposalVersion, user=Depends(owner)):
    from app.agent import discard_proposal_action

    return await run(discard_proposal_action, user, proposal_id, index, body.expected_version)


class TaskActionRequest(Model):
    kind: Literal["postpone", "complete", "restore", "cancel"]
    expected_revision: int = Field(ge=0)
    request_id: str = Field(min_length=1, max_length=200)
    not_before: str | None = Field(default=None, max_length=100)


class UndoTaskRequest(Model):
    expected_revision: int = Field(ge=0)


class StudySessionRequest(Model):
    minutes: Annotated[int, Field(strict=True, ge=1, le=480)]
    expected_revision: Annotated[int, Field(strict=True, ge=0)]
    request_id: str = Field(min_length=1, max_length=200)


class VoidStudySessionRequest(Model):
    expected_revision: Annotated[int, Field(strict=True, ge=0)]


@router.post("/api/tasks/{task_id}/study-sessions", status_code=201)
async def record_study_session(task_id: str, body: StudySessionRequest, user=Depends(owner)):
    from app.study_sessions import record

    def write():
        with db(write=True) as c:
            return record(c, user, task_id, body.minutes, body.expected_revision, body.request_id)

    return await run(write)


@router.get("/api/tasks/{task_id}/study-sessions")
async def study_session_history(
    task_id: str, page: int = Query(default=0, ge=0, le=100000), user=Depends(owner)
):
    from app.study_sessions import list_sessions

    def read():
        with db(read_only=True) as c:
            return list_sessions(c, user, task_id, page)

    return await run(read)


@router.post("/api/study-sessions/{session_id}/void")
async def void_study_session(session_id: str, body: VoidStudySessionRequest, user=Depends(owner)):
    from app.study_sessions import void

    def write():
        with db(write=True) as c:
            return void(c, user, session_id, body.expected_revision)

    return await run(write)


@router.post("/api/tasks/{task_id}/actions")
async def perform_task_action(task_id: str, body: TaskActionRequest, user=Depends(owner)):
    from app.task_actions import perform

    def write():
        with db(write=True) as c:
            return perform(
                c,
                user,
                task_id,
                body.kind,
                body.expected_revision,
                body.request_id,
                body.not_before,
            )

    return await run(write)


@router.post("/api/task-actions/{action_id}/undo")
async def undo_task_action(action_id: str, body: UndoTaskRequest, user=Depends(owner)):
    from app.task_actions import undo

    def write():
        with db(write=True) as c:
            return undo(c, user, action_id, body.expected_revision)

    return await run(write)


@router.get("/api/task-actions/latest")
async def latest_task_action(user=Depends(owner)):
    from app.task_actions import latest

    def read():
        with db() as c:
            return latest(c, user)

    return await run(read)


@router.post("/api/agent/proposals/{proposal_id}/cancel")
async def cancel_proposal(proposal_id: str, user=Depends(owner)):
    # Cancel remains possible after revocation; it releases pending review work.
    def work():
        with db(write=True) as c:
            revision(c, user)
            row = c.execute(
                "SELECT status FROM proposals WHERE id=? AND user_id=?", (proposal_id, user)
            ).fetchone()
            if not row:
                raise HTTPException(404, "Proposal not found")
            if row["status"] == "applied":
                raise HTTPException(409, "Proposal already applied")
            if row["status"] == "pending":
                c.execute(
                    "UPDATE proposals SET status='cancelled' WHERE id=? AND user_id=? AND status='pending'",
                    (proposal_id, user),
                )
            return {"status": "cancelled"}

    return await run(work)


@router.get("/api/agent/proposals/{proposal_id}")
async def get_proposal(proposal_id: str, user=Depends(owner)):
    def work():
        with db() as c:
            return proposal_view(c, user, proposal_id)

    return await run(work)


class ProposalCorrection(Model):
    expected_version: int = Field(ge=0)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    subject: str | None = Field(default=None, min_length=1, max_length=100)
    duration_minutes: int | None = Field(default=None, ge=5, le=480)
    deadline: str | None = Field(default=None, max_length=100)


@router.patch("/api/agent/proposals/{proposal_id}/actions/{index}")
async def correct_proposal(
    proposal_id: str, index: int, body: ProposalCorrection, user=Depends(owner)
):
    def work():
        fields = body.model_dump(exclude_unset=True, exclude={"expected_version"})
        with db(write=True) as c:
            return edit_proposal(c, user, proposal_id, index, body.expected_version, fields)

    return await run(work)


@router.get("/api/tasks/{task_id}/evidence")
async def task_evidence(task_id: str, user=Depends(owner)):
    def work():
        from app.service import owned_task

        with db() as c:
            owned_task(c, user, task_id)
            row = c.execute(
                "SELECT e.*,d.name FROM task_evidence e JOIN documents d ON d.id=e.document_id AND d.user_id=e.user_id WHERE e.task_id=? AND e.user_id=?",
                (task_id, user),
            ).fetchone()
            if not row:
                from app.source_evidence import read

                result = read(c, user, task_id)
                if not result:
                    raise HTTPException(404, "Source evidence is unavailable")
                return result
            result = dict(row)
            from app.provenance import document_origin, require

            require(c, user, [document_origin(result["document_id"])])
            result["corrected_fields"] = json.loads(result["corrected_fields"])
            return result

    return await run(work)


@router.get("/api/jobs/{job_id}")
async def job(job_id: str, user=Depends(owner)):
    def work():
        with db() as c:
            row = c.execute(
                "SELECT id,kind,status,attempts,result,error FROM jobs WHERE id=? AND user_id=?",
                (job_id, user),
            ).fetchone()
        if not row:
            raise HTTPException(404, "Job not found")
        result = dict(row)
        result["result"] = json.loads(result["result"]) if result["result"] else None
        return result

    return await run(work)


@router.post("/api/jobs/{job_id}/retry")
async def retry_job(job_id: str, user=Depends(owner)):
    def work():
        from app.queueing import retry

        with db(write=True) as c:
            return retry(c, user, job_id)

    return await run(work)


@router.get("/api/messages/{message_id}")
async def get_message(message_id: str, user=Depends(owner)):
    def work():
        from app.provenance import origins_for, require

        with db() as c:
            row = c.execute(
                "SELECT m.id,m.source_id,m.text,d.channel_id,d.occurred_at,d.external_id FROM messages m LEFT JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id WHERE m.id=? AND m.user_id=?",
                (message_id, user),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Message not found")
            require(c, user, origins_for(c, user, "message", message_id))
            return dict(row)

    return JSONResponse(await run(work), headers={"Cache-Control": "private, no-store"})


@router.get("/api/onboarding/parsed-vs-planned")
async def onboarding_summary(user=Depends(owner)):
    def work():
        with db() as c:
            messages = c.execute(
                "SELECT count(*) AS n FROM messages WHERE user_id=?", (user,)
            ).fetchone()["n"]
            candidates = c.execute(
                "SELECT count(*) AS n FROM task_details WHERE user_id=? AND status='needs_review'",
                (user,),
            ).fetchone()["n"]
            pending = c.execute(
                "SELECT count(*) AS n FROM jobs WHERE user_id=? AND status IN ('pending','running')",
                (user,),
            ).fetchone()["n"]
            plans = c.execute(
                "SELECT count(*) AS n FROM plans WHERE user_id=?", (user,)
            ).fetchone()["n"]
        return {
            "parsed_messages": messages,
            "tasks_needing_review": candidates,
            "pending_jobs": pending,
            "saved_plans": plans,
        }

    return await run(work)
