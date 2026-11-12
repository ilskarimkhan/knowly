"""Search only authorized, recent bot-source text from a private agent chat."""

import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app import worker
from app.db import db
from app.models import Message
from app.service import ingest_message
from app.telegram_source_search import intent
from tests import test_connector_regressions as fixture


class TelegramSourceSearch(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = fixture.ConnectorRegressions.asyncTearDown
    source = fixture.ConnectorRegressions.source
    telegram = fixture.ConnectorRegressions.telegram

    async def asyncSetUp(self):
        await fixture.ConnectorRegressions.asyncSetUp(self)
        os.environ["KNOWLY_TELEGRAM_TYPING"] = "0"
        self.bot, _ = await self.source("telegram", ["77", "-456"])
        with db(write=True) as c:
            c.execute(
                "UPDATE source_options SET agent_channels=? WHERE source_id=?",
                (json.dumps(["77"]), self.bot),
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (self.user, "cloud", "adult", "KZ"),
            )

    def insert(self, text, *, channel="-456", mode="source", age=0):
        ident = str(uuid4())
        event = str(uuid4())
        timestamp = (datetime.now(timezone.utc) - timedelta(hours=age)).isoformat()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)", (ident, self.user, self.bot, event, text)
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (ident, self.user, channel, event, timestamp, mode),
            )
        return ident

    async def query(self, text="Найди в источниках алгебра"):
        result = ingest_message(
            self.bot, Message(event_id=str(uuid4()), channel_id="77", text=text), self.user
        )
        job = worker.claim("work")
        self.assertEqual(job["kind"], "chat")
        with patch("app.agent.chat", AsyncMock()) as agent:
            outcome = await worker.dispatch(job)
            agent.assert_not_awaited()
        self.assertEqual(outcome["status"], "reply_queued")
        self.assertTrue(worker.complete(job, outcome))
        reply = worker.claim("fast")
        self.assertEqual(reply["kind"], "reply")
        return result, reply, json.loads(reply["payload"])

    async def test_search_and_delivery_never_call_ai_and_hide_forbidden_messages(self):
        self.insert("Алгебра: решить задачи 1–5 к пятнице.")
        self.insert("Алгебра из недоступной группы", channel="-999")
        self.insert("Алгебра из личного сеанса", mode="personal")
        self.insert("Алгебра устаревшая", age=25)
        self.insert("Алгебра " + "x" * 901)
        _, reply, payload = await self.query()
        self.assertIn("решить задачи 1–5", payload["text"])
        for secret in ("недоступной", "личного", "устаревшая", "x" * 100):
            self.assertNotIn(secret, payload["text"])
        with patch("app.connectors.send_reply", AsyncMock(return_value={"status": "sent"})) as send:
            self.assertEqual((await worker.dispatch(reply))["status"], "sent")
            send.assert_awaited_once()
        self.assertTrue(worker.complete(reply, {"status": "sent"}))
        with db() as c:
            saved = c.execute("SELECT payload FROM jobs WHERE id=?", (reply["id"],)).fetchone()
        self.assertEqual(json.loads(saved["payload"]), {})

    async def test_changed_source_or_revoked_chat_blocks_delivery(self):
        message = self.insert("Алгебра: работа к пятнице.")
        _, reply, _ = await self.query()
        with db(write=True) as c:
            c.execute(
                "UPDATE messages SET text=? WHERE id=?", ("Алгебра: работа к среде.", message)
            )
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            self.assertEqual((await worker.dispatch(reply))["status"], "discarded")
            send.assert_not_awaited()
        self.assertTrue(worker.complete(reply, {"status": "discarded"}))
        _, second, _ = await self.query("/sources алгебра")
        with db(write=True) as c:
            c.execute("UPDATE sources SET channels=? WHERE id=?", (json.dumps(["77"]), self.bot))
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            self.assertEqual((await worker.dispatch(second))["status"], "discarded")
            send.assert_not_awaited()

    async def test_request_edit_blocks_queued_delivery(self):
        self.insert("Алгебра: работа к пятнице.")
        request, reply, _ = await self.query()
        with db(write=True) as c:
            c.execute(
                "UPDATE messages SET text=? WHERE id=?",
                ("Найди в источниках физика", request["id"]),
            )
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            self.assertEqual((await worker.dispatch(reply))["status"], "discarded")
            send.assert_not_awaited()

    async def test_forbidden_highest_scoring_messages_do_not_hide_allowed(self):
        allowed = self.insert("Математика: алгебра, задачи к среде.")
        for _ in range(4):
            self.insert("Алгебра математика источник недоступен.", channel="-999")
        _, _, payload = await self.query("Найди в источниках алгебра математика")
        self.assertIn("задачи к среде", payload["text"])
        self.assertNotIn("источник недоступен", payload["text"])
        self.assertIn(allowed, json.dumps(payload["context_origins"]))

    async def test_superseded_message_is_not_returned(self):
        old = self.insert("Алгебра: срок в пятницу.")
        new = self.insert("Работа отменена.")
        with db(write=True) as c:
            external = c.execute(
                "SELECT external_id FROM message_details WHERE message_id=?", (old,)
            ).fetchone()["external_id"]
            c.execute(
                "UPDATE message_details SET external_id=? WHERE message_id=?", (external, new)
            )
        _, _, payload = await self.query()
        self.assertNotIn("срок в пятницу", payload["text"])
        self.assertIn("не найдено", payload["text"])

    async def test_request_expiry_blocks_delivery(self):
        self.insert("Алгебра: работа к пятнице.")
        request, reply, _ = await self.query()
        expired = (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat()
        with db(write=True) as c:
            c.execute(
                "UPDATE message_details SET occurred_at=? WHERE message_id=?",
                (expired, request["id"]),
            )
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            self.assertEqual((await worker.dispatch(reply))["status"], "discarded")
            send.assert_not_awaited()

    async def test_empty_or_no_matches_reply_with_guidance(self):
        _, reply, payload = await self.query("/sources")
        self.assertIn("Укажите тему", payload["text"])
        self.assertTrue(worker.complete(reply, {"status": "sent"}))
        _, _, payload = await self.query("Найди в источниках биология")
        self.assertIn("не найдено", payload["text"])

    async def test_user_can_restrict_time_and_chat_without_broadening_invalid_filters(self):
        with db(write=True) as c:
            c.execute(
                "UPDATE sources SET channels=? WHERE id=?",
                (json.dumps(["77", "-456", "-789"]), self.bot),
            )
        self.insert("Алгебра подходящая задача", channel="-456")
        self.insert("Алгебра старое сообщение", channel="-456", age=8)
        self.insert("Алгебра другой чат", channel="-789")
        self.insert("Алгебра запретный чат", channel="-999")
        _, reply, payload = await self.query("/sources --hours=6 --chat=-456 алгебра")
        self.assertIn("подходящая задача", payload["text"])
        for text in ("старое сообщение", "другой чат", "запретный чат"):
            self.assertNotIn(text, payload["text"])
        self.assertIn("6 ч", payload["text"])
        self.assertTrue(worker.complete(reply, {"status": "sent"}))
        _, reply, payload = await self.query("/sources --chat=-789 --hours=1 алгебра")
        self.assertIn("другой чат", payload["text"])
        self.assertNotIn("подходящая задача", payload["text"])
        self.assertTrue(worker.complete(reply, {"status": "sent"}))
        for command in (
            "/sources --hours=25 алгебра",
            "/sources --chat=all алгебра",
            "/sources --unknown=1 алгебра",
            "/sources алгебра --chat=-789",
            "/sources --hours=1 --hours=2 алгебра",
        ):
            _, reply, payload = await self.query(command)
            self.assertIn("Неверные фильтры", payload["text"])
            self.assertNotIn("подходящая задача", payload["text"])
            self.assertTrue(worker.complete(reply, {"status": "sent"}))

    async def test_optional_noise_filter_and_delivery_guard(self):
        with db(write=True) as c:
            c.execute(
                "UPDATE sources SET channels=? WHERE id=?",
                (json.dumps(["77", "-456", "-789"]), self.bot),
            )
        duplicate = self.insert("Алгебра: повторить параграф", channel="-456")
        self.insert("Алгебра: повторить параграф", channel="-456")
        self.insert("Алгебра: повторить параграф", channel="-789")
        _, reply, payload = await self.query("/sources --quiet=1 алгебра")
        self.assertEqual(payload["text"].count("Алгебра: повторить параграф"), 2)
        self.assertIn("скрыто коротких ответов и точных повторов: 1", payload["text"])
        with db(write=True) as c:
            c.execute("UPDATE messages SET text=? WHERE id=?", ("изменено", duplicate))
        with patch("app.connectors.send_reply", AsyncMock()) as send:
            self.assertEqual((await worker.dispatch(reply))["status"], "discarded")
            send.assert_not_awaited()
        self.assertTrue(worker.complete(reply, {"status": "discarded"}))
        self.insert("нет")
        _, reply, payload = await self.query("/sources --quiet=1 нет")
        self.assertNotIn("\nнет\n", payload["text"])
        self.assertIn("скрыто коротких ответов и точных повторов: 1", payload["text"])
        self.assertTrue(worker.complete(reply, {"status": "sent"}))
        _, reply, payload = await self.query("/sources нет")
        self.assertIn("\nнет\n", payload["text"])
        self.assertTrue(worker.complete(reply, {"status": "sent"}))
        _, reply, payload = await self.query("/sources --quiet=2 алгебра")
        self.assertIn("Неверные фильтры", payload["text"])
        self.assertTrue(worker.complete(reply, {"status": "sent"}))

    async def test_telegram_webhook_routes_a_private_request_to_source_search(self):
        self.insert("Алгебра: работа к пятнице.")
        with patch("app.agent.chat", AsyncMock()) as agent:
            response = await self.telegram(self.bot, "Найди в источниках алгебра", 901)
            self.assertEqual(response.status_code, 200, response.text)
            job = worker.claim("work")
            self.assertEqual(job["kind"], "chat")
            self.assertEqual((await worker.dispatch(job))["status"], "reply_queued")
            agent.assert_not_awaited()
        reply = worker.claim("fast")
        self.assertIn("работа к пятнице", json.loads(reply["payload"])["text"])

    def test_requires_explicit_source_search_phrase(self):
        self.assertEqual(intent("/sources Алгебра"), "Алгебра")
        self.assertEqual(intent("Найди в источниках алгебра"), "алгебра")
        self.assertIsNone(intent("Найди в интернете алгебра"))
        self.assertIsNone(intent("Что по алгебре?"))
