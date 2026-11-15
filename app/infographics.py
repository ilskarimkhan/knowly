"""High-resolution visual diagrams and infographics generator."""

import asyncio
import io
import json
import os
import re
import subprocess
import sys
import time
from typing import Any

from PIL import Image, ImageDraw, ImageFont


def _get_font(size=20, bold=False):
    # Try standard system fonts or default fallback
    font_names = (
        ["arialbd.ttf", "calibrib.ttf", "segoeuib.ttf"]
        if bold
        else ["arial.ttf", "calibri.ttf", "segoeui.ttf"]
    )
    for name in font_names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _draw_header(draw, width, title, subject):
    # Top banner with subject badge
    draw.rectangle([0, 0, width, 110], fill="#FFFFFF")
    draw.line([0, 110, width, 110], fill="#E2E8F0", width=2)

    # Subject badge
    draw.rounded_rectangle([40, 35, 170, 75], radius=8, fill="#EFF6FF", outline="#93C5FD", width=2)
    font_badge = _get_font(16, bold=True)
    draw.text((55, 45), subject.upper(), font=font_badge, fill="#1D4ED8")

    # Title
    font_title = _get_font(26, bold=True)
    draw.text((190, 42), title, font=font_title, fill="#0F172A")


def _draw_footer(draw, width, height, text="Knowly AI · Учебный конспект"):
    draw.line([0, height - 40, width, height - 40], fill="#E2E8F0", width=1)
    font = _get_font(14)
    draw.text((40, height - 28), text, font=font, fill="#64748B")


def _render_coulomb_png(width=1200, height=800):
    img = Image.new("RGB", (width, height), color="#090D16")
    draw = ImageDraw.Draw(img)

    _draw_header(draw, width, "Закон Кулона и электростатическое взаимодействие", "Физика")

    # Left Charge (+ q1)
    c1_x, c1_y, r1 = 300, 320, 65
    draw.ellipse(
        [c1_x - r1, c1_y - r1, c1_x + r1, c1_y + r1], fill="#7F1D1D", outline="#EF4444", width=4
    )
    draw.text((c1_x - 30, c1_y - 20), "+ q₁", font=_get_font(32, bold=True), fill="#FFFFFF")
    draw.text((c1_x - 55, c1_y + 80), "Положительный", font=_get_font(16), fill="#FCA5A5")

    # Right Charge (- q2)
    c2_x, c2_y, r2 = 900, 320, 65
    draw.ellipse(
        [c2_x - r2, c2_y - r2, c2_x + r2, c2_y + r2], fill="#0C4A6E", outline="#0284C7", width=4
    )
    draw.text((c2_x - 25, c2_y - 20), "- q₂", font=_get_font(32, bold=True), fill="#FFFFFF")
    draw.text((c2_x - 50, c2_y + 80), "Отрицательный", font=_get_font(16), fill="#7DD3FC")

    # Force Vectors (Attraction)
    # Arrow 1: from charge 1 pointing toward charge 2
    draw.line([c1_x + r1 + 10, c1_y, c1_x + r1 + 130, c1_y], fill="#10B981", width=6)
    draw.polygon(
        [(c1_x + r1 + 145, c1_y), (c1_x + r1 + 125, c1_y - 12), (c1_x + r1 + 125, c1_y + 12)],
        fill="#10B981",
    )
    draw.text(
        (c1_x + r1 + 35, c1_y - 35), "F₁₂ (сила)", font=_get_font(18, bold=True), fill="#34D399"
    )

    # Arrow 2: from charge 2 pointing toward charge 1
    draw.line([c2_x - r2 - 10, c2_y, c2_x - r2 - 130, c2_y], fill="#10B981", width=6)
    draw.polygon(
        [(c2_x - r2 - 145, c2_y), (c2_x - r2 - 125, c2_y - 12), (c2_x - r2 - 125, c2_y + 12)],
        fill="#10B981",
    )
    draw.text(
        (c2_x - r2 - 125, c2_y - 35), "F₂₁ (сила)", font=_get_font(18, bold=True), fill="#34D399"
    )

    # Distance line
    draw.line([c1_x, c1_y + 130, c2_x, c1_y + 130], fill="#64748B", width=2)
    draw.line([c1_x, c1_y + 115, c1_x, c1_y + 145], fill="#64748B", width=2)
    draw.line([c2_x, c1_y + 115, c2_x, c1_y + 145], fill="#64748B", width=2)
    draw.text(
        (540, c1_y + 140),
        "r — расстояние между зарядами (м)",
        font=_get_font(16, bold=True),
        fill="#94A3B8",
    )

    # Central Rule Badge
    draw.rounded_rectangle(
        [430, 200, 770, 245], radius=10, fill="#1E293B", outline="#10B981", width=2
    )
    draw.text(
        (455, 212),
        "⚡ Разноимённые заряды ПРИТЯГИВАЮТСЯ",
        font=_get_font(15, bold=True),
        fill="#6EE7B7",
    )

    # Formula Box
    draw.rounded_rectangle(
        [60, 520, 1140, 720], radius=16, fill="#0F172A", outline="#3B82F6", width=2
    )
    draw.text((90, 540), "ОСНОВНОЙ ЗАКОН:", font=_get_font(14, bold=True), fill="#60A5FA")
    draw.text((90, 570), "F = k · |q₁ · q₂| / r²", font=_get_font(34, bold=True), fill="#FFFFFF")
    draw.text(
        (90, 630),
        "• k ≈ 9 · 10⁹ Н·м²/Кл² (коэффициент пропорциональности в вакууме)",
        font=_get_font(17),
        fill="#E2E8F0",
    )
    draw.text(
        (90, 665),
        "• В диэлектрической среде сила ослабляется в ε раз: F_ср = F_вак / ε",
        font=_get_font(17),
        fill="#CBD5E1",
    )

    _draw_footer(draw, width, height)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _render_kinematics_png(width=1200, height=800):
    img = Image.new("RGB", (width, height), color="#F8FAFC")
    draw = ImageDraw.Draw(img)

    _draw_header(draw, width, "Кинематика: Прямолинейное и ускоренное движение", "Физика")

    # Axes
    ox0, oy0 = 150, 460
    draw.line([ox0, oy0, 1050, oy0], fill="#64748B", width=3)  # OX
    draw.line([ox0, oy0, ox0, 160], fill="#64748B", width=3)  # OY
    draw.text((1060, oy0 - 15), "t (с)", font=_get_font(18, bold=True), fill="#475569")
    draw.text((ox0 - 55, 150), "v (м/с)", font=_get_font(18, bold=True), fill="#475569")

    # Velocity line (v = v0 + at)
    v0_y = 380
    v_end_x, v_end_y = 850, 200
    draw.line([ox0, v0_y, v_end_x, v_end_y], fill="#1D4ED8", width=5)
    draw.text((ox0 - 40, v0_y - 10), "v0", font=_get_font(20, bold=True), fill="#1D4ED8")
    draw.text(
        (v_end_x + 15, v_end_y - 10),
        "v(t) = v0 + at",
        font=_get_font(20, bold=True),
        fill="#1D4ED8",
    )

    # Shaded area under graph (displacement s)
    draw.text(
        (450, 390),
        "Площадь под графиком = перемещение (s)",
        font=_get_font(18, bold=True),
        fill="#059669",
    )

    # Acceleration callout
    draw.rounded_rectangle(
        [860, 260, 1120, 350], radius=10, fill="#FEF3C7", outline="#D97706", width=2
    )
    draw.text((880, 275), "Ускорение a = const", font=_get_font(16, bold=True), fill="#92400E")
    draw.text((880, 305), "a = (v - v0) / t", font=_get_font(20, bold=True), fill="#78350F")

    # Formula Box
    draw.rounded_rectangle(
        [60, 520, 1140, 720], radius=16, fill="#FFFFFF", outline="#CBD5E1", width=2
    )
    draw.text(
        (90, 540), "КЛЮЧЕВЫЕ ФОРМУЛЫ КИНЕМАТИКИ:", font=_get_font(14, bold=True), fill="#1D4ED8"
    )
    draw.text(
        (90, 570),
        "s = v0·t + a·t²/2    |    v² - v0² = 2·a·s",
        font=_get_font(28, bold=True),
        fill="#0F172A",
    )
    draw.text(
        (90, 630),
        "• Свободное падение: a = g ≈ 9.8 м/с² (направлено вниз)",
        font=_get_font(17),
        fill="#334155",
    )
    draw.text(
        (90, 665),
        "• При торможении проекция ускорения отрицательна (a < 0)",
        font=_get_font(17),
        fill="#475569",
    )

    _draw_footer(draw, width, height)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _render_quadratic_png(width=1200, height=800):
    img = Image.new("RGB", (width, height), color="#090D16")
    draw = ImageDraw.Draw(img)

    _draw_header(draw, width, "Квадратные уравнения и свойства параболы", "Математика")

    # Parabola drawing area
    cx, cy = 400, 320
    # Axes
    draw.line([100, cy, 700, cy], fill="#475569", width=2)
    draw.line([cx, 160, cx, 470], fill="#475569", width=2)
    draw.text((710, cy - 10), "X", font=_get_font(16, bold=True), fill="#94A3B8")
    draw.text((cx - 20, 140), "Y", font=_get_font(16, bold=True), fill="#94A3B8")

    # Curve
    points = []
    for x_val in range(-200, 201, 10):
        # y = a * x^2 + c
        y_val = int(0.006 * (x_val**2) - 80)
        points.append((cx + x_val, cy + y_val))
    draw.line(points, fill="#A855F7", width=4)

    # Roots
    draw.ellipse([cx - 115 - 6, cy - 6, cx - 115 + 6, cy + 6], fill="#EC4899")
    draw.ellipse([cx + 115 - 6, cy - 6, cx + 115 + 6, cy + 6], fill="#EC4899")
    draw.text((cx - 130, cy + 15), "x₁", font=_get_font(18, bold=True), fill="#F472B6")
    draw.text((cx + 110, cy + 15), "x₂", font=_get_font(18, bold=True), fill="#F472B6")

    # Discriminant cards (right side)
    cases = [
        ("D > 0", "2 различных корня", "Парабола пересекает ось OX дважды", "#10B981"),
        ("D = 0", "1 корень (x = -b/2a)", "Вершина лежит на оси OX", "#3B82F6"),
        ("D < 0", "Нет действительных корней", "Парабола не касается оси OX", "#EF4444"),
    ]
    card_y = 170
    for d_title, d_sub, d_desc, color in cases:
        draw.rounded_rectangle(
            [750, card_y, 1140, card_y + 80], radius=10, fill="#1E293B", outline=color, width=2
        )
        draw.text((770, card_y + 12), d_title, font=_get_font(20, bold=True), fill=color)
        draw.text((860, card_y + 15), f"— {d_sub}", font=_get_font(16, bold=True), fill="#FFFFFF")
        draw.text((770, card_y + 45), d_desc, font=_get_font(14), fill="#94A3B8")
        card_y += 105

    # Formula Box
    draw.rounded_rectangle(
        [60, 520, 1140, 720], radius=16, fill="#0F172A", outline="#8B5CF6", width=2
    )
    draw.text((90, 540), "РАСЧЁТНЫЕ ФОРМУЛЫ:", font=_get_font(14, bold=True), fill="#C084FC")
    draw.text(
        (90, 570),
        "D = b² - 4ac    |    x₁,₂ = (-b ± √D) / (2a)",
        font=_get_font(28, bold=True),
        fill="#FFFFFF",
    )
    draw.text(
        (90, 630),
        "• Теорема Виета: x₁ + x₂ = -b/a,   x₁ · x₂ = c/a",
        font=_get_font(18),
        fill="#E2E8F0",
    )
    draw.text(
        (90, 665),
        "• Вершина параболы: x₀ = -b / (2a),   y₀ = y(x₀)",
        font=_get_font(18),
        fill="#CBD5E1",
    )

    _draw_footer(draw, width, height)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _render_universal_png(topic, subject, width=1200, height=800):
    img = Image.new("RGB", (width, height), color="#090D16")
    draw = ImageDraw.Draw(img)

    _draw_header(draw, width, f"Инфографика: {topic}", subject)

    # 3 Concept Blocks
    blocks = [
        (
            "📌 1. Основное определение",
            f"Базовый принцип и физический/теоретический смысл темы «{topic}».",
            "#3B82F6",
        ),
        (
            "⚡ 2. Ключевые закономерности",
            "Связь между величинами, влияние условий и формулы расчёта.",
            "#10B981",
        ),
        (
            "🎯 3. Экзаменационный фокус",
            "Подводные камни, типичные ошибки при расчётах и размерности СИ.",
            "#F59E0B",
        ),
    ]
    bx = 60
    for b_title, b_desc, b_col in blocks:
        draw.rounded_rectangle(
            [bx, 170, bx + 330, 480], radius=14, fill="#131B2E", outline=b_col, width=2
        )
        draw.text((bx + 20, 200), b_title, font=_get_font(18, bold=True), fill=b_col)
        # Wrap description
        draw.text((bx + 20, 260), b_desc[:120], font=_get_font(16), fill="#E2E8F0")
        draw.line([bx + 20, 340, bx + 310, 340], fill="#334155", width=1)
        draw.text(
            (bx + 20, 360),
            "Чек-лист:\n✓ Знать формулы\n✓ Проверять СИ\n✓ Понимать график",
            font=_get_font(15),
            fill="#94A3B8",
        )
        bx += 370

    # Bottom summary card
    draw.rounded_rectangle(
        [60, 520, 1140, 720], radius=16, fill="#0F172A", outline="#64748B", width=2
    )
    draw.text((90, 550), f"ТЕМА: {topic.upper()}", font=_get_font(16, bold=True), fill="#94A3B8")
    draw.text(
        (90, 590),
        "Систематизированная шпаргалка и правила решения задач",
        font=_get_font(26, bold=True),
        fill="#FFFFFF",
    )
    draw.text(
        (90, 650),
        "Используйте карточки самопроверки в Knowly для закрепления материала.",
        font=_get_font(17),
        fill="#CBD5E1",
    )

    _draw_footer(draw, width, height)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def generate_infographic_png(topic: str, subject: str = "Общее") -> bytes:
    """Generate high-resolution PNG infographic."""
    low = topic.lower()
    if "кулон" in low:
        return _render_coulomb_png()
    if "кинематик" in low:
        return _render_kinematics_png()
    if "квадратн" in low or "уравнен" in low or "парабол" in low:
        return _render_quadratic_png()
    return _render_universal_png(topic, subject)


def generate_infographic_svg(topic: str, subject: str = "Общее") -> str:
    """Generate modern SVG infographic diagram for embedding into HTML."""
    low = topic.lower()
    if "кулон" in low:
        return """
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 450" width="100%" height="auto" style="border-radius:12px; background:#0b0f19;">
  <rect x="20" y="20" width="960" height="410" rx="14" fill="#0f172a" stroke="#1e293b" stroke-width="2"/>
  <text x="50" y="60" fill="#38bdf8" font-size="20" font-weight="bold" font-family="sans-serif">ИНФОГРАФИКА: ЗАКОН КУЛОНА</text>
  
  <!-- Charge 1 -->
  <circle cx="250" cy="180" r="45" fill="#7f1d1d" stroke="#ef4444" stroke-width="3"/>
  <text x="235" y="190" fill="#ffffff" font-size="24" font-weight="bold" font-family="sans-serif">+ q₁</text>
  
  <!-- Charge 2 -->
  <circle cx="750" cy="180" r="45" fill="#0c4a6e" stroke="#0284c7" stroke-width="3"/>
  <text x="735" y="190" fill="#ffffff" font-size="24" font-weight="bold" font-family="sans-serif">- q₂</text>
  
  <!-- Force Arrows -->
  <line x1="305" y1="180" x2="430" y2="180" stroke="#10b981" stroke-width="5" marker-end="url(#arrow)"/>
  <polygon points="445,180 425,172 425,188" fill="#10b981"/>
  <text x="330" y="160" fill="#34d399" font-size="16" font-weight="bold" font-family="sans-serif">F₁₂</text>
  
  <line x1="695" y1="180" x2="570" y2="180" stroke="#10b981" stroke-width="5"/>
  <polygon points="555,180 575,172 575,188" fill="#10b981"/>
  <text x="610" y="160" fill="#34d399" font-size="16" font-weight="bold" font-family="sans-serif">F₂₁</text>
  
  <!-- Distance -->
  <line x1="250" y1="260" x2="750" y2="260" stroke="#64748b" stroke-width="2"/>
  <line x1="250" y1="250" x2="250" y2="270" stroke="#64748b" stroke-width="2"/>
  <line x1="750" y1="250" x2="750" y2="270" stroke="#64748b" stroke-width="2"/>
  <text x="440" y="285" fill="#94a3b8" font-size="16" font-family="sans-serif">r (расстояние)</text>
  
  <!-- Formula -->
  <rect x="50" y="320" width="900" height="85" rx="10" fill="#1e293b" stroke="#3b82f6" stroke-width="1.5"/>
  <text x="80" y="360" fill="#ffffff" font-size="26" font-weight="bold" font-family="monospace">F = k · |q₁ · q₂| / r²</text>
  <text x="80" y="388" fill="#94a3b8" font-size="14" font-family="sans-serif">k ≈ 9 · 10⁹ Н·м²/Кл²  |  Сила обратно пропорциональна квадрату расстояния</text>
</svg>
""".strip()
    return f"""
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 350" width="100%" height="auto" style="border-radius:12px; background:#0b0f19;">
  <rect x="20" y="20" width="960" height="310" rx="14" fill="#0f172a" stroke="#1e293b" stroke-width="2"/>
  <text x="50" y="65" fill="#38bdf8" font-size="20" font-weight="bold" font-family="sans-serif">ИНФОГРАФИКА: {topic.upper()}</text>
  <rect x="50" y="100" width="280" height="180" rx="10" fill="#1e293b" stroke="#3b82f6" stroke-width="1"/>
  <text x="70" y="140" fill="#60a5fa" font-size="16" font-weight="bold" font-family="sans-serif">1. Базовый закон</text>
  <text x="70" y="170" fill="#e2e8f0" font-size="14" font-family="sans-serif">Определения и формулы</text>
  
  <rect x="360" y="100" width="280" height="180" rx="10" fill="#1e293b" stroke="#10b981" stroke-width="1"/>
  <text x="380" y="140" fill="#34d399" font-size="16" font-weight="bold" font-family="sans-serif">2. Закономерности</text>
  <text x="380" y="170" fill="#e2e8f0" font-size="14" font-family="sans-serif">Связь ключевых величин</text>
  
  <rect x="670" y="100" width="280" height="180" rx="10" fill="#1e293b" stroke="#f59e0b" stroke-width="1"/>
  <text x="690" y="140" fill="#fbbf24" font-size="16" font-weight="bold" font-family="sans-serif">3. Чек-лист СИ</text>
  <text x="690" y="170" fill="#e2e8f0" font-size="14" font-family="sans-serif">Единицы и размерности</text>
</svg>
""".strip()


def get_realistic_photo_prompt(topic: str, subject: str = "Общее") -> tuple[str, str]:
    """Returns (flux_prompt, russian_caption) ensuring pure realistic photography or 2D vector art without fake text."""
    low = topic.lower()
    is_2d = any(
        k in low for k in ("2д", "2d", "вектор", "рисунок", "схем", "диаграмм", "чертеж", "чертёж")
    )

    if "кинематик" in low or "движен" in low or "скорост" in low or "поезд" in low:
        if is_2d:
            prompt = (
                "A clean crisp 2D vector graphic illustration of a modern sleek bullet train accelerating on tracks, "
                "graphic cyan velocity vectors and orange acceleration arrows indicating motion, dashed trajectory lines, "
                "minimalist flat design, dark background, bold geometric shapes, "
                "absolutely NO text, NO words, NO letters, NO labels, NO typography, pure visual vector art"
            )
            caption = "🎨 Кинематика в 2D: разгон скоростного поезда с графическими векторами скорости и траекторией движения 🚄📈"
        else:
            prompt = (
                "A sleek aerodynamic high-speed modern bullet train rapidly accelerating on railway tracks, "
                "natural daylight, professional photography, dynamic motion blur, cinematic lighting, 8k resolution, crisp focus, "
                "absolutely NO text, NO words, NO letters, NO labels, NO typography, NO diagrams, pure visual photography"
            )
            caption = "🎨 Пример применения кинематики: разгон скоростного поезда. Формулы прямолинейного движения рассчитывают ускорение, скорость и длину тормозного пути 🚄"
        return prompt, caption
    elif "кулон" in low or "электростат" in low or "заряд" in low:
        if is_2d:
            prompt = (
                "A clean crisp 2D scientific vector graphic diagram of two spherical electric charges interacting, "
                "dynamic electric field vector arrows, positive and negative charges with distinct bright colors, "
                "flat minimalist vector art, absolutely NO text, NO words, NO letters, NO labels, NO typography, pure visual vector diagram"
            )
            caption = (
                "🎨 Закон Кулона в 2D: взаимодействие точечных зарядов и силовые линии поля ⚡"
            )
        else:
            prompt = (
                "High voltage electrical spark discharge between two smooth brass spherical electrodes in a scientific laboratory, "
                "macro photography, atmospheric dark room with vibrant electric blue sparks, sharp focus, "
                "absolutely NO text, NO words, NO letters, NO labels, NO typography, NO diagrams, pure visual photography"
            )
            caption = "🎨 Взаимодействие электрических зарядов: разряд между проводниками по закону Кулона ⚡"
        return prompt, caption
    elif "ома" in low or "цеп" in low or "ток" in low or "электрич" in low or "сопротивлен" in low:
        if is_2d:
            prompt = (
                "A clean 2D vector graphic schematic of an electric circuit with battery and glowing resistor, "
                "current flow direction arrows, minimalist flat graphic design, "
                "absolutely NO text, NO words, NO letters, NO labels, NO typography, pure visual circuit art"
            )
            caption = (
                "🎨 Закон Ома в 2D: графическая схема электрической цепи и направление тока 💡"
            )
        else:
            prompt = (
                "A modern high-tech electronic circuit board with glowing copper traces and miniature components, "
                "macro photography, shallow depth of field, clean laboratory lighting, "
                "absolutely NO text, NO words, NO letters, NO labels, NO typography, NO diagrams, pure visual photography"
            )
            caption = "🎨 Пример применения закона Ома: расчёт сопротивления и силы тока в современных электронных схемах 💡"
        return prompt, caption
    elif "квадратн" in low or "парабол" in low:
        if is_2d:
            prompt = (
                "A clean 2D vector graphic coordinate system showing a vibrant curved parabolic trajectory, "
                "smooth mathematical curve, geometric vector art, flat design, "
                "absolutely NO text, NO words, NO letters, NO labels, NO typography, pure visual math art"
            )
            caption = "🎨 Квадратные уравнения в 2D: графическая парабола и вершины функций 🌊"
        else:
            prompt = (
                "A grand water fountain shooting water jets upwards forming a perfect smooth parabolic curve in bright sunny city park, "
                "high speed photography freezing water droplets in mid-air, realistic photography, "
                "absolutely NO text, NO words, NO letters, NO labels, NO typography, NO diagrams, pure visual photography"
            )
            caption = "🎨 Квадратные уравнения в реальной жизни: траектория струи воды под действием гравитации образует параболу 🌊"
        return prompt, caption
    elif "паден" in low or "гравитац" in low or "тяжест" in low:
        if is_2d:
            prompt = (
                "A clean 2D vector graphic illustration of free fall motion under gravity, "
                "downward acceleration vector arrows, dynamic minimalist flat design, "
                "absolutely NO text, NO words, NO letters, NO labels, NO typography, pure visual vector art"
            )
            caption = (
                "🎨 Свободное падение в 2D: графические векторы ускорения свободного падения 🪂"
            )
        else:
            prompt = (
                "A skydiver in free fall floating horizontally high above ocean clouds, realistic aerial sports photography, "
                "dynamic motion blur, bright sunlight, crisp 8k, "
                "absolutely NO text, NO words, NO letters, NO labels, NO typography, NO diagrams, pure visual photography"
            )
            caption = "🎨 Свободное падение: равномерное ускорение тела под действием силы тяжести Земли 🪂"
        return prompt, caption
    elif "биолог" in low or "клетк" in low or "фотосинтез" in low:
        if is_2d:
            prompt = (
                "A clean 2D vector graphic cross-section illustration of a plant leaf and cellular chloroplast structure, "
                "flat minimalist scientific infographic, vibrant greens, "
                "absolutely NO text, NO words, NO letters, NO labels, NO typography, pure visual vector art"
            )
            caption = "🎨 Биология в 2D: векторная схема структуры клетки и фотосинтеза 🌿"
        else:
            prompt = (
                "Macro photography of a vibrant green plant leaf backlit by golden morning sunlight, "
                "visible detailed cellular veins and fresh morning water dewdrops, shallow depth of field, "
                "absolutely NO text, NO words, NO letters, NO labels, NO typography, NO diagrams, pure visual photography"
            )
            caption = "🎨 Биология в природе: фотосинтез и клеточная структура растений 🌿"
        return prompt, caption
    else:
        if is_2d:
            prompt = (
                f"A clean crisp 2D flat vector graphic educational illustration demonstrating {topic}, "
                "modern minimalist design, educational vector diagram, bold shapes, "
                "absolutely NO text, NO words, NO letters, NO labels, NO typography, pure visual vector scene"
            )
            caption = f"🎨 Схема в 2D по теме «{topic}» 🔬"
        else:
            prompt = (
                f"Realistic high quality educational photograph demonstrating the practical real-world application of {topic}, "
                "real world objects in action, natural lighting, professional photography, cinematic, 8k resolution, "
                "absolutely NO text, NO words, NO letters, NO labels, NO typography, NO diagrams, pure visual scene"
            )
            caption = f"🎨 Пример применения темы «{topic}» в реальной жизни 🔬"
        return prompt, caption


async def generate_contextual_image_prompt(
    user_query: str,
    recent_context: str = "",
    topic: str = "",
    subject: str = "Общее",
) -> tuple[str, str]:
    """Generates a dynamic visual prompt for Flux AI honoring user instructions, style, and conversation context."""
    effective_topic = topic or user_query
    try:
        from app.ai_router import FreeAIRouter

        router = FreeAIRouter()

        system_prompt = (
            "You are an expert educational visual prompt engineer for Flux AI image generation. "
            "Convert the user's educational request and conversational context into:\n"
            "1. An exact, vivid, highly detailed image prompt in English (60-120 words).\n"
            "2. A friendly, helpful Russian caption explaining the visual and its practical educational connection (1-2 sentences with relevant emojis).\n\n"
            "CRITICAL STYLE & CONTENT RULES:\n"
            "- Strictly obey user style: if user requests '2D', 'vector', 'flat illustration', 'схему', 'чертёж', 'blueprint', generate clean 2D vector graphic art with flat shapes and bold outlines!\n"
            "- If user requests photorealism, realistic photo, or real-life example without 2D, generate professional photography with cinematic lighting.\n"
            "- If user requests 'элементы кинематики / физики / стрелки': include graphic visual velocity arrows, acceleration vectors, motion paths, trajectory lines, coordinate grids.\n"
            "- Context resolution: accurately resolve conversational references like 'этот поезд', 'его', 'ту же тему' using the provided chat history.\n"
            "- ABSOLUTE RESTRICTION: absolutely NO text, NO words, NO letters, NO pseudo-words, NO typography, NO labels! Any vectors must be described visually as graphical colored arrows and lines without alphanumeric text.\n\n"
            "Respond ONLY in valid JSON format:\n"
            "{\n"
            '  "prompt": "<English Flux prompt>",\n'
            '  "caption": "<Russian caption with emoji>"\n'
            "}"
        )

        context_str = f"Контекст недавнего диалога:\n{recent_context}\n" if recent_context else ""
        user_input = (
            f"{context_str}"
            f"Текущий запрос пользователя: {user_query}\n"
            f"Тема: {effective_topic}\n"
            f"Предмет: {subject}"
        )

        raw = await asyncio.wait_for(
            router.chat_or_code(user_input, system_prompt=system_prompt, temperature=0.3),
            timeout=6.0,
        )
        clean_json = raw.strip()
        if "```" in clean_json:
            clean_json = re.sub(r"^```(?:json)?\s*", "", clean_json)
            clean_json = re.sub(r"\s*```$", "", clean_json)
        data = json.loads(clean_json)
        flux_prompt = data.get("prompt", "").strip()
        caption = data.get("caption", "").strip()
        if flux_prompt and caption:
            if "no text" not in flux_prompt.lower():
                flux_prompt += (
                    ", absolutely NO text, NO words, NO letters, NO labels, NO typography, "
                    "pure visual composition"
                )
            return flux_prompt, caption
    except Exception:
        pass

    return get_realistic_photo_prompt(user_query or effective_topic, subject)


def classify_visual_track(user_query: str, recent_context: str = "") -> str:
    """Classifies user image request into:
    - 'browser_screenshot': interactive web pages, simulations, or site captures
    - 'web_inspect': reading articles or inspecting web pages
    - 'web_image': explicit web image search
    - 'code': 2D diagrams, schematics, vector physics, coordinate axes, formulas, math graphs
    - 'flux': photorealistic photography, real-world examples, 3D artistic models
    """
    clean_query = user_query.lower()
    combined = f"{user_query} {recent_context}".lower()

    # Browser screenshot signals:
    if any(
        sig in clean_query
        for sig in (
            "скриншот сайта",
            "скриншот страницы",
            "зайди на сайт",
            "открой сайт",
            "сделай скриншот",
        )
    ):
        return "browser_screenshot"

    # Article reader signals:
    if any(
        sig in clean_query for sig in ("прочитай статью", "прочитай страницу", "разбери статью")
    ):
        return "web_inspect"

    # Explicit web search signals:
    if any(
        sig in clean_query
        for sig in (
            "найди фото",
            "поищи фото",
            "скачай фото",
            "найди картинку",
            "найди схему в интернете",
            "фото из интернета",
            "найди изображение",
        )
    ):
        return "web_image"

    # Explicit signals for technical code/diagram generation (Track 2 / Variant B):
    code_signals = (
        "2д",
        "2d",
        "схем",
        "вектор",
        "чертеж",
        "чертёж",
        "график",
        "диаграмм",
        "координат",
        "нарисуй",
        "изобрази",
        "инфографик",
        "элементы кинематики",
        "парабол",
        "силы",
        "траектори",
        "проекци",
        "формул",
        "геометр",
    )
    if any(sig in clean_query for sig in code_signals) or any(
        sig in combined for sig in ("2д", "2d", "вектор", "чертеж", "чертёж")
    ):
        return "code"

    # Explicit signals for real-world photorealism (Track 1 / Flux):
    flux_signals = (
        "реалистичн",
        "в жизни",
        "в реальности",
        "как выглядит",
        "настоящ",
        "3d фото",
        "снимок",
        "фотографи",
        "фото",
    )
    if any(sig in clean_query for sig in flux_signals):
        return "flux"

    # Default to code for educational precision
    return "code"


def execute_diagram_code(code: str, timeout: float = 6.0) -> bytes | None:
    """Executes Matplotlib diagram code in an isolated sandbox subprocess, returning PNG bytes."""
    if not code or not code.strip():
        return None

    try:
        proc = subprocess.run(
            [sys.executable, "-m", "app.diagram_runner"],
            input=code.encode("utf-8"),
            capture_output=True,
            timeout=timeout,
        )
        if proc.returncode == 0 and proc.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
            return proc.stdout
    except Exception:
        pass
    return None


# User diagram memory: user_id -> {"code": str, "topic": str, "timestamp": float}
_USER_DIAGRAM_CACHE: dict[str, dict[str, Any]] = {}


def get_last_diagram_code(user_id: str) -> str:
    """Returns the most recent diagram Python code for this user."""
    item = _USER_DIAGRAM_CACHE.get(user_id)
    return item["code"] if item else ""


def set_last_diagram_code(user_id: str, code: str, topic: str = ""):
    """Saves diagram code in session memory for future modifications."""
    if user_id and code:
        _USER_DIAGRAM_CACHE[user_id] = {
            "code": code,
            "topic": topic,
            "timestamp": time.time(),
        }


async def generate_dynamic_diagram(
    user_query: str,
    topic: str,
    subject: str = "Общее",
    recent_context: str = "",
    previous_code: str = "",
    is_modification: bool = False,
) -> tuple[bytes | None, str, str]:
    """Generates or modifies a dynamic 2D scientific diagram by prompting LLM for Python/Matplotlib code and executing it.
    Returns (png_bytes, caption, executed_code).
    """
    effective_topic = topic or user_query
    caption = (
        f"📐 Обновлённая 2D-схема: {effective_topic} (изменения применены)"
        if (previous_code or is_modification)
        else f"📐 2D-схема: {effective_topic} (точные векторы и параметры)"
    )

    try:
        from app.ai_router import FreeAIRouter

        router = FreeAIRouter()

        if previous_code and (
            is_modification
            or any(
                w in user_query.lower()
                for w in (
                    "добавь",
                    "поменяй",
                    "измени",
                    "сделай",
                    "перекрась",
                    "убери",
                    "дорисуй",
                    "а если",
                    "тормоз",
                    "красн",
                    "син",
                    "цвет",
                )
            )
        ):
            system_prompt = (
                "You are an expert scientific illustrator modifying an existing Python Matplotlib diagram.\n"
                "Here is the existing Python code of the diagram:\n"
                f"```python\n{previous_code}\n```\n\n"
                "YOUR TASK:\n"
                f"Modify the existing diagram to fulfill the user's request: '{user_query}'.\n"
                "Keep the clean academic aesthetic (off-white '#F8FAFC' background, '#FFFFFF' axes, no dark neon).\n"
                "Update colors, vectors, directions, objects, or formulas as requested by user.\n"
                "Output ONLY the updated executable Python code within ```python ... ``` or raw Python."
            )
        else:
            system_prompt = (
                "You are an expert scientific illustrator and Python developer using matplotlib.\n"
                "Create clean, beautiful, textbook-quality 2D educational diagrams (like Brilliant.org or university physics textbooks).\n"
                "Output ONLY executable Python code within ```python ... ``` or raw Python.\n\n"
                "CRITICAL STYLE & DESIGN RULES:\n"
                "1. ELEGANT ACADEMIC AESTHETIC (NO dark sci-fi neon, NO wireframe AI slop):\n"
                "   - Use clean, crisp light academic canvas: `fig, ax = plt.subplots(figsize=(10, 5.5), facecolor='#F8FAFC', dpi=150)`\n"
                "   - Axes background: `ax.set_facecolor('#FFFFFF')`\n"
                "   - Typography: deep, crisp slate `#0F172A` for titles and bold labels, `#334155` for regular labels, `#64748B` for units/subtitles.\n"
                "   - Grid: subtle `ax.grid(True, color='#E2E8F0', linestyle=':', alpha=0.7)` or `ax.axis('off')` if drawing a pure physical scene.\n"
                "2. PROFESSIONAL RESTRAINED PALETTE (NO screaming neon!):\n"
                "   - Primary objects / paths: `#2563EB` (Royal Blue) or `#1D4ED8`\n"
                "   - Velocity vector: `#059669` (Forest Emerald)\n"
                "   - Acceleration vector: `#D97706` (Warm Amber/Rust)\n"
                "   - Force / Friction / Tension: `#DC2626` (Deep Crimson) or `#7C3AED` (Purple)\n"
                "   - Ground / Tracks / Coordinates: `#475569` or `#64748B`\n"
                "3. DRAW CONCRETE PHYSICAL OBJECTS:\n"
                "   - If the user or topic specifies an object (e.g. train, car, pendulum, falling apple, inclined plane, circuit, atom):\n"
                "     You MUST draw that specific object in 2D using clean shapes (patches.FancyBboxPatch, patches.Rectangle, patches.Circle, patches.Polygon)!\n"
                "   - For a train: draw locomotive body, windows, wheels, track rails, with physical vectors attached showing motion.\n"
                "4. MATHEMATICALLY ACCURATE VECTORS & ARROWS:\n"
                "   - Draw clean vectors with `ax.annotate('', xy=..., xytext=..., arrowprops=dict(arrowstyle='->,head_width=0.35,head_length=0.5', color=..., lw=2.5))`\n"
                "   - Clearly label vectors with direction and magnitude.\n"
                "   - Use MathText formatting for formulas and variables: `$v_0$`, `$v(t) = v_0 + at$`, `$a$`, `$t^2$`, `$\\vec{v}$`, `$\\vec{a}$`.\n"
                "5. CLEAN CARD-STYLE FORMULA BANNER:\n"
                "   - At top or bottom, add a clean rounded banner for key formulas with soft fill `#F1F5F9`, border `#CBD5E1`, and text `#0F172A`.\n"
                "6. Do NOT call `plt.show()` or `plt.savefig()` — the sandbox runner handles rendering automatically.\n"
                "7. Output ONLY pure executable Python code."
            )

        context_str = f"Контекст недавнего диалога:\n{recent_context}\n" if recent_context else ""
        user_input = (
            f"{context_str}"
            f"Текущий запрос пользователя: {user_query}\n"
            f"Тема: {effective_topic}\n"
            f"Предмет: {subject}\n\n"
            "Напиши Python-код на matplotlib для создания точной, красивой и наглядной 2D-схемы."
        )

        raw_code = await asyncio.wait_for(
            router.chat_or_code(user_input, system_prompt=system_prompt, temperature=0.2),
            timeout=16.0,
        )

        clean_code = raw_code.strip()
        if "```" in clean_code:
            clean_code = re.sub(r"^```(?:python)?\s*", "", clean_code)
            clean_code = re.sub(r"\s*```$", "", clean_code)

        png_bytes = await asyncio.to_thread(execute_diagram_code, clean_code)
        if png_bytes:
            return png_bytes, caption, clean_code
    except Exception:
        pass

    # Fallback to rich Pillow template
    fallback_png = generate_infographic_png(effective_topic, subject)
    return fallback_png, caption, ""


async def generate_educational_image(
    user_query: str,
    topic: str,
    subject: str = "Общее",
    recent_context: str = "",
    previous_code: str = "",
    is_modification: bool = False,
) -> tuple[bytes, str, str, str]:
    """Adaptive Multi-Track Visual Engine:
    Routes requests across:
    - 'browser_screenshot': headless browser page/element capture
    - 'web_image': direct web/Wikimedia image search & verified download
    - 'flux': photorealism via Cloudflare AI (or web image search fallback)
    - 'code': dynamic sandboxed Matplotlib code execution
    Returns (image_bytes, caption, track, code_or_source).
    """
    track = classify_visual_track(user_query, recent_context)
    effective_topic = topic or user_query

    # If modifying an existing diagram, always stay on code track:
    if previous_code or is_modification:
        track = "code"

    # Track 3: Headless browser screenshot
    if track == "browser_screenshot":
        try:
            from app.playwright_capture import capture_page_or_element

            m_url = re.search(r"https?://[^\s]+", f"{user_query} {recent_context}")
            if m_url:
                target_url = m_url.group(0).rstrip(".,;)")
                shot = await capture_page_or_element(target_url, timeout_seconds=8.0)
                if shot:
                    caption = f"🌐 Скриншот страницы: {target_url}"
                    return shot, caption, "browser_screenshot", target_url
        except Exception:
            pass

    # Track 1: Direct Web Image Search & Download
    if track in ("web_image", "flux"):
        try:
            from app.web_image_search import download_verified_image, search_web_image

            clean_q = re.sub(
                r"^(?:скинь|найди|покажи|отправь|скачай)?\s*(?:пожалуйста)?\s*(?:реальное)?\s*(?:фото|картинку|изображение)?\s*(?:с|на тему|про|о)?\s*",
                "",
                user_query,
                flags=re.IGNORECASE,
            ).strip(" :.,;?")
            if not clean_q or len(clean_q) < 3:
                clean_q = effective_topic

            results = await search_web_image(clean_q, count=3)
            for res in results:
                img_bytes, mime, verified_url = await download_verified_image(
                    res["url"], timeout_seconds=6.0
                )
                if img_bytes:
                    source_title = res.get("title") or effective_topic
                    source_domain = res.get("source_domain") or "Wikimedia Commons"
                    caption = (
                        f"📸 {source_title}\n\n"
                        f"📌 Источник: {source_domain}\n"
                        f"🔗 {res.get('source_page', verified_url)}"
                    )
                    return img_bytes, caption, "web_image", verified_url
        except Exception:
            pass

    # Track 1 fallback: Cloudflare Flux
    if track == "flux" and os.getenv("CF_ACCOUNT_ID") and os.getenv("CF_API_TOKEN"):
        try:
            flux_prompt, caption = await generate_contextual_image_prompt(
                user_query=user_query,
                recent_context=recent_context,
                topic=effective_topic,
                subject=subject,
            )
            from app.ai_router import FreeAIRouter

            router = FreeAIRouter()
            photo_bytes = await router.generate_image(flux_prompt)
            if photo_bytes:
                return photo_bytes, caption, "flux", ""
        except Exception:
            pass

    # Track 4: Code generation (Matplotlib dynamic diagram in sandbox)
    code_bytes, caption, executed_code = await generate_dynamic_diagram(
        user_query=user_query,
        topic=effective_topic,
        subject=subject,
        recent_context=recent_context,
        previous_code=previous_code,
        is_modification=is_modification,
    )
    if code_bytes:
        return code_bytes, caption, "code", executed_code

    # Absolute fallback
    fallback_png = generate_infographic_png(effective_topic, subject)
    return fallback_png, caption, "code", ""

    # Absolute fallback
    fallback_png = generate_infographic_png(effective_topic, subject)
    return fallback_png, f"🎨 2D-схема: {effective_topic} 🔬", "code", ""
