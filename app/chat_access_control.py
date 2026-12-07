"""Per-chat granular access control (`off` / `read_only` / `draft_approve` / `auto_reply`).

Enforces strict opt-in (default `off`), Gate A provenance on extracted tasks and
chat context, isolated single-chat context loading, and `auto_reply` rate limits.
"""

from __future__ import annotations

import json
import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.chat_extraction import extract_candidates
from app.chat_reply_agent import (
    ReplyDecision,
    agenerate_isolated_reply,
    generate_isolated_reply,
)
from app.db import changed, db, revision
from app.provenance import document_origin, origin_allowed
from app.security import scrub

CHAT_MODES: tuple[str, ...] = ("off", "read_only", "draft_approve", "auto_reply")
REPLY_SCOPES: tuple[str, ...] = ("schedule_and_tasks", "study_qa", "all_chat_context")

MODE_BADGES: dict[str, str] = {
    "off": "🚫 Off",
    "read_only": "👁 Read-Only",
    "draft_approve": "📝 Draft & Approve",
    "auto_reply": "🤖 Auto-Reply",
}

DEFAULT_REPLY_SCOPE = "schedule_and_tasks"
DEFAULT_MAX_REPLIES_PER_HOUR = 3
AUTO_REPLY_MIN_CONFIDENCE = 0.80


@dataclass
class ChatIngestionResult:
    status: str
    chat_mode: str
    permission: dict[str, Any]
    stored_message_id: str | None = None
    extracted_proposals: list[dict[str, Any]] = field(default_factory=list)
    reply_draft: dict[str, Any] | None = None
    auto_reply_text: str = ""
    owner_notification_text: str = ""
    owner_notification_markup: dict[str, Any] | None = None
    rate_limited: bool = False
    blocked_reason: str = ""


def _resolve_tz(tz_name: str):
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        try:
            return ZoneInfo("Asia/Almaty")
        except ZoneInfoNotFoundError:
            return timezone(timedelta(hours=5))


def _row_to_perm(row) -> dict[str, Any]:
    d = dict(row)
    d["allow_public_notes"] = bool(d.get("allow_public_notes"))
    d["discovered_notified"] = bool(d.get("discovered_notified"))
    d["mode_badge"] = MODE_BADGES.get(d.get("chat_mode", "off"), "🚫 Off")
    return d


def _row_to_draft(row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["context_origin_ids"] = json.loads(d.get("context_origin_ids") or "[]")
    except (TypeError, ValueError):
        d["context_origin_ids"] = []
    return d


def _conn_ctx(c, *, write: bool = False, read_only: bool = False):
    if c is not None:
        return nullcontext(c)
    return db(write=write, read_only=read_only)


def _sync_source_channel(
    c,
    user_id: str,
    platform: str,
    chat_id: str,
    chat_mode: str,
    source_id: str = "",
) -> str:
    """Keeps `sources.channels` and `source_options` aligned with per-chat access."""
    source = None
    if source_id:
        source = c.execute(
            "SELECT * FROM sources WHERE id=? AND user_id=?",
            (source_id, user_id),
        ).fetchone()
    if source is None:
        source = c.execute(
            "SELECT * FROM sources WHERE user_id=? AND platform=? ORDER BY id LIMIT 1",
            (user_id, platform),
        ).fetchone()

    if chat_mode == "off":
        if source is None:
            return source_id or ""
        try:
            channels = json.loads(source["channels"])
            if not isinstance(channels, list):
                channels = []
        except (TypeError, ValueError):
            channels = []
        opts = c.execute(
            "SELECT agent_channels FROM source_options WHERE source_id=? AND user_id=?",
            (source["id"], user_id),
        ).fetchone()
        try:
            agent_channels = set(json.loads(opts["agent_channels"])) if opts else set()
        except (TypeError, ValueError):
            agent_channels = set()
        if chat_id in channels and chat_id not in agent_channels:
            updated = [ch for ch in channels if ch != chat_id]
            c.execute(
                "UPDATE sources SET channels=? WHERE id=? AND user_id=?",
                (json.dumps(updated), source["id"], user_id),
            )
        return str(source["id"])

    # Enabled mode: read_only / draft_approve / auto_reply
    if source is None:
        sid = source_id or str(uuid4())
        c.execute(
            "INSERT INTO sources VALUES(?,?,?,?)",
            (sid, user_id, platform, json.dumps([chat_id])),
        )
        c.execute(
            "INSERT INTO source_options VALUES(?,?,?,1) ON CONFLICT(source_id) DO NOTHING",
            (sid, user_id, "[]"),
        )
        return sid

    sid = str(source["id"])
    try:
        channels = json.loads(source["channels"])
        if not isinstance(channels, list):
            channels = []
    except (TypeError, ValueError):
        channels = []
    if chat_id not in channels:
        channels.append(chat_id)
        c.execute(
            "UPDATE sources SET channels=? WHERE id=? AND user_id=?",
            (json.dumps(sorted(set(channels))), sid, user_id),
        )
    opts = c.execute(
        "SELECT enabled FROM source_options WHERE source_id=? AND user_id=?",
        (sid, user_id),
    ).fetchone()
    if opts is None:
        c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (sid, user_id, "[]"))
    elif not opts["enabled"]:
        c.execute(
            "UPDATE source_options SET enabled=1 WHERE source_id=? AND user_id=?",
            (sid, user_id),
        )
    return sid


def register_discovered_chat(
    user_id: str,
    chat_id: str,
    *,
    chat_title: str = "",
    chat_type: str = "group",
    platform: str = "telegram",
    source_id: str = "",
    owner_chat_id: str = "",
    c=None,
) -> tuple[dict[str, Any], bool]:
    """Registers a newly seen chat strictly in `off` mode (opt-in only)."""
    now = time.time()
    clean_cid = str(chat_id)
    with _conn_ctx(c, write=True) as conn:
        revision(conn, user_id)
        existing = conn.execute(
            "SELECT * FROM chat_permissions WHERE user_id=? AND platform=? AND chat_id=?",
            (user_id, platform, clean_cid),
        ).fetchone()
        if existing:
            new_title = chat_title or existing["chat_title"]
            new_owner = owner_chat_id or existing["owner_chat_id"]
            if new_title != existing["chat_title"] or new_owner != existing["owner_chat_id"]:
                conn.execute(
                    "UPDATE chat_permissions SET chat_title=?, owner_chat_id=?, updated_at=? WHERE id=?",
                    (new_title, new_owner, now, existing["id"]),
                )
                existing = conn.execute(
                    "SELECT * FROM chat_permissions WHERE id=?", (existing["id"],)
                ).fetchone()
            should_notify = bool(
                existing["chat_mode"] == "off" and not existing["discovered_notified"]
            )
            return _row_to_perm(existing), should_notify

        rec_id = str(uuid4())
        conn.execute(
            "INSERT INTO chat_permissions("
            "id,user_id,source_id,platform,chat_id,chat_title,chat_type,chat_mode,"
            "reply_scope,max_replies_per_hour,allow_public_notes,owner_chat_id,"
            "last_auto_reply_at,discovered_notified,created_at,updated_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                rec_id,
                user_id,
                source_id or "",
                platform,
                clean_cid,
                chat_title or clean_cid,
                chat_type or "group",
                "off",
                DEFAULT_REPLY_SCOPE,
                DEFAULT_MAX_REPLIES_PER_HOUR,
                0,
                owner_chat_id or "",
                None,
                0,
                now,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM chat_permissions WHERE id=?", (rec_id,)).fetchone()
        return _row_to_perm(row), True


def mark_discovery_notified(
    user_id: str,
    chat_id: str,
    *,
    platform: str = "telegram",
    c=None,
) -> None:
    with _conn_ctx(c, write=True) as conn:
        conn.execute(
            "UPDATE chat_permissions SET discovered_notified=1, updated_at=? "
            "WHERE user_id=? AND platform=? AND chat_id=?",
            (time.time(), user_id, platform, str(chat_id)),
        )


def get_chat_permission(
    user_id: str,
    chat_id: str,
    *,
    platform: str = "telegram",
    c=None,
) -> dict[str, Any] | None:
    with _conn_ctx(c, read_only=True) as conn:
        row = conn.execute(
            "SELECT * FROM chat_permissions WHERE user_id=? AND platform=? AND chat_id=?",
            (user_id, platform, str(chat_id)),
        ).fetchone()
        return _row_to_perm(row) if row else None


def get_chat_permission_by_id(user_id: str, record_id: str, *, c=None) -> dict[str, Any] | None:
    with _conn_ctx(c, read_only=True) as conn:
        row = conn.execute(
            "SELECT * FROM chat_permissions WHERE id=? AND user_id=?",
            (record_id, user_id),
        ).fetchone()
        return _row_to_perm(row) if row else None


def list_chat_permissions(
    user_id: str,
    *,
    platform: str | None = None,
    c=None,
) -> list[dict[str, Any]]:
    with _conn_ctx(c, read_only=True) as conn:
        if platform:
            rows = conn.execute(
                "SELECT * FROM chat_permissions WHERE user_id=? AND platform=? ORDER BY updated_at DESC",
                (user_id, platform),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM chat_permissions WHERE user_id=? ORDER BY updated_at DESC",
                (user_id,),
            ).fetchall()
        return [_row_to_perm(r) for r in rows]


def find_chat_owners(
    chat_id: str,
    *,
    platform: str = "telegram",
    c=None,
) -> list[dict[str, Any]]:
    """Returns permission rows for all owners tracking `chat_id` on `platform`."""
    with _conn_ctx(c, read_only=True) as conn:
        rows = conn.execute(
            "SELECT * FROM chat_permissions WHERE platform=? AND chat_id=? ORDER BY updated_at DESC",
            (platform, str(chat_id)),
        ).fetchall()
        return [_row_to_perm(r) for r in rows]


def set_chat_permission(
    user_id: str,
    chat_id: str,
    *,
    chat_mode: str | None = None,
    reply_scope: str | None = None,
    max_replies_per_hour: int | None = None,
    allow_public_notes: bool | None = None,
    chat_title: str | None = None,
    chat_type: str | None = None,
    platform: str = "telegram",
    source_id: str | None = None,
    owner_chat_id: str | None = None,
    c=None,
) -> dict[str, Any]:
    """Creates or updates per-chat access permission and synchronizes provenance."""
    if chat_mode is not None and chat_mode not in CHAT_MODES:
        raise ValueError(f"Unsupported chat_mode: {chat_mode}")
    if reply_scope is not None and reply_scope not in REPLY_SCOPES:
        raise ValueError(f"Unsupported reply_scope: {reply_scope}")
    if max_replies_per_hour is not None and not (0 <= int(max_replies_per_hour) <= 60):
        raise ValueError("max_replies_per_hour must be between 0 and 60")

    now = time.time()
    clean_cid = str(chat_id)
    with _conn_ctx(c, write=True) as conn:
        revision(conn, user_id)
        existing = conn.execute(
            "SELECT * FROM chat_permissions WHERE user_id=? AND platform=? AND chat_id=?",
            (user_id, platform, clean_cid),
        ).fetchone()

        final_mode = (
            chat_mode if chat_mode is not None else (existing["chat_mode"] if existing else "off")
        )
        final_scope = (
            reply_scope
            if reply_scope is not None
            else (existing["reply_scope"] if existing else DEFAULT_REPLY_SCOPE)
        )
        final_limit = (
            int(max_replies_per_hour)
            if max_replies_per_hour is not None
            else (existing["max_replies_per_hour"] if existing else DEFAULT_MAX_REPLIES_PER_HOUR)
        )
        final_public_notes = (
            (1 if allow_public_notes else 0)
            if allow_public_notes is not None
            else (existing["allow_public_notes"] if existing else 0)
        )
        final_title = (
            chat_title
            if chat_title is not None
            else (existing["chat_title"] if existing else clean_cid)
        )
        final_type = (
            chat_type if chat_type is not None else (existing["chat_type"] if existing else "group")
        )
        final_owner_cid = (
            owner_chat_id
            if owner_chat_id is not None
            else (existing["owner_chat_id"] if existing else "")
        )
        synced_source_id = _sync_source_channel(
            conn,
            user_id,
            platform,
            clean_cid,
            final_mode,
            source_id=source_id
            if source_id is not None
            else (existing["source_id"] if existing else ""),
        )

        if existing:
            conn.execute(
                "UPDATE chat_permissions SET "
                "source_id=?, chat_title=?, chat_type=?, chat_mode=?, reply_scope=?, "
                "max_replies_per_hour=?, allow_public_notes=?, owner_chat_id=?, updated_at=? "
                "WHERE id=?",
                (
                    synced_source_id,
                    final_title,
                    final_type,
                    final_mode,
                    final_scope,
                    final_limit,
                    final_public_notes,
                    final_owner_cid,
                    now,
                    existing["id"],
                ),
            )
            rec_id = existing["id"]
        else:
            rec_id = str(uuid4())
            conn.execute(
                "INSERT INTO chat_permissions("
                "id,user_id,source_id,platform,chat_id,chat_title,chat_type,chat_mode,"
                "reply_scope,max_replies_per_hour,allow_public_notes,owner_chat_id,"
                "last_auto_reply_at,discovered_notified,created_at,updated_at"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    rec_id,
                    user_id,
                    synced_source_id,
                    platform,
                    clean_cid,
                    final_title,
                    final_type,
                    final_mode,
                    final_scope,
                    final_limit,
                    final_public_notes,
                    final_owner_cid,
                    None,
                    1 if final_mode != "off" else 0,
                    now,
                    now,
                ),
            )

        if final_mode == "off":
            conn.execute(
                "UPDATE chat_reply_drafts SET status='rejected', updated_at=? "
                "WHERE user_id=? AND platform=? AND chat_id=? AND status IN ('pending','editing')",
                (now, user_id, platform, clean_cid),
            )

        changed(conn, user_id, "chat_permission.updated", rec_id)
        row = conn.execute("SELECT * FROM chat_permissions WHERE id=?", (rec_id,)).fetchone()
        return _row_to_perm(row)


def is_chat_explicitly_off(c, user_id: str, platform: str, chat_id: str) -> bool:
    """Returns True if `chat_id` is explicitly registered with `chat_mode == 'off'`."""
    row = c.execute(
        "SELECT chat_mode FROM chat_permissions WHERE user_id=? AND platform=? AND chat_id=?",
        (user_id, platform, str(chat_id)),
    ).fetchone()
    return bool(row and row["chat_mode"] == "off")


def get_isolated_chat_context(
    c,
    *,
    user_id: str,
    chat_id: str,
    platform: str = "telegram",
    limit: int = 20,
) -> tuple[list[dict[str, Any]], list[dict[str, str]], list[dict[str, Any]]]:
    """Loads context STRICTLY for `(user_id, platform, chat_id)` verifying Gate A provenance.

    Zero Cross-Origin Leakage: never reads private tasks, Study Station notes,
    or messages belonging to any other chat.
    """
    perm = c.execute(
        "SELECT * FROM chat_permissions WHERE user_id=? AND platform=? AND chat_id=?",
        (user_id, platform, str(chat_id)),
    ).fetchone()
    if not perm or perm["chat_mode"] == "off":
        return [], [], []

    rows = c.execute(
        "SELECT id, external_message_id, sender_name, sender_id, text, origin_id, created_at "
        "FROM chat_context_messages "
        "WHERE user_id=? AND platform=? AND chat_id=? "
        "ORDER BY created_at DESC LIMIT ?",
        (user_id, platform, str(chat_id), max(1, min(int(limit), 50))),
    ).fetchall()

    messages_out: list[dict[str, Any]] = []
    origins_out: list[dict[str, str]] = []
    for r in reversed(rows):
        origin_id = str(r["origin_id"] or "")
        if origin_id:
            tomb = c.execute(
                "SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind='message' AND origin_id=?",
                (user_id, origin_id),
            ).fetchone()
            if tomb:
                continue
            has_msg = c.execute(
                "SELECT 1 FROM messages WHERE user_id=? AND id=?", (user_id, origin_id)
            ).fetchone()
            if has_msg and not origin_allowed(
                c, user_id, {"kind": "message", "id": origin_id, "scope": "source"}
            ):
                continue
            origins_out.append({"kind": "message", "id": origin_id, "scope": "source"})
        messages_out.append(dict(r))

    public_notes: list[dict[str, Any]] = []
    if perm["allow_public_notes"] == 1:
        doc_rows = c.execute(
            "SELECT d.id, d.name, d.kind, d.text "
            "FROM documents d JOIN document_policy p ON p.document_id=d.id AND p.user_id=d.user_id "
            "WHERE d.user_id=? AND p.ai_allowed=1 AND (d.kind='public_note' OR lower(d.name) LIKE '%#public%') "
            "ORDER BY d.id DESC LIMIT 5",
            (user_id,),
        ).fetchall()
        for dr in doc_rows:
            doc_id = str(dr["id"])
            origin = document_origin(doc_id)
            if origin_allowed(c, user_id, origin):
                public_notes.append(dict(dr))
                origins_out.append(origin)

    return messages_out, origins_out, public_notes


def count_recent_auto_replies(
    c,
    user_id: str,
    platform: str,
    chat_id: str,
    *,
    window_seconds: float = 3600.0,
) -> int:
    cutoff = time.time() - float(window_seconds)
    row = c.execute(
        "SELECT COUNT(*) AS cnt FROM chat_reply_drafts "
        "WHERE user_id=? AND platform=? AND chat_id=? AND mode='auto_reply' "
        "AND status='sent' AND sent_at IS NOT NULL AND sent_at>=?",
        (user_id, platform, str(chat_id), cutoff),
    ).fetchone()
    return int(row["cnt"] if row else 0)


def list_reply_drafts(
    user_id: str,
    *,
    status: str | None = None,
    chat_id: str | None = None,
    c=None,
) -> list[dict[str, Any]]:
    with _conn_ctx(c, read_only=True) as conn:
        clauses = ["user_id=?"]
        args: list[Any] = [user_id]
        if status:
            clauses.append("status=?")
            args.append(status)
        if chat_id:
            clauses.append("chat_id=?")
            args.append(str(chat_id))
        sql = (
            "SELECT * FROM chat_reply_drafts WHERE "
            + " AND ".join(clauses)
            + " ORDER BY created_at DESC LIMIT 100"
        )
        rows = conn.execute(sql, tuple(args)).fetchall()
        return [_row_to_draft(r) for r in rows]


def get_reply_draft(user_id: str, draft_id: str, *, c=None) -> dict[str, Any] | None:
    with _conn_ctx(c, read_only=True) as conn:
        row = conn.execute(
            "SELECT * FROM chat_reply_drafts WHERE id=? AND user_id=?",
            (draft_id, user_id),
        ).fetchone()
        return _row_to_draft(row) if row else None


def approve_reply_draft(
    user_id: str,
    draft_id: str,
    *,
    edited_text: str | None = None,
    c=None,
) -> dict[str, Any] | None:
    now = time.time()
    with _conn_ctx(c, write=True) as conn:
        row = conn.execute(
            "SELECT * FROM chat_reply_drafts WHERE id=? AND user_id=?",
            (draft_id, user_id),
        ).fetchone()
        if not row or row["status"] not in ("pending", "editing"):
            return None
        perm = conn.execute(
            "SELECT chat_mode FROM chat_permissions WHERE user_id=? AND platform=? AND chat_id=?",
            (user_id, row["platform"], row["chat_id"]),
        ).fetchone()
        if not perm or perm["chat_mode"] == "off":
            return None
        final_text = (
            str(edited_text).strip()
            if edited_text and str(edited_text).strip()
            else row["draft_text"]
        )
        conn.execute(
            "UPDATE chat_reply_drafts SET draft_text=?, status='sent', sent_at=?, updated_at=? "
            "WHERE id=? AND user_id=?",
            (final_text, now, now, draft_id, user_id),
        )
        updated = conn.execute(
            "SELECT * FROM chat_reply_drafts WHERE id=? AND user_id=?",
            (draft_id, user_id),
        ).fetchone()
        return _row_to_draft(updated) if updated else None


def reject_reply_draft(user_id: str, draft_id: str, *, c=None) -> dict[str, Any] | None:
    now = time.time()
    with _conn_ctx(c, write=True) as conn:
        row = conn.execute(
            "SELECT * FROM chat_reply_drafts WHERE id=? AND user_id=?",
            (draft_id, user_id),
        ).fetchone()
        if not row or row["status"] not in ("pending", "editing"):
            return None
        conn.execute(
            "UPDATE chat_reply_drafts SET status='rejected', updated_at=? WHERE id=? AND user_id=?",
            (now, draft_id, user_id),
        )
        updated = conn.execute(
            "SELECT * FROM chat_reply_drafts WHERE id=? AND user_id=?",
            (draft_id, user_id),
        ).fetchone()
        return _row_to_draft(updated) if updated else None


def start_editing_reply_draft(user_id: str, draft_id: str, *, c=None) -> dict[str, Any] | None:
    now = time.time()
    with _conn_ctx(c, write=True) as conn:
        row = conn.execute(
            "SELECT * FROM chat_reply_drafts WHERE id=? AND user_id=?",
            (draft_id, user_id),
        ).fetchone()
        if not row or row["status"] not in ("pending", "editing"):
            return None
        conn.execute(
            "UPDATE chat_reply_drafts SET status='pending', updated_at=? "
            "WHERE user_id=? AND status='editing' AND id<>?",
            (now, user_id, draft_id),
        )
        conn.execute(
            "UPDATE chat_reply_drafts SET status='editing', updated_at=? WHERE id=? AND user_id=?",
            (now, draft_id, user_id),
        )
        updated = conn.execute(
            "SELECT * FROM chat_reply_drafts WHERE id=? AND user_id=?",
            (draft_id, user_id),
        ).fetchone()
        return _row_to_draft(updated) if updated else None


def get_active_editing_draft(user_id: str, *, c=None) -> dict[str, Any] | None:
    with _conn_ctx(c, read_only=True) as conn:
        row = conn.execute(
            "SELECT * FROM chat_reply_drafts WHERE user_id=? AND status='editing' "
            "ORDER BY updated_at DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        return _row_to_draft(row) if row else None


def update_reply_draft_text(
    user_id: str, draft_id: str, new_text: str, *, c=None
) -> dict[str, Any] | None:
    clean = str(new_text or "").strip()
    if not clean:
        return None
    now = time.time()
    with _conn_ctx(c, write=True) as conn:
        row = conn.execute(
            "SELECT * FROM chat_reply_drafts WHERE id=? AND user_id=?",
            (draft_id, user_id),
        ).fetchone()
        if not row or row["status"] not in ("pending", "editing"):
            return None
        conn.execute(
            "UPDATE chat_reply_drafts SET draft_text=?, status='pending', updated_at=? "
            "WHERE id=? AND user_id=?",
            (clean[:4000], now, draft_id, user_id),
        )
        updated = conn.execute(
            "SELECT * FROM chat_reply_drafts WHERE id=? AND user_id=?",
            (draft_id, user_id),
        ).fetchone()
        return _row_to_draft(updated) if updated else None


def _prepare_chat_ingress(
    *,
    user_id: str,
    chat_id: str,
    text: str,
    chat_title: str = "",
    chat_type: str = "group",
    platform: str = "telegram",
    sender_name: str = "",
    sender_id: str = "",
    external_message_id: str = "",
    owner_chat_id: str = "",
    reference_datetime: datetime | None = None,
    tz_name: str = "Asia/Almaty",
) -> dict[str, Any]:
    """Handles permission check, storage, task extraction, and isolated context snapshot."""
    clean_cid = str(chat_id)
    now = time.time()
    tz = _resolve_tz(tz_name)
    ref_dt = reference_datetime or datetime.now(tz)

    with db(write=True) as conn:
        revision(conn, user_id)
        perm_row = conn.execute(
            "SELECT * FROM chat_permissions WHERE user_id=? AND platform=? AND chat_id=?",
            (user_id, platform, clean_cid),
        ).fetchone()

        if perm_row is None:
            perm, should_notify = register_discovered_chat(
                user_id,
                clean_cid,
                chat_title=chat_title or clean_cid,
                chat_type=chat_type,
                platform=platform,
                owner_chat_id=owner_chat_id,
                c=conn,
            )
            notif_text, notif_markup = "", None
            if should_notify:
                from app.telegram_chat_controls import format_discovery_notification

                notif_text, notif_markup = format_discovery_notification(perm)
            return {
                "early": ChatIngestionResult(
                    status="discovered_off",
                    chat_mode="off",
                    permission=perm,
                    owner_notification_text=notif_text,
                    owner_notification_markup=notif_markup,
                )
            }

        perm = _row_to_perm(perm_row)
        if perm["chat_mode"] == "off":
            return {
                "early": ChatIngestionResult(
                    status="ignored_off",
                    chat_mode="off",
                    permission=perm,
                )
            }

        ext_id = str(external_message_id or "").strip()
        if ext_id:
            dup = conn.execute(
                "SELECT id FROM chat_context_messages "
                "WHERE user_id=? AND platform=? AND chat_id=? AND external_message_id=?",
                (user_id, platform, clean_cid, ext_id),
            ).fetchone()
            if dup:
                return {
                    "early": ChatIngestionResult(
                        status="duplicate",
                        chat_mode=perm["chat_mode"],
                        permission=perm,
                    )
                }

        source_id = _sync_source_channel(
            conn,
            user_id,
            platform,
            clean_cid,
            perm["chat_mode"],
            source_id=perm.get("source_id") or "",
        )
        scrubbed_text = scrub(text or "")
        msg_id = str(uuid4())
        event_key = ext_id or f"chatmsg:{clean_cid}:{msg_id}"

        conn.execute(
            "INSERT INTO messages VALUES(?,?,?,?,?) ON CONFLICT(source_id,event_id) DO NOTHING",
            (msg_id, user_id, source_id, event_key, scrubbed_text),
        )
        saved_row = conn.execute(
            "SELECT id FROM messages WHERE source_id=? AND event_id=?",
            (source_id, event_key),
        ).fetchone()
        if saved_row:
            msg_id = str(saved_row["id"])
        conn.execute(
            "INSERT INTO message_details VALUES(?,?,?,?,?,?) ON CONFLICT(message_id) DO NOTHING",
            (
                msg_id,
                user_id,
                clean_cid,
                event_key,
                ref_dt.isoformat(),
                "source",
            ),
        )

        ctx_row_id = str(uuid4())
        conn.execute(
            "INSERT INTO chat_context_messages("
            "id,user_id,source_id,platform,chat_id,external_message_id,"
            "sender_name,sender_id,text,origin_id,created_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                ctx_row_id,
                user_id,
                source_id,
                platform,
                clean_cid,
                ext_id or ctx_row_id,
                str(sender_name or "Участник")[:120],
                str(sender_id or "")[:64],
                scrubbed_text,
                msg_id,
                now,
            ),
        )

        # Extract candidate tasks from permitted chats (`read_only`, `draft_approve`, `auto_reply`)
        extraction = extract_candidates(scrubbed_text, reference_datetime=ref_dt, tz_name=tz_name)
        staged_proposals: list[dict[str, Any]] = []
        if not extraction.is_noise and extraction.candidates:
            origins = [{"kind": "message", "id": msg_id, "scope": "source"}]
            for cand in extraction.candidates:
                prop_id = str(uuid4())
                payload = {
                    "id": prop_id,
                    "user_id": user_id,
                    "kind": "create_task",
                    "title": cand.title,
                    "deadline": cand.deadline,
                    "uncertain_deadline": cand.uncertain_deadline,
                    "uncertain_fields": cand.uncertain_fields,
                    "duration_minutes": 45,
                    "subject": cand.subject,
                    "evidence": cand.evidence,
                    "source_chat_id": clean_cid,
                    "source_chat_title": perm.get("chat_title") or clean_cid,
                    "source_platform": platform,
                    "source_message_id": msg_id,
                    "context_origins": origins,
                    "created_at": now,
                    "status": "pending",
                }
                conn.execute(
                    "INSERT INTO brain_proposals (id, user_id, kind, payload_json, status, created_at) "
                    "VALUES (?, ?, 'create_task', ?, 'pending', ?)",
                    (prop_id, user_id, json.dumps(payload, ensure_ascii=False), now),
                )
                staged_proposals.append(payload)

        if perm["chat_mode"] == "read_only":
            return {
                "early": ChatIngestionResult(
                    status="processed_read_only",
                    chat_mode="read_only",
                    permission=perm,
                    stored_message_id=msg_id,
                    extracted_proposals=staged_proposals,
                )
            }

        chat_messages, context_origins, public_notes = get_isolated_chat_context(
            conn, user_id=user_id, chat_id=clean_cid, platform=platform
        )
        return {
            "early": None,
            "perm": perm,
            "msg_id": msg_id,
            "scrubbed_text": scrubbed_text,
            "staged_proposals": staged_proposals,
            "chat_messages": chat_messages,
            "context_origins": context_origins,
            "public_notes": public_notes,
            "ref_dt": ref_dt,
            "ext_id": ext_id or ctx_row_id,
        }


def _finalize_reply_decision(
    *,
    user_id: str,
    chat_id: str,
    platform: str,
    sender_name: str,
    ext_id: str,
    prepared: dict[str, Any],
    decision: ReplyDecision,
) -> ChatIngestionResult:
    perm = prepared["perm"]
    msg_id = prepared["msg_id"]
    scrubbed_text = prepared["scrubbed_text"]
    staged_proposals = prepared["staged_proposals"]
    chat_mode = perm["chat_mode"]

    if not decision.should_reply:
        return ChatIngestionResult(
            status="processed_no_reply",
            chat_mode=chat_mode,
            permission=perm,
            stored_message_id=msg_id,
            extracted_proposals=staged_proposals,
            blocked_reason=decision.reason,
        )

    now = time.time()
    draft_id = str(uuid4())
    origin_json = json.dumps(decision.used_origin_ids, ensure_ascii=False)
    chat_title = str(perm.get("chat_title") or chat_id)
    owner_cid = str(perm.get("owner_chat_id") or "")

    with db(write=True) as conn:
        if chat_mode == "draft_approve":
            conn.execute(
                "INSERT INTO chat_reply_drafts("
                "id,user_id,platform,chat_id,chat_title,trigger_message_id,trigger_sender,"
                "trigger_text,draft_text,mode,status,confidence,owner_chat_id,"
                "context_origin_ids,created_at,updated_at,sent_at"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (
                    draft_id,
                    user_id,
                    platform,
                    str(chat_id),
                    chat_title,
                    ext_id,
                    str(sender_name or "Участник")[:120],
                    scrubbed_text[:1000],
                    decision.reply_text,
                    "draft_approve",
                    "pending",
                    float(decision.confidence),
                    owner_cid,
                    origin_json,
                    now,
                    now,
                ),
            )
            draft_row = conn.execute(
                "SELECT * FROM chat_reply_drafts WHERE id=?", (draft_id,)
            ).fetchone()
            draft = _row_to_draft(draft_row)
            from app.telegram_chat_controls import format_draft_approval_card

            card_text, card_markup = format_draft_approval_card(draft)
            return ChatIngestionResult(
                status="draft_created",
                chat_mode="draft_approve",
                permission=perm,
                stored_message_id=msg_id,
                extracted_proposals=staged_proposals,
                reply_draft=draft,
                owner_notification_text=card_text,
                owner_notification_markup=card_markup,
            )

        # Auto-reply safeguards: confidence gate + hourly per-chat rate limit
        if decision.confidence < AUTO_REPLY_MIN_CONFIDENCE:
            return ChatIngestionResult(
                status="processed_no_reply",
                chat_mode="auto_reply",
                permission=perm,
                stored_message_id=msg_id,
                extracted_proposals=staged_proposals,
                blocked_reason="low_confidence",
            )

        max_per_hour = int(perm.get("max_replies_per_hour", DEFAULT_MAX_REPLIES_PER_HOUR))
        recent_count = count_recent_auto_replies(conn, user_id, platform, str(chat_id))
        if recent_count >= max_per_hour:
            conn.execute(
                "INSERT INTO chat_reply_drafts("
                "id,user_id,platform,chat_id,chat_title,trigger_message_id,trigger_sender,"
                "trigger_text,draft_text,mode,status,confidence,owner_chat_id,"
                "context_origin_ids,created_at,updated_at,sent_at"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (
                    draft_id,
                    user_id,
                    platform,
                    str(chat_id),
                    chat_title,
                    ext_id,
                    str(sender_name or "Участник")[:120],
                    scrubbed_text[:1000],
                    decision.reply_text,
                    "auto_reply",
                    "blocked",
                    float(decision.confidence),
                    owner_cid,
                    origin_json,
                    now,
                    now,
                ),
            )
            draft_row = conn.execute(
                "SELECT * FROM chat_reply_drafts WHERE id=?", (draft_id,)
            ).fetchone()
            return ChatIngestionResult(
                status="auto_reply_rate_limited",
                chat_mode="auto_reply",
                permission=perm,
                stored_message_id=msg_id,
                extracted_proposals=staged_proposals,
                reply_draft=_row_to_draft(draft_row),
                rate_limited=True,
                blocked_reason="rate_limit_exceeded",
            )

        conn.execute(
            "INSERT INTO chat_reply_drafts("
            "id,user_id,platform,chat_id,chat_title,trigger_message_id,trigger_sender,"
            "trigger_text,draft_text,mode,status,confidence,owner_chat_id,"
            "context_origin_ids,created_at,updated_at,sent_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                draft_id,
                user_id,
                platform,
                str(chat_id),
                chat_title,
                ext_id,
                str(sender_name or "Участник")[:120],
                scrubbed_text[:1000],
                decision.reply_text,
                "auto_reply",
                "sent",
                float(decision.confidence),
                owner_cid,
                origin_json,
                now,
                now,
                now,
            ),
        )
        conn.execute(
            "UPDATE chat_permissions SET last_auto_reply_at=?, updated_at=? WHERE id=?",
            (now, now, perm["id"]),
        )
        draft_row = conn.execute(
            "SELECT * FROM chat_reply_drafts WHERE id=?", (draft_id,)
        ).fetchone()
        return ChatIngestionResult(
            status="auto_reply_ready",
            chat_mode="auto_reply",
            permission=perm,
            stored_message_id=msg_id,
            extracted_proposals=staged_proposals,
            reply_draft=_row_to_draft(draft_row),
            auto_reply_text=decision.reply_text,
        )


def process_incoming_chat_message(
    *,
    user_id: str,
    chat_id: str,
    text: str,
    chat_title: str = "",
    chat_type: str = "group",
    platform: str = "telegram",
    sender_name: str = "",
    sender_id: str = "",
    external_message_id: str = "",
    owner_chat_id: str = "",
    allow_cloud: bool | None = None,
    reference_datetime: datetime | None = None,
    tz_name: str = "Asia/Almaty",
) -> ChatIngestionResult:
    """Synchronous entry point for per-chat permission enforcement, extraction, and isolated reply."""
    prepared = _prepare_chat_ingress(
        user_id=user_id,
        chat_id=chat_id,
        text=text,
        chat_title=chat_title,
        chat_type=chat_type,
        platform=platform,
        sender_name=sender_name,
        sender_id=sender_id,
        external_message_id=external_message_id,
        owner_chat_id=owner_chat_id,
        reference_datetime=reference_datetime,
        tz_name=tz_name,
    )
    if prepared.get("early") is not None:
        return prepared["early"]

    perm = prepared["perm"]
    decision = generate_isolated_reply(
        chat_title=perm.get("chat_title") or str(chat_id),
        chat_messages=prepared["chat_messages"],
        trigger_sender=sender_name or "Участник",
        trigger_text=prepared["scrubbed_text"],
        trigger_message_id=prepared["ext_id"],
        reply_scope=perm.get("reply_scope") or DEFAULT_REPLY_SCOPE,
        public_notes=prepared["public_notes"],
        allow_cloud=allow_cloud,
        reference_datetime=prepared["ref_dt"],
        tz_name=tz_name,
    )
    return _finalize_reply_decision(
        user_id=user_id,
        chat_id=chat_id,
        platform=platform,
        sender_name=sender_name,
        ext_id=prepared["ext_id"],
        prepared=prepared,
        decision=decision,
    )


async def aprocess_incoming_chat_message(
    *,
    user_id: str,
    chat_id: str,
    text: str,
    chat_title: str = "",
    chat_type: str = "group",
    platform: str = "telegram",
    sender_name: str = "",
    sender_id: str = "",
    external_message_id: str = "",
    owner_chat_id: str = "",
    allow_cloud: bool | None = None,
    reference_datetime: datetime | None = None,
    tz_name: str = "Asia/Almaty",
) -> ChatIngestionResult:
    """Async entry point used by Telegram runner with cloud LLM fallback for isolated replies."""
    prepared = _prepare_chat_ingress(
        user_id=user_id,
        chat_id=chat_id,
        text=text,
        chat_title=chat_title,
        chat_type=chat_type,
        platform=platform,
        sender_name=sender_name,
        sender_id=sender_id,
        external_message_id=external_message_id,
        owner_chat_id=owner_chat_id,
        reference_datetime=reference_datetime,
        tz_name=tz_name,
    )
    if prepared.get("early") is not None:
        return prepared["early"]

    perm = prepared["perm"]
    decision = await agenerate_isolated_reply(
        chat_title=perm.get("chat_title") or str(chat_id),
        chat_messages=prepared["chat_messages"],
        trigger_sender=sender_name or "Участник",
        trigger_text=prepared["scrubbed_text"],
        trigger_message_id=prepared["ext_id"],
        reply_scope=perm.get("reply_scope") or DEFAULT_REPLY_SCOPE,
        public_notes=prepared["public_notes"],
        allow_cloud=allow_cloud,
        reference_datetime=prepared["ref_dt"],
        tz_name=tz_name,
    )
    return _finalize_reply_decision(
        user_id=user_id,
        chat_id=chat_id,
        platform=platform,
        sender_name=sender_name,
        ext_id=prepared["ext_id"],
        prepared=prepared,
        decision=decision,
    )
