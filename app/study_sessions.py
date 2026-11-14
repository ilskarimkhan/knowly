"""Manual study records reduce estimates without automatically completing tasks."""

import hashlib
import json
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException

from app.db import changed, revision
from app.privacy import active
from app.tasks import view


def _binding(c, user, binding):
    if binding is not None:
        from app.telegram_navigation import access

        if (
            not isinstance(binding, (tuple, list))
            or len(binding) != 2
            or not access(c, user, *binding)
        ):
            raise HTTPException(403, "Private chat no longer bound")


def _progress(task):
    return {
        "estimated_minutes": task["minutes"],
        "studied_minutes": task["studied_minutes"],
        "credited_minutes": task["credited_minutes"],
        "remaining_minutes": task["remaining_minutes"],
    }


def progress(c, user, task_id):
    active(c, user)
    return _progress(view(c, user, task_id))


def _receipt(c, user, row, current, task=None, latest_id=None):
    task = task or view(c, user, row["task_id"])
    if latest_id is None:
        latest = c.execute(
            "SELECT id FROM study_sessions WHERE user_id=? AND task_id=? AND voided_revision IS NULL ORDER BY recorded_revision DESC,id DESC LIMIT 1",
            (user, row["task_id"]),
        ).fetchone()
        latest_id = latest["id"] if latest else ""

    task_source_type = "direct"
    task_source_id = None
    if task.get("message_id"):
        task_source_type = "message"
        task_source_id = task["message_id"]
    else:
        doc = c.execute(
            "SELECT document_id FROM task_lineage WHERE user_id=? AND task_id=? LIMIT 1",
            (user, row["task_id"]),
        ).fetchone()
        if doc:
            task_source_type = "document"
            task_source_id = doc["document_id"]

    return {
        "session_id": row["id"],
        "task_id": row["task_id"],
        "task_title": task.get("title", ""),
        "task_subject": task.get("subject", "General"),
        "task_deadline": task.get("deadline", ""),
        "task_source_type": task_source_type,
        "task_source_id": task_source_id,
        "minutes": row["minutes"],
        "credited_minutes": row["credited_minutes"],
        "created_at": row["created_at"],
        "status": "voided" if row["voided_revision"] is not None else "recorded",
        "recorded_revision": row["recorded_revision"],
        "revision": current,
        "void_available": bool(
            row["voided_revision"] is None
            and current == row["recorded_revision"]
            and latest_id == row["id"]
        ),
        "progress": _progress(task),
    }


def record(c, user, task_id, minutes, expected_revision, request_id, binding=None):
    current = revision(c, user)
    from app.study_progress_sync import require_session_write

    require_session_write(c, user)
    _binding(c, user, binding)
    task = view(c, user, task_id)
    if (
        type(minutes) is not int
        or not 1 <= minutes <= 480
        or type(expected_revision) is not int
        or expected_revision < 0
        or not isinstance(request_id, str)
        or not 1 <= len(request_id) <= 200
    ):
        raise HTTPException(422, "Invalid study session request")
    fingerprint = hashlib.sha256(
        json.dumps([task_id, minutes, expected_revision], separators=(",", ":")).encode()
    ).hexdigest()
    old = c.execute(
        "SELECT * FROM study_sessions WHERE user_id=? AND request_id=?", (user, request_id)
    ).fetchone()
    if old:
        if old["fingerprint"] != fingerprint:
            raise HTTPException(409, "Study request ID already used for different input")
        return _receipt(c, user, old, current, task)
    if current != expected_revision:
        raise HTTPException(409, {"code": "TASK_REVISION_CONFLICT", "revision": current})
    if task["status"] != "scheduled":
        raise HTTPException(409, "Only scheduled tasks accept study records")
    ident = str(uuid4())
    c.execute(
        "INSERT INTO study_sessions VALUES(?,?,?,?,?,?,?,?,NULL,?)",
        (
            ident,
            user,
            task_id,
            request_id,
            fingerprint,
            minutes,
            min(minutes, task["remaining_minutes"]),
            current + 1,
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    after = changed(c, user, "task.study_recorded", task_id)
    row = c.execute(
        "SELECT * FROM study_sessions WHERE id=? AND user_id=?", (ident, user)
    ).fetchone()
    return _receipt(c, user, row, after)


def void(c, user, session_id, expected_revision, binding=None):
    current = revision(c, user)
    from app.study_progress_sync import require_session_write

    require_session_write(c, user)
    _binding(c, user, binding)
    row = c.execute(
        "SELECT * FROM study_sessions WHERE id=? AND user_id=?", (session_id, user)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Study session not found")
    if type(expected_revision) is not int or expected_revision < 0:
        raise HTTPException(422, "Invalid revision")
    task = view(c, user, row["task_id"])
    if row["voided_revision"] is not None:
        return _receipt(c, user, row, current, task)
    latest = c.execute(
        "SELECT id FROM study_sessions WHERE user_id=? AND task_id=? AND voided_revision IS NULL ORDER BY recorded_revision DESC,id DESC LIMIT 1",
        (user, row["task_id"]),
    ).fetchone()
    if (
        current != expected_revision
        or current != row["recorded_revision"]
        or not latest
        or latest["id"] != session_id
    ):
        raise HTTPException(409, "Task or plan changed; session can no longer be voided")
    c.execute(
        "UPDATE study_sessions SET voided_revision=? WHERE id=? AND user_id=?",
        (current + 1, session_id, user),
    )
    after = changed(c, user, "task.study_voided", row["task_id"])
    result = dict(row)
    result["voided_revision"] = after
    return _receipt(c, user, result, after)


def list_sessions(c, user, task_id, page=0):
    from app.study_progress_sync import history_available

    active(c, user)
    if type(page) is not int or not 0 <= page <= 100000:
        raise HTTPException(422, "Invalid study history page")
    task = view(c, user, task_id)
    rows = c.execute(
        "SELECT * FROM study_sessions WHERE user_id=? AND task_id=? ORDER BY recorded_revision DESC,id DESC LIMIT 21 OFFSET ?",
        (user, task_id, page * 20),
    ).fetchall()
    latest = c.execute(
        "SELECT id FROM study_sessions WHERE user_id=? AND task_id=? AND voided_revision IS NULL ORDER BY recorded_revision DESC,id DESC LIMIT 1",
        (user, task_id),
    ).fetchone()
    latest_id = latest["id"] if latest else ""
    task_source_type = "direct"
    task_source_id = None
    if task.get("message_id"):
        task_source_type = "message"
        task_source_id = task["message_id"]
    else:
        doc = c.execute(
            "SELECT document_id FROM task_lineage WHERE user_id=? AND task_id=? LIMIT 1",
            (user, task_id),
        ).fetchone()
        if doc:
            task_source_type = "document"
            task_source_id = doc["document_id"]

    return {
        "task_id": task_id,
        "task_title": task.get("title", ""),
        "task_subject": task.get("subject", "General"),
        "task_deadline": task.get("deadline", ""),
        "task_source_type": task_source_type,
        "task_source_id": task_source_id,
        "revision": task["revision"],
        "progress": _progress(task),
        "sessions": [
            _receipt(c, user, row, task["revision"], task, latest_id) for row in rows[:20]
        ],
        "page": page,
        "has_more": len(rows) > 20,
        "history_available": history_available(c, user),
    }
