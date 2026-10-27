"""Canonical progress aggregates on devices; local ledgers never silently merge."""

from typing import Literal

from fastapi import HTTPException
from pydantic import Field, StrictInt, model_validator

from app.models import Model
from app.runtime import node_role


class StudyProgress(Model):
    version: Literal[1] = 1
    studied_minutes: StrictInt = Field(ge=0, le=2147483647)
    credited_minutes: StrictInt = Field(ge=0, le=2147483647)

    @model_validator(mode="after")
    def bounded_credit(self):
        if self.credited_minutes > self.studied_minutes:
            raise ValueError("Credited work cannot exceed recorded study time")
        return self


def guard_local_writes(c, user):
    """Device aggregates are read-only until a durable session sync exists."""
    if node_role() != "device":
        return
    linked = c.execute("SELECT 1 FROM sync_settings WHERE user_id=?", (user,)).fetchone()
    mirrored = c.execute(
        "SELECT 1 FROM device_task_progress WHERE user_id=? LIMIT 1", (user,)
    ).fetchone()
    # Turning synchronization off does not convert canonical totals into a
    # safely mergeable local history. Use a separate unlinked local profile.
    if linked or mirrored:
        raise HTTPException(409, {"code": "STUDY_SESSIONS_CANONICAL_ONLY"})


def guard_enable(c, user):
    if (
        node_role() == "device"
        and c.execute("SELECT 1 FROM study_sessions WHERE user_id=? LIMIT 1", (user,)).fetchone()
    ):
        raise HTTPException(409, {"code": "LOCAL_STUDY_SESSIONS_REQUIRE_SEPARATE_PROFILE"})


require_session_write = guard_local_writes


def history_available(c, user):
    """A device aggregate is not a local copy of the canonical session ledger."""
    try:
        guard_local_writes(c, user)
    except HTTPException as error:
        if (
            isinstance(error.detail, dict)
            and error.detail.get("code") == "STUDY_SESSIONS_CANONICAL_ONLY"
        ):
            return False
        raise
    return True


def require_known_progress(c, user, task_id=None):
    """A protocol-2 cache is unknown progress, not an authoritative zero."""
    if node_role() != "device":
        return
    sql = "SELECT 1 FROM sync_entities e JOIN tasks t ON t.id=e.entity_id AND t.user_id=e.user_id LEFT JOIN device_task_progress p ON p.user_id=t.user_id AND p.task_id=t.id WHERE e.user_id=? AND e.entity_type='task' AND e.version>0 AND e.deleted=0 AND p.task_id IS NULL"
    args = (user,)
    if task_id is not None:
        sql += " AND t.id=?"
        args += (task_id,)
    if c.execute(sql + " LIMIT 1", args).fetchone():
        raise HTTPException(409, {"code": "SYNC_PROGRESS_UPGRADE_REQUIRED"})


def progress_snapshot(c, user, task_id):
    row = c.execute(
        "SELECT COALESCE(p.studied_minutes,(SELECT COALESCE(sum(s.minutes),0) FROM study_sessions s WHERE s.user_id=t.user_id AND s.task_id=t.id AND s.voided_revision IS NULL)) AS studied_minutes,COALESCE(p.credited_minutes,(SELECT COALESCE(sum(s.credited_minutes),0) FROM study_sessions s WHERE s.user_id=t.user_id AND s.task_id=t.id AND s.voided_revision IS NULL)) AS credited_minutes FROM tasks t LEFT JOIN device_task_progress p ON p.user_id=t.user_id AND p.task_id=t.id WHERE t.user_id=? AND t.id=?",
        (user, task_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Task not found")
    return StudyProgress(**dict(row)).model_dump(mode="json")


def apply_progress(c, user, remote):
    """Only downloaded canonical task snapshots can change this projection."""
    if node_role() != "device":
        return
    if remote["entity_type"] != "task":
        return
    from app.db import changed, revision

    revision(c, user)
    ident, seq = remote["entity_id"], remote["seq"]
    if type(seq) is not int or seq < 0:
        raise HTTPException(409, "Invalid progress sequence")
    if remote["deleted"]:
        return  # Task deletion cascades after entity CAS succeeds.
    payload = remote["payload"]
    if not isinstance(payload, dict) or not isinstance(payload.get("progress"), dict):
        raise HTTPException(409, {"code": "SYNC_PROGRESS_UPGRADE_REQUIRED"})
    if type(payload["progress"].get("version")) is not int or payload["progress"]["version"] != 1:
        raise HTTPException(409, "Invalid canonical progress snapshot")
    try:
        progress = StudyProgress.model_validate(payload["progress"])
    except ValueError:
        raise HTTPException(409, "Invalid canonical progress snapshot") from None
    if not c.execute("SELECT 1 FROM tasks WHERE user_id=? AND id=?", (user, ident)).fetchone():
        return  # First pull creates the parent before applying the mirror again.
    if c.execute(
        "SELECT 1 FROM study_sessions WHERE user_id=? AND task_id=? LIMIT 1", (user, ident)
    ).fetchone():
        raise HTTPException(409, {"code": "LOCAL_STUDY_SESSIONS_REQUIRE_SEPARATE_PROFILE"})
    previous = c.execute(
        "SELECT studied_minutes,credited_minutes FROM device_task_progress WHERE user_id=? AND task_id=?",
        (user, ident),
    ).fetchone()
    updated = c.execute(
        "INSERT INTO device_task_progress VALUES(?,?,?,?,?) ON CONFLICT(user_id,task_id) DO UPDATE SET studied_minutes=excluded.studied_minutes,credited_minutes=excluded.credited_minutes,seq=excluded.seq WHERE device_task_progress.seq<excluded.seq",
        (user, ident, progress.studied_minutes, progress.credited_minutes, seq),
    )
    if updated.rowcount == 1 and (
        previous is None
        or previous["studied_minutes"] != progress.studied_minutes
        or previous["credited_minutes"] != progress.credited_minutes
    ):
        # Progress can arrive while task content remains conflicted. Invalidate
        # saved plan reservations/old undo without creating a task upload loop.
        changed(c, user, "sync.progress", ident)
