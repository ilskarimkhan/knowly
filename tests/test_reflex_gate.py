"""tests/test_reflex_gate.py - Tests for Reflex Gate fast semantic intent extraction."""

import unittest
from unittest.mock import AsyncMock, patch

from app.reflex_gate import (
    IntentType,
    StructuredIntent,
    classify_intent_fast,
    extract_deterministic_intent,
)


class TestReflexGate(unittest.IsolatedAsyncioTestCase):
    def test_structured_intent_defaults(self):
        intent = StructuredIntent(
            intent=IntentType.CHAT,
            confidence=0.95,
            direct_reply="Привет! Чем могу помочь?",
        )
        self.assertEqual(intent.intent, IntentType.CHAT)
        self.assertEqual(intent.confidence, 0.95)
        self.assertFalse(intent.requires_agentic_loop)
        self.assertFalse(intent.is_modification)
        self.assertEqual(intent.entity, "")

    async def test_classify_chat_greeting(self):
        result = await classify_intent_fast("Привет! Что ты умеешь?")
        self.assertEqual(result.intent, IntentType.CHAT)
        self.assertFalse(result.requires_agentic_loop)

    async def test_classify_socratic_step(self):
        result = await classify_intent_fast(
            "Помоги решить задачу по физике на второй закон Ньютона"
        )
        self.assertEqual(result.intent, IntentType.SOCRATIC_STEP)
        self.assertFalse(result.requires_agentic_loop)

    async def test_classify_create_task(self):
        result = await classify_intent_fast(
            "Запланируй занятие по математике завтра в 16:00 на 45 минут"
        )
        self.assertEqual(result.intent, IntentType.CREATE_TASK)
        self.assertIn(
            "математик",
            result.attributes.get("subject", "").lower()
            + result.attributes.get("title", "").lower(),
        )

    async def test_classify_generate_visual(self):
        result = await classify_intent_fast("Нарисуй синий поезд на рельсах с векторами кинематики")
        self.assertIn(result.intent, (IntentType.GENERATE_VISUAL, IntentType.SOCRATIC_STEP))
        if result.intent == IntentType.GENERATE_VISUAL:
            self.assertEqual(result.entity, "поезд")
            self.assertIn(result.attributes.get("color"), ("blue", "#2563EB"))

    async def test_classify_modify_visual_with_coreference(self):
        active_visual = {
            "entity": "поезд",
            "topic": "кинематика",
            "visual_type": "code",
            "code": "import matplotlib...",
        }
        result = await classify_intent_fast(
            "А можешь сделать его красным на этом фото и включить ускорение?",
            active_visual=active_visual,
        )
        self.assertEqual(result.intent, IntentType.MODIFY_VISUAL)
        self.assertTrue(result.is_modification)
        self.assertEqual(result.entity, "поезд")
        self.assertIn(result.attributes.get("color"), ("red", "#DC2626"))

    async def test_classify_web_watch(self):
        result = await classify_intent_fast("Следи за страницей https://vuz.edu/schedule")
        self.assertEqual(result.intent, IntentType.WATCH_WEB)
        self.assertIn("https://vuz.edu/schedule", result.attributes.get("url", ""))

    async def test_classify_travel_choice(self):
        result = await classify_intent_fast("Сравни отели для поездки на конференцию")
        self.assertEqual(result.intent, IntentType.TRAVEL_CHOICE)

    async def test_classify_complex_agentic(self):
        result = await classify_intent_fast(
            "Проверь изменения на сайте https://vuz.edu/schedule, если расписание изменилось — добавь подготовку к физике в календарь и составь конспект"
        )
        self.assertEqual(result.intent, IntentType.COMPLEX_AGENTIC)
        self.assertTrue(result.requires_agentic_loop)

        # Non-URL compound request MUST ALSO trigger COMPLEX_AGENTIC
        non_url = await classify_intent_fast(
            "Проведи исследование по физике и запланируй подготовку на завтра в 17:00"
        )
        self.assertEqual(non_url.intent, IntentType.COMPLEX_AGENTIC)
        self.assertTrue(non_url.requires_agentic_loop)

        # Compound research + presentation request
        research_pres = await classify_intent_fast(
            "Сделай комплексное исследование и презентацию по теме Фотосинтез и клеточное дыхание"
        )
        self.assertEqual(research_pres.intent, IntentType.COMPLEX_AGENTIC)
        self.assertTrue(research_pres.requires_agentic_loop)
        self.assertEqual(research_pres.attributes.get("topic"), "Фотосинтез и клеточное дыхание")
        self.assertEqual(research_pres.attributes.get("subject"), "Биология")

    def test_deterministic_fallback_when_offline(self):
        fallback = extract_deterministic_intent("нарисуй поезд в 2д")
        self.assertEqual(fallback.intent, IntentType.GENERATE_VISUAL)
        self.assertEqual(fallback.entity, "поезд")

        fallback_task = extract_deterministic_intent("запланируй завтра в 18:00 физику на 45 минут")
        self.assertEqual(fallback_task.intent, IntentType.CREATE_TASK)

    @patch("app.reflex_gate._call_llm_classifier", new_callable=AsyncMock)
    async def test_resilient_fallback_on_llm_failure(self, mock_llm):
        mock_llm.side_effect = TimeoutError("LLM classifier timed out")
        result = await classify_intent_fast("сделай фото поезда с кинематикой")
        self.assertIn(result.intent, (IntentType.GENERATE_VISUAL, IntentType.CHAT))
        self.assertEqual(result.entity, "поезд")


if __name__ == "__main__":
    unittest.main()
