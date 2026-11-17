"""tests/test_tiered_integration.py - End-to-end integration & security tests for Tiered Orchestrator Ingress."""

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.agentic_engine import AgenticResult, clear_ephemeral_proposals
from app.db import db
from app.main import app


def _provision_user(user_id: str, raw_token: str) -> dict[str, str]:
    digest = hashlib.sha256(raw_token.encode()).hexdigest()
    with db(write=True) as c:
        c.execute(
            "INSERT INTO users (id, token_hash) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET token_hash=excluded.token_hash",
            (user_id, digest),
        )
        c.execute(
            "INSERT INTO user_state (user_id, revision) VALUES (?, 0) ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
    return {"Authorization": f"Bearer {raw_token}"}


class TestTieredIntegration(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = str(Path(self.tmp.name) / "tiered_test.db")
        self._env_patch = patch.dict(
            os.environ,
            {"KNOWLY_DB": self.db_path, "KNOWLY_AUTH_MODE": "local"},
            clear=False,
        )
        self._env_patch.start()
        self.client = TestClient(app)
        self.headers_u1 = _provision_user("api_user_1", "tok_secret_user_1")
        self.headers_u2 = _provision_user("api_user_2", "tok_secret_user_2")

    def tearDown(self):
        self._env_patch.stop()
        try:
            self.tmp.cleanup()
        except Exception:
            pass

    def test_unauthenticated_chat_and_apply_rejected_with_401(self):
        r1 = self.client.post("/api/chat", json={"text": "Привет"})
        self.assertEqual(r1.status_code, 401)

        r2 = self.client.post("/api/chat/proposals/deadbeef/apply", json={})
        self.assertEqual(r2.status_code, 401)

    def test_rest_api_chat_auth_db_persistence_idor_and_replay_protection(self):
        # 1. Socratic fast-path via authenticated /api/chat
        resp = self.client.post(
            "/api/chat",
            headers=self.headers_u1,
            json={"text": "Помоги решить задачу по физике на второй закон Ньютона"},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["action_type"], "socratic_step")

        # 2. Task proposal staging for User 1 with specific deadline "завтра в 16:30"
        resp2 = self.client.post(
            "/api/chat",
            headers=self.headers_u1,
            json={"text": "Запланируй занятие по физике завтра в 16:30 на 45 минут"},
        )
        self.assertEqual(resp2.status_code, 200)
        body2 = resp2.json()
        self.assertEqual(body2["action_type"], "create_task")
        proposal_id = body2["metadata"]["proposal_id"]

        # Simulate process restart: wipe in-memory cache; DB persistence must still hold proposal!
        clear_ephemeral_proposals()

        # 3. Cross-tenant IDOR check: User 2 MUST NOT be able to apply User 1's proposal!
        idor_resp = self.client.post(
            f"/api/chat/proposals/{proposal_id}/apply",
            headers=self.headers_u2,
            json={},
        )
        self.assertEqual(idor_resp.status_code, 404)

        # 4. Legitimate apply by User 1 succeeds and parses 16:30 deadline
        resp3 = self.client.post(
            f"/api/chat/proposals/{proposal_id}/apply",
            headers=self.headers_u1,
            json={},
        )
        self.assertEqual(resp3.status_code, 200)
        applied = resp3.json()
        self.assertTrue(applied["applied"])
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT deadline FROM tasks WHERE id=? AND user_id=?",
                (applied["task_id"], "api_user_1"),
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertIn("16:30", row["deadline"])

        # 5. Replay protection: applying the same proposal a second time MUST fail with 404!
        replay_resp = self.client.post(
            f"/api/chat/proposals/{proposal_id}/apply",
            headers=self.headers_u1,
            json={},
        )
        self.assertEqual(replay_resp.status_code, 404)

    @patch("app.agentic_engine.AgenticEngine.run", new_callable=AsyncMock)
    async def test_telegram_worker_orchestration_xlsx_photo_and_passthrough(self, mock_react):
        from app.brain_orchestrator import orchestrate_telegram_turn

        mock_react.return_value = AgenticResult(
            text="Мониторинг и таблица сравнения готовы!",
            reply_markup={
                "inline_keyboard": [
                    [{"text": "✅ Подтвердить", "callback_data": "k:task:create:1234abcd"}]
                ]
            },
            photo_bytes=b"\x89PNG\r\n\x1a\nPosterBytes",
            photo_filename="poster.png",
            file_bytes=b"PK\x03\x04FakeXlsxBytes",
            filename="Comparison.xlsx",
            format="xlsx",
            steps_taken=2,
        )

        # Non-URL compound query routes to ReAct and preserves BOTH photo_export AND raw_file_export!
        action_env = await orchestrate_telegram_turn(
            user_id="tg_user_1",
            text="Проведи исследование по физике и запланируй подготовку на завтра в календарь",
        )
        self.assertIsNotNone(action_env)
        self.assertIn("Мониторинг", action_env["text"])
        self.assertIn("photo_export", action_env)
        self.assertIn("raw_file_export", action_env)
        self.assertEqual(action_env["raw_file_export"]["filename"], "Comparison.xlsx")

        # Plain personal RAG question returns None so worker falls through to agent.chat()
        passthrough = await orchestrate_telegram_turn(
            user_id="tg_user_2",
            text="Что написано в моих материалах про термодинамику?",
        )
        self.assertIsNone(passthrough)

    def test_telegram_task_actions_recognizes_proposals(self):
        from app.telegram_task_actions import recognizes

        self.assertTrue(recognizes("task:create:a1b2c3d4e5"))
        self.assertTrue(recognizes("prop:apply:a1b2c3d4e5"))
        self.assertFalse(recognizes("unknown:bad:action"))


if __name__ == "__main__":
    unittest.main()
