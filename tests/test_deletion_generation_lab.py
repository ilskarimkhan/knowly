"""Generation-aware synthetic replay must preserve newer and foreign tasks."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet

from app.db import db
from app.models import Task
from app.service import add_task
from app.sync import apply_data
from tools.deletion_generation_lab import GenerationConflict, replay
from tools.deletion_journal_lab import ZERO, Journal


class GenerationLab(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_DB": str(Path(self.tmp.name) / "test.db"),
                "KNOWLY_MODE": "cloud",
            },
            clear=True,
        )
        self.env.start()
        self.user, self.other = str(uuid4()), str(uuid4())
        self.journal = Journal(Path(self.tmp.name) / "journal", Fernet.generate_key())
        self.journal.initialize()
        with db(write=True) as c:
            c.execute(
                "CREATE TABLE lab_task_generations(task_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,generation TEXT NOT NULL)"
            )

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def task(self):
        generation = str(uuid4())
        with db(write=True) as c:
            task = add_task(
                c,
                self.user,
                Task(title="Synthetic", duration_minutes=30, deadline="2030-01-10T12:00:00Z"),
            )
            c.execute(
                "INSERT INTO lab_task_generations VALUES(?,?,?)", (task, self.user, generation)
            )
        return task, generation

    def event(self, task, generation):
        return {
            "event_id": str(uuid4()),
            "user_id": self.user,
            "kind": "task",
            "entity_id": task,
            "generation": generation,
        }

    def verified(self, events):
        head = (0, ZERO)
        for event in events:
            head = self.journal.append(event, head)
        return self.journal.verify(head)

    def test_matching_authenticated_generation_is_deleted_and_retry_is_idempotent(self):
        task, generation = self.task()
        event = self.event(task, generation)
        verified = self.verified([event])
        with db(write=True) as c:
            replay(c, verified)
            replay(c, verified)
        with db(read_only=True) as c:
            self.assertIsNone(c.execute("SELECT id FROM tasks WHERE id=?", (task,)).fetchone())

    def test_old_event_does_not_delete_recreated_task(self):
        task, old_generation = self.task()
        verified = self.verified([self.event(task, old_generation)])
        new_generation = str(uuid4())
        with db(write=True) as c:
            apply_data(c, self.user, "task", task, {}, True)
            c.execute("DELETE FROM lab_task_generations WHERE task_id=?", (task,))
            c.execute(
                "INSERT INTO tasks VALUES(?,?,?,?,?,?)",
                (task, self.user, None, "New", 30, "2030-01-10T12:00:00Z"),
            )
            c.execute(
                "INSERT INTO task_details VALUES(?,?,?,?,?,?,?)",
                (task, self.user, "scheduled", "General", 0, 1, None),
            )
            c.execute(
                "INSERT INTO lab_task_generations VALUES(?,?,?)", (task, self.user, new_generation)
            )
        with self.assertRaises(GenerationConflict), db(write=True) as c:
            replay(c, verified)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT title FROM tasks WHERE id=?", (task,)).fetchone()["title"], "New"
            )

    def test_missing_generation_foreign_owner_and_untracked_row_are_rejected(self):
        task, generation = self.task()
        legacy = self.event(task, generation)
        del legacy["generation"]
        verified = self.verified([legacy])
        with self.assertRaises(GenerationConflict), db(write=True) as c:
            replay(c, verified)
        foreign = {**self.event(task, generation), "user_id": self.other}
        with self.assertRaises(GenerationConflict), db(write=True) as c:
            replay(c, [foreign])
        with db(write=True) as c:
            c.execute("DELETE FROM lab_task_generations WHERE task_id=?", (task,))
        with self.assertRaises(GenerationConflict), db(write=True) as c:
            replay(c, [self.event(task, generation)])
        with db(read_only=True) as c:
            self.assertIsNotNone(c.execute("SELECT id FROM tasks WHERE id=?", (task,)).fetchone())

    def test_batch_conflict_leaves_all_tasks_untouched(self):
        first, first_generation = self.task()
        second, _ = self.task()
        events = self.verified(
            [self.event(first, first_generation), self.event(second, str(uuid4()))]
        )
        with self.assertRaises(GenerationConflict), db(write=True) as c:
            replay(c, events)
        with db(read_only=True) as c:
            self.assertEqual(c.execute("SELECT count(*) AS n FROM tasks").fetchone()["n"], 2)

    def test_event_id_cannot_be_reused_with_another_generation(self):
        task, generation = self.task()
        event = self.event(task, generation)
        head = self.journal.append(event, (0, ZERO))
        with self.assertRaises(ValueError):
            self.journal.append({**event, "generation": str(uuid4())}, head)

    @unittest.skipUnless(
        os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "Laboratory requires POSIX locks"
    )
    def test_generation_survives_protocol_crash_and_is_used_for_replay(self):
        from tools.deletion_checkpoint_lab import Checkpoint
        from tools.deletion_protocol_lab import Protocol
        from tools.deletion_witness_lab import Witness

        path, ident = Path(self.tmp.name), str(uuid4())
        checkpoint = Checkpoint(path / "checkpoint", os.urandom(32), ident)
        witness = Witness(path / "witness", os.urandom(32), ident)
        protocol = Protocol(
            path / "intent", Fernet.generate_key(), self.journal, checkpoint, witness
        )
        for store in (checkpoint, witness, protocol):
            store.initialize()
        task, generation = self.task()
        event = self.event(task, generation)

        def crash(stage):
            if stage == "journal":
                raise RuntimeError("synthetic crash")

        with self.assertRaises(RuntimeError):
            protocol.record(event, crash)
        protocol.record(event)
        verified = witness.verify(self.journal, checkpoint)
        self.assertEqual(verified, [event])
        with db(write=True) as c:
            replay(c, verified)
        with db(read_only=True) as c:
            self.assertIsNone(c.execute("SELECT id FROM tasks WHERE id=?", (task,)).fetchone())

    def test_replay_refuses_a_connection_without_a_transaction(self):
        with db() as c:
            with self.assertRaises(ValueError):
                replay(c, [])

    def test_concurrent_recreation_waits_for_replay_and_old_event_then_conflicts(self):
        task, generation = self.task()
        verified = self.verified([self.event(task, generation)])
        started, finished = Event(), Event()

        def recreate():
            started.set()
            with db(write=True) as c:
                c.execute(
                    "INSERT INTO tasks VALUES(?,?,?,?,?,?)",
                    (task, self.user, None, "New", 30, "2030-01-10T12:00:00Z"),
                )
                c.execute(
                    "INSERT INTO task_details VALUES(?,?,?,?,?,?,?)",
                    (task, self.user, "scheduled", "General", 0, 1, None),
                )
                c.execute(
                    "INSERT INTO lab_task_generations VALUES(?,?,?)",
                    (task, self.user, str(uuid4())),
                )
            finished.set()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with db(write=True) as c:
                future = pool.submit(recreate)
                self.assertTrue(started.wait(2))
                self.assertFalse(finished.wait(0.05))
                replay(c, verified)
            future.result(timeout=3)
        with self.assertRaises(GenerationConflict), db(write=True) as c:
            replay(c, verified)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT title FROM tasks WHERE id=?", (task,)).fetchone()["title"], "New"
            )
