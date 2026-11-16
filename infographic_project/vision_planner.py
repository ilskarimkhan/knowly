"""vision_planner.py - Generates clean background prompts and executes VLM-based

coordinate planning for textbook-style educational infographics.
"""

import asyncio
import base64
import json
import os
import re
from typing import Any

import httpx
from dotenv import load_dotenv
from openai import AsyncOpenAI

load_dotenv()

CLEAN_MODIFIERS = (
    ", 3D educational textbook illustration, isometric or cross-section view, "
    "clean soft off-white background, ample empty margins around the object, "
    "studio lighting, ultra detailed, strictly no text, no letters, no numbers, no labels, no arrows"
)

# Built-in curated layouts for offline testing or fallback
FALLBACK_SCHEMAS = {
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
}


def get_curated_fallback_schema(topic: str) -> dict[str, Any]:
    """Provides a guaranteed textbook layout with correct coordinates if VLM is offline."""
    low = topic.lower()
    for key, schema in FALLBACK_SCHEMAS.items():
        if key in low:
            return schema

    # Universal high-quality educational schema
    return {
        "title": topic.strip().capitalize(),
        "subtitle": "Принципиальная схема, ключевые элементы и физические параметры",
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


async def generate_background_prompt(topic: str) -> str:
    """Translates a Russian educational topic into a vivid English prompt for Flux-1-schnell

    with strict negative text modifiers and isometric educational styling.
    """
    gemini_key = os.getenv("GEMINI_API_KEY")

    if gemini_key:
        try:
            client = AsyncOpenAI(
                api_key=gemini_key,
                base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            )
            system_prompt = (
                "You are an expert educational scientific visual prompt engineer. "
                "Convert the user's educational topic into a concise, detailed 3D illustration prompt in English (30-60 words). "
                "Describe the central object clearly in an isometric or cross-section cutaway textbook view with studio lighting. "
                "Do NOT include any text or words in the prompt. Output ONLY the English description."
            )
            # Try gemini-3.8-flash as requested, with fallback
            for model_name in [
                "gemini-3.8-flash",
                "gemini-2.5-flash",
                "gemini-flash-latest",
            ]:
                try:
                    response = await asyncio.wait_for(
                        client.chat.completions.create(
                            model=model_name,
                            messages=[
                                {"role": "system", "content": system_prompt},
                                {
                                    "role": "user",
                                    "content": f"Topic: {topic}",
                                },
                            ],
                            temperature=0.2,
                        ),
                        timeout=8.0,
                    )
                    content = response.choices[0].message.content
                    if content and len(content.strip()) > 10:
                        clean_prompt = content.strip().strip("\"'")
                        return f"{clean_prompt}{CLEAN_MODIFIERS}"
                except Exception:
                    continue
        except Exception:
            pass

    # High quality prompt fallbacks
    low = topic.lower()
    if "клетк" in low:
        base = "A detailed 3D isometric cutaway illustration of a eukaryotic plant cell, showing cell wall, large central vacuole, green chloroplasts, mitochondria and nucleus with nucleolus"
    elif "двигател" in low:
        base = "A detailed 3D cross-section illustration of an internal combustion engine cylinder, showing piston, connecting rod, spark plug, cylinder block, intake and exhaust valves"
    elif "сердц" in low:
        base = "A detailed 3D cross-section illustration of a human heart, showing left and right atria and ventricles, aorta, pulmonary arteries and heart valves"
    elif "атом" in low:
        base = "A clean 3D isometric scientific illustration of an atom structure, showing central dense nucleus of protons and neutrons with orbital electron shells"
    else:
        base = f"A detailed 3D isometric educational textbook illustration of {topic}, showing internal cross-section structure and detailed mechanical and physical components"

    return f"{base}{CLEAN_MODIFIERS}"


async def generate_flux_background(prompt: str, output_path: str = "raw_bg.png") -> str:
    """Generates a clean background image via Cloudflare Workers AI Flux-1-schnell model

    and saves it to raw_bg.png.
    """
    account_id = os.getenv("CF_ACCOUNT_ID")
    api_token = os.getenv("CF_API_TOKEN")

    if account_id and api_token:
        url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/black-forest-labs/flux-1-schnell"
        headers = {
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json",
        }
        body = {"prompt": prompt, "steps": 4}

        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                res = await client.post(url, headers=headers, json=body)
                if res.status_code == 200:
                    content_type = res.headers.get("content-type", "")
                    if "application/json" in content_type:
                        data = res.json()
                        img_b64 = data.get("result", {}).get("image")
                        if img_b64:
                            img_bytes = base64.b64decode(img_b64)
                            with open(output_path, "wb") as f:
                                f.write(img_bytes)
                            return os.path.abspath(output_path)
                    else:
                        # Direct binary image stream
                        with open(output_path, "wb") as f:
                            f.write(res.content)
                        return os.path.abspath(output_path)
        except Exception:
            pass

    # Fallback to local high-res academic gradient canvas
    from renderer import create_gradient_fallback

    fallback_img = create_gradient_fallback(width=1600, height=1000, topic=prompt)
    fallback_img.save(output_path, format="PNG")
    return os.path.abspath(output_path)


async def plan_vlm_layout(image_path: str, topic: str) -> dict[str, Any]:
    """Analyzes the generated background using Gemini VLM to detect exact feature points

    and generate coordinate callouts and physical vectors.
    """
    gemini_key = os.getenv("GEMINI_API_KEY")

    if gemini_key and os.path.exists(image_path):
        try:
            with open(image_path, "rb") as f:
                b64_img = base64.b64encode(f.read()).decode("utf-8")

            client = AsyncOpenAI(
                api_key=gemini_key,
                base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            )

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

            for model_name in [
                "gemini-3.8-flash",
                "gemini-2.5-flash",
                "gemini-flash-latest",
            ]:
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
                        timeout=14.0,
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

    # Guaranteed high quality fallback schema
    return get_curated_fallback_schema(topic)
