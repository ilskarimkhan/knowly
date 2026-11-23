"""app/visual_director.py - Universal Multi-Tool Visual Director.

Selects and executes the best visual generation tool for every chapter:
1. 'web_image': Wikipedia Page Media + Wikimedia Commons with 5-step verification.
2. 'html_infographic': 5 structured HTML/CSS components (bar_composition, vertical_layers, process_flow, comparison_cards, timeline).
3. 'matplotlib_plot': Strictly quantitative mathematical curves or physical dependencies.
4. 'clean_omit': If no verified relevant visual can be created, cleanly omit it (NEVER insert a foreign image or sin(x)).
"""

from __future__ import annotations

import logging

from app.academic_plotter import CHART_ARCHETYPE_GENERATORS, get_fallback_plot_by_archetype
from app.ai_router import ai_router
from app.handbook_schema import PlannedVisualSpec
from app.infographics import render_html_infographic
from app.prompts import INFOGRAPHIC_DATA_PROMPT
from app.visual_engine import visual_engine

_logger = logging.getLogger(__name__)


async def generate_structured_html_infographic(
    spec: PlannedVisualSpec,
    topic: str,
    subject: str,
    language: str = "ru",
    palette: dict[str, str] | None = None,
) -> tuple[str, str] | None:
    """Generates structured JSON data and renders publishing-grade HTML/CSS infographic.

    Returns (html_string, source_attribution) or None.
    """
    prompt = INFOGRAPHIC_DATA_PROMPT.format(
        topic=topic,
        subject=subject,
        language="русский" if language == "ru" else "қазақша",
        description=spec.description or spec.caption,
        caption=spec.caption,
    )
    sys_prompt = "You are a master educational infographic designer. Generate valid structured JSON matching one of the 5 infographic formats."

    try:
        data = await ai_router.chat_structured(
            dict,
            prompt,
            system_prompt=sys_prompt,
            role="fast",
            temperature=0.2,
        )
        if data and isinstance(data, dict):
            kind = data.get("kind") or "process_flow"
            html_snippet = render_html_infographic(kind, data, palette=palette)
            if html_snippet and len(html_snippet) > 100:
                attr = (
                    "Инфографика Knowly Academic"
                    if language == "ru"
                    else "Knowly Academic инфографикасы"
                )
                return html_snippet, attr
    except Exception as e:
        _logger.warning("[VisualDirector] Infographic generation error: %s", e)

    return None


async def execute_chapter_visual(
    spec: PlannedVisualSpec,
    topic: str,
    subject: str,
    subject_profile: str = "earth_life_science",
    language: str = "ru",
    palette: dict[str, str] | None = None,
) -> tuple[str, bytes | None, str | None, str] | None:
    """Dispatches visual creation to the best suited tool.

    Returns:
        (caption, png_bytes, html_snippet, source_attribution) or None (Clean Omit)
    """
    tool = (spec.visual_tool or "web_image").lower().strip()
    clean_desc = (spec.description or "").lower()
    clean_topic = topic.lower()

    # Guardrail 1: Never use matplotlib for humanities, geography, or anatomy!
    if tool == "matplotlib_plot":
        # Only allow matplotlib if archetype is explicitly quantitative and matches topic
        is_trig = any(k in clean_topic for k in ("тригонометр", "синус", "косинус", "бұрыш"))
        is_action_pot = any(k in clean_desc for k in ("потенциал", "әрекет", "деполяриз")) and "биолог" in subject.lower()
        if not (is_trig or is_action_pot or spec.chart_archetype in CHART_ARCHETYPE_GENERATORS):
            _logger.info("[VisualDirector] Redirecting non-quantitative visual from matplotlib to web_image/infographic")
            tool = "web_image" if spec.search_queries else "html_infographic"

    # Tool 1: web_image (Wikipedia Media API + Wikimedia Commons)
    if tool == "web_image" or spec.search_queries:
        queries = spec.search_queries or [f"{topic} diagram", f"{topic} {subject}"]
        v_kind = "map" if any(k in clean_desc for k in ("карта", "картасы", "map", "атлас")) else "diagram"

        img_bytes, attr = await visual_engine.fetch_scientific_visual(
            topic=topic,
            subject=subject,
            caption=spec.caption,
            search_queries=queries,
            visual_kind=v_kind,
            language=language,
        )
        if img_bytes and len(img_bytes) > 2000:
            return spec.caption, img_bytes, None, attr

        # If web image failed verification, smoothly fall back to HTML/CSS infographic
        _logger.info("[VisualDirector] Web image not verified for '%s', transitioning to HTML infographic", topic)
        tool = "html_infographic"

    # Tool 2: html_infographic (Structured 5-component HTML/CSS)
    if tool in ("html_infographic", "svg_diagram"):
        info_res = await generate_structured_html_infographic(
            spec, topic=topic, subject=subject, language=language, palette=palette
        )
        if info_res:
            html_snippet, source_label = info_res
            return spec.caption, None, html_snippet, source_label

    # Tool 3: matplotlib_plot (STRICTLY quantitative)
    if tool == "matplotlib_plot":
        archetype = spec.chart_archetype
        if archetype and archetype in CHART_ARCHETYPE_GENERATORS:
            cap, plot_bytes = get_fallback_plot_by_archetype(
                archetype=archetype,
                desc=spec.description,
                lang=language,
                subject=subject,
            )
            if plot_bytes and len(plot_bytes) > 1000:
                src_label = (
                    "Построено расчётным методом (Matplotlib)"
                    if language == "ru"
                    else "Есептеу әдісімен құрылған (Matplotlib)"
                )
                return cap, plot_bytes, None, src_label

    # Fail-Safe Clean Omit: Never return a foreign image or sin(x)!
    _logger.info("[VisualDirector] Clean omit for visual in topic '%s' (no unverified foreign visual inserted)", topic)
    return None
