"""Synthetic document and immutable-original generations across deletion replay."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet

from app.db import db
from app.documents import activate_original, delete_original, object_path, original, store_original
from app.sync import apply_data
from tools.deletion_document_generation_lab import replay
from tools.deletion_generation_lab import GenerationConflict
from tools.deletion_journal_lab import ZERO, Journal


class DocumentGenerationLab(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_DB": str(self.root / "database"),
                "KNOWLY_FILE_ROOT": str(self.root / "files"),
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=True,
        )
        self.env.start()
        self.user, self.other = str(uuid4()), str(uuid4())
        self.journal = Journal(self.root / "journal", Fernet.generate_key())
        self.journal.initialize()
        with db(write=True) as c:
            c.execute(
                "CREATE TABLE lab_document_generations(document_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,generation TEXT NOT NULL)"
            )
            c.execute(
                "CREATE TABLE lab_original_cleanup(user_id TEXT NOT NULL,document_id TEXT NOT NULL,document_generation TEXT NOT NULL,original_generation TEXT NOT NULL,kind TEXT NOT NULL,PRIMARY KEY(user_id,document_id,document_generation,original_generation))"
            )

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    async def document(self, ident=None):
        ident, generation, blob = ident or str(uuid4()), str(uuid4()), str(uuid4())
        await store_original(self.user, ident, "txt", b"synthetic original", generation=blob)
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (ident, self.user, "test.txt", "txt", "{}", "synthetic"),
            )
            c.execute(
                "INSERT INTO lab_document_generations VALUES(?,?,?)", (ident, self.user, generation)
            )
            activate_original(c, self.user, ident, "txt", blob)
        return {
            "event_id": str(uuid4()),
            "user_id": self.user,
            "kind": "document",
            "entity_id": ident,
            "generation": generation,
            "original_generation": blob,
        }

    def verified(self, events):
        head = (0, ZERO)
        for event in events:
            head = self.journal.append(event, head)
        return self.journal.verify(head)

    async def test_matching_replay_commits_outbox_and_cleanup_is_idempotent(self):
        event = await self.document()
        events = self.verified([event])
        path = (
            self.root
            / "files"
            / object_path(self.user, event["entity_id"], "txt", event["original_generation"])
        )
        self.assertNotIn(b"synthetic original", path.read_bytes())
        with db(write=True) as c:
            replay(c, events)
            replay(c, events)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT id FROM documents WHERE id=?", (event["entity_id"],)).fetchone()
            )
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM lab_original_cleanup").fetchone()["n"], 1
            )
        self.assertTrue(path.exists())  # DB commit is not storage cleanup
        self.assertTrue(
            await delete_original(
                self.user, event["entity_id"], "txt", generation=event["original_generation"]
            )
        )
        self.assertTrue(
            await delete_original(
                self.user, event["entity_id"], "txt", generation=event["original_generation"]
            )
        )
        self.assertFalse(path.exists())
        with db(write=True) as c:
            replay(c, events)

    async def test_old_event_and_delayed_cleanup_preserve_recreated_document_and_original(self):
        old = await self.document()
        events = self.verified([old])
        with db(write=True) as c:
            replay(c, events)
        new = await self.document(old["entity_id"])
        with self.assertRaises(GenerationConflict), db(write=True) as c:
            replay(c, events)
        self.assertTrue(
            await delete_original(
                self.user, old["entity_id"], "txt", generation=old["original_generation"]
            )
        )
        self.assertTrue(await delete_original(self.user, old["entity_id"], "txt"))
        self.assertEqual(await original(self.user, new["entity_id"], "txt"), b"synthetic original")
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT generation FROM document_originals WHERE document_id=?",
                    (new["entity_id"],),
                ).fetchone()["generation"],
                new["original_generation"],
            )
            self.assertIsNotNone(
                c.execute("SELECT id FROM documents WHERE id=?", (new["entity_id"],)).fetchone()
            )

    async def test_missing_foreign_changed_or_untracked_generations_fail_closed(self):
        event = await self.document()
        legacy = {k: v for k, v in event.items() if k not in ("generation", "original_generation")}
        invalid = [
            legacy,
            {**event, "user_id": self.other},
            {**event, "generation": str(uuid4())},
            {**event, "original_generation": str(uuid4())},
        ]
        for item in invalid:
            with (
                self.subTest(item=item),
                self.assertRaises(GenerationConflict),
                db(write=True) as c,
            ):
                replay(c, [item])
        with self.assertRaises(ValueError):
            self.journal.append(
                {k: v for k, v in event.items() if k != "original_generation"}, (0, ZERO)
            )
        with db(write=True) as c:
            c.execute(
                "DELETE FROM lab_document_generations WHERE document_id=?", (event["entity_id"],)
            )
        with self.assertRaises(GenerationConflict), db(write=True) as c:
            replay(c, [event])
        with db(read_only=True) as c:
            self.assertIsNotNone(
                c.execute("SELECT id FROM documents WHERE id=?", (event["entity_id"],)).fetchone()
            )
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM lab_original_cleanup").fetchone()["n"], 0
            )

    async def test_batch_preflight_and_transaction_rollback_preserve_all_documents(self):
        first, second = await self.document(), await self.document()
        with self.assertRaises(GenerationConflict), db(write=True) as c:
            replay(c, self.verified([first, {**second, "original_generation": str(uuid4())}]))
        with self.assertRaisesRegex(RuntimeError, "crash"), db(write=True) as c:
            replay(c, [first])
            raise RuntimeError("crash")
        with db(read_only=True) as c:
            self.assertEqual(c.execute("SELECT count(*) AS n FROM documents").fetchone()["n"], 2)
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM lab_original_cleanup").fetchone()["n"], 0
            )

    async def test_missing_pointer_or_missing_document_without_outbox_is_ambiguous(self):
        first, second = await self.document(), await self.document()
        with db(write=True) as c:
            c.execute("DELETE FROM document_originals WHERE document_id=?", (first["entity_id"],))
            apply_data(c, self.user, "document", second["entity_id"], {}, True)
            c.execute(
                "DELETE FROM lab_document_generations WHERE document_id=?", (second["entity_id"],)
            )
            c.execute("DELETE FROM document_originals WHERE document_id=?", (second["entity_id"],))
        for item in (first, second):
            with self.assertRaises(GenerationConflict), db(write=True) as c:
                replay(c, [item])

    async def test_changed_pointer_after_replay_needs_reconciliation(self):
        event = await self.document()
        with db(write=True) as c:
            replay(c, [event])
            activate_original(c, self.user, event["entity_id"], "txt", str(uuid4()))
        with self.assertRaises(GenerationConflict), db(write=True) as c:
            replay(c, [event])
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM lab_original_cleanup").fetchone()["n"], 1
            )

    async def test_event_identity_protects_both_generations_and_transaction_required(self):
        event = await self.document()
        head = self.journal.append(event, (0, ZERO))
        for field in ("generation", "original_generation"):
            with self.assertRaises(ValueError):
                self.journal.append({**event, field: str(uuid4())}, head)
        self.assertEqual(self.journal.verify(head), [event])
        with db() as c, self.assertRaises(ValueError):
            replay(c, [])
