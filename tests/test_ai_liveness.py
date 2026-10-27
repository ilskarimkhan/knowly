import asyncio
import hashlib
import importlib
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.ai import AI, check_pre_wire_guards, pre_wire_guard
from app.db import db
from app.main import app
from app.models import AgentReply

ai_module = importlib.import_module("app.ai")


class AILiveness(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user = str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "GROQ_API_KEY": "test-key",
                "GROQ_MODEL": "test-model",
            },
            clear=True,
        )
        self.env.start()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                (self.user, "groq", "chat", 9999999999),
            )
        self.calls = []
        self.ai = AI(httpx.MockTransport(self.respond))
        self.source = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)", (self.source, self.user, "telegram", "[]")
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,?)", (self.source, self.user, "[]", 1)
            )

    async def asyncTearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def respond(self, request):
        self.calls.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"reply":"ok","actions":[]}'}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            },
        )

    async def generate(self):
        return await self.ai.generate(self.user, "groq", AgentReply, "system", {})

    async def wait_started(self, started):
        began = time.monotonic()
        self.assertTrue(await asyncio.to_thread(started.wait, 3))
        self.assertLess(time.monotonic() - began, 1, "Synchronous AI work blocked the loop")

    def usage(self):
        with db(read_only=True) as c:
            return [dict(row) for row in c.execute("SELECT * FROM ai_usage").fetchall()]

    def require_source(self):
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT enabled FROM source_options WHERE source_id=? AND user_id=?",
                (self.source, self.user),
            ).fetchone()
        if not row or not row["enabled"]:
            raise HTTPException(403, "Source access revoked")

    def revoke_source(self):
        with db(write=True) as c:
            c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (self.source,))

    async def test_blocked_policy_reservation_and_finalization_leave_health_responsive(self):
        for name in ("choose_provider", "require_cloud_grant", "reserve_call", "finish_call"):
            with self.subTest(operation=name):
                started, release = threading.Event(), threading.Event()
                original = getattr(ai_module, name)

                def blocked(
                    *args, _started=started, _release=release, _original=original, **kwargs
                ):
                    _started.set()
                    _release.wait(3)
                    return _original(*args, **kwargs)

                with patch.object(ai_module, name, blocked):
                    task = asyncio.create_task(self.generate())
                    try:
                        await self.wait_started(started)
                        async with httpx.AsyncClient(
                            transport=httpx.ASGITransport(app=app), base_url="http://test"
                        ) as client:
                            response = await asyncio.wait_for(client.get("/health"), 0.5)
                        self.assertEqual(response.status_code, 200)
                        self.assertFalse(task.done())
                    finally:
                        release.set()
                        await asyncio.wait_for(task, 5)

    async def test_revoked_grant_during_reservation_prevents_outbound_request(self):
        started, release = threading.Event(), threading.Event()
        original = ai_module.reserve_call

        def reserve(*args):
            ident = original(*args)
            started.set()
            release.wait(3)
            return ident

        with patch.object(ai_module, "reserve_call", reserve):
            task = asyncio.create_task(self.generate())
            try:
                await self.wait_started(started)
                with db(write=True) as c:
                    c.execute("DELETE FROM cloud_grants WHERE user_id=?", (self.user,))
            finally:
                release.set()
            with self.assertRaises(HTTPException) as caught:
                await task
        self.assertEqual(caught.exception.status_code, 403)
        self.assertEqual(self.calls, [])
        self.assertEqual([row["status"] for row in self.usage()], ["failed"])

    async def test_origin_revoked_during_reservation_prevents_outbound_request(self):
        started, release = threading.Event(), threading.Event()
        original = ai_module.reserve_call

        def reserve(*args):
            ident = original(*args)
            started.set()
            release.wait(3)
            return ident

        with (
            patch.object(ai_module, "reserve_call", reserve),
            pre_wire_guard(self.require_source),
        ):
            task = asyncio.create_task(self.generate())
            try:
                await self.wait_started(started)
                self.revoke_source()
            finally:
                release.set()
            with self.assertRaises(HTTPException) as caught:
                await task
        self.assertEqual(caught.exception.status_code, 403)
        self.assertEqual(self.calls, [])
        self.assertEqual([row["status"] for row in self.usage()], ["failed"])

    async def test_origin_revoked_while_waiting_for_local_slot_prevents_request(self):
        from app import local_ai

        checked = threading.Event()
        checks = []

        def require_source():
            self.require_source()
            checks.append(True)
            checked.set()

        slots = asyncio.Semaphore(0)
        with (
            patch.dict(os.environ, {"OLLAMA_MODEL": "test-model"}),
            patch.object(local_ai, "_slots", slots),
            pre_wire_guard(require_source),
        ):
            task = asyncio.create_task(
                self.ai.generate(self.user, "ollama", AgentReply, "system", {})
            )
            try:
                await self.wait_started(checked)
                self.revoke_source()
            finally:
                slots.release()
            with self.assertRaises(HTTPException) as caught:
                await task
        self.assertEqual(caught.exception.status_code, 403)
        self.assertEqual(len(checks), 1)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.usage(), [])

    async def test_origin_guards_compose_reset_and_remain_task_local(self):
        first, second = asyncio.Event(), asyncio.Event()
        checked = []

        async def nested():
            with pre_wire_guard(lambda: checked.append("nested")):
                first.set()
                await second.wait()
                check_pre_wire_guards()

        with pre_wire_guard(lambda: checked.append("outer")):
            task = asyncio.create_task(nested())
            await first.wait()
            check_pre_wire_guards()
            second.set()
            await task
            check_pre_wire_guards()
        check_pre_wire_guards()
        self.assertEqual(checked, ["outer", "outer", "nested", "outer"])

    async def test_cancelled_reservation_is_finalized_and_quota_is_not_reused(self):
        for commit_before_wait in (False, True):
            with self.subTest(commit_before_wait=commit_before_wait):
                # Separate quota subjects and ledger entries for both cancellation races.
                with db(write=True) as c:
                    c.execute("DELETE FROM ai_usage")
                    c.execute("DELETE FROM usage_daily")
                    c.execute("DELETE FROM quota_counters")
                started, release = threading.Event(), threading.Event()
                original = ai_module.reserve_call

                def reserve(
                    *args,
                    _started=started,
                    _release=release,
                    _original=original,
                    _commit=commit_before_wait,
                ):
                    ident = _original(*args) if _commit else None
                    _started.set()
                    _release.wait(3)
                    return ident if _commit else _original(*args)

                with (
                    patch.dict(os.environ, {"KNOWLY_AI_DAILY_CALLS": "1"}),
                    patch.object(ai_module, "reserve_call", reserve),
                ):
                    task = asyncio.create_task(self.generate())
                    try:
                        await self.wait_started(started)
                        task.cancel()
                        await asyncio.sleep(0)
                        task.cancel()  # Cleanup must retain the receipt on repeated cancellation.
                    finally:
                        release.set()
                    with self.assertRaises(asyncio.CancelledError):
                        await asyncio.wait_for(task, 5)
                    with self.assertRaises(HTTPException) as caught:
                        await self.generate()
                self.assertEqual(caught.exception.status_code, 429)
                self.assertEqual(self.calls, [])
                rows = self.usage()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["status"], "failed")
                self.assertGreater(rows[0]["reserved_tokens"], 0)
                with db(read_only=True) as c:
                    self.assertEqual(c.execute("SELECT calls FROM usage_daily").fetchone()[0], 1)
                    self.assertEqual(
                        c.execute(
                            "SELECT used FROM quota_counters WHERE bucket='ai_calls'"
                        ).fetchone()[0],
                        1,
                    )

    async def test_cancellation_during_delivery_finalizes_without_retry(self):
        started = asyncio.Event()

        async def blocked(request):
            self.calls.append(request)
            started.set()
            await asyncio.Event().wait()

        self.ai = AI(httpx.MockTransport(blocked))
        with patch.dict(os.environ, {"KNOWLY_AI_DAILY_CALLS": "1"}):
            task = asyncio.create_task(self.generate())
            await asyncio.wait_for(started.wait(), 3)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            with self.assertRaises(HTTPException) as caught:
                await self.generate()
        self.assertEqual(caught.exception.status_code, 429)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual([row["status"] for row in self.usage()], ["failed"])

    async def test_cancellation_during_finalization_retains_delivered_usage(self):
        started, release = threading.Event(), threading.Event()
        original = ai_module.finish_call

        def finish(*args):
            started.set()
            release.wait(3)
            original(*args)

        with patch.object(ai_module, "finish_call", finish):
            task = asyncio.create_task(self.generate())
            try:
                await self.wait_started(started)
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 5)
        self.assertEqual(len(self.calls), 1)
        rows = self.usage()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "ok")
        self.assertEqual(rows[0]["input_tokens"], 100)
        self.assertEqual(rows[0]["output_tokens"], 20)
