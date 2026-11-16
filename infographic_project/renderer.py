"""renderer.py - High-resolution (300 DPI) textbook infographic renderer.

Renders vector arrows, callouts, titles, badges, and MathText formulas
over background images in a modern illustrated academic textbook style.
"""

import os
import re
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.patheffects as patheffects
import matplotlib.pyplot as plt
from PIL import Image, ImageDraw

# Configure high-quality academic typography & DejaVu fonts for Russian & MathText
plt.rcParams["font.family"] = "sans-serif"
plt.rcParams["font.sans-serif"] = [
    "DejaVu Sans",
    "Segoe UI",
    "Arial",
    "Calibri",
    "Helvetica",
]
plt.rcParams["mathtext.fontset"] = "dejavusans"
plt.rcParams["figure.dpi"] = 300
plt.rcParams["savefig.dpi"] = 300


def clean_mathtext(text: str) -> str:
    """Sanitizes formula text by replacing LaTeX \\text{...} with \\mathrm{...} for Matplotlib mathtext."""
    if not text:
        return ""
    # Matplotlib does not support \text{}, only \mathrm{}
    cleaned = re.sub(r"\\text\{([^{}]+)\}", r"\\mathrm{\1}", text)
    return cleaned


def create_gradient_fallback(width: int = 1600, height: int = 1000, topic: str = "") -> Image.Image:
    """Generates an aesthetic academic canvas (300 DPI grade) with soft off-white gradient

    and stylized geometric central illustration when running offline or in test mode.
    """
    img = Image.new("RGB", (width, height), color="#F8FAFC")
    draw = ImageDraw.Draw(img)

    # Soft radial/vertical gradient simulation
    for y in range(height):
        ratio = y / height
        # Gradient from soft pearl white (#FFFFFF) to subtle warm slate (#F1F5F9)
        r = int(255 - ratio * 14)
        g = int(255 - ratio * 10)
        b = int(255 - ratio * 6)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # Subtle isometric / grid guidelines in the background
    grid_color = (226, 232, 240, 100)
    center_x, center_y = width // 2, height // 2

    # Draw soft concentric circles around center
    for radius in [180, 320, 460]:
        draw.ellipse(
            [
                center_x - radius,
                center_y - radius,
                center_x + radius,
                center_y + radius,
            ],
            outline=grid_color,
            width=1,
        )

    # Stylized central object: Plant Cell or Engine or Physics Apparatus
    low_topic = topic.lower()
    if any(k in low_topic for k in ("клетк", "растени", "биолог", "cell")):
        # 3D Isometric Plant Cell
        # Outer Cell Wall (thick hexagon / rounded polygon)
        wall_pts = [
            (center_x - 260, center_y - 140),
            (center_x, center_y - 230),
            (center_x + 260, center_y - 140),
            (center_x + 260, center_y + 140),
            (center_x, center_y + 230),
            (center_x - 260, center_y + 140),
        ]
        draw.polygon(wall_pts, fill="#E6F4EA", outline="#34A853", width=6)

        # Inner Cytoplasm
        inner_pts = [
            (center_x - 230, center_y - 120),
            (center_x, center_y - 200),
            (center_x + 230, center_y - 120),
            (center_x + 230, center_y + 120),
            (center_x, center_y + 200),
            (center_x - 230, center_y + 120),
        ]
        draw.polygon(inner_pts, fill="#CEEAD6", outline="#1E8E3E", width=3)

        # Central Large Vacuole
        vac_pts = [
            (center_x - 90, center_y - 40),
            (center_x + 70, center_y - 80),
            (center_x + 130, center_y + 60),
            (center_x - 30, center_y + 90),
        ]
        draw.polygon(vac_pts, fill="#E8F0FE", outline="#4285F4", width=3)

        # Nucleus
        draw.ellipse(
            [center_x - 180, center_y - 70, center_x - 80, center_y + 30],
            fill="#FCE8E6",
            outline="#EA4335",
            width=3,
        )
        draw.ellipse(
            [center_x - 145, center_y - 35, center_x - 115, center_y - 5],
            fill="#C5221F",
        )

        # Chloroplasts (green ovals)
        for cx, cy in [
            (center_x + 110, center_y - 110),
            (center_x + 140, center_y - 10),
            (center_x - 140, center_y + 90),
            (center_x + 50, center_y + 130),
        ]:
            draw.ellipse(
                [cx - 35, cy - 20, cx + 35, cy + 20],
                fill="#81C995",
                outline="#137333",
                width=2,
            )

        # Mitochondria (orange ovals)
        for mx, my in [
            (center_x - 70, center_y - 130),
            (center_x + 80, center_y + 40),
            (center_x - 150, center_y + 30),
        ]:
            draw.ellipse(
                [mx - 30, my - 16, mx + 30, my + 16],
                fill="#FEF0D5",
                outline="#FBBC04",
                width=2,
            )

    else:
        # 3D Mechanical / Physics apparatus (Cylinder & Piston)
        draw.rectangle(
            [center_x - 180, center_y - 200, center_x + 180, center_y + 200],
            fill="#F1F5F9",
            outline="#475569",
            width=5,
        )
        # Piston block
        draw.rectangle(
            [center_x - 165, center_y - 40, center_x + 165, center_y + 70],
            fill="#94A3B8",
            outline="#334155",
            width=4,
        )
        # Connecting rod
        draw.polygon(
            [
                (center_x - 20, center_y + 70),
                (center_x + 20, center_y + 70),
                (center_x + 25, center_y + 180),
                (center_x - 25, center_y + 180),
            ],
            fill="#CBD5E1",
            outline="#64748B",
            width=3,
        )
        # Valves at top
        draw.rectangle(
            [center_x - 110, center_y - 220, center_x - 70, center_y - 195],
            fill="#3B82F6",
        )
        draw.rectangle(
            [center_x + 70, center_y - 220, center_x + 110, center_y - 195],
            fill="#EF4444",
        )
        # Combustion glow
        draw.ellipse(
            [center_x - 120, center_y - 160, center_x + 120, center_y - 50],
            fill="#FEF3C7",
            outline="#F59E0B",
            width=2,
        )

    return img


def render_infographic(
    image_input: str | Image.Image,
    layout_data: dict[str, Any],
    output_path: str = "result_300dpi.png",
    dpi: int = 300,
) -> str:
    """Renders high-definition vector arrows, callout boxes, titles, and formulas

    over the background image.

    Args:
        image_input: Path to raw_bg.png or a PIL Image instance.
        layout_data: Structured JSON layout from vision_planner containing:
                     'title', 'subtitle', 'callouts', and 'vectors'.
        output_path: Path to save the final 300 DPI composite image.
        dpi: Dots per inch resolution (default 300).

    Returns:
        Absolute path to the generated image file.
    """
    # 1. Load background image or create fallback
    if isinstance(image_input, str):
        if os.path.exists(image_input):
            bg_pil = Image.open(image_input).convert("RGB")
        else:
            bg_pil = create_gradient_fallback(topic=layout_data.get("title", "Конспект"))
    elif isinstance(image_input, Image.Image):
        bg_pil = image_input.convert("RGB")
    else:
        bg_pil = create_gradient_fallback(topic=layout_data.get("title", "Конспект"))

    img_w, img_h = bg_pil.size
    aspect = img_w / img_h

    # Figure size in inches at given aspect ratio
    fig_w_inch = 14.0
    fig_h_inch = fig_w_inch / aspect

    fig, ax = plt.subplots(figsize=(fig_w_inch, fig_h_inch), dpi=dpi, facecolor="#F8FAFC")

    # Coordinate system: 0.0 to 100.0 on both axes (0,0 is top-left, 100,100 is bottom-right)
    ax.imshow(bg_pil, extent=[0, 100, 100, 0], aspect="auto", zorder=1)
    ax.set_xlim(0, 100)
    ax.set_ylim(100, 0)  # Inverted so 0 is top
    ax.axis("off")

    # 2. Render Header Card (Top-Left)
    title = layout_data.get("title", "Учебный конспект")
    subtitle = layout_data.get("subtitle", "")

    header_text = f"{title}"
    if subtitle:
        header_text += f"\n{subtitle}"

    # Header Card Patch
    header_bbox = dict(
        boxstyle="round,pad=0.7,rounding_size=0.18",
        facecolor="#FFFFFF",
        edgecolor="#CBD5E1",
        lw=1.5,
        alpha=0.96,
    )
    ax.text(
        3.5,
        4.0,
        header_text,
        ha="left",
        va="top",
        fontsize=13,
        color="#0F172A",
        weight="bold",
        bbox=header_bbox,
        zorder=10,
        linespacing=1.35,
    )

    # 3. Render Vectors (Physical arrows, velocity, forces, etc.)
    vectors = layout_data.get("vectors") or []
    for vec in vectors:
        start = vec.get("start", [50, 50])
        end = vec.get("end", [60, 50])
        color = vec.get("color", "#2563EB")
        raw_label = vec.get("label", "")
        label = clean_mathtext(raw_label)
        label_pos = vec.get("label_pos", [(start[0] + end[0]) / 2, (start[1] + end[1]) / 2 - 2])

        # Draw vector arrow
        ax.annotate(
            "",
            xy=(end[0], end[1]),
            xytext=(start[0], start[1]),
            arrowprops=dict(
                arrowstyle="->,head_width=0.45,head_length=0.65",
                color=color,
                lw=2.8,
            ),
            zorder=6,
        )

        # Draw formula label with white halo stroke
        if label:
            t = ax.text(
                label_pos[0],
                label_pos[1],
                label,
                color=color,
                fontsize=11.5,
                weight="bold",
                ha="center",
                va="center",
                zorder=7,
            )
            t.set_path_effects(
                [
                    patheffects.withStroke(linewidth=3.5, foreground="white"),
                    patheffects.Normal(),
                ]
            )

    # 4. Render Callouts (Feature Markers + Dog-Leg Connectors + Cards)
    callouts = layout_data.get("callouts") or []

    for callout in callouts:
        pt = callout.get("point", [50, 50])
        box_pos = callout.get("box_pos", [15, 30])
        color = callout.get("color", "#2563EB")
        c_title = callout.get("title", "")
        raw_desc = callout.get("description", "")
        desc = clean_mathtext(raw_desc)

        # Target marker point on the object: high-contrast circle with white border
        ax.plot(
            pt[0],
            pt[1],
            "o",
            color=color,
            markersize=9.5,
            markeredgecolor="#FFFFFF",
            markeredgewidth=2.2,
            zorder=8,
        )
        # Small inner dot for clean technical precision
        ax.plot(
            pt[0],
            pt[1],
            "o",
            color="#FFFFFF",
            markersize=3.0,
            zorder=9,
        )

        # Format Card Text
        card_content = f"{c_title}"
        if desc:
            card_content += f"\n{desc}"

        # Card Alignment: left side cards align towards margins, right side towards edges
        is_left_side = box_pos[0] < 50
        ha_align = "left" if is_left_side else "right"

        # Determine connection style angle depending on sides
        angleA = 0 if is_left_side else 0
        angleB = 90

        # Draw callout box with connecting elbow line
        card_bbox = dict(
            boxstyle="round,pad=0.55,rounding_size=0.18",
            facecolor="#FFFFFF",
            edgecolor=color,
            lw=1.8,
            alpha=0.96,
        )

        ax.annotate(
            card_content,
            xy=(pt[0], pt[1]),
            xytext=(box_pos[0], box_pos[1]),
            ha=ha_align,
            va="center",
            multialignment="left",
            fontsize=10.5,
            color="#0F172A",
            weight="normal",
            bbox=card_bbox,
            arrowprops=dict(
                arrowstyle="-",
                color=color,
                lw=1.6,
                connectionstyle=f"angle3,angleA={angleA},angleB={angleB}",
            ),
            zorder=7,
            linespacing=1.3,
        )

    # 5. Bottom Textbook Watermark / Branding
    ax.text(
        96.5,
        97.5,
        "Knowly AI · Иллюстрированный конспект",
        ha="right",
        va="bottom",
        fontsize=8.5,
        color="#94A3B8",
        zorder=10,
    )

    # 6. Save final composite at exactly 300 DPI with tight margins
    plt.subplots_adjust(left=0, right=1, top=1, bottom=0)
    plt.savefig(
        output_path,
        dpi=dpi,
        facecolor=fig.get_facecolor(),
        edgecolor="none",
        bbox_inches="tight",
        pad_inches=0.08,
    )
    plt.close(fig)

    return os.path.abspath(output_path)
