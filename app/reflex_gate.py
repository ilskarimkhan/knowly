"""app/reflex_gate.py - Level 1 Fast Semantic Intent Classifier (Reflex Gate).

Provides sub-200ms structured intent extraction using fast NLU models (Groq GPT-OSS /
Gemini 2.5 Flash via JSON Schema Structured Outputs) with deterministic fallback for
offline or high-latency scenarios.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

_log = logging.getLogger("knowly.reflex_gate")


class IntentType(str, Enum):
    CHAT = "chat"
    SOCRATIC_STEP = "socratic_step"
    CREATE_TASK = "create_task"
    GENERATE_VISUAL = "generate_visual"
    MODIFY_VISUAL = "modify_visual"
    RESEARCH = "research"
    WATCH_WEB = "watch_web"
    TRAVEL_CHOICE = "travel_choice"
    COMPLEX_AGENTIC = "complex_agentic"


class StructuredIntent(BaseModel):
    intent: IntentType = IntentType.CHAT
    confidence: float = 0.9
    entity: str = ""
    attributes: dict[str, Any] = Field(default_factory=dict)
    is_modification: bool = False
    requires_agentic_loop: bool = False
    direct_reply: str = ""


COLOR_MAP = {
    "красн": "#DC2626",
    "син": "#2563EB",
    "голуб": "#0284C7",
    "зелен": "#059669",
    "желт": "#D97706",
    "оранжев": "#EA580C",
    "фиолетов": "#7C3AED",
    "черн": "#0F172A",
    "бел": "#FFFFFF",
    "red": "#DC2626",
    "blue": "#2563EB",
    "green": "#059669",
}


def _extract_color(text: str) -> str:
    low = text.lower()
    for prefix, hex_val in COLOR_MAP.items():
        if prefix in low:
            return hex_val
    return ""


def _extract_schedule_attrs(clean: str) -> dict[str, Any]:
    low = clean.lower()
    subj = "Общее"
    for prefix, label in (
        ("математик", "Математика"),
        ("физик", "Физика"),
        ("биолог", "Биология"),
        ("хим", "Химия"),
        ("информатик", "Информатика"),
        ("язык", "Языки"),
    ):
        if prefix in low:
            subj = label
            break

    duration = 45
    m_dur = re.search(r"на\s+(\d{1,3})\s*(?:мин|минут|ч|час)", low)
    if m_dur:
        val = int(m_dur.group(1))
        duration = val * 60 if "ч" in m_dur.group(0) else val
        duration = max(5, min(duration, 480))

    day_part = (
        "послезавтра" if "послезавтра" in low else ("сегодня" if "сегодня" in low else "завтра")
    )
    time_part = "18:00"
    m_time = re.search(r"(?:в|к|до)\s+(\d{1,2}):(\d{2})", low)
    if m_time:
        hh, mm = int(m_time.group(1)), int(m_time.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            time_part = f"{hh:02d}:{mm:02d}"
    else:
        m_hr = re.search(r"(?:в|к|до)\s+(\d{1,2})\s*(?:ч|час|часов)?\b", low)
        if m_hr:
            hh = int(m_hr.group(1))
            if 0 <= hh <= 23:
                time_part = f"{hh:02d}:00"

    return {
        "title": clean[:100],
        "subject": subj,
        "duration_minutes": duration,
        "deadline": f"{day_part} в {time_part}",
    }


def _count_distinct_action_buckets(low: str, has_url: bool) -> int:
    """Counts distinct macro-tool action categories present in a single user utterance."""
    buckets = 0
    if has_url and any(
        kw in low for kw in ("следи", "отслеживай", "монитор", "проверяй", "проверь сайт")
    ):
        buckets += 1
    if any(
        kw in low
        for kw in (
            "найди информацию",
            "проведи исследование",
            "исследуй",
            "deep research",
            "сделай ресерч",
        )
    ):
        buckets += 1
    if any(
        kw in low
        for kw in (
            "запланируй",
            "добавь в календарь",
            "добавь задачу",
            "поставь занятие",
            "спланируй",
        )
    ):
        buckets += 1
    if any(
        kw in low
        for kw in (
            "составь конспект",
            "нарисуй",
            "сделай инфографик",
            "иллюстрац",
            "2д-схем",
        )
    ):
        buckets += 1
    if any(
        kw in low
        for kw in ("сравни отели", "сравни билеты", "сравни варианты", "матрица сравнения")
    ):
        buckets += 1
    return buckets


def extract_deterministic_intent(
    user_text: str,
    recent_context: str = "",
    active_visual: Any = None,
) -> StructuredIntent:
    """Fast, zero-latency rule-based classifier used as primary filter and resilient fallback."""
    clean = user_text.strip()
    low = clean.lower()

    from app.session_context import detect_visual_entity

    entity = detect_visual_entity(clean)
    if not entity and active_visual and isinstance(active_visual, dict):
        entity = active_visual.get("entity", "")

    # 1. Complex multi-step agentic signals (both URL and non-URL compound requests!)
    m_url = re.search(r"https?://[^\s,;)»\"]+", clean)
    has_url = m_url is not None
    has_compound_connector = any(
        conj in low
        for conj in (
            "если изменилось",
            "если обновилось",
            "и составь конспект",
            "и добавь в календарь",
            "и запланируй",
            "и спланируй",
            "а потом ",
            "а затем ",
            "сначала ",
        )
    )
    distinct_buckets = _count_distinct_action_buckets(low, has_url)
    if distinct_buckets >= 2 or (has_compound_connector and distinct_buckets >= 1):
        return StructuredIntent(
            intent=IntentType.COMPLEX_AGENTIC,
            confidence=0.95,
            entity=entity,
            attributes={"url": m_url.group(0) if m_url else "", "raw_query": clean},
            requires_agentic_loop=True,
        )

    # 2. Web Watcher intent
    if has_url and any(
        kw in low for kw in ("следи", "отслеживай", "монитор", "проверяй страницу", "проверь сайт")
    ):
        return StructuredIntent(
            intent=IntentType.WATCH_WEB,
            confidence=0.95,
            attributes={"url": m_url.group(0) if m_url else ""},
            requires_agentic_loop=False,
        )

    # 3. Travel & MCDA smart choice intent
    if any(
        kw in low
        for kw in (
            "сравни отели",
            "выбрать отель",
            "сравни билеты",
            "сравни коворкинг",
            "какой ноутбук выбрать",
            "сравни варианты",
            "матрица сравнения",
        )
    ):
        return StructuredIntent(
            intent=IntentType.TRAVEL_CHOICE,
            confidence=0.92,
            attributes={"query": clean},
            requires_agentic_loop=False,
        )

    # 4. Modification of active visual (Coreferences)
    is_mod = (
        bool(active_visual)
        and any(
            kw in low
            for kw in (
                "на этом фото",
                "на этой схеме",
                "сделай его",
                "сделай её",
                "сделай красным",
                "перекрась",
                "добавь силу",
                "добавь ускорение",
                "включи больше",
            )
        )
    ) or any(
        kw in low
        for kw in (
            "перекрась в",
            "поменяй цвет",
            "сделай поезд красным",
            "сделай вагон синим",
        )
    )

    if is_mod:
        color = _extract_color(low)
        attrs: dict[str, Any] = {"raw_query": clean}
        if color:
            attrs["color"] = color
        return StructuredIntent(
            intent=IntentType.MODIFY_VISUAL,
            confidence=0.94,
            entity=entity or "поезд",
            attributes=attrs,
            is_modification=True,
            requires_agentic_loop=False,
        )

    # 5. Visual generation (diagram / 2D / photo / scheme)
    if any(
        kw in low
        for kw in (
            "нарисуй",
            "изобрази",
            "схема",
            "схему",
            "чертеж",
            "чертёж",
            "2д",
            "2d",
            "инфографик",
            "фото с объяснением",
            "сделай фото поезда",
            "рисунок",
            "векторы кинематики",
        )
    ):
        color = _extract_color(low)
        attrs = {"raw_query": clean}
        if color:
            attrs["color"] = color
        return StructuredIntent(
            intent=IntentType.GENERATE_VISUAL,
            confidence=0.9,
            entity=entity or "физический объект",
            attributes=attrs,
            is_modification=False,
            requires_agentic_loop=False,
        )

    # 6. Socratic tutoring / problem solving
    if any(
        kw in low
        for kw in (
            "помоги решить",
            "как решить",
            "разбери задачу",
            "задача по физике",
            "задача по математике",
            "объясни задачу",
            "второй закон ньютона",
            "закон сохранения",
        )
    ):
        return StructuredIntent(
            intent=IntentType.SOCRATIC_STEP,
            confidence=0.91,
            entity=entity,
            attributes={"query": clean},
            requires_agentic_loop=False,
        )

    # 7. Task scheduling
    if any(
        kw in low
        for kw in (
            "запланируй",
            "добавь задачу",
            "поставь занятие",
            "создай задачу",
            "напомни в",
            "завтра в",
            "сегодня в",
        )
    ) and any(kw in low for kw in ("завтра", "сегодня", "минут", "мин", ":", "в ", "на ")):
        return StructuredIntent(
            intent=IntentType.CREATE_TASK,
            confidence=0.9,
            attributes=_extract_schedule_attrs(clean),
            requires_agentic_loop=False,
        )

    # 8. Deep research
    if any(
        kw in low
        for kw in (
            "найди информацию",
            "проведи исследование",
            "исследуй тему",
            "deep research",
            "сделай ресерч",
        )
    ):
        return StructuredIntent(
            intent=IntentType.RESEARCH,
            confidence=0.88,
            attributes={"query": clean},
            requires_agentic_loop=False,
        )

    return StructuredIntent(
        intent=IntentType.CHAT,
        confidence=0.85,
        direct_reply="",
        requires_agentic_loop=False,
    )


async def _call_llm_classifier(
    user_text: str,
    recent_context: str = "",
    active_visual: Any = None,
    timeout_seconds: float = 0.35,
) -> StructuredIntent:
    """Calls fast NLU LLM via native JSON Schema Structured Output (`chat_structured`)."""
    from app.ai_router import FreeAIRouter

    router = FreeAIRouter()
    system_prompt = (
        "You are the Reflex Gate of Knowly AI assistant. Classify the user query into a StructuredIntent JSON.\n"
        "Set requires_agentic_loop=true and intent='complex_agentic' whenever the user requests 2+ distinct actions "
        "in a single message (e.g. research + schedule, watch URL + schedule, visual + quiz)."
    )
    ctx_info = f"Recent context:\n{recent_context}\n" if recent_context else ""
    visual_info = f"Active visual: {active_visual}\n" if active_visual else ""
    user_msg = f"{ctx_info}{visual_info}User input: {user_text}"

    async with asyncio.timeout(timeout_seconds):
        return await router.chat_structured(
            StructuredIntent,
            user_msg,
            system_prompt=system_prompt,
            temperature=0.1,
            max_tokens=512,
            role="fast_nlu",
        )


async def classify_intent_fast(
    user_text: str,
    recent_context: str = "",
    active_visual: Any = None,
    timeout_ms: int = 350,
    allow_cloud: bool = True,
) -> StructuredIntent:
    """Sub-200ms structured intent classifier combining fast Structured Outputs with resilient fallback."""
    deterministic = extract_deterministic_intent(user_text, recent_context, active_visual)
    if deterministic.intent != IntentType.CHAT:
        return deterministic

    low = user_text.strip().lower()
    if (
        not allow_cloud
        or os.getenv("KNOWLY_OFFLINE") == "1"
        or any(
            low.startswith(g)
            for g in (
                "привет",
                "здравств",
                "добрый день",
                "добрый вечер",
                "что ты умеешь",
                "кто ты",
            )
        )
    ):
        return deterministic

    try:
        llm_intent = await _call_llm_classifier(
            user_text,
            recent_context=recent_context,
            active_visual=active_visual,
            timeout_seconds=timeout_ms / 1000.0,
        )
        if not llm_intent.entity and deterministic.entity:
            llm_intent.entity = deterministic.entity
        return llm_intent
    except Exception as exc:
        _log.debug("Reflex Gate fast LLM bypassed or timed out (%s), using deterministic rule", exc)
        return deterministic
