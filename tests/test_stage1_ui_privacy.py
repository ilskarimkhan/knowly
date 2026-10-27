"""Draft screen provenance survives rendering, async edits and durable delivery."""

import json
import os
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from cryptography.fernet import Fernet

from app.agent import chat
from app.db import db
from app.models import AgentReply, Chat, Task
from app.security import encrypt
from app.service import add_task
from app.telegram_navigation import open_screen
from app.telegram_ui import act, legacy_draft_reply, process, proposal_buttons
from app.worker import dispatch
from tests import test_agent_security_regressions as fixtures


class Stage1UIDelivery(unittest.IsolatedAsyncioTestCase):
    make_document = fixtures.AgentSecurity.make_document
    asyncTearDown = fixtures.AgentSecurity.asyncTearDown

    async def asyncSetUp(self):
        await fixtures.AgentSecurity.asyncSetUp(self)
        os.environ["KNOWLY_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
        with db(write=True) as c:
            source = c.execute(
                "SELECT source_id FROM document_policy WHERE document_id=?", (self.document,)
            ).fetchone()["source_id"]
            self.source = dict(c.execute("SELECT * FROM sources WHERE id=?", (source,)).fetchone())
            c.execute(
                "INSERT INTO source_secrets VALUES(?,?,?)",
                (source, self.user, encrypt(json.dumps({"bot_token": "synthetic"}))),
            )
        response = AgentReply(
            reply="Review private draft",
            actions=[
                {
                    "tool": "create_task",
                    "task": {
                        "title": "PRIVATE_DRAFT_MARKER",
                        "duration_minutes": 30,
                        "deadline": "2030-01-01T18:00:00Z",
                    },
                    "evidence": self.quote,
                }
            ],
        )
        with patch("app.agent.ai.generate", AsyncMock(return_value=response)):
            result = await chat(self.user, Chat(text="Read", request_id="draft"), self.document)
        self.proposal = result["proposal_id"]
        self.payload = {
            "source_id": source,
            "channel_id": "77",
            "action": "e:0:" + self.proposal,
        }

    def revoke(self):
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=? AND user_id=?",
                (self.document, self.user),
            )

    def queued(self):
        with db() as c:
            return dict(c.execute("SELECT * FROM jobs WHERE kind='reply'").fetchone())

    async def test_queued_draft_rechecks_origins_after_revoke(self):
        self.assertEqual(process(self.user, self.payload, str(uuid4())), {"status": "reply_queued"})
        job = self.queued()
        payload = json.loads(job["payload"])
        self.assertTrue(payload["ai_response"])
        self.assertIn(self.document, {origin["id"] for origin in payload["context_origins"]})
        self.assertIn("PRIVATE_DRAFT_MARKER", payload["text"])
        self.revoke()
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            self.assertEqual(await dispatch(job), {"status": "discarded"})
        send.assert_not_awaited()

    async def test_revoke_between_render_and_enqueue_discards_private_draft(self):
        def render_then_revoke(*args, **kwargs):
            result = act(*args, **kwargs)
            self.revoke()
            return result

        with patch("app.telegram_ui.act", side_effect=render_then_revoke):
            self.assertEqual(
                process(self.user, self.payload, str(uuid4())), {"status": "discarded"}
            )
        with db() as c:
            self.assertIsNone(c.execute("SELECT 1 FROM jobs WHERE kind='reply'").fetchone())

    async def test_fast_screen_rechecks_after_binding_await(self):
        def bind_then_revoke(*args):
            self.revoke()
            return True

        with (
            patch("app.telegram_navigation.allowed", side_effect=bind_then_revoke),
            patch("app.connectors.edit_telegram_message", AsyncMock()) as edit,
        ):
            result = await open_screen(
                self.source, {"bot_token": "synthetic"}, "77", 1, self.payload["action"]
            )
        self.assertEqual(result, {"status": "discarded"})
        edit.assert_not_awaited()

    async def test_authorized_fast_draft_is_delivered(self):
        with patch(
            "app.connectors.edit_telegram_message", AsyncMock(return_value={"status": "updated"})
        ) as edit:
            result = await open_screen(
                self.source, {"bot_token": "synthetic"}, "77", 1, self.payload["action"]
            )
        self.assertEqual(result, {"status": "updated"})
        self.assertIn("PRIVATE_DRAFT_MARKER", edit.await_args.args[4])

    async def test_detectable_legacy_draft_is_not_delivered(self):
        payload = {
            "source_id": self.source["id"],
            "channel_id": "77",
            "text": "PRIVATE_LEGACY_DRAFT",
            "reply_markup": proposal_buttons(self.proposal),
        }
        self.assertTrue(legacy_draft_reply(payload))
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            result = await dispatch(
                {
                    "kind": "reply",
                    "user_id": self.user,
                    "payload": json.dumps(payload),
                    "dedupe_key": "ui-reply:legacy-draft",
                }
            )
        self.assertEqual(result, {"status": "discarded"})
        send.assert_not_awaited()

    async def test_ordinary_task_list_stays_available_after_document_revoke(self):
        with db(write=True) as c:
            add_task(
                c,
                self.user,
                Task(
                    title="Manual list task", duration_minutes=30, deadline="2030-01-01T18:00:00Z"
                ),
            )
        self.revoke()
        payload = {**self.payload, "action": "tasks"}
        self.assertEqual(process(self.user, payload, str(uuid4())), {"status": "reply_queued"})
        job = self.queued()
        self.assertFalse(legacy_draft_reply(json.loads(job["payload"])))
        with patch("app.connectors.send_reply", AsyncMock(return_value={"status": "sent"})) as send:
            result = await dispatch(job)
        self.assertEqual(result, {"status": "sent"})
        self.assertIn("Manual list task", send.await_args.args[3])
