"""Academic plotting style for publishing-grade matplotlib diagrams and graphs.

Provides standardized fonts, dynamic theme-aware palette, axis spines, and high-DPI rasterization.
"""

from typing import Any


class AcademicPalette(dict):
    """Palette dictionary that supports key lookup, integer indexing, and fallback defaults."""

    _INDEX_KEYS = ("primary", "secondary", "tertiary", "quaternary", "crimson")

    def __getitem__(self, key: Any) -> str:
        if isinstance(key, int):
            color_key = self._INDEX_KEYS[key % len(self._INDEX_KEYS)]
            return super().get(color_key, "#1d4ed8")
        skey = str(key).lower().strip()
        if skey in self:
            return super().__getitem__(skey)
        alias_map = {
            "black": "#0f172a",
            "white": "#ffffff",
            "blue": "#1d4ed8",
            "green": "#059669",
            "orange": "#ea580c",
            "purple": "#7c3aed",
            "red": "#dc2626",
            "accent": super().get("secondary", "#d97706"),
            "gray": "#64748b",
            "grey": "#64748b",
            "dark": "#0f172a",
            "light": "#f8fafc",
        }
        return alias_map.get(skey, super().get("primary", "#1d4ed8"))


PALETTE: dict[str, str] = AcademicPalette(
    {
        "primary": "#1d4ed8",
        "secondary": "#d97706",
        "tertiary": "#059669",
        "quaternary": "#7c3aed",
        "crimson": "#dc2626",
        "bg": "#ffffff",
        "card_bg": "#f8fafc",
        "text": "#0f172a",
        "subtext": "#475569",
        "muted": "#94a3b8",
        "axis": "#334155",
        "grid": "#cbd5e1",
        "zero_line": "#64748b",
        "fill_primary": "#dbeafe",
        "fill_secondary": "#fef3c7",
        "fill_tertiary": "#d1fae5",
    }
)


def _lighten_hex(hex_color: str, blend_white: float = 0.84) -> str:
    """Blends a hex color toward white for clean soft fills."""
    s = (hex_color or "#1d4ed8").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        return "#dbeafe"
    try:
        r = int(s[0:2], 16)
        g = int(s[2:4], 16)
        b = int(s[4:6], 16)
        nr = int(r + (255 - r) * blend_white)
        ng = int(g + (255 - g) * blend_white)
        nb = int(b + (255 - b) * blend_white)
        return f"#{nr:02x}{ng:02x}{nb:02x}"
    except ValueError:
        return "#dbeafe"


def apply_academic_style(
    primary_hex: str | None = None,
    accent_hex: str | None = None,
) -> None:
    """Configures matplotlib rcParams and updates PALETTE with dynamic design_theme colors."""
    import matplotlib as mpl
    from cycler import cycler

    mpl.use("Agg")

    if primary_hex and primary_hex.startswith("#"):
        PALETTE["primary"] = primary_hex
        PALETTE["fill_primary"] = _lighten_hex(primary_hex, 0.85)
    if accent_hex and accent_hex.startswith("#"):
        PALETTE["secondary"] = accent_hex
        PALETTE["fill_secondary"] = _lighten_hex(accent_hex, 0.86)

    color_cycle = [
        PALETTE["primary"],
        PALETTE["secondary"],
        PALETTE["tertiary"],
        PALETTE["quaternary"],
        PALETTE["crimson"],
    ]

    mpl.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": [
                "DejaVu Sans",
                "Arial",
                "Helvetica",
                "Liberation Sans",
                "sans-serif",
            ],
            "font.size": 9.5,
            "axes.labelsize": 10.0,
            "axes.titlesize": 11.0,
            "axes.titleweight": "bold",
            "axes.prop_cycle": cycler(color=color_cycle),
            "xtick.labelsize": 8.8,
            "ytick.labelsize": 8.8,
            "legend.fontsize": 8.8,
            "figure.titlesize": 12.0,
            "mathtext.fontset": "dejavusans",
            "mathtext.default": "regular",
            "figure.facecolor": PALETTE["bg"],
            "axes.facecolor": PALETTE["bg"],
            "axes.edgecolor": PALETTE["axis"],
            "axes.linewidth": 1.0,
            "axes.grid": True,
            "grid.color": PALETTE["grid"],
            "grid.linestyle": ":",
            "grid.linewidth": 0.8,
            "grid.alpha": 0.65,
            "axes.xmargin": 0.12,
            "axes.ymargin": 0.12,
            "xtick.color": PALETTE["axis"],
            "ytick.color": PALETTE["axis"],
            "xtick.direction": "out",
            "ytick.direction": "out",
            "savefig.dpi": 300,
            "savefig.bbox": "tight",
            "savefig.pad_inches": 0.14,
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
    ax.spines["top"].set_color("none")
    ax.spines["right"].set_color("none")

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

    if origin_arrows:
        ax.plot(
            1,
            0,
            marker=">",
            linestyle="none",
            transform=ax.get_yaxis_transform(),
            clip_on=False,
            color=PALETTE["axis"],
        )
        ax.plot(
            0,
            1,
            marker="^",
            linestyle="none",
            transform=ax.get_xaxis_transform(),
            clip_on=False,
            color=PALETTE["axis"],
        )
