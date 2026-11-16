"""tests/test_fsrs_planner.py - Verification tests for Phase 1.2 FSRS Repetition and Planner Integration.

Verifies:
  - Calculation of due FSRS review summary (due cards count, top topic, recommended duration).
  - Automatic scheduling of FSRS spaced repetition sessions into free daytime planner windows.
  - Integration with Telegram review buttons (FSRS interval previews).
  - Conversational chat actions intent for review sessions ("что мне повторить").
  - Planner invariant preservation when no cards exist.
"""

import hashlib
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet

from app import learning
from app.chat_actions import execute_chat_action, parse_task_intent
from app.db import db
from app.models import Task
from app.planner import plan_period
from app.service import add_task


class TestFSRSPlannerIntegration(unittest.IsolatedAsyncioTestCase):
    """Test suite for FSRS spaced repetition integration with the study planner."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user = f"user_{uuid4().hex[:8]}"
        self.env = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_AUTH_MODE": "local",
                "KNOWLY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
            clear=True,
        )
        self.env.start()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                ("bot_1", self.user, "telegram", '["chat_1"]'),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,1)",
                ("bot_1", self.user, '["chat_1"]'),
            )

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def create_card(self, topic_id: str, prompt: str, answer: str, due_at: float):
        ident = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO learning_cards VALUES(?,?,?,?,?,?,?,?,?,0,1,0)",
                (
                    ident,
                    self.user,
                    topic_id,
                    "flashcard",
                    prompt,
                    answer,
                    "note",
                    due_at - 1000,
                    due_at,
                ),
            )
        return ident

    def test_due_fsrs_review_summary(self):
        """Verifies calculation of due cards, dominant subject/topic, and duration."""
        from app.learning import due_fsrs_review_summary

        now = time.time()
        sub = learning.create_subject(self.user, "Физика")["id"]
        top = learning.create_topic(self.user, sub, "Кинематика")["id"]

        with db(read_only=True) as c:
            self.assertIsNone(due_fsrs_review_summary(c, self.user, now))

        # Add 3 due cards
        for i in range(3):
            self.create_card(top, f"Вопрос {i}", f"Ответ {i}", now - 100)

        with db(read_only=True) as c:
            summary = due_fsrs_review_summary(c, self.user, now)
            self.assertIsNotNone(summary)
            self.assertEqual(summary["due_count"], 3)
            self.assertEqual(summary["subject"], "Физика")
            self.assertEqual(summary["topic"], "Кинематика")
            self.assertGreaterEqual(summary["recommended_minutes"], 10)

    def test_planner_integrates_fsrs_review_into_free_window(self):
        """Verifies that an FSRS review session is scheduled into free daytime capacity."""
        now_dt = datetime(2030, 1, 7, 8, 0, tzinfo=timezone.utc)
        target_day = now_dt.date()
        now_ts = now_dt.timestamp()

        # Schedule with morning study window 09:00 - 12:00 (180 mins)
        with db(write=True) as c:
            c.execute(
                "INSERT INTO schedules VALUES(?,?,?)",
                (
                    self.user,
                    "UTC",
                    '[{"weekday": 0, "start": "09:00", "end": "12:00"}]',
                ),
            )
            # Add one 45-minute task: 09:00 - 09:45
            add_task(
                c,
                self.user,
                Task(
                    title="Кинематика задачи",
                    duration_minutes=45,
                    deadline="2030-01-07T12:00:00Z",
                    subject="Физика",
                ),
            )

        # Create cards that are due now
        sub = learning.create_subject(self.user, "Математика")["id"]
        top = learning.create_topic(self.user, sub, "Производные")["id"]
        for i in range(4):
            self.create_card(top, f"Формула {i}", f"Ответ {i}", now_ts - 50)

        with db(write=True) as c:
            plan_days = plan_period(c, self.user, target_day, count=1, now=now_dt)
            self.assertEqual(len(plan_days), 1)
            day_plan = plan_days[0]
            steps = day_plan["steps"]

            # Must have regular task step + FSRS review step
            self.assertGreaterEqual(len(steps), 2)
            fsrs_steps = [s for s in steps if s.get("kind") == "fsrs_review"]
            self.assertEqual(len(fsrs_steps), 1)

            fsrs_step = fsrs_steps[0]
            self.assertEqual(fsrs_step["task_id"], "fsrs_review")
            self.assertIn("Повторение FSRS: Производные", fsrs_step["title"])
            self.assertEqual(fsrs_step["subject"], "Математика")
            self.assertGreaterEqual(fsrs_step["duration_minutes"], 10)
            self.assertEqual(fsrs_step["cards_count"], 4)

            # Verification of chronological ordering: Task (09:00) comes before FSRS review
            self.assertEqual(steps[0]["title"], "Кинематика задачи")
            self.assertEqual(steps[1]["task_id"], "fsrs_review")

    def test_planner_without_due_cards_remains_clean(self):
        """Verifies that when no cards are due, the planner does not insert fake review steps."""
        now_dt = datetime(2030, 1, 7, 8, 0, tzinfo=timezone.utc)
        target_day = now_dt.date()

        with db(write=True) as c:
            c.execute(
                "INSERT INTO schedules VALUES(?,?,?)",
                (
                    self.user,
                    "UTC",
                    '[{"weekday": 0, "start": "09:00", "end": "12:00"}]',
                ),
            )
            add_task(
                c,
                self.user,
                Task(
                    title="Геометрия",
                    duration_minutes=45,
                    deadline="2030-01-07T12:00:00Z",
                    subject="Математика",
                ),
            )

        with db(write=True) as c:
            plan_days = plan_period(c, self.user, target_day, count=1, now=now_dt)
            steps = plan_days[0]["steps"]
            self.assertEqual(len(steps), 1)
            self.assertEqual(steps[0]["title"], "Геометрия")
            self.assertNotIn("fsrs_review", [s["task_id"] for s in steps])

    def test_chat_actions_review_summary_intent(self):
        """Verifies that conversational queries about review trigger FSRS summary."""
        now = time.time()
        sub = learning.create_subject(self.user, "Физика")["id"]
        top = learning.create_topic(self.user, sub, "Динамика")["id"]
        for i in range(5):
            self.create_card(top, f"Сила {i}", f"Ньютон {i}", now - 100)

        # 1. Intent recognition
        intent = parse_task_intent("что мне повторить?", user_id=self.user)
        self.assertIsNotNone(intent)
        self.assertEqual(intent["action"], "review_summary")

        # 2. Execution with due cards
        with db(read_only=True) as c:
            res = execute_chat_action(c, self.user, "что мне повторить?")
            self.assertIsNotNone(res)
            self.assertIn("Интервальное повторение FSRS", res["text"])
            self.assertIn("5 карточек", res["text"])
            self.assertIn("Динамика", res["text"])
            self.assertIsNotNone(res.get("reply_markup"))

    def test_telegram_review_buttons_include_fsrs_intervals(self):
        """Verifies that Telegram review answer screen shows computed FSRS intervals on buttons."""
        from app.telegram_review import handle

        now = time.time()
        sub = learning.create_subject(self.user, "История")["id"]
        top = learning.create_topic(self.user, sub, "Даты")["id"]
        card_id = self.create_card(top, "Год основания?", "1147", now - 200)

        binding = ("bot_1", "chat_1")
        # 1. Show question
        screen_q = handle(self.user, f"lq:1:{card_id}", binding)
        self.assertIn("Год основания?", screen_q[0])

        # 2. Show answer with FSRS preview on buttons
        screen_a = handle(self.user, f"la:1:{card_id}", binding)
        self.assertIn("1147", screen_a[0])
        buttons_markup = screen_a[1]["inline_keyboard"]

        grade_row1 = buttons_markup[0]
        grade_row2 = buttons_markup[1]

        # Buttons should show interval labels: e.g. "Не помню (10м)", "Сложно (1д)"
        self.assertIn("Не помню (10м)", grade_row1[0]["text"])
        self.assertIn("Сложно", grade_row1[1]["text"])
        self.assertIn("Хорошо", grade_row2[0]["text"])
        self.assertIn("Легко", grade_row2[1]["text"])


if __name__ == "__main__":
    unittest.main()
