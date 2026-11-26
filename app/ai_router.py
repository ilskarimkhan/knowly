"""Free & Resilient Multi-Provider AI Router with Automatic 429 Fallback.

Supports:
- LLM Cascading: Google AI Studio -> Groq -> Cerebras -> OpenRouter -> Ollama
- Text-to-Speech (TTS): Microsoft Edge Neural Voices (free, zero API key) via edge-tts
- Speech-to-Text (STT): Groq Whisper Large V3 Turbo
- Image Generation: Cloudflare Workers AI (Flux 1 Schnell)
"""

import asyncio
import base64
import json
import logging
import os
from typing import Any, TypeVar

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel

load_dotenv()

_log = logging.getLogger("knowly.ai_router")

T = TypeVar("T", bound=BaseModel)


class FreeAIRouter:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self.transport = transport
        self._cooldown_until: dict[str, float] = {}

    def get_model_for_role(self, role: str = "reasoning_code") -> dict[str, Any] | None:
        """Returns the preferred top provider configuration for the given cognitive role."""
        providers = self.get_providers(role=role)
        return providers[0] if providers else None

    def get_providers(self, role: str | None = None) -> list[dict[str, Any]]:
        """Returns configured providers in fallback order, prioritized by role."""
        providers: list[dict[str, Any]] = []

        # 1. Google AI Studio (OpenAI-compatible endpoint)
        gemini_key = os.getenv("GEMINI_API_KEY")
        if gemini_key:
            primary_gem_model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
            providers.append(
                {
                    "name": "Google AI Studio",
                    "api_key": gemini_key,
                    "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                    "model": primary_gem_model,
                    "supports_json_schema": True,
                    "roles": ("vision", "reasoning_code", "fast_nlu"),
                }
            )
            lite_gem_model = os.getenv("GEMINI_VISION_FALLBACK_MODEL", "gemini-2.5-flash-lite")
            if lite_gem_model and lite_gem_model != primary_gem_model:
                providers.append(
                    {
                        "name": "Google AI Studio (Vision Fallback)",
                        "api_key": gemini_key,
                        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                        "model": lite_gem_model,
                        "supports_json_schema": True,
                        "roles": ("vision", "fast_nlu"),
                    }
                )

        # 2. Groq (Ultra-fast inference & reasoning)
        groq_key = os.getenv("GROQ_API_KEY")
        if groq_key:
            default_model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
            fast_model = os.getenv("GROQ_FAST_MODEL", "qwen/qwen3.8-27b")
            reasoning_model = os.getenv("GROQ_REASONING_MODEL", "openai/gpt-oss-120b")
            chosen_model = (
                fast_model
                if role == "fast_nlu"
                else (reasoning_model if role == "reasoning_code" else default_model)
            )
            providers.append(
                {
                    "name": "Groq",
                    "api_key": groq_key,
                    "base_url": "https://api.groq.com/openai/v1",
                    "model": chosen_model,
                    "supports_json_schema": True,
                    "roles": ("fast_nlu", "reasoning_code"),
                }
            )
            # Resilient fallback within Groq to Qwen 27B if 120B hits rate limit or error
            fallback_model = (
                "qwen/qwen3.8-27b" if chosen_model != "qwen/qwen3.8-27b" else "openai/gpt-oss-20b"
            )
            providers.append(
                {
                    "name": "Groq (Fast Fallback)",
                    "api_key": groq_key,
                    "base_url": "https://api.groq.com/openai/v1",
                    "model": fallback_model,
                    "supports_json_schema": True,
                    "roles": ("reasoning_code", "fast_nlu"),
                }
            )

        # 3. Cerebras (Ultra-fast Cerebras Inference)
        cerebras_key = os.getenv("CEREBRAS_API_KEY")
        if cerebras_key:
            providers.append(
                {
                    "name": "Cerebras",
                    "api_key": cerebras_key,
                    "base_url": "https://api.cerebras.ai/v1",
                    "model": os.getenv("CEREBRAS_MODEL", "gpt-oss-120b"),
                    "supports_json_schema": False,
                    "roles": ("fast_nlu", "reasoning_code"),
                }
            )
            providers.append(
                {
                    "name": "Cerebras (Qwen Fallback)",
                    "api_key": cerebras_key,
                    "base_url": "https://api.cerebras.ai/v1",
                    "model": "qwen-3.8-27b",
                    "supports_json_schema": False,
                    "roles": ("fast_nlu", "reasoning_code"),
                }
            )

        # 4. OpenRouter Free
        openrouter_key = os.getenv("OPENROUTER_API_KEY")
        if openrouter_key:
            providers.append(
                {
                    "name": "OpenRouter",
                    "api_key": openrouter_key,
                    "base_url": "https://openrouter.ai/api/v1",
                    "model": os.getenv("OPENROUTER_MODEL", "inclusionai/ling-3.2-flash:free"),
                    "supports_json_schema": False,
                    "roles": ("reasoning_code", "fast_nlu"),
                }
            )

        # 5. Local Ollama (always fallback if configured or available)
        ollama_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1")
        if os.getenv("KNOWLY_OLLAMA_FALLBACK") == "1":
            providers.append(
                {
                    "name": "Ollama (Local)",
                    "api_key": "ollama",
                    "base_url": ollama_url.rstrip("/"),
                    "model": os.getenv("OLLAMA_MODEL", "llama3.2:latest"),
                    "supports_json_schema": False,
                    "roles": ("fast_nlu", "reasoning_code"),
                }
            )

        if role:
            # Filter providers to only those supporting the requested role
            role_matching = [p for p in providers if role in p.get("roles", ())]
            if role_matching:
                providers = role_matching

        if role == "fast_nlu":
            # Prioritize ultra-low latency hardware (Groq / Cerebras) before Gemini
            priority = {"Groq": 0, "Cerebras": 1, "Google AI Studio": 2}
            providers.sort(key=lambda p: priority.get(p["name"], 99))
        elif role == "vision":
            priority = {"Google AI Studio": 0, "Google AI Studio (Vision Fallback)": 1}
            providers.sort(key=lambda p: priority.get(p["name"], 99))

        import time

        now_m = time.monotonic()
        active = [
            p
            for p in providers
            if self._cooldown_until.get(f"{p['name']}:{p['model']}", 0.0) <= now_m
        ]
        return active if active else providers

    DEFAULT_CHAT_SYSTEM_PROMPT = (
        "Ты полезный учебный ИИ-помощник Knowly для школьников и студентов.\n"
        "ПРАВИЛА ОФОРМЛЕНИЯ В TELEGRAM:\n"
        "1. Активно используй богатое форматирование Telegram:\n"
        "   • **Жирный шрифт** для названий законов, заголовков, определений и акцентов.\n"
        "   • _Курсив_ для физического смысла величин, условий и пояснений (например: _где v = 0 на вершине_).\n"
        "   • Моноширинный шрифт (обратные кавычки `...`) для всех формул и вычислений: `v² = v₀² - 2gh`, `h = v₀² / (2g) ≈ 20,4 м`.\n"
        "   • Итоговый ответ оформляй наглядно: **🎯 Ответ:** `h ≈ 20,4 м`.\n"
        "2. Используй красивые символы Unicode: ², ³, √, ≈, ·, ±, °, ₀, ₁, ₂, ½, Δ, π, α, β.\n"
        "3. Категорически не используй сырой LaTeX-код: никаких \\frac, \\sqrt, \\approx, \\cdot, $, $$, {, }, \\.\n"
        "4. Отвечай на грамотном русском языке без неоправданных англицизмов."
    )

    async def chat_or_code(
        self,
        prompt: str,
        system_prompt: str = DEFAULT_CHAT_SYSTEM_PROMPT,
        temperature: float = 0.4,
        max_tokens: int = 4096,
        role: str | None = None,
        image_b64: str | None = None,
        json_mode: bool = False,
        messages: list[dict[str, Any]] | None = None,
    ) -> str:
        """Sends chat completion with automatic fallback across free providers on 429/5xx."""
        providers = self.get_providers(role=role)
        if not providers:
            raise RuntimeError(
                "Нет доступных AI-провайдеров. Укажите GROQ_API_KEY или GEMINI_API_KEY в .env."
            )

        last_error: Exception | None = None

        for p in providers:
            url = f"{p['base_url'].rstrip('/')}/chat/completions"
            headers = {
                "Authorization": f"Bearer {p['api_key']}",
                "Content-Type": "application/json",
            }

            user_content: Any = prompt
            if image_b64:
                user_content = [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{image_b64}"},
                    },
                ]

            msg_payload: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
            if messages:
                for m in messages:
                    if not isinstance(m, dict):
                        continue
                    m_role = str(m.get("role") or "").strip().lower()
                    m_content = m.get("content")
                    if m_role in ("user", "assistant") and m_content:
                        msg_payload.append({"role": m_role, "content": m_content})
            if not (
                messages
                and isinstance(user_content, str)
                and msg_payload[-1].get("role") == "user"
                and str(msg_payload[-1].get("content") or "").strip() == user_content.strip()
            ):
                msg_payload.append({"role": "user", "content": user_content})

            body: dict[str, Any] = {
                "model": p["model"],
                "messages": msg_payload,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            if json_mode and not image_b64:
                body["response_format"] = {"type": "json_object"}

            try:
                req_timeout = httpx.Timeout(35.0, connect=8.0, read=35.0, write=10.0, pool=8.0)
                async with httpx.AsyncClient(
                    transport=self.transport, timeout=req_timeout
                ) as client:
                    resp = await client.post(url, headers=headers, json=body)

                    if resp.status_code == 400 and json_mode and "response_format" in body:
                        body.pop("response_format", None)
                        resp = await client.post(url, headers=headers, json=body)

                    if resp.status_code == 429:
                        import time

                        self._cooldown_until[f"{p['name']}:{p['model']}"] = time.monotonic() + 45.0
                        _log.warning(
                            "[AI Router 429 RateLimit] Провайдер %s исчерпал лимит (cooldown 45s). Переключение...",
                            p["name"],
                        )
                        last_error = RuntimeError(f"{p['name']} 429 rate limit")
                        continue

                    if resp.status_code >= 500:
                        _log.warning(
                            "[AI Router %d Error] Провайдер %s сбой сервера. Переключение...",
                            resp.status_code,
                            p["name"],
                        )
                        last_error = RuntimeError(f"{p['name']} HTTP {resp.status_code}")
                        continue

                    resp.raise_for_status()
                    data = resp.json()
                    content = data["choices"][0]["message"]["content"]
                    if (
                        content
                        and role not in ("code_only", "vision", "reasoning_code")
                        and not json_mode
                    ):
                        from app.telegram_format import _math

                        content = _math(content)
                    return content or ""

            except (httpx.TimeoutException, httpx.NetworkError, asyncio.TimeoutError) as err:
                _log.warning(
                    "[AI Router Network] Сбой сети или таймаут для %s: %s. Переключение...",
                    p["name"],
                    err,
                )
                last_error = err
                continue
            except Exception as err:
                _log.warning(
                    "[AI Router Error] Ошибка провайдера %s: %s. Переключение...", p["name"], err
                )
                last_error = err
                continue

        raise RuntimeError(
            f"Все AI-провайдеры ({[p['name'] for p in providers]}) недоступны. Последняя ошибка: {last_error}"
        )

    async def chat_plain(
        self,
        prompt: str,
        system_prompt: str = DEFAULT_CHAT_SYSTEM_PROMPT,
        temperature: float = 0.4,
        max_tokens: int = 4096,
        role: str | None = None,
        image_b64: str | None = None,
        json_mode: bool = False,
        messages: list[dict[str, Any]] | None = None,
    ) -> str:
        """Alias for chat_or_code to support plain text completions."""
        return await self.chat_or_code(
            prompt=prompt,
            system_prompt=system_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            role=role,
            image_b64=image_b64,
            json_mode=json_mode,
            messages=messages,
        )

    async def chat_structured(
        self,
        schema: type[T],
        prompt: str,
        system_prompt: str = "Return only valid JSON adhering to the specified schema.",
        temperature: float = 0.1,
        max_tokens: int = 4096,
        role: str | None = None,
    ) -> T:
        """Generates structured Pydantic model with automatic fallback across providers."""
        providers = self.get_providers(role=role)
        if not providers:
            raise RuntimeError(
                "Нет доступных AI-провайдеров. Укажите GROQ_API_KEY или GEMINI_API_KEY в .env."
            )

        json_schema = schema.model_json_schema()
        system_with_schema = (
            f"{system_prompt}\n\nStrict JSON Schema:\n{json.dumps(json_schema, ensure_ascii=False)}"
        )

        last_error: Exception | None = None

        for p in providers:
            url = f"{p['base_url'].rstrip('/')}/chat/completions"
            headers = {
                "Authorization": f"Bearer {p['api_key']}",
                "Content-Type": "application/json",
            }

            body: dict[str, Any] = {
                "model": p["model"],
                "messages": [
                    {"role": "system", "content": system_with_schema},
                    {"role": "user", "content": prompt},
                ],
                "temperature": temperature,
                "max_tokens": max_tokens,
            }

            if p.get("supports_json_schema"):
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": schema.__name__, "schema": json_schema},
                }
            else:
                body["response_format"] = {"type": "json_object"}

            try:
                req_timeout = httpx.Timeout(40.0, connect=8.0, read=40.0, write=10.0, pool=8.0)
                async with httpx.AsyncClient(
                    transport=self.transport, timeout=req_timeout
                ) as client:
                    resp = await client.post(url, headers=headers, json=body)

                    # If strict json_schema rejected with HTTP 400 (e.g. complex $defs/anyOf), retry with json_object!
                    if resp.status_code == 400 and p.get("supports_json_schema"):
                        body["response_format"] = {"type": "json_object"}
                        resp = await client.post(url, headers=headers, json=body)

                    if resp.status_code == 429:
                        import time

                        self._cooldown_until[f"{p['name']}:{p['model']}"] = time.monotonic() + 45.0
                        _log.warning(
                            "[AI Router Structured 429] %s исчерпал лимит (cooldown 45s). Переключение...",
                            p["name"],
                        )
                        last_error = RuntimeError(f"{p['name']} 429 rate limit")
                        continue

                    if resp.status_code >= 500:
                        _log.warning(
                            "[AI Router Structured %d] %s сбой сервера. Переключение...",
                            resp.status_code,
                            p["name"],
                        )
                        last_error = RuntimeError(f"{p['name']} HTTP {resp.status_code}")
                        continue

                    resp.raise_for_status()
                    data = resp.json()
                    choice = data["choices"][0]
                    finish_reason = choice.get("finish_reason")

                    content = (choice["message"].get("content") or "").strip()
                    if "```json" in content:
                        content = content.split("```json", 1)[1].split("```", 1)[0].strip()
                    elif "```" in content:
                        content = content.split("```", 1)[1].split("```", 1)[0].strip()
                    from app.json_utils import sanitize_json_latex

                    content = sanitize_json_latex(content)
                    try:
                        result = schema.model_validate_json(content)
                        if finish_reason == "length":
                            _log.info(
                                "[AI Router Structured] %s output had finish_reason=length, but was successfully repaired and validated!",
                                p["name"],
                            )
                        return result
                    except Exception as val_err:
                        if finish_reason == "length":
                            _log.warning(
                                "[AI Router Structured] %s output truncated (finish_reason=length) and could not be repaired: %s. Переключение...",
                                p["name"],
                                val_err,
                            )
                            last_error = RuntimeError(
                                f"{p['name']} output truncated (finish_reason=length)"
                            )
                            continue
                        raise val_err

            except (httpx.TimeoutException, httpx.NetworkError, asyncio.TimeoutError) as err:
                _log.warning(
                    "[AI Router Structured Timeout] Таймаут сети/ответа для %s: %s. Переключение...",
                    p["name"],
                    err,
                )
                last_error = err
                continue
            except Exception as err:
                _log.warning(
                    "[AI Router Structured Error] Ошибка %s: %s. Переключение...", p["name"], err
                )
                last_error = err
                continue

        raise RuntimeError(
            f"Не удалось получить валидный структурированный ответ ни от одного провайдера. Ошибка: {last_error}"
        )

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools_schema: list[dict[str, Any]],
        system_prompt: str = "",
        temperature: float = 0.2,
        max_tokens: int = 2048,
        role: str = "reasoning_code",
    ) -> dict[str, Any]:
        """Native OpenAI-compatible Tool Calling across providers with structured message history."""
        providers = self.get_providers(role=role)
        if not providers:
            raise RuntimeError("Нет доступных AI-провайдеров.")

        openai_tools = [{"type": "function", "function": t} for t in tools_schema]
        full_messages: list[dict[str, Any]] = []
        if system_prompt:
            full_messages.append({"role": "system", "content": system_prompt})
        full_messages.extend(messages)

        last_error: Exception | None = None
        for p in providers:
            url = f"{p['base_url'].rstrip('/')}/chat/completions"
            headers = {
                "Authorization": f"Bearer {p['api_key']}",
                "Content-Type": "application/json",
            }
            body: dict[str, Any] = {
                "model": p["model"],
                "messages": full_messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            if openai_tools and p.get("supports_json_schema"):
                body["tools"] = openai_tools
                body["tool_choice"] = "auto"

            try:
                async with httpx.AsyncClient(
                    transport=self.transport, timeout=httpx.Timeout(30.0, connect=8.0)
                ) as client:
                    resp = await client.post(url, headers=headers, json=body)
                    if resp.status_code in (429,) or resp.status_code >= 500:
                        last_error = RuntimeError(f"{p['name']} HTTP {resp.status_code}")
                        continue
                    resp.raise_for_status()
                    msg = resp.json()["choices"][0]["message"]
                    tool_calls = msg.get("tool_calls") or []
                    if tool_calls:
                        fn = tool_calls[0].get("function", {})
                        raw_args = fn.get("arguments", "{}")
                        parsed_args = (
                            json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                        )
                        return {
                            "tool_call": {"tool": fn.get("name", ""), "args": parsed_args},
                            "content": msg.get("content") or "",
                        }
                    return {"tool_call": None, "content": msg.get("content") or ""}
            except Exception as err:
                _log.warning("[AI Router ToolCall Error] %s: %s", p["name"], err)
                last_error = err
                continue

        raise RuntimeError(f"Все AI-провайдеры недоступны для Tool Calling: {last_error}")

    async def speech_to_text(self, audio_data: bytes, language: str = "ru") -> str:
        """Fast speech transcription using Groq Whisper Large V3 Turbo."""
        groq_key = os.getenv("GROQ_API_KEY")
        if not groq_key:
            raise ValueError("Не задан GROQ_API_KEY для транскрипции речи.")

        url = "https://api.groq.com/openai/v1/audio/transcriptions"
        headers = {"Authorization": f"Bearer {groq_key}"}

        async with httpx.AsyncClient(
            transport=self.transport, timeout=httpx.Timeout(90.0, connect=10.0)
        ) as client:
            resp = await client.post(
                url,
                headers=headers,
                data={
                    "model": os.getenv("GROQ_STT_MODEL", "whisper-large-v3-turbo"),
                    "response_format": "json",
                    "temperature": "0",
                    "language": language,
                },
                files={"file": ("audio.ogg", audio_data, "audio/ogg")},
            )
            resp.raise_for_status()
            data = resp.json()
            return str(data.get("text", "")).strip()

    async def text_to_speech(
        self,
        text: str,
        voice: str = "ru-RU-DmitryNeural",
    ) -> bytes:
        """High-quality neural speech synthesis using Microsoft Edge-TTS (Free, no API key).

        Voices:
        - ru-RU-DmitryNeural (мужской, естественный, доверительный)
        - ru-RU-SvetlanaNeural (женский, ясный, академический)
        """
        import asyncio
        import tempfile

        import edge_tts

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            tmp_path = tmp.name

        try:
            last_err = None
            for attempt in range(2):
                try:
                    communicate = edge_tts.Communicate(text, voice)
                    await asyncio.wait_for(communicate.save(tmp_path), timeout=5.0)
                    with open(tmp_path, "rb") as f:
                        return f.read()
                except Exception as err:
                    last_err = err
                    if attempt < 1:
                        await asyncio.sleep(0.5)
                        continue
            raise last_err or RuntimeError("edge-tts synthesis failed")
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    async def generate_image(self, prompt: str) -> bytes:
        """High-resolution photorealistic image generation via Cloudflare AI (Flux 1 Schnell)
        with automatic fallback to Pollinations Flux (1024x1024, no key needed)."""
        import urllib.parse

        # 1. Primary: Cloudflare Workers AI Flux
        account_id = os.getenv("CF_ACCOUNT_ID")
        api_token = os.getenv("CF_API_TOKEN")

        if account_id and api_token:
            try:
                url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/black-forest-labs/flux-1-schnell"
                headers = {"Authorization": f"Bearer {api_token}"}
                async with httpx.AsyncClient(
                    transport=self.transport, timeout=httpx.Timeout(45.0)
                ) as client:
                    resp = await client.post(url, headers=headers, json={"prompt": prompt})
                    if resp.status_code == 200:
                        data = resp.json()
                        if data.get("result", {}).get("image"):
                            return base64.b64decode(data["result"]["image"])
            except Exception as cf_err:
                _log.warning(
                    "Cloudflare Flux generation failed, trying Pollinations fallback: %s", cf_err
                )

        # 2. Resilient Fallback: Pollinations Flux (high-quality open endpoint)
        try:
            encoded_prompt = urllib.parse.quote(prompt[:400])
            pollinations_url = (
                f"https://image.pollinations.ai/prompt/{encoded_prompt}"
                f"?width=1024&height=1024&nologo=true&model=flux"
            )
            async with httpx.AsyncClient(
                transport=self.transport, timeout=httpx.Timeout(30.0)
            ) as client:
                resp = await client.get(pollinations_url)
                if resp.status_code == 200 and len(resp.content) > 1000:
                    return resp.content
        except Exception as pol_err:
            _log.error("Pollinations Flux generation failed: %s", pol_err)

        raise RuntimeError(
            "Не удалось сгенерировать изображение ни через Cloudflare Flux, ни через Pollinations."
        )


ai_router = FreeAIRouter()


def get_ai_router() -> FreeAIRouter:
    return ai_router
