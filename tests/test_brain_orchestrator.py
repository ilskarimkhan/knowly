"""tests/test_brain_orchestrator.py - Tests for Unified Brain Orchestrator Facade."""

import unittest
from unittest.mock import AsyncMock, patch

from app.agentic_engine import AgenticResult
from app.brain_orchestrator import OrchestratorResult, process_user_request
from app.session_context import get_active_visual, reset_socratic_state


class TestBrainOrchestrator(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user_id = "test_orchestrator_user"
        reset_socratic_state(self.user_id)

    def test_orchestrator_result_contract(self):
        res = OrchestratorResult(
            text="Готово!",
            reply_markup={"inline_keyboard": [[{"text": "OK", "callback_data": "ok"}]]},
            photo_bytes=b"\x89PNG\r\n\x1a\n...",
            filename="diagram.png",
            format="img",
            action_type="generate_visual",
            metadata={"entity": "поезд"},
        )
        as_dict = res.to_dict()
        self.assertEqual(as_dict["text"], "Готово!")
        self.assertEqual(as_dict["action_type"], "generate_visual")
        self.assertTrue(as_dict["has_photo"])
        self.assertEqual(as_dict["metadata"]["entity"], "поезд")

    @patch(
        "app.brain_orchestrator. AgenticEngine"
        if False
        else "app.agentic_engine.AgenticEngine.run",
        new_callable=AsyncMock,
    )
    async def test_fast_path_socratic_dialogue_without_react(self, mock_react):
        res1 = await process_user_request(
            "Помоги решить задачу по физике: тело массой 2 кг движется с ускорением 3 м/с²",
            user_id=self.user_id,
        )
        mock_react.assert_not_called()
        self.assertEqual(res1.action_type, "socratic_step")
        self.assertTrue(len(res1.text) > 10)

        # Follow-up turn stays on Socratic fast-path
        res2 = await process_user_request(
            "Второй закон Ньютона F = m * a",
            user_id=self.user_id,
        )
        mock_react.assert_not_called()
        self.assertEqual(res2.action_type, "socratic_step")

    @patch("app.infographics.generate_educational_image", new_callable=AsyncMock)
    async def test_fast_path_visual_and_session_context_modification(self, mock_gen_img):
        mock_gen_img.return_value = (
            b"\x89PNG\r\n\x1a\nBlueTrain",
            "📐 2D-схема: Поезд",
            "code",
            "plt.plot([0, 1], [0, 1])",
        )
        res1 = await process_user_request(
            "Нарисуй синий поезд на рельсах с векторами кинематики",
            user_id=self.user_id,
        )
        self.assertEqual(res1.action_type, "generate_visual")
        self.assertIsNotNone(res1.photo_bytes)

        # Verify session_context recorded the train visual artifact
        active = get_active_visual(self.user_id)
        self.assertIsNotNone(active)
        self.assertEqual(active.entity, "поезд")

        # Follow-up anaphora modification
        mock_gen_img.return_value = (
            b"\x89PNG\r\n\x1a\nRedTrain",
            "📐 Обновлённая 2D-схема: Поезд",
            "code",
            "plt.plot([0, 1], [0, 2], color='#DC2626')",
        )
        res2 = await process_user_request(
            "А можешь сделать его красным на этом фото и добавить ускорение?",
            user_id=self.user_id,
        )
        self.assertEqual(res2.action_type, "modify_visual")
        self.assertEqual(res2.photo_bytes, b"\x89PNG\r\n\x1a\nRedTrain")
        self.assertEqual(res2.metadata.get("entity"), "поезд")
        self.assertEqual(res2.metadata.get("color"), "#DC2626")

    @patch("app.agentic_engine.AgenticEngine.run", new_callable=AsyncMock)
    async def test_complex_request_routes_to_level2_react(self, mock_react):
        mock_react.return_value = AgenticResult(
            text="Поставил расписание на мониторинг и подготовил черновик задачи.",
            reply_markup={
                "inline_keyboard": [
                    [{"text": "✅ Подтвердить", "callback_data": "k:task:create:abc123"}]
                ]
            },
            steps_taken=2,
            metadata={"staged": True},
        )
        res = await process_user_request(
            "Проверь сайт https://vuz.edu/schedule, если изменилось — добавь в календарь и составь конспект",
            user_id=self.user_id,
        )
        mock_react.assert_called_once()
        self.assertEqual(res.action_type, "complex_agentic")
        self.assertIn("мониторинг", res.text)
        self.assertIsNotNone(res.reply_markup)

    async def test_create_task_stages_human_in_the_loop_proposal(self):
        res = await process_user_request(
            "Запланируй занятие по физике завтра в 18:00 на 45 минут",
            user_id=self.user_id,
        )
        self.assertEqual(res.action_type, "create_task")
        self.assertIsNotNone(res.reply_markup)
        rows = res.reply_markup.get("inline_keyboard", [])
        self.assertTrue(
            any(any("Подтвердить" in btn.get("text", "") for btn in row) for row in rows)
        )


if __name__ == "__main__":
    unittest.main()
