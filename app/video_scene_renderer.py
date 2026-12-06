"""app/video_scene_renderer.py - Hybrid Playwright HTML/SVG/KaTeX, Matplotlib, Media & Pillow scene renderer."""

from __future__ import annotations

import base64
import html
import io
import logging
import math
import os
import textwrap
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from app import ffmpeg_engine
from app.ai_router import ai_router
from app.video_schema import VIDEO_PALETTES, VideoSceneSpec

_log = logging.getLogger("knowly.video_scene_renderer")

_ROLE_LABELS_RU: dict[str, str] = {
    "hook": "ФОКУС",
    "intro": "ВВЕДЕНИЕ",
    "explain": "РАЗБОР",
    "diagram": "СХЕМА",
    "chart": "ДАННЫЕ",
    "comparison": "СРАВНЕНИЕ",
    "story_shot": "СЦЕНА",
    "feature": "ВОЗМОЖНОСТЬ",
    "summary": "ИТОГ",
    "cta": "ДЕЙСТВИЕ",
}

_ROLE_LABELS_EN: dict[str, str] = {
    "hook": "HOOK",
    "intro": "OVERVIEW",
    "explain": "EXPLAINER",
    "diagram": "DIAGRAM",
    "chart": "DATA",
    "comparison": "COMPARE",
    "story_shot": "STORY",
    "feature": "FEATURE",
    "summary": "SUMMARY",
    "cta": "NEXT STEP",
}


def _hex_to_rgb(
    hex_color: str, default: tuple[int, int, int] = (30, 41, 59)
) -> tuple[int, int, int]:
    raw = str(hex_color or "").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(c * 2 for c in raw)
    if len(raw) != 6:
        return default
    try:
        return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))
    except ValueError:
        return default


def _build_chart_palette(palette: dict[str, str]) -> dict[str, Any]:
    return {
        "primary_hex": str(palette.get("primary") or "#38BDF8"),
        "accent_hex": str(palette.get("accent") or "#F59E0B"),
        "is_dark": str(palette.get("is_dark") or "true").lower() == "true",
    }


def _render_chart_png_bytes(scene: VideoSceneSpec, palette: dict[str, str]) -> bytes:
    chart = scene.chart_data
    if not chart or not chart.labels or not chart.values:
        return b""

    chart_pal = _build_chart_palette(palette)
    if chart.chart_type == "pie":
        try:
            import matplotlib

            matplotlib.use("Agg")
            import matplotlib.pyplot as plt

            from app.plot_style import apply_academic_style

            is_dark = chart_pal["is_dark"]
            p_hex = chart_pal["primary_hex"]
            a_hex = chart_pal["accent_hex"]
            apply_academic_style(p_hex, a_hex)

            fig, ax = plt.subplots(figsize=(7.2, 4.4), dpi=220)
            fig_bg = "#1E293B" if is_dark else "#FFFFFF"
            fg_txt = "#F8FAFC" if is_dark else "#0F172A"
            fig.patch.set_facecolor(fig_bg)
            ax.set_facecolor(fig_bg)

            labels = [str(x)[:18] for x in chart.labels[:6]]
            vals = [max(0.01, abs(float(v))) for v in chart.values[: len(labels)]]
            colors = [p_hex, a_hex, "#34D399", "#A78BFA", "#FB7185", "#60A5FA"][: len(vals)]
            ax.pie(
                vals,
                labels=labels,
                colors=colors,
                autopct="%1.0f%%",
                startangle=120,
                textprops={"color": fg_txt, "fontsize": 10, "fontweight": "bold"},
            )
            if chart.title:
                ax.set_title(chart.title[:70], color=fg_txt, fontsize=12, fontweight="bold", pad=12)
            plt.tight_layout()
            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=220, facecolor=fig_bg)
            plt.close(fig)
            return buf.getvalue()
        except Exception as exc:
            _log.debug("Pie chart render fell back to bar: %s", exc)

    from app.presentation_generator import render_presentation_chart_png

    return render_presentation_chart_png(
        {
            "chart_type": "line" if chart.chart_type == "line" else "bar",
            "title": chart.title or scene.title,
            "labels": list(chart.labels),
            "values": list(chart.values),
            "unit": chart.unit,
        },
        chart_pal,
    )


def _format_latex_block(formula_latex: str) -> str:
    raw = str(formula_latex or "").strip()
    if not raw:
        return ""
    clean = raw.strip("$").strip()
    if not clean:
        return ""
    return f"$${html.escape(clean)}$$"


def _wrap_svg_lines(text: str, max_chars: int = 20, max_lines: int = 2) -> list[str]:
    lines = textwrap.wrap(str(text or "").strip(), width=max_chars) or [""]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: max(1, max_chars - 1)] + "…"
    return lines


def _svg_text_block(
    x: float,
    y: float,
    text: str,
    *,
    fill: str,
    font_size: int = 22,
    max_chars: int = 20,
    anchor: str = "middle",
    weight: str = "700",
) -> str:
    lines = _wrap_svg_lines(text, max_chars=max_chars, max_lines=2)
    start_y = y - (len(lines) - 1) * (font_size * 0.62)
    parts: list[str] = []
    for idx, ln in enumerate(lines):
        ly = start_y + idx * (font_size * 1.24)
        parts.append(
            f'<text x="{x:.1f}" y="{ly:.1f}" fill="{fill}" font-size="{font_size}" '
            f'font-weight="{weight}" text-anchor="{anchor}" dominant-baseline="middle" '
            f'font-family="DejaVu Sans, Segoe UI, Arial, sans-serif">{html.escape(ln)}</text>'
        )
    return "".join(parts)


def _build_procedural_svg(
    diagram_type: str,
    nodes: list[str],
    palette: dict[str, str],
    *,
    is_vertical: bool = False,
    reveal_stage: int = 99,
) -> str:
    """Builds a responsive inline SVG diagram (flow, cycle, compare, timeline, metric_cards, axes)."""
    dtype = str(diagram_type or "flow").strip().lower()
    items = [str(x).strip() for x in nodes if str(x).strip()][:6]
    if not items:
        items = ["Этап 1", "Этап 2", "Этап 3"]

    vw, vh = (920, 740) if is_vertical else (1400, 460)
    primary = palette["primary"]
    accent = palette["accent"]
    text_col = palette["text"]
    muted = palette["muted"]
    surface = "#1E293B" if palette.get("is_dark") == "true" else "#FFFFFF"
    border = "#475569" if palette.get("is_dark") == "true" else "#CBD5E1"

    parts: list[str] = [
        f'<svg viewBox="0 0 {vw} {vh}" width="100%" height="100%" '
        f'xmlns="http://www.w3.org/2000/svg" role="img">'
    ]

    if dtype == "compare":
        left_items = items[0::2] or items[:1]
        right_items = items[1::2] or items[-1:]
        col_w = (vw - 140) / 2 if not is_vertical else (vw - 80)
        col_h = vh - 60 if not is_vertical else (vh - 120) / 2
        positions = [
            (30, 30, left_items, primary, "A"),
            (
                30 + col_w + 80 if not is_vertical else 30,
                30 if not is_vertical else 30 + col_h + 60,
                right_items,
                accent,
                "B",
            ),
        ]
        for idx, (cx, cy, c_items, col_accent, badge) in enumerate(positions):
            opacity = "1" if idx < reveal_stage else "0.18"
            parts.append(
                f'<g opacity="{opacity}">'
                f'<rect x="{cx:.1f}" y="{cy:.1f}" width="{col_w:.1f}" height="{col_h:.1f}" rx="24" '
                f'fill="{surface}" stroke="{col_accent}" stroke-width="3"/>'
                f'<rect x="{cx + 22:.1f}" y="{cy + 20:.1f}" width="48" height="34" rx="10" fill="{col_accent}"/>'
                f'<text x="{cx + 46:.1f}" y="{cy + 38:.1f}" fill="#0B1120" font-size="20" font-weight="800" '
                f'text-anchor="middle" dominant-baseline="middle" font-family="DejaVu Sans, Arial">{badge}</text>'
            )
            step_y = cy + 92
            gap = max(58, (col_h - 110) / max(1, len(c_items)))
            for sub in c_items[:4]:
                parts.append(
                    _svg_text_block(
                        cx + 32,
                        step_y,
                        f"• {sub}",
                        fill=text_col,
                        font_size=24,
                        max_chars=28 if not is_vertical else 34,
                        anchor="start",
                        weight="600",
                    )
                )
                step_y += gap
            parts.append("</g>")

        vx, vy = vw / 2, vh / 2
        parts.append(
            f'<circle cx="{vx:.1f}" cy="{vy:.1f}" r="32" fill="{accent}"/>'
            f'<text x="{vx:.1f}" y="{vy + 1:.1f}" fill="#0B1120" font-size="22" font-weight="900" '
            f'text-anchor="middle" dominant-baseline="middle" font-family="DejaVu Sans, Arial">VS</text>'
        )

    elif dtype == "cycle":
        cx, cy = vw / 2, vh / 2
        radius = min(vw, vh) * 0.34
        parts.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{radius:.1f}" fill="none" '
            f'stroke="{primary}" stroke-width="4" stroke-dasharray="10 8" opacity="0.55"/>'
        )
        node_w = 240 if not is_vertical else 220
        node_h = 84
        count = len(items)
        for idx, label in enumerate(items):
            angle = -math.pi / 2 + (2 * math.pi * idx / count)
            nx = cx + radius * math.cos(angle)
            ny = cy + radius * math.sin(angle)
            opacity = "1" if idx < reveal_stage else "0.18"
            stroke_c = accent if idx == min(reveal_stage, count) - 1 else primary
            parts.append(
                f'<g opacity="{opacity}">'
                f'<rect x="{nx - node_w / 2:.1f}" y="{ny - node_h / 2:.1f}" width="{node_w}" height="{node_h}" '
                f'rx="18" fill="{surface}" stroke="{stroke_c}" stroke-width="3"/>'
                f"{_svg_text_block(nx, ny, label, fill=text_col, font_size=20, max_chars=18)}"
                "</g>"
            )

    elif dtype == "timeline":
        y_mid = vh * 0.50
        parts.append(
            f'<line x1="70" y1="{y_mid:.1f}" x2="{vw - 70}" y2="{y_mid:.1f}" '
            f'stroke="{primary}" stroke-width="5" stroke-linecap="round" opacity="0.65"/>'
        )
        n = len(items)
        span = (vw - 220) / max(1, n - 1)
        box_w = min(250, (vw - 100) / max(1, n) - 18)
        for idx, label in enumerate(items):
            px = vw / 2 if n == 1 else 110 + idx * span
            above = idx % 2 == 0
            box_y = y_mid - 155 if above else y_mid + 55
            opacity = "1" if idx < reveal_stage else "0.18"
            col = accent if idx % 2 else primary
            parts.append(
                f'<g opacity="{opacity}">'
                f'<line x1="{px:.1f}" y1="{y_mid:.1f}" x2="{px:.1f}" '
                f'y2="{box_y + 100 if above else box_y:.1f}" stroke="{col}" stroke-width="3"/>'
                f'<circle cx="{px:.1f}" cy="{y_mid:.1f}" r="14" fill="{col}" stroke="{surface}" stroke-width="4"/>'
                f'<rect x="{px - box_w / 2:.1f}" y="{box_y:.1f}" width="{box_w:.1f}" height="100" rx="16" '
                f'fill="{surface}" stroke="{border}" stroke-width="2"/>'
                f"{_svg_text_block(px, box_y + 50, label, fill=text_col, font_size=19, max_chars=18)}"
                "</g>"
            )

    elif dtype == "metric_cards":
        n = len(items)
        cols = 2 if (is_vertical or n == 4) else min(3, n)
        rows = math.ceil(n / cols)
        gap = 28
        cw = (vw - 60 - gap * (cols - 1)) / cols
        ch = (vh - 60 - gap * (rows - 1)) / rows
        for idx, raw_item in enumerate(items):
            r_idx, c_idx = divmod(idx, cols)
            bx = 30 + c_idx * (cw + gap)
            by = 30 + r_idx * (ch + gap)
            opacity = "1" if idx < reveal_stage else "0.18"
            parts_split = re_split_metric(raw_item)
            val_txt, desc_txt = parts_split
            col = accent if idx % 2 else primary
            parts.append(
                f'<g opacity="{opacity}">'
                f'<rect x="{bx:.1f}" y="{by:.1f}" width="{cw:.1f}" height="{ch:.1f}" rx="22" '
                f'fill="{surface}" stroke="{col}" stroke-width="3"/>'
                f"{_svg_text_block(bx + cw / 2, by + ch * 0.38, val_txt, fill=col, font_size=34, max_chars=16, weight='800')}"
                f"{_svg_text_block(bx + cw / 2, by + ch * 0.72, desc_txt, fill=muted, font_size=20, max_chars=24, weight='500')}"
                "</g>"
            )

    elif dtype == "axes":
        pad_l, pad_r, pad_t, pad_b = 110, 60, 45, 70
        x0, y0 = pad_l, vh - pad_b
        x1, y1 = vw - pad_r, pad_t
        for step in range(1, 5):
            gy = y0 - (y0 - y1) * (step / 4.0)
            parts.append(
                f'<line x1="{x0}" y1="{gy:.1f}" x2="{x1}" y2="{gy:.1f}" '
                f'stroke="{border}" stroke-width="1.5" stroke-dasharray="6 6" opacity="0.5"/>'
            )
        parts.append(
            f'<line x1="{x0}" y1="{y0}" x2="{x1}" y2="{y0}" stroke="{text_col}" stroke-width="3"/>'
            f'<line x1="{x0}" y1="{y0}" x2="{x0}" y2="{y1}" stroke="{text_col}" stroke-width="3"/>'
        )
        pts: list[tuple[float, float]] = []
        n = max(3, len(items))
        for i in range(n):
            px = x0 + (x1 - x0 - 40) * ((i + 0.5) / n)
            norm_y = 0.22 + 0.62 * (0.5 - 0.45 * math.cos(i * 1.15))
            py = y0 - (y0 - y1 - 30) * norm_y
            pts.append((px, py))
        path_d = " ".join(
            f"{'M' if idx == 0 else 'L'} {px:.1f} {py:.1f}" for idx, (px, py) in enumerate(pts)
        )
        parts.append(
            f'<path d="{path_d}" fill="none" stroke="{primary}" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>'
        )
        for idx, ((px, py), label) in enumerate(zip(pts, items, strict=False)):
            opacity = "1" if idx < reveal_stage else "0.18"
            parts.append(
                f'<g opacity="{opacity}">'
                f'<circle cx="{px:.1f}" cy="{py:.1f}" r="12" fill="{accent}" stroke="{surface}" stroke-width="4"/>'
                f"{_svg_text_block(px, py - 34, label, fill=text_col, font_size=20, max_chars=16)}"
                "</g>"
            )

    else:  # "flow" default
        n = len(items)
        if is_vertical:
            gap = 38
            bh = min(115, (vh - 60 - gap * max(0, n - 1)) / max(1, n))
            bw = vw - 120
            start_y = (vh - (n * bh + max(0, n - 1) * gap)) / 2
            for idx, label in enumerate(items):
                bx = 60
                by = start_y + idx * (bh + gap)
                opacity = "1" if idx < reveal_stage else "0.18"
                stroke_c = accent if idx == min(reveal_stage, n) - 1 else primary
                parts.append(
                    f'<g opacity="{opacity}">'
                    f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="20" '
                    f'fill="{surface}" stroke="{stroke_c}" stroke-width="3"/>'
                    f'<circle cx="{bx + 44:.1f}" cy="{by + bh / 2:.1f}" r="22" fill="{stroke_c}"/>'
                    f'<text x="{bx + 44:.1f}" y="{by + bh / 2 + 1:.1f}" fill="#0B1120" font-size="22" '
                    f'font-weight="800" text-anchor="middle" dominant-baseline="middle" font-family="DejaVu Sans">{idx + 1}</text>'
                    f"{_svg_text_block(bx + 88, by + bh / 2, label, fill=text_col, font_size=24, max_chars=28, anchor='start')}"
                    "</g>"
                )
                if idx < n - 1:
                    ay1, ay2 = by + bh + 4, by + bh + gap - 6
                    cx_a = bx + bw / 2
                    parts.append(
                        f'<line x1="{cx_a:.1f}" y1="{ay1:.1f}" x2="{cx_a:.1f}" y2="{ay2:.1f}" '
                        f'stroke="{muted}" stroke-width="4" stroke-linecap="round"/>'
                    )
        else:
            gap = 42
            bw = min(290, (vw - 60 - gap * max(0, n - 1)) / max(1, n))
            bh = 190
            total_w = n * bw + max(0, n - 1) * gap
            start_x = (vw - total_w) / 2
            by = (vh - bh) / 2
            for idx, label in enumerate(items):
                bx = start_x + idx * (bw + gap)
                opacity = "1" if idx < reveal_stage else "0.18"
                stroke_c = accent if idx == min(reveal_stage, n) - 1 else primary
                parts.append(
                    f'<g opacity="{opacity}">'
                    f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="22" '
                    f'fill="{surface}" stroke="{stroke_c}" stroke-width="3"/>'
                    f'<circle cx="{bx + bw / 2:.1f}" cy="{by + 42:.1f}" r="21" fill="{stroke_c}"/>'
                    f'<text x="{bx + bw / 2:.1f}" y="{by + 43:.1f}" fill="#0B1120" font-size="20" '
                    f'font-weight="800" text-anchor="middle" dominant-baseline="middle" font-family="DejaVu Sans">{idx + 1}</text>'
                    f"{_svg_text_block(bx + bw / 2, by + 122, label, fill=text_col, font_size=21, max_chars=16)}"
                    "</g>"
                )
                if idx < n - 1:
                    ax1, ax2 = bx + bw + 6, bx + bw + gap - 6
                    cy_a = by + bh / 2
                    parts.append(
                        f'<line x1="{ax1:.1f}" y1="{cy_a:.1f}" x2="{ax2 - 8:.1f}" y2="{cy_a:.1f}" '
                        f'stroke="{muted}" stroke-width="4" stroke-linecap="round"/>'
                        f'<polygon points="{ax2:.1f},{cy_a:.1f} {ax2 - 12:.1f},{cy_a - 8:.1f} {ax2 - 12:.1f},{cy_a + 8:.1f}" fill="{muted}"/>'
                    )

    parts.append("</svg>")
    return "".join(parts)


def re_split_metric(text: str) -> tuple[str, str]:
    raw = str(text or "").strip()
    for sep in (":", "—", "-", "|"):
        if sep in raw:
            left, right = raw.split(sep, 1)
            if left.strip() and right.strip():
                return left.strip(), right.strip()
    tokens = raw.split(None, 1)
    if len(tokens) == 2:
        return tokens[0], tokens[1]
    return raw, "параметр"


def build_scene_html(
    scene: VideoSceneSpec,
    palette: dict[str, str],
    *,
    width: int,
    height: int,
    scene_index: int,
    total_scenes: int,
    reveal_stage: int = 99,
    image_data_uri: str = "",
    image_caption: str = "",
    chart_data_uri: str = "",
    language: str = "ru",
) -> str:
    """Builds a responsive HTML5/SVG/KaTeX frame tuned for 16:9 or 9:16 with subtitle safe-zones."""
    is_vertical = int(height) > int(width)
    scale = width / (1080.0 if is_vertical else 1920.0)
    safe_bottom = int(height * (0.22 if is_vertical else 0.165))
    pad_lr = int(round((64 if is_vertical else 96) * scale))
    pad_top = int(round((54 if is_vertical else 52) * scale))

    role_map = _ROLE_LABELS_EN if str(language).startswith("en") else _ROLE_LABELS_RU
    badge_txt = str(scene.accent_badge or role_map.get(scene.role, "KNOWLY")).strip().upper()
    title_txt = str(scene.title or "").strip() or "Ключевая идея"
    progress_pct = max(5, min(100, round(((scene_index + 1) / max(1, total_scenes)) * 100)))

    points = [str(p).strip() for p in scene.on_screen_points if str(p).strip()][:5]
    points_html_items: list[str] = []
    for idx, pt in enumerate(points):
        active_cls = "card-item active" if idx < reveal_stage else "card-item dim"
        points_html_items.append(
            f'<div class="{active_cls}">'
            f'<span class="dot">{idx + 1}</span>'
            f'<span class="pt-text">{html.escape(pt)}</span>'
            "</div>"
        )
    points_block = (
        f'<div class="cards-stack">{"".join(points_html_items)}</div>' if points_html_items else ""
    )

    formula_html = ""
    if str(scene.formula_latex or "").strip():
        formula_html = f'<div class="formula-box"><div class="math-expr">{_format_latex_block(scene.formula_latex)}</div></div>'

    main_content = ""
    mode = str(scene.visual_mode or "motion_slide")
    if mode == "motion_svg":
        svg_markup = _build_procedural_svg(
            scene.svg_diagram_type or "flow",
            scene.svg_nodes or points or [title_txt],
            palette,
            is_vertical=is_vertical,
            reveal_stage=reveal_stage,
        )
        main_content = f'<div class="svg-stage">{svg_markup}</div>{formula_html}'
    elif mode == "data_chart" and chart_data_uri:
        main_content = (
            f'<div class="media-grid {"vertical" if is_vertical else "horizontal"}">'
            f'<div class="media-frame"><img src="{chart_data_uri}" alt="Chart" /></div>'
            f"{points_block or formula_html}"
            "</div>"
        )
    elif image_data_uri:
        caption_html = (
            f'<div class="media-caption">{html.escape(image_caption[:100])}</div>'
            if image_caption
            else ""
        )
        if points_block or formula_html:
            main_content = (
                f'<div class="media-grid {"vertical" if is_vertical else "horizontal"}">'
                f'<div class="media-frame"><img src="{image_data_uri}" alt="Visual" />{caption_html}</div>'
                f'<div class="side-col">{points_block}{formula_html}</div>'
                "</div>"
            )
        else:
            main_content = (
                f'<div class="media-frame full">'
                f'<img src="{image_data_uri}" alt="Visual" />{caption_html}</div>'
            )
    else:
        main_content = f'<div class="slide-body">{points_block}{formula_html}</div>'

    title_px = int(round((54 if is_vertical else 58) * scale))
    pt_px = int(round((29 if is_vertical else 27) * scale))
    badge_px = int(round(20 * scale))

    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: {width}px;
    height: {height}px;
    overflow: hidden;
    background: {palette["bg"]};
    background-image: {palette["bg_grad"]};
    color: {palette["text"]};
    font-family: "DejaVu Sans", "Segoe UI", Arial, sans-serif;
  }}
  .canvas {{
    position: relative;
    width: 100%;
    height: 100%;
    padding: {pad_top}px {pad_lr}px {safe_bottom}px {pad_lr}px;
    display: flex;
    flex-direction: column;
    gap: {int(round(24 * scale))}px;
  }}
  .top-bar {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
  }}
  .badge {{
    display: inline-flex;
    align-items: center;
    padding: {int(round(8 * scale))}px {int(round(18 * scale))}px;
    border-radius: 999px;
    background: {palette["surface"]};
    border: 2px solid {palette["primary"]};
    color: {palette["primary"]};
    font-size: {badge_px}px;
    font-weight: 800;
    letter-spacing: 0.08em;
  }}
  .counter {{
    font-size: {badge_px}px;
    font-weight: 700;
    color: {palette["muted"]};
  }}
  .progress-track {{
    width: 100%;
    height: {max(4, int(round(6 * scale)))}px;
    border-radius: 999px;
    background: {palette["border"]};
    overflow: hidden;
  }}
  .progress-fill {{
    width: {progress_pct}%;
    height: 100%;
    background: linear-gradient(90deg, {palette["primary"]}, {palette["accent"]});
  }}
  .headline {{
    font-size: {title_px}px;
    line-height: 1.15;
    font-weight: 800;
    color: {palette["text"]};
    letter-spacing: -0.015em;
  }}
  .main-stage {{
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: {int(round(20 * scale))}px;
  }}
  .slide-body, .side-col {{
    display: flex;
    flex-direction: column;
    gap: {int(round(18 * scale))}px;
  }}
  .cards-stack {{
    display: flex;
    flex-direction: column;
    gap: {int(round(14 * scale))}px;
  }}
  .card-item {{
    display: flex;
    align-items: center;
    gap: {int(round(18 * scale))}px;
    padding: {int(round(18 * scale))}px {int(round(24 * scale))}px;
    border-radius: {int(round(18 * scale))}px;
    background: {palette["surface"]};
    border: 1.5px solid {palette["border"]};
    font-size: {pt_px}px;
    line-height: 1.32;
    font-weight: 600;
  }}
  .card-item.dim {{
    opacity: 0.16;
  }}
  .dot {{
    flex-shrink: 0;
    width: {int(round(40 * scale))}px;
    height: {int(round(40 * scale))}px;
    border-radius: 999px;
    background: {palette["primary"]};
    color: #0B1120;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    font-weight: 800;
    font-size: {int(round(22 * scale))}px;
  }}
  .formula-box {{
    padding: {int(round(20 * scale))}px {int(round(28 * scale))}px;
    border-radius: {int(round(20 * scale))}px;
    background: {palette["surface_alt"]};
    border: 2px solid {palette["accent"]};
    text-align: center;
    font-size: {int(round(36 * scale))}px;
    font-weight: 700;
    color: {palette["text"]};
  }}
  .svg-stage {{
    flex: 1;
    min-height: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    background: {palette["surface_alt"]};
    border: 1.5px solid {palette["border"]};
    border-radius: {int(round(24 * scale))}px;
    padding: {int(round(16 * scale))}px;
  }}
  .media-grid {{
    flex: 1;
    min-height: 0;
    display: grid;
    gap: {int(round(24 * scale))}px;
    align-items: center;
  }}
  .media-grid.horizontal {{
    grid-template-columns: 1.15fr 0.85fr;
  }}
  .media-grid.vertical {{
    grid-template-rows: 1.05fr auto;
  }}
  .media-frame {{
    position: relative;
    width: 100%;
    height: 100%;
    max-height: {int(height * (0.42 if is_vertical else 0.56))}px;
    border-radius: {int(round(22 * scale))}px;
    overflow: hidden;
    background: {palette["surface_alt"]};
    border: 2px solid {palette["border"]};
    display: flex;
    align-items: center;
    justify-content: center;
  }}
  .media-frame.full {{
    max-height: {int(height * 0.58)}px;
  }}
  .media-frame img {{
    width: 100%;
    height: 100%;
    object-fit: contain;
  }}
  .media-caption {{
    position: absolute;
    left: 14px;
    bottom: 12px;
    padding: 6px 12px;
    border-radius: 10px;
    background: rgba(15, 23, 42, 0.78);
    color: #F8FAFC;
    font-size: {int(round(16 * scale))}px;
  }}
</style>
</head>
<body>
  <div class="canvas">
    <div class="top-bar">
      <div class="badge">{html.escape(badge_txt)}</div>
      <div class="counter">{scene_index + 1:02d} / {max(1, total_scenes):02d}</div>
    </div>
    <div class="progress-track"><div class="progress-fill"></div></div>
    <h1 class="headline">{html.escape(title_txt)}</h1>
    <div class="main-stage">
      {main_content}
    </div>
  </div>
</body>
</html>"""


def _resolve_cyrillic_font(
    size: int, *, bold: bool = False
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates: list[str] = []
    try:
        import matplotlib.font_manager as fm

        candidates.append(fm.findfont("DejaVu Sans", fallback_to_default=True))
    except Exception:
        pass
    if bold:
        candidates.extend(
            [
                r"C:\Windows\Fonts\segoeuib.ttf",
                r"C:\Windows\Fonts\arialbd.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            ]
        )
    candidates.extend(
        [
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    )
    for path in candidates:
        if path and Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=max(12, int(size)))
            except Exception:
                continue
    return ImageFont.load_default()


def render_scene_pillow_png(
    scene: VideoSceneSpec,
    palette: dict[str, str],
    *,
    width: int,
    height: int,
    scene_index: int,
    total_scenes: int,
    reveal_stage: int = 99,
    embedded_image_bytes: bytes | None = None,
) -> bytes:
    """Deterministic Pillow fallback renderer with Cyrillic fonts and high-contrast cards."""
    is_vertical = int(height) > int(width)
    scale = width / (1080.0 if is_vertical else 1920.0)
    bg_rgb = _hex_to_rgb(palette["bg"], (11, 17, 32))
    primary_rgb = _hex_to_rgb(palette["primary"], (56, 189, 248))
    accent_rgb = _hex_to_rgb(palette["accent"], (245, 158, 11))
    text_rgb = _hex_to_rgb(palette["text"], (248, 250, 252))
    muted_rgb = _hex_to_rgb(palette["muted"], (203, 213, 225))
    card_rgb = (30, 41, 59) if palette.get("is_dark") == "true" else (255, 255, 255)

    im = Image.new("RGB", (width, height), bg_rgb)
    draw = ImageDraw.Draw(im)

    pad_x = int(round((64 if is_vertical else 96) * scale))
    pad_y = int(round(54 * scale))

    font_badge = _resolve_cyrillic_font(int(round(22 * scale)), bold=True)
    font_title = _resolve_cyrillic_font(int(round((50 if is_vertical else 54) * scale)), bold=True)
    font_body = _resolve_cyrillic_font(int(round((28 if is_vertical else 26) * scale)))

    badge = str(scene.accent_badge or scene.role).upper()[:24]
    draw.rounded_rectangle(
        [pad_x, pad_y, pad_x + int(round(260 * scale)), pad_y + int(round(44 * scale))],
        radius=18,
        fill=card_rgb,
        outline=primary_rgb,
        width=2,
    )
    draw.text((pad_x + 18, pad_y + 10), badge, fill=primary_rgb, font=font_badge)
    draw.text(
        (width - pad_x - int(round(110 * scale)), pad_y + 10),
        f"{scene_index + 1:02d}/{max(1, total_scenes):02d}",
        fill=muted_rgb,
        font=font_badge,
    )

    y = pad_y + int(round(78 * scale))
    for ln in textwrap.wrap(scene.title or "Ключевая идея", width=28 if is_vertical else 42)[:3]:
        draw.text((pad_x, y), ln, fill=text_rgb, font=font_title)
        y += int(round(62 * scale))
    y += int(round(20 * scale))

    if embedded_image_bytes:
        try:
            with Image.open(io.BytesIO(embedded_image_bytes)) as src:
                emb = src.convert("RGB")
                max_w = width - 2 * pad_x
                max_h = int(height * 0.36)
                emb.thumbnail((max_w, max_h))
                ex = (width - emb.width) // 2
                im.paste(emb, (ex, y))
                y += emb.height + int(round(24 * scale))
        except Exception:
            pass

    items = list(scene.on_screen_points or scene.svg_nodes or [])[:4]
    card_h = int(round(78 * scale))
    for idx, item in enumerate(items):
        if idx >= reveal_stage:
            continue
        if y + card_h > height - int(height * 0.22):
            break
        draw.rounded_rectangle(
            [pad_x, y, width - pad_x, y + card_h],
            radius=18,
            fill=card_rgb,
            outline=accent_rgb if idx == 0 else primary_rgb,
            width=2,
        )
        short = (item[:52] + "…") if len(item) > 52 else item
        draw.text(
            (pad_x + 24, y + int(round(22 * scale))),
            f"{idx + 1}. {short}",
            fill=text_rgb,
            font=font_body,
        )
        y += card_h + int(round(16 * scale))

    if scene.formula_latex and y + card_h < height - int(height * 0.16):
        draw.rounded_rectangle(
            [pad_x, y, width - pad_x, y + card_h],
            radius=18,
            fill=card_rgb,
            outline=accent_rgb,
            width=2,
        )
        draw.text(
            (pad_x + 24, y + int(round(22 * scale))),
            scene.formula_latex.strip("$")[:60],
            fill=text_rgb,
            font=font_body,
        )

    out = io.BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()


class PlaywrightSceneRenderer:
    """Reusable headless browser context for crisp HTML5/SVG/KaTeX video scene frames."""

    def __init__(self) -> None:
        self.available: bool = False
        self._pw: Any = None
        self._browser: Any = None
        self._page: Any = None
        self._katex_css: str = ""
        self._katex_scripts: list[str] = []

    async def __aenter__(self) -> PlaywrightSceneRenderer:
        if os.getenv("KNOWLY_DISABLE_PLAYWRIGHT_VIDEO") == "1":
            self.available = False
            return self
        try:
            from playwright.async_api import async_playwright

            from app.html_pdf_renderer import _KATEX_DIR, _get_inlined_katex_css

            self._pw = await async_playwright().start()
            for channel in ("msedge", "chrome", None):
                try:
                    self._browser = await self._pw.chromium.launch(channel=channel, headless=True)
                    break
                except Exception:
                    continue
            if not self._browser:
                await self._pw.stop()
                self._pw = None
                self.available = False
                return self

            self._page = await self._browser.new_page(viewport={"width": 1280, "height": 720})
            self._katex_css = _get_inlined_katex_css()
            for rel in (
                os.path.join(_KATEX_DIR, "katex.min.js"),
                os.path.join(_KATEX_DIR, "contrib", "mhchem.min.js"),
                os.path.join(_KATEX_DIR, "contrib", "auto-render.min.js"),
            ):
                if os.path.isfile(rel):
                    self._katex_scripts.append(rel)
            self.available = True
        except Exception as exc:
            _log.warning("PlaywrightSceneRenderer unavailable, falling back to Pillow: %s", exc)
            await self.__aexit__(None, None, None)
            self.available = False
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        try:
            if self._page is not None:
                await self._page.close()
        except Exception:
            pass
        try:
            if self._browser is not None:
                await self._browser.close()
        except Exception:
            pass
        try:
            if self._pw is not None:
                await self._pw.stop()
        except Exception:
            pass
        self._page = None
        self._browser = None
        self._pw = None
        self.available = False

    async def render_html_png(
        self,
        html_text: str,
        *,
        width: int,
        height: int,
        has_math: bool = False,
    ) -> bytes:
        if not self.available or self._page is None:
            raise RuntimeError("PlaywrightSceneRenderer is not initialized")

        await self._page.set_viewport_size({"width": int(width), "height": int(height)})
        await self._page.set_content(html_text, wait_until="load")
        if has_math:
            if self._katex_css:
                await self._page.add_style_tag(content=self._katex_css)
            for script_path in self._katex_scripts:
                await self._page.add_script_tag(path=script_path)
            await self._page.evaluate(
                """() => {
                    if (typeof renderMathInElement === 'function') {
                        renderMathInElement(document.body, {
                            delimiters: [
                                {left: '$$', right: '$$', display: true},
                                {left: '$', right: '$', display: false}
                            ],
                            throwOnError: false
                        });
                    }
                }"""
            )
        await self._page.evaluate("() => document.fonts ? document.fonts.ready : true")
        return await self._page.screenshot(type="png")


def _png_to_data_uri(png_bytes: bytes) -> str:
    b64 = base64.b64encode(png_bytes).decode("ascii")
    return f"data:image/png;base64,{b64}"


async def _render_frame_png(
    scene: VideoSceneSpec,
    palette: dict[str, str],
    *,
    width: int,
    height: int,
    scene_index: int,
    total_scenes: int,
    reveal_stage: int,
    image_bytes: bytes | None = None,
    image_caption: str = "",
    chart_bytes: bytes | None = None,
    language: str = "ru",
    renderer: PlaywrightSceneRenderer | None = None,
) -> bytes:
    if renderer is not None and renderer.available:
        try:
            html_text = build_scene_html(
                scene,
                palette,
                width=width,
                height=height,
                scene_index=scene_index,
                total_scenes=total_scenes,
                reveal_stage=reveal_stage,
                image_data_uri=_png_to_data_uri(image_bytes) if image_bytes else "",
                image_caption=image_caption,
                chart_data_uri=_png_to_data_uri(chart_bytes) if chart_bytes else "",
                language=language,
            )
            return await renderer.render_html_png(
                html_text,
                width=width,
                height=height,
                has_math=bool(str(scene.formula_latex or "").strip()),
            )
        except Exception as exc:
            _log.warning("Playwright frame render failed, falling back to Pillow: %s", exc)

    return render_scene_pillow_png(
        scene,
        palette,
        width=width,
        height=height,
        scene_index=scene_index,
        total_scenes=total_scenes,
        reveal_stage=reveal_stage,
        embedded_image_bytes=chart_bytes or image_bytes,
    )


async def render_scene_clip(
    scene: VideoSceneSpec,
    output_clip_path: Path,
    *,
    work_dir: Path,
    duration_sec: float,
    width: int,
    height: int,
    fps: int,
    palette: dict[str, str] | None = None,
    scene_index: int = 0,
    total_scenes: int = 1,
    language: str = "ru",
    topic: str = "",
    renderer: PlaywrightSceneRenderer | None = None,
    used_hashes: set[str] | None = None,
    used_urls: set[str] | None = None,
    user_asset_images: list[tuple[str, bytes]] | None = None,
    ai_video_renderer: Callable[..., Awaitable[Path | None]] | None = None,
) -> dict[str, Any]:
    """Renders a single scene into an H.264 MP4 clip using the optimal hybrid strategy."""
    eff_palette = palette or VIDEO_PALETTES["dark_editorial"]
    work_dir.mkdir(parents=True, exist_ok=True)
    output_clip_path.parent.mkdir(parents=True, exist_ok=True)
    dur = max(0.6, float(duration_sec))
    offline = os.getenv("KNOWLY_OFFLINE") == "1"

    mode = str(scene.visual_mode or "motion_slide")
    attribution = ""
    source_url = ""
    embedded_image_bytes: bytes | None = None
    chart_bytes: bytes | None = None

    # 1. Optional AI Video hook (Phase 3 will plug Gemini Omni here)
    if mode == "ai_video":
        if ai_video_renderer is not None and not offline:
            try:
                ai_clip = await ai_video_renderer(
                    scene=scene,
                    duration_sec=dur,
                    width=width,
                    height=height,
                    fps=fps,
                    work_dir=work_dir,
                )
                if ai_clip and Path(ai_clip).is_file():
                    ffmpeg_engine.concat_video_clips(
                        [Path(ai_clip)],
                        output_clip_path,
                        width=width,
                        height=height,
                        fps=fps,
                    )
                    return {
                        "clip_path": str(output_clip_path),
                        "visual_mode_used": "ai_video",
                        "attribution": "Gemini Omni AI Video",
                        "source_url": "",
                    }
            except Exception as exc:
                _log.warning("ai_video fallback to ai_image for %s: %s", scene.scene_id, exc)
        mode = "ai_image"

    # 2. Data Chart mode (Matplotlib)
    if mode == "data_chart":
        chart_bytes = _render_chart_png_bytes(scene, eff_palette)
        if chart_bytes:
            frame_png = await _render_frame_png(
                scene,
                eff_palette,
                width=width,
                height=height,
                scene_index=scene_index,
                total_scenes=total_scenes,
                reveal_stage=99,
                chart_bytes=chart_bytes,
                language=language,
                renderer=renderer,
            )
            img_path = work_dir / f"{scene.scene_id}_chart.png"
            img_path.write_bytes(frame_png)
            ffmpeg_engine.render_image_motion_clip(
                img_path,
                output_clip_path,
                duration_sec=dur,
                width=width,
                height=height,
                fps=fps,
                motion="static",
            )
            return {
                "clip_path": str(output_clip_path),
                "visual_mode_used": "data_chart",
                "attribution": "",
                "source_url": "",
            }
        mode = "motion_slide"

    # 3. Verified Media search
    if mode == "verified_media":
        if not offline:
            try:
                from app.media_orchestrator import search_verified_images

                q = str(scene.visual_prompt or scene.title or topic).strip()
                assets = await search_verified_images(
                    [q, f"{topic} {scene.title}".strip()],
                    visual_kind="diagram" if scene.role == "diagram" else "photo",
                    language=language,
                    topic=topic,
                    caption=scene.title,
                    count=1,
                    enable_vision=True,
                    used_hashes=used_hashes,
                    used_urls=used_urls,
                )
                if assets and assets[0].png_bytes:
                    embedded_image_bytes = assets[0].png_bytes
                    attribution = assets[0].attribution or assets[0].source_name
                    source_url = assets[0].source_url or assets[0].url
            except Exception as exc:
                _log.warning("verified_media search skipped for %s: %s", scene.scene_id, exc)
        if not embedded_image_bytes:
            mode = "motion_slide"

    # 4. User uploaded assets
    if mode == "user_asset":
        if user_asset_images:
            lbl, raw_b = user_asset_images[scene_index % len(user_asset_images)]
            if raw_b:
                embedded_image_bytes = raw_b
                attribution = f"Материал пользователя: {lbl}"
        if not embedded_image_bytes:
            mode = "motion_slide"

    # 5. AI Image (Flux)
    if mode == "ai_image":
        if not offline:
            try:
                img_prompt = str(scene.visual_prompt or f"{topic}: {scene.title}").strip()
                raw_img = await ai_router.generate_image(img_prompt)
                if raw_img:
                    with Image.open(io.BytesIO(raw_img)) as test_im:
                        buf = io.BytesIO()
                        test_im.convert("RGB").save(buf, format="PNG")
                        embedded_image_bytes = buf.getvalue()
                        attribution = "AI Illustration (Flux)"
            except Exception as exc:
                _log.warning("ai_image fallback to motion_slide for %s: %s", scene.scene_id, exc)
        if not embedded_image_bytes:
            mode = "motion_slide"

    # If we obtained an image asset (verified_media / ai_image / user_asset):
    if embedded_image_bytes is not None:
        if (
            not scene.on_screen_points
            and not scene.formula_latex
            and mode in ("ai_image", "verified_media")
        ):
            img_path = work_dir / f"{scene.scene_id}_kenburns.png"
            img_path.write_bytes(embedded_image_bytes)
            ffmpeg_engine.render_image_motion_clip(
                img_path,
                output_clip_path,
                duration_sec=dur,
                width=width,
                height=height,
                fps=fps,
                motion=scene.camera_motion or "ken_burns_in",
            )
        else:
            composed = await _render_frame_png(
                scene,
                eff_palette,
                width=width,
                height=height,
                scene_index=scene_index,
                total_scenes=total_scenes,
                reveal_stage=99,
                image_bytes=embedded_image_bytes,
                image_caption=attribution,
                language=language,
                renderer=renderer,
            )
            img_path = work_dir / f"{scene.scene_id}_framed.png"
            img_path.write_bytes(composed)
            ffmpeg_engine.render_image_motion_clip(
                img_path,
                output_clip_path,
                duration_sec=dur,
                width=width,
                height=height,
                fps=fps,
                motion="ken_burns_in" if scene.camera_motion != "static" else "static",
            )
        return {
            "clip_path": str(output_clip_path),
            "visual_mode_used": mode,
            "attribution": attribution,
            "source_url": source_url,
        }

    # 6. Progressive Motion Slide / Motion SVG (deterministic Playwright + Pillow fallback)
    eff_mode = "motion_svg" if mode == "motion_svg" else "motion_slide"
    node_count = len(scene.svg_nodes if eff_mode == "motion_svg" else scene.on_screen_points)
    stages = min(4, max(1, node_count)) if (dur >= 2.2 and node_count >= 2) else 1

    effective_scene = scene.model_copy(update={"visual_mode": eff_mode})
    if stages == 1:
        frame_png = await _render_frame_png(
            effective_scene,
            eff_palette,
            width=width,
            height=height,
            scene_index=scene_index,
            total_scenes=total_scenes,
            reveal_stage=99,
            language=language,
            renderer=renderer,
        )
        img_path = work_dir / f"{scene.scene_id}_frame.png"
        img_path.write_bytes(frame_png)
        ffmpeg_engine.render_image_motion_clip(
            img_path,
            output_clip_path,
            duration_sec=dur,
            width=width,
            height=height,
            fps=fps,
            motion="static" if scene.formula_latex else (scene.camera_motion or "ken_burns_in"),
        )
    else:
        xfade_overlap = min(0.20, (dur / stages) * 0.25)
        stage_base = dur / stages
        stage_clips: list[Path] = []
        reveal_counts = [max(1, round((s + 1) * node_count / stages)) for s in range(stages)]
        reveal_counts[-1] = 99
        for s_idx, rev in enumerate(reveal_counts):
            frame_png = await _render_frame_png(
                effective_scene,
                eff_palette,
                width=width,
                height=height,
                scene_index=scene_index,
                total_scenes=total_scenes,
                reveal_stage=rev,
                language=language,
                renderer=renderer,
            )
            f_path = work_dir / f"{scene.scene_id}_st{s_idx}.png"
            c_path = work_dir / f"{scene.scene_id}_st{s_idx}.mp4"
            f_path.write_bytes(frame_png)
            st_dur = stage_base + (xfade_overlap if s_idx < stages - 1 else 0.0)
            ffmpeg_engine.render_image_motion_clip(
                f_path,
                c_path,
                duration_sec=st_dur,
                width=width,
                height=height,
                fps=fps,
                motion="static",
            )
            stage_clips.append(c_path)

        ffmpeg_engine.concat_video_clips(
            stage_clips,
            output_clip_path,
            crossfade_sec=xfade_overlap,
            width=width,
            height=height,
            fps=fps,
        )

    return {
        "clip_path": str(output_clip_path),
        "visual_mode_used": eff_mode,
        "attribution": "",
        "source_url": "",
    }
