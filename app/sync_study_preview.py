"""Bounded, owner-scoped public study previews for a trusted sync transport.

The API caller is responsible for authenticating the owner and checking the
sync protocol/network policy. No answer keys or explanations are returned.
"""

import json
import os
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError

from app.db import db, revision
from app.runtime import deployment_mode, node_role
from app.study_station import load
from app.study_versions import public_content

MAX_PAGE_BYTES = 1024 * 1024
MAX_SOURCE_BYTES = 2 * 1024 * 1024
# Reserve space for the response envelope, including the cursor and revision.
_RESPONSE_OVERHEAD = 1024


def _uuid(value):
    try:
        if not isinstance(value, str) or str(UUID(value)) != value:
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(422, "Invalid study preview cursor") from None
    return value


def _portable_origins(c, user, task_id, origins):
    """Only export provenance that the device can recheck without a message graph."""
    if any(origin["kind"] not in ("user", "document") for origin in origins):
        return False
    documents = sorted({item["id"] for item in origins if item["kind"] == "document"})
    if documents:
        placeholders = ",".join("?" for _ in documents)
        safe = c.execute(
            "SELECT p.document_id FROM document_policy p JOIN documents d ON d.user_id=p.user_id AND d.id=p.document_id "
            "WHERE p.user_id=? AND p.source_id IS NULL AND p.channel_id IS NULL AND p.document_id IN ("
            + placeholders
            + ") AND NOT EXISTS(SELECT 1 FROM artifact_origins a "
            "WHERE a.user_id=p.user_id AND a.artifact_kind='document' AND a.artifact_id=p.document_id "
            "AND (a.origin_kind<>'document' OR a.origin_id<>p.document_id))",
            (user, *documents),
        ).fetchall()
        if {row["document_id"] for row in safe} != set(documents):
            return False
    # The current task's origins and evidence were already expanded by load().
    # A user-origin pointing at a different task has no such transitive graph in
    # the envelope, so accept it only when that task is demonstrably manual.
    other_tasks = sorted(
        {item["id"] for item in origins if item["kind"] == "user" and item["id"] != task_id}
    )
    if other_tasks:
        placeholders = ",".join("?" for _ in other_tasks)
        safe = c.execute(
            "SELECT t.id FROM tasks t WHERE t.user_id=? AND t.message_id IS NULL AND t.id IN ("
            + placeholders
            + ") AND EXISTS(SELECT 1 FROM artifact_origins a WHERE a.user_id=t.user_id AND a.artifact_kind='task' AND a.artifact_id=t.id AND a.origin_kind='user' AND a.origin_id=t.id) "
            "AND NOT EXISTS(SELECT 1 FROM artifact_origins a WHERE a.user_id=t.user_id AND a.artifact_kind='task' AND a.artifact_id=t.id AND (a.origin_kind<>'user' OR a.origin_id<>t.id)) "
            "AND NOT EXISTS(SELECT 1 FROM task_lineage l WHERE l.user_id=t.user_id AND l.task_id=t.id) "
            "AND NOT EXISTS(SELECT 1 FROM task_evidence e WHERE e.user_id=t.user_id AND e.task_id=t.id) "
            "AND NOT EXISTS(SELECT 1 FROM source_task_evidence e WHERE e.user_id=t.user_id AND e.task_id=t.id)",
            (user, *other_tasks),
        ).fetchall()
        if {row["id"] for row in safe} != set(other_tasks):
            return False
    return True


def _item(c, user, row, policy_revision):
    task_id, resource_id = row["task_id"], row["id"]
    # A legacy malformed identifier must not create an unresumable cursor.
    try:
        _uuid(task_id)
        _uuid(resource_id)
    except HTTPException:
        raise HTTPException(409, "Study preview identifier cannot be verified") from None
    unavailable = {"task_id": task_id, "resource_id": resource_id, "allowed": False}
    # Drill text and explanations are not length-bounded in StudyPack. Reject
    # oversized stored material before parsing or assembling a public response.
    if row["content_bytes"] is None or row["content_bytes"] > MAX_SOURCE_BYTES:
        return unavailable
    try:
        station = load(c, user, task_id, resource_id)
    except (HTTPException, ValidationError) as error:
        if isinstance(error, HTTPException) and error.status_code not in (403, 404, 409):
            raise
        return unavailable
    # A message origin can depend on attachments and nested source policies
    # not carried by this flat envelope. Fail closed until that entire graph
    # is represented on the device. Unknown origin kinds are also rejected.
    if not _portable_origins(c, user, task_id, station["origins"]):
        return unavailable
    return {
        "task_id": task_id,
        "resource_id": resource_id,
        "allowed": True,
        "stale": station["stale"],
        "content": public_content(station["pack"]),
        "provenance": {
            "version": 1,
            "policy_revision": policy_revision,
            "origins": [{**origin, "allowed": True} for origin in station["origins"]],
        },
    }


def page(user, after=None, limit=10):
    """Return at most ten previews, advancing only over items actually emitted."""
    if node_role() != "server":
        raise HTTPException(409, "Study preview sync requires the server role")
    if after is not None:
        after = _uuid(after)
    if type(limit) is not int or not 1 <= limit <= 10:
        raise HTTPException(422, "Invalid study preview page limit")
    with db(write=True) as c:
        policy_revision = revision(c, user)
        preference = c.execute(
            "SELECT mode FROM runtime_preferences WHERE user_id=?", (user,)
        ).fetchone()
        if (
            deployment_mode() == "local"
            or os.getenv("KNOWLY_OFFLINE") == "1"
            or (preference and preference["mode"] == "local")
        ):
            raise HTTPException(403, {"code": "OFFLINE_MODE"})
        length = "octet_length(content)" if c.postgres else "length(CAST(content AS BLOB))"
        where, args = "", [user]
        if after is not None:
            where = " AND task_id>?"
            args.append(after)
        args.append(limit + 1)
        rows = c.execute(
            "SELECT id,task_id,"
            + length
            + " AS content_bytes FROM resources WHERE user_id=?"
            + where
            + " ORDER BY task_id LIMIT ?",
            tuple(args),
        ).fetchall()
        items, size = [], _RESPONSE_OVERHEAD
        for row in rows[:limit]:
            item = _item(c, user, row, policy_revision)
            item_size = (
                len(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode()) + 1
            )
            if size + item_size > MAX_PAGE_BYTES:
                if items:
                    break
                # Do not stall on an oversized public preview. It remains
                # inaccessible until the source is reduced or handled elsewhere.
                item = {"task_id": row["task_id"], "resource_id": row["id"], "allowed": False}
                item_size = len(json.dumps(item, separators=(",", ":")).encode()) + 1
            size += item_size
            items.append(item)
        has_more = len(rows) > len(items)
        next_after = items[-1]["task_id"] if has_more and items else None
        return {
            "revision": policy_revision,
            "items": items,
            "next_after": next_after,
            "has_more": has_more,
        }
