"""main.py - CLI entrypoint for generating 300 DPI textbook-style educational infographics.

Usage:
    # Full generation using Cloudflare Flux + Gemini VLM:
    python main.py --topic "Строение растительной клетки"

    # Offline test mode (no API keys required):
    python main.py --test
"""

import argparse
import asyncio
import os
import sys

from PIL import Image
from renderer import create_gradient_fallback, render_infographic
from vision_planner import (
    generate_background_prompt,
    generate_flux_background,
    get_curated_fallback_schema,
    plan_vlm_layout,
)


async def run_pipeline(
    topic: str,
    output_path: str = "result_300dpi.png",
    test_mode: bool = False,
):
    print("=" * 70)
    print("📚 НАУЧНЫЙ ИЛЛЮСТРИРОВАННЫЙ КОНСПЕКТ (300 DPI)")
    print(f"📌 Тема: «{topic}»")
    print(f"⚙️ Режим: {'ОФЛАЙН ТЕСТ (--test)' if test_mode else 'ПОЛНАЯ ИИ-ГЕНЕРАЦИЯ (Flux + VLM)'}")
    print("=" * 70)

    if test_mode:
        # Offline test mode: generate clean academic canvas and curated layout
        print("\n[1/3] 🎨 Создание эталонного академического фона для теста...")
        raw_bg_path = "raw_bg.png"
        test_bg = create_gradient_fallback(width=1600, height=1000, topic=topic)
        test_bg.save(raw_bg_path, format="PNG")
        print(f"      Фон сохранён: {os.path.abspath(raw_bg_path)}")

        print("\n[2/3] 📐 Загрузка эталонной схемы разметки и формул...")
        layout = get_curated_fallback_schema(topic)
        callouts_cnt = len(layout.get("callouts", []))
        vectors_cnt = len(layout.get("vectors", []))
        print(f"      Заголовок: {layout.get('title')}")
        print(f"      Выносок: {callouts_cnt}, Векторов: {vectors_cnt}")

        print("\n[3/3] 🖨 Высокоточный рендеринг в 300 DPI (Matplotlib + MathText)...")
        final_path = render_infographic(raw_bg_path, layout, output_path=output_path, dpi=300)

    else:
        # Live generation mode via Cloudflare Flux + Gemini VLM
        print("\n[1/4] ✍️ Генерация специализированного промпта для фона...")
        prompt = await generate_background_prompt(topic)
        print(f"      Промпт: {prompt[:120]}...")

        print("\n[2/4] 🖼 Генерация фонового изображения через Cloudflare Flux-1-schnell...")
        raw_bg_path = await generate_flux_background(prompt, output_path="raw_bg.png")
        print(f"      Фон сохранён: {raw_bg_path}")

        print("\n[3/4] 🧠 Анализ изображения через VLM и разметка координат деталей...")
        layout = await plan_vlm_layout(raw_bg_path, topic)
        callouts_cnt = len(layout.get("callouts", []))
        vectors_cnt = len(layout.get("vectors", []))
        print(f"      Найдено выносок: {callouts_cnt}, векторов: {vectors_cnt}")

        print("\n[4/4] 🖨 Высокоточный рендеринг в 300 DPI (Matplotlib + MathText)...")
        final_path = render_infographic(raw_bg_path, layout, output_path=output_path, dpi=300)

    # Verify generated output image details
    if os.path.exists(final_path):
        with Image.open(final_path) as img:
            w, h = img.size
            size_kb = os.path.getsize(final_path) / 1024.0
            print("\n" + "=" * 70)
            print("✅ ГОТОВО! Итоговый файл успешно сформирован:")
            print(f"📁 Путь: {final_path}")
            print(f"📐 Разрешение: {w} × {h} px (300 DPI)")
            print(f"💾 Размер файла: {size_kb:.1f} КБ")
            print("=" * 70)
            return final_path
    else:
        print(f"❌ Ошибка: выходной файл {final_path} не найден.")
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        description="Генерация высококачественных иллюстраций-конспектов в 300 DPI с выносками и формулами."
    )
    parser.add_argument(
        "--topic",
        type=str,
        default="Строение растительной клетки",
        help="Тема конспекта на русском языке (например: 'Строение растительной клетки' или 'Двигатель внутреннего сгорания').",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Запустить в офлайн тест-режиме (без использования API-ключей).",
    )
    parser.add_argument(
        "--output",
        type=str,
        default="result_300dpi.png",
        help="Имя выходного PNG-файла с разрешением 300 DPI.",
    )

    args = parser.parse_args()
    asyncio.run(run_pipeline(topic=args.topic, output_path=args.output, test_mode=args.test))


if __name__ == "__main__":
    main()
