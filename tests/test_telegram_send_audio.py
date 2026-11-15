"""Tests for sending MP3 audio lessons and voice briefings to Telegram."""

import json
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException


class TestTelegramSendAudio(unittest.IsolatedAsyncioTestCase):
    async def test_send_telegram_audio_success(self):
        from app.connectors import send_telegram_audio

        source = {"platform": "telegram", "id": "src-1", "user_id": "usr-1"}
        credentials = {"bot_token": "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"}
        channel = "1001"
        audio_bytes = b"ID3" + b"\x00" * 200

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
            res = await send_telegram_audio(
                source,
                credentials,
                channel,
                audio_bytes,
                filename="lesson.mp3",
                title="Тестовый урок",
                performer="Knowly AI",
                caption="🎧 Аудио-урок",
            )
            self.assertEqual(res["status"], "sent")
            self.assertEqual(res["message_id"], 9999)
            self.assertEqual(captured["method"], "POST")
            self.assertIn("/sendAudio", captured["url"])
            self.assertEqual(captured["kwargs"]["data"]["title"], "Тестовый урок")
            self.assertEqual(captured["kwargs"]["data"]["performer"], "Knowly AI")

    async def test_send_telegram_audio_rejects_non_telegram(self):
        from app.connectors import send_telegram_audio

        source = {"platform": "whatsapp", "id": "src-1", "user_id": "usr-1"}
        with self.assertRaises(HTTPException) as cm:
            await send_telegram_audio(source, {}, "1001", b"ID3")
        self.assertEqual(cm.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
