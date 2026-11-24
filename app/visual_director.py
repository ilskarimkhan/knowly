"""app/visual_director.py - Universal Multi-Tool Visual Director.

Selects and executes the best visual generation tool for every chapter:
1. 'html_infographic': 5 publishing-grade vector HTML/CSS components (zero foreign text, zero emojis).
2. 'web_image': Strictly verified Wikipedia / Wikimedia scientific maps & diagrams (fallback to infographic).
3. 'matplotlib_plot': Strictly quantitative mathematical/physical curves with cross-chapter uniqueness.
4. Clean Omit: Returns ("", None, None, "") if no verified visual is appropriate (never inserts foreign plots).
"""

from __future__ import annotations

import logging
from typing import Any

from app.academic_plotter import CHART_ARCHETYPE_GENERATORS, get_fallback_plot_by_archetype
from app.ai_router import ai_router
from app.handbook_schema import PlannedVisualSpec
from app.infographics import render_html_infographic
from app.prompts import INFOGRAPHIC_DATA_PROMPT
from app.visual_engine import visual_engine

_logger = logging.getLogger(__name__)


def _build_chapter_grounded_infographic(
    topic: str,
    caption: str,
    chapter_content: Any = None,
    palette: dict[str, str] | None = None,
) -> str:
    """Synthesizes a clean HTML infographic strictly from the current chapter's own definitions/sections."""
    if not chapter_content:
        return ""
    defs = getattr(chapter_content, "definitions", None) or []
    secs = getattr(chapter_content, "theory_sections", None) or []

    if len(defs) >= 2:
        cards = []
        for d in defs[:3]:
            term = getattr(d, "term", "") or (d.get("term", "") if isinstance(d, dict) else "")
            defn = getattr(d, "definition", "") or (
                d.get("definition", "") if isinstance(d, dict) else ""
            )
            if term and defn:
                short_sents = [s.strip() for s in defn.split(".") if s.strip()][:2]
                cards.append(
                    {
                        "title": term,
                        "badge": "Понятие",
                        "traits": short_sents or [defn[:110]],
                    }
                )
        if len(cards) >= 2:
            return render_html_infographic(
                "comparison_cards",
                {"title": caption or topic, "cards": cards},
                palette=palette,
            )

    if len(secs) >= 2:
        steps = []
        for idx, s in enumerate(secs[:4], 1):
            sub = getattr(s, "subheading", "") or (
                s.get("subheading", "") if isinstance(s, dict) else ""
            )
            exp = getattr(s, "explanation", "") or (
                s.get("explanation", "") if isinstance(s, dict) else ""
            )
            first_sent = exp.split(".")[0].strip()[:100] + "." if exp else ""
            steps.append({"num": idx, "title": sub or f"Раздел {idx}", "desc": first_sent})
        if len(steps) >= 2:
            return render_html_infographic(
                "process_flow",
                {"title": caption or topic, "steps": steps},
                palette=palette,
            )

    return ""


async def generate_structured_html_infographic(
    spec: PlannedVisualSpec,
    topic: str,
    subject: str,
    language: str = "ru",
    palette: dict[str, str] | None = None,
    chapter_content: Any = None,
) -> tuple[str, str] | None:
    """Generates structured JSON data and renders publishing-grade HTML/CSS infographic."""
    prompt = INFOGRAPHIC_DATA_PROMPT.format(
        topic=topic,
        subject=subject,
        language="русский" if language == "ru" else "қазақша",
        description=spec.description or spec.caption,
        caption=spec.caption,
    )
    sys_prompt = (
        "You are an academic textbook infographic art director. "
        "Generate valid JSON matching one of the 5 infographic formats without emojis."
    )
    attr = (
        "Аналитическая схема издания"
        if language == "ru"
        else "Басылымның аналитикалық сызбасы"
    )

    try:
        data = await ai_router.chat_structured(
            dict,
            prompt,
            system_prompt=sys_prompt,
            role="fast_nlu",
            temperature=0.2,
        )
        if data and isinstance(data, dict):
            kind = data.get("kind") or "process_flow"
            html_snippet = render_html_infographic(kind, data, palette=palette)
            if html_snippet and len(html_snippet) > 100:
                return html_snippet, attr
    except Exception as e:
        _logger.warning("[VisualDirector] Infographic LLM call notice: %s", e)

    # Chapter-grounded fallback infographic (zero cross-subject leaks)
    grounded_html = _build_chapter_grounded_infographic(
        topic=topic,
        caption=spec.caption or topic,
        chapter_content=chapter_content,
        palette=palette,
    )
    if grounded_html and len(grounded_html) > 100:
        return grounded_html, attr

    return None


async def execute_chapter_visual(
    spec: PlannedVisualSpec,
    topic: str,
    subject: str,
    subject_profile: str = "earth_life_science",
    language: str = "ru",
    palette: dict[str, str] | None = None,
    used_archetypes: set[str] | None = None,
    chapter_content: Any = None,
) -> tuple[str, bytes | None, str | None, str]:
    """Dispatches visual creation to the best suited tool with strict quality & uniqueness gates.

    Returns:
        (caption, png_bytes, html_snippet, source_attribution)
        Returns ("", None, None, "") when cleanly omitted.
    """
    tool = (spec.visual_tool or "html_infographic").lower().strip()
    clean_desc = f"{spec.description or ''} {spec.caption or ''}".lower()
    clean_topic = topic.lower()

    # Guardrail 1: Never use matplotlib for humanities, geography, or non-quantitative anatomy!
    if tool == "matplotlib_plot":
        is_quant_subj = subject_profile == "quantitative" or any(
            k in subject.lower() for k in ("математ", "алгебр", "геометр", "физик", "хими")
        )
        is_bio_curve = (
            any(k in clean_desc for k in ("потенциал", "әрекет", "скорост", "кинетик", "фермент"))
            and "биолог" in subject.lower()
        )
        if not (is_quant_subj or is_bio_curve):
            _logger.info(
                "[VisualDirector] Redirecting non-quantitative visual from matplotlib to html_infographic"
            )
            tool = "html_infographic"

    # Tool 1: Structured Publishing-Grade HTML/CSS Infographic (Primary for conceptual clarity)
    if tool in ("html_infographic", "svg_diagram", "infographic"):
        info_res = await generate_structured_html_infographic(
            spec,
            topic=topic,
            subject=subject,
            language=language,
            palette=palette,
            chapter_content=chapter_content,
        )
        if info_res:
            html_snippet, source_label = info_res
            return spec.caption or topic, None, html_snippet, source_label

    # Tool 2: Verified Scientific Web Image (ONLY when explicitly requested with specific queries)
    if tool == "web_image":
        if spec.search_queries:
            v_kind = (
                "map"
                if any(k in clean_desc for k in ("карта", "картасы", "map", "атлас"))
                else "diagram"
            )
            img_bytes, attr = await visual_engine.fetch_scientific_visual(
                topic=topic,
                subject=subject,
                caption=spec.caption or topic,
                search_queries=spec.search_queries,
                visual_kind=v_kind,
                language=language,
            )
            if img_bytes and len(img_bytes) > 3000:
                return spec.caption or topic, img_bytes, None, attr

        # Smooth transition to localized HTML/CSS infographic when web image is rejected/unavailable
        _logger.info(
            "[VisualDirector] Transitioning '%s' from web_image to clean HTML infographic",
            topic,
        )
        info_res = await generate_structured_html_infographic(
            spec,
            topic=topic,
            subject=subject,
            language=language,
            palette=palette,
            chapter_content=chapter_content,
        )
        if info_res:
            html_snippet, source_label = info_res
            return spec.caption or topic, None, html_snippet, source_label

    # Tool 3: Quantitative Matplotlib Plot (with cross-chapter uniqueness enforcement!)
    if tool == "matplotlib_plot":
        archetype = (spec.chart_archetype or "").strip().lower()
        cap, plot_bytes = get_fallback_plot_by_archetype(
            archetype=archetype,
            desc=f"{spec.description} {spec.caption} {clean_topic}",
            lang=language,
            subject=subject,
        )
        # Determine resolved archetype key to enforce uniqueness
        resolved_key = archetype if archetype in CHART_ARCHETYPE_GENERATORS else cap
        already_used = used_archetypes is not None and resolved_key in used_archetypes

        if plot_bytes and len(plot_bytes) > 1000 and not already_used:
            if used_archetypes is not None and resolved_key:
                used_archetypes.add(resolved_key)
            src_label = (
                "Расчётная математическая модель (Matplotlib)"
                if language == "ru"
                else "Есептеу математикалық моделі (Matplotlib)"
            )
            return spec.caption or cap, plot_bytes, None, src_label

        # If archetype was already used or not matched, build a distinct custom plot or analytical infographic!
        info_res = await generate_structured_html_infographic(
            spec,
            topic=topic,
            subject=subject,
            language=language,
            palette=palette,
            chapter_content=chapter_content,
        )
        if info_res:
            html_snippet, source_label = info_res
            return spec.caption or topic, None, html_snippet, source_label

    _logger.info("[VisualDirector] Clean omit for visual in topic '%s'", topic)
    return "", None, None, ""
