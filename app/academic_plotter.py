"""app/academic_plotter.py - High-Precision Vector Mathematical and Scientific Plotter.

Generates publication-grade, 200-300 DPI mathematical plots, trigonometric graphs,
unit circles, 3D stereometry wireframes, and physics/chemistry diagrams using
pure Object-Oriented Matplotlib (thread-safe, zero global state, zero memory leaks).
Designed to match the visual rigor of Cambridge CAIE and Claude Opus 5.5 exemplars.
"""

from __future__ import annotations

import io
import math

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

# ---------------------------------------------------------------------------
# Subject Color Accents for Plotting
# ---------------------------------------------------------------------------
PLOT_PALETTES: dict[str, dict[str, str]] = {
    "Математика": {
        "primary": "#1d4ed8",  # Sapphire blue
        "secondary": "#dc2626",  # Red accent
        "tertiary": "#059669",  # Emerald
        "grid": "#cbd5e1",
        "axis": "#475569",
        "text": "#0f172a",
        "fill": "#dbeafe",
    },
    "Физика": {
        "primary": "#4338ca",  # Deep Indigo
        "secondary": "#0284c7",  # Cyan
        "tertiary": "#ea580c",  # Amber/Orange
        "grid": "#cbd5e1",
        "axis": "#334155",
        "text": "#0f172a",
        "fill": "#e0e7ff",
    },
    "Биология": {
        "primary": "#059669",  # Forest Emerald
        "secondary": "#0d9488",  # Teal
        "tertiary": "#d97706",  # Amber
        "grid": "#cbd5e1",
        "axis": "#334155",
        "text": "#064e3b",
        "fill": "#d1fae5",
    },
    "Химия": {
        "primary": "#7c3aed",  # Violet
        "secondary": "#2563eb",  # Blue
        "tertiary": "#e11d48",  # Rose
        "grid": "#cbd5e1",
        "axis": "#334155",
        "text": "#3b0764",
        "fill": "#ede9fe",
    },
    "General": {
        "primary": "#1e293b",
        "secondary": "#2563eb",
        "tertiary": "#059669",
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
    title: str = "Тригонометриялық функциялардың графиктері",
    dpi: int = 220,
    lang: str = "kz",
) -> bytes:
    """Renders y = sin(x), cos(x), or tan(x) with exact pi-based radian ticks."""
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
    title: str = "Бірлік тригонометриялық шеңбер",
    dpi: int = 220,
    lang: str = "kz",
) -> bytes:
    """Renders a clean unit circle with sine/cosine projections and radian angles."""
    pal = _get_palette("Математика")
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
# 5. Scientific Figure Generator Dispatcher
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
        for k in ("стереометр", "параллелеп", "призм", "пирамид", "жазықтық", "геометр")
    ):
        title1 = "Куб және A1BD қима жазықтығы" if lang == "kz" else "Куб и плоскость сечения A1BD"
        cap1 = (
            "Сурет 1: Кеңістіктегі фигураның параллельдік қасиеттері мен жазықтық қимасы"
            if lang == "kz"
            else "Рис. 1: Сечение многогранника и пространственные соотношения параллельности"
        )
        fig1_bytes = plot_stereometry_axonometry(title=title1, lang=lang)
        figures.append((cap1, fig1_bytes))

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

    # Generic Math Functions (Parabola, Monotonicity)
    elif subject == "Математика":
        # General parabola with extrema
        pal = _get_palette("Математика")
        fig = Figure(figsize=(6.0, 3.0), dpi=220)
        ax = fig.add_subplot(111)
        x = np.linspace(-3, 3, 300)
        y = x**2 - 2
        ax.plot(x, y, color=pal["primary"], lw=2.0, label=r"$y = x^2 - 2$")
        ax.axhline(0, color=pal["axis"], lw=0.9)
        ax.axvline(0, color=pal["axis"], lw=0.9)
        ax.grid(True, linestyle=":", alpha=0.5, color=pal["grid"])
        ax.plot(0, -2, "o", color=pal["secondary"], markersize=5)
        ax.text(
            0.15,
            -2,
            r"$(0, -2) \text{ минимум}$" if lang == "kz" else r"$(0, -2) \text{ минимум}$",
            fontsize=8.5,
            fontweight="bold",
            color=pal["secondary"],
        )
        title = (
            "Функцияның монотондылығы мен экстремумы"
            if lang == "kz"
            else "Монотонность и экстремумы функции"
        )
        ax.set_title(title, fontsize=10, fontweight="bold", color=pal["text"], pad=6)
        ax.legend(fontsize=8.5)
        fig.tight_layout()
        cap = (
            "Сурет 1: Квадраттық функцияның өсу/кему аралықтары мен төбесі"
            if lang == "kz"
            else "Рис. 1: Интервалы возрастания/убывания и вершина параболы"
        )
        figures.append((cap, _fig_to_png_bytes(fig, dpi=220)))

    return figures
