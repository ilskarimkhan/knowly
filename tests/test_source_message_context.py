"""Tests for source message context, relevance explanation, and proposal creation.

Verifies:
- Limited context in the same permitted chat in chronological order.
- Messages from other chats, expired messages, or other users are excluded.
- Relevance explanation reflects query terms, chat filter, and signal status.
- Revoked sources or tombstoned origins hide message and context (fail-closed).
- Two-account isolation: User B cannot access User A's message or context.
- Stale message revisions are rejected with 409.
- Manual proposal creation from opened message requires exact quote and no AI calls.
"""

import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.db import db
from tests import test_source_message_qa as fixtures


class SourceMessageContextTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.SourceMessageQATests.asyncSetUp
    asyncTearDown = fixtures.SourceMessageQATests.asyncTearDown
    source = fixtures.SourceMessageQATests.source
    insert = fixtures.SourceMessageQATests.insert

    async def preview(self, ident=None, query=None, hours=24, chat_id=None, init=None):
        payload = {
            "init_data": init or self.init,
            "message_id": ident or self.message,
            "hours": hours,
        }
        if query:
            payload["query"] = query
        if chat_id:
            payload["chat_id"] = chat_id
        return await self.client.post(self.base + "/source-message", json=payload)

    def insert_with_external(
        self, text, channel_id="-456", external_id=None, date=None, user=None, bot=None
    ):
        ident = str(uuid4())
        ext = external_id or str(uuid4())
        u = user or self.user
        b = bot or self.bot
        with db(write=True) as c:
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (ident, u, b, str(uuid4()), text),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (
                    ident,
                    u,
                    channel_id,
                    ext,
                    (date or datetime.now(timezone.utc)).isoformat(),
                    "source",
                ),
            )
        return ident

    async def test_same_chat_context_chronological(self):
        with db(write=True) as c:
            c.execute("DELETE FROM messages WHERE id=?", (self.message,))
        now = datetime.now(timezone.utc)
        t1 = now - timedelta(minutes=15)
        t2 = now - timedelta(minutes=10)
        t3 = now - timedelta(minutes=5)

        m1 = self.insert_with_external(
            "Преподаватель: открываем тему термодинамики.", channel_id="-456", date=t1
        )
        m2 = self.insert_with_external(
            "Домашнее задание: параграф 12, номера 1-5.", channel_id="-456", date=t2
        )
        m3 = self.insert_with_external(
            "Сдавать строго к следующему уроку.", channel_id="-456", date=t3
        )

        # Message in another chat should NOT be in context
        self.insert_with_external("Другой чат: объявление", channel_id="-789", date=t2)

        # Preview m2
        res = await self.preview(ident=m2, hours=24)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.headers["cache-control"], "private, no-store")
        data = res.json()

        self.assertEqual(data["id"], m2)
        self.assertEqual(data["text"], "Домашнее задание: параграф 12, номера 1-5.")
        self.assertTrue(data["review_token"])
        self.assertIn("context", data)

        context = data["context"]
        self.assertEqual(len(context), 2)

        # m1 is before
        self.assertEqual(context[0]["id"], m1)
        self.assertEqual(context[0]["position"], "before")
        self.assertEqual(context[0]["channel_id"], "-456")
        self.assertEqual(context[0]["text"], "Преподаватель: открываем тему термодинамики.")
        self.assertTrue(context[0]["review_token"])

        # m3 is after
        self.assertEqual(context[1]["id"], m3)
        self.assertEqual(context[1]["position"], "after")
        self.assertEqual(context[1]["channel_id"], "-456")
        self.assertEqual(context[1]["text"], "Сдавать строго к следующему уроку.")
        self.assertTrue(context[1]["review_token"])

    def test_context_excludes_messages_outside_period_filter(self):
        now = datetime.now(timezone.utc)
        t_old = now - timedelta(hours=10)
        t_target = now - timedelta(minutes=30)

        old_msg = self.insert_with_external("Старое сообщение 10 часов назад", date=t_old)
        target = self.insert_with_external("Новое сообщение", date=t_target)

        # Fetch with hours=6: old_msg must NOT be included in context
        import asyncio

        res = asyncio.run(self.preview(ident=target, hours=6))
        self.assertEqual(res.status_code, 200)
        data = res.json()
        context_ids = [c["id"] for c in data["context"]]
        self.assertNotIn(old_msg, context_ids)

    async def test_relevance_explanation_with_query_and_signal(self):
        now = datetime.now(timezone.utc)
        target = self.insert_with_external(
            "Учитель: решить задачи по алгебре и геометрии.", date=now - timedelta(minutes=5)
        )

        res = await self.preview(ident=target, query="алгебре геометрии", hours=12, chat_id="-456")
        self.assertEqual(res.status_code, 200)
        data = res.json()

        relevance = data["relevance_explanation"]
        self.assertIn("алгебре", relevance["matched_terms"])
        self.assertIn("геометрии", relevance["matched_terms"])
        self.assertIn("Найдено по поисковому совпадению", relevance["summary"])
        self.assertIn("-456", relevance["summary"])
        self.assertEqual(relevance["signal"], "Обычный сигнал")

        # Preserved filters
        self.assertEqual(data["filters"]["query"], "алгебре геометрии")
        self.assertEqual(data["filters"]["hours"], 12)
        self.assertEqual(data["filters"]["chat_id"], "-456")

        # Test low signal message
        short_msg = self.insert_with_external("ок", date=now - timedelta(minutes=2))
        res_short = await self.preview(ident=short_msg, hours=24)
        self.assertEqual(res_short.status_code, 200)
        self.assertEqual(
            res_short.json()["relevance_explanation"]["signal"],
            "Низкий сигнал (короткий ответ или повтор)",
        )

    async def test_revoked_source_hides_message_and_context(self):
        now = datetime.now(timezone.utc)
        self.insert_with_external("Контекст до", date=now - timedelta(minutes=10))
        target = self.insert_with_external("Целевое задание", date=now - timedelta(minutes=5))

        # 1. Revoking source options blocks access to message and context
        with db(write=True) as c:
            c.execute("UPDATE source_options SET enabled=0 WHERE source_id=?", (self.bot,))

        res_blocked = await self.preview(ident=target)
        self.assertEqual(res_blocked.status_code, 403)

        # Restore source
        with db(write=True) as c:
            c.execute("UPDATE source_options SET enabled=1 WHERE source_id=?", (self.bot,))

        # 2. Tombstone on target message blocks target message
        with db(write=True) as c:
            c.execute(
                "INSERT INTO origin_tombstones VALUES(?,?,?)",
                (self.user, "message", target),
            )

        res_tomb = await self.preview(ident=target)
        self.assertEqual(res_tomb.status_code, 403)

        # 3. Tombstone on context message: target loads, but tombstoned context message is excluded
        target2 = self.insert_with_external("Второе задание", date=now - timedelta(minutes=2))
        res_context_tomb = await self.preview(ident=target2)
        self.assertEqual(res_context_tomb.status_code, 200)
        # target (which is tombstoned) must NOT appear in target2's context
        context_ids = [c["id"] for c in res_context_tomb.json()["context"]]
        self.assertNotIn(target, context_ids)

    async def test_two_account_isolation(self):
        import hashlib

        import httpx

        from app.main import app

        other_user = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (other_user, hashlib.sha256(other_user.encode()).hexdigest()),
            )
            c.execute(
                "INSERT INTO runtime_preferences VALUES(?,?,?,?)",
                (other_user, "cloud", "adult", "KZ"),
            )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("test-" + other_user, 12345)),
            base_url="http://test",
            headers={"Authorization": "Bearer " + other_user},
        ) as other_client:
            res = await other_client.post(
                "/api/sources",
                json={"platform": "telegram", "allowed_channels": ["77", "-888"]},
            )
            self.assertEqual(res.status_code, 201, res.text)
            other_bot = res.json()["id"]
            other_creds = {"bot_token": "999:other-token", "webhook_secret": "s" * 32}
            await other_client.put(f"/api/sources/{other_bot}/credentials", json=other_creds)

            with db(write=True) as c:
                c.execute(
                    "UPDATE source_options SET agent_channels=? WHERE source_id=?",
                    (json.dumps(["77"]), other_bot),
                )

            other_init = fixtures.signed(other_creds["bot_token"])

            # Insert message for User 1
            m1 = self.insert_with_external("Сообщение первого пользователя")

            # 1. Other user trying to access m1 on other_bot -> 404 (not found under other_bot)
            res404 = await other_client.post(
                f"/mini/{other_bot}/source-message",
                json={"init_data": other_init, "message_id": m1},
            )
            self.assertEqual(res404.status_code, 404)

            # 2. Other user trying to access m1 on user 1's bot -> 401 or 403 (unauthorized)
            res_bad = await other_client.post(
                f"/mini/{self.bot}/source-message",
                json={"init_data": other_init, "message_id": m1},
            )
            self.assertIn(res_bad.status_code, (401, 403))

    async def test_stale_message_revision_rejected(self):
        now = datetime.now(timezone.utc)
        ext_id = "tg_msg_100"
        m_old = self.insert_with_external(
            "Исходный текст задания", external_id=ext_id, date=now - timedelta(minutes=10)
        )

        # Simulate Telegram message edit: same external_id, newer occurred_at
        m_new = self.insert_with_external(
            "Отредактированный текст задания", external_id=ext_id, date=now - timedelta(minutes=2)
        )

        # Previewing m_old must be rejected with 409 (newer revision exists)
        res_old = await self.preview(ident=m_old)
        self.assertEqual(res_old.status_code, 409)
        self.assertIn("newer revision", res_old.json()["detail"])

        # Previewing m_new succeeds
        res_new = await self.preview(ident=m_new)
        self.assertEqual(res_new.status_code, 200)

    async def test_manual_proposal_from_opened_message(self):
        now = datetime.now(timezone.utc)
        target = self.insert_with_external(
            "Преподаватель: подготовить доклад по физике до понедельника.",
            date=now - timedelta(minutes=5),
        )

        preview_res = await self.preview(ident=target)
        self.assertEqual(preview_res.status_code, 200)
        token = preview_res.json()["review_token"]

        # Create proposal manually with exact quote
        proposal_body = {
            "init_data": self.init,
            "message_id": target,
            "review_token": token,
            "request_id": str(uuid4()),
            "title": "Доклад по физике",
            "quote": "подготовить доклад по физике до понедельника",
            "confirms_rights": True,
        }

        with patch("app.source_message_qa.ai.generate", AsyncMock()) as model:
            created = await self.client.post(
                self.base + "/source-message/proposal", json=proposal_body
            )
            self.assertEqual(created.status_code, 200)
            self.assertEqual(created.headers["cache-control"], "private, no-store")
            data = created.json()
            self.assertFalse(data["reused"])
            self.assertEqual(data["status"], "pending")
            # Model was NEVER invoked
            model.assert_not_awaited()

        # Stale token rejection: if text changes, proposal creation fails with 409
        bad_body = {**proposal_body, "request_id": str(uuid4()), "review_token": "f" * 64}
        bad_res = await self.client.post(self.base + "/source-message/proposal", json=bad_body)
        self.assertEqual(bad_res.status_code, 409)
