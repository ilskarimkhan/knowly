"""Slow study SQL stays off the event loop and retains authorization rechecks."""

import asyncio
import os
import threading
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.ai import AI, reserve_call
from app.db import Connection, db
from app.http_client import http_client
from app.knowledge import index, index_chunk, retrieve
from app.service import study_pack
from tests import test_agent_security_regressions as fixtures


class StudyLiveness(unittest.IsolatedAsyncioTestCase):
    make_document = fixtures.AgentSecurity.make_document
    asyncTearDown = fixtures.AgentSecurity.asyncTearDown

    async def asyncSetUp(self):
        # Pre-import app.main before any SQL barrier runs so cold router import does not stall the event loop.
        import app.main  # noqa: F401

        await fixtures.StudyPackSecurity.asyncSetUp(self)
        self.chunk = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO chunks VALUES(?,?,?,?,?)",
                (self.chunk, self.user, self.document, 0, self.quote),
            )
            self.source = c.execute(
                "SELECT source_id FROM document_policy WHERE document_id=?", (self.document,)
            ).fetchone()["source_id"]

    async def wait_started(self, started):
        async with asyncio.timeout(1):
            while not started.is_set():
                await asyncio.sleep(0.005)

    async def assert_health_responsive(self, pending):
        from app.main import app

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await asyncio.wait_for(client.get("/health"), 0.5)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(pending.done(), "SQL must still be blocked while health responds")

    async def test_blocked_study_and_knowledge_sql_leave_health_responsive(self):
        operations = (
            (lambda: study_pack(self.user, self.task, "groq"), "SELECT t.*"),
            (lambda: retrieve(self.user, "Алгебра"), "SELECT id,document_id,ordinal,text"),
            (lambda: index(self.user, self.document), "SELECT ch.id FROM chunks"),
            (lambda: index_chunk(self.user, self.chunk), "SELECT * FROM chunks"),
        )
        original = Connection.execute
        for operation, statement in operations:
            started, release = threading.Event(), threading.Event()

            def execute(
                connection, sql, args=(), *, statement=statement, started=started, release=release
            ):
                if sql.startswith(statement):
                    started.set()
                    if not release.wait(2):
                        raise TimeoutError("Test SQL barrier was not released")
                return original(connection, sql, args)

            with (
                self.subTest(sql=statement),
                patch.dict(
                    os.environ, {"KNOWLY_EMBED_PROVIDER": "ollama", "OLLAMA_EMBED_MODEL": "test"}
                ),
                patch("app.db.Connection.execute", execute),
                patch("app.knowledge.embed", AsyncMock(return_value=[1, 0])),
                patch("app.service.ai.generate", AsyncMock(return_value=self.pack)),
            ):
                pending = asyncio.create_task(operation())
                try:
                    await self.wait_started(started)
                    await self.assert_health_responsive(pending)
                finally:
                    release.set()
                    await pending

    async def test_revocation_during_offloaded_policy_read_rejects_materials(self):
        original = Connection.execute
        cases = [
            (phase, change)
            for phase in ("before_send", "before_save")
            for change in ("origin", "binding", "grant")
        ]
        for phase, change in cases:
            started, release = threading.Event(), threading.Event()
            generated = threading.Event()
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=1 WHERE document_id=?", (self.document,)
                )
                c.execute("UPDATE source_options SET enabled=1 WHERE source_id=?", (self.source,))
                c.execute(
                    "INSERT INTO cloud_grants VALUES(?,?,?,?) ON CONFLICT(user_id,provider,purpose) DO UPDATE SET expires_at=excluded.expires_at",
                    (self.user, "groq", "study", 9999999999),
                )
                c.execute(
                    "INSERT INTO task_lineage VALUES(?,?,?) ON CONFLICT(task_id) DO NOTHING",
                    (self.task, self.user, self.document),
                )

            def execute(
                connection,
                sql,
                args=(),
                *,
                started=started,
                release=release,
                phase=phase,
                generated=generated,
            ):
                if sql == "SELECT * FROM runtime_preferences WHERE user_id=?" and (
                    phase == "before_send" or generated.is_set()
                ):
                    started.set()
                    if not release.wait(2):
                        raise TimeoutError("Test policy barrier was not released")
                return original(connection, sql, args)

            async def generate(*args, generated=generated, **kwargs):
                generated.set()
                return self.pack

            with (
                self.subTest(change=change, phase=phase),
                patch("app.db.Connection.execute", execute),
                patch("app.knowledge.retrieve", AsyncMock(return_value={"items": []})),
                patch("app.service.ai.generate", AsyncMock(side_effect=generate)) as model,
            ):
                pending = asyncio.create_task(
                    study_pack(self.user, self.task, "groq", binding=(self.source, "77"))
                )
                try:
                    await self.wait_started(started)
                    await self.assert_health_responsive(pending)
                    with db(write=True) as c:
                        if change == "origin":
                            c.execute(
                                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?",
                                (self.document,),
                            )
                        elif change == "binding":
                            c.execute(
                                "UPDATE source_options SET enabled=0 WHERE source_id=?",
                                (self.source,),
                            )
                        else:
                            c.execute("DELETE FROM cloud_grants WHERE user_id=?", (self.user,))
                finally:
                    release.set()
                with self.assertRaises(HTTPException) as caught:
                    await pending
                self.assertEqual(caught.exception.status_code, 403)
                self.assertEqual(model.await_count, 0 if phase == "before_send" else 1)
            with db() as c:
                self.assertIsNone(
                    c.execute("SELECT 1 FROM resources WHERE user_id=?", (self.user,)).fetchone()
                )

    async def test_revocation_while_reserving_never_sends_study_or_chunk_text(self):
        cases = (
            ("study", "origin", 403),
            ("study", "binding", 403),
            ("study", "chunk", 409),
            ("embedding", "origin", None),
            ("embedding", "chunk", None),
            ("embedding", "source", None),
        )
        for operation, change, status in cases:
            started, release = threading.Event(), threading.Event()
            sends = []
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=1 WHERE document_id=?", (self.document,)
                )
                c.execute("UPDATE source_options SET enabled=1 WHERE source_id=?", (self.source,))
                c.execute("UPDATE chunks SET text=? WHERE id=?", (self.quote, self.chunk))
                c.execute(
                    "INSERT INTO task_lineage VALUES(?,?,?) ON CONFLICT(task_id) DO NOTHING",
                    (self.task, self.user, self.document),
                )
                c.execute(
                    "INSERT INTO cloud_grants VALUES(?,?,?,?) ON CONFLICT(user_id,provider,purpose) DO UPDATE SET expires_at=excluded.expires_at",
                    (self.user, "gemini", "embedding", 9999999999),
                )

            def reserve(*args, started=started, release=release):
                ident = reserve_call(*args)
                started.set()
                if not release.wait(2):
                    raise TimeoutError("Test reservation barrier was not released")
                return ident

            def respond(request, sends=sends):
                sends.append(request)
                raise AssertionError("Revoked content reached provider")

            chunk = {
                "id": self.chunk,
                "document_id": self.document,
                "ordinal": 0,
                "text": self.quote,
            }
            with (
                self.subTest(operation=operation, change=change),
                patch.dict(
                    os.environ,
                    {
                        "GROQ_API_KEY": "test-key",
                        "GROQ_MODEL": "test-model",
                        "KNOWLY_EMBED_PROVIDER": "gemini",
                        "KNOWLY_GEMINI_ENABLED": "1",
                        "GEMINI_API_KEY": "test-key",
                        "GEMINI_EMBED_MODEL": "test-model",
                    },
                ),
                patch("app.ai.reserve_call", side_effect=reserve),
                patch("app.service.ai", AI(httpx.MockTransport(respond))),
                patch("app.knowledge.retrieve", AsyncMock(return_value={"items": [chunk]})),
                patch(
                    "app.knowledge.http_client",
                    lambda: http_client(transport=httpx.MockTransport(respond)),
                ),
            ):
                pending = asyncio.create_task(
                    study_pack(self.user, self.task, "groq", binding=(self.source, "77"))
                    if operation == "study"
                    else index_chunk(self.user, self.chunk)
                )
                try:
                    await self.wait_started(started)
                    await self.assert_health_responsive(pending)
                    with db(write=True) as c:
                        if change == "origin":
                            c.execute(
                                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?",
                                (self.document,),
                            )
                        elif change == "chunk":
                            c.execute("UPDATE chunks SET text='Changed' WHERE id=?", (self.chunk,))
                        else:
                            c.execute(
                                "UPDATE source_options SET enabled=0 WHERE source_id=?",
                                (self.source,),
                            )
                finally:
                    release.set()
                if status is None:
                    self.assertEqual(await pending, {"status": "discarded"})
                else:
                    with self.assertRaises(HTTPException) as caught:
                        await pending
                    self.assertEqual(caught.exception.status_code, status)
                self.assertEqual(sends, [])
            with db() as c:
                rows = c.execute(
                    "SELECT status FROM ai_usage WHERE user_id=?", (self.user,)
                ).fetchall()
                self.assertTrue(rows)
                self.assertTrue(all(row["status"] == "failed" for row in rows))

    async def test_local_embedding_rechecks_chunk_after_waiting_for_model_slot(self):
        client_class = httpx.AsyncClient
        for change in ("origin", "chunk", "source"):
            gate = asyncio.Semaphore(0)
            sends = []
            with db(write=True) as c:
                c.execute(
                    "UPDATE document_policy SET ai_allowed=1 WHERE document_id=?", (self.document,)
                )
                c.execute("UPDATE source_options SET enabled=1 WHERE source_id=?", (self.source,))
                c.execute("UPDATE chunks SET text=? WHERE id=?", (self.quote, self.chunk))

            def respond(request, sends=sends):
                sends.append(request)
                raise AssertionError("Revoked content reached local model")

            def client(*args, respond=respond, **kwargs):
                kwargs["transport"] = httpx.MockTransport(respond)
                return client_class(*args, **kwargs)

            with (
                self.subTest(change=change),
                patch.dict(
                    os.environ, {"KNOWLY_EMBED_PROVIDER": "ollama", "OLLAMA_EMBED_MODEL": "test"}
                ),
                patch("app.local_ai._slots", gate),
                patch("app.local_ai.httpx.AsyncClient", client),
            ):
                pending = asyncio.create_task(index_chunk(self.user, self.chunk))
                try:
                    async with asyncio.timeout(1):
                        while not gate._waiters:
                            await asyncio.sleep(0.005)
                    with db(write=True) as c:
                        if change == "origin":
                            c.execute(
                                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?",
                                (self.document,),
                            )
                        elif change == "chunk":
                            c.execute("UPDATE chunks SET text='Changed' WHERE id=?", (self.chunk,))
                        else:
                            c.execute(
                                "UPDATE source_options SET enabled=0 WHERE source_id=?",
                                (self.source,),
                            )
                finally:
                    gate.release()
                self.assertEqual(await pending, {"status": "discarded"})
                self.assertEqual(sends, [])

    async def test_task_title_retrieval_rechecks_origin_after_embedding_reservation(self):
        started, release = threading.Event(), threading.Event()
        sends = []
        with db(write=True) as c:
            c.execute(
                "INSERT INTO task_lineage VALUES(?,?,?)", (self.task, self.user, self.document)
            )
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?)",
                (self.user, "gemini", "embedding", 9999999999),
            )

        def reserve(*args):
            ident = reserve_call(*args)
            started.set()
            if not release.wait(2):
                raise TimeoutError("Test retrieval reservation barrier was not released")
            return ident

        def respond(request):
            sends.append(request)
            raise AssertionError("Revoked task title reached embedding provider")

        with (
            patch.dict(
                os.environ,
                {
                    "KNOWLY_EMBED_PROVIDER": "gemini",
                    "KNOWLY_GEMINI_ENABLED": "1",
                    "GEMINI_API_KEY": "test-key",
                    "GEMINI_EMBED_MODEL": "test-model",
                },
            ),
            patch("app.ai.reserve_call", side_effect=reserve),
            patch("app.service.ai.generate", AsyncMock()) as model,
            patch(
                "app.knowledge.http_client",
                lambda: http_client(transport=httpx.MockTransport(respond)),
            ),
        ):
            pending = asyncio.create_task(study_pack(self.user, self.task, "groq"))
            try:
                await self.wait_started(started)
                await self.assert_health_responsive(pending)
                with db(write=True) as c:
                    c.execute(
                        "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?",
                        (self.document,),
                    )
            finally:
                release.set()
            with self.assertRaises(HTTPException) as caught:
                await pending
            self.assertEqual(caught.exception.status_code, 403)
            model.assert_not_called()
            self.assertEqual(sends, [])
        with db() as c:
            row = c.execute("SELECT status FROM ai_usage WHERE user_id=?", (self.user,)).fetchone()
            self.assertEqual(row["status"], "failed")
