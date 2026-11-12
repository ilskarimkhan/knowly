"""Bounded, permission-checked task context for source-message extraction."""

from fastapi import HTTPException

from app.provenance import allowed, normalize, origins_for

SCAN_LIMIT = 40
CONTEXT_LIMIT = 10
_QUERY = (
    "SELECT t.id,t.title,t.minutes,t.deadline,td.subject FROM tasks t "
    "JOIN task_details td ON td.task_id=t.id AND td.user_id=t.user_id "
    "WHERE t.user_id=? AND td.status IN ('scheduled','needs_review')"
)


def public_task(row):
    return {
        "id": row["id"],
        "title": row["title"],
        "subject": row["subject"],
        "deadline": row["deadline"],
        "duration_minutes": row["minutes"],
    }


def select(c, user, source_origins):
    rows = c.execute(
        _QUERY + " ORDER BY t.deadline,t.id LIMIT ?", (user, SCAN_LIMIT + 1)
    ).fetchall()
    selected, task_origins = [], {}
    combined = normalize(source_origins)
    incomplete = len(rows) > SCAN_LIMIT
    for row in rows[:SCAN_LIMIT]:
        if len(selected) == CONTEXT_LIMIT:
            incomplete = True
            break
        try:
            origins = origins_for(c, user, "task", row["id"])
            if not allowed(c, user, origins):
                incomplete = True
                continue
            expanded = normalize(combined + origins)
        except HTTPException as error:
            if error.status_code != 409:
                raise
            incomplete = True
            continue
        task = public_task(row)
        selected.append(task)
        task_origins[row["id"]] = origins
        combined = expanded
    return selected, task_origins, combined, incomplete, [row["id"] for row in rows]


def unchanged(c, user, tasks, task_origins, candidate_ids):
    rows = c.execute(
        _QUERY + " ORDER BY t.deadline,t.id LIMIT ?", (user, SCAN_LIMIT + 1)
    ).fetchall()
    if [row["id"] for row in rows] != candidate_ids:
        return False
    current = {row["id"]: public_task(row) for row in rows}
    for task in tasks:
        if current.get(task["id"]) != task:
            return False
        try:
            origins = origins_for(c, user, "task", task["id"])
            if origins != task_origins[task["id"]] or not allowed(c, user, origins):
                return False
        except HTTPException as error:
            if error.status_code != 409:
                raise
            return False
    return True
