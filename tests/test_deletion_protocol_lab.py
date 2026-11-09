"""Synthetic single-writer protocol must not acknowledge incomplete storage."""

import multiprocessing
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet

from tools.deletion_checkpoint_lab import Checkpoint
from tools.deletion_journal_lab import ZERO, Journal
from tools.deletion_protocol_lab import Protocol
from tools.deletion_witness_lab import Witness


def interrupt_after_intent(
    root, journal_key, checkpoint_key, witness_key, intent_key, ident, event, ready
):
    import time

    path = Path(root)
    journal = Journal(path / "journal", journal_key)
    checkpoint = Checkpoint(path / "checkpoint", checkpoint_key, ident)
    witness = Witness(path / "witness", witness_key, ident)
    protocol = Protocol(path / "intent", intent_key, journal, checkpoint, witness)

    def pause(stage):
        if stage == "intent":
            ready.set()
            time.sleep(10)

    protocol.record(event, pause)


@unittest.skipUnless(
    os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "Laboratory requires POSIX file locks"
)
class ProtocolLab(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path, ident = Path(self.tmp.name), str(uuid4())
        self.ident = ident
        self.journal_key, self.checkpoint_key, self.witness_key, self.intent_key = (
            Fernet.generate_key(),
            os.urandom(32),
            os.urandom(32),
            Fernet.generate_key(),
        )
        self.journal = Journal(path / "journal", self.journal_key)
        self.checkpoint = Checkpoint(path / "checkpoint", self.checkpoint_key, ident)
        self.witness = Witness(path / "witness", self.witness_key, ident)
        self.protocol = Protocol(
            path / "intent", self.intent_key, self.journal, self.checkpoint, self.witness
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
        with closing(sqlite3.connect(self.protocol.path)) as c, c:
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

    def test_two_writers_are_serialized_for_the_entire_operation(self):
        entered, release = Event(), Event()
        second = {**self.event, "event_id": str(uuid4())}

        def pause(stage):
            if stage == "intent":
                entered.set()
                if not release.wait(5):
                    raise AssertionError("Writer watchdog expired")

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.protocol.record, self.event, pause)
            try:
                self.assertTrue(entered.wait(3))
                with self.assertRaises(BlockingIOError):
                    self.protocol.record(second)
            finally:
                release.set()
            self.assertEqual(future.result(timeout=3)[0], 1)
        self.assertEqual(self.protocol.record(second)[0], 2)
        self.assertEqual(self.witness.verify(self.journal, self.checkpoint), [self.event, second])

    def test_process_death_releases_local_writer_lock(self):
        context = multiprocessing.get_context("spawn")
        ready = context.Event()
        process = context.Process(
            target=interrupt_after_intent,
            args=(
                self.tmp.name,
                self.journal_key,
                self.checkpoint_key,
                self.witness_key,
                self.intent_key,
                self.ident,
                self.event,
                ready,
            ),
        )
        process.start()
        try:
            self.assertTrue(ready.wait(4))
            with self.assertRaises(BlockingIOError):
                self.protocol.record(self.event)
        finally:
            process.terminate()
            process.join(4)
            if process.is_alive():
                process.kill()
                process.join(4)
        self.assertIsNotNone(self.protocol._load())
        self.assertEqual(self.protocol.record(self.event)[0], 1)

    def test_synthetic_real_task_delete_and_restore(self):
        from app.db import db
        from app.models import Task
        from app.service import add_task
        from app.sync import apply_data

        root = Path(self.tmp.name)
        with patch.dict(
            os.environ,
            {
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_DB": str(root / "source.db"),
                "KNOWLY_MODE": "cloud",
            },
            clear=True,
        ):
            with db(write=True) as c:
                task = add_task(
                    c,
                    self.event["user_id"],
                    Task(title="Synthetic", duration_minutes=30, deadline="2030-01-10T12:00:00Z"),
                )
            with (
                closing(sqlite3.connect(root / "source.db")) as source,
                closing(sqlite3.connect(root / "restore.db")) as restored,
            ):
                source.backup(restored)
            event = {**self.event, "entity_id": task}
            self.protocol.record(event)
            with db(write=True) as c:
                apply_data(c, event["user_id"], "task", task, {}, True)
            os.environ["KNOWLY_DB"] = str(root / "restore.db")
            verified = self.witness.verify(self.journal, self.checkpoint)
            with db(write=True) as c:
                self.assertIsNotNone(
                    c.execute(
                        "SELECT 1 FROM tasks WHERE id=? AND user_id=?", (task, event["user_id"])
                    ).fetchone()
                )
                for item in verified:
                    apply_data(c, item["user_id"], item["kind"], item["entity_id"], {}, True)
                self.assertIsNone(
                    c.execute(
                        "SELECT 1 FROM tasks WHERE id=? AND user_id=?", (task, event["user_id"])
                    ).fetchone()
                )

    def test_old_event_cannot_distinguish_a_recreated_task_generation(self):
        from app.db import db
        from app.models import Task
        from app.service import add_task
        from app.sync import apply_data

        root = Path(self.tmp.name)
        with patch.dict(
            os.environ,
            {
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_DB": str(root / "generation.db"),
                "KNOWLY_MODE": "cloud",
            },
            clear=True,
        ):
            with db(write=True) as c:
                task = add_task(
                    c,
                    self.event["user_id"],
                    Task(title="Old", duration_minutes=30, deadline="2030-01-10T12:00:00Z"),
                )
                apply_data(c, self.event["user_id"], "task", task, {}, True)
                c.execute(
                    "INSERT INTO tasks VALUES(?,?,?,?,?,?)",
                    (task, self.event["user_id"], None, "New", 30, "2030-01-10T12:00:00Z"),
                )
                c.execute(
                    "INSERT INTO task_details VALUES(?,?,?,?,?,?,?)",
                    (task, self.event["user_id"], "scheduled", "General", 0, 1, None),
                )
                # Deliberately expose the unsafe outcome on synthetic data.
                apply_data(c, self.event["user_id"], "task", task, {}, True)
                self.assertIsNone(c.execute("SELECT 1 FROM tasks WHERE id=?", (task,)).fetchone())
