"""Synthetic single-writer protocol must not acknowledge incomplete storage."""

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from cryptography.fernet import Fernet

from tools.deletion_checkpoint_lab import Checkpoint
from tools.deletion_journal_lab import ZERO, Journal
from tools.deletion_protocol_lab import Protocol
from tools.deletion_witness_lab import Witness


class ProtocolLab(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path, ident = Path(self.tmp.name), str(uuid4())
        self.journal = Journal(path / "journal", Fernet.generate_key())
        self.checkpoint = Checkpoint(path / "checkpoint", os.urandom(32), ident)
        self.witness = Witness(path / "witness", os.urandom(32), ident)
        self.protocol = Protocol(
            path / "intent", Fernet.generate_key(), self.journal, self.checkpoint, self.witness
        )
        for store in (self.journal, self.checkpoint, self.witness, self.protocol):
            store.initialize()
        self.event = {
            "event_id": str(uuid4()),
            "user_id": str(uuid4()),
            "kind": "task",
            "entity_id": str(uuid4()),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_crash_boundary_resumes_and_lost_ack_is_idempotent(self):
        for stage in ("intent", "journal", "checkpoint", "witness", "cleared"):
            with self.subTest(stage=stage):
                event = {**self.event, "event_id": str(uuid4())}

                def crash(current, expected=stage):
                    if current == expected:
                        raise RuntimeError("synthetic crash")

                with self.assertRaises(RuntimeError):
                    self.protocol.record(event, crash)
                head = self.protocol.record(event)
                self.assertEqual(self.protocol.record(event), head)
                self.assertEqual(self.witness.verify(self.journal, self.checkpoint)[-1], event)

    def test_pending_intent_rejects_changed_event_and_tampering(self):
        def crash(stage):
            if stage == "intent":
                raise RuntimeError("synthetic crash")

        with self.assertRaises(RuntimeError):
            self.protocol.record(self.event, crash)
        with self.assertRaises(ValueError):
            self.protocol.record({**self.event, "entity_id": str(uuid4())})
        with sqlite3.connect(self.protocol.path) as c:
            c.execute("UPDATE intent SET ciphertext=?", (b"forged",))
        with self.assertRaises(ValueError):
            self.protocol.record(self.event)
        self.assertEqual(self.checkpoint.read(), (0, ZERO))

    def test_conflicting_journal_extension_is_never_acknowledged(self):
        def crash(stage):
            if stage == "intent":
                raise RuntimeError("synthetic crash")

        with self.assertRaises(RuntimeError):
            self.protocol.record(self.event, crash)
        other = {**self.event, "event_id": str(uuid4())}
        self.journal.append(other, (0, ZERO))
        with self.assertRaises(ValueError):
            self.protocol.record(self.event)
        self.assertEqual(self.checkpoint.read(), (0, ZERO))
        self.assertEqual(self.witness.anchor.read(), (0, ZERO))
