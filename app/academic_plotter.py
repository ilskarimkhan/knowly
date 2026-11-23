"""app/academic_plotter.py - High-Precision Vector Mathematical and Scientific Plotter.

Generates publication-grade, 200-300 DPI mathematical plots, trigonometric graphs,
unit circles, 3D stereometry wireframes, and physics/chemistry diagrams using
pure Object-Oriented Matplotlib (thread-safe, zero global state, zero memory leaks).
Designed to match the visual rigor of Cambridge CAIE and Claude Opus 5.5 exemplars.
"""

from __future__ import annotations

import io
import math
from typing import Any

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from app.plot_style import setup_math_axes

# ---------------------------------------------------------------------------
# Subject Color Accents for Plotting
# ---------------------------------------------------------------------------
PLOT_PALETTES: dict[str, dict[str, str]] = {
    "Математика": {
        "primary": "#1d4ed8",  # Sapphire blue
        "secondary": "#dc2626",  # Red accent
        "tertiary": "#059669",  # Emerald
        "accent": "#ea580c",  # Amber/Orange
        "grid": "#cbd5e1",
        "axis": "#475569",
        "text": "#0f172a",
        "fill": "#dbeafe",
    },
    "Физика": {
        "primary": "#4338ca",  # Deep Indigo
        "secondary": "#0284c7",  # Cyan
        "tertiary": "#ea580c",  # Amber/Orange
        "accent": "#f59e0b",
        "grid": "#cbd5e1",
        "axis": "#334155",
        "text": "#0f172a",
        "fill": "#e0e7ff",
    },
    "Биология": {
        "primary": "#059669",  # Forest Emerald
        "secondary": "#0d9488",  # Teal
        "tertiary": "#d97706",  # Amber
        "accent": "#ea580c",
        "grid": "#cbd5e1",
        "axis": "#334155",
        "text": "#064e3b",
        "fill": "#d1fae5",
    },
    "Химия": {
        "primary": "#7c3aed",  # Violet
        "secondary": "#2563eb",  # Blue
        "tertiary": "#e11d48",  # Rose
        "accent": "#db2777",
        "grid": "#cbd5e1",
        "axis": "#334155",
        "text": "#3b0764",
        "fill": "#ede9fe",
    },
    "General": {
        "primary": "#1e293b",
        "secondary": "#2563eb",
        "tertiary": "#059669",
        "accent": "#ea580c",
        "grid": "#cbd5e1",
        "axis": "#64748b",
        "text": "#0f172a",
        "fill": "#f1f5f9",
    },
}


def _get_palette(subject: str) -> dict[str, str]:
    return PLOT_PALETTES.get(subject, PLOT_PALETTES["General"])


def _fig_to_png_bytes(fig: Figure, dpi: int = 220) -> bytes:
    """Converts a Matplotlib Figure directly to PNG bytes without pyplot state."""
    buf = io.BytesIO()
    FigureCanvasAgg(fig)
    fig.savefig(buf, format="png", dpi=dpi, transparent=True, bbox_inches="tight", pad_inches=0.08)
    buf.seek(0)
    return buf.read()


# ---------------------------------------------------------------------------
# 1. Trigonometric Functions Plot (Waves & Transformations)
# ---------------------------------------------------------------------------
def plot_trigonometric_waves(
    wave_types: tuple[str, ...] = ("sin", "cos"),
    x_range: tuple[float, float] = (-2 * np.pi, 2 * np.pi),
    title: str | None = None,
    dpi: int = 220,
    lang: str = "ru",
) -> bytes:
    """Renders y = sin(x), cos(x), or tan(x) with exact pi-based radian ticks."""
    if not title:
        title = (
            "Тригонометриялық функциялардың графиктері"
            if lang == "kz"
            else "Графики тригонометрических функций"
        )
    pal = _get_palette("Математика")
    fig = Figure(figsize=(6.4, 3.2), dpi=dpi)
    ax = fig.add_subplot(111)

    x = np.linspace(x_range[0], x_range[1], 1200)

    if "sin" in wave_types:
        y_sin = np.sin(x)
        ax.plot(x, y_sin, label=r"$y = \sin(x)$", color=pal["primary"], lw=2.0)

    if "cos" in wave_types:
        y_cos = np.cos(x)
        ax.plot(x, y_cos, label=r"$y = \cos(x)$", color=pal["secondary"], lw=1.8, linestyle="--")

    if "tan" in wave_types:
        y_tan = np.tan(x)
        # Mask out asymptotic jumps
        y_tan[:-1][np.diff(y_tan) < 0] = np.nan
        ax.plot(x, y_tan, label=r"$y = \tan(x)$", color=pal["tertiary"], lw=1.5, linestyle="-.")
        ax.set_ylim(-3.5, 3.5)
    else:
        ax.set_ylim(-1.5, 1.5)

    # Radian axis ticks
    ticks = [
        -2 * np.pi,
        -1.5 * np.pi,
        -np.pi,
        -0.5 * np.pi,
        0,
        0.5 * np.pi,
        np.pi,
        1.5 * np.pi,
        2 * np.pi,
    ]
    tick_labels = [
        r"$-2\pi$",
        r"$-\frac{3\pi}{2}$",
        r"$-\pi$",
        r"$-\frac{\pi}{2}$",
        r"$0$",
        r"$\frac{\pi}{2}$",
        r"$\pi$",
        r"$\frac{3\pi}{2}$",
        r"$2\pi$",
    ]
    ax.set_xticks(ticks)
    ax.set_xticklabels(tick_labels, fontsize=9, color=pal["text"])

    ax.axhline(0, color=pal["axis"], lw=0.9)
    ax.axvline(0, color=pal["axis"], lw=0.9)
    ax.grid(True, linestyle=":", alpha=0.55, color=pal["grid"])

    x_lbl = "Бұрыш (радиан, x)" if lang == "kz" else "Угол (радианы, x)"
    y_lbl = "Функция мәні f(x)" if lang == "kz" else "Значение функции f(x)"
    ax.set_xlabel(x_lbl, fontsize=9, color=pal["axis"], labelpad=4)
    ax.set_ylabel(y_lbl, fontsize=9, color=pal["axis"], labelpad=4)

    ax.set_title(title, fontsize=10.5, fontweight="bold", color=pal["text"], pad=8)
    ax.legend(
        loc="upper right", frameon=True, facecolor="#ffffff", edgecolor=pal["grid"], fontsize=8.5
    )

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


# ---------------------------------------------------------------------------
# 2. Unit Circle Plot (Тригонометриялық бірлік шеңбер)
# ---------------------------------------------------------------------------
def plot_unit_circle(
    highlight_angles: tuple[int, ...] = (0, 30, 45, 60, 90, 180, 270),
    title: str | None = None,
    dpi: int = 220,
    lang: str = "ru",
) -> bytes:
    """Renders a clean unit circle with sine/cosine projections and radian angles."""
    pal = _get_palette("Математика")
    if not title:
        title = (
            "Бірлік тригонометриялық шеңбер"
            if lang == "kz"
            else "Единичная тригонометрическая окружность"
        )
    fig = Figure(figsize=(4.8, 4.4), dpi=dpi)
    ax = fig.add_subplot(111)

    # Circle outline
    theta = np.linspace(0, 2 * np.pi, 600)
    ax.plot(np.cos(theta), np.sin(theta), color=pal["primary"], lw=2.0)

    # Coordinate axes
    ax.axhline(0, color=pal["axis"], lw=1.0)
    ax.axvline(0, color=pal["axis"], lw=1.0)
    ax.grid(True, linestyle=":", alpha=0.45, color=pal["grid"])

    # Highlight alpha = 45 deg triangle projection
    alpha_rad = np.pi / 4.0
    px, py = np.cos(alpha_rad), np.sin(alpha_rad)

    # Triangle fill
    ax.fill([0, px, px, 0], [0, 0, py, 0], color=pal["fill"], alpha=0.6)
    ax.plot([0, px], [0, py], color=pal["secondary"], lw=2.0)
    ax.plot([px, px], [0, py], color=pal["tertiary"], lw=1.5, linestyle="--")
    ax.plot([0, px], [0, 0], color=pal["primary"], lw=2.0)

    # Labels for projections
    cos_lbl = r"$\cos\alpha$" if lang == "kz" else r"$\cos\alpha$"
    sin_lbl = r"$\sin\alpha$" if lang == "kz" else r"$\sin\alpha$"
    ax.text(
        px / 2.0,
        -0.12,
        cos_lbl,
        ha="center",
        va="center",
        color=pal["primary"],
        fontsize=9.5,
        fontweight="bold",
    )
    ax.text(
        px + 0.08,
        py / 2.0,
        sin_lbl,
        ha="left",
        va="center",
        color=pal["tertiary"],
        fontsize=9.5,
        fontweight="bold",
    )
    ax.text(
        px + 0.04,
        py + 0.04,
        r"$P(\cos\alpha, \sin\alpha)$",
        color=pal["text"],
        fontsize=9,
        fontweight="bold",
    )

    # Arc for angle alpha
    arc_theta = np.linspace(0, alpha_rad, 50)
    ax.plot(0.25 * np.cos(arc_theta), 0.25 * np.sin(arc_theta), color=pal["secondary"], lw=1.5)
    ax.text(
        0.32 * math.cos(alpha_rad / 2),
        0.32 * math.sin(alpha_rad / 2),
        r"$\alpha$",
        fontsize=9.5,
        color=pal["secondary"],
    )

    # Notable angles markers
    for deg in (0, 90, 180, 270):
        rad = np.radians(deg)
        x_m, y_m = np.cos(rad), np.sin(rad)
        ax.plot(x_m, y_m, "o", color=pal["primary"], markersize=4)

    ax.text(1.05, 0.05, r"$0, 2\pi$", fontsize=8.5, color=pal["text"])
    ax.text(-0.02, 1.08, r"$\frac{\pi}{2}$", fontsize=9, ha="center", color=pal["text"])
    ax.text(-1.22, 0.05, r"$\pi$", fontsize=9, color=pal["text"])
    ax.text(-0.02, -1.22, r"$\frac{3\pi}{2}$", fontsize=9, ha="center", color=pal["text"])

    ax.set_xlim(-1.35, 1.35)
    ax.set_ylim(-1.35, 1.35)
    ax.set_aspect("equal")

    x_axis_title = "cos (x-осі)" if lang == "kz" else "Ось cos (X)"
    y_axis_title = "sin (y-осі)" if lang == "kz" else "Ось sin (Y)"
    ax.set_xlabel(x_axis_title, fontsize=8.5, color=pal["axis"])
    ax.set_ylabel(y_axis_title, fontsize=8.5, color=pal["axis"])
    ax.set_title(title, fontsize=10.5, fontweight="bold", color=pal["text"], pad=8)

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


# ---------------------------------------------------------------------------
# 2a. Parametric Trigonometric Archetype Generators
# ---------------------------------------------------------------------------
def plot_unit_circle_angles(
    title: str | None = None,
    dpi: int = 220,
    lang: str = "ru",
) -> bytes:
    """Renders a 4.2x4.2 square unit circle with all canonical radian and degree angle points."""
    pal = _get_palette("Математика")
    if not title:
        title = (
            "Бірлік шеңбердегі стандартты бұрыштар"
            if lang == "kz"
            else "Стандартные углы на единичной окружности"
        )
    fig = Figure(figsize=(4.2, 4.2), dpi=dpi)
    ax = fig.add_subplot(111)

    theta = np.linspace(0, 2 * np.pi, 500)
    ax.plot(np.cos(theta), np.sin(theta), color=pal["primary"], lw=2.0)
    ax.axhline(0, color=pal["axis"], lw=0.9)
    ax.axvline(0, color=pal["axis"], lw=0.9)
    ax.grid(True, linestyle=":", alpha=0.45, color=pal["grid"])

    angles = [
        (0, r"$0$", (0.12, 0.05)),
        (30, r"$\frac{\pi}{6}$", (0.08, 0.06)),
        (45, r"$\frac{\pi}{4}$", (0.08, 0.06)),
        (60, r"$\frac{\pi}{3}$", (0.06, 0.08)),
        (90, r"$\frac{\pi}{2}$", (0.05, 0.12)),
        (120, r"$\frac{2\pi}{3}$", (-0.15, 0.08)),
        (135, r"$\frac{3\pi}{4}$", (-0.18, 0.06)),
        (150, r"$\frac{5\pi}{6}$", (-0.18, 0.04)),
        (180, r"$\pi$", (-0.22, 0.05)),
        (210, r"$\frac{7\pi}{6}$", (-0.20, -0.08)),
        (225, r"$\frac{5\pi}{4}$", (-0.18, -0.12)),
        (240, r"$\frac{4\pi}{3}$", (-0.14, -0.15)),
        (270, r"$\frac{3\pi}{2}$", (0.05, -0.18)),
        (300, r"$\frac{5\pi}{3}$", (0.06, -0.15)),
        (315, r"$\frac{7\pi}{4}$", (0.08, -0.12)),
        (330, r"$\frac{11\pi}{6}$", (0.10, -0.08)),
    ]

    for deg, rad_lbl, (ox, oy) in angles:
        rad = np.radians(deg)
        x = np.cos(rad)
        y = np.sin(rad)
        ax.plot([0, x], [0, y], color=pal["grid"], lw=0.6, linestyle="--")
        ax.plot(x, y, "o", color=pal["secondary"], markersize=3.5)
        ax.text(x + ox, y + oy, rad_lbl, fontsize=7.5, color=pal["text"], ha="center", va="center")

    ax.set_xlim(-1.45, 1.55)
    ax.set_ylim(-1.45, 1.55)
    ax.set_aspect("equal")
    x_lbl = "cos (x)" if lang == "kz" else "cos (x)"
    y_lbl = "sin (y)" if lang == "kz" else "sin (y)"
    ax.set_xlabel(x_lbl, fontsize=8, color=pal["axis"], labelpad=2)
    ax.set_ylabel(y_lbl, fontsize=8, color=pal["axis"], labelpad=2)
    ax.set_title(title, fontsize=9.5, fontweight="bold", color=pal["text"], pad=6)

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


def plot_quadrant_signs(
    title: str | None = None,
    dpi: int = 220,
    lang: str = "ru",
) -> bytes:
    """Renders a 4.2x4.2 square diagram showing signs of sin, cos, tg, ctg across quadrants I-IV."""
    pal = _get_palette("Математика")
    if not title:
        title = (
            "Ширектер бойынша функциялар таңбалары"
            if lang == "kz"
            else "Знаки тригонометрических функций по четвертям"
        )
    fig = Figure(figsize=(4.2, 4.2), dpi=dpi)
    ax = fig.add_subplot(111)

    # Shaded backgrounds for the 4 quadrants
    ax.fill_between([0, 1.5], 0, 1.5, color="#eff6ff", alpha=0.9)
    ax.fill_between([-1.5, 0], 0, 1.5, color="#fef2f2", alpha=0.9)
    ax.fill_between([-1.5, 0], -1.5, 0, color="#f0fdf4", alpha=0.9)
    ax.fill_between([0, 1.5], -1.5, 0, color="#fffbeb", alpha=0.9)

    ax.axhline(0, color=pal["axis"], lw=1.2)
    ax.axvline(0, color=pal["axis"], lw=1.2)
    ax.grid(False)

    q_labels = {
        "I": "I ширек" if lang == "kz" else "I четверть",
        "II": "II ширек" if lang == "kz" else "II четверть",
        "III": "III ширек" if lang == "kz" else "III четверть",
        "IV": "IV ширек" if lang == "kz" else "IV четверть",
    }

    quads = [
        (
            0.75,
            0.75,
            q_labels["I"],
            r"$\sin > 0$"
            + "\n"
            + r"$\cos > 0$"
            + "\n"
            + r"$\operatorname{tg} > 0, \operatorname{ctg} > 0$",
            "#1d4ed8",
        ),
        (
            -0.75,
            0.75,
            q_labels["II"],
            r"$\sin > 0$"
            + "\n"
            + r"$\cos < 0$"
            + "\n"
            + r"$\operatorname{tg} < 0, \operatorname{ctg} < 0$",
            "#dc2626",
        ),
        (
            -0.75,
            -0.75,
            q_labels["III"],
            r"$\sin < 0$"
            + "\n"
            + r"$\cos < 0$"
            + "\n"
            + r"$\operatorname{tg} > 0, \operatorname{ctg} > 0$",
            "#15803d",
        ),
        (
            0.75,
            -0.75,
            q_labels["IV"],
            r"$\sin < 0$"
            + "\n"
            + r"$\cos > 0$"
            + "\n"
            + r"$\operatorname{tg} < 0, \operatorname{ctg} < 0$",
            "#b45309",
        ),
    ]

    for cx, cy, q_name, q_signs, color in quads:
        ax.text(cx, cy + 0.35, q_name, fontsize=8.5, fontweight="bold", color=color, ha="center")
        ax.text(cx, cy - 0.15, q_signs, fontsize=7.5, color="#1e293b", ha="center", va="center")

    ax.set_xlim(-1.5, 1.5)
    ax.set_ylim(-1.5, 1.5)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_title(title, fontsize=9.5, fontweight="bold", color=pal["text"], pad=6)

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


def plot_pythagorean_identity(
    title: str | None = None,
    dpi: int = 220,
    lang: str = "ru",
) -> bytes:
    """Renders a 4.2x4.2 square diagram illustrating sin^2 alpha + cos^2 alpha = 1 via right triangle."""
    pal = _get_palette("Математика")
    if not title:
        title = (
            r"Негізгі тепе-теңдік: $\sin^2\alpha + \cos^2\alpha = 1$"
            if lang == "kz"
            else r"Основное тождество: $\sin^2\alpha + \cos^2\alpha = 1$"
        )
    fig = Figure(figsize=(4.2, 4.2), dpi=dpi)
    ax = fig.add_subplot(111)

    theta = np.linspace(0, np.pi / 2, 200)
    ax.plot(np.cos(theta), np.sin(theta), color=pal["primary"], lw=2.0)
    ax.axhline(0, color=pal["axis"], lw=0.9)
    ax.axvline(0, color=pal["axis"], lw=0.9)

    alpha_rad = np.radians(38)
    px = np.cos(alpha_rad)
    py = np.sin(alpha_rad)

    # Shaded right triangle
    ax.fill([0, px, px, 0], [0, 0, py, 0], color=pal["fill"], alpha=0.7)
    ax.plot([0, px], [0, 0], color=pal["primary"], lw=2.2, label=r"$|\cos\alpha|$")
    ax.plot([px, px], [0, py], color=pal["secondary"], lw=2.2, label=r"$|\sin\alpha|$")
    ax.plot([0, px], [0, py], color=pal["tertiary"], lw=2.0, label=r"$R = 1$")

    # Right angle marker
    sq_size = 0.08
    ax.plot([px - sq_size, px - sq_size, px], [0, sq_size, sq_size], color=pal["axis"], lw=1.0)

    # Labels
    ax.text(
        px / 2,
        -0.12,
        r"$\cos\alpha$",
        fontsize=8.5,
        color=pal["primary"],
        ha="center",
        fontweight="bold",
    )
    ax.text(
        px + 0.08,
        py / 2,
        r"$\sin\alpha$",
        fontsize=8.5,
        color=pal["secondary"],
        va="center",
        fontweight="bold",
    )
    ax.text(
        px / 2 - 0.08,
        py / 2 + 0.08,
        r"$1$",
        fontsize=9,
        color=pal["tertiary"],
        fontweight="bold",
    )

    # Arc for alpha
    arc = np.linspace(0, alpha_rad, 40)
    ax.plot(0.22 * np.cos(arc), 0.22 * np.sin(arc), color=pal["text"], lw=1.0)
    ax.text(
        0.28 * np.cos(alpha_rad / 2),
        0.28 * np.sin(alpha_rad / 2),
        r"$\alpha$",
        fontsize=8.5,
        color=pal["text"],
    )

    ax.set_xlim(-0.15, 1.25)
    ax.set_ylim(-0.15, 1.25)
    ax.set_aspect("equal")
    ax.set_title(title, fontsize=9.5, fontweight="bold", color=pal["text"], pad=6)
    ax.legend(loc="upper left", fontsize=7.5, frameon=True)

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


def plot_reduction_mnemonic(
    title: str | None = None,
    dpi: int = 220,
    lang: str = "ru",
) -> bytes:
    """Renders a 4.2x4.2 square diagram illustrating the horse mnemonic rule for reduction formulas."""
    pal = _get_palette("Математика")
    if not title:
        title = (
            "Келтіру формулалары («ат ережесі»)"
            if lang == "kz"
            else "Правило приведения («правило лошади»)"
        )
    fig = Figure(figsize=(4.2, 4.2), dpi=dpi)
    ax = fig.add_subplot(111)

    theta = np.linspace(0, 2 * np.pi, 300)
    ax.plot(np.cos(theta), np.sin(theta), color="#cbd5e1", lw=1.2, linestyle=":")
    ax.axhline(0, color=pal["axis"], lw=1.1)
    ax.axvline(0, color=pal["axis"], lw=1.1)

    # Vertical axis points: pi/2, 3pi/2
    ax.plot([0, 0], [1, -1], "o", color="#dc2626", markersize=5)
    ax.annotate(
        "",
        xy=(0, 1.25),
        xytext=(0, -1.25),
        arrowprops=dict(arrowstyle="<->", color="#dc2626", lw=2.0),
    )
    ax.text(0.08, 1.05, r"$\frac{\pi}{2}$", fontsize=9, color="#dc2626", fontweight="bold")
    ax.text(0.08, -1.15, r"$\frac{3\pi}{2}$", fontsize=9, color="#dc2626", fontweight="bold")

    # Horizontal axis points: pi, 2pi
    ax.plot([-1, 1], [0, 0], "o", color="#1d4ed8", markersize=5)
    ax.annotate(
        "",
        xy=(1.3, 0),
        xytext=(-1.3, 0),
        arrowprops=dict(arrowstyle="<->", color="#1d4ed8", lw=2.0),
    )
    ax.text(-1.18, 0.08, r"$\pi$", fontsize=9, color="#1d4ed8", fontweight="bold")
    ax.text(1.08, 0.08, r"$2\pi$", fontsize=9, color="#1d4ed8", fontweight="bold")

    # Explanation boxes
    box_vert = (
        "Тік ось (Oy):\nКивок: «ИӘ»\nФункция өзгереді:\n"
        + r"$\sin \leftrightarrow \cos$"
        + "\n"
        + r"$\operatorname{tg} \leftrightarrow \operatorname{ctg}$"
        if lang == "kz"
        else "Вертикаль (Oy):\nКивок: «ДА»\nФункция меняется:\n"
        + r"$\sin \leftrightarrow \cos$"
        + "\n"
        + r"$\operatorname{tg} \leftrightarrow \operatorname{ctg}$"
    )
    ax.text(
        0.8,
        0.9,
        box_vert,
        fontsize=7,
        color="#dc2626",
        bbox=dict(boxstyle="round,pad=0.3", facecolor="#fef2f2", edgecolor="#fca5a5", lw=0.8),
        ha="center",
    )

    box_horiz = (
        "Көлденең (Ox):\nШайқау: «ЖОҚ»\nФункция\nсақталады!"
        if lang == "kz"
        else "Горизонталь (Ox):\nЖест: «НЕТ»\nФункция\nсохраняется!"
    )
    ax.text(
        -0.8,
        -0.9,
        box_horiz,
        fontsize=7,
        color="#1d4ed8",
        bbox=dict(boxstyle="round,pad=0.3", facecolor="#eff6ff", edgecolor="#93c5fd", lw=0.8),
        ha="center",
    )

    ax.set_xlim(-1.45, 1.45)
    ax.set_ylim(-1.45, 1.45)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_title(title, fontsize=9.5, fontweight="bold", color=pal["text"], pad=6)

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


def plot_frequency_compare(
    title: str | None = None,
    dpi: int = 220,
    lang: str = "ru",
) -> bytes:
    """Renders an 8.0x2.9 wide 2-panel figure comparing sin(x)/sin(2x) and cos(x)/cos(2x)."""
    pal = _get_palette("Математика")
    fig = Figure(figsize=(8.0, 2.9), dpi=dpi)
    ax1 = fig.add_subplot(121)
    ax2 = fig.add_subplot(122)

    x = np.linspace(-np.pi, 2 * np.pi, 800)
    ticks = [-np.pi, -np.pi / 2, 0, np.pi / 2, np.pi, 3 * np.pi / 2, 2 * np.pi]
    tick_lbls = [
        r"$-\pi$",
        r"$-\frac{\pi}{2}$",
        "$0$",
        r"$\frac{\pi}{2}$",
        r"$\pi$",
        r"$\frac{3\pi}{2}$",
        r"$2\pi$",
    ]

    # Panel 1: sin(x) vs sin(2x)
    ax1.plot(x, np.sin(x), color=pal["primary"], lw=1.8, label=r"$y = \sin x\ (T=2\pi)$")
    ax1.plot(
        x,
        np.sin(2 * x),
        color="#ea580c",
        lw=1.6,
        linestyle="--",
        label=r"$y = \sin 2x\ (T=\pi)$",
    )
    ax1.axhline(0, color=pal["axis"], lw=0.8)
    ax1.axvline(0, color=pal["axis"], lw=0.8)
    ax1.grid(True, linestyle=":", alpha=0.5, color=pal["grid"])
    ax1.set_xticks(ticks)
    ax1.set_xticklabels(tick_lbls, fontsize=7.5)
    ax1.set_ylim(-1.4, 1.4)
    t1 = (
        r"$y = \sin x$ және $y = \sin 2x$"
        if lang == "kz"
        else r"Сжатие периода: $\sin x$ и $\sin 2x$"
    )
    ax1.set_title(t1, fontsize=8.5, fontweight="bold", color=pal["text"], pad=5)
    ax1.legend(fontsize=7, loc="upper right", framealpha=0.9)

    # Panel 2: cos(x) vs cos(2x)
    ax2.plot(x, np.cos(x), color=pal["primary"], lw=1.8, label=r"$y = \cos x\ (T=2\pi)$")
    ax2.plot(
        x,
        np.cos(2 * x),
        color="#059669",
        lw=1.6,
        linestyle="--",
        label=r"$y = \cos 2x\ (T=\pi)$",
    )
    ax2.axhline(0, color=pal["axis"], lw=0.8)
    ax2.axvline(0, color=pal["axis"], lw=0.8)
    ax2.grid(True, linestyle=":", alpha=0.5, color=pal["grid"])
    ax2.set_xticks(ticks)
    ax2.set_xticklabels(tick_lbls, fontsize=7.5)
    ax2.set_ylim(-1.4, 1.4)
    t2 = (
        r"$y = \cos x$ және $y = \cos 2x$"
        if lang == "kz"
        else r"Сжатие периода: $\cos x$ и $\cos 2x$"
    )
    ax2.set_title(t2, fontsize=8.5, fontweight="bold", color=pal["text"], pad=5)
    ax2.legend(fontsize=7, loc="upper right", framealpha=0.9)

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


def plot_sum_to_product_beats(
    title: str | None = None,
    dpi: int = 220,
    lang: str = "ru",
) -> bytes:
    """Renders an 8.0x2.9 wide 2-panel figure showing sum to product transformation and modulation."""
    pal = _get_palette("Математика")
    fig = Figure(figsize=(8.0, 2.9), dpi=dpi)
    ax1 = fig.add_subplot(121)
    ax2 = fig.add_subplot(122)

    x = np.linspace(-np.pi, 2 * np.pi, 900)
    ticks = [-np.pi, 0, np.pi, 2 * np.pi]
    tick_lbls = [r"$-\pi$", "$0$", r"$\pi$", r"$2\pi$"]

    # Panel 1: Components sin(x) and sin(3x)
    ax1.plot(x, np.sin(x), color=pal["primary"], lw=1.6, label=r"$y_1 = \sin x$")
    ax1.plot(x, np.sin(3 * x), color="#ea580c", lw=1.4, linestyle="--", label=r"$y_2 = \sin 3x$")
    ax1.axhline(0, color=pal["axis"], lw=0.8)
    ax1.axvline(0, color=pal["axis"], lw=0.8)
    ax1.grid(True, linestyle=":", alpha=0.5, color=pal["grid"])
    ax1.set_xticks(ticks)
    ax1.set_xticklabels(tick_lbls, fontsize=7.5)
    ax1.set_ylim(-1.5, 1.5)
    t1 = "Қосылғыштар" if lang == "kz" else "Слагаемые функции"
    ax1.set_title(t1, fontsize=8.5, fontweight="bold", color=pal["text"], pad=5)
    ax1.legend(fontsize=7, loc="upper right", framealpha=0.9)

    # Panel 2: Sum sin(x) + sin(3x) = 2 sin(2x) cos(x) with envelope
    y_sum = np.sin(x) + np.sin(3 * x)
    envelope = 2 * np.abs(np.cos(x))
    ax2.plot(x, y_sum, color=pal["primary"], lw=1.8, label=r"$y = 2\sin 2x\cos x$")
    ax2.plot(x, envelope, color="#dc2626", lw=1.1, linestyle=":", label=r"$\pm 2\cos x$")
    ax2.plot(x, -envelope, color="#dc2626", lw=1.1, linestyle=":")
    ax2.axhline(0, color=pal["axis"], lw=0.8)
    ax2.axvline(0, color=pal["axis"], lw=0.8)
    ax2.grid(True, linestyle=":", alpha=0.5, color=pal["grid"])
    ax2.set_xticks(ticks)
    ax2.set_xticklabels(tick_lbls, fontsize=7.5)
    ax2.set_ylim(-2.5, 2.5)
    t2 = r"$\sin x + \sin 3x = 2\sin 2x\cos x$"
    ax2.set_title(t2, fontsize=8.5, fontweight="bold", color=pal["text"], pad=5)
    ax2.legend(fontsize=7, loc="upper right", framealpha=0.9)

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


def plot_tan_cot_asymptotes(
    title: str | None = None,
    dpi: int = 220,
    lang: str = "ru",
) -> bytes:
    """Renders an 8.0x2.9 wide 2-panel figure of tg(x) and ctg(x) with asymptotes."""
    pal = _get_palette("Математика")
    fig = Figure(figsize=(8.0, 2.9), dpi=dpi)
    ax1 = fig.add_subplot(121)
    ax2 = fig.add_subplot(122)

    # Panel 1: tg(x)
    for k in [-1, 0, 1]:
        x_branch = np.linspace(-np.pi / 2 + k * np.pi + 0.08, np.pi / 2 + k * np.pi - 0.08, 120)
        ax1.plot(x_branch, np.tan(x_branch), color=pal["primary"], lw=1.8)
    for asymp in [-1.5 * np.pi, -0.5 * np.pi, 0.5 * np.pi, 1.5 * np.pi]:
        ax1.axvline(asymp, color="#dc2626", linestyle="--", lw=1.0)
    ax1.axhline(0, color=pal["axis"], lw=0.8)
    ax1.axvline(0, color=pal["axis"], lw=0.8)
    ax1.grid(True, linestyle=":", alpha=0.5, color=pal["grid"])
    ax1.set_xticks([-np.pi, -np.pi / 2, 0, np.pi / 2, np.pi])
    ax1.set_xticklabels(
        [r"$-\pi$", r"$-\frac{\pi}{2}$", "$0$", r"$\frac{\pi}{2}$", r"$\pi$"], fontsize=7.5
    )
    ax1.set_ylim(-3.8, 3.8)
    t1 = (
        r"$y = \operatorname{tg} x$ тангенсоидасы"
        if lang == "kz"
        else r"График $y = \operatorname{tg} x$ (асимптоты $x = \frac{\pi}{2} + \pi k$)"
    )
    ax1.set_title(t1, fontsize=8, fontweight="bold", color=pal["text"], pad=5)

    # Panel 2: ctg(x)
    for k in [-1, 0, 1]:
        x_branch = np.linspace(k * np.pi + 0.08, (k + 1) * np.pi - 0.08, 120)
        y_ctg = 1.0 / np.tan(x_branch)
        ax2.plot(x_branch, y_ctg, color="#059669", lw=1.8)
    for asymp in [-np.pi, 0, np.pi, 2 * np.pi]:
        ax2.axvline(asymp, color="#dc2626", linestyle="--", lw=1.0)
    ax2.axhline(0, color=pal["axis"], lw=0.8)
    ax2.axvline(0, color=pal["axis"], lw=0.8)
    ax2.grid(True, linestyle=":", alpha=0.5, color=pal["grid"])
    ax2.set_xticks([-np.pi, -np.pi / 2, 0, np.pi / 2, np.pi])
    ax2.set_xticklabels(
        [r"$-\pi$", r"$-\frac{\pi}{2}$", "$0$", r"$\frac{\pi}{2}$", r"$\pi$"], fontsize=7.5
    )
    ax2.set_ylim(-3.8, 3.8)
    t2 = (
        r"$y = \operatorname{ctg} x$ котангенсоидасы"
        if lang == "kz"
        else r"График $y = \operatorname{ctg} x$ (асимптоты $x = \pi k$)"
    )
    ax2.set_title(t2, fontsize=8, fontweight="bold", color=pal["text"], pad=5)

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


def plot_inverse_trig_grid(
    title: str | None = None,
    dpi: int = 220,
    lang: str = "ru",
) -> bytes:
    """Renders an 8.0x2.9 wide 2-panel figure of arcsin/arccos and arctg/arcctg."""
    pal = _get_palette("Математика")
    fig = Figure(figsize=(8.0, 2.9), dpi=dpi)
    ax1 = fig.add_subplot(121)
    ax2 = fig.add_subplot(122)

    # Panel 1: arcsin and arccos
    x = np.linspace(-1.0, 1.0, 250)
    ax1.plot(x, np.arcsin(x), color=pal["primary"], lw=1.8, label=r"$\arcsin x$")
    ax1.plot(x, np.arccos(x), color="#ea580c", lw=1.8, linestyle="--", label=r"$\arccos x$")
    ax1.plot([-1, 1], [-np.pi / 2, np.pi / 2], "o", color=pal["primary"], markersize=4)
    ax1.plot([-1, 1], [np.pi, 0], "o", color="#ea580c", markersize=4)
    ax1.axhline(0, color=pal["axis"], lw=0.8)
    ax1.axvline(0, color=pal["axis"], lw=0.8)
    ax1.grid(True, linestyle=":", alpha=0.5, color=pal["grid"])
    ax1.set_yticks([-np.pi / 2, 0, np.pi / 2, np.pi])
    ax1.set_yticklabels([r"$-\frac{\pi}{2}$", "$0$", r"$\frac{\pi}{2}$", r"$\pi$"], fontsize=7.5)
    ax1.set_xlim(-1.3, 1.3)
    ax1.set_ylim(-np.pi / 2 - 0.3, np.pi + 0.3)
    t1 = r"$\arcsin x$ және $\arccos x$" if lang == "kz" else r"Графики $\arcsin x$ и $\arccos x$"
    ax1.set_title(t1, fontsize=8.5, fontweight="bold", color=pal["text"], pad=5)
    ax1.legend(fontsize=7, loc="lower right", framealpha=0.9)

    # Panel 2: arctg and arcctg
    xt = np.linspace(-4.0, 4.0, 300)
    ax2.plot(xt, np.arctan(xt), color=pal["primary"], lw=1.8, label=r"$\operatorname{arctg} x$")
    ax2.plot(
        xt,
        np.pi / 2 - np.arctan(xt),
        color="#059669",
        lw=1.8,
        linestyle="--",
        label=r"$\operatorname{arcctg} x$",
    )
    ax2.axhline(np.pi / 2, color="#dc2626", linestyle=":", lw=1.0)
    ax2.axhline(-np.pi / 2, color="#dc2626", linestyle=":", lw=1.0)
    ax2.axhline(np.pi, color="#059669", linestyle=":", lw=1.0)
    ax2.axhline(0, color=pal["axis"], lw=0.8)
    ax2.axvline(0, color=pal["axis"], lw=0.8)
    ax2.grid(True, linestyle=":", alpha=0.5, color=pal["grid"])
    ax2.set_yticks([-np.pi / 2, 0, np.pi / 2, np.pi])
    ax2.set_yticklabels([r"$-\frac{\pi}{2}$", "$0$", r"$\frac{\pi}{2}$", r"$\pi$"], fontsize=7.5)
    ax2.set_ylim(-np.pi / 2 - 0.4, np.pi + 0.4)
    t2 = (
        r"$\operatorname{arctg} x$ және $\operatorname{arcctg} x$"
        if lang == "kz"
        else r"Графики $\operatorname{arctg} x$ и $\operatorname{arcctg} x$"
    )
    ax2.set_title(t2, fontsize=8.5, fontweight="bold", color=pal["text"], pad=5)
    ax2.legend(fontsize=7, loc="center right", framealpha=0.9)

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


# ---------------------------------------------------------------------------
# Biological Parametric Archetypes (Natural Sciences)
# ---------------------------------------------------------------------------
def plot_action_potential(lang: str = "ru", dpi: int = 220) -> bytes:
    """Action potential membrane voltage vs time curve with labeled phases."""
    pal = _get_palette("Биология")
    fig = Figure(figsize=(8.0, 2.9), dpi=dpi)
    ax = fig.add_subplot(111)

    t = np.linspace(0, 5, 500)
    # Piecewise physiological action potential curve (resting -70, threshold -55, peak +40, hyperpolarization -80)
    v = np.zeros_like(t)
    for i, ti in enumerate(t):
        if ti < 1.0:
            v[i] = -70.0
        elif ti < 1.4:
            # Stimulus & reach threshold
            v[i] = -70.0 + 15.0 * ((ti - 1.0) / 0.4)
        elif ti < 1.9:
            # Fast depolarization (Na+ influx)
            p = (ti - 1.4) / 0.5
            v[i] = -55.0 + 95.0 * np.sin(p * np.pi / 2)
        elif ti < 2.7:
            # Repolarization (K+ efflux)
            p = (ti - 1.9) / 0.8
            v[i] = 40.0 - 120.0 * (1 - np.cos(p * np.pi / 2))
        elif ti < 3.8:
            # Undershoot / after-hyperpolarization to -80
            p = (ti - 2.7) / 1.1
            v[i] = -80.0 + 10.0 * (p**0.8)
        else:
            v[i] = -70.0

    ax.plot(
        t,
        v,
        color=pal["primary"],
        lw=2.4,
        label="Мембранный потенциал V(t)" if lang == "ru" else "Мембраналық потенциал V(t)",
    )
    ax.axhline(-70, color=pal["axis"], linestyle="--", lw=1.0, alpha=0.7)
    ax.axhline(-55, color="#D97706", linestyle=":", lw=1.2, alpha=0.8)
    ax.axhline(0, color=pal["grid"], linestyle="-", lw=0.8, alpha=0.5)
    ax.axhline(40, color="#DC2626", linestyle=":", lw=1.2, alpha=0.8)

    # Annotate critical physiological phases
    ax.text(
        0.2,
        -67,
        "Потенциал покоя (-70 мВ)" if lang == "ru" else "Тыныштық потенциалы (-70 мВ)",
        fontsize=7.5,
        color=pal["axis"],
    )
    ax.text(
        0.4,
        -52,
        "Порог (-55 мВ)" if lang == "ru" else "Табалдырық (-55 мВ)",
        fontsize=7.5,
        color="#D97706",
        fontweight="bold",
    )
    ax.text(
        1.9,
        43,
        "Пик (+40 мВ)" if lang == "ru" else "Шың (+40 мВ)",
        fontsize=8,
        color="#DC2626",
        fontweight="bold",
        ha="center",
    )

    # Annotate ion fluxes
    ax.annotate(
        "Вход Na⁺\n(деполяризация)" if lang == "ru" else "Na⁺ кіруі\n(деполяризация)",
        xy=(1.6, -10),
        xytext=(0.8, 15),
        arrowprops=dict(arrowstyle="->", color=pal["primary"], lw=1.2),
        fontsize=7.5,
        fontweight="bold",
        color=pal["primary"],
    )
    ax.annotate(
        "Выход K⁺\n(реполяризация)" if lang == "ru" else "K⁺ шығуы\n(реполяризация)",
        xy=(2.3, -20),
        xytext=(2.9, 15),
        arrowprops=dict(arrowstyle="->", color=pal["secondary"], lw=1.2),
        fontsize=7.5,
        fontweight="bold",
        color=pal["secondary"],
    )
    ax.text(
        3.1,
        -86,
        "Гиперполяризация (-80 мВ)" if lang == "ru" else "Гиперполяризация (-80 мВ)",
        fontsize=7.5,
        color=pal["accent"],
    )

    ax.set_xlim(0, 5)
    ax.set_ylim(-92, 55)
    ax.set_xlabel(
        "Время, t (мс)" if lang == "ru" else "Уақыт, t (мс)", fontsize=8.5, color=pal["axis"]
    )
    ax.set_ylabel(
        "Мембранный потенциал, V (мВ)" if lang == "ru" else "Мембраналық потенциал, V (мВ)",
        fontsize=8.5,
        color=pal["axis"],
    )
    t_title = (
        "Фазы потенциала действия нервного волокна"
        if lang == "ru"
        else "Жүйке талшығының әрекет потенциалының фазалары"
    )
    ax.set_title(t_title, fontsize=10, fontweight="bold", color=pal["text"], pad=6)
    ax.grid(True, linestyle=":", alpha=0.5, color=pal["grid"])

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


def plot_conduction_velocity(lang: str = "ru", dpi: int = 220) -> bytes:
    """Horizontal bar chart comparing nerve impulse conduction velocity across fiber types."""
    pal = _get_palette("Биология")
    fig = Figure(figsize=(8.0, 2.9), dpi=dpi)
    ax = fig.add_subplot(111)

    fiber_types = [
        "Немиелинизированные (C-волокна)" if lang == "ru" else "Миелинсіз (C-талшықтары)",
        "Тонкие миелиновые (A-дельта)" if lang == "ru" else "Жұқа миелинді (A-дельта)",
        "Средние миелиновые (A-бета)" if lang == "ru" else "Орташа миелинді (A-бета)",
        "Толстые миелиновые (A-альфа)" if lang == "ru" else "Қалың миелинді (A-альфа)",
    ]
    velocities = [1.5, 20.0, 65.0, 110.0]
    colors = ["#94A3B8", "#38BDF8", "#0284C7", "#0F172A"]

    bars = ax.barh(fiber_types, velocities, color=colors, height=0.55, edgecolor="#0F172A", lw=0.8)
    for bar, v in zip(bars, velocities, strict=False):
        lbl = f" {v:.1f} м/с" if lang == "ru" else f" {v:.1f} м/с"
        ax.text(
            v + 1.5,
            bar.get_y() + bar.get_height() / 2,
            lbl,
            va="center",
            fontsize=8.5,
            fontweight="bold",
            color=pal["text"],
        )

    ax.set_xlim(0, 130)
    ax.set_xlabel(
        "Скорость проведения нервного импульса (м/с)"
        if lang == "ru"
        else "Жүйке импульсінің таралу жылдамдығы (м/с)",
        fontsize=8.5,
        color=pal["axis"],
    )
    t_title = (
        "Сравнение скорости проведения: миелинизированные vs немиелинизированные волокна"
        if lang == "ru"
        else "Импульстің таралу жылдамдығын салыстыру"
    )
    ax.set_title(t_title, fontsize=10, fontweight="bold", color=pal["text"], pad=6)
    ax.grid(True, axis="x", linestyle=":", alpha=0.6, color=pal["grid"])

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


def plot_enzyme_kinetics(lang: str = "ru", dpi: int = 220) -> bytes:
    """Michaelis-Menten enzyme kinetics curve V vs [S] with Vmax and Km annotations."""
    pal = _get_palette("Биология")
    fig = Figure(figsize=(8.0, 2.9), dpi=dpi)
    ax = fig.add_subplot(111)

    s = np.linspace(0, 30, 300)
    v_max = 100.0
    k_m = 4.5
    v = (v_max * s) / (k_m + s)

    ax.plot(s, v, color=pal["primary"], lw=2.3, label=r"$V = \frac{V_{\max}[S]}{K_m + [S]}$")
    ax.axhline(v_max, color="#DC2626", linestyle="--", lw=1.2, label=f"$V_{{\\max}} = {v_max:.0f}$")
    ax.axhline(v_max / 2, color=pal["accent"], linestyle=":", lw=1.0)
    ax.axvline(k_m, color=pal["accent"], linestyle=":", lw=1.0)

    ax.plot(k_m, v_max / 2, "o", color=pal["accent"], markersize=6)
    ax.text(
        k_m + 0.8,
        v_max / 2 - 8,
        f"$K_m = {k_m:.1f}$",
        color=pal["accent"],
        fontweight="bold",
        fontsize=8.5,
    )

    ax.set_xlim(0, 30)
    ax.set_ylim(0, 115)
    ax.set_xlabel(
        "Концентрация субстрата [S]" if lang == "ru" else "Субстрат концентрациясы [S]",
        fontsize=8.5,
        color=pal["axis"],
    )
    ax.set_ylabel(
        "Скорость реакции V" if lang == "ru" else "Реакция жылдамдығы V",
        fontsize=8.5,
        color=pal["axis"],
    )
    t_title = (
        "Кинетика ферментативной реакции (уравнение Михаэлиса–Ментен)"
        if lang == "ru"
        else "Ферменттік кинетика (Михаэлис–Ментен теңдеуі)"
    )
    ax.set_title(t_title, fontsize=10, fontweight="bold", color=pal["text"], pad=6)
    ax.legend(loc="lower right", fontsize=8.0, framealpha=0.9)
    ax.grid(True, linestyle=":", alpha=0.5, color=pal["grid"])

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


CHART_ARCHETYPE_GENERATORS: dict[str, Any] = {
    "unit_circle": plot_unit_circle_angles,
    "quadrant_signs": plot_quadrant_signs,
    "pythagorean": plot_pythagorean_identity,
    "reduction_mnemonic": plot_reduction_mnemonic,
    "frequency_compare": plot_frequency_compare,
    "beats": plot_sum_to_product_beats,
    "tan_cot": plot_tan_cot_asymptotes,
    "inverse_trig": plot_inverse_trig_grid,
    "waves": plot_trigonometric_waves,
    "action_potential": plot_action_potential,
    "conduction_velocity": plot_conduction_velocity,
    "enzyme_kinetics": plot_enzyme_kinetics,
}


def get_fallback_plot_by_archetype(
    archetype: str = "",
    desc: str = "",
    lang: str = "ru",
    subject: str = "Математика",
) -> tuple[str, bytes]:
    """Selects and generates the best matching vector diagram by archetype or text analysis."""
    arch_key = (archetype or "").lower().strip()
    desc_lower = (desc or "").lower()

    if not arch_key or arch_key not in CHART_ARCHETYPE_GENERATORS:
        if any(
            k in desc_lower
            for k in ("потенциал", "әрекет", "мембран", "деполяриз", "миелин", "волокн")
        ):
            arch_key = "action_potential"
        elif any(
            k in desc_lower for k in ("скорост", "жылдамдық", "өткізу", "өткізгіштік", "волокна")
        ):
            arch_key = "conduction_velocity"
        elif any(k in desc_lower for k in ("фермент", "кинетик", "михаэлис", "субстрат")):
            arch_key = "enzyme_kinetics"
        elif any(k in desc_lower for k in ("асимптот", "тангенс", "котангенс", "tg", "ctg")):
            arch_key = "tan_cot"
        elif any(
            k in desc_lower
            for k in (
                "арксинус",
                "арккосинус",
                "обратн",
                "кері",
                "arcsin",
                "arccos",
                "arctg",
                "arcctg",
            )
        ):
            arch_key = "inverse_trig"
        elif any(
            k in desc_lower
            for k in ("биени", "произведен", "модуляц", "көбейтінді", "қосынды", "сумм")
        ):
            arch_key = "beats"
        elif any(
            k in desc_lower for k in ("период", "частот", "жиілік", "sin 2x", "cos 2x", "сжати")
        ):
            arch_key = "frequency_compare"
        elif any(k in desc_lower for k in ("приведен", "лошад", "келтіру", "ат ережесі")):
            arch_key = "reduction_mnemonic"
        elif any(k in desc_lower for k in ("тождеств", "пифагор", "тепе-теңдік", "үшбұрыш")):
            arch_key = "pythagorean"
        elif any(k in desc_lower for k in ("знак", "четверт", "ширек", "таңба")):
            arch_key = "quadrant_signs"
        elif any(k in desc_lower for k in ("бұрыш", "шеңбер", "окружност", "радиан", "градус")):
            arch_key = "unit_circle"
        else:
            # Never default to waves/sin(x) for non-trigonometric topics!
            if any(k in desc_lower for k in ("волна", "гармон", "периодич", "тербеліс", "толқын")):
                arch_key = "waves"
            else:
                return "", b""

    gen_func = CHART_ARCHETYPE_GENERATORS.get(arch_key)
    if not gen_func:
        return "", b""
    caption_map = {
        "action_potential": (
            "Сурет: Жүйке талшығының әрекет потенциалының фазалары"
            if lang == "kz"
            else "Рис.: Фазы потенциала действия нервного волокна и ионные токи"
        ),
        "conduction_velocity": (
            "Сурет: Әртүрлі жүйке талшықтарындағы импульстің таралу жылдамдығы"
            if lang == "kz"
            else "Рис.: Скорость проведения импульса в миелинизированных и немиелинизированных волокнах"
        ),
        "enzyme_kinetics": (
            "Сурет: Ферменттік кинетика және Михаэлис–Ментен қисығы"
            if lang == "kz"
            else "Рис.: График кинетики ферментативной реакции Михаэлиса–Ментен"
        ),
        "unit_circle": (
            "Сурет: Бірлік шеңбердегі стандартты бұрыштар мен координаталар"
            if lang == "kz"
            else "Рис.: Стандартные углы и радианы на единичной окружности"
        ),
        "quadrant_signs": (
            "Сурет: Тригонометриялық функциялардың ширектер бойынша таңбалары"
            if lang == "kz"
            else "Рис.: Знаки тригонометрических функций по координатным четвертям"
        ),
        "pythagorean": (
            "Сурет: Негізгі тригонометриялық тепе-теңдік және тікбұрышты үшбұрыш"
            if lang == "kz"
            else "Рис.: Основное тригонометрическое тождество и прямоугольный треугольник"
        ),
        "reduction_mnemonic": (
            "Сурет: Келтіру формулаларын есте сақтау («ат ережесі»)"
            if lang == "kz"
            else "Рис.: Мнемоническое «правило лошади» для формул приведения"
        ),
        "frequency_compare": (
            "Сурет: Функциялар периодының өзгеруі (y = sin x және y = sin 2x)"
            if lang == "kz"
            else "Рис.: Сжатие периода и трансформация графиков (sin x и sin 2x)"
        ),
        "beats": (
            "Сурет: Қосындыны көбейтіндіге түрлендіру және тербелістердің тоғысуы"
            if lang == "kz"
            else "Рис.: Преобразование суммы в произведение и модуляция гармонических колебаний"
        ),
        "tan_cot": (
            "Сурет: Тангенс пен котангенс графиктері және тік асимптоталар"
            if lang == "kz"
            else "Рис.: Графики тангенса и котангенса и вертикальные асимптоты"
        ),
        "inverse_trig": (
            "Сурет: Кері тригонометриялық функциялардың графиктері"
            if lang == "kz"
            else "Рис.: Графики обратных тригонометрических функций"
        ),
        "waves": (
            "Сурет: y = sin x және y = cos x функцияларының графиктері"
            if lang == "kz"
            else "Рис.: Графики тригонометрических функций y = sin x и y = cos x"
        ),
    }
    cap = caption_map.get(arch_key, "Рис.: График функции")
    return cap, gen_func(lang=lang, dpi=220)


# ---------------------------------------------------------------------------
# 3. 3D Stereometry Axonometric Diagram (Cube & Section Planes)
# ---------------------------------------------------------------------------
def plot_stereometry_axonometry(
    shape_type: str = "cube",
    section_plane: str = "A1BD",
    title: str = "Кеңістіктік фигура және қима жазықтығы",
    dpi: int = 220,
    lang: str = "kz",
) -> bytes:
    """Renders a 2D projected 3D wireframe cube/prism with dashed hidden edges and shaded section."""
    pal = _get_palette("Математика")
    fig = Figure(figsize=(5.2, 3.6), dpi=dpi)
    ax = fig.add_subplot(111)

    # Oblique projection: x right, y down/left (45 deg, scale 0.5), z up
    def proj(x_3d: float, y_3d: float, z_3d: float) -> tuple[float, float]:
        ang = np.radians(45)
        k = 0.5
        x_2d = x_3d - k * y_3d * np.cos(ang)
        y_2d = z_3d - k * y_3d * np.sin(ang)
        return x_2d, y_2d

    # Vertices of unit cube
    # Bottom: A(0,1,0), B(1,1,0), C(1,0,0), D(0,0,0)
    # Top:    A1(0,1,1), B1(1,1,1), C1(1,0,1), D1(0,0,1)
    pts_3d = {
        "A": (0, 1, 0),
        "B": (1, 1, 0),
        "C": (1, 0, 0),
        "D": (0, 0, 0),
        "A1": (0, 1, 1),
        "B1": (1, 1, 1),
        "C1": (1, 0, 1),
        "D1": (0, 0, 1),
    }
    pts_2d = {k: proj(*v) for k, v in pts_3d.items()}

    # Visible solid edges
    visible_edges = [
        ("A", "B"),
        ("B", "C"),
        ("A", "A1"),
        ("B", "B1"),
        ("C", "C1"),
        ("A1", "B1"),
        ("B1", "C1"),
        ("C1", "D1"),
        ("D1", "A1"),
    ]
    # Hidden dashed edges (going to D)
    hidden_edges = [("A", "D"), ("C", "D"), ("D", "D1")]

    # Shaded section plane A1-B-D (or B1-A-C)
    if "A1BD" in section_plane or True:
        sec_x = [pts_2d["A1"][0], pts_2d["B"][0], pts_2d["D"][0]]
        sec_y = [pts_2d["A1"][1], pts_2d["B"][1], pts_2d["D"][1]]
        ax.fill(
            sec_x,
            sec_y,
            color=pal["fill"],
            alpha=0.55,
            label="Қима жазықтығы" if lang == "kz" else "Плоскость сечения",
        )
        ax.plot(
            [pts_2d["A1"][0], pts_2d["B"][0]],
            [pts_2d["A1"][1], pts_2d["B"][1]],
            color=pal["secondary"],
            lw=1.8,
        )
        ax.plot(
            [pts_2d["B"][0], pts_2d["D"][0]],
            [pts_2d["B"][1], pts_2d["D"][1]],
            color=pal["secondary"],
            lw=1.6,
            linestyle="--",
        )
        ax.plot(
            [pts_2d["D"][0], pts_2d["A1"][0]],
            [pts_2d["D"][1], pts_2d["A1"][1]],
            color=pal["secondary"],
            lw=1.6,
            linestyle="--",
        )

    for u, v in visible_edges:
        ax.plot(
            [pts_2d[u][0], pts_2d[v][0]], [pts_2d[u][1], pts_2d[v][1]], color=pal["primary"], lw=1.8
        )

    for u, v in hidden_edges:
        ax.plot(
            [pts_2d[u][0], pts_2d[v][0]],
            [pts_2d[u][1], pts_2d[v][1]],
            color=pal["axis"],
            lw=1.2,
            linestyle="--",
        )

    # Vertex labels
    for name, (px, py) in pts_2d.items():
        ax.plot(px, py, "o", color=pal["text"], markersize=3.5)
        offset_x, offset_y = 0.04, 0.04
        if "1" not in name:
            offset_y = -0.08
        if name in ("A", "D"):
            offset_x = -0.09
        ax.text(
            px + offset_x, py + offset_y, name, fontsize=9.5, fontweight="bold", color=pal["text"]
        )

    ax.set_aspect("equal")
    ax.axis("off")
    ax.set_title(title, fontsize=10.5, fontweight="bold", color=pal["text"], pad=10)

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


# ---------------------------------------------------------------------------
# 4. Physics Kinematics Trajectory Plot
# ---------------------------------------------------------------------------
def plot_kinematics_trajectory(
    v0: float = 20.0,
    angle_deg: float = 45.0,
    g: float = 9.8,
    title: str = "Көкжиекке бұрыш жасай лақтырылған дененің параболалық траекториясы",
    dpi: int = 220,
    lang: str = "kz",
) -> bytes:
    """Renders physics projectile motion with velocity vectors and peak height."""
    pal = _get_palette("Физика")
    fig = Figure(figsize=(6.2, 3.2), dpi=dpi)
    ax = fig.add_subplot(111)

    theta = np.radians(angle_deg)
    t_flight = 2 * v0 * np.sin(theta) / g
    t = np.linspace(0, t_flight, 300)

    x = v0 * np.cos(theta) * t
    y = v0 * np.sin(theta) * t - 0.5 * g * t**2

    h_max = (v0 * np.sin(theta)) ** 2 / (2 * g)
    x_hmax = v0 * np.cos(theta) * (t_flight / 2.0)
    l_max = x[-1]

    # Trajectory curve
    ax.plot(
        x,
        y,
        color=pal["primary"],
        lw=2.2,
        label="Траектория y(x)" if lang == "kz" else "Траектория y(x)",
    )
    ax.fill_between(x, y, color=pal["fill"], alpha=0.35)

    # Key points: launch, peak, landing
    ax.plot([x_hmax, x_hmax], [0, h_max], color=pal["secondary"], linestyle="--", lw=1.5)
    ax.plot(x_hmax, h_max, "o", color=pal["secondary"], markersize=5)
    h_lbl = f"H_max = {h_max:.1f} м" if lang == "kz" else f"H_max = {h_max:.1f} м"
    ax.text(
        x_hmax,
        h_max + 0.6,
        h_lbl,
        ha="center",
        fontsize=8.5,
        fontweight="bold",
        color=pal["secondary"],
    )

    # Launch vector v0
    v_scale = 0.25
    v0x = v0 * np.cos(theta) * v_scale
    v0y = v0 * np.sin(theta) * v_scale
    ax.annotate(
        "",
        xy=(v0x, v0y),
        xytext=(0, 0),
        arrowprops=dict(arrowstyle="->", color=pal["tertiary"], lw=2.0),
    )
    ax.text(v0x + 0.5, v0y, r"$\vec{v}_0$", color=pal["tertiary"], fontsize=11, fontweight="bold")

    # Arc for launch angle alpha
    arc_ang = np.linspace(0, theta, 40)
    ax.plot(2.0 * np.cos(arc_ang), 2.0 * np.sin(arc_ang), color=pal["axis"], lw=1.2)
    ax.text(
        2.6 * math.cos(theta / 2),
        2.6 * math.sin(theta / 2),
        r"$\alpha$",
        fontsize=9,
        color=pal["axis"],
    )

    ax.axhline(0, color=pal["axis"], lw=1.2)
    ax.grid(True, linestyle=":", alpha=0.55, color=pal["grid"])

    x_lbl = (
        f"Қашықтық x (м) · L_max = {l_max:.1f} м"
        if lang == "kz"
        else f"Дальность x (м) · L_max = {l_max:.1f} м"
    )
    y_lbl = "Биіктік y (м)" if lang == "kz" else "Высота y (м)"
    ax.set_xlabel(x_lbl, fontsize=8.5, color=pal["axis"])
    ax.set_ylabel(y_lbl, fontsize=8.5, color=pal["axis"])
    ax.set_title(title, fontsize=10.5, fontweight="bold", color=pal["text"], pad=8)
    ax.set_ylim(-0.5, h_max * 1.25)

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


# ---------------------------------------------------------------------------
# 5. Side-by-Side Multi-Panel Function & Geometry Plots (Exemplar Standard)
# ---------------------------------------------------------------------------
def plot_side_by_side_monotonicity(
    title: str | None = None,
    dpi: int = 220,
    lang: str = "kz",
) -> bytes:
    """Renders a 2-panel horizontal plot matching the 38-page exemplar.

    Left: Parabola y = x^2 - 4x + 3 showing decrease on (-inf, 2] and increase on [2, +inf).
    Right: Formal monotonicity definition x1 < x2 => f(x1) < f(x2).
    """
    pal = _get_palette("Математика")
    fig = Figure(figsize=(7.6, 3.2), dpi=dpi)

    # Panel 1: Parabola intervals
    ax1 = fig.add_subplot(121)
    x = np.linspace(-1, 5, 300)
    y = x**2 - 4 * x + 3
    ax1.plot(x, y, color=pal["primary"], lw=2.0, label=r"$y = x^2 - 4x + 3$")
    ax1.axhline(0, color=pal["axis"], lw=0.8)
    ax1.axvline(0, color=pal["axis"], lw=0.8)
    ax1.grid(True, linestyle=":", color=pal["grid"], alpha=0.6)

    # Vertex point (2, -1)
    ax1.plot(2, -1, "o", color=pal["secondary"], markersize=5)
    v_txt = "төбе (2; -1)" if lang == "kz" else "вершина (2; -1)"
    ax1.annotate(
        v_txt,
        xy=(2, -1),
        xytext=(2.2, -1.8),
        arrowprops=dict(arrowstyle="->", color=pal["secondary"], lw=1.2),
        fontsize=8.5,
        fontweight="bold",
        color=pal["secondary"],
    )
    t1 = "Параболаның өсу/кемуі" if lang == "kz" else "Возрастание/убывание параболы"
    ax1.set_title(t1, fontsize=9.5, fontweight="bold", color=pal["text"], pad=6)
    ax1.legend(loc="upper left", fontsize=8.0, frameon=True, facecolor="#ffffff")

    # Panel 2: Monotonic function definition visual
    ax2 = fig.add_subplot(122)
    x2 = np.linspace(0.5, 4.0, 150)
    y2 = np.sqrt(x2) * 1.8
    lbl2 = r"$y = f(x)$ өспелі" if lang == "kz" else r"$y = f(x)$ возрастающая"
    ax2.plot(x2, y2, color=pal["tertiary"], lw=2.0, label=lbl2)
    ax2.axhline(0, color=pal["axis"], lw=0.8)
    ax2.axvline(0, color=pal["axis"], lw=0.8)
    ax2.grid(True, linestyle=":", color=pal["grid"], alpha=0.6)

    p1_x, p2_x = 1.2, 3.0
    p1_y, p2_y = np.sqrt(p1_x) * 1.8, np.sqrt(p2_x) * 1.8
    ax2.plot([p1_x, p2_x], [p1_y, p2_y], "o", color=pal["tertiary"], markersize=4.5)
    ax2.plot([p1_x, p1_x], [0, p1_y], ":", color=pal["axis"], lw=1.0)
    ax2.plot([p2_x, p2_x], [0, p2_y], ":", color=pal["axis"], lw=1.0)
    ax2.plot([0, p1_x], [p1_y, p1_y], ":", color=pal["axis"], lw=1.0)
    ax2.plot([0, p2_x], [p2_y, p2_y], ":", color=pal["axis"], lw=1.0)

    ax2.set_xticks([p1_x, p2_x])
    ax2.set_xticklabels([r"$x_1$", r"$x_2$"], fontsize=9.0)
    ax2.set_yticks([p1_y, p2_y])
    ax2.set_yticklabels([r"$f(x_1)$", r"$f(x_2)$"], fontsize=9.0)

    t2 = (
        r"Анықтама: $x_1 < x_2 \Rightarrow f(x_1) < f(x_2)$"
        if lang == "kz"
        else r"Определение: $x_1 < x_2 \Rightarrow f(x_1) < f(x_2)$"
    )
    ax2.set_title(t2, fontsize=9.5, fontweight="bold", color=pal["text"], pad=6)
    ax2.legend(loc="upper left", fontsize=8.0, frameon=True, facecolor="#ffffff")

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


def plot_parity_functions(
    dpi: int = 220,
    lang: str = "kz",
) -> bytes:
    """Renders a 2-panel plot showing Even vs Odd function symmetries."""
    pal = _get_palette("Математика")
    fig = Figure(figsize=(7.6, 3.2), dpi=dpi)

    # Panel 1: Even Function
    ax1 = fig.add_subplot(121)
    x = np.linspace(-2.2, 2.2, 300)
    ax1.plot(x, x**2, color=pal["primary"], lw=2.0, label=r"$y = x^2$")
    ax1.plot(x, np.abs(x), color=pal["secondary"], lw=1.6, linestyle="--", label=r"$y = |x|$")
    ax1.axhline(0, color=pal["axis"], lw=0.8)
    ax1.axvline(0, color=pal["axis"], lw=0.8)
    ax1.grid(True, linestyle=":", color=pal["grid"], alpha=0.6)
    ax1.set_ylim(-0.5, 4.5)

    t1 = (
        r"Жұп: $f(-x) = f(x)$ ($Oy$-ке симметриялы)"
        if lang == "kz"
        else r"Четная: $f(-x) = f(x)$ (симметрия $Oy$)"
    )
    ax1.set_title(t1, fontsize=9.5, fontweight="bold", color=pal["text"], pad=6)
    ax1.legend(loc="upper right", fontsize=8.0, frameon=True, facecolor="#ffffff")

    # Panel 2: Odd Function
    ax2 = fig.add_subplot(122)
    x2 = np.linspace(-1.8, 1.8, 300)
    ax2.plot(x2, x2**3, color=pal["tertiary"], lw=2.0, label=r"$y = x^3$")
    ax2.plot(
        x2,
        np.sin(np.pi * x2 / 2),
        color="#7c3aed",
        lw=1.6,
        linestyle="--",
        label=r"$y = \sin(\frac{\pi x}{2})$",
    )
    ax2.axhline(0, color=pal["axis"], lw=0.8)
    ax2.axvline(0, color=pal["axis"], lw=0.8)
    ax2.grid(True, linestyle=":", color=pal["grid"], alpha=0.6)
    ax2.set_ylim(-3.5, 3.5)

    t2 = (
        r"Тақ: $f(-x) = -f(x)$ ($O$-ға симметриялы)"
        if lang == "kz"
        else r"Нечетная: $f(-x) = -f(x)$ (симметрия $O$)"
    )
    ax2.set_title(t2, fontsize=9.5, fontweight="bold", color=pal["text"], pad=6)
    ax2.legend(loc="upper left", fontsize=8.0, frameon=True, facecolor="#ffffff")

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


def plot_inverse_functions_triad(
    dpi: int = 220,
    lang: str = "kz",
) -> bytes:
    """Renders a 3-panel horizontal plot comparing 3 classic pairs of mutually inverse functions."""
    pal = _get_palette("Математика")
    fig = Figure(figsize=(8.8, 3.0), dpi=dpi)

    # Panel 1: Linear
    ax1 = fig.add_subplot(131)
    x1 = np.linspace(-2, 3, 200)
    ax1.plot(x1, x1, ":", color="#ea580c", lw=1.2, label=r"$y = x$")
    ax1.plot(x1, 2 * x1 + 1, color=pal["primary"], lw=1.8, label=r"$y = 2x+1$")
    ax1.plot(x1, (x1 - 1) / 2.0, color=pal["secondary"], lw=1.8, label=r"$y = \frac{x-1}{2}$")
    ax1.axhline(0, color=pal["axis"], lw=0.8)
    ax1.axvline(0, color=pal["axis"], lw=0.8)
    ax1.grid(True, linestyle=":", color=pal["grid"], alpha=0.55)
    ax1.set_xlim(-2.5, 3.5)
    ax1.set_ylim(-2.5, 3.5)
    ax1.set_aspect("equal")
    ax1.set_title(
        r"$y=2x+1 \leftrightarrow y=\frac{x-1}{2}$",
        fontsize=8.5,
        fontweight="bold",
        color=pal["text"],
    )
    ax1.legend(loc="upper left", fontsize=7.0, frameon=True, facecolor="#ffffff")

    # Panel 2: Quadratic / Radical
    ax2 = fig.add_subplot(132)
    x2_pos = np.linspace(0, 2.2, 150)
    x2_full = np.linspace(0, 4.0, 150)
    ax2.plot(x2_full, x2_full, ":", color="#ea580c", lw=1.2, label=r"$y = x$")
    ax2.plot(x2_pos, x2_pos**2, color=pal["primary"], lw=1.8, label=r"$y = x^2 \ (x \geq 0)$")
    ax2.plot(x2_full, np.sqrt(x2_full), color=pal["secondary"], lw=1.8, label=r"$y = \sqrt{x}$")
    ax2.axhline(0, color=pal["axis"], lw=0.8)
    ax2.axvline(0, color=pal["axis"], lw=0.8)
    ax2.grid(True, linestyle=":", color=pal["grid"], alpha=0.55)
    ax2.set_xlim(-0.5, 4.0)
    ax2.set_ylim(-0.5, 4.0)
    ax2.set_aspect("equal")
    ax2.set_title(
        r"$y=x^2 \longleftrightarrow y=\sqrt{x}$",
        fontsize=8.5,
        fontweight="bold",
        color=pal["text"],
    )
    ax2.legend(loc="upper left", fontsize=7.0, frameon=True, facecolor="#ffffff")

    # Panel 3: Exponential / Logarithmic
    ax3 = fig.add_subplot(133)
    x3 = np.linspace(-2.5, 2.5, 200)
    x3_log = np.linspace(0.08, 4.0, 200)
    ax3.plot(x3_log, x3_log, ":", color="#ea580c", lw=1.2, label=r"$y = x$")
    ax3.plot(x3, 2.0**x3, color=pal["primary"], lw=1.8, label=r"$y = 2^x$")
    ax3.plot(x3_log, np.log2(x3_log), color=pal["secondary"], lw=1.8, label=r"$y = \log_2 x$")
    ax3.axhline(0, color=pal["axis"], lw=0.8)
    ax3.axvline(0, color=pal["axis"], lw=0.8)
    ax3.grid(True, linestyle=":", color=pal["grid"], alpha=0.55)
    ax3.set_xlim(-2.5, 4.0)
    ax3.set_ylim(-2.5, 4.0)
    ax3.set_aspect("equal")
    ax3.set_title(
        r"$y=2^x \longleftrightarrow y=\log_2 x$",
        fontsize=8.5,
        fontweight="bold",
        color=pal["text"],
    )
    ax3.legend(loc="upper left", fontsize=7.0, frameon=True, facecolor="#ffffff")

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


def plot_stereometry_sections_triad(
    dpi: int = 220,
    lang: str = "kz",
) -> bytes:
    """Renders a 3-panel stereometric diagram displaying 3 classical cube cross-sections."""
    pal = _get_palette("Математика")
    fig = Figure(figsize=(8.8, 3.2), dpi=dpi)

    def proj(x_3d: float, y_3d: float, z_3d: float) -> tuple[float, float]:
        ang = np.radians(45)
        k = 0.5
        return x_3d - k * y_3d * np.cos(ang), z_3d - k * y_3d * np.sin(ang)

    pts_3d = {
        "A": (0, 1, 0),
        "B": (1, 1, 0),
        "C": (1, 0, 0),
        "D": (0, 0, 0),
        "A1": (0, 1, 1),
        "B1": (1, 1, 1),
        "C1": (1, 0, 1),
        "D1": (0, 0, 1),
    }
    pts_2d = {k: proj(*v) for k, v in pts_3d.items()}
    vis_edges = [
        ("A", "B"),
        ("B", "C"),
        ("A", "A1"),
        ("B", "B1"),
        ("C", "C1"),
        ("A1", "B1"),
        ("B1", "C1"),
        ("C1", "D1"),
        ("D1", "A1"),
    ]
    hid_edges = [("A", "D"), ("C", "D"), ("D", "D1")]

    def draw_cube_wireframe(ax):
        for u, v in vis_edges:
            ax.plot(
                [pts_2d[u][0], pts_2d[v][0]],
                [pts_2d[u][1], pts_2d[v][1]],
                color=pal["primary"],
                lw=1.5,
            )
        for u, v in hid_edges:
            ax.plot(
                [pts_2d[u][0], pts_2d[v][0]],
                [pts_2d[u][1], pts_2d[v][1]],
                color=pal["axis"],
                lw=1.0,
                linestyle="--",
            )
        for name, (px, py) in pts_2d.items():
            ax.plot(px, py, "o", color=pal["text"], markersize=2.5)
            off_x, off_y = 0.03, 0.03
            if "1" not in name:
                off_y = -0.07
            if name in ("A", "D"):
                off_x = -0.07
            ax.text(px + off_x, py + off_y, name, fontsize=7.5, color=pal["text"])

    # Panel 1: Diagonal rectangle AA1C1C
    ax1 = fig.add_subplot(131)
    sx1 = [pts_2d["A"][0], pts_2d["A1"][0], pts_2d["C1"][0], pts_2d["C"][0]]
    sy1 = [pts_2d["A"][1], pts_2d["A1"][1], pts_2d["C1"][1], pts_2d["C"][1]]
    ax1.fill(sx1, sy1, color=pal["fill"], alpha=0.6)
    ax1.plot(
        [pts_2d["A"][0], pts_2d["C"][0]],
        [pts_2d["A"][1], pts_2d["C"][1]],
        color=pal["secondary"],
        lw=1.6,
        linestyle="--",
    )
    ax1.plot(
        [pts_2d["A1"][0], pts_2d["C1"][0]],
        [pts_2d["A1"][1], pts_2d["C1"][1]],
        color=pal["secondary"],
        lw=1.6,
    )
    draw_cube_wireframe(ax1)
    ax1.set_aspect("equal")
    ax1.axis("off")
    t1 = "AA1C1C — диагональ қима" if lang == "kz" else "AA1C1C — диагональное сечение"
    ax1.set_title(t1, fontsize=8.5, fontweight="bold", color=pal["text"])

    # Panel 2: Triangular section A1BD
    ax2 = fig.add_subplot(132)
    sx2 = [pts_2d["A1"][0], pts_2d["B"][0], pts_2d["D"][0]]
    sy2 = [pts_2d["A1"][1], pts_2d["B"][1], pts_2d["D"][1]]
    ax2.fill(sx2, sy2, color="#fed7aa", alpha=0.65)
    ax2.plot(
        [pts_2d["A1"][0], pts_2d["B"][0]],
        [pts_2d["A1"][1], pts_2d["B"][1]],
        color="#ea580c",
        lw=1.8,
    )
    ax2.plot(
        [pts_2d["B"][0], pts_2d["D"][0]],
        [pts_2d["B"][1], pts_2d["D"][1]],
        color="#ea580c",
        lw=1.5,
        linestyle="--",
    )
    ax2.plot(
        [pts_2d["D"][0], pts_2d["A1"][0]],
        [pts_2d["D"][1], pts_2d["A1"][1]],
        color="#ea580c",
        lw=1.5,
        linestyle="--",
    )
    draw_cube_wireframe(ax2)
    ax2.set_aspect("equal")
    ax2.axis("off")
    t2 = "A1BD — үшбұрыш қима" if lang == "kz" else "A1BD — треугольное сечение"
    ax2.set_title(t2, fontsize=8.5, fontweight="bold", color=pal["text"])

    # Panel 3: Regular hexagon cross section
    ax3 = fig.add_subplot(133)
    m_pts = [
        ("m1", (0.5, 1, 0)),
        ("m2", (1, 0.5, 0)),
        ("m3", (1, 0, 0.5)),
        ("m4", (0.5, 0, 1)),
        ("m5", (0, 0.5, 1)),
        ("m6", (0, 1, 0.5)),
    ]
    m_2d = [proj(*coord) for _, coord in m_pts]
    hx = [p[0] for p in m_2d]
    hy = [p[1] for p in m_2d]
    ax3.fill(hx, hy, color="#dcfce7", alpha=0.65)
    for k in range(len(m_2d)):
        nxt = (k + 1) % len(m_2d)
        ax3.plot([m_2d[k][0], m_2d[nxt][0]], [m_2d[k][1], m_2d[nxt][1]], color="#16a34a", lw=1.6)
    draw_cube_wireframe(ax3)
    ax3.set_aspect("equal")
    ax3.axis("off")
    t3 = "Орталары арқылы алтыбұрыш" if lang == "kz" else "Правильный шестиугольник"
    ax3.set_title(t3, fontsize=8.5, fontweight="bold", color=pal["text"])

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


def plot_cover_academic_grid(
    subject: str = "Математика",
    lang: str = "kz",
    dpi: int = 240,
) -> bytes:
    """Renders a publishing-grade composite 2x3 overview grid matching Page 1 of the exemplar."""
    fig = Figure(figsize=(8.8, 5.0), dpi=dpi)
    pal = _get_palette("Математика")

    def proj(x_3d: float, y_3d: float, z_3d: float) -> tuple[float, float]:
        ang = np.radians(45)
        k = 0.5
        return x_3d - k * y_3d * np.cos(ang), z_3d - k * y_3d * np.sin(ang)

    pts_3d = {
        "A": (0, 1, 0),
        "B": (1, 1, 0),
        "C": (1, 0, 0),
        "D": (0, 0, 0),
        "A1": (0, 1, 1),
        "B1": (1, 1, 1),
        "C1": (1, 0, 1),
        "D1": (0, 0, 1),
    }
    pts_2d = {k: proj(*v) for k, v in pts_3d.items()}
    vis_edges = [
        ("A", "B"),
        ("B", "C"),
        ("A", "A1"),
        ("B", "B1"),
        ("C", "C1"),
        ("A1", "B1"),
        ("B1", "C1"),
        ("C1", "D1"),
        ("D1", "A1"),
    ]
    hid_edges = [("A", "D"), ("C", "D"), ("D", "D1")]

    def draw_cube(ax):
        for u, v in vis_edges:
            ax.plot(
                [pts_2d[u][0], pts_2d[v][0]],
                [pts_2d[u][1], pts_2d[v][1]],
                color=pal["primary"],
                lw=1.2,
            )
        for u, v in hid_edges:
            ax.plot(
                [pts_2d[u][0], pts_2d[v][0]],
                [pts_2d[u][1], pts_2d[v][1]],
                color=pal["axis"],
                lw=0.8,
                linestyle="--",
            )
        for name, (px, py) in pts_2d.items():
            ax.plot(px, py, "o", color=pal["text"], markersize=2)
            off_x, off_y = 0.03, 0.03
            if "1" not in name:
                off_y = -0.06
            if name in ("A", "D"):
                off_x = -0.06
            ax.text(px + off_x, py + off_y, name, fontsize=6.5, color=pal["text"])

    # Row 1, Col 1: Linear + Inverse
    ax1 = fig.add_subplot(231)
    x1 = np.linspace(-1.5, 3.5, 150)
    ax1.plot(x1, x1, ":", color="#ea580c", lw=1.0)
    ax1.plot(x1, 2 * x1 + 1, color=pal["primary"], lw=1.5)
    ax1.plot(x1, (x1 - 1) / 2.0, color=pal["secondary"], lw=1.5)
    ax1.axhline(0, color=pal["axis"], lw=0.6)
    ax1.axvline(0, color=pal["axis"], lw=0.6)
    ax1.grid(True, linestyle=":", color=pal["grid"], alpha=0.5)
    ax1.set_xlim(-2, 4)
    ax1.set_ylim(-2, 4)
    ax1.set_aspect("equal")
    t1_txt = (
        r"$y = 2x+1$ және $y = \frac{x-1}{2}$"
        if lang == "kz"
        else r"$y = 2x+1$ и $y = \frac{x-1}{2}$"
    )
    ax1.set_title(t1_txt, fontsize=7.5, fontweight="bold", color=pal["text"])

    # Row 1, Col 2: Parabola + Sqrt
    ax2 = fig.add_subplot(232)
    x2 = np.linspace(0, 3.5, 150)
    ax2.plot(x2, x2, ":", color="#ea580c", lw=1.0)
    ax2.plot(x2[:100], x2[:100] ** 2, color=pal["primary"], lw=1.5)
    ax2.plot(x2, np.sqrt(x2), color=pal["secondary"], lw=1.5)
    ax2.axhline(0, color=pal["axis"], lw=0.6)
    ax2.axvline(0, color=pal["axis"], lw=0.6)
    ax2.grid(True, linestyle=":", color=pal["grid"], alpha=0.5)
    ax2.set_xlim(-0.5, 3.5)
    ax2.set_ylim(-0.5, 3.5)
    ax2.set_aspect("equal")
    t2_txt = (
        r"$y = x^2 \ (x \geq 0)$ және $y = \sqrt{x}$"
        if lang == "kz"
        else r"$y = x^2 \ (x \geq 0)$ и $y = \sqrt{x}$"
    )
    ax2.set_title(t2_txt, fontsize=7.5, fontweight="bold", color=pal["text"])

    # Row 1, Col 3: Exp + Log
    ax3 = fig.add_subplot(233)
    x3 = np.linspace(-2, 3.5, 150)
    x3_log = np.linspace(0.1, 3.5, 150)
    ax3.plot(x3_log, x3_log, ":", color="#ea580c", lw=1.0)
    ax3.plot(x3, 2.0**x3, color=pal["primary"], lw=1.5)
    ax3.plot(x3_log, np.log2(x3_log), color=pal["secondary"], lw=1.5)
    ax3.axhline(0, color=pal["axis"], lw=0.6)
    ax3.axvline(0, color=pal["axis"], lw=0.6)
    ax3.grid(True, linestyle=":", color=pal["grid"], alpha=0.5)
    ax3.set_xlim(-2, 3.5)
    ax3.set_ylim(-2, 3.5)
    ax3.set_aspect("equal")
    t3_txt = r"$y = 2^x$ және $y = \log_2 x$" if lang == "kz" else r"$y = 2^x$ и $y = \log_2 x$"
    ax3.set_title(t3_txt, fontsize=7.5, fontweight="bold", color=pal["text"])

    # Row 2, Col 1: Cube Diagonal Section
    ax4 = fig.add_subplot(234)
    sx1 = [pts_2d["A"][0], pts_2d["A1"][0], pts_2d["C1"][0], pts_2d["C"][0]]
    sy1 = [pts_2d["A"][1], pts_2d["A1"][1], pts_2d["C1"][1], pts_2d["C"][1]]
    ax4.fill(sx1, sy1, color=pal["fill"], alpha=0.55)
    draw_cube(ax4)
    ax4.set_aspect("equal")
    ax4.axis("off")
    ax4.set_title("AA1C1C қимасы", fontsize=7.5, fontweight="bold", color=pal["text"])

    # Row 2, Col 2: Cube Triangular Section
    ax5 = fig.add_subplot(235)
    sx2 = [pts_2d["A1"][0], pts_2d["B"][0], pts_2d["D"][0]]
    sy2 = [pts_2d["A1"][1], pts_2d["B"][1], pts_2d["D"][1]]
    ax5.fill(sx2, sy2, color="#fed7aa", alpha=0.6)
    draw_cube(ax5)
    ax5.set_aspect("equal")
    ax5.axis("off")
    ax5.set_title("A1BD қимасы", fontsize=7.5, fontweight="bold", color=pal["text"])

    # Row 2, Col 3: Cube Hexagon Section
    ax6 = fig.add_subplot(236)
    m_pts = [
        (0.5, 1, 0),
        (1, 0.5, 0),
        (1, 0, 0.5),
        (0.5, 0, 1),
        (0, 0.5, 1),
        (0, 1, 0.5),
    ]
    m_2d = [proj(*coord) for coord in m_pts]
    hx = [p[0] for p in m_2d]
    hy = [p[1] for p in m_2d]
    ax6.fill(hx, hy, color="#dcfce7", alpha=0.6)
    draw_cube(ax6)
    ax6.set_aspect("equal")
    ax6.axis("off")
    ax6.set_title("Дұрыс алтыбұрыш қимасы", fontsize=7.5, fontweight="bold", color=pal["text"])

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


def plot_trigonometry_cover_grid(
    lang: str = "kz",
    dpi: int = 300,
) -> bytes:
    """Generates a bespoke 2x2 high-DPI academic grid of trigonometric models for textbook covers.

    Panels:
        1. Unit circle with projections (cos alpha, sin alpha) and angle arc.
        2. Periodic wave functions y = sin(x) and y = cos(x).
        3. Tangent curves y = tan(x) with vertical asymptotes.
        4. Inverse trigonometric functions y = arcsin(x) and y = arccos(x).
    """
    pal = dict(PLOT_PALETTES["Математика"])
    pal["accent"] = "#ea580c"
    fig = Figure(figsize=(7.2, 5.0), dpi=dpi, facecolor="#ffffff")
    FigureCanvasAgg(fig)

    # 1. Unit Circle (Top-Left)
    ax1 = fig.add_subplot(221)
    setup_math_axes(ax1, (-1.35, 1.35), (-1.35, 1.35), pal)
    theta = np.linspace(0, 2 * np.pi, 200)
    ax1.plot(np.cos(theta), np.sin(theta), color=pal["primary"], lw=1.6)

    # Angle alpha = pi/4
    alpha = np.pi / 4
    px, py = np.cos(alpha), np.sin(alpha)
    ax1.plot([0, px], [0, py], color=pal["accent"], lw=1.5)
    ax1.plot([px, px], [0, py], color=pal["secondary"], linestyle="--", lw=1.1)
    ax1.plot([0, px], [py, py], color=pal["secondary"], linestyle="--", lw=1.1)
    ax1.plot(px, py, "o", color=pal["accent"], markersize=4)

    # Arc for alpha
    arc_theta = np.linspace(0, alpha, 40)
    ax1.plot(0.25 * np.cos(arc_theta), 0.25 * np.sin(arc_theta), color=pal["accent"], lw=1.0)
    ax1.text(0.32, 0.12, r"$\alpha$", fontsize=8, color=pal["accent"], fontweight="bold")
    ax1.text(
        px + 0.05,
        py + 0.05,
        r"$P(\cos\alpha, \sin\alpha)$",
        fontsize=7,
        color=pal["text"],
        fontweight="bold",
    )
    ax1.text(px / 2, -0.22, r"$\cos\alpha$", fontsize=7.5, color=pal["primary"], ha="center")
    ax1.text(-0.35, py / 2, r"$\sin\alpha$", fontsize=7.5, color=pal["secondary"], va="center")

    t1 = "Бірлік тригонометриялық шеңбер" if lang == "kz" else "Единичная окружность"
    ax1.set_title(t1, fontsize=8, fontweight="bold", color=pal["text"], pad=6)

    # 2. Waves: sin(x) and cos(x) (Top-Right)
    ax2 = fig.add_subplot(222)
    setup_math_axes(ax2, (-np.pi - 0.2, 2 * np.pi + 0.4), (-1.4, 1.4), pal)
    xw = np.linspace(-np.pi, 2 * np.pi, 300)
    ax2.plot(xw, np.sin(xw), color=pal["primary"], lw=1.6, label=r"$\sin x$")
    ax2.plot(xw, np.cos(xw), color=pal["secondary"], lw=1.4, linestyle="--", label=r"$\cos x$")
    ax2.set_xticks([-np.pi, -np.pi / 2, 0, np.pi / 2, np.pi, 3 * np.pi / 2, 2 * np.pi])
    ax2.set_xticklabels(
        [
            r"$-\pi$",
            r"$-\frac{\pi}{2}$",
            "0",
            r"$\frac{\pi}{2}$",
            r"$\pi$",
            r"$\frac{3\pi}{2}$",
            r"$2\pi$",
        ],
        fontsize=6,
    )
    ax2.set_yticks([-1, 0, 1])
    ax2.legend(fontsize=7, loc="upper right", framealpha=0.85)
    t2 = (
        r"$y = \sin x$ және $y = \cos x$ толқындары"
        if lang == "kz"
        else r"Волны $y = \sin x$ и $y = \cos x$"
    )
    ax2.set_title(t2, fontsize=8, fontweight="bold", color=pal["text"], pad=6)

    # 3. Tangent curves y = tan(x) (Bottom-Left)
    ax3 = fig.add_subplot(223)
    setup_math_axes(ax3, (-np.pi - 0.2, np.pi + 0.2), (-3.5, 3.5), pal)
    xt1 = np.linspace(-np.pi / 2 + 0.05, np.pi / 2 - 0.05, 120)
    xt2 = np.linspace(-np.pi + 0.05, -np.pi / 2 - 0.05, 60)
    xt3 = np.linspace(np.pi / 2 + 0.05, np.pi - 0.05, 60)
    ax3.plot(xt1, np.tan(xt1), color=pal["primary"], lw=1.6, label=r"$\tan x$")
    ax3.plot(xt2, np.tan(xt2), color=pal["primary"], lw=1.6)
    ax3.plot(xt3, np.tan(xt3), color=pal["primary"], lw=1.6)
    ax3.axvline(-np.pi / 2, color=pal["axis"], linestyle=":", lw=1.0)
    ax3.axvline(np.pi / 2, color=pal["axis"], linestyle=":", lw=1.0)
    ax3.set_xticks([-np.pi, -np.pi / 2, 0, np.pi / 2, np.pi])
    ax3.set_xticklabels(
        [r"$-\pi$", r"$-\frac{\pi}{2}$", "0", r"$\frac{\pi}{2}$", r"$\pi$"], fontsize=6
    )
    t3 = (
        r"$y = \operatorname{tg} x$ тангенсоидасы"
        if lang == "kz"
        else r"Тангенсоида $y = \operatorname{tg} x$"
    )
    ax3.set_title(t3, fontsize=8, fontweight="bold", color=pal["text"], pad=6)

    # 4. Inverse Trig: arcsin(x) & arccos(x) (Bottom-Right)
    ax4 = fig.add_subplot(224)
    setup_math_axes(ax4, (-1.3, 1.3), (-np.pi / 2 - 0.2, np.pi + 0.2), pal)
    xi = np.linspace(-1.0, 1.0, 150)
    ax4.plot(xi, np.arcsin(xi), color=pal["primary"], lw=1.6, label=r"$\arcsin x$")
    ax4.plot(xi, np.arccos(xi), color=pal["accent"], lw=1.4, linestyle="-.", label=r"$\arccos x$")
    ax4.set_yticks([-np.pi / 2, 0, np.pi / 2, np.pi])
    ax4.set_yticklabels([r"$-\frac{\pi}{2}$", "0", r"$\frac{\pi}{2}$", r"$\pi$"], fontsize=6)
    ax4.legend(fontsize=7, loc="lower right", framealpha=0.85)
    t4 = (
        r"Кері тригонометриялық функциялар"
        if lang == "kz"
        else "Обратные тригонометрические функции"
    )
    ax4.set_title(t4, fontsize=8, fontweight="bold", color=pal["text"], pad=6)

    fig.tight_layout()
    return _fig_to_png_bytes(fig, dpi=dpi)


def generate_cover_overview_image(
    subject: str = "Математика",
    topic: str = "",
    lang: str = "ru",
) -> bytes:
    """Generates an academic composite overview figure specifically for the textbook cover page."""
    clean_s = (subject or "").lower()
    clean_t = (topic or "").lower()
    if any(k in clean_t for k in ("тригонометр", "синус", "косинус", "тангенс", "trig")):
        return plot_trigonometry_cover_grid(lang=lang)
    elif "физик" in clean_s or "физик" in clean_t or "кинемат" in clean_t:
        return plot_kinematics_trajectory(lang=lang)
    elif any(k in clean_t for k in ("стереометр", "сечени", "көпжақ", "многогранник")):
        return plot_stereometry_sections_triad(lang=lang)
    else:
        # Never leak cubic sections or math plots into other subjects! Return empty for clean cover.
        return b""


def compose_cover_grid_from_chapter_figures(
    chapter_figures: list[tuple[str, bytes]],
    subject: str = "Математика",
    topic: str = "",
    lang: str = "ru",
) -> bytes:
    """Creates a 1x2 or 2x2 cover composite using ONLY images from current generation.

    If fewer than 2 unique images exist, returns b'' to render a clean typographic cover.
    NEVER leaks foreign math/physics plots into other subjects.
    """
    import hashlib

    from PIL import Image

    valid_imgs: list[Image.Image] = []
    seen_hashes: set[str] = set()

    for _cap, b in chapter_figures:
        if b and len(b) > 1000:
            h = hashlib.md5(b).hexdigest()
            if h not in seen_hashes:
                try:
                    img = Image.open(io.BytesIO(b)).convert("RGB")
                    valid_imgs.append(img)
                    seen_hashes.add(h)
                except Exception:
                    pass

    # If fewer than 2 unique images, return empty bytes to trigger clean typographic cover
    if len(valid_imgs) < 2:
        return b""

    cell_w, cell_h = 720, 450  # 16:10 aspect ratio
    border = 20

    if len(valid_imgs) in (2, 3):
        # 1x2 horizontal layout
        selected = valid_imgs[:2]
        canvas_w = cell_w * 2 + border * 3
        canvas_h = cell_h + border * 2
        positions = [
            (border, border),
            (border * 2 + cell_w, border),
        ]
    else:
        # 2x2 grid layout (4 images)
        selected = valid_imgs[:4]
        canvas_w = cell_w * 2 + border * 3
        canvas_h = cell_h * 2 + border * 3
        positions = [
            (border, border),
            (border * 2 + cell_w, border),
            (border, border * 2 + cell_h),
            (border * 2 + cell_w, border * 2 + cell_h),
        ]

    canvas = Image.new("RGB", (canvas_w, canvas_h), "#ffffff")

    for idx, img in enumerate(selected):
        card = Image.new("RGB", (cell_w, cell_h), "#f8fafc")
        img_copy = img.copy()
        img_copy.thumbnail((cell_w - 24, cell_h - 24), Image.Resampling.LANCZOS)
        paste_x = (cell_w - img_copy.width) // 2
        paste_y = (cell_h - img_copy.height) // 2
        card.paste(img_copy, (paste_x, paste_y))

        pos_x, pos_y = positions[idx]
        canvas.paste(card, (pos_x, pos_y))

    buf = io.BytesIO()
    canvas.save(buf, format="PNG", dpi=(300, 300))
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 6. Scientific Figure Generator Dispatcher
# ---------------------------------------------------------------------------
def generate_handbook_figures(
    topic: str,
    subject: str = "Математика",
    lang: str = "kz",
) -> list[tuple[str, bytes]]:
    """Generates 1 to 2 subject-accurate vector diagrams for the handbook theory and cover.

    Returns:
        List of tuples: (caption, png_bytes)
    """
    clean_t = (topic or "").lower()
    figures: list[tuple[str, bytes]] = []

    # Trigonometry
    if any(k in clean_t for k in ("тригонометр", "синус", "косинус", "тангенс", "trig")):
        title1 = (
            "Тригонометриялық функциялардың графиктері (sin x және cos x)"
            if lang == "kz"
            else "Графики тригонометрических функций (sin x и cos x)"
        )
        cap1 = (
            "Сурет 1: y = sin(x) және y = cos(x) периодтық қасиеттері мен экстремумдары"
            if lang == "kz"
            else "Рис. 1: Периодические свойства и экстремумы функций y = sin(x) и y = cos(x)"
        )
        fig1_bytes = plot_trigonometric_waves(wave_types=("sin", "cos"), title=title1, lang=lang)
        figures.append((cap1, fig1_bytes))

        title2 = (
            "Бірлік тригонометриялық шеңбер және координаталар"
            if lang == "kz"
            else "Единичная тригонометрическая окружность и координаты"
        )
        cap2 = (
            "Сурет 2: Бірлік шеңбердегі sin α мен cos α проекциялары мен бұрыштары"
            if lang == "kz"
            else "Рис. 2: Проекции sin α и cos α и характерные углы на единичной окружности"
        )
        fig2_bytes = plot_unit_circle(title=title2, lang=lang)
        figures.append((cap2, fig2_bytes))

    # Stereometry / Geometry
    elif any(
        k in clean_t
        for k in ("стереометр", "параллелеп", "призм", "пирамид", "жазықтық", "геометр", "қима")
    ):
        cap1 = (
            "Сурет 1: Тетраэдр мен кубтың негізгі үш қимасы (диагональ, үшбұрыш, алтыбұрыш)"
            if lang == "kz"
            else "Рис. 1: Основные сечения многогранников (диагональное, треугольное, шестиугольное)"
        )
        fig1_bytes = plot_stereometry_sections_triad(lang=lang)
        figures.append((cap1, fig1_bytes))

        title2 = "Куб және A1BD қима жазықтығы" if lang == "kz" else "Куб и плоскость сечения A1BD"
        cap2 = (
            "Сурет 2: Кеңістіктегі фигураның параллельдік қасиеттері мен жазықтық қимасы"
            if lang == "kz"
            else "Рис. 2: Сечение многогранника и пространственные соотношения параллельности"
        )
        fig2_bytes = plot_stereometry_axonometry(title=title2, lang=lang)
        figures.append((cap2, fig2_bytes))

    # Functions, Monotonicity, Parity, Inverses
    elif any(
        k in clean_t
        for k in (
            "монотон",
            "функци",
            "жұп",
            "тақ",
            "кері",
            "период",
            "четн",
            "нечетн",
            "возраст",
            "убыван",
        )
    ):
        cap1 = (
            "Сурет 1: Сол жақта: параболаның өсу/кему аралықтары. Оң жақта: өспелі функцияның анықтамасы"
            if lang == "kz"
            else "Рис. 1: Слева: промежутки монотонности параболы. Справа: определение возрастающей функции"
        )
        fig1_bytes = plot_side_by_side_monotonicity(lang=lang)
        figures.append((cap1, fig1_bytes))

        cap2 = (
            "Сурет 2: Сол жақта: жұп функция (Oy-ке симметриялы). Оң жақта: тақ функция (O-ға симметриялы)"
            if lang == "kz"
            else "Рис. 2: Слева: четная функция (симметрия Oy). Справа: нечетная функция (симметрия O)"
        )
        fig2_bytes = plot_parity_functions(lang=lang)
        figures.append((cap2, fig2_bytes))

    # Physics / Kinematics / Mechanics
    elif subject == "Физика" or any(
        k in clean_t
        for k in ("лақтыр", "қозғалыс", "кинематик", "парабол", "жылдамдық", "бросок", "траектор")
    ):
        title1 = (
            "Көкжиекке бұрышпен лақтырылған дененің қозғалысы"
            if lang == "kz"
            else "Движение тела, брошенного под углом к горизонту"
        )
        cap1 = (
            "Сурет 1: Траектория параболасы, максимал көтерілу биіктігі H_max және ұшу қашықтығы L_max"
            if lang == "kz"
            else "Рис. 1: Парабола траектории, максимальная высота H_max и дальность L_max"
        )
        fig1_bytes = plot_kinematics_trajectory(title=title1, lang=lang)
        figures.append((cap1, fig1_bytes))

    # Generic Math Functions (Parabola, Monotonicity fallback)
    elif subject == "Математика":
        cap1 = (
            "Сурет 1: Сол жақта: параболаның өсу/кему аралықтары. Оң жақта: өспелі функцияның анықтамасы"
            if lang == "kz"
            else "Рис. 1: Слева: промежутки монотонности параболы. Справа: определение возрастающей функции"
        )
        fig1_bytes = plot_side_by_side_monotonicity(lang=lang)
        figures.append((cap1, fig1_bytes))

    return figures
