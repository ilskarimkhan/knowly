"""Synthetic, isolated journal: integrity, rollback detection and task replay."""

import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet

from app.db import db
from app.models import Task
from app.service import add_task
from app.sync import apply_data
from tools.deletion_journal_lab import ZERO, Journal


class JournalLab(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name)
        self.key = Fernet.generate_key()
        self.journal = Journal(self.path / "journal.db", self.key)
        self.journal.initialize()
        self.user, self.task = str(uuid4()), str(uuid4())
        self.event = {
            "event_id": str(uuid4()),
            "user_id": self.user,
            "kind": "task",
            "entity_id": self.task,
        }
        self.empty = (0, ZERO)

    def tearDown(self):
        self.folder.cleanup()

    def test_append_retries_and_checkpoint_detects_tampering_and_truncation(self):
        head = self.journal.append(self.event, self.empty)
        self.assertEqual(self.journal.append(self.event, head), head)
        changed = {**self.event, "entity_id": str(uuid4())}
        with self.assertRaises(ValueError):
            self.journal.append(changed, head)
        self.assertEqual(self.journal.verify(head), [self.event])
        self.assertNotIn(self.user.encode(), self.journal.path.read_bytes())
        with closing(sqlite3.connect(self.journal.path)) as c, c:
            c.execute("UPDATE events SET ciphertext=?", (b"forged",))
        with self.assertRaises(ValueError):
            self.journal.verify(head)
        with closing(sqlite3.connect(self.journal.path)) as c, c:
            c.execute("DELETE FROM events")
        with self.assertRaises(ValueError):
            self.journal.verify(head)

    def test_stale_checkpoint_blocks_append_and_wrong_key_is_rejected(self):
        head = self.journal.append(self.event, self.empty)
        with self.assertRaises(ValueError):
            self.journal.append({**self.event, "event_id": str(uuid4())}, self.empty)
        with self.assertRaises(ValueError):
            Journal(self.journal.path, Fernet.generate_key()).verify(head)
        with self.assertRaises(ValueError):
            self.journal.verify((1, ZERO))

    def test_simultaneous_writers_cannot_both_commit_the_same_checkpoint(self):
        def append(event):
            try:
                return self.journal.append(event, self.empty)
            except ValueError:
                return None

        other = {**self.event, "event_id": str(uuid4())}
        with ThreadPoolExecutor(max_workers=2) as pool:
            heads = list(pool.map(append, (self.event, other)))
        self.assertEqual(sum(head is not None for head in heads), 1)
        self.assertEqual(len(self.journal.verify(next(head for head in heads if head))), 1)

    def test_verified_task_deletion_is_reapplied_to_synthetic_restored_snapshot(self):
        with patch.dict(
            os.environ,
            {
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_DB": str(self.path / "source.db"),
                "KNOWLY_MODE": "cloud",
            },
            clear=True,
        ):
            with db(write=True) as c:
                self.task = add_task(
                    c,
                    self.user,
                    Task(title="synthetic", duration_minutes=30, deadline="2030-01-10T12:00:00Z"),
                )
            with (
                closing(sqlite3.connect(self.path / "source.db")) as source,
                closing(sqlite3.connect(self.path / "restore.db")) as restored,
            ):
                source.backup(restored)
            self.event["entity_id"] = self.task
            head = self.journal.append(self.event, self.empty)
            with db(write=True) as c:
                apply_data(c, self.user, "task", self.task, {}, True)
            os.environ["KNOWLY_DB"] = str(self.path / "restore.db")
            verified = self.journal.verify(head)
            with db(write=True) as c:
                self.assertIsNotNone(
                    c.execute(
                        "SELECT 1 FROM tasks WHERE user_id=? AND id=?", (self.user, self.task)
                    ).fetchone()
                )
                for event in verified:
                    apply_data(c, event["user_id"], event["kind"], event["entity_id"], {}, True)
                    apply_data(c, event["user_id"], event["kind"], event["entity_id"], {}, True)
            with db(read_only=True) as c:
                self.assertIsNone(
                    c.execute(
                        "SELECT 1 FROM tasks WHERE user_id=? AND id=?", (self.user, self.task)
                    ).fetchone()
                )
