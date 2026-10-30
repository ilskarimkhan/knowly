"""Private historical study packs; active packs remain in resources."""

from datetime import datetime, timezone

from fastapi import HTTPException

from app.models import StudyPack
from app.provenance import normalize, origins_for, require, retire_origin
from app.runtime import node_role
from app.tasks import view


def archive_current(c, user, task_id):
    """Retire the active ID and preserve its content and attempts atomically."""
    row = c.execute(
        "SELECT id,user_id,task_id,content FROM resources WHERE user_id=? AND task_id=?",
        (user, task_id),
    ).fetchone()
    if not row:
        return None
    old = c.execute(
        "SELECT user_id,task_id,content FROM study_pack_versions WHERE id=?", (row["id"],)
    ).fetchone()
    if old and (
        old["user_id"] != user or old["task_id"] != task_id or old["content"] != row["content"]
    ):
        raise HTTPException(409, "Study version identifier unavailable")
    if not old:
        c.execute(
            "INSERT INTO study_pack_versions VALUES(?,?,?,?,?)",
            (row["id"], user, task_id, row["content"], datetime.now(timezone.utc).isoformat()),
        )
    c.execute(
        "INSERT INTO study_pack_attempts SELECT id,user_id,resource_id,question_id,request_id,correct,created_at FROM attempts WHERE user_id=? AND resource_id=?",
        (user, row["id"]),
    )
    c.execute("DELETE FROM attempts WHERE user_id=? AND resource_id=?", (user, row["id"]))
    retire_origin(c, user, "resource", row["id"])
    c.execute("DELETE FROM resources WHERE user_id=? AND task_id=?", (user, task_id))
    return row["id"]


def delete_history(c, user, task_id):
    """Explicit task/resource deletion also removes all historical attempts."""
    c.execute(
        "DELETE FROM study_pack_attempts WHERE user_id=? AND resource_id IN (SELECT id FROM study_pack_versions WHERE user_id=? AND task_id=?)",
        (user, user, task_id),
    )
    c.execute("DELETE FROM study_pack_versions WHERE user_id=? AND task_id=?", (user, task_id))
    c.execute("DELETE FROM study_pack_regenerations WHERE user_id=? AND task_id=?", (user, task_id))


def load_archived(c, user, task_id, resource_id):
    from app.privacy import active

    active(c, user)
    # Protocol 3 does not carry policy updates for historical resource origins.
    if node_role() != "server":
        raise HTTPException(409, {"code": "STUDY_HISTORY_SERVER_ONLY"})
    task = view(c, user, task_id)
    row = c.execute(
        "SELECT id,content,archived_at FROM study_pack_versions WHERE user_id=? AND task_id=? AND id=?",
        (user, task_id, resource_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Study version not found")
    recorded = origins_for(c, user, "resource", row["id"])
    if not recorded:
        raise HTTPException(403, {"code": "STUDY_PROVENANCE_REQUIRED"})
    require(c, user, normalize(recorded + origins_for(c, user, "task", task_id)))
    return {
        "task": task,
        "resource_id": row["id"],
        "pack": StudyPack.model_validate_json(row["content"]),
        "archived_at": row["archived_at"],
    }


def list_archived(c, user, task_id, page):
    from app.privacy import active
    from app.provenance import origin_allowed

    active(c, user)
    if node_role() != "server":
        raise HTTPException(409, {"code": "STUDY_HISTORY_SERVER_ONLY"})
    view(c, user, task_id)
    if type(page) is not int or not 0 <= page <= 1000:
        raise HTTPException(422, "Invalid history page")
    require(c, user, origins_for(c, user, "task", task_id))
    rows = c.execute(
        "SELECT id,content,archived_at FROM study_pack_versions WHERE user_id=? AND task_id=? ORDER BY archived_at DESC,id DESC LIMIT 21 OFFSET ?",
        (user, task_id, page * 20),
    ).fetchall()
    selected = rows[:20]
    recorded = {row["id"]: [] for row in selected}
    if selected:
        marks = ",".join("?" for _ in selected)
        for origin in c.execute(
            "SELECT artifact_id,origin_kind,origin_id,scope FROM artifact_origins WHERE user_id=? AND artifact_kind='resource' AND artifact_id IN ("
            + marks
            + ")",
            (user, *(row["id"] for row in selected)),
        ).fetchall():
            recorded[origin["artifact_id"]].append(
                {"kind": origin["origin_kind"], "id": origin["origin_id"], "scope": origin["scope"]}
            )
    items = []
    decisions = {}
    for row in selected:
        origins = normalize(recorded[row["id"]])
        if not origins:
            continue
        for origin in origins:
            key = (origin["kind"], origin["id"], origin["scope"])
            if key not in decisions:
                decisions[key] = origin_allowed(c, user, origin)
        if all(decisions[(origin["kind"], origin["id"], origin["scope"])] for origin in origins):
            items.append(
                {
                    "resource_id": row["id"],
                    "title": StudyPack.model_validate_json(row["content"]).title,
                    "archived_at": row["archived_at"],
                }
            )
    return {"items": items, "page": page, "has_more": len(rows) > 20}


def public_content(pack):
    content = pack.model_dump(mode="json")
    for question in content["drills"]:
        question.pop("answer_index", None)
        question.pop("explanation", None)
    return content


def public_archive(c, user, task_id, resource_id, page):
    if type(page) is not int or not 0 <= page <= 1000:
        raise HTTPException(422, "Invalid history page")
    old = load_archived(c, user, task_id, resource_id)
    attempts = c.execute(
        "SELECT question_id,correct,created_at FROM study_pack_attempts WHERE user_id=? AND resource_id=? ORDER BY created_at DESC,id DESC LIMIT 21 OFFSET ?",
        (user, resource_id, page * 20),
    ).fetchall()
    return {
        "resource_id": old["resource_id"],
        "archived_at": old["archived_at"],
        "content": public_content(old["pack"]),
        "attempts": [dict(row) for row in attempts[:20]],
        "page": page,
        "has_more": len(attempts) > 20,
    }
