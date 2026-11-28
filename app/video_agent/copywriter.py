"""app/video_agent/copywriter.py - Zero-slop LaunchCopywriter transforming raw user notes into punchy Apple/Anthropic copy."""

from __future__ import annotations

import logging
import os
import re

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from app.video_agent.schemas import CreativeBrief, tighten_headline

load_dotenv()

_log = logging.getLogger("knowly.video_agent.copywriter")

COPYWRITER_SYSTEM_PROMPT = """Ты ведущий бренд-копирайтер уровня Apple, Anthropic и Linear.
Преврати сырые слова пользователя о продукте в острый, кинематографичный, грамматически безупречный сценарий Product Launch.

ЖЕЛЕЗНЫЕ ЗАПРЕТЫ (НАРУШЕНИЕ = БРАК):
1. НИКАКОГО сырого разговорного мусора и обрывков речи: запрещены «в общем», «типа», «как бы», «короче», нумерация «1.», обрезанные фразы.
2. НИКАКИХ чужих примеров (например, не пиши про «домашки» или «конспекты», если продукт не про учёбу).
3. 100% ЕДИНЫЙ ЯЗЫК: если `language == 'ru'`, ВСЕ бейджи, подписи кнопок, заголовки интерфейса, графиков и категорий ТОЛЬКО на чистом русском языке. Никаких случайных английских слов вроде AUTO, DOCS, DATA, WORKFLOW, PRODUCT LAUNCH, VISUAL CHART OUTPUT, workspace / studio!
4. МАКСИМАЛЬНАЯ ЛАКОНИЧНОСТЬ:
   - Любой `headline`: строго 2–5 ёмких слов (6 слов максимум только в самом хуке).
   - `masked_type_word`: строго 1–2 мощных слова капсом (например: «ФОКУС», «ЯСНОСТЬ», «СКОРОСТЬ»).
   - НИКАКИХ выдуманных цифр и процентов, если пользователь их не назвал.
"""


class RapidBeatCopy(BaseModel):
    text: str
    accent_word: str = ""


class LaunchCopyDeck(BaseModel):
    product_name: str
    hook_eyebrow: str
    hook_headline: str
    hook_accent_word: str = ""
    hook_subline: str
    broll_1_headline: str
    broll_1_accent: str = ""
    broll_1_query: str = "minimalist architecture light shadow cinema"
    masked_type_word: str
    masked_type_subline: str
    reveal_eyebrow: str
    reveal_headline: str
    reveal_accent: str = ""
    reveal_subline: str
    ui_headline: str
    ui_accent: str = ""
    ui_workspace_label: str
    ui_action_label: str
    ui_chart_label: str
    ui_prompt: str
    ui_output_title: str
    ui_output_bullets: list[str] = Field(default_factory=list)
    rapid_beats: list[RapidBeatCopy] = Field(default_factory=list)
    broll_2_headline: str
    broll_2_accent: str = ""
    broll_2_query: str = "person typing laptop warm moody studio"
    contrast_headline: str
    contrast_accent: str = ""
    before_label: str
    before_lines: list[str] = Field(default_factory=list)
    after_label: str
    after_lines: list[str] = Field(default_factory=list)
    cta_text: str
    cta_subtext: str


_RAW_FILLER_RX = re.compile(
    r"(?:^\s*\d+[.)]\s*|\bв\s+общем\b|\bтипа\b|\bкак\s+бы\b|\bкороче\b|\bну\s+то\s+есть\b|\bда[её]т\s+воз\b|"
    r"\bв\s+принципе\b|\bзнаешь\b|\bслушай\b|\bсделай\s+(?:launch|лаунч)?\s*видео\b|\bдля\s+(?:ai|ии)[- ]?(?:инструмента|сервиса)\b)",
    re.IGNORECASE,
)


def strip_raw_speech_fillers(text: str) -> str:
    """Removes conversational filler words, numbering, and truncated garbage cleanly."""
    cleaned = _RAW_FILLER_RX.sub(" ", str(text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.;:!?—-")
    if cleaned and cleaned[0].islower():
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned


def _pick_accent(headline: str, fallback: str = "") -> str:
    words = [w.strip(".,!?:;«»\"'") for w in headline.split() if w.strip(".,!?:;«»\"'")]
    if not words:
        return fallback
    long_w = [w for w in words if len(w) >= 4]
    return long_w[-1] if long_w else words[-1]


def _clean_feature_phrases(brief: CreativeBrief) -> list[str]:
    out: list[str] = []
    for raw in brief.key_features:
        c = strip_raw_speech_fillers(raw)
        if not c or len(c.split()) < 2:
            continue
        out.append(tighten_headline(c, max_words=4))
    return out[:3]


def _build_clean_fallback_copy(brief: CreativeBrief) -> LaunchCopyDeck:
    """High-craft deterministic fallback copy tailored strictly to brief.product_name (zero Knowly leakage)."""
    prod = strip_raw_speech_fillers(brief.product_name) or "Продукт"
    is_en = brief.language.lower().startswith("en")
    feats = _clean_feature_phrases(brief)

    raw_pitch = strip_raw_speech_fillers(brief.one_line_pitch)
    f1 = (
        feats[0]
        if len(feats) >= 1
        else ("Понимает ваш контекст" if not is_en else "Understands your context")
    )
    f2 = (
        feats[1]
        if len(feats) >= 2
        else ("Собирает знания воедино" if not is_en else "Organizes knowledge cleanly")
    )
    f3 = (
        feats[2]
        if len(feats) >= 3
        else ("Снимает рутину задач" if not is_en else "Automates daily routine")
    )

    if is_en:
        return LaunchCopyDeck(
            product_name=prod,
            hook_eyebrow="NEW RELEASE",
            hook_headline=tighten_headline(f"Meet {prod}. Focus deeper.", 5),
            hook_accent_word="deeper",
            hook_subline=tighten_headline(raw_pitch or f"{prod} turns context into clarity", 8),
            broll_1_headline="Less noise. More signal.",
            broll_1_accent="signal",
            broll_1_query="minimalist dark desk architecture light shadow",
            masked_type_word="CLARITY",
            masked_type_subline="Built around how you actually work",
            reveal_eyebrow="INTELLIGENCE",
            reveal_headline=tighten_headline(f"{prod} connects every detail", 4),
            reveal_accent=prod,
            reveal_subline=tighten_headline(f"{f1} · {f2}", 8),
            ui_headline="From intent to result",
            ui_accent="result",
            ui_workspace_label=f"{prod.lower()} / workspace",
            ui_action_label="Run",
            ui_chart_label="Workflow efficiency",
            ui_prompt=tighten_headline(f"Synthesize notes and automate {f3.lower()}", 7),
            ui_output_title=f"{prod} — Ready Workspace",
            ui_output_bullets=[f1, f2, f3],
            rapid_beats=[
                RapidBeatCopy(text=f1, accent_word=_pick_accent(f1)),
                RapidBeatCopy(text=f2, accent_word=_pick_accent(f2)),
                RapidBeatCopy(text=f3, accent_word=_pick_accent(f3)),
            ],
            broll_2_headline="Built for quiet speed",
            broll_2_accent="speed",
            broll_2_query="modern studio glass light refraction",
            contrast_headline="From clutter to flow",
            contrast_accent="flow",
            before_label="Before",
            before_lines=["Scattered tabs and notes", "Manual sorting every day", "Broken context"],
            after_label=f"With {prod}",
            after_lines=[f1, f2, f3],
            cta_text=brief.cta_text or "Start Today",
            cta_subtext=f"Discover {prod}",
        )

    hook_h = tighten_headline(f"{prod} меняет ритм работы", 5)
    return LaunchCopyDeck(
        product_name=prod,
        hook_eyebrow="ПРЕМЬЕРА",
        hook_headline=hook_h,
        hook_accent_word="ритм",
        hook_subline=tighten_headline(
            raw_pitch or f"Понимание контекста и автоматизация для {prod}", 8
        ),
        broll_1_headline="Меньше шума. Больше смысла.",
        broll_1_accent="смысла",
        broll_1_query="minimalist architecture light shadow modern",
        masked_type_word="ЯСНОСТЬ",
        masked_type_subline="Когда инструмент работает с вашим контекстом",
        reveal_eyebrow="НОВЫЙ ПОДХОД",
        reveal_headline=tighten_headline(f"Представляем {prod}", 4),
        reveal_accent=prod,
        reveal_subline=tighten_headline(f"{f1} и порядок в делах", 8),
        ui_headline="От идеи до результата",
        ui_accent="результата",
        ui_workspace_label=f"{prod} · рабочее пространство",
        ui_action_label="Запустить",
        ui_chart_label="Ритм и продуктивность",
        ui_prompt=tighten_headline(f"{prod}: систематизируй задачи и убери рутину", 7),
        ui_output_title=f"{prod} — Единый поток",
        ui_output_bullets=[f1, f2, f3],
        rapid_beats=[
            RapidBeatCopy(text=f1, accent_word=_pick_accent(f1)),
            RapidBeatCopy(text=f2, accent_word=_pick_accent(f2)),
            RapidBeatCopy(text=f3, accent_word=_pick_accent(f3)),
        ],
        broll_2_headline="Время снова ваше",
        broll_2_accent="ваше",
        broll_2_query="calm minimalist desk sunlight coffee studio",
        contrast_headline="До и после",
        contrast_accent="после",
        before_label="Раньше",
        before_lines=[
            "Десятки разрозненных заметок",
            "Ручная рутина каждый день",
            "Потерянный контекст",
        ],
        after_label=f"С {prod}",
        after_lines=[f1, f2, f3],
        cta_text=strip_raw_speech_fillers(brief.cta_text) or "Попробовать сейчас",
        cta_subtext=f"Открыть {prod}",
    )


def _sanitize_deck(deck: LaunchCopyDeck, brief: CreativeBrief) -> LaunchCopyDeck:
    deck.product_name = (
        strip_raw_speech_fillers(deck.product_name) or brief.product_name or "Продукт"
    )
    deck.hook_eyebrow = strip_raw_speech_fillers(deck.hook_eyebrow)[:28]
    deck.hook_headline = tighten_headline(strip_raw_speech_fillers(deck.hook_headline), 5)
    deck.hook_subline = tighten_headline(strip_raw_speech_fillers(deck.hook_subline), 8)
    deck.broll_1_headline = tighten_headline(strip_raw_speech_fillers(deck.broll_1_headline), 4)
    deck.masked_type_word = tighten_headline(
        strip_raw_speech_fillers(deck.masked_type_word), 2
    ).upper()
    deck.masked_type_subline = tighten_headline(
        strip_raw_speech_fillers(deck.masked_type_subline), 8
    )
    deck.reveal_eyebrow = strip_raw_speech_fillers(deck.reveal_eyebrow)[:28]
    deck.reveal_headline = tighten_headline(strip_raw_speech_fillers(deck.reveal_headline), 4)
    deck.reveal_subline = tighten_headline(strip_raw_speech_fillers(deck.reveal_subline), 8)
    deck.ui_headline = tighten_headline(strip_raw_speech_fillers(deck.ui_headline), 4)
    deck.ui_prompt = tighten_headline(strip_raw_speech_fillers(deck.ui_prompt), 7)
    deck.ui_output_title = strip_raw_speech_fillers(deck.ui_output_title)[:44]
    deck.ui_output_bullets = [
        tighten_headline(strip_raw_speech_fillers(b), 5)
        for b in deck.ui_output_bullets[:3]
        if strip_raw_speech_fillers(b)
    ]
    cleaned_beats: list[RapidBeatCopy] = []
    for rb in deck.rapid_beats[:4]:
        txt = tighten_headline(strip_raw_speech_fillers(rb.text), 4)
        if txt:
            cleaned_beats.append(
                RapidBeatCopy(text=txt, accent_word=rb.accent_word or _pick_accent(txt))
            )
    deck.rapid_beats = cleaned_beats
    deck.broll_2_headline = tighten_headline(strip_raw_speech_fillers(deck.broll_2_headline), 4)
    deck.contrast_headline = tighten_headline(strip_raw_speech_fillers(deck.contrast_headline), 4)
    deck.before_lines = [
        tighten_headline(strip_raw_speech_fillers(x), 5) for x in deck.before_lines[:3] if x.strip()
    ]
    deck.after_lines = [
        tighten_headline(strip_raw_speech_fillers(x), 5) for x in deck.after_lines[:3] if x.strip()
    ]
    deck.cta_text = tighten_headline(strip_raw_speech_fillers(deck.cta_text), 4)
    deck.cta_subtext = tighten_headline(strip_raw_speech_fillers(deck.cta_subtext), 4)

    # Guarantee localized Russian UI chrome when language == 'ru'
    if brief.language.lower().startswith("ru"):
        for attr, default_ru in (
            ("hook_eyebrow", "ПРЕМЬЕРА"),
            ("reveal_eyebrow", "НОВЫЙ ПОДХОД"),
            ("ui_workspace_label", f"{deck.product_name} · рабочее пространство"),
            ("ui_action_label", "Запустить"),
            ("ui_chart_label", "Динамика результата"),
            ("before_label", "Раньше"),
            ("after_label", f"С {deck.product_name}"),
        ):
            val = str(getattr(deck, attr) or "")
            if not val or any(
                bad in val.lower()
                for bad in (
                    "auto",
                    "docs",
                    "data",
                    "workflow",
                    "product launch",
                    "visual chart",
                    "workspace / studio",
                )
            ):
                setattr(deck, attr, default_ru)

    # Apply explicit scene_1 headline override if user requested a specific slogan
    for note in brief.user_notes:
        if note.startswith("scene_1_headline="):
            deck.hook_headline = tighten_headline(note.split("=", 1)[1], 5)
            deck.hook_accent_word = _pick_accent(deck.hook_headline)

    return deck


async def generate_launch_copy_deck(brief: CreativeBrief) -> LaunchCopyDeck:
    """Rewrites raw user thoughts into sleek Apple/Anthropic launch copy via LLM + deterministic guard."""
    fallback = _build_clean_fallback_copy(brief)
    if os.getenv("KNOWLY_OFFLINE") == "1" or (
        not os.getenv("GEMINI_API_KEY") and not os.getenv("GROQ_API_KEY")
    ):
        return _sanitize_deck(fallback, brief)

    try:
        from app.ai_router import FreeAIRouter

        router = FreeAIRouter()
        prompt = (
            f"Product Name: {brief.product_name}\n"
            f"Pitch from user (may contain raw speech filler — CLEAN IT UP COMPLETELY): {brief.one_line_pitch}\n"
            f"Features from user: {brief.key_features}\n"
            f"CTA: {brief.cta_text or 'Попробовать сейчас'}\n"
            f"Language: {brief.language}\n"
            f"Style preset: {brief.visual_preset}\n\n"
            "Return LaunchCopyDeck JSON strictly in the target language with 2-5 word punchy headlines, "
            "cinematic English B-roll image search queries (broll_1_query, broll_2_query), and ZERO filler speech."
        )
        llm_deck = await router.chat_structured(
            LaunchCopyDeck,
            prompt=prompt,
            system_prompt=COPYWRITER_SYSTEM_PROMPT,
            role="reasoning_code",
            max_tokens=2200,
        )
        # Ensure we didn't drop bullets or rapid beats
        if len(llm_deck.rapid_beats) < 3:
            llm_deck.rapid_beats = fallback.rapid_beats
        if len(llm_deck.ui_output_bullets) < 3:
            llm_deck.ui_output_bullets = fallback.ui_output_bullets
        if len(llm_deck.before_lines) < 3:
            llm_deck.before_lines = fallback.before_lines
        if len(llm_deck.after_lines) < 3:
            llm_deck.after_lines = fallback.after_lines
        return _sanitize_deck(llm_deck, brief)
    except Exception as exc:
        _log.warning("LaunchCopywriter LLM fallback (%s): %s", brief.product_name, exc)
        return _sanitize_deck(fallback, brief)
