"""tests/test_callbacks_and_persistence.py - TDD tests for Telegram k: callback routing and durable SQL persistence."""

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from app.agentic_engine import (
    StageTaskProposalTool,
    WebWatchTargetTool,
    clear_ephemeral_proposals,
    get_staged_proposal,
)
from app.db import db
from app.telegram_task_actions import handle as task_handle
from app.telegram_task_actions import recognizes as task_recognizes
from app.telegram_ui import parse_action


class TestCallbacksAndPersistence(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = str(Path(self.tmp.name) / "callbacks_persistence.db")
        self._env_patch = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.db_path,
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_NODE_ROLE": "device",
            },
            clear=False,
        )
        self._env_patch.start()
        self.user = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users (id, token_hash) VALUES (?, ?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
            c.execute(
                "INSERT INTO user_state (user_id, revision) VALUES (?, 0) ON CONFLICT(user_id) DO NOTHING",
                (self.user,),
            )

    def tearDown(self):
        from app.session_context import clear_session_cache
        from app.travel_module import ACTIVE_MATRICES

        clear_session_cache()
        clear_ephemeral_proposals()
        ACTIVE_MATRICES.clear()
        self._env_patch.stop()
        try:
            self.tmp.cleanup()
        except Exception:
            pass

    async def test_agentic_tools_emit_k_prefixed_callbacks_accepted_by_parse_action(self):
        watch_tool = WebWatchTargetTool()
        with patch(
            "app.ssrf_guard.async_validate_public_http_url",
            return_value="https://example.edu/schedule",
        ):
            watch_res = await watch_tool.execute(
                {"url": "https://example.edu/schedule", "title": "Расписание"},
                user_id=self.user,
            )
        watch_cbs = [
            btn["callback_data"] for row in watch_res.reply_markup["inline_keyboard"] for btn in row
        ]
        self.assertTrue(any(cb.startswith("k:prop:apply:") for cb in watch_cbs))
        self.assertTrue(any(cb.startswith("k:prop:edit:") for cb in watch_cbs))
        for cb in watch_cbs:
            self.assertIsNotNone(parse_action(cb), f"parse_action rejected {cb}")

        stage_tool = StageTaskProposalTool()
        stage_res = await stage_tool.execute(
            {"title": "Подготовка по кинематике", "subject": "Физика", "duration_minutes": 45},
            user_id=self.user,
        )
        stage_cbs = [
            btn["callback_data"] for row in stage_res.reply_markup["inline_keyboard"] for btn in row
        ]
        self.assertTrue(any(cb.startswith("k:task:create:") for cb in stage_cbs))
        self.assertTrue(any(cb.startswith("k:task:edit:") for cb in stage_cbs))
        for cb in stage_cbs:
            self.assertIsNotNone(parse_action(cb), f"parse_action rejected {cb}")

    def test_telegram_task_actions_recognizes_and_handles_all_orphan_callbacks(self):
        from app.socratic_tutor import handle_socratic_turn

        actions_to_check = [
            "soc:hint",
            "soc:escape",
            "soc:cancel",
            "sn:save",
            "rn:notes:kinematics",
            "rn:pptx:kinematics",
            "rn:xlsx:kinematics",
            "app:integrations",
            "app:integrations:google",
            "taskhelp",
        ]
        for act in actions_to_check:
            self.assertTrue(task_recognizes(act), f"recognizes failed for {act}")
            self.assertEqual(parse_action("k:" + act), act, f"parse_action failed for k:{act}")

        binding = ("src_1", "chan_1")
        with patch("app.telegram_ui.bound", return_value=True):
            # Seed an active socratic session first
            handle_socratic_turn(
                self.user,
                "Поезд тормозит со скорости 72 км/ч с ускорением 2 м/с², сколько времени займет торможение?",
            )
            txt_hint, mk_hint = task_handle(self.user, "soc:hint", binding)
            self.assertIn("Подсказка", txt_hint)
            self.assertIsNotNone(mk_hint)

            txt_cancel, mk_cancel = task_handle(self.user, "soc:cancel", binding)
            self.assertIn("приостановлен", txt_cancel)
            self.assertIsNotNone(mk_cancel)

            # Re-seed and test escape
            handle_socratic_turn(
                self.user,
                "Поезд тормозит со скорости 72 км/ч с ускорением 2 м/с², сколько времени займет торможение?",
            )
            txt_esc, mk_esc = task_handle(self.user, "soc:escape", binding)
            self.assertIn("Полное оформленное решение", txt_esc)
            self.assertIsNotNone(mk_esc)

            txt_save, mk_save = task_handle(self.user, "sn:save", binding)
            self.assertIn("сохранено", txt_save.lower())
            self.assertIsNotNone(mk_save)

            res_notes = task_handle(self.user, "rn:notes:kinematics", binding)
            self.assertIsNotNone(res_notes)
            txt_notes, mk_notes = res_notes[0], res_notes[1]
            self.assertTrue(len(txt_notes) > 20)
            note_cbs = [btn["callback_data"] for row in mk_notes["inline_keyboard"] for btn in row]
            self.assertTrue(any("fc:q:" in cb for cb in note_cbs))

            txt_int, mk_int = task_handle(self.user, "app:integrations", binding)
            self.assertIn("Auth Hub", txt_int)
            self.assertIsNotNone(mk_int)

            txt_int_g, mk_int_g = task_handle(self.user, "app:integrations:google", binding)
            self.assertIn("Google", txt_int_g)
            self.assertIsNotNone(mk_int_g)

            txt_help, mk_help = task_handle(self.user, "taskhelp", binding)
            self.assertIn("Запланируй", txt_help)
            help_cbs = [btn["callback_data"] for row in mk_help["inline_keyboard"] for btn in row]
            self.assertIn("k:tasks", help_cbs)

    def test_session_context_persists_across_cache_clear(self):
        from app.infographics import get_last_diagram_code, set_last_diagram_code
        from app.session_context import (
            SocraticState,
            clear_session_cache,
            get_active_visual,
            get_socratic_state,
            get_user_session,
            record_conversation_turn,
            record_visual_artifact,
            set_socratic_state,
        )

        record_visual_artifact(
            user_id=self.user,
            visual_type="code",
            title="Поезд на рельсах",
            topic="Кинематика поезда",
            subject="Физика",
            code="plt.plot([0, 1], [0, 2], color='red')",
            caption="Схема поезда",
        )
        set_socratic_state(
            self.user,
            SocraticState(
                is_active=True,
                step=2,
                problem_text="Поезд тормозит",
                subject="Физика",
                topic="Кинематика",
                last_question="Какой знак у ускорения?",
            ),
        )
        for i in range(20):
            record_conversation_turn(self.user, "user", f"turn-{i}")

        # Simulate process restart
        clear_session_cache()

        vis = get_active_visual(self.user)
        self.assertIsNotNone(vis)
        self.assertEqual(vis.entity, "поезд")
        self.assertEqual(vis.code, "plt.plot([0, 1], [0, 2], color='red')")

        soc = get_socratic_state(self.user)
        self.assertTrue(soc.is_active)
        self.assertEqual(soc.step, 2)
        self.assertEqual(soc.last_question, "Какой знак у ускорения?")

        sess = get_user_session(self.user)
        self.assertEqual(len(sess.recent_turns), 16)
        self.assertEqual(sess.recent_turns[0]["text"], "turn-4")
        self.assertEqual(sess.recent_turns[-1]["text"], "turn-19")

        # Verify infographics delegates to session_context without separate cache
        set_last_diagram_code(self.user, "plt.plot([1, 2])", "График")
        clear_session_cache()
        self.assertEqual(get_last_diagram_code(self.user), "plt.plot([1, 2])")

    def test_travel_module_recovers_specific_matrix_from_sqlite_after_cache_clear(self):
        from app.travel_module import (
            ACTIVE_MATRICES,
            generate_smart_choice_matrix,
            get_saved_matrix,
            handle_travel_callback,
        )

        mat = generate_smart_choice_matrix(
            "билеты на поезд в Астану",
            category="transport",
            user_id=self.user,
        )
        self.assertEqual(mat.category, "transport")
        mat_id = mat.matrix_id

        # Warm L1 cache MUST enforce tenant user_id isolation
        with db(read_only=True) as c_ro:
            self.assertIsNone(get_saved_matrix(c_ro, mat_id, user_id="other_user"))
            self.assertIsNotNone(get_saved_matrix(c_ro, mat_id, user_id=self.user))

        with db(write=True) as c_wr:
            denied_text, _ = handle_travel_callback(c_wr, "other_user", f"tr:plan:{mat_id}")
            self.assertIn("не найдена", denied_text)

        # Simulate process restart by wiping RAM cache
        ACTIVE_MATRICES.clear()

        with db(write=True) as c:
            self.assertIsNone(get_saved_matrix(c, mat_id, user_id="other_user"))
            recovered = get_saved_matrix(c, mat_id, user_id=self.user)
            self.assertIsNotNone(recovered)
            self.assertEqual(recovered.matrix_id, mat_id)
            self.assertEqual(recovered.category, "transport")

            res = handle_travel_callback(c, self.user, f"tr:plan:{mat_id}")
            self.assertIsNotNone(res)
            text, _ = res
            self.assertIn("Скоростной экспресс", text)

            # Unknown matrix must NOT silently substitute fake hotel trips
            missing_res = handle_travel_callback(c, self.user, "tr:plan:nonexist")
            self.assertIsNotNone(missing_res)
            missing_text, _ = missing_res
            self.assertNotIn("Бизнес-отель", missing_text)
            self.assertNotIn("Уют & Коворкинг", missing_text)

    async def test_brain_proposals_lookup_after_clear_without_readonly_ddl_error(self):
        stage_tool = StageTaskProposalTool()
        res = await stage_tool.execute(
            {"title": "Решить задачи по оптике", "subject": "Физика", "duration_minutes": 30},
            user_id=self.user,
        )
        prop_id = res.metadata["proposal_id"]

        clear_ephemeral_proposals()

        # Must read cleanly via db(read_only=True) without triggering CREATE TABLE error
        loaded = get_staged_proposal(prop_id, user_id=self.user)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["title"], "Решить задачи по оптике")
        self.assertIsNone(get_staged_proposal(prop_id, user_id="other_user"))

    def test_handle_proposal_callback_uses_user_zone_cleanly(self):
        from app.agentic_engine import _save_staged_proposal
        from app.brain_orchestrator import handle_proposal_callback

        prop_id = "abcdef1234"
        _save_staged_proposal(
            prop_id,
            {
                "kind": "create_task",
                "user_id": self.user,
                "title": "Повторить электростатику",
                "subject": "Физика",
                "duration_minutes": 45,
                "deadline": "завтра в 16:30",
            },
        )
        clear_ephemeral_proposals()
        with db(write=True) as c:
            res = handle_proposal_callback(c, self.user, f"task:create:{prop_id}")
            self.assertIsNotNone(res)
            text, markup = res
            self.assertIn("подтверждена", text)
            self.assertIsNotNone(markup)

    async def test_erasure_tables_include_and_delete_new_tables(self):
        from app.privacy import erase_account, request_erasure
        from app.schema_guard import ERASURE_TABLES
        from app.session_context import record_conversation_turn
        from app.travel_module import generate_smart_choice_matrix

        expected_tables = {
            "auth_hub_accounts",
            "auth_hub_sessions",
            "web_watcher_targets",
            "web_watcher_changes",
            "brain_proposals",
            "user_session_contexts",
            "smart_choice_matrices",
        }
        self.assertTrue(expected_tables.issubset(set(ERASURE_TABLES)))

        record_conversation_turn(self.user, "user", "hello")
        generate_smart_choice_matrix("отель в Астане", user_id=self.user)
        stage_tool = StageTaskProposalTool()
        await stage_tool.execute({"title": "Erase test"}, user_id=self.user)

        with db(write=True) as c:
            request_erasure(c, self.user)
        res = await erase_account(self.user)
        self.assertEqual(res["status"], "completed")
        with db(read_only=True) as c:
            for tbl in ("brain_proposals", "user_session_contexts", "smart_choice_matrices"):
                cnt = c.execute(
                    f"SELECT count(*) AS n FROM {tbl} WHERE user_id=?", (self.user,)
                ).fetchone()["n"]
                self.assertEqual(cnt, 0, f"{tbl} not erased")


if __name__ == "__main__":
    unittest.main()
