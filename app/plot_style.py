"""Academic plotting style for publishing-grade matplotlib diagrams and graphs.

Provides standardized fonts, palette, axis spines, and high-DPI rasterization.
"""

from typing import Any

PALETTE: dict[str, str] = {
    # Primary accent lines
    "primary": "#1d4ed8",  # Royal Blue / Sapphire
    "secondary": "#059669",  # Emerald Green
    "tertiary": "#ea580c",  # Deep Orange
    "quaternary": "#7c3aed",  # Deep Violet
    "crimson": "#dc2626",  # Alert / Highlight
    # Background and Canvas
    "bg": "#ffffff",
    "card_bg": "#f8fafc",
    # Text and labels
    "text": "#0f172a",  # Slate 900
    "subtext": "#475569",  # Slate 600
    "muted": "#94a3b8",  # Slate 400
    # Axes, Spines and Grids
    "axis": "#334155",  # Slate 700
    "grid": "#cbd5e1",  # Slate 300
    "zero_line": "#64748b",  # Slate 500
    # Shading and fills
    "fill_primary": "#dbeafe",  # Blue 100
    "fill_secondary": "#d1fae5",  # Emerald 100
    "fill_tertiary": "#ffedd5",  # Orange 100
}


def apply_academic_style() -> None:
    """Configures matplotlib rcParams for textbook-quality clean vector/raster rendering."""
    import matplotlib as mpl

    mpl.use("Agg")

    mpl.rcParams.update(
        {
            # Fonts: DejaVu Sans is universal, cross-platform and includes math/Cyrillic glyphs
            "font.family": "sans-serif",
            "font.sans-serif": [
                "DejaVu Sans",
                "Arial",
                "Helvetica",
                "Liberation Sans",
                "sans-serif",
            ],
            "font.size": 10.0,
            "axes.labelsize": 10.5,
            "axes.titlesize": 12.0,
            "axes.titleweight": "bold",
            "xtick.labelsize": 9.0,
            "ytick.labelsize": 9.0,
            "legend.fontsize": 9.0,
            "figure.titlesize": 13.0,
            # Math text
            "mathtext.fontset": "dejavusans",
            "mathtext.default": "regular",
            # Colors & Spines
            "figure.facecolor": PALETTE["bg"],
            "axes.facecolor": PALETTE["bg"],
            "axes.edgecolor": PALETTE["axis"],
            "axes.linewidth": 1.0,
            "axes.grid": True,
            "grid.color": PALETTE["grid"],
            "grid.linestyle": ":",
            "grid.linewidth": 0.8,
            "grid.alpha": 0.7,
            # Ticks
            "xtick.color": PALETTE["axis"],
            "ytick.color": PALETTE["axis"],
            "xtick.direction": "out",
            "ytick.direction": "out",
            # Saving
            "savefig.dpi": 300,
            "savefig.bbox": "tight",
            "savefig.pad_inches": 0.15,
            "savefig.facecolor": PALETTE["bg"],
            "savefig.edgecolor": "none",
        }
    )


def setup_math_axes(
    ax: Any,
    x_range: tuple[float, float] | None = None,
    y_range: tuple[float, float] | None = None,
    origin_arrows: bool = True,
) -> None:
    """Centers coordinate axes at (0, 0) for algebra/trigonometry graphs, hiding outer box."""
    # Hide top and right spines
    ax.spines["top"].set_color("none")
    ax.spines["right"].set_color("none")

    # Center bottom and left spines at (0, 0)
    ax.spines["left"].set_position("zero")
    ax.spines["bottom"].set_position("zero")
    ax.spines["left"].set_color(PALETTE["axis"])
    ax.spines["bottom"].set_color(PALETTE["axis"])
    ax.spines["left"].set_linewidth(1.1)
    ax.spines["bottom"].set_linewidth(1.1)

    if x_range:
        ax.set_xlim(x_range)
    if y_range:
        ax.set_ylim(y_range)

    # Optional arrowheads on axis ends
    if origin_arrows:
        ax.plot(
            1, 0, ">k", transform=ax.get_yaxis_transform(), clip_on=False, color=PALETTE["axis"]
        )
        ax.plot(
            0, 1, "^k", transform=ax.get_xaxis_transform(), clip_on=False, color=PALETTE["axis"]
        )
