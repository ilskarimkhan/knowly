"""Document controls preserve source binding and policy through the AI await."""

import json
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.agent import apply_proposal
from app.db import db
from app.models import AgentReply
from app.telegram_documents import context, continuation_markup, run, token
from tests import test_stage1_privacy as fixture


class TelegramDocumentFlow(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.Stage1Privacy.asyncSetUp
    asyncTearDown = fixture.Stage1Privacy.asyncTearDown
    make_document = fixture.Stage1Privacy.make_document

    async def assert_process_continuation(self, action):
        from app.telegram_ui import process

        with db(write=True) as c:
            c.execute(
                "UPDATE documents SET text=? WHERE id=?",
                (self.quote + "\n" + "Материал.\n" * 1000, self.document),
            )
        result = await self.extract()
        proposal = result["reply_markup"]["inline_keyboard"][0][0]["callback_data"][4:]
        process(
            self.user,
            {"source_id": self.source(), "channel_id": "77", "action": action + ":" + proposal},
            str(uuid4()),
        )
        with db() as c:
            row = c.execute(
                "SELECT payload FROM jobs WHERE user_id=? AND kind='reply'", (self.user,)
            ).fetchone()
        controls = json.loads(row["payload"])["reply_markup"]["inline_keyboard"]
        self.assertTrue(
            any(
                item["callback_data"].startswith("k:n:" + self.document)
                for line in controls
                for item in line
            )
        )

    async def test_apply_process_preserves_continue_button(self):
        await self.assert_process_continuation("a")

    async def test_cancel_process_preserves_continue_button(self):
        await self.assert_process_continuation("c")

    def source(self):
        with db() as c:
            return c.execute(
                "SELECT source_id FROM document_policy WHERE document_id=?", (self.document,)
            ).fetchone()["source_id"]

    def response(self):
        return AgentReply(
            reply="Проверить",
            actions=[
                {
                    "tool": "create_task",
                    "task": {
                        "title": "Алгебра",
                        "duration_minutes": 30,
                        "deadline": "2030-01-01T18:00:00Z",
                    },
                    "evidence": self.quote,
                }
            ],
        )

    async def extract(self):
        with (
            patch("app.continuation_agent.choose_provider", return_value="ollama"),
            patch("app.continuation_agent.ai.generate", AsyncMock(return_value=self.response())),
        ):
            return await run(self.user, self.source(), "77", self.document, "first")

    async def test_first_part_pending_then_apply_exposes_next_without_message(self):
        with db(write=True) as c:
            c.execute(
                "UPDATE documents SET text=? WHERE id=?",
                (self.quote + "\n" + "Учебный материал.\n" * 600, self.document),
            )
        result = await self.extract()
        self.assertIn("Источник", result["text"])
        self.assertNotIn("/apply ", result["text"])
        self.assertLessEqual(len(result["text"]), 3900)
        controls = [
            button["callback_data"]
            for row in result["reply_markup"]["inline_keyboard"]
            for button in row
        ]
        self.assertFalse(any(value.startswith("k:n:") for value in controls))
        self.assertEqual(len(controls), 2)
        self.assertTrue(any(value.startswith("k:c:") for value in controls))
        proposal = next(value[4:] for value in controls if value.startswith("k:a:"))
        with db() as c:
            old_token = token(c, self.user, self.document)
        apply_proposal(self.user, proposal)
        with db() as c:
            markup = continuation_markup(c, self.user, proposal, {"inline_keyboard": []})
            self.assertNotEqual(token(c, self.user, self.document), old_token)
        value = markup["inline_keyboard"][-1][0]["callback_data"]
        self.assertTrue(value.startswith("k:n:" + self.document + ":"))
        self.assertLessEqual(len(value.encode()), 64)
        self.assertEqual(
            result["context_origins"], [{"kind": "document", "id": self.document, "scope": "agent"}]
        )

    async def test_invented_fields_in_contradiction_to_quote_require_review(self):
        self.quote = "Алгебра. Срок и длительность преподаватель не указал."
        with db(write=True) as c:
            c.execute("UPDATE documents SET text=? WHERE id=?", (self.quote, self.document))
        result = await self.extract()
        controls = [
            button["callback_data"]
            for row in result["reply_markup"]["inline_keyboard"]
            for button in row
        ]
        self.assertFalse(any(value.startswith("k:a:") for value in controls))
        with db() as c:
            proposal = c.execute(
                "SELECT id FROM proposals WHERE user_id=?", (self.user,)
            ).fetchone()["id"]
        with self.assertRaises(HTTPException) as error:
            apply_proposal(self.user, proposal)
        self.assertEqual(error.exception.status_code, 422)

    async def test_short_document_chat_does_not_accept_invented_fields(self):
        from app.agent import chat
        from app.models import Chat

        self.quote = "Алгебра. Срок и длительность преподаватель не указал."
        with db(write=True) as c:
            c.execute("UPDATE documents SET text=? WHERE id=?", (self.quote, self.document))
        with patch("app.agent.ai.generate", AsyncMock(return_value=self.response())):
            result = await chat(
                self.user, Chat(text="Извлеки задания", request_id=str(uuid4())), self.document
            )
        self.assertEqual(result["actions"][0]["uncertain_fields"], ["deadline", "duration_minutes"])
        self.assertIsNone(result["actions"][0]["task"]["deadline"])
        self.assertIsNone(result["actions"][0]["task"]["duration_minutes"])
        with self.assertRaises(HTTPException) as error:
            apply_proposal(self.user, result["proposal_id"])
        self.assertEqual(error.exception.status_code, 422)

    async def test_disabled_source_and_revoked_document_never_call_model(self):
        source = self.source()
        for mode in ("disabled", "revoked"):
            with db(write=True) as c:
                c.execute(
                    "UPDATE source_options SET enabled=? WHERE source_id=?",
                    (int(mode != "disabled"), source),
                )
                c.execute(
                    "UPDATE document_policy SET ai_allowed=? WHERE document_id=?",
                    (int(mode != "revoked"), self.document),
                )
            model = AsyncMock()
            with (
                patch("app.telegram_documents.extract_next", model),
                self.assertRaises(HTTPException),
            ):
                await run(self.user, source, "77", self.document, mode)
            model.assert_not_awaited()

    async def test_foreign_document_and_wrong_own_bot_are_rejected(self):
        source = self.source()
        other_document = self.make_document(self.other)
        own_other = self.make_document(self.user)
        for document in (other_document, own_other):
            with (
                patch("app.telegram_documents.extract_next", AsyncMock()) as model,
                self.assertRaises(HTTPException),
            ):
                await run(self.user, source, "77", document, str(uuid4()))
            model.assert_not_awaited()
        with db() as c:
            with self.assertRaises(HTTPException):
                context(c, self.user, source, "wrong", self.document)

    async def test_unbind_during_inference_prevents_rendered_reply(self):
        source = self.source()

        async def unbind(*args, **kwargs):
            with db(write=True) as c:
                c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (source,))
            return {"status": "completed", "actions": [], "reply": "private"}

        with (
            patch("app.telegram_documents.extract_next", side_effect=unbind),
            self.assertRaises(HTTPException),
        ):
            await run(self.user, source, "77", self.document, "unbind")

    async def test_failure_is_not_formatted_as_success(self):
        with (
            patch("app.telegram_documents.extract_next", side_effect=HTTPException(503, "offline")),
            self.assertRaises(HTTPException) as caught,
        ):
            await run(self.user, self.source(), "77", self.document, "failure")
        self.assertEqual(caught.exception.status_code, 503)

    async def test_needs_review_reuses_pending_proposal_and_no_next_button(self):
        first = await self.extract()
        with patch("app.continuation_agent.ai.generate", AsyncMock()) as model:
            result = await run(self.user, self.source(), "77", self.document, "other-click")
        model.assert_not_awaited()
        self.assertEqual(result["reply_markup"], first["reply_markup"])

    async def test_cancel_after_revoke_does_not_expose_continuation(self):
        from app.api_core import cancel_proposal

        result = await self.extract()
        proposal = result["reply_markup"]["inline_keyboard"][0][0]["callback_data"][4:]
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (self.document,)
            )
        await cancel_proposal(proposal, user=self.user)
        with db() as c:
            original = {"inline_keyboard": []}
            self.assertEqual(continuation_markup(c, self.user, proposal, original), original)

    async def test_legacy_proposal_markup_unchanged(self):
        with db(write=True) as c:
            proposal = str(uuid4())
            c.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,?)",
                (proposal, self.user, 0, json.dumps({"actions": []}), "cancelled"),
            )
            markup = {"inline_keyboard": []}
            self.assertEqual(continuation_markup(c, self.user, proposal, markup), markup)

    async def test_callback_coalesces_duplicate_clicks_and_rejects_stale_token(self):
        from app.telegram_ui import callback_target

        source = {"id": self.source(), "user_id": self.user}
        with db() as c:
            action = f"n:{self.document}:{token(c, self.user, self.document)}"
        one = callback_target(source, {"id": "query1"}, action, "77")
        two = callback_target(source, {"id": "query2"}, action, "77")
        self.assertEqual(one["job_id"], two["job_id"])
        with db(write=True) as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM jobs WHERE user_id=? AND kind='document_next'",
                    (self.user,),
                ).fetchone()["n"],
                1,
            )
            c.execute(
                "UPDATE documents SET text=text||? WHERE id=?", ("New revision", self.document)
            )
        self.assertIsNone(callback_target(source, {"id": "query3"}, action, "77"))

    async def test_callback_rejects_foreign_and_revoked_documents(self):
        from app.telegram_ui import callback_target

        source = {"id": self.source(), "user_id": self.user}
        foreign = self.make_document(self.other)
        with db() as c:
            foreign_action = f"n:{foreign}:{token(c, self.other, foreign)}"
            own_action = f"n:{self.document}:{token(c, self.user, self.document)}"
        self.assertIsNone(callback_target(source, {"id": "foreign"}, foreign_action, "77"))
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (self.document,)
            )
        self.assertIsNone(callback_target(source, {"id": "revoked"}, own_action, "77"))

    async def test_failed_job_retry_is_new_and_charged_to_quota(self):
        from app.telegram_ui import callback_target

        source = {"id": self.source(), "user_id": self.user}
        with db() as c:
            action = f"n:{self.document}:{token(c, self.user, self.document)}"
        first = callback_target(source, {"id": "one"}, action, "77")
        with db(write=True) as c:
            c.execute("UPDATE jobs SET status='failed' WHERE id=?", (first["job_id"],))
        second = callback_target(source, {"id": "retry"}, action, "77")
        self.assertNotEqual(first["job_id"], second["job_id"])
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT used FROM quota_counters WHERE bucket='jobs' AND subject=?",
                    ("user:" + self.user,),
                ).fetchone()["used"],
                2,
            )

    async def test_callback_respects_full_queue(self):
        import os

        from app.telegram_ui import callback_target

        source = {"id": self.source(), "user_id": self.user}
        with db() as c:
            action = f"n:{self.document}:{token(c, self.user, self.document)}"
        first = callback_target(source, {"id": "one"}, action, "77")
        with db(write=True) as c:
            c.execute("UPDATE jobs SET status='failed' WHERE id=?", (first["job_id"],))
        with (
            patch.dict(os.environ, {"KNOWLY_JOBS_PER_DAY": "1"}),
            self.assertRaises(HTTPException) as caught,
        ):
            callback_target(source, {"id": "retry"}, action, "77")
        self.assertEqual(caught.exception.status_code, 429)
