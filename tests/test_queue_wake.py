"""Read-only queue hints must recover without producer events or empty claim storms."""

import asyncio
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from app import queue_wake, worker
from app.db import Connection, db
from app.service import enqueue
from tests import test_worker_reliability as fixtures


class ReadinessCases:
    def test_future_jobs_and_account_leases_filter_each_cohort_independently(self):
        with db(write=True) as c:
            future = enqueue(c, self.user, "study", {}, "future")
            first = enqueue(c, self.user, "reply", {}, "first")
            enqueue(c, self.user, "replan", {}, "service")
            c.execute("UPDATE jobs SET available_at=9999999999 WHERE id=?", (future,))
        self.assertEqual(queue_wake.ready(), {"fast", "service"})
        claimed = worker.claim("fast")
        self.assertEqual(claimed["id"], first)
        with db(write=True) as c:
            enqueue(c, self.user, "reply", {}, "second")
            c.execute("UPDATE jobs SET available_at=0 WHERE id=?", (future,))
        self.assertEqual(queue_wake.ready(), {"compute", "service"})
        worker.complete(claimed, {})
        self.assertEqual(queue_wake.ready(), {"fast", "compute", "service"})
        calls, execute = [], Connection.execute

        def observe(connection, sql, args=()):
            calls.append(sql)
            return execute(connection, sql, args)

        with patch.object(Connection, "execute", observe):
            queue_wake.ready()
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].startswith("SELECT "))

    def test_expired_reply_and_final_attempt_trigger_cleanup_without_resending(self):
        with db(write=True) as c:
            reply = enqueue(c, self.user, "reply", {}, "expired-reply")
            final = enqueue(c, self.user, "replan", {}, "expired-final")
            compute = enqueue(c, self.user, "study", {}, "expired-work")
            c.execute("UPDATE jobs SET status='running',lease_until=0,attempts=1")
            c.execute("UPDATE jobs SET attempts=5 WHERE id=?", (final,))
        self.assertEqual(queue_wake.ready(), {"fast", "service", "compute"})
        self.assertIsNone(worker.claim("fast"))
        with db(read_only=True) as c:
            statuses = {
                r["id"]: r["status"] for r in c.execute("SELECT id,status FROM jobs").fetchall()
            }
        self.assertEqual(statuses[reply], "delivery_unknown")
        self.assertEqual(statuses[final], "failed")
        self.assertEqual(queue_wake.ready(), {"compute"})
        self.assertEqual(worker.claim("compute")["id"], compute)


class QueueReadiness(ReadinessCases, unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.config = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.folder.name + "/db",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
            },
            clear=True,
        )
        self.config.start()
        self.user = str(uuid4())

    def tearDown(self):
        self.config.stop()
        self.folder.cleanup()


class WaitingWorker(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.WorkerReliability.asyncSetUp
    asyncTearDown = fixtures.WorkerReliability.asyncTearDown
    job = fixtures.WorkerReliability.job

    async def test_idle_slots_share_reads_and_recover_a_dropped_readiness_hint(self):
        calls, reads = [], []
        dropped, dispatched = asyncio.Event(), asyncio.Event()
        drop_next = False
        original_claim, original_ready = worker.claim, queue_wake.ready
        loop = asyncio.get_running_loop()

        def claim(*args):
            calls.append(True)
            return original_claim(*args)

        def ready(lanes=None):
            nonlocal drop_next
            reads.append(True)
            result = original_ready(lanes)
            if drop_next and result:
                drop_next = False
                loop.call_soon_threadsafe(dropped.set)
                return set()
            return result

        async def dispatch(job):
            dispatched.set()
            return {}

        with (
            patch.object(worker, "claim", claim),
            patch.object(worker, "dispatch", dispatch),
            patch.object(queue_wake, "ready", ready),
            patch.object(queue_wake, "INTERVAL", 0.02),
        ):
            task = asyncio.create_task(worker.loop())
            try:
                async with asyncio.timeout(3):
                    while len(calls) < 5 or len(reads) < 3:
                        await asyncio.sleep(0.01)
                count = len(calls)
                await asyncio.sleep(0.1)
                self.assertEqual(len(calls), count)
                drop_next = True
                self.job("study")
                await asyncio.wait_for(dropped.wait(), 3)
                await asyncio.wait_for(dispatched.wait(), 3)
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    async def test_database_errors_do_not_refresh_waiting_slot_health(self):
        from app.worker_health import Monitor

        monitor = Monitor(1)
        wake = queue_wake.Wake(monitor)
        entered = asyncio.Event()
        loop = asyncio.get_running_loop()

        def failed(*args):
            loop.call_soon_threadsafe(entered.set)
            raise RuntimeError("synthetic")

        waiter = asyncio.create_task(wake.wait("fast", "fast", asyncio.Event()))
        with patch.object(queue_wake, "ready", failed):
            task = asyncio.create_task(wake.loop())
            try:
                await asyncio.wait_for(entered.wait(), 3)
                self.assertIsNone(monitor.lanes["fast"]["seen"])
            finally:
                task.cancel()
                waiter.cancel()
                await asyncio.gather(task, waiter, return_exceptions=True)

    async def test_repeated_shutdown_waits_for_the_owned_database_thread(self):
        from app.worker_health import Monitor

        wake = queue_wake.Wake(Monitor(1))
        wake.waiting["fast"] = ("fast", asyncio.Event())
        entered, release = threading.Event(), threading.Event()

        def blocked(*args):
            entered.set()
            if not release.wait(4):
                raise AssertionError("Probe watchdog expired")
            return set()

        with patch.object(queue_wake, "ready", blocked):
            task = asyncio.create_task(wake.loop())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 1))
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
            finally:
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await task


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class WakePostgreSQL(ReadinessCases, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tools.load_probe import database, postgres_admin

        cls.config = patch.dict(
            os.environ,
            {
                "KNOWLY_LOAD_POSTGRES_ADMIN": postgres_admin(os.environ["KNOWLY_TEST_POSTGRES"]),
                "KNOWLY_MODE": "cloud",
            },
        )
        cls.config.start()
        cls.folder = tempfile.TemporaryDirectory()
        cls.database = database("postgres", Path(cls.folder.name))
        cls.database.__enter__()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.database.__exit__(None, None, None)
        finally:
            cls.folder.cleanup()
            cls.config.stop()

    def setUp(self):
        self.user = str(uuid4())
        with db(write=True) as c:
            c.execute("DELETE FROM jobs")
