"""Synthetic outbox delivery experiment; not a production storage worker.

The caller supplies a journal-validated identity and isolates the fixture database.
A SQLite write lock is held across a simulated storage call. All fixture writers
must cooperate; this deliberately does not model a distributed storage lock.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

from tools.deletion_generation_lab import GenerationConflict
from tools.deletion_journal_lab import _event


class SyntheticStorage:
    """A separate SQLite fixture with immutable synthetic object identities."""

    def __init__(self, path):
        self.path = Path(path)

    def initialize(self):
        with self.path.open("xb"):
            pass
        with closing(sqlite3.connect(self.path)) as c, c:
            c.execute(
                "CREATE TABLE objects(user_id TEXT, document_id TEXT, generation TEXT, "
                "kind TEXT, present INTEGER NOT NULL CHECK(present IN (0,1)), "
                "PRIMARY KEY(user_id,document_id,generation,kind))"
            )

    def create(self, key):
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=rw", uri=True)) as c, c:
            c.execute("INSERT INTO objects VALUES(?,?,?,?,1)", key)

    def present(self, key):
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as c:
            row = c.execute(
                "SELECT present FROM objects WHERE user_id=? AND document_id=? AND generation=? AND kind=?",
                key,
            ).fetchone()
        return bool(row and row[0])

    def delete(self, key):
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=rw", uri=True)) as c, c:
            changed = c.execute(
                "UPDATE objects SET present=0 WHERE user_id=? AND document_id=? "
                "AND generation=? AND kind=? AND present=1",
                key,
            ).rowcount
        return "deleted" if changed else "absent"


def deliver(event, storage, fault=lambda stage: None):
    """Deliver one fixture outbox entry; errors must leave its receipt uncommitted."""
    from app.db import db
    from app.documents import MIMES

    event = _event(event)
    if event["kind"] != "document" or "original_generation" not in event:
        raise GenerationConflict("Both document and original generations are required")
    user, ident = event["user_id"], event["entity_id"]
    generation, original = event["generation"], event["original_generation"]
    identity = (user, ident, generation, original)
    with db(write=True) as c:
        if c.postgres or c.read_only or not c.raw.in_transaction:
            raise ValueError("An active SQLite fixture transaction is required")
        entry = c.execute(
            "SELECT kind FROM lab_original_cleanup WHERE user_id=? AND document_id=? "
            "AND document_generation=? AND original_generation=?",
            identity,
        ).fetchone()
        if not entry or entry["kind"] not in MIMES:
            raise GenerationConflict("Matching cleanup intent is required")
        kind = entry["kind"]
        receipt = c.execute(
            "SELECT result FROM lab_cleanup_receipts WHERE user_id=? AND document_id=? "
            "AND document_generation=? AND original_generation=?",
            identity,
        ).fetchone()
        if receipt:
            return receipt["result"]
        doc = c.execute("SELECT user_id FROM documents WHERE id=?", (ident,)).fetchone()
        version = c.execute(
            "SELECT user_id,generation FROM lab_document_generations WHERE document_id=?", (ident,)
        ).fetchone()
        pointers = c.execute(
            "SELECT user_id,generation,kind FROM document_originals WHERE document_id=?", (ident,)
        ).fetchall()
        if len(pointers) > 1 or (pointers and pointers[0]["user_id"] != user):
            raise GenerationConflict("Ambiguous original owner")
        pointer = pointers[0] if pointers else None
        if doc:
            if (
                doc["user_id"] != user
                or not version
                or version["user_id"] != user
                or version["generation"] == generation
                or not pointer
                or pointer["generation"] == original
            ):
                raise GenerationConflict("Live document or original is not safely distinguishable")
        elif version or (
            pointer and (pointer["generation"] != original or pointer["kind"] != kind)
        ):
            raise GenerationConflict("Orphaned or changed document metadata")
        fault("before_storage")
        result = storage.delete((user, ident, original, kind))
        if result not in ("deleted", "absent"):
            raise ValueError("Storage result is unconfirmed")
        fault("after_storage")
        c.execute(
            "DELETE FROM document_originals WHERE user_id=? AND document_id=? AND generation=? AND kind=?",
            (user, ident, original, kind),
        )
        c.execute("INSERT INTO lab_cleanup_receipts VALUES(?,?,?,?,?)", (*identity, result))
        fault("before_commit")
    fault("after_commit")
    return result
