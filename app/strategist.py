"""app/strategist.py — Editorial Strategist (Think-First Stage 1).

Analyzes the raw user request (and optional uploaded files) BEFORE any chapter or
visual generation, deciding:
- exact academic discipline (`subject_name`, never 'Общее');
- normalized nominative `topic_title` and clean ASCII `file_slug`;
- target `language` ('ru' | 'kz' | 'en') and `audience_level`;
- `document_mode` ('exam_prep' | 'visual_atlas' | 'concise_guide') and `include_exam`;
- curated subset of 6-9 `allowed_block_types` from the 17-block catalog with rationale;
- `design_theme` (4 distinct CSS archetypes + WCAG >= 4.5:1 verified hex palette,
  `end_summary_type`, and `cover_style`).

Zero cross-subject few-shot examples in prompts; up to 3 retries with error feedback.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.ai_router import ai_router
from app.block_schema import ALL_BLOCK_TYPES, BlockTypeLiteral
from app.handbook_i18n import detect_document_language, normalize_topic_title

_log = logging.getLogger(__name__)

ArchetypeLiteral = Literal[
    "academic_textbook",
    "visual_atlas",
    "field_guide",
    "historical_chronicle",
]

EndSummaryLiteral = Literal[
    "formula_cheatsheet",
    "one_page_synthesis",
    "chronology_and_personalities",
    "none",
]

CoverStyleLiteral = Literal[
    "visual_mosaic_2x2",
    "hero_banner",
    "typographic_clean",
]

DocumentModeLiteral = Literal[
    "exam_prep",
    "visual_atlas",
    "concise_guide",
]

ExampleStyleLiteral = Literal[
    "calculation",
    "case_analysis",
    "source_analysis",
    "code_walkthrough",
]

DEFAULT_ARCHETYPE_PALETTES: dict[str, dict[str, str]] = {
    "academic_textbook": {
        "primary_hex": "#1E3A8A",  # Sapphire Navy
        "accent_hex": "#B45309",  # Academic Amber
        "soft_bg_hex": "#F8FAFC",
        "tint_bg_hex": "#EFF6FF",
    },
    "visual_atlas": {
        "primary_hex": "#0F4C5C",  # Deep Ocean Teal
        "accent_hex": "#B45309",  # Warm Terracotta Ochre
        "soft_bg_hex": "#F6FBFB",
        "tint_bg_hex": "#E6F4F6",
    },
    "field_guide": {
        "primary_hex": "#14532D",  # Botanical Forest Green
        "accent_hex": "#0369A1",  # Mineral Sky Blue
        "soft_bg_hex": "#F7FAF8",
        "tint_bg_hex": "#ECFDF5",
    },
    "historical_chronicle": {
        "primary_hex": "#7C2D12",  # Archival Burgundy-Umber
        "accent_hex": "#92400E",  # Parchment Bronze
        "soft_bg_hex": "#FAF8F5",
        "tint_bg_hex": "#FEF3C7",
    },
}

_FORBIDDEN_SUBJECT_NAMES = {
    "",
    "общее",
    "общий",
    "общая тема",
    "general",
    "other",
    "другое",
    "разное",
    "учебный предмет",
    "предмет",
    "курс",
    "none",
    "null",
}

_TRANSLIT_MAP = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "ғ": "gh",
    "д": "d",
    "е": "e",
    "ё": "yo",
    "ж": "zh",
    "з": "z",
    "и": "i",
    "й": "y",
    "к": "k",
    "қ": "q",
    "л": "l",
    "м": "m",
    "н": "n",
    "ң": "ng",
    "о": "o",
    "ө": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ұ": "u",
    "ү": "u",
    "ф": "f",
    "х": "kh",
    "һ": "h",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "shch",
    "ъ": "",
    "ы": "y",
    "і": "i",
    "ь": "",
    "э": "e",
    "ю": "yu",
    "я": "ya",
    "ә": "a",
}


def make_ascii_slug(text: str, max_words: int = 4) -> str:
    """Builds a clean snake_case ASCII file slug from Cyrillic/Kazakh/English topic text."""
    lowered = (text or "").lower()
    transliterated = "".join(_TRANSLIT_MAP.get(ch, ch) for ch in lowered)
    words = re.findall(r"[a-z0-9]+", transliterated)
    stop = {"po", "na", "dlia", "dlya", "iz", "ot", "do", "za", "kl", "klass", "sdelai", "konspekt"}
    filtered = [w for w in words if w not in stop and len(w) > 1] or words
    if not filtered:
        return "academic_guide"
    return "_".join(filtered[:max_words])[:44]


def _hex_to_rgb(
    hex_color: str, default: tuple[int, int, int] = (30, 58, 138)
) -> tuple[int, int, int]:
    clean = (hex_color or "").strip().lstrip("#")
    if len(clean) == 3:
        clean = "".join(c * 2 for c in clean)
    if len(clean) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", clean):
        return default
    return int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16)


def _rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, r)):02X}{max(0, min(255, g)):02X}{max(0, min(255, b)):02X}"


def relative_luminance(hex_color: str) -> float:
    """Computes WCAG 2.1 relative luminance in [0.0, 1.0]."""
    r, g, b = _hex_to_rgb(hex_color)
    channels = []
    for c in (r, g, b):
        s = c / 255.0
        channels.append(s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def wcag_contrast_ratio(hex1: str, hex2: str = "#FFFFFF") -> float:
    """Returns WCAG 2.1 contrast ratio between two hex colors."""
    l1 = relative_luminance(hex1)
    l2 = relative_luminance(hex2)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def ensure_wcag_contrast(fg_hex: str, bg_hex: str = "#FFFFFF", min_ratio: float = 4.5) -> str:
    """Darkens fg_hex iteratively until WCAG contrast against bg_hex >= min_ratio."""
    r, g, b = _hex_to_rgb(fg_hex)
    candidate = _rgb_to_hex(r, g, b)
    for _ in range(28):
        if wcag_contrast_ratio(candidate, bg_hex) >= min_ratio:
            return candidate
        r = int(r * 0.88)
        g = int(g * 0.88)
        b = int(b * 0.88)
        candidate = _rgb_to_hex(r, g, b)
    return "#1E293B"


def ensure_light_tint(bg_hex: str, fallback: str = "#F8FAFC", min_luminance: float = 0.88) -> str:
    """Guarantees soft/tint background hexes stay very light so dark body text never loses contrast."""
    r, g, b = _hex_to_rgb(bg_hex, default=_hex_to_rgb(fallback))
    candidate = _rgb_to_hex(r, g, b)
    for _ in range(20):
        if relative_luminance(candidate) >= min_luminance:
            return candidate
        r = int(r + (255 - r) * 0.35)
        g = int(g + (255 - g) * 0.35)
        b = int(b + (255 - b) * 0.35)
        candidate = _rgb_to_hex(r, g, b)
    return fallback


def infer_discipline_from_text(text: str, lang: str = "ru") -> str:
    """Deterministic safety classifier used ONLY if an LLM ever returns an empty/forbidden subject."""
    t = (text or "").lower()
    rules_ru = [
        (
            (
                "холодная войн",
                "холодной войн",
                "войн",
                "истори",
                "импери",
                "революц",
                "ссср",
                "век",
                "династ",
                "тарих",
            ),
            "Всемирная история",
        ),
        (
            (
                "атмосфер",
                "климат",
                "географ",
                "рельеф",
                "океан",
                "почв",
                "материк",
                "широт",
                "муссон",
                "циклон",
            ),
            "География",
        ),
        (
            (
                "тригонометр",
                "синус",
                "косинус",
                "производн",
                "интеграл",
                "логарифм",
                "уравнен",
                "алгебр",
                "геометр",
                "функци",
                "математ",
            ),
            "Математика",
        ),
        (
            (
                "нейрон",
                "клетк",
                "биолог",
                "генетик",
                "днк",
                "эволюц",
                "фотосинтез",
                "ткани",
                "физиолог",
                "анатом",
            ),
            "Биология",
        ),
        (
            (
                "кинемат",
                "динамик",
                "физик",
                "термодинам",
                "электр",
                "магнит",
                "оптик",
                "квант",
                "механик",
            ),
            "Физика",
        ),
        (("хими", "молекул", "валент", "реакци", "кислот", "щелоч", "органик", "изомер"), "Химия"),
        (
            ("алгоритм", "программир", "python", "базы данных", "информатик", "сети", "код"),
            "Информатика",
        ),
        (("инфляц", "ввп", "рынок", "экономик", "спрос", "предложен", "макроэконом"), "Экономика"),
        (("конституц", "право", "закон", "государств", "гражданск", "юрис"), "Правоведение"),
        (("роман", "поэзи", "литератур", "драма", "сюжет", "лирик"), "Литература"),
    ]
    for keywords, label_ru in rules_ru:
        if any(k in t for k in keywords):
            if lang == "kz":
                kz_map = {
                    "Всемирная история": "Дүниежүзі тарихы",
                    "География": "География",
                    "Математика": "Математика",
                    "Биология": "Биология",
                    "Физика": "Физика",
                    "Химия": "Химия",
                    "Информатика": "Информатика",
                    "Экономика": "Экономика",
                    "Правоведение": "Құқық негіздері",
                    "Литература": "Әдебиет",
                }
                return kz_map.get(label_ru, label_ru)
            if lang == "en":
                en_map = {
                    "Всемирная история": "World History",
                    "География": "Geography",
                    "Математика": "Mathematics",
                    "Биология": "Biology",
                    "Физика": "Physics",
                    "Химия": "Chemistry",
                    "Информатика": "Computer Science",
                    "Экономика": "Economics",
                    "Правоведение": "Law",
                    "Литература": "Literature",
                }
                return en_map.get(label_ru, label_ru)
            return label_ru
    return (
        "Академические исследования"
        if lang == "ru"
        else ("Академиялық пән" if lang == "kz" else "Academic Studies")
    )


class DesignThemeSpec(BaseModel):
    archetype: ArchetypeLiteral = "academic_textbook"
    primary_hex: str = "#1E3A8A"
    accent_hex: str = "#B45309"
    soft_bg_hex: str = "#F8FAFC"
    tint_bg_hex: str = "#EFF6FF"
    end_summary_type: EndSummaryLiteral = "one_page_synthesis"
    cover_style: CoverStyleLiteral = "visual_mosaic_2x2"

    @model_validator(mode="after")
    def enforce_wcag_palette(self) -> DesignThemeSpec:
        defaults = DEFAULT_ARCHETYPE_PALETTES.get(
            self.archetype, DEFAULT_ARCHETYPE_PALETTES["academic_textbook"]
        )
        self.soft_bg_hex = ensure_light_tint(
            self.soft_bg_hex or defaults["soft_bg_hex"], defaults["soft_bg_hex"], 0.92
        )
        self.tint_bg_hex = ensure_light_tint(
            self.tint_bg_hex or defaults["tint_bg_hex"], defaults["tint_bg_hex"], 0.87
        )
        self.primary_hex = ensure_wcag_contrast(
            self.primary_hex or defaults["primary_hex"], self.soft_bg_hex, min_ratio=4.6
        )
        self.accent_hex = ensure_wcag_contrast(
            self.accent_hex or defaults["accent_hex"], "#FFFFFF", min_ratio=4.5
        )
        return self


class StrategySpec(BaseModel):
    reasoning: str = Field(..., min_length=15)
    subject_name: str = Field(..., min_length=2)
    topic_title: str = Field(..., min_length=3)
    file_slug: str = Field(default="")
    language: Literal["ru", "kz", "en"] = "ru"
    audience_level: str = "10 класс"
    grade_num: int = 10
    document_mode: DocumentModeLiteral = "exam_prep"
    include_exam: bool = True
    include_glossary: bool = True
    example_style: ExampleStyleLiteral = "case_analysis"
    allowed_block_types: list[BlockTypeLiteral] = Field(default_factory=list)
    block_selection_rationale: str = ""
    design_theme: DesignThemeSpec = Field(default_factory=DesignThemeSpec)

    @field_validator("subject_name")
    @classmethod
    def reject_generic_subject(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if cleaned.lower() in _FORBIDDEN_SUBJECT_NAMES:
            raise ValueError(
                "subject_name MUST be a concrete academic discipline (never 'Общее' or 'General')."
            )
        return cleaned

    @model_validator(mode="after")
    def normalize_and_align_blocks(self) -> StrategySpec:
        # Clean topic_title of conversational prefixes
        self.topic_title = normalize_topic_title(self.topic_title, language=self.language)
        if not self.file_slug or not re.fullmatch(r"[a-z0-9_]{3,50}", self.file_slug):
            self.file_slug = make_ascii_slug(self.topic_title)

        # Extract grade_num from audience_level if present
        m_grade = re.search(r"\b(1[0-2]|[5-9])\b", self.audience_level or "")
        if m_grade:
            self.grade_num = int(m_grade.group(1))

        # Deduplicate allowed_block_types while keeping valid catalog order
        seen: list[BlockTypeLiteral] = []
        for b in self.allowed_block_types:
            if b in ALL_BLOCK_TYPES and b not in seen:
                seen.append(b)  # type: ignore[arg-type]

        subj_low = self.subject_name.lower()
        topic_low = self.topic_title.lower()
        is_humanities_history = any(
            k in subj_low or k in topic_low
            for k in (
                "истори",
                "тарих",
                "history",
                "литератур",
                "әдебиет",
                "философ",
                "право",
                "политолог",
            )
        )
        is_geography_earth = any(
            k in subj_low or k in topic_low
            for k in ("географ", "geography", "атмосфер", "климат", "эколог", "геолог", "землевед")
        )
        is_exact_math_phys = any(
            k in subj_low or k in topic_low
            for k in ("математ", "алгебр", "геометр", "тригонометр", "физик", "math", "physics")
        )

        # Prevent out-of-place math proof blocks in History/Literature/Law
        if is_humanities_history:
            seen = [b for b in seen if b not in ("formula_card", "theorem_proof")]
            for must_b in (
                "prose",
                "timeline",
                "event_card",
                "cause_effect_chain",
                "primary_source",
                "comparison_table",
                "visual_slot",
                "key_takeaways",
            ):
                if must_b not in seen and len(seen) < 9:
                    seen.append(must_b)  # type: ignore[arg-type]
            if self.example_style == "calculation":
                self.example_style = "source_analysis"
            if self.design_theme.end_summary_type == "formula_cheatsheet":
                self.design_theme.end_summary_type = "chronology_and_personalities"

        elif is_geography_earth:
            seen = [b for b in seen if b != "theorem_proof"]
            for must_b in (
                "prose",
                "definition_list",
                "infographic_layers",
                "infographic_bars",
                "cause_effect_chain",
                "comparison_table",
                "visual_slot",
                "worked_example",
                "key_takeaways",
            ):
                if must_b not in seen and len(seen) < 9:
                    seen.append(must_b)  # type: ignore[arg-type]
            if self.design_theme.end_summary_type == "formula_cheatsheet":
                self.design_theme.end_summary_type = "one_page_synthesis"

        elif is_exact_math_phys:
            for must_b in (
                "prose",
                "definition_list",
                "formula_card",
                "theorem_proof",
                "worked_example",
                "comparison_table",
                "visual_slot",
                "common_traps",
                "self_check",
            ):
                if must_b not in seen and len(seen) < 9:
                    seen.append(must_b)  # type: ignore[arg-type]
            self.example_style = "calculation"

        if "prose" not in seen:
            seen.insert(0, "prose")
        if "visual_slot" not in seen and len(seen) < 9:
            seen.append("visual_slot")
        if "key_takeaways" not in seen and len(seen) < 9:
            seen.append("key_takeaways")

        # Keep between 6 and 9 block types
        fallback_fill: list[BlockTypeLiteral] = [
            "definition_list",
            "comparison_table",
            "worked_example",
            "common_traps",
            "self_check",
        ]
        for fb in fallback_fill:
            if len(seen) >= 6:
                break
            if fb not in seen:
                seen.append(fb)
        self.allowed_block_types = seen[:9]
        return self


STRATEGIST_SYSTEM_PROMPT = """Ты — главный редакционный стратег академического издательства (Editorial Strategist).
Твоя задача — проанализировать сырой запрос пользователя (и метаданные прикреплённых файлов, если есть) и спроектировать индивидуальную стратегию академического конспекта в строгом формате JSON.

ЖЕЛЕЗНЫЕ ПРАВИЛА:
1. `subject_name`: определи ТОЧНУЮ академическую дисциплину в свободном виде (например: «Всемирная история», «Физическая география», «Математика», «Нейробиология», «Макроэкономика», «Конституционное право»). КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО возвращать «Общее», «General», «Другое» или «Предмет».
2. `topic_title`: очисти тему от разговорных оборотов («сделай конспект по...», «подготовь к СОЧ...») и поставь в каноничный именительный падеж на языке документа.
3. `language`: строго `"ru"`, `"kz"` или `"en"` в соответствии с запросом.
4. `document_mode` и `include_exam`:
   - `"concise_guide"` (`include_exam: false`), если пользователь явно просит краткую памятку/шпаргалку/обзор без теста и без экзамена;
   - `"visual_atlas"` (`include_exam: true` или `false` по контексту), если тема пространственная, географическая, биологическая или анатомическая, где ведущую роль играют карты, слои и визуальные схемы;
   - `"exam_prep"` (`include_exam: true`), если нужен фундаментальный учебный конспект для школы/вуза или подготовки к СОЧ/ТЖБ/ЕНТ/экзамену.
5. `allowed_block_types`: выбери от 6 до 9 наиболее органичных для ЭТОЙ конкретной дисциплины типов блоков из каталога 17 блоков:
   - Базовые: `prose`, `definition_list`, `comparison_table`, `key_takeaways`, `common_traps`, `visual_slot`, `self_check`
   - Точные и расчётные науки: `formula_card`, `theorem_proof`, `worked_example` (`example_style: "calculation"` или `"code_walkthrough"`)
   - Гуманитарные, исторические, правовые и социальные науки: `timeline`, `event_card`, `cause_effect_chain`, `primary_source`, `worked_example` (`example_style: "source_analysis"` или `"case_analysis"`) — НЕ выбирай `formula_card` и `theorem_proof`, если в теме нет реальных математических уравнений!
   - Естественные науки и науки о Земле: `infographic_layers`, `infographic_bars`, `infographic_cycle`, `cause_effect_chain`, `worked_example` (`example_style: "case_analysis"` или `"calculation"`).
6. `design_theme`:
   - `archetype`:
     * `"academic_textbook"` — для математики, физики, информатики, строгой теории;
     * `"visual_atlas"` — для географии, климатологии, геологии, астрономии, регионоведения;
     * `"field_guide"` — для биологии, химии, медицины, экологии;
     * `"historical_chronicle"` — для истории, литературы, философии, права, политологии, искусства.
   - Подбери благородную академическую палитру (`primary_hex`, `accent_hex` — тёмные насыщенные тона с высоким контрастом к белому >= 4.5:1; `soft_bg_hex`, `tint_bg_hex` — очень светлые пастельные оттенки).
   - `end_summary_type`: `"formula_cheatsheet"` (только если в теме много формул), `"chronology_and_personalities"` (для исторических/гуманитарных тем), `"one_page_synthesis"` (универсальный одностраничный синтез), либо `"none"`.
   - `cover_style`: `"visual_mosaic_2x2"`, `"hero_banner"` или `"typographic_clean"`.

Верни ТОЛЬКО валидный JSON-объект схемы StrategySpec без обёрток markdown."""


def _extract_json_dict(raw_text: str) -> dict[str, Any]:
    from app.json_utils import safe_json_loads

    cleaned = (raw_text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    if start != -1:
        end = cleaned.rfind("}")
        cleaned = cleaned[start : end + 1] if (end != -1 and end > start) else cleaned[start:]
    return safe_json_loads(cleaned)


async def run_editorial_strategist(
    raw_query: str,
    subject_hint: str = "",
    language_hint: str = "",
    grade_hint: int = 10,
    user_files_summary: str = "",
    teacher_context: str = "",
) -> StrategySpec:
    """Runs the Think-First Editorial Strategist with up to 3 self-correcting attempts."""
    detected_lang = (
        language_hint
        if language_hint in ("ru", "kz", "en")
        else detect_document_language(raw_query)
    )
    clean_hint_subj = (
        ""
        if (subject_hint or "").strip().lower() in _FORBIDDEN_SUBJECT_NAMES
        else subject_hint.strip()
    )

    base_user_prompt = (
        f"Запрос пользователя: {raw_query.strip()}\n"
        f"Подсказка по предмету (если есть): {clean_hint_subj or 'определи самостоятельно'}\n"
        f"Язык документа: {detected_lang}\n"
        f"Ориентировочный уровень аудитории: {grade_hint} класс (скорректируй, если в запросе указан другой класс или курс)\n"
    )
    if user_files_summary:
        base_user_prompt += f"Прикреплённые материалы пользователя:\n{user_files_summary[:1200]}\n"
    if teacher_context:
        base_user_prompt += f"Дополнительные указания контекста:\n{teacher_context[:1200]}\n"

    last_err = ""
    for attempt in range(1, 4):
        prompt = base_user_prompt
        if last_err:
            prompt += (
                f"\nВНИМАНИЕ (попытка {attempt}/3): предыдущий ответ отклонён валидатором: {last_err}\n"
                "Исправь ошибку и верни строго валидный JSON объекта StrategySpec."
            )
        try:
            spec = await ai_router.chat_structured(
                schema=StrategySpec,
                prompt=prompt,
                system_prompt=STRATEGIST_SYSTEM_PROMPT,
                temperature=0.15,
                max_tokens=4096,
                role="reasoning_code",
            )
            return spec
        except Exception as e_struct:
            _log.warning("[Strategist] Structured call attempt %d failed: %s", attempt, e_struct)
            try:
                raw = await ai_router.chat_or_code(
                    prompt=prompt
                    + "\nВерни строго JSON с полями: reasoning, subject_name, topic_title, file_slug, language, audience_level, grade_num, document_mode, include_exam, include_glossary, example_style, allowed_block_types, block_selection_rationale, design_theme.",
                    system_prompt=STRATEGIST_SYSTEM_PROMPT,
                    temperature=0.15,
                    max_tokens=4096,
                    role="reasoning_code",
                    json_mode=True,
                )
                parsed = _extract_json_dict(raw)
                return StrategySpec.model_validate(parsed)
            except Exception as e_plain:
                last_err = str(e_plain)
                _log.warning(
                    "[Strategist] Plain JSON fallback attempt %d failed: %s", attempt, e_plain
                )

    # If all 3 LLM retries failed (e.g. total network outage), construct a domain-accurate StrategySpec
    # strictly from the user's query text without ANY foreign subject content.
    inferred_subject = clean_hint_subj or infer_discipline_from_text(raw_query, lang=detected_lang)
    norm_topic = normalize_topic_title(raw_query, language=detected_lang)
    subj_l = inferred_subject.lower()
    if any(k in subj_l for k in ("истори", "тарих", "history", "литератур", "право")):
        arch: ArchetypeLiteral = "historical_chronicle"
        summary_t: EndSummaryLiteral = "chronology_and_personalities"
        doc_mode: DocumentModeLiteral = "exam_prep"
        ex_style: ExampleStyleLiteral = "source_analysis"
    elif any(k in subj_l for k in ("географ", "geography", "эколог")):
        arch = "visual_atlas"
        summary_t = "one_page_synthesis"
        doc_mode = "visual_atlas"
        ex_style = "case_analysis"
    elif any(k in subj_l for k in ("биолог", "хими", "biology", "chemistry")):
        arch = "field_guide"
        summary_t = "one_page_synthesis"
        doc_mode = "exam_prep"
        ex_style = "case_analysis"
    else:
        arch = "academic_textbook"
        summary_t = (
            "formula_cheatsheet"
            if any(k in subj_l for k in ("математ", "физик", "math", "physics"))
            else "one_page_synthesis"
        )
        doc_mode = "exam_prep"
        ex_style = "calculation" if summary_t == "formula_cheatsheet" else "case_analysis"

    q_low = raw_query.lower()
    no_exam = any(w in q_low for w in ("без соч", "без теста", "без экзамена", "кратк", "памятк"))
    if no_exam:
        doc_mode = "concise_guide"

    pal = DEFAULT_ARCHETYPE_PALETTES[arch]
    return StrategySpec(
        reasoning=f"Определена дисциплина «{inferred_subject}» и архетип «{arch}» на основе анализа темы «{norm_topic}».",
        subject_name=inferred_subject,
        topic_title=norm_topic,
        file_slug=make_ascii_slug(norm_topic),
        language=detected_lang,  # type: ignore[arg-type]
        audience_level=f"{grade_hint} класс"
        if detected_lang == "ru"
        else (f"{grade_hint}-сынып" if detected_lang == "kz" else f"Grade {grade_hint}"),
        grade_num=grade_hint,
        document_mode=doc_mode,
        include_exam=not no_exam,
        include_glossary=True,
        example_style=ex_style,
        allowed_block_types=[],
        block_selection_rationale="Автоматический подбор профильных блоков дисциплины.",
        design_theme=DesignThemeSpec(
            archetype=arch,
            primary_hex=pal["primary_hex"],
            accent_hex=pal["accent_hex"],
            soft_bg_hex=pal["soft_bg_hex"],
            tint_bg_hex=pal["tint_bg_hex"],
            end_summary_type=summary_t,
            cover_style="visual_mosaic_2x2",
        ),
    )
