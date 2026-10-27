"""Manual task corrections preserve source lineage and require a fresh revision."""

import json
from datetime import datetime, timezone

from fastapi import HTTPException
from pydantic import Field, field_validator, model_validator

from app.db import changed, revision
from app.models import Model, Task
from app.study_progress import SELECT_FIELDS as PROGRESS_FIELDS


class TaskCorrection(Model):
    expected_revision: int = Field(ge=0)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    duration_minutes: int | None = Field(default=None, ge=5, le=480)
    deadline: datetime | None = None
    subject: str | None = Field(default=None, max_length=100)
    exam_weight: float | None = Field(default=None, ge=0, le=1)
    not_before: datetime | None = None

    @model_validator(mode="after")
    def non_null_fields(self):
        for name in self.model_fields_set - {"not_before", "expected_revision"}:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self

    @field_validator("deadline", "not_before")
    @classmethod
    def aware(cls, value):
        if value is not None:
            if value.tzinfo is None:
                raise ValueError("Timezone required")
            return value.astimezone(timezone.utc)
        return value


def view(c, user, ident):
    from app.study_progress_sync import require_known_progress

    require_known_progress(c, user, ident)
    # One statement gives fields and CAS revision the same PostgreSQL snapshot.
    # Separate SELECTs under READ COMMITTED could pair old fields with a new revision.
    row = c.execute(
        "SELECT t.*,"
        + PROGRESS_FIELDS
        + ",COALESCE(d.status,CASE WHEN t.message_id IS NULL THEN 'scheduled' ELSE 'needs_review' END) AS status,COALESCE(d.subject,'General') AS subject,COALESCE(d.exam_weight,0) AS exam_weight,COALESCE(d.confidence,1) AS confidence,d.not_before,COALESCE(s.revision,0) AS revision,EXISTS(SELECT 1 FROM resources r WHERE r.task_id=t.id AND r.user_id=t.user_id) AND COALESCE((SELECT max(ch.revision) FROM changes ch WHERE ch.user_id=t.user_id AND ch.entity_id=t.id AND ch.kind='task.content_updated'),0)>COALESCE((SELECT max(ch.revision) FROM changes ch WHERE ch.user_id=t.user_id AND ch.entity_id=t.id AND ch.kind='resources.ready'),0) AS study_materials_may_be_outdated FROM tasks t LEFT JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id LEFT JOIN user_state s ON s.user_id=t.user_id WHERE t.id=? AND t.user_id=?",
        (ident, user),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Task not found")
    result = dict(row)
    result["study_materials_may_be_outdated"] = bool(result["study_materials_may_be_outdated"])
    return result


def correct(c, user, ident, body):
    current = revision(c, user)
    existing = view(c, user, ident)
    if current != body.expected_revision:
        raise HTTPException(409, {"code": "TASK_REVISION_CONFLICT", "revision": current})
    fields = body.model_dump(exclude_unset=True, exclude={"expected_revision"})
    if not fields:
        raise HTTPException(422, "Provide at least one task field to correct")
    values = {
        "title": existing["title"],
        "duration_minutes": existing["minutes"],
        "deadline": existing["deadline"],
        "message_id": existing["message_id"],
        "subject": existing.get("subject", "General"),
        "exam_weight": existing.get("exam_weight", 0),
        **{k: v for k, v in fields.items() if k != "not_before"},
    }
    validated = Task.model_validate(values)
    not_before = fields.get("not_before", existing.get("not_before"))
    if isinstance(not_before, str):
        not_before = datetime.fromisoformat(not_before.replace("Z", "+00:00"))
    if not_before is not None and not_before >= validated.deadline:
        raise HTTPException(422, "not_before must precede deadline")
    normalized = validated.model_dump(mode="json")
    normalized["not_before"] = not_before.isoformat() if not_before else None
    previous = Task.model_validate(
        {
            "title": existing["title"],
            "duration_minutes": existing["minutes"],
            "deadline": existing["deadline"],
            "message_id": existing["message_id"],
            "subject": existing.get("subject", "General"),
            "exam_weight": existing.get("exam_weight", 0),
        }
    ).model_dump(mode="json")
    previous["not_before"] = existing.get("not_before")
    if previous["not_before"]:
        previous["not_before"] = (
            datetime.fromisoformat(previous["not_before"].replace("Z", "+00:00"))
            .astimezone(timezone.utc)
            .isoformat()
        )
    modified = {key for key in fields if normalized[key] != previous.get(key)}
    if not modified:
        return existing
    c.execute(
        "UPDATE tasks SET title=?,minutes=?,deadline=? WHERE id=? AND user_id=?",
        (validated.title, validated.duration_minutes, validated.deadline.isoformat(), ident, user),
    )
    c.execute(
        "INSERT INTO task_details VALUES(?,?,?,?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET subject=excluded.subject,exam_weight=excluded.exam_weight,not_before=excluded.not_before",
        (
            ident,
            user,
            existing["status"],
            validated.subject,
            validated.exam_weight,
            existing["confidence"],
            normalized["not_before"],
        ),
    )
    evidence = c.execute(
        "SELECT corrected_fields FROM task_evidence WHERE task_id=? AND user_id=?", (ident, user)
    ).fetchone()
    if evidence:
        corrected = sorted(set(json.loads(evidence["corrected_fields"])) | modified)
        c.execute(
            "UPDATE task_evidence SET corrected_fields=? WHERE task_id=? AND user_id=?",
            (json.dumps(corrected), ident, user),
        )
    evidence = c.execute(
        "SELECT corrected_fields FROM source_task_evidence WHERE task_id=? AND user_id=?",
        (ident, user),
    ).fetchone()
    if evidence:
        corrected = sorted(set(json.loads(evidence["corrected_fields"])) | modified)
        c.execute(
            "UPDATE source_task_evidence SET corrected_fields=? WHERE task_id=? AND user_id=?",
            (json.dumps(corrected), ident, user),
        )
    changed(
        c,
        user,
        "task.content_updated" if modified & {"title", "subject"} else "task.updated",
        ident,
    )
    return view(c, user, ident)
