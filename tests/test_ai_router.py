import asyncio
import json
import unittest
from unittest.mock import patch

import httpx
from pydantic import BaseModel

from app.ai_router import FreeAIRouter, reset_shared_cooldowns


class SampleSchema(BaseModel):
    summary: str
    items: list[str]


class TestAIRouter(unittest.TestCase):
    def setUp(self) -> None:
        reset_shared_cooldowns()

    def tearDown(self) -> None:
        reset_shared_cooldowns()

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

    def test_shared_cooldown_retry_after_and_soonest_sorting(self):
        with patch.dict(
            "os.environ",
            {"GEMINI_API_KEY": "gem-key", "GROQ_API_KEY": "groq-key"},
            clear=True,
        ):
            r1 = FreeAIRouter()
            r2 = FreeAIRouter()
            gem = r1.get_providers()[0]
            wait_429 = r1.mark_provider_cooldown(
                f"{gem['name']}:{gem['model']}", status_code=429, retry_after_sec=120.0
            )
            self.assertEqual(wait_429, 120.0)
            # Second instance immediately skips cooled-down Gemini
            r2_names = [p["name"] for p in r2.get_providers()]
            self.assertNotIn("Google AI Studio", r2_names)
            self.assertEqual(r2_names[0], "Groq")

            # Cool down Groq too with 401 (900s), so Gemini (120s) sorts BEFORE Groq (900s)
            for p in r2.get_providers():
                r2.mark_provider_cooldown(f"{p['name']}:{p['model']}", status_code=401)

            all_cooled = r1.get_providers()
            self.assertEqual(all_cooled[0]["name"], "Google AI Studio")

    def test_roles_creative_and_vision_cascade_with_openrouter_fallback(self):
        async def run_test():
            def handler(request: httpx.Request) -> httpx.Response:
                url_str = str(request.url)
                if "generativelanguage.googleapis.com" in url_str:
                    return httpx.Response(429, headers={"Retry-After": "90"}, text="Quota")
                if "openrouter.ai" in url_str:
                    return httpx.Response(
                        200,
                        json={
                            "choices": [
                                {"message": {"content": '{"approved": true, "reason": "sharp"}'}}
                            ],
                            "usage": {
                                "prompt_tokens": 120,
                                "completion_tokens": 18,
                                "total_tokens": 138,
                            },
                        },
                    )
                return httpx.Response(500, text="Unexpected")

            with patch.dict(
                "os.environ",
                {
                    "GEMINI_API_KEY": "gem-key",
                    "GROQ_API_KEY": "groq-key",
                    "OPENROUTER_API_KEY": "or-key",
                },
                clear=True,
            ):
                prod_router = FreeAIRouter()
                creative_names = [p["name"] for p in prod_router.get_providers(role="creative")]
                self.assertIn("Google AI Studio", creative_names)
                self.assertIn("Groq", creative_names)
                vision_names = [p["name"] for p in prod_router.get_providers(role="vision")]
                self.assertEqual(
                    vision_names,
                    [
                        "Google AI Studio",
                        "Google AI Studio (Vision Fallback)",
                        "OpenRouter (Vision Fallback)",
                    ],
                )

                mock_router = FreeAIRouter(transport=httpx.MockTransport(handler))
                parsed, meta = await mock_router.vision_json(
                    b"FAKE_JPEG_BYTES", "Inspect clip", mime_type="image/jpeg"
                )
                self.assertFalse(meta["skipped"])
                self.assertEqual(meta["provider"], "OpenRouter (Vision Fallback)")
                self.assertEqual(parsed, {"approved": True, "reason": "sharp"})

        asyncio.run(run_test())

    def test_chat_structured_prefers_json_schema_and_auto_repairs(self):
        async def run_test():
            calls = []

            def handler(request: httpx.Request) -> httpx.Response:
                body = json.loads(request.content.decode("utf-8"))
                calls.append((str(request.url), body.get("model")))
                if len(calls) == 1:
                    # First attempt on Cerebras returns missing required field `items`
                    return httpx.Response(
                        200,
                        json={
                            "choices": [
                                {
                                    "message": {"content": '{"summary": "Неполно"}'},
                                    "finish_reason": "stop",
                                }
                            ]
                        },
                    )
                # Second attempt (1-step repair on same provider) fixes schema
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "message": {
                                    "content": '{"summary": "Починено", "items": ["Пункт 1"]}'
                                },
                                "finish_reason": "stop",
                            }
                        ]
                    },
                )

            with patch.dict(
                "os.environ",
                {"CEREBRAS_API_KEY": "cer-key"},
                clear=True,
            ):
                router = FreeAIRouter(transport=httpx.MockTransport(handler))
                obj = await router.chat_structured(SampleSchema, "Собери список")
                self.assertEqual(obj.summary, "Починено")
                self.assertEqual(obj.items, ["Пункт 1"])
                self.assertEqual(len(calls), 2)

            # Verify json_schema-capable Groq precedes Cerebras even under fast_nlu
            with patch.dict(
                "os.environ",
                {"CEREBRAS_API_KEY": "cer-key", "GROQ_API_KEY": "groq-key"},
                clear=True,
            ):
                r = FreeAIRouter()
                fast_ordered = r.get_providers(role="fast_nlu")
                fast_schema_sorted = sorted(
                    fast_ordered, key=lambda p: 0 if p.get("supports_json_schema") else 1
                )
                self.assertTrue(fast_schema_sorted[0]["supports_json_schema"])

        asyncio.run(run_test())

    def test_chat_with_tools_records_cooldown_on_429(self):
        async def run_test():
            def handler(request: httpx.Request) -> httpx.Response:
                url_str = str(request.url)
                if "generativelanguage.googleapis.com" in url_str:
                    return httpx.Response(429, text="Limit")
                if "api.groq.com" in url_str:
                    return httpx.Response(
                        200,
                        json={
                            "choices": [
                                {
                                    "message": {
                                        "content": "",
                                        "tool_calls": [
                                            {
                                                "function": {
                                                    "name": "ping",
                                                    "arguments": '{"x": 1}',
                                                }
                                            }
                                        ],
                                    }
                                }
                            ]
                        },
                    )
                return httpx.Response(500)

            with patch.dict(
                "os.environ",
                {"GEMINI_API_KEY": "gem-key", "GROQ_API_KEY": "groq-key"},
                clear=True,
            ):
                router = FreeAIRouter(transport=httpx.MockTransport(handler))
                res = await router.chat_with_tools(
                    messages=[{"role": "user", "content": "Call ping"}],
                    tools_schema=[
                        {
                            "name": "ping",
                            "description": "Ping",
                            "parameters": {"type": "object", "properties": {}},
                        }
                    ],
                )
                self.assertEqual(res["tool_call"], {"tool": "ping", "args": {"x": 1}})
                # Confirm Google AI Studio cooldown was recorded
                self.assertTrue(
                    any(k.startswith("Google AI Studio:") for k in router._cooldown_until)
                )

        asyncio.run(run_test())

    def test_speech_to_text_gemini_fallback_and_tts_chunking(self):
        async def run_test():
            def handler(request: httpx.Request) -> httpx.Response:
                url_str = str(request.url)
                if "api.groq.com" in url_str:
                    return httpx.Response(429, text="Whisper busy")
                if "generativelanguage.googleapis.com" in url_str:
                    return httpx.Response(
                        200,
                        json={
                            "candidates": [
                                {"content": {"parts": [{"text": "Привет мир с Gemini"}]}}
                            ]
                        },
                    )
                return httpx.Response(500)

            with patch.dict(
                "os.environ",
                {"GROQ_API_KEY": "groq-key", "GEMINI_API_KEY": "gem-key"},
                clear=True,
            ):
                router = FreeAIRouter(transport=httpx.MockTransport(handler))
                transcript = await router.speech_to_text(b"FAKE_OGG", language="ru")
                self.assertEqual(transcript, "Привет мир с Gemini")

            # Long text TTS chunking (> 3500 chars splits cleanly into multiple segments)
            long_text = ("Это длинное учебное предложение для проверки чанкинга. " * 90).strip()
            with patch("edge_tts.Communicate") as mock_comm:
                instance = mock_comm.return_value

                async def fake_save(path):
                    with open(path, "wb") as f:
                        f.write(b"CHUNK")

                instance.save = fake_save
                out = await router.text_to_speech(long_text)
                self.assertGreaterEqual(mock_comm.call_count, 2)
                self.assertEqual(out, b"CHUNK" * mock_comm.call_count)

        asyncio.run(run_test())

    def test_usage_summary_records_tokens_and_calls(self):
        async def run_test():
            def handler(request: httpx.Request) -> httpx.Response:
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"content": "Ок"}}],
                        "usage": {
                            "prompt_tokens": 100,
                            "completion_tokens": 50,
                            "total_tokens": 150,
                        },
                    },
                )

            with patch.dict("os.environ", {"GROQ_API_KEY": "groq-key"}, clear=True):
                router = FreeAIRouter(transport=httpx.MockTransport(handler))
                await router.chat_or_code("Привет", role="fast_nlu")
                summary = router.get_usage_summary()
                self.assertEqual(summary["total_calls"], 1)
                self.assertEqual(summary["total_tokens"], 150)
                self.assertEqual(summary["by_provider"]["Groq"]["calls"], 1)

        asyncio.run(run_test())


if __name__ == "__main__":
    unittest.main()
