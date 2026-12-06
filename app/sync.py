"""Account-bound, explicit synchronization. Supabase remains the canonical server store.

Devices never receive a DB DSN/service-role key. Entity CAS and durable receipts
prevent silent overwrites and duplicate delivery; tombstones prevent resurrection.
"""

import asyncio
import base64
import hashlib
import json
import os
import time
from typing import Literal
from uuid import UUID, uuid4

import httpx
from fastapi import HTTPException
from pydantic import Field, ValidationError, field_validator, model_validator

from app.db import changed, db, revision
from app.models import Model, Schedule, StudyPack, Task
from app.runtime import node_role, require_network

PROTOCOL = 5

Entity = Literal["task", "timetable", "document", "resource", "subject", "topic", "card"]


class Operation(Model):
    id: UUID
    entity_type: Entity
    entity_id: str = Field(min_length=1, max_length=100)
    base_version: int = Field(ge=0)
    payload: dict
    deleted: bool = False
    original_b64: str | None = Field(default=None, max_length=14 * 1024 * 1024)

    @field_validator("entity_id")
    @classmethod
    def valid_id(cls, value):
        if value != "default":
            UUID(value)
        return value

    @model_validator(mode="after")
    def entity_key(self):
        if self.entity_type == "timetable":
            if self.entity_id != "default":
                raise ValueError("Timetable id must be default")
        else:
            UUID(self.entity_id)
        return self


class TaskData(Model):
    task: Task
    status: Literal["scheduled", "completed", "cancelled", "needs_review"]
    not_before: str | None = None
    provenance: dict | None = None
    progress: dict | None = None


class DocumentData(Model):
    name: str = Field(min_length=1, max_length=200)
    kind: Literal["txt", "pdf", "docx", "pptx", "xlsx", "png", "jpg", "jpeg", "vtt", "srt"]
    text: str = Field(max_length=200000)
    preview: dict
    ai_allowed: bool = True
    provenance: dict | None = None

    @model_validator(mode="after")
    def caption_rights(self):
        if self.kind in ("vtt", "srt") and self.preview.get("caption_rights_confirmed") is not True:
            raise ValueError("Caption rights confirmation is required")
        return self


def validate_document(payload):
    try:
        return DocumentData.model_validate(payload)
    except ValidationError:
        raise HTTPException(
            422, "Invalid document data or missing caption rights confirmation"
        ) from None


class ResourceData(Model):
    id: UUID
    content: StudyPack
    provenance: dict | None = None


class SubjectData(Model):
    name: str = Field(min_length=1, max_length=120)
    created_at: float | None = None


class TopicData(Model):
    subject_id: UUID
    name: str = Field(min_length=1, max_length=120)
    created_at: float | None = None


class ReviewRecord(Model):
    id: UUID
    request_id: str = Field(min_length=1, max_length=100)
    fingerprint: str = Field(min_length=1, max_length=100)
    rating: Literal["again", "hard", "good", "easy"]
    reviewed_at: float
    result: dict


class LinkedReference(Model):
    task_id: UUID
    resource_id: UUID
    question_hash: str = Field(min_length=64, max_length=64)


class CardData(Model):
    topic_id: UUID
    kind: Literal["mistake", "flashcard"]
    prompt: str | None = Field(default=None, max_length=20000)
    answer: str | None = Field(default=None, max_length=20000)
    note: str = Field(default="", max_length=20000)
    due_at: float
    box: int = Field(ge=0, le=6)
    archived: bool = False
    created_at: float | None = None
    linked: LinkedReference | None = None
    reviews: list[ReviewRecord] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_card_content(self):
        if self.linked is None:
            if not self.prompt or not self.prompt.strip():
                raise ValueError("Manual card requires non-empty prompt")
            if not self.answer or not self.answer.strip():
                raise ValueError("Manual card requires non-empty answer")
        return self


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def snapshot(c, user, kind, ident):
    from app.provenance import snapshot_origins

    if kind == "task":
        from app.study_progress_sync import progress_snapshot

        row = c.execute(
            "SELECT t.*,d.status,d.subject,d.exam_weight,d.not_before FROM tasks t JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id WHERE t.user_id=? AND t.id=?",
            (user, ident),
        ).fetchone()
        if row:
            return {
                "task": {
                    "title": row["title"],
                    "duration_minutes": row["minutes"],
                    "deadline": row["deadline"],
                    "subject": row["subject"],
                    "exam_weight": row["exam_weight"],
                    "message_id": None,
                },
                "status": row["status"],
                "not_before": row["not_before"],
                "provenance": snapshot_origins(c, user, "task", ident),
                "progress": progress_snapshot(c, user, ident),
            }
    elif kind == "timetable":
        from app.planner import load_schedule

        if c.execute("SELECT 1 FROM schedules WHERE user_id=?", (user,)).fetchone():
            return load_schedule(c, user).model_dump(mode="json")
    elif kind == "document":
        row = c.execute(
            "SELECT * FROM documents WHERE user_id=? AND id=?", (user, ident)
        ).fetchone()
        if row:
            return {
                "name": row["name"],
                "kind": row["kind"],
                "text": row["text"],
                "preview": json.loads(row["preview"]),
                "ai_allowed": _document_permission(c, user, ident),
                "provenance": snapshot_origins(c, user, "document", ident),
            }
    elif kind == "resource":
        row = c.execute(
            "SELECT * FROM resources WHERE user_id=? AND task_id=?", (user, ident)
        ).fetchone()
        if row:
            return {
                "id": row["id"],
                "content": json.loads(row["content"]),
                "provenance": snapshot_origins(c, user, "resource", row["id"]),
            }
    elif kind == "subject":
        row = c.execute(
            "SELECT name, created_at FROM learning_subjects WHERE user_id=? AND id=?",
            (user, ident),
        ).fetchone()
        if row:
            return {
                "name": row["name"],
                "created_at": row["created_at"],
            }
    elif kind == "topic":
        row = c.execute(
            "SELECT subject_id, name, created_at FROM learning_topics WHERE user_id=? AND id=?",
            (user, ident),
        ).fetchone()
        if row:
            return {
                "subject_id": row["subject_id"],
                "name": row["name"],
                "created_at": row["created_at"],
            }
    elif kind == "card":
        row = c.execute(
            "SELECT topic_id, kind, prompt, answer, note, created_at, due_at, box, archived FROM learning_cards WHERE user_id=? AND id=?",
            (user, ident),
        ).fetchone()
        if row:
            from app.learning_linked import LINKED_PROMPT

            link = c.execute(
                "SELECT task_id, resource_id, question_hash FROM learning_linked_cards WHERE user_id=? AND card_id=?",
                (user, ident),
            ).fetchone()
            reviews = [
                {
                    "id": r["id"],
                    "request_id": r["request_id"],
                    "fingerprint": r["fingerprint"],
                    "rating": r["rating"],
                    "reviewed_at": r["reviewed_at"],
                    "result": json.loads(r["result"])
                    if isinstance(r["result"], str)
                    else r["result"],
                }
                for r in c.execute(
                    "SELECT id, request_id, fingerprint, rating, reviewed_at, result FROM learning_reviews WHERE user_id=? AND card_id=? ORDER BY reviewed_at ASC, id ASC",
                    (user, ident),
                ).fetchall()
            ]
            is_linked = bool(link or row["prompt"] == LINKED_PROMPT)
            return {
                "topic_id": row["topic_id"],
                "kind": row["kind"],
                "prompt": None if is_linked else row["prompt"],
                "answer": None if is_linked else row["answer"],
                "note": "" if is_linked else row["note"],
                "created_at": row["created_at"],
                "due_at": row["due_at"],
                "box": row["box"],
                "archived": bool(row["archived"]),
                "linked": {
                    "task_id": link["task_id"],
                    "resource_id": link["resource_id"],
                    "question_hash": link["question_hash"],
                }
                if link
                else None,
                "reviews": reviews,
            }
    return None


def _document_permission(c, user, ident):
    # Preserve the explicit document flag separately from effective source
    # permissions. Source disable must not silently become a permanent raw deny.
    row = c.execute(
        "SELECT ai_allowed FROM document_policy WHERE user_id=? AND document_id=?", (user, ident)
    ).fetchone()
    return bool(row and row["ai_allowed"])


def record(c, user, kind, ident, seq, payload, deleted=False):
    old = c.execute(
        "SELECT version FROM sync_entities WHERE user_id=? AND entity_type=? AND entity_id=?",
        (user, kind, ident),
    ).fetchone()
    version = old["version"] if old else 0
    if node_role() == "device":
        # A new operation ID on every local edit also protects an in-flight upload from losing an edit.
        c.execute(
            "INSERT INTO sync_outbox VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id,entity_type,entity_id) DO UPDATE SET id=excluded.id,payload=excluded.payload,deleted=excluded.deleted",
            (str(uuid4()), user, kind, ident, version, dumps(payload or {}), int(deleted)),
        )
    else:
        c.execute(
            "INSERT INTO sync_entities VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id,entity_type,entity_id) DO UPDATE SET version=excluded.version,seq=excluded.seq,payload=excluded.payload,deleted=excluded.deleted",
            (user, kind, ident, version + 1, seq, dumps(payload or {}), int(deleted)),
        )


def capture(c, user, event, ident, seq):
    if event.startswith("source."):
        # Source permissions affect derived tasks, not only the direct document.
        # Resnapshot the account initially; narrow this only after measuring scale.
        seed(c, user)
        return
    if event.startswith("learning."):
        parts = event.split(".")
        if len(parts) >= 3 and parts[1] in ("subject", "topic", "card"):
            kind = parts[1]
            deleted = parts[2] == "deleted"
            payload = None if deleted else snapshot(c, user, kind, ident)
            record(c, user, kind, ident, seq, payload, deleted or payload is None)
            return
    if event in ("learning.renamed", "learning.deleted"):
        deleted = event == "learning.deleted"
        for kind, table in (("subject", "learning_subjects"), ("topic", "learning_topics")):
            if (
                c.execute(
                    f"SELECT 1 FROM {table} WHERE user_id=? AND id=?", (user, ident)
                ).fetchone()
                or deleted
            ):
                payload = None if deleted else snapshot(c, user, kind, ident)
                if payload or deleted:
                    record(c, user, kind, ident, seq, payload, deleted)
                    return
    kind = {
        "task": "task",
        "timetable": "timetable",
        "document": "document",
        "resources": "resource",
    }.get(event.split(".")[0])
    if kind:
        ident = "default" if kind == "timetable" else ident
        if ident:
            payload = snapshot(c, user, kind, ident)
            record(c, user, kind, ident, seq, payload, payload is None)


def seed(c, user):
    for kind, table, column in (
        ("subject", "learning_subjects", "id"),
        ("topic", "learning_topics", "id"),
        ("task", "tasks", "id"),
        ("document", "documents", "id"),
        ("resource", "resources", "task_id"),
        ("timetable", "schedules", "user_id"),
        ("card", "learning_cards", "id"),
    ):
        ids = [
            "default" if kind == "timetable" else row["ident"]
            for row in c.execute(
                f"SELECT {column} AS ident FROM {table} WHERE user_id=?", (user,)
            ).fetchall()
        ]
        for offset in range(0, len(ids), 100):
            _seed_batch(c, user, kind, ids[offset : offset + 100])


def _seed_batch(c, user, kind, ids):
    placeholders = ",".join("?" for _ in ids)
    args = (user, kind, *ids)
    existing_by_id = {
        row["entity_id"]: row
        for row in c.execute(
            "SELECT entity_id,payload,deleted FROM sync_entities WHERE user_id=? AND entity_type=? AND entity_id IN ("
            + placeholders
            + ")",
            args,
        ).fetchall()
    }
    local_by_id = {
        row["entity_id"]: row
        for row in c.execute(
            "SELECT entity_id,payload,deleted FROM sync_outbox WHERE user_id=? AND entity_type=? AND entity_id IN ("
            + placeholders
            + ")",
            args,
        ).fetchall()
    }
    for ident in ids:
        args = (user, kind, ident)
        existing = existing_by_id.get(ident)
        local = local_by_id.get(ident)
        payload = snapshot(c, user, kind, ident)
        if (
            local
            and node_role() == "device"
            and kind in ("task", "document")
            and not local["deleted"]
        ):
            old_payload = json.loads(local["payload"])
            if (
                not isinstance(old_payload.get("provenance"), dict)
                or old_payload["provenance"].get("version") != 1
            ):
                # New operation identity avoids reusing a pre-upgrade receipt
                # fingerprint. Unknown legacy origins remain fail-closed.
                c.execute(
                    "UPDATE sync_outbox SET id=?,payload=? WHERE user_id=? AND entity_type=? AND entity_id=?",
                    (str(uuid4()), dumps(payload), *args),
                )
        # Upgrade legacy snapshots and publish effective revocations, including
        # source changes. Ignore the envelope's observation revision when the
        # content/policy itself is unchanged, avoiding a self-induced loop.
        refresh = (
            existing
            and node_role() == "server"
            and (
                existing["deleted"]
                or policy_content(json.loads(existing["payload"])) != policy_content(payload)
            )
        )
        if (not existing and not local) or refresh:
            seq = changed(c, user, "sync.seed", ident)
            record(c, user, kind, ident, seq, payload)


def policy_content(payload):
    value = json.loads(dumps(payload))
    if isinstance(value, dict) and isinstance(value.get("provenance"), dict):
        value["provenance"].pop("policy_revision", None)
    return value


def state(c, user, kind, ident):
    row = c.execute(
        "SELECT * FROM sync_entities WHERE user_id=? AND entity_type=? AND entity_id=?",
        (user, kind, ident),
    ).fetchone()
    return (
        {
            "entity_type": kind,
            "entity_id": ident,
            "version": row["version"],
            "seq": row["seq"],
            "payload": json.loads(row["payload"]),
            "deleted": bool(row["deleted"]),
        }
        if row
        else {
            "entity_type": kind,
            "entity_id": ident,
            "version": 0,
            "seq": 0,
            "payload": {},
            "deleted": False,
        }
    )


def apply_data(c, user, kind, ident, payload, deleted):
    from app.provenance import apply_origins, retire_origin

    """Only validated allowlisted domain data; no credentials, jobs or auth records."""
    if kind == "timetable":
        if ident != "default":
            raise HTTPException(422, "Timetable id must be default")
        if deleted:
            c.execute("DELETE FROM schedule_details WHERE user_id=?", (user,))
            c.execute("DELETE FROM schedules WHERE user_id=?", (user,))
        else:
            body = Schedule.model_validate(payload)
            c.execute(
                "INSERT INTO schedules VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET timezone=excluded.timezone,slots=excluded.slots",
                (
                    user,
                    body.timezone,
                    dumps([s.model_dump(mode="json") for s in body.available_windows]),
                ),
            )
            c.execute(
                "INSERT INTO schedule_details VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET blocked=excluded.blocked,exceptions=excluded.exceptions",
                (
                    user,
                    dumps([s.model_dump(mode="json") for s in body.blocked_windows]),
                    dumps([s.model_dump(mode="json") for s in body.exceptions]),
                ),
            )
        return
    UUID(ident)
    table, column = {
        "task": ("tasks", "id"),
        "document": ("documents", "id"),
        "resource": ("resources", "task_id"),
        "subject": ("learning_subjects", "id"),
        "topic": ("learning_topics", "id"),
        "card": ("learning_cards", "id"),
    }[kind]
    collision = c.execute(f"SELECT user_id FROM {table} WHERE {column}=?", (ident,)).fetchone()
    if collision and collision["user_id"] != user:
        raise HTTPException(409, "Entity identifier unavailable")
    if deleted:
        if kind == "subject":
            c.execute("DELETE FROM learning_subjects WHERE user_id=? AND id=?", (user, ident))
        elif kind == "topic":
            c.execute(
                "DELETE FROM learning_task_topics WHERE user_id=? AND topic_id=?", (user, ident)
            )
            c.execute("DELETE FROM learning_topics WHERE user_id=? AND id=?", (user, ident))
        elif kind == "card":
            c.execute(
                "DELETE FROM learning_linked_cards WHERE user_id=? AND card_id=?", (user, ident)
            )
            c.execute("DELETE FROM learning_reviews WHERE user_id=? AND card_id=?", (user, ident))
            c.execute("DELETE FROM learning_cards WHERE user_id=? AND id=?", (user, ident))
        elif kind in ("task", "resource"):
            from app.study_versions import delete_history

            delete_history(c, user, ident)
            resource = c.execute(
                "SELECT id FROM resources WHERE user_id=? AND task_id=?", (user, ident)
            ).fetchone()
            if resource:
                retire_origin(c, user, "resource", resource["id"])
                c.execute(
                    "DELETE FROM attempts WHERE user_id=? AND resource_id=?", (user, resource["id"])
                )
            c.execute("DELETE FROM resources WHERE user_id=? AND task_id=?", (user, ident))
        if kind == "task":
            c.execute("DELETE FROM task_details WHERE user_id=? AND task_id=?", (user, ident))
        if kind == "document":
            retire_origin(c, user, "document", ident)
            c.execute(
                "DELETE FROM document_policy WHERE user_id=? AND document_id=?", (user, ident)
            )
            c.execute(
                "DELETE FROM local_vectors WHERE user_id=? AND chunk_id IN (SELECT id FROM chunks WHERE user_id=? AND document_id=?)",
                (user, user, ident),
            )
            c.execute("DELETE FROM chunks WHERE user_id=? AND document_id=?", (user, ident))
        if kind not in ("subject", "topic", "card"):
            c.execute(f"DELETE FROM {table} WHERE user_id=? AND {column}=?", (user, ident))
    elif kind == "subject":
        from app.learning import label

        body = SubjectData.model_validate(payload)
        name, key = label(body.name)
        existing_named = c.execute(
            "SELECT id FROM learning_subjects WHERE user_id=? AND name_key=? AND id<>?",
            (user, key, ident),
        ).fetchone()
        if existing_named:
            raise HTTPException(409, "Subject name conflict")
        created_at = body.created_at if body.created_at is not None else time.time()
        c.execute(
            "INSERT INTO learning_subjects(id,user_id,name,name_key,version,created_at) VALUES(?,?,?,?,1,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,name_key=excluded.name_key,version=learning_subjects.version+1",
            (ident, user, name, key, created_at),
        )
    elif kind == "topic":
        from app.learning import label

        body = TopicData.model_validate(payload)
        subject_id = str(body.subject_id)
        if not c.execute(
            "SELECT 1 FROM learning_subjects WHERE user_id=? AND id=?", (user, subject_id)
        ).fetchone():
            raise HTTPException(409, "Sync the parent subject first")
        name, key = label(body.name)
        existing_named = c.execute(
            "SELECT id FROM learning_topics WHERE user_id=? AND subject_id=? AND name_key=? AND id<>?",
            (user, subject_id, key, ident),
        ).fetchone()
        if existing_named:
            raise HTTPException(409, "Topic name conflict")
        created_at = body.created_at if body.created_at is not None else time.time()
        c.execute(
            "INSERT INTO learning_topics(id,user_id,subject_id,name,name_key,version,created_at) VALUES(?,?,?,?,?,1,?) ON CONFLICT(id) DO UPDATE SET subject_id=excluded.subject_id,name=excluded.name,name_key=excluded.name_key,version=learning_topics.version+1",
            (ident, user, subject_id, name, key, created_at),
        )
    elif kind == "card":
        from app.learning_linked import LINKED_PROMPT

        body = CardData.model_validate(payload)
        topic_id = str(body.topic_id)
        if not c.execute(
            "SELECT 1 FROM learning_topics WHERE user_id=? AND id=?", (user, topic_id)
        ).fetchone():
            raise HTTPException(409, "Sync the parent topic first")
        is_linked = body.linked is not None
        if is_linked:
            prompt = LINKED_PROMPT
            answer = ""
            note = ""
        else:
            if not body.prompt or not body.prompt.strip():
                raise HTTPException(422, "Card prompt cannot be empty")
            if body.prompt.strip() == LINKED_PROMPT:
                raise HTTPException(422, "Reserved card prompt")
            if not body.answer or not body.answer.strip():
                raise HTTPException(422, "Card answer cannot be empty")
            prompt = body.prompt.strip()
            answer = body.answer.strip()
            note = body.note.strip() if body.note else ""

        created_at = body.created_at if body.created_at is not None else time.time()
        c.execute(
            "INSERT INTO learning_cards(id,user_id,topic_id,kind,prompt,answer,note,created_at,due_at,box,version,archived) VALUES(?,?,?,?,?,?,?,?,?,?,1,?) ON CONFLICT(id) DO UPDATE SET topic_id=excluded.topic_id,kind=excluded.kind,prompt=excluded.prompt,answer=excluded.answer,note=excluded.note,due_at=excluded.due_at,box=excluded.box,archived=excluded.archived,version=learning_cards.version+1",
            (
                ident,
                user,
                topic_id,
                body.kind,
                prompt,
                answer,
                note,
                created_at,
                body.due_at,
                body.box,
                int(body.archived),
            ),
        )
        if is_linked:
            c.execute(
                "INSERT INTO learning_linked_cards(user_id,card_id,task_id,resource_id,question_hash) VALUES(?,?,?,?,?) ON CONFLICT(user_id,card_id) DO UPDATE SET task_id=excluded.task_id,resource_id=excluded.resource_id,question_hash=excluded.question_hash",
                (
                    user,
                    ident,
                    str(body.linked.task_id),
                    str(body.linked.resource_id),
                    body.linked.question_hash,
                ),
            )
        else:
            c.execute(
                "DELETE FROM learning_linked_cards WHERE user_id=? AND card_id=?", (user, ident)
            )
        for rev in body.reviews:
            c.execute(
                "INSERT INTO learning_reviews(id,user_id,card_id,request_id,fingerprint,rating,reviewed_at,result) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(user_id,request_id) DO NOTHING",
                (
                    str(rev.id),
                    user,
                    ident,
                    rev.request_id,
                    rev.fingerprint,
                    rev.rating,
                    rev.reviewed_at,
                    dumps(rev.result),
                ),
            )
    elif kind == "task":
        body = TaskData.model_validate(payload)
        task = body.task
        if task.message_id:
            raise HTTPException(422, "Source message associations are server-local")
        if body.not_before:
            from datetime import datetime

            start = datetime.fromisoformat(body.not_before)
            if not start.tzinfo or start >= task.deadline:
                raise HTTPException(422, "Invalid task start")
        c.execute(
            "INSERT INTO tasks VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title,minutes=excluded.minutes,deadline=excluded.deadline",
            (ident, user, None, task.title, task.duration_minutes, task.deadline.isoformat()),
        )
        c.execute(
            "INSERT INTO task_details VALUES(?,?,?,?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET status=excluded.status,subject=excluded.subject,exam_weight=excluded.exam_weight,not_before=excluded.not_before",
            (ident, user, body.status, task.subject, task.exam_weight, 1, body.not_before),
        )
        apply_origins(
            c, user, "task", ident, body.provenance, authoritative=node_role() == "device"
        )
    elif kind == "document":
        body = validate_document(payload)
        if len(dumps(body.preview)) > 2 * 1024 * 1024:
            raise HTTPException(413, "Preview too large")
        c.execute(
            "INSERT INTO documents VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,kind=excluded.kind,preview=excluded.preview,text=excluded.text",
            (ident, user, body.name, body.kind, dumps(body.preview), body.text),
        )
        from app.limits import register_document

        register_document(
            c, user, ident, len(body.text.encode()) + len(dumps(body.preview).encode())
        )
        ai_allowed = int(body.ai_allowed)
        if node_role() == "server" and collision:
            # A device may propagate a deny, but content conflict resolution
            # cannot restore a stale grant. Regrant uses the canonical endpoint.
            canonical = c.execute(
                "SELECT ai_allowed FROM document_policy WHERE user_id=? AND document_id=?",
                (user, ident),
            ).fetchone()
            ai_allowed = int(bool(canonical and canonical["ai_allowed"] and body.ai_allowed))
        c.execute(
            "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,?) ON CONFLICT(document_id) DO UPDATE SET ai_allowed=excluded.ai_allowed",
            (user, ident, ai_allowed),
        )
        apply_origins(
            c, user, "document", ident, body.provenance, authoritative=node_role() == "device"
        )
        c.execute(
            "DELETE FROM local_vectors WHERE user_id=? AND chunk_id IN (SELECT id FROM chunks WHERE user_id=? AND document_id=?)",
            (user, user, ident),
        )
        if c.postgres:
            c.execute(
                "DELETE FROM knowledge_vectors WHERE user_id=? AND chunk_id IN (SELECT id FROM chunks WHERE user_id=? AND document_id=?)",
                (user, user, ident),
            )
        c.execute("DELETE FROM chunks WHERE user_id=? AND document_id=?", (user, ident))
        for i in range(0, len(body.text), 1500):
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                (str(uuid4()), user, ident, i // 1500, body.text[i : i + 1700]),
            )
    else:
        body = ResourceData.model_validate(payload)
        if not c.execute("SELECT 1 FROM tasks WHERE user_id=? AND id=?", (user, ident)).fetchone():
            raise HTTPException(409, "Sync the parent task first")
        rid = str(body.id)
        if c.execute(
            "SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind='resource' AND origin_id=?",
            (user, rid),
        ).fetchone():
            raise HTTPException(409, "Retired study materials require a new resource identifier")
        other = c.execute(
            "SELECT user_id,task_id,content FROM resources WHERE id=?", (rid,)
        ).fetchone()
        if other and (other["user_id"] != user or other["task_id"] != ident):
            raise HTTPException(409, "Resource identifier unavailable")
        if other and StudyPack.model_validate_json(other["content"]) != body.content:
            raise HTTPException(409, "Changed study materials require a new resource identifier")
        old = c.execute(
            "SELECT id FROM resources WHERE user_id=? AND task_id=?", (user, ident)
        ).fetchone()
        if old and old["id"] != rid:
            from app.study_versions import archive_current

            archive_current(c, user, ident)
        c.execute(
            "INSERT INTO resources VALUES(?,?,?,?) ON CONFLICT(user_id,task_id) DO UPDATE SET content=excluded.content",
            (rid, user, ident, body.content.model_dump_json()),
        )
        if body.provenance is not None:
            apply_origins(
                c, user, "resource", rid, body.provenance, authoritative=node_role() == "device"
            )
        else:
            # An old client can import content, but cannot establish its inputs.
            # Do not accidentally reuse trusted origins from older same-ID text.
            from app.provenance import add_origins

            add_origins(
                c, user, "resource", rid, [{"kind": "unverified", "id": rid, "scope": "source"}]
            )


async def receive(user, op):
    from app.blocking import run as run_blocking
    from app.documents import (
        activate_staged_original,
        discard_staged_original,
        inspect_file,
        original_generation,
        reserve_staged_cleanup,
        store_original,
    )

    encoded = op.model_dump(mode="json")
    fingerprint = hashlib.sha256(dumps(encoded).encode()).hexdigest()
    activated = False

    def current_or_receipt(c):
        revision(c, user)
        seed(c, user)
        receipt = c.execute(
            "SELECT * FROM sync_receipts WHERE user_id=? AND operation_id=?", (user, str(op.id))
        ).fetchone()
        if receipt:
            if receipt["fingerprint"] != fingerprint:
                raise HTTPException(409, "Operation id reused with different data")
            return None, json.loads(receipt["response"])
        current = state(c, user, op.entity_type, op.entity_id)
        if current["version"] != op.base_version:
            return None, {"status": "conflict", "current": current}
        return current, None

    def prepare():
        generation, body, data, cleanup_job = None, None, None, None
        with db(write=True) as c:
            current, receipt = current_or_receipt(c)
            if receipt:
                return generation, body, data, cleanup_job, receipt
            if op.entity_type == "document" and not op.deleted:
                body = validate_document(op.payload)
                if (
                    current["version"]
                    and not current["deleted"]
                    and current["payload"]["kind"] != body.kind
                ):
                    raise HTTPException(409, "Document type is immutable")
                if not current["version"] or current["deleted"]:
                    if not op.original_b64:
                        raise HTTPException(422, "New document requires its original")
                    try:
                        data = base64.b64decode(op.original_b64, validate=True)
                    except ValueError:
                        raise HTTPException(422, "Invalid original encoding") from None
                    inspect_file("original." + body.kind, data)
                    generation = str(uuid4())
                    cleanup_job = reserve_staged_cleanup(
                        c, user, op.entity_id, body.kind, generation
                    )
        return generation, body, data, cleanup_job, None

    generation, body, data, cleanup_job, receipt = await run_blocking(prepare)
    if receipt:
        return receipt

    def commit():
        with db(write=True) as c:
            current, receipt = current_or_receipt(c)
            if receipt:
                return receipt, False
            old_generation = (
                original_generation(c, user, op.entity_id) if op.entity_type == "document" else None
            )
            apply_data(c, user, op.entity_type, op.entity_id, op.payload, op.deleted)
            if generation:
                activate_staged_original(c, user, op.entity_id, body.kind, generation, cleanup_job)
            if op.entity_type == "task" and op.deleted:
                cascade = changed(c, user, "sync.cascade", op.entity_id)
                record(c, user, "resource", op.entity_id, cascade, {}, True)
            if op.entity_type == "document" and op.deleted and current["payload"]:
                from app.service import enqueue

                enqueue(
                    c,
                    user,
                    "delete_original",
                    {
                        "document_id": op.entity_id,
                        "kind": current["payload"]["kind"],
                        "generation": old_generation,
                    },
                    "sync-delete:" + str(op.id),
                )
            seq = changed(c, user, "sync.received", op.entity_id)
            payload = snapshot(c, user, op.entity_type, op.entity_id)
            record(c, user, op.entity_type, op.entity_id, seq, payload, op.deleted)
            result = {"status": "accepted", "current": state(c, user, op.entity_type, op.entity_id)}
            c.execute(
                "INSERT INTO sync_receipts VALUES(?,?,?,?)",
                (user, str(op.id), fingerprint, dumps(result)),
            )
        return result, bool(generation)

    try:
        if generation:
            # No transaction or user lock spans storage I/O. A losing CAS can
            # erase only its own staged immutable key, never another revision.
            await store_original(user, op.entity_id, body.kind, data, generation=generation)
        # A cancelled request must wait for the physical transaction before
        # deciding whether its staged original can safely be removed.
        committing = asyncio.create_task(run_blocking(commit))
        try:
            result, activated = await asyncio.shield(committing)
        except asyncio.CancelledError:
            while not committing.done():
                try:
                    await asyncio.shield(committing)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
            if not committing.cancelled():
                try:
                    _, activated = committing.result()
                except Exception:
                    pass
            raise
        return result
    finally:
        if generation and not activated:
            await discard_staged_original(user, op.entity_id, body.kind, generation)


def apply_remote_policy(c, user, remote):
    """Policy authority is independent of content conflicts and download success."""
    from app.provenance import apply_origins, retire_origin
    from app.study_progress_sync import apply_progress

    apply_progress(c, user, remote)

    kind, ident = remote["entity_type"], remote["entity_id"]
    if kind not in ("task", "document", "resource"):
        return
    if kind == "resource":
        res_id = (remote.get("payload") or {}).get("id")
        if remote["deleted"]:
            if res_id:
                retire_origin(c, user, "resource", str(UUID(res_id)))
            return
        if remote["payload"].get("provenance") is None:
            return
        # Resource synchronization uses its task as the entity key, while
        # generation provenance belongs to the immutable resource UUID.
        ident = str(UUID(res_id))
    if remote["deleted"]:
        if kind == "task":
            retire_origin(c, user, "user", ident)
            return
        if kind != "document":
            return
        retire_origin(c, user, "document", ident)
        envelope = {
            "version": 1,
            "policy_revision": remote["seq"],
            "origins": [],
            "policies": [
                {"kind": "document", "id": ident, "scope": scope, "allowed": False}
                for scope in ("source", "agent")
            ],
        }
    else:
        envelope = remote["payload"].get("provenance")
    apply_origins(c, user, kind, ident, envelope, authoritative=True)


def remember(c, user, remote):
    c.execute(
        "INSERT INTO sync_entities VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id,entity_type,entity_id) DO UPDATE SET version=excluded.version,seq=excluded.seq,payload=excluded.payload,deleted=excluded.deleted WHERE sync_entities.version<excluded.version",
        (
            user,
            remote["entity_type"],
            remote["entity_id"],
            remote["version"],
            remote["seq"],
            dumps(remote["payload"]),
            int(remote["deleted"]),
        ),
    )


def conflict(c, user, remote):
    revision(c, user)
    row = c.execute(
        "SELECT remote FROM sync_conflicts WHERE user_id=? AND entity_type=? AND entity_id=?",
        (user, remote["entity_type"], remote["entity_id"]),
    ).fetchone()
    if row and json.loads(row["remote"])["version"] > remote["version"]:
        return
    c.execute(
        "INSERT INTO sync_conflicts VALUES(?,?,?,?) ON CONFLICT(user_id,entity_type,entity_id) DO UPDATE SET remote=excluded.remote",
        (user, remote["entity_type"], remote["entity_id"], dumps(remote)),
    )


def remote_url():
    from urllib.parse import urlsplit

    value = os.getenv("KNOWLY_SYNC_URL", "").rstrip("/")
    try:
        url = urlsplit(value)
        if (
            url.username
            or url.password
            or url.query
            or url.fragment
            or url.path not in ("", "/")
            or not url.hostname
            or (
                url.scheme != "https"
                and not (url.scheme == "http" and url.hostname in ("127.0.0.1", "::1"))
            )
        ):
            raise ValueError("Invalid origin")
    except ValueError:
        raise HTTPException(503, "Configure a trusted HTTPS KNOWLY_SYNC_URL") from None
    return value


async def run(user, access_token, transport=None):
    """One explicit bounded pass. Credentials are in memory only, never jobs/outbox."""
    from app.blocking import run as run_blocking
    from app.documents import (
        activate_staged_original,
        delete_original,
        discard_staged_original,
        original,
        original_generation,
        reserve_staged_cleanup,
        store_original,
    )

    def prepare():
        require_network(user)
        if node_role() != "device":
            raise HTTPException(409, "Sync client requires the device role")
        with db(write=True) as c:
            settings = c.execute("SELECT * FROM sync_settings WHERE user_id=?", (user,)).fetchone()
            if not settings or not settings["enabled"]:
                raise HTTPException(
                    403, "Enable synchronization and confirm the remote account first"
                )
            seed(c, user)
            pending = [
                dict(r)
                for r in c.execute(
                    "SELECT o.* FROM sync_outbox o WHERE user_id=? AND entity_type IN ('task','timetable','document','subject','topic','card') AND NOT EXISTS(SELECT 1 FROM sync_conflicts x WHERE x.user_id=o.user_id AND x.entity_type=o.entity_type AND x.entity_id=o.entity_id) ORDER BY CASE entity_type WHEN 'subject' THEN 0 WHEN 'topic' THEN 1 WHEN 'task' THEN 2 WHEN 'timetable' THEN 3 WHEN 'document' THEN 4 WHEN 'card' THEN 5 ELSE 6 END LIMIT 50",
                    (user,),
                ).fetchall()
            ]
            return dict(settings), pending

    settings, pending = await run_blocking(prepare)
    base = remote_url()
    pushed = pulled = 0
    preview_report = None

    def require_current_settings(c):
        active = c.execute("SELECT * FROM sync_settings WHERE user_id=?", (user,)).fetchone()
        if (
            not active
            or not active["enabled"]
            or active["remote_user_id"] != settings["remote_user_id"]
        ):
            raise HTTPException(403, "Synchronization permission changed")

    try:
        async with httpx.AsyncClient(
            timeout=60, transport=transport, follow_redirects=False
        ) as client:

            async def request(method, path, **kwargs):
                def guard():
                    require_network(user)
                    with db() as c:
                        active = c.execute(
                            "SELECT * FROM sync_settings WHERE user_id=?", (user,)
                        ).fetchone()
                        if (
                            not active
                            or not active["enabled"]
                            or active["remote_user_id"] != settings["remote_user_id"]
                        ):
                            raise HTTPException(403, "Synchronization permission changed")

                await run_blocking(guard)
                response = await client.request(
                    method,
                    base + path,
                    headers={
                        "Authorization": "Bearer " + access_token,
                        "X-Knowly-Sync-Protocol": str(PROTOCOL),
                    },
                    **kwargs,
                )
                if response.status_code != 200:
                    raise HTTPException(
                        response.status_code if response.status_code in (401, 403, 409) else 502,
                        "Sync server rejected the request",
                    )
                if len(response.content) > 20 * 1024 * 1024:
                    raise HTTPException(502, "Sync response too large")
                return response

            identity = (await request("GET", "/api/sync/identity")).json()
            if identity.get("user_id") != settings["remote_user_id"]:
                raise HTTPException(403, "Remote account differs from the confirmed account")
            if identity.get("protocol") != PROTOCOL:
                raise HTTPException(409, {"code": "SYNC_PROTOCOL_UPGRADE_REQUIRED"})
            for row in pending:
                payload = json.loads(row["payload"])
                body = {k: row[k] for k in ("id", "entity_type", "entity_id", "base_version")}
                body.update(payload=payload, deleted=bool(row["deleted"]))
                if row["entity_type"] == "document" and not row["deleted"]:
                    body["original_b64"] = base64.b64encode(
                        await original(user, row["entity_id"], payload["kind"])
                    ).decode()
                result = (await request("POST", "/api/sync/push", json=body)).json()
                remote = result["current"]

                def commit_push(row=row, remote=remote, result=result):
                    with db(write=True) as c:
                        revision(c, user)
                        require_current_settings(c)
                        apply_remote_policy(c, user, remote)
                        if result["status"] == "conflict" and not (
                            row["deleted"] and remote["deleted"]
                        ):
                            conflict(c, user, remote)
                            return False
                        remember(c, user, remote)
                        c.execute(
                            "DELETE FROM sync_outbox WHERE user_id=? AND id=?", (user, row["id"])
                        )
                        # An edit made during upload stays pending, now based on the accepted revision.
                        c.execute(
                            "UPDATE sync_outbox SET base_version=CASE WHEN base_version>? THEN base_version ELSE ? END WHERE user_id=? AND entity_type=? AND entity_id=?",
                            (
                                remote["version"],
                                remote["version"],
                                user,
                                row["entity_type"],
                                row["entity_id"],
                            ),
                        )
                    return True

                if await run_blocking(commit_push):
                    pushed += 1
            page = (await request("GET", f"/api/sync/pull?after={settings['cursor']}")).json()
            if (
                not isinstance(page, dict)
                or not isinstance(page.get("items"), list)
                or any(not isinstance(item, dict) for item in page["items"])
            ):
                raise HTTPException(502, "Invalid sync response")
            if any(item.get("entity_type") == "resource" for item in page["items"]):
                raise HTTPException(409, {"code": "SYNC_STUDY_MATERIAL_TRANSFER_DISABLED"})
            if any(
                item.get("entity_type")
                not in ("task", "timetable", "document", "subject", "topic", "card")
                for item in page["items"]
            ):
                raise HTTPException(409, {"code": "SYNC_UNSUPPORTED_ENTITY"})

            def load_deferred():
                with db() as c:
                    return [
                        json.loads(r["remote"])
                        for r in c.execute(
                            "SELECT remote FROM sync_inbox WHERE user_id=? AND entity_type IN ('task','timetable','document','subject','topic','card')",
                            (user,),
                        ).fetchall()
                    ]

            deferred = await run_blocking(load_deferred)
            incoming = {}
            for item in deferred + page["items"]:
                key = (item["entity_type"], item["entity_id"])
                if key not in incoming or item["version"] > incoming[key]["version"]:
                    incoming[key] = item
            priority = {
                "subject": 0,
                "topic": 1,
                "task": 2,
                "timetable": 3,
                "document": 4,
                "card": 5,
                "resource": 6,
            }
            for remote in sorted(
                incoming.values(),
                key=lambda r: (priority.get(r["entity_type"], 99), r["seq"]),
            ):
                kind, ident = remote["entity_type"], remote["entity_id"]

                def classify(remote=remote, kind=kind, ident=ident):
                    with db(write=True) as c:
                        revision(c, user)
                        require_current_settings(c)
                        apply_remote_policy(c, user, remote)
                        pending_row = c.execute(
                            "SELECT 1 FROM sync_outbox WHERE user_id=? AND entity_type=? AND entity_id=?",
                            (user, kind, ident),
                        ).fetchone()
                        known = state(c, user, kind, ident)
                        missing_parent = False
                        if not remote["deleted"]:
                            if kind == "resource":
                                missing_parent = not c.execute(
                                    "SELECT 1 FROM tasks WHERE user_id=? AND id=?", (user, ident)
                                ).fetchone()
                            elif kind == "topic":
                                subject_id = remote["payload"].get("subject_id")
                                missing_parent = (
                                    not subject_id
                                    or not c.execute(
                                        "SELECT 1 FROM learning_subjects WHERE user_id=? AND id=?",
                                        (user, str(subject_id)),
                                    ).fetchone()
                                )
                            elif kind == "card":
                                topic_id = remote["payload"].get("topic_id")
                                missing_parent = (
                                    not topic_id
                                    or not c.execute(
                                        "SELECT 1 FROM learning_topics WHERE user_id=? AND id=?",
                                        (user, str(topic_id)),
                                    ).fetchone()
                                )
                        if remote["version"] <= known["version"]:
                            c.execute(
                                "DELETE FROM sync_inbox WHERE user_id=? AND entity_type=? AND entity_id=?",
                                (user, kind, ident),
                            )
                            return False
                        if missing_parent:
                            saved = c.execute(
                                "SELECT remote FROM sync_inbox WHERE user_id=? AND entity_type=? AND entity_id=?",
                                (user, kind, ident),
                            ).fetchone()
                            if (
                                not saved
                                or json.loads(saved["remote"])["version"] < remote["version"]
                            ):
                                c.execute(
                                    "INSERT INTO sync_inbox VALUES(?,?,?,?) ON CONFLICT(user_id,entity_type,entity_id) DO UPDATE SET remote=excluded.remote",
                                    (user, kind, ident, dumps(remote)),
                                )
                            return False
                        if pending_row:
                            conflict(c, user, remote)
                            return False
                        return True

                if not await run_blocking(classify):
                    continue
                generation = None
                activated = False
                cleanup_job = None
                old_generation = None
                old_kind = None
                try:
                    if kind == "document" and not remote["deleted"]:
                        response = await request("GET", f"/api/documents/{ident}/download")
                        generation = str(uuid4())

                        def reserve_pull(ident=ident, remote=remote, generation=generation):
                            with db(write=True) as c:
                                revision(c, user)
                                require_current_settings(c)
                                return reserve_staged_cleanup(
                                    c, user, ident, remote["payload"]["kind"], generation
                                )

                        cleanup_job = await run_blocking(reserve_pull)
                        await store_original(
                            user,
                            ident,
                            remote["payload"]["kind"],
                            response.content,
                            generation=generation,
                        )

                    def commit_pull(
                        remote=remote,
                        kind=kind,
                        ident=ident,
                        generation=generation,
                        cleanup_job=cleanup_job,
                    ):
                        with db(write=True) as c:
                            revision(c, user)
                            require_current_settings(c)
                            # Recheck local edits and versions after every network boundary.
                            known = state(c, user, kind, ident)
                            if remote["version"] <= known["version"]:
                                c.execute(
                                    "DELETE FROM sync_inbox WHERE user_id=? AND entity_type=? AND entity_id=?",
                                    (user, kind, ident),
                                )
                                return False, None, None, None
                            if c.execute(
                                "SELECT 1 FROM sync_outbox WHERE user_id=? AND entity_type=? AND entity_id=?",
                                (user, kind, ident),
                            ).fetchone():
                                conflict(c, user, remote)
                                return False, None, None, None
                            previous_generation = (
                                original_generation(c, user, ident) if kind == "document" else None
                            )
                            previous_kind = (
                                known["payload"].get("kind") if kind == "document" else None
                            )
                            apply_data(c, user, kind, ident, remote["payload"], remote["deleted"])
                            from app.study_progress_sync import apply_progress

                            apply_progress(c, user, remote)
                            if generation:
                                activate_staged_original(
                                    c,
                                    user,
                                    ident,
                                    remote["payload"]["kind"],
                                    generation,
                                    cleanup_job,
                                )
                            old_cleanup_job = None
                            if (
                                kind == "document"
                                and previous_kind
                                and (remote["deleted"] or generation)
                            ):
                                from app.service import enqueue

                                old_cleanup_job = enqueue(
                                    c,
                                    user,
                                    "delete_original",
                                    {
                                        "document_id": ident,
                                        "kind": previous_kind,
                                        "generation": previous_generation,
                                    },
                                    f"delete-original:{ident}:{previous_generation or 'legacy'}",
                                )
                            remember(c, user, remote)
                            changed(c, user, "sync.pulled", ident)
                            c.execute(
                                "DELETE FROM sync_inbox WHERE user_id=? AND entity_type=? AND entity_id=?",
                                (user, kind, ident),
                            )
                        return True, previous_generation, previous_kind, old_cleanup_job

                    committing = asyncio.create_task(run_blocking(commit_pull))
                    try:
                        applied, old_generation, old_kind, old_cleanup_job = await asyncio.shield(
                            committing
                        )
                    except asyncio.CancelledError:
                        while not committing.done():
                            try:
                                await asyncio.shield(committing)
                            except asyncio.CancelledError:
                                continue
                            except Exception:
                                break
                        if not committing.cancelled():
                            try:
                                applied, _, _, _ = committing.result()
                                activated = bool(generation and applied)
                            except Exception:
                                pass
                        raise
                    activated = bool(generation and applied)
                    if not applied:
                        continue
                    pulled += 1
                finally:
                    if generation and not activated and cleanup_job:
                        await discard_staged_original(
                            user, ident, remote["payload"]["kind"], generation
                        )
                if kind == "document" and old_kind and (remote["deleted"] or generation):
                    await delete_original(user, ident, old_kind, generation=old_generation)
                    if old_cleanup_job:

                        def mark_old_cleanup(job_id=old_cleanup_job):
                            with db(write=True) as c:
                                c.execute(
                                    "UPDATE jobs SET status='completed' WHERE id=? AND status='pending'",
                                    (job_id,),
                                )

                        await run_blocking(mark_old_cleanup)

            def save_cursor():
                with db(write=True) as c:
                    revision(c, user)
                    require_current_settings(c)
                    c.execute(
                        "UPDATE sync_settings SET cursor=CASE WHEN cursor>? THEN cursor ELSE ? END WHERE user_id=? AND remote_user_id=?",
                        (
                            page["next_cursor"],
                            page["next_cursor"],
                            user,
                            settings["remote_user_id"],
                        ),
                    )

            await run_blocking(save_cursor)
            capabilities = identity.get("capabilities", [])
            if isinstance(capabilities, list) and "study_preview_v1" in capabilities:
                from app.sync_preview_cache import commit as commit_preview
                from app.sync_preview_cache import prepare as prepare_preview

                try:
                    preview_request = await run_blocking(
                        prepare_preview, user, settings["remote_user_id"]
                    )
                    if preview_request:
                        from urllib.parse import urlencode

                        path = "/api/sync/study-previews"
                        if preview_request["after"] is not None:
                            path += "?" + urlencode({"after": preview_request["after"]})
                        preview_page = (await request("GET", path)).json()
                        committing = asyncio.create_task(
                            run_blocking(
                                commit_preview,
                                user,
                                settings["remote_user_id"],
                                preview_request["ticket"],
                                preview_page,
                            )
                        )
                        try:
                            preview_report = await asyncio.shield(committing)
                        except asyncio.CancelledError:
                            while not committing.done():
                                try:
                                    await asyncio.shield(committing)
                                except asyncio.CancelledError:
                                    continue
                                except Exception:
                                    break
                            if not committing.cancelled():
                                try:
                                    committing.result()
                                except Exception:
                                    pass
                            raise
                except HTTPException as error:
                    if error.status_code in (401, 403):
                        raise
                    preview_report = {"status": "unavailable", "has_more": False, "retryable": True}
                except (httpx.HTTPError, ValueError, KeyError, TypeError):
                    preview_report = {"status": "unavailable", "has_more": False, "retryable": True}
            else:
                from app.sync_preview_cache import mark_server_unsupported

                if await run_blocking(mark_server_unsupported, user, settings["remote_user_id"]):
                    preview_report = {"status": "server_unsupported", "has_more": False}
        result = {
            "pushed": pushed,
            "pulled": pulled,
            "has_more": bool(page["has_more"])
            or bool(preview_report and preview_report.get("has_more")),
        }
        if preview_report is not None:
            result["study_previews"] = preview_report
        return result
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(
            503, "Sync unavailable; local data and pending operations were retained"
        ) from None
