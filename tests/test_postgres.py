"""Optional integration tests on a DISPOSABLE PostgreSQL with pgvector.
Never point these at a real Supabase project: they emulate auth/storage schemas.
"""

import asyncio
import os
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class PostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg

        cls.env = patch.dict(
            os.environ,
            {
                "DATABASE_URL": os.environ["KNOWLY_TEST_POSTGRES"],
                "KNOWLY_NODE_ROLE": "server",
                "KNOWLY_MODE": "cloud",
            },
        )
        cls.env.start()
        with psycopg.connect(os.environ["DATABASE_URL"]) as c:
            c.execute("""
DO $$ BEGIN CREATE ROLE anon; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE ROLE authenticated; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
CREATE SCHEMA IF NOT EXISTS auth;
CREATE SCHEMA IF NOT EXISTS storage;
CREATE OR REPLACE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql STABLE AS $$ SELECT nullif(current_setting('request.jwt.claim.sub',true),'')::uuid $$;
GRANT USAGE ON SCHEMA auth,storage TO authenticated;
CREATE TABLE IF NOT EXISTS storage.buckets(id text PRIMARY KEY,name text,public boolean,file_size_limit bigint);
CREATE TABLE IF NOT EXISTS storage.objects(id text PRIMARY KEY,bucket_id text,name text);
CREATE OR REPLACE FUNCTION storage.foldername(name text) RETURNS text[] LANGUAGE sql AS $$ SELECT string_to_array(name,'/') $$;
ALTER TABLE storage.objects ENABLE ROW LEVEL SECURITY;
ALTER TABLE storage.buckets ADD COLUMN IF NOT EXISTS allowed_mime_types text[];
""")
        from app.db import db
        from app.offline_schema import SCHEMA

        with db() as c:
            c.executescript(SCHEMA)
            c.execute("CREATE TABLE IF NOT EXISTS test_migrated(name text PRIMARY KEY)")
            if not c.execute("SELECT 1 FROM test_migrated WHERE name='v02'").fetchone():
                c.executescript(Path("supabase/migrations/202610230001_knowly.sql").read_text())
                c.execute("INSERT INTO test_migrated VALUES('v02')")
            if not c.execute("SELECT 1 FROM test_migrated WHERE name='v03'").fetchone():
                c.executescript(
                    Path("supabase/migrations/202610230002_offline_sync.sql").read_text()
                )
                c.execute("INSERT INTO test_migrated VALUES('v03')")
            for file in sorted(Path("supabase/migrations").glob("*_knowly_supabase_hardening.sql")):
                if not c.execute(
                    "SELECT 1 FROM test_migrated WHERE name=?", (file.name,)
                ).fetchone():
                    c.executescript(file.read_text())
                    c.execute("INSERT INTO test_migrated VALUES(?)", (file.name,))

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()

    def test_pgvector_rls_and_cross_tenant_constraints(self):
        import psycopg

        from app.db import db
        from app.models import Schedule, Task
        from app.service import add_task, enqueue, preview, save_schedule
        from app.worker import claim

        user = str(uuid4())
        other = str(uuid4())
        source = str(uuid4())
        message = str(uuid4())
        document = str(uuid4())
        chunk = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["school"]')
            )
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (message, user, source, "pg-event", "text"),
            )
            task = add_task(
                c,
                user,
                Task(
                    title="Physics",
                    duration_minutes=30,
                    deadline="2030-01-10T12:00:00Z",
                    message_id=message,
                ),
            )
            save_schedule(
                c,
                user,
                Schedule(available_windows=[{"weekday": 0, "start": "16:00", "end": "18:00"}]),
            )
            self.assertEqual(len(preview(c, user, date(2030, 1, 7))["steps"]), 1)
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (document, user, "file.txt", "txt", "{}", "F=ma"),
            )
            c.execute("INSERT INTO chunks VALUES(?,?,?,?,?)", (chunk, user, document, 0, "F=ma"))
            c.execute(
                "INSERT INTO knowledge_vectors VALUES(?,?,?,?,?::vector)",
                (str(uuid4()), user, chunk, "test", "[1,0,0]"),
            )
            enqueue(c, user, "extract", {"message_id": message}, "postgres-" + message)
        with self.assertRaises(psycopg.errors.ForeignKeyViolation), db(write=True) as c:
            c.execute(
                "INSERT INTO tasks VALUES(?,?,?,?,?,?)",
                (str(uuid4()), other, message, "bad", 30, "2030-01-10T12:00:00Z"),
            )
        with db() as c:
            c.execute("SET LOCAL ROLE authenticated")
            c.execute("SELECT set_config('request.jwt.claim.sub',?,true)", (other,))
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM tasks WHERE id=?", (task,)).fetchone()["n"], 0
            )
        with db() as c:
            c.execute("SET LOCAL ROLE authenticated")
            c.execute("SELECT set_config('request.jwt.claim.sub',?,true)", (user,))
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM tasks WHERE id=?", (task,)).fetchone()["n"], 1
            )
        from app.knowledge import retrieve

        with (
            patch.dict(os.environ, {"GEMINI_EMBED_MODEL": "test"}),
            patch("app.knowledge.embed", AsyncMock(return_value=[1, 0, 0])),
        ):
            result = asyncio.run(retrieve(user, "force"))
            self.assertEqual(result["items"][0]["id"], chunk)
            self.assertEqual(asyncio.run(retrieve(other, "force"))["items"], [])
        self.assertIsNotNone(claim())

    def test_sync_cas_idempotency_and_private_tables(self):
        import psycopg

        from app.db import db
        from app.sync import Operation, receive

        user = str(uuid4())
        ident = str(uuid4())
        operation = Operation(
            id=uuid4(),
            entity_type="task",
            entity_id=ident,
            base_version=0,
            payload={
                "task": {
                    "title": "Offline sync",
                    "duration_minutes": 30,
                    "deadline": "2030-01-10T12:00:00Z",
                },
                "status": "scheduled",
                "not_before": None,
            },
        )
        first = asyncio.run(receive(user, operation))
        self.assertEqual(first["status"], "accepted")
        self.assertEqual(first, asyncio.run(receive(user, operation)))
        stale = operation.model_copy(update={"id": uuid4()})
        self.assertEqual(asyncio.run(receive(user, stale))["status"], "conflict")
        with self.assertRaises(psycopg.errors.InsufficientPrivilege), db() as c:
            c.execute("SET LOCAL ROLE authenticated")
            c.execute("SELECT * FROM sync_entities")

    def test_concurrent_telegram_confirmation_and_cancellation(self):
        import json
        from concurrent.futures import ThreadPoolExecutor

        from fastapi import HTTPException

        from app.agent import apply_proposal
        from app.db import db, revision
        from app.telegram_ui import act

        user, source, proposal = (str(uuid4()) for _ in range(3))
        actions = [
            {
                "tool": "create_task",
                "task": {
                    "title": "One confirmation",
                    "duration_minutes": 30,
                    "deadline": "2030-01-01T18:00:00+05:00",
                },
            }
        ]
        with db(write=True) as c:
            base = revision(c, user)
            c.execute("INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["77"]'))
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, user, '["77"]'))
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (proposal, user, base, json.dumps(actions), "pending"),
            )
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(
                executor.map(
                    lambda _: apply_proposal(user, proposal, binding=(source, "77")), range(2)
                )
            )
        self.assertTrue(all(r["status"] == "applied" for r in results))
        cancelled = str(uuid4())
        with db(write=True) as c:
            self.assertEqual(
                c.execute("SELECT count(*) AS n FROM tasks WHERE user_id=?", (user,)).fetchone()[
                    "n"
                ],
                1,
            )
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (cancelled, user, revision(c, user), json.dumps(actions), "pending"),
            )
        act(user, "c:" + cancelled, binding=(source, "77"))
        with self.assertRaises(HTTPException) as error:
            apply_proposal(user, cancelled, binding=(source, "77"))
        self.assertEqual(error.exception.status_code, 409)
