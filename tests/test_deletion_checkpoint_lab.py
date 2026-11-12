"""Separate synthetic checkpoint, stale writers and a crash between stores."""

import os
import shutil
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from cryptography.fernet import Fernet

from tools.deletion_checkpoint_lab import Checkpoint
from tools.deletion_journal_lab import ZERO, Journal


class CheckpointLab(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name)
        self.key = os.urandom(32)
        self.journal_id = str(uuid4())
        self.checkpoint = Checkpoint(self.path / "checkpoint.db", self.key, self.journal_id)
        self.journal = Journal(self.path / "journal.db", Fernet.generate_key())
        self.checkpoint.initialize()
        self.journal.initialize()
        self.event = {
            "event_id": str(uuid4()),
            "user_id": str(uuid4()),
            "kind": "task",
            "entity_id": str(uuid4()),
        }

    def tearDown(self):
        self.folder.cleanup()

    def test_crash_between_journal_commit_and_checkpoint_fails_closed(self):
        head = self.checkpoint.read()
        next_head = self.journal.append(self.event, head)
        # Simulate losing the process before updating the independent checkpoint.
        with self.assertRaises(ValueError):
            self.journal.verify(self.checkpoint.read())
        self.assertEqual(self.journal.verify(next_head), [self.event])
        self.assertEqual(self.checkpoint.advance(head, next_head), next_head)
        self.assertEqual(self.journal.verify(self.checkpoint.read()), [self.event])
        with self.assertRaises(ValueError):
            self.checkpoint.advance(head, next_head)

    def test_checkpoint_tampering_wrong_key_and_wrong_journal_are_rejected(self):
        self.assertEqual(self.checkpoint.read(), (0, ZERO))
        with self.assertRaises(ValueError):
            Checkpoint(self.checkpoint.path, os.urandom(32), self.journal_id).read()
        with self.assertRaises(ValueError):
            Checkpoint(self.checkpoint.path, self.key, str(uuid4())).read()
        with closing(sqlite3.connect(self.checkpoint.path)) as c, c:
            c.execute("UPDATE checkpoint SET seq=1")
        with self.assertRaises(ValueError):
            self.checkpoint.read()

    def test_two_writers_cannot_advance_one_checkpoint_twice(self):
        head = self.checkpoint.read()

        def update(digest):
            try:
                return self.checkpoint.advance(head, (1, digest * 64))
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(update, ("a", "b")))
        self.assertEqual(sum(item is not None for item in results), 1)

    def test_rolling_back_both_files_needs_a_separate_witness(self):
        old_journal = self.path / "old-journal.db"
        old_checkpoint = self.path / "old-checkpoint.db"
        shutil.copyfile(self.journal.path, old_journal)
        shutil.copyfile(self.checkpoint.path, old_checkpoint)
        newer = self.journal.append(self.event, self.checkpoint.read())
        self.checkpoint.advance((0, ZERO), newer)
        shutil.copyfile(old_journal, self.journal.path)
        shutil.copyfile(old_checkpoint, self.checkpoint.path)
        # Both rolled-back files remain internally valid; only an independent
        # trusted witness of the newer head exposes the loss.
        self.assertEqual(self.journal.verify(self.checkpoint.read()), [])
        with self.assertRaises(ValueError):
            self.journal.verify(newer)
