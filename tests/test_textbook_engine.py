"""tests/test_textbook_engine.py - Verification tests for Phase 2.1 300 DPI Textbook Engine.

Verifies:
  - MathText formula sanitization (\\text -> \\mathrm, \\tfrac -> \\frac).
  - High-resolution gradient fallback generation for diverse subjects (cell, engine, coulomb, universal).
  - Schema completeness, coordinate constraints, and margin non-overlap rules.
  - High-resolution 300 DPI rendering (pixel dimensions >= 4000x2500).
  - Sync and async poster generation pipelines.
  - Integration with app.infographics (generate_infographic_png).
  - Visual track classification and chat action intent detection.
"""

from __future__ import annotations

import io
import os
import tempfile
import unittest

from PIL import Image

from app.chat_actions import parse_task_intent
from app.infographics import classify_visual_track, generate_infographic_png
from app.textbook_engine import (
    FALLBACK_SCHEMAS,
    clean_mathtext,
    create_gradient_fallback,
    generate_textbook_poster,
    generate_textbook_poster_async,
    get_curated_fallback_schema,
    render_textbook_infographic,
)


class TestTextbookEngine(unittest.IsolatedAsyncioTestCase):
    def test_clean_mathtext_sanitization(self):
        """Verifies LaTeX sanitization for Matplotlib MathText engine."""
        self.assertEqual(clean_mathtext(""), "")
        self.assertEqual(
            clean_mathtext(r"\text{ATP} + \text{H}_2\text{O}"),
            r"\mathrm{ATP} + \mathrm{H}_2\mathrm{O}",
        )
        self.assertEqual(
            clean_mathtext(r"\tfrac{1}{2} m v^2 + \dfrac{A}{t}"),
            r"\frac{1}{2} m v^2 + \frac{A}{t}",
        )
        self.assertEqual(
            clean_mathtext(r"\displaystyle \vec{F}_{\mathrm{тр}}"),
            r" \vec{F}_{\mathrm{тр}}",
        )

    def test_gradient_fallback_generation(self):
        """Verifies academic canvas generation across various academic subjects."""
        for topic in ("клетка", "двигатель", "кулон", "кинематика", "астрономия"):
            img = create_gradient_fallback(width=800, height=500, topic=topic)
            self.assertIsInstance(img, Image.Image)
            self.assertEqual(img.size, (800, 500))
            self.assertEqual(img.mode, "RGB")

    def test_curated_schemas_structure_and_margin_constraints(self):
        """Verifies curated schemas adhere to strict coordinate bounds and margin isolation."""
        for key, schema in FALLBACK_SCHEMAS.items():
            self.assertIn("title", schema)
            self.assertIn("callouts", schema)
            callouts = schema["callouts"]
            self.assertGreaterEqual(len(callouts), 4)

            left_boxes = []
            right_boxes = []

            for c in callouts:
                # Target point must be on central object (30-70% x, 20-80% y)
                pt = c["point"]
                self.assertTrue(25.0 <= pt[0] <= 75.0, f"{key} pt-x out of bounds: {pt}")
                self.assertTrue(15.0 <= pt[1] <= 85.0, f"{key} pt-y out of bounds: {pt}")

                # Callout box position must be in outer margins to prevent covering central object
                box = c["box_pos"]
                is_left = box[0] < 50.0
                if is_left:
                    self.assertLessEqual(box[0], 20.0, f"{key} left box not in margin: {box}")
                    left_boxes.append(box[1])
                else:
                    self.assertGreaterEqual(box[0], 80.0, f"{key} right box not in margin: {box}")
                    right_boxes.append(box[1])

            # Check vertical spacing on left side: delta-y >= 12%
            left_boxes.sort()
            for i in range(len(left_boxes) - 1):
                self.assertGreaterEqual(
                    left_boxes[i + 1] - left_boxes[i],
                    12.0,
                    f"{key} overlapping left callouts: {left_boxes}",
                )

            # Check vertical spacing on right side: delta-y >= 12%
            right_boxes.sort()
            for i in range(len(right_boxes) - 1):
                self.assertGreaterEqual(
                    right_boxes[i + 1] - right_boxes[i],
                    12.0,
                    f"{key} overlapping right callouts: {right_boxes}",
                )

    def test_render_textbook_infographic_300dpi(self):
        """Verifies rendering at 300 DPI produces crisp high-resolution poster."""
        schema = get_curated_fallback_schema("Строение клетки")
        bg = create_gradient_fallback(width=1600, height=1000, topic="клетка")

        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = os.path.join(tmpdir, "test_poster_300dpi.png")
            out_bytes = render_textbook_infographic(
                bg,
                layout_data=schema,
                output_path=out_file,
                dpi=300,
            )

            self.assertTrue(os.path.exists(out_file))
            self.assertTrue(out_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

            img = Image.open(io.BytesIO(out_bytes))
            # 14.0 inches * 300 DPI = ~4200 width
            self.assertGreaterEqual(img.size[0], 4000)
            self.assertGreaterEqual(img.size[1], 2500)

    def test_generate_textbook_poster_sync(self):
        """Verifies synchronous entrypoint generate_textbook_poster."""
        poster_bytes = generate_textbook_poster("Двигатель внутреннего сгорания", "Физика", dpi=150)
        self.assertTrue(poster_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
        img = Image.open(io.BytesIO(poster_bytes))
        self.assertGreaterEqual(img.size[0], 2000)

    async def test_generate_textbook_poster_async(self):
        """Verifies asynchronous entrypoint generate_textbook_poster_async."""
        from unittest.mock import patch

        async def _fake_plan(bg, t):
            return get_curated_fallback_schema(t)

        with (
            patch("app.web_image_search.search_web_image", return_value=[]),
            patch("app.textbook_engine.plan_vlm_layout", side_effect=_fake_plan),
        ):
            poster_bytes, caption = await generate_textbook_poster_async(
                topic="Закон Кулона", subject="Физика", dpi=150
            )
            self.assertTrue(poster_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertIn("Закон Кулона", caption)
            self.assertIn("300 DPI", caption)

    def test_infographics_generate_infographic_png_integration(self):
        """Verifies that app.infographics.generate_infographic_png uses the 300 DPI textbook engine."""
        png_bytes = generate_infographic_png("Кинематика", "Физика")
        self.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
        img = Image.open(io.BytesIO(png_bytes))
        # High resolution check
        self.assertGreaterEqual(img.size[0], 3800)
        self.assertGreaterEqual(img.size[1], 2400)

    def test_classify_visual_track_textbook_signals(self):
        """Verifies classification of 300 DPI textbook and poster queries."""
        self.assertEqual(
            classify_visual_track("Сделай учебный плакат 300 dpi по строению клетки"),
            "textbook",
        )
        self.assertEqual(
            classify_visual_track("Нарисуй постер с выносками по физике"),
            "textbook",
        )
        self.assertEqual(
            classify_visual_track("Подготовь конспект с выносками по теме ДВС"),
            "textbook",
        )

    def test_chat_actions_textbook_intent(self):
        """Verifies chat_actions intent routing for textbook poster requests."""
        intent = parse_task_intent("Сделай плакат 300 dpi по строению клетки", user_id="user_1")
        self.assertIsNotNone(intent)
        self.assertEqual(intent.get("action"), "notes")
        self.assertEqual(intent.get("format"), "img")


if __name__ == "__main__":
    unittest.main()
