"""app/textbook_engine.py - High-resolution (300 DPI) academic textbook infographic engine.

Implements the 3-phase textbook artifact pipeline:
  1. Clean background generation (authentic photographic, web, or academic gradient canvas).
  2. Coordinate and callout layout planning (via VLM or verified curated schemas).
  3. High-definition vector rendering at 300 DPI (dog-leg elbow callouts, MathText formulas,
     halo strokes, and academic typography on Slate-50 canvas).
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import textwrap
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

CLEAN_MODIFIERS = (
    ", 3D educational textbook illustration, isometric or cross-section view, "
    "clean soft off-white background, ample empty margins around the object, "
    "studio lighting, ultra detailed, strictly no text, no letters, no numbers, no labels, no arrows"
)

# Curated textbook schemas for zero-hallucination offline fallback
FALLBACK_SCHEMAS: dict[str, dict[str, Any]] = {
    "клетк": {
        "title": "Строение растительной клетки",
        "subtitle": "Основные органеллы и клеточные структуры растительного организма",
        "vectors": [],
        "callouts": [
            {
                "point": [34.0, 36.0],
                "box_pos": [5.0, 18.0],
                "title": "Клеточная стенка",
                "description": "Целлюлозный каркас: прочность и тургор",
                "color": "#16A34A",
            },
            {
                "point": [41.0, 48.0],
                "box_pos": [5.0, 42.0],
                "title": "Ядро с ядрышком",
                "description": "Хранение ДНК и регуляция транскрипции",
                "color": "#DC2626",
            },
            {
                "point": [42.0, 68.0],
                "box_pos": [5.0, 66.0],
                "title": "Митохондрия",
                "description": "Синтез $\\mathrm{ATP}$ при дыхании клетки",
                "color": "#D97706",
            },
            {
                "point": [54.0, 50.0],
                "box_pos": [95.0, 22.0],
                "title": "Центральная вакуоль",
                "description": "Водно-солевой баланс и осмотическое давление",
                "color": "#2563EB",
            },
            {
                "point": [58.0, 39.0],
                "box_pos": [95.0, 48.0],
                "title": "Хлоропласт",
                "description": "Фотосинтез: $\\mathrm{6CO_2 + 6H_2O \\to C_6H_{12}O_6 + 6O_2}$",
                "color": "#059669",
            },
            {
                "point": [52.0, 72.0],
                "box_pos": [95.0, 74.0],
                "title": "Цитоплазма",
                "description": "Внутренняя среда для метаболических путей",
                "color": "#0891B2",
            },
        ],
    },
    "двигател": {
        "title": "Двигатель внутреннего сгорания (ДВС)",
        "subtitle": "Термодинамический цикл четырёхтактного поршневого двигателя",
        "vectors": [
            {
                "start": [50.0, 48.0],
                "end": [50.0, 64.0],
                "label": "$\\vec{F}_{\\mathrm{газ}}$",
                "label_pos": [53.5, 56.0],
                "color": "#DC2626",
            },
            {
                "start": [50.0, 65.0],
                "end": [50.0, 78.0],
                "label": "$\\vec{v}_{\\mathrm{поршень}}$",
                "label_pos": [54.0, 71.5],
                "color": "#2563EB",
            },
        ],
        "callouts": [
            {
                "point": [43.0, 32.0],
                "box_pos": [5.0, 20.0],
                "title": "Впускной клапан",
                "description": "Подача горючей смеси: $\\Delta V > 0$",
                "color": "#2563EB",
            },
            {
                "point": [50.0, 30.0],
                "box_pos": [5.0, 45.0],
                "title": "Свеча зажигания",
                "description": "Искровой разряд: воспламенение топлива",
                "color": "#D97706",
            },
            {
                "point": [42.0, 52.0],
                "box_pos": [5.0, 70.0],
                "title": "Цилиндр",
                "description": "Рабочая камера: $p V = \\nu R T$",
                "color": "#475569",
            },
            {
                "point": [57.0, 32.0],
                "box_pos": [95.0, 20.0],
                "title": "Выпускной клапан",
                "description": "Отвод отработавших газов в атмосферу",
                "color": "#DC2626",
            },
            {
                "point": [50.0, 55.0],
                "box_pos": [95.0, 45.0],
                "title": "Поршень",
                "description": "Совершение механической работы: $A = p \\cdot \\Delta V$",
                "color": "#059669",
            },
            {
                "point": [50.0, 76.0],
                "box_pos": [95.0, 70.0],
                "title": "Шатун и коленвал",
                "description": "Преобразование движения во вращательный момент",
                "color": "#7C3AED",
            },
        ],
    },
    "кинематик": {
        "title": "Кинематика прямолинейного движения",
        "subtitle": "Векторы скорости, ускорения и уравнения равноускоренного движения",
        "vectors": [
            {
                "start": [42.0, 56.0],
                "end": [58.0, 56.0],
                "label": "$\\vec{v}(t) = \\vec{v}_0 + \\vec{a}t$",
                "label_pos": [50.0, 51.5],
                "color": "#059669",
            },
            {
                "start": [58.0, 56.0],
                "end": [68.0, 56.0],
                "label": "$\\vec{a} = \\mathrm{const}$",
                "label_pos": [63.0, 51.5],
                "color": "#D97706",
            },
        ],
        "callouts": [
            {
                "point": [38.0, 56.0],
                "box_pos": [5.0, 22.0],
                "title": "Начальное положение",
                "description": "Координата $x_0$ при $t = 0$",
                "color": "#2563EB",
            },
            {
                "point": [44.0, 64.0],
                "box_pos": [5.0, 55.0],
                "title": "Ось движения $OX$",
                "description": "Проекция пути: $s = v_0 t + \\frac{at^2}{2}$",
                "color": "#475569",
            },
            {
                "point": [58.0, 56.0],
                "box_pos": [95.0, 22.0],
                "title": "Конечная скорость",
                "description": "Связь без времени: $v^2 - v_0^2 = 2as$",
                "color": "#DC2626",
            },
            {
                "point": [50.0, 68.0],
                "box_pos": [95.0, 55.0],
                "title": "Сила трения",
                "description": "Направлена против движения: $F_{\\mathrm{тр}} = \\mu N$",
                "color": "#7C3AED",
            },
        ],
    },
    "кулон": {
        "title": "Закон Кулона и электростатика",
        "subtitle": "Силовое взаимодействие точечных электрических зарядов в вакууме",
        "vectors": [
            {
                "start": [35.0, 50.0],
                "end": [44.0, 50.0],
                "label": "$\\vec{F}_{12}$",
                "label_pos": [39.5, 45.0],
                "color": "#DC2626",
            },
            {
                "start": [65.0, 50.0],
                "end": [56.0, 50.0],
                "label": "$\\vec{F}_{21}$",
                "label_pos": [60.5, 45.0],
                "color": "#2563EB",
            },
        ],
        "callouts": [
            {
                "point": [32.0, 50.0],
                "box_pos": [5.0, 25.0],
                "title": "Положительный заряд $+q_1$",
                "description": "Источник радиального электрического поля",
                "color": "#DC2626",
            },
            {
                "point": [50.0, 50.0],
                "box_pos": [5.0, 65.0],
                "title": "Расстояние $r$",
                "description": "Сила обратно пропорциональна квадрату: $F \\sim \\frac{1}{r^2}$",
                "color": "#059669",
            },
            {
                "point": [68.0, 50.0],
                "box_pos": [95.0, 25.0],
                "title": "Отрицательный заряд $-q_2$",
                "description": "Линии напряженности входят в заряд",
                "color": "#2563EB",
            },
            {
                "point": [50.0, 42.0],
                "box_pos": [95.0, 65.0],
                "title": "Формула закона",
                "description": "$F = k \\cdot \\frac{|q_1 q_2|}{r^2}$, где $k = 9\\cdot 10^9\\,\\mathrm{Н\\cdot м^2/Кл^2}$",
                "color": "#D97706",
            },
        ],
    },
}


def clean_mathtext(text: str) -> str:
    """Sanitizes formula text by replacing LaTeX \\text{...} with \\mathrm{...} and

    normalizing fractions for Matplotlib mathtext.
    """
    if not text:
        return ""
    # Matplotlib does not support \text{}, only \mathrm{}
    cleaned = re.sub(r"\\text\{([^{}]+)\}", r"\\mathrm{\1}", text)
    cleaned = re.sub(r"\\(?:t|d)frac\{", r"\\frac{", cleaned)
    cleaned = re.sub(r"\\(?:displaystyle|limits)", "", cleaned)
    return cleaned


def wrap_callout_description(desc: str, width: int = 38) -> str:
    """Wraps callout description text cleanly at width, respecting $...$ MathText spans."""
    if not desc or len(desc) <= width:
        return desc or ""
    if "$" not in desc:
        return textwrap.fill(desc, width=width)

    parts = re.split(r"(\$[^\$]+\$)", desc)
    wrapped_lines: list[str] = []
    current_line = ""

    for part in parts:
        if not part:
            continue
        if part.startswith("$") and part.endswith("$"):
            if current_line and len(current_line) + len(part) > width:
                wrapped_lines.append(current_line.strip())
                current_line = part
            else:
                current_line += part
        else:
            words = part.split(" ")
            for w in words:
                if not w:
                    continue
                if current_line and len(current_line) + len(w) + 1 > width:
                    wrapped_lines.append(current_line.strip())
                    current_line = w
                else:
                    current_line = f"{current_line} {w}".strip() if current_line else w

    if current_line:
        wrapped_lines.append(current_line.strip())

    return "\n".join(wrapped_lines)


def create_gradient_fallback(width: int = 1600, height: int = 1000, topic: str = "") -> Image.Image:
    """Generates an aesthetic academic canvas (300 DPI grade) with soft off-white gradient

    and stylized geometric central illustration for zero-dependency offline rendering.
    """
    img = Image.new("RGB", (width, height), color="#F8FAFC")
    draw = ImageDraw.Draw(img)

    # Soft vertical gradient simulation (slate-50 to pearl white)
    for y in range(height):
        ratio = y / height
        r = int(255 - ratio * 14)
        g = int(255 - ratio * 10)
        b = int(255 - ratio * 6)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # Subtle isometric guidelines around center
    grid_color = (226, 232, 240, 100)
    center_x, center_y = width // 2, height // 2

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

    low_topic = topic.lower()

    if any(k in low_topic for k in ("клетк", "растени", "биолог", "cell", "фотосинтез")):
        # 3D Plant Cell
        wall_pts = [
            (center_x - 260, center_y - 140),
            (center_x, center_y - 230),
            (center_x + 260, center_y - 140),
            (center_x + 260, center_y + 140),
            (center_x, center_y + 230),
            (center_x - 260, center_y + 140),
        ]
        draw.polygon(wall_pts, fill="#E6F4EA", outline="#34A853", width=6)

        inner_pts = [
            (center_x - 230, center_y - 120),
            (center_x, center_y - 200),
            (center_x + 230, center_y - 120),
            (center_x + 230, center_y + 120),
            (center_x, center_y + 200),
            (center_x - 230, center_y + 120),
        ]
        draw.polygon(inner_pts, fill="#CEEAD6", outline="#1E8E3E", width=3)

        # Vacuole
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

        # Chloroplasts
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

        # Mitochondria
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

    elif any(k in low_topic for k in ("двигател", "двс", "поршен", "цилиндр", "термодинамик")):
        # Internal combustion engine cylinder & piston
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
        # Valves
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

    elif any(k in low_topic for k in ("кулон", "заряд", "электр", "coulomb")):
        # Two interacting electric point charges
        # Charge 1 (+q)
        draw.ellipse(
            [center_x - 280, center_y - 60, center_x - 160, center_y + 60],
            fill="#FEE2E2",
            outline="#DC2626",
            width=4,
        )
        draw.line(
            [(center_x - 235, center_y), (center_x - 205, center_y)],
            fill="#DC2626",
            width=4,
        )
        draw.line(
            [(center_x - 220, center_y - 15), (center_x - 220, center_y + 15)],
            fill="#DC2626",
            width=4,
        )

        # Charge 2 (-q)
        draw.ellipse(
            [center_x + 160, center_y - 60, center_x + 280, center_y + 60],
            fill="#DBEAFE",
            outline="#2563EB",
            width=4,
        )
        draw.line(
            [(center_x + 205, center_y), (center_x + 235, center_y)],
            fill="#2563EB",
            width=4,
        )

        # Distance dashed axis
        draw.line(
            [(center_x - 160, center_y + 120), (center_x + 160, center_y + 120)],
            fill="#64748B",
            width=2,
        )
        draw.line(
            [(center_x - 160, center_y + 110), (center_x - 160, center_y + 130)],
            fill="#64748B",
            width=2,
        )
        draw.line(
            [(center_x + 160, center_y + 110), (center_x + 160, center_y + 130)],
            fill="#64748B",
            width=2,
        )

    else:
        # Universal Physics / Mechanics laboratory carriage on rail
        draw.line(
            [center_x - 360, center_y + 80, center_x + 360, center_y + 80],
            fill="#475569",
            width=6,
        )
        draw.rectangle(
            [center_x - 160, center_y - 60, center_x + 160, center_y + 60],
            fill="#EFF6FF",
            outline="#2563EB",
            width=4,
        )
        draw.ellipse(
            [center_x - 120, center_y + 60, center_x - 60, center_y + 120],
            fill="#1E293B",
            outline="#0F172A",
            width=3,
        )
        draw.ellipse(
            [center_x + 60, center_y + 60, center_x + 120, center_y + 120],
            fill="#1E293B",
            outline="#0F172A",
            width=3,
        )

    return img


def get_curated_fallback_schema(topic: str) -> dict[str, Any]:
    """Provides a guaranteed textbook layout with correct coordinates and formulas."""
    low = topic.lower()
    for key, schema in FALLBACK_SCHEMAS.items():
        if key in low:
            return schema

    # Universal high-quality educational schema
    return {
        "title": topic.strip().capitalize() if topic else "Учебный конспект",
        "subtitle": "Принципиальная схема, физические параметры и ключевые законы",
        "vectors": [
            {
                "start": [45.0, 50.0],
                "end": [58.0, 50.0],
                "label": "$\\vec{v} = \\mathrm{const}$",
                "label_pos": [51.5, 46.0],
                "color": "#2563EB",
            }
        ],
        "callouts": [
            {
                "point": [42.0, 40.0],
                "box_pos": [5.0, 22.0],
                "title": "Основной модуль",
                "description": "Центральный функциональный узел системы",
                "color": "#2563EB",
            },
            {
                "point": [40.0, 60.0],
                "box_pos": [5.0, 55.0],
                "title": "Контур управления",
                "description": "Стабилизация рабочих параметров: $\\Delta E = 0$",
                "color": "#059669",
            },
            {
                "point": [58.0, 40.0],
                "box_pos": [95.0, 22.0],
                "title": "Входной канал",
                "description": "Подача энергетического потока",
                "color": "#D97706",
            },
            {
                "point": [60.0, 60.0],
                "box_pos": [95.0, 55.0],
                "title": "Выходной контур",
                "description": "Полезная мощность: $P = \\frac{A}{t}$",
                "color": "#DC2626",
            },
        ],
    }


async def plan_vlm_layout(image_input: str | Image.Image | bytes, topic: str) -> dict[str, Any]:
    """Analyzes the background image using Gemini VLM to detect exact feature points

    and generate coordinate callouts and physical vectors.
    Falls back to curated schemas if offline or on network failure.
    """
    gemini_key = os.getenv("GEMINI_API_KEY")

    if gemini_key:
        try:
            if isinstance(image_input, str) and os.path.exists(image_input):
                with open(image_input, "rb") as f:
                    b64_img = base64.b64encode(f.read()).decode("utf-8")
            elif isinstance(image_input, Image.Image):
                buf = io.BytesIO()
                image_input.save(buf, format="PNG")
                b64_img = base64.b64encode(buf.getvalue()).decode("utf-8")
            elif isinstance(image_input, bytes):
                b64_img = base64.b64encode(image_input).decode("utf-8")
            else:
                b64_img = ""

            if b64_img:
                system_prompt = (
                    "You are an expert scientific textbook cartographer and VLM annotator. "
                    "Analyze the provided image and create a professional textbook diagram schema with precise coordinates.\n\n"
                    "JSON SCHEMA SPECIFICATION:\n"
                    "{\n"
                    '  "title": "<Concise Russian textbook title>",\n'
                    '  "subtitle": "<Informative one-line Russian subtitle explaining the concept>",\n'
                    '  "vectors": [\n'
                    '    {"start": [x, y], "end": [x, y], "label": "\\\\mathrm{MathText}", "label_pos": [x, y], "color": "#HEX"}\n'
                    "  ],\n"
                    '  "callouts": [\n'
                    '    {"point": [x, y], "box_pos": [x, y], "title": "<Detail Name in Russian>", "description": "<Function or formula in MathText>", "color": "#HEX"}\n'
                    "  ]\n"
                    "}\n\n"
                    "STRICT COORDINATE & PLACEMENT RULES:\n"
                    "1. All coordinates are percentages from 0.0 to 100.0 (where [0, 0] is top-left, [100, 100] is bottom-right).\n"
                    "2. 'point' must point directly at a visible feature on the central object (typically x: 30-70, y: 20-80).\n"
                    "3. 'box_pos' MUST be placed strictly in the outer margins to avoid covering the object:\n"
                    "   - Left margin callouts: x: 4.0 - 15.0\n"
                    "   - Right margin callouts: x: 88.0 - 96.0\n"
                    "4. Vertical spacing: vertically adjacent callout boxes on the same side must have a delta-y of AT LEAST 15.0% to prevent overlapping cards.\n"
                    "5. Provide exactly 4 to 6 callouts divided evenly between left and right margins.\n"
                    "6. Formulas must use standard Matplotlib MathText syntax. STRICTLY FORBIDDEN to use \\\\text{...}; use \\\\mathrm{...} instead!\n"
                    "7. Palette: Use distinct elegant academic colors (#2563EB, #059669, #D97706, #DC2626, #7C3AED, #0891B2).\n"
                    "Respond ONLY with valid JSON."
                )

                from openai import AsyncOpenAI

                client = AsyncOpenAI(
                    api_key=gemini_key,
                    base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
                )

                primary_model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
                models_to_try = [primary_model]
                if "gemini-2.5-flash" not in models_to_try:
                    models_to_try.append("gemini-2.5-flash")
                if "gemini-flash-latest" not in models_to_try:
                    models_to_try.append("gemini-flash-latest")

                for model_name in models_to_try:
                    try:
                        response = await asyncio.wait_for(
                            client.chat.completions.create(
                                model=model_name,
                                messages=[
                                    {"role": "system", "content": system_prompt},
                                    {
                                        "role": "user",
                                        "content": [
                                            {
                                                "type": "text",
                                                "text": f"Тема конспекта: {topic}. Разметь ключевые детали на изображении со строгими отступами.",
                                            },
                                            {
                                                "type": "image_url",
                                                "image_url": {
                                                    "url": f"data:image/png;base64,{b64_img}"
                                                },
                                            },
                                        ],
                                    },
                                ],
                                response_format={"type": "json_object"},
                                temperature=0.2,
                            ),
                            timeout=12.0,
                        )
                        content = response.choices[0].message.content
                        if content:
                            clean_json = content.strip()
                            if "```" in clean_json:
                                clean_json = re.sub(r"^```(?:json)?\s*", "", clean_json)
                                clean_json = re.sub(r"\s*```$", "", clean_json)
                            data = json.loads(clean_json)
                            if data.get("title") and data.get("callouts"):
                                return data
                    except Exception:
                        continue
        except Exception:
            pass

    return get_curated_fallback_schema(topic)


def render_textbook_infographic(
    image_input: str | Image.Image | bytes,
    layout_data: dict[str, Any],
    output_path: str | None = None,
    dpi: int = 300,
) -> bytes:
    """Renders high-definition vector arrows, callout boxes, titles, and formulas

    over the background image at 300 DPI.

    Args:
        image_input: Path to image, PIL Image instance, or raw image bytes.
        layout_data: Structured JSON layout containing 'title', 'subtitle', 'callouts', 'vectors'.
        output_path: Optional path to save image file on disk.
        dpi: Target resolution (default 300 DPI).

    Returns:
        PNG image bytes.
    """
    # 1. Load background image or create fallback
    if isinstance(image_input, str):
        if os.path.exists(image_input):
            bg_pil = Image.open(image_input).convert("RGB")
        else:
            bg_pil = create_gradient_fallback(topic=layout_data.get("title", ""))
    elif isinstance(image_input, Image.Image):
        bg_pil = image_input.convert("RGB")
    elif isinstance(image_input, bytes):
        bg_pil = Image.open(io.BytesIO(image_input)).convert("RGB")
    else:
        bg_pil = create_gradient_fallback(topic=layout_data.get("title", ""))

    img_w, img_h = bg_pil.size
    aspect = img_w / img_h if img_h > 0 else 1.6

    fig_w_inch = 14.0
    fig_h_inch = fig_w_inch / aspect

    fig, ax = plt.subplots(figsize=(fig_w_inch, fig_h_inch), dpi=dpi, facecolor="#F8FAFC")

    # Coordinate system: 0.0 to 100.0 on both axes (0,0 is top-left, 100,100 is bottom-right)
    ax.imshow(bg_pil, extent=[0, 100, 100, 0], aspect="auto", zorder=1)
    ax.set_xlim(0, 100)
    ax.set_ylim(100, 0)
    ax.axis("off")

    # 2. Render Header Card (Top-Left)
    title = layout_data.get("title", "Учебный конспект")
    subtitle = layout_data.get("subtitle", "")

    header_text = f"{title}"
    if subtitle:
        header_text += f"\n{subtitle}"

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

    # 3. Render Vectors (Physical arrows, velocity, forces)
    vectors = layout_data.get("vectors") or []
    for vec in vectors:
        start = vec.get("start", [50, 50])
        end = vec.get("end", [60, 50])
        color = vec.get("color", "#2563EB")
        raw_label = vec.get("label", "")
        label = clean_mathtext(raw_label)
        label_pos = vec.get("label_pos", [(start[0] + end[0]) / 2, (start[1] + end[1]) / 2 - 2])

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

        # High-contrast target marker dot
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
        ax.plot(
            pt[0],
            pt[1],
            "o",
            color="#FFFFFF",
            markersize=3.0,
            zorder=9,
        )

        card_content = f"{c_title}"
        if desc:
            wrapped_desc = wrap_callout_description(desc, width=38)
            card_content += f"\n{wrapped_desc}"

        is_left_side = box_pos[0] < 50
        ha_align = "left" if is_left_side else "right"
        angleA = 0
        angleB = 90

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
        "Knowly AI · Иллюстрированный конспект (300 DPI)",
        ha="right",
        va="bottom",
        fontsize=8.5,
        color="#94A3B8",
        zorder=10,
    )

    plt.subplots_adjust(left=0, right=1, top=1, bottom=0)
    buf = io.BytesIO()
    plt.savefig(
        buf,
        format="png",
        dpi=dpi,
        facecolor=fig.get_facecolor(),
        edgecolor="none",
        bbox_inches="tight",
        pad_inches=0.08,
    )
    plt.close(fig)

    out_bytes = buf.getvalue()
    if output_path:
        with open(output_path, "wb") as f:
            f.write(out_bytes)

    return out_bytes


def generate_textbook_poster(
    topic: str,
    subject: str = "Общее",
    image_input: str | Image.Image | bytes | None = None,
    dpi: int = 300,
) -> bytes:
    """Synchronous high-level entrypoint: generates a 300 DPI academic textbook poster

    for the specified educational topic.
    """
    layout = get_curated_fallback_schema(topic)
    if not image_input:
        image_input = create_gradient_fallback(topic=topic)
    return render_textbook_infographic(image_input, layout_data=layout, dpi=dpi)


async def generate_textbook_poster_async(
    topic: str,
    subject: str = "Общее",
    user_query: str = "",
    dpi: int = 300,
) -> tuple[bytes, str]:
    """Async 3-phase textbook pipeline:

    1. Attempts to fetch verified authentic image from web or generates gradient canvas.
    2. Plans layout via VLM (or curated schema).
    3. Renders 300 DPI poster with MathText and callouts.
    Returns (png_bytes, caption).
    """
    effective_topic = topic or user_query or "Конспект"
    bg_img: Any = None
    source_name = ""

    # Phase 1: Try to find verified high-res image from Wikimedia Commons
    try:
        from app.web_image_search import download_verified_image, search_web_image

        results = await search_web_image(effective_topic, count=2)
        if results:
            img_bytes, mime, meta = await download_verified_image(
                results[0]["url"], timeout_seconds=8.0
            )
            if img_bytes:
                bg_img = img_bytes
                source_name = results[0].get("source") or "Wikimedia Commons"
    except Exception:
        pass

    if not bg_img:
        bg_img = create_gradient_fallback(topic=effective_topic)

    # Phase 2: Plan VLM layout
    layout = await plan_vlm_layout(bg_img, effective_topic)

    # Phase 3: High-definition 300 DPI rendering
    poster_bytes = await asyncio.to_thread(
        render_textbook_infographic,
        bg_img,
        layout_data=layout,
        dpi=dpi,
    )

    title = layout.get("title", effective_topic)
    source_info = f"\n📌 Основа: {source_name}" if source_name else ""
    caption = (
        f"📚 Иллюстрированный конспект 300 DPI: «{title}»\n"
        f"Высокоточная векторная разметка, формулы и академическая типографика.{source_info}"
    )

    return poster_bytes, caption
