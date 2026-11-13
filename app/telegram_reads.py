"""Request-local batches for independent Telegram SELECTs. No cross-click data cache."""

import json
import time
from contextlib import nullcontext

from fastapi import HTTPException

from app.source_evidence import READ_QUERY
from app.study_progress import SELECT_FIELDS as PROGRESS_FIELDS

ACCESS = "SELECT s.channels,o.agent_channels,o.enabled,r.mode,e.user_id AS erasing FROM sources s JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id LEFT JOIN runtime_preferences r ON r.user_id=s.user_id LEFT JOIN account_erasure e ON e.user_id=s.user_id WHERE s.id=? AND s.user_id=? AND s.platform='telegram'"
ZONE = "SELECT timezone FROM schedules WHERE user_id=?"
TASKS = (
    "SELECT t.id,t.title,t.minutes,t.deadline,d.status,d.not_before,"
    + PROGRESS_FIELDS
    + " FROM tasks t JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id WHERE t.user_id=? AND d.status NOT IN ('cancelled','needs_review') ORDER BY CASE WHEN d.status='completed' THEN 1 ELSE 0 END,t.deadline,t.id LIMIT 6 OFFSET ?"
)
TASK = "SELECT * FROM tasks WHERE id=? AND user_id=?"
TASK_SNAPSHOT = (
    "SELECT t.*,"
    + PROGRESS_FIELDS
    + ",COALESCE(s.revision,0) AS revision FROM tasks t LEFT JOIN user_state s ON s.user_id=t.user_id WHERE t.id=? AND t.user_id=?"
)
STATUS = "SELECT status,not_before FROM task_details WHERE task_id=? AND user_id=?"
EVIDENCE = "SELECT e.quote,e.locator,e.corrected_fields,e.document_id,d.name FROM task_evidence e JOIN documents d ON d.id=e.document_id AND d.user_id=e.user_id WHERE e.task_id=? AND e.user_id=?"
DOCUMENTS = "SELECT name,kind FROM documents WHERE user_id=? ORDER BY id LIMIT 5"
DOCUMENT_COUNT = "SELECT count(*) AS n FROM documents WHERE user_id=?"
GRANTS = "SELECT purpose,expires_at FROM cloud_grants WHERE user_id=? AND provider='groq' AND expires_at>?"
PROFILE = "SELECT mode FROM runtime_preferences WHERE user_id=?"


def statements(user, source, action, now):
    queries = [(ACCESS, (source, user))]
    if action.startswith(("tasks", "t:")) or action == "settings":
        queries.append((ZONE, (user,)))
    if action.startswith("tasks"):
        page = int(action.partition(":")[2] or "0")
        queries.append((TASKS, (user, page * 5)))
    elif action.startswith("t:"):
        ident = action[2:]
        queries.extend((sql, (ident, user)) for sql in (TASK_SNAPSHOT, STATUS, EVIDENCE))
        queries.append((READ_QUERY, (user, ident)))
    elif action == "documents":
        queries.extend((sql, (user,)) for sql in (DOCUMENTS, DOCUMENT_COUNT))
    elif action == "settings":
        queries.extend([(GRANTS, (user, now)), (PROFILE, (user,))])
    return queries


class Rows:
    def __init__(self, rows):
        self.rows = iter(rows)

    def fetchone(self):
        return next(self.rows, None)

    def fetchall(self):
        return list(self.rows)


class ReadFrame:
    """A renderer can only read the account-scoped results fetched for this click."""

    def __init__(self, connection, user, source, action):
        if action.startswith(("tasks", "t:")):
            from app.study_progress_sync import require_known_progress

            require_known_progress(
                connection, user, action[2:] if action.startswith("t:") else None
            )
        self.now, self.postgres = time.time(), connection.postgres
        queries = statements(user, source, action, self.now)
        pipeline = nullcontext()
        if connection.postgres:
            from psycopg import Pipeline

            if Pipeline.is_supported():
                pipeline = connection.raw.pipeline()
        from app.db_metrics import record

        started, failed = time.monotonic(), True
        try:
            with pipeline:
                cursors = [connection.execute(sql, args) for sql, args in queries]
            # Fetch after pipeline synchronization, never between queued SELECTs.
            self.results = {
                (sql, args): [dict(row) for row in cursor.fetchall()]
                for (sql, args), cursor in zip(queries, cursors, strict=True)
            }
            failed = False
        finally:
            record("telegram_read_batch", started, failed)
        self.evidence, self.evidence_origins = None, []
        if action.startswith("t:"):
            from app.provenance import document_origin, origins_for, require

            ident = action[2:]
            document = self.execute(EVIDENCE, (ident, user)).fetchone()
            message = self.execute(READ_QUERY, (user, ident)).fetchone()
            try:
                if document:
                    origins = [document_origin(document["document_id"])]
                    require(connection, user, origins)
                    self.evidence, self.evidence_origins = document, origins
                elif message:
                    origins = origins_for(connection, user, "message", message["message_id"])
                    require(connection, user, origins)
                    message["corrected_fields"] = json.loads(message["corrected_fields"])
                    message.update(
                        source_type="message",
                        name="Сообщение источника",
                        locator="Сообщение источника",
                    )
                    self.evidence, self.evidence_origins = message, origins
            except HTTPException as error:
                if error.status_code != 403:
                    raise

    def execute(self, sql, args=()):
        return Rows(self.results[(sql, tuple(args))])
