"""app/video_agent/copywriter.py - Sterile 0%-slop LaunchCopywriter with grammatical completeness guard."""

from __future__ import annotations

import logging
import os
import re
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from app.video_agent.schemas import (
    AI_SLOP_STOPWORDS,
    CreativeBrief,
    is_grammatically_complete_phrase,
    tighten_headline,
)

load_dotenv()

_log = logging.getLogger("knowly.video_agent.copywriter")

COPYWRITER_SYSTEM_PROMPT = """Ты ведущий бренд-копирайтер уровня Apple, Stripe и Linear.
Преврати бриф о продукте в живой, конкретный, кинематографичный сценарий без единого ИИ-штампа.

ЖЕЛЕЗНЫЕ ПРАВИЛА (НАРУШЕНИЕ = БРАК):
1. СТОП-ЛИСТ ИИ-СЛОПА И КЛИШЕ:
   - ЗАПРЕЩЕНЫ в экранном тексте (если не входят буквально в имя бренда): "AI", "ИИ", "нейросеть", "интеллектуальный", "мозг в облаке", "секрет раскрыт", "новый уровень", "клавиши в действии", "клавиши летят", "тесты бегут", "код живёт в темноте", "код в тёмном мониторе", "наш интеллект", "будущее уже здесь", "революция", "магия", "традиционный vs", "инновация", "То как", "В общем", "Типа", "Опишите задачу".
   - НИКАКИХ клишированных бейджей-пилюль, счётчиков секций и мелких серых лейблов! Поля `hook_eyebrow` и `reveal_eyebrow` ВСЕГДА оставляй пустыми `""`. Правило: 1 экран = 1 крупная чистая мысль (2–5 слов).
2. ГРАММАТИЧЕСКАЯ ЗАВЕРШЁННОСТЬ:
   - Каждый заголовок (`headline`) — строго 2–5 слов, ЗАКОНЧЕННАЯ сильная фраза! НИКОГДА не обрывай фразу на предлоге, союзе или числительном («в один», «на», «для», «с», «и», «без»).
   - `masked_type_word`: СТРОГО ОДНО слово длиной 3–9 букв капсом (пример: `"КОД"`, `"ФОКУС"`, `"РИТМ"`, `"СКОРОСТЬ"`, `"РЕЛИЗ"`, `"ТЕСТЫ"`). НИКАКИХ фраз из двух слов или длинных слов!
3. КОНКРЕТИКА И РЕЗУЛЬТАТ:
   - Пиши по-человечески: «Чистый код без рутины», «От идеи до релиза», «Тесты готовы сразу», «Фокус на архитектуре».
   - Запрещены бренды-конкуренты (Claude, Anthropic, OpenAI, ChatGPT, Apple, Google).
4. ДОМЕННЫЙ МАКЕТ:
   - `ui_prompt` — реальный короткий запрос пользователя строго по теме ролика (НИКОГДА не выдумывай FastAPI/JWT, если пользователь не просил бэкенд-API).
   - Для темы программирования/разработки, только если уместно: `ui_output_mode = "code_preview"`, реальные 4–5 строк кода без placeholder-комментариев (`# pytest placeholder`, `TODO`).
   - Для всех остальных тем и концепций: `ui_output_mode = "chart_metrics"`.
   - НИКОГДА не вставляй синтаксис кода (`from ... import`, `def `, `=>`) в обычные маркетинговые буллиты (`ui_output_bullets`, `after_lines`).
5. ДОМЕННЫЕ B-ROLL ЗАПРОСЫ (3 штуки: `broll_1_query`, `broll_2_query`, `broll_3_query`):
   - На английском, строго без комнат/кроватей/интерьеров (напр. `"developer coding dark monitor crisp"`, `"mechanical keyboard typing close up"`, `"dark glass geometric architecture macro"`).
"""

_DOMAIN_BROLL_DEFAULTS: dict[str, tuple[str, str, str]] = {
    "ai_coding": (
        "developer coding laptop dark studio",
        "hands typing mechanical keyboard close up",
        "abstract glowing data waves dark",
    ),
    "analytics": (
        "abstract glowing data waves dark",
        "modern glass architecture reflection minimal",
        "minimalist workstation laptop crisp desk",
    ),
    "productivity": (
        "hands typing mechanical keyboard close up",
        "modern glass architecture reflection minimal",
        "futuristic light trails dark motion",
    ),
}


def infer_product_domain(brief: CreativeBrief) -> Literal["ai_coding", "analytics", "productivity"]:
    text = f"{brief.product_name} {brief.topic_title} {brief.one_line_pitch} {' '.join(brief.key_features)} {' '.join(brief.user_notes)}".lower()
    if any(
        k in text
        for k in (
            "код",
            "code",
            "vibe",
            "ide",
            "cli",
            "разработ",
            "программ",
            "python",
            "api",
            "репозитор",
            "git",
            "автотест",
            "софт",
            "dev",
            "sdk",
            "скрипт",
            "архитектур",
            "автокомплит",
        )
    ):
        return "ai_coding"
    if any(
        k in text
        for k in (
            "аналит",
            "финанс",
            "метрик",
            "график",
            "отчёт",
            "отчет",
            "учёб",
            "учеб",
            "лекц",
            "конспект",
            "pdf",
            "экзамен",
        )
    ):
        return "analytics"
    return "productivity"


class RapidBeatCopy(BaseModel):
    text: str
    accent_word: str = ""


class LaunchCopyDeck(BaseModel):
    product_name: str
    hook_eyebrow: str = ""
    hook_headline: str
    hook_accent_word: str = ""
    hook_subline: str
    broll_1_headline: str
    broll_1_accent: str = ""
    broll_1_query: str = "developer coding laptop dark studio"
    masked_type_word: str = "КОД"
    masked_type_subline: str = ""
    reveal_eyebrow: str = ""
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
    ui_output_mode: Literal["code_preview", "chart_metrics"] = "chart_metrics"
    ui_output_bullets: list[str] = Field(default_factory=list)
    ui_code_lines: list[str] = Field(default_factory=list)
    ui_status_badge: str = ""
    rapid_beats: list[RapidBeatCopy] = Field(default_factory=list)
    montage_words: list[str] = Field(default_factory=list)
    broll_2_headline: str
    broll_2_accent: str = ""
    broll_2_query: str = "hands typing mechanical keyboard close up"
    broll_3_query: str = "abstract glowing data waves dark"
    contrast_headline: str
    contrast_accent: str = ""
    before_label: str
    before_lines: list[str] = Field(default_factory=list)
    after_label: str
    after_lines: list[str] = Field(default_factory=list)
    cta_text: str
    cta_subtext: str


_RAW_FILLER_RX = re.compile(
    r"(?:^\s*\d+[.)]\s*|^\s*то\s+как\b|\bто\s+как\b|\bв\s+общем\b|\bтипа\b|\bкак\s+бы\b|\bкороче\b|"
    r"\bну\s+то\s+есть\b|\bда[её]т\s+воз\b|\bв\s+принципе\b|\bзнаешь\b|\bслушай\b|"
    r"\bсразу\s+рендери\b|\bбез\s+вопросов\b|\bопишите\s+задачу\b|"
    r"\b(?:16\s*[:/]\s*9|9\s*[:/]\s*16|1\s*[:/]\s*1)\b|"
    r"\bдля\s+(?:reels|рилс|shorts|шортс)\b|"
    r"\bсделай\s+(?:launch|лаунч)?[- ]?(?:видео|ролик|видос)\b|"
    r"\bдля\s+(?:сервиса|инструмента|продукта)\b)",
    re.IGNORECASE,
)

_COMPETITOR_NAMES = ("Claude", "Anthropic", "OpenAI", "ChatGPT", "Apple", "Google")
_GENERIC_BROLL_RX = re.compile(
    r"(?i)\b(room|bedroom|bed|apartment|interior|hotel|sofa|couch|kitchen|living|furniture)\b"
)


def _strip_ai_slop_words(text: str, brief: CreativeBrief) -> str:
    res = str(text or "")
    prod_low = (brief.product_name or "").strip().lower()
    prod_has_ai = bool(re.search(r"\b(?:ai|ии)\b", prod_low))
    for stop in AI_SLOP_STOPWORDS:
        res = re.sub(re.escape(stop) + r"\w*", "", res, flags=re.IGNORECASE)
    if not prod_has_ai:
        res = re.sub(r"(?<![a-zA-Z])AI[- ]?", "", res, flags=re.IGNORECASE)
        res = re.sub(r"(?<![а-яА-ЯёЁ])ИИ[- ]?", "", res, flags=re.IGNORECASE)
    res = re.sub(r"\s+", " ", res).strip(" ,.;:!?—-")
    if res and res[0].islower():
        res = res[0].upper() + res[1:]
    return res


def strip_raw_speech_fillers(text: str) -> str:
    """Removes conversational filler words, numbering, and truncated garbage cleanly."""
    cleaned = _RAW_FILLER_RX.sub(" ", str(text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.;:!?—-")
    cleaned = re.sub(r"\b(?:про|для|и|или|в|на|с|к)$", "", cleaned, flags=re.IGNORECASE).strip(
        " ,.;:!?—-"
    )
    if cleaned and cleaned[0].islower():
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned


def _strip_competitor_brands(text: str, brief: CreativeBrief) -> str:
    notes_low = f"{brief.one_line_pitch} {' '.join(brief.user_notes)}".lower()
    if any(k in notes_low for k in ("сравни", "vs", "против", "бенчмарк", "benchmark")):
        return text
    prod_low = (brief.product_name or "").strip().lower()
    res = text
    for brand in _COMPETITOR_NAMES:
        if brand.lower() in prod_low:
            continue
        res = re.sub(rf"\b{re.escape(brand)}(?:[- ]подобн\w*)?\b", "", res, flags=re.IGNORECASE)
    res = re.sub(r"\s+", " ", res).strip(" ,.;:!?—-")
    if res and res[0].islower():
        res = res[0].upper() + res[1:]
    return res


def _clean_phrase(text: str, brief: CreativeBrief, max_words: int, fallback: str) -> str:
    step1 = _strip_ai_slop_words(
        _strip_competitor_brands(strip_raw_speech_fillers(text), brief), brief
    )
    if not step1 or len(step1.split()) < 2:
        return tighten_headline(fallback, max_words=max_words)
    clamped = tighten_headline(step1, max_words=max_words)
    if not clamped or len(clamped.split()) < 2 or not is_grammatically_complete_phrase(clamped):
        return tighten_headline(fallback, max_words=max_words)
    return clamped


def _clean_single_zoom_word(text: str, fallback: str = "ФОКУС") -> str:
    words = [re.sub(r"[^A-Za-zА-Яа-яЁё0-9-]", "", w) for w in str(text or "").split()]
    for w in words:
        if 3 <= len(w) <= 9 and w.lower() not in ("интеллект", "нейросеть", "магия"):
            return w.upper()
    return fallback.upper()


def _pick_accent(headline: str, fallback: str = "") -> str:
    words = [w.strip(".,!?:;«»\"'") for w in headline.split() if w.strip(".,!?:;«»\"'")]
    if not words:
        return fallback
    long_w = [w for w in words if len(w) >= 4]
    return long_w[-1] if long_w else words[-1]


def _clean_feature_phrases(brief: CreativeBrief) -> list[str]:
    out: list[str] = []
    for raw in brief.key_features:
        c = _strip_ai_slop_words(
            _strip_competitor_brands(strip_raw_speech_fillers(raw), brief), brief
        )
        clamped = tighten_headline(c, max_words=4)
        if not clamped or len(clamped.split()) < 2 or not is_grammatically_complete_phrase(clamped):
            continue
        out.append(clamped)
    return out[:3]


def _default_code_lines(prod: str) -> list[str]:
    slug = re.sub(r"[^a-zA-Z0-9_]", "", prod.lower()) or "studio"
    return [
        f"import {{ compileScene }} from './{slug}';",
        "const draft = await compileScene(brief);",
        "const checks = await verifyLayout(draft);",
        "export const release = publish(checks);",
    ]


def _build_clean_fallback_copy(brief: CreativeBrief) -> LaunchCopyDeck:
    """High-craft deterministic fallback copy tailored strictly to product domain with zero slop."""
    prod = (
        _strip_ai_slop_words(
            _strip_competitor_brands(strip_raw_speech_fillers(brief.product_name), brief), brief
        )
        or "Продукт"
    )
    is_en = brief.language.lower().startswith("en")
    domain = infer_product_domain(brief)
    feats = _clean_feature_phrases(brief)
    q1, q2, q3 = _DOMAIN_BROLL_DEFAULTS[domain]

    raw_pitch = _strip_ai_slop_words(
        _strip_competitor_brands(strip_raw_speech_fillers(brief.one_line_pitch), brief), brief
    )
    if domain == "ai_coding":
        default_feats = (
            ["Clear system intent", "Rapid working prototypes", "Verified clean output"]
            if is_en
            else [
                "От замысла к прототипу",
                "Живой диалог со средой",
                "Проверенный рабочий результат",
            ]
        )
        ui_mode: Literal["code_preview", "chart_metrics"] = "code_preview"
        ui_prompt_def = (
            f"Build an interactive release dashboard for {prod}"
            if is_en
            else f"Собери интерактивный интерфейс для {prod}"
        )
        code_lines = _default_code_lines(prod)
        status_badge = "✓ Tests passed" if is_en else "✓ Тесты пройдены"
    elif domain == "analytics":
        default_feats = (
            ["Structured metrics instantly", "Clear visual trends", "Zero manual reporting"]
            if is_en
            else [
                "Структура метрик за секунды",
                "Наглядная динамика роста",
                "Отчёты без ручной сборки",
            ]
        )
        ui_mode = "chart_metrics"
        ui_prompt_def = (
            "Build Q4 growth metrics summary"
            if is_en
            else "Построй отчёт по ключевым метрикам за квартал"
        )
        code_lines = []
        status_badge = ""
    else:
        default_feats = (
            ["Understands full context", "Organizes knowledge cleanly", "Eliminates daily routine"]
            if is_en
            else ["Понимает полный контекст", "Наводит порядок в задачах", "Снимает рутину релиза"]
        )
        ui_mode = "chart_metrics"
        ui_prompt_def = (
            f"Structure project milestones for {prod}"
            if is_en
            else f"Разбей релиз {prod} на чёткие этапы"
        )
        code_lines = []
        status_badge = ""

    f1 = feats[0] if len(feats) >= 1 else default_feats[0]
    f2 = feats[1] if len(feats) >= 2 else default_feats[1]
    f3 = feats[2] if len(feats) >= 3 else default_feats[2]

    if is_en:
        return LaunchCopyDeck(
            product_name=prod,
            hook_eyebrow="",
            hook_headline=tighten_headline(f"Meet {prod}. Ship faster.", 5),
            hook_accent_word="faster",
            hook_subline=tighten_headline(
                raw_pitch or f"{prod} turns intent into clean execution", 8
            ),
            broll_1_headline="Precision in motion",
            broll_1_accent="motion",
            broll_1_query=q1,
            masked_type_word="BUILD" if domain == "ai_coding" else "FOCUS",
            masked_type_subline="Built around your real engineering flow",
            reveal_eyebrow="01 · ARCHITECTURE",
            reveal_headline=tighten_headline(f"{prod} connects every module", 4),
            reveal_accent=prod,
            reveal_subline=tighten_headline(f"{f1} · {f2}", 8),
            ui_headline="From prompt to tested code"
            if domain == "ai_coding"
            else "From idea to result",
            ui_accent="code" if domain == "ai_coding" else "result",
            ui_workspace_label=f"{prod.lower()} / workspace",
            ui_action_label="Run",
            ui_chart_label="Metrics trend",
            ui_prompt=ui_prompt_def,
            ui_output_title=f"{prod} · Output",
            ui_output_mode=ui_mode,
            ui_output_bullets=[f1, f2, f3],
            ui_code_lines=code_lines,
            ui_status_badge=status_badge,
            rapid_beats=[
                RapidBeatCopy(text=f1, accent_word=_pick_accent(f1)),
                RapidBeatCopy(text=f2, accent_word=_pick_accent(f2)),
                RapidBeatCopy(text=f3, accent_word=_pick_accent(f3)),
            ],
            montage_words=["CONTEXT", "SPEED", "SHIP"],
            broll_2_headline="Built for quiet speed",
            broll_2_accent="speed",
            broll_2_query=q2,
            broll_3_query=q3,
            contrast_headline="Before and after",
            contrast_accent="after",
            before_label="Before",
            before_lines=[
                "Manual boilerplate work",
                "Broken context across files",
                "Slow review cycles",
            ],
            after_label=f"With {prod}",
            after_lines=[f1, f2, f3],
            cta_text=brief.cta_text or "Start Today",
            cta_subtext=f"Try {prod}",
        )

    return LaunchCopyDeck(
        product_name=prod,
        hook_eyebrow="",
        hook_headline=tighten_headline(f"{prod} ускоряет каждый релиз", 5)
        if domain == "ai_coding"
        else tighten_headline(f"{prod} меняет ритм работы", 5),
        hook_accent_word="релиз" if domain == "ai_coding" else "ритм",
        hook_subline=tighten_headline(
            raw_pitch or f"Точная архитектура и быстрая сборка для {prod}", 8
        ),
        broll_1_headline="Фокус на архитектуре"
        if domain == "ai_coding"
        else "Меньше шума. Больше дела.",
        broll_1_accent="архитектуре" if domain == "ai_coding" else "дела",
        broll_1_query=q1,
        masked_type_word="РЕЛИЗ" if domain == "ai_coding" else "ФОКУС",
        masked_type_subline="Система видит весь проект целиком"
        if domain == "ai_coding"
        else "Когда инструмент держит весь контекст",
        reveal_eyebrow="АРХИТЕКТУРА" if domain == "ai_coding" else "ПОДХОД",
        reveal_headline=tighten_headline(f"{prod} держит весь контекст", 5),
        reveal_accent=prod,
        reveal_subline=tighten_headline(f"{f1} без лишних правок", 8),
        ui_headline="От задачи до готового кода"
        if domain == "ai_coding"
        else "От идеи до результата",
        ui_accent="кода" if domain == "ai_coding" else "результата",
        ui_workspace_label=f"{prod} · среда разработки"
        if domain == "ai_coding"
        else f"{prod} · рабочая среда",
        ui_action_label="Собрать" if domain == "ai_coding" else "Запустить",
        ui_chart_label="Динамика результата",
        ui_prompt=ui_prompt_def,
        ui_output_title=f"{prod} · Готовый модуль" if domain == "ai_coding" else f"{prod} · Итог",
        ui_output_mode=ui_mode,
        ui_output_bullets=[f1, f2, f3],
        ui_code_lines=code_lines,
        ui_status_badge=status_badge,
        rapid_beats=[
            RapidBeatCopy(text=f1, accent_word=_pick_accent(f1)),
            RapidBeatCopy(text=f2, accent_word=_pick_accent(f2)),
            RapidBeatCopy(text=f3, accent_word=_pick_accent(f3)),
        ],
        montage_words=["КОНТЕКСТ", "СКОРОСТЬ", "КОНТРОЛЬ"]
        if domain == "ai_coding"
        else ["ЯСНОСТЬ", "РИТМ", "РЕЗУЛЬТАТ"],
        broll_2_headline="Тесты готовы сразу" if domain == "ai_coding" else "Время снова ваше",
        broll_2_accent="сразу" if domain == "ai_coding" else "ваше",
        broll_2_query=q2,
        broll_3_query=q3,
        contrast_headline="Вчера и сегодня",
        contrast_accent="сегодня",
        before_label="Раньше",
        before_lines=[
            "Долгий разбор чужого кода"
            if domain == "ai_coding"
            else "Десятки разрозненных заметок",
            "Ручная сборка шаблонного кода"
            if domain == "ai_coding"
            else "Ручная рутина каждый день",
            "Потерянный контекст проекта",
        ],
        after_label=f"С {prod}",
        after_lines=[f1, f2, f3],
        cta_text=_clean_phrase(brief.cta_text, brief, 4, "Попробовать сейчас"),
        cta_subtext="НАЧНИТЕ СЕГОДНЯ",
    )


def _find_deck_violations(deck: LaunchCopyDeck, brief: CreativeBrief) -> list[str]:
    issues: list[str] = []
    prod_low = (brief.product_name or "").lower()
    prod_has_ai = bool(re.search(r"\b(?:ai|ии)\b", prod_low))

    fields = [
        ("hook_headline", deck.hook_headline),
        ("broll_1_headline", deck.broll_1_headline),
        ("reveal_headline", deck.reveal_headline),
        ("ui_headline", deck.ui_headline),
        ("broll_2_headline", deck.broll_2_headline),
        ("contrast_headline", deck.contrast_headline),
        ("hook_eyebrow", deck.hook_eyebrow),
        ("reveal_eyebrow", deck.reveal_eyebrow),
    ]
    for name, val in fields:
        low = (val or "").lower()
        for stop in AI_SLOP_STOPWORDS:
            if stop in low:
                issues.append(f"{name} contains AI slop {stop!r}")
        if not prod_has_ai and (
            re.search(r"(?<![a-z])ai(?![a-z])", low) or re.search(r"(?<![а-яё])ии(?![а-яё])", low)
        ):
            issues.append(f"{name} contains AI/ИИ outside product name")
        if "headline" in name and not is_grammatically_complete_phrase(val):
            issues.append(f"{name} ends with dangling word: {val!r}")

    mt_clean = re.sub(r"[^A-Za-zА-Яа-яЁё0-9-]", "", deck.masked_type_word.strip())
    if len(deck.masked_type_word.strip().split()) != 1 or not (3 <= len(mt_clean) <= 9):
        issues.append(f"masked_type_word must be 1 word (3-9 chars), got {deck.masked_type_word!r}")
    return issues


def _sanitize_deck(deck: LaunchCopyDeck, brief: CreativeBrief) -> LaunchCopyDeck:
    fallback = _build_clean_fallback_copy(brief)
    domain = infer_product_domain(brief)
    q1_def, q2_def, q3_def = _DOMAIN_BROLL_DEFAULTS[domain]

    deck.product_name = (
        _strip_ai_slop_words(
            _strip_competitor_brands(strip_raw_speech_fillers(deck.product_name), brief), brief
        )
        or fallback.product_name
    )
    # Strip cliche eyebrows completely
    hb = _strip_ai_slop_words(strip_raw_speech_fillers(deck.hook_eyebrow), brief)
    deck.hook_eyebrow = (
        "" if (not hb or any(s in hb.lower() for s in AI_SLOP_STOPWORDS)) else hb[:24]
    )
    rb = _strip_ai_slop_words(strip_raw_speech_fillers(deck.reveal_eyebrow), brief)
    deck.reveal_eyebrow = (
        fallback.reveal_eyebrow
        if (not rb or any(s in rb.lower() for s in AI_SLOP_STOPWORDS))
        else rb[:24]
    )

    deck.hook_headline = _clean_phrase(deck.hook_headline, brief, 5, fallback.hook_headline)
    deck.hook_subline = _clean_phrase(deck.hook_subline, brief, 8, fallback.hook_subline)
    deck.broll_1_headline = _clean_phrase(
        deck.broll_1_headline, brief, 4, fallback.broll_1_headline
    )

    if not deck.broll_1_query or _GENERIC_BROLL_RX.search(deck.broll_1_query):
        deck.broll_1_query = q1_def
    if not deck.broll_2_query or _GENERIC_BROLL_RX.search(deck.broll_2_query):
        deck.broll_2_query = q2_def
    if not deck.broll_3_query or _GENERIC_BROLL_RX.search(deck.broll_3_query):
        deck.broll_3_query = q3_def

    deck.masked_type_word = _clean_single_zoom_word(
        deck.masked_type_word, fallback=fallback.masked_type_word
    )
    deck.masked_type_subline = _clean_phrase(
        deck.masked_type_subline, brief, 8, fallback.masked_type_subline
    )
    deck.reveal_headline = _clean_phrase(deck.reveal_headline, brief, 4, fallback.reveal_headline)
    deck.reveal_subline = _clean_phrase(deck.reveal_subline, brief, 8, fallback.reveal_subline)
    deck.ui_headline = _clean_phrase(deck.ui_headline, brief, 5, fallback.ui_headline)

    clean_prompt = _strip_ai_slop_words(
        _strip_competitor_brands(strip_raw_speech_fillers(deck.ui_prompt), brief), brief
    )
    if (
        not clean_prompt
        or "опишите задачу" in clean_prompt.lower()
        or len(clean_prompt.split()) < 3
    ):
        deck.ui_prompt = fallback.ui_prompt
    else:
        deck.ui_prompt = tighten_headline(clean_prompt, 8)

    deck.ui_output_title = (
        _strip_ai_slop_words(
            _strip_competitor_brands(strip_raw_speech_fillers(deck.ui_output_title), brief), brief
        )[:44]
        or fallback.ui_output_title
    )
    if domain == "ai_coding":
        deck.ui_output_mode = "code_preview"
        if len(deck.ui_code_lines) < 3:
            deck.ui_code_lines = fallback.ui_code_lines
        deck.ui_status_badge = deck.ui_status_badge or fallback.ui_status_badge
    elif domain == "analytics":
        deck.ui_output_mode = "chart_metrics"

    clean_bullets: list[str] = []
    for idx, b in enumerate(deck.ui_output_bullets[:3]):
        fb_b = (
            fallback.ui_output_bullets[idx]
            if idx < len(fallback.ui_output_bullets)
            else "Точный результат"
        )
        clean_bullets.append(_clean_phrase(b, brief, 5, fb_b))
    deck.ui_output_bullets = clean_bullets or fallback.ui_output_bullets

    cleaned_beats: list[RapidBeatCopy] = []
    for idx, rb_item in enumerate(deck.rapid_beats[:4]):
        fb_txt = (
            fallback.rapid_beats[idx].text
            if idx < len(fallback.rapid_beats)
            else fallback.rapid_beats[-1].text
        )
        txt = _clean_phrase(rb_item.text, brief, 4, fb_txt)
        acc = (
            rb_item.accent_word
            if (rb_item.accent_word and rb_item.accent_word in txt)
            else _pick_accent(txt)
        )
        cleaned_beats.append(RapidBeatCopy(text=txt, accent_word=acc))
    deck.rapid_beats = cleaned_beats or fallback.rapid_beats

    clean_montage: list[str] = []
    for idx in range(3):
        raw_m = (
            deck.montage_words[idx]
            if idx < len(deck.montage_words)
            else fallback.montage_words[idx]
        )
        m_clean = _strip_ai_slop_words(strip_raw_speech_fillers(raw_m), brief)
        m_clamped = " ".join(m_clean.split()[:2]).strip(" ,.;:!?—-") or fallback.montage_words[idx]
        clean_montage.append(m_clamped.upper())
    deck.montage_words = clean_montage

    deck.broll_2_headline = _clean_phrase(
        deck.broll_2_headline, brief, 4, fallback.broll_2_headline
    )
    deck.contrast_headline = _clean_phrase(
        deck.contrast_headline, brief, 4, fallback.contrast_headline
    )
    deck.before_lines = [
        _clean_phrase(
            x,
            brief,
            5,
            fallback.before_lines[i] if i < len(fallback.before_lines) else "Ручная рутина",
        )
        for i, x in enumerate(deck.before_lines[:3])
    ] or fallback.before_lines
    deck.after_lines = [
        _clean_phrase(
            x,
            brief,
            5,
            fallback.after_lines[i] if i < len(fallback.after_lines) else "Быстрый результат",
        )
        for i, x in enumerate(deck.after_lines[:3])
    ] or fallback.after_lines

    deck.cta_text = _clean_phrase(deck.cta_text, brief, 4, fallback.cta_text)
    deck.cta_subtext = _clean_phrase(deck.cta_subtext, brief, 4, fallback.cta_subtext)

    if brief.language.lower().startswith("ru"):
        for attr, default_ru in (
            (
                "ui_workspace_label",
                f"{deck.product_name} · среда разработки"
                if domain == "ai_coding"
                else f"{deck.product_name} · рабочая среда",
            ),
            ("ui_action_label", "Собрать" if domain == "ai_coding" else "Запустить"),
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

    # Expand literal '\n' inside ui_code_lines cleanly
    if deck.ui_code_lines:
        clean_code: list[str] = []
        for raw_ln in deck.ui_code_lines:
            norm_ln = str(raw_ln or "").replace("\\r\\n", "\n").replace("\\n", "\n")
            for part in norm_ln.split("\n"):
                if part.rstrip():
                    clean_code.append(part.rstrip())
        if clean_code:
            deck.ui_code_lines = clean_code[:8]

    for note in brief.user_notes:
        if note.startswith("scene_1_headline="):
            deck.hook_headline = _clean_phrase(
                note.split("=", 1)[1], brief, 5, fallback.hook_headline
            )
            deck.hook_accent_word = _pick_accent(deck.hook_headline)

    return deck


async def generate_launch_copy_deck(brief: CreativeBrief) -> LaunchCopyDeck:
    """Rewrites raw user notes into sterile launch copy with grammatical-completeness verification."""
    fallback = _build_clean_fallback_copy(brief)
    domain = infer_product_domain(brief)
    if os.getenv("KNOWLY_OFFLINE") == "1" or (
        not os.getenv("GEMINI_API_KEY") and not os.getenv("GROQ_API_KEY")
    ):
        return _sanitize_deck(fallback, brief)

    try:
        from app.ai_router import get_ai_router

        router = get_ai_router()
        prompt = (
            f"Product Name: {brief.product_name}\n"
            f"Inferred Domain: {domain}\n"
            f"Pitch from user: {brief.one_line_pitch}\n"
            f"Features from user: {brief.key_features}\n"
            f"CTA: {brief.cta_text or 'Попробовать сейчас'}\n"
            f"Language: {brief.language}\n\n"
            "Return LaunchCopyDeck JSON strictly in target language:\n"
            "- Complete 2-5 word headlines (NEVER cut mid-phrase or end on a preposition/numeral)\n"
            "- masked_type_word: EXACTLY 1 word, 3-9 letters (e.g. КОД, ФОКУС, РИТМ, РЕЛИЗ)\n"
            "- ZERO AI/ИИ/нейросеть/секрет раскрыт/новый уровень/клавиши в действии/мозг в облаке/традиционный vs\n"
            "- ZERO competitor brand names (Claude/Anthropic/OpenAI/Apple/Google)\n"
            "- 3 crisp English domain B-roll queries (broll_1_query, broll_2_query, broll_3_query) + 3 montage_words\n"
            "- Concrete ui_prompt and ui_output_mode='code_preview' if ai_coding."
        )
        llm_deck = await router.chat_structured(
            LaunchCopyDeck,
            prompt=prompt,
            system_prompt=COPYWRITER_SYSTEM_PROMPT,
            role="reasoning_code",
            max_tokens=2200,
        )

        violations = _find_deck_violations(llm_deck, brief)
        if violations:
            _log.info(
                "Copywriter detected violations, running 1 correction pass: %s", violations[:4]
            )
            try:
                llm_deck = await router.chat_structured(
                    LaunchCopyDeck,
                    prompt=(
                        f"Fix ONLY these violations in your previous LaunchCopyDeck JSON: {violations}.\n"
                        "Ensure masked_type_word is 1 word of 3-9 chars, every headline is complete (2-5 words), "
                        "and ZERO AI/ИИ/нейросеть/cliche stopwords appear.\n"
                        f"Previous JSON: {llm_deck.model_dump_json()}"
                    ),
                    system_prompt=COPYWRITER_SYSTEM_PROMPT,
                    role="reasoning_code",
                    max_tokens=2200,
                )
            except Exception:
                pass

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
