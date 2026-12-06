"""High-resolution visual diagrams and infographics generator."""

import asyncio
import io
import json
import os
import re
import subprocess
import sys
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.patches as patches
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image, ImageDraw, ImageFont


def _get_font(size=20, bold=False):
    # Try standard system fonts, Matplotlib bundled DejaVu, or default fallback
    font_names = (
        ["arialbd.ttf", "calibrib.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf"]
        if bold
        else ["arial.ttf", "calibri.ttf", "segoeui.ttf", "DejaVuSans.ttf"]
    )
    mpl_font = os.path.join(
        matplotlib.get_data_path(),
        "fonts",
        "ttf",
        "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",
    )
    linux_font = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    )
    candidates = font_names + [mpl_font, linux_font]
    for name in candidates:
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


def render_multipanel_scientific_poster(
    topic: str,
    subject: str = "Физика",
    theme: str = "dark_slate",
    dpi: int = 300,
) -> bytes:
    """Generates publication-quality 300 DPI 4-panel scientific infographic poster using Matplotlib.

    Panel (0, 0): Function/Dependency curve with shaded region and math annotation.
    Panel (0, 1): 2D Vector force/field schematic with arrows and coordinate markers.
    Panel (1, 0): Energy states / phase trajectory / comparative balance.
    Panel (1, 1): Theoretical laws, constants, SI units and exam tips card.
    """
    is_dark = theme == "dark_slate"
    fig_bg = "#0B1329" if is_dark else "#F8FAFC"
    ax_bg = "#131C31" if is_dark else "#FFFFFF"
    text_primary = "#F8FAFC" if is_dark else "#0F172A"
    text_secondary = "#94A3B8" if is_dark else "#475569"
    accent_blue = "#38BDF8" if is_dark else "#2563EB"
    accent_green = "#34D399" if is_dark else "#059669"
    accent_amber = "#FBBF24" if is_dark else "#D97706"
    accent_purple = "#C084FC" if is_dark else "#7C3AED"
    grid_color = "#334155" if is_dark else "#E2E8F0"
    spine_color = "#475569" if is_dark else "#CBD5E1"

    fig, axes = plt.subplots(2, 2, figsize=(14, 9), dpi=dpi)
    fig.patch.set_facecolor(fig_bg)

    # Main Super Title
    fig.suptitle(
        f"НАУЧНАЯ ИНФОГРАФИКА: {topic.upper()}",
        fontsize=16,
        fontweight="bold",
        color=text_primary,
        y=0.98,
    )

    low = topic.lower()
    low_subj = subject.lower()
    is_chem = any(
        k in f"{low} {low_subj}"
        for k in ("хим", "реакци", "раствор", "электролиз", "кислот", "окислен")
    )
    is_bio = any(
        k in f"{low} {low_subj}"
        for k in ("биолог", "клетк", "фотосинтез", "днк", "генетик", "атф", "эволюц", "митоз")
    )

    # Apply universal styling to each subplot
    for ax in axes.flat:
        ax.set_facecolor(ax_bg)
        ax.tick_params(colors=text_secondary, labelsize=9)
        for sp in ax.spines.values():
            sp.set_color(spine_color)
            sp.set_linewidth(1.0)
        ax.grid(True, linestyle="--", alpha=0.3, color=grid_color)

    # -------------------------------------------------------------
    # Panel 1 (0, 0): Mathematical / Dynamic Dependency Curve
    # -------------------------------------------------------------
    ax1 = axes[0, 0]
    if is_chem:
        t_vals = np.linspace(0, 10, 100)
        p_vals = 1.0 - np.exp(-0.45 * t_vals)
        ax1.plot(
            t_vals,
            p_vals,
            color=accent_blue,
            linewidth=2.5,
            label=r"$[P](t) = [P]_\infty(1 - e^{-kt})$",
        )
        ax1.fill_between(t_vals, p_vals, color=accent_blue, alpha=0.15)
        ax1.set_title(
            "1. Кинетика накопления продукта реакции",
            fontsize=11,
            fontweight="bold",
            color=text_primary,
            pad=8,
        )
        ax1.set_xlabel("Время реакции t (с)", fontsize=9, color=text_secondary)
        ax1.set_ylabel("Концентрация [P] (моль/л)", fontsize=9, color=text_secondary)
        ax1.legend(loc="lower right", facecolor=ax_bg, edgecolor=spine_color)
    elif is_bio:
        s_vals = np.linspace(0, 10, 100)
        v_vals = (5.0 * s_vals) / (1.5 + s_vals)
        ax1.plot(
            s_vals,
            v_vals,
            color=accent_green,
            linewidth=2.5,
            label=r"$v = \frac{V_{\max}[S]}{K_m + [S]}$",
        )
        ax1.fill_between(s_vals, v_vals, color=accent_green, alpha=0.15)
        ax1.axhline(5.0, color=accent_amber, linestyle="--", linewidth=1.5, label=r"$V_{\max}$")
        ax1.set_title(
            "1. Ферментативная кинетика (Михаэлис-Ментен)",
            fontsize=11,
            fontweight="bold",
            color=text_primary,
            pad=8,
        )
        ax1.set_xlabel("Концентрация субстрата [S] (ммоль/л)", fontsize=9, color=text_secondary)
        ax1.set_ylabel("Скорость реакции v", fontsize=9, color=text_secondary)
        ax1.legend(loc="lower right", facecolor=ax_bg, edgecolor=spine_color)
    elif any(k in low for k in ("кулон", "заряд", "поле", "электростат")):
        r_vals = np.linspace(0.1, 2.0, 100)
        f_vals = 1.0 / (r_vals**2)
        ax1.plot(r_vals, f_vals, color=accent_blue, linewidth=2.5, label=r"$F(r) \sim 1/r^2$")
        ax1.fill_between(r_vals, f_vals, color=accent_blue, alpha=0.15)
        ax1.set_title(
            "1. Зависимость силы взаимодействия от расстояния",
            fontsize=11,
            fontweight="bold",
            color=text_primary,
            pad=8,
        )
        ax1.set_xlabel("Расстояние r (м)", fontsize=9, color=text_secondary)
        ax1.set_ylabel("Сила F (Н)", fontsize=9, color=text_secondary)
        ax1.legend(loc="upper right", facecolor=ax_bg, edgecolor=spine_color)
    elif any(k in low for k in ("гармон", "колебан", "маятник")):
        t = np.linspace(0, 4 * np.pi, 200)
        x = np.cos(t)
        ax1.plot(t, x, color=accent_blue, linewidth=2.5, label=r"$x(t) = A\cos(\omega t)$")
        ax1.fill_between(t, x, color=accent_blue, alpha=0.1)
        ax1.set_title(
            "1. Гармонические колебания координаты",
            fontsize=11,
            fontweight="bold",
            color=text_primary,
            pad=8,
        )
        ax1.set_xlabel("Время t (с)", fontsize=9, color=text_secondary)
        ax1.set_ylabel("Смещение x (м)", fontsize=9, color=text_secondary)
        ax1.legend(loc="upper right", facecolor=ax_bg, edgecolor=spine_color)
    else:
        # Default kinematics curve
        t_vals = np.linspace(0, 10, 100)
        v_vals = 2.0 + 1.5 * t_vals
        ax1.plot(t_vals, v_vals, color=accent_blue, linewidth=2.5, label=r"$v(t) = v_0 + at$")
        ax1.fill_between(t_vals, v_vals, color=accent_blue, alpha=0.15)
        ax1.set_title(
            "1. Закон изменения скорости движения",
            fontsize=11,
            fontweight="bold",
            color=text_primary,
            pad=8,
        )
        ax1.set_xlabel("Время t (с)", fontsize=9, color=text_secondary)
        ax1.set_ylabel("Скорость v (м/с)", fontsize=9, color=text_secondary)
        ax1.legend(loc="upper left", facecolor=ax_bg, edgecolor=spine_color)

    # -------------------------------------------------------------
    # Panel 2 (0, 1): Schematic Geometry / Reaction Profile / Energy Yield
    # -------------------------------------------------------------
    ax2 = axes[0, 1]
    if is_chem:
        x_rxn = np.linspace(0, 4, 100)
        # Energy barrier profile
        y_rxn = 1.0 + 2.5 * np.exp(-((x_rxn - 2.0) ** 2) / 0.4) - 0.5 * (x_rxn / 4.0)
        ax2.plot(x_rxn, y_rxn, color=accent_amber, linewidth=2.5, label="Профиль энергии")
        ax2.fill_between(x_rxn, y_rxn, color=accent_amber, alpha=0.1)
        ax2.set_title(
            "2. Энергетический профиль (Энергия активации Ea)",
            fontsize=11,
            fontweight="bold",
            color=text_primary,
            pad=8,
        )
        ax2.set_xlabel("Координата реакции", fontsize=9, color=text_secondary)
        ax2.set_ylabel("Потенциальная энергия E", fontsize=9, color=text_secondary)
        ax2.annotate(
            r"$E_a$",
            xy=(2.0, 3.4),
            xytext=(2.0, 3.9),
            arrowprops=dict(arrowstyle="->", color="#EF4444", lw=2.0),
            fontsize=10,
            fontweight="bold",
            color="#EF4444",
            ha="center",
        )
        ax2.legend(loc="upper right", facecolor=ax_bg, edgecolor=spine_color)
    elif is_bio:
        stages = ["Гликолиз", "Цикл Кребса", "Окисл. фосфор."]
        atp = [2, 2, 32]
        bars = ax2.bar(
            stages,
            atp,
            color=[accent_blue, accent_purple, accent_green],
            width=0.55,
            edgecolor=spine_color,
        )
        ax2.set_title(
            "2. Выход молекул АТФ при дыхании клетки",
            fontsize=11,
            fontweight="bold",
            color=text_primary,
            pad=8,
        )
        ax2.set_ylabel("Синтез АТФ (молекул)", fontsize=9, color=text_secondary)
        for bar in bars:
            yval = bar.get_height()
            ax2.text(
                bar.get_x() + bar.get_width() / 2.0,
                yval + 0.8,
                f"+{int(yval)}",
                ha="center",
                va="bottom",
                color=text_primary,
                fontsize=10,
                fontweight="bold",
            )
    else:
        ax2.set_xlim(-1.5, 1.5)
        ax2.set_ylim(-1.5, 1.5)
        ax2.set_aspect("equal")
        ax2.set_title(
            "2. Векторная схема взаимодействий",
            fontsize=11,
            fontweight="bold",
            color=text_primary,
            pad=8,
        )

        # Origin body / center
        circle_main = plt.Circle((0, 0), 0.35, color=accent_blue, alpha=0.3, zorder=2)
        ax2.add_patch(circle_main)
        ax2.plot(0, 0, "o", color=accent_blue, markersize=8)
        ax2.text(0, -0.05, r"$M$", color=text_primary, fontsize=11, fontweight="bold", ha="center")

        # Vector arrows
        ax2.annotate(
            "",
            xy=(1.1, 0),
            xytext=(0.35, 0),
            arrowprops=dict(arrowstyle="->", color=accent_green, lw=2.5),
        )
        ax2.text(
            0.8, 0.15, r"$\vec{F}_{\text{тяг}}$", color=accent_green, fontsize=11, fontweight="bold"
        )

        ax2.annotate(
            "",
            xy=(-1.1, 0),
            xytext=(-0.35, 0),
            arrowprops=dict(arrowstyle="->", color=accent_amber, lw=2.5),
        )
        ax2.text(
            -0.9, 0.15, r"$\vec{F}_{\text{тр}}$", color=accent_amber, fontsize=11, fontweight="bold"
        )

        ax2.annotate(
            "",
            xy=(0, 1.1),
            xytext=(0, 0.35),
            arrowprops=dict(arrowstyle="->", color=accent_purple, lw=2.5),
        )
        ax2.text(0.1, 0.8, r"$\vec{N}$", color=accent_purple, fontsize=11, fontweight="bold")

        ax2.annotate(
            "",
            xy=(0, -1.1),
            xytext=(0, -0.35),
            arrowprops=dict(arrowstyle="->", color="#EF4444", lw=2.5),
        )
        ax2.text(0.1, -0.8, r"$m\vec{g}$", color="#EF4444", fontsize=11, fontweight="bold")

    # -------------------------------------------------------------
    # Panel 3 (1, 0): Energy States / Equilibrium / Population Growth
    # -------------------------------------------------------------
    ax3 = axes[1, 0]
    if is_chem:
        temps = np.linspace(280, 400, 100)
        k_eq = np.exp(-1500.0 / temps) * 10
        ax3.plot(
            temps, k_eq, color=accent_purple, linewidth=2.5, label=r"$K_p(T) \sim e^{-\Delta H/RT}$"
        )
        ax3.fill_between(temps, k_eq, color=accent_purple, alpha=0.15)
        ax3.set_title(
            "3. Влияние температуры на константу равновесия",
            fontsize=11,
            fontweight="bold",
            color=text_primary,
            pad=8,
        )
        ax3.set_xlabel("Температура T (К)", fontsize=9, color=text_secondary)
        ax3.set_ylabel("Константа равновесия K_p", fontsize=9, color=text_secondary)
        ax3.legend(loc="upper left", facecolor=ax_bg, edgecolor=spine_color)
    elif is_bio:
        t_pop = np.linspace(0, 15, 100)
        pop = 100.0 / (1.0 + np.exp(-0.7 * (t_pop - 6.0)))
        ax3.plot(
            t_pop,
            pop,
            color=accent_blue,
            linewidth=2.5,
            label=r"$N(t) = \frac{K}{1 + e^{-r(t-t_0)}}$",
        )
        ax3.fill_between(t_pop, pop, color=accent_blue, alpha=0.12)
        ax3.axhline(
            100.0, color=accent_amber, linestyle=":", linewidth=1.5, label="Емкость среды K"
        )
        ax3.set_title(
            "3. Логистический рост популяции организмов",
            fontsize=11,
            fontweight="bold",
            color=text_primary,
            pad=8,
        )
        ax3.set_xlabel("Поколения / Время t", fontsize=9, color=text_secondary)
        ax3.set_ylabel("Численность особей N", fontsize=9, color=text_secondary)
        ax3.legend(loc="lower right", facecolor=ax_bg, edgecolor=spine_color)
    else:
        x_phase = np.linspace(-1.5, 1.5, 100)
        ep_vals = 0.5 * (x_phase**2)
        ek_vals = np.maximum(0, 1.125 - ep_vals)
        ax3.plot(
            x_phase, ep_vals, color=accent_amber, linewidth=2.2, label=r"$E_p(x) = \frac{kx^2}{2}$"
        )
        ax3.plot(
            x_phase,
            ek_vals,
            color=accent_green,
            linewidth=2.2,
            linestyle="--",
            label=r"$E_k(x)$",
        )
        ax3.axhline(
            1.125,
            color=accent_blue,
            linewidth=1.8,
            linestyle=":",
            label=r"$E_{\text{полн}} = \text{const}$",
        )
        ax3.fill_between(x_phase, ep_vals, alpha=0.1, color=accent_amber)
        ax3.set_title(
            "3. Энергетический баланс и законы сохранения",
            fontsize=11,
            fontweight="bold",
            color=text_primary,
            pad=8,
        )
        ax3.set_xlabel("Координата x (м)", fontsize=9, color=text_secondary)
        ax3.set_ylabel("Энергия E (Дж)", fontsize=9, color=text_secondary)
        ax3.legend(loc="upper center", facecolor=ax_bg, edgecolor=spine_color)

    # -------------------------------------------------------------
    # Panel 4 (1, 1): Fundamental Constants & Exam Checklist
    # -------------------------------------------------------------
    ax4 = axes[1, 1]
    ax4.axis("off")  # text-based card
    ax4.set_title(
        "4. Фундаментальный справочник и СИ",
        fontsize=11,
        fontweight="bold",
        color=text_primary,
        pad=8,
    )

    if is_chem:
        card_text = (
            "◆ КЛЮЧЕВЫЕ ЗАКОНЫ И УРАВНЕНИЯ ХИМИИ:\n"
            "• Энергия Гиббса: ΔG = ΔH - T · ΔS\n"
            "• Закон действующих масс: v = k · [A]ᵃ · [B]ᵇ\n"
            "• Уравнение Аррениуса: k = A · exp(-Ea / RT)\n\n"
            "◆ КОНСТАНТЫ И РАЗМЕРНОСТИ:\n"
            "• Газовая постоянная: R = 8.314 Дж/(моль·К)\n"
            "• Число Авогадро: N_A = 6.022·10²³ моль⁻¹\n"
            "• Постоянная Фарадея: F = 96 485 Кл/моль\n\n"
            "◆ ЭКЗАМЕНАЦИОННЫЙ ФОКУС:\n"
            "• Принцип Ле Шателье: экзотермическая реакция смещается влево при нагревании.\n"
            "• Катализатор снижает Ea, но не меняет ΔH и равновесие."
        )
    elif is_bio:
        card_text = (
            "◆ ФУНДАМЕНТАЛЬНЫЕ ЗАКОНЫ БИОЛОГИИ:\n"
            "• Центральная догма: ДНК → иРНК → Белок\n"
            "• Закон Харди-Вайнберга: p² + 2pq + q² = 1\n"
            "• Фотосинтез: 6CO₂ + 6H₂O + hν → C₆H₁₂O₆ + 6O₂\n\n"
            "◆ СТРУКТУРНЫЕ УРОВНИ И КЛЕТОЧНЫЙ БАЛАНС:\n"
            "• Выход дыхания: ~36-38 АТФ на 1 моль глюкозы\n"
            "• Гликолиз: цитоплазма, цикл Кребса: митохондрии\n\n"
            "◆ ЭКЗАМЕНАЦИОННЫЙ ФОКУС:\n"
            "• Транскрипция идет в ядре, трансляция — на рибосомах.\n"
            "• Митоз сохраняет плоидность (2n → 2n), мейоз редуцирует (2n → n)."
        )
    else:
        card_text = (
            "◆ КЛЮЧЕВЫЕ ЗАКОНЫ И ФОРМУЛЫ:\n"
            "• Векторное уравнение: ∑ F = m · a\n"
            "• Работа и энергия: A = ΔE = F · s · cos(α)\n"
            "• Импульс системы: p = m · v,  Δp = F · Δt\n\n"
            "◆ РАЗМЕРНОСТИ СИ И КОНСТАНТЫ:\n"
            "• Сила: [F] = Н = кг·м/с²\n"
            "• Энергия: [E] = Дж = Н·м\n"
            "• g ≈ 9.8 м/с²  |  c ≈ 3·10⁸ м/с\n\n"
            "◆ ЭКЗАМЕНАЦИОННЫЙ ФОКУС:\n"
            "• Всегда проецируйте силы на выбранные оси координат.\n"
            "• Учитывайте знак ускорения при торможении (a < 0)."
        )

    box_color = "#1E293B" if is_dark else "#F1F5F9"
    border_col = accent_blue
    ax4.text(
        0.05,
        0.95,
        card_text,
        transform=ax4.transAxes,
        fontsize=10,
        fontfamily="sans-serif",
        color=text_primary,
        verticalalignment="top",
        bbox=dict(
            boxstyle="round,pad=0.8",
            facecolor=box_color,
            edgecolor=border_col,
            linewidth=1.5,
        ),
    )

    plt.tight_layout(rect=[0, 0.02, 1, 0.95])

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, facecolor=fig.get_facecolor(), edgecolor="none")
    plt.close(fig)
    return buf.getvalue()


def generate_infographic_png(
    topic: str,
    subject: str = "Общее",
    multipanel: bool = False,
    theme: str = "dark_slate",
    dpi: int = 300,
) -> bytes:
    """Generate high-resolution 300 DPI PNG infographic using the textbook or multi-panel scientific engine."""
    low = topic.lower()
    if multipanel or any(
        k in low for k in ("мульти", "плакат", "постер", "графики и силы", "комплексн", "панел")
    ):
        return render_multipanel_scientific_poster(topic, subject=subject, theme=theme, dpi=dpi)

    from app.textbook_engine import generate_textbook_poster

    try:
        return generate_textbook_poster(topic, subject=subject, dpi=dpi)
    except Exception:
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
                "A clean crisp 2D vector graphic illustration of a modern sleek bullet train on tracks, "
                "minimalist flat design, clean background, bold geometric shapes, "
                "absolutely NO text, NO words, NO letters, NO labels, NO arrows, NO vectors, pure visual vector art"
            )
            caption = "🎨 Кинематика в 2D: скоростной поезд на рельсах 🚄"
        else:
            prompt = (
                "A sleek aerodynamic high-speed modern bullet train rapidly moving on railway tracks through scenic landscape, "
                "natural daylight, professional photography, dynamic motion, cinematic lighting, 8k resolution, crisp focus, "
                "absolutely NO text, NO words, NO letters, NO labels, NO typography, NO arrows, NO vectors, NO diagrams, pure visual photography"
            )
            caption = "🎨 Пример применения кинематики: скоростной поезд. Законы прямолинейного движения описывают его скорость, разгон и торможение 🚄"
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
            "- PURE AUTHENTIC PHOTOGRAPHY: Generate a crisp, realistic, professional photograph of the real-world object or natural phenomenon in action.\n"
            "- Context resolution: accurately resolve conversational references like 'этот поезд', 'его', 'ту же тему' using the provided chat history.\n"
            "- ABSOLUTE RESTRICTIONS:\n"
            "  1. Absolutely NO text, NO words, NO letters, NO numbers, NO labels, NO typography!\n"
            "  2. Absolutely NO arrows, NO vectors, NO trajectory lines, NO coordinate grids, NO artificial overlays, NO floating geometry, NO diagram elements! Diffusion models distort artificial arrows into chaotic slop. The photo must be a 100% natural, clean, real-world camera shot!\n\n"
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

    # Check explicit raw real-world photo / generated example requests first
    raw_photo_signals = (
        "реальное фото",
        "настоящее фото",
        "фото в жизни",
        "в реальности",
        "без формул",
        "примером применени",
        "пример применения",
    )
    is_raw_photo_request = any(sig in clean_query for sig in raw_photo_signals)

    # Explicit web search signals (unless user explicitly asked for a real-life/generated example):
    if not is_raw_photo_request and any(
        sig in clean_query
        for sig in (
            "найди фото",
            "скинь фото",
            "покажи фото",
            "поищи фото",
            "скачай фото",
            "найди картинку",
            "скинь картинку",
            "покажи картинку",
            "найди схему",
            "покажи схему",
            "найди схему в интернете",
            "фото из интернета",
            "найди изображение",
        )
    ):
        return "web_image"

    # Explanatory / educational signals: if present and NOT a raw photo request, route to code/textbook!
    educational_signals = (
        "объяснен",
        "объясни",
        "кинематик",
        "динамик",
        "закон",
        "строение",
        "структур",
        "принцип",
        "механизм",
        "фотосинтез",
        "формул",
        "вектор",
        "на примере",
        "с элементами",
    )
    has_educational_signal = any(sig in clean_query for sig in educational_signals)

    # 300 DPI Textbook poster signals:
    textbook_signals = (
        "300 dpi",
        "300dpi",
        "плакат",
        "постер",
        "выноск",
        "учебный плакат",
        "конспект с выносками",
        "строение клетки",
        "учебный конспект",
    )
    if any(sig in clean_query for sig in textbook_signals):
        return "textbook"

    if has_educational_signal and not is_raw_photo_request:
        if any(sig in clean_query for sig in ("инфографик", "плакат", "конспект", "строение")):
            return "textbook"
        return "code"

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

    # Explicit signals for real-world photorealism & AI generation (Track 1 / Flux):
    flux_signals = (
        "сгенерируй",
        "сгенерировать",
        "генерация фото",
        "нейронк",
        "искусственный интеллект",
        "арт",
        "реалистичн",
        "в жизни",
        "в реальности",
        "как выглядит",
        "настоящ",
        "3d фото",
        "снимок",
        "фотографи",
    )
    has_flux_signal = any(sig in clean_query for sig in flux_signals) or bool(
        re.search(r"\b(?:фото|картинк[уа]|изображени[ея])\b", clean_query)
    )
    if has_flux_signal:
        return "flux"

    # Default to code for educational precision
    return "code"


_SAFE_DIAGRAM_ENV_KEYS = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "TEMP",
    "TMP",
    "HOME",
    "USERPROFILE",
    "PYTHONPATH",
    "MPLCONFIGDIR",
)


def execute_diagram_code(code: str, timeout: float = 6.0) -> bytes | None:
    """Executes Matplotlib diagram code in an isolated sandbox subprocess, returning PNG bytes."""
    if not code or not code.strip():
        return None

    safe_env = {k: os.environ[k] for k in _SAFE_DIAGRAM_ENV_KEYS if k in os.environ}
    safe_env["MPLBACKEND"] = "Agg"

    try:
        proc = subprocess.run(
            [sys.executable, "-m", "app.diagram_runner"],
            input=code.encode("utf-8"),
            capture_output=True,
            timeout=timeout,
            env=safe_env,
        )
        if proc.returncode == 0 and proc.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
            return proc.stdout
        else:
            err_msg = proc.stderr.decode("utf-8", "replace").strip()
            if err_msg:
                print(f"[DiagramRunner Warning] Returncode {proc.returncode}:\n{err_msg}")
    except Exception as exc:
        print(f"[DiagramRunner Exception] {exc}")
    return None


def get_last_diagram_code(user_id: str) -> str:
    """Returns the most recent diagram Python code for this user."""
    from app.session_context import get_active_visual

    active = get_active_visual(user_id)
    return active.code if (active and active.code) else ""


def set_last_diagram_code(user_id: str, code: str, topic: str = ""):
    """Saves diagram code in durable session context for future modifications."""
    if user_id and code:
        from app.session_context import record_visual_artifact

        record_visual_artifact(
            user_id=user_id,
            visual_type="code",
            title=topic or "2D-схема",
            topic=topic or "2D-схема",
            code=code,
        )


def render_parametric_scene(
    topic: str, entity: str = "", color: str = "", user_query: str = ""
) -> bytes:
    """Renders a guaranteed, high-quality 2D physical diagram matching the requested entity and parameters.

    Used when dynamic LLM code execution encounters an error, ensuring the user gets the exact
    physical object (e.g. train, car, pendulum) with accurate vectors and formulas rather than an
    abstract graph.
    """
    fig, ax = plt.subplots(figsize=(10, 5.5), facecolor="#F8FAFC", dpi=150)
    ax.set_facecolor("#FFFFFF")
    q = f"{user_query} {topic} {entity}".lower()
    is_train = "поезд" in q or "вагон" in q or "локомотив" in q or entity == "поезд"

    # Color resolution
    if "красн" in q or color in ("red", "#DC2626"):
        body_color = "#DC2626"
        border_color = "#991B1B"
    elif "зелен" in q or color in ("green", "#059669"):
        body_color = "#059669"
        border_color = "#047857"
    elif "желт" in q or color in ("yellow", "#D97706"):
        body_color = "#D97706"
        border_color = "#B45309"
    elif "оранж" in q or color in ("orange", "#EA580C"):
        body_color = "#EA580C"
        border_color = "#C2410C"
    elif "фиолет" in q or color in ("purple", "#7C3AED"):
        body_color = "#7C3AED"
        border_color = "#6D28D9"
    elif "черн" in q or color in ("black", "#0F172A"):
        body_color = "#0F172A"
        border_color = "#020617"
    else:
        body_color = "#2563EB"
        border_color = "#1D4ED8"

    is_graph = (
        "график" in q
        or "колебан" in q
        or "синусоид" in q
        or "осциллятор" in q
        or entity in ("график", "осциллятор")
    )

    if is_graph:
        is_damped = "затухающ" in q or "затухан" in q or "декремент" in q
        if is_damped:
            t = np.linspace(0, 10, 600)
            delta = 0.35
            omega = 3.5
            A0 = 1.0
            y = A0 * np.exp(-delta * t) * np.cos(omega * t)
            y_env = A0 * np.exp(-delta * t)

            ax.plot(
                t,
                y,
                color=body_color,
                lw=2.5,
                label=r"$x(t) = A_0 e^{-\delta t} \cos(\omega t)$",
                zorder=4,
            )
            ax.plot(
                t,
                y_env,
                color="#94A3B8",
                linestyle="--",
                lw=1.5,
                label=r"$\pm A_0 e^{-\delta t}$ (огибающая)",
                zorder=3,
            )
            ax.plot(t, -y_env, color="#94A3B8", linestyle="--", lw=1.5, zorder=3)
            ax.fill_between(t, -y_env, y_env, color=body_color, alpha=0.07, zorder=2)
            banner_formula = r"Затухающие колебания:  $x(t) = A_0 e^{-\delta t} \cos(\omega t + \varphi_0)$   |   $\delta$ — затухание"
        else:
            t = np.linspace(0, 4 * np.pi, 500)
            y = np.cos(t)
            ax.plot(t, y, color=body_color, lw=2.5, label=r"$x(t) = A \cos(\omega_0 t)$", zorder=4)
            banner_formula = r"Гармонические колебания:  $x(t) = A \cos(\omega_0 t + \varphi_0)$   |   $T = \frac{2\pi}{\omega_0}$"

        ax.axhline(0, color="#64748B", lw=1.2, zorder=1)
        ax.set_xlabel("Время t, с", color="#334155", fontsize=11, weight="bold")
        ax.set_ylabel("Смещение x, м", color="#334155", fontsize=11, weight="bold")
        ax.grid(True, color="#E2E8F0", linestyle=":", alpha=0.8, zorder=1)
        ax.legend(
            loc="upper right", frameon=True, facecolor="#F8FAFC", edgecolor="#CBD5E1", fontsize=10
        )

        # Formula banner
        banner = patches.FancyBboxPatch(
            (0.5, 1.15),
            9.0,
            0.25,
            boxstyle="round,pad=0.08,rounding_size=0.1",
            facecolor="#F1F5F9",
            edgecolor="#CBD5E1",
            lw=1.5,
            zorder=5,
            transform=ax.get_xaxis_transform(),
        )
        ax.add_patch(banner)
        ax.text(
            5.0,
            1.27,
            banner_formula,
            fontsize=11,
            color="#0F172A",
            weight="bold",
            ha="center",
            va="center",
            transform=ax.get_xaxis_transform(),
        )
        ax.set_title(f"График: {topic}", fontsize=13, weight="bold", color="#0F172A", pad=28)
    elif is_train:
        # Rails & ground
        ax.plot([0, 10.5], [1.3, 1.3], color="#475569", lw=4, zorder=1)
        ax.plot([0, 10.5], [1.1, 1.1], color="#64748B", lw=2.5, zorder=1)
        for rx in np.linspace(0.5, 10.0, 15):
            ax.plot([rx, rx], [1.05, 1.35], color="#94A3B8", lw=1.5, zorder=1)

        # Train carriage
        train = patches.FancyBboxPatch(
            (1.2, 1.4),
            5.8,
            2.2,
            boxstyle="round,pad=0.1,rounding_size=0.3",
            facecolor=body_color,
            edgecolor=border_color,
            lw=2.5,
            zorder=3,
        )
        ax.add_patch(train)

        # Windows
        for wx in [1.9, 3.1, 4.3, 5.5]:
            w = patches.FancyBboxPatch(
                (wx, 2.2),
                0.85,
                0.85,
                boxstyle="round,pad=0.05,rounding_size=0.1",
                facecolor="#F8FAFC",
                edgecolor="#CBD5E1",
                lw=1.5,
                zorder=4,
            )
            ax.add_patch(w)

        # Wheels
        for cx in [2.2, 3.4, 4.6, 5.8]:
            ax.add_patch(
                patches.Circle(
                    (cx, 1.3), 0.35, facecolor="#1E293B", edgecolor="#0F172A", lw=2, zorder=5
                )
            )
            ax.add_patch(patches.Circle((cx, 1.3), 0.12, facecolor="#94A3B8", zorder=6))

        is_braking = "тормоз" in q or "замедл" in q

        # Velocity vector
        ax.annotate(
            "",
            xy=(8.4, 2.5),
            xytext=(7.2, 2.5),
            arrowprops=dict(arrowstyle="->,head_width=0.4,head_length=0.6", color="#059669", lw=3),
            zorder=7,
        )
        ax.text(
            8.5,
            2.5,
            r"$\vec{v}$ (скорость)",
            color="#059669",
            fontsize=12,
            weight="bold",
            va="center",
        )

        # Acceleration vector
        if is_braking:
            ax.annotate(
                "",
                xy=(6.0, 1.8),
                xytext=(7.2, 1.8),
                arrowprops=dict(
                    arrowstyle="->,head_width=0.4,head_length=0.6", color="#D97706", lw=3
                ),
                zorder=7,
            )
            ax.text(
                5.9,
                1.8,
                r"$\vec{a}$ (торможение)",
                color="#D97706",
                fontsize=12,
                weight="bold",
                va="center",
                ha="right",
            )
        else:
            ax.annotate(
                "",
                xy=(8.2, 1.8),
                xytext=(7.2, 1.8),
                arrowprops=dict(
                    arrowstyle="->,head_width=0.4,head_length=0.6", color="#D97706", lw=3
                ),
                zorder=7,
            )
            ax.text(
                8.3,
                1.8,
                r"$\vec{a}$ (ускорение)",
                color="#D97706",
                fontsize=12,
                weight="bold",
                va="center",
            )

        # Friction vector if requested
        if "трен" in q or "сил" in q:
            ax.annotate(
                "",
                xy=(0.6, 1.3),
                xytext=(1.8, 1.3),
                arrowprops=dict(
                    arrowstyle="->,head_width=0.35,head_length=0.5", color="#DC2626", lw=2.5
                ),
                zorder=7,
            )
            ax.text(
                0.5,
                1.55,
                r"$\vec{F}_{тр}$ (сила трения)",
                color="#DC2626",
                fontsize=11,
                weight="bold",
                va="center",
                ha="right",
            )

        # Coordinate axis
        ax.annotate(
            "",
            xy=(10.2, 0.7),
            xytext=(0.5, 0.7),
            arrowprops=dict(
                arrowstyle="->,head_width=0.3,head_length=0.5", color="#64748B", lw=1.5
            ),
            zorder=2,
        )
        ax.text(10.3, 0.7, "X", color="#64748B", fontsize=12, weight="bold", va="center")
    else:
        # General academic physics scene
        ax.plot([0, 10.5], [1.5, 1.5], color="#64748B", lw=2)
        box = patches.FancyBboxPatch(
            (3.0, 1.5),
            2.5,
            1.8,
            boxstyle="round,pad=0.1,rounding_size=0.2",
            facecolor=body_color,
            edgecolor=border_color,
            lw=2,
            zorder=3,
        )
        ax.add_patch(box)
        ax.text(
            4.25,
            2.4,
            "Тело m",
            color="white",
            fontsize=13,
            weight="bold",
            ha="center",
            va="center",
            zorder=4,
        )
        ax.annotate(
            "",
            xy=(7.0, 2.4),
            xytext=(5.7, 2.4),
            arrowprops=dict(arrowstyle="->,head_width=0.4,head_length=0.6", color="#059669", lw=3),
        )
        ax.text(7.1, 2.4, r"$\vec{v}$", color="#059669", fontsize=13, weight="bold", va="center")

    # Formula banner
    banner = patches.FancyBboxPatch(
        (0.8, 4.0),
        8.8,
        0.75,
        boxstyle="round,pad=0.08,rounding_size=0.15",
        facecolor="#F1F5F9",
        edgecolor="#CBD5E1",
        lw=1.5,
        zorder=3,
    )
    ax.add_patch(banner)
    ax.text(
        5.2,
        4.38,
        r"Формулы:  $v(t) = v_0 + at$   |   $s = v_0 t + \frac{at^2}{2}$   |   $v^2 - v_0^2 = 2as$",
        fontsize=12,
        color="#0F172A",
        weight="bold",
        ha="center",
        va="center",
    )

    ax.set_xlim(0, 10.5)
    ax.set_ylim(0.4, 4.9)
    ax.axis("off")

    buf = io.BytesIO()
    plt.savefig(
        buf,
        format="png",
        dpi=150,
        bbox_inches="tight",
        facecolor=fig.get_facecolor(),
        edgecolor="none",
    )
    plt.close("all")
    return buf.getvalue()


async def generate_dynamic_diagram(
    user_query: str,
    topic: str,
    subject: str = "Общее",
    recent_context: str = "",
    previous_code: str = "",
    is_modification: bool = False,
    visual_description: str = "",
    base_entity: str = "",
) -> tuple[bytes | None, str, str]:
    """Generates or modifies a dynamic 2D scientific diagram by prompting LLM for Python/Matplotlib code and executing it.
    Returns (png_bytes, caption, executed_code).
    """
    effective_topic = topic or user_query
    caption = (
        f"📐 Обновлённая 2D-схема: {effective_topic} (изменения применены)"
        if is_modification
        else f"📐 2D-схема: {effective_topic} (точные векторы и параметры)"
    )

    try:
        from app.ai_router import FreeAIRouter

        router = FreeAIRouter()

        if previous_code and is_modification:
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
        elif is_modification and (visual_description or base_entity):
            system_prompt = (
                "You are an expert scientific illustrator recreating and modifying a 2D scientific diagram in Python Matplotlib.\n"
                f"PREVIOUS VISUAL DESCRIPTION: {visual_description}\n"
                f"BASE ENTITY: {base_entity or 'physical object'}\n"
                f"USER REQUEST: '{user_query}'\n\n"
                "YOUR TASK:\n"
                f"Create an updated 2D Matplotlib diagram that faithfully represents the requested scene ('{user_query}').\n"
                f"If the user asks for a specific color (e.g. red train), draw the entity in that color ('#DC2626' for red, '#2563EB' for blue, '#059669' for green).\n"
                "Draw the concrete object with clean shapes (patches.FancyBboxPatch, patches.Circle, patches.Rectangle) and wheels/rails/parts.\n"
                "Draw mathematically accurate vectors (velocity v, acceleration a, friction force if requested) and coordinate axes.\n"
                "Include a clean card banner with relevant kinematic formulas.\n"
                "Output ONLY executable Python code within ```python ... ``` or raw Python."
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

        m_code = re.search(r"```(?:python)?\s*([\s\S]*?)```", raw_code)
        if m_code:
            clean_code = m_code.group(1).strip()
        else:
            clean_code = re.sub(r"^```(?:python)?\s*", "", raw_code.strip(), flags=re.IGNORECASE)
            clean_code = re.sub(r"\s*```$", "", clean_code).strip()

        png_bytes = await asyncio.to_thread(execute_diagram_code, clean_code)
        if png_bytes:
            return png_bytes, caption, clean_code
    except Exception as exc:
        print(f"[GenerateDynamicDiagram Exception] {exc}")

    # High-quality parametric fallback preserving the user's specific entity and parameters
    fallback_png = await asyncio.to_thread(
        render_parametric_scene,
        effective_topic,
        entity=base_entity,
        user_query=user_query,
    )
    return fallback_png, caption, ""


async def generate_educational_image(
    user_query: str,
    topic: str,
    subject: str = "Общее",
    recent_context: str = "",
    previous_code: str = "",
    is_modification: bool = False,
    user_id: str = "",
) -> tuple[bytes, str, str, str]:
    """Adaptive Multi-Track Visual Engine:
    Routes requests across:
    - 'browser_screenshot': headless browser page/element capture
    - 'web_image': direct web/Wikimedia image search & verified download
    - 'flux': photorealism via Cloudflare AI (or web image search fallback)
    - 'code': dynamic sandboxed Matplotlib code execution
    Returns (image_bytes, caption, track, code_or_source).
    """
    from app.session_context import (
        detect_visual_entity,
        resolve_contextual_query,
    )

    base_entity = detect_visual_entity(user_query, topic)
    visual_description = ""

    if user_id:
        ctx = resolve_contextual_query(user_query, user_id)
        if ctx["is_modification"]:
            is_modification = True
        if ctx["previous_code"] and not previous_code:
            previous_code = ctx["previous_code"]
        if not base_entity and ctx["base_entity"]:
            base_entity = ctx["base_entity"]
        visual_description = ctx["visual_description"]
        if ctx["resolved_topic"] and not topic:
            topic = ctx["resolved_topic"]

    track = classify_visual_track(user_query, recent_context)
    effective_topic = topic or user_query

    # If modifying an existing diagram/visual, always stay on code track:
    if is_modification:
        track = "code"

    # Track: 300 DPI Textbook poster with vector callouts and MathText
    if track == "textbook":
        try:
            from app.textbook_engine import generate_textbook_poster_async

            poster_bytes, caption = await generate_textbook_poster_async(
                topic=effective_topic,
                subject=subject,
                user_query=user_query,
                dpi=300,
            )
            if poster_bytes:
                return poster_bytes, caption, "textbook", ""
        except Exception:
            pass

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

    # Track 1: Photorealistic AI generation (Flux 1 Schnell via Cloudflare or Pollinations)
    if track == "flux":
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
                return photo_bytes, caption, "flux", flux_prompt
        except Exception:
            pass

    # Track 2: Direct Web Image Search & Download (or Flux fallback)
    if track in ("web_image", "flux"):
        try:
            from app.web_image_search import download_verified_image, search_web_image

            clean_q = re.sub(
                r"^(?:скинь|найди|покажи|отправь|скачай|сгенерируй)?\s*(?:пожалуйста)?\s*(?:реальное)?\s*(?:фото|картинку|изображение)?\s*(?:с|на тему|про|о)?\s*",
                "",
                user_query,
                flags=re.IGNORECASE,
            ).strip(" :.,;?")
            if not clean_q or len(clean_q) < 3:
                clean_q = effective_topic

            results = await search_web_image(clean_q, count=3)
            if not results and effective_topic and effective_topic != clean_q:
                results = await search_web_image(effective_topic, count=3)

            for res in results:
                try:
                    cached_bytes = res.get("_cached_png_bytes")
                    if isinstance(cached_bytes, (bytes, bytearray)) and len(cached_bytes) > 1000:
                        img_bytes = bytes(cached_bytes)
                    else:
                        img_bytes, mime, meta = await download_verified_image(
                            res["url"], timeout_seconds=10.0
                        )
                    if img_bytes:
                        source_title = res.get("title") or effective_topic
                        source_domain = res.get("source") or "Wikimedia Commons"
                        source_page = res.get("source_url") or res["url"]
                        caption = (
                            f"📸 {source_title}\n\n📌 Источник: {source_domain}\n🔗 {source_page}"
                        )
                        return img_bytes, caption, "web_image", res["url"]
                except Exception:
                    continue
        except Exception:
            pass

    # Track 1 secondary fallback: if web image failed and track was web_image, try Flux
    if track == "web_image":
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
                return photo_bytes, caption, "flux", flux_prompt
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
        visual_description=visual_description,
        base_entity=base_entity,
    )
    if code_bytes:
        return code_bytes, caption, "code", executed_code

    # Absolute fallback
    fallback_png = await asyncio.to_thread(
        render_parametric_scene,
        effective_topic,
        entity=base_entity,
        user_query=user_query,
    )
    return fallback_png, caption, "code", ""


# ===========================================================================
# Modern Publishing-Grade Structured HTML/CSS Infographics (Zero Emojis)
# ===========================================================================


def render_html_bar_composition(data: dict[str, Any], palette: dict[str, str] | None = None) -> str:
    """Renders an Economist/Cambridge-style stacked bar & metric composition."""
    pal = palette or {"primary": "#0F4C75", "accent": "#D97706", "soft_bg": "#F8FAFC"}
    primary = pal.get("primary", "#0F4C75")
    title = re.sub(r"[📊🔄⚖️⏱️🏛️⏳]", "", str(data.get("title", "Компонентный состав"))).strip()
    items = data.get("items", [])
    if not items:
        return ""

    raw_vals = []
    for it in items:
        try:
            raw_vals.append(max(0.0, float(it.get("value", 0))))
        except (ValueError, TypeError):
            raw_vals.append(10.0)
    total_val = sum(raw_vals) or 100.0

    bar_segments = []
    legend_items = []
    default_colors = [
        primary,
        "#0284C7",
        "#0D9488",
        pal.get("accent", "#D97706"),
        "#475569",
        "#94A3B8",
    ]

    for idx, (it, val) in enumerate(zip(items, raw_vals, strict=False)):
        norm_w = max(2.5, (val / total_val) * 100.0)
        pct = f"{val:.2f}%" if 0 < val < 1.0 else (f"{val:.1f}%" if val <= 100 else f"{val:g}")
        color = it.get("color") or default_colors[idx % len(default_colors)]
        label = it.get("label", f"Компонент {idx + 1}")
        desc = it.get("desc", "")

        bar_segments.append(
            f'<div style="width:{norm_w:.2f}%; background:{color}; height:100%; border-right:1px solid #FFFFFF;" title="{label}: {pct}"></div>'
        )
        legend_items.append(f"""
        <div style="display:flex; align-items:flex-start; gap:8px; padding:6px 9px; background:#F8FAFC; border:0.5pt solid #E2E8F0; border-radius:4px;">
            <div style="width:10px; height:10px; border-radius:2px; background:{color}; flex-shrink:0; margin-top:3px;"></div>
            <div style="min-width:0;">
                <div style="font-size:8.5pt; font-weight:700; color:#0F172A; line-height:1.25;">{label} <span style="color:{primary}; font-weight:800; margin-left:3px;">{pct}</span></div>
                {f'<div style="font-size:7.5pt; color:#475569; line-height:1.3; margin-top:2px;">{desc}</div>' if desc else ""}
            </div>
        </div>
        """)

    return f"""
    <div class="html-infographic-card" style="margin:6px 0 4px 0; padding:11px 14px; background:#FFFFFF; border:0.5pt solid #CBD5E1; border-top:2.5pt solid {primary}; border-radius:4px; text-align:left; break-inside:avoid;">
        <div style="display:flex; justify-content:space-between; align-items:baseline; margin-bottom:8px; padding-bottom:4px; border-bottom:0.5pt solid #E2E8F0;">
            <span style="font-size:9.5pt; font-weight:700; color:#0F172A;">{title}</span>
            <span style="font-size:6.8pt; font-weight:700; text-transform:uppercase; letter-spacing:0.06em; color:#64748B;">Структура и соотношение</span>
        </div>
        <div style="display:flex; width:100%; height:16px; border-radius:3px; overflow:hidden; background:#E2E8F0; margin-bottom:10px;">
            {"".join(bar_segments)}
        </div>
        <div style="display:grid; grid-template-columns:1fr 1fr; gap:6px;">
            {"".join(legend_items)}
        </div>
    </div>
    """


def render_html_vertical_layers(data: dict[str, Any], palette: dict[str, str] | None = None) -> str:
    """Renders a stratified vertical profile diagram (atmosphere, zones, hierarchy)."""
    pal = palette or {"primary": "#0F4C75", "accent": "#D97706", "soft_bg": "#F8FAFC"}
    primary = pal.get("primary", "#0F4C75")
    accent = pal.get("accent", "#D97706")
    title = re.sub(r"[📊🔄⚖️⏱️🏛️⏳]", "", str(data.get("title", "Вертикальная структура"))).strip()
    layers = data.get("layers", [])
    if not layers:
        return ""

    layer_rows = []
    default_bgs = ["#0F172A", primary, "#0369A1", "#0284C7", "#0D9488", "#475569"]

    for idx, lyr in enumerate(layers):
        bg = lyr.get("color") or default_bgs[idx % len(default_bgs)]
        name = lyr.get("name", f"Уровень {idx + 1}")
        alt = lyr.get("range", "")
        temp = lyr.get("temp", "")
        desc = lyr.get("desc", "")

        layer_rows.append(f"""
        <div style="display:flex; align-items:stretch; border:0.5pt solid #CBD5E1; border-radius:4px; overflow:hidden; background:#FFFFFF;">
            <div style="width:145px; background:{bg}; color:#FFFFFF; padding:6px 10px; display:flex; flex-direction:column; justify-content:center; flex-shrink:0;">
                <div style="font-size:8.5pt; font-weight:700; line-height:1.2;">{name}</div>
                {f'<div style="font-size:7.2pt; opacity:0.88; margin-top:2px; font-weight:500;">{alt}</div>' if alt else ""}
            </div>
            <div style="flex:1; padding:6px 10px; display:flex; align-items:center; justify-content:space-between; gap:8px;">
                <div style="font-size:8pt; color:#1E293B; line-height:1.32; flex:1;">{desc}</div>
                {f'<div style="font-size:7.5pt; font-weight:700; color:{accent}; background:#F8FAFC; border:0.5pt solid #E2E8F0; padding:2px 7px; border-radius:3px; white-space:nowrap; flex-shrink:0;">{temp}</div>' if temp else ""}
            </div>
        </div>
        """)

    return f"""
    <div class="html-infographic-card" style="margin:6px 0 4px 0; padding:11px 14px; background:#FFFFFF; border:0.5pt solid #CBD5E1; border-top:2.5pt solid {primary}; border-radius:4px; text-align:left; break-inside:avoid;">
        <div style="display:flex; justify-content:space-between; align-items:baseline; margin-bottom:8px; padding-bottom:4px; border-bottom:0.5pt solid #E2E8F0;">
            <span style="font-size:9.5pt; font-weight:700; color:#0F172A;">{title}</span>
            <span style="font-size:6.8pt; font-weight:700; text-transform:uppercase; letter-spacing:0.06em; color:#64748B;">Структурный профиль</span>
        </div>
        <div style="display:flex; flex-direction:column; gap:5px;">
            {"".join(layer_rows)}
        </div>
    </div>
    """


def render_html_process_flow(data: dict[str, Any], palette: dict[str, str] | None = None) -> str:
    """Renders a clean editorial multi-step mechanism / process flow diagram."""
    pal = palette or {"primary": "#0F4C75", "accent": "#D97706", "soft_bg": "#F8FAFC"}
    primary = pal.get("primary", "#0F4C75")
    accent = pal.get("accent", "#D97706")
    title = re.sub(r"[📊🔄⚖️⏱️🏛️⏳]", "", str(data.get("title", "Схема процесса"))).strip()
    steps = data.get("steps", [])
    if not steps:
        return ""

    step_cards = []
    total = len(steps)
    use_grid = total > 4

    for idx, st in enumerate(steps):
        s_num = f"{idx + 1:02d}"
        s_title = st.get("title", f"Этап {idx + 1}")
        s_desc = st.get("desc", "")
        arrow_html = (
            f'<div style="display:flex; align-items:center; justify-content:center; color:{accent}; font-weight:700; font-size:11pt; padding:0 2px; flex-shrink:0;">→</div>'
            if (not use_grid and idx < total - 1)
            else ""
        )

        step_cards.append(f"""
        <div style="flex:1; min-width:115px; background:#F8FAFC; border:0.5pt solid #CBD5E1; border-top:2pt solid {primary}; border-radius:4px; padding:7px 9px; display:flex; flex-direction:column;">
            <div style="font-size:7pt; font-weight:800; color:{primary}; letter-spacing:0.05em; margin-bottom:2px;">ЭТАП {s_num}</div>
            <div style="font-size:8.5pt; font-weight:700; color:#0F172A; line-height:1.22; margin-bottom:3px;">{s_title}</div>
            <div style="font-size:7.6pt; color:#475569; line-height:1.3;">{s_desc}</div>
        </div>
        {arrow_html}
        """)

    container_style = (
        "display:grid; grid-template-columns:repeat(3, 1fr); gap:6px;"
        if use_grid
        else "display:flex; align-items:stretch; gap:4px;"
    )

    return f"""
    <div class="html-infographic-card" style="margin:6px 0 4px 0; padding:11px 14px; background:#FFFFFF; border:0.5pt solid #CBD5E1; border-top:2.5pt solid {primary}; border-radius:4px; text-align:left; break-inside:avoid;">
        <div style="display:flex; justify-content:space-between; align-items:baseline; margin-bottom:8px; padding-bottom:4px; border-bottom:0.5pt solid #E2E8F0;">
            <span style="font-size:9.5pt; font-weight:700; color:#0F172A;">{title}</span>
            <span style="font-size:6.8pt; font-weight:700; text-transform:uppercase; letter-spacing:0.06em; color:#64748B;">Причинно-следственная схема</span>
        </div>
        <div style="{container_style}">
            {"".join(step_cards)}
        </div>
    </div>
    """


def render_html_comparison_cards(
    data: dict[str, Any], palette: dict[str, str] | None = None
) -> str:
    """Renders 2-3 side-by-side analytical comparison cards."""
    pal = palette or {"primary": "#0F4C75", "accent": "#D97706", "soft_bg": "#F8FAFC"}
    primary = pal.get("primary", "#0F4C75")
    accent = pal.get("accent", "#D97706")
    title = re.sub(r"[📊🔄⚖️⏱️🏛️⏳]", "", str(data.get("title", "Сравнительный анализ"))).strip()
    cards = data.get("cards", [])
    if not cards:
        return ""

    card_colors = [primary, "#0D9488", accent, "#334155"]
    card_blocks = []
    for idx, c in enumerate(cards[:3]):
        c_title = c.get("title", "")
        badge = c.get("badge", "")
        traits = c.get("traits", [])
        color = c.get("color") or card_colors[idx % len(card_colors)]

        bullets = "".join(
            f'<li style="margin-bottom:3px; font-size:7.8pt; color:#334155; line-height:1.32;">{t}</li>'
            for t in traits[:5]
        )

        card_blocks.append(f"""
        <div style="flex:1; min-width:150px; background:#F8FAFC; border:0.5pt solid #CBD5E1; border-top:2.5pt solid {color}; border-radius:4px; padding:8px 10px; display:flex; flex-direction:column;">
            <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:6px; margin-bottom:5px; padding-bottom:4px; border-bottom:0.5pt solid #E2E8F0;">
                <span style="font-size:8.8pt; font-weight:700; color:#0F172A; line-height:1.2;">{c_title}</span>
                {f'<span style="font-size:7pt; font-weight:700; color:{color}; background:#FFFFFF; border:0.5pt solid #CBD5E1; padding:1px 5px; border-radius:3px; white-space:nowrap;">{badge}</span>' if badge else ""}
            </div>
            <ul style="margin:0; padding-left:14px;">
                {bullets}
            </ul>
        </div>
        """)

    return f"""
    <div class="html-infographic-card" style="margin:6px 0 4px 0; padding:11px 14px; background:#FFFFFF; border:0.5pt solid #CBD5E1; border-top:2.5pt solid {primary}; border-radius:4px; text-align:left; break-inside:avoid;">
        <div style="display:flex; justify-content:space-between; align-items:baseline; margin-bottom:8px; padding-bottom:4px; border-bottom:0.5pt solid #E2E8F0;">
            <span style="font-size:9.5pt; font-weight:700; color:#0F172A;">{title}</span>
            <span style="font-size:6.8pt; font-weight:700; text-transform:uppercase; letter-spacing:0.06em; color:#64748B;">Сравнительная матрица</span>
        </div>
        <div style="display:flex; align-items:stretch; gap:8px;">
            {"".join(card_blocks)}
        </div>
    </div>
    """


def render_html_timeline(data: dict[str, Any], palette: dict[str, str] | None = None) -> str:
    """Renders a clean editorial chronological timeline."""
    pal = palette or {"primary": "#0F4C75", "accent": "#D97706", "soft_bg": "#F8FAFC"}
    primary = pal.get("primary", "#0F4C75")
    accent = pal.get("accent", "#D97706")
    title = re.sub(r"[📊🔄⚖️⏱️🏛️⏳]", "", str(data.get("title", "Хронологическая шкала"))).strip()
    events = data.get("events", [])
    if not events:
        return ""

    event_rows = []
    for ev in events[:6]:
        time_lbl = ev.get("time") or ev.get("year", "")
        ev_title = ev.get("title", "")
        desc = ev.get("desc", "")

        event_rows.append(f"""
        <div style="display:flex; align-items:flex-start; margin-bottom:6px; position:relative;">
            <div style="width:88px; font-size:8pt; font-weight:700; color:{primary}; padding-right:10px; text-align:right; flex-shrink:0; line-height:1.25;">
                {time_lbl}
            </div>
            <div style="width:8px; height:8px; border-radius:50%; background:{accent}; border:1.5px solid #FFFFFF; box-shadow:0 0 0 1px {primary}; margin-top:3px; flex-shrink:0; position:relative; z-index:2;"></div>
            <div style="flex:1; padding-left:10px;">
                <span style="font-size:8.5pt; font-weight:700; color:#0F172A;">{ev_title}.</span>
                {f'<span style="font-size:7.8pt; color:#475569; line-height:1.3; margin-left:4px;">{desc}</span>' if desc else ""}
            </div>
        </div>
        """)

    return f"""
    <div class="html-infographic-card" style="margin:6px 0 4px 0; padding:11px 14px; background:#FFFFFF; border:0.5pt solid #CBD5E1; border-top:2.5pt solid {primary}; border-radius:4px; text-align:left; break-inside:avoid;">
        <div style="display:flex; justify-content:space-between; align-items:baseline; margin-bottom:8px; padding-bottom:4px; border-bottom:0.5pt solid #E2E8F0;">
            <span style="font-size:9.5pt; font-weight:700; color:#0F172A;">{title}</span>
            <span style="font-size:6.8pt; font-weight:700; text-transform:uppercase; letter-spacing:0.06em; color:#64748B;">Хронология и этапы</span>
        </div>
        <div style="display:flex; flex-direction:column; position:relative;">
            <div style="position:absolute; left:91.5px; top:5px; bottom:8px; width:1px; background:#CBD5E1; z-index:1;"></div>
            {"".join(event_rows)}
        </div>
    </div>
    """


def render_html_infographic(
    kind: str, data: dict[str, Any], palette: dict[str, str] | None = None
) -> str:
    """Universal dispatcher for the 5 publishing-grade HTML/CSS infographics."""
    clean_k = (kind or "").strip().lower()
    if clean_k in ("bar_composition", "bar", "composition"):
        return render_html_bar_composition(data, palette)
    elif clean_k in ("vertical_layers", "layers", "strata"):
        return render_html_vertical_layers(data, palette)
    elif clean_k in ("process_flow", "flow", "cycle"):
        return render_html_process_flow(data, palette)
    elif clean_k in ("comparison_cards", "comparison", "cards"):
        return render_html_comparison_cards(data, palette)
    elif clean_k in ("timeline", "chronology"):
        return render_html_timeline(data, palette)
    return render_html_process_flow(data, palette)
