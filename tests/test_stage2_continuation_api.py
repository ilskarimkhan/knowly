"""Standalone continuation endpoint: mocked inference, real API and proposal paths."""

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

from app.continuation_schema import SCHEMA
from app.db import db
from app.main import app
from app.models import AgentReply


class ContinuationAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "DATABASE_URL": getattr(self, "postgres_url", ""),
                "KNOWLY_NODE_ROLE": "server" if getattr(self, "postgres_url", "") else "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_AUTH_MODE": "local",
            },
            clear=True,
        )
        self.env.start()
        self.user, self.other, self.document = (str(uuid4()) for _ in range(3))
        self.quote = "Решить контрольные задания 1–5 за 30 минут, срок 2030-01-10."
        self.text = self.quote + "\n" + "Прочитать учебный материал.\n" * 900
        self.preview = {"pages": [], "partial": False, "warnings": [], "omitted_ranges": []}
        with db() as c:
            c.executescript(SCHEMA)
            for user in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (user, hashlib.sha256(user.encode()).hexdigest()),
                )
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (self.document, self.user, "test.txt", "txt", json.dumps(self.preview), self.text),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (self.user, self.document),
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                (self.user, "groq", "extraction", time.time() + 3600),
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

    def candidate(self, quote=None):
        return {
            "tool": "create_task",
            "task": {
                "title": "Контрольные задания",
                "duration_minutes": 30,
                "deadline": "2030-01-10T18:00:00Z",
            },
            "evidence": quote or self.quote,
        }

    async def call(self, request="one", provider="groq", user=None):
        return await self.client.post(
            f"/api/documents/{self.document}/extract/next",
            json={"request_id": request, "provider": provider},
            headers={"Authorization": "Bearer " + (user or self.user)},
        )

    async def test_large_document_review_apply_and_idempotent_replay(self):
        model = AsyncMock(return_value=AgentReply(reply="Проверьте", actions=[self.candidate()]))
        with patch("app.continuation_agent.ai.generate", model):
            first = await self.call()
            self.assertEqual(first.status_code, 200, first.text)
            data = first.json()
            self.assertEqual(data["status"], "completed")
            self.assertFalse(data["recall_verified"])
            self.assertLess(data["progress"]["examined_chars"], len(self.text))
            self.assertEqual((await self.call()).json(), first.json())
            self.assertEqual((await self.call(provider="gemini")).status_code, 409)
            blocked = await self.call("second")
            self.assertEqual(blocked.json()["status"], "needs_review")
            self.assertEqual(blocked.json()["proposal_id"], data["proposal_id"])
            model.assert_awaited_once()
            sent = model.await_args.args[4]["document"]["text"]
            self.assertLessEqual(len(sent), 6000)
            self.assertEqual(sent, self.text[data["range"]["start"] : data["range"]["end"]])
            applied = await self.client.post(f"/api/agent/proposals/{data['proposal_id']}/apply")
            self.assertEqual(applied.status_code, 200, applied.text)
            task = applied.json()["task_ids"][0]
            evidence = await self.client.get(f"/api/tasks/{task}/evidence")
            self.assertEqual(evidence.status_code, 200)
            self.assertEqual(evidence.json()["locator"], "Текст, символ 1")
            model.return_value = AgentReply(reply="Других заданий не найдено")
            continued = await self.call("second")
            self.assertEqual(continued.status_code, 200, continued.text)
            self.assertEqual(continued.json()["status"], "completed")
            self.assertEqual(model.await_count, 2)

    async def test_excerpt_without_field_cues_requires_manual_review(self):
        quote = "Решить контрольные задания 1–5"
        model = AsyncMock(
            return_value=AgentReply(reply="Проверьте", actions=[self.candidate(quote)])
        )
        with patch("app.continuation_agent.ai.generate", model):
            result = await self.call()
        self.assertEqual(result.status_code, 200, result.text)
        proposal = result.json()["proposal_id"]
        applied = await self.client.post(f"/api/agent/proposals/{proposal}/apply")
        self.assertEqual(applied.status_code, 422)
        self.assertEqual(applied.json()["detail"]["issues"], [["deadline", "duration_minutes"]])

    async def test_eight_candidates_split_without_creating_any_proposal(self):
        response = AgentReply(reply="Много заданий", actions=[self.candidate() for _ in range(8)])
        with patch("app.continuation_agent.ai.generate", AsyncMock(return_value=response)):
            first = await self.call()
            self.assertEqual(first.status_code, 200, first.text)
            self.assertEqual(first.json()["status"], "split")
            self.assertEqual(first.json()["actions"], [])
            self.assertEqual(first.json()["progress"]["examined_chars"], 0)
            self.assertEqual((await self.call()).json(), first.json())
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM proposals WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )

    async def test_cancelled_proposal_unblocks_next_range_and_is_owner_scoped(self):
        model = AsyncMock(return_value=AgentReply(reply="Проверьте", actions=[self.candidate()]))
        with patch("app.continuation_agent.ai.generate", model):
            first = (await self.call()).json()
            ident = first["proposal_id"]
            self.assertEqual((await self.call("next")).json()["status"], "needs_review")
            foreign = await self.client.post(
                f"/api/agent/proposals/{ident}/cancel",
                headers={"Authorization": "Bearer " + self.other},
            )
            self.assertEqual(foreign.status_code, 404)
            first_cancel = await self.client.post(f"/api/agent/proposals/{ident}/cancel")
            self.assertEqual(first_cancel.json(), {"status": "cancelled"})
            self.assertEqual(
                (await self.client.post(f"/api/agent/proposals/{ident}/cancel")).json(),
                first_cancel.json(),
            )
            model.return_value = AgentReply(reply="Других заданий не найдено")
            next_page = await self.call("next")
            self.assertEqual(next_page.status_code, 200, next_page.text)
            self.assertEqual(next_page.json()["status"], "completed")
            self.assertEqual(model.await_count, 2)

    async def test_cancel_remains_available_after_document_permission_revoked(self):
        with patch(
            "app.continuation_agent.ai.generate",
            AsyncMock(return_value=AgentReply(reply="Проверьте", actions=[self.candidate()])),
        ):
            first = (await self.call()).json()
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE user_id=? AND document_id=?",
                (self.user, self.document),
            )
        cancelled = await self.client.post(f"/api/agent/proposals/{first['proposal_id']}/cancel")
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual((await self.call("next")).status_code, 403)

    async def test_invalid_and_ambiguous_quote_do_not_advance(self):
        for evidence in ("Чужой текст", "Прочитать учебный материал."):
            with patch(
                "app.continuation_agent.ai.generate",
                AsyncMock(
                    return_value=AgentReply(reply="Проверить", actions=[self.candidate(evidence)])
                ),
            ):
                response = await self.call(evidence)
                self.assertIn(response.status_code, (422, 502), response.text)
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM extraction_spans WHERE status='completed' AND user_id=?",
                    (self.user,),
                ).fetchone()["n"],
                0,
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM proposals WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )

    async def test_revocation_while_model_runs_prevents_commit_and_replay(self):
        async def revoke(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=0 WHERE user_id=? AND document_id=?",
                    (self.user, self.document),
                )
            return AgentReply(reply="Секрет", actions=[self.candidate()])

        with patch("app.continuation_agent.ai.generate", side_effect=revoke):
            first = await self.call()
        self.assertEqual(first.status_code, 403, first.text)
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM proposals WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM conversations WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )
        self.assertEqual((await self.call()).status_code, 403)

    async def test_changed_document_rejects_old_request_id(self):
        async def change(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "UPDATE documents SET text=text||? WHERE id=?", ("изменение", self.document)
                )
            return AgentReply(reply="Проверить", actions=[self.candidate()])

        with patch("app.continuation_agent.ai.generate", side_effect=change):
            self.assertEqual((await self.call()).status_code, 409)
        with patch(
            "app.continuation_agent.ai.generate",
            AsyncMock(return_value=AgentReply(reply="Нет действий")),
        ) as model:
            self.assertEqual((await self.call()).status_code, 409)
            model.assert_not_awaited()
            self.assertEqual((await self.call("new")).status_code, 200)

    async def test_failed_provider_retry_keeps_request_fingerprint(self):
        from fastapi import HTTPException

        with patch(
            "app.continuation_agent.ai.generate",
            AsyncMock(side_effect=HTTPException(503, "Unavailable")),
        ):
            self.assertEqual((await self.call()).status_code, 503)
        with patch(
            "app.continuation_agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Готово"))
        ) as model:
            self.assertEqual((await self.call(provider="gemini")).status_code, 409)
            model.assert_not_awaited()
            self.assertEqual((await self.call()).status_code, 200)
            model.assert_awaited_once()

    async def test_cached_response_after_revoke_is_blocked(self):
        with patch(
            "app.continuation_agent.ai.generate",
            AsyncMock(return_value=AgentReply(reply="Частный результат")),
        ) as model:
            self.assertEqual((await self.call()).status_code, 200)
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=0 WHERE user_id=? AND document_id=?",
                    (self.user, self.document),
                )
            self.assertEqual((await self.call()).status_code, 403)
            model.assert_awaited_once()

    async def test_cloud_grant_revoked_during_inference_prevents_commit(self):
        async def revoke(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "DELETE FROM cloud_grants WHERE user_id=? AND provider='groq' AND purpose='extraction'",
                    (self.user,),
                )
            return AgentReply(reply="Результат", actions=[self.candidate()])

        with patch("app.continuation_agent.ai.generate", side_effect=revoke):
            response = await self.call()
        self.assertEqual(response.status_code, 403, response.text)
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM proposals WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM conversations WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                0,
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM extraction_spans WHERE status='completed' AND user_id=?",
                    (self.user,),
                ).fetchone()["n"],
                0,
            )

    async def test_local_provider_needs_no_cloud_permission(self):
        with db(write=True) as c:
            c.execute("DELETE FROM cloud_grants WHERE user_id=?", (self.user,))
            c.execute("UPDATE runtime_preferences SET mode='local' WHERE user_id=?", (self.user,))
        with patch(
            "app.continuation_agent.ai.generate",
            AsyncMock(return_value=AgentReply(reply="Локально")),
        ) as model:
            result = await self.call(provider="ollama")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(model.await_args.args[1], "ollama")

    async def test_partial_document_and_foreign_user_never_call_model(self):
        with db(write=True) as c:
            c.execute(
                "UPDATE documents SET preview=? WHERE id=?",
                (json.dumps({**self.preview, "partial": True}), self.document),
            )
        with patch("app.continuation_agent.ai.generate", AsyncMock()) as model:
            self.assertEqual((await self.call()).status_code, 422)
            self.assertEqual((await self.call("foreign", user=self.other)).status_code, 403)
            model.assert_not_awaited()

    async def test_parallel_request_does_not_call_provider_twice(self):
        started, go = asyncio.Event(), asyncio.Event()

        async def slow(*args, **kwargs):
            started.set()
            await go.wait()
            return AgentReply(reply="Готово")

        with patch("app.continuation_agent.ai.generate", side_effect=slow) as model:
            running = asyncio.create_task(self.call())
            await started.wait()
            busy = await self.call("another")
            self.assertEqual(busy.json()["status"], "busy")
            go.set()
            self.assertEqual((await running).status_code, 200)
            self.assertEqual(model.await_count, 1)


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class ContinuationAPIPostgreSQL(ContinuationAPI):
    @classmethod
    def setUpClass(cls):
        from tests import test_postgres

        cls.postgres_url = os.environ["KNOWLY_TEST_POSTGRES"]
        test_postgres.PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests import test_postgres

        test_postgres.PostgreSQL.tearDownClass()
