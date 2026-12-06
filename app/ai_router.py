"""Free & Resilient Multi-Provider AI Router with Automatic 429 Fallback.

Supports:
- LLM Cascading: Google AI Studio -> Groq -> Cerebras -> OpenRouter -> Ollama
- Vision JSON Inspection: Google Gemini Vision -> Google Vision Fallback -> OpenRouter Vision
- Speech-to-Text (STT): Groq Whisper Large V3 Turbo -> Google Gemini Audio fallback
- Text-to-Speech (TTS): Microsoft Edge Neural Voices via edge-tts (dynamic timeout & chunking)
- Image Generation: Cloudflare Workers AI (Flux 1 Schnell) -> Pollinations Flux
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import tempfile
import time
import urllib.parse
from typing import Any, TypeVar
from weakref import WeakKeyDictionary

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel

from app.ai_models import (
    VALID_ROLES,
    get_cerebras_models,
    get_gemini_primary_model,
    get_gemini_vision_fallback_model,
    get_groq_models,
    get_groq_stt_model,
    get_ollama_config,
    get_openrouter_models,
)

load_dotenv()

_log = logging.getLogger("knowly.ai_router")
_perf_log = logging.getLogger("knowly.performance")

T = TypeVar("T", bound=BaseModel)

_SHARED_COOLDOWN_UNTIL: dict[str, float] = {}
_SHARED_COOLDOWN_STRIKES: dict[str, int] = {}
_SHARED_USAGE_LOG: list[dict[str, Any]] = []
_SHARED_HTTP_CLIENTS: WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = (
    WeakKeyDictionary()
)
_MAX_USAGE_LOG = 200


def reset_shared_cooldowns() -> None:
    """Clears process-wide cooldowns, strikes, and usage telemetry (primarily for tests)."""
    _SHARED_COOLDOWN_UNTIL.clear()
    _SHARED_COOLDOWN_STRIKES.clear()
    _SHARED_USAGE_LOG.clear()


def _parse_retry_after(resp: httpx.Response | None) -> float | None:
    """Parses numeric Retry-After header clamped to [5.0, 600.0] seconds."""
    if resp is None:
        return None
    raw = str(resp.headers.get("retry-after") or resp.headers.get("Retry-After") or "").strip()
    if not raw:
        return None
    try:
        val = float(raw)
        if val > 0:
            return max(5.0, min(600.0, val))
    except ValueError:
        return None
    return None


def _strip_json_fences(raw: str) -> str:
    content = str(raw or "").strip()
    if "```json" in content:
        content = content.split("```json", 1)[1].split("```", 1)[0].strip()
    elif "```" in content:
        content = content.split("```", 1)[1].split("```", 1)[0].strip()
    return content


def _extract_json_dict(raw: str) -> dict[str, Any] | None:
    cleaned = _strip_json_fences(raw)
    fb = cleaned.find("{")
    lb = cleaned.rfind("}")
    if fb == -1 or lb <= fb:
        return None
    candidate = cleaned[fb : lb + 1]
    try:
        parsed = json.loads(candidate, strict=False)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _chunk_tts_text(text: str, max_chars: int = 3000) -> list[str]:
    clean = str(text or "").strip()
    if len(clean) <= max_chars:
        return [clean] if clean else []

    chunks: list[str] = []
    current = ""
    for para in re.split(r"\n+", clean):
        para = para.strip()
        if not para:
            continue
        if len(para) <= max_chars:
            if current and len(current) + 1 + len(para) > max_chars:
                chunks.append(current)
                current = para
            else:
                current = f"{current}\n{para}".strip() if current else para
            continue

        for sent in re.split(r"(?<=[.!?])\s+", para):
            sent = sent.strip()
            if not sent:
                continue
            if len(sent) > max_chars:
                if current:
                    chunks.append(current)
                    current = ""
                for i in range(0, len(sent), max_chars):
                    chunks.append(sent[i : i + max_chars])
            elif current and len(current) + 1 + len(sent) > max_chars:
                chunks.append(current)
                current = sent
            else:
                current = f"{current} {sent}".strip() if current else sent

    if current:
        chunks.append(current)
    return chunks


class FreeAIRouter:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self.transport = transport
        if transport is None:
            self._cooldown_until = _SHARED_COOLDOWN_UNTIL
            self._cooldown_strikes = _SHARED_COOLDOWN_STRIKES
            self._usage_log = _SHARED_USAGE_LOG
        else:
            self._cooldown_until = {}
            self._cooldown_strikes = {}
            self._usage_log = []

    def _provider_key(self, p: dict[str, Any]) -> str:
        return f"{p['name']}:{p['model']}"

    def mark_provider_cooldown(
        self,
        key: str,
        *,
        status_code: int = 429,
        retry_after_sec: float | None = None,
    ) -> float:
        """Applies exponential backoff on 429 or long lock on 401/402/403; returns cooldown seconds."""
        if status_code in (401, 402, 403):
            wait = 900.0
        elif retry_after_sec is not None:
            wait = max(5.0, min(600.0, float(retry_after_sec)))
        else:
            strikes = self._cooldown_strikes.get(key, 0) + 1
            self._cooldown_strikes[key] = strikes
            wait = min(300.0, 45.0 * (2 ** min(strikes - 1, 2)))
        self._cooldown_until[key] = time.monotonic() + wait
        return wait

    def clear_provider_strikes(self, key: str) -> None:
        self._cooldown_strikes.pop(key, None)
        self._cooldown_until.pop(key, None)

    def _get_pooled_client(self) -> httpx.AsyncClient | None:
        if self.transport is not None:
            return None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None
        client = _SHARED_HTTP_CLIENTS.get(loop)
        if client is None or client.is_closed:
            client = httpx.AsyncClient(
                limits=httpx.Limits(max_connections=30, max_keepalive_connections=15),
            )
            _SHARED_HTTP_CLIENTS[loop] = client
        return client

    async def _post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        body: dict[str, Any],
        timeout: httpx.Timeout,
    ) -> httpx.Response:
        pooled = self._get_pooled_client()
        if pooled is not None:
            return await pooled.post(url, headers=headers, json=body, timeout=timeout)
        async with httpx.AsyncClient(transport=self.transport, timeout=timeout) as client:
            return await client.post(url, headers=headers, json=body)

    async def _get_bytes(self, url: str, *, timeout: httpx.Timeout) -> httpx.Response:
        pooled = self._get_pooled_client()
        if pooled is not None:
            return await pooled.get(url, timeout=timeout)
        async with httpx.AsyncClient(transport=self.transport, timeout=timeout) as client:
            return await client.get(url)

    def _record_usage(
        self,
        provider: dict[str, Any],
        role: str | None,
        data: dict[str, Any],
        latency_ms: int,
    ) -> None:
        usage = data.get("usage") if isinstance(data, dict) else None
        usage_dict = usage if isinstance(usage, dict) else {}
        prompt_tokens = int(usage_dict.get("prompt_tokens") or 0)
        completion_tokens = int(usage_dict.get("completion_tokens") or 0)
        total_tokens = int(usage_dict.get("total_tokens") or (prompt_tokens + completion_tokens))
        entry = {
            "timestamp": time.time(),
            "provider": provider["name"],
            "model": provider["model"],
            "role": role or "default",
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "latency_ms": latency_ms,
        }
        self._usage_log.append(entry)
        if len(self._usage_log) > _MAX_USAGE_LOG:
            del self._usage_log[: len(self._usage_log) - _MAX_USAGE_LOG]
        _perf_log.info(
            "ai_router provider=%s model=%s role=%s tokens=%d latency_ms=%d",
            provider["name"],
            provider["model"],
            role or "default",
            total_tokens,
            latency_ms,
        )

    def record_embedding_usage(
        self,
        provider_name: str,
        model: str,
        prompt_tokens: int,
        latency_ms: int,
        *,
        fallback: bool = False,
    ) -> None:
        """Records token and latency telemetry for embedding calls (cloud and local fallback)."""
        tokens = max(0, int(prompt_tokens))
        role = "embedding_fallback" if fallback else "embedding"
        entry = {
            "timestamp": time.time(),
            "provider": str(provider_name or "unknown"),
            "model": str(model or "unknown"),
            "role": role,
            "prompt_tokens": tokens,
            "completion_tokens": 0,
            "total_tokens": tokens,
            "latency_ms": max(0, int(latency_ms)),
        }
        self._usage_log.append(entry)
        if len(self._usage_log) > _MAX_USAGE_LOG:
            del self._usage_log[: len(self._usage_log) - _MAX_USAGE_LOG]
        _perf_log.info(
            "ai_router provider=%s model=%s role=%s tokens=%d latency_ms=%d",
            entry["provider"],
            entry["model"],
            role,
            tokens,
            entry["latency_ms"],
        )

    def get_usage_summary(self) -> dict[str, Any]:
        """Returns aggregate token/call telemetry and currently cooled-down providers."""
        now_m = time.monotonic()
        by_provider: dict[str, dict[str, int]] = {}
        total_tokens = 0
        embedding_calls = 0
        embedding_tokens = 0
        for row in self._usage_log:
            pname = str(row.get("provider") or "unknown")
            toks = int(row.get("total_tokens") or 0)
            total_tokens += toks
            if str(row.get("role") or "") in ("embedding", "embedding_fallback"):
                embedding_calls += 1
                embedding_tokens += toks
            bucket = by_provider.setdefault(pname, {"calls": 0, "total_tokens": 0})
            bucket["calls"] += 1
            bucket["total_tokens"] += toks
        active_cooldowns = {
            k: round(exp - now_m, 1) for k, exp in self._cooldown_until.items() if exp > now_m
        }
        return {
            "total_calls": len(self._usage_log),
            "total_tokens": total_tokens,
            "embedding_calls": embedding_calls,
            "embedding_tokens": embedding_tokens,
            "by_provider": by_provider,
            "active_cooldowns_sec": active_cooldowns,
        }

    def get_model_for_role(self, role: str = "reasoning_code") -> dict[str, Any] | None:
        """Returns the preferred top provider configuration for the given cognitive role."""
        providers = self.get_providers(role=role)
        return providers[0] if providers else None

    def get_providers(self, role: str | None = None) -> list[dict[str, Any]]:
        """Returns configured providers in fallback order, prioritized by role and cooldown state."""
        if role and role not in VALID_ROLES and role != "code_only":
            _log.warning("Unknown AI router role %r; using default cascade", role)

        providers: list[dict[str, Any]] = []
        gemini_primary = get_gemini_primary_model()
        gemini_lite = get_gemini_vision_fallback_model()
        groq_models = get_groq_models()
        cerebras_models = get_cerebras_models()
        openrouter_models = get_openrouter_models()
        ollama_cfg = get_ollama_config()

        # 1. Google AI Studio (OpenAI-compatible endpoint)
        gemini_key = os.getenv("GEMINI_API_KEY")
        if gemini_key:
            providers.append(
                {
                    "name": "Google AI Studio",
                    "api_key": gemini_key,
                    "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                    "model": gemini_primary,
                    "supports_json_schema": True,
                    "roles": ("vision", "reasoning_code", "creative", "fast_nlu"),
                }
            )
            if role in ("vision", "fast_nlu") and gemini_lite and gemini_lite != gemini_primary:
                providers.append(
                    {
                        "name": "Google AI Studio (Vision Fallback)",
                        "api_key": gemini_key,
                        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                        "model": gemini_lite,
                        "supports_json_schema": True,
                        "roles": ("vision", "fast_nlu"),
                    }
                )

        # 2. Groq (Ultra-fast inference & reasoning)
        groq_key = os.getenv("GROQ_API_KEY")
        if groq_key:
            default_model = groq_models["default"]
            fast_model = groq_models["fast"]
            reasoning_model = groq_models["reasoning"]
            chosen_model = (
                fast_model
                if role == "fast_nlu"
                else (reasoning_model if role in ("reasoning_code", "creative") else default_model)
            )
            providers.append(
                {
                    "name": "Groq",
                    "api_key": groq_key,
                    "base_url": "https://api.groq.com/openai/v1",
                    "model": chosen_model,
                    "supports_json_schema": True,
                    "roles": ("fast_nlu", "reasoning_code", "creative"),
                }
            )
            fallback_model = (
                fast_model if chosen_model != fast_model else groq_models["fast_fallback_alt"]
            )
            providers.append(
                {
                    "name": "Groq (Fast Fallback)",
                    "api_key": groq_key,
                    "base_url": "https://api.groq.com/openai/v1",
                    "model": fallback_model,
                    "supports_json_schema": True,
                    "roles": ("reasoning_code", "creative", "fast_nlu"),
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
                    "model": cerebras_models["primary"],
                    "supports_json_schema": False,
                    "roles": ("fast_nlu", "reasoning_code", "creative"),
                }
            )
            providers.append(
                {
                    "name": "Cerebras (Qwen Fallback)",
                    "api_key": cerebras_key,
                    "base_url": "https://api.cerebras.ai/v1",
                    "model": cerebras_models["fallback"],
                    "supports_json_schema": False,
                    "roles": ("fast_nlu", "reasoning_code", "creative"),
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
                    "model": openrouter_models["text"],
                    "supports_json_schema": False,
                    "roles": ("reasoning_code", "creative", "fast_nlu"),
                }
            )
            if role == "vision" and openrouter_models.get("vision"):
                providers.append(
                    {
                        "name": "OpenRouter (Vision Fallback)",
                        "api_key": openrouter_key,
                        "base_url": "https://openrouter.ai/api/v1",
                        "model": openrouter_models["vision"],
                        "supports_json_schema": False,
                        "roles": ("vision",),
                    }
                )

        # 5. Local Ollama (only when enabled)
        if os.getenv("KNOWLY_OLLAMA_FALLBACK") == "1":
            providers.append(
                {
                    "name": "Ollama (Local)",
                    "api_key": "ollama",
                    "base_url": ollama_cfg["base_url"].rstrip("/"),
                    "model": ollama_cfg["model"],
                    "supports_json_schema": False,
                    "roles": ("fast_nlu", "reasoning_code", "creative"),
                }
            )

        if role:
            role_matching = [p for p in providers if role in p.get("roles", ())]
            if role_matching:
                providers = role_matching

        if role == "fast_nlu":
            priority = {"Groq": 0, "Cerebras": 1, "Google AI Studio": 2}
            providers.sort(key=lambda p: priority.get(p["name"], 99))
        elif role == "vision":
            priority = {
                "Google AI Studio": 0,
                "Google AI Studio (Vision Fallback)": 1,
                "OpenRouter (Vision Fallback)": 2,
            }
            providers.sort(key=lambda p: priority.get(p["name"], 99))

        now_m = time.monotonic()
        active = [
            p for p in providers if self._cooldown_until.get(self._provider_key(p), 0.0) <= now_m
        ]
        if active:
            return active
        return sorted(providers, key=lambda p: self._cooldown_until.get(self._provider_key(p), 0.0))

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

    def _handle_error_response(
        self,
        resp: httpx.Response,
        p: dict[str, Any],
        *,
        tag: str,
    ) -> Exception | None:
        """Handles 401/402/403, 429, and 5xx consistently; returns RuntimeError to trigger fallback."""
        key = self._provider_key(p)
        if resp.status_code in (401, 402, 403):
            wait = self.mark_provider_cooldown(key, status_code=resp.status_code)
            _log.warning(
                "[%s Auth/Quota %d] Провайдер %s недоступен (cooldown %.0fs). Переключение...",
                tag,
                resp.status_code,
                p["name"],
                wait,
            )
            return RuntimeError(f"{p['name']} HTTP {resp.status_code}")

        if resp.status_code == 429:
            retry_after = _parse_retry_after(resp)
            wait = self.mark_provider_cooldown(key, status_code=429, retry_after_sec=retry_after)
            _log.warning(
                "[%s 429 RateLimit] Провайдер %s исчерпал лимит (cooldown %.0fs). Переключение...",
                tag,
                p["name"],
                wait,
            )
            return RuntimeError(f"{p['name']} 429 rate limit")

        if resp.status_code >= 500:
            _log.warning(
                "[%s %d Error] Провайдер %s сбой сервера. Переключение...",
                tag,
                resp.status_code,
                p["name"],
            )
            return RuntimeError(f"{p['name']} HTTP {resp.status_code}")

        return None

    async def chat_or_code(
        self,
        prompt: str,
        system_prompt: str = DEFAULT_CHAT_SYSTEM_PROMPT,
        temperature: float = 0.4,
        max_tokens: int = 4096,
        role: str | None = None,
        image_b64: str | None = None,
        image_mime: str = "image/png",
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
        req_timeout = httpx.Timeout(35.0, connect=8.0, read=35.0, write=10.0, pool=8.0)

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
                        "image_url": {"url": f"data:{image_mime};base64,{image_b64}"},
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
            if json_mode:
                body["response_format"] = {"type": "json_object"}

            try:
                started = time.monotonic()
                resp = await self._post_json(url, headers=headers, body=body, timeout=req_timeout)

                if resp.status_code == 400 and json_mode and "response_format" in body:
                    body.pop("response_format", None)
                    resp = await self._post_json(
                        url, headers=headers, body=body, timeout=req_timeout
                    )

                handled = self._handle_error_response(resp, p, tag="AI Router")
                if handled is not None:
                    last_error = handled
                    continue

                resp.raise_for_status()
                self.clear_provider_strikes(self._provider_key(p))
                data = resp.json()
                self._record_usage(p, role, data, int((time.monotonic() - started) * 1000))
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
        image_mime: str = "image/png",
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
            image_mime=image_mime,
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
        """Generates structured Pydantic model with schema-first sorting, 1-step repair, and fallback."""
        providers = self.get_providers(role=role)
        if not providers:
            raise RuntimeError(
                "Нет доступных AI-провайдеров. Укажите GROQ_API_KEY или GEMINI_API_KEY в .env."
            )

        # Stable sort: prefer providers with native json_schema support first
        providers = sorted(providers, key=lambda p: 0 if p.get("supports_json_schema") else 1)

        json_schema = schema.model_json_schema()
        system_with_schema = (
            f"{system_prompt}\n\nStrict JSON Schema:\n{json.dumps(json_schema, ensure_ascii=False)}"
        )

        last_error: Exception | None = None
        req_timeout = httpx.Timeout(40.0, connect=8.0, read=40.0, write=10.0, pool=8.0)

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
                started = time.monotonic()
                resp = await self._post_json(url, headers=headers, body=body, timeout=req_timeout)

                if resp.status_code == 400 and p.get("supports_json_schema"):
                    body["response_format"] = {"type": "json_object"}
                    resp = await self._post_json(
                        url, headers=headers, body=body, timeout=req_timeout
                    )

                handled = self._handle_error_response(resp, p, tag="AI Router Structured")
                if handled is not None:
                    last_error = handled
                    continue

                resp.raise_for_status()
                self.clear_provider_strikes(self._provider_key(p))
                data = resp.json()
                self._record_usage(p, role, data, int((time.monotonic() - started) * 1000))
                choice = data["choices"][0]
                finish_reason = choice.get("finish_reason")

                from app.json_utils import sanitize_json_latex

                content = sanitize_json_latex(
                    _strip_json_fences(choice["message"].get("content") or "")
                )
                try:
                    result = schema.model_validate_json(content)
                    if finish_reason == "length":
                        _log.info(
                            "[AI Router Structured] %s output had finish_reason=length, repaired and validated!",
                            p["name"],
                        )
                    return result
                except Exception as val_err:
                    if not p.get("supports_json_schema") and finish_reason != "length":
                        # 1 concise auto-repair pass on non-json_schema fallback providers
                        repair_body = {
                            "model": p["model"],
                            "messages": [
                                {"role": "system", "content": system_with_schema},
                                {
                                    "role": "user",
                                    "content": (
                                        f"Fix this JSON to strictly match the schema.\n"
                                        f"Validation error: {val_err}\n"
                                        f"Broken JSON:\n{content[:3000]}"
                                    ),
                                },
                            ],
                            "temperature": 0.0,
                            "max_tokens": max_tokens,
                            "response_format": {"type": "json_object"},
                        }
                        try:
                            rep_resp = await self._post_json(
                                url, headers=headers, body=repair_body, timeout=req_timeout
                            )
                            if rep_resp.status_code == 200:
                                rep_data = rep_resp.json()
                                rep_raw = rep_data["choices"][0]["message"].get("content") or ""
                                rep_clean = sanitize_json_latex(_strip_json_fences(rep_raw))
                                return schema.model_validate_json(rep_clean)
                        except Exception:
                            pass

                    if finish_reason == "length":
                        _log.warning(
                            "[AI Router Structured] %s output truncated (finish_reason=length): %s. Переключение...",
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

    async def vision_json(
        self,
        image_bytes: bytes,
        prompt: str,
        *,
        mime_type: str = "image/jpeg",
        system_prompt: str = "Return strict compact JSON only.",
        temperature: float = 0.1,
        max_tokens: int = 1024,
        timeout_sec: float = 18.0,
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """Multimodal Vision JSON inspection with cooldown tracking and VLM fallback cascade."""
        providers = self.get_providers(role="vision")
        if not providers or not image_bytes:
            return None, {"skipped": True, "reason": "no_vision_provider_or_empty_image"}

        b64 = base64.b64encode(image_bytes).decode("ascii")
        req_timeout = httpx.Timeout(
            timeout_sec, connect=8.0, read=timeout_sec, write=10.0, pool=8.0
        )
        last_error = "unknown"

        for p in providers:
            url = f"{p['base_url'].rstrip('/')}/chat/completions"
            headers = {
                "Authorization": f"Bearer {p['api_key']}",
                "Content-Type": "application/json",
            }
            body: dict[str, Any] = {
                "model": p["model"],
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:{mime_type};base64,{b64}"},
                            },
                        ],
                    },
                ],
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            if p.get("supports_json_schema"):
                body["response_format"] = {"type": "json_object"}

            try:
                started = time.monotonic()
                resp = await self._post_json(url, headers=headers, body=body, timeout=req_timeout)
                if resp.status_code == 400 and "response_format" in body:
                    body.pop("response_format", None)
                    resp = await self._post_json(
                        url, headers=headers, body=body, timeout=req_timeout
                    )

                handled = self._handle_error_response(resp, p, tag="AI Router Vision")
                if handled is not None:
                    last_error = str(handled)
                    continue

                resp.raise_for_status()
                self.clear_provider_strikes(self._provider_key(p))
                data = resp.json()
                self._record_usage(p, "vision", data, int((time.monotonic() - started) * 1000))
                raw_text = str(data["choices"][0]["message"].get("content") or "")
                parsed = _extract_json_dict(raw_text)
                if parsed is not None:
                    return parsed, {"provider": p["name"], "model": p["model"], "skipped": False}
                last_error = f"{p['name']} returned non-JSON vision output"
            except Exception as err:
                _log.warning("[AI Router Vision Error] %s: %s", p["name"], err)
                last_error = str(err)
                continue

        return None, {"skipped": True, "reason": last_error}

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools_schema: list[dict[str, Any]],
        system_prompt: str = "",
        temperature: float = 0.2,
        max_tokens: int = 2048,
        role: str = "reasoning_code",
    ) -> dict[str, Any]:
        """Native OpenAI-compatible Tool Calling across providers with cooldown & structured history."""
        providers = self.get_providers(role=role)
        if not providers:
            raise RuntimeError("Нет доступных AI-провайдеров.")

        openai_tools = [{"type": "function", "function": t} for t in tools_schema]
        full_messages: list[dict[str, Any]] = []
        if system_prompt:
            full_messages.append({"role": "system", "content": system_prompt})
        full_messages.extend(messages)

        last_error: Exception | None = None
        req_timeout = httpx.Timeout(30.0, connect=8.0)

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
                started = time.monotonic()
                resp = await self._post_json(url, headers=headers, body=body, timeout=req_timeout)
                handled = self._handle_error_response(resp, p, tag="AI Router ToolCall")
                if handled is not None:
                    last_error = handled
                    continue

                resp.raise_for_status()
                self.clear_provider_strikes(self._provider_key(p))
                data = resp.json()
                self._record_usage(p, role, data, int((time.monotonic() - started) * 1000))
                msg = data["choices"][0]["message"]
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
        """Speech transcription via Groq Whisper Large V3 Turbo with Gemini Audio fallback."""
        groq_key = os.getenv("GROQ_API_KEY", "").strip()
        gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not groq_key and not gemini_key:
            raise ValueError("Не задан GROQ_API_KEY или GEMINI_API_KEY для транскрипции речи.")

        last_error: Exception | None = None
        if groq_key:
            stt_model = get_groq_stt_model()
            stt_key = f"Groq STT:{stt_model}"
            if self._cooldown_until.get(stt_key, 0.0) <= time.monotonic():
                url = "https://api.groq.com/openai/v1/audio/transcriptions"
                headers = {"Authorization": f"Bearer {groq_key}"}
                req_timeout = httpx.Timeout(90.0, connect=10.0)
                try:
                    pooled = self._get_pooled_client()
                    files = {"file": ("audio.ogg", audio_data, "audio/ogg")}
                    data_form = {
                        "model": stt_model,
                        "response_format": "json",
                        "temperature": "0",
                        "language": language,
                    }
                    if pooled is not None:
                        resp = await pooled.post(
                            url, headers=headers, data=data_form, files=files, timeout=req_timeout
                        )
                    else:
                        async with httpx.AsyncClient(
                            transport=self.transport, timeout=req_timeout
                        ) as client:
                            resp = await client.post(
                                url, headers=headers, data=data_form, files=files
                            )

                    if resp.status_code == 429:
                        self.mark_provider_cooldown(
                            stt_key, status_code=429, retry_after_sec=_parse_retry_after(resp)
                        )
                        last_error = RuntimeError("Groq STT 429 rate limit")
                    elif resp.status_code >= 500 or resp.status_code in (401, 402, 403):
                        if resp.status_code in (401, 402, 403):
                            self.mark_provider_cooldown(stt_key, status_code=resp.status_code)
                        last_error = RuntimeError(f"Groq STT HTTP {resp.status_code}")
                    else:
                        resp.raise_for_status()
                        self.clear_provider_strikes(stt_key)
                        return str(resp.json().get("text", "")).strip()
                except Exception as exc:
                    _log.warning(
                        "[AI Router STT] Groq Whisper failed, trying Gemini fallback: %s", exc
                    )
                    last_error = exc

        if gemini_key:
            model = get_gemini_primary_model()
            gem_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gemini_key}"
            b64_audio = base64.b64encode(audio_data).decode("ascii")
            payload = {
                "contents": [
                    {
                        "parts": [
                            {
                                "text": (
                                    f"Transcribe this audio verbatim in language '{language}'. "
                                    "Return ONLY the spoken transcript without commentary."
                                )
                            },
                            {"inline_data": {"mime_type": "audio/ogg", "data": b64_audio}},
                        ]
                    }
                ],
                "generationConfig": {"temperature": 0.0},
            }
            try:
                resp = await self._post_json(
                    gem_url,
                    headers={"Content-Type": "application/json"},
                    body=payload,
                    timeout=httpx.Timeout(60.0, connect=10.0),
                )
                if resp.status_code == 429:
                    self.mark_provider_cooldown(
                        f"Google AI Studio:{model}",
                        status_code=429,
                        retry_after_sec=_parse_retry_after(resp),
                    )
                    raise RuntimeError("Gemini STT 429 rate limit")
                resp.raise_for_status()
                body = resp.json()
                parts = (
                    ((body.get("candidates") or [{}])[0].get("content") or {}).get("parts")
                ) or []
                transcript = "".join(str(p.get("text") or "") for p in parts).strip()
                if transcript:
                    return transcript
            except Exception as exc:
                last_error = exc

        raise RuntimeError(f"STT транскрипция недоступна: {last_error}")

    async def text_to_speech(
        self,
        text: str,
        voice: str = "ru-RU-DmitryNeural",
    ) -> bytes:
        """High-quality neural speech synthesis via edge-tts with dynamic timeout and chunking."""
        import edge_tts

        chunks = _chunk_tts_text(text, max_chars=3000)
        if not chunks:
            return b""

        audio_parts: list[bytes] = []
        for chunk in chunks:
            per_call_timeout = max(12.0, min(60.0, len(chunk) / 30.0))
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
                tmp_path = tmp.name

            try:
                last_err: Exception | None = None
                synthesized: bytes | None = None
                for attempt in range(2):
                    try:
                        communicate = edge_tts.Communicate(chunk, voice)
                        await asyncio.wait_for(communicate.save(tmp_path), timeout=per_call_timeout)
                        with open(tmp_path, "rb") as f:
                            synthesized = f.read()
                        break
                    except Exception as err:
                        last_err = err
                        if attempt < 1:
                            await asyncio.sleep(0.5)
                            continue
                if synthesized is None:
                    raise last_err or RuntimeError("edge-tts synthesis failed")
                audio_parts.append(synthesized)
            finally:
                if os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass

        return b"".join(audio_parts)

    async def generate_image(self, prompt: str) -> bytes:
        """Photorealistic image generation via Cloudflare AI (Flux 1 Schnell) -> Pollinations Flux."""
        account_id = os.getenv("CF_ACCOUNT_ID")
        api_token = os.getenv("CF_API_TOKEN")

        if account_id and api_token:
            try:
                url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/black-forest-labs/flux-1-schnell"
                headers = {"Authorization": f"Bearer {api_token}"}
                resp = await self._post_json(
                    url,
                    headers=headers,
                    body={"prompt": prompt},
                    timeout=httpx.Timeout(45.0),
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("result", {}).get("image"):
                        return base64.b64decode(data["result"]["image"])
            except Exception as cf_err:
                _log.warning(
                    "Cloudflare Flux generation failed, trying Pollinations fallback: %s", cf_err
                )

        try:
            encoded_prompt = urllib.parse.quote(prompt[:400])
            pollinations_url = (
                f"https://image.pollinations.ai/prompt/{encoded_prompt}"
                f"?width=1024&height=1024&nologo=true&model=flux"
            )
            resp = await self._get_bytes(pollinations_url, timeout=httpx.Timeout(30.0))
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
