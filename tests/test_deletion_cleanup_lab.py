"""Durable fixture receipts and retry behavior across independent stores."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from app.db import db
from app.documents import activate_original
from tools.deletion_cleanup_lab import SyntheticStorage, deliver
from tools.deletion_document_generation_lab import replay
from tools.deletion_generation_lab import GenerationConflict


class CleanupLab(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_DB": str(root / "fixture.db"),
            },
            clear=True,
        )
        self.env.start()
        self.storage = SyntheticStorage(root / "objects.db")
        self.storage.initialize()
        self.user = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "CREATE TABLE lab_document_generations(document_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,generation TEXT NOT NULL)"
            )
            c.execute(
                "CREATE TABLE lab_original_cleanup(user_id TEXT NOT NULL,document_id TEXT NOT NULL,document_generation TEXT NOT NULL,original_generation TEXT NOT NULL,kind TEXT NOT NULL,PRIMARY KEY(user_id,document_id,document_generation,original_generation))"
            )
            c.execute(
                "CREATE TABLE lab_cleanup_receipts(user_id TEXT NOT NULL,document_id TEXT NOT NULL,document_generation TEXT NOT NULL,original_generation TEXT NOT NULL,result TEXT NOT NULL,PRIMARY KEY(user_id,document_id,document_generation,original_generation))"
            )

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def intent(self):
        event = {
            "event_id": str(uuid4()),
            "user_id": self.user,
            "kind": "document",
            "entity_id": str(uuid4()),
            "generation": str(uuid4()),
            "original_generation": str(uuid4()),
        }
        key = (self.user, event["entity_id"], event["original_generation"], "txt")
        self.storage.create(key)
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (event["entity_id"], self.user, "fixture.txt", "txt", "{}", "synthetic"),
            )
            c.execute(
                "INSERT INTO lab_document_generations VALUES(?,?,?)",
                (event["entity_id"], self.user, event["generation"]),
            )
            activate_original(c, self.user, event["entity_id"], "txt", event["original_generation"])
            replay(c, [event])
        return event, key

    def receipt(self, event):
        with db(read_only=True) as c:
            return c.execute(
                "SELECT result FROM lab_cleanup_receipts WHERE user_id=? AND document_id=? AND document_generation=? AND original_generation=?",
                (self.user, event["entity_id"], event["generation"], event["original_generation"]),
            ).fetchone()

    def test_crashes_before_and_after_storage_or_commit_are_retried(self):
        for stage in ("before_storage", "after_storage", "before_commit", "after_commit"):
            with self.subTest(stage=stage):
                event, key = self.intent()

                def crash(current, target_stage=stage):
                    if current == target_stage:
                        raise RuntimeError("simulated crash")

                with self.assertRaisesRegex(RuntimeError, "simulated crash"):
                    deliver(event, self.storage, crash)
                self.assertEqual(self.storage.present(key), stage == "before_storage")
                self.assertEqual(self.receipt(event) is not None, stage == "after_commit")
                result = deliver(event, self.storage)
                self.assertEqual(
                    result, "deleted" if stage in ("before_storage", "after_commit") else "absent"
                )
                self.assertFalse(self.storage.present(key))
                self.assertEqual(self.receipt(event)["result"], result)
                with patch.object(
                    self.storage,
                    "delete",
                    side_effect=AssertionError("receipt must prevent another call"),
                ):
                    self.assertEqual(deliver(event, self.storage), result)

    def test_timeout_after_deletion_or_unconfirmed_result_does_not_acknowledge(self):
        for failure in ("timeout", "unconfirmed"):
            with self.subTest(failure=failure):
                event, key = self.intent()
                real_delete = self.storage.delete

                def uncertain(target, delete=real_delete, outcome=failure):
                    delete(target)
                    if outcome == "timeout":
                        raise TimeoutError("unknown outcome")
                    return None

                with (
                    patch.object(self.storage, "delete", side_effect=uncertain),
                    self.assertRaises((TimeoutError, ValueError)),
                ):
                    deliver(event, self.storage)
                self.assertIsNone(self.receipt(event))
                self.assertFalse(self.storage.present(key))
                self.assertEqual(deliver(event, self.storage), "absent")

    def test_recreated_document_retains_new_original_and_old_cleanup_can_finish(self):
        event, old = self.intent()
        new_generation, new_original = str(uuid4()), str(uuid4())
        new = (self.user, event["entity_id"], new_original, "txt")
        self.storage.create(new)
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (event["entity_id"], self.user, "new.txt", "txt", "{}", "new"),
            )
            c.execute(
                "INSERT INTO lab_document_generations VALUES(?,?,?)",
                (event["entity_id"], self.user, new_generation),
            )
            activate_original(c, self.user, event["entity_id"], "txt", new_original)
        self.assertEqual(deliver(event, self.storage), "deleted")
        self.assertFalse(self.storage.present(old))
        self.assertTrue(self.storage.present(new))
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT generation FROM document_originals WHERE user_id=? AND document_id=?",
                    (self.user, event["entity_id"]),
                ).fetchone()["generation"],
                new_original,
            )

    def test_missing_intent_and_reused_live_original_refuse_deletion(self):
        event, key = self.intent()
        with self.assertRaises(GenerationConflict):
            deliver({**event, "original_generation": str(uuid4())}, self.storage)
        with self.assertRaises(GenerationConflict):
            deliver({**event, "user_id": str(uuid4())}, self.storage)
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (event["entity_id"], self.user, "new.txt", "txt", "{}", "new"),
            )
            c.execute(
                "INSERT INTO lab_document_generations VALUES(?,?,?)",
                (event["entity_id"], self.user, str(uuid4())),
            )
        with self.assertRaises(GenerationConflict):
            deliver(event, self.storage)
        self.assertTrue(self.storage.present(key))
        self.assertIsNone(self.receipt(event))

    def test_two_cooperating_workers_serialize_and_use_one_receipt(self):
        event, key = self.intent()
        entered, release, second_started = Event(), Event(), Event()

        def hold(stage):
            if stage == "after_storage":
                entered.set()
                if not release.wait(3):
                    raise TimeoutError("fixture release")

        def second():
            second_started.set()
            return deliver(event, self.storage)

        with (
            patch.object(self.storage, "delete", wraps=self.storage.delete) as delete,
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            first = pool.submit(deliver, event, self.storage, hold)
            try:
                self.assertTrue(entered.wait(3))
                other = pool.submit(second)
                self.assertTrue(second_started.wait(3))
                self.assertFalse(other.done())
            finally:
                release.set()
            self.assertEqual(first.result(timeout=3), "deleted")
            self.assertEqual(other.result(timeout=3), "deleted")
            self.assertEqual(delete.call_count, 1)
        self.assertFalse(self.storage.present(key))
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM lab_cleanup_receipts").fetchone()["n"], 1
            )
