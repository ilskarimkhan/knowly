"""Intent and Design Director for Knowly Academic Handbooks.

Stage 0 of the handbook generation pipeline:
1. Analyzes raw user requests (topic, context, subject, attachments).
2. Infers precise academic subject (never "Общее"), domain family, and document mode.
3. Configures dynamic feature modules (formulas, derivations, exam, end summary mode).
4. Generates an aesthetically cohesive, WCAG-contrast-verified design theme.
"""

from __future__ import annotations

import logging
import re
from typing import Literal

from pydantic import BaseModel, Field

_logger = logging.getLogger(__name__)


class DesignThemeSpec(BaseModel):
    """Visual design specification tailored to the subject and topic."""

    archetype: Literal[
        "atlas_editorial",
        "academic_rigorous",
        "field_guide",
        "chronicle_magazine",
    ] = Field(
        "academic_rigorous",
        description="Visual style archetype suited to the discipline",
    )
    primary_hex: str = Field(
        "#0F4C75",
        description="Primary brand color (headers, numbers, borders, TOC highlights)",
    )
    accent_hex: str = Field(
        "#D97706",
        description="Accent color for callouts, badges and active elements",
    )
    soft_bg_hex: str = Field(
        "#F8FAFC",
        description="Soft background color for cards and secondary panels",
    )
    callout_bg_hex: str = Field(
        "#F1F5F9",
        description="Background for warnings, exam traps and tips",
    )
    cover_gradient_or_bg: str = Field(
        "linear-gradient(135deg, #0F4C75 0%, #1B262C 100%)",
        description="Background CSS gradient or solid color for the cover hero",
    )
    cover_tagline: str = Field(
        "",
        description="Elevating pedagogical subtitle or summary tagline for cover",
    )
    how_to_use_items: list[str] = Field(
        default_factory=list,
        description="Dynamic bullet points for 'How to use this handbook' matching enabled modules",
    )


class SectionModulesSpec(BaseModel):
    """Dynamic switches for what sections should be included in the handbook."""

    include_formulas: bool = Field(
        False,
        description="True ONLY if the subject/topic naturally requires mathematical or quantitative formulas",
    )
    include_derivations: bool = Field(
        False,
        description="True ONLY for advanced math or physics theoretical derivations",
    )
    include_worked_examples: bool = Field(
        True,
        description="Whether to include step-by-step solved examples or case studies",
    )
    example_style: Literal[
        "calculation",
        "case_analysis",
        "source_analysis",
        "code_walkthrough",
    ] = Field(
        "case_analysis",
        description="Pedagogical style of worked examples",
    )
    include_exam: bool = Field(
        True,
        description="Whether to include summative assessment (SOCH / practice exam)",
    )
    end_summary_mode: Literal[
        "formula_cheatsheet",
        "one_page_synthesis",
        "timeline_and_facts",
    ] = Field(
        "one_page_synthesis",
        description="Format of the end reference section (never verbatim duplication of tables)",
    )
    include_trilingual_glossary: bool = Field(
        True,
        description="Whether to include trilingual glossary (KZ / RU / EN)",
    )

    @property
    def synthesis_mode(self) -> str:
        return self.end_summary_mode


class DocumentBlueprintSpec(BaseModel):
    """Complete specification of intent, academic structure, and design theme."""

    subject_display: str = Field(
        ...,
        description="Exact human-readable academic subject (e.g., 'География', 'Всемирная история', 'Биология', 'Математика')",
    )
    grade: int = Field(10, description="School grade or level (e.g. 10)")
    topic: str = Field(..., description="Refined, precise academic topic title")
    domain_family: Literal[
        "exact_quantitative",
        "earth_life_science",
        "humanities_social",
        "tech_practical",
    ] = Field(
        "earth_life_science",
        description="Domain family controlling pedagogy and visual rules",
    )
    document_mode: Literal["exam_textbook", "visual_atlas", "concise_guide"] = (
        Field(
            "exam_textbook",
            description="Overall genre: full textbook + exam prep, visual atlas, or concise guide",
        )
    )
    section_modules: SectionModulesSpec = Field(
        default_factory=SectionModulesSpec
    )
    design_theme: DesignThemeSpec = Field(default_factory=DesignThemeSpec)
    short_slug: str = Field(
        ...,
        description="Clean latin transliterated identifier (e.g. 'geografiya_10_atmosfera_kazakhstana')",
    )

    @property
    def how_to_use_items(self) -> list[str]:
        if self.design_theme and self.design_theme.how_to_use_items:
            return self.design_theme.how_to_use_items
        items = [
            "Внимательно изучайте карточки определений и анализируйте иллюстрации.",
            "Разбирайте типовые примеры суммативного оценивания с эталонными решениями.",
            "Используйте экспресс-сводку в конце для быстрой самопроверки.",
        ]
        if self.section_modules and self.section_modules.include_formulas:
            items.insert(1, "Используйте строгий вывод формул и проверяйте размерности.")
        return items

    @property
    def suggested_slug(self) -> str:
        return self.short_slug

    @property
    def total_points(self) -> int:
        return 30


# ===========================================================================
# WCAG Contrast Calculation and Adjustment Helpers
# ===========================================================================


def _normalize_hex(hex_str: str) -> str:
    s = hex_str.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        return "0F4C75"
    return s.upper()


def hex_to_relative_luminance(hex_str: str) -> float:
    """Calculates relative luminance according to WCAG 2.1 specs."""
    clean = _normalize_hex(hex_str)
    r = int(clean[0:2], 16) / 255.0
    g = int(clean[2:4], 16) / 255.0
    b = int(clean[4:6], 16) / 255.0

    def _c(val: float) -> float:
        return val / 12.92 if val <= 0.03928 else ((val + 0.055) / 1.055) ** 2.4

    return 0.2126 * _c(r) + 0.7152 * _c(g) + 0.0722 * _c(b)


def contrast_ratio(hex1: str, hex2: str) -> float:
    """Calculates contrast ratio between two hex colors (1.0 to 21.0)."""
    l1 = hex_to_relative_luminance(hex1)
    l2 = hex_to_relative_luminance(hex2)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def ensure_dark_contrast(
    hex_str: str, bg_hex: str = "#FFFFFF", min_ratio: float = 4.5
) -> str:
    """Darkens a color until it reaches the required contrast ratio against a light background."""
    clean = _normalize_hex(hex_str)
    cr = contrast_ratio(clean, bg_hex)
    if cr >= min_ratio:
        return f"#{clean}"

    r = int(clean[0:2], 16)
    g = int(clean[2:4], 16)
    b = int(clean[4:6], 16)

    # Iteratively darken
    for _ in range(30):
        r = max(0, int(r * 0.88))
        g = max(0, int(g * 0.88))
        b = max(0, int(b * 0.88))
        test_hex = f"{r:02X}{g:02X}{b:02X}"
        if contrast_ratio(test_hex, bg_hex) >= min_ratio:
            return f"#{test_hex}"
    return "#0F172A"


# ===========================================================================
# Deterministic Archetype Palettes (Safety Presets)
# ===========================================================================

ARCHETYPE_PRESETS: dict[str, dict[str, str]] = {
    "atlas_editorial": {
        "primary_hex": "#0F4C75",  # Deep Oceanic Blue
        "accent_hex": "#D97706",  # Warm Sun Amber
        "soft_bg_hex": "#F8FAFC",
        "callout_bg_hex": "#F1F5F9",
        "cover_gradient_or_bg": (
            "linear-gradient(135deg, #0F4C75 0%, #1B262C 100%)"
        ),
    },
    "academic_rigorous": {
        "primary_hex": "#1E3A8A",  # Cambridge Deep Navy
        "accent_hex": "#0284C7",  # Technical Sky Blue
        "soft_bg_hex": "#F8FAFC",
        "callout_bg_hex": "#F1F5F9",
        "cover_gradient_or_bg": (
            "linear-gradient(135deg, #1E3A8A 0%, #0F172A 100%)"
        ),
    },
    "field_guide": {
        "primary_hex": "#166534",  # Botanical Forest Green
        "accent_hex": "#0D9488",  # Teal Accent
        "soft_bg_hex": "#F0FDF4",
        "callout_bg_hex": "#DCFCE7",
        "cover_gradient_or_bg": (
            "linear-gradient(135deg, #166534 0%, #14532D 100%)"
        ),
    },
    "chronicle_magazine": {
        "primary_hex": "#831843",  # Deep Burgundy / Historic Wine
        "accent_hex": "#B45309",  # Antique Bronze
        "soft_bg_hex": "#FFFBEB",
        "callout_bg_hex": "#FEF3C7",
        "cover_gradient_or_bg": (
            "linear-gradient(135deg, #831843 0%, #4C0519 100%)"
        ),
    },
}


# ===========================================================================
# LLM Intent & Design Analysis Prompt
# ===========================================================================

INTENT_AND_DESIGN_PROMPT = """Ты — Главный Академический Архитектор и Арт-Директор издательства учебных пособий.
Твоя задача — провести глубокий анализ запроса пользователя и спроектировать единый паспорт издания (DocumentBlueprintSpec).

ВХОДНЫЕ ДАННЫЕ:
- Сырой запрос/тема пользователя: "{raw_query}"
- Предмет (если указан пользователем): "{user_subject}"
- Класс: {grade}
- Язык: {language}
- Дополнительный контекст или материалы: "{context_snippet}"

ТРЕБОВАНИЯ К СПЕЦИФИКАЦИИ:
1. ТОЧНОЕ ОПРЕДЕЛЕНИЕ ПРЕДМЕТА (`subject_display`):
   - КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО писать "Общее"! Если предмет не указан явно, определи его по теме (напр., "Атмосфера" -> "География", "Холодная война" -> "Всемирная история", "Тригонометрия" -> "Математика", "Нейронные связи" -> "Биология", "Кинематика" -> "Физика").
   - Назови предмет строго и чисто на языке запроса (напр. "География", "Биология", "Математика", "История Казахстана").

2. СЕМЕЙСТВО ДИСЦИПЛИНЫ (`domain_family`):
   - `exact_quantitative`: Математика, Алгебра, Геометрия, Физика, расчетная Химия.
   - `earth_life_science`: География, Биология, Экология, Анатомия, Астрономия.
   - `humanities_social`: История, Обществознание, Право, Экономика, Литература, Языкознание.
   - `tech_practical`: Информатика, Программирование, Робототехника.

3. ФОРМАТ ИЗДАНИЯ (`document_mode`):
   - `exam_textbook`: если пользователь упомянул подготовку к экзамену, СОЧ, ТЖБ, ЕНТ, контрольной или просит "полный учебник/пособие".
   - `visual_atlas`: если тема визуальная/описательная (география, природа, карты, анатомический атлас) и упор на иллюстрации.
   - `concise_guide`: если пользователь просит "краткий конспект", "шпаргалку" или базовую выжимку.

4. ДИНАМИЧЕСКИЕ МОДУЛИ (`section_modules`):
   - `include_formulas`: true ТОЛЬКО если в школьном курсе по этой теме реально есть расчётные формулы! Для Истории, Литературы и чисто описательной Географии — строго false!
   - `include_derivations`: true только для профильной математики/физики.
   - `example_style`:
     * `calculation` — для математики и физики;
     * `case_analysis` — для географии, биологии, медицины;
     * `source_analysis` — для истории и литературы;
     * `code_walkthrough` — для информатики.
   - `include_exam`: true (по умолчанию для подготовки к СОЧ/ТЖБ).
   - `end_summary_mode`:
     * `formula_cheatsheet` — только для математики/физики;
     * `timeline_and_facts` — для истории;
     * `one_page_synthesis` — для географии, биологии и большинства наук (сводка ключевых показателей, связей и чек-лист).

5. ДИЗАЙН И АРХЕТИП (`design_theme`):
   - Выбери `archetype`:
     * `atlas_editorial`: для географии, экологии, наук о Земле;
     * `academic_rigorous`: для математики, физики, химии;
     * `field_guide`: для биологии, анатомии, медицины;
     * `chronicle_magazine`: для истории, обществознания, литературы.
   - Предложи цветовую гамму (`primary_hex`, `accent_hex`, `soft_bg_hex`, `callout_bg_hex`, `cover_gradient_or_bg`), гармонирующую с темой. Цвета текста должны быть контрастными!
   - Напиши краткую вдохновляющую подпись для обложки (`cover_tagline`).
   - Сформируй список `how_to_use_items` (3–4 пункта рекомендаций, исключая слова «с выводом формул», если `include_formulas` == false).

6. СЛАГ ФАЙЛА (`short_slug`):
   - Латинский идентификатор в нижнем регистре (напр. "geografiya_10_atmosfera_kazakhstana").

Верни СТРОГО валидный JSON без markdown-обертки:
{{
  "subject_display": "География",
  "grade": {grade},
  "topic": "Атмосфера и климат Казахстана",
  "domain_family": "earth_life_science",
  "document_mode": "exam_textbook",
  "section_modules": {{
    "include_formulas": false,
    "include_derivations": false,
    "include_worked_examples": true,
    "example_style": "case_analysis",
    "include_exam": true,
    "end_summary_mode": "one_page_synthesis",
    "include_trilingual_glossary": true
  }},
  "design_theme": {{
    "archetype": "atlas_editorial",
    "primary_hex": "#0F4C75",
    "accent_hex": "#D97706",
    "soft_bg_hex": "#F8FAFC",
    "callout_bg_hex": "#F1F5F9",
    "cover_gradient_or_bg": "linear-gradient(135deg, #0F4C75 0%, #1B262C 100%)",
    "cover_tagline": "Комплексное географическое исследование структуры, радиационного баланса и климатических контрастов Казахстана",
    "how_to_use_items": [
      "Изучайте климатические карты и анализируйте вертикальное строение атмосферы.",
      "Разбирайте типовые кейсы анализа синоптических ситуаций с дескрипторами баллов.",
      "Используйте итоговую одностраничную экспресс-синтез матрицу для быстрой подготовки к СОЧ."
    ]
  }},
  "short_slug": "geografiya_10_atmosfera_kazakhstana"
}}"""


def detect_fallback_blueprint(
    raw_query: str,
    user_subject: str = "",
    grade: int = 10,
    language: str = "ru",
) -> DocumentBlueprintSpec:
    """Robust heuristic fallback for intent and design if LLM call is unavailable."""
    low = f"{raw_query} {user_subject}".lower()
    is_kz = language == "kz"

    # Subject detection
    if any(
        k in low
        for k in (
            "географ",
            "климат",
            "атмосфер",
            "казахстан",
            "карта",
            "рельеф",
            "ауа райы",
        )
    ):
        subject = "География" if not is_kz else "География"
        domain = "earth_life_science"
        archetype = "atlas_editorial"
        preset = ARCHETYPE_PRESETS["atlas_editorial"]
        has_formulas = False
        summary_mode = "one_page_synthesis"
        example_style = "case_analysis"
    elif any(
        k in low
        for k in (
            "биолог",
            "нейрон",
            "клетк",
            "анатом",
            "физиолог",
            "жасуша",
            "жүйке",
        )
    ):
        subject = "Биология" if not is_kz else "Биология"
        domain = "earth_life_science"
        archetype = "field_guide"
        preset = ARCHETYPE_PRESETS["field_guide"]
        has_formulas = False
        summary_mode = "one_page_synthesis"
        example_style = "case_analysis"
    elif any(
        k in low
        for k in (
            "математ",
            "алгебр",
            "геометр",
            "тригонометр",
            "функци",
            "теңдеу",
        )
    ):
        subject = "Математика" if not is_kz else "Математика"
        domain = "exact_quantitative"
        archetype = "academic_rigorous"
        preset = ARCHETYPE_PRESETS["academic_rigorous"]
        has_formulas = True
        summary_mode = "formula_cheatsheet"
        example_style = "calculation"
    elif any(
        k in low
        for k in (
            "физик",
            "механик",
            "кинемат",
            "динамик",
            "термодинам",
            "электр",
        )
    ):
        subject = "Физика" if not is_kz else "Физика"
        domain = "exact_quantitative"
        archetype = "academic_rigorous"
        preset = ARCHETYPE_PRESETS["academic_rigorous"]
        has_formulas = True
        summary_mode = "formula_cheatsheet"
        example_style = "calculation"
    elif any(
        k in low
        for k in (
            "истор",
            "соғыс",
            "революци",
            "войн",
            "государств",
            "тарих",
            "холодн",
        )
    ):
        subject = "Всемирная история" if not is_kz else "Дүниежүзі тарихы"
        domain = "humanities_social"
        archetype = "chronicle_magazine"
        preset = ARCHETYPE_PRESETS["chronicle_magazine"]
        has_formulas = False
        summary_mode = "timeline_and_facts"
        example_style = "source_analysis"
    else:
        subject = (
            user_subject.strip()
            if user_subject and user_subject != "Общее"
            else "Академический курс"
        )
        domain = "earth_life_science"
        archetype = "atlas_editorial"
        preset = ARCHETYPE_PRESETS["atlas_editorial"]
        has_formulas = False
        summary_mode = "one_page_synthesis"
        example_style = "case_analysis"

    # Transliterate topic to clean slug
    tbl = {
        "а": "a",
        "б": "b",
        "в": "v",
        "г": "g",
        "д": "d",
        "е": "e",
        "ё": "yo",
        "ж": "zh",
        "з": "z",
        "и": "i",
        "й": "y",
        "к": "k",
        "л": "l",
        "м": "m",
        "н": "n",
        "о": "o",
        "п": "p",
        "р": "r",
        "с": "s",
        "т": "t",
        "у": "u",
        "ф": "f",
        "х": "kh",
        "ц": "ts",
        "ч": "ch",
        "ш": "sh",
        "щ": "shch",
        "ъ": "",
        "ы": "y",
        "ь": "",
        "э": "e",
        "ю": "yu",
        "я": "ya",
        "ә": "a",
        "і": "i",
        "ң": "n",
        "ғ": "g",
        "ү": "u",
        "ұ": "u",
        "қ": "q",
        "ө": "o",
        "һ": "h",
    }
    raw_slug = "".join(tbl.get(c, c) for c in f"{subject} {raw_query}".lower())
    slug = re.sub(r"[^a-z0-9]+", "_", raw_slug).strip("_")[:40] or "uchebnik"

    how_to_use = [
        (
            "Внимательно изучайте карточки определений и анализируйте"
            " иллюстрации."
        ),
        (
            "Разбирайте типовые примеры суммативного оценивания с эталонными"
            " решениями."
        ),
        "Используйте экспресс-сводку в конце для быстрой самопроверки.",
    ]
    if has_formulas:
        how_to_use.insert(
            1, "Используйте строгий вывод формул и проверяйте размерности."
        )

    return DocumentBlueprintSpec(
        subject_display=subject,
        grade=grade,
        topic=raw_query.strip() or "Учебная тема",
        domain_family=domain,
        document_mode="exam_textbook",
        section_modules=SectionModulesSpec(
            include_formulas=has_formulas,
            include_derivations=has_formulas and domain == "exact_quantitative",
            include_worked_examples=True,
            example_style=example_style,
            include_exam=True,
            end_summary_mode=summary_mode,
            include_trilingual_glossary=True,
        ),
        design_theme=DesignThemeSpec(
            archetype=archetype,
            primary_hex=preset["primary_hex"],
            accent_hex=preset["accent_hex"],
            soft_bg_hex=preset["soft_bg_hex"],
            callout_bg_hex=preset["callout_bg_hex"],
            cover_gradient_or_bg=preset["cover_gradient_or_bg"],
            cover_tagline=(
                f"Фундаментальное академическое руководство по предмету"
                f" «{subject}»"
            ),
            how_to_use_items=how_to_use,
        ),
        short_slug=slug,
    )


async def analyze_intent_and_design(
    raw_query: str,
    user_subject: str = "",
    grade: int = 10,
    language: str = "ru",
    context_snippet: str = "",
) -> DocumentBlueprintSpec:
    """Stage 0: LLM-driven deep analysis of user request, pedagogical mode, and visual theme."""
    from app.ai_router import ai_router

    prompt = INTENT_AND_DESIGN_PROMPT.format(
        raw_query=raw_query,
        user_subject=user_subject or "не указан",
        grade=grade,
        language="русский" if language == "ru" else "қазақша",
        context_snippet=context_snippet[:400]
        if context_snippet
        else "отсутствует",
    )
    sys_prompt = "You are a master academic architect. Design a precise, domain-tailored textbook blueprint in valid JSON."

    try:
        resp = await ai_router.chat_structured(
            DocumentBlueprintSpec,
            prompt,
            system_prompt=sys_prompt,
            role="fast",
            temperature=0.2,
        )
        if resp and resp.subject_display and resp.subject_display != "Общее":
            # Verify and enforce WCAG contrast on primary and accent colors
            resp.design_theme.primary_hex = ensure_dark_contrast(
                resp.design_theme.primary_hex, bg_hex="#FFFFFF", min_ratio=4.5
            )
            resp.design_theme.accent_hex = ensure_dark_contrast(
                resp.design_theme.accent_hex, bg_hex="#FFFFFF", min_ratio=3.0
            )
            return resp
    except Exception as e:
        _logger.warning(
            "[Intent Director] Structured analysis notice: %s. Using robust"
            " fallback.",
            e,
        )

    # Deterministic fallback
    fallback = detect_fallback_blueprint(
        raw_query, user_subject=user_subject, grade=grade, language=language
    )
    return fallback
