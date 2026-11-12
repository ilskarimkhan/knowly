"""Durable cleanup is registered before upload and fenced against activation."""

import hashlib
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException

from app.db import db
from app.documents import (
    activate_staged_original,
    object_path,
    original,
    reserve_staged_cleanup,
    store_original,
)
from app.service import enqueue
from app.watch import retry_staged_cleanup, tick
from app.worker import claim, complete, dispatch, fail


class StagedCleanup(unittest.IsolatedAsyncioTestCase):
    postgres = False

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        environment = {
            "KNOWLY_DB": self.tmp.name + "/db",
            "KNOWLY_FILE_ROOT": self.tmp.name + "/files",
            "KNOWLY_NODE_ROLE": "device",
            "KNOWLY_MODE": "local",
        }
        if self.postgres:
            environment.update(
                DATABASE_URL=os.environ["KNOWLY_TEST_POSTGRES"],
                KNOWLY_NODE_ROLE="server",
                KNOWLY_MODE="cloud",
                KNOWLY_STORAGE="local",
            )
        self.env = patch.dict(os.environ, environment, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.user, self.document, self.generation = (str(uuid4()) for _ in range(3))
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )

    async def asyncTearDown(self):
        if self.postgres:
            with db(write=True) as c:
                for table in (
                    "jobs",
                    "queue_turns",
                    "document_originals",
                    "documents",
                    "account_erasure",
                ):
                    c.execute(f"DELETE FROM {table} WHERE user_id=?", (self.user,))
                c.execute("DELETE FROM quota_counters WHERE subject=?", ("user:" + self.user,))
                c.execute("DELETE FROM users WHERE id=?", (self.user,))

    async def staged(self):
        with db(write=True) as c:
            job = reserve_staged_cleanup(c, self.user, self.document, "txt", self.generation)
        await store_original(
            self.user, self.document, "txt", b"synthetic", generation=self.generation
        )
        return job

    def path(self):
        return (
            Path(self.tmp.name)
            / "files"
            / object_path(self.user, self.document, "txt", self.generation)
        )

    def ready(self, job):
        with db(write=True) as c:
            c.execute("UPDATE jobs SET available_at=0 WHERE id=?", (job,))

    def row(self, job):
        with db(read_only=True) as c:
            return dict(c.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone())

    def claim_service(self):
        with db(read_only=True) as c:
            excluded = tuple(
                row["user_id"]
                for row in c.execute(
                    "SELECT DISTINCT user_id FROM jobs WHERE user_id<>?", (self.user,)
                ).fetchall()
            )
        return claim("service", exclude_users=excluded)

    async def test_crash_after_upload_is_recovered_by_worker(self):
        job = await self.staged()
        self.assertTrue(self.path().exists())
        self.assertIsNone(self.claim_service())
        self.ready(job)
        taken = self.claim_service()
        self.assertEqual(taken["id"], job)
        self.assertEqual(await dispatch(taken), {"status": "deleted"})
        self.assertTrue(complete(taken, {"status": "deleted"}))
        self.assertFalse(self.path().exists())

    async def test_activation_and_cleanup_claim_cannot_both_win(self):
        job = await self.staged()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (self.document, self.user, "a.txt", "txt", "{}", "synthetic"),
            )
            activate_staged_original(c, self.user, self.document, "txt", self.generation, job)
        self.assertEqual(self.row(job)["status"], "cancelled")
        self.ready(job)
        self.assertIsNone(self.claim_service())
        self.assertEqual(await original(self.user, self.document, "txt"), b"synthetic")

    async def test_claimed_cleanup_prevents_late_activation(self):
        job = await self.staged()
        self.ready(job)
        taken = self.claim_service()
        with self.assertRaises(HTTPException), db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (self.document, self.user, "a.txt", "txt", "{}", "synthetic"),
            )
            activate_staged_original(c, self.user, self.document, "txt", self.generation, job)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute("SELECT id FROM documents WHERE id=?", (self.document,)).fetchone()
            )
        self.assertEqual(await dispatch(taken), {"status": "deleted"})
        self.assertTrue(complete(taken, {"status": "deleted"}))
        self.assertFalse(self.path().exists())

    async def test_failed_cleanup_resumes_after_exhaustion_and_capacity(self):
        job = await self.staged()
        for _ in range(5):
            self.ready(job)
            taken = self.claim_service()
            self.assertTrue(fail(taken, RuntimeError("synthetic error")))
        self.assertEqual(self.row(job)["status"], "failed")
        with patch.dict(os.environ, {"KNOWLY_MAX_SERVICE_PENDING_JOBS": "1"}):
            with db(write=True) as c:
                blocker = enqueue(c, self.user, "renew", {}, "blocker")
                now = time.time() + 1000
                self.assertEqual(retry_staged_cleanup(c, now=now), 0)
                c.execute("UPDATE jobs SET status='completed' WHERE id=?", (blocker,))
                self.assertEqual(retry_staged_cleanup(c, now=now + 61), 1)
        self.ready(job)
        taken = self.claim_service()
        self.assertEqual(await dispatch(taken), {"status": "deleted"})
        self.assertTrue(complete(taken, {"status": "deleted"}))
        self.assertFalse(self.path().exists())

    async def test_expired_last_lease_is_requeued_and_cleanup_retried(self):
        job = await self.staged()
        self.ready(job)
        taken = self.claim_service()
        with db(write=True) as c:
            c.execute("UPDATE jobs SET attempts=5,lease_until=0 WHERE id=?", (job,))
        self.assertIsNone(self.claim_service())
        self.assertEqual(self.row(job)["status"], "failed")
        with db(write=True) as c:
            self.assertEqual(retry_staged_cleanup(c, now=time.time() + 1000), 1)
        self.ready(job)
        taken = self.claim_service()
        self.assertEqual(await dispatch(taken), {"status": "deleted"})
        self.assertTrue(complete(taken, {"status": "deleted"}))
        self.assertFalse(self.path().exists())

    async def test_retry_does_not_revive_other_jobs_or_erased_accounts(self):
        job = await self.staged()
        with db(write=True) as c:
            other = enqueue(c, self.user, "delete_original", {}, "ordinary-deletion")
            c.execute(
                "UPDATE jobs SET status='failed',available_at=0 WHERE id IN (?,?)", (job, other)
            )
            self.assertEqual(retry_staged_cleanup(c), 1)
            self.assertEqual(
                c.execute("SELECT status FROM jobs WHERE id=?", (other,)).fetchone()["status"],
                "failed",
            )
            c.execute("UPDATE jobs SET status='failed',available_at=0 WHERE id=?", (job,))
            c.execute(
                "INSERT INTO account_erasure VALUES(?,?,?,NULL)",
                (self.user, "pending", "2030-01-01T00:00:00Z"),
            )
            self.assertEqual(retry_staged_cleanup(c), 0)
            self.assertEqual(
                c.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()["status"],
                "failed",
            )

    async def test_periodic_worker_requeues_exhausted_cleanup(self):
        job = await self.staged()
        with db(write=True) as c:
            c.execute("UPDATE jobs SET status='failed',available_at=0 WHERE id=?", (job,))
        with patch("app.watch.draft_cleanup_due", return_value=True):
            tick()
        self.assertEqual(self.row(job)["status"], "pending")

    async def test_rolled_back_activation_keeps_cleanup_pending(self):
        job = await self.staged()
        with self.assertRaisesRegex(RuntimeError, "rollback"), db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (self.document, self.user, "a.txt", "txt", "{}", "synthetic"),
            )
            activate_staged_original(c, self.user, self.document, "txt", self.generation, job)
            raise RuntimeError("rollback")
        self.assertEqual(self.row(job)["status"], "pending")
        self.ready(job)
        taken = self.claim_service()
        self.assertEqual(await dispatch(taken), {"status": "deleted"})
        self.assertTrue(complete(taken, {"status": "deleted"}))
        self.assertFalse(self.path().exists())


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class StagedCleanupPostgreSQL(StagedCleanup):
    postgres = True

    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass()
