"""A third independent synthetic witness detects two-store rollback."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from cryptography.fernet import Fernet

from tools.deletion_checkpoint_lab import Checkpoint
from tools.deletion_journal_lab import ZERO, Journal
from tools.deletion_witness_lab import Witness


class WitnessLab(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name)
        self.journal_id = str(uuid4())
        self.journal = Journal(path / "journal", Fernet.generate_key())
        self.checkpoint = Checkpoint(path / "checkpoint", os.urandom(32), self.journal_id)
        self.witness = Witness(path / "witness", os.urandom(32), self.journal_id)
        self.journal.initialize()
        self.checkpoint.initialize()
        self.witness.initialize()
        self.event = {
            "event_id": str(uuid4()),
            "user_id": str(uuid4()),
            "kind": "task",
            "entity_id": str(uuid4()),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def advance(self):
        old = (0, ZERO)
        new = self.journal.append(self.event, old)
        self.checkpoint.advance(old, new)
        self.witness.accept(self.journal, self.checkpoint, old, new)
        return new

    def test_joint_rollback_is_detected_when_witness_remains_current(self):
        old_journal = self.journal.path.with_name("old-journal")
        old_checkpoint = self.checkpoint.path.with_name("old-checkpoint")
        shutil.copyfile(self.journal.path, old_journal)
        shutil.copyfile(self.checkpoint.path, old_checkpoint)
        self.advance()
        self.assertEqual(self.witness.verify(self.journal, self.checkpoint), [self.event])
        shutil.copyfile(old_journal, self.journal.path)
        shutil.copyfile(old_checkpoint, self.checkpoint.path)
        with self.assertRaises(ValueError):
            self.witness.verify(self.journal, self.checkpoint)

    def test_crash_before_witness_update_refuses_restore(self):
        old = (0, ZERO)
        new = self.journal.append(self.event, old)
        self.checkpoint.advance(old, new)
        with self.assertRaises(ValueError):
            self.witness.verify(self.journal, self.checkpoint)
        # This verifies consistency only; it is not evidence of a real-world
        # deletion or a production-safe automatic recovery decision.
        self.witness.accept(self.journal, self.checkpoint, old, new)
        self.assertEqual(self.witness.verify(self.journal, self.checkpoint), [self.event])

    def test_rollback_of_all_three_files_is_not_detectable_without_fresh_anchor(self):
        paths = [self.journal.path, self.checkpoint.path, self.witness.path]
        copies = [path.with_name("backup-" + path.name) for path in paths]
        for path, copy in zip(paths, copies, strict=True):
            shutil.copyfile(path, copy)
        self.advance()
        for path, copy in zip(paths, copies, strict=True):
            shutil.copyfile(copy, path)
        self.assertEqual(self.witness.verify(self.journal, self.checkpoint), [])

    def test_rejects_aliases_and_mismatched_checkpoint(self):
        alias = self.witness.path.with_name("alias")
        os.link(self.journal.path, alias)
        fake = Witness(alias, os.urandom(32), self.journal_id)
        with self.assertRaises(ValueError):
            fake.verify(self.journal, self.checkpoint)
        with self.assertRaises(ValueError):
            self.witness.accept(self.journal, self.checkpoint, (0, ZERO), (1, "a" * 64))
        foreign = Witness(self.witness.path.with_name("foreign"), os.urandom(32), str(uuid4()))
        foreign.initialize()
        with self.assertRaises(ValueError):
            foreign.verify(self.journal, self.checkpoint)
