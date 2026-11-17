"""tests/test_web_watcher.py - Tests for Autonomous Playwright Web Watcher (Phase 5).

Verifies:
  1. Text normalization and deterministic hashing (SHA-256).
  2. Structural diff analysis (additions, deletions, summaries).
  3. Observation target CRUD operations.
  4. Change detection cycle (baseline -> no change -> change detected).
  5. Telegram push alert formatting and inline callbacks (ww:plan, ww:diff, ww:mute, ww:check).
  6. Integration with telegram_task_actions.
  7. Chat actions intent detection and execution.
  8. HTTP API routes in api_web_watcher.
"""

import hashlib
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.chat_actions import execute_chat_action, parse_task_intent
from app.db import db
from app.main import app
from app.telegram_task_actions import handle as task_handle
from app.telegram_task_actions import recognizes as task_recognizes
from app.web_watcher import (
    check_target_for_changes,
    compute_content_hash,
    compute_diff,
    create_watch_target,
    delete_watch_target,
    format_change_notification,
    get_watch_target,
    handle_web_watcher_callback,
    list_watch_targets,
    normalize_text,
    update_watch_target_status,
)


class TestWebWatcher(unittest.TestCase):
    def setUp(self):
        self.user = f"user_{uuid4().hex[:8]}"
        with db(write=True) as c:
            c.execute(
                "INSERT INTO user_state (user_id, revision) VALUES (?, 0) ON CONFLICT(user_id) DO NOTHING",
                (self.user,),
            )

    def test_text_normalization_and_hashing(self):
        """Checks text normalization and deterministic SHA-256 hash calculation."""
        t1 = "  Расписание экзаменов:   \n\n  Физика  в  10:00  \n"
        t2 = "Расписание экзаменов:\nФизика в 10:00"
        self.assertEqual(normalize_text(t1), normalize_text(t2))

        h1 = compute_content_hash(t1)
        h2 = compute_content_hash(t2)
        self.assertEqual(h1, h2)
        self.assertEqual(len(h1), 64)

    def test_diff_computation(self):
        """Checks detection of added and deleted lines."""
        old = "1. Математика: 12 января (ауд. 101)\n2. Физика: 15 января (ауд. 202)\n3. Химия: 18 января (ауд. 303)"
        new = "1. Математика: 12 января (ауд. 101)\n2. Физика: 16 января (ауд. 204 — перенос)\n4. Информатика: 20 января (ауд. 404)"

        summary, adds, dels = compute_diff(old, new)
        self.assertIn("Обнаружены изменения", summary)
        self.assertTrue(any("204" in a or "Информатика" in a for a in adds))
        self.assertTrue(any("Химия" in d or "202" in d for d in dels))

    def test_target_crud(self):
        """Checks creating, retrieving, updating status, and deleting watch targets."""
        with db(write=True) as c:
            # Create
            t = create_watch_target(
                c,
                user_id=self.user,
                url="https://physics.uni.edu/schedule",
                title="Расписание Физфака",
                selector="#exam-table",
                interval_hours=12,
            )
            self.assertEqual(t["status"], "active")
            self.assertEqual(t["interval_hours"], 12)
            target_id = t["id"]

            # List
            targets = list_watch_targets(c, self.user)
            self.assertEqual(len(targets), 1)
            self.assertEqual(targets[0]["id"], target_id)

            # Get
            single = get_watch_target(c, self.user, target_id)
            self.assertIsNotNone(single)
            self.assertEqual(single["title"], "Расписание Физфака")

            # Update status
            upd = update_watch_target_status(c, self.user, target_id, "paused")
            self.assertEqual(upd["status"], "paused")

            # Delete
            delete_watch_target(c, self.user, target_id)
            self.assertIsNone(get_watch_target(c, self.user, target_id))

    def test_change_detection_lifecycle(self):
        """Checks full lifecycle: baseline snapshot -> no change -> change detected."""
        with db(write=True) as c:
            target = create_watch_target(
                c,
                user_id=self.user,
                url="https://test.edu/exams",
                title="Экзамены",
            )
            t_id = target["id"]

            html_v1 = "<div><h1>Расписание</h1><p>Физика: 15 января</p></div>"
            # 1. First check: establish baseline
            res1 = check_target_for_changes(c, self.user, t_id, mock_html=html_v1)
            self.assertEqual(res1["status"], "baseline_established")
            self.assertIn("Базовый снимок", res1["message"])

            # 2. Second check with same content: no change
            res2 = check_target_for_changes(c, self.user, t_id, mock_html=html_v1)
            self.assertEqual(res2["status"], "no_change")

            # 3. Third check with changed content
            html_v2 = "<div><h1>Расписание</h1><p>Физика: 18 января (перенос в ауд. 404)</p><p>Математика: 22 января</p></div>"
            res3 = check_target_for_changes(c, self.user, t_id, mock_html=html_v2)
            self.assertEqual(res3["status"], "changed")
            self.assertIn("change_id", res3)
            self.assertIn("Добавленные изменения", res3["diff_summary"])
            self.assertTrue(any("404" in a for a in res3["additions"]))

            # Verify change is logged in web_watcher_changes
            c_row = c.execute(
                "SELECT * FROM web_watcher_changes WHERE id=?", (res3["change_id"],)
            ).fetchone()
            self.assertIsNotNone(c_row)
            self.assertEqual(c_row["target_id"], t_id)

    def test_format_change_notification(self):
        """Checks formatted push alert and inline action buttons."""
        text, markup = format_change_notification(
            title="Расписание экзаменов",
            url="https://vuz.edu/exams",
            change_id="ch_123",
            target_id="tgt_456",
            diff_summary="+ Добавлен экзамен по квантовой механике",
        )
        self.assertIn("🔔 **Внимание! Обнаружены изменения", text)
        self.assertIn("https://vuz.edu/exams", text)
        self.assertIn("inline_keyboard", markup)

        callbacks = [btn["callback_data"] for row in markup["inline_keyboard"] for btn in row]
        self.assertTrue(any("ww:plan:ch_123" in cb for cb in callbacks))
        self.assertTrue(any("ww:diff:ch_123" in cb for cb in callbacks))
        self.assertTrue(any("ww:mute:tgt_456" in cb for cb in callbacks))

    def test_handle_web_watcher_callbacks(self):
        """Checks ww:plan, ww:diff, ww:mute callback handlers."""
        with db(write=True) as c:
            target = create_watch_target(c, self.user, "https://uni.edu/s", title="Сессия")
            t_id = target["id"]

            # Trigger change
            check_target_for_changes(c, self.user, t_id, mock_html="<p>Версия 1</p>")
            res_ch = check_target_for_changes(
                c, self.user, t_id, mock_html="<p>Версия 2 (Новые даты)</p>"
            )
            ch_id = res_ch["change_id"]

            # 1. ww:plan
            plan_res = handle_web_watcher_callback(c, self.user, f"ww:plan:{ch_id}")
            self.assertIsNotNone(plan_res)
            plan_text, plan_markup = plan_res
            self.assertIn("Создана задача на сверку", plan_text)

            # Check task created in database
            task_row = c.execute(
                "SELECT t.title, d.subject FROM tasks t JOIN task_details d ON d.task_id=t.id WHERE t.user_id=?",
                (self.user,),
            ).fetchone()
            self.assertIsNotNone(task_row)
            self.assertEqual(task_row["subject"], "Расписание")

            # 2. ww:diff
            diff_res = handle_web_watcher_callback(c, self.user, f"ww:diff:{ch_id}")
            self.assertIsNotNone(diff_res)
            diff_text, _ = diff_res
            self.assertIn("Детальный разбор", diff_text)
            self.assertIn("Версия 2", diff_text)

            # 3. ww:mute
            mute_res = handle_web_watcher_callback(c, self.user, f"ww:mute:{t_id}")
            self.assertIsNotNone(mute_res)
            mute_text, _ = mute_res
            self.assertIn("приостановлено", mute_text)

            t_after = get_watch_target(c, self.user, t_id)
            self.assertEqual(t_after["status"], "paused")

    def test_telegram_task_actions_integration(self):
        """Checks recognizes and execution via telegram_task_actions."""
        action = "ww:plan:test_change_id"
        self.assertTrue(task_recognizes(action))

        with db(write=True) as c:
            target = create_watch_target(c, self.user, "https://uni.edu/tests", title="Тесты")
            check_target_for_changes(c, self.user, target["id"], mock_html="<p>v1</p>")
            ch = check_target_for_changes(c, self.user, target["id"], mock_html="<p>v2</p>")
            valid_action = f"ww:plan:{ch['change_id']}"

        with patch("app.telegram_ui.bound", return_value=True):
            binding = ("dummy_source", "dummy_channel")
            res = task_handle(self.user, valid_action, binding)
            self.assertIsNotNone(res)
            text, _ = res
            self.assertIn("Создана задача на сверку", text)

    def test_chat_action_web_watcher(self):
        """Checks intent parsing and chat execution for web observation."""
        # 1. Parse intent with URL
        intent = parse_task_intent(
            "Следи за страницей https://university.edu/schedule селектор #table",
            user_id=self.user,
        )
        self.assertIsNotNone(intent)
        self.assertEqual(intent["action"], "web_watcher")
        self.assertEqual(intent["url"], "https://university.edu/schedule")
        self.assertEqual(intent["selector"], "#table")

        # 2. Execute chat action
        with db(write=True) as c:
            res = execute_chat_action(
                c,
                self.user,
                "Следи за страницей https://university.edu/schedule селектор #table",
            )
            self.assertIsNotNone(res)
            self.assertEqual(res["action"], "web_watcher")
            self.assertIn("Автономное слежение включено", res["text"])
            self.assertIn("reply_markup", res)

            # Execute listing existing
            res_list = execute_chat_action(c, self.user, "Покажи отслеживаемые страницы")
            self.assertIsNotNone(res_list)
            self.assertIn("university.edu", res_list["text"])

    def test_api_routes(self):
        """Checks HTTP API routes in api_web_watcher."""
        token = f"tok_{self.user}"
        digest = hashlib.sha256(token.encode()).hexdigest()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users (id, token_hash) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET token_hash=excluded.token_hash",
                (self.user, digest),
            )
        headers = {"Authorization": f"Bearer {token}"}
        client = TestClient(app)

        # 1. Create target
        payload = {
            "url": "https://faculty.edu/schedule",
            "title": "Расписание занятий",
            "selector": ".table",
            "interval_hours": 12,
        }
        resp = client.post("/api/watcher/targets", json=payload, headers=headers)
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        target_id = data["id"]
        self.assertEqual(data["title"], "Расписание занятий")

        # 2. List targets
        resp_list = client.get("/api/watcher/targets", headers=headers)
        self.assertEqual(resp_list.status_code, 200)
        self.assertEqual(len(resp_list.json()["targets"]), 1)

        # 3. Check target on-demand
        resp_check = client.post(f"/api/watcher/targets/{target_id}/check", headers=headers)
        self.assertEqual(resp_check.status_code, 200)

        # 4. Delete target
        resp_del = client.delete(f"/api/watcher/targets/{target_id}", headers=headers)
        self.assertEqual(resp_del.status_code, 200)
        self.assertTrue(resp_del.json()["deleted"])


if __name__ == "__main__":
    unittest.main()
