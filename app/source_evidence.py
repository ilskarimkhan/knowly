"""Evidence for an assignment extracted from an owned source message."""

import json

from fastapi import HTTPException

READ_QUERY = "SELECT e.task_id,e.user_id,e.message_id,e.proposal_id,e.quote,e.corrected_fields,m.source_id,d.channel_id FROM source_task_evidence e JOIN messages m ON m.id=e.message_id AND m.user_id=e.user_id LEFT JOIN message_details d ON d.message_id=m.id AND d.user_id=m.user_id WHERE e.user_id=? AND e.task_id=?"


def save(c, user, task_id, message_id, quote, proposal_id=None, corrected_fields=()):
    row = c.execute(
        "SELECT m.text,t.message_id FROM tasks t JOIN messages m ON m.user_id=t.user_id WHERE t.user_id=? AND t.id=? AND m.id=?",
        (user, task_id, message_id),
    ).fetchone()
    if (
        not row
        or (row["message_id"] and row["message_id"] != message_id)
        or not isinstance(quote, str)
        or not quote.strip()
        or len(quote) > 1000
        or quote not in row["text"]
    ):
        raise HTTPException(422, {"code": "INVALID_SOURCE_EVIDENCE"})
    fields = sorted(set(corrected_fields))
    if any(field not in ("title", "subject", "deadline", "duration_minutes") for field in fields):
        raise HTTPException(422, "Invalid corrected fields")
    c.execute(
        "INSERT INTO source_task_evidence VALUES(?,?,?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET quote=excluded.quote,corrected_fields=excluded.corrected_fields,proposal_id=excluded.proposal_id",
        (task_id, user, message_id, proposal_id, quote, json.dumps(fields)),
    )


def read(c, user, task_id):
    row = c.execute(
        READ_QUERY,
        (user, task_id),
    ).fetchone()
    if not row:
        return None
    from app.provenance import origins_for, require

    require(c, user, origins_for(c, user, "message", row["message_id"]))
    result = dict(row)
    result["corrected_fields"] = json.loads(result["corrected_fields"])
    result.update(source_type="message", name="Сообщение источника", locator="Сообщение источника")
    return result
