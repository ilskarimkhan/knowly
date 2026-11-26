"""app/presentation_generator.py - Academic PowerPoint (16:9) presentation generator.

Creates publication-quality .pptx slide decks based on study notes and 300 DPI infographics:
  1. Title slide (Title, subject badge, subtitle, academic branding).
  2. Goals & agenda (Objectives, concepts, methodology).
  3. Theoretical foundations (Key definitions, phenomena, core concepts).
  4. Mathematical laws and formulas (Formula cards, variables, SI units).
  5. Visual model and schematic (Embedded 300 DPI infographic poster with structural notes).
  6. Self-assessment & questions (Flashcard question/answer pairs).
  7. Key conclusions and summary (Main takeaways, practical applications).
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import re
from typing import Any

import pptx
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt
from pydantic import BaseModel, Field

_log = logging.getLogger("knowly.presentation")


def _rgb_tuple_to_hex(rgb: RGBColor | tuple[int, int, int]) -> str:
    return f"#{int(rgb[0]):02X}{int(rgb[1]):02X}{int(rgb[2]):02X}"


def build_wcag_presentation_palette(
    *,
    archetype: str = "academic_textbook",
    primary_hex: str | None = None,
    accent_hex: str | None = None,
    soft_bg_hex: str | None = None,
    tint_bg_hex: str | None = None,
    is_dark: bool = False,
) -> dict[str, Any]:
    """Builds a WCAG 2.1 contrast-verified 16:9 presentation palette reusing Strategist rules."""
    from app.strategist import (
        DEFAULT_ARCHETYPE_PALETTES,
        _hex_to_rgb,
        ensure_light_tint,
        ensure_wcag_contrast,
    )

    preset = DEFAULT_ARCHETYPE_PALETTES.get(
        archetype, DEFAULT_ARCHETYPE_PALETTES["academic_textbook"]
    )
    p_hex = ensure_wcag_contrast(primary_hex or preset["primary_hex"], "#FFFFFF", min_ratio=4.5)
    a_hex = ensure_wcag_contrast(accent_hex or preset["accent_hex"], "#FFFFFF", min_ratio=4.5)
    bg_hex = ensure_light_tint(soft_bg_hex or preset["soft_bg_hex"], fallback="#F8FAFC")
    tint_hex = ensure_light_tint(tint_bg_hex or preset["tint_bg_hex"], fallback="#EFF6FF")

    pr, pg, pb = _hex_to_rgb(p_hex)
    ar, ag, ab = _hex_to_rgb(a_hex)
    sr, sg, sb = _hex_to_rgb(bg_hex)
    tr, tg, tb = _hex_to_rgb(tint_hex)

    return {
        "primary": RGBColor(pr, pg, pb),
        "primary_dark": RGBColor(
            max(0, int(pr * 0.78)), max(0, int(pg * 0.78)), max(0, int(pb * 0.78))
        ),
        "primary_light": RGBColor(tr, tg, tb),
        "badge_bg": RGBColor(tr, tg, tb),
        "title": RGBColor(15, 23, 42) if not is_dark else RGBColor(248, 250, 252),
        "body": RGBColor(51, 65, 85) if not is_dark else RGBColor(203, 213, 225),
        "muted": RGBColor(100, 116, 139) if not is_dark else RGBColor(148, 163, 184),
        "card_bg": RGBColor(255, 255, 255) if not is_dark else RGBColor(30, 41, 59),
        "card_border": RGBColor(203, 213, 225) if not is_dark else RGBColor(51, 65, 85),
        "accent": RGBColor(ar, ag, ab),
        "slide_bg": RGBColor(sr, sg, sb) if not is_dark else RGBColor(15, 23, 42),
        "is_dark": is_dark,
        "name": archetype,
        "primary_hex": p_hex,
        "accent_hex": a_hex,
    }


def _palette_hex_pair(palette: dict[str, Any]) -> tuple[str, str]:
    p_hex = str(palette.get("primary_hex") or "")
    a_hex = str(palette.get("accent_hex") or "")
    if not p_hex and "primary" in palette:
        p_hex = _rgb_tuple_to_hex(palette["primary"])
    if not a_hex and "accent" in palette:
        a_hex = _rgb_tuple_to_hex(palette["accent"])
    return p_hex or "#1E3A8A", a_hex or "#059669"


def get_subject_palette(subject: str, theme: str | None = None) -> dict[str, Any]:
    """Returns elegant academic color palette matching the discipline, archetype, or explicit theme."""
    if theme in ("academic_textbook", "visual_atlas", "field_guide", "historical_chronicle"):
        return build_wcag_presentation_palette(archetype=theme)
    if theme == "dark_slate":
        return {
            "primary": RGBColor(56, 189, 248),  # Sky-400
            "primary_dark": RGBColor(14, 165, 233),  # Sky-500
            "primary_light": RGBColor(12, 74, 110),  # Sky-900
            "badge_bg": RGBColor(12, 74, 110),  # Sky-900
            "title": RGBColor(248, 250, 252),  # Slate-50
            "body": RGBColor(203, 213, 225),  # Slate-300
            "muted": RGBColor(148, 163, 184),  # Slate-400
            "card_bg": RGBColor(30, 41, 59),  # Slate-800
            "card_border": RGBColor(51, 65, 85),  # Slate-700
            "accent": RGBColor(52, 211, 153),  # Emerald-400
            "slide_bg": RGBColor(15, 23, 42),  # Slate-900
            "is_dark": True,
        }
    elif theme == "cyber_indigo":
        return {
            "primary": RGBColor(129, 140, 248),  # Indigo-400
            "primary_dark": RGBColor(99, 102, 241),  # Indigo-500
            "primary_light": RGBColor(49, 46, 129),  # Indigo-950
            "badge_bg": RGBColor(49, 46, 129),  # Indigo-950
            "title": RGBColor(250, 250, 250),  # Zinc-50
            "body": RGBColor(228, 228, 231),  # Zinc-300
            "muted": RGBColor(161, 161, 170),  # Zinc-400
            "card_bg": RGBColor(39, 39, 42),  # Zinc-800
            "card_border": RGBColor(63, 63, 70),  # Zinc-700
            "accent": RGBColor(192, 132, 252),  # Purple-400
            "slide_bg": RGBColor(24, 24, 27),  # Zinc-900
            "is_dark": True,
        }
    elif theme == "nature_emerald":
        return {
            "primary": RGBColor(5, 150, 105),  # Emerald-600
            "primary_dark": RGBColor(4, 120, 87),  # Emerald-700
            "primary_light": RGBColor(236, 253, 245),  # Emerald-50
            "badge_bg": RGBColor(209, 250, 229),  # Emerald-100
            "title": RGBColor(6, 78, 59),  # Emerald-900
            "body": RGBColor(51, 65, 85),  # Slate-700
            "muted": RGBColor(100, 116, 139),  # Slate-500
            "card_bg": RGBColor(255, 255, 255),
            "card_border": RGBColor(167, 243, 208),  # Emerald-200
            "accent": RGBColor(16, 185, 129),  # Emerald-500
            "slide_bg": RGBColor(240, 253, 244),  # Emerald-50
            "is_dark": False,
        }
    elif theme == "minimal_light":
        return {
            "primary": RGBColor(37, 99, 235),  # Blue-600
            "primary_dark": RGBColor(29, 78, 216),  # Blue-700
            "primary_light": RGBColor(239, 246, 255),  # Blue-50
            "badge_bg": RGBColor(219, 234, 254),  # Blue-100
            "title": RGBColor(15, 23, 42),  # Slate-900
            "body": RGBColor(51, 65, 85),  # Slate-700
            "muted": RGBColor(100, 116, 139),  # Slate-500
            "card_bg": RGBColor(255, 255, 255),
            "card_border": RGBColor(226, 232, 240),  # Slate-200
            "accent": RGBColor(14, 165, 233),  # Sky-500
            "slide_bg": RGBColor(255, 255, 255),
            "is_dark": False,
        }
    elif theme == "royal_navy":
        return {
            "primary": RGBColor(30, 58, 138),  # Blue-900
            "primary_dark": RGBColor(15, 23, 42),  # Slate-900
            "primary_light": RGBColor(239, 246, 255),  # Blue-50
            "badge_bg": RGBColor(219, 234, 254),  # Blue-100
            "title": RGBColor(15, 23, 42),
            "body": RGBColor(51, 65, 85),
            "muted": RGBColor(100, 116, 139),
            "card_bg": RGBColor(255, 255, 255),
            "card_border": RGBColor(191, 219, 254),  # Blue-200
            "accent": RGBColor(2, 132, 199),  # Sky-600
            "slide_bg": RGBColor(248, 250, 252),  # Slate-50
            "is_dark": False,
        }
    elif theme == "crimson_amber":
        return {
            "primary": RGBColor(217, 119, 6),  # Amber-600
            "primary_dark": RGBColor(180, 83, 9),  # Amber-700
            "primary_light": RGBColor(254, 243, 199),  # Amber-50
            "badge_bg": RGBColor(254, 243, 199),
            "title": RGBColor(24, 24, 27),  # Zinc-900
            "body": RGBColor(63, 63, 70),  # Zinc-700
            "muted": RGBColor(113, 113, 122),  # Zinc-500
            "card_bg": RGBColor(255, 255, 255),
            "card_border": RGBColor(253, 230, 138),  # Amber-200
            "accent": RGBColor(220, 38, 38),  # Red-600
            "slide_bg": RGBColor(255, 251, 235),  # Amber-50 / warm ivory
            "is_dark": False,
        }
    elif theme == "sunset_terracotta":
        return {
            "primary": RGBColor(234, 88, 12),  # Orange-600 / Terracotta
            "primary_dark": RGBColor(194, 65, 12),  # Orange-700
            "primary_light": RGBColor(255, 247, 237),  # Orange-50
            "badge_bg": RGBColor(254, 215, 170),  # Orange-200
            "title": RGBColor(28, 25, 23),  # Stone-900
            "body": RGBColor(68, 64, 60),  # Stone-700
            "muted": RGBColor(120, 113, 108),  # Stone-500
            "card_bg": RGBColor(255, 255, 255),
            "card_border": RGBColor(254, 215, 170),  # Orange-200
            "accent": RGBColor(249, 115, 22),  # Orange-500
            "slide_bg": RGBColor(255, 250, 245),
            "is_dark": False,
        }
    elif theme == "electric_purple":
        return {
            "primary": RGBColor(124, 58, 237),  # Violet-600
            "primary_dark": RGBColor(109, 40, 217),  # Violet-700
            "primary_light": RGBColor(245, 243, 255),  # Violet-50
            "badge_bg": RGBColor(237, 233, 254),  # Violet-100
            "title": RGBColor(15, 23, 42),
            "body": RGBColor(51, 65, 85),
            "muted": RGBColor(100, 116, 139),
            "card_bg": RGBColor(255, 255, 255),
            "card_border": RGBColor(221, 214, 254),  # Violet-200
            "accent": RGBColor(168, 85, 247),  # Purple-500
            "slide_bg": RGBColor(250, 245, 255),
            "is_dark": False,
        }

    # Subject-based dynamic matching
    low = subject.lower()

    if any(k in low for k in ("биолог", "эколог", "природ", "ботаник", "медицин")):
        # Forest Emerald & Mint
        return {
            "primary": RGBColor(5, 150, 105),  # Emerald-600
            "primary_dark": RGBColor(4, 120, 87),  # Emerald-700
            "primary_light": RGBColor(236, 253, 245),  # Emerald-50
            "badge_bg": RGBColor(209, 250, 229),  # Emerald-100
            "title": RGBColor(15, 23, 42),  # Slate-900
            "body": RGBColor(51, 65, 85),  # Slate-700
            "muted": RGBColor(100, 116, 139),  # Slate-500
            "card_bg": RGBColor(255, 255, 255),
            "card_border": RGBColor(203, 213, 225),  # Slate-300
            "accent": RGBColor(16, 185, 129),  # Emerald-500
            "slide_bg": RGBColor(255, 255, 255),
            "is_dark": False,
        }
    elif any(k in low for k in ("хим", "энерг", "термодин", "тепло")):
        # Warm Amber & Crimson
        return {
            "primary": RGBColor(217, 119, 6),  # Amber-600
            "primary_dark": RGBColor(180, 83, 9),  # Amber-700
            "primary_light": RGBColor(254, 243, 199),  # Amber-50
            "badge_bg": RGBColor(254, 243, 199),
            "title": RGBColor(15, 23, 42),
            "body": RGBColor(51, 65, 85),
            "muted": RGBColor(100, 116, 139),
            "card_bg": RGBColor(255, 255, 255),
            "card_border": RGBColor(203, 213, 225),
            "accent": RGBColor(220, 38, 38),  # Red-600
            "slide_bg": RGBColor(255, 255, 255),
            "is_dark": False,
        }
    elif any(k in low for k in ("матем", "информ", "алгебр", "геометр", "програм", "ai", "ии")):
        # Deep Indigo & Violet
        return {
            "primary": RGBColor(79, 70, 229),  # Indigo-600
            "primary_dark": RGBColor(67, 56, 202),  # Indigo-700
            "primary_light": RGBColor(238, 242, 255),  # Indigo-50
            "badge_bg": RGBColor(224, 231, 255),
            "title": RGBColor(15, 23, 42),
            "body": RGBColor(51, 65, 85),
            "muted": RGBColor(100, 116, 139),
            "card_bg": RGBColor(255, 255, 255),
            "card_border": RGBColor(203, 213, 225),
            "accent": RGBColor(124, 58, 237),  # Violet-600
            "slide_bg": RGBColor(255, 255, 255),
            "is_dark": False,
        }
    elif any(k in low for k in ("истор", "философ", "литератур", "общество", "право", "культура")):
        # Crimson Amber & Warm Ivory
        return {
            "primary": RGBColor(217, 119, 6),  # Amber-600
            "primary_dark": RGBColor(180, 83, 9),  # Amber-700
            "primary_light": RGBColor(254, 243, 199),  # Amber-50
            "badge_bg": RGBColor(254, 243, 199),
            "title": RGBColor(24, 24, 27),
            "body": RGBColor(63, 63, 70),
            "muted": RGBColor(113, 113, 122),
            "card_bg": RGBColor(255, 255, 255),
            "card_border": RGBColor(253, 230, 138),
            "accent": RGBColor(220, 38, 38),
            "slide_bg": RGBColor(255, 251, 235),
            "is_dark": False,
        }
    elif any(k in low for k in ("эконом", "бизнес", "финанс", "маркетинг", "менеджмент")):
        # Royal Navy & Sky
        return {
            "primary": RGBColor(30, 58, 138),  # Blue-900
            "primary_dark": RGBColor(15, 23, 42),
            "primary_light": RGBColor(239, 246, 255),
            "badge_bg": RGBColor(219, 234, 254),
            "title": RGBColor(15, 23, 42),
            "body": RGBColor(51, 65, 85),
            "muted": RGBColor(100, 116, 139),
            "card_bg": RGBColor(255, 255, 255),
            "card_border": RGBColor(191, 219, 254),
            "accent": RGBColor(2, 132, 199),
            "slide_bg": RGBColor(248, 250, 252),
            "is_dark": False,
        }
    elif any(k in low for k in ("квант", "астроном", "космос", "нейро")):
        # Electric Purple
        return {
            "primary": RGBColor(124, 58, 237),
            "primary_dark": RGBColor(109, 40, 217),
            "primary_light": RGBColor(245, 243, 255),
            "badge_bg": RGBColor(237, 233, 254),
            "title": RGBColor(15, 23, 42),
            "body": RGBColor(51, 65, 85),
            "muted": RGBColor(100, 116, 139),
            "card_bg": RGBColor(255, 255, 255),
            "card_border": RGBColor(221, 214, 254),
            "accent": RGBColor(168, 85, 247),
            "slide_bg": RGBColor(250, 245, 255),
            "is_dark": False,
        }
    else:
        # Classical Royal Blue (Physics, General Science)
        return {
            "primary": RGBColor(37, 99, 235),  # Blue-600
            "primary_dark": RGBColor(29, 78, 216),  # Blue-700
            "primary_light": RGBColor(239, 246, 255),  # Blue-50
            "badge_bg": RGBColor(219, 234, 254),  # Blue-100
            "title": RGBColor(15, 23, 42),
            "body": RGBColor(51, 65, 85),
            "muted": RGBColor(100, 116, 139),
            "card_bg": RGBColor(255, 255, 255),
            "card_border": RGBColor(203, 213, 225),
            "accent": RGBColor(5, 150, 105),  # Emerald-600
            "slide_bg": RGBColor(255, 255, 255),
            "is_dark": False,
        }


def clean_md(text: str) -> str:
    """Strips markdown bold, italics, code markers while preserving readable text."""
    if not text:
        return ""
    cleaned = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    cleaned = re.sub(r"\*(.+?)\*", r"\1", cleaned)
    cleaned = re.sub(r"`(.+?)`", r"\1", cleaned)
    cleaned = re.sub(r"^#+\s*", "", cleaned, flags=re.MULTILINE)
    return cleaned.strip()


def truncate_words(text: str, max_chars: int = 380) -> str:
    """Truncates text cleanly at a word boundary without cutting words in half."""
    if not text or len(text) <= max_chars:
        return text or ""
    trimmed = text[:max_chars]
    last_space = trimmed.rfind(" ")
    if last_space > max_chars // 2:
        trimmed = trimmed[:last_space]
    return trimmed.rstrip(".,;:- ") + "..."


def render_latex_formula(
    formula: str,
    color: str = "#0F172A",
    fontsize: int = 18,
    dpi: int = 300,
) -> bytes:
    """Renders mathematical or chemical formula into transparent high-res (300 DPI) PNG using Matplotlib mathtext.

    Gracefully handles chemistry reaction arrows (->, \to), fractions, sub/superscripts, Greek letters.
    Returns raw PNG bytes, or b'' if formula cannot be parsed.
    """
    if not formula or not formula.strip():
        return b""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        clean = formula.strip().strip("$")
        # Replace arrow notations for chemical / math reactions
        clean = clean.replace("->", r"\to ").replace("-->", r"\longrightarrow ")
        math_expr = f"${clean}$"

        fig = plt.figure(figsize=(9, 1.8), dpi=dpi)
        fig.patch.set_alpha(0.0)
        ax = fig.add_axes([0, 0, 1, 1])
        ax.axis("off")
        ax.patch.set_alpha(0.0)

        ax.text(
            0.5,
            0.5,
            math_expr,
            fontsize=fontsize,
            ha="center",
            va="center",
            color=color,
            usetex=False,
        )

        buf = io.BytesIO()
        plt.savefig(
            buf,
            format="png",
            dpi=dpi,
            transparent=True,
            bbox_inches="tight",
            pad_inches=0.08,
        )
        plt.close(fig)
        return buf.getvalue()
    except Exception as exc:
        _log.debug("LaTeX render fallback for '%s': %s", formula, exc)
        try:
            import matplotlib.pyplot as plt

            plt.close("all")
        except Exception:
            pass
        return b""


async def fetch_presentation_image_asset(
    query: str,
    subject: str = "",
    *,
    visual_kind: str = "diagram",
    language: str = "ru",
    used_urls: set[str] | None = None,
    used_hashes: set[str] | None = None,
) -> bytes:
    """Retrieves a verified scientific/educational visual via the unified Media & Asset Orchestrator."""
    if not query or os.getenv("KNOWLY_OFFLINE") == "1":
        return b""
    try:
        from app.media_orchestrator import search_verified_images
        from app.reflex_gate import clean_research_topic

        clean_q = (
            clean_research_topic(query) or re.sub(r"[^\w\s-]", " ", query, flags=re.UNICODE).strip()
        )
        clean_q = re.sub(
            r"\b(?:схема|структура|иллюстрация|рисунок|фото)\b",
            "",
            clean_q,
            flags=re.IGNORECASE,
        ).strip()
        search_queries = [q for q in (query.strip(), clean_q) if q]
        if subject and subject not in ("Общее", ""):
            search_queries.append(f"{clean_q} {subject}".strip())

        assets = await search_verified_images(
            search_queries,
            visual_kind=visual_kind,
            language=language,
            topic=clean_q or query,
            count=1,
            enable_vision=True,
            used_urls=used_urls,
            used_hashes=used_hashes,
        )
        if assets and len(assets[0].png_bytes) > 1500:
            return assets[0].png_bytes
    except Exception as exc:
        _log.debug("Presentation image asset retrieval fallback for '%s': %s", query, exc)
    return b""


async def fetch_presentation_media_bundle(
    topic: str,
    *,
    subject: str = "",
    language: str = "ru",
    slide_requests: list[tuple[int, str, str]] | None = None,
    user_files: list[str] | None = None,
    include_videos: bool = True,
    video_count: int = 3,
) -> dict[str, Any]:
    """Fetches per-slide unique verified visuals (user files + web_image) and educational videos concurrently."""
    out: dict[str, Any] = {"slide_assets": {}, "videos": [], "user_assets": []}
    if os.getenv("KNOWLY_OFFLINE") == "1":
        return out

    # 1. Extract images directly from user-uploaded PDFs/PPTX/DOCX/images first
    user_assets: list[dict[str, Any]] = []
    if user_files:
        try:
            from app.visual_orchestrator import extract_user_assets

            user_assets = await asyncio.to_thread(extract_user_assets, user_files)
            out["user_assets"] = user_assets
        except Exception as exc:
            _log.debug("User asset extraction in presentation skipped: %s", exc)

    from app.media_orchestrator import search_educational_videos, search_verified_images

    used_urls: set[str] = set()
    used_hashes: set[str] = set()
    slide_assets: dict[int, dict[str, Any]] = {}

    reqs = list(slide_requests or [])
    ua_idx = 0
    remaining_reqs: list[tuple[int, str, str]] = []
    for s_idx, raw_q, v_kind in reqs:
        if ua_idx < len(user_assets):
            ua = user_assets[ua_idx]
            ua_idx += 1
            slide_assets[s_idx] = {
                "png_bytes": ua["png_bytes"],
                "caption": ua.get("caption")
                or f"Материал пользователя ({ua.get('origin_file', '')})",
                "attribution": f"Файл пользователя: {ua.get('origin_file', 'doc')}",
            }
            if ua.get("md5"):
                used_hashes.add(str(ua["md5"]))
        else:
            remaining_reqs.append((s_idx, raw_q, v_kind))

    async def _fetch_slot(s_idx: int, raw_q: str, v_kind: str) -> None:
        imgs = await search_verified_images(
            [raw_q, topic] if raw_q != topic else [topic, f"{topic} {subject}".strip()],
            visual_kind=v_kind or "diagram",
            language=language,
            topic=topic,
            caption=raw_q,
            count=1,
            enable_vision=True,
            used_hashes=used_hashes,
            used_urls=used_urls,
        )
        if imgs:
            asset = imgs[0]
            slide_assets[s_idx] = {
                "png_bytes": asset.png_bytes,
                "caption": asset.title[:80],
                "attribution": asset.attribution,
                "source_url": asset.source_url,
            }

    tasks: list[Any] = [_fetch_slot(i, q, vk) for i, q, vk in remaining_reqs[:4]]
    videos_coro = (
        search_educational_videos(
            topic, language=language, subject=subject, max_results=video_count
        )
        if include_videos
        else asyncio.sleep(0, result=[])
    )
    results = await asyncio.gather(*tasks, videos_coro, return_exceptions=True)
    vids_res = results[-1]
    if isinstance(vids_res, list):
        out["videos"] = [
            {
                "title": v.title,
                "url": v.url,
                "channel": v.channel,
                "duration": v.duration_text,
                "language": v.language,
            }
            for v in vids_res
        ]
    out["slide_assets"] = slide_assets
    return out


def render_presentation_chart_png(chart_data: dict[str, Any], palette: dict[str, Any]) -> bytes:
    """Renders a 300 DPI theme-matched Matplotlib chart from quantitative slide data."""
    labels = [str(x) for x in (chart_data.get("labels") or [])][:8]
    raw_vals = chart_data.get("values") or []
    values: list[float] = []
    for v in raw_vals[: len(labels)]:
        try:
            values.append(float(v))
        except Exception:
            values.append(0.0)
    if not labels or len(values) != len(labels):
        return b""

    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        from app.plot_style import apply_academic_style

        p_hex, a_hex = _palette_hex_pair(palette)
        is_dark = bool(palette.get("is_dark"))
        apply_academic_style(p_hex, a_hex)

        fig, ax = plt.subplots(figsize=(7.2, 4.4), dpi=220)
        fig_bg = "#1E293B" if is_dark else "#FFFFFF"
        ax_bg = "#0F172A" if is_dark else "#F8FAFC"
        fg_txt = "#F8FAFC" if is_dark else "#0F172A"
        fig.patch.set_facecolor(fig_bg)
        ax.set_facecolor(ax_bg)

        chart_type = str(chart_data.get("chart_type") or "bar").lower()
        x_pos = list(range(len(labels)))
        if chart_type == "line":
            ax.plot(
                x_pos,
                values,
                marker="o",
                linewidth=2.8,
                markersize=8,
                color=p_hex,
                markerfacecolor=a_hex,
            )
            ax.fill_between(x_pos, values, color=p_hex, alpha=0.14)
        else:
            bar_colors = [p_hex if i % 2 == 0 else a_hex for i in range(len(labels))]
            bars = ax.bar(x_pos, values, color=bar_colors, width=0.58, edgecolor="none", zorder=3)
            for bar in bars:
                h = bar.get_height()
                ax.text(
                    bar.get_x() + bar.get_width() / 2.0,
                    h,
                    f"{h:g}",
                    ha="center",
                    va="bottom",
                    fontsize=9.5,
                    fontweight="bold",
                    color=fg_txt,
                )

        ax.set_xticks(x_pos)
        short_lbls = [lbl[:16] + ("…" if len(lbl) > 16 else "") for lbl in labels]
        ax.set_xticklabels(
            short_lbls,
            rotation=14 if any(len(s) > 10 for s in short_lbls) else 0,
            color=fg_txt,
            fontsize=9.5,
        )
        ax.tick_params(axis="y", colors=fg_txt, labelsize=9.5)
        ax.grid(axis="y", linestyle="--", alpha=0.25, zorder=0)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
        for spine in ("bottom", "left"):
            ax.spines[spine].set_color("#475569" if is_dark else "#CBD5E1")

        unit = str(chart_data.get("unit") or "").strip()
        if unit:
            ax.set_ylabel(unit, color=fg_txt, fontsize=10, fontweight="bold")
        c_title = str(chart_data.get("title") or "").strip()
        if c_title:
            ax.set_title(c_title[:70], color=fg_txt, fontsize=11.5, fontweight="bold", pad=12)

        plt.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=220, facecolor=fig_bg)
        plt.close(fig)
        return buf.getvalue()
    except Exception as exc:
        _log.debug("Presentation chart render skipped: %s", exc)
        return b""


def add_slide_header(
    slide: Any,
    title: str,
    subtitle: str,
    subject: str,
    palette: dict[str, Any],
) -> None:
    """Adds uniform academic header to content slides."""
    if palette.get("is_dark") or palette.get("slide_bg"):
        try:
            slide.background.fill.solid()
            slide.background.fill.fore_color.rgb = palette["slide_bg"]
        except Exception:
            pass

    # Top accent bar
    top_bar = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), Inches(13.333), Inches(0.12)
    )
    top_bar.fill.solid()
    top_bar.fill.fore_color.rgb = palette["primary"]
    top_bar.line.fill.background()

    # Subject badge pill
    subj_text = truncate_words(f"ПРЕДМЕТ: {subject.upper()}", 32)
    badge_w = min(max(2.8, len(subj_text) * 0.12), 4.5)
    badge = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE,
        Inches(0.9),
        Inches(0.4),
        Inches(badge_w),
        Inches(0.38),
    )
    badge.fill.solid()
    badge.fill.fore_color.rgb = palette["badge_bg"]
    badge.line.color.rgb = palette["primary"]
    badge.line.width = Pt(1.0)

    p_badge = badge.text_frame.paragraphs[0]
    p_badge.text = subj_text
    p_badge.font.name = "Segoe UI"
    p_badge.font.size = Pt(11)
    p_badge.font.bold = True
    p_badge.font.color.rgb = palette["primary_dark"]
    p_badge.alignment = PP_ALIGN.CENTER

    # Title box (aligned to 0.9" margin)
    tx_box = slide.shapes.add_textbox(Inches(0.9), Inches(0.85), Inches(11.5), Inches(0.8))
    tf = tx_box.text_frame
    tf.word_wrap = True
    tf.margin_top = Inches(0)
    tf.margin_left = Inches(0)

    p_title = tf.paragraphs[0]
    t_clean = clean_md(title)
    p_title.text = t_clean
    p_title.font.name = "Segoe UI"
    if len(t_clean) > 60:
        p_title.font.size = Pt(17)
    elif len(t_clean) > 40:
        p_title.font.size = Pt(21)
    else:
        p_title.font.size = Pt(24)
    p_title.font.bold = True
    p_title.font.color.rgb = palette["title"]

    if subtitle:
        p_sub = tf.add_paragraph()
        p_sub.text = clean_md(subtitle)
        p_sub.font.name = "Segoe UI"
        p_sub.font.size = Pt(13.5)
        p_sub.font.color.rgb = palette["muted"]
        p_sub.space_before = Pt(3)

    # Dividing line
    div = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE,
        Inches(0.9),
        Inches(1.75),
        Inches(11.533),
        Inches(0.02),
    )
    div.fill.solid()
    div.fill.fore_color.rgb = palette["card_border"]
    div.line.fill.background()

    # Watermark footer
    footer_box = slide.shapes.add_textbox(Inches(0.9), Inches(7.05), Inches(11.5), Inches(0.35))
    p_ft = footer_box.text_frame.paragraphs[0]
    p_ft.text = "Knowly AI · Академический доклад (16:9)"
    p_ft.font.name = "Segoe UI"
    p_ft.font.size = Pt(11)
    p_ft.font.color.rgb = palette["muted"]


def add_title_slide(
    prs: pptx.Presentation,
    title: str,
    subtitle: str,
    subject: str,
    palette: dict[str, Any],
) -> None:
    """Builds Slide 1: Elegant Title Slide."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    if palette.get("is_dark") or palette.get("slide_bg"):
        try:
            slide.background.fill.solid()
            slide.background.fill.fore_color.rgb = palette["slide_bg"]
        except Exception:
            pass

    # Left color strip
    strip = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), Inches(0.4), Inches(7.5)
    )
    strip.fill.solid()
    strip.fill.fore_color.rgb = palette["primary"]
    strip.line.fill.background()

    # Decorative background soft card
    bg_card = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE,
        Inches(1.2),
        Inches(0.9),
        Inches(11.2),
        Inches(5.7),
    )
    bg_card.fill.solid()
    bg_card.fill.fore_color.rgb = palette["card_bg"]
    bg_card.line.color.rgb = palette["card_border"]
    bg_card.line.width = Pt(1.5)

    # Subject badge
    badge = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE,
        Inches(1.7),
        Inches(1.4),
        Inches(3.2),
        Inches(0.45),
    )
    badge.fill.solid()
    badge.fill.fore_color.rgb = palette["badge_bg"]
    badge.line.color.rgb = palette["primary"]
    badge.line.width = Pt(1.2)

    p_badge = badge.text_frame.paragraphs[0]
    p_badge.text = f"ПРЕДМЕТ: {subject.upper()}"
    p_badge.font.name = "Segoe UI"
    p_badge.font.size = Pt(12)
    p_badge.font.bold = True
    p_badge.font.color.rgb = palette["primary_dark"]
    p_badge.alignment = PP_ALIGN.CENTER

    # Main Title text
    tx_box = slide.shapes.add_textbox(Inches(1.7), Inches(2.2), Inches(10.2), Inches(2.2))
    tf = tx_box.text_frame
    tf.word_wrap = True
    p_title = tf.paragraphs[0]
    p_title.text = clean_md(title)
    p_title.font.name = "Segoe UI"
    p_title.font.size = Pt(34)
    p_title.font.bold = True
    p_title.font.color.rgb = palette["title"]

    p_sub = tf.add_paragraph()
    p_sub.text = (
        clean_md(subtitle)
        if subtitle
        else "Учебный доклад, систематизация теории, формул и ключевых закономерностей"
    )
    p_sub.font.name = "Segoe UI"
    p_sub.font.size = Pt(16)
    p_sub.font.color.rgb = palette["body"]
    p_sub.space_before = Pt(14)

    # Metadata card at bottom
    meta_box = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE,
        Inches(1.7),
        Inches(5.0),
        Inches(10.2),
        Inches(1.1),
    )
    meta_box.fill.solid()
    meta_box.fill.fore_color.rgb = palette["primary_light"]
    meta_box.line.color.rgb = palette["primary"]
    meta_box.line.width = Pt(1.0)

    p_meta = meta_box.text_frame.paragraphs[0]
    p_meta.text = _get_domain_goal(title, subject)
    p_meta.font.name = "Segoe UI"
    p_meta.font.size = Pt(14)
    p_meta.font.bold = True
    p_meta.font.color.rgb = palette["primary_dark"]

    p_meta2 = meta_box.text_frame.add_paragraph()
    p_meta2.text = "Материал систематизирован образовательным помощником Knowly AI."
    p_meta2.font.name = "Segoe UI"
    p_meta2.font.size = Pt(13)
    p_meta2.font.color.rgb = palette["body"]
    p_meta2.space_before = Pt(4)


def _get_domain_goal(topic: str, subject: str) -> str:
    """Returns domain-accurate non-boilerplate goal for the presentation cover."""
    clean_topic = clean_md(topic)
    low_s = (subject or "").lower()
    if any(k in low_s for k in ("биолог", "эколог", "ботаник", "медицин")):
        return f"🎯 Цель доклада: углублённое понимание биологических процессов «{clean_topic}», клеточных механизмов и взаимосвязей."
    elif any(k in low_s for k in ("истор", "философ", "культура", "общество", "право")):
        return f"🎯 Цель доклада: комплексный анализ исторических событий «{clean_topic}», причинно-следственных связей и ключевых источников."
    elif any(k in low_s for k in ("информ", "програм", "ai", "ии", "алгоритм")):
        return f"🎯 Цель доклада: разбор архитектурных принципов «{clean_topic}», алгоритмических структур и практических реализаций."
    elif any(k in low_s for k in ("эконом", "бизнес", "финанс", "маркетинг")):
        return f"🎯 Цель доклада: анализ экономических моделей «{clean_topic}», рыночных факторов и практических показателей эффективности."
    elif any(k in low_s for k in ("хим",)):
        return f"🎯 Цель доклада: детальный анализ химических реакций «{clean_topic}», свойств веществ и молекулярных взаимодействий."
    elif any(k in low_s for k in ("физик", "математик", "механик")):
        return f"🎯 Цель доклада: углублённое понимание явлений «{clean_topic}», физический смысл формул и практические расчёты."
    return f"🎯 Цель доклада: всесторонний разбор темы «{clean_topic}», ключевых концепций и практических закономерностей."


def _get_domain_checklist(subject: str) -> list[str]:
    """Returns domain-adaptive checklist for theory slides to avoid physical copy-paste."""
    low_s = (subject or "").lower()
    if any(k in low_s for k in ("биолог", "эколог", "ботаник", "медицин")):
        return [
            "Учитывайте взаимосвязь структуры органелл и их функций в клетке.",
            "Прослеживайте потоки энергии АТФ и материальный баланс синтеза.",
            "Связывайте молекулярные процессы с физиологией всего организма.",
            "Анализируйте адаптивную роль механизма в экосистеме и эволюции.",
        ]
    elif any(k in low_s for k in ("истор", "философ", "культура", "общество", "право")):
        return [
            "Сопоставляйте первичные исторические источники и оценки современников.",
            "Анализируйте социально-экономические предпосылки и мотивацию акторов.",
            "Оценивайте долгосрочные последствия для государственности и общества.",
            "Учитывайте геополитический контекст и расстановку сил эпохи.",
        ]
    elif any(k in low_s for k in ("информ", "програм", "ai", "ии", "алгоритм")):
        return [
            "Оценивайте алгоритмическую сложность по времени O(n) и памяти.",
            "Проверяйте граничные условия, обработку ошибок и исключений.",
            "Применяйте проверенные архитектурные паттерны и чистый код.",
            "Учитывайте требования к масштабируемости и безопасности систем.",
        ]
    elif any(k in low_s for k in ("эконом", "бизнес", "финанс", "маркетинг")):
        return [
            "Оценивайте баланс спроса, предложения и эластичность рынка.",
            "Проверяйте unit-экономику, маржинальность и точку безубыточности.",
            "Учитывайте риски инфляции, волатильности и внешних регуляций.",
            "Связывайте микроэкономические показатели с макросредой.",
        ]
    elif any(k in low_s for k in ("хим",)):
        return [
            "Проверяйте стехиометрию и электронный баланс окислительно-восстановительных реакций.",
            "Учитывайте влияние температуры, концентраций и катализаторов на кинетику.",
            "Связывайте типы химических связей с термодинамической устойчивостью веществ.",
            "Анализируйте условия смещения химического равновесия по принципу Ле Шателье.",
        ]
    elif any(k in low_s for k in ("физик", "математик", "механик")):
        return [
            "Анализируйте физическую модель явления перед началом вычислений.",
            "Всегда проверяйте соответствие размерностей системе единиц СИ.",
            "Сохраняйте знаки проекций при выборе координатной оси.",
            "Связывайте микромир с макроскопическими наблюдаемыми эффектами.",
        ]
    return [
        "Выделяйте базовые понятия и причинно-следственные связи.",
        "Проверяйте фактологическую точность определений и данных.",
        "Опирайтесь на проверенные научные и экспертные источники.",
        "Формулируйте практические выводы для закрепления материала.",
    ]


def _get_domain_objectives(topic: str, subject: str) -> list[tuple[str, str, str]]:
    """Returns domain-accurate, non-boilerplate objectives cards for a given subject."""
    clean_topic = clean_md(topic)
    low_s = (subject or "").lower()

    if any(k in low_s for k in ("биолог", "эколог", "ботаник", "медицин")):
        return [
            (
                "1. Клеточно-молекулярный базис",
                f"Локализация процесса «{clean_topic}», строение органелл и молекулярные комплексы.",
                "• Органеллы и структуры клетки\n• Молекулярный механизм\n• Ферменты и мембраны",
            ),
            (
                "2. Биохимическая динамика",
                "Фазы протекания, энергетический баланс АТФ и ключевые превращения веществ.",
                "• Преобразование энергии\n• Реакции синтеза и распада\n• Баланс веществ",
            ),
            (
                "3. Экология и биосфера",
                "Значение в трофических цепях, эволюции и биосферном круговороте веществ.",
                "• Биосферный баланс\n• Приспособительные адаптации\n• Практическое значение",
            ),
        ]
    elif any(k in low_s for k in ("истор", "философ", "культура", "общество", "право")):
        return [
            (
                "1. Исторический контекст",
                f"Причины, геополитические предпосылки и истоки событий темы «{clean_topic}».",
                "• Предпосылки и хронология\n• Расстановка сил и акторы\n• Социально-экономический фон",
            ),
            (
                "2. Ход ключевых процессов",
                "Развитие событий, переломные моменты, решения руководства и сражения.",
                "• Хронологические рубежи\n• Стратегические решения\n• Факторы перелома",
            ),
            (
                "3. Историческое наследие",
                "Влияние на государственность, культуру, международные отношения и современность.",
                "• Итоги и последствия\n• Геополитический баланс\n• Историческая память",
            ),
        ]
    elif any(k in low_s for k in ("информ", "програм", "ai", "ии", "алгоритм")):
        return [
            (
                "1. Архитектура и структуры",
                f"Фундаментальные концепции, структуры данных и логика алгоритма «{clean_topic}».",
                "• Входные и выходные данные\n• Парадигма вычислений\n• Структура компонентов",
            ),
            (
                "2. Вычислительная эффективность",
                "Анализ временной сложности O(n) и потребления оперативной памяти.",
                "• Временная сложность\n• Затраты по памяти\n• Анализ узких мест",
            ),
            (
                "3. Инженерия и продакшен",
                "Паттерны проектирования, обработка исключений и масштабирование решения.",
                "• Паттерны применения\n• Профилирование и надежность\n• Масштабируемость решений",
            ),
        ]
    elif any(k in low_s for k in ("хим", "энерг")):
        return [
            (
                "1. Строение и свойства",
                f"Электронная конфигурация, типы связей и реакционная способность в теме «{clean_topic}».",
                "• Степени окисления\n• Химическая связь\n• Физико-химические свойства",
            ),
            (
                "2. Механизмы реакций",
                "Уравнения превращений, катализаторы, условия равновесия и кинетика.",
                "• Стехиометрия и баланс\n• Энергия активации\n• Смещение равновесия",
            ),
            (
                "3. Практический синтез",
                "Промышленное получение, применение в материаловедении и экологии.",
                "• Технологические процессы\n• Лабораторный синтез\n• Безопасность и экология",
            ),
        ]
    elif any(k in low_s for k in ("эконом", "бизнес", "финанс", "маркетинг")):
        return [
            (
                "1. Рыночный анализ",
                f"Сущность концепции «{clean_topic}», сегментация рынка и анализ спроса.",
                "• Определение потребности\n• Целевая аудитория\n• Рыночная конъюнктура",
            ),
            (
                "2. Финансовая модель",
                "Структура затрат, маржинальность, unit-экономика и метрики эффективности.",
                "• Unit-экономика и маржа\n• Окупаемость и ROI\n• Точка безубыточности",
            ),
            (
                "3. Стратегия масштабирования",
                "Каналы роста (GTM), конкурентные преимущества и управление рисками.",
                "• Каналы привлечения\n• Конкурентный ров\n• Снижение рисков",
            ),
        ]
    else:
        # Physics and General Science
        return [
            (
                "1. Физическая сущность",
                f"Определения величин, законы взаимодействия и границы применимости темы «{clean_topic}».",
                "• Базовые термины и величины\n• Качественная картина явлений\n• Границы модели",
            ),
            (
                "2. Математическая модель",
                "Уравнения динамики, законы сохранения и функциональные зависимости.",
                "• Аналитические формулы\n• Графики зависимостей\n• Проекции и векторы",
            ),
            (
                "3. Практические расчеты",
                "Алгоритмы решения прикладных задач и применение в современной технике.",
                "• Алгоритмы расчета\n• Типовые ловушки на экзаменах\n• Инженерные решения",
            ),
        ]


def _get_domain_conclusions(topic: str, subject: str) -> list[tuple[str, str]]:
    """Returns domain-accurate, non-boilerplate conclusions for a given subject."""
    clean_topic = clean_md(topic)
    low_s = (subject or "").lower()

    if any(k in low_s for k in ("биолог", "эколог", "ботаник", "медицин")):
        return [
            (
                "1. Фундаментальность клеточных механизмов",
                f"Процесс «{clean_topic}» является ключевым звеном метаболизма и жизнедеятельности клеток.",
            ),
            (
                "2. Энергетическая сопряженность",
                "Синтез органических молекул и аккумуляция энергии обеспечивают трофическую базу биосферы.",
            ),
            (
                "3. Планетарное значение",
                "Сохранение природного баланса критически зависит от стабильности данных биохимических циклов.",
            ),
        ]
    elif any(k in low_s for k in ("истор", "философ", "культура", "общество")):
        return [
            (
                "1. Причинно-следственная обусловленность",
                f"События эпохи «{clean_topic}» стали закономерным следствием накопленных исторических вызовов.",
            ),
            (
                "2. Долговременный исторический масштаб",
                "Принятые в этот период решения определили вектор развития институтов и общества на десятилетия.",
            ),
            (
                "3. Уроки для современности",
                "Осмысление исторического опыта формирует критический взгляд на актуальные социально-политические процессы.",
            ),
        ]
    elif any(k in low_s for k in ("информ", "програм", "ai", "ии")):
        return [
            (
                "1. Архитектурная надежность",
                f"Корректное применение паттернов в теме «{clean_topic}» гарантирует отказоустойчивость системы.",
            ),
            (
                "2. Контроль вычислительной сложности",
                "Оптимизация по времени O(n) и памяти является залогом эффективной работы под высокой нагрузкой.",
            ),
            (
                "3. Масштабируемость решений",
                "Модульность и слабая связанность компонентов упрощают развитие и тестирование кодовой базы.",
            ),
        ]
    elif any(k in low_s for k in ("эконом", "бизнес", "финанс")):
        return [
            (
                "1. Ценностное предложение",
                f"Успех реализации инициативы «{clean_topic}» базируется на точном попадании в клиентскую потребность.",
            ),
            (
                "2. Устойчивость unit-экономики",
                "Положительная юнит-экономика и контроль CAC/LTV служат фундаментом прибыльного масштабирования.",
            ),
            (
                "3. Гибкость и скорость проверки гипотез",
                "Быстрая адаптация к обратной связи рынка обеспечивает устойчивое конкурентное преимущество.",
            ),
        ]
    elif any(k in low_s for k in ("хим", "энерг")):
        return [
            (
                "1. Взаимосвязь строения и реакционной способности",
                f"Свойства реагентов в теме «{clean_topic}» прямо обусловлены их электронным и пространственным строением.",
            ),
            (
                "2. Термодинамика и кинетический барьер",
                "Смещение равновесия и скорость реакций регулируются температурой, давлением и катализом.",
            ),
            (
                "3. Практический и экологический выход",
                "Современная химическая технология нацелена на безотходный синтез и максимальный выход продукта.",
            ),
        ]
    else:
        return [
            (
                "1. Фундаментальные законы сохранения",
                f"Явления темы «{clean_topic}» строго подчиняются законам сохранения энергии и импульса.",
            ),
            (
                "2. Точность математического описания",
                "Все расчеты требуют строгого учета проекций векторов, граничных условий и размерностей СИ.",
            ),
            (
                "3. Прикладная инженерия",
                "Рассмотренные закономерности лежат в основе современных машин, приборов и энергосистем.",
            ),
        ]


def _get_domain_metrics(topic: str, subject: str) -> list[dict[str, str]]:
    """Returns domain-accurate KPI metrics for a given subject."""
    low_s = (subject or "").lower()

    if any(k in low_s for k in ("биолог", "эколог", "ботаник", "медицин")):
        return [
            {
                "val": "1–3 %",
                "label": "КПД биосферы",
                "desc": "Эффективность аккумуляции солнечной энергии в биомассу",
            },
            {
                "val": "100 млрд т",
                "label": "Биомасса в год",
                "desc": "Ежегодный глобальный планетарный синтез органики",
            },
            {
                "val": "38 АТФ",
                "label": "Энергетический выход",
                "desc": "Максимальный теоретический выход АТФ на молекулу глюкозы",
            },
        ]
    elif any(k in low_s for k in ("истор", "философ", "культура", "общество")):
        return [
            {
                "val": "№ 1",
                "label": "Исторический масштаб",
                "desc": "Определяющее событие эпохи с долгосрочным геополитическим эффектом",
            },
            {
                "val": "100+",
                "label": "Архивных источников",
                "desc": "Свидетельства, дипломатические ноты и первоисточники событий",
            },
            {
                "val": "XX в.",
                "label": "Эпоха трансформаций",
                "desc": "Ключевой период модернизации и пересмотра институтов",
            },
        ]
    elif any(k in low_s for k in ("информ", "програм", "ai", "ии")):
        return [
            {
                "val": "O(log n)",
                "label": "Временная сложность",
                "desc": "Асимптотика оптимальных алгоритмов поиска и балансировки",
            },
            {
                "val": "99.99 %",
                "label": "Надежность (SLA)",
                "desc": "Целевой показатель доступности высоконагруженных сервисов",
            },
            {
                "val": "< 50 мс",
                "label": "Задержка (Latency)",
                "desc": "Оптимальное время отклика на запросы пользователей",
            },
        ]
    elif any(k in low_s for k in ("эконом", "бизнес", "финанс")):
        return [
            {
                "val": "> 3x",
                "label": "LTV / CAC",
                "desc": "Здоровое соотношение пожизненной ценности к стоимости привлечения",
            },
            {
                "val": "12 мес",
                "label": "Срок окупаемости",
                "desc": "Период полного возврата вложений в ключевой актив",
            },
            {
                "val": "85 %",
                "label": "Net Retention",
                "desc": "Коэффициент удержания чистой выручки постоянных клиентов",
            },
        ]
    elif any(k in low_s for k in ("хим", "энерг")):
        return [
            {
                "val": "8.314",
                "label": "Газовая константа R",
                "desc": "Дж/(моль·К) — фундаментальная константа термодинамики",
            },
            {
                "val": "6.02·10²³",
                "label": "Число Авогадро N_A",
                "desc": "Количество молекул в одном моле любого вещества",
            },
            {
                "val": "96 485",
                "label": "Константа Фарадея F",
                "desc": "Кл/моль — заряд одного моля электронов в электрохимии",
            },
        ]
    else:
        return [
            {
                "val": "3·10⁸ м/с",
                "label": "Скорость света c",
                "desc": "Предельная скорость распространения взаимодействий в вакууме",
            },
            {
                "val": "1.6·10⁻¹⁹ Кл",
                "label": "Квант заряда e",
                "desc": "Элементарный электрический заряд в международной системе СИ",
            },
            {
                "val": "100 %",
                "label": "Баланс сохранения",
                "desc": "Строгое выполнение фундаментального закона сохранения энергии",
            },
        ]


def _get_domain_steps(topic: str, subject: str) -> list[dict[str, str]]:
    """Returns domain-accurate process/timeline steps for a given subject."""
    low_s = (subject or "").lower()

    if any(k in low_s for k in ("биолог", "эколог", "ботаник", "медицин")):
        return [
            {
                "step": "01",
                "title": "Поглощение и рецепция",
                "desc": "Взаимодействие внешнего стимула или субстрата с мембранными рецепторами клетки.",
            },
            {
                "step": "02",
                "title": "Каскадный транспорт",
                "desc": "Перенос протонов, электронов или сигнальных молекул через белковые комплексы.",
            },
            {
                "step": "03",
                "title": "Биохимический синтез",
                "desc": "Ферментативное превращение мономеров в функциональные биополимеры.",
            },
            {
                "step": "04",
                "title": "Физиологический ответ",
                "desc": "Выход готовых метаболитов и адаптация клетки к условиям среды.",
            },
        ]
    elif any(k in low_s for k in ("истор", "философ", "культура", "общество")):
        return [
            {
                "step": "01",
                "title": "Зарождение предпосылок",
                "desc": "Формирование социально-экономических противоречий и поводов к изменению.",
            },
            {
                "step": "02",
                "title": "Начало преобразований",
                "desc": "Развертывание событий, первые решения и переход кризиса в активную фазу.",
            },
            {
                "step": "03",
                "title": "Кульминация и перелом",
                "desc": "Решающие столкновения, реформы или сражения, определившие исход.",
            },
            {
                "step": "04",
                "title": "Установление порядка",
                "desc": "Формирование новых институтов, мирные договоры и долговременные итоги.",
            },
        ]
    elif any(k in low_s for k in ("информ", "програм", "ai", "ии")):
        return [
            {
                "step": "01",
                "title": "Инициализация и парсинг",
                "desc": "Валидация входных данных, подготовка структур в памяти и буферизация.",
            },
            {
                "step": "02",
                "title": "Алгоритмическая обработка",
                "desc": "Выполнение основного вычислительного цикла, фильтрация и трансформация.",
            },
            {
                "step": "03",
                "title": "Валидация инвариантов",
                "desc": "Контроль целостности, обработка исключений и сверка контрольных сумм.",
            },
            {
                "step": "04",
                "title": "Сериализация и вывод",
                "desc": "Формирование итогового ответа, сохранение состояния и отправка клиенту.",
            },
        ]
    else:
        return [
            {
                "step": "01",
                "title": "Постановка и условия",
                "desc": "Определение исходных параметров, выбор системы отсчета и граничных допущений.",
            },
            {
                "step": "02",
                "title": "Теоретическая модель",
                "desc": "Формулировка фундаментальных законов сохранения и уравнений взаимодействия.",
            },
            {
                "step": "03",
                "title": "Аналитический расчет",
                "desc": "Подстановка численных величин и строгое решение системы уравнений.",
            },
            {
                "step": "04",
                "title": "Верификация и вывод",
                "desc": "Проверка физического смысла, исследование предельных случаев и результат.",
            },
        ]


def add_objectives_slide(
    prs: pptx.Presentation,
    topic: str,
    subject: str,
    palette: dict[str, RGBColor],
    cards_data: list[tuple[str, str, str]] | list[dict[str, str]] | None = None,
    title: str = "Цели и задачи изучения",
    subtitle: str | None = None,
) -> None:
    """Builds Slide 2: Objectives & Agenda with caller cards or domain-adaptive fallbacks."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    sub_title = (
        subtitle
        if subtitle
        else f"Ориентиры и ожидаемые результаты освоения темы «{clean_md(topic)}»"
    )
    add_slide_header(
        slide,
        title=title,
        subtitle=sub_title,
        subject=subject,
        palette=palette,
    )

    norm_cards: list[tuple[str, str, str]] = []
    if cards_data:
        for idx, item in enumerate(cards_data[:3]):
            if isinstance(item, (tuple, list)) and len(item) >= 3:
                norm_cards.append((str(item[0]), str(item[1]), str(item[2])))
            elif isinstance(item, dict):
                c_t = item.get("title") or f"{idx + 1}. Ключевой блок"
                c_d = (
                    item.get("desc") or item.get("subtitle") or "Анализ ключевых взаимосвязей темы."
                )
                c_b = item.get("bullets") or "\n".join(
                    f"• {p}" for p in item.get("points", ["Освоение понятий"])
                )
                norm_cards.append((c_t, c_d, c_b))
            elif isinstance(item, str):
                norm_cards.append((f"{idx + 1}. Приоритет", item, "• Практическое освоение"))

    if not norm_cards:
        norm_cards = _get_domain_objectives(topic, subject)

    card_width = Inches(3.64)
    card_height = Inches(4.7)
    start_x = Inches(0.9)
    gap_x = Inches(0.3)
    pos_y = Inches(2.05)

    for i, (c_title, c_desc, c_bullets) in enumerate(norm_cards[:3]):
        pos_x = start_x + i * (card_width + gap_x)

        card = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            pos_x,
            pos_y,
            card_width,
            card_height,
        )
        card.fill.solid()
        card.fill.fore_color.rgb = palette["card_bg"]
        card.line.color.rgb = palette["card_border"]
        card.line.width = Pt(1.5)

        tf = card.text_frame
        tf.word_wrap = True
        tf.margin_top = Inches(0.3)
        tf.margin_left = Inches(0.3)
        tf.margin_right = Inches(0.3)

        p_h = tf.paragraphs[0]
        p_h.text = c_title
        p_h.font.name = "Segoe UI"
        p_h.font.size = Pt(17)
        p_h.font.bold = True
        p_h.font.color.rgb = palette["primary_dark"]

        p_d = tf.add_paragraph()
        p_d.text = c_desc
        p_d.font.name = "Segoe UI"
        p_d.font.size = Pt(14)
        p_d.font.color.rgb = palette["body"]
        p_d.space_before = Pt(8)

        p_b = tf.add_paragraph()
        p_b.text = c_bullets
        p_b.font.name = "Segoe UI"
        p_b.font.size = Pt(14)
        p_b.font.color.rgb = palette["body"]
        p_b.space_before = Pt(14)


def add_theory_slide(
    prs: pptx.Presentation,
    summary_text: str,
    subject: str,
    palette: dict[str, RGBColor],
) -> None:
    """Builds Slide 3: Theoretical Foundations."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_slide_header(
        slide,
        title="Теоретические основы",
        subtitle="Систематизация теоретических положений и понятий темы",
        subject=subject,
        palette=palette,
    )

    clean_summary = clean_md(summary_text)
    paragraphs = [p.strip() for p in clean_summary.split("\n\n") if p.strip()]

    # Left card: Main text & definitions
    card_l = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE,
        Inches(0.9),
        Inches(2.05),
        Inches(6.8),
        Inches(4.7),
    )
    card_l.fill.solid()
    card_l.fill.fore_color.rgb = palette["card_bg"]
    card_l.line.color.rgb = palette["card_border"]
    card_l.line.width = Pt(1.5)

    tf_l = card_l.text_frame
    tf_l.word_wrap = True
    tf_l.margin_top = Inches(0.3)
    tf_l.margin_left = Inches(0.35)
    tf_l.margin_right = Inches(0.35)

    p_lh = tf_l.paragraphs[0]
    p_lh.text = "📖 Сущность и определения"
    p_lh.font.name = "Segoe UI"
    p_lh.font.size = Pt(18)
    p_lh.font.bold = True
    p_lh.font.color.rgb = palette["primary_dark"]

    lead_text = paragraphs[0] if paragraphs else "Ключевые теоретические основы темы."
    p_lt = tf_l.add_paragraph()
    p_lt.text = lead_text
    p_lt.font.name = "Segoe UI"
    p_lt.font.size = Pt(14.5)
    p_lt.font.color.rgb = palette["body"]
    p_lt.space_before = Pt(8)

    if len(paragraphs) > 1:
        p_ext = tf_l.add_paragraph()
        p_ext.text = truncate_words(paragraphs[1], 380)
        p_ext.font.name = "Segoe UI"
        p_ext.font.size = Pt(14)
        p_ext.font.color.rgb = palette["body"]
        p_ext.space_before = Pt(8)

    # Right card: Key principles & checklist
    card_r = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE,
        Inches(8.0),
        Inches(2.05),
        Inches(4.433),
        Inches(4.7),
    )
    card_r.fill.solid()
    card_r.fill.fore_color.rgb = palette["primary_light"]
    card_r.line.color.rgb = palette["primary"]
    card_r.line.width = Pt(1.5)

    tf_r = card_r.text_frame
    tf_r.word_wrap = True
    tf_r.margin_top = Inches(0.3)
    tf_r.margin_left = Inches(0.35)
    tf_r.margin_right = Inches(0.35)

    p_rh = tf_r.paragraphs[0]
    p_rh.text = "💡 Важные закономерности"
    p_rh.font.name = "Segoe UI"
    p_rh.font.size = Pt(18)
    p_rh.font.bold = True
    p_rh.font.color.rgb = palette["primary_dark"]

    checklist = _get_domain_checklist(subject)

    for item in checklist:
        p_item = tf_r.add_paragraph()
        p_item.text = f"✓ {item}"
        p_item.font.name = "Segoe UI"
        p_item.font.size = Pt(14)
        p_item.font.color.rgb = palette["body"]
        p_item.space_before = Pt(12)


def add_formulas_slide(
    prs: pptx.Presentation,
    formulas: list[str],
    subject: str,
    palette: dict[str, RGBColor],
    summary: str = "",
    cards: list[dict[str, str]] | None = None,
) -> None:
    """Builds Slide 4: Mathematical Laws and Formulas (or Key Principles/Takeaways for non-physics)."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    clean_formulas = [clean_md(f) for f in formulas if f.strip()][:4]
    is_physics = any(
        k in subject.lower() for k in ("физик", "механик", "кинематик", "динамик", "астрон")
    )

    title_col = palette.get("title", RGBColor(15, 23, 42))
    hex_color = (
        f"#{title_col[0]:02x}{title_col[1]:02x}{title_col[2]:02x}"
        if hasattr(title_col, "__getitem__")
        else "#0F172A"
    )

    items: list[dict[str, Any]] = []

    if clean_formulas:
        add_slide_header(
            slide,
            title="Математический аппарат и законы",
            subtitle="Ключевые формулы, законы сохранения и единицы величин",
            subject=subject,
            palette=palette,
        )
        for i, form_str in enumerate(clean_formulas):
            if "—" in form_str:
                f_part, d_part = form_str.split("—", 1)
                clean_f = f_part.strip()
                desc = d_part.strip()
            elif ":" in form_str and not form_str.startswith("http"):
                f_part, d_part = form_str.split(":", 1)
                clean_f = f_part.strip()
                desc = d_part.strip()
            else:
                clean_f = form_str.strip()
                desc = "Применяется для количественного расчета физических параметров и проверки размерностей СИ."
            clean_f_core = re.sub(
                r"^(?:📐\s*)?Формула\s*\d+\s*[:.]\s*", "", clean_f, flags=re.IGNORECASE
            ).strip()
            items.append(
                {
                    "formula": clean_f_core or clean_f,
                    "label": f"Формула 0{i + 1}",
                    "desc": desc,
                }
            )
    elif is_physics:
        add_slide_header(
            slide,
            title="Математический аппарат и законы",
            subtitle="Ключевые формулы, законы сохранения и единицы величин",
            subject=subject,
            palette=palette,
        )
        items = [
            {
                "formula": r"v(t) = v_0 + at",
                "label": "Формула 01 · Уравнение скорости",
                "desc": "Связывает текущую скорость тела с ускорением и временем движения.",
            },
            {
                "formula": r"s(t) = v_0 t + \frac{at^2}{2}",
                "label": "Формула 02 · Перемещение",
                "desc": "Определяет путь тела при прямолинейном равноускоренном движении.",
            },
            {
                "formula": r"v^2 - v_0^2 = 2as",
                "label": "Формула 03 · Связь пути и скорости",
                "desc": "Используется для расчёта движения без явного учёта времени.",
            },
        ]
    else:
        # Non-physics discipline (History, Biology, Literature, Philosophy, Languages, etc.)
        add_slide_header(
            slide,
            title="Ключевые положения и принципы",
            subtitle="Главные закономерности, опорные тезисы и понятийный аппарат",
            subject=subject,
            palette=palette,
        )
        if cards:
            for idx, c in enumerate(cards[:3], start=1):
                q_text = clean_md(c.get("q", ""))
                a_text = clean_md(c.get("a", ""))
                items.append(
                    {
                        "formula": None,
                        "label": f"Положение 0{idx}: {truncate_words(q_text, 75)}",
                        "desc": truncate_words(a_text, 180),
                    }
                )

        if not items and summary:
            clean_sum = clean_md(summary)
            paras = [p.strip() for p in clean_sum.split("\n\n") if p.strip()]
            for idx, p in enumerate(paras[:3], start=1):
                lines = p.split("\n")
                first_line = lines[0].lstrip("•-* 0123456789.")
                rest = " ".join(lines[1:]) if len(lines) > 1 else first_line
                items.append(
                    {
                        "formula": None,
                        "label": f"Тезис 0{idx}: {truncate_words(first_line, 75)}",
                        "desc": truncate_words(rest, 180),
                    }
                )

        if not items:
            items = [
                {
                    "formula": None,
                    "label": "Принцип 01: Системно-структурный анализ",
                    "desc": "Анализ причинно-следственных связей и эволюции изучаемых процессов.",
                },
                {
                    "formula": None,
                    "label": "Принцип 02: Структурная взаимосвязь",
                    "desc": "Взаимосвязь ключевых факторов, институтов и базовых понятий дисциплины.",
                },
                {
                    "formula": None,
                    "label": "Принцип 03: Критический анализ источников",
                    "desc": "Верификация фактологической базы и оценка различных научных интерпретаций.",
                },
            ]

    n_items = max(1, len(items))
    card_height = Inches(4.7 / n_items - 0.2)
    start_y = Inches(2.05)

    for i, item in enumerate(items):
        pos_y = start_y + i * (card_height + Inches(0.2))

        card = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(0.9),
            pos_y,
            Inches(11.533),
            card_height,
        )
        card.fill.solid()
        card.fill.fore_color.rgb = palette["card_bg"]
        card.line.color.rgb = palette["primary"]
        card.line.width = Pt(1.5)

        # Left accent vertical strip
        strip = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE,
            Inches(0.9),
            pos_y,
            Inches(0.12),
            card_height,
        )
        strip.fill.solid()
        strip.fill.fore_color.rgb = palette["primary"]
        strip.line.fill.background()

        formula_expr = item.get("formula")
        latex_png = b""
        if formula_expr:
            latex_png = render_latex_formula(formula_expr, color=hex_color, fontsize=18, dpi=300)

        if latex_png:
            try:
                from PIL import Image

                pil_im = Image.open(io.BytesIO(latex_png))
                iw, ih = pil_im.size
                max_img_h = min(0.55, card_height.inches * 0.45)
                scale = max_img_h / ih if ih > 0 else 1.0
                w_in = min(6.5, iw * scale)
                h_in = max_img_h

                slide.shapes.add_picture(
                    io.BytesIO(latex_png),
                    Inches(1.2),
                    pos_y + Inches(0.12),
                    width=Inches(w_in),
                    height=Inches(h_in),
                )

                tf_box = slide.shapes.add_textbox(
                    Inches(1.2),
                    pos_y + Inches(0.12 + h_in + 0.04),
                    Inches(11.0),
                    card_height - Inches(0.12 + h_in + 0.08),
                )
                tf = tf_box.text_frame
                tf.word_wrap = True
                p_desc = tf.paragraphs[0]
                p_desc.text = truncate_words(item["desc"], 180)
                p_desc.font.name = "Segoe UI"
                p_desc.font.size = Pt(14)
                p_desc.font.color.rgb = palette["body"]
            except Exception:
                latex_png = b""

        if not latex_png:
            tf_box = slide.shapes.add_textbox(
                Inches(1.2),
                pos_y + Inches(0.12),
                Inches(11.0),
                card_height - Inches(0.24),
            )
            tf = tf_box.text_frame
            tf.word_wrap = True

            p_h = tf.paragraphs[0]
            if formula_expr:
                p_h.text = f"📐  {formula_expr}"
            else:
                p_h.text = f"📌  {item['label']}"
            p_h.font.name = "Segoe UI"
            p_h.font.size = Pt(16)
            p_h.font.bold = True
            p_h.font.color.rgb = palette["primary_dark"]

            p_desc = tf.add_paragraph()
            p_desc.text = truncate_words(item["desc"], 180)
            p_desc.font.name = "Segoe UI"
            p_desc.font.size = Pt(14)
            p_desc.font.color.rgb = palette["body"]
            p_desc.space_before = Pt(6)


def add_infographic_slide(
    prs: pptx.Presentation,
    topic: str,
    subject: str,
    infographic_png: bytes,
    palette: dict[str, RGBColor],
) -> None:
    """Builds Slide 5: Visual Schematics with embedded 300 DPI infographic."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_slide_header(
        slide,
        title="Наглядная схема и модель",
        subtitle=f"Векторная модель и структурный анализ: «{clean_md(topic)}»",
        subject=subject,
        palette=palette,
    )

    # Left: Embedded Infographic Image (proportional scaling within 7.4" x 4.6" bounding box)
    try:
        from PIL import Image

        pil_img = Image.open(io.BytesIO(infographic_png))
        img_w, img_h = pil_img.size
        box_w, box_h = 7.4, 4.6
        box_left, box_top = 0.9, 2.05

        if img_w > 0 and img_h > 0:
            scale = min(box_w / img_w, box_h / img_h)
            w_in = img_w * scale
            h_in = img_h * scale
            left_in = box_left + (box_w - w_in) / 2.0
            top_in = box_top + (box_h - h_in) / 2.0
        else:
            w_in, h_in = box_w, box_h
            left_in, top_in = box_left, box_top

        img_stream = io.BytesIO(infographic_png)
        slide.shapes.add_picture(
            img_stream,
            Inches(left_in),
            Inches(top_in),
            width=Inches(w_in),
            height=Inches(h_in),
        )
    except Exception:
        # Fallback card if image stream fails
        fb_card = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(0.9),
            Inches(2.05),
            Inches(7.4),
            Inches(4.6),
        )
        fb_card.fill.solid()
        fb_card.fill.fore_color.rgb = palette["card_bg"]
        fb_card.line.color.rgb = palette["card_border"]
        p_fb = fb_card.text_frame.paragraphs[0]
        p_fb.text = f"Наглядная схема: {clean_md(topic)}"
        p_fb.font.name = "Segoe UI"
        p_fb.font.size = Pt(16)
        p_fb.font.bold = True

    # Right: Analysis Card
    card_r = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE,
        Inches(8.55),
        Inches(2.05),
        Inches(3.88),
        Inches(4.6),
    )
    card_r.fill.solid()
    card_r.fill.fore_color.rgb = palette["primary_light"]
    card_r.line.color.rgb = palette["primary"]
    card_r.line.width = Pt(1.5)

    tf_r = card_r.text_frame
    tf_r.word_wrap = True
    tf_r.margin_top = Inches(0.3)
    tf_r.margin_left = Inches(0.3)
    tf_r.margin_right = Inches(0.3)

    p_rh = tf_r.paragraphs[0]
    p_rh.text = "🔍 Особенности схемы"
    p_rh.font.name = "Segoe UI"
    p_rh.font.size = Pt(15)
    p_rh.font.bold = True
    p_rh.font.color.rgb = palette["primary_dark"]

    low_subj = (subject or "").lower()
    if any(k in low_subj for k in ("физик", "математ", "механ")):
        points = [
            "Точные обозначения показывают ключевые элементы системы.",
            "Векторы и кривые отражают направления величин и динамику.",
            "Цветовое кодирование разделяет входные и выходные параметры.",
            "Высокое разрешение (300 DPI) обеспечивает чёткость подписей.",
        ]
    else:
        points = [
            "Точные выноски выделяют ключевые структурные элементы.",
            "Логические связи показывают последовательность процессов.",
            "Цветовое кодирование группирует взаимосвязанные компоненты.",
            "Высокое разрешение (300 DPI) обеспечивает чёткую читаемость.",
        ]

    for pt in points:
        p_pt = tf_r.add_paragraph()
        p_pt.text = f"• {pt}"
        p_pt.font.name = "Segoe UI"
        p_pt.font.size = Pt(13.5)
        p_pt.font.color.rgb = palette["body"]
        p_pt.space_before = Pt(8)


def add_cards_slide(
    prs: pptx.Presentation,
    cards: list[dict[str, str]],
    subject: str,
    palette: dict[str, RGBColor],
) -> None:
    """Builds Slide 6: Self-Assessment Questions."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_slide_header(
        slide,
        title="Вопросы для самопроверки",
        subtitle="Контроль усвоения материала и ключевых понятий",
        subject=subject,
        palette=palette,
    )

    clean_cards = cards[:3] if cards else []
    if not clean_cards:
        if any(k in (subject or "").lower() for k in ("физик", "хим")):
            clean_cards = [
                {
                    "q": "В чём заключается фундаментальная суть изучаемого закона?",
                    "a": "В установлении количественной взаимосвязи между основными параметрами системы.",
                },
                {
                    "q": "Какие граничные условия определяют применимость модели?",
                    "a": "Учёт ключевых взаимодействий, размерностей и ограничений среды.",
                },
            ]
        else:
            clean_cards = [
                {
                    "q": f"В чём состоит центральная идея темы по предмету «{subject}»?",
                    "a": "В раскрытии ключевых механизмов, закономерностей и причинно-следственных связей.",
                },
                {
                    "q": "Какие практические выводы следуют из рассмотренного материала?",
                    "a": "Применение ключевых понятий при анализе реальных кейсов и источников.",
                },
            ]

    card_width = Inches(11.533 / len(clean_cards) - 0.2)
    start_x = Inches(0.9)
    pos_y = Inches(2.05)

    for i, c in enumerate(clean_cards):
        pos_x = start_x + i * (card_width + Inches(0.2))

        card = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            pos_x,
            pos_y,
            card_width,
            Inches(4.7),
        )
        card.fill.solid()
        card.fill.fore_color.rgb = palette["card_bg"]
        card.line.color.rgb = palette["card_border"]
        card.line.width = Pt(1.5)

        tf = card.text_frame
        tf.word_wrap = True
        tf.margin_top = Inches(0.3)
        tf.margin_left = Inches(0.3)
        tf.margin_right = Inches(0.3)

        p_qh = tf.paragraphs[0]
        p_qh.text = f"❓ Вопрос {i + 1}"
        p_qh.font.name = "Segoe UI"
        p_qh.font.size = Pt(16)
        p_qh.font.bold = True
        p_qh.font.color.rgb = palette["primary_dark"]

        p_q = tf.add_paragraph()
        p_q.text = clean_md(c.get("q", ""))
        p_q.font.name = "Segoe UI"
        p_q.font.size = Pt(14)
        p_q.font.bold = True
        p_q.font.color.rgb = palette["title"]
        p_q.space_before = Pt(8)

        p_ah = tf.add_paragraph()
        p_ah.text = "💡 Ответ:"
        p_ah.font.name = "Segoe UI"
        p_ah.font.size = Pt(14)
        p_ah.font.bold = True
        p_ah.font.color.rgb = palette["accent"]
        p_ah.space_before = Pt(12)

        p_a = tf.add_paragraph()
        p_a.text = clean_md(c.get("a", ""))
        p_a.font.name = "Segoe UI"
        p_a.font.size = Pt(14)
        p_a.font.color.rgb = palette["body"]
        p_a.space_before = Pt(4)


def add_conclusions_slide(
    prs: pptx.Presentation,
    topic: str,
    subject: str,
    palette: dict[str, Any],
    takeaways: list[tuple[str, str]] | list[dict[str, str]] | list[str] | None = None,
    title: str = "Ключевые выводы и итоги",
    subtitle: str | None = None,
    summary_text: str = "",
) -> None:
    """Builds Slide: Key Takeaways & Conclusions with caller items or domain fallbacks."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    sub_title = subtitle if subtitle else f"Главные тезисы для закрепления темы «{clean_md(topic)}»"
    add_slide_header(
        slide,
        title=title,
        subtitle=sub_title,
        subject=subject,
        palette=palette,
    )

    if not takeaways and summary_text:
        sentences = [
            s.strip() for s in summary_text.replace("\n", ". ").split(".") if len(s.strip()) > 10
        ]
        if sentences:
            takeaways = sentences[:3]

    norm_takeaways: list[tuple[str, str]] = []
    if takeaways:
        for idx, item in enumerate(takeaways[:3]):
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                norm_takeaways.append((str(item[0]), str(item[1])))
            elif isinstance(item, dict):
                t_title = item.get("title") or f"{idx + 1}. Ключевой итог"
                t_desc = item.get("desc") or item.get("summary") or item.get("text") or ""
                norm_takeaways.append((t_title, t_desc))
            elif isinstance(item, str):
                norm_takeaways.append((f"{idx + 1}. Итог темы", item))

    if not norm_takeaways:
        norm_takeaways = _get_domain_conclusions(topic, subject)

    card_height = Inches(1.3)
    start_y = Inches(2.05)

    for i, (t_title, t_desc) in enumerate(norm_takeaways[:3]):
        pos_y = start_y + i * (card_height + Inches(0.25))

        card = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(0.9),
            pos_y,
            Inches(11.533),
            card_height,
        )
        card.fill.solid()
        card.fill.fore_color.rgb = palette["card_bg"]
        card.line.color.rgb = palette["primary"]
        card.line.width = Pt(1.5)

        # Left accent vertical strip
        strip = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE,
            Inches(0.9),
            pos_y,
            Inches(0.15),
            card_height,
        )
        strip.fill.solid()
        strip.fill.fore_color.rgb = palette["primary"]
        strip.line.fill.background()

        tf = card.text_frame
        tf.word_wrap = True
        tf.margin_top = Inches(0.18)
        tf.margin_left = Inches(0.35)

        p_th = tf.paragraphs[0]
        p_th.text = f"[ ИТОГ 0{i + 1} ]  {truncate_words(t_title, 55)}"
        p_th.font.name = "Segoe UI"
        p_th.font.size = Pt(16)
        p_th.font.bold = True
        p_th.font.color.rgb = palette["primary_dark"]

        p_td = tf.add_paragraph()
        p_td.text = truncate_words(t_desc, 130)
        p_td.font.name = "Segoe UI"
        p_td.font.size = Pt(14)
        p_td.font.color.rgb = palette["body"]
        p_td.space_before = Pt(4)


def add_kpi_metrics_slide(
    prs: pptx.Presentation,
    title: str = "Ключевые показатели и метрики",
    metrics: list[dict[str, str]] | None = None,
    subject: str = "Общее",
    palette: dict[str, Any] | None = None,
) -> None:
    """Builds a high-impact KPI summary slide with large bold metric cards."""
    palette = palette or get_subject_palette(subject)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_slide_header(
        slide,
        title=title or "Ключевые показатели и метрики",
        subtitle="Количественные характеристики, базовые константы и метрики темы",
        subject=subject,
        palette=palette,
    )

    cards_data = metrics[:3] if metrics else []
    if not cards_data:
        cards_data = _get_domain_metrics(title, subject)

    n = len(cards_data)
    total_width = 11.533
    gap = 0.3
    card_w = (total_width - (n - 1) * gap) / n
    start_x = 0.9
    card_h = 4.7
    pos_y = 2.05

    for i, item in enumerate(cards_data):
        cx = start_x + i * (card_w + gap)
        card = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(cx),
            Inches(pos_y),
            Inches(card_w),
            Inches(card_h),
        )
        card.fill.solid()
        card.fill.fore_color.rgb = palette["card_bg"]
        card.line.color.rgb = palette["card_border"]
        card.line.width = Pt(1.5)

        # Accent top strip inside card
        accent_bar = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE,
            Inches(cx + 0.05),
            Inches(pos_y + 0.05),
            Inches(card_w - 0.1),
            Inches(0.1),
        )
        accent_bar.fill.solid()
        accent_bar.fill.fore_color.rgb = palette["accent"]
        accent_bar.line.fill.background()

        tf = card.text_frame
        tf.word_wrap = True
        tf.margin_top = Inches(0.4)
        tf.margin_left = Inches(0.3)
        tf.margin_right = Inches(0.3)

        # Metric Value (Large and high-impact)
        p_val = tf.paragraphs[0]
        p_val.text = item.get("val") or item.get("value") or "—"
        p_val.font.name = "Segoe UI"
        p_val.font.size = Pt(40)
        p_val.font.bold = True
        p_val.font.color.rgb = palette["primary"]
        p_val.alignment = PP_ALIGN.CENTER

        # Metric Label / Title
        p_lbl = tf.add_paragraph()
        p_lbl.text = truncate_words(item.get("label") or item.get("name") or "Показатель", 40)
        p_lbl.font.name = "Segoe UI"
        p_lbl.font.size = Pt(15)
        p_lbl.font.bold = True
        p_lbl.font.color.rgb = palette["title"]
        p_lbl.alignment = PP_ALIGN.CENTER
        p_lbl.space_before = Pt(8)

        # Dividing vector separator
        sep = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE,
            Inches(cx + 0.8),
            Inches(pos_y + 1.8),
            Inches(card_w - 1.6),
            Inches(0.02),
        )
        sep.fill.solid()
        sep.fill.fore_color.rgb = palette["card_border"]
        sep.line.fill.background()

        # Explanation / Context
        p_desc = tf.add_paragraph()
        desc_text = item.get("desc") or item.get("description") or ""
        p_desc.text = truncate_words(desc_text, 120)
        p_desc.font.name = "Segoe UI"
        p_desc.font.size = Pt(14)
        p_desc.font.color.rgb = palette["body"]
        p_desc.alignment = PP_ALIGN.CENTER
        p_desc.space_before = Pt(14)

        # Bottom benchmark pill card
        bm_box = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(cx + 0.25),
            Inches(pos_y + 3.85),
            Inches(card_w - 0.5),
            Inches(0.55),
        )
        bm_box.fill.solid()
        bm_box.fill.fore_color.rgb = palette["primary_light"]
        bm_box.line.color.rgb = palette["primary"]
        bm_box.line.width = Pt(1.0)
        p_bm = bm_box.text_frame.paragraphs[0]
        p_bm.text = "▲ КЛЮЧЕВОЙ ОРИЕНТИР" if i % 2 == 0 else "✓ БАЗОВЫЙ НОРМАТИВ"
        p_bm.font.name = "Segoe UI"
        p_bm.font.size = Pt(11)
        p_bm.font.bold = True
        p_bm.font.color.rgb = palette["primary_dark"]
        p_bm.alignment = PP_ALIGN.CENTER


def add_qa_interactive_slide(
    prs: pptx.Presentation,
    title: str = "Интерактивная самопроверка и вопросы",
    questions: list[dict[str, str]] | None = None,
    subject: str = "Общее",
    palette: dict[str, Any] | None = None,
) -> None:
    """Builds an interactive Q&A slide with discussion cards for seminar or self-check."""
    palette = palette or get_subject_palette(subject)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    if palette.get("is_dark"):
        bg = slide.background
        fill = bg.fill
        fill.solid()
        fill.fore_color.rgb = palette["slide_bg"]

    add_slide_header(
        slide,
        title=title,
        subtitle="Контрольные вопросы для закрепления материала и дискуссии в аудитории",
        subject=subject,
        palette=palette,
    )

    q_list = (
        questions[:3]
        if questions
        else [
            {
                "q": f"В чем заключается ключевая сущность темы «{clean_md(subject)}»?",
                "a": "В понимании фундаментальных закономерностей и их практического значения.",
            },
            {
                "q": "Какие ключевые параметры и критерии определяют протекание процесса?",
                "a": "Граничные условия, факторы среды и количественные соотношения компонентов.",
            },
            {
                "q": "Где рассмотренные принципы находят прикладное применение?",
                "a": "В современных технологиях, исследовательской практике и решении типовых задач.",
            },
        ]
    )

    card_height = Inches(1.35)
    start_y = Inches(2.05)
    gap_y = Inches(0.2)

    for i, item in enumerate(q_list):
        pos_y = start_y + i * (card_height + gap_y)

        # Main question card
        card = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(0.9),
            pos_y,
            Inches(11.533),
            card_height,
        )
        card.fill.solid()
        card.fill.fore_color.rgb = palette["card_bg"]
        card.line.color.rgb = palette["card_border"]
        card.line.width = Pt(1.5)

        # Accent top strip on card
        q_strip = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE,
            Inches(0.9),
            pos_y,
            Inches(11.533),
            Inches(0.06),
        )
        q_strip.fill.solid()
        q_strip.fill.fore_color.rgb = palette["primary"]
        q_strip.line.fill.background()

        # Question Badge Pill on left
        q_badge = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(1.1),
            pos_y + Inches(0.2),
            Inches(1.8),
            Inches(0.35),
        )
        q_badge.fill.solid()
        q_badge.fill.fore_color.rgb = palette["badge_bg"]
        q_badge.line.color.rgb = palette["primary"]
        q_badge.line.width = Pt(1.0)
        p_b = q_badge.text_frame.paragraphs[0]
        p_b.text = f"❓ ВОПРОС 0{i + 1}"
        p_b.font.name = "Segoe UI"
        p_b.font.size = Pt(11)
        p_b.font.bold = True
        p_b.font.color.rgb = palette["primary"]
        p_b.alignment = PP_ALIGN.CENTER

        # Question and Answer text box
        tf_box = slide.shapes.add_textbox(
            Inches(3.1),
            pos_y + Inches(0.12),
            Inches(9.1),
            card_height - Inches(0.24),
        )
        tf = tf_box.text_frame
        tf.word_wrap = True

        p_q = tf.paragraphs[0]
        q_raw = item.get("q") or item.get("question") or f"Вопрос по теме {subject}"
        p_q.text = truncate_words(q_raw, 95)
        p_q.font.name = "Segoe UI"
        p_q.font.size = Pt(15)
        p_q.font.bold = True
        p_q.font.color.rgb = palette["title"]

        p_a = tf.add_paragraph()
        ans_text = item.get("a") or item.get("answer") or ""
        p_a.text = f"💡 Ответ / Ориентир: {truncate_words(ans_text, 120)}"
        p_a.font.name = "Segoe UI"
        p_a.font.size = Pt(14)
        p_a.font.color.rgb = palette["body"]
        p_a.space_before = Pt(4)


def add_process_flow_slide(
    prs: pptx.Presentation,
    title: str = "Пошаговый процесс и алгоритм",
    steps: list[dict[str, str]] | None = None,
    subject: str = "Общее",
    palette: dict[str, Any] | None = None,
) -> None:
    """Builds a horizontal step-by-step process flow slide with connected stage cards."""
    palette = palette or get_subject_palette(subject)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_slide_header(
        slide,
        title=title,
        subtitle="Последовательность этапов, алгоритм и причинно-следственные связи",
        subject=subject,
        palette=palette,
    )

    steps_data = steps[:4] if steps else []
    if not steps_data:
        steps_data = _get_domain_steps(title, subject)

    n = len(steps_data)
    total_w = 11.533
    gap = 0.35
    card_w = (total_w - (n - 1) * gap) / n
    start_x = 0.9
    card_h = 4.6
    pos_y = 2.1

    for i, item in enumerate(steps_data):
        cx = start_x + i * (card_w + gap)

        # Card container
        card = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(cx),
            Inches(pos_y),
            Inches(card_w),
            Inches(card_h),
        )
        card.fill.solid()
        card.fill.fore_color.rgb = palette["card_bg"]
        card.line.color.rgb = palette["card_border"]
        card.line.width = Pt(1.5)

        # Accent top strip
        step_strip = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE,
            Inches(cx + 0.05),
            Inches(pos_y + 0.05),
            Inches(card_w - 0.1),
            Inches(0.08),
        )
        step_strip.fill.solid()
        step_strip.fill.fore_color.rgb = palette["primary"]
        step_strip.line.fill.background()

        # Step Number Badge
        step_num = item.get("step") or f"0{i + 1}"
        num_badge = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(cx + 0.2),
            Inches(pos_y + 0.25),
            Inches(0.9),
            Inches(0.45),
        )
        num_badge.fill.solid()
        num_badge.fill.fore_color.rgb = palette["badge_bg"]
        num_badge.line.color.rgb = palette["primary"]
        num_badge.line.width = Pt(1.0)
        p_badge = num_badge.text_frame.paragraphs[0]
        p_badge.text = step_num
        p_badge.font.name = "Segoe UI"
        p_badge.font.size = Pt(14)
        p_badge.font.bold = True
        p_badge.font.color.rgb = palette["primary"]
        p_badge.alignment = PP_ALIGN.CENTER

        # Connecting Arrow (between cards, except last)
        if i < n - 1:
            arrow = slide.shapes.add_shape(
                MSO_SHAPE.RIGHT_ARROW,
                Inches(cx + card_w + 0.05),
                Inches(pos_y + 1.8),
                Inches(gap - 0.1),
                Inches(0.3),
            )
            arrow.fill.solid()
            arrow.fill.fore_color.rgb = palette["primary"]
            arrow.line.fill.background()

        # Text Frame for Title & Description
        tf_box = slide.shapes.add_textbox(
            Inches(cx + 0.15),
            Inches(pos_y + 0.85),
            Inches(card_w - 0.3),
            Inches(card_h - 1.0),
        )
        tf = tf_box.text_frame
        tf.word_wrap = True

        p_t = tf.paragraphs[0]
        p_t.text = truncate_words(item.get("title", f"Этап {i + 1}"), 38)
        p_t.font.name = "Segoe UI"
        p_t.font.size = Pt(15)
        p_t.font.bold = True
        p_t.font.color.rgb = palette["title"]

        p_d = tf.add_paragraph()
        p_d.text = truncate_words(item.get("desc", ""), 110)
        p_d.font.name = "Segoe UI"
        p_d.font.size = Pt(13.5)
        p_d.font.color.rgb = palette["body"]
        p_d.space_before = Pt(8)


def add_comparison_slide(
    prs: pptx.Presentation,
    title: str = "Сравнительный анализ концепций",
    left_col: dict[str, Any] | None = None,
    right_col: dict[str, Any] | None = None,
    subject: str = "Общее",
    palette: dict[str, Any] | None = None,
) -> None:
    """Builds a modern 2-column comparative analysis slide (A vs B / Pros vs Cons)."""
    palette = palette or get_subject_palette(subject)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_slide_header(
        slide,
        title=title,
        subtitle="Сопоставление подходов, характеристик и границ применимости",
        subject=subject,
        palette=palette,
    )

    col_w = 5.5
    col_h = 4.7
    pos_y = 2.05
    left_x = 0.9
    right_x = 6.933

    left_data = left_col or {
        "title": "Подход / Модель А",
        "subtitle": "Базовый уровень анализа",
        "badge": "Аспект А",
        "points": [
            "Ключевые предпосылки и исходные условия",
            "Базовый механизм и структура процесса",
            "Типичные преимущества в стандартных условиях",
            "Основные границы применимости подхода",
        ],
    }

    right_data = right_col or {
        "title": "Подход / Модель Б",
        "subtitle": "Альтернативный или современный ракурс",
        "badge": "Аспект Б",
        "points": [
            "Отличительные механизмы и регуляторные факторы",
            "Сложность реализации и ресурсные требования",
            "Устойчивость при изменении внешних условий",
            "Практическое значение и перспективы развития",
        ],
    }

    cols = [(left_x, left_data, palette["primary"]), (right_x, right_data, palette["accent"])]

    for cx, data, acc_color in cols:
        card = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(cx),
            Inches(pos_y),
            Inches(col_w),
            Inches(col_h),
        )
        card.fill.solid()
        card.fill.fore_color.rgb = palette["card_bg"]
        card.line.color.rgb = palette["card_border"]
        card.line.width = Pt(1.5)

        # Top highlight accent bar
        accent_bar = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE,
            Inches(cx + 0.05),
            Inches(pos_y + 0.05),
            Inches(col_w - 0.1),
            Inches(0.1),
        )
        accent_bar.fill.solid()
        accent_bar.fill.fore_color.rgb = acc_color
        accent_bar.line.fill.background()

        # Text Frame
        tf_box = slide.shapes.add_textbox(
            Inches(cx + 0.3),
            Inches(pos_y + 0.3),
            Inches(col_w - 0.6),
            Inches(col_h - 0.5),
        )
        tf = tf_box.text_frame
        tf.word_wrap = True

        # Badge
        badge_text = data.get("badge", "")
        p_badge = tf.paragraphs[0]
        p_badge.text = badge_text.upper()
        p_badge.font.name = "Segoe UI"
        p_badge.font.size = Pt(11)
        p_badge.font.bold = True
        p_badge.font.color.rgb = acc_color

        # Title
        p_title = tf.add_paragraph()
        p_title.text = data.get("title", "")
        p_title.font.name = "Segoe UI"
        p_title.font.size = Pt(18)
        p_title.font.bold = True
        p_title.font.color.rgb = palette["title"]
        p_title.space_before = Pt(4)

        # Subtitle
        sub_text = data.get("subtitle", "")
        if sub_text:
            p_sub = tf.add_paragraph()
            p_sub.text = sub_text
            p_sub.font.name = "Segoe UI"
            p_sub.font.size = Pt(13.5)
            p_sub.font.color.rgb = palette["muted"]
            p_sub.space_before = Pt(4)

        # Points
        points = data.get("points") or []
        for pt_str in points:
            p_pt = tf.add_paragraph()
            p_pt.text = f"◆  {pt_str}"
            p_pt.font.name = "Segoe UI"
            p_pt.font.size = Pt(14)
            p_pt.font.color.rgb = palette["body"]
            p_pt.space_before = Pt(8)


def add_hero_quote_slide(
    prs: pptx.Presentation,
    statement: str,
    author_or_context: str = "",
    subject: str = "Общее",
    palette: dict[str, Any] | None = None,
    badge: str = "КЛЮЧЕВОЙ ТЕЗИС",
) -> None:
    """Builds a high-impact Canva-style statement / quote slide with soft fill and accent bars."""
    palette = palette or get_subject_palette(subject)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    if palette.get("is_dark"):
        bg = slide.background
        fill = bg.fill
        fill.solid()
        fill.fore_color.rgb = palette["slide_bg"]

    # Outer hero card
    card = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE,
        Inches(1.2),
        Inches(1.3),
        Inches(10.933),
        Inches(5.0),
    )
    card.fill.solid()
    card.fill.fore_color.rgb = palette["card_bg"]
    card.line.color.rgb = palette["card_border"]
    card.line.width = Pt(1.5)

    # Left accent vertical bar
    bar = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE,
        Inches(1.2),
        Inches(1.3),
        Inches(0.25),
        Inches(5.0),
    )
    bar.fill.solid()
    bar.fill.fore_color.rgb = palette["primary"]
    bar.line.fill.background()

    # Decorative watermark quote icon
    wm_box = slide.shapes.add_textbox(Inches(9.2), Inches(1.3), Inches(2.5), Inches(2.5))
    wm_tf = wm_box.text_frame
    p_wm = wm_tf.paragraphs[0]
    p_wm.text = "“"
    p_wm.font.name = "Georgia"
    p_wm.font.size = Pt(110)
    p_wm.font.bold = True
    p_wm.font.color.rgb = palette["card_border"]

    # Pill badge at top of card
    p_badge = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE,
        Inches(1.9),
        Inches(1.8),
        Inches(3.2),
        Inches(0.5),
    )
    p_badge.fill.solid()
    p_badge.fill.fore_color.rgb = palette["badge_bg"]
    p_badge.line.color.rgb = palette["primary"]
    p_badge.line.width = Pt(1.0)
    p_btf = p_badge.text_frame.paragraphs[0]
    p_btf.text = f"💡  {badge.upper()}"
    p_btf.font.name = "Segoe UI"
    p_btf.font.size = Pt(11)
    p_btf.font.bold = True
    p_btf.font.color.rgb = palette["primary"]
    p_btf.alignment = PP_ALIGN.CENTER

    # Quote Text with dynamic scaling and overflow prevention
    tf_box = slide.shapes.add_textbox(
        Inches(1.9),
        Inches(2.6),
        Inches(9.5),
        Inches(2.5),
    )
    tf = tf_box.text_frame
    tf.word_wrap = True
    p_q = tf.paragraphs[0]
    st_clean = truncate_words(statement, 240)
    p_q.text = st_clean
    p_q.font.name = "Georgia"
    if len(st_clean) > 180:
        p_q.font.size = Pt(19)
    elif len(st_clean) > 120:
        p_q.font.size = Pt(21)
    else:
        p_q.font.size = Pt(24)
    p_q.font.italic = True
    p_q.font.color.rgb = palette["title"]

    if author_or_context:
        p_a = tf.add_paragraph()
        p_a.text = f"✍️  {truncate_words(author_or_context, 80)}"
        p_a.font.name = "Segoe UI"
        p_a.font.size = Pt(14)
        p_a.font.bold = True
        p_a.font.color.rgb = palette["primary"]
        p_a.space_before = Pt(16)

    # Watermark footer
    ft_box = slide.shapes.add_textbox(Inches(1.2), Inches(6.5), Inches(11.0), Inches(0.35))
    p_ft = ft_box.text_frame.paragraphs[0]
    p_ft.text = "Knowly AI · Академическая мысль и ключевой тезис"
    p_ft.font.name = "Segoe UI"
    p_ft.font.size = Pt(11)
    p_ft.font.color.rgb = palette["muted"]


def add_split_web_image_slide(
    prs: pptx.Presentation,
    title: str,
    image_bytes: bytes,
    points: list[str],
    image_caption: str = "",
    subject: str = "Общее",
    palette: dict[str, Any] | None = None,
) -> None:
    """Builds a modern split slide with verified web/scientific illustration and explanatory cards."""
    palette = palette or get_subject_palette(subject)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    if palette.get("is_dark"):
        bg = slide.background
        fill = bg.fill
        fill.solid()
        fill.fore_color.rgb = palette["slide_bg"]

    add_slide_header(
        slide,
        title=title,
        subtitle="Наглядная визуализация и ключевые структурные компоненты",
        subject=subject,
        palette=palette,
    )

    # Left: Web image container (proportional scaling within 5.5" x 4.6" box)
    img_placed = False
    if image_bytes:
        try:
            from PIL import Image

            pil_img = Image.open(io.BytesIO(image_bytes))
            img_w, img_h = pil_img.size
            box_w, box_h = 5.5, 4.4
            box_left, box_top = 0.9, 2.0

            if img_w > 0 and img_h > 0:
                scale = min(box_w / img_w, box_h / img_h)
                w_in = img_w * scale
                h_in = img_h * scale
                left_in = box_left + (box_w - w_in) / 2.0
                top_in = box_top + (box_h - h_in) / 2.0
            else:
                w_in, h_in = box_w, box_h
                left_in, top_in = box_left, box_top

            slide.shapes.add_picture(
                io.BytesIO(image_bytes),
                Inches(left_in),
                Inches(top_in),
                width=Inches(w_in),
                height=Inches(h_in),
            )
            img_placed = True
        except Exception:
            img_placed = False

    if not img_placed:
        # Tier 2: Try generating rich educational infographic
        try:
            from app.infographics import generate_infographic_png

            fb_png = generate_infographic_png(
                title, subject=subject, theme=palette.get("name", "emerald")
            )
            if fb_png:
                from PIL import Image

                p_im = Image.open(io.BytesIO(fb_png))
                w_p, h_p = p_im.size
                scale = min(5.5 / w_p, 4.4 / h_p) if w_p > 0 and h_p > 0 else 1.0
                slide.shapes.add_picture(
                    io.BytesIO(fb_png),
                    Inches(0.9 + (5.5 - w_p * scale) / 2.0),
                    Inches(2.0 + (4.4 - h_p * scale) / 2.0),
                    width=Inches(w_p * scale),
                    height=Inches(h_p * scale),
                )
                img_placed = True
        except Exception:
            img_placed = False

    if not img_placed:
        # Tier 3: Elegant vector concept card (Never an empty box!)
        fb_card = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(0.9),
            Inches(2.0),
            Inches(5.5),
            Inches(4.4),
        )
        fb_card.fill.solid()
        fb_card.fill.fore_color.rgb = palette["card_bg"]
        fb_card.line.color.rgb = palette["primary"]
        fb_card.line.width = Pt(1.5)

        # Accent top bar
        c_top = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE,
            Inches(0.9),
            Inches(2.0),
            Inches(5.5),
            Inches(0.1),
        )
        c_top.fill.solid()
        c_top.fill.fore_color.rgb = palette["primary"]
        c_top.line.fill.background()

        # Badge pill
        c_badge = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(1.2),
            Inches(2.3),
            Inches(3.4),
            Inches(0.38),
        )
        c_badge.fill.solid()
        c_badge.fill.fore_color.rgb = palette["badge_bg"]
        c_badge.line.color.rgb = palette["primary"]
        c_badge.line.width = Pt(1.0)
        p_cb = c_badge.text_frame.paragraphs[0]
        p_cb.text = f"🧬 {subject.upper()} · СТРУКТУРА"
        p_cb.font.name = "Segoe UI"
        p_cb.font.size = Pt(11)
        p_cb.font.bold = True
        p_cb.font.color.rgb = palette["primary"]
        p_cb.alignment = PP_ALIGN.CENTER

        tf_fb = slide.shapes.add_textbox(
            Inches(1.2), Inches(2.85), Inches(4.9), Inches(3.3)
        ).text_frame
        tf_fb.word_wrap = True
        p_h = tf_fb.paragraphs[0]
        p_h.text = f"Концептуальная схема:\n{clean_md(title)}"
        p_h.font.name = "Segoe UI"
        p_h.font.size = Pt(15)
        p_h.font.bold = True
        p_h.font.color.rgb = palette["title"]

        for pt in points[:3]:
            p_b = tf_fb.add_paragraph()
            p_b.text = f"▸ {truncate_words(pt, 90)}"
            p_b.font.name = "Segoe UI"
            p_b.font.size = Pt(14)
            p_b.font.color.rgb = palette["body"]
            p_b.space_before = Pt(8)

    if image_caption:
        cap_box = slide.shapes.add_textbox(Inches(0.9), Inches(6.48), Inches(5.5), Inches(0.4))
        p_cap = cap_box.text_frame.paragraphs[0]
        p_cap.text = f"📷 {image_caption[:80]}"
        p_cap.font.name = "Segoe UI"
        p_cap.font.size = Pt(11)
        p_cap.font.color.rgb = palette["muted"]

    # Right: Feature card
    card_r = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE,
        Inches(6.8),
        Inches(2.0),
        Inches(5.633),
        Inches(4.6),
    )
    card_r.fill.solid()
    card_r.fill.fore_color.rgb = palette["card_bg"]
    card_r.line.color.rgb = palette["card_border"]
    card_r.line.width = Pt(1.5)

    # Accent top strip on right card
    r_top = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE,
        Inches(6.8),
        Inches(2.0),
        Inches(5.633),
        Inches(0.08),
    )
    r_top.fill.solid()
    r_top.fill.fore_color.rgb = palette["accent"]
    r_top.line.fill.background()

    tf_box = slide.shapes.add_textbox(Inches(7.1), Inches(2.2), Inches(5.0), Inches(4.2))
    tf = tf_box.text_frame
    tf.word_wrap = True

    p_rt = tf.paragraphs[0]
    p_rt.text = "Ключевые структурные элементы"
    p_rt.font.name = "Segoe UI"
    p_rt.font.size = Pt(16)
    p_rt.font.bold = True
    p_rt.font.color.rgb = palette["title"]

    for pt in points:
        p_p = tf.add_paragraph()
        p_p.text = f"•  {truncate_words(pt, 120)}"
        p_p.font.name = "Segoe UI"
        p_p.font.size = Pt(14.5)
        p_p.font.color.rgb = palette["body"]
        p_p.space_before = Pt(10)


def _place_fitted_image_in_box(
    slide: Any,
    image_bytes: bytes,
    box_left: float,
    box_top: float,
    box_w: float,
    box_h: float,
) -> bool:
    """Places PNG/JPEG bytes centered and proportionally fitted inside the box."""
    if not image_bytes:
        return False
    try:
        from PIL import Image

        pil_img = Image.open(io.BytesIO(image_bytes))
        img_w, img_h = pil_img.size
        if img_w > 0 and img_h > 0:
            scale = min(box_w / img_w, box_h / img_h)
            w_in = img_w * scale
            h_in = img_h * scale
            left_in = box_left + (box_w - w_in) / 2.0
            top_in = box_top + (box_h - h_in) / 2.0
        else:
            w_in, h_in = box_w, box_h
            left_in, top_in = box_left, box_top
        slide.shapes.add_picture(
            io.BytesIO(image_bytes),
            Inches(left_in),
            Inches(top_in),
            width=Inches(w_in),
            height=Inches(h_in),
        )
        return True
    except Exception:
        return False


def add_split_right_image_slide(
    prs: pptx.Presentation,
    title: str,
    image_bytes: bytes,
    points: list[str],
    image_caption: str = "",
    subject: str = "Общее",
    palette: dict[str, Any] | None = None,
    subtitle: str = "Аналитический разбор и верифицированная иллюстрация",
) -> None:
    """Builds 16:9 split-right layout: structured text card left, proportional illustration + attribution right."""
    palette = palette or get_subject_palette(subject)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_slide_header(
        slide,
        title=title,
        subtitle=subtitle,
        subject=subject,
        palette=palette,
    )

    # Left: Analysis card
    card_l = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE,
        Inches(0.9),
        Inches(2.0),
        Inches(5.633),
        Inches(4.65),
    )
    card_l.fill.solid()
    card_l.fill.fore_color.rgb = palette["card_bg"]
    card_l.line.color.rgb = palette["card_border"]
    card_l.line.width = Pt(1.5)

    l_top = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE,
        Inches(0.9),
        Inches(2.0),
        Inches(5.633),
        Inches(0.08),
    )
    l_top.fill.solid()
    l_top.fill.fore_color.rgb = palette["primary"]
    l_top.line.fill.background()

    tf_box = slide.shapes.add_textbox(Inches(1.2), Inches(2.22), Inches(5.05), Inches(4.25))
    tf = tf_box.text_frame
    tf.word_wrap = True
    p_lt = tf.paragraphs[0]
    p_lt.text = "Ключевые положения"
    p_lt.font.name = "Segoe UI"
    p_lt.font.size = Pt(16)
    p_lt.font.bold = True
    p_lt.font.color.rgb = palette["title"]

    for pt in (points or [f"Ключевой аспект темы «{clean_md(title)}»"])[:5]:
        p_p = tf.add_paragraph()
        p_p.text = f"◆  {truncate_words(clean_md(pt), 120)}"
        p_p.font.name = "Segoe UI"
        p_p.font.size = Pt(14.5)
        p_p.font.color.rgb = palette["body"]
        p_p.space_before = Pt(10)

    # Right: Visual image container
    placed = _place_fitted_image_in_box(slide, image_bytes, 6.85, 2.0, 5.58, 4.35)
    if not placed:
        try:
            from app.infographics import generate_infographic_png

            fb_png = generate_infographic_png(
                title, subject=subject, theme=palette.get("name", "minimal_light")
            )
            placed = _place_fitted_image_in_box(slide, fb_png, 6.85, 2.0, 5.58, 4.35)
        except Exception:
            placed = False

    if not placed:
        fb_card = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(6.85),
            Inches(2.0),
            Inches(5.58),
            Inches(4.35),
        )
        fb_card.fill.solid()
        fb_card.fill.fore_color.rgb = palette["primary_light"]
        fb_card.line.color.rgb = palette["primary"]
        p_fb = fb_card.text_frame.paragraphs[0]
        p_fb.text = f"Схема: {clean_md(title)}"
        p_fb.font.name = "Segoe UI"
        p_fb.font.size = Pt(16)
        p_fb.font.bold = True
        p_fb.font.color.rgb = palette["primary_dark"]

    if image_caption:
        cap_box = slide.shapes.add_textbox(Inches(6.85), Inches(6.48), Inches(5.58), Inches(0.4))
        p_cap = cap_box.text_frame.paragraphs[0]
        p_cap.text = f"📷 {image_caption[:80]}"
        p_cap.font.name = "Segoe UI"
        p_cap.font.size = Pt(11)
        p_cap.font.color.rgb = palette["muted"]


def add_full_bleed_hero_slide(
    prs: pptx.Presentation,
    title: str,
    subtitle: str = "",
    points: list[str] | None = None,
    image_bytes: bytes = b"",
    image_caption: str = "",
    subject: str = "Общее",
    palette: dict[str, Any] | None = None,
) -> None:
    """Builds a high-impact editorial hero slide with wide featured illustration and focal thesis card."""
    palette = palette or get_subject_palette(subject)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_slide_header(
        slide,
        title=title,
        subtitle=subtitle or f"Визуальный фокус и панорама темы «{clean_md(title)}»",
        subject=subject,
        palette=palette,
    )

    placed = _place_fitted_image_in_box(slide, image_bytes, 0.9, 1.98, 11.533, 3.25)
    if not placed:
        hero_band = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(0.9),
            Inches(1.98),
            Inches(11.533),
            Inches(2.8),
        )
        hero_band.fill.solid()
        hero_band.fill.fore_color.rgb = palette["primary_light"]
        hero_band.line.color.rgb = palette["primary"]
        hero_band.line.width = Pt(1.5)
        p_hb = hero_band.text_frame.paragraphs[0]
        p_hb.text = clean_md(title)
        p_hb.font.name = "Segoe UI"
        p_hb.font.size = Pt(24)
        p_hb.font.bold = True
        p_hb.font.color.rgb = palette["primary_dark"]
        p_hb.alignment = PP_ALIGN.CENTER

    # Bottom thesis strip
    y_bot = 5.38 if placed else 5.0
    h_bot = 1.45 if placed else 1.75
    bot_card = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE,
        Inches(0.9),
        Inches(y_bot),
        Inches(11.533),
        Inches(h_bot),
    )
    bot_card.fill.solid()
    bot_card.fill.fore_color.rgb = palette["card_bg"]
    bot_card.line.color.rgb = palette["card_border"]
    bot_card.line.width = Pt(1.2)

    tf = bot_card.text_frame
    tf.word_wrap = True
    tf.margin_top = Inches(0.14)
    tf.margin_left = Inches(0.28)
    tf.margin_right = Inches(0.28)
    pts = [clean_md(p) for p in (points or [subtitle or title]) if p][:3]
    for i, pt in enumerate(pts):
        p_el = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p_el.text = f"▸  {truncate_words(pt, 140)}"
        p_el.font.name = "Segoe UI"
        p_el.font.size = Pt(14)
        p_el.font.bold = i == 0
        p_el.font.color.rgb = palette["title"] if i == 0 else palette["body"]
        if i > 0:
            p_el.space_before = Pt(4)

    if image_caption and placed:
        cap_box = slide.shapes.add_textbox(Inches(0.9), Inches(6.88), Inches(11.5), Inches(0.28))
        p_cap = cap_box.text_frame.paragraphs[0]
        p_cap.text = f"📷 {image_caption[:90]}"
        p_cap.font.name = "Segoe UI"
        p_cap.font.size = Pt(11)
        p_cap.font.color.rgb = palette["muted"]


def add_data_chart_slide(
    prs: pptx.Presentation,
    title: str,
    chart_data: dict[str, Any] | None = None,
    chart_png: bytes = b"",
    points: list[str] | None = None,
    subject: str = "Общее",
    palette: dict[str, Any] | None = None,
    subtitle: str = "Количественные данные и аналитическая диаграмма",
) -> None:
    """Builds a slide pairing a theme-matched Matplotlib data plot on the left with takeaways on the right."""
    palette = palette or get_subject_palette(subject)
    png_bytes = chart_png
    if not png_bytes and isinstance(chart_data, dict):
        png_bytes = render_presentation_chart_png(chart_data, palette)

    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_slide_header(
        slide,
        title=title,
        subtitle=subtitle,
        subject=subject,
        palette=palette,
    )

    placed = _place_fitted_image_in_box(slide, png_bytes, 0.9, 2.0, 7.25, 4.65)
    if not placed:
        fb = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(0.9),
            Inches(2.0),
            Inches(7.25),
            Inches(4.65),
        )
        fb.fill.solid()
        fb.fill.fore_color.rgb = palette["primary_light"]
        fb.line.color.rgb = palette["primary"]
        p_f = fb.text_frame.paragraphs[0]
        p_f.text = f"Аналитика: {clean_md(title)}"
        p_f.font.name = "Segoe UI"
        p_f.font.size = Pt(18)
        p_f.font.bold = True
        p_f.font.color.rgb = palette["primary_dark"]

    card_r = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE,
        Inches(8.4),
        Inches(2.0),
        Inches(4.033),
        Inches(4.65),
    )
    card_r.fill.solid()
    card_r.fill.fore_color.rgb = palette["card_bg"]
    card_r.line.color.rgb = palette["card_border"]
    card_r.line.width = Pt(1.5)

    tf = card_r.text_frame
    tf.word_wrap = True
    tf.margin_top = Inches(0.25)
    tf.margin_left = Inches(0.25)
    tf.margin_right = Inches(0.25)
    p_h = tf.paragraphs[0]
    p_h.text = "📊 Ключевые выводы"
    p_h.font.name = "Segoe UI"
    p_h.font.size = Pt(16)
    p_h.font.bold = True
    p_h.font.color.rgb = palette["primary_dark"]

    notes_list = points or [
        "Визуализация отражает соотношение основных параметров темы.",
        "Сравнение показателей помогает выявить ведущие закономерности.",
    ]
    for pt in notes_list[:4]:
        p_i = tf.add_paragraph()
        p_i.text = f"•  {truncate_words(clean_md(pt), 105)}"
        p_i.font.name = "Segoe UI"
        p_i.font.size = Pt(14)
        p_i.font.color.rgb = palette["body"]
        p_i.space_before = Pt(10)


def add_video_resources_slide(
    prs: pptx.Presentation,
    topic: str,
    videos: list[dict[str, Any]],
    subject: str = "Общее",
    palette: dict[str, Any] | None = None,
    title: str = "Рекомендуемые видеоуроки и материалы",
) -> None:
    """Builds a clean closing slide listing verified educational YouTube videos with clickable links."""
    if not videos:
        return
    palette = palette or get_subject_palette(subject)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_slide_header(
        slide,
        title=title,
        subtitle=f"Проверенные видеоразборы по теме «{clean_md(topic)}» для закрепления",
        subject=subject,
        palette=palette,
    )

    items = videos[:3]
    card_h = Inches(1.38)
    start_y = Inches(2.05)
    for i, vid in enumerate(items):
        pos_y = start_y + i * (card_h + Inches(0.22))
        card = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(0.9),
            pos_y,
            Inches(11.533),
            card_h,
        )
        card.fill.solid()
        card.fill.fore_color.rgb = palette["card_bg"]
        card.line.color.rgb = palette["primary"]
        card.line.width = Pt(1.4)

        strip = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE,
            Inches(0.9),
            pos_y,
            Inches(0.16),
            card_h,
        )
        strip.fill.solid()
        strip.fill.fore_color.rgb = palette["accent"]
        strip.line.fill.background()

        tf = card.text_frame
        tf.word_wrap = True
        tf.margin_top = Inches(0.18)
        tf.margin_left = Inches(0.36)
        tf.margin_right = Inches(0.3)

        v_title = truncate_words(clean_md(str(vid.get("title") or f"Видеоурок {i + 1}")), 90)
        v_url = str(vid.get("url") or "").strip()
        v_chan = str(vid.get("channel") or "YouTube").strip()
        v_dur = str(vid.get("duration") or vid.get("duration_text") or "").strip()

        p1 = tf.paragraphs[0]
        run1 = p1.add_run()
        run1.text = f"🎬  {v_title}"
        run1.font.name = "Segoe UI"
        run1.font.size = Pt(15.5)
        run1.font.bold = True
        run1.font.color.rgb = palette["primary_dark"]
        if v_url.startswith("http"):
            try:
                run1.hyperlink.address = v_url
            except Exception:
                pass

        p2 = tf.add_paragraph()
        meta_txt = f"Канал: {v_chan}"
        if v_dur:
            meta_txt += f" · Длительность: {v_dur}"
        if v_url:
            meta_txt += f" · {v_url}"
        run2 = p2.add_run()
        run2.text = meta_txt
        run2.font.name = "Segoe UI"
        run2.font.size = Pt(13)
        run2.font.color.rgb = palette["body"]
        p2.space_before = Pt(6)


def add_modern_table_slide(
    prs: pptx.Presentation,
    title: str,
    headers: list[str],
    rows: list[list[str]],
    subject: str = "Общее",
    palette: dict[str, Any] | None = None,
    subtitle: str = "Сравнительная систематизация ключевых параметров и этапов",
) -> None:
    """Builds a clean, styled comparison table slide with header fills and zebra styling."""
    palette = palette or get_subject_palette(subject)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    if palette.get("is_dark"):
        bg = slide.background
        fill = bg.fill
        fill.solid()
        fill.fore_color.rgb = palette["slide_bg"]

    add_slide_header(
        slide,
        title=title,
        subtitle=subtitle,
        subject=subject,
        palette=palette,
    )

    num_rows = len(rows) + 1
    num_cols = max(1, len(headers))
    row_h = min(4.5 / max(num_rows, 1), 0.9)
    table_shape = slide.shapes.add_table(
        num_rows,
        num_cols,
        Inches(0.9),
        Inches(2.1),
        Inches(11.533),
        Inches(min(4.5, row_h * num_rows)),
    )
    table = table_shape.table

    # Set column widths proportionally
    from pptx.enum.text import MSO_ANCHOR

    if num_cols == 2:
        table.columns[0].width = Inches(3.5)
        table.columns[1].width = Inches(8.033)
    elif num_cols == 3:
        table.columns[0].width = Inches(2.7)
        table.columns[1].width = Inches(4.416)
        table.columns[2].width = Inches(4.416)
    else:
        c_w = 11.533 / num_cols
        for col in table.columns:
            col.width = Inches(c_w)

    # Format header
    for c_idx, h_text in enumerate(headers):
        cell = table.cell(0, c_idx)
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        cell.margin_top = Inches(0.06)
        cell.margin_bottom = Inches(0.06)
        cell.fill.solid()
        cell.fill.fore_color.rgb = palette["primary"]
        p = cell.text_frame.paragraphs[0]
        p.text = truncate_words(str(h_text), 45)
        p.font.name = "Segoe UI"
        p.font.size = Pt(14)
        p.font.bold = True
        p.font.color.rgb = RGBColor(255, 255, 255)
        p.alignment = PP_ALIGN.CENTER

    # Format rows with alternating fills
    for r_idx, row_data in enumerate(rows, start=1):
        is_even = r_idx % 2 == 0
        bg_col = palette["primary_light"] if is_even else palette["card_bg"]
        for c_idx, val in enumerate(row_data):
            cell = table.cell(r_idx, c_idx)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_top = Inches(0.05)
            cell.margin_bottom = Inches(0.05)
            cell.fill.solid()
            cell.fill.fore_color.rgb = bg_col
            p = cell.text_frame.paragraphs[0]
            p.text = truncate_words(str(val), 85)
            p.font.name = "Segoe UI"
            p.font.size = Pt(13.5)
            p.font.color.rgb = palette["title"] if c_idx == 0 else palette["body"]
            if c_idx == 0:
                p.font.bold = True


class SlidePlanSchema(BaseModel):
    slide_type: str = Field(
        default="content",
        description="Type: cover, hero_quote, full_bleed_hero, objectives, split_image, split_right, two_column_comparison, table, data_chart, timeline, metrics, qa, conclusions, cards",
    )
    title: str = Field(default="Слайд", description="Slide title")
    subtitle: str = Field(default="", description="Subtitle or focus")
    badge: str = Field(default="", description="Short pill tag e.g. ФАЗА 1, KPI, ИТОГ")
    quote: str = Field(default="", description="Quote text for hero_quote / full_bleed_hero slide")
    author: str = Field(default="", description="Author or context for quote")
    points: list[str] = Field(default_factory=list, description="Bullet points or key takeaways")
    left_col: dict[str, Any] = Field(
        default_factory=dict,
        description="Left column {'title', 'subtitle', 'badge', 'points'} for two_column_comparison",
    )
    right_col: dict[str, Any] = Field(
        default_factory=dict,
        description="Right column {'title', 'subtitle', 'badge', 'points'} for two_column_comparison",
    )
    table_headers: list[str] = Field(
        default_factory=list, description="Column headers for comparison table"
    )
    table_rows: list[list[str]] = Field(
        default_factory=list, description="Rows for comparison table"
    )
    chart_data: dict[str, Any] = Field(
        default_factory=dict,
        description="For data_chart: {'chart_type': 'bar'|'line', 'title': '...', 'labels': [...], 'values': [...], 'unit': '...'}",
    )
    steps: list[dict[str, str]] = Field(
        default_factory=list, description="Steps [{'step': '01', 'title': '...', 'desc': '...'}]"
    )
    metrics: list[dict[str, str]] = Field(
        default_factory=list, description="Metrics [{'val': '...', 'label': '...', 'desc': '...'}]"
    )
    cards: list[dict[str, Any]] = Field(default_factory=list, description="Card items")
    questions: list[dict[str, str]] = Field(
        default_factory=list, description="Interactive questions [{'q': '...', 'a': '...'}]"
    )
    takeaways: list[dict[str, str]] = Field(
        default_factory=list, description="Takeaways [{'title': '...', 'desc': '...'}]"
    )
    image_query: str = Field(
        default="",
        description="Specific English scientific/academic query for web image retrieval (e.g. 'Photosynthesis chloroplast diagram')",
    )
    visual_kind: str = Field(
        default="diagram",
        description="Visual asset type: diagram | map | chemical | photo",
    )
    caption: str = Field(default="", description="Image caption")


class PresentationDeckSchema(BaseModel):
    title: str = Field(description="Presentation title")
    subtitle: str = Field(default="", description="Deck subtitle")
    subject: str = Field(default="Естествознание", description="Exact academic discipline")
    theme: str = Field(default="minimal_light", description="Theme name")
    primary_hex: str = Field(default="", description="Optional WCAG primary color hex")
    accent_hex: str = Field(default="", description="Optional WCAG accent color hex")
    audience: str = Field(default="Студенты и специалисты", description="Target audience")
    slides: list[SlidePlanSchema] = Field(default_factory=list, description="Array of slides")


def analyze_presentation_intent_fast(prompt: str, subject: str = "") -> dict[str, Any]:
    """Tier-1 Fast Prompt Analyzer: evaluates topic, subject, audience, tone, theme, slide count, style, and asset flags."""
    from app.study_notes import detect_subject_from_topic

    clean_p = (prompt or "Учебный доклад").strip()
    topic = clean_p
    for pref in (
        "сделай презентацию по теме",
        "сделай презентацию на тему",
        "создай презентацию по теме",
        "создай презентацию на тему",
        "создай презентацию",
        "сделай презентацию",
        "презентация по",
        "презентация на тему",
        "презентация",
    ):
        if pref in clean_p.lower():
            idx = clean_p.lower().find(pref) + len(pref)
            extracted = clean_p[idx:].strip(" :.,;?")
            if extracted:
                topic = extracted
                break

    low_p = clean_p.lower()

    # Extract requested slides count if present
    m_slides = re.search(r"(?:на|из|сделай)?\s*(\d{1,2})\s*слайд(?:ов|а|е|ам)?", low_p)
    if m_slides:
        requested_slides = max(4, min(15, int(m_slides.group(1))))
    else:
        requested_slides = None

    # Strip format and slide count mentions if any
    topic = re.sub(
        r"\s*(?:на|из)?\s*\d{1,2}\s*слайд(?:ов|а|е|ам)?\b",
        "",
        topic,
        flags=re.IGNORECASE,
    ).strip()
    topic = re.sub(
        r"\s+в\s+(?:pptx|pdf|слайдах|формате\s+pdf|формате\s+pptx)\b",
        "",
        topic,
        flags=re.IGNORECASE,
    ).strip()
    eff_subj = subject if subject and subject != "Общее" else detect_subject_from_topic(topic)
    low_s = eff_subj.lower()

    # Style and theme detection
    if any(k in low_p for k in ("минимализ", "минимал", "лаконич", "clean", "minimal")):
        style = "minimalist"
        theme = "minimal_light"
    elif any(k in low_p for k in ("терракот", "тепли", "тепл", "sunset", "amber", "янтар")):
        style = "warm_terracotta"
        theme = "sunset_terracotta"
    elif any(k in low_p for k in ("темн", "дарк", "черн", "slate", "black", "ноч")):
        style = "dark_slate"
        theme = "dark_slate"
    elif any(k in low_p for k in ("кибер", "индиго", "tech", "техно", "неон", "it")):
        style = "cyber_indigo"
        theme = "cyber_indigo"
    elif any(k in low_p for k in ("академич", "строг", "универ", "научн")):
        style = "academic"
        if any(k in low_s for k in ("биолог", "эколог", "ботаник", "медицин")):
            theme = "nature_emerald"
        elif any(k in low_s for k in ("эконом", "бизнес", "финанс")):
            theme = "royal_navy"
        elif any(k in low_s for k in ("истор", "философ", "культура")):
            theme = "crimson_amber"
        else:
            theme = "royal_navy"
    else:
        style = "academic"
        if any(k in low_s for k in ("биолог", "эколог", "ботаник", "медицин")):
            theme = "nature_emerald"
        elif any(k in low_s for k in ("истор", "философ", "культура", "право")):
            theme = "crimson_amber"
        elif any(k in low_s for k in ("информ", "програм", "ai", "ии", "робот", "физик")):
            theme = "cyber_indigo"
        elif any(k in low_s for k in ("эконом", "бизнес", "финанс", "маркетинг")):
            theme = "royal_navy"
        elif any(k in low_s for k in ("квант", "астроном", "нейро")):
            theme = "electric_purple"
        elif any(k in low_s for k in ("хим", "энерг")):
            theme = "crimson_amber"
        else:
            theme = "minimal_light"

    # Asset flags
    has_latex = any(
        k in low_p for k in ("формул", "latex", "латех", "математ", "уравнен", "расчет")
    ) or any(k in low_s for k in ("физик", "математ", "хим"))

    has_real_images = (
        any(k in low_p for k in ("фото", "картинк", "изображен", "схем", "иллюстрац", "image"))
        or True
    )

    has_table = (
        any(k in low_p for k in ("таблиц", "сравнен", "сопоставлен", "table", "матриц")) or True
    )

    # Audience & Tone detection
    if any(k in low_p for k in ("школьн", "класс", "дет", "прост")):
        audience = "Школьники и начинающие изучать тему"
        tone = "Наглядный, увлекательный, доступный"
    elif any(k in low_p for k in ("стартап", "питч", "бизнес", "инвестор")):
        audience = "Инвесторы, предприниматели и клиенты"
        tone = "Динамичный, убедительный, с акцентом на ценность и цифры"
    elif any(k in low_p for k in ("студент", "вуз", "университет", "курс")):
        audience = "Студенты профильных вузов"
        tone = "Академический, доказательный, строгий"
    else:
        audience = "Студенты и специалисты"
        tone = "Современный научно-популярный и практический"

    return {
        "topic": topic,
        "clean_title": topic[0].upper() + topic[1:] if topic else "Учебный доклад",
        "subject": eff_subj,
        "theme": theme,
        "style": style,
        "audience": audience,
        "tone": tone,
        "requested_slides": requested_slides,
        "has_latex": has_latex,
        "has_real_images": has_real_images,
        "has_table": has_table,
    }


def build_domain_adaptive_deck_offline(
    prompt: str, subject: str = "", analysis: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Generates a complete, bespoke multi-archetype presentation deck offline across 10+ academic domains."""
    analysis = analysis or analyze_presentation_intent_fast(prompt, subject=subject)
    topic = analysis["topic"]
    eff_subj = analysis["subject"]
    theme = analysis["theme"]
    audience = analysis["audience"]
    low_s = eff_subj.lower()
    low_t = topic.lower()

    title = analysis["clean_title"]
    subtitle = f"Систематизация теоретических основ, моделей и практических приложений · {eff_subj}"

    objectives_cards = _get_domain_objectives(topic, eff_subj)
    conclusions_items = _get_domain_conclusions(topic, eff_subj)
    kpi_metrics = _get_domain_metrics(topic, eff_subj)
    steps_data = _get_domain_steps(topic, eff_subj)

    # Domain-specific hero quote
    if any(k in low_s for k in ("биолог", "эколог", "ботаник")):
        hero_quote = (
            "«Зелёный лист — это связующее звено между животворящим Солнцем и жизнью на Земле»"
        )
        hero_author = "К.А. Тимирязев, основоположник фотобиологии"
    elif any(k in low_s for k in ("истор", "культура")):
        hero_quote = (
            "«История — это свидетель веков, факел истины, жизнь памяти и наставница жизни»"
        )
        hero_author = "Марк Туллий Цицерон"
    elif any(k in low_s for k in ("информ", "програм", "ai", "ии")):
        hero_quote = (
            "«Простота — необходимое условие надежности и масштабируемости программных систем»"
        )
        hero_author = "Эдсгер Дейкстра, первопроходец Computer Science"
    elif any(k in low_s for k in ("эконом", "бизнес")):
        hero_quote = (
            "«Инновации отличают лидера от догоняющего: ценность создается решением реальных задач»"
        )
        hero_author = "Принцип стратегического менеджмента"
    elif any(k in low_s for k in ("хим",)):
        hero_quote = "«Широко распростирает химия руки свои в дела человеческие...»"
        hero_author = "М.В. Ломоносов, ученый-энциклопедист"
    else:
        hero_quote = f"«Изучение законов дисциплины {eff_subj} открывает фундаментальные принципы устройства мира»"
        hero_author = f"Академический курс · {eff_subj}"

    # Domain-specific comparison table
    if "фотосинтез" in low_t:
        table_title = "Световая фаза vs Темновая фаза (Цикл Кальвина)"
        table_headers = ["Параметр", "Световая фаза (Тилакоиды)", "Темновая фаза (Строма)"]
        table_rows = [
            ["Источник энергии", "Энергия квантов света (hν)", "Энергия АТФ и НАДФ·Н₂"],
            ["Исходные вещества", "Вода H₂O, АДФ, НАДФ⁺", "Углекислый газ CO₂, АТФ, НАДФ·Н₂"],
            ["Ключевые ферменты", "Фотосистемы I и II, АТФ-синтаза", "Рубиско (карбоксилаза)"],
            ["Итоговый выход", "Кислород O₂ (побочный), АТФ", "Глюкоза C₆H₁₂O₆, мономеры сахаров"],
        ]
    elif any(k in low_s for k in ("биолог", "ботаник", "медицин")):
        table_title = f"Сравнительная характеристика уровней организации: {topic}"
        table_headers = ["Критерий", "Клеточный уровень", "Организменный уровень"]
        table_rows = [
            [
                "Локализация",
                "Мембранные органеллы и цитоплазма",
                "Ткани, органы и физиологические системы",
            ],
            [
                "Регуляция",
                "Ферментативный катализ и сигнальные каскады",
                "Нейрогуморальная и гормональная регуляция",
            ],
            [
                "Итоговый эффект",
                "Синтез метаболитов и клеточный гомеостаз",
                "Адаптация организма к факторам среды",
            ],
        ]
    elif any(k in low_s for k in ("истор", "культура")):
        table_title = f"Хронология и переломные этапы темы «{topic}»"
        table_headers = ["Этап / Период", "Ключевые события и решения", "Исторический итог"]
        table_rows = [
            [
                "Предпосылки и истоки",
                "Накопление противоречий, дипломатические маневры",
                "Оформление расстановки противоборствующих сил",
            ],
            [
                "Кульминация событий",
                "Развертывание основных процессов, ключевые сражения",
                "Перелом стратегической инициативы в пользу реформ",
            ],
            [
                "Итоги и наследие",
                "Мирные договоры, трансформация институтов власти",
                "Формирование долгосрочной системы отношений",
            ],
        ]
    elif any(k in low_s for k in ("информ", "програм", "ai", "ии")):
        table_title = f"Архитектурный анализ подходов: {topic}"
        table_headers = ["Критерий", "Традиционный подход", "Современный паттерн"]
        table_rows = [
            ["Сложность алгоритма", "Линейный перебор O(n)", "Логарифмический O(log n) или O(1)"],
            [
                "Использование ресурсов",
                "Блокирующий синхронный ввод/вывод",
                "Асинхронный event loop и воркеры",
            ],
            [
                "Отказоустойчивость",
                "Единая точка отказа (SPOF)",
                "Репликация, circuit breaker и изоляция сбоев",
            ],
        ]
    elif any(k in low_s for k in ("эконом", "бизнес")):
        table_title = f"Сравнительный анализ рыночных стратегий: {topic}"
        table_headers = ["Параметр", "Базовый сценарий", "Масштабирование (Growth)"]
        table_rows = [
            [
                "Фокус аудитории",
                "Ранние последователи (Early Adopters)",
                "Массовый рынок (Mainstream Market)",
            ],
            [
                "Unit-экономика",
                "Поиск product-market fit, низкий LTV",
                "Оптимизация CAC, LTV/CAC > 3x",
            ],
            [
                "Каналы продаж",
                "Прямые продажи и ручной онбординг",
                "Автоматизированные воронки и партнерские сети",
            ],
        ]
    elif any(k in low_s for k in ("хим",)):
        table_title = f"Условия протекания реакций темы «{topic}»"
        table_headers = ["Параметр", "Лабораторные условия", "Промышленный синтез"]
        table_rows = [
            [
                "Температура и давление",
                "Стандартные условия (298 К, 1 атм)",
                "Повышенные T и P для смещения равновесия",
            ],
            [
                "Катализатор",
                "Гомогенный кислотно-основной",
                "Гетерогенный металлический на подложке",
            ],
            [
                "Выход продукта",
                "Высокая чистота, малый объем",
                "Непрерывный цикл, рециркуляция реагентов",
            ],
        ]
    else:
        table_title = f"Теоретическая модель vs Практика: {topic}"
        table_headers = ["Критерий", "Идеализированная модель", "Реальная система"]
        table_rows = [
            [
                "Граничные условия",
                "Отсутствие сопротивления и трения",
                "Учет диссипативных сил и теплопотерь",
            ],
            [
                "Математический аппарат",
                "Линейные аналитические уравнения",
                "Численное интегрирование и аппроксимация",
            ],
            [
                "Практический результат",
                "Теоретический предел эффективности",
                "Инженерные решения с коэффициентом запаса",
            ],
        ]

    # Q&A questions
    qa_questions = [
        {
            "q": f"В чем заключается ключевая биологическая/научная сущность темы «{topic}»?",
            "a": "В понимании фундаментальных механизмов, причинно-следственных связей и практического значения явления.",
        },
        {
            "q": "Какие ключевые параметры и граничные условия определяют протекание процессов?",
            "a": "Факторы внешней среды, количественные соотношения компонентов и внутренние регуляторные барьеры.",
        },
        {
            "q": "Где рассмотренные принципы находят прикладное применение в современной практике?",
            "a": "В инновационных технологиях, исследовательской работе и решении комплексных олимпиадных задач.",
        },
    ]

    slides = [
        {
            "slide_type": "cover",
            "title": title,
            "subtitle": subtitle,
            "subject": eff_subj,
        },
        {
            "slide_type": "hero_quote",
            "quote": hero_quote,
            "author": hero_author,
            "badge": "КЛЮЧЕВОЙ ТЕЗИС",
        },
        {
            "slide_type": "objectives",
            "title": "Цели и задачи изучения",
            "cards": objectives_cards,
        },
        {
            "slide_type": "split_image",
            "title": f"Структурная модель и схема: {topic}",
            "image_query": f"{topic} схема структура иллюстрация",
            "points": [
                f"Наглядная анатомическая / физическая модель темы «{topic}»",
                "Взаимосвязь функциональных компонентов и узлов",
                "Практическое проявление в природе, обществе и технологиях",
            ],
            "caption": "Научно-образовательный архив / Wikimedia Commons",
        },
        {
            "slide_type": "table",
            "title": table_title,
            "table_headers": table_headers,
            "table_rows": table_rows,
        },
        {
            "slide_type": "timeline",
            "title": "Пошаговый процесс и этапы",
            "steps": steps_data,
        },
        {
            "slide_type": "metrics",
            "title": "Ключевые показатели и параметры",
            "metrics": kpi_metrics,
        },
        {
            "slide_type": "qa",
            "title": "Вопросы для аудитории и самопроверки",
            "questions": qa_questions,
        },
        {
            "slide_type": "conclusions",
            "title": "Ключевые выводы и итоги",
            "takeaways": conclusions_items,
        },
    ]

    req_s = analysis.get("requested_slides")
    if req_s and req_s < len(slides):
        core = [s for s in slides[1:-1]]
        slides = [slides[0]] + core[: req_s - 2] + [slides[-1]]

    return {
        "title": title,
        "topic": topic,
        "subject": eff_subj,
        "theme": theme,
        "audience": audience,
        "hero_quote": hero_quote,
        "hero_author": hero_author,
        "table_data": {
            "title": table_title,
            "headers": table_headers,
            "rows": table_rows,
        },
        "steps": steps_data,
        "metrics": kpi_metrics,
        "cards": qa_questions,
        "search_image_query": f"{topic} схема структура иллюстрация",
        "slides": slides,
    }


async def architect_presentation_deck(
    prompt: str,
    subject: str = "",
    timeout: float = 28.0,
    *,
    user_files: list[str] | None = None,
    language: str = "ru",
    include_videos: bool = True,
    enable_media: bool = True,
) -> dict[str, Any]:
    """Unified Strategist -> Architect -> Media Orchestrator -> 16:9 Slide Pipeline.

    Tier 1: Fast intent/audience/theme + Strategist WCAG archetype classification.
    Tier 2: Structured multi-layout slide deck (including full_bleed_hero, split_image,
            split_right, two_column_comparison, table, data_chart, timeline, metrics, qa, conclusions).
    Media: Fetches distinct per-slide verified visuals (user files + PubChem/Wikimedia/Openverse
           via 4-stage + Vision gatekeeper), theme-matched Matplotlib charts, and verified educational videos.
    """
    analysis = analyze_presentation_intent_fast(prompt, subject=subject)
    topic = analysis["topic"]
    eff_subj = analysis["subject"]
    theme = analysis["theme"]
    audience = analysis["audience"]
    tone = analysis["tone"]

    final_deck: dict[str, Any] | None = None

    if os.getenv("KNOWLY_OFFLINE") != "1":
        try:
            from app.ai_router import FreeAIRouter

            router = FreeAIRouter()
            if router.get_providers():
                req_slides = analysis.get("requested_slides") or "8-10"
                lang_note = (
                    "На казахском языке (текст слайдов), но поисковые image_query на английском!"
                    if language == "kz"
                    else (
                        "In clear academic English."
                        if language == "en"
                        else "На академическом русском языке (текст слайдов), а поисковые `image_query` для схем и карт пиши кратко на АНГЛИЙСКОМ языке (например, 'Chloroplast structure diagram')!"
                    )
                )
                sys_prompt = (
                    "Ты ведущий академический методист и дизайнер презентаций 16:9. Создай глубокую, "
                    "структурированную, визуально разнообразную презентацию без шаблонных фраз.\n"
                    "ТРЕБОВАНИЯ К КАЧЕСТВУ:\n"
                    f"1. Тема: «{topic}». Предмет: {eff_subj}. Аудитория: {audience}. Тон: {tone}. Язык: {lang_note}\n"
                    "2. НИКАКОЙ межпредметной путаницы! Категорически запрещено вставлять чужие термины "
                    "(систему СИ, векторы, скорость света в истории/биологии/литературе и т.д.).\n"
                    f"3. Создай {req_slides} разнообразных слайдов, ЧЕРЕДУЯ макеты (slide_type):\n"
                    "   - cover: обложка (title, subtitle, subject)\n"
                    "   - full_bleed_hero: панорамный слайд с иллюстрацией/схемой сверху и ключевыми тезисами снизу (title, subtitle, points, image_query, visual_kind)\n"
                    "   - hero_quote: яркий тезис/закон/цитата первоисточника (quote, author, badge)\n"
                    "   - objectives: цели изучения (cards из 3 блоков)\n"
                    "   - split_image: визуал СЛЕВА + текст СПРАВА (image_query, visual_kind, points, caption)\n"
                    "   - split_right: текст СЛЕВА + визуал СПРАВА (image_query, visual_kind, points, caption)\n"
                    "   - two_column_comparison: сопоставление двух моделей/эпох/процессов (left_col, right_col с title/subtitle/badge/points)\n"
                    "   - data_chart: диаграмма Matplotlib (chart_data={'chart_type':'bar'|'line','title':'...','labels':[...],'values':[...],'unit':'...'}, points) — используй только при реальных числовых величинах темы!\n"
                    "   - table: сравнительная таблица 3x3..4 (title, table_headers, table_rows)\n"
                    "   - timeline: 4 последовательных этапа процесса или хронологии (steps: step, title, desc)\n"
                    "   - metrics: 3 количественные метрики/факта (metrics: val, label, desc)\n"
                    "   - qa: 2-3 вопроса для аудитории с ответами (questions: q, a)\n"
                    "   - conclusions: 3 главных содержательных вывода (takeaways)\n"
                    "4. Для полноценного доклада (если явно не просили <8 слайдов) обязательно включи базовый каркас "
                    "(cover, hero_quote, objectives, table, timeline, metrics, qa, conclusions) И дополни его 1-3 визуальными слайдами "
                    "(split_image, split_right, full_bleed_hero, data_chart или two_column_comparison).\n"
                    "5. Для слайдов с картинками задавай РАЗНЫЕ конкретные `image_query` (2-4 слова на EN) и точный `visual_kind`: 'diagram' | 'map' | 'chemical' | 'photo'.\n"
                )
                deck_res = await asyncio.wait_for(
                    router.chat_structured(
                        schema=PresentationDeckSchema,
                        prompt=f"Спроектируй 16:9 презентацию по теме: «{topic}» (предмет: {eff_subj}). Рекомендуемая палитра: {theme}.",
                        system_prompt=sys_prompt,
                    ),
                    timeout=timeout,
                )
                if deck_res and deck_res.slides:
                    slides_dict = [s.model_dump() for s in deck_res.slides]
                    # Guarantee full structural coverage unless constrained to fewer slides
                    if not analysis.get("requested_slides"):
                        fb_deck = build_domain_adaptive_deck_offline(
                            prompt, subject=eff_subj, analysis=analysis
                        )
                        existing_types = {
                            str(sl.get("slide_type") or sl.get("type") or "") for sl in slides_dict
                        }
                        core_req = (
                            "cover",
                            "hero_quote",
                            "objectives",
                            "table",
                            "timeline",
                            "metrics",
                            "qa",
                            "conclusions",
                        )
                        fb_by_type = {
                            str(sl.get("slide_type") or ""): sl for sl in fb_deck.get("slides", [])
                        }
                        missing_core = [
                            fb_by_type[t]
                            for t in core_req
                            if t not in existing_types and t in fb_by_type
                        ]
                        if missing_core:
                            concl_idx = next(
                                (
                                    idx
                                    for idx, sl in enumerate(slides_dict)
                                    if (sl.get("slide_type") or sl.get("type"))
                                    in ("conclusions", "summary")
                                ),
                                len(slides_dict),
                            )
                            non_cover_missing = [
                                m
                                for m in missing_core
                                if m.get("slide_type") not in ("cover", "conclusions")
                            ]
                            slides_dict[concl_idx:concl_idx] = non_cover_missing
                            for m in missing_core:
                                if m.get("slide_type") == "cover":
                                    slides_dict.insert(0, m)
                                elif m.get("slide_type") == "conclusions":
                                    slides_dict.append(m)
                    final_deck = {
                        "title": deck_res.title or analysis["clean_title"],
                        "topic": topic,
                        "subject": deck_res.subject or eff_subj,
                        "theme": deck_res.theme or theme,
                        "primary_hex": deck_res.primary_hex,
                        "accent_hex": deck_res.accent_hex,
                        "audience": deck_res.audience or audience,
                        "slides": slides_dict,
                    }
        except Exception as exc:
            _log.warning("Tier 2 LLM presentation generation fallback to domain synthesis: %s", exc)

    if not final_deck:
        final_deck = build_domain_adaptive_deck_offline(prompt, subject=eff_subj, analysis=analysis)

    # Render quantitative Matplotlib data_chart slides using deck's WCAG palette
    deck_palette = (
        build_wcag_presentation_palette(
            primary_hex=final_deck.get("primary_hex") or None,
            accent_hex=final_deck.get("accent_hex") or None,
        )
        if final_deck.get("primary_hex")
        else get_subject_palette(
            final_deck.get("subject") or eff_subj, theme=final_deck.get("theme")
        )
    )

    slides_list = final_deck.get("slides", [])
    visual_requests: list[tuple[int, str, str]] = []
    for idx, s in enumerate(slides_list):
        stype = s.get("slide_type") or s.get("type") or ""
        if (
            stype == "data_chart"
            and isinstance(s.get("chart_data"), dict)
            and not s.get("image_bytes")
        ):
            c_png = render_presentation_chart_png(s["chart_data"], deck_palette)
            if c_png:
                s["image_bytes"] = c_png
        elif stype in (
            "split_image",
            "split_right",
            "full_bleed_hero",
            "hero_banner",
        ) and not s.get("image_bytes"):
            q = (s.get("image_query") or s.get("title") or topic).strip()
            vk = str(s.get("visual_kind") or "diagram").strip()
            visual_requests.append((idx, q, vk))

    # Media & Asset Orchestrator: per-slide unique verified visuals + educational videos
    if enable_media and os.getenv("KNOWLY_OFFLINE") != "1":
        try:
            bundle = await fetch_presentation_media_bundle(
                topic=topic,
                subject=final_deck.get("subject") or eff_subj,
                language=language,
                slide_requests=visual_requests,
                user_files=user_files,
                include_videos=include_videos,
                video_count=3,
            )
            slide_assets = bundle.get("slide_assets") or {}
            for s_idx, asset_info in slide_assets.items():
                if 0 <= s_idx < len(slides_list):
                    slides_list[s_idx]["image_bytes"] = asset_info["png_bytes"]
                    if asset_info.get("attribution"):
                        slides_list[s_idx]["caption"] = (
                            f"{asset_info.get('caption', '')} · {asset_info['attribution']}"
                        ).strip(" ·")
                    elif asset_info.get("caption") and not slides_list[s_idx].get("caption"):
                        slides_list[s_idx]["caption"] = asset_info["caption"]
                    if not final_deck.get("web_image_bytes"):
                        final_deck["web_image_bytes"] = asset_info["png_bytes"]

            if bundle.get("videos"):
                final_deck["videos"] = bundle["videos"]
        except Exception as exc:
            _log.debug("Presentation Media Orchestrator fallback: %s", exc)

    return final_deck


def format_presentation_plan_summary(analysis: dict[str, Any], deck: dict[str, Any]) -> str:
    """Formats an executive summary of the presentation plan for Telegram preview."""
    title = deck.get("title") or analysis.get("clean_title") or "Учебный доклад"
    subject = deck.get("subject") or analysis.get("subject") or "Общее"
    theme = deck.get("theme") or analysis.get("theme") or "minimal_light"
    style = analysis.get("style", "academic")
    slides = deck.get("slides") or []
    n_slides = len(slides)

    type_icons = {
        "cover": "📘 Обложка",
        "hero_quote": "💡 Ключевой тезис",
        "objectives": "🎯 Цели и задачи",
        "split_image": "🖼 Иллюстрация / Схема",
        "table": "📊 Сравнительная таблица",
        "timeline": "⏱ Пошаговый процесс",
        "process": "⏱ Алгоритм",
        "metrics": "📈 Метрики и KPI",
        "kpi": "📈 Метрики",
        "qa": "❓ Интерактивные вопросы",
        "cards": "❓ Контрольные вопросы",
        "conclusions": "🏁 Итоги и выводы",
        "summary": "🏁 Итоги",
    }

    lines = [
        f"📊 <b>План презентации:</b> «{clean_md(title)}»",
        f"🏷 <b>Предмет:</b> {subject} · 🎨 <b>Стиль:</b> <code>{theme}</code> ({style})",
        f"👥 <b>Аудитория:</b> {analysis.get('audience', 'Студенты и специалисты')}",
        f"📑 <b>Структура ({n_slides} слайдов):</b>",
    ]

    for idx, s in enumerate(slides, start=1):
        stype = s.get("slide_type") or s.get("type", "content")
        s_title = s.get("title") or s.get("quote") or f"Слайд {idx}"
        icon_label = type_icons.get(stype, f"📄 {stype}")
        lines.append(f"{idx}. {icon_label}: <b>{truncate_words(clean_md(s_title), 50)}</b>")

    return "\n".join(lines)


def analyze_presentation_prompt(prompt: str, subject: str = "") -> dict[str, Any]:
    """Synchronous adapter returning the rich domain-adaptive presentation dictionary."""
    analysis = analyze_presentation_intent_fast(prompt, subject=subject)
    return build_domain_adaptive_deck_offline(
        prompt, subject=analysis["subject"], analysis=analysis
    )


def generate_presentation(
    notes: dict[str, Any],
    infographic_png: bytes | None = None,
    output_path: str | None = None,
    theme: str | None = None,
) -> bytes:
    """Generates an academic 16:9 widescreen PowerPoint presentation from study notes or structured deck.

    Args:
        notes: Structured study notes dictionary or deck with polymorphic slides array.
        infographic_png: Optional pre-rendered 300 DPI infographic bytes.
        output_path: Optional path to save .pptx file on disk.
        theme: Optional theme ("nature_emerald", "cyber_indigo", "crimson_amber", "royal_navy", "sunset_terracotta", "electric_purple", "dark_slate", "minimal_light").

    Returns:
        Presentation .pptx file bytes.
    """
    title = notes.get("title") or notes.get("topic") or "Учебный доклад"
    subject = notes.get("subject", "Общее")
    if subject in ("Общее", "", None):
        from app.study_notes import detect_subject_from_topic

        subject = detect_subject_from_topic(title)

    selected_theme = theme or notes.get("theme")
    if notes.get("primary_hex") and not theme:
        palette = build_wcag_presentation_palette(
            archetype=str(selected_theme or "academic_textbook"),
            primary_hex=str(notes.get("primary_hex")),
            accent_hex=str(notes.get("accent_hex") or "") or None,
        )
    else:
        palette = get_subject_palette(subject, theme=selected_theme)

    slides = notes.get("slides")
    prs = pptx.Presentation()
    # 16:9 Widescreen dimensions
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)

    if slides and isinstance(slides, list):
        fallback_shared_used = False
        has_video_slide = False
        for s in slides:
            stype = s.get("slide_type") or s.get("type") or "content"

            if stype == "cover":
                add_title_slide(
                    prs,
                    title=s.get("title") or title,
                    subtitle=s.get("subtitle", ""),
                    subject=subject,
                    palette=palette,
                )
            elif stype == "hero_quote":
                quote_text = s.get("quote") or s.get("title", "")
                if quote_text:
                    add_hero_quote_slide(
                        prs,
                        statement=quote_text,
                        author_or_context=s.get("author", ""),
                        subject=subject,
                        palette=palette,
                        badge=s.get("badge") or "КЛЮЧЕВОЙ ТЕЗИС",
                    )
            elif stype in ("full_bleed_hero", "hero_banner"):
                img_b = s.get("image_bytes")
                if not img_b and not fallback_shared_used:
                    img_b = notes.get("web_image_bytes") or infographic_png or b""
                    if img_b:
                        fallback_shared_used = True
                add_full_bleed_hero_slide(
                    prs,
                    title=s.get("title") or title,
                    subtitle=s.get("subtitle", ""),
                    points=s.get("points") or ([s["quote"]] if s.get("quote") else None),
                    image_bytes=img_b or b"",
                    image_caption=s.get("caption", ""),
                    subject=subject,
                    palette=palette,
                )
            elif stype == "objectives":
                add_objectives_slide(
                    prs,
                    topic=title,
                    subject=subject,
                    palette=palette,
                    cards_data=s.get("cards") or s.get("points"),
                    title=s.get("title", "Цели и задачи изучения"),
                    subtitle=s.get("subtitle"),
                )
            elif stype == "split_image":
                img_b = s.get("image_bytes")
                if not img_b and not fallback_shared_used:
                    img_b = notes.get("web_image_bytes") or infographic_png
                    if img_b:
                        fallback_shared_used = True
                add_split_web_image_slide(
                    prs,
                    title=s.get("title", f"Иллюстрация: {title}"),
                    image_bytes=img_b or b"",
                    points=s.get("points", [f"Структурная модель: {title}"]),
                    image_caption=s.get("caption", "Открытый научно-образовательный архив"),
                    subject=subject,
                    palette=palette,
                )
            elif stype == "split_right":
                img_b = s.get("image_bytes")
                if not img_b and not fallback_shared_used:
                    img_b = notes.get("web_image_bytes") or infographic_png
                    if img_b:
                        fallback_shared_used = True
                add_split_right_image_slide(
                    prs,
                    title=s.get("title", f"Ключевая структура: {title}"),
                    image_bytes=img_b or b"",
                    points=s.get("points", [f"Ключевые связи темы «{title}»"]),
                    image_caption=s.get("caption", "Открытый научно-образовательный архив"),
                    subject=subject,
                    palette=palette,
                    subtitle=s.get("subtitle")
                    or "Аналитический разбор и верифицированная иллюстрация",
                )
            elif stype in ("two_column_comparison", "comparison"):
                add_comparison_slide(
                    prs,
                    title=s.get("title", "Сравнительный анализ"),
                    left_col=s.get("left_col") or s.get("left"),
                    right_col=s.get("right_col") or s.get("right"),
                    subject=subject,
                    palette=palette,
                )
            elif stype == "data_chart":
                add_data_chart_slide(
                    prs,
                    title=s.get("title", f"Диаграмма: {title}"),
                    chart_data=s.get("chart_data"),
                    chart_png=s.get("image_bytes") or b"",
                    points=s.get("points"),
                    subject=subject,
                    palette=palette,
                    subtitle=s.get("subtitle") or "Количественные данные и аналитическая диаграмма",
                )
            elif stype == "table":
                t_headers = (
                    s.get("table_headers")
                    or s.get("headers")
                    or ["Критерий", "Параметр А", "Параметр Б"]
                )
                t_rows = s.get("table_rows") or s.get("rows") or []
                if t_rows:
                    add_modern_table_slide(
                        prs,
                        title=s.get("title", "Сравнительный анализ"),
                        headers=t_headers,
                        rows=t_rows,
                        subject=subject,
                        palette=palette,
                        subtitle=s.get(
                            "subtitle", "Сравнительная систематизация ключевых параметров"
                        ),
                    )
            elif stype in ("timeline", "process"):
                add_process_flow_slide(
                    prs,
                    title=s.get("title", "Пошаговый процесс и этапы"),
                    steps=s.get("steps"),
                    subject=subject,
                    palette=palette,
                )
            elif stype in ("metrics", "kpi"):
                add_kpi_metrics_slide(
                    prs,
                    title=s.get("title", "Ключевые показатели и метрики"),
                    metrics=s.get("metrics"),
                    subject=subject,
                    palette=palette,
                )
            elif stype == "qa":
                add_qa_interactive_slide(
                    prs,
                    title=s.get("title", "Вопросы для аудитории и самопроверки"),
                    questions=s.get("questions"),
                    subject=subject,
                    palette=palette,
                )
            elif stype in ("conclusions", "summary"):
                add_conclusions_slide(
                    prs,
                    topic=title,
                    subject=subject,
                    palette=palette,
                    takeaways=s.get("takeaways") or s.get("points"),
                    title=s.get("title", "Ключевые выводы и итоги"),
                    subtitle=s.get("subtitle"),
                )
            elif stype == "video_resources":
                has_video_slide = True
                add_video_resources_slide(
                    prs,
                    topic=title,
                    videos=s.get("videos") or notes.get("videos") or [],
                    subject=subject,
                    palette=palette,
                    title=s.get("title", "Рекомендуемые видеоуроки и материалы"),
                )
            elif stype == "infographic":
                if infographic_png:
                    add_infographic_slide(
                        prs,
                        topic=title,
                        subject=subject,
                        infographic_png=infographic_png,
                        palette=palette,
                    )
            elif stype == "cards":
                add_cards_slide(
                    prs,
                    cards=s.get("cards", []),
                    subject=subject,
                    palette=palette,
                )
        if not has_video_slide and notes.get("videos"):
            add_video_resources_slide(
                prs,
                topic=title,
                videos=notes["videos"],
                subject=subject,
                palette=palette,
            )
    else:
        # Structured presentation from study notes dictionary
        summary = notes.get("summary", "")
        formulas = notes.get("formulas") or []
        cards = notes.get("cards") or []
        metrics = notes.get("metrics") or notes.get("kpi") or []

        # 1. Title Slide
        add_title_slide(prs, title=title, subtitle="", subject=subject, palette=palette)

        # 1.1 Hero Quote / Core Statement Slide (Canva-style impact slide, if present)
        if notes.get("hero_quote"):
            add_hero_quote_slide(
                prs,
                statement=notes["hero_quote"],
                author_or_context=notes.get("hero_author", ""),
                subject=subject,
                palette=palette,
            )

        # 2. Objectives & Agenda
        add_objectives_slide(prs, topic=title, subject=subject, palette=palette)

        # 3. Theoretical Foundations
        add_theory_slide(prs, summary_text=summary, subject=subject, palette=palette)

        # 4. Mathematical Laws & Formulas (or Key Principles/Takeaways for non-physics)
        if formulas or subject in ("Физика", "Математика"):
            add_formulas_slide(
                prs,
                formulas=formulas,
                subject=subject,
                palette=palette,
                summary=summary,
                cards=cards,
            )

        # 4.1 Modern Styled Comparison Table Slide (if provided)
        table_data = notes.get("table_data")
        if (
            table_data
            and isinstance(table_data, dict)
            and "headers" in table_data
            and "rows" in table_data
        ):
            add_modern_table_slide(
                prs,
                title=table_data.get("title", f"Сравнительный анализ: {title}"),
                headers=table_data["headers"],
                rows=table_data["rows"],
                subject=subject,
                palette=palette,
            )

        # 4.2 Split Web Image Slide (if web image provided)
        web_image_bytes = notes.get("web_image_bytes")
        if web_image_bytes:
            add_split_web_image_slide(
                prs,
                title=notes.get("web_image_title", f"Иллюстрация: {title}"),
                image_bytes=web_image_bytes,
                points=notes.get(
                    "web_image_points",
                    [
                        f"Наглядная биологическая/физическая структура: {title}",
                        "Ключевые функциональные связи компонентов",
                        "Практическое значение в природе и технологиях",
                    ],
                ),
                image_caption=notes.get("web_image_caption", "Открытый научный архив / Wikimedia"),
                subject=subject,
                palette=palette,
            )

        # 5. KPI Metrics Slide (if provided)
        if metrics:
            add_kpi_metrics_slide(
                prs,
                title="Ключевые показатели и константы",
                metrics=metrics,
                subject=subject,
                palette=palette,
            )

        # 5.1 Process Flow / Steps Slide (if steps/process provided)
        process_steps = notes.get("process") or notes.get("steps")
        if process_steps:
            add_process_flow_slide(
                prs,
                title=notes.get("process_title") or "Пошаговый процесс и алгоритм",
                steps=process_steps,
                subject=subject,
                palette=palette,
            )

        # 5.2 Comparison Slide (if comparison/tradeoffs provided)
        comparison_data = notes.get("comparison") or notes.get("tradeoffs")
        if comparison_data:
            left_col = comparison_data.get("left") if isinstance(comparison_data, dict) else None
            right_col = comparison_data.get("right") if isinstance(comparison_data, dict) else None
            comp_title = (
                comparison_data.get("title")
                if isinstance(comparison_data, dict)
                else "Сравнительный анализ подходов"
            )
            add_comparison_slide(
                prs,
                title=comp_title,
                left_col=left_col,
                right_col=right_col,
                subject=subject,
                palette=palette,
            )

        # 6. Visual Schematics & Infographics Slide
        if infographic_png is None:
            try:
                from app.infographics import generate_infographic_png

                infographic_png = generate_infographic_png(
                    title, subject=subject, theme=selected_theme
                )
            except Exception:
                infographic_png = None

        if infographic_png:
            add_infographic_slide(
                prs,
                topic=title,
                subject=subject,
                infographic_png=infographic_png,
                palette=palette,
            )

        # 7. Q&A / Flashcards Slide (if provided)
        if cards:
            add_cards_slide(
                prs,
                cards=cards,
                subject=subject,
                palette=palette,
            )

        # 8. Conclusions & Summary
        add_conclusions_slide(
            prs,
            topic=title,
            subject=subject,
            summary_text=summary,
            palette=palette,
        )
        if notes.get("videos"):
            add_video_resources_slide(
                prs,
                topic=title,
                videos=notes["videos"],
                subject=subject,
                palette=palette,
            )

    buf = io.BytesIO()
    prs.save(buf)
    file_bytes = buf.getvalue()

    if output_path:
        with open(output_path, "wb") as f:
            f.write(file_bytes)

    return file_bytes


def export_pptx(notes: dict[str, Any], infographic_png: bytes | None = None) -> bytes:
    """Drop-in alias for export_pdf and export_docx in app.document_export."""
    return generate_presentation(notes, infographic_png=infographic_png)


def export_presentation_pdf(notes: dict[str, Any], infographic_png: bytes | None = None) -> bytes:
    """Exports structured presentation slides to landscape 16:9 widescreen PDF."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import (
        PageBreak,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    from app.document_export import _FONT_BOLD, _FONT_NORMAL, NumberedCanvas

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        rightMargin=40,
        leftMargin=40,
        topMargin=35,
        bottomMargin=35,
    )
    styles = getSampleStyleSheet()
    title_p = ParagraphStyle(
        "PresTitle",
        parent=styles["Heading1"],
        fontName=_FONT_BOLD,
        fontSize=24,
        leading=28,
        textColor=colors.HexColor("#0f172a"),
    )
    sub_p = ParagraphStyle(
        "PresSub",
        parent=styles["Normal"],
        fontName=_FONT_BOLD,
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#059669"),
    )
    body_p = ParagraphStyle(
        "PresBody",
        parent=styles["Normal"],
        fontName=_FONT_NORMAL,
        fontSize=12,
        leading=17,
        textColor=colors.HexColor("#334155"),
    )
    quote_p = ParagraphStyle(
        "PresQuote",
        parent=styles["Normal"],
        fontName=_FONT_BOLD,
        fontSize=18,
        leading=24,
        textColor=colors.HexColor("#064e3b"),
    )
    badge_p = ParagraphStyle(
        "PresBadge",
        parent=styles["Normal"],
        fontName=_FONT_BOLD,
        fontSize=11,
        leading=14,
        textColor=colors.HexColor("#2563eb"),
    )

    title = notes.get("title") or notes.get("topic") or "Презентация"
    subject = notes.get("subject", "Общее")
    slides = notes.get("slides")

    if not slides or not isinstance(slides, list):
        deck = build_domain_adaptive_deck_offline(title, subject=subject)
        slides = deck.get("slides", [])

    story = []

    for idx, s in enumerate(slides):
        stype = s.get("slide_type") or s.get("type") or "content"

        if stype == "cover":
            story.append(Spacer(1, 40))
            story.append(Paragraph(f"ПРЕДМЕТ: {subject.upper()}", sub_p))
            story.append(Spacer(1, 15))
            story.append(Paragraph(s.get("title") or title, title_p))
            story.append(Spacer(1, 15))
            story.append(
                Paragraph(
                    s.get("subtitle") or "Учебный доклад и систематизация знаний · Knowly AI",
                    body_p,
                )
            )
        elif stype == "hero_quote":
            story.append(Paragraph(s.get("badge", "КЛЮЧЕВОЙ ТЕЗИС").upper(), badge_p))
            story.append(Spacer(1, 20))
            story.append(Paragraph(s.get("quote") or s.get("title", ""), quote_p))
            if s.get("author"):
                story.append(Spacer(1, 15))
                story.append(Paragraph(f"— {s['author']}", sub_p))
        elif stype == "objectives":
            story.append(Paragraph(s.get("title", "Цели и задачи изучения"), title_p))
            story.append(Spacer(1, 15))
            c_data = s.get("cards", [])
            for c in c_data:
                if isinstance(c, (list, tuple)) and len(c) >= 2:
                    story.append(Paragraph(f"<b>{c[0]}</b>", sub_p))
                    story.append(Paragraph(str(c[1]), body_p))
                    story.append(Spacer(1, 8))
                elif isinstance(c, dict):
                    story.append(Paragraph(f"<b>{c.get('title', '•')}</b>", sub_p))
                    story.append(Paragraph(c.get("desc", ""), body_p))
                    story.append(Spacer(1, 8))
        elif stype == "table":
            t_headers = s.get("table_headers") or s.get("headers") or []
            t_rows = s.get("table_rows") or s.get("rows") or []
            story.append(Paragraph(s.get("title", "Сравнительный анализ"), title_p))
            story.append(Spacer(1, 15))
            if t_headers and t_rows:
                t_data = [t_headers] + t_rows
                p_table_data = [[Paragraph(str(c), body_p) for c in row] for row in t_data]
                col_w = 740 / max(1, len(t_headers))
                t = Table(p_table_data, colWidths=[col_w] * len(t_headers))
                t.setStyle(
                    TableStyle(
                        [
                            (
                                "BACKGROUND",
                                (0, 0),
                                (-1, 0),
                                colors.HexColor("#059669"),
                            ),
                            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                            (
                                "GRID",
                                (0, 0),
                                (-1, -1),
                                0.5,
                                colors.HexColor("#cbd5e1"),
                            ),
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("TOPPADDING", (0, 0), (-1, -1), 6),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                        ]
                    )
                )
                story.append(t)
        elif stype in ("timeline", "process"):
            story.append(Paragraph(s.get("title", "Пошаговый процесс и этапы"), title_p))
            story.append(Spacer(1, 15))
            for st in s.get("steps", []):
                story.append(
                    Paragraph(f"<b>[{st.get('step', '•')}] {st.get('title', '')}</b>", sub_p)
                )
                story.append(Paragraph(st.get("desc", ""), body_p))
                story.append(Spacer(1, 10))
        elif stype in ("metrics", "kpi"):
            story.append(Paragraph(s.get("title", "Ключевые показатели и метрики"), title_p))
            story.append(Spacer(1, 15))
            for m in s.get("metrics", []):
                story.append(
                    Paragraph(f"<b>{m.get('val', '—')}</b>  —  {m.get('label', '')}", quote_p)
                )
                story.append(Paragraph(m.get("desc", ""), body_p))
                story.append(Spacer(1, 10))
        elif stype == "qa":
            story.append(Paragraph(s.get("title", "Вопросы для аудитории и самопроверки"), title_p))
            story.append(Spacer(1, 15))
            for q in s.get("questions", []):
                story.append(Paragraph(f"❓ <b>{q.get('q', '')}</b>", sub_p))
                story.append(Paragraph(f"💡 {q.get('a', '')}", body_p))
                story.append(Spacer(1, 10))
        elif stype in ("conclusions", "summary"):
            story.append(Paragraph(s.get("title", "Ключевые выводы и итоги"), title_p))
            story.append(Spacer(1, 15))
            t_items = s.get("takeaways") or s.get("points") or []
            for t_item in t_items:
                if isinstance(t_item, (list, tuple)) and len(t_item) >= 2:
                    story.append(Paragraph(f"<b>{t_item[0]}</b>", sub_p))
                    story.append(Paragraph(str(t_item[1]), body_p))
                    story.append(Spacer(1, 8))
                elif isinstance(t_item, dict):
                    story.append(Paragraph(f"<b>{t_item.get('title', '•')}</b>", sub_p))
                    story.append(Paragraph(t_item.get("desc", ""), body_p))
                    story.append(Spacer(1, 8))
                else:
                    story.append(Paragraph(f"• {t_item}", body_p))
                    story.append(Spacer(1, 8))
        elif stype in ("two_column_comparison", "comparison"):
            story.append(Paragraph(s.get("title", "Сравнительный анализ"), title_p))
            story.append(Spacer(1, 15))
            lcol = s.get("left_col") or s.get("left") or {}
            rcol = s.get("right_col") or s.get("right") or {}
            for col in (lcol, rcol):
                if col:
                    story.append(Paragraph(f"<b>{col.get('title', 'Аспект')}</b>", sub_p))
                    for pt in col.get("points", [])[:4]:
                        story.append(Paragraph(f"◆ {pt}", body_p))
                    story.append(Spacer(1, 10))
        elif stype == "video_resources":
            story.append(Paragraph(s.get("title", "Рекомендуемые видеоуроки и материалы"), title_p))
            story.append(Spacer(1, 15))
            for vid in (s.get("videos") or notes.get("videos") or [])[:4]:
                v_t = vid.get("title", "Видеоурок")
                v_u = vid.get("url", "")
                v_c = vid.get("channel", "YouTube")
                v_d = vid.get("duration") or vid.get("duration_text") or ""
                story.append(
                    Paragraph(
                        f'🎬 <a href="{v_u}"><b>{v_t}</b></a> ({v_c}{f", {v_d}" if v_d else ""})',
                        sub_p,
                    )
                )
                if v_u:
                    story.append(Paragraph(v_u, body_p))
                story.append(Spacer(1, 10))
        elif stype in (
            "split_image",
            "split_right",
            "full_bleed_hero",
            "hero_banner",
            "data_chart",
            "image",
            "infographic",
            "chart",
            "diagram",
        ):
            from PIL import Image as PILImage
            from reportlab.platypus import Image as PlatypusImage

            story.append(Paragraph(s.get("title", "Наглядная визуализация"), title_p))
            story.append(Spacer(1, 15))

            img_bytes = s.get("image_bytes")
            if not img_bytes and stype == "data_chart" and isinstance(s.get("chart_data"), dict):
                img_bytes = render_presentation_chart_png(
                    s["chart_data"], get_subject_palette(subject, theme=notes.get("theme"))
                )
            if not img_bytes:
                img_bytes = notes.get("web_image_bytes") or infographic_png
            pts = s.get("points") or []
            pts_flowables = []
            for p_text in pts:
                pts_flowables.append(Paragraph(f"• {p_text}", body_p))
                pts_flowables.append(Spacer(1, 6))

            if img_bytes:
                try:
                    pil_i = PILImage.open(io.BytesIO(img_bytes))
                    w_i, h_i = pil_i.size
                    max_w, max_h = 360, 260
                    scale = min(max_w / max(1, w_i), max_h / max(1, h_i))
                    target_w = max(10, int(w_i * scale))
                    target_h = max(10, int(h_i * scale))
                    p_img = PlatypusImage(io.BytesIO(img_bytes), width=target_w, height=target_h)
                    cols_row = (
                        [pts_flowables, p_img] if stype == "split_right" else [p_img, pts_flowables]
                    )
                    layout_table = Table([cols_row], colWidths=[370, 370])
                    layout_table.setStyle(
                        TableStyle(
                            [
                                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                                ("TOPPADDING", (0, 0), (-1, -1), 0),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                            ]
                        )
                    )
                    story.append(layout_table)
                except Exception:
                    story.extend(pts_flowables)
            else:
                story.extend(pts_flowables)
        else:
            story.append(Paragraph(s.get("title", title), title_p))
            story.append(Spacer(1, 15))
            for pt in s.get("points", []):
                story.append(Paragraph(f"• {pt}", body_p))
                story.append(Spacer(1, 6))

        if idx < len(slides) - 1:
            story.append(PageBreak())

    if notes.get("videos") and not any(
        (sl.get("slide_type") or sl.get("type")) == "video_resources" for sl in slides
    ):
        story.append(PageBreak())
        story.append(Paragraph("Рекомендуемые видеоуроки и материалы", title_p))
        story.append(Spacer(1, 15))
        for vid in notes["videos"][:4]:
            v_t = vid.get("title", "Видеоурок")
            v_u = vid.get("url", "")
            v_c = vid.get("channel", "YouTube")
            v_d = vid.get("duration") or vid.get("duration_text") or ""
            story.append(
                Paragraph(
                    f'🎬 <a href="{v_u}"><b>{v_t}</b></a> ({v_c}{f", {v_d}" if v_d else ""})',
                    sub_p,
                )
            )
            if v_u:
                story.append(Paragraph(v_u, body_p))
            story.append(Spacer(1, 10))

    doc.build(story, canvasmaker=NumberedCanvas)
    return buf.getvalue()
