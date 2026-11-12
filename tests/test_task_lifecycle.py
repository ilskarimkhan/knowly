"""Comprehensive task lifecycle, worker idempotency, lease renewal, and fairness tests."""

import asyncio
import hashlib
import json
import os
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app import worker
from app.db import db
from app.main import app
from app.queueing import (
    enqueue_work_batch,
    is_capacity_error,
    typing_key,
)
from app.security import encrypt
from app.service import enqueue


class TaskLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=True,
        )
        self.env.start()
        self.user = str(uuid4())
        self.other = str(uuid4())
        self.source = str(uuid4())
        with db(write=True) as c:
            for u in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (u, hashlib.sha256(u.encode()).hexdigest()),
                )
                c.execute(
                    "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                    (u, "cloud", "adult", "KZ"),
                )
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (self.source, self.user, "telegram", '["77"]'),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,1)",
                (self.source, self.user, '["77"]'),
            )
            c.execute(
                "INSERT INTO source_secrets VALUES(?,?,?)",
                (self.source, self.user, encrypt('{"bot_token":"test_token"}')),
            )

    async def asyncTearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def job(self, kind="study", user=None, payload=None, dedupe_key=None):
        with db(write=True) as c:
            return enqueue(
                c,
                user or self.user,
                kind,
                payload or {},
                dedupe_key or str(uuid4()),
            )

    def row(self, ident):
        with db(read_only=True) as c:
            r = c.execute("SELECT * FROM jobs WHERE id=?", (ident,)).fetchone()
            return dict(r) if r else None

    async def test_job_status_api_and_successful_lifecycle(self):
        """Job transitions from pending -> running -> completed with result via API."""
        job_id = self.job("study", payload={"task_id": "math101", "provider": "groq"})
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("test-" + self.user, 12345)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        ) as client:
            # 1. Query pending job
            res = await client.get(f"/api/jobs/{job_id}")
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertEqual(data["id"], job_id)
            self.assertEqual(data["kind"], "study")
            self.assertEqual(data["status"], "pending")
            self.assertEqual(data["attempts"], 0)
            self.assertIsNone(data["result"])
            self.assertIsNone(data["error"])

            # 2. Claim job
            claimed = worker.claim("compute")
            self.assertIsNotNone(claimed)
            self.assertEqual(claimed["id"], job_id)
            self.assertEqual(claimed["attempts"], 1)

            res = await client.get(f"/api/jobs/{job_id}")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["status"], "running")
            self.assertEqual(res.json()["attempts"], 1)

            # 3. Complete job
            success_result = {"status": "generated", "pack_id": "p123"}
            saved = worker.complete(claimed, success_result)
            self.assertTrue(saved)

            res = await client.get(f"/api/jobs/{job_id}")
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertEqual(data["status"], "completed")
            self.assertEqual(data["result"], success_result)
            self.assertIsNone(data["error"])

            # 4. Foreign user cannot see the job (404)
            foreign_res = await client.get(
                f"/api/jobs/{job_id}",
                headers={"Authorization": "Bearer " + self.other},
            )
            self.assertEqual(foreign_res.status_code, 404)

            # 5. Non-existent job returns 404
            missing_res = await client.get(f"/api/jobs/{uuid4()}")
            self.assertEqual(missing_res.status_code, 404)

    async def test_compute_transient_failure_backoff_and_safe_notices(self):
        """Transient error schedules exponential backoff and queues a safe notice without secret leak."""
        # Set up a message for failure notification binding
        msg_id = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (msg_id, self.user, self.source, "evt_1", "explain quantum physics"),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (msg_id, self.user, "77", "ext_1", "2026-11-08T00:00:00Z", "agent"),
            )
        job_id = self.job("chat", payload={"message_id": msg_id})

        # Claim attempt 1
        claimed = worker.claim("compute")
        self.assertEqual(claimed["id"], job_id)
        self.assertEqual(claimed["attempts"], 1)

        # Fail attempt 1 with a transient error (e.g. 500 or ConnectionError with secret info)
        secret_error = RuntimeError("Database password leaked in raw stack: secret_xyz_123")
        failed = worker.fail(claimed, secret_error)
        self.assertTrue(failed)

        row = self.row(job_id)
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(row["error"], "RuntimeError")
        # Backoff: 2^1 * 5 = 10s
        self.assertGreaterEqual(row["available_at"], time.time() + 8)

        # Check notification queued
        with db(read_only=True) as c:
            notice = c.execute(
                "SELECT * FROM jobs WHERE user_id=? AND kind='reply' AND dedupe_key=?",
                (self.user, f"job-notice:{job_id}:retry"),
            ).fetchone()
            self.assertIsNotNone(notice)
            notice_payload = json.loads(notice["payload"])
            self.assertIn("Возникла временная ошибка обработки", notice_payload["text"])
            self.assertNotIn("secret_xyz_123", notice_payload["text"])
            self.assertNotIn("RuntimeError", notice_payload["text"])

        # Simulate attempt 2 after available_at
        with db(write=True) as c:
            c.execute("UPDATE jobs SET available_at=0 WHERE id=?", (job_id,))
        claimed2 = worker.claim("compute")
        self.assertEqual(claimed2["id"], job_id)
        self.assertEqual(claimed2["attempts"], 2)

        # Fail attempt 2: notice should NOT be duplicated on intermediate attempts
        worker.fail(claimed2, RuntimeError("another failure"))
        row2 = self.row(job_id)
        self.assertEqual(row2["status"], "pending")
        self.assertEqual(row2["attempts"], 2)
        # Backoff: 2^2 * 5 = 20s
        self.assertGreaterEqual(row2["available_at"], time.time() + 18)

        with db(read_only=True) as c:
            count = c.execute(
                "SELECT count(*) AS n FROM jobs WHERE user_id=? AND kind='reply' AND dedupe_key LIKE 'job-notice:%'",
                (self.user,),
            ).fetchone()["n"]
            self.assertEqual(count, 1)  # No duplicate notice queued

        # Simulate attempts reaching 5 (terminal)
        with db(write=True) as c:
            c.execute("UPDATE jobs SET attempts=4, available_at=0 WHERE id=?", (job_id,))
        claimed5 = worker.claim("compute")
        self.assertEqual(claimed5["attempts"], 5)

        worker.fail(claimed5, RuntimeError("final failure"))
        row5 = self.row(job_id)
        self.assertEqual(row5["status"], "failed")  # Terminal!

        # Terminal notice queued
        with db(read_only=True) as c:
            term_notice = c.execute(
                "SELECT * FROM jobs WHERE user_id=? AND kind='reply' AND dedupe_key=?",
                (self.user, f"job-notice:{job_id}:failed"),
            ).fetchone()
            self.assertIsNotNone(term_notice)
            term_text = json.loads(term_notice["payload"])["text"]
            self.assertIn("Обработку завершить не удалось", term_text)

    async def test_compute_permanent_http_errors_fail_immediately(self):
        """Permanent HTTP status codes (403, 413, 415, 422, 409, 429 quota) transition immediately to failed on attempt 1."""
        test_cases = [
            (
                HTTPException(403, {"code": "DOCUMENT_PERMISSION_REQUIRED"}),
                "нет разрешения на использование документа",
            ),
            (
                HTTPException(403, "cloud ai forbidden"),
                "разрешение на облачный ИИ отсутствует или истекло",
            ),
            (
                HTTPException(413, "too large"),
                "Документ слишком большой",
            ),
            (
                HTTPException(415, {"code": "DOCUMENT_PARTIAL"}),
                "Не удалось прочитать документ полностью",
            ),
            (
                HTTPException(422, "unsupported format"),
                "Не удалось обработать документ",
            ),
            (
                HTTPException(409, "plan conflict"),
                "План изменился после подготовки предложения",
            ),
            (
                HTTPException(429, "daily limit exceeded"),
                "Достигнут суточный лимит обращений к ИИ",
            ),
        ]

        for error, expected_notice_substring in test_cases:
            with self.subTest(error=str(error.detail)):
                msg_id = str(uuid4())
                with db(write=True) as c:
                    c.execute(
                        "INSERT INTO messages VALUES(?,?,?,?,?)",
                        (msg_id, self.user, self.source, str(uuid4()), "test prompt"),
                    )
                    c.execute(
                        "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                        (msg_id, self.user, "77", str(uuid4()), "2026-11-08T00:00:00Z", "agent"),
                    )
                job_id = self.job("chat", payload={"message_id": msg_id})
                claimed = worker.claim("compute")
                self.assertEqual(claimed["id"], job_id)
                self.assertEqual(claimed["attempts"], 1)

                worker.fail(claimed, error)
                row = self.row(job_id)
                self.assertEqual(row["status"], "failed")  # Terminal immediately!

                with db(read_only=True) as c:
                    notice = c.execute(
                        "SELECT * FROM jobs WHERE user_id=? AND kind='reply' AND dedupe_key=?",
                        (self.user, f"job-notice:{job_id}:failed"),
                    ).fetchone()
                    self.assertIsNotNone(notice)
                    notice_text = json.loads(notice["payload"])["text"]
                    self.assertIn(expected_notice_substring, notice_text)

    async def test_capacity_errors_are_retried_and_not_permanent(self):
        """Capacity error (QUEUE_BUSY / QUEUE_FULL) is 429 but must NOT be treated as permanent failure."""
        job_id = self.job("study")
        claimed = worker.claim("compute")
        self.assertEqual(claimed["id"], job_id)
        self.assertEqual(claimed["attempts"], 1)

        cap_err = HTTPException(429, {"code": "QUEUE_BUSY", "queue": "work"})
        self.assertTrue(is_capacity_error(cap_err))

        worker.fail(claimed, cap_err)
        row = self.row(job_id)
        # Should stay pending (retriable), NOT failed!
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["attempts"], 1)
        self.assertGreater(row["available_at"], time.time())

    async def test_outbound_reply_failure_is_delivery_unknown_and_never_retried(self):
        """Outbound reply jobs that fail with timeout or connection error are set to delivery_unknown."""
        job_id = self.job(
            "reply", payload={"source_id": self.source, "channel_id": "77", "text": "hello"}
        )
        with patch.object(
            worker, "dispatch", AsyncMock(side_effect=TimeoutError("Telegram timed out"))
        ):
            await worker.run_once("fast")

        row = self.row(job_id)
        self.assertEqual(row["status"], "delivery_unknown")
        # Must not be available for claim again
        self.assertIsNone(worker.claim("fast"))

    async def test_compute_interruption_requeues_and_restores_attempts(self):
        """Interrupted compute job gets status pending, restores attempts - 1, and delays retry."""
        job_id = self.job("study")
        started = asyncio.Event()

        async def work(j):
            started.set()
            await asyncio.Future()

        with patch.object(worker, "dispatch", work):
            task = asyncio.create_task(worker.run_once("compute"))
            await asyncio.wait_for(started.wait(), 2)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        row = self.row(job_id)
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["attempts"], 0)  # Attempt decremented back!
        self.assertEqual(row["error"], "WorkerInterrupted")
        self.assertGreaterEqual(row["available_at"], time.time() + 25)

    async def test_multi_tenant_round_robin_fairness(self):
        """Verification of fair deficit round-robin turn-taking across multiple users."""
        # User 1 queues 3 compute jobs
        u1_j1 = self.job("study", user=self.user)
        u1_j2 = self.job("study", user=self.user)
        u1_j3 = self.job("study", user=self.user)

        # User 2 queues 1 compute job
        u2_j1 = self.job("study", user=self.other)

        # Explicitly sequence arrival timestamps to eliminate Windows clock resolution collisions
        with db(write=True) as c:
            c.execute("UPDATE jobs SET available_at=100.0 WHERE id=?", (u1_j1,))
            c.execute("UPDATE jobs SET available_at=200.0 WHERE id=?", (u1_j2,))
            c.execute("UPDATE jobs SET available_at=300.0 WHERE id=?", (u1_j3,))
            c.execute("UPDATE jobs SET available_at=150.0 WHERE id=?", (u2_j1,))

        # First claim picks User 1's first job
        c1 = worker.claim("compute")
        self.assertEqual(c1["id"], u1_j1)
        self.assertEqual(c1["user_id"], self.user)
        worker.complete(c1, {"status": "ok"})

        # Second claim MUST pick User 2's job, because User 1 was just served!
        c2 = worker.claim("compute")
        self.assertEqual(c2["id"], u2_j1)
        self.assertEqual(c2["user_id"], self.other)
        worker.complete(c2, {"status": "ok"})

        # Third claim picks User 1's next job
        c3 = worker.claim("compute")
        self.assertEqual(c3["id"], u1_j2)
        self.assertEqual(c3["user_id"], self.user)
        worker.complete(c3, {"status": "ok"})

        # Fourth claim picks User 1's last job
        c4 = worker.claim("compute")
        self.assertEqual(c4["id"], u1_j3)
        worker.complete(c4, {"status": "ok"})

        # No more jobs
        self.assertIsNone(worker.claim("compute"))

    async def test_per_cohort_single_lease_concurrency(self):
        """A user cannot run two compute jobs at the same time, but can run compute and fast concurrently."""
        comp1 = self.job("study", user=self.user)
        comp2 = self.job("study", user=self.user)
        fast1 = self.job("telegram_ui", user=self.user)

        # Claim compute 1
        c_comp1 = worker.claim("compute")
        self.assertEqual(c_comp1["id"], comp1)

        # Trying to claim compute 2 for same user returns None (account compute busy)
        self.assertIsNone(worker.claim("compute"))

        # But claiming fast for same user succeeds (independent cohort!)
        c_fast1 = worker.claim("fast")
        self.assertEqual(c_fast1["id"], fast1)

        # Completing compute 1 unblocks compute 2
        worker.complete(c_comp1, {"status": "done"})
        c_comp2 = worker.claim("compute")
        self.assertEqual(c_comp2["id"], comp2)

    async def test_lease_heartbeat_renewal_and_cancellation_fencing(self):
        """Heartbeat extends lease_until; cancelled job fails renewal and aborts without resurrecting."""
        job_id = self.job("study")
        started = asyncio.Event()
        cancelled_event = asyncio.Event()

        async def work(j):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled_event.set()

        with (
            patch.object(worker, "HEARTBEAT_SECONDS", 0.05),
            patch.object(worker, "dispatch", work),
        ):
            task = asyncio.create_task(worker.run_once("compute"))
            await asyncio.wait_for(started.wait(), 2)

            # While running, mark job as cancelled externally
            with db(write=True) as c:
                c.execute("UPDATE jobs SET status='cancelled' WHERE id=?", (job_id,))

            # Heartbeat will detect lease loss and cancel work
            await asyncio.wait_for(task, 2)

        self.assertTrue(cancelled_event.is_set())
        # Status MUST remain 'cancelled', not 'failed' or 'running'
        self.assertEqual(self.row(job_id)["status"], "cancelled")

    async def test_stale_lease_cannot_mutate_new_owner(self):
        """Worker with an expired lease token cannot complete or fail a job re-claimed by another worker."""
        job_id = self.job("study")
        old_claim = worker.claim("compute")

        # Expire old lease
        with db(write=True) as c:
            c.execute("UPDATE jobs SET lease_until=0 WHERE id=?", (job_id,))

        # Re-claim by new worker
        new_claim = worker.claim("compute")
        self.assertNotEqual(old_claim["lease_token"], new_claim["lease_token"])

        # Old worker attempts to complete or fail
        self.assertFalse(worker.complete(old_claim, {"status": "stale_result"}))
        self.assertFalse(worker.fail(old_claim, RuntimeError("stale_error")))

        # State remains cleanly owned by new worker
        row = self.row(job_id)
        self.assertEqual(row["status"], "running")
        self.assertEqual(row["lease_token"], new_claim["lease_token"])
        self.assertIsNone(row["result"])

    async def test_manual_retry_api_and_replay_safety(self):
        """Only failed replay-safe jobs can be retried via /api/jobs/{id}/retry; resets attempts to 0."""
        # 1. Replay-safe job: study
        study_id = self.job("study")
        with db(write=True) as c:
            c.execute("UPDATE jobs SET status='failed', error='MockError' WHERE id=?", (study_id,))

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("test-" + self.user, 12345)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        ) as client:
            res = await client.post(f"/api/jobs/{study_id}/retry")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json(), {"status": "pending", "job_id": study_id})

            row = self.row(study_id)
            self.assertEqual(row["status"], "pending")
            self.assertEqual(row["attempts"], 0)
            self.assertIsNone(row["error"])
            self.assertIsNone(row["result"])

            # 2. Cannot retry job if already pending
            res_pending = await client.post(f"/api/jobs/{study_id}/retry")
            self.assertEqual(res_pending.status_code, 409)

            # 3. Cannot retry non-replay-safe job (e.g. chat)
            chat_id = self.job("chat")
            with db(write=True) as c:
                c.execute(
                    "UPDATE jobs SET status='failed', error='MockError' WHERE id=?", (chat_id,)
                )
            res_chat = await client.post(f"/api/jobs/{chat_id}/retry")
            self.assertEqual(res_chat.status_code, 409)

            # 4. Outbound reply cannot be retried unless OutboundDeferred
            reply_id = self.job("reply")
            with db(write=True) as c:
                c.execute(
                    "UPDATE jobs SET status='failed', error='ConnectionError' WHERE id=?",
                    (reply_id,),
                )
            res_reply = await client.post(f"/api/jobs/{reply_id}/retry")
            self.assertEqual(res_reply.status_code, 409)

            # But OutboundDeferred reply CAN be retried
            with db(write=True) as c:
                c.execute(
                    "UPDATE jobs SET status='failed', error='OutboundDeferred' WHERE id=?",
                    (reply_id,),
                )
            res_def_reply = await client.post(f"/api/jobs/{reply_id}/retry")
            self.assertEqual(res_def_reply.status_code, 200)

            # 5. Other user cannot retry job
            res_foreign = await client.post(
                f"/api/jobs/{study_id}/retry",
                headers={"Authorization": "Bearer " + self.other},
            )
            self.assertEqual(res_foreign.status_code, 409)

    async def test_enqueue_deduplication_and_work_batch(self):
        """enqueue() and enqueue_work_batch() guarantee idempotency and deduplication."""
        # 1. enqueue() with same dedupe_key returns existing id
        key = "unique-dedupe-key-1"
        id1 = self.job("study", dedupe_key=key)
        id2 = self.job("study", dedupe_key=key)
        self.assertEqual(id1, id2)

        with db(read_only=True) as c:
            count = c.execute(
                "SELECT count(*) AS n FROM jobs WHERE user_id=? AND dedupe_key=?",
                (self.user, key),
            ).fetchone()["n"]
            self.assertEqual(count, 1)

        # 2. enqueue_work_batch()
        batch_items = [
            ("embed_chunk", {"chunk_id": "c1"}, "batch:chunk:c1"),
            ("embed_chunk", {"chunk_id": "c2"}, "batch:chunk:c2"),
            ("embed_chunk", {"chunk_id": "c1"}, "batch:chunk:c1"),  # duplicate within batch
        ]
        with db(write=True) as c:
            ids = enqueue_work_batch(c, self.user, batch_items)
            self.assertEqual(len(ids), 3)
            self.assertEqual(ids[0], ids[2])  # Duplicate resolves to same job ID
            self.assertNotEqual(ids[0], ids[1])

        # Batch with already existing jobs in DB
        with db(write=True) as c:
            batch2 = [
                ("embed_chunk", {"chunk_id": "c1"}, "batch:chunk:c1"),  # already exists
                ("embed_chunk", {"chunk_id": "c3"}, "batch:chunk:c3"),  # new
            ]
            ids2 = enqueue_work_batch(c, self.user, batch2)
            self.assertEqual(ids2[0], ids[0])
            self.assertNotEqual(ids2[1], ids[0])

        # 3. typing_key() coalescing
        payload = {"source_id": self.source, "channel_id": "77"}
        with patch("app.queueing.time.time", return_value=1000.0):
            k1 = typing_key(payload)
        with patch("app.queueing.time.time", return_value=1001.5):
            k2 = typing_key(payload)
        self.assertEqual(k1, k2)  # Same 3-second window

        with patch("app.queueing.time.time", return_value=1003.0):
            k3 = typing_key(payload)
        self.assertNotEqual(k1, k3)  # Next 3-second window

    async def test_failure_notice_savepoint_rollback_on_queue_capacity(self):
        """When failure notice cannot be enqueued due to capacity, failure transition still commits."""
        msg_id = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (msg_id, self.user, self.source, "evt_cap", "test message"),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (msg_id, self.user, "77", "ext_cap", "2026-11-08T00:00:00Z", "agent"),
            )
        job_id = self.job("chat", payload={"message_id": msg_id})
        claimed = worker.claim("compute")

        # Fill delivery queue to capacity so notice enqueue will raise capacity error
        self.job("reply")
        with patch.dict(os.environ, {"KNOWLY_MAX_DELIVERY_PENDING_JOBS": "1"}):
            saved = worker.fail(claimed, HTTPException(403, "forbidden"))
            self.assertTrue(saved)

        # Job is marked failed, despite notice queue being saturated
        row = self.row(job_id)
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["error"], "HTTPException")
