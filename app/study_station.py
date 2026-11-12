"""Shared, owner-scoped Study Station reads and idempotent quiz answers."""

import json
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException

from app.db import changed, revision
from app.models import StudyPack
from app.privacy import active
from app.provenance import document_origin, normalize, origins_for, require
from app.tasks import view


def load(c, user, task_id, expected_resource=None):
    active(c, user)
    task = view(c, user, task_id)
    row = c.execute(
        "SELECT id,content FROM resources WHERE user_id=? AND task_id=?", (user, task_id)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Resource not found")
    if expected_resource is not None and row["id"] != expected_resource:
        raise HTTPException(409, "Study materials changed; open Study Station again")
    if c.execute(
        "SELECT 1 FROM origin_tombstones WHERE user_id=? AND origin_kind='resource' AND origin_id=?",
        (user, row["id"]),
    ).fetchone():
        raise HTTPException(409, "Study materials retired; open Study Station again")
    generation_origins = origins_for(c, user, "resource", row["id"])
    # Older resources did not retain retrieved context. Task lineage alone cannot
    # prove that unrelated, now-revoked documents were absent from generation.
    if not generation_origins:
        raise HTTPException(403, {"code": "STUDY_PROVENANCE_REQUIRED"})
    origins = normalize(generation_origins + origins_for(c, user, "task", task_id))
    require(c, user, origins)
    document_ids = sorted({item["id"] for item in generation_origins if item["kind"] == "document"})
    documents = []
    if document_ids:
        placeholders = ",".join("?" for _ in document_ids)
        documents = [
            {"kind": "document", "id": item["id"], "name": item["name"]}
            for item in c.execute(
                "SELECT id,name FROM documents WHERE user_id=? AND id IN ("
                + placeholders
                + ") ORDER BY id",
                (user, *document_ids),
            ).fetchall()
        ]
    sources = documents + [
        {
            "kind": kind,
            "count": len({item["id"] for item in generation_origins if item["kind"] == kind}),
        }
        for kind in ("message", "user")
        if any(item["kind"] == kind for item in generation_origins)
    ]
    task_evidence = c.execute(
        "SELECT e.quote,e.locator,e.document_id,d.name FROM task_evidence e JOIN documents d ON d.id=e.document_id AND d.user_id=e.user_id WHERE e.task_id=? AND e.user_id=?",
        (task_id, user),
    ).fetchone()
    if not task_evidence:
        from app.source_evidence import read as read_source_evidence

        task_evidence = read_source_evidence(c, user, task_id)
    if task_evidence:
        task_evidence = dict(task_evidence)
        evidence_origins = (
            [document_origin(task_evidence["document_id"])]
            if "document_id" in task_evidence
            else origins_for(c, user, "message", task_evidence["message_id"])
        )
        require(c, user, evidence_origins)
        origins = normalize(origins + evidence_origins)
    return {
        "task": task,
        "resource_id": row["id"],
        "pack": StudyPack.model_validate_json(row["content"]),
        "origins": origins,
        "sources": sources,
        "assignment_evidence": dict(task_evidence) if task_evidence else None,
        "stale": task["study_materials_may_be_outdated"],
    }


def review_question_ids(c, user, station):
    """Questions with a wrong latest answer in the already-authorized active pack."""
    rows = c.execute(
        "SELECT question_id FROM (SELECT question_id,correct,ROW_NUMBER() OVER("
        "PARTITION BY question_id ORDER BY created_at DESC,id DESC) AS row_number "
        "FROM attempts WHERE user_id=? AND resource_id=?) recent "
        "WHERE row_number=1 AND correct=0",
        (user, station["resource_id"]),
    ).fetchall()
    wrong = {row["question_id"] for row in rows}
    return [question.id for question in station["pack"].drills if question.id in wrong]


def submit(c, user, task_id, question_id, answer_index, request_id, expected_resource=None):
    # Serializes request-id checks on PostgreSQL as well as SQLite.
    revision(c, user)
    station = load(c, user, task_id, expected_resource)
    if (
        type(answer_index) is not int
        or not isinstance(request_id, str)
        or not 1 <= len(request_id) <= 200
    ):
        raise HTTPException(422, "Invalid question or answer request")
    question = next((q for q in station["pack"].drills if q.id == question_id), None)
    if not question or not 0 <= answer_index < len(question.options):
        raise HTTPException(422, "Invalid question or answer")
    fingerprint = json.dumps(
        [user, request_id, station["resource_id"], question_id, answer_index],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    # The existing primary key stores a deterministic selection fingerprint.
    # Legacy random IDs cannot establish which option was originally selected.
    ident = str(uuid5(NAMESPACE_URL, "knowly:drill:" + fingerprint))
    old = c.execute(
        "SELECT id,resource_id,question_id,correct FROM attempts WHERE user_id=? AND request_id=?",
        (user, request_id),
    ).fetchone()
    if (
        not old
        and c.execute(
            "SELECT 1 FROM study_pack_attempts WHERE user_id=? AND request_id=?", (user, request_id)
        ).fetchone()
    ):
        raise HTTPException(409, "Request id belongs to a previous study version")
    if old and (
        old["id"] != ident
        or old["resource_id"] != station["resource_id"]
        or old["question_id"] != question_id
    ):
        raise HTTPException(409, "Request id already used for another answer")
    correct = bool(old["correct"]) if old else answer_index == question.answer_index
    if not old:
        c.execute(
            "INSERT INTO attempts VALUES(?,?,?,?,?,?,?)",
            (
                ident,
                user,
                station["resource_id"],
                question_id,
                request_id,
                int(correct),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        changed(c, user, "drill.answered", task_id)
    return {
        "correct": correct,
        "explanation": question.explanation,
        "review_recommended": not correct,
    }
