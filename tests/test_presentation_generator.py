"""tests/test_presentation_generator.py - Verification tests for Phase 2.2 PowerPoint Generator.

Verifies:
  - Subject palette mapping (physics, biology, chemistry, math, general).
  - Markdown text sanitization for slides.
  - 16:9 widescreen slide deck generation with full structure (Title, Objectives, Theory, Formulas, Infographic, Cards, Conclusions).
  - Minimal notes resilience (absence of formulas or cards).
  - Export alias in app.document_export (export_pptx).
  - Chat action intent detection ("сделай презентацию", "подготовь слайды").
  - Telegram format action button and callback handling for PPTX.
"""

from __future__ import annotations

import io
import os
import tempfile
import unittest
from uuid import uuid4

import pptx
from pptx.util import Inches

from app.chat_actions import parse_task_intent
from app.document_export import export_pptx
from app.presentation_generator import (
    clean_md,
    generate_presentation,
    get_subject_palette,
)
from app.telegram_format_actions import format_buttons, recognizes


class TestPresentationGenerator(unittest.TestCase):
    def test_get_subject_palette_mappings(self):
        """Verifies academic palettes across major disciplines."""
        for subj in ("Биология", "Экология"):
            p = get_subject_palette(subj)
            self.assertEqual(p["primary"], pptx.dml.color.RGBColor(5, 150, 105))

        for subj in ("Химия", "Термодинамика"):
            p = get_subject_palette(subj)
            self.assertEqual(p["primary"], pptx.dml.color.RGBColor(217, 119, 6))

        for subj in ("Математика", "Информатика"):
            p = get_subject_palette(subj)
            self.assertEqual(p["primary"], pptx.dml.color.RGBColor(79, 70, 229))

        for subj in ("Физика", "Общее"):
            p = get_subject_palette(subj)
            self.assertEqual(p["primary"], pptx.dml.color.RGBColor(37, 99, 235))

    def test_clean_md(self):
        """Verifies markdown stripping while preserving core text."""
        self.assertEqual(clean_md(""), "")
        self.assertEqual(
            clean_md("📌 **ДВС:** `p * V = const`"),
            "📌 ДВС: p * V = const",
        )
        self.assertEqual(
            clean_md("### Заголовок\n*Курсив* и **жирный**"),
            "Заголовок\nКурсив и жирный",
        )

    def test_generate_presentation_slide_structure(self):
        """Verifies 16:9 widescreen presentation with all 7 structured academic slides."""
        notes = {
            "title": "Закон Кулона и электростатика",
            "subject": "Физика",
            "summary": "Закон Кулона описывает взаимодействие неподвижных точечных электрических зарядов в вакууме.",
            "formulas": [
                "F = k * |q1 * q2| / r^2 — модуль силы взаимодействия точечных зарядов",
                "E = F / q — напряженность электрического поля",
            ],
            "cards": [
                {
                    "q": "Как зависит сила Кулона от расстояния между зарядами?",
                    "a": "Сила обратно пропорциональна квадрату расстояния (1 / r^2).",
                },
                {
                    "q": "В каких единицах измеряется электрический заряд в СИ?",
                    "a": "В Кулонах (Кл).",
                },
            ],
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = os.path.join(tmpdir, "presentation.pptx")
            file_bytes = generate_presentation(notes, output_path=out_file)

            self.assertTrue(os.path.exists(out_file))
            # PPTX is a zip archive starting with PK\x03\x04
            self.assertTrue(file_bytes.startswith(b"PK\x03\x04"))

            prs = pptx.Presentation(io.BytesIO(file_bytes))
            # Check 16:9 widescreen dimensions
            self.assertEqual(prs.slide_width, Inches(13.333))
            self.assertEqual(prs.slide_height, Inches(7.5))

            # Check full slide count (Title, Objectives, Theory, Formulas, Infographic, Cards, Conclusions)
            self.assertEqual(len(prs.slides), 7)

    def test_generate_presentation_minimal_notes(self):
        """Verifies presentation generation when formulas or cards are absent."""
        notes = {
            "title": "Строение растительной клетки",
            "subject": "Биология",
            "summary": "Растительная клетка имеет целлюлозную клеточную стенку, хлоропласты и центральную вакуоль.",
        }

        file_bytes = generate_presentation(notes)
        self.assertTrue(file_bytes.startswith(b"PK\x03\x04"))

        prs = pptx.Presentation(io.BytesIO(file_bytes))
        # Should create Title, Objectives, Theory, Formulas (fallback), Infographic, Conclusions
        self.assertGreaterEqual(len(prs.slides), 5)

    def test_export_pptx_alias(self):
        """Verifies export_pptx alias in app.document_export."""
        notes = {"title": "Кинематика", "subject": "Физика", "summary": "Прямолинейное движение."}
        file_bytes = export_pptx(notes)
        self.assertTrue(file_bytes.startswith(b"PK\x03\x04"))

    def test_chat_actions_pptx_intent(self):
        """Verifies chat_actions intent detection for presentations and slides."""
        intent1 = parse_task_intent("Сделай презентацию по термодинамике", user_id="user_1")
        self.assertIsNotNone(intent1)
        self.assertEqual(intent1.get("action"), "notes")
        self.assertEqual(intent1.get("format"), "pptx")
        self.assertIn("термодинамик", intent1.get("topic", "").lower())

        intent2 = parse_task_intent("Подготовь слайды по биологии клетки", user_id="user_1")
        self.assertIsNotNone(intent2)
        self.assertEqual(intent2.get("action"), "notes")
        self.assertEqual(intent2.get("format"), "pptx")

    def test_telegram_format_actions_pptx(self):
        """Verifies Telegram format action callback recognition and buttons."""
        dummy_uuid = str(uuid4())
        self.assertTrue(recognizes(f"dl:pptx:{dummy_uuid}"))
        self.assertFalse(recognizes(f"dl:invalid:{dummy_uuid}"))

        btns = format_buttons(dummy_uuid)
        kb = btns.get("inline_keyboard", [])
        all_callbacks = [b["callback_data"] for row in kb for b in row]
        self.assertTrue(any(f"dl:pptx:{dummy_uuid}" in cb for cb in all_callbacks))

    def test_stage3_wcag_archetype_palettes_and_diverse_layouts_and_videos(self):
        from pptx.enum.shapes import MSO_SHAPE_TYPE
        from pptx.util import Pt

        from app.presentation_generator import (
            export_presentation_pdf,
            render_presentation_chart_png,
        )
        from app.strategist import wcag_contrast_ratio

        for arch in ("academic_textbook", "visual_atlas", "field_guide", "historical_chronicle"):
            pal = get_subject_palette("География", theme=arch)
            self.assertGreaterEqual(wcag_contrast_ratio(pal["primary_hex"], "#FFFFFF"), 4.5)
            self.assertGreaterEqual(wcag_contrast_ratio(pal["accent_hex"], "#FFFFFF"), 4.5)

        def _png_with_color(rgb: tuple[int, int, int]) -> bytes:
            from PIL import Image

            im = Image.new("RGB", (600, 360), rgb)
            b = io.BytesIO()
            im.save(b, format="PNG")
            return b.getvalue()

        img_a = _png_with_color((20, 120, 90))
        img_b = _png_with_color((30, 90, 180))
        chart_png = render_presentation_chart_png(
            {
                "chart_type": "bar",
                "title": "Высотные слои атмосферы (км)",
                "labels": ["Тропосфера", "Стратосфера", "Мезосфера"],
                "values": [12, 50, 85],
                "unit": "км",
            },
            get_subject_palette("География", theme="visual_atlas"),
        )
        self.assertTrue(chart_png.startswith(b"\x89PNG"))

        deck = {
            "title": "Атмосфера Земли и климат",
            "subject": "География",
            "theme": "visual_atlas",
            "slides": [
                {
                    "slide_type": "cover",
                    "title": "Атмосфера Земли",
                    "subtitle": "География 10 класс",
                },
                {
                    "slide_type": "full_bleed_hero",
                    "title": "Газовая оболочка планеты",
                    "points": ["Защищает Землю от ультрафиолета и перепадов температур."],
                    "image_bytes": img_a,
                    "caption": "AtmosphereLayers.svg · Wikimedia Commons",
                },
                {
                    "slide_type": "split_right",
                    "title": "Тропосфера и стратосфера",
                    "points": [
                        "В тропосфере формируется погода.",
                        "Озоновый слой находится в стратосфере.",
                    ],
                    "image_bytes": img_b,
                    "caption": "Troposphere profile · Wikimedia Commons",
                },
                {
                    "slide_type": "two_column_comparison",
                    "title": "Сравнение нижних слоёв",
                    "left_col": {
                        "title": "Тропосфера",
                        "badge": "0–12 км",
                        "points": ["80% массы воздуха"],
                    },
                    "right_col": {
                        "title": "Стратосфера",
                        "badge": "12–50 км",
                        "points": ["Озоновый экран"],
                    },
                },
                {
                    "slide_type": "data_chart",
                    "title": "Вертикальный профиль атмосферы",
                    "chart_data": {
                        "chart_type": "bar",
                        "title": "Верхняя граница (км)",
                        "labels": ["Тропосфера", "Стратосфера", "Мезосфера"],
                        "values": [12, 50, 85],
                        "unit": "км",
                    },
                    "points": ["Каждый следующий слой простирается значительно выше предыдущего."],
                },
                {
                    "slide_type": "conclusions",
                    "title": "Ключевые выводы",
                    "takeaways": [{"title": "Озоновый щит", "desc": "Критически важен для жизни."}],
                },
            ],
            "videos": [
                {
                    "title": "Строение атмосферы Земли — Видеоурок",
                    "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    "channel": "InternetUrok.ru",
                    "duration": "8:45",
                }
            ],
        }

        pptx_bytes = generate_presentation(deck)
        prs = pptx.Presentation(io.BytesIO(pptx_bytes))
        # 6 planned slides + 1 automatic video_resources closing slide = 7
        self.assertEqual(len(prs.slides), 7)

        pics = [
            shape.image.blob
            for slide in prs.slides
            for shape in slide.shapes
            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE
        ]
        # Must embed 3 distinct picture blobs: img_a, img_b, and chart_png (never duplicated)
        self.assertGreaterEqual(len(pics), 3)
        self.assertEqual(len(set(pics[:3])), 3)

        all_text = []
        for s_idx, slide in enumerate(prs.slides):
            for shape in slide.shapes:
                if shape.has_text_frame:
                    for p in shape.text_frame.paragraphs:
                        all_text.append(p.text)
                        if p.font.size is not None and len(p.text.strip()) > 35:
                            is_meta = "Knowly AI" in p.text or p.text.startswith("📷")
                            min_pt = Pt(11.0) if is_meta else Pt(13.0)
                            self.assertGreaterEqual(
                                p.font.size, min_pt, f"Slide {s_idx} microfont: {p.text[:40]}"
                            )
        joined = "\n".join(all_text)
        self.assertIn("Тропосфера", joined)
        self.assertIn("InternetUrok.ru", joined)
        self.assertNotIn("Квантово-релятивистская", joined)

        # PDF landscape mirror check
        pdf_bytes = export_presentation_pdf(deck)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))
        self.assertGreater(len(pdf_bytes), 5000)

    def test_stage3_bundle_assigns_unique_images_and_videos(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        from app.media_orchestrator import MediaImageAsset, MediaVideoAsset
        from app.presentation_generator import architect_presentation_deck

        fake_img1 = MediaImageAsset(
            url="https://commons.wikimedia.org/img1.png",
            source_url="https://commons.wikimedia.org/wiki/File:1.png",
            title="Chloroplast_ru.svg",
            description="Chloroplast",
            source_name="Wikimedia Commons",
            attribution="Источник: Wikimedia Commons",
            png_bytes=b"\x89PNG\r\n\x1a\n" + b"A" * 2000,
            md5="hash1",
        )
        fake_img2 = MediaImageAsset(
            url="https://commons.wikimedia.org/img2.png",
            source_url="https://commons.wikimedia.org/wiki/File:2.png",
            title="Calvin_cycle.svg",
            description="Calvin cycle",
            source_name="Wikimedia Commons",
            attribution="Источник: Wikimedia Commons",
            png_bytes=b"\x89PNG\r\n\x1a\n" + b"B" * 2000,
            md5="hash2",
        )
        fake_vid = MediaVideoAsset(
            video_id="abc123def45",
            title="Фотосинтез простым языком",
            url="https://www.youtube.com/watch?v=abc123def45",
            channel="Биология ТВ",
            duration_text="9:15",
            duration_sec=555,
        )

        class _FakeDeckSchema:
            def __init__(self):
                self.title = "Фотосинтез"
                self.subject = "Биология"
                self.theme = "nature_emerald"
                self.primary_hex = ""
                self.accent_hex = ""
                self.audience = "Школьники"
                from app.presentation_generator import SlidePlanSchema

                self.slides = [
                    SlidePlanSchema(slide_type="cover", title="Фотосинтез"),
                    SlidePlanSchema(
                        slide_type="split_image",
                        title="Строение хлоропласта",
                        image_query="Chloroplast diagram",
                        visual_kind="diagram",
                        points=["Хлорофилл поглощает фотоны."],
                    ),
                    SlidePlanSchema(
                        slide_type="split_right",
                        title="Темновая фаза",
                        image_query="Calvin cycle",
                        visual_kind="diagram",
                        points=["Фиксация CO2 в цикл Кальвина."],
                    ),
                ]

        async def _fake_imgs(queries, **kw):
            return [fake_img1] if "Chloroplast" in " ".join(queries) else [fake_img2]

        with (
            patch.dict(os.environ, {"KNOWLY_OFFLINE": "0"}),
            patch("app.ai_router.FreeAIRouter.get_providers", return_value=[{"name": "mock"}]),
            patch(
                "app.ai_router.FreeAIRouter.chat_structured",
                new=AsyncMock(return_value=_FakeDeckSchema()),
            ),
            patch("app.media_orchestrator.search_verified_images", side_effect=_fake_imgs),
            patch(
                "app.media_orchestrator.search_educational_videos",
                new=AsyncMock(return_value=[fake_vid]),
            ),
        ):
            deck = asyncio.run(architect_presentation_deck("Фотосинтез", subject="Биология"))

        self.assertEqual(deck["slides"][1]["image_bytes"], fake_img1.png_bytes)
        self.assertEqual(deck["slides"][2]["image_bytes"], fake_img2.png_bytes)
        self.assertEqual(len(deck.get("videos") or []), 1)
        self.assertEqual(deck["videos"][0]["channel"], "Биология ТВ")


if __name__ == "__main__":
    unittest.main()
