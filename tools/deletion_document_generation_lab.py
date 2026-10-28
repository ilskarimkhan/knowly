"""Synthetic document replay with a transactional cleanup outbox, never production.

Caller verifies the journal and uses an isolated SQLite BEGIN IMMEDIATE transaction.
The fixture maintains lab generations and outbox. No external cleanup is performed.
"""

from tools.deletion_generation_lab import GenerationConflict
from tools.deletion_journal_lab import _event


def replay(c, events):
    from app.documents import MIMES
    from app.sync import apply_data

    if c.postgres or c.read_only or not c.raw.in_transaction:
        raise ValueError("An active SQLite write transaction is required")
    if not isinstance(events, list) or len(events) > 10000:
        raise ValueError("A bounded event list is required")
    selected, seen = [], set()
    for raw in events:
        event = _event(raw)
        if event["kind"] != "document" or "original_generation" not in event:
            raise GenerationConflict("Document and original generations are required")
        user, ident = event["user_id"], event["entity_id"]
        generation, original = event["generation"], event["original_generation"]
        doc = c.execute("SELECT user_id,kind FROM documents WHERE id=?", (ident,)).fetchone()
        version = c.execute(
            "SELECT user_id,generation FROM lab_document_generations WHERE document_id=?", (ident,)
        ).fetchone()
        pointers = c.execute(
            "SELECT user_id,generation,kind FROM document_originals WHERE document_id=?", (ident,)
        ).fetchall()
        pending = c.execute(
            "SELECT kind FROM lab_original_cleanup WHERE user_id=? AND document_id=? "
            "AND document_generation=? AND original_generation=?",
            (user, ident, generation, original),
        ).fetchone()
        if doc is None and version is None and pending:
            # A previous replay committed the outbox. A conflicting pointer requires
            # reconciliation even if the document itself is gone.
            if pointers and (
                len(pointers) != 1
                or pointers[0]["user_id"] != user
                or pointers[0]["generation"] != original
                or pointers[0]["kind"] != pending["kind"]
            ):
                raise GenerationConflict("Original pointer changed after replay")
            continue
        if (
            not doc
            or not version
            or len(pointers) != 1
            or doc["user_id"] != user
            or version["user_id"] != user
            or version["generation"] != generation
            or pointers[0]["user_id"] != user
            or pointers[0]["generation"] != original
            or pointers[0]["kind"] != doc["kind"]
            or doc["kind"] not in MIMES
            or (pending and pending["kind"] != doc["kind"])
        ):
            raise GenerationConflict(
                "Document, ownership or original generation cannot be verified"
            )
        key = (user, ident, generation, original, doc["kind"])
        if key not in seen:
            selected.append(key)
            seen.add(key)
    for user, ident, generation, original, kind in selected:
        c.execute(
            "INSERT INTO lab_original_cleanup VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING",
            (user, ident, generation, original, kind),
        )
        apply_data(c, user, "document", ident, {}, True)
        c.execute(
            "DELETE FROM lab_document_generations WHERE document_id=? AND user_id=?", (ident, user)
        )
