"""app/architect.py — Master Architect & Visual Decision Matrix (Think-First Stage 2).

Designs the chapter-by-chapter academic outline (5-8 chapters for full guides,
3-5 for concise guides) and assigns 1-2 targeted visual specifications per chapter
using the Visual Decision Matrix:
  1. `user_asset`       — priority images/diagrams extracted from user-uploaded files;
  2. `web_image`        — real maps, historical photos, archival documents, artworks,
                          scientific illustrations via Wikipedia / Wikimedia Commons / Openverse;
  3. `python_plot`      — strictly quantitative/mathematical graphs, geometric figures,
                          physical trajectories, climate/altitude temperature profiles;
  4. `html_infographic` — structured vector HTML/CSS layers, bar compositions, cycles, timelines.

Zero cross-subject fallbacks; up to 3 retries with error feedback.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.ai_router import ai_router
from app.strategist import StrategySpec

_log = logging.getLogger(__name__)

VisualToolLiteral = Literal["web_image", "python_plot", "html_infographic", "user_asset"]
VisualKindLiteral = Literal["map", "diagram", "photo", "artwork", "plot", "infographic"]


class PlannedVisualSpec(BaseModel):
    visual_id: str = Field(..., min_length=3)
    tool: VisualToolLiteral = "web_image"
    tool_reasoning: str = ""
    visual_kind: VisualKindLiteral = "diagram"
    caption: str = Field(..., min_length=4)
    layout: Literal["wide", "split_right"] = "wide"
    wiki_articles: list[str] = Field(default_factory=list)
    search_queries_en: list[str] = Field(default_factory=list)
    search_queries_local: list[str] = Field(default_factory=list)
    must_show: str = ""
    plot_spec: str = ""
    infographic_kind: str = ""
    user_asset_index: int | None = None

    @model_validator(mode="before")
    @classmethod
    def coerce_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "id" in data and "visual_id" not in data:
                data["visual_id"] = str(data["id"])
            if data.get("layout") not in ("wide", "split_right"):
                data["layout"] = "wide"
            if data.get("tool") not in (
                "web_image",
                "python_plot",
                "html_infographic",
                "user_asset",
            ):
                data["tool"] = "html_infographic"
            if data.get("visual_kind") not in (
                "map",
                "diagram",
                "photo",
                "artwork",
                "plot",
                "infographic",
            ):
                tool = data.get("tool")
                data["visual_kind"] = (
                    "plot"
                    if tool == "python_plot"
                    else ("infographic" if tool == "html_infographic" else "diagram")
                )
        return data


class ChapterBlueprint(BaseModel):
    chapter_num: int = Field(..., ge=1, le=12)
    objective_code: str = ""
    title: str = Field(..., min_length=3)
    learning_goal: str = ""
    key_points: list[str] = Field(default_factory=list, min_length=2)
    recommended_blocks: list[str] = Field(default_factory=list)
    planned_visuals: list[PlannedVisualSpec] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def normalize_chapter_keys(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "number" in data and "chapter_num" not in data:
                try:
                    data["chapter_num"] = int(re.sub(r"\D", "", str(data["number"])) or 1)
                except ValueError:
                    data["chapter_num"] = 1
            if "goal" in data and "learning_goal" not in data:
                data["learning_goal"] = data["goal"]
            if "visuals" in data and "planned_visuals" not in data:
                data["planned_visuals"] = data["visuals"]
        return data


class BookArchitecture(BaseModel):
    title: str = Field(..., min_length=3)
    subtitle: str = ""
    chapters: list[ChapterBlueprint] = Field(..., min_length=3, max_length=9)
    exam_target_points: int = 30

    @model_validator(mode="after")
    def enforce_unique_visual_ids_and_numbering(self) -> BookArchitecture:
        seen_titles: set[str] = set()
        deduped_chapters: list[ChapterBlueprint] = []
        for ch in self.chapters:
            norm_t = re.sub(r"\s+", " ", ch.title.strip().lower())
            if norm_t in seen_titles:
                continue
            seen_titles.add(norm_t)
            ch.chapter_num = len(deduped_chapters) + 1
            if not ch.objective_code:
                ch.objective_code = f"Раздел {ch.chapter_num}"
            for v_idx, vis in enumerate(ch.planned_visuals[:2], start=1):
                vis.visual_id = f"vis_{ch.chapter_num}_{v_idx}"
            ch.planned_visuals = ch.planned_visuals[:2]
            deduped_chapters.append(ch)
        if len(deduped_chapters) < 3:
            raise ValueError("BookArchitecture must have at least 3 unique chapters.")
        self.chapters = deduped_chapters
        return self


ARCHITECT_SYSTEM_PROMPT = """Ты — главный архитектор академических изданий и визуальный директор (Master Architect & Visual Director).
На основе утверждённой стратегии (`StrategySpec`) спроектируй оглавление книги и визуальный план каждой главы в формате JSON схемы `BookArchitecture`.

ТРЕБОВАНИЯ К СТРУКТУРЕ ГЛАВ:
1. Количество глав:
   - Если `document_mode` равен `"concise_guide"` — спроектируй от 3 до 5 плотных глав.
   - Если `document_mode` равен `"exam_prep"` или `"visual_atlas"` — спроектируй от 5 до 7 логически связанных, НЕ дублирующих друг друга глав (от фундаментальных понятий к углублённому анализу и синтезу).
2. Заголовки глав (`title`) пиши строго на языке документа БЕЗ префиксов «Глава 1.» или «Раздел 1:» (нумерация добавляется при вёрстке).
3. В `recommended_blocks` каждой главы указывай 4–6 типов блоков СТРОГО из списка `allowed_block_types`.

МАТРИЦА ВЫБОРА ВИЗУАЛЬНЫХ ИНСТРУМЕНТОВ (`planned_visuals`, 1–2 визуала на главу):
Для каждого визуала осознанно выбери `tool` и обоснуй в `tool_reasoning`:
- `"user_asset"`: выбирай В ПЕРВУЮ ОЧЕРЕДЬ, если пользователь прикрепил собственные иллюстрации/слайды (укажи `user_asset_index: 0, 1...`).
- `"web_image"`: выбирай, когда нужна реальная географическая/историческая карта (`visual_kind: "map"`), архивная историческая фотография (`"photo"`), научная/анатомическая схема из энциклопедии (`"diagram"`) или репродукция (`"artwork"`).
  ОБЯЗАТЕЛЬНО заполни для `web_image`:
  * `wiki_articles`: 1–2 ТОЧНЫХ названия энциклопедических статей Википедии (сначала на языке документа, затем на английском, например `["Холодная война", "Cold War"]` или `["Климат Казахстана", "Climate of Kazakhstan"]`);
  * `search_queries_en`: 2–3 точных поисковых запроса на английском для Wikimedia Commons / Openverse (например `["Cold War alliances map 1980", "NATO Warsaw Pact map"]` или `["Kazakhstan climate Koppen map", "Central Asia precipitation map"]`);
  * `search_queries_local`: 1–2 запроса на языке документа;
  * `must_show`: чёткий критерий для Vision-фильтра — что именно обязано быть на изображении.
- `"python_plot"`: выбирай ТОЛЬКО для строго вычисляемых математических графиков функций, геометрических чертежей на плоскости, физических зависимостей или количественных научных профилей (например, вертикальный профиль температуры атмосферы от высоты $T(h)$, климатограмма осадков/температур по месяцам, кривая спроса и предложения).
  ЗАПРЕЩЕНО выбирать `python_plot` для гуманитарных/исторических глав, где нет точной числовой зависимости, и ЗАПРЕЩЕНО дублировать один и тот же график в разных главах! Заполни подробное техническое задание `plot_spec` и выбери `layout`: `"wide"` (широкий график) или `"split_right"` (компактный квадратный чертёж справа от текста, идеален для окружностей, треугольников и фазовых портретов).
- `"html_infographic"`: выбирай для концептуальных структурных схем (`infographic_kind`: `"infographic_layers"` для вертикальных слоёв/страт/иерархий, `"infographic_bars"` для процентного состава/долей, `"infographic_cycle"` для циклических процессов). Примечание: если выбран `html_infographic`, писатель главы встроит соответствующий блок прямо в массив `blocks` главы.

Верни ТОЛЬКО валидный JSON объекта `BookArchitecture` без markdown-обёрток."""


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


def _sanitize_architecture_tools(
    arch: BookArchitecture, strategy: StrategySpec
) -> BookArchitecture:
    """Enforces domain guardrails on visual tools (e.g. no math python_plot in pure History)."""
    subj_low = strategy.subject_name.lower()
    topic_low = strategy.topic_title.lower()
    is_pure_history_lit = any(
        k in subj_low or k in topic_low
        for k in ("истори", "тарих", "history", "литератур", "әдебиет", "философ", "право")
    )
    is_pure_math = any(
        k in subj_low or k in topic_low
        for k in (
            "математ",
            "алгебр",
            "тригонометр",
            "стереометр",
            "планиметр",
            "производн",
            "интеграл",
            "math",
        )
    )
    seen_plot_specs: set[str] = set()

    for ch in arch.chapters:
        valid_blocks = [b for b in ch.recommended_blocks if b in strategy.allowed_block_types]
        if not valid_blocks:
            valid_blocks = list(strategy.allowed_block_types[:5])
        ch.recommended_blocks = valid_blocks

        cleaned_visuals: list[PlannedVisualSpec] = []
        for vis in ch.planned_visuals:
            if is_pure_history_lit and vis.tool == "python_plot":
                vis.tool = "web_image"
                vis.visual_kind = "photo"
                if not vis.wiki_articles:
                    vis.wiki_articles = [strategy.topic_title]
                if not vis.search_queries_en:
                    vis.search_queries_en = [f"{strategy.topic_title} historical photograph"]
                if not vis.must_show:
                    vis.must_show = vis.caption
            elif is_pure_math and vis.tool == "web_image":
                # Pure math chapters should always compute exact curves/geometry via python_plot, never scrape random web files!
                vis.tool = "python_plot"
                vis.visual_kind = "plot"
                if not vis.plot_spec:
                    vis.plot_spec = f"Точный математический график/чертёж для раздела «{ch.title}»: {vis.caption}"
            if vis.tool == "python_plot":
                norm_spec = re.sub(r"\s+", " ", (vis.plot_spec or vis.caption).lower().strip())
                if norm_spec in seen_plot_specs:
                    vis.plot_spec = f"{vis.plot_spec} (уникальный ракурс для раздела «{ch.title}»)"
                seen_plot_specs.add(norm_spec)
            cleaned_visuals.append(vis)
        ch.planned_visuals = cleaned_visuals
    return arch


async def run_master_architect(
    strategy: StrategySpec,
    user_assets_summary: str = "",
    teacher_context: str = "",
) -> BookArchitecture:
    """Builds the chapter plan and Visual Decision Matrix with up to 3 retries with error feedback."""
    chapter_range = "3–5 глав" if strategy.document_mode == "concise_guide" else "5–6 глав"
    user_prompt = (
        f"Предмет: {strategy.subject_name}\n"
        f"Тема издания: {strategy.topic_title}\n"
        f"Язык документа: {strategy.language}\n"
        f"Аудитория: {strategy.audience_level}\n"
        f"Режим документа: {strategy.document_mode} (целевой объём: {chapter_range})\n"
        f"Разрешённые типы блоков (`allowed_block_types`): {json.dumps(strategy.allowed_block_types, ensure_ascii=False)}\n"
        f"Архетип дизайна: {strategy.design_theme.archetype}\n"
    )
    if user_assets_summary:
        user_prompt += (
            f"Доступные иллюстрации из файлов пользователя (`user_asset`):\n{user_assets_summary}\n"
        )
    else:
        user_prompt += 'Файлы пользователя не прикреплены (НЕ используй `tool: "user_asset"`).\n'
    if teacher_context:
        user_prompt += f"Дополнительный контекст программы:\n{teacher_context[:1500]}\n"

    last_err = ""
    for attempt in range(1, 4):
        prompt = user_prompt
        if last_err:
            prompt += (
                f"\nВНИМАНИЕ (попытка {attempt}/3): предыдущий JSON не прошёл проверку: {last_err}\n"
                "Исправь структуру и верни полный валидный JSON схемы BookArchitecture."
            )
        try:
            arch = await ai_router.chat_structured(
                schema=BookArchitecture,
                prompt=prompt,
                system_prompt=ARCHITECT_SYSTEM_PROMPT,
                temperature=0.2,
                max_tokens=6144,
                role="reasoning_code",
            )
            return _sanitize_architecture_tools(arch, strategy)
        except Exception as e_struct:
            _log.warning("[Architect] Structured attempt %d failed: %s", attempt, e_struct)
            try:
                raw = await ai_router.chat_or_code(
                    prompt=prompt
                    + "\nВерни ТОЛЬКО JSON с полями: title, subtitle, chapters (список объектов с chapter_num, objective_code, title, learning_goal, key_points, recommended_blocks, planned_visuals), exam_target_points.",
                    system_prompt=ARCHITECT_SYSTEM_PROMPT,
                    temperature=0.2,
                    max_tokens=6144,
                    role="reasoning_code",
                    json_mode=True,
                )
                parsed = _extract_json_dict(raw)
                arch = BookArchitecture.model_validate(parsed)
                return _sanitize_architecture_tools(arch, strategy)
            except Exception as e_plain:
                last_err = str(e_plain)
                _log.warning("[Architect] Plain JSON attempt %d failed: %s", attempt, e_plain)

    raise RuntimeError(
        f"Master Architect не смог построить план пособия по теме «{strategy.topic_title}» после 3 попыток: {last_err}"
    )
