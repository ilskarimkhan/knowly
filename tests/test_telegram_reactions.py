"""Tests for Telegram message reactions and chat actions."""

import unittest
from unittest.mock import AsyncMock, patch

import httpx


class TestTelegramReactions(unittest.IsolatedAsyncioTestCase):
    async def test_send_telegram_reaction_success(self):
        from app.connectors import send_telegram_reaction

        source = {"platform": "telegram", "id": "src-1", "user_id": "usr-1"}
        credentials = {"bot_token": "123456:TEST_TOKEN"}
        channel = "1001"
        message_id = "133"

        captured = {}

        class DummyClient:
            async def post(self, url, **kwargs):
                captured["url"] = url
                captured["json"] = kwargs.get("json")
                return httpx.Response(200, json={"ok": True, "result": True})

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc_val, exc_tb):
                pass

        with (
            patch("app.connectors.http_client", return_value=DummyClient()),
            patch("app.connectors.preflight", AsyncMock()),
        ):
            res = await send_telegram_reaction(source, credentials, channel, message_id, emoji="✍️")

        self.assertEqual(res["status"], "reacted")
        self.assertEqual(res["emoji"], "✍️")
        self.assertIn("setMessageReaction", captured["url"])
        self.assertEqual(captured["json"]["chat_id"], channel)
        self.assertEqual(captured["json"]["message_id"], 133)
        self.assertEqual(captured["json"]["reaction"], [{"type": "emoji", "emoji": "✍️"}])

    async def test_send_telegram_reaction_unsupported_platform(self):
        from app.connectors import send_telegram_reaction

        source = {"platform": "whatsapp", "id": "src-2", "user_id": "usr-1"}
        credentials = {"access_token": "wa_token"}

        res = await send_telegram_reaction(source, credentials, "1001", "133")
        self.assertEqual(res["status"], "unsupported")

    async def test_send_telegram_chat_action_success(self):
        from app.connectors import send_telegram_chat_action

        source = {"platform": "telegram", "id": "src-1", "user_id": "usr-1"}
        credentials = {"bot_token": "123456:TEST_TOKEN"}
        channel = "1001"

        captured = {}

        class DummyClient:
            async def post(self, url, **kwargs):
                captured["url"] = url
                captured["json"] = kwargs.get("json")
                return httpx.Response(200, json={"ok": True, "result": True})

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc_val, exc_tb):
                pass

        with (
            patch("app.connectors.http_client", return_value=DummyClient()),
            patch("app.connectors.preflight", AsyncMock()),
        ):
            res = await send_telegram_chat_action(
                source, credentials, channel, action="upload_document"
            )

        self.assertEqual(res["status"], "action_sent")
        self.assertEqual(res["action"], "upload_document")
        self.assertIn("sendChatAction", captured["url"])
        self.assertEqual(captured["json"]["action"], "upload_document")
