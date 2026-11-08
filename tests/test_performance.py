import asyncio
import hashlib
import io
import json
import os
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet

from app.ai import AI
from app.db import db
from app.http_client import close_http_client, http_client
from app.models import AgentReply, Message
from app.service import enqueue, ingest_message
from app.telegram_activity import _last, active_chats, refresh_typing, send_typing
from app.worker import claim, claim_async, loop


class Responsiveness(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user, self.source = str(uuid4()), str(uuid4())
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                "GROQ_API_KEY": "private-key",
                "GROQ_MODEL": "openai/gpt-oss-20b",
            },
            clear=True,
        )
        self.env.start()
        from app.security import encrypt

        with db() as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (self.source, self.user, "telegram", '["77"]'),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,1)", (self.source, self.user, '["77"]')
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO source_secrets VALUES(?,?,?)",
                (self.source, self.user, encrypt(json.dumps({"bot_token": "123:typing-secret"}))),
            )

    async def asyncTearDown(self):
        await close_http_client()
        self.env.stop()
        self.tmp.cleanup()

    async def test_fast_menu_finishes_while_model_job_waits(self):
        started, release, replied = asyncio.Event(), asyncio.Event(), asyncio.Event()
        with db(write=True) as c:
            enqueue(c, self.user, "study", {}, "slow-model")
        from app.worker import dispatch as real_dispatch

        async def dispatch(job):
            if job["kind"] == "study":
                started.set()
                await release.wait()
                return {"status": "done"}
            return await real_dispatch(job)

        async def reply(*args, **kwargs):
            replied.set()
            return {"status": "sent"}

        with (
            patch("app.worker.dispatch", dispatch),
            patch("app.connectors.send_reply", side_effect=reply),
        ):
            worker = asyncio.create_task(loop())
            try:
                await asyncio.wait_for(started.wait(), 3)
                accepted = ingest_message(
                    self.source, Message(event_id="menu", channel_id="77", text="/menu"), self.user
                )
                with db() as c:
                    self.assertEqual(
                        c.execute(
                            "SELECT kind FROM jobs WHERE id=?", (accepted["job_id"],)
                        ).fetchone()["kind"],
                        "telegram_ui",
                    )
                await asyncio.wait_for(replied.wait(), 3)
                self.assertFalse(release.is_set(), "Menu must not wait for the model")
            finally:
                release.set()
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

    async def test_typing_refreshes_only_for_active_authorized_private_work(self):
        accepted = ingest_message(
            self.source, Message(event_id="chat", channel_id="77", text="Помоги"), self.user
        )
        self.assertTrue(active_chats())
        with patch("app.connectors.request_json", AsyncMock(return_value={"ok": True})) as remote:
            await refresh_typing()
            self.assertEqual(remote.call_args.kwargs["json"], {"chat_id": "77", "action": "typing"})
            await refresh_typing()
            self.assertEqual(remote.await_count, 1)
            _last.clear()  # Shared DB permits survive clearing process-local throttling.
            await refresh_typing()
            self.assertEqual(remote.await_count, 1)
            with db(write=True) as c:
                c.execute("UPDATE jobs SET status='completed' WHERE id=?", (accepted["job_id"],))
            _last.clear()
            await refresh_typing()
            self.assertEqual(remote.await_count, 1)
            with db(write=True) as c:
                c.execute(
                    "UPDATE source_options SET agent_channels='[]' WHERE source_id=?",
                    (self.source,),
                )
            result = await send_typing(self.user, self.source, "77")
            self.assertEqual(result["status"], "discarded")
            self.assertEqual(remote.await_count, 1)

    async def test_typing_failure_does_not_fail_user_processing(self):
        with patch(
            "app.connectors.request_json", AsyncMock(side_effect=RuntimeError("provider secret"))
        ):
            self.assertEqual(
                (await send_typing(self.user, self.source, "77"))["status"], "unavailable"
            )

    async def test_expired_reply_is_never_reclaimed_in_either_lane(self):
        with db(write=True) as c:
            job = enqueue(c, self.user, "reply", {}, "ambiguous-reply")
            c.execute("UPDATE jobs SET status='running',lease_until=0 WHERE id=?", (job,))
        self.assertIsNone(claim("work"))
        self.assertIsNone(claim("fast"))
        with db() as c:
            self.assertEqual(
                c.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()["status"],
                "delivery_unknown",
            )

    async def test_groq_low_reasoning_and_structured_output_validation(self):
        captured = []

        def respond(request):
            captured.append(json.loads(request.content))
            return httpx.Response(
                200, json={"choices": [{"message": {"content": '{"reply":"Привет","actions":[]}'}}]}
            )

        with (
            patch("app.ai.choose_provider", return_value="groq"),
            patch("app.ai.require_cloud_grant"),
        ):
            result = await AI(httpx.MockTransport(respond)).generate(
                self.user, "groq", AgentReply, "Be concise", {}
            )
        self.assertEqual(result.reply, "Привет")
        self.assertEqual(captured[0]["reasoning_effort"], "low")
        self.assertFalse(captured[0]["include_reasoning"])
        self.assertEqual(captured[0]["max_completion_tokens"], 6000)
        self.assertEqual(captured[0]["response_format"]["type"], "json_schema")

    async def test_http_connections_reused_without_cookie_or_credential_leak(self):
        seen = []
        real_client = httpx.AsyncClient

        def respond(request):
            seen.append(request)
            return httpx.Response(200, headers={"Set-Cookie": "session=private; Path=/"})

        def create(**kwargs):
            return real_client(transport=httpx.MockTransport(respond), **kwargs)

        with patch("app.http_client.httpx.AsyncClient", side_effect=create) as factory:
            async with http_client() as first:
                await first.get(
                    "https://example.test/a", headers={"Authorization": "Bearer first-user"}
                )
            async with http_client() as second:
                self.assertIs(first, second)
                await second.get(
                    "https://example.test/b", headers={"Authorization": "Bearer second-user"}
                )
                await second.get("https://example.test/c")
            self.assertEqual(factory.call_count, 1)
            self.assertTrue(all("cookie" not in r.headers for r in seen))
            self.assertEqual(seen[1].headers["authorization"], "Bearer second-user")
            self.assertNotIn("authorization", seen[2].headers)
        await close_http_client()
        self.assertTrue(first.is_closed)

    async def test_lane_claiming_does_not_steal_background_jobs(self):
        with db(write=True) as c:
            slow = enqueue(c, self.user, "study", {}, "study")
            fast = enqueue(c, self.user, "telegram_ui", {}, "menu")
        self.assertEqual(claim("fast")["id"], fast)
        self.assertEqual(claim("work")["id"], slow)

    async def test_queued_chat_precedes_old_embedding_work(self):
        with db(write=True) as c:
            enqueue(c, self.user, "embed_chunk", {}, "old-embedding")
            chat = enqueue(c, self.user, "chat", {}, "fresh-chat")
        self.assertEqual(claim("work")["id"], chat)

    async def test_account_work_is_ordered_without_blocking_another_account(self):
        started, release, second_started, other_started = (asyncio.Event() for _ in range(4))
        with db(write=True) as c:
            first = enqueue(c, self.user, "study", {}, "first")
            second = enqueue(c, self.user, "study", {}, "second")
            other = enqueue(c, str(uuid4()), "study", {}, "other")
            c.execute("UPDATE jobs SET available_at=available_at+0.05 WHERE id=?", (second,))

        async def dispatch(job):
            if job["id"] == first:
                started.set()
                await release.wait()
            elif job["id"] == second:
                second_started.set()
            elif job["id"] == other:
                other_started.set()
            return {"status": "done"}

        with patch("app.worker.dispatch", dispatch):
            worker = asyncio.create_task(loop())
            try:
                await asyncio.wait_for(started.wait(), 3)
                await asyncio.wait_for(other_started.wait(), 3)
                self.assertFalse(second_started.is_set())
                release.set()
                await asyncio.wait_for(second_started.wait(), 3)
            finally:
                release.set()
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

    async def test_speed_probe_only_reads_and_never_prints_account_data(self):
        from tools.phone_connect import speed

        requests = []
        real_client = httpx.AsyncClient

        def respond(request):
            requests.append(request)
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.host, "127.0.0.1")
            return httpx.Response(200, json={"private": "ACCOUNT-CONTENT"})

        def create(**kwargs):
            return real_client(transport=httpx.MockTransport(respond), **kwargs)

        output = io.StringIO()
        with (
            patch("tools.phone_connect.login", AsyncMock(return_value="PRIVATE-JWT")),
            patch("tools.phone_connect.httpx.AsyncClient", side_effect=create),
            redirect_stdout(output),
        ):
            await speed()
        self.assertEqual(len(requests), 20)
        self.assertNotIn("ACCOUNT-CONTENT", output.getvalue())
        self.assertNotIn("PRIVATE-JWT", output.getvalue())

    async def test_cancelled_claim_returns_unstarted_reply_without_consuming_attempt(self):
        claimed = asyncio.Event()
        owner_loop = asyncio.get_running_loop()
        original = claim
        with db(write=True) as c:
            job = enqueue(c, self.user, "reply", {}, "unstarted-reply")

        def delayed(lane, excluded):
            result = original(lane, excluded)
            owner_loop.call_soon_threadsafe(claimed.set)
            time.sleep(0.03)
            return result

        with patch("app.worker.claim", delayed):
            task = asyncio.create_task(claim_async("fast"))
            await asyncio.wait_for(claimed.wait(), 3)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        with db() as c:
            row = c.execute("SELECT status,attempts FROM jobs WHERE id=?", (job,)).fetchone()
            self.assertEqual(row["status"], "pending")
            self.assertEqual(row["attempts"], 0)

    async def test_offline_policy_prevents_typing_network_calls(self):
        with patch("app.connectors.request_json", AsyncMock()) as remote:
            with patch.dict(os.environ, {"KNOWLY_OFFLINE": "1"}):
                self.assertEqual(
                    (await send_typing(self.user, self.source, "77"))["status"], "disabled"
                )
            with db(write=True) as c:
                c.execute(
                    "UPDATE runtime_preferences SET mode='local' WHERE user_id=?", (self.user,)
                )
            self.assertEqual(
                (await send_typing(self.user, self.source, "77"))["status"], "discarded"
            )
            remote.assert_not_called()
