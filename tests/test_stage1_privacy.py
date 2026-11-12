"""Lifecycle regressions for F01/F02/F12; no real provider or messenger calls."""

import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.agent import apply_proposal, chat
from app.db import db
from app.models import AgentReply, Chat, Extraction, Task
from app.provenance import add_origins, allowed, document_origin, origins_for
from app.service import add_task, extract_message
from app.worker import dispatch
from tests import test_agent_security_regressions as fixtures


class Stage1Privacy(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.user, self.other = str(uuid4()), str(uuid4())
        self.environment = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.folder.name + "/db",
                "DATABASE_URL": getattr(self, "postgres_url", ""),
                "KNOWLY_NODE_ROLE": "server" if getattr(self, "postgres_url", "") else "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_AUTH_MODE": "local",
            },
            clear=True,
        )
        self.environment.start()
        with db(write=True) as c:
            for user in (self.user, self.other):
                c.execute(
                    "INSERT INTO users VALUES(?,?)",
                    (user, hashlib.sha256(user.encode()).hexdigest()),
                )
        self.quote = "Алгебра: решить упражнения 1–5 к 2030-01-01, 30 минут."
        self.document = self.make_document(self.user)

    asyncTearDown = fixtures.AgentSecurity.asyncTearDown
    make_document = fixtures.AgentSecurity.make_document

    async def test_changed_history_is_rejected_before_provider_send(self):
        from app.ai import check_pre_wire_guards
        from app.blocking import run

        with patch("app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Earlier"))):
            await chat(self.user, Chat(text="Earlier", request_id="history-original"))

        async def change_before_send(*args, **kwargs):
            with db(write=True) as c:
                c.execute(
                    "UPDATE conversation_turns SET request_text='Changed' WHERE user_id=?",
                    (self.user,),
                )
            await run(check_pre_wire_guards)
            return AgentReply(reply="Should never be sent")

        with patch("app.agent.ai.generate", side_effect=change_before_send):
            with self.assertRaises(HTTPException) as caught:
                await chat(self.user, Chat(text="Continue", request_id="history-changed"))
        self.assertEqual(caught.exception.status_code, 409)
        with db(read_only=True) as c:
            self.assertIsNone(
                c.execute(
                    "SELECT id FROM conversations WHERE user_id=? AND request_id=?",
                    (self.user, "history-changed"),
                ).fetchone()
            )

    async def test_chat_defers_duplicate_search_and_records_only_stage_timings(self):
        reply = AgentReply(
            reply="Ready",
            actions=[
                {
                    "tool": "create_task",
                    "task": {
                        "title": "Example task",
                        "duration_minutes": 30,
                        "deadline": "2030-01-01T18:00:00Z",
                    },
                }
            ],
        )
        with (
            patch("app.agent.ai.generate", AsyncMock(return_value=reply)),
            patch(
                "app.duplicates.suggestions", side_effect=AssertionError("eager duplicate search")
            ),
            self.assertLogs("knowly.performance", level="INFO") as records,
        ):
            result = await chat(self.user, Chat(text="private question", request_id="perf-1"))
        self.assertIsNotNone(result["proposal_id"])
        self.assertTrue(any("stage=context" in line for line in records.output))
        self.assertTrue(any("stage=provider_and_guard" in line for line in records.output))
        self.assertTrue(any("stage=save" in line for line in records.output))
        self.assertNotIn("private question", " ".join(records.output))
        self.assertNotIn(self.user, " ".join(records.output))

    async def test_chat_context_io_does_not_block_event_loop(self):
        import asyncio
        import threading

        entered, release = threading.Event(), threading.Event()

        def slow_tasks(*args):
            entered.set()
            release.wait(2)
            return []

        with (
            patch("app.agent.tasks_for", side_effect=slow_tasks),
            patch("app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Ready"))),
        ):
            task = asyncio.create_task(
                chat(self.user, Chat(text="Hello", request_id="offload-test"))
            )
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 1))
                self.assertFalse(task.done())
            finally:
                release.set()
            self.assertEqual((await task)["reply"], "Ready")

    async def followup(self, document=None, request="followup"):
        with patch(
            "app.agent.ai.generate", AsyncMock(return_value=AgentReply(reply="Private material"))
        ):
            await chat(
                self.user, Chat(text="Read", request_id=str(uuid4())), document or self.document
            )
        reply = AgentReply(
            reply="Review",
            actions=[
                {
                    "tool": "create_task",
                    "task": {
                        "title": "Private derived marker",
                        "duration_minutes": 30,
                        "deadline": "2030-01-01T18:00:00Z",
                    },
                }
            ],
        )
        with patch("app.agent.ai.generate", AsyncMock(return_value=reply)):
            return await chat(
                self.user, Chat(text="Create from our discussion", request_id=request)
            )

    def revoke(self, document=None):
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=? AND user_id=?",
                (document or self.document, self.user),
            )

    def message(self):
        ident = str(uuid4())
        with db(write=True) as c:
            source = c.execute(
                "SELECT source_id FROM document_policy WHERE document_id=?", (self.document,)
            ).fetchone()["source_id"]
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (ident, self.user, source, ident, self.quote),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (ident, self.user, "77", ident, "2026-10-26T10:00:00Z", "source"),
            )
            add_origins(c, self.user, "message", ident, [document_origin(self.document, "source")])
        return ident

    async def test_followup_task_revoke_blocks_fresh_chat_and_study(self):
        proposal = await self.followup()
        task = apply_proposal(self.user, proposal["proposal_id"])["task_ids"][0]
        with db() as c:
            self.assertIn(document_origin(self.document), origins_for(c, self.user, "task", task))
        self.revoke()
        model = AsyncMock(return_value=AgentReply(reply="Clean"))
        with patch("app.agent.ai.generate", model):
            await chat(self.user, Chat(text="What next?", request_id="fresh"))
        payload = model.await_args.args[4]
        self.assertNotIn("Private derived marker", json.dumps(payload))
        from app.service import study_pack

        with patch("app.service.ai.generate", model), self.assertRaises(HTTPException) as caught:
            await study_pack(self.user, task, "groq")
        self.assertEqual(caught.exception.status_code, 403)
        self.assertEqual(model.await_count, 1)

    async def test_two_document_origins_survive_followup_and_deletion(self):
        second = self.make_document(self.user)
        await self.followup(request="first")
        proposal = await self.followup(second, "second")
        task = apply_proposal(self.user, proposal["proposal_id"])["task_ids"][0]
        with db(write=True) as c:
            refs = origins_for(c, self.user, "task", task)
            self.assertTrue({self.document, second} <= {o["id"] for o in refs})
            c.execute("DELETE FROM documents WHERE id=? AND user_id=?", (second, self.user))
            self.assertFalse(allowed(c, self.user, refs))

    async def test_legacy_applied_followup_recovers_document_origins(self):
        proposal = await self.followup()
        task = apply_proposal(self.user, proposal["proposal_id"])["task_ids"][0]
        with db(write=True) as c:
            c.execute(
                "DELETE FROM artifact_origins WHERE user_id=? AND artifact_id=?", (self.user, task)
            )
            self.assertIn(document_origin(self.document), origins_for(c, self.user, "task", task))
        self.revoke()
        with db() as c:
            self.assertFalse(allowed(c, self.user, origins_for(c, self.user, "task", task)))

    async def test_revoke_before_attachment_extraction_sends_nothing(self):
        message = self.message()
        self.revoke()
        model = AsyncMock()
        with patch("app.service.ai.generate", model):
            self.assertEqual(await extract_message(self.user, message), {"status": "discarded"})
        model.assert_not_awaited()

    async def test_revoke_during_attachment_extraction_saves_no_task(self):
        message = self.message()

        async def revoke(*args, **kwargs):
            self.revoke()
            return Extraction(
                tasks=[
                    {
                        "title": "Algebra",
                        "duration_minutes": 30,
                        "deadline": "2030-01-01T18:00:00Z",
                        "confidence": 0.9,
                        "evidence": self.quote,
                    }
                ]
            )

        with patch("app.service.ai.generate", side_effect=revoke):
            self.assertEqual(await extract_message(self.user, message), {"status": "discarded"})
        with db() as c:
            self.assertIsNone(
                c.execute(
                    "SELECT 1 FROM tasks WHERE user_id=? AND message_id=?", (self.user, message)
                ).fetchone()
            )

    async def test_source_task_carries_message_and_document_after_confirmation(self):
        message = self.message()
        result = Extraction(
            tasks=[
                {
                    "title": "Algebra",
                    "duration_minutes": 30,
                    "deadline": "2030-01-01T18:00:00Z",
                    "confidence": 0.9,
                    "evidence": self.quote,
                }
            ]
        )
        with patch("app.service.ai.generate", AsyncMock(return_value=result)):
            task = (await extract_message(self.user, message))["task_id"]
        self.revoke()
        with db() as c:
            self.assertFalse(allowed(c, self.user, origins_for(c, self.user, "task", task)))

    async def test_queued_model_reply_is_not_sent_after_revoke(self):
        proposal = await self.followup()
        self.revoke()
        with db() as c:
            source = c.execute(
                "SELECT source_id FROM document_policy WHERE document_id=?", (self.document,)
            ).fetchone()["source_id"]
        payload = {
            "source_id": source,
            "channel_id": "77",
            "text": "Private reply",
            "ai_response": True,
            "context_origins": proposal["context_origins"],
        }
        send = AsyncMock()
        with patch("app.connectors.send_reply", send):
            result = await dispatch(
                {
                    "id": str(uuid4()),
                    "kind": "reply",
                    "user_id": self.user,
                    "payload": json.dumps(payload),
                    "dedupe_key": "reply:test",
                }
            )
        self.assertEqual(result, {"status": "discarded"})
        send.assert_not_awaited()

    async def test_legacy_model_delivery_fails_closed(self):
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            result = await dispatch(
                {
                    "id": str(uuid4()),
                    "kind": "reply",
                    "user_id": self.user,
                    "payload": '{"text":"legacy private content"}',
                    "dedupe_key": "reply:old-message",
                }
            )
        self.assertEqual(result, {"status": "discarded"})
        send.assert_not_awaited()

    async def test_manual_task_allowed_but_unknown_legacy_origin_denied(self):
        with db(write=True) as c:
            task = add_task(
                c,
                self.user,
                Task(title="Manual", duration_minutes=30, deadline="2030-01-01T18:00:00Z"),
            )
            self.assertTrue(allowed(c, self.user, origins_for(c, self.user, "task", task)))
            c.execute(
                "DELETE FROM artifact_origins WHERE user_id=? AND artifact_id=?", (self.user, task)
            )
            self.assertFalse(allowed(c, self.user, origins_for(c, self.user, "task", task)))

    async def test_missing_document_policy_is_denied(self):
        with db(write=True) as c:
            c.execute("DELETE FROM document_policy WHERE document_id=?", (self.document,))
            self.assertFalse(allowed(c, self.user, [document_origin(self.document)]))

    async def test_legacy_proposal_without_verifiable_origins_cannot_mutate(self):
        from app.db import revision

        with db(write=True) as c:
            task = add_task(
                c,
                self.user,
                Task(title="Keep", duration_minutes=30, deadline="2030-01-01T18:00:00Z"),
            )
            proposal = str(uuid4())
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (
                    proposal,
                    self.user,
                    revision(c, self.user),
                    json.dumps(
                        {
                            "context_documents": [],
                            "actions": [
                                {"tool": "resize_task", "task_id": task, "duration_minutes": 90}
                            ],
                        }
                    ),
                    "pending",
                ),
            )
        with self.assertRaises(HTTPException) as caught:
            apply_proposal(self.user, proposal)
        self.assertEqual(caught.exception.status_code, 403)
        with db() as c:
            self.assertEqual(
                c.execute("SELECT minutes FROM tasks WHERE id=?", (task,)).fetchone()["minutes"], 30
            )

    async def test_recreated_id_does_not_reauthorize_deleted_content(self):
        from app.sync import apply_data

        with db(write=True) as c:
            apply_data(c, self.user, "document", self.document, {}, True)
            c.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (self.document, self.user, "new.txt", "txt", "{}", "New contents"),
            )
            c.execute(
                "INSERT INTO document_policy(user_id,document_id,ai_allowed) VALUES(?,?,1)",
                (self.user, self.document),
            )
            self.assertFalse(allowed(c, self.user, [document_origin(self.document)]))
        fresh = self.make_document(self.user)
        with db() as c:
            self.assertTrue(allowed(c, self.user, [document_origin(fresh)]))

    async def test_oversized_sync_origin_set_rejected_without_writes(self):
        from app.provenance import apply_origins

        envelope = {
            "version": 1,
            "policy_revision": 0,
            "origins": [
                {"kind": "document", "id": str(uuid4()), "scope": "source", "allowed": True}
                for _ in range(257)
            ],
        }
        with db(write=True) as c:
            before = c.execute(
                "SELECT count(*) AS n FROM artifact_origins WHERE user_id=?", (self.user,)
            ).fetchone()["n"]
            with self.assertRaises(HTTPException):
                apply_origins(c, self.user, "task", str(uuid4()), envelope)
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM artifact_origins WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                before,
            )


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class Stage1PrivacyPostgreSQL(Stage1Privacy):
    @classmethod
    def setUpClass(cls):
        from tests import test_postgres

        cls.postgres_url = os.environ["KNOWLY_TEST_POSTGRES"]
        test_postgres.PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests import test_postgres

        test_postgres.PostgreSQL.tearDownClass()
