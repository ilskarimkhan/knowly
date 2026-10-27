"""Backlogs, manual retries and independent reserved worker capacity."""

import asyncio
import os
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app import worker
from app.db import db
from app.main import app
from app.privacy import request_erasure
from app.queueing import admit, is_capacity_error
from app.service import enqueue
from tests import test_worker_reliability as fixtures


class QueueBackpressure(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.WorkerReliability.asyncSetUp
    asyncTearDown = fixtures.WorkerReliability.asyncTearDown
    job = fixtures.WorkerReliability.job
    row = fixtures.WorkerReliability.row

    async def test_every_job_kind_is_bounded_in_its_own_class(self):
        groups = [
            ("study", "embed_chunk", ""),
            ("reply", "reply", "DELIVERY_"),
            ("telegram_ui", "telegram_edit", "CONTROL_"),
            ("replan", "delete_original", "SERVICE_"),
            ("erase_account", "erase_account", "ERASURE_"),
        ]
        for first, second, group in groups:
            with (
                self.subTest(group=group),
                patch.dict(os.environ, {"KNOWLY_MAX_" + group + "PENDING_JOBS": "1"}),
            ):
                ident = self.job(first)
                with self.assertRaises(HTTPException) as error:
                    self.job(second)
                self.assertTrue(is_capacity_error(error.exception))
                with db(write=True) as c:
                    # Idempotent receipt lookup succeeds even while full.
                    original = c.execute(
                        "SELECT dedupe_key FROM jobs WHERE id=?", (ident,)
                    ).fetchone()
                    self.assertEqual(
                        enqueue(c, self.user, first, {}, original["dedupe_key"]), ident
                    )
                self.assertEqual(self.row(ident)["status"], "pending")
        with self.assertRaises(HTTPException):
            with patch.dict(os.environ, {"KNOWLY_MAX_PENDING_JOBS": "1"}):
                self.job("unknown_future_kind")

    async def test_simultaneous_accounts_cannot_exceed_global_backlog(self):
        barrier = threading.Barrier(2)

        def insert(user):
            barrier.wait(3)
            try:
                with db(write=True) as c:
                    return enqueue(c, user, "embed_chunk", {}, "race")
            except HTTPException as error:
                self.assertTrue(is_capacity_error(error))
                return None

        def race():
            with ThreadPoolExecutor(max_workers=2) as pool:
                return list(pool.map(insert, (self.user, self.other)))

        with patch.dict(os.environ, {"KNOWLY_MAX_GLOBAL_PENDING_JOBS": "1"}):
            results = await asyncio.to_thread(race)
        self.assertEqual(sum(value is not None for value in results), 1)

    async def test_work_saturation_does_not_block_delivery_service_or_erasure(self):
        with patch.dict(os.environ, {"KNOWLY_MAX_PENDING_JOBS": "1", "KNOWLY_JOBS_PER_DAY": "1"}):
            self.job("study")
            self.job("reply")
            self.job("replan")
            with db(write=True) as c:
                result = request_erasure(c, self.user)
            self.assertTrue(result["access_revoked"])
            self.assertEqual(self.row(result["job_id"])["kind"], "erase_account")
            with db(read_only=True) as c:
                self.assertIsNotNone(
                    c.execute(
                        "SELECT 1 FROM account_erasure WHERE user_id=?", (self.user,)
                    ).fetchone()
                )

    async def test_typing_coalesces_and_drops_without_rolling_back_real_work(self):
        payload = {"source_id": self.source, "channel_id": "77"}
        with patch("app.queueing.time.time", return_value=1000), db(write=True) as c:
            first = enqueue(c, self.user, "telegram_typing", payload, "pulse-1")
            self.assertEqual(enqueue(c, self.user, "telegram_typing", payload, "pulse-2"), first)
        with patch.dict(os.environ, {"KNOWLY_MAX_CONTROL_PENDING_JOBS": "1"}), db(write=True) as c:
            self.assertIsNone(
                enqueue(c, self.user, "telegram_typing", {**payload, "channel_id": "88"}, "other")
            )
            real = enqueue(c, self.user, "chat", {}, "real-message")
        self.assertEqual(self.row(real)["status"], "pending")

    async def test_failed_job_retry_cannot_bypass_admission_or_ownership(self):
        failed = self.job("embed_chunk")
        with db(write=True) as c:
            c.execute("UPDATE jobs SET status='failed' WHERE id=?", (failed,))
        live = self.job("study")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        ) as client:
            with patch.dict(os.environ, {"KNOWLY_MAX_PENDING_JOBS": "1"}):
                response = await client.post("/api/jobs/" + failed + "/retry")
                self.assertEqual(response.status_code, 429, response.text)
                self.assertEqual(self.row(failed)["status"], "failed")
                with db(write=True) as c:
                    c.execute("UPDATE jobs SET status='completed' WHERE id=?", (live,))
                response = await client.post("/api/jobs/" + failed + "/retry")
                self.assertEqual(response.status_code, 200, response.text)
                repeated = await client.post("/api/jobs/" + failed + "/retry")
                self.assertEqual(repeated.status_code, 409)
                foreign = await client.post(
                    "/api/jobs/" + failed + "/retry",
                    headers={"Authorization": "Bearer " + self.other},
                )
                self.assertEqual(foreign.status_code, 409)

    async def test_delivery_is_serialized_but_service_and_compute_are_independent(self):
        compute = self.job("study")
        service = self.job("replan")
        first, second = self.job("reply"), self.job("reply")
        self.assertEqual(worker.claim("compute")["id"], compute)
        self.assertEqual(worker.claim("service")["id"], service)
        delivery = worker.claim("fast")
        self.assertIn(delivery["id"], (first, second))
        self.assertIsNone(worker.claim("fast"))
        other = self.job("reply", user=self.other)
        self.assertEqual(worker.claim("fast")["id"], other)
        worker.complete(delivery, {})
        self.assertEqual(worker.claim("fast")["id"], second if delivery["id"] == first else first)

    async def test_service_progresses_while_all_compute_slots_are_waiting(self):
        for user in (self.user, self.other):
            self.job("study", user=user)
        service = self.job("delete_original")
        entered, release = set(), asyncio.Event()

        async def dispatch(job):
            if job["kind"] == "study":
                entered.add(job["user_id"])
                await release.wait()
            return {"status": "test-complete"}

        with patch.object(worker, "dispatch", dispatch):
            tasks = [asyncio.create_task(worker.run_once("compute")) for _ in range(2)]
            try:
                async with asyncio.timeout(2):
                    while len(entered) != 2:
                        await asyncio.sleep(0.005)
                await asyncio.wait_for(worker.run_once("service"), 2)
                self.assertEqual(self.row(service)["status"], "completed")
                self.assertTrue(all(not task.done() for task in tasks))
            finally:
                release.set()
                await asyncio.gather(*tasks)

    async def test_full_delivery_queue_does_not_rollback_failure_receipt(self):
        with db(write=True) as c:
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                ("msg", self.user, self.source, "event", "hello"),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                ("msg", self.user, "77", "external", "2030-01-01T00:00:00Z", "agent"),
            )
        ident = self.job("chat", payload={"message_id": "msg"})
        claimed = worker.claim("compute")
        self.assertEqual(claimed["id"], ident)
        self.job("reply")
        with patch.dict(os.environ, {"KNOWLY_MAX_DELIVERY_PENDING_JOBS": "1"}):
            worker.fail(claimed, HTTPException(429, {"code": "QUEUE_FULL", "queue": "delivery"}))
        self.assertEqual(self.row(ident)["status"], "pending")
        self.assertIsNone(self.row(ident)["lease_until"])

    async def test_overloaded_callback_is_acknowledged_without_enqueuing_action(self):
        from unittest.mock import AsyncMock

        from app.telegram_ui import receive_callback

        self.job("telegram_ui")
        acknowledge = AsyncMock(return_value={"ok": True})
        query = {
            "id": "busy-query",
            "data": "k:revoke",
            "from": {"id": 77},
            "message": {"message_id": 3, "chat": {"id": 77, "type": "private"}},
        }
        with (
            patch.dict(os.environ, {"KNOWLY_MAX_CONTROL_PENDING_JOBS": "1"}),
            patch("app.connectors.request_json", acknowledge),
        ):
            response = await receive_callback(
                {"id": self.source, "user_id": self.user}, {"bot_token": "test"}, query
            )
        self.assertEqual(response["status"], "busy")
        self.assertIn("Повторите", acknowledge.call_args.kwargs["json"]["text"])
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM jobs WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                1,
            )


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class QueuePostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass.__func__(cls)

    def setUp(self):
        self.users = [str(uuid4()), str(uuid4())]
        with db(write=True) as c:
            for user in self.users:
                c.execute("INSERT INTO users VALUES(?,?)", (user, user))
        self.config = patch.dict(os.environ, {"KNOWLY_MAX_GLOBAL_PENDING_JOBS": "100000"})
        self.config.start()

    def tearDown(self):
        with db(write=True) as c:
            for user in self.users:
                c.execute("DELETE FROM jobs WHERE user_id=?", (user,))
        self.config.stop()

    def test_global_admission_is_atomic_across_independent_connections(self):
        with db(read_only=True) as c:
            existing = c.execute(
                "SELECT count(*) AS n FROM jobs WHERE status IN ('pending','running') AND kind NOT IN ('reply','telegram_ui','telegram_edit','telegram_typing','delete_original','replan','renew','erase_account')"
            ).fetchone()["n"]
        barrier = threading.Barrier(2)

        def insert(user):
            barrier.wait(3)
            try:
                with db(write=True) as c:
                    return enqueue(c, user, "embed_chunk", {}, "concurrent")
            except HTTPException as error:
                self.assertTrue(is_capacity_error(error))
                return None

        with (
            patch.dict(os.environ, {"KNOWLY_MAX_GLOBAL_PENDING_JOBS": str(existing + 1)}),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            results = list(pool.map(insert, self.users))
        self.assertEqual(sum(value is not None for value in results), 1)

    def test_admission_lock_conflict_never_waits_while_holding_account_lock(self):
        with db(write=True) as first:
            admit(first, self.users[0], "study")
            with db(write=True) as second:
                started = time.monotonic()
                with self.assertRaises(HTTPException) as caught:
                    admit(second, self.users[1], "study")
                self.assertEqual(caught.exception.detail["code"], "QUEUE_BUSY")
                self.assertLess(time.monotonic() - started, 1)

    def test_simultaneous_delivery_claims_are_serialized_per_account(self):
        user = self.users[0]
        with db(write=True) as c:
            for index in range(2):
                enqueue(c, user, "reply", {}, str(index))
            excluded = tuple(
                row["user_id"]
                for row in c.execute(
                    "SELECT DISTINCT user_id FROM jobs WHERE user_id<>?", (user,)
                ).fetchall()
            )
        barrier = threading.Barrier(2)
        from app.db import Connection

        execute = Connection.execute

        def simultaneous(connection, sql, args=()):
            if sql.startswith("SELECT pg_try_advisory_xact_lock(hashtextextended"):
                barrier.wait(3)
            return execute(connection, sql, args)

        with (
            patch.object(Connection, "execute", simultaneous),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            jobs = list(pool.map(lambda _: worker.claim("fast", excluded), range(2)))
        self.assertEqual(sum(job is not None for job in jobs), 1)

    def test_work_admission_lock_does_not_block_service_or_delivery(self):
        with db(write=True) as first:
            admit(first, self.users[0], "study")
            with db(write=True) as second:
                service = enqueue(second, self.users[1], "replan", {}, "service")
                delivery = enqueue(second, self.users[1], "reply", {}, "delivery")
        self.assertIsNotNone(service)
        self.assertIsNotNone(delivery)

    def test_batched_indexing_sql_on_postgres(self):
        from app.knowledge import index

        user, doc = self.users[0], str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (doc, user, "test.txt", "txt", "{}", "text"),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (user, doc),
            )
            for ordinal in range(5):
                c.execute(
                    "INSERT INTO chunks VALUES(?,?,?,?,?)",
                    (str(uuid4()), user, doc, ordinal, "study"),
                )
        try:
            with patch.dict(
                os.environ,
                {
                    "KNOWLY_EMBED_PROVIDER": "ollama",
                    "OLLAMA_EMBED_MODEL": "test",
                    "KNOWLY_EMBED_BATCH_SIZE": "2",
                },
            ):
                result = asyncio.run(index(user, doc))
            self.assertEqual(result["chunks_queued"], 2)
            with db(read_only=True) as c:
                rows = c.execute(
                    "SELECT kind,available_at FROM jobs WHERE user_id=? ORDER BY available_at",
                    (user,),
                ).fetchall()
            self.assertEqual([row["kind"] for row in rows], ["embed_chunk", "embed_chunk", "embed"])
        finally:
            with db(write=True) as c:
                c.execute("DELETE FROM chunks WHERE user_id=? AND document_id=?", (user, doc))
                c.execute(
                    "DELETE FROM document_policy WHERE user_id=? AND document_id=?", (user, doc)
                )
                c.execute("DELETE FROM documents WHERE user_id=? AND id=?", (user, doc))


class EmbeddingBatches(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from tests import test_stage2_embeddings

        self.fixture = test_stage2_embeddings.GeminiEmbedding()
        await self.fixture.asyncSetUp()
        self.user, self.document = self.fixture.user, self.fixture.document
        with db(write=True) as c:
            for index in range(7):
                c.execute(
                    "INSERT INTO chunks VALUES(?,?,?,?,?)",
                    (str(uuid4()), self.user, self.document, index + 1, "Study material"),
                )

    async def asyncTearDown(self):
        await self.fixture.asyncTearDown()

    async def test_large_document_finishes_in_bounded_idempotent_batches(self):
        from unittest.mock import AsyncMock

        from app.knowledge import index

        with (
            patch.dict(
                os.environ, {"KNOWLY_MAX_PENDING_JOBS": "4", "KNOWLY_EMBED_BATCH_SIZE": "2"}
            ),
            patch("app.knowledge.embed", AsyncMock(return_value=[1, 0])),
        ):
            result = await index(self.user, self.document)
            self.assertEqual(result["chunks_queued"], 2)
            self.assertIsNotNone(result["continuation_job_id"])
            with self.assertRaises(HTTPException) as caught:
                await index(self.user, self.document)
            self.assertTrue(is_capacity_error(caught.exception))
            # An overlapping manual request cannot exceed the shared cap or
            # duplicate chunk receipts already assigned to the continuation.
            for _ in range(30):
                with db(read_only=True) as c:
                    count = c.execute(
                        "SELECT count(*) AS n FROM jobs WHERE user_id=? AND status IN ('pending','running')",
                        (self.user,),
                    ).fetchone()["n"]
                self.assertLessEqual(count, 4)
                if not await worker.run_once("compute"):
                    break
            else:
                self.fail("Embedding batches did not terminate")
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM local_vectors WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                8,
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM jobs WHERE user_id=? AND kind='embed_chunk'",
                    (self.user,),
                ).fetchone()["n"],
                8,
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM jobs WHERE user_id=? AND status<>'completed'",
                    (self.user,),
                ).fetchone()["n"],
                0,
            )

    async def test_batch_admission_rolls_back_when_daily_quota_cannot_fit(self):
        from app.knowledge import index

        with patch.dict(os.environ, {"KNOWLY_JOBS_PER_DAY": "1"}):
            with self.assertRaises(HTTPException):
                await index(self.user, self.document)
        with db(read_only=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM jobs WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )
