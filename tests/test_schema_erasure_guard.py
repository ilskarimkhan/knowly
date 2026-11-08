"""Database compatibility and retry boundaries before external deletion."""

import hashlib
import os
import sqlite3
import tempfile
import unittest
from contextlib import asynccontextmanager, closing, contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.db import db
from app.privacy import erase_account, request_erasure
from app.schema_guard import check_server_schema


class SchemaErasureGuard(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "data.db"
        self.user = str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_DB": str(self.path),
                "KNOWLY_FILE_ROOT": self.folder.name + "/files",
                "KNOWLY_MODE": "cloud",
            },
            clear=True,
        )
        self.env.start()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (
                    self.user,
                    hashlib.sha256(self.user.encode()).hexdigest(),
                ),
            )

    async def asyncTearDown(self):
        self.env.stop()
        self.folder.cleanup()

    def drop_calendar_sessions(self):
        with closing(sqlite3.connect(self.path)) as raw:
            raw.execute("DROP TABLE calendar_oauth_sessions")

    async def test_missing_schema_blocks_request_and_preserves_account(self):
        self.drop_calendar_sessions()
        with self.assertRaises(HTTPException) as error:
            with db(write=True) as c:
                request_erasure(c, self.user)
        self.assertEqual(error.exception.status_code, 503)
        with closing(sqlite3.connect(self.path)) as raw:
            self.assertEqual(raw.execute("SELECT count(*) FROM users").fetchone()[0], 1)
            self.assertEqual(raw.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)

    async def test_missing_linked_card_schema_blocks_account_erasure(self):
        with closing(sqlite3.connect(self.path)) as raw:
            raw.execute("DROP TABLE learning_linked_cards")
        with self.assertRaises(HTTPException) as error:
            with db(write=True) as c:
                request_erasure(c, self.user)
        self.assertEqual(error.exception.status_code, 503)
        with closing(sqlite3.connect(self.path)) as raw:
            self.assertEqual(raw.execute("SELECT count(*) FROM users").fetchone()[0], 1)

    async def test_missing_reminder_scan_schema_blocks_account_erasure(self):
        with closing(sqlite3.connect(self.path)) as raw:
            raw.execute("DROP TABLE learning_reminder_scans")
        with self.assertRaises(HTTPException) as error:
            with db(write=True) as c:
                request_erasure(c, self.user)
        self.assertEqual(error.exception.status_code, 503)

    async def test_missing_business_schema_blocks_account_erasure(self):
        with closing(sqlite3.connect(self.path)) as raw:
            raw.execute("DROP TABLE telegram_business_bindings")
        with self.assertRaises(HTTPException) as error:
            with db(write=True) as c:
                request_erasure(c, self.user)
        self.assertEqual(error.exception.status_code, 503)

    async def test_account_erasure_removes_business_settings(self):
        source = str(uuid4())
        with db(write=True) as c:
            c.execute("INSERT INTO sources VALUES(?,?,?,?)", (source, self.user, "telegram", "[]"))
            c.execute(
                "INSERT INTO telegram_business_bindings VALUES(?,?,?,?,?,?,?,?,?,?)",
                (self.user, source, "hash", "cipher", "rules", "77", "secret-hash", 1, 0, 0.0),
            )
            request_erasure(c, self.user)
        result = await erase_account(self.user)
        self.assertEqual(result["status"], "completed")
        with closing(sqlite3.connect(self.path)) as raw:
            self.assertEqual(
                raw.execute("SELECT count(*) FROM telegram_business_bindings").fetchone()[0], 0
            )

    async def test_schema_change_after_request_cannot_delete_external_data(self):
        with db(write=True) as c:
            request_erasure(c, self.user)
        self.drop_calendar_sessions()
        with patch("app.http_client.http_client") as client:
            with self.assertRaises(HTTPException) as error:
                await erase_account(self.user)
        self.assertEqual(error.exception.status_code, 503)
        client.assert_not_called()
        with closing(sqlite3.connect(self.path)) as raw:
            self.assertEqual(raw.execute("SELECT count(*) FROM users").fetchone()[0], 1)
            self.assertEqual(
                raw.execute("SELECT status FROM account_erasure").fetchone()[0], "pending"
            )

    async def test_database_failure_preserves_auth_and_data(self):
        with db(write=True) as c:
            request_erasure(c, self.user)
            c.execute(
                "CREATE TRIGGER prevent_deletion BEFORE DELETE ON users BEGIN SELECT RAISE(ABORT, 'blocked'); END"
            )
        with (
            patch.dict(os.environ, {"KNOWLY_AUTH_MODE": "supabase"}),
            patch("app.http_client.http_client") as client,
        ):
            with self.assertRaises(sqlite3.IntegrityError):
                await erase_account(self.user)
        client.assert_not_called()
        with closing(sqlite3.connect(self.path)) as raw:
            self.assertEqual(raw.execute("SELECT count(*) FROM users").fetchone()[0], 1)
            self.assertEqual(
                raw.execute("SELECT status FROM account_erasure").fetchone()[0], "pending"
            )

    async def test_auth_failure_can_be_retried_after_database_commit(self):
        with db(write=True) as c:
            request_erasure(c, self.user)
        responses = iter((502, 200))
        calls = []

        def handler(request):
            calls.append(request.method)
            return httpx.Response(next(responses), json={})

        @asynccontextmanager
        async def client(**kwargs):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as instance:
                yield instance

        with (
            patch.dict(
                os.environ,
                {
                    "KNOWLY_AUTH_MODE": "supabase",
                    "SUPABASE_URL": "https://test.supabase.co",
                    "SUPABASE_SECRET_KEY": "sb_secret_test",
                },
            ),
            patch("app.http_client.http_client", client),
        ):
            with self.assertRaises(HTTPException):
                await erase_account(self.user)
            with closing(sqlite3.connect(self.path)) as raw:
                self.assertEqual(
                    raw.execute("SELECT status FROM account_erasure").fetchone()[0], "pending"
                )
                self.assertEqual(raw.execute("SELECT count(*) FROM users").fetchone()[0], 0)
            self.assertEqual((await erase_account(self.user))["status"], "completed")
        self.assertEqual(calls, ["DELETE", "DELETE"])

    async def test_server_schema_check_is_read_only_and_fails_on_missing_table(self):
        with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server", "DATABASE_URL": ""}):
            check_server_schema()
            self.drop_calendar_sessions()
            with self.assertRaises(sqlite3.OperationalError):
                check_server_schema()
        with closing(sqlite3.connect(self.path)) as raw:
            self.assertIsNone(
                raw.execute(
                    "SELECT name FROM sqlite_master WHERE name='calendar_oauth_sessions'"
                ).fetchone()
            )

    async def test_missing_postgres_migration_blocks_before_schema_probe(self):
        class FakeConnection:
            postgres = True

            def execute(self, query):
                self.query = query
                return self

            def fetchall(self):
                return []

        connection = FakeConnection()

        @contextmanager
        def fake_db(**kwargs):
            self.assertEqual(kwargs, {"read_only": True, "initialize": False})
            yield connection

        with (
            patch.dict(os.environ, {"KNOWLY_NODE_ROLE": "server"}),
            patch("app.schema_guard.db", fake_db),
        ):
            with self.assertRaisesRegex(RuntimeError, "migrations are missing"):
                check_server_schema()
        self.assertIn("knowly_migrations", connection.query)

    async def test_api_and_worker_do_not_start_on_incompatible_schema(self):
        from app.main import app, lifespan
        from app.worker import loop

        with (
            patch("app.schema_guard.check_server_schema", side_effect=RuntimeError("missing")),
            patch("app.watch.invalidate_legacy_plans") as invalidate,
        ):
            with self.assertRaisesRegex(RuntimeError, "missing"):
                async with lifespan(app):
                    self.fail("API served requests with an incompatible database")
            with self.assertRaisesRegex(RuntimeError, "missing"):
                await loop()
            invalidate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
