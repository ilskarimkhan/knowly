"""tests/test_tiered_integration.py - End-to-end integration tests for Tiered Orchestrator Ingress."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app import db as db_mod
from app.agentic_engine import AgenticResult
from app.main import app


class TestTieredIntegration(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = str(Path(self.tmp.name) / "tiered_test.db")
        self._orig_db = db_mod.DB_PATH if hasattr(db_mod, "DB_PATH") else None
        import os

        self._env_patch = patch.dict(os.environ, {"KNOWLY_DB": self.db_path}, clear=False)
        self._env_patch.start()
        self.client = TestClient(app)

    def tearDown(self):
        self._env_patch.stop()
        try:
            self.tmp.cleanup()
        except Exception:
            pass

    def test_rest_api_chat_socratic_and_proposal(self):
        # 1. Socratic fast-path via /api/chat
        resp = self.client.post(
            "/api/chat",
            json={
                "user_id": "api_user_1",
                "text": "Помоги решить задачу по физике на второй закон Ньютона",
                "channel": "api",
            },
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["action_type"], "socratic_step")
        self.assertTrue(len(body["text"]) > 10)

        # 2. Task proposal staging via /api/chat
        resp2 = self.client.post(
            "/api/chat",
            json={
                "user_id": "api_user_2",
                "text": "Запланируй занятие по физике завтра в 18:00 на 45 минут",
                "channel": "api",
            },
        )
        self.assertEqual(resp2.status_code, 200)
        body2 = resp2.json()
        self.assertEqual(body2["action_type"], "create_task")
        self.assertIsNotNone(body2["reply_markup"])
        proposal_id = body2["metadata"]["proposal_id"]

        # 3. Confirm proposal via /api/chat/proposals/{proposal_id}/apply
        resp3 = self.client.post(
            f"/api/chat/proposals/{proposal_id}/apply",
            json={"user_id": "api_user_2"},
        )
        self.assertEqual(resp3.status_code, 200)
        applied = resp3.json()
        self.assertTrue(applied["applied"])
        self.assertTrue(len(applied["task_id"]) > 0)

    @patch("app.agentic_engine.AgenticEngine.run", new_callable=AsyncMock)
    async def test_telegram_worker_orchestration_complex_and_passthrough(self, mock_react):
        from app.brain_orchestrator import orchestrate_telegram_turn

        mock_react.return_value = AgenticResult(
            text="Мониторинг и план подготовлены!",
            reply_markup={
                "inline_keyboard": [
                    [{"text": "✅ Подтвердить", "callback_data": "task:create:1234abcd"}]
                ]
            },
            photo_bytes=b"\x89PNG\r\n\x1a\nPosterBytes",
            filename="poster.png",
            format="img",
            steps_taken=2,
        )

        # Complex multi-step query routes to ReAct and returns Telegram worker action envelope
        action_env = await orchestrate_telegram_turn(
            user_id="tg_user_1",
            text="Проверь сайт https://vuz.edu/exams, если обновилось — добавь в календарь и составь конспект",
        )
        self.assertIsNotNone(action_env)
        self.assertIn("Мониторинг", action_env["text"])
        self.assertIsNotNone(action_env["reply_markup"])
        self.assertIn("photo_export", action_env)

        # Plain personal RAG question returns None so worker falls through to agent.chat()
        passthrough = await orchestrate_telegram_turn(
            user_id="tg_user_2",
            text="Что написано в моих материалах про термодинамику?",
        )
        self.assertIsNone(passthrough)

    def test_telegram_task_actions_recognizes_proposals(self):
        from app.telegram_task_actions import recognizes

        self.assertTrue(recognizes("task:create:a1b2c3d4"))
        self.assertTrue(recognizes("prop:apply:a1b2c3d4e5"))
        self.assertFalse(recognizes("unknown:bad:action"))


if __name__ == "__main__":
    unittest.main()
