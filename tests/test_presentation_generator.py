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


if __name__ == "__main__":
    unittest.main()
