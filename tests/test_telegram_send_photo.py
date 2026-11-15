"""Tests for sending photos and infographics to Telegram via Bot API."""

import json
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException


class TestTelegramSendPhoto(unittest.IsolatedAsyncioTestCase):
    async def test_send_telegram_photo_success(self):
        from app.connectors import send_telegram_photo

        source = {"platform": "telegram", "id": "src-1", "user_id": "usr-1"}
        credentials = {"bot_token": "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"}
        channel = "1001"
        photo_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100

        captured = {}

        class DummyStream:
            status_code = 200
            headers = {"content-type": "application/json"}

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc_val, exc_tb):
                pass

            async def aiter_bytes(self, chunk_size=None):
                yield json.dumps({"ok": True, "result": {"message_id": 8888}}).encode()

        class DummyClient:
            def stream(self, method, url, **kwargs):
                captured["method"] = method
                captured["url"] = url
                captured["kwargs"] = kwargs
                return DummyStream()

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc_val, exc_tb):
                pass

        with (
            patch("app.connectors.http_client", return_value=DummyClient()),
            patch("app.connectors.preflight", AsyncMock()),
        ):
            res = await send_telegram_photo(
                source,
                credentials,
                channel,
                photo_bytes,
                caption="Инфографика: Закон Кулона",
                reply_markup={"inline_keyboard": [[{"text": "Тест", "callback_data": "k:test"}]]},
            )

        self.assertEqual(res["status"], "sent")
        self.assertEqual(res["message_id"], 8888)
        self.assertEqual(captured["method"], "POST")
        self.assertIn("/sendPhoto", captured["url"])
        self.assertEqual(captured["kwargs"]["data"]["chat_id"], "1001")
        self.assertEqual(captured["kwargs"]["data"]["caption"], "Инфографика: Закон Кулона")
        self.assertIn("reply_markup", captured["kwargs"]["data"])
        self.assertIn("photo", captured["kwargs"]["files"])

    async def test_send_telegram_photo_invalid_platform(self):
        from app.connectors import send_telegram_photo

        source = {"platform": "whatsapp", "id": "src-2", "user_id": "usr-1"}
        with self.assertRaises(HTTPException) as ctx:
            await send_telegram_photo(source, {}, "1001", b"data")
        self.assertEqual(ctx.exception.status_code, 422)

    async def test_send_telegram_photo_oversized(self):
        from app.connectors import send_telegram_photo

        source = {"platform": "telegram", "id": "src-1", "user_id": "usr-1"}
        with self.assertRaises(HTTPException) as ctx:
            await send_telegram_photo(source, {}, "1001", b"x" * (11 * 1024 * 1024))
        self.assertEqual(ctx.exception.status_code, 422)
