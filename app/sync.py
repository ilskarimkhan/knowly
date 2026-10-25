"""Account-bound, explicit synchronization. Supabase remains the canonical server store.

Devices never receive a DB DSN/service-role key. Entity CAS and durable receipts
prevent silent overwrites and duplicate delivery; tombstones prevent resurrection.
"""

import base64
import hashlib
import json
import os
from typing import Literal
from uuid import UUID, uuid4

import httpx
from fastapi import HTTPException
from pydantic import Field, field_validator, model_validator

from app.db import changed, db, revision
from app.models import Model, Schedule, StudyPack, Task
from app.runtime import node_role, require_network

Entity = Literal["task", "timetable", "document", "resource"]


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


class DocumentData(Model):
    name: str = Field(min_length=1, max_length=200)
    kind: Literal["txt", "pdf", "docx", "pptx", "xlsx", "png", "jpg", "jpeg"]
    text: str = Field(max_length=200000)
    preview: dict
    ai_allowed: bool = True


class ResourceData(Model):
    id: UUID
    content: StudyPack


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def snapshot(c, user, kind, ident):
    if kind == "task":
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
            }
    elif kind == "resource":
        row = c.execute(
            "SELECT * FROM resources WHERE user_id=? AND task_id=?", (user, ident)
        ).fetchone()
        if row:
            return {"id": row["id"], "content": json.loads(row["content"])}
    return None


def _document_permission(c, user, ident):
    row = c.execute(
        "SELECT ai_allowed FROM document_policy WHERE user_id=? AND document_id=?", (user, ident)
    ).fetchone()
    return bool(row["ai_allowed"]) if row else True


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
        ("task", "tasks", "id"),
        ("document", "documents", "id"),
        ("resource", "resources", "task_id"),
        ("timetable", "schedules", "user_id"),
    ):
        for row in c.execute(
            f"SELECT {column} AS ident FROM {table} WHERE user_id=?", (user,)
        ).fetchall():
            ident = "default" if kind == "timetable" else row["ident"]
            args = (user, kind, ident)
            if (
                not c.execute(
                    "SELECT 1 FROM sync_entities WHERE user_id=? AND entity_type=? AND entity_id=?",
                    args,
                ).fetchone()
                and not c.execute(
                    "SELECT 1 FROM sync_outbox WHERE user_id=? AND entity_type=? AND entity_id=?",
                    args,
                ).fetchone()
            ):
                seq = changed(c, user, "sync.seed", ident)
                record(c, user, kind, ident, seq, snapshot(c, user, kind, ident))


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
    }[kind]
    collision = c.execute(f"SELECT user_id FROM {table} WHERE {column}=?", (ident,)).fetchone()
    if collision and collision["user_id"] != user:
        raise HTTPException(409, "Entity identifier unavailable")
    if deleted:
        if kind in ("task", "resource"):
            resource = c.execute(
                "SELECT id FROM resources WHERE user_id=? AND task_id=?", (user, ident)
            ).fetchone()
            if resource:
                c.execute(
                    "DELETE FROM attempts WHERE user_id=? AND resource_id=?", (user, resource["id"])
                )
            c.execute("DELETE FROM resources WHERE user_id=? AND task_id=?", (user, ident))
        if kind == "task":
            c.execute("DELETE FROM task_details WHERE user_id=? AND task_id=?", (user, ident))
        if kind == "document":
            c.execute(
                "DELETE FROM document_policy WHERE user_id=? AND document_id=?", (user, ident)
            )
            c.execute(
                "DELETE FROM local_vectors WHERE user_id=? AND chunk_id IN (SELECT id FROM chunks WHERE user_id=? AND document_id=?)",
                (user, user, ident),
            )
            c.execute("DELETE FROM chunks WHERE user_id=? AND document_id=?", (user, ident))
        c.execute(f"DELETE FROM {table} WHERE user_id=? AND {column}=?", (user, ident))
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
    elif kind == "document":
        body = DocumentData.model_validate(payload)
        if len(dumps(body.preview)) > 2 * 1024 * 1024:
            raise HTTPException(413, "Preview too large")
        c.execute(
            "INSERT INTO documents VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,preview=excluded.preview,text=excluded.text",
            (ident, user, body.name, body.kind, dumps(body.preview), body.text),
        )
        from app.limits import register_document

        register_document(
            c, user, ident, len(body.text.encode()) + len(dumps(body.preview).encode())
        )
        c.execute(
            "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,?) ON CONFLICT(document_id) DO UPDATE SET ai_allowed=excluded.ai_allowed",
            (user, ident, int(body.ai_allowed)),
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
        other = c.execute("SELECT user_id,task_id FROM resources WHERE id=?", (rid,)).fetchone()
        if other and (other["user_id"] != user or other["task_id"] != ident):
            raise HTTPException(409, "Resource identifier unavailable")
        old = c.execute(
            "SELECT id FROM resources WHERE user_id=? AND task_id=?", (user, ident)
        ).fetchone()
        if old and old["id"] != rid:
            c.execute("DELETE FROM attempts WHERE user_id=? AND resource_id=?", (user, old["id"]))
            c.execute("DELETE FROM resources WHERE user_id=? AND task_id=?", (user, ident))
        c.execute(
            "INSERT INTO resources VALUES(?,?,?,?) ON CONFLICT(user_id,task_id) DO UPDATE SET content=excluded.content",
            (rid, user, ident, body.content.model_dump_json()),
        )


async def receive(user, op):
    from app.documents import delete_original, inspect_file, store_original

    encoded = op.model_dump(mode="json")
    fingerprint = hashlib.sha256(dumps(encoded).encode()).hexdigest()
    stored = False
    try:
        with db(write=True) as c:
            revision(c, user)
            seed(c, user)
            receipt = c.execute(
                "SELECT * FROM sync_receipts WHERE user_id=? AND operation_id=?", (user, str(op.id))
            ).fetchone()
            if receipt:
                if receipt["fingerprint"] != fingerprint:
                    raise HTTPException(409, "Operation id reused with different data")
                return json.loads(receipt["response"])
            current = state(c, user, op.entity_type, op.entity_id)
            if current["version"] != op.base_version:
                return {"status": "conflict", "current": current}
            if op.entity_type == "document" and not op.deleted:
                body = DocumentData.model_validate(op.payload)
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
                    await store_original(user, op.entity_id, body.kind, data)
                    stored = True
            apply_data(c, user, op.entity_type, op.entity_id, op.payload, op.deleted)
            if op.entity_type == "task" and op.deleted:
                cascade = changed(c, user, "sync.cascade", op.entity_id)
                record(c, user, "resource", op.entity_id, cascade, {}, True)
            if op.entity_type == "document" and op.deleted and current["payload"]:
                from app.service import enqueue

                enqueue(
                    c,
                    user,
                    "delete_original",
                    {"document_id": op.entity_id, "kind": current["payload"]["kind"]},
                    "sync-delete:" + str(op.id),
                )
            seq = changed(c, user, "sync.received", op.entity_id)
            record(c, user, op.entity_type, op.entity_id, seq, op.payload, op.deleted)
            result = {"status": "accepted", "current": state(c, user, op.entity_type, op.entity_id)}
            c.execute(
                "INSERT INTO sync_receipts VALUES(?,?,?,?)",
                (user, str(op.id), fingerprint, dumps(result)),
            )
        return result
    except BaseException:
        if stored:
            await delete_original(user, op.entity_id, op.payload["kind"])
        raise


def remember(c, user, remote):
    c.execute(
        "INSERT INTO sync_entities VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id,entity_type,entity_id) DO UPDATE SET version=excluded.version,seq=excluded.seq,payload=excluded.payload,deleted=excluded.deleted",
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
    from app.documents import delete_original, original, store_original

    require_network(user)
    if node_role() != "device":
        raise HTTPException(409, "Sync client requires the device role")
    with db(write=True) as c:
        settings = c.execute("SELECT * FROM sync_settings WHERE user_id=?", (user,)).fetchone()
        if not settings or not settings["enabled"]:
            raise HTTPException(403, "Enable synchronization and confirm the remote account first")
        seed(c, user)
        pending = [
            dict(r)
            for r in c.execute(
                "SELECT o.* FROM sync_outbox o WHERE user_id=? AND NOT EXISTS(SELECT 1 FROM sync_conflicts x WHERE x.user_id=o.user_id AND x.entity_type=o.entity_type AND x.entity_id=o.entity_id) ORDER BY CASE entity_type WHEN 'task' THEN 0 WHEN 'timetable' THEN 1 WHEN 'document' THEN 2 ELSE 3 END LIMIT 50",
                (user,),
            ).fetchall()
        ]
    base = remote_url()
    pushed = pulled = 0
    try:
        async with httpx.AsyncClient(
            timeout=60, transport=transport, follow_redirects=False
        ) as client:

            async def request(method, path, **kwargs):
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
                response = await client.request(
                    method,
                    base + path,
                    headers={"Authorization": "Bearer " + access_token},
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
                with db(write=True) as c:
                    revision(c, user)
                    if result["status"] == "conflict" and not (
                        row["deleted"] and remote["deleted"]
                    ):
                        conflict(c, user, remote)
                        continue
                    remember(c, user, remote)
                    c.execute("DELETE FROM sync_outbox WHERE user_id=? AND id=?", (user, row["id"]))
                    # An edit made during upload stays pending, now based on the accepted revision.
                    c.execute(
                        "UPDATE sync_outbox SET base_version=? WHERE user_id=? AND entity_type=? AND entity_id=?",
                        (remote["version"], user, row["entity_type"], row["entity_id"]),
                    )
                    pushed += 1
            page = (await request("GET", f"/api/sync/pull?after={settings['cursor']}")).json()
            with db() as c:
                deferred = [
                    json.loads(r["remote"])
                    for r in c.execute(
                        "SELECT remote FROM sync_inbox WHERE user_id=?", (user,)
                    ).fetchall()
                ]
            incoming = {}
            for item in deferred + page["items"]:
                key = (item["entity_type"], item["entity_id"])
                if key not in incoming or item["version"] > incoming[key]["version"]:
                    incoming[key] = item
            for remote in sorted(
                incoming.values(), key=lambda r: (r["entity_type"] == "resource", r["seq"])
            ):
                kind, ident = remote["entity_type"], remote["entity_id"]
                with db() as c:
                    pending_row = c.execute(
                        "SELECT 1 FROM sync_outbox WHERE user_id=? AND entity_type=? AND entity_id=?",
                        (user, kind, ident),
                    ).fetchone()
                    known = state(c, user, kind, ident)
                    missing_parent = (
                        kind == "resource"
                        and not remote["deleted"]
                        and not c.execute(
                            "SELECT 1 FROM tasks WHERE user_id=? AND id=?", (user, ident)
                        ).fetchone()
                    )
                if remote["version"] <= known["version"]:
                    continue
                if missing_parent:
                    with db(write=True) as c:
                        c.execute(
                            "INSERT INTO sync_inbox VALUES(?,?,?,?) ON CONFLICT(user_id,entity_type,entity_id) DO UPDATE SET remote=excluded.remote",
                            (user, kind, ident, dumps(remote)),
                        )
                    continue
                if pending_row:
                    with db(write=True) as c:
                        conflict(c, user, remote)
                    continue
                if kind == "document" and not remote["deleted"]:
                    response = await request("GET", f"/api/documents/{ident}/download")
                with db(write=True) as c:
                    revision(c, user)
                    # Re-check after the network boundary; never overwrite a concurrent local edit.
                    if c.execute(
                        "SELECT 1 FROM sync_outbox WHERE user_id=? AND entity_type=? AND entity_id=?",
                        (user, kind, ident),
                    ).fetchone():
                        conflict(c, user, remote)
                        continue
                    if kind == "document" and not remote["deleted"]:
                        await store_original(
                            user, ident, remote["payload"]["kind"], response.content
                        )
                    apply_data(c, user, kind, ident, remote["payload"], remote["deleted"])
                    remember(c, user, remote)
                    changed(c, user, "sync.pulled", ident)
                    c.execute(
                        "DELETE FROM sync_inbox WHERE user_id=? AND entity_type=? AND entity_id=?",
                        (user, kind, ident),
                    )
                    pulled += 1
                if kind == "document" and remote["deleted"] and known["payload"]:
                    await delete_original(user, ident, known["payload"]["kind"])
            with db(write=True) as c:
                c.execute(
                    "UPDATE sync_settings SET cursor=CASE WHEN cursor>? THEN cursor ELSE ? END WHERE user_id=? AND remote_user_id=?",
                    (page["next_cursor"], page["next_cursor"], user, settings["remote_user_id"]),
                )
        return {"pushed": pushed, "pulled": pulled, "has_more": page["has_more"]}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(
            503, "Sync unavailable; local data and pending operations were retained"
        ) from None
