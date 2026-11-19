"""tests/test_full_catalog_brain.py - TDD suite for Full 12-Tool Capability Catalog & Smart Socratic Escape."""

import hashlib
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.agentic_engine import (
    clear_ephemeral_proposals,
    get_default_engine,
)
from app.db import db
from app.main import app
from app.models import Task
from app.reflex_gate import IntentType, classify_intent_fast, extract_deterministic_intent
from app.service import add_task
from app.session_context import clear_session_cache, get_socratic_state, reset_socratic_state


def _provision_user(user_id: str, raw_token: str) -> dict[str, str]:
    digest = hashlib.sha256(raw_token.encode()).hexdigest()
    with db(write=True) as c:
        c.execute(
            "INSERT INTO users (id, token_hash) VALUES (?, ?) "
            "ON CONFLICT(id) DO UPDATE SET token_hash=excluded.token_hash",
            (user_id, digest),
        )
        c.execute(
            "INSERT INTO user_state (user_id, revision) VALUES (?, 0) ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
    return {"Authorization": f"Bearer {raw_token}"}


class TestFullCatalogBrain(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = str(Path(self.tmp.name) / "full_catalog_brain.db")
        self._env_patch = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.db_path,
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_OFFLINE": "1",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=False,
        )
        self._env_patch.start()
        clear_session_cache()
        clear_ephemeral_proposals()
        self.client = TestClient(app)
        self.user_id = f"cat_user_{uuid4().hex[:8]}"
        self.headers = _provision_user(self.user_id, f"tok_{self.user_id}")
        reset_socratic_state(self.user_id)

    def tearDown(self):
        clear_session_cache()
        clear_ephemeral_proposals()
        self._env_patch.stop()
        try:
            self.tmp.cleanup()
        except Exception:
            pass

    def test_default_engine_has_all_12_tools(self):
        engine = get_default_engine()
        tool_names = {t.name for t in engine.list_tools()}
        expected = {
            "research_topic",
            "render_textbook_infographic",
            "web_watch_target",
            "compare_options_mcda",
            "stage_task_proposal",
            "generate_study_artifact",
            "manage_tasks",
            "fsrs_review",
            "socratic_tutor_step",
            "integrations_hub",
            "proactive_digest",
            "curated_news_digest",
        }
        self.assertTrue(expected.issubset(tool_names))
        self.assertGreaterEqual(len(tool_names), 12)

    async def test_reflex_gate_classifies_all_new_intents_and_compounds(self):
        # Study artifacts across formats
        for prompt, expected_fmt in [
            ("Сделай презентацию PPTX по биологии", "pptx"),
            ("Сделай конспект в PDF по закону Ома", "pdf"),
            ("Создай конспект в DOCX по кинематике", "docx"),
            ("Сделай интерактивный HTML конспект по химии", "html"),
            ("Сделай расчётную таблицу Excel XLSX по кинематике", "xlsx"),
            ("Сделай аудио-урок MP3 по истории", "audio"),
        ]:
            res = await classify_intent_fast(prompt, allow_cloud=False)
            self.assertEqual(res.intent, IntentType.STUDY_ARTIFACT, f"Failed for: {prompt}")
            self.assertEqual(res.attributes.get("format"), expected_fmt)
            self.assertTrue(res.attributes.get("topic"))

        # Manage tasks
        res_list = extract_deterministic_intent("Покажи мои задачи")
        self.assertEqual(res_list.intent, IntentType.MANAGE_TASKS)
        self.assertEqual(res_list.attributes.get("operation"), "list")

        res_done = extract_deterministic_intent("Я сделал физику")
        self.assertEqual(res_done.intent, IntentType.MANAGE_TASKS)
        self.assertEqual(res_done.attributes.get("operation"), "complete")
        self.assertIn("физик", res_done.attributes.get("query", "").lower())

        res_postpone = extract_deterministic_intent("Перенеси физику на завтра")
        self.assertEqual(res_postpone.intent, IntentType.MANAGE_TASKS)
        self.assertEqual(res_postpone.attributes.get("operation"), "postpone")

        # FSRS review
        res_fsrs = extract_deterministic_intent("Что повторить по карточкам?")
        self.assertEqual(res_fsrs.intent, IntentType.FSRS_REVIEW)

        # Integrations
        res_int = extract_deterministic_intent("Покажи интеграции")
        self.assertEqual(res_int.intent, IntentType.INTEGRATIONS)
        res_gh = extract_deterministic_intent("Мои репозитории GitHub")
        self.assertEqual(res_gh.intent, IntentType.INTEGRATIONS)
        res_exp = extract_deterministic_intent("Экспортируй в Notion")
        self.assertEqual(res_exp.intent, IntentType.INTEGRATIONS)

        # Proactive digest
        res_morn = extract_deterministic_intent("Утренний дайджест")
        self.assertEqual(res_morn.intent, IntentType.PROACTIVE_DIGEST)
        res_eve = extract_deterministic_intent("Вечерний разбор и итоги дня")
        self.assertEqual(res_eve.intent, IntentType.PROACTIVE_DIGEST)

        # News digest
        res_news = extract_deterministic_intent("Покажи учебные новости по науке")
        self.assertEqual(res_news.intent, IntentType.NEWS_DIGEST)

        # Compound requests -> COMPLEX_AGENTIC
        for compound in [
            "Исследуй закон Кулона и сделай презентацию PPTX",
            "Покажи мои задачи и что повторить по карточкам",
            "Нарисуй схему маятника и начни разбор задачи по шагам",
        ]:
            c_res = extract_deterministic_intent(compound)
            self.assertEqual(c_res.intent, IntentType.COMPLEX_AGENTIC, f"Failed: {compound}")
            self.assertTrue(c_res.requires_agentic_loop)

    def test_api_chat_pptx_generation(self):
        resp = self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Сделай презентацию PPTX по биологии"},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["action_type"], "study_artifact")
        self.assertEqual(body["format"], "pptx")
        self.assertTrue(body["has_file"])
        self.assertTrue(body["filename"].endswith(".pptx"))

    def test_api_chat_manage_tasks_list_and_hitl_complete(self):
        with db(write=True) as c:
            dl = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
            task_id = add_task(
                c,
                self.user_id,
                Task(
                    title="Решить задачи по физике",
                    duration_minutes=45,
                    deadline=dl,
                    subject="Физика",
                ),
            )

        resp = self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Покажи мои задачи"},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["action_type"], "manage_tasks")
        self.assertIn("Решить задачи по физике", body["text"])
        all_cbs = [
            btn.get("callback_data", "")
            for row in (body.get("reply_markup") or {}).get("inline_keyboard", [])
            for btn in row
        ]
        self.assertTrue(any(cb == "k:tasks" for cb in all_cbs))

        # Completing via chat stages a HitL proposal instead of mutating immediately
        comp_resp = self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Я сделал физику"},
        )
        self.assertEqual(comp_resp.status_code, 200)
        comp_body = comp_resp.json()
        self.assertEqual(comp_body["action_type"], "manage_tasks")
        prop_id = comp_body["metadata"]["proposal_id"]

        # Confirm via /api/chat/proposals/{id}/apply
        apply_resp = self.client.post(
            f"/api/chat/proposals/{prop_id}/apply",
            headers=self.headers,
            json={},
        )
        self.assertEqual(apply_resp.status_code, 200)
        self.assertTrue(apply_resp.json()["applied"])
        with db(read_only=True) as c:
            row = c.execute(
                "SELECT status FROM task_details WHERE task_id=? AND user_id=?",
                (task_id, self.user_id),
            ).fetchone()
            self.assertEqual(row["status"], "completed")

    def test_api_chat_fsrs_review_integrations_proactive_and_news(self):
        # Seed a due FSRS card
        with db(write=True) as c:
            subj_id = str(uuid4())
            topic_id = str(uuid4())
            card_id = str(uuid4())
            now = time.time()
            c.execute(
                "INSERT INTO learning_subjects (id, user_id, name, name_key, version, created_at) VALUES (?, ?, ?, ?, 1, ?)",
                (subj_id, self.user_id, "Физика", "физика", now),
            )
            c.execute(
                "INSERT INTO learning_topics (id, user_id, subject_id, name, name_key, version, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                (topic_id, self.user_id, subj_id, "Электростатика", "электростатика", now),
            )
            c.execute(
                "INSERT INTO learning_cards (id, user_id, topic_id, kind, prompt, answer, note, created_at, due_at, box, version, archived) "
                "VALUES (?, ?, ?, 'flashcard', ?, ?, '', ?, ?, 0, 1, 0)",
                (
                    card_id,
                    self.user_id,
                    topic_id,
                    "Закон Кулона?",
                    "F = k|q1q2|/r^2",
                    now,
                    now - 60,
                ),
            )

        # 1. FSRS Review
        r_fsrs = self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Что повторить по карточкам?"},
        )
        self.assertEqual(r_fsrs.status_code, 200)
        b_fsrs = r_fsrs.json()
        self.assertEqual(b_fsrs["action_type"], "fsrs_review")
        self.assertIn("Электростатика", b_fsrs["text"])
        fsrs_cbs = [
            btn.get("callback_data", "")
            for row in (b_fsrs.get("reply_markup") or {}).get("inline_keyboard", [])
            for btn in row
        ]
        self.assertTrue(any(cb == "k:review" for cb in fsrs_cbs))

        # 2. Integrations Hub
        r_int = self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Покажи интеграции"},
        )
        self.assertEqual(r_int.status_code, 200)
        b_int = r_int.json()
        self.assertEqual(b_int["action_type"], "integrations")
        self.assertIn("Google", b_int["text"])
        self.assertIn("Notion", b_int["text"])
        self.assertIn("GitHub", b_int["text"])

        # 3. Proactive Digest
        r_pro = self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Утренний дайджест"},
        )
        self.assertEqual(r_pro.status_code, 200)
        b_pro = r_pro.json()
        self.assertEqual(b_pro["action_type"], "proactive_digest")
        self.assertIn("Доброе утро", b_pro["text"])

        # 4. Curated News Digest
        r_news = self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Учебные новости"},
        )
        self.assertEqual(r_news.status_code, 200)
        b_news = r_news.json()
        self.assertEqual(b_news["action_type"], "news_digest")
        self.assertTrue(len(b_news["text"]) > 20)

    def test_compound_prompt_triggers_complex_agentic_and_produces_pptx(self):
        resp = self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Исследуй закон Кулона и сделай презентацию PPTX"},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["action_type"], "complex_agentic")
        self.assertTrue(body["has_file"])
        self.assertEqual(body["format"], "pptx")
        self.assertTrue(body["filename"].endswith(".pptx"))

    def test_smart_socratic_escape_prevents_trapping(self):
        # 1. Start Socratic session
        r1 = self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Помоги решить задачу по физике на второй закон Ньютона"},
        )
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["action_type"], "socratic_step")
        self.assertTrue(get_socratic_state(self.user_id).is_active)

        # 2. Ask to list tasks -> cleanly escapes Socratic lock
        r2 = self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Покажи мои задачи"},
        )
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["action_type"], "manage_tasks")
        self.assertFalse(get_socratic_state(self.user_id).is_active)

        # 3. Re-enter Socratic session and escape with PPTX generation
        r3 = self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Помоги решить задачу по физике на второй закон Ньютона"},
        )
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r3.json()["action_type"], "socratic_step")
        self.assertTrue(get_socratic_state(self.user_id).is_active)

        r4 = self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Сделай презентацию PPTX по биологии"},
        )
        self.assertEqual(r4.status_code, 200)
        b4 = r4.json()
        self.assertEqual(b4["action_type"], "study_artifact")
        self.assertTrue(b4["has_file"])
        self.assertTrue(b4["filename"].endswith(".pptx"))
        self.assertFalse(get_socratic_state(self.user_id).is_active)

    async def test_integrations_hub_tool_enforces_provenance_and_stages_export(self):
        from app.agentic_engine import IntegrationsHubTool
        from app.security import encrypt

        # Connect mock Google token directly into auth_hub_accounts and create restricted doc
        with db(write=True) as c:
            now_iso = datetime.now(timezone.utc).isoformat()
            ciphertext = encrypt(
                json.dumps(
                    {
                        "access_token": "mock_google_access_token",
                        "token_expires_at": time.time() + 3600,
                    }
                )
            )
            c.execute(
                "INSERT INTO auth_hub_accounts (id, user_id, provider, account_label, ciphertext, scopes, status, created_at, updated_at) "
                "VALUES (?, ?, 'google', 'student@edu', ?, '[\"docs\"]', 'connected', ?, ?)",
                (str(uuid4()), self.user_id, ciphertext, now_iso, now_iso),
            )
            doc_id = str(uuid4())
            c.execute(
                "INSERT INTO documents (id, user_id, name, kind, preview, text) VALUES (?, ?, ?, 'txt', '{}', ?)",
                (doc_id, self.user_id, "Secret Notes", "Private text"),
            )
            c.execute(
                "INSERT INTO document_policy (user_id, document_id, ai_allowed) VALUES (?, ?, 0)",
                (self.user_id, doc_id),
            )

        tool = IntegrationsHubTool()
        # Blocked when ai_allowed=0
        blocked_res = await tool.execute(
            {"target": "google", "action": "export_doc", "doc_id": doc_id},
            user_id=self.user_id,
        )
        self.assertNotIn("proposal_id", blocked_res.metadata)
        self.assertIn("запрещ", blocked_res.output.lower())

        # Allowed when ai_allowed=1 -> stages proposal (HitL)
        with db(write=True) as c:
            c.execute(
                "UPDATE document_policy SET ai_allowed=1 WHERE user_id=? AND document_id=?",
                (self.user_id, doc_id),
            )

        ok_res = await tool.execute(
            {"target": "google", "action": "export_doc", "doc_id": doc_id},
            user_id=self.user_id,
        )
        self.assertTrue(ok_res.metadata.get("staged"))
        prop_id = ok_res.metadata["proposal_id"]
        apply_res = self.client.post(
            f"/api/chat/proposals/{prop_id}/apply",
            headers=self.headers,
            json={},
        )
        self.assertEqual(apply_res.status_code, 200)
        self.assertTrue(apply_res.json()["applied"])
        self.assertEqual(apply_res.json()["kind"], "external_export")

    async def test_study_artifact_tool_audio_and_formats(self):
        from app.agentic_engine import GenerateStudyArtifactTool

        tool = GenerateStudyArtifactTool()
        with patch("app.voice_tts.generate_study_note_audio", new_callable=AsyncMock) as mock_tts:
            mock_tts.return_value = b"ID3FakeMp3Bytes"
            res = await tool.execute(
                {"topic": "Закон Кулона", "format": "audio", "subject": "Физика"},
                user_id=self.user_id,
            )
        self.assertEqual(res.file_bytes, b"ID3FakeMp3Bytes")
        self.assertTrue(res.filename.endswith(".mp3"))

    async def test_fix_round_1_regressions_and_edge_cases(self):
        from app.chat_actions import parse_task_intent
        from app.reflex_gate import _detect_subject

        # 1. Bucket collision fix: "перенеси невыполненное" -> PROACTIVE_DIGEST (evening)
        roll_res = await classify_intent_fast("перенеси невыполненное", allow_cloud=False)
        self.assertEqual(roll_res.intent, IntentType.PROACTIVE_DIGEST)
        self.assertEqual(roll_res.attributes.get("digest_type"), "evening")
        self.assertFalse(roll_res.requires_agentic_loop)

        # 2. Bare "ом" substring fix: unrelated words must NOT misclassify as Физика
        self.assertEqual(_detect_subject("конспект по химии с рисунком"), "Химия")
        self.assertEqual(_detect_subject("анатомия и экономика"), "Общее")
        self.assertEqual(_detect_subject("астрономия"), "Общее")
        self.assertEqual(_detect_subject("конспект по закону ома"), "Физика")
        art_chem = extract_deterministic_intent("Сделай конспект по химии с рисунком в DOCX")
        self.assertEqual(art_chem.intent, IntentType.STUDY_ARTIFACT)
        self.assertEqual(art_chem.attributes.get("subject"), "Химия")

        # 3. Export named note routes to INTEGRATIONS, not STUDY_ARTIFACT
        exp_notion = await classify_intent_fast("Экспортируй конспект в Notion", allow_cloud=False)
        self.assertEqual(exp_notion.intent, IntentType.INTEGRATIONS)
        self.assertEqual(exp_notion.attributes.get("target"), "notion")
        self.assertEqual(exp_notion.attributes.get("action"), "export_doc")

        # 4. Postpone task HitL proposal + apply
        orig_dl = datetime(2026, 11, 20, 14, 0, tzinfo=timezone.utc)
        with db(write=True) as c:
            task_id = add_task(
                c,
                self.user_id,
                Task(
                    title="Лабораторная по оптике",
                    duration_minutes=60,
                    deadline=orig_dl.isoformat(),
                    subject="Физика",
                ),
            )
        post_resp = self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Перенеси оптику на завтра"},
        )
        self.assertEqual(post_resp.status_code, 200)
        post_body = post_resp.json()
        self.assertEqual(post_body["action_type"], "manage_tasks")
        prop_id = post_body["metadata"]["proposal_id"]

        apply_resp = self.client.post(
            f"/api/chat/proposals/{prop_id}/apply",
            headers=self.headers,
            json={},
        )
        self.assertEqual(apply_resp.status_code, 200)
        self.assertEqual(apply_resp.json()["kind"], "postpone_task")
        with db(read_only=True) as c:
            new_dl_row = c.execute(
                "SELECT deadline FROM tasks WHERE id=? AND user_id=?", (task_id, self.user_id)
            ).fetchone()
            self.assertEqual(
                datetime.fromisoformat(new_dl_row["deadline"]).date(),
                (orig_dl + timedelta(days=1)).date(),
            )

        # 5. Socratic escape parity in parse_task_intent + physics step guard ("я сделал перевод в СИ")
        self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Помоги решить задачу по физике на второй закон Ньютона"},
        )
        self.assertTrue(get_socratic_state(self.user_id).is_active)

        step_intent = parse_task_intent("Я сделал перевод в СИ", user_id=self.user_id)
        self.assertEqual(step_intent["action"], "socratic")

        escape_resp = self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Я сделал перевод в СИ"},
        )
        self.assertEqual(escape_resp.status_code, 200)
        self.assertEqual(escape_resp.json()["action_type"], "socratic_step")

        escaped_parse = parse_task_intent("Покажи мои задачи", user_id=self.user_id)
        self.assertIsNone(escaped_parse)

        # 6. Plain "составь конспект" in fallback generates PDF artifact
        pdf_compound = self.client.post(
            "/api/chat",
            headers=self.headers,
            json={"text": "Исследуй закон Кулона и составь конспект"},
        )
        self.assertEqual(pdf_compound.status_code, 200)
        pdf_body = pdf_compound.json()
        self.assertEqual(pdf_body["action_type"], "complex_agentic")
        self.assertTrue(pdf_body["has_file"])
        self.assertEqual(pdf_body["format"], "pdf")
        self.assertTrue(pdf_body["filename"].endswith(".pdf"))


if __name__ == "__main__":
    unittest.main()
