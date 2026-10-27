import hashlib
import json
import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx

from app.ai import AI
from app.db import db
from app.main import app
from app.models import AgentReply


class ReviewSecurity(unittest.IsolatedAsyncioTestCase):
    async def test_terminal_erasure_failure_is_visible_without_restoring_access(self):
        from unittest.mock import AsyncMock

        from fastapi import HTTPException

        from app.worker import run_once

        response = await self.client.post(
            "/api/privacy/erase", json={"confirmation": "DELETE MY KNOWLY DATA"}
        )
        with db(write=True) as c:
            c.execute(
                "UPDATE jobs SET attempts=4,available_at=0 WHERE id=?", (response.json()["job_id"],)
            )
        with patch(
            "app.worker.dispatch", AsyncMock(side_effect=HTTPException(503, "Storage unavailable"))
        ):
            await run_once()
        self.assertEqual((await self.client.get("/api/privacy/erasure")).json()["status"], "failed")
        self.assertEqual((await self.client.get("/api/tasks")).status_code, 403)

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user, self.other = str(uuid4()), str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "DATABASE_URL": "",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_FILE_ROOT": self.tmp.name + "/files",
                "GROQ_API_KEY": "test",
                "GROQ_MODEL": "test",
            },
            clear=True,
        )
        self.env.start()
        with db() as c:
            for user in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (user, hashlib.sha256(user.encode()).hexdigest()),
                )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)", (self.user, "groq", "chat", 9999999999)
            )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + self.user},
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        self.tmp.cleanup()

    async def test_global_ai_quota_stops_network_and_records_usage_without_content(self):
        calls = []

        def model(request):
            calls.append(request)
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": '{"reply":"ok"}'}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20},
                },
            )

        ai = AI(httpx.MockTransport(model))
        with patch.dict(
            os.environ,
            {
                "KNOWLY_GLOBAL_AI_DAILY_CALLS": "1",
                "KNOWLY_GROQ_INPUT_USD_PER_MILLION": "1",
                "KNOWLY_GROQ_OUTPUT_USD_PER_MILLION": "2",
            },
        ):
            await ai.generate(
                self.user, "groq", AgentReply, "system", {"text": "private study text"}
            )
            from fastapi import HTTPException

            with self.assertRaises(HTTPException) as caught:
                await ai.generate(self.user, "groq", AgentReply, "system", {})
            self.assertEqual(caught.exception.status_code, 429)
        self.assertEqual(len(calls), 1)
        usage = (await self.client.get("/api/usage")).json()["usage"][0]
        self.assertEqual(usage["input_tokens"], 100)
        self.assertAlmostEqual(usage["estimated_cost_usd"], 0.00014)
        with db() as c:
            self.assertNotIn(
                "private study text", str(dict(c.execute("SELECT * FROM ai_usage").fetchone()))
            )

    async def test_missing_prices_fail_closed_when_usd_budget_enabled(self):
        calls = []
        ai = AI(httpx.MockTransport(lambda request: calls.append(request)))
        from fastapi import HTTPException

        with (
            patch.dict(os.environ, {"KNOWLY_AI_DAILY_BUDGET_USD": "1"}),
            self.assertRaises(HTTPException) as caught,
        ):
            await ai.generate(self.user, "groq", AgentReply, "system", {})
        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(calls, [])

    async def test_storage_quota_compensates_original_upload(self):
        with patch.dict(os.environ, {"KNOWLY_MAX_STORAGE_BYTES": "2"}):
            response = await self.client.post(
                "/api/documents", files={"file": ("study.txt", b"too large for quota")}
            )
        self.assertEqual(response.status_code, 429, response.text)
        with db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM documents").fetchone()[0], 0)
        self.assertEqual(list(Path(self.tmp.name + "/files").rglob("original.*")), [])

    async def test_erasure_revokes_access_then_purges_only_the_owner(self):
        from app.models import Task
        from app.privacy import erase_account
        from app.service import add_task

        with db() as c:
            for user in (self.user, self.other):
                add_task(
                    c,
                    user,
                    Task(title="Private", duration_minutes=30, deadline="2030-01-01T10:00:00Z"),
                )
        uploaded = await self.client.post(
            "/api/documents", files={"file": ("private.txt", b"private material")}
        )
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        response = await self.client.post(
            "/api/privacy/erase", json={"confirmation": "DELETE MY KNOWLY DATA"}
        )
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual((await self.client.get("/api/tasks")).status_code, 403)
        self.assertEqual(
            (await self.client.get("/api/privacy/erasure")).json()["status"], "pending"
        )
        await erase_account(self.user)
        self.assertEqual((await self.client.get("/api/tasks")).status_code, 401)
        with db() as c:
            for table in (
                "documents",
                "tasks",
                "cloud_grants",
                "source_secrets",
                "sync_outbox",
                "changes",
                "ai_usage",
            ):
                self.assertEqual(
                    c.execute(
                        f"SELECT count(*) AS n FROM {table} WHERE user_id=?", (self.user,)
                    ).fetchone()["n"],
                    0,
                )
            self.assertEqual(
                c.execute("SELECT count(*) FROM tasks WHERE user_id=?", (self.other,)).fetchone()[
                    0
                ],
                1,
            )
        self.assertFalse((Path(self.tmp.name + "/files") / self.user).exists())

    async def test_cloud_erasure_lists_nested_objects_and_requires_successful_auth_cleanup(self):
        from app.privacy import erase_account, request_erasure

        with db() as c:
            request_erasure(c, self.user)
        document = str(uuid4())
        state = {"removed": False}

        def cloud(request):
            if request.url.path.endswith("/object/list/knowly-private"):
                prefix = json.loads(request.content)["prefix"]
                if prefix == self.user:
                    return httpx.Response(
                        200, json=[] if state["removed"] else [{"name": document, "id": None}]
                    )
                self.assertEqual(prefix, self.user + "/" + document)
                return httpx.Response(200, json=[{"name": "original.txt", "id": "object-id"}])
            if request.method == "DELETE" and "/object/" in request.url.path:
                self.assertEqual(
                    json.loads(request.content)["prefixes"],
                    [self.user + "/" + document + "/original.txt"],
                )
                state["removed"] = True
                return httpx.Response(200, json=[])
            self.assertTrue(request.url.path.endswith("/admin/users/" + self.user))
            return httpx.Response(200, json={})

        @asynccontextmanager
        async def client(**kwargs):
            async with httpx.AsyncClient(transport=httpx.MockTransport(cloud)) as instance:
                yield instance

        with (
            patch.dict(
                os.environ,
                {
                    "KNOWLY_NODE_ROLE": "device",
                    "KNOWLY_STORAGE": "supabase",
                    "KNOWLY_AUTH_MODE": "supabase",
                    "SUPABASE_URL": "https://test.supabase.co",
                    "SUPABASE_SECRET_KEY": "sb_secret_test",
                },
            ),
            patch("app.http_client.http_client", client),
        ):
            # Real DB remains disposable SQLite; remote configuration is only a mock transport.
            with patch("app.documents.storage_mode", return_value="supabase"):
                await erase_account(self.user)
        self.assertTrue(state["removed"])

    async def test_remote_parser_failure_never_falls_back_to_privileged_process(self):
        from fastapi import HTTPException

        from app.documents import parse_async

        @asynccontextmanager
        async def client(**kwargs):
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(lambda r: httpx.Response(503))
            ) as instance:
                yield instance

        with (
            patch.dict(
                os.environ,
                {"KNOWLY_PARSER_URL": "http://parser:8001", "KNOWLY_PARSER_TOKEN": "test"},
            ),
            patch("app.http_client.http_client", client),
            patch("app.local_process.run") as local,
            self.assertRaises(HTTPException),
        ):
            await parse_async("study.txt", b"hello")
        local.assert_not_called()

    async def test_watcher_skips_exhausted_account_without_charging_other_accounts(self):
        from app.service import enqueue
        from app.watch import tick

        for user in (self.user, self.other):
            headers = {"Authorization": "Bearer " + user}
            await self.client.put(
                "/api/timetable",
                json={"available_windows": [{"weekday": 0, "start": "16:00", "end": "18:00"}]},
                headers=headers,
            )
            revision = (
                await self.client.get("/api/plan/today?plan_date=2030-01-07", headers=headers)
            ).json()["revision"]
            await self.client.post(
                "/api/plan/save",
                json={
                    "plan_date": "2030-01-07",
                    "expected_version": 0,
                    "expected_revision": revision,
                },
                headers=headers,
            )
            await self.client.post(
                "/api/tasks",
                json={"title": "New", "duration_minutes": 30, "deadline": "2030-01-08T10:00:00Z"},
                headers=headers,
            )
        with patch.dict(os.environ, {"KNOWLY_SERVICE_JOBS_PER_DAY": "1"}):
            with db(write=True) as c:
                enqueue(c, self.user, "renew", {}, "exhaust")
            tick()
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) FROM jobs WHERE user_id=? AND kind='replan'", (self.user,)
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) FROM jobs WHERE user_id=? AND kind='replan'", (self.other,)
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                c.execute(
                    "SELECT used FROM quota_counters WHERE bucket='jobs_service' AND subject='global'"
                ).fetchone()[0],
                2,
            )
