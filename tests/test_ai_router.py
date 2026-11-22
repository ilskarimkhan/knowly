import asyncio
import json
import unittest
from unittest.mock import patch

import httpx
from pydantic import BaseModel

from app.ai_router import FreeAIRouter


class SampleSchema(BaseModel):
    summary: str
    items: list[str]


class TestAIRouter(unittest.TestCase):
    def test_get_providers_order(self):
        with patch.dict(
            "os.environ",
            {
                "GEMINI_API_KEY": "gem-key",
                "GROQ_API_KEY": "groq-key",
                "CEREBRAS_API_KEY": "cerebras-key",
                "OPENROUTER_API_KEY": "openrouter-key",
            },
            clear=True,
        ):
            router = FreeAIRouter()
            providers = router.get_providers()
            names = [p["name"] for p in providers]
            self.assertEqual(
                names,
                [
                    "Google AI Studio",
                    "Groq",
                    "Groq (Fast Fallback)",
                    "Cerebras",
                    "Cerebras (Qwen Fallback)",
                    "OpenRouter",
                ],
            )

    def test_fallback_on_429(self):
        async def run_test():
            def handler(request: httpx.Request) -> httpx.Response:
                url_str = str(request.url)
                if "generativelanguage.googleapis.com" in url_str:
                    return httpx.Response(429, text="Rate limit exceeded")
                if "api.groq.com" in url_str:
                    data = {"choices": [{"message": {"content": "Ответ от Groq после 429"}}]}
                    return httpx.Response(200, json=data)
                return httpx.Response(500, text="Unexpected")

            transport = httpx.MockTransport(handler)
            with patch.dict(
                "os.environ",
                {"GEMINI_API_KEY": "gem-key", "GROQ_API_KEY": "groq-key"},
                clear=True,
            ):
                router = FreeAIRouter(transport=transport)
                res = await router.chat_or_code("Тестовый запрос")
                self.assertEqual(res, "Ответ от Groq после 429")

        asyncio.run(run_test())

    def test_chat_structured_fallback(self):
        async def run_test():
            def handler(request: httpx.Request) -> httpx.Response:
                url_str = str(request.url)
                if "generativelanguage.googleapis.com" in url_str:
                    return httpx.Response(503, text="Service Unavailable")
                if "api.groq.com" in url_str:
                    data = {
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {"summary": "План готов", "items": ["Шаг 1", "Шаг 2"]}
                                    )
                                }
                            }
                        ]
                    }
                    return httpx.Response(200, json=data)
                return httpx.Response(500, text="Unexpected")

            transport = httpx.MockTransport(handler)
            with patch.dict(
                "os.environ",
                {"GEMINI_API_KEY": "gem-key", "GROQ_API_KEY": "groq-key"},
                clear=True,
            ):
                router = FreeAIRouter(transport=transport)
                obj = await router.chat_structured(SampleSchema, "Сделай план")
                self.assertEqual(obj.summary, "План готов")
                self.assertEqual(obj.items, ["Шаг 1", "Шаг 2"])

        asyncio.run(run_test())

    def test_text_to_speech_mock(self):
        async def run_test():
            router = FreeAIRouter()
            with patch("edge_tts.Communicate") as mock_comm:
                instance = mock_comm.return_value

                async def fake_save(path):
                    with open(path, "wb") as f:
                        f.write(b"FAKE_MP3_DATA")

                instance.save = fake_save
                audio = await router.text_to_speech("Привет!")
                self.assertEqual(audio, b"FAKE_MP3_DATA")

        asyncio.run(run_test())


if __name__ == "__main__":
    unittest.main()
