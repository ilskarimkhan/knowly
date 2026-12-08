"""Per-chat granular access control (`off` / `read_only` / `draft_approve` / `auto_reply`).

Enforces strict opt-in (default `off`), Gate A provenance on extracted tasks and
chat context, isolated single-chat context loading, and `auto_reply` rate limits.
"""

from __future__ import annotations

import json
import re
import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.chat_extraction import extract_candidates
from app.chat_reply_agent import (
    ReplyDecision,
    agenerate_isolated_reply,
    detect_prompt_injection,
    generate_isolated_reply,
)
from app.db import changed, db, revision
from app.duplicates import deadline_instant, normalize_title
from app.pilot_telemetry import record_funnel_event
from app.provenance import (
    add_origins,
    document_origin,
    origin_allowed,
    origins_for,
    retire_origin,
)
from app.provenance import (
    allowed as provenance_allowed,
)
from app.provenance import (
    normalize as normalize_origins,
)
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
    merged_duplicates: list[dict[str, Any]] = field(default_factory=list)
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


def add_chat_public_note(
    user_id: str,
    title: str,
    content: str,
    *,
    chat_id: str = "",
    platform: str = "telegram",
    document_id: str = "",
    c=None,
) -> dict[str, Any]:
    """Creates a public class note strictly scoped to `chat_id` (or global `''`) after sanitization."""
    clean_title = scrub(str(title or "")).strip()[:160]
    clean_content = scrub(str(content or "")).strip()[:4000]
    if not clean_title or not clean_content:
        raise ValueError("Note title and content must be non-empty")
    if detect_prompt_injection(clean_title)[0] or detect_prompt_injection(clean_content)[0]:
        raise ValueError("Unsafe prompt-injection pattern detected in public note")

    now = time.time()
    clean_cid = str(chat_id or "").strip()
    clean_doc_id = str(document_id or "").strip()
    note_id = str(uuid4())
    with _conn_ctx(c, write=True) as conn:
        revision(conn, user_id)
        if clean_doc_id:
            doc_row = conn.execute(
                "SELECT p.ai_allowed FROM documents d "
                "LEFT JOIN document_policy p ON p.document_id=d.id AND p.user_id=d.user_id "
                "WHERE d.id=? AND d.user_id=?",
                (clean_doc_id, user_id),
            ).fetchone()
            if not doc_row or doc_row["ai_allowed"] != 1:
                raise ValueError("Linked document is missing or AI access is disabled")
            if not provenance_allowed(
                conn, user_id, origins_for(conn, user_id, "document", clean_doc_id)
            ):
                raise ValueError("Linked document origin has been revoked")

        conn.execute(
            "INSERT INTO chat_public_notes("
            "id,user_id,platform,chat_id,title,content,document_id,enabled,created_at,updated_at"
            ") VALUES(?,?,?,?,?,?,?,1,?,?)",
            (
                note_id,
                user_id,
                platform,
                clean_cid,
                clean_title,
                clean_content,
                clean_doc_id,
                now,
                now,
            ),
        )
        changed(conn, user_id, "chat_public_note.created", note_id)
        row = conn.execute("SELECT * FROM chat_public_notes WHERE id=?", (note_id,)).fetchone()
        return _row_to_public_note(row)


def _row_to_public_note(row) -> dict[str, Any]:
    d = dict(row)
    d["enabled"] = bool(d.get("enabled"))
    d["scope"] = "chat" if d.get("chat_id") else "global"
    return d


def list_chat_public_notes(
    user_id: str,
    *,
    chat_id: str | None = None,
    platform: str = "telegram",
    include_global: bool = True,
    c=None,
) -> list[dict[str, Any]]:
    """Lists enabled public notes allowed for `(user_id, platform, chat_id)` without cross-chat leakage."""
    with _conn_ctx(c, read_only=True) as conn:
        if chat_id is None:
            rows = conn.execute(
                "SELECT * FROM chat_public_notes WHERE user_id=? AND platform=? AND enabled=1 "
                "ORDER BY updated_at DESC LIMIT 50",
                (user_id, platform),
            ).fetchall()
        elif include_global:
            rows = conn.execute(
                "SELECT * FROM chat_public_notes "
                "WHERE user_id=? AND platform=? AND enabled=1 AND (chat_id=? OR chat_id='') "
                "ORDER BY updated_at DESC LIMIT 50",
                (user_id, platform, str(chat_id)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM chat_public_notes "
                "WHERE user_id=? AND platform=? AND enabled=1 AND chat_id=? "
                "ORDER BY updated_at DESC LIMIT 50",
                (user_id, platform, str(chat_id)),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            nid = str(r["id"])
            if conn.execute(
                "SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind='chat_public_note' AND origin_id=?",
                (user_id, nid),
            ).fetchone():
                continue
            doc_id = str(r["document_id"] or "")
            if doc_id and not provenance_allowed(
                conn, user_id, origins_for(conn, user_id, "document", doc_id)
            ):
                continue
            out.append(_row_to_public_note(r))
        return out


def delete_chat_public_note(user_id: str, note_id: str, *, c=None) -> bool:
    """Deletes a public chat note and writes a tombstone to block stale origin reuse."""
    with _conn_ctx(c, write=True) as conn:
        row = conn.execute(
            "SELECT id FROM chat_public_notes WHERE id=? AND user_id=?",
            (note_id, user_id),
        ).fetchone()
        if not row:
            return False
        revision(conn, user_id)
        conn.execute(
            "DELETE FROM chat_public_notes WHERE id=? AND user_id=?",
            (note_id, user_id),
        )
        retire_origin(conn, user_id, "chat_public_note", note_id)
        changed(conn, user_id, "chat_public_note.deleted", note_id)
        return True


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
        note_rows = c.execute(
            "SELECT id, title, content, chat_id, document_id "
            "FROM chat_public_notes "
            "WHERE user_id=? AND platform=? AND enabled=1 AND (chat_id=? OR chat_id='') "
            "ORDER BY updated_at DESC LIMIT 8",
            (user_id, platform, str(chat_id)),
        ).fetchall()
        for nr in note_rows:
            note_id = str(nr["id"])
            if c.execute(
                "SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind='chat_public_note' AND origin_id=?",
                (user_id, note_id),
            ).fetchone():
                continue
            linked_doc = str(nr["document_id"] or "")
            if linked_doc:
                doc_origins = origins_for(c, user_id, "document", linked_doc)
                if not provenance_allowed(c, user_id, doc_origins):
                    continue
                origins_out.append(document_origin(linked_doc))
            public_notes.append(
                {
                    "id": note_id,
                    "name": str(nr["title"]),
                    "text": str(nr["content"]),
                    "kind": "chat_public_note",
                    "chat_id": str(nr["chat_id"] or ""),
                    "document_id": linked_doc,
                }
            )

        doc_rows = c.execute(
            "SELECT d.id, d.name, d.kind, d.text "
            "FROM documents d JOIN document_policy p ON p.document_id=d.id AND p.user_id=d.user_id "
            "WHERE d.user_id=? AND p.ai_allowed=1 AND (d.kind='public_note' OR lower(d.name) LIKE '%#public%') "
            "ORDER BY d.id DESC LIMIT 5",
            (user_id,),
        ).fetchall()
        for dr in doc_rows:
            doc_id = str(dr["id"])
            doc_origins = origins_for(c, user_id, "document", doc_id)
            if provenance_allowed(c, user_id, doc_origins):
                public_notes.append(dict(dr))
                origins_out.append(document_origin(doc_id))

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
        was_edited = bool(
            (edited_text and str(edited_text).strip() and final_text != row["draft_text"])
            or float(row["updated_at"] or 0.0) > float(row["created_at"] or 0.0)
        )
        conn.execute(
            "UPDATE chat_reply_drafts SET draft_text=?, status='sent', sent_at=?, updated_at=? "
            "WHERE id=? AND user_id=?",
            (final_text, now, now, draft_id, user_id),
        )
        record_funnel_event(
            conn,
            user_id,
            "drafts_edited_and_approved" if was_edited else "drafts_approved",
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
        record_funnel_event(conn, user_id, "drafts_rejected")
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
        record_funnel_event(conn, user_id, "drafts_edited")
        updated = conn.execute(
            "SELECT * FROM chat_reply_drafts WHERE id=? AND user_id=?",
            (draft_id, user_id),
        ).fetchone()
        return _row_to_draft(updated) if updated else None


def create_owner_reply_draft(
    user_id: str,
    chat_id: str,
    draft_text: str,
    *,
    platform: str = "telegram",
    trigger_text: str = "",
    trigger_sender: str = "Владелец",
    c=None,
) -> dict[str, Any] | None:
    """Stages a pending owner-initiated reply draft for a draft_approve/auto_reply chat.

    Never sends automatically and strictly refuses 'off' and 'read_only' chats.
    """
    clean_draft = str(draft_text or "").strip()[:4000]
    if not clean_draft:
        return None
    now = time.time()
    with _conn_ctx(c, write=True) as conn:
        perm = conn.execute(
            "SELECT * FROM chat_permissions WHERE user_id=? AND platform=? AND chat_id=?",
            (user_id, platform, str(chat_id)),
        ).fetchone()
        if not perm or perm["chat_mode"] in ("off", "read_only"):
            return None
        draft_id = str(uuid4())
        chat_title = str(perm["chat_title"] or chat_id)
        owner_cid = str(perm["owner_chat_id"] or "")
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
                f"owner_{int(now * 1000)}",
                str(trigger_sender or "Владелец")[:120],
                str(trigger_text or "")[:1000],
                clean_draft,
                str(perm["chat_mode"]),
                "pending",
                1.0,
                owner_cid,
                "[]",
                now,
                now,
            ),
        )
        record_funnel_event(conn, user_id, "drafts_created")
        row = conn.execute(
            "SELECT * FROM chat_reply_drafts WHERE id=? AND user_id=?",
            (draft_id, user_id),
        ).fetchone()
        return _row_to_draft(row) if row else None


_TASK_FILLER_TOKENS = frozenset(
    {
        "сдать",
        "сделать",
        "подготовить",
        "написать",
        "решить",
        "напоминаю",
        "напоминание",
        "работа",
        "работу",
        "работы",
        "задание",
        "задания",
        "дедлайн",
        "срок",
        "нужно",
        "надо",
        "про",
        "до",
        "по",
        "на",
        "в",
        "к",
        "и",
        "или",
        "тапсыру",
        "жазу",
        "керек",
        "бойынша",
        "submit",
        "complete",
        "do",
        "for",
        "by",
        "to",
        "on",
        "the",
        "a",
    }
)

_TASK_DATE_STRIP_RE = re.compile(
    r"(?:\b\d{1,2}[:.]\d{2}\b|\b\d{1,2}\.\d{1,2}(?:\.\d{2,4})?\b|"
    r"\b(?:январ\w*|феврал\w*|март\w*|апрел\w*|ма[йя]|июн\w*|июл\w*|август\w*|"
    r"сентябр\w*|октябр\w*|ноябр\w*|декабр\w*|jan\w*|feb\w*|mar\w*|apr\w*|may|"
    r"jun\w*|jul\w*|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*|қаңтар\w*|ақпан\w*|наурыз\w*|"
    r"сәуір\w*|мамыр\w*|маусым\w*|шілде\w*|тамыз\w*|қыркүйек\w*|қазан\w*|қараша\w*|желтоқсан\w*)\b|"
    r"\b(?:сегодня|завтра|послезавтра|today|tomorrow|бүгін|ертең)\b|"
    r"\b(?:дедлайн\w*|срок\w*|до\s+\d{1,2}|к\s+\d{1,2})\b)",
    re.IGNORECASE,
)


def _canonical_task_features(title: str, subject: str = "") -> dict[str, Any]:
    cleaned_title = _TASK_DATE_STRIP_RE.sub(" ", str(title or ""))
    cleaned_title = re.sub(r"\b\d{1,2}\b(?=\s*$)", " ", cleaned_title).strip()
    norm = normalize_title(cleaned_title) or normalize_title(title or "")
    raw_tokens = norm.split()
    stems: set[str] = set()
    item_numbers: list[str] = []
    for tok in raw_tokens:
        if tok in _TASK_FILLER_TOKENS:
            continue
        if re.match(r"^(?:лаб\w*|зертхана\w*|lab\w*)$", tok):
            stems.add("deliverable:lab")
        elif re.match(r"^(?:дз|домаш\w*|үй|жұмыс\w*|homework\w*|hw)$", tok):
            stems.add("deliverable:hw")
        elif re.match(r"^(?:экзам\w*|емтихан\w*|exam\w*)$", tok):
            stems.add("deliverable:exam")
        elif re.match(r"^(?:реферат\w*|эссе|essay)$", tok):
            stems.add("deliverable:essay")
        elif re.match(r"^(?:проект\w*|жоба\w*|project\w*)$", tok):
            stems.add("deliverable:project")
        elif re.match(r"^(?:практик\w*|семинар\w*|seminar\w*|practice)$", tok):
            stems.add("deliverable:practice")
        elif tok.isdigit():
            item_numbers.append(tok)
            stems.add(f"num:{tok}")
        elif len(tok) >= 4:
            stems.add(tok[:5])

    subj_norm = normalize_title(subject or "")
    if subj_norm and subj_norm not in ("общее", "general", "жалпы"):
        for stok in subj_norm.split():
            if len(stok) >= 4:
                stems.add(stok[:5])

    return {"norm": norm, "stems": stems, "numbers": tuple(item_numbers)}


def _tasks_match_for_dedupe(
    title_a: str,
    dl_a: str | None,
    subj_a: str,
    title_b: str,
    dl_b: str | None,
    subj_b: str,
) -> bool:
    fa = _canonical_task_features(title_a, subj_a)
    fb = _canonical_task_features(title_b, subj_b)
    if len(fa["norm"]) < 4 or len(fb["norm"]) < 4:
        return False
    if fa["numbers"] and fb["numbers"] and set(fa["numbers"]) != set(fb["numbers"]):
        return False

    dt_a = deadline_instant(dl_a)
    dt_b = deadline_instant(dl_b)
    if dt_a and dt_b and abs((dt_a - dt_b).total_seconds()) > 86400:
        return False

    if fa["norm"] == fb["norm"]:
        return True

    ratio = SequenceMatcher(None, fa["norm"], fb["norm"], autojunk=False).ratio()
    union = fa["stems"] | fb["stems"]
    inter = fa["stems"] & fb["stems"]
    jaccard = (len(inter) / len(union)) if union else 0.0

    if dt_a and dt_b:
        return ratio >= 0.68 or (len(inter) >= 2 and jaccard >= 0.50)
    return ratio >= 0.85 or (len(inter) >= 2 and jaccard >= 0.65)


def _find_and_merge_cross_chat_duplicate(
    conn,
    *,
    user_id: str,
    cand,
    msg_id: str,
    chat_id: str,
    chat_title: str,
    platform: str,
    now: float,
) -> dict[str, Any] | None:
    """Attaches duplicate chat task extraction to an existing proposal or confirmed task."""
    new_origin = {"kind": "message", "id": msg_id, "scope": "source"}

    # 1. Check pending staged proposals (`create_task`)
    pending_rows = conn.execute(
        "SELECT id, payload_json FROM brain_proposals "
        "WHERE user_id=? AND kind='create_task' AND status='pending' "
        "ORDER BY created_at DESC LIMIT 100",
        (user_id,),
    ).fetchall()
    for row in pending_rows:
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        if not _tasks_match_for_dedupe(
            cand.title,
            cand.deadline,
            cand.subject,
            str(payload.get("title") or ""),
            payload.get("deadline"),
            str(payload.get("subject") or ""),
        ):
            continue

        existing_id = str(row["id"])
        existing_origins = payload.get("context_origins")
        combined_origins = normalize_origins(
            (list(existing_origins) if isinstance(existing_origins, list) else []) + [new_origin]
        )
        additional = payload.get("additional_sources")
        if not isinstance(additional, list):
            additional = []
        primary_cid = str(payload.get("source_chat_id") or "")
        primary_mid = str(payload.get("source_message_id") or "")
        seen_pairs = {(primary_cid, primary_mid)} | {
            (str(item.get("chat_id") or ""), str(item.get("message_id") or ""))
            for item in additional
            if isinstance(item, dict)
        }
        if (str(chat_id), str(msg_id)) not in seen_pairs:
            additional.append(
                {
                    "platform": platform,
                    "chat_id": str(chat_id),
                    "chat_title": chat_title or str(chat_id),
                    "message_id": msg_id,
                    "evidence": cand.evidence,
                    "seen_at": now,
                }
            )
        payload["context_origins"] = combined_origins
        payload["additional_sources"] = additional
        payload["source_count"] = 1 + len(additional)
        payload["duplicate_merged"] = True
        if not payload.get("deadline") and cand.deadline:
            payload["deadline"] = cand.deadline
            payload["uncertain_deadline"] = bool(cand.uncertain_deadline)
            payload["uncertain_fields"] = list(cand.uncertain_fields)

        conn.execute(
            "UPDATE brain_proposals SET payload_json=? WHERE id=? AND user_id=?",
            (json.dumps(payload, ensure_ascii=False), existing_id, user_id),
        )
        add_origins(conn, user_id, "proposal", existing_id, combined_origins)
        is_cross_chat = bool(primary_cid and str(chat_id) and primary_cid != str(chat_id))
        if is_cross_chat:
            record_funnel_event(conn, user_id, "cross_chat_duplicates_merged")
        return {
            "merged_into": "proposal",
            "proposal_id": existing_id,
            "title": str(payload.get("title") or cand.title),
            "source_count": int(payload["source_count"]),
            "additional_chat_title": chat_title or str(chat_id),
            "cross_chat": is_cross_chat,
            "context_origins": combined_origins,
        }

    # 2. Check already confirmed active tasks (`tasks` + `artifact_origins`)
    task_rows = conn.execute(
        "SELECT t.id, t.title, t.deadline, t.message_id, d.subject, d.status "
        "FROM tasks t LEFT JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id "
        "WHERE t.user_id=? AND (d.status IS NULL OR d.status NOT IN ('cancelled','completed')) "
        "ORDER BY t.deadline LIMIT 200",
        (user_id,),
    ).fetchall()
    for trow in task_rows:
        if not _tasks_match_for_dedupe(
            cand.title,
            cand.deadline,
            cand.subject,
            str(trow["title"] or ""),
            trow["deadline"],
            str(trow["subject"] or ""),
        ):
            continue
        task_id = str(trow["id"])
        existing_task_origins = origins_for(conn, user_id, "task", task_id)
        if not provenance_allowed(conn, user_id, existing_task_origins):
            continue
        add_origins(conn, user_id, "task", task_id, [new_origin])
        record_funnel_event(conn, user_id, "cross_chat_duplicates_merged")
        return {
            "merged_into": "task",
            "task_id": task_id,
            "title": str(trow["title"] or cand.title),
            "additional_chat_title": chat_title or str(chat_id),
            "cross_chat": True,
            "added_origin": new_origin,
        }

    return None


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
        merged_duplicates: list[dict[str, Any]] = []
        if not extraction.is_noise and extraction.candidates:
            origins = [{"kind": "message", "id": msg_id, "scope": "source"}]
            chat_title_eff = str(perm.get("chat_title") or clean_cid)
            for cand in extraction.candidates:
                merged = _find_and_merge_cross_chat_duplicate(
                    conn,
                    user_id=user_id,
                    cand=cand,
                    msg_id=msg_id,
                    chat_id=clean_cid,
                    chat_title=chat_title_eff,
                    platform=platform,
                    now=now,
                )
                if merged is not None:
                    merged_duplicates.append(merged)
                    continue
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
                    "source_chat_title": chat_title_eff,
                    "source_platform": platform,
                    "source_message_id": msg_id,
                    "source_count": 1,
                    "additional_sources": [],
                    "context_origins": origins,
                    "created_at": now,
                    "status": "pending",
                }
                conn.execute(
                    "INSERT INTO brain_proposals (id, user_id, kind, payload_json, status, created_at) "
                    "VALUES (?, ?, 'create_task', ?, 'pending', ?)",
                    (prop_id, user_id, json.dumps(payload, ensure_ascii=False), now),
                )
                add_origins(conn, user_id, "proposal", prop_id, origins)
                record_funnel_event(conn, user_id, "chat_candidates_extracted")
                staged_proposals.append(payload)

        if perm["chat_mode"] == "read_only":
            return {
                "early": ChatIngestionResult(
                    status="processed_read_only",
                    chat_mode="read_only",
                    permission=perm,
                    stored_message_id=msg_id,
                    extracted_proposals=staged_proposals,
                    merged_duplicates=merged_duplicates,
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
            "merged_duplicates": merged_duplicates,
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
    merged_duplicates = prepared.get("merged_duplicates") or []
    chat_mode = perm["chat_mode"]

    if not decision.should_reply:
        return ChatIngestionResult(
            status="processed_no_reply",
            chat_mode=chat_mode,
            permission=perm,
            stored_message_id=msg_id,
            extracted_proposals=staged_proposals,
            merged_duplicates=merged_duplicates,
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
            record_funnel_event(conn, user_id, "drafts_created")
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
                merged_duplicates=merged_duplicates,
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
                merged_duplicates=merged_duplicates,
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
            record_funnel_event(conn, user_id, "auto_replies_rate_limited")
            draft_row = conn.execute(
                "SELECT * FROM chat_reply_drafts WHERE id=?", (draft_id,)
            ).fetchone()
            return ChatIngestionResult(
                status="auto_reply_rate_limited",
                chat_mode="auto_reply",
                permission=perm,
                stored_message_id=msg_id,
                extracted_proposals=staged_proposals,
                merged_duplicates=merged_duplicates,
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
        record_funnel_event(conn, user_id, "auto_replies_sent")
        draft_row = conn.execute(
            "SELECT * FROM chat_reply_drafts WHERE id=?", (draft_id,)
        ).fetchone()
        return ChatIngestionResult(
            status="auto_reply_ready",
            chat_mode="auto_reply",
            permission=perm,
            stored_message_id=msg_id,
            extracted_proposals=staged_proposals,
            merged_duplicates=merged_duplicates,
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


from app.chat_attachments import (  # noqa: E402, F401
    aprocess_incoming_chat_attachment,
    check_chat_attachment_permission,
    process_incoming_chat_attachment,
)
