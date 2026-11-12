"""Operational readiness never bootstraps a DB or mistakes a beat for progress."""

import asyncio
import hashlib
import json
import os
import signal
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx

from app import worker
from app.db import db
from app.main import app
from app.readiness import check
from app.service import enqueue
from app.worker_health import ACTIVITY_TTL, Monitor, activity, clock, publish, status


def live_monitor(delivery_concurrency=1):
    monitor = Monitor(1, delivery_concurrency)
    for name in monitor.lanes:
        with monitor.lane(name):
            activity("idle" if name != "watch" else "poll")
    return monitor


class OperationalReadiness(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "db"
        self.user = str(uuid4())
        config = {
            "KNOWLY_DB": str(self.path),
            "KNOWLY_NODE_ROLE": "device",
            "KNOWLY_MODE": "cloud",
            "KNOWLY_REQUIRE_WORKER": "1",
            "KNOWLY_TELEGRAM_TYPING": "0",
        }
        if os.name == "nt":
            for key in ("SYSTEMROOT", "WINDIR", "PATH"):
                if os.getenv(key):
                    config[key] = os.environ[key]
        self.env = patch.dict(os.environ, config, clear=True)
        self.env.start()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("health-" + self.user, 1)),
            base_url="http://test",
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        self.folder.cleanup()

    async def test_missing_database_is_not_created_by_readiness(self):
        absent = self.path.parent / "never-created" / "db"
        with patch.dict(os.environ, {"KNOWLY_DB": str(absent)}):
            response = await self.client.get("/ready")
            self.assertEqual(response.status_code, 503)
            self.assertFalse(absent.parent.exists())
            self.assertEqual((await self.client.get("/health")).status_code, 200)

    async def test_probe_does_not_upgrade_an_incomplete_existing_database(self):
        old = self.path.parent / "old.db"
        with closing(sqlite3.connect(old)) as c:
            c.execute("CREATE TABLE jobs(id TEXT)")
        with patch.dict(os.environ, {"KNOWLY_DB": str(old)}):
            self.assertEqual(check()["status"], "not_ready")
        with closing(sqlite3.connect(old)) as c:
            self.assertEqual(
                c.execute('SELECT name FROM sqlite_master WHERE type="table"').fetchall(),
                [("jobs",)],
            )

    async def test_readiness_supports_encrypted_profile_without_bootstrapping(self):
        try:
            import sqlcipher3  # noqa: F401
        except ImportError:
            self.skipTest("SQLCipher driver not installed")
        with patch.dict(
            os.environ,
            {
                "KNOWLY_DB": str(self.path.parent / "encrypted.db"),
                "KNOWLY_SQLITE_CIPHER": "sqlcipher",
                "KNOWLY_ENCRYPTION_KEY": "readonly-test-key",
                "KNOWLY_REQUIRE_WORKER": "0",
            },
        ):
            with db(write=True):
                pass
            self.assertEqual(check()["status"], "ready")
            with patch.dict(os.environ, {"KNOWLY_ENCRYPTION_KEY": "wrong-key"}):
                self.assertEqual(check()["status"], "not_ready")

    async def test_missing_stale_and_stalled_worker_are_not_ready(self):
        self.assertEqual(check()["worker"], "unavailable")
        monitor = live_monitor()
        publish(monitor)
        self.assertEqual(check()["status"], "ready")
        with monitor.lock:
            monitor.lanes["fast"]["seen"] -= ACTIVITY_TTL + 1
        publish(monitor)
        self.assertEqual(check()["status"], "not_ready")
        with db(read_only=True) as c:
            state = status(c)
        self.assertEqual(state["instances"]["degraded"], 1)
        self.assertLess(state["latest"]["heartbeat_age_seconds"], 1)
        monitor = live_monitor()
        publish(monitor)
        with db(write=True) as c:
            c.execute(f"UPDATE worker_heartbeats SET seen_at={clock(c)}-31")
        self.assertEqual(check()["status"], "not_ready")

    async def test_each_delivery_slot_is_required_and_gapped_heartbeat_is_rejected(self):
        monitor = live_monitor(4)
        publish(monitor)
        self.assertEqual(check()["status"], "ready")
        with monitor.lock:
            monitor.lanes["fast:3"]["seen"] -= ACTIVITY_TTL + 1
        publish(monitor)
        self.assertEqual(check()["status"], "not_ready")
        monitor = live_monitor(3)
        del monitor.lanes["fast:1"]
        publish(monitor)
        self.assertEqual(check()["status"], "not_ready")

    async def test_stop_fence_and_deployment_build_isolation(self):
        with patch.dict(os.environ, {"KNOWLY_BUILD_REVISION": "a" * 40}):
            monitor = live_monitor()
            publish(monitor)
            self.assertEqual(check()["status"], "ready")
            publish(monitor, stopped=True)
            publish(monitor)  # A late in-flight write cannot resurrect a stopped process.
            self.assertEqual(check()["status"], "not_ready")
        with patch.dict(os.environ, {"KNOWLY_DEPLOYMENT_ID": "other"}):
            other = live_monitor()
            publish(other)
        with patch.dict(os.environ, {"KNOWLY_BUILD_REVISION": "b" * 40}):
            self.assertEqual(check()["status"], "not_ready")
        monitor = live_monitor()
        publish(monitor)
        with db(read_only=True) as c:
            serialized = json.dumps(status(c))
        self.assertNotIn(monitor.instance, serialized)
        self.assertNotIn(self.user, serialized)

    async def test_device_can_explicitly_work_without_worker_and_invalid_setting_fails_closed(self):
        with patch.dict(os.environ, {"KNOWLY_REQUIRE_WORKER": "0"}):
            self.assertEqual(check()["worker"], "not_required")
        with patch.dict(os.environ, {"KNOWLY_REQUIRE_WORKER": "perhaps"}):
            self.assertEqual(check()["status"], "not_ready")

    async def test_repeated_probes_share_one_running_thread_after_http_timeout(self):
        loop = asyncio.get_running_loop()
        entered, release = asyncio.Event(), threading.Event()
        calls = []

        def blocked():
            calls.append(True)
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(6):
                raise AssertionError("Probe watchdog expired")
            return {"status": "ready", "database": "ready", "worker": "not_required"}

        with patch("app.readiness.check", blocked):
            first = asyncio.create_task(self.client.get("/ready"))
            await asyncio.wait_for(entered.wait(), 1)
            others = [asyncio.create_task(self.client.get("/ready")) for _ in range(3)]
            try:
                results = await asyncio.gather(first, *others)
                self.assertTrue(all(row.status_code == 503 for row in results))
                self.assertEqual(len(calls), 1)
                self.assertEqual((await self.client.get("/health")).status_code, 200)
                last = asyncio.create_task(self.client.get("/ready"))
                release.set()
                self.assertEqual((await last).status_code, 200)
                self.assertEqual(len(calls), 1)
            finally:
                release.set()
                await asyncio.gather(first, *others, return_exceptions=True)

    async def test_long_running_job_reports_lease_activity_without_fabricated_completions(self):
        monitor = live_monitor()
        with db(write=True) as c:
            enqueue(c, self.user, "study", {}, "lease-test")
        release = asyncio.Event()

        async def dispatch(job):
            await release.wait()
            return {}

        async def consume():
            with monitor.lane("compute:0"):
                await worker.run_once("compute")

        with (
            patch.object(worker, "dispatch", dispatch),
            patch.object(worker, "HEARTBEAT_SECONDS", 0.02),
        ):
            task = asyncio.create_task(consume())
            try:
                async with asyncio.timeout(2):
                    while monitor.snapshot()["lanes"]["compute:0"]["state"] != "lease":
                        await asyncio.sleep(0.005)
                self.assertEqual(monitor.snapshot()["lanes"]["compute:0"]["completed"], 0)
            finally:
                release.set()
                await task
        self.assertEqual(monitor.snapshot()["lanes"]["compute:0"]["completed"], 1)

    @unittest.skipIf(os.name == "nt", "Graceful SIGTERM worker shutdown requires POSIX signals")
    async def test_real_worker_process_stops_and_new_instance_recovers(self):
        async def start():
            return await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                "import asyncio; from app import worker_health; worker_health.INTERVAL=.1; from app.worker import serve; asyncio.run(serve())",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )

        async def wait_ready():
            async with asyncio.timeout(8):
                while check()["status"] != "ready":
                    await asyncio.sleep(0.05)

        process = await start()
        try:
            await wait_ready()
            self.assertEqual((await self.client.get("/ready")).status_code, 200)
            process.send_signal(signal.SIGTERM)
            await asyncio.wait_for(process.communicate(), 5)
            self.assertEqual(process.returncode, 0)
            self.assertEqual(check()["status"], "not_ready")
            self.assertEqual((await self.client.get("/health")).status_code, 200)
            process = await start()
            await wait_ready()
            with db(read_only=True) as c:
                states = status(c)["instances"]
            self.assertEqual(states["ready"], 1)
            self.assertEqual(states["stopped"], 1)
        finally:
            if process.returncode is None:
                process.send_signal(signal.SIGTERM)
                await asyncio.wait_for(process.communicate(), 5)


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class HealthPostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass.__func__(cls)

    def setUp(self):
        self.config = patch.dict(
            os.environ,
            {"KNOWLY_DEPLOYMENT_ID": "test-" + str(uuid4()), "KNOWLY_REQUIRE_WORKER": "1"},
        )
        self.config.start()

    def tearDown(self):
        with db(write=True) as c:
            from app.worker_health import deployment

            c.execute("DELETE FROM worker_heartbeats WHERE deployment_id=?", (deployment(),))
        self.config.stop()

    def test_shared_signal_and_stop_fence_use_database_clock(self):
        monitor = live_monitor(2)
        publish(monitor)
        self.assertEqual(check()["status"], "ready")
        with db(read_only=True) as c:
            self.assertEqual(status(c)["instances"]["ready"], 1)
            self.assertIn("fast:1", status(c)["latest"]["lanes"])
        publish(monitor, stopped=True)
        publish(monitor)
        self.assertEqual(check()["status"], "not_ready")

    def test_operational_table_is_not_exposed_to_client_roles(self):
        import psycopg

        with db(read_only=True) as c:
            row = c.execute(
                "SELECT relrowsecurity AS rls,has_table_privilege('anon','public.worker_heartbeats','SELECT') AS anon,has_table_privilege('authenticated','public.worker_heartbeats','SELECT') AS authenticated FROM pg_class WHERE oid='public.worker_heartbeats'::regclass"
            ).fetchone()
        self.assertTrue(row["rls"])
        self.assertFalse(row["anon"])
        self.assertFalse(row["authenticated"])
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with db() as c:
                c.execute("SET ROLE authenticated")
                c.execute("SELECT * FROM worker_heartbeats").fetchall()
