"""tests/test_visual_editing_and_presentation_variety.py - TDD suite for Visual Editing & Diverse Canva-style Presentations."""

import unittest

from app.reflex_gate import IntentType, classify_intent_fast
from app.session_context import detect_visual_entity


class TestVisualEditingAndEntityRouting(unittest.IsolatedAsyncioTestCase):
    async def test_color_modification_intents_recognized_deterministically(self):
        # 1. "сделай тело m красным" -> must NOT be CHAT!
        res_red = await classify_intent_fast("сделай тело m красным", allow_cloud=False)
        self.assertEqual(res_red.intent, IntentType.MODIFY_VISUAL)
        self.assertTrue(res_red.is_modification)
        self.assertEqual(res_red.attributes.get("color"), "red")

        # 2. "перекрась график в зеленый"
        res_green = await classify_intent_fast("перекрась график в зеленый", allow_cloud=False)
        self.assertEqual(res_green.intent, IntentType.MODIFY_VISUAL)
        self.assertTrue(res_green.is_modification)
        self.assertEqual(res_green.attributes.get("color"), "green")

        # 3. "поменяй цвет на синий"
        res_blue = await classify_intent_fast("поменяй цвет на синий", allow_cloud=False)
        self.assertEqual(res_blue.intent, IntentType.MODIFY_VISUAL)
        self.assertTrue(res_blue.is_modification)
        self.assertEqual(res_blue.attributes.get("color"), "blue")

    async def test_missing_element_complaint_routes_to_visual(self):
        # "не вижу графики колебаний на этом фото" -> must re-trigger visual generation/modification
        res = await classify_intent_fast(
            "не вижу графики колебаний на этом фото", allow_cloud=False
        )
        self.assertIn(res.intent, (IntentType.MODIFY_VISUAL, IntentType.GENERATE_VISUAL))

    def test_graph_entity_prioritized_over_mechanical_spring(self):
        # "Нарисуй график затухающих колебаний" should map to 'график', NOT 'пружина'
        entity = detect_visual_entity("Нарисуй график затухающих колебаний")
        self.assertEqual(entity, "график")

    def test_render_parametric_scene_damped_oscillations(self):
        from app.infographics import render_parametric_scene

        # Must generate a non-empty PNG buffer
        img_bytes = render_parametric_scene(
            topic="график затухающих колебаний",
            entity="график",
            user_query="Нарисуй график затухающих колебаний",
        )
        self.assertIsInstance(img_bytes, bytes)
        self.assertGreater(len(img_bytes), 5000)
        # Check PNG header
        self.assertTrue(img_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_render_parametric_scene_color_modification(self):
        from app.infographics import render_parametric_scene

        # Red color
        img_red = render_parametric_scene(
            topic="механика",
            entity="тело m",
            color="red",
            user_query="сделай тело m красным",
        )
        self.assertIsInstance(img_red, bytes)
        self.assertGreater(len(img_red), 5000)

        # Green color
        img_green = render_parametric_scene(
            topic="механика",
            entity="тело m",
            color="green",
            user_query="сделай тело m зеленым",
        )
        self.assertIsInstance(img_green, bytes)
        self.assertGreater(len(img_green), 5000)

    async def test_generate_educational_image_modification_returns_image_not_text_refusal(self):
        from app.infographics import generate_educational_image

        img_bytes, caption, track, code = await generate_educational_image(
            user_query="сделай тело m красным",
            topic="механика",
            subject="Физика",
            is_modification=True,
            user_id="test_user_mod",
        )
        self.assertIsInstance(img_bytes, bytes)
        self.assertGreater(len(img_bytes), 5000)
        self.assertNotIn("Paint", caption)
        self.assertNotIn("Photoshop", caption)
        self.assertIn("обновлённая", caption.lower())

    def test_subject_detection_and_non_physics_templates(self):
        from app.study_notes import detect_subject_from_topic, generate_study_notes

        # 1. Subject detection
        self.assertEqual(detect_subject_from_topic("Фотосинтез"), "Биология")
        self.assertEqual(detect_subject_from_topic("Закон Ома для участка цепи"), "Физика")
        self.assertEqual(detect_subject_from_topic("Реакция нейтрализации и гидролиз"), "Химия")
        self.assertEqual(detect_subject_from_topic("Интегралы и первообразная"), "Математика")
        self.assertEqual(detect_subject_from_topic("Великая Отечественная война"), "История")

        # 2. Notes generation for Photosynthesis must NOT contain physics boilerplate
        from unittest.mock import MagicMock, patch

        mock_cursor = MagicMock()
        with patch("app.study_notes.revision"), patch("app.study_notes.changed"):
            notes = generate_study_notes(mock_cursor, "user_bio", "Фотосинтез", subject="Общее")
        self.assertEqual(notes["subject"], "Биология")
        summary = notes["summary_text"].lower()
        self.assertNotIn("системе си", summary)
        self.assertNotIn("знаки проекций", summary)
        self.assertNotIn("координатную ось", summary)
        self.assertTrue(
            any(w in summary for w in ("хлоропласт", "растени", "глюкоз", "свет", "клетк")),
            f"Expected biological terms in summary, got: {summary}",
        )

    def test_presentation_prompt_analysis_and_two_tier_generation(self):
        from app.presentation_generator import (
            analyze_presentation_prompt,
            generate_presentation,
        )

        # 1. Test Prompt Analyzer
        analysis = analyze_presentation_prompt("Сделай презентацию по теме Фотосинтез")
        self.assertEqual(analysis["subject"], "Биология")
        self.assertEqual(analysis["theme"], "nature_emerald")
        self.assertIn("hero_quote", analysis)
        self.assertIn("table_data", analysis)
        self.assertIn("steps", analysis)

        # 2. Test Multi-Layout Presentation Generation for Photosynthesis
        pptx_bytes = generate_presentation(analysis)
        self.assertIsInstance(pptx_bytes, bytes)
        self.assertGreater(len(pptx_bytes), 20000)

        # 3. Verify PPTX contains multiple distinct slide layouts
        import io

        import pptx

        prs = pptx.Presentation(io.BytesIO(pptx_bytes))
        # Must have at least 6 slides (Title, Hero quote, Steps, Table, KPI, Cards, Conclusions)
        self.assertGreaterEqual(len(prs.slides), 6)

        # Verify that table exists on one of the slides
        has_table = any(any(shape.has_table for shape in slide.shapes) for slide in prs.slides)
        self.assertTrue(has_table, "Presentation must contain a styled comparison table slide")

    def test_export_presentation_pdf_landscape(self):
        from app.presentation_generator import (
            analyze_presentation_prompt,
            export_presentation_pdf,
        )

        analysis = analyze_presentation_prompt("Фотосинтез")
        pdf_bytes = export_presentation_pdf(analysis)
        self.assertIsInstance(pdf_bytes, bytes)
        self.assertGreater(len(pdf_bytes), 2000)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
