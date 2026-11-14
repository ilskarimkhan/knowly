"""Bounded task actions. Undo never restores content, originals or old permissions."""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException

from app.db import changed, revision
from app.service import set_status
from app.tasks import view


def _binding(c, user, binding):
    if binding is not None:
        from app.telegram_ui import bound

        if (
            not isinstance(binding, (tuple, list))
            or len(binding) != 2
            or not bound(c, user, *binding)
        ):
            raise HTTPException(403, "Private chat no longer bound")


def _state(task):
    return {
        "status": task.get("status"),
        "not_before": task.get("not_before"),
        "deadline": task.get("deadline"),
        "minutes": task.get("minutes"),
        "title": task.get("title"),
        "subject": task.get("subject"),
    }


def _guard(task):
    content = {
        key: value
        for key, value in task.items()
        if key
        not in (
            "revision",
            "study_materials_may_be_outdated",
            "studied_minutes",
            "credited_minutes",
            "remaining_minutes",
        )
    }
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _receipt(row, current):
    return {
        "action_id": row["id"],
        "task_id": row["task_id"],
        "kind": row["kind"],
        "status": "undone" if row["undone_revision"] is not None else "applied",
        "revision": current,
        "after_revision": row["after_revision"],
        "undo_available": bool(
            row["changed"] and row["undone_revision"] is None and current == row["after_revision"]
        ),
    }


def _restorable(c, user, task):
    if not task["message_id"]:
        return
    from app.source_revisions import require_current_message

    detail = require_current_message(c, user, task["message_id"])
    if (
        detail
        and c.execute(
            "SELECT 1 FROM tasks t JOIN messages m ON m.id=t.message_id AND m.user_id=t.user_id JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id LEFT JOIN task_details td ON td.task_id=t.id AND td.user_id=t.user_id WHERE t.user_id=? AND m.source_id=? AND d.external_id=? AND d.channel_id=? AND t.id<>? AND (td.status IS NULL OR td.status NOT IN ('completed','cancelled')) LIMIT 1",
            (user, detail["source_id"], detail["external_id"], detail["channel_id"], task["id"]),
        ).fetchone()
    ):
        # set_status('scheduled') cancels peers. Bounded undo records one task;
        # another active source revision must be reviewed through its own flow.
        raise HTTPException(409, "Another source revision requires review")


def _write(c, user, task, target):
    # Restore any corrected task fields if present in target
    corrections = {}
    if "deadline" in target and target["deadline"] != task.get("deadline"):
        corrections["deadline"] = target["deadline"]
    target_minutes = target.get("duration_minutes") or target.get("minutes")
    if target_minutes is not None and target_minutes != task.get("minutes"):
        corrections["duration_minutes"] = target_minutes
    if "title" in target and target["title"] != task.get("title"):
        corrections["title"] = target["title"]
    if "subject" in target and target["subject"] != task.get("subject"):
        corrections["subject"] = target["subject"]

    if corrections:
        from app.tasks import TaskCorrection, correct

        correct(
            c, user, task["id"], TaskCorrection(expected_revision=revision(c, user), **corrections)
        )

    if target.get("status") == "scheduled" and task["status"] != "scheduled":
        _restorable(c, user, task)
    if "not_before" in target and target["not_before"] != task.get("not_before"):
        c.execute(
            "INSERT INTO task_details VALUES(?,?,?,?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET not_before=excluded.not_before",
            (
                task["id"],
                user,
                task["status"],
                task["subject"],
                task["exam_weight"],
                task["confidence"],
                target["not_before"],
            ),
        )
    target_status = "cancelled" if target.get("status") == "deleted" else target.get("status")
    if target_status and target_status != task["status"]:
        set_status(c, user, task["id"], target_status)
    elif target.get("not_before") != task.get("not_before") or corrections:
        changed(c, user, "task.updated", task["id"])


def record_proposal_action_receipt(c, user, task_id, kind, before_task, after_task, request_id):
    """Record an idempotent, undoable receipt for applied proposal actions."""
    existing = c.execute(
        "SELECT id FROM task_action_receipts WHERE user_id=? AND request_id=?",
        (user, request_id),
    ).fetchone()
    if existing:
        return existing["id"]
    before_state = _state(before_task) if before_task else {"status": "deleted", "not_before": None}
    after_state = _state(after_task)
    after_guard = _guard(after_task)
    ident = str(uuid4())
    fingerprint = hashlib.sha256(
        json.dumps({"task": task_id, "kind": kind, "request": request_id}, sort_keys=True).encode()
    ).hexdigest()
    c.execute(
        "INSERT INTO task_action_receipts VALUES(?,?,?,?,?,?,?,?,?,?,NULL,1,?) "
        "ON CONFLICT(user_id,request_id) DO UPDATE SET after_revision=excluded.after_revision",
        (
            ident,
            user,
            task_id,
            request_id,
            fingerprint,
            kind,
            json.dumps(before_state),
            json.dumps(after_state),
            after_guard,
            after_task["revision"],
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    return ident


def perform(c, user, task_id, kind, expected_revision, request_id, not_before=None, binding=None):
    """Caller supplies one write transaction. Idempotency is account/request scoped."""
    current = revision(c, user)
    _binding(c, user, binding)
    task = view(c, user, task_id)
    if (
        kind not in ("postpone", "clear_postpone", "complete", "restore", "cancel")
        or type(expected_revision) is not int
        or expected_revision < 0
    ):
        raise HTTPException(422, "Invalid task action")
    if not isinstance(request_id, str) or not 1 <= len(request_id) <= 200:
        raise HTTPException(422, "Invalid action request ID")
    start = None
    if kind == "postpone":
        try:
            start = (
                datetime.fromisoformat(not_before.replace("Z", "+00:00"))
                if isinstance(not_before, str)
                else not_before
            )
            if not isinstance(start, datetime) or start.tzinfo is None:
                raise ValueError()
            start = start.astimezone(timezone.utc)
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(422, "Timezone-aware start is required") from None
    elif not_before is not None:
        raise HTTPException(422, "Only postpone accepts a start time")
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "task": task_id,
                "kind": kind,
                "revision": expected_revision,
                "not_before": start.isoformat() if start else None,
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    prior = c.execute(
        "SELECT * FROM task_action_receipts WHERE user_id=? AND request_id=?", (user, request_id)
    ).fetchone()
    if prior:
        if prior["fingerprint"] != fingerprint:
            raise HTTPException(409, "Action request ID already used for different input")
        result = _receipt(prior, current)
        if result["undo_available"]:
            result["undo_available"] = _guard(task) == prior["after_guard"]
        return result
    if current != expected_revision:
        raise HTTPException(409, {"code": "TASK_REVISION_CONFLICT", "revision": current})
    if task["status"] not in ("scheduled", "completed", "cancelled"):
        raise HTTPException(409, "Task requires review")
    before, target = _state(task), _state(task)
    if kind == "postpone":
        if (
            task["status"] != "scheduled"
            or start <= datetime.now(timezone.utc)
            or start >= datetime.fromisoformat(task["deadline"])
            or start + timedelta(minutes=task["remaining_minutes"])
            > datetime.fromisoformat(task["deadline"])
        ):
            raise HTTPException(422, "Remaining task duration must fit before the hard deadline")
        target["not_before"] = start.isoformat()
    elif kind == "clear_postpone":
        if task["status"] != "scheduled":
            raise HTTPException(409, "Only scheduled tasks can have their start constraint cleared")
        target["not_before"] = None
    elif kind == "cancel":
        target["status"] = "cancelled"
    elif kind == "complete":
        target["status"] = "completed"
    else:
        target["status"] = "scheduled"
    mutated = target != before
    if mutated:
        _write(c, user, task, target)
    after = view(c, user, task_id)
    ident = str(uuid4())
    c.execute(
        "INSERT INTO task_action_receipts VALUES(?,?,?,?,?,?,?,?,?,?,NULL,?,?)",
        (
            ident,
            user,
            task_id,
            request_id,
            fingerprint,
            kind,
            json.dumps(before),
            json.dumps(_state(after)),
            _guard(after),
            after["revision"],
            int(mutated),
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    row = c.execute(
        "SELECT * FROM task_action_receipts WHERE id=? AND user_id=?", (ident, user)
    ).fetchone()
    return _receipt(row, after["revision"])


def undo(c, user, action_id, expected_revision, binding=None):
    """Undo the latest supported action only, while account and task still match."""
    current = revision(c, user)
    _binding(c, user, binding)
    row = c.execute(
        "SELECT * FROM task_action_receipts WHERE id=? AND user_id=?", (action_id, user)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Task action not found")
    if row["undone_revision"] is not None:
        return _receipt(row, current)
    if (
        type(expected_revision) is not int
        or current != expected_revision
        or current != row["after_revision"]
        or not row["changed"]
    ):
        raise HTTPException(409, "Task or plan changed; undo is no longer available")
    task = view(c, user, row["task_id"])
    if _state(task) != json.loads(row["after_state"]) or _guard(task) != row["after_guard"]:
        raise HTTPException(409, "Task no longer matches this action")
    latest = c.execute(
        "SELECT id FROM task_action_receipts WHERE user_id=? AND changed=1 ORDER BY after_revision DESC,id DESC LIMIT 1",
        (user,),
    ).fetchone()
    if not latest or latest["id"] != action_id:
        raise HTTPException(409, "Only the latest task action can be undone")
    _write(c, user, task, json.loads(row["before_state"]))
    result_revision = revision(c, user)
    c.execute(
        "UPDATE task_action_receipts SET undone_revision=? WHERE id=? AND user_id=?",
        (result_revision, action_id, user),
    )
    result = dict(row)
    result["undone_revision"] = result_revision
    return _receipt(result, result_revision)


def latest(c, user, task_id=None):
    query = "SELECT * FROM task_action_receipts WHERE user_id=? AND changed=1 ORDER BY after_revision DESC,id DESC LIMIT 1"
    row = c.execute(query, (user,)).fetchone()
    if not row or (task_id is not None and row["task_id"] != task_id):
        return None
    current = c.execute("SELECT revision FROM user_state WHERE user_id=?", (user,)).fetchone()
    result = _receipt(row, current["revision"] if current else 0)
    if result["undo_available"]:
        result["undo_available"] = _guard(view(c, user, row["task_id"])) == row["after_guard"]
    return result
