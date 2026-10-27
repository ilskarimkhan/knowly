"""Real lock/query/pool deadlines, rollback and bounded content-free telemetry."""

import asyncio
import hashlib
import os
import sqlite3
import tempfile
import time
import unittest
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app import db_metrics
from app.db import db
from app.db_errors import unavailable
from app.db_policy import postgres, sqlite_busy_seconds
from app.main import app


class PolicyAndMetrics(unittest.TestCase):
    def test_budgets_are_finite_and_cannot_be_disabled(self):
        with patch.dict(os.environ, {}, clear=True):
            policy = postgres()
            self.assertEqual(policy.statement_ms, 15000)
            self.assertEqual(policy.lock_ms, 3000)
            self.assertIn("statement_timeout=15000", policy.options)
            self.assertEqual(sqlite_busy_seconds(), 3)
        for name, value in (
            ("KNOWLY_DB_POOL_TIMEOUT_SECONDS", "nan"),
            ("KNOWLY_DB_CONNECT_TIMEOUT_SECONDS", "0"),
            ("KNOWLY_DB_STATEMENT_TIMEOUT_MS", "0"),
            ("KNOWLY_DB_LOCK_TIMEOUT_MS", "15000"),
            ("KNOWLY_SQLITE_BUSY_TIMEOUT_SECONDS", "inf"),
        ):
            with self.subTest(name=name), patch.dict(os.environ, {name: value}):
                with self.assertRaises(RuntimeError):
                    sqlite_busy_seconds() if "SQLITE" in name else postgres()

    def test_metrics_are_bounded_expire_and_accept_no_arbitrary_labels(self):
        samples = {name: deque(maxlen=db_metrics.CAPACITY) for name in db_metrics.NAMES}
        with (
            patch.object(db_metrics, "_samples", samples),
            patch("app.db_metrics.time.monotonic", return_value=1000),
        ):
            with ThreadPoolExecutor(max_workers=4) as workers:
                list(workers.map(lambda _: db_metrics.record("sql_execute", 999), range(1000)))
            summary = db_metrics.snapshot()
            self.assertEqual(summary["timings"]["sql_execute"]["count"], 256)
            self.assertEqual(summary["timings"]["sql_execute"]["p95_ms"], 1000)
            with self.assertRaises(ValueError):
                db_metrics.record("SELECT secret FROM private_table", 999)
        with (
            patch.object(db_metrics, "_samples", samples),
            patch("app.db_metrics.time.monotonic", return_value=1601),
        ):
            self.assertEqual(db_metrics.snapshot()["timings"]["sql_execute"]["count"], 0)

    def test_unknown_database_errors_are_not_treated_as_safe_retries(self):
        from psycopg import OperationalError

        for error in (
            sqlite3.OperationalError("secret invalid query"),
            OperationalError("secret connection state"),
        ):
            self.assertIsNone(unavailable(error))


class SQLiteDeadlines(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.user = str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.folder.name + "/db",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "local",
                "KNOWLY_SQLITE_BUSY_TIMEOUT_SECONDS": ".1",
            },
            clear=True,
        )
        self.env.start()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("db-" + self.user, 1)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        self.folder.cleanup()

    async def test_sqlite_write_lock_returns_safe_503_and_health_stays_live(self):
        with db(write=True):
            pending = asyncio.create_task(
                self.client.put("/api/timetable", json={"available_windows": []})
            )
            health = await asyncio.wait_for(self.client.get("/health"), 1)
            self.assertEqual(health.status_code, 200)
            response = await asyncio.wait_for(pending, 2)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.json(), {"detail": {"code": "DB_SQLITE_BUSY"}})
        self.assertEqual(response.headers["retry-after"], "1")
        response = await self.client.put("/api/timetable", json={"available_windows": []})
        self.assertEqual(response.status_code, 200, response.text)
        diagnostics = (await self.client.get("/api/runtime/diagnostics")).json()["database"]
        self.assertGreater(diagnostics["timings"]["sqlite_write_wait"]["failed"], 0)
        self.assertNotIn(self.user, str(diagnostics))
        self.assertNotIn(self.folder.name, str(diagnostics))


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class PostgreSQLDeadlines(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass.__func__(cls)

    def setUp(self):
        from app.db_pool import close_pools

        close_pools()
        self.config = patch.dict(
            os.environ,
            {
                "KNOWLY_DB_POOL_SIZE": "1",
                "KNOWLY_DB_POOL_TIMEOUT_SECONDS": ".5",
                "KNOWLY_DB_CONNECT_TIMEOUT_SECONDS": "2",
                "KNOWLY_DB_STATEMENT_TIMEOUT_MS": "250",
                "KNOWLY_DB_LOCK_TIMEOUT_MS": "75",
                "KNOWLY_AUTH_MODE": "local",
            },
        )
        self.config.start()
        self.user = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )

    def tearDown(self):
        from app.db_pool import close_pools

        with db(write=True) as c:
            c.execute("DELETE FROM users WHERE id=?", (self.user,))
        close_pools()
        self.config.stop()

    def test_statement_timeout_rolls_back_and_pool_connection_is_reusable(self):
        marker = str(uuid4())
        started = time.monotonic()
        with self.assertRaises(HTTPException) as caught:
            with db(write=True) as c:
                pid = c.raw.info.backend_pid
                c.execute("INSERT INTO users VALUES(?,?)", (marker, marker))
                c.execute("SELECT pg_sleep(2)")
        self.assertEqual(caught.exception.detail, {"code": "DB_QUERY_TIMEOUT"})
        self.assertLess(time.monotonic() - started, 2)
        with db() as c:
            self.assertEqual(c.raw.info.backend_pid, pid)
            self.assertIsNone(c.execute("SELECT id FROM users WHERE id=?", (marker,)).fetchone())
            self.assertEqual(
                c.execute("SHOW statement_timeout").fetchone()["statement_timeout"], "250ms"
            )

    def test_row_lock_timeout_does_not_commit_the_attempted_write(self):
        import psycopg

        with psycopg.connect(os.environ["DATABASE_URL"]) as held:
            held.execute("SELECT * FROM users WHERE id=%s FOR UPDATE", (self.user,))
            started = time.monotonic()
            with self.assertRaises(HTTPException) as caught:
                with db(write=True) as c:
                    c.execute(
                        "UPDATE users SET token_hash='not-committed' WHERE id=?", (self.user,)
                    )
            self.assertEqual(caught.exception.detail, {"code": "DB_LOCK_TIMEOUT"})
            self.assertLess(time.monotonic() - started, 1)
        with db(read_only=True) as c:
            self.assertNotEqual(
                c.execute("SELECT token_hash FROM users WHERE id=?", (self.user,)).fetchone()[
                    "token_hash"
                ],
                "not-committed",
            )

    def test_pool_wait_timeout_is_http_503_without_credentials_or_dsn(self):
        async def request():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("db-pg-" + self.user, 1)),
                base_url="http://test",
                headers={"Authorization": "Bearer " + self.user},
            ) as client:
                pending = asyncio.create_task(client.get("/api/tasks"))
                self.assertEqual(
                    (await asyncio.wait_for(client.get("/health"), 1)).status_code, 200
                )
                return await asyncio.wait_for(pending, 2)

        with db():
            response = asyncio.run(request())
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": {"code": "DB_POOL_TIMEOUT"}})
        self.assertNotIn("postgresql://", response.text)
        with db(read_only=True) as c:
            self.assertEqual(c.execute("SELECT 1 AS n").fetchone()["n"], 1)

    def test_pipeline_timeout_restores_autocommit_and_statement_settings(self):
        from psycopg import Pipeline

        if not Pipeline.is_supported():
            self.skipTest("libpq pipeline not available")
        with self.assertRaises(HTTPException) as caught:
            with db(read_only=True) as c:
                with c.raw.pipeline():
                    c.execute("SELECT pg_sleep(2)")
                    c.execute("SELECT 1 AS n")
        self.assertEqual(caught.exception.detail, {"code": "DB_QUERY_TIMEOUT"})
        with db() as c:
            self.assertFalse(c.raw.autocommit)
            self.assertEqual(c.execute("SHOW lock_timeout").fetchone()["lock_timeout"], "75ms")
            c.execute("SET statement_timeout='1s'")
            c.execute("SET lock_timeout='500ms'")
            c.execute("SET ROLE authenticated")
        with db() as c:
            self.assertNotEqual(
                c.execute("SELECT current_user AS name").fetchone()["name"], "authenticated"
            )
            self.assertEqual(
                c.execute("SHOW statement_timeout").fetchone()["statement_timeout"], "250ms"
            )
            self.assertEqual(c.execute("SHOW lock_timeout").fetchone()["lock_timeout"], "75ms")

    def test_changed_timeout_policy_does_not_reuse_a_pool_with_old_limits(self):
        from app.db_pool import pool_for

        first = pool_for(os.environ["DATABASE_URL"])
        self.assertIs(first, pool_for(os.environ["DATABASE_URL"]))
        with patch.dict(os.environ, {"KNOWLY_DB_STATEMENT_TIMEOUT_MS": "500"}):
            second = pool_for(os.environ["DATABASE_URL"])
            self.assertIsNot(first, second)
            with db() as c:
                self.assertEqual(
                    c.execute("SHOW statement_timeout").fetchone()["statement_timeout"], "500ms"
                )
