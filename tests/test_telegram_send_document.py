"""Tests for sending document files to Telegram via Bot API."""

import json
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException


class TestTelegramSendDocument(unittest.IsolatedAsyncioTestCase):
    async def test_send_telegram_document_success(self):
        from app.connectors import send_telegram_document

        source = {"platform": "telegram", "id": "src-1", "user_id": "usr-1"}
        credentials = {"bot_token": "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"}
        channel = "1001"
        file_bytes = b"# Konspekt: Zakon Kulona\nF = k * q1 * q2 / r^2"
        filename = "Zakon_Kulona.md"

        captured = {}

        class DummyStream:
            status_code = 200
            headers = {"content-type": "application/json"}

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc_val, exc_tb):
                pass

            async def aiter_bytes(self, chunk_size=None):
                yield json.dumps({"ok": True, "result": {"message_id": 9999}}).encode()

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
            res = await send_telegram_document(
                source,
                credentials,
                channel,
                file_bytes,
                filename,
                caption="Конспект по физике",
                reply_markup={"inline_keyboard": [[{"text": "Тест", "callback_data": "k:test"}]]},
            )

        self.assertEqual(res["status"], "sent")
        self.assertEqual(res["message_id"], 9999)
        self.assertIn("sendDocument", captured["url"])
        self.assertEqual(captured["kwargs"]["data"]["chat_id"], channel)
        self.assertEqual(captured["kwargs"]["data"]["caption"], "Конспект по физике")
        self.assertIn("inline_keyboard", captured["kwargs"]["data"]["reply_markup"])
        self.assertIn("document", captured["kwargs"]["files"])
        self.assertEqual(captured["kwargs"]["files"]["document"][0], filename)
        self.assertEqual(captured["kwargs"]["files"]["document"][1], file_bytes)

    async def test_send_telegram_document_rejects_non_telegram(self):
        from app.connectors import send_telegram_document

        source = {"platform": "whatsapp", "user_id": "usr-1", "id": "src-2"}
        with self.assertRaises(HTTPException) as ctx:
            await send_telegram_document(source, {}, "1001", b"data", "test.txt")
        self.assertEqual(ctx.exception.status_code, 422)

    async def test_send_telegram_document_rejects_invalid_bytes(self):
        from app.connectors import send_telegram_document

        source = {"platform": "telegram", "user_id": "usr-1", "id": "src-1"}
        with self.assertRaises(HTTPException) as ctx:
            await send_telegram_document(source, {}, "1001", "not-bytes", "test.txt")
        self.assertEqual(ctx.exception.status_code, 422)

    async def test_send_telegram_document_handles_telegram_error(self):
        from app.connectors import send_telegram_document

        source = {"platform": "telegram", "user_id": "usr-1", "id": "src-1"}
        credentials = {"bot_token": "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"}

        class FailingStream:
            status_code = 400
            headers = {"content-type": "application/json"}

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc_val, exc_tb):
                pass

            async def aiter_bytes(self, chunk_size=None):
                yield b'{"ok": false, "description": "Bad Request: chat not found"}'

        class FailingClient:
            def stream(self, method, url, **kwargs):
                return FailingStream()

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc_val, exc_tb):
                pass

        with (
            patch("app.connectors.http_client", return_value=FailingClient()),
            patch("app.connectors.preflight", AsyncMock()),
        ):
            with self.assertRaises(HTTPException) as ctx:
                await send_telegram_document(
                    source, credentials, "1001", b"data", "doc.txt"
                )
            self.assertEqual(ctx.exception.status_code, 502)
