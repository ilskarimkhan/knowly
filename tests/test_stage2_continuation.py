"""Synthetic lifecycle tests: no provider access and no recall claims."""

import hashlib
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException

from app.continuation import _partition, finalize, release, reserve
from app.continuation_schema import SCHEMA
from app.db import db


class Continuation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "DATABASE_URL": "",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_AUTH_MODE": "local",
            },
            clear=True,
        )
        self.env.start()
        self.user, self.other, self.document = str(uuid4()), str(uuid4()), str(uuid4())
        self.text = "".join(f"Задание {i}: повторить тему.\n" for i in range(1000))
        with db() as c:
            c.executescript(SCHEMA)
            for user in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (user, hashlib.sha256(user.encode()).hexdigest()),
                )
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (self.document, self.user, "test.txt", "txt", "{}", self.text),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (self.user, self.document),
            )

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def acquire(self, request="r1", now=100, text=None):
        with db(write=True) as c:
            return reserve(
                c,
                self.user,
                self.document,
                self.text if text is None else text,
                request,
                now=now,
                lease_seconds=10,
            )

    def finish(self, lease, request="r1", count=0, now=105, text=None, proposal=None):
        with db(write=True) as c:
            return finalize(
                c,
                self.user,
                self.document,
                self.text if text is None else text,
                request,
                lease,
                count,
                proposal,
                now=now,
            )

    def test_large_unicode_text_preserves_exact_offsets_and_progress(self):
        self.assertGreater(len(self.text), 20000)
        chunks = _partition(self.text, 0, len(self.text))
        self.assertEqual("".join(self.text[start:end] for start, end in chunks), self.text)
        self.assertEqual(chunks[0][0], 0)
        self.assertEqual(chunks[-1][1], len(self.text))
        for request in range(len(chunks)):
            lease = self.acquire(str(request))
            self.assertEqual(lease["text"], self.text[lease["start"] : lease["end"]])
            result = self.finish(lease, str(request))
        self.assertTrue(result["progress"]["text_scanned"])
        self.assertFalse(result["progress"]["recall_verified"])
        self.assertEqual(result["progress"]["examined_chars"], len(self.text))
        self.assertEqual(self.acquire("done")["status"], "scanned")

    def test_retries_replay_receipt_without_regenerating_or_reapplying(self):
        lease = self.acquire()
        self.assertEqual(self.acquire()["status"], "busy")
        with db(write=True) as c:
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                ("proposal", self.user, 0, "[]", "pending"),
            )
        first = self.finish(lease, count=1, proposal="proposal")
        retry = self.acquire()
        self.assertEqual(
            (retry["status"], retry["proposal_id"], retry["replayed"]),
            ("completed", "proposal", True),
        )
        self.assertEqual(first["start"], retry["start"])

    def test_saturated_span_splits_and_never_skips_original_range(self):
        lease = self.acquire()
        result = self.finish(lease, count=8)
        self.assertEqual(result["status"], "split")
        self.assertEqual(result["progress"]["examined_chars"], 0)
        first = self.acquire("next")
        self.assertEqual(first["start"], lease["start"])
        self.assertLess(first["end"], lease["end"])
        self.assertEqual(self.acquire()["status"], "split")

    def test_unpartitionable_saturated_text_stays_unresolved(self):
        short = "Б" * 200
        with db(write=True) as c:
            c.execute("UPDATE documents SET text=? WHERE id=?", (short, self.document))
        lease = self.acquire(text=short)
        result = self.finish(lease, count=8, text=short)
        self.assertEqual(result["status"], "unresolved")
        self.assertEqual(result["progress"]["examined_chars"], 0)
        self.assertFalse(result["progress"]["text_scanned"])
        self.assertEqual(self.acquire("again", text=short)["status"], "unresolved")

    def test_expired_lease_cannot_commit_after_replacement(self):
        old = self.acquire(now=100)
        self.assertEqual(self.acquire("other", now=101)["status"], "busy")
        new = self.acquire("other", now=111)
        self.assertEqual(new["start"], old["start"])
        with self.assertRaises(HTTPException) as e:
            self.finish(old, now=112)
        self.assertEqual(e.exception.status_code, 409)
        self.assertEqual(self.finish(new, "other", now=112)["status"], "completed")
        self.assertEqual(self.acquire(now=113)["status"], "superseded")

    def test_parallel_requests_have_only_one_active_lease(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(lambda ident: self.acquire(ident), ("parallel-a", "parallel-b"))
            )
        self.assertEqual(sorted(result["status"] for result in results), ["busy", "leased"])
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM extraction_spans WHERE status='leased'"
                ).fetchone()["n"],
                1,
            )

    def test_other_users_proposal_cannot_be_committed_to_ledger(self):
        lease = self.acquire()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                ("foreign", self.other, 0, "[]", "pending"),
            )
        with self.assertRaises(HTTPException) as error:
            self.finish(lease, count=1, proposal="foreign")
        self.assertEqual(error.exception.status_code, 409)
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT status FROM extraction_spans WHERE lease_token=?", (lease["token"],)
                ).fetchone()["status"],
                "leased",
            )

    def test_revoke_before_completion_blocks_commit(self):
        lease = self.acquire()
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (self.document,)
            )
        with self.assertRaises(HTTPException) as e:
            self.finish(lease)
        self.assertEqual(e.exception.status_code, 403)
        with db(write=True) as c:
            self.assertTrue(release(c, self.user, self.document, "r1", lease["token"]))
        with self.assertRaises(HTTPException):
            self.acquire("r2")

    def test_changed_document_invalidates_old_lease_and_restarts(self):
        old = self.acquire()
        edited = self.text + "Новое задание"
        with db(write=True) as c:
            c.execute("UPDATE documents SET text=? WHERE id=?", (edited, self.document))
        with self.assertRaises(HTTPException):
            self.finish(old)
        new = self.acquire("new", text=edited)
        self.assertNotEqual(new["digest"], old["digest"])
        self.assertEqual(new["start"], 0)

    def test_cross_tenant_or_deleted_document_denied_and_cascades(self):
        with db(write=True) as c:
            with self.assertRaises(HTTPException) as e:
                reserve(c, self.other, self.document, self.text, "x", now=100)
            self.assertEqual(e.exception.status_code, 404)
        self.acquire()
        with db(write=True) as c:
            c.execute("DELETE FROM documents WHERE id=? AND user_id=?", (self.document, self.user))
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM extraction_sessions").fetchone()["n"], 0
            )
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM extraction_spans").fetchone()["n"], 0
            )
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM extraction_receipts").fetchone()["n"], 0
            )

    def test_outcome_and_proposal_are_atomic(self):
        lease = self.acquire()
        with self.assertRaises(RuntimeError), db(write=True) as c:
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                ("proposal", self.user, 0, "[]", "pending"),
            )
            finalize(c, self.user, self.document, self.text, "r1", lease, 1, "proposal", now=105)
            raise RuntimeError("simulate crash before commit")
        with db() as c:
            self.assertIsNone(c.execute("SELECT 1 FROM proposals WHERE id='proposal'").fetchone())
            self.assertEqual(
                c.execute(
                    "SELECT status FROM extraction_spans WHERE lease_token=?", (lease["token"],)
                ).fetchone()["status"],
                "leased",
            )
