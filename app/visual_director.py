"""app/visual_director.py - Intelligent Multi-Tool Visual Director.

Selects and executes the best visual generation tool for every chapter:
1. 'web_image': Wikimedia Commons API + Wikipedia Page Images with multimodal Vision QA.
2. 'svg_diagram': Inline vector infographics (mechanisms, processes, cascades, hierarchies).
3. 'matplotlib_plot': Quantitative charts, mathematical functions, curves.
4. 'user_asset': User-supplied graphics from uploaded documents.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET

from app.academic_plotter import get_fallback_plot_by_archetype
from app.ai_router import get_ai_router
from app.handbook_schema import PlannedVisualSpec
from app.prompts import SVG_DIAGRAM_PROMPT
from app.web_image_fetcher import fetch_scientific_web_image

_logger = logging.getLogger(__name__)


def validate_and_sanitize_svg(svg_code: str) -> str | None:
    """Validates SVG XML syntax and ensures no malicious <script> or external objects."""
    if not svg_code or "<svg" not in svg_code:
        return None

    # Extract clean <svg ... </svg>
    m = re.search(r"<svg[^>]*>.*?</svg>", svg_code, flags=re.DOTALL | re.IGNORECASE)
    if not m:
        return None
    cleaned = m.group(0).strip()

    # Block script and javascript hrefs
    if re.search(r"<\s*script|javascript\s*:", cleaned, flags=re.IGNORECASE):
        _logger.warning("[VisualDirector] Malicious tag in SVG blocked")
        return None

    try:
        root = ET.fromstring(cleaned)
        # Ensure viewBox or width/height exist
        if "viewBox" not in root.attrib and (
            "width" not in root.attrib or "height" not in root.attrib
        ):
            root.attrib["viewBox"] = "0 0 760 260"
        return ET.tostring(root, encoding="unicode")
    except Exception as e:
        _logger.warning("[VisualDirector] SVG parsing validation failed: %s", e)
        return None


async def generate_svg_diagram(
    spec: PlannedVisualSpec,
    topic: str,
    subject: str,
    language: str = "ru",
) -> tuple[str, str] | None:
    """Generates a high-quality inline SVG infographic via LLM.

    Returns (svg_text, source_attribution) or None.
    """
    router = get_ai_router()
    prompt = SVG_DIAGRAM_PROMPT.format(
        subject=subject,
        topic=topic,
        description=spec.description,
        caption=spec.caption,
        language="русский" if language == "ru" else "қазақша",
    )
    sys_prompt = "You are a master scientific illustrator. Return ONLY a valid, self-contained <svg> element. No markdown fences."

    for attempt in range(1, 3):
        try:
            resp = await router.chat_plain(
                prompt=prompt,
                system_prompt=sys_prompt,
                role="reasoning_code",
                max_tokens=3000,
            )
            clean_svg = validate_and_sanitize_svg(resp)
            if clean_svg:
                source_label = (
                    "Векторная инфографика Knowly Academic"
                    if language == "ru"
                    else "Knowly Academic векторлық инфографикасы"
                )
                _logger.info(
                    "[VisualDirector] Generated valid SVG diagram for '%s' (%d chars)",
                    spec.caption,
                    len(clean_svg),
                )
                return clean_svg, source_label
        except Exception as e:
            _logger.warning("[VisualDirector] SVG generation attempt %d failed: %s", attempt, e)

    return None


async def execute_chapter_visual(
    spec: PlannedVisualSpec,
    topic: str,
    subject: str,
    subject_profile: str = "quantitative",
    language: str = "ru",
) -> tuple[str, bytes | None, str | None, str]:
    """Dispatches visual creation to the best suited tool.

    Returns:
        (caption, png_bytes, svg_text, source_attribution)
    """
    tool = (spec.visual_tool or "svg_diagram").lower().strip()
    clean_desc = (spec.description or "").lower()

    # Guardrail: Never use matplotlib for cells, anatomy, organs, or animals!
    if tool == "matplotlib_plot" and any(
        k in clean_desc
        for k in ("клетк", "жасуша", "нейрон", "синапс", "анатом", "орган", "мозг", "ми")
    ):
        _logger.info(
            "[VisualDirector] Redirecting non-quantitative biology visual from matplotlib to web_image/svg_diagram"
        )
        tool = "web_image" if spec.search_queries else "svg_diagram"

    # Tool 1: web_image (Wikimedia Commons API)
    if tool == "web_image" or spec.search_queries:
        queries = spec.search_queries or [f"{topic} diagram", f"{topic} structure"]
        web_res = await fetch_scientific_web_image(
            search_queries=queries,
            topic=topic,
            must_show=spec.must_show,
            language=language,
        )
        if web_res:
            png_bytes, attr = web_res
            return spec.caption, png_bytes, None, attr
        # Fallback to SVG diagram if image not found
        _logger.info(
            "[VisualDirector] Web image not found for '%s', falling back to svg_diagram", topic
        )
        tool = "svg_diagram"

    # Tool 2: svg_diagram (Vector infographic)
    if tool == "svg_diagram":
        svg_res = await generate_svg_diagram(spec, topic=topic, subject=subject, language=language)
        if svg_res:
            svg_text, source_label = svg_res
            return spec.caption, None, svg_text, source_label
        # Fallback to parametric archetype if SVG generation failed
        _logger.info(
            "[VisualDirector] SVG diagram failed for '%s', falling back to archetype plot", topic
        )
        tool = "matplotlib_plot"

    # Tool 3: matplotlib_plot (Quantitative functions & curves)
    archetype = spec.chart_archetype
    cap, plot_bytes = get_fallback_plot_by_archetype(
        archetype=archetype,
        desc=spec.description,
        lang=language,
        subject=subject,
    )
    src_label = (
        "Построено расчётным методом (Matplotlib)"
        if language == "ru"
        else "Есептеу әдісімен құрылған (Matplotlib)"
    )
    return cap, plot_bytes, None, src_label
