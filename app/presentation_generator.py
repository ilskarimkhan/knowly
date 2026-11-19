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

import io
import re
from typing import Any

import pptx
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt


def get_subject_palette(subject: str, theme: str | None = None) -> dict[str, Any]:
    """Returns elegant academic color palette matching the discipline or explicit theme."""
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
    elif any(k in low for k in ("матем", "информ", "алгебр", "геометр", "програм")):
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
    badge = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE,
        Inches(0.9),
        Inches(0.4),
        Inches(2.8),
        Inches(0.38),
    )
    badge.fill.solid()
    badge.fill.fore_color.rgb = palette["badge_bg"]
    badge.line.color.rgb = palette["primary"]
    badge.line.width = Pt(1.0)

    p_badge = badge.text_frame.paragraphs[0]
    p_badge.text = f"ПРЕДМЕТ: {subject.upper()}"
    p_badge.font.name = "Segoe UI"
    p_badge.font.size = Pt(9.5)
    p_badge.font.bold = True
    p_badge.font.color.rgb = palette["primary_dark"]
    p_badge.alignment = PP_ALIGN.CENTER

    # Title box
    tx_box = slide.shapes.add_textbox(Inches(0.85), Inches(0.85), Inches(11.5), Inches(0.8))
    tf = tx_box.text_frame
    tf.word_wrap = True
    tf.margin_top = Inches(0)
    tf.margin_left = Inches(0)

    p_title = tf.paragraphs[0]
    p_title.text = clean_md(title)
    p_title.font.name = "Segoe UI"
    p_title.font.size = Pt(22)
    p_title.font.bold = True
    p_title.font.color.rgb = palette["title"]

    if subtitle:
        p_sub = tf.add_paragraph()
        p_sub.text = clean_md(subtitle)
        p_sub.font.name = "Segoe UI"
        p_sub.font.size = Pt(12)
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
    p_ft.font.size = Pt(9)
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
    p_badge.font.size = Pt(11)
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
    p_meta.text = "🎯 Цель доклада: углублённое понимание явлений, физический смысл формул и решение типовых задач."
    p_meta.font.name = "Segoe UI"
    p_meta.font.size = Pt(12)
    p_meta.font.bold = True
    p_meta.font.color.rgb = palette["primary_dark"]

    p_meta2 = meta_box.text_frame.add_paragraph()
    p_meta2.text = "Материал систематизирован образовательным помощником Knowly AI."
    p_meta2.font.name = "Segoe UI"
    p_meta2.font.size = Pt(10.5)
    p_meta2.font.color.rgb = palette["body"]
    p_meta2.space_before = Pt(4)


def add_objectives_slide(
    prs: pptx.Presentation,
    topic: str,
    subject: str,
    palette: dict[str, RGBColor],
) -> None:
    """Builds Slide 2: Objectives & Agenda."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_slide_header(
        slide,
        title="Цели и задачи изучения",
        subtitle=f"Ориентиры и ожидаемые результаты освоения темы «{clean_md(topic)}»",
        subject=subject,
        palette=palette,
    )

    cards_data = [
        (
            "1. Понятийный аппарат",
            "Освоение ключевых определений, терминологии и физической/биологической сущности изучаемых явлений.",
            "• Понимание базовых терминов\n• Связь с предыдущими темами\n• Научная картина мира",
        ),
        (
            "2. Математическая модель",
            "Анализ фундаментальных законов, математических зависимостей, графиков и размерностей величин в СИ.",
            "• Ключевые расчетные формулы\n• Графики функций и проекции\n• Единицы измерения в СИ",
        ),
        (
            "3. Практика и применение",
            "Развитие навыка применения знаний в решении расчетных задач и понимание практических технологий.",
            "• Алгоритмы решения задач\n• Типовые ошибки и их анализ\n• Примеры в технике и природе",
        ),
    ]

    card_width = Inches(3.64)
    card_height = Inches(4.7)
    start_x = Inches(0.9)
    gap_x = Inches(0.3)
    pos_y = Inches(2.05)

    for i, (c_title, c_desc, c_bullets) in enumerate(cards_data):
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
        p_h.font.size = Pt(16)
        p_h.font.bold = True
        p_h.font.color.rgb = palette["primary_dark"]

        p_d = tf.add_paragraph()
        p_d.text = c_desc
        p_d.font.name = "Segoe UI"
        p_d.font.size = Pt(11.5)
        p_d.font.color.rgb = palette["body"]
        p_d.space_before = Pt(8)

        # Bullets divider
        p_div = tf.add_paragraph()
        p_div.text = "──────────────"
        p_div.font.size = Pt(8)
        p_div.font.color.rgb = palette["muted"]
        p_div.space_before = Pt(10)

        p_b = tf.add_paragraph()
        p_b.text = c_bullets
        p_b.font.name = "Segoe UI"
        p_b.font.size = Pt(11)
        p_b.font.color.rgb = palette["body"]
        p_b.space_before = Pt(8)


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
    p_lh.font.size = Pt(16)
    p_lh.font.bold = True
    p_lh.font.color.rgb = palette["primary_dark"]

    lead_text = paragraphs[0] if paragraphs else "Ключевые теоретические основы темы."
    p_lt = tf_l.add_paragraph()
    p_lt.text = lead_text
    p_lt.font.name = "Segoe UI"
    p_lt.font.size = Pt(12)
    p_lt.font.color.rgb = palette["body"]
    p_lt.space_before = Pt(8)

    if len(paragraphs) > 1:
        p_ext = tf_l.add_paragraph()
        p_ext.text = truncate_words(paragraphs[1], 380)
        p_ext.font.name = "Segoe UI"
        p_ext.font.size = Pt(11)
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
    p_rh.font.size = Pt(16)
    p_rh.font.bold = True
    p_rh.font.color.rgb = palette["primary_dark"]

    checklist = [
        "Анализируйте физический/биологический контекст перед вычислениями.",
        "Всегда проверяйте соответствие размерностей системе единиц СИ.",
        "Сохраняйте знаки проекций при выборе координатной оси.",
        "Связывайте микромир (молекулы, заряды) с макроскопическими проявлениями.",
    ]

    for item in checklist:
        p_item = tf_r.add_paragraph()
        p_item.text = f"✓ {item}"
        p_item.font.name = "Segoe UI"
        p_item.font.size = Pt(11.5)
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

    if clean_formulas:
        add_slide_header(
            slide,
            title="Математический аппарат и законы",
            subtitle="Ключевые формулы, законы сохранения и единицы величин",
            subject=subject,
            palette=palette,
        )
        items = [
            (
                f"📐 Формула {i + 1}:  {form_str}",
                "Применяется для количественного расчета физических параметров и проверки размерностей СИ.",
            )
            for i, form_str in enumerate(clean_formulas)
        ]
    elif is_physics:
        add_slide_header(
            slide,
            title="Математический аппарат и законы",
            subtitle="Ключевые формулы, законы сохранения и единицы величин",
            subject=subject,
            palette=palette,
        )
        items = [
            (
                "📐 Формула 1:  v(t) = v_0 + at — уравнение скорости",
                "Связывает текущую скорость тела с ускорением и временем движения.",
            ),
            (
                "📐 Формула 2:  s(t) = v_0 t + at^2 / 2 — перемещение",
                "Определяет путь тела при прямолинейном равноускоренном движении.",
            ),
            (
                "📐 Формула 3:  v^2 - v_0^2 = 2as — связь пути и скорости",
                "Используется для расчёта движения без явного учёта времени.",
            ),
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
        items = []
        if cards:
            for idx, c in enumerate(cards[:3], start=1):
                q_text = clean_md(c.get("q", ""))
                a_text = clean_md(c.get("a", ""))
                items.append(
                    (
                        f"📌 Положение {idx}: {truncate_words(q_text, 75)}",
                        truncate_words(a_text, 180),
                    )
                )

        if not items and summary:
            clean_sum = clean_md(summary)
            paras = [p.strip() for p in clean_sum.split("\n\n") if p.strip()]
            for idx, p in enumerate(paras[:3], start=1):
                lines = p.split("\n")
                first_line = lines[0].lstrip("•-* 0123456789.")
                rest = " ".join(lines[1:]) if len(lines) > 1 else first_line
                items.append(
                    (
                        f"📌 Тезис {idx}: {truncate_words(first_line, 75)}",
                        truncate_words(rest, 180),
                    )
                )

        if not items:
            items = [
                (
                    "📌 Принцип 1: Историко-культурный контекст",
                    "Анализ причинно-следственных связей и эволюции изучаемых процессов.",
                ),
                (
                    "📌 Принцип 2: Системность и структура",
                    "Взаимосвязь ключевых факторов, институтов и понятий дисциплины.",
                ),
                (
                    "📌 Принцип 3: Критический анализ источников",
                    "Верификация фактологической базы и оценка различных научных интерпретаций.",
                ),
            ]

    card_height = Inches(4.7 / len(items) - 0.2)
    start_y = Inches(2.05)

    for i, (item_title, item_desc) in enumerate(items):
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

        tf = card.text_frame
        tf.word_wrap = True
        tf.margin_top = Inches(0.18)
        tf.margin_left = Inches(0.4)

        p_eq = tf.paragraphs[0]
        p_eq.text = item_title
        p_eq.font.name = "Segoe UI"
        p_eq.font.size = Pt(15)
        p_eq.font.bold = True
        p_eq.font.color.rgb = palette["primary_dark"]

        p_desc = tf.add_paragraph()
        p_desc.text = item_desc
        p_desc.font.name = "Segoe UI"
        p_desc.font.size = Pt(11)
        p_desc.font.color.rgb = palette["muted"]
        p_desc.space_before = Pt(4)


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

    points = [
        "Точные выноски указывают на анатомические и конструктивные элементы.",
        "Векторы отражают направления сил, скоростей и перемещений.",
        "Цветовое кодирование разделяет входные и выходные параметры.",
        "Высокое разрешение (300 DPI) обеспечивает идеальную читаемость.",
    ]

    for pt in points:
        p_pt = tf_r.add_paragraph()
        p_pt.text = f"• {pt}"
        p_pt.font.name = "Segoe UI"
        p_pt.font.size = Pt(11)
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
        clean_cards = [
            {
                "q": "В чем заключается фундаментальная суть изучаемого закона?",
                "a": "В установлении точной математической связи между параметрами системы.",
            },
            {
                "q": "Какие единицы измерения являются ключевыми в СИ?",
                "a": "Метры, секунды, килограммы, амперы и производные единицы (Н, Дж, Па).",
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
        p_qh.font.size = Pt(14)
        p_qh.font.bold = True
        p_qh.font.color.rgb = palette["primary_dark"]

        p_q = tf.add_paragraph()
        p_q.text = clean_md(c.get("q", ""))
        p_q.font.name = "Segoe UI"
        p_q.font.size = Pt(12)
        p_q.font.bold = True
        p_q.font.color.rgb = palette["title"]
        p_q.space_before = Pt(8)

        p_sep = tf.add_paragraph()
        p_sep.text = "──────────"
        p_sep.font.size = Pt(8)
        p_sep.font.color.rgb = palette["muted"]
        p_sep.space_before = Pt(10)

        p_ah = tf.add_paragraph()
        p_ah.text = "💡 Ответ:"
        p_ah.font.name = "Segoe UI"
        p_ah.font.size = Pt(12)
        p_ah.font.bold = True
        p_ah.font.color.rgb = palette["accent"]
        p_ah.space_before = Pt(8)

        p_a = tf.add_paragraph()
        p_a.text = clean_md(c.get("a", ""))
        p_a.font.name = "Segoe UI"
        p_a.font.size = Pt(11)
        p_a.font.color.rgb = palette["body"]
        p_a.space_before = Pt(4)


def add_conclusions_slide(
    prs: pptx.Presentation,
    topic: str,
    subject: str,
    palette: dict[str, RGBColor],
) -> None:
    """Builds Slide 7: Key Takeaways & Conclusions."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_slide_header(
        slide,
        title="Ключевые выводы и итоги",
        subtitle=f"Главные тезисы для закрепления темы «{clean_md(topic)}»",
        subject=subject,
        palette=palette,
    )

    takeaways = [
        (
            "1. Понятийная целостность",
            "Изученный материал формирует фундамент для понимания последующих разделов дисциплины и прикладных технологий.",
        ),
        (
            "2. Точность математического описания",
            "Все математические модели требуют строгого учёта граничных условий, системы координат и размерностей СИ.",
        ),
        (
            "3. Практическая ценность",
            "Рассмотренные закономерности напрямую применяются в современной инженерии, технологиях и решении олимпиадных задач.",
        ),
    ]

    card_height = Inches(1.3)
    start_y = Inches(2.05)

    for i, (t_title, t_desc) in enumerate(takeaways):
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

        tf = card.text_frame
        tf.word_wrap = True
        tf.margin_top = Inches(0.2)
        tf.margin_left = Inches(0.4)

        p_th = tf.paragraphs[0]
        p_th.text = t_title
        p_th.font.name = "Segoe UI"
        p_th.font.size = Pt(14)
        p_th.font.bold = True
        p_th.font.color.rgb = palette["primary_dark"]

        p_td = tf.add_paragraph()
        p_td.text = t_desc
        p_td.font.name = "Segoe UI"
        p_td.font.size = Pt(11.5)
        p_td.font.color.rgb = palette["body"]
        p_td.space_before = Pt(4)


def add_kpi_metrics_slide(
    prs: pptx.Presentation,
    title: str,
    metrics: list[dict[str, str]],
    subject: str,
    palette: dict[str, Any],
) -> None:
    """Builds a high-impact KPI summary slide with large bold metric cards."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_slide_header(
        slide,
        title=title or "Ключевые показатели и константы",
        subtitle="Количественные характеристики, физические константы и метрики",
        subject=subject,
        palette=palette,
    )

    cards_data = metrics[:3] if metrics else []
    if not cards_data:
        cards_data = [
            {
                "val": "100%",
                "label": "Точность модели",
                "desc": "Соответствие фундаментальным законам и системе СИ",
            },
            {
                "val": "10⁻¹⁹ Кл",
                "label": "Квант заряда",
                "desc": "Элементарный заряд e = 1,602·10⁻¹⁹ Кл",
            },
            {
                "val": "3·10⁸ м/с",
                "label": "Скорость света",
                "desc": "Предельная скорость передачи взаимодействий в вакууме",
            },
        ]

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

        # Metric Value
        p_val = tf.paragraphs[0]
        p_val.text = item.get("val") or item.get("value") or "—"
        p_val.font.name = "Segoe UI"
        p_val.font.size = Pt(28)
        p_val.font.bold = True
        p_val.font.color.rgb = palette["primary"]
        p_val.alignment = PP_ALIGN.CENTER

        # Metric Label / Title
        p_lbl = tf.add_paragraph()
        p_lbl.text = item.get("label") or item.get("name") or "Показатель"
        p_lbl.font.name = "Segoe UI"
        p_lbl.font.size = Pt(14)
        p_lbl.font.bold = True
        p_lbl.font.color.rgb = palette["title"]
        p_lbl.alignment = PP_ALIGN.CENTER
        p_lbl.space_before = Pt(8)

        # Dividing separator
        p_div = tf.add_paragraph()
        p_div.text = "───────"
        p_div.font.size = Pt(8)
        p_div.font.color.rgb = palette["muted"]
        p_div.alignment = PP_ALIGN.CENTER
        p_div.space_before = Pt(6)

        # Explanation / Context
        p_desc = tf.add_paragraph()
        desc_text = item.get("desc") or item.get("description") or ""
        p_desc.text = truncate_words(desc_text, 160)
        p_desc.font.name = "Segoe UI"
        p_desc.font.size = Pt(11)
        p_desc.font.color.rgb = palette["body"]
        p_desc.alignment = PP_ALIGN.CENTER
        p_desc.space_before = Pt(8)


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
        steps_data = [
            {
                "step": "01",
                "title": "Постановка и условия",
                "desc": "Определение исходных параметров, выбор системы отсчета и граничных допущений.",
            },
            {
                "step": "02",
                "title": "Физическая модель",
                "desc": "Формулировка фундаментальных законов сохранения и уравнений взаимодействия.",
            },
            {
                "step": "03",
                "title": "Аналитический расчет",
                "desc": "Подстановка численных величин в системе СИ и строгое решение уравнений.",
            },
            {
                "step": "04",
                "title": "Верификация и вывод",
                "desc": "Проверка размерностей, физического смысла и исследование предельных случаев.",
            },
        ]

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
        p_t.text = item.get("title", f"Этап {i + 1}")
        p_t.font.name = "Segoe UI"
        p_t.font.size = Pt(15)
        p_t.font.bold = True
        p_t.font.color.rgb = palette["title"]

        p_d = tf.add_paragraph()
        p_d.text = item.get("desc", "")
        p_d.font.name = "Segoe UI"
        p_d.font.size = Pt(11)
        p_d.font.color.rgb = palette["body"]
        p_d.space_before = Pt(10)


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
        "title": "Классическая модель",
        "subtitle": "Макроскопический масштаб",
        "badge": "Концепт А",
        "points": [
            "Непрерывность физических величин и траекторий",
            "Детерминизм: точное определение координат и импульса",
            "Применима при v << c и действии S >> ℏ",
            "Инвариантность времени в любых ИСО",
        ],
    }

    right_data = right_col or {
        "title": "Квантово-релятивистская модель",
        "subtitle": "Субмикроскопический масштаб",
        "badge": "Концепт Б",
        "points": [
            "Дискретность энергетических уровней и кванты",
            "Принцип неопределенности Гейзенберга Δx·Δp ≥ ℏ/2",
            "Относительность одновременности и замедление времени",
            "Волновой дуализм частиц материи и излучения",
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
        p_badge.font.size = Pt(10)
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
            p_sub.font.size = Pt(11)
            p_sub.font.color.rgb = palette["muted"]
            p_sub.space_before = Pt(2)

        # Divider
        p_div = tf.add_paragraph()
        p_div.text = "─────────────────────────────"
        p_div.font.size = Pt(8)
        p_div.font.color.rgb = palette["card_border"]
        p_div.space_before = Pt(6)

        # Points
        points = data.get("points") or []
        for pt_str in points:
            p_pt = tf.add_paragraph()
            p_pt.text = f"◆  {pt_str}"
            p_pt.font.name = "Segoe UI"
            p_pt.font.size = Pt(12)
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

    # Quote Text
    tf_box = slide.shapes.add_textbox(
        Inches(1.9),
        Inches(2.6),
        Inches(9.5),
        Inches(2.5),
    )
    tf = tf_box.text_frame
    tf.word_wrap = True
    p_q = tf.paragraphs[0]
    p_q.text = statement
    p_q.font.name = "Georgia"
    p_q.font.size = Pt(24)
    p_q.font.italic = True
    p_q.font.color.rgb = palette["title"]

    if author_or_context:
        p_a = tf.add_paragraph()
        p_a.text = f"—  {author_or_context}"
        p_a.font.name = "Segoe UI"
        p_a.font.size = Pt(14)
        p_a.font.bold = True
        p_a.font.color.rgb = palette["primary"]
        p_a.space_before = Pt(18)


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

    # Left: Web image container
    try:
        img_stream = io.BytesIO(image_bytes)
        slide.shapes.add_picture(
            img_stream,
            Inches(0.9),
            Inches(2.0),
            width=Inches(5.5),
        )
    except Exception:
        fb = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(0.9),
            Inches(2.0),
            Inches(5.5),
            Inches(4.6),
        )
        fb.fill.solid()
        fb.fill.fore_color.rgb = palette["card_bg"]
        fb.line.color.rgb = palette["card_border"]

    if image_caption:
        cap_box = slide.shapes.add_textbox(Inches(0.9), Inches(6.6), Inches(5.5), Inches(0.4))
        p_cap = cap_box.text_frame.paragraphs[0]
        p_cap.text = f"📷 {image_caption[:80]}"
        p_cap.font.name = "Segoe UI"
        p_cap.font.size = Pt(9)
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
        p_p.text = f"•  {pt}"
        p_p.font.name = "Segoe UI"
        p_p.font.size = Pt(12)
        p_p.font.color.rgb = palette["body"]
        p_p.space_before = Pt(10)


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
    num_cols = len(headers)
    table_shape = slide.shapes.add_table(
        num_rows,
        num_cols,
        Inches(0.9),
        Inches(2.1),
        Inches(11.533),
        Inches(4.6),
    )
    table = table_shape.table

    # Format header
    for c_idx, h_text in enumerate(headers):
        cell = table.cell(0, c_idx)
        cell.fill.solid()
        cell.fill.fore_color.rgb = palette["primary"]
        p = cell.text_frame.paragraphs[0]
        p.text = str(h_text)
        p.font.name = "Segoe UI"
        p.font.size = Pt(12)
        p.font.bold = True
        p.font.color.rgb = RGBColor(255, 255, 255)
        p.alignment = PP_ALIGN.CENTER

    # Format rows with alternating fills
    for r_idx, row_data in enumerate(rows, start=1):
        is_even = r_idx % 2 == 0
        bg_col = palette["primary_light"] if is_even else palette["card_bg"]
        for c_idx, val in enumerate(row_data):
            cell = table.cell(r_idx, c_idx)
            cell.fill.solid()
            cell.fill.fore_color.rgb = bg_col
            p = cell.text_frame.paragraphs[0]
            p.text = str(val)
            p.font.name = "Segoe UI"
            p.font.size = Pt(11)
            p.font.color.rgb = palette["title"] if c_idx == 0 else palette["body"]
            if c_idx == 0:
                p.font.bold = True


def analyze_presentation_prompt(prompt: str, subject: str = "") -> dict[str, Any]:
    """Tier-1 Fast Prompt Analyzer: evaluates topic, subject, layout strategy, and synthesizes rich slide data."""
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
        "презентация",
    ):
        if pref in clean_p.lower():
            idx = clean_p.lower().find(pref) + len(pref)
            extracted = clean_p[idx:].strip(" :.,;?")
            if extracted:
                topic = extracted
                break

    eff_subj = subject if subject and subject != "Общее" else detect_subject_from_topic(topic)
    low_topic = topic.lower()

    # Determine theme
    if eff_subj == "Биология":
        theme = "nature_emerald"
    elif eff_subj == "Физика":
        theme = "cyber_indigo"
    elif eff_subj == "Химия":
        theme = "crimson_amber"
    elif eff_subj == "Информатика":
        theme = "dark_slate"
    else:
        theme = "minimal_light"

    # Pre-built rich educational structures for popular academic topics
    if "фотосинтез" in low_topic:
        hero_quote = (
            "«Зелёный лист — это связующее звено между животворящим Солнцем и жизнью на Земле»"
        )
        hero_author = "К.А. Тимирязев, основоположник фотобиологии"
        table_data = {
            "title": "Световая фаза vs Темновая фаза (Цикл Кальвина)",
            "headers": [
                "Параметр",
                "Световая фаза (Мембраны тилакоидов)",
                "Темновая фаза (Строма хлоропласта)",
            ],
            "rows": [
                [
                    "Источник энергии",
                    "Энергия квантов света (фотонов hν)",
                    "Энергия АТФ и восстановитель НАДФ·Н₂",
                ],
                [
                    "Исходные вещества",
                    "Вода H₂O, хлорофилл, АДФ, НАДФ⁺",
                    "Углекислый газ CO₂, рибулозобисфосфат, АТФ",
                ],
                [
                    "Ключевые ферменты",
                    "Фотосистемы I и II, АТФ-синтаза",
                    "Рубиско (рибулозобисфосфаткарбоксилаза)",
                ],
                [
                    "Конечные продукты",
                    "Кислород O₂ (побочный), АТФ, НАДФ·Н₂",
                    "Глюкоза C₆H₁₂O₆, мономеры углеводов, АДФ",
                ],
            ],
        }
        steps = [
            {
                "step": "01",
                "title": "Улавливание квантов света",
                "desc": "Пигменты хлорофилла в антенных комплексах тилакоидов поглощают фотоны и переходят в возбужденное состояние.",
            },
            {
                "step": "02",
                "title": "Фотолиз воды и транспорт e⁻",
                "desc": "Расщепление воды: 2H₂O → 4H⁺ + 4e⁻ + O₂↑. Выделение молекулярного кислорода и генерация протонного градиента.",
            },
            {
                "step": "03",
                "title": "Цикл Кальвина и синтез сахаров",
                "desc": "В строме хлоропласта CO₂ связывается с акцептором, восстанавливается и превращается в молекулы глюкозы.",
            },
        ]
        kpi = [
            {
                "value": "1–3 %",
                "label": "Средний КПД биосферы",
                "sub": "до 8% у сахарного тростника",
            },
            {
                "value": "100 млрд т",
                "label": "Фиксация углерода",
                "sub": "в органику ежегодно на планете",
            },
            {
                "value": "70 %",
                "label": "Кислорода планеты",
                "sub": "продуцируется фитопланктоном океанов",
            },
        ]
        cards = [
            {
                "title": "Фактор освещенности",
                "badge": "Экология",
                "points": [
                    "Спектр поглощения: синий (430 нм) и красный (660 нм)",
                    "При насыщении светом скорость лимитируется CO₂",
                    "Теневыносливые vs светолюбивые адаптации",
                ],
            },
            {
                "title": "Биосферное значение",
                "badge": "Планетарная роль",
                "points": [
                    "Создание первичного органического вещества",
                    "Формирование озонового экрана (O₃)",
                    "Регуляция парникового эффекта и климата",
                ],
            },
        ]
    else:
        hero_quote = f"«Изучение явлений дисциплины {eff_subj} открывает фундаментальные законы устройства окружающего мира»"
        hero_author = f"Академический курс · {eff_subj}"
        table_data = {
            "title": f"Систематизация ключевых моделей темы «{topic}»",
            "headers": ["Критерий", "Теоретическая модель", "Практическое применение"],
            "rows": [
                [
                    "Сущность",
                    "Математическое и понятийное описание",
                    "Технологические расчеты и эксперимент",
                ],
                [
                    "Граничные условия",
                    "Идеализированные параметры",
                    "Реальные физические/биологические среды",
                ],
                [
                    "Результат",
                    "Аналитические формулы и законы",
                    "Инженерные и практические решения",
                ],
            ],
        }
        steps = [
            {
                "step": "01",
                "title": "Анализ базовых понятий",
                "desc": "Определение ключевых терминов, законов и взаимосвязей величин.",
            },
            {
                "step": "02",
                "title": "Построение модели",
                "desc": "Формулирование функциональных зависимостей и условий применения.",
            },
            {
                "step": "03",
                "title": "Применение на практике",
                "desc": "Решение типовых задач, проведение расчетов и выводы.",
            },
        ]
        kpi = [
            {"value": "100 %", "label": "Точность описания", "sub": "строгая научная методология"},
            {"value": "СИ", "label": "Единицы измерения", "sub": "международный стандарт"},
            {"value": "№ 1", "label": "Приоритет освоения", "sub": "базовый фундамент темы"},
        ]
        cards = []

    return {
        "title": topic[0].upper() + topic[1:],
        "topic": topic,
        "subject": eff_subj,
        "theme": theme,
        "hero_quote": hero_quote,
        "hero_author": hero_author,
        "table_data": table_data,
        "steps": steps,
        "metrics": kpi,
        "cards": cards,
        "search_image_query": f"{topic} научная иллюстрация",
    }


def generate_presentation(
    notes: dict[str, Any],
    infographic_png: bytes | None = None,
    output_path: str | None = None,
    theme: str | None = None,
) -> bytes:
    """Generates an academic 16:9 widescreen PowerPoint presentation from study notes.

    Args:
        notes: Structured study notes dictionary (title, subject, summary, formulas, cards, metrics).
        infographic_png: Optional pre-rendered 300 DPI infographic bytes.
        output_path: Optional path to save .pptx file on disk.
        theme: Optional theme ("dark_slate", "cyber_indigo", "nature_emerald", "minimal_light").

    Returns:
        Presentation .pptx file bytes.
    """
    title = notes.get("title") or notes.get("topic") or "Учебный доклад"
    subject = notes.get("subject", "Общее")
    if subject in ("Общее", "", None):
        from app.study_notes import detect_subject_from_topic

        subject = detect_subject_from_topic(title)

    summary = notes.get("summary", "")
    formulas = notes.get("formulas") or []
    cards = notes.get("cards") or []
    metrics = notes.get("metrics") or notes.get("kpi") or []
    selected_theme = theme or notes.get("theme")

    # If missing diverse slide archetypes, auto-enrich from prompt analyzer
    if not notes.get("table_data") and not notes.get("comparison"):
        analysis = analyze_presentation_prompt(title, subject=subject)
        if analysis.get("table_data"):
            notes.setdefault("table_data", analysis["table_data"])
        if analysis.get("hero_quote"):
            notes.setdefault("hero_quote", analysis["hero_quote"])
            notes.setdefault("hero_author", analysis.get("hero_author", ""))
        if not metrics and analysis.get("metrics"):
            metrics = analysis["metrics"]
        if not selected_theme and analysis.get("theme"):
            selected_theme = analysis["theme"]

    palette = get_subject_palette(subject, theme=selected_theme)

    prs = pptx.Presentation()
    # 16:9 Widescreen dimensions
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)

    # 1. Title Slide
    add_title_slide(prs, title=title, subtitle="", subject=subject, palette=palette)

    # 1.1 Hero Quote / Core Statement Slide (Canva-style impact slide)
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

    # 4.1 Modern Styled Comparison Table Slide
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

    # 4.2 Split Web Image Slide (Real web / open science illustration)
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

    # 5.2 Comparative Analysis Slide (if comparison or tradeoffs provided)
    comparison_data = notes.get("comparison")
    tradeoffs_data = notes.get("tradeoffs")
    if comparison_data:
        add_comparison_slide(
            prs,
            title=comparison_data.get("title") or "Сравнительный анализ концепций",
            left_col=comparison_data.get("left"),
            right_col=comparison_data.get("right"),
            subject=subject,
            palette=palette,
        )
    elif tradeoffs_data and isinstance(tradeoffs_data, dict):
        opt_a = tradeoffs_data.get("option_a", {})
        opt_b = tradeoffs_data.get("option_b", {})
        if opt_a or opt_b:
            left_c = {
                "title": opt_a.get("title", "Вариант А"),
                "subtitle": opt_a.get("summary", ""),
                "badge": "Преимущества и специфика",
                "points": opt_a.get("pros", ["Высокая точность"]),
            }
            right_c = {
                "title": opt_b.get("title", "Вариант Б"),
                "subtitle": opt_b.get("summary", ""),
                "badge": "Альтернатива и компромиссы",
                "points": opt_b.get("pros", ["Простота применения"]),
            }
            add_comparison_slide(
                prs,
                title="Сравнительный анализ и компромиссы (Trade-offs)",
                left_col=left_c,
                right_col=right_c,
                subject=subject,
                palette=palette,
            )

    # 6. Visual Schematic / Infographic
    if not infographic_png:
        try:
            from app.infographics import generate_infographic_png

            infographic_png = generate_infographic_png(title, subject=subject)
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

    # 7. Self-Assessment Flashcards
    if cards:
        add_cards_slide(prs, cards=cards, subject=subject, palette=palette)

    # 8. Conclusions
    add_conclusions_slide(prs, topic=title, subject=subject, palette=palette)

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

    story = []
    title = notes.get("title") or notes.get("topic") or "Презентация"
    subject = notes.get("subject", "Общее")

    # Slide 1: Cover
    story.append(Spacer(1, 50))
    story.append(Paragraph(f"ПРЕДМЕТ: {subject.upper()}", sub_p))
    story.append(Spacer(1, 15))
    story.append(Paragraph(title, title_p))
    story.append(Spacer(1, 20))
    story.append(Paragraph("Учебный доклад и систематизация знаний · Knowly AI", body_p))
    story.append(PageBreak())

    # Slide 2: Hero Quote
    if notes.get("hero_quote"):
        story.append(Paragraph("КЛЮЧЕВОЙ ТЕЗИС", sub_p))
        story.append(Spacer(1, 20))
        story.append(Paragraph(notes["hero_quote"], quote_p))
        if notes.get("hero_author"):
            story.append(Spacer(1, 15))
            story.append(Paragraph(f"— {notes['hero_author']}", sub_p))
        story.append(PageBreak())

    # Slide 3: Table
    if notes.get("table_data"):
        td = notes["table_data"]
        story.append(Paragraph(td.get("title", "Сравнительный анализ"), title_p))
        story.append(Spacer(1, 15))
        t_data = [td["headers"]] + td["rows"]
        p_table_data = [[Paragraph(str(c), body_p) for c in row] for row in t_data]
        t = Table(p_table_data, colWidths=[180, 280, 280])
        t.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#059669")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 8),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ]
            )
        )
        story.append(t)
        story.append(PageBreak())

    # Slide 4: Steps
    if notes.get("steps"):
        story.append(Paragraph("Пошаговый процесс и этапы", title_p))
        story.append(Spacer(1, 15))
        for s in notes["steps"]:
            story.append(Paragraph(f"<b>{s.get('step', '•')} {s.get('title', '')}</b>", sub_p))
            story.append(Paragraph(s.get("desc", ""), body_p))
            story.append(Spacer(1, 12))
        story.append(PageBreak())

    # Slide 5: Summary & Conclusions
    story.append(Paragraph("Итоги и выводы", title_p))
    story.append(Spacer(1, 15))
    story.append(Paragraph(notes.get("summary", ""), body_p))

    doc.build(story, canvasmaker=NumberedCanvas)
    return buf.getvalue()
