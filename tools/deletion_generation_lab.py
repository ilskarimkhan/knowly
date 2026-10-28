"""Synthetic task-generation checks, not a production restore implementation.

The test harness creates and maintains lab_task_generations in the same SQLite
transactions as synthetic tasks. Callers must authenticate all events before
entering a write transaction. None of these assumptions is enforced in production.
"""

from tools.deletion_journal_lab import _event


class GenerationConflict(ValueError):
    pass


def replay(c, events):
    """Apply verified task events atomically in the caller's write transaction."""
    from app.sync import apply_data

    if c.postgres:
        raise ValueError("The laboratory uses only isolated SQLite fixtures")
    if c.read_only or not c.raw.in_transaction:
        raise ValueError("An active SQLite write transaction is required")
    if not isinstance(events, list) or len(events) > 10000:
        raise ValueError("A bounded event list is required")
    selected = []
    seen = set()
    for raw in events:
        event = _event(raw)
        if event["kind"] != "task" or "generation" not in event:
            raise GenerationConflict("Task generation is required")
        ident, user = event["entity_id"], event["user_id"]
        row = c.execute("SELECT user_id FROM tasks WHERE id=?", (ident,)).fetchone()
        version = c.execute(
            "SELECT user_id,generation FROM lab_task_generations WHERE task_id=?", (ident,)
        ).fetchone()
        if row is None and version is None:
            continue
        if (
            not row
            or not version
            or row["user_id"] != user
            or version["user_id"] != user
            or version["generation"] != event["generation"]
        ):
            raise GenerationConflict("Task generation or ownership cannot be verified")
        key = (user, ident, event["generation"])
        if key not in seen:
            selected.append(key)
            seen.add(key)
    for user, ident, _ in selected:
        apply_data(c, user, "task", ident, {}, True)
        c.execute("DELETE FROM lab_task_generations WHERE task_id=? AND user_id=?", (ident, user))
