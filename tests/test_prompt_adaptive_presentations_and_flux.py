"""tests/test_prompt_adaptive_presentations_and_flux.py
Unit tests for two-tier prompt-adaptive presentation engine (PPTX/PDF),
domain-adaptive slide decks, AI image generation with Pollinations Flux fallback,
and in-chat visual modification safeguards.
"""

import unittest
from unittest.mock import AsyncMock, patch

from app.presentation_generator import (
    analyze_presentation_intent_fast,
    architect_presentation_deck,
    build_domain_adaptive_deck_offline,
    export_presentation_pdf,
    generate_presentation,
    get_subject_palette,
)
from app.reflex_gate import IntentType, classify_intent_fast


class TestPromptAdaptivePresentations(unittest.IsolatedAsyncioTestCase):
    def test_analyze_presentation_intent_fast_domains(self):
        # Biology prompt
        b_res = analyze_presentation_intent_fast(
            "Сделай презентацию по теме Фотосинтез для 10 класса"
        )
        self.assertEqual(b_res["subject"], "Биология")
        self.assertEqual(b_res["theme"], "nature_emerald")
        self.assertIn("Школьн", b_res["audience"])

        # History prompt
        h_res = analyze_presentation_intent_fast(
            "Сделай презентацию на тему Великая Отечественная война"
        )
        self.assertEqual(h_res["subject"], "История")
        self.assertEqual(h_res["theme"], "crimson_amber")

        # IT / AI prompt
        it_res = analyze_presentation_intent_fast(
            "Презентация по теме Нейронные сети и глубокое обучение"
        )
        self.assertEqual(it_res["subject"], "Информатика")
        self.assertEqual(it_res["theme"], "cyber_indigo")

    def test_build_domain_adaptive_deck_offline_biology(self):
        deck = build_domain_adaptive_deck_offline("Фотосинтез", subject="Биология")
        self.assertEqual(deck["subject"], "Биология")
        self.assertEqual(deck["theme"], "nature_emerald")
        self.assertIn("slides", deck)
        self.assertGreaterEqual(len(deck["slides"]), 7)

        # Ensure no physics boilerplate in biological deck
        full_text = str(deck)
        self.assertNotIn("знаки проекций", full_text)
        self.assertNotIn("систему СИ", full_text)
        self.assertNotIn("3·10⁸ м/с", full_text)
        self.assertNotIn("1.6·10⁻¹⁹ Кл", full_text)

        # Check biological content
        self.assertIn("Тимирязев", deck["hero_author"])
        self.assertIn("Световая фаза", str(deck["table_data"]))
        self.assertIn("Кальвин", str(deck["table_data"]))

    def test_build_domain_adaptive_deck_offline_history(self):
        deck = build_domain_adaptive_deck_offline("Древний Рим", subject="История")
        self.assertEqual(deck["subject"], "История")
        self.assertEqual(deck["theme"], "crimson_amber")
        full_text = str(deck)
        self.assertNotIn("скорость света", full_text)
        self.assertNotIn("систему СИ", full_text)
        self.assertIn("Цицерон", deck["hero_author"])
        self.assertIn("Хронология", str(deck["table_data"]))

    def test_build_domain_adaptive_deck_offline_it(self):
        deck = build_domain_adaptive_deck_offline("Алгоритмы сортировки", subject="Информатика")
        self.assertEqual(deck["subject"], "Информатика")
        self.assertEqual(deck["theme"], "cyber_indigo")
        full_text = str(deck)
        self.assertNotIn("скорость света", full_text)
        self.assertIn("Дейкстра", deck["hero_author"])
        self.assertIn("O(log n)", str(deck["metrics"]))

    async def test_architect_presentation_deck(self):
        deck = await architect_presentation_deck(
            "Фотосинтез в растительной клетке", subject="Биология"
        )
        self.assertIn("slides", deck)
        self.assertGreaterEqual(len(deck["slides"]), 8)
        slide_types = [s.get("slide_type") for s in deck["slides"]]
        self.assertIn("cover", slide_types)
        self.assertIn("hero_quote", slide_types)
        self.assertIn("objectives", slide_types)
        self.assertIn("table", slide_types)
        self.assertIn("timeline", slide_types)
        self.assertIn("metrics", slide_types)
        self.assertIn("qa", slide_types)
        self.assertIn("conclusions", slide_types)

    def test_generate_presentation_pptx_from_deck(self):
        deck = build_domain_adaptive_deck_offline("Фотосинтез", subject="Биология")
        pptx_bytes = generate_presentation(deck)
        self.assertIsInstance(pptx_bytes, bytes)
        self.assertGreater(len(pptx_bytes), 25000)

    def test_export_presentation_pdf_from_deck(self):
        deck = build_domain_adaptive_deck_offline("Фотосинтез", subject="Биология")
        pdf_bytes = export_presentation_pdf(deck)
        self.assertIsInstance(pdf_bytes, bytes)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))
        self.assertGreater(len(pdf_bytes), 1000)

    def test_expanded_subject_palettes(self):
        p_bio = get_subject_palette("Биология")
        self.assertEqual(p_bio["primary"], (5, 150, 105))

        p_navy = get_subject_palette("Экономика", theme="royal_navy")
        self.assertEqual(p_navy["primary"], (30, 58, 138))

        p_amber = get_subject_palette("История", theme="crimson_amber")
        self.assertEqual(p_amber["primary"], (217, 119, 6))

        p_purp = get_subject_palette("Квантовая физика", theme="electric_purple")
        self.assertEqual(p_purp["primary"], (124, 58, 237))


class TestPollinationsFluxAndVisualSafeguard(unittest.IsolatedAsyncioTestCase):
    async def test_pollinations_flux_fallback_in_ai_router(self):
        from app.ai_router import FreeAIRouter

        router = FreeAIRouter()
        # Mock Cloudflare to fail so Pollinations is exercised
        with patch.dict("os.environ", {"CF_ACCOUNT_ID": "", "CF_API_TOKEN": ""}):
            with patch("httpx.AsyncClient.get") as mock_get:
                fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 2000
                mock_resp = AsyncMock()
                mock_resp.status_code = 200
                mock_resp.content = fake_png
                mock_get.return_value = mock_resp

                img_b = await router.generate_image("A lush green plant leaf cell chloroplast")
                self.assertEqual(img_b, fake_png)

    async def test_in_chat_visual_modification_intent_safeguard(self):
        # 1. Color change
        res1 = await classify_intent_fast("сделай тело m красным")
        self.assertEqual(res1.intent, IntentType.MODIFY_VISUAL)
        self.assertTrue(res1.is_modification)
        self.assertIn(res1.attributes.get("color"), ("#DC2626", "red", "красный"))

        # 2. Missing element complaint
        res2 = await classify_intent_fast("не вижу графики колебаний на этом фото")
        self.assertEqual(res2.intent, IntentType.MODIFY_VISUAL)
        self.assertTrue(res2.is_modification)

        # 3. Presentation in PDF format
        res3 = await classify_intent_fast("сделай презентацию по теме фотосинтез в pdf")
        self.assertEqual(res3.intent, IntentType.STUDY_ARTIFACT)
        self.assertEqual(res3.attributes.get("format"), "presentation_pdf")


if __name__ == "__main__":
    unittest.main()
