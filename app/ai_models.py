"""Centralized registry of AI model defaults, roles, and ENV configuration for Knowly."""

from __future__ import annotations

import os

VALID_ROLES: tuple[str, ...] = ("reasoning_code", "creative", "fast_nlu", "vision")


def get_gemini_primary_model() -> str:
    return os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"


def get_gemini_vision_fallback_model() -> str:
    return (
        os.getenv("GEMINI_VISION_FALLBACK_MODEL", "gemini-3.5-flash-lite").strip()
        or "gemini-3.5-flash-lite"
    )


def get_gemini_audio_models() -> list[str]:
    raw_models = [
        os.getenv("GEMINI_AUDIO_QA_MODEL", "").strip(),
        get_gemini_primary_model(),
        get_gemini_vision_fallback_model(),
    ]
    return list(dict.fromkeys(m for m in raw_models if m))


def get_groq_models() -> dict[str, str]:
    default_model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip() or "openai/gpt-oss-120b"
    fast_model = os.getenv("GROQ_FAST_MODEL", "qwen/qwen3.8-27b").strip() or "qwen/qwen3.8-27b"
    reasoning_model = (
        os.getenv("GROQ_REASONING_MODEL", "openai/gpt-oss-120b").strip() or "openai/gpt-oss-120b"
    )
    return {
        "default": default_model,
        "fast": fast_model,
        "reasoning": reasoning_model,
        "fast_fallback_alt": "openai/gpt-oss-20b",
    }


def get_groq_stt_model() -> str:
    return os.getenv("GROQ_STT_MODEL", "whisper-large-v3-turbo").strip() or "whisper-large-v3-turbo"


def get_cerebras_models() -> dict[str, str]:
    return {
        "primary": os.getenv("CEREBRAS_MODEL", "gpt-oss-120b").strip() or "gpt-oss-120b",
        "fallback": os.getenv("CEREBRAS_FALLBACK_MODEL", "qwen-3.8-27b").strip() or "qwen-3.8-27b",
    }


def get_openrouter_models() -> dict[str, str]:
    return {
        "text": (
            os.getenv("OPENROUTER_MODEL", "inclusionai/ling-3.2-flash:free").strip()
            or "inclusionai/ling-3.2-flash:free"
        ),
        "vision": (
            os.getenv("OPENROUTER_VISION_MODEL", "google/gemma-3-27b-it:free").strip()
            or "google/gemma-3-27b-it:free"
        ),
    }


def get_ollama_config() -> dict[str, str]:
    return {
        "base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1").strip()
        or "http://localhost:11434/v1",
        "model": os.getenv("OLLAMA_MODEL", "llama3.2:latest").strip() or "llama3.2:latest",
    }
