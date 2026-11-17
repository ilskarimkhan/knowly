"""app/reflex_gate.py - Level 1 Fast Semantic Intent Classifier (Reflex Gate).

Provides sub-200ms structured intent extraction using fast NLU models (Groq Llama 3.3 70B /
Gemini 2.5 Flash) with deterministic fallback for offline or high-latency scenarios.
"""

from __future__ import annotations

import asyncio
import json
import logging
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


def extract_deterministic_intent(
    user_text: str,
    recent_context: str = "",
    active_visual: Any = None,
) -> StructuredIntent:
    """Fast, zero-latency rule-based classifier used as primary filter and resilient fallback."""
    clean = user_text.strip()
    low = clean.lower()

    # Detect visual entity
    from app.session_context import detect_visual_entity

    entity = detect_visual_entity(clean)
    if not entity and active_visual and isinstance(active_visual, dict):
        entity = active_visual.get("entity", "")

    # 1. Complex multi-step agentic signals
    has_url = bool(re.search(r"https?://[^\s]+", clean))
    is_compound = any(
        conj in low
        for conj in (
            "если изменилось",
            "если обновилось",
            "и составь конспект",
            "и добавь в календарь",
            "и спланируй",
            "а потом сделай",
            "затем создай",
        )
    )
    if has_url and is_compound:
        m_url = re.search(r"https?://[^\s]+", clean)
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
        m_url = re.search(r"https?://[^\s]+", clean)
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
    ) and any(kw in low for kw in ("завтра", "сегодня", "минут", "мин", ":00", "в ", "на ")):
        subj = "Общее"
        for candidate_subj in ("математик", "физик", "биолог", "хим", "информатик", "язык"):
            if candidate_subj in low:
                subj = candidate_subj.capitalize()
                break
        return StructuredIntent(
            intent=IntentType.CREATE_TASK,
            confidence=0.9,
            attributes={"title": clean, "subject": subj},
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

    # Default: conversational chat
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
    """Calls fast LLM to parse user query into a validated StructuredIntent."""
    from app.ai_router import FreeAIRouter

    router = FreeAIRouter()

    system_prompt = (
        "You are the Reflex Gate of Knowly AI assistant. Your job is to classify user queries into structured JSON.\n"
        "Available intent types:\n"
        "- 'chat': casual greeting, capabilities, conversation\n"
        "- 'socratic_step': requests to solve, explain, or guide through a homework/academic problem\n"
        "- 'create_task': schedule a study slot or task with deadline\n"
        "- 'generate_visual': draw, create 2D diagram, schematic, or educational visual\n"
        "- 'modify_visual': modify or change an existing visual (e.g. change color, add vector/friction)\n"
        "- 'research': search or compile research report from sources\n"
        "- 'watch_web': track changes on a webpage URL\n"
        "- 'travel_choice': compare hotels, transport, coworiking, or devices\n"
        "- 'complex_agentic': multi-step task involving 2+ actions (e.g. check website, create task, AND make notes)\n\n"
        "Output ONLY raw JSON matching this schema:\n"
        "{\n"
        '  "intent": "chat" | "socratic_step" | "create_task" | "generate_visual" | "modify_visual" | "research" | "watch_web" | "travel_choice" | "complex_agentic",\n'
        '  "confidence": 0.0 to 1.0,\n'
        '  "entity": "train" | "car" | "cell" | "pendulum" | "physics_object" | "",\n'
        '  "attributes": {"color": "#HEX", "url": "http...", "subject": "Math", ...},\n'
        '  "is_modification": true | false,\n'
        '  "requires_agentic_loop": true | false\n'
        "}"
    )

    ctx_info = f"Recent context:\n{recent_context}\n" if recent_context else ""
    visual_info = f"Active visual: {active_visual}\n" if active_visual else ""
    user_msg = f"{ctx_info}{visual_info}User input: {user_text}"

    async with asyncio.timeout(timeout_seconds):
        raw_resp = await router.chat_or_code(
            user_msg, system_prompt=system_prompt, temperature=0.1, role="fast_nlu"
        )
        # Parse JSON
        m_json = re.search(r"\{[\s\S]*\}", raw_resp)
        if m_json:
            parsed = json.loads(m_json.group(0))
            return StructuredIntent(**parsed)
    raise ValueError("Failed to parse LLM classifier response")


async def classify_intent_fast(
    user_text: str,
    recent_context: str = "",
    active_visual: Any = None,
    timeout_ms: int = 350,
) -> StructuredIntent:
    """Sub-200ms structured intent classifier combining fast LLM with resilient deterministic fallback."""
    # 1. Fast deterministic check first for unambiguous patterns (<1ms)
    deterministic = extract_deterministic_intent(user_text, recent_context, active_visual)
    if deterministic.intent != IntentType.CHAT:
        return deterministic

    low = user_text.strip().lower()
    if any(
        low.startswith(g)
        for g in ("привет", "здравств", "добрый день", "добрый вечер", "что ты умеешь", "кто ты")
    ):
        return deterministic

    # 2. Try fast LLM classifier for ambiguous/informal phrasing if within timeout
    try:
        llm_intent = await _call_llm_classifier(
            user_text,
            recent_context=recent_context,
            active_visual=active_visual,
            timeout_seconds=timeout_ms / 1000.0,
        )
        # Preserve coreference entity if active_visual was present
        if not llm_intent.entity and deterministic.entity:
            llm_intent.entity = deterministic.entity
        return llm_intent
    except Exception as exc:
        _log.debug("Reflex Gate fast LLM bypassed or timed out (%s), using deterministic rule", exc)
        return deterministic
