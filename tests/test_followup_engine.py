"""tests/test_followup_engine.py - Verification tests for Phase 3.1 & 3.2 Follow-up Engine & Daily Digests.

Verifies:
  - Detection of overdue / post-deadline tasks for proactive check-ins (followup_alerts_due).
  - Suppression during quiet hours and deduplication per task/day.
  - Follow-up message generation with polite educational tone and action buttons.
  - Evening reflection digest triggering, timing, and deduplication (evening_digest_due).
  - Evening digest content generation (completed tasks, uncompleted rollovers, FSRS status).
  - Interactive callback handling:
      * fp:resched:{task_id} (rescheduling individual task to tomorrow).
      * fp:rollover:today (batch rescheduling uncompleted tasks to tomorrow).
      * fp:tomorrow (previewing tomorrow's plan).
  - Integration with proactive periodic ticker (tick_followups).
  - Telegram task actions recognition of fp: callbacks.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.db import db
from app.followup_engine import (
    build_evening_digest,
    build_followup_message,
    evening_digest_due,
    followup_alerts_due,
    handle_followup_callback,
    tick_followups,
)
from app.telegram_task_actions import recognizes
from tests.test_calendar import CalendarFixture


class TestFollowupEngine(CalendarFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        # Ensure user has linked Telegram chat and active source options
        with db(write=True) as c:
            c.execute(
                "UPDATE source_options SET agent_channels=? WHERE source_id=? AND user_id=?",
                ('["77"]', self.bot, self.user),
            )

    def test_followup_alerts_due_and_suppression(self):
        """Verifies detection of post-deadline tasks and suppression during quiet hours."""
        tz = ZoneInfo("Asia/Qyzylorda")
        # Task deadline in CalendarFixture is 2030-01-08T18:00:00+05:00

        # At 18:30 (30 mins past deadline) -> should be detected
        check_time = datetime(2030, 1, 8, 18, 30, tzinfo=tz).astimezone(timezone.utc).timestamp()
        # At 18:05 (5 mins past deadline, before delay_minutes=15) -> should NOT be detected
        too_early = datetime(2030, 1, 8, 18, 5, tzinfo=tz).astimezone(timezone.utc).timestamp()
        # At 23:00 (quiet hours 22:00-08:00) -> should NOT be detected
        quiet_time = datetime(2030, 1, 8, 23, 0, tzinfo=tz).astimezone(timezone.utc).timestamp()
        # At 23:30 (more than 4 hours past deadline) -> should NOT be detected
        too_late = datetime(2030, 1, 8, 23, 30, tzinfo=tz).astimezone(timezone.utc).timestamp()

        with db() as c:
            alerts = followup_alerts_due(c, self.user, now=check_time)
            self.assertEqual(len(alerts), 1)
            self.assertEqual(alerts[0]["id"], self.task)

            self.assertEqual(len(followup_alerts_due(c, self.user, now=too_early)), 0)
            self.assertEqual(len(followup_alerts_due(c, self.user, now=quiet_time)), 0)
            self.assertEqual(len(followup_alerts_due(c, self.user, now=too_late)), 0)

    def test_followup_alerts_deduplication(self):
        """Verifies follow-up alert is sent at most once per task per day."""
        from app.proactive_agent import record_proactive_sent

        tz = ZoneInfo("Asia/Qyzylorda")
        check_time = datetime(2030, 1, 8, 18, 45, tzinfo=tz).astimezone(timezone.utc).timestamp()

        with db(write=True) as c:
            alerts = followup_alerts_due(c, self.user, now=check_time)
            self.assertEqual(len(alerts), 1)

            record_proactive_sent(c, self.user, f"followup:{self.task}", "2030-01-08")
            # After recording, should no longer be due
            self.assertEqual(len(followup_alerts_due(c, self.user, now=check_time)), 0)

    def test_build_followup_message_content(self):
        """Verifies supportive follow-up message formulation with action controls."""
        tz = ZoneInfo("Asia/Qyzylorda")
        check_time = datetime(2030, 1, 8, 18, 30, tzinfo=tz).astimezone(timezone.utc).timestamp()

        with db() as c:
            alerts = followup_alerts_due(c, self.user, now=check_time)
            msg = build_followup_message(alerts[0], "Asia/Qyzylorda", now=check_time)

            self.assertIn("Как успехи с учебой?", msg["text"])
            self.assertIn("Algebra", msg["text"])
            self.assertIn("18:00", msg["text"])

            kb = msg["reply_markup"]["inline_keyboard"]
            all_callbacks = [b["callback_data"] for row in kb for b in row]
            self.assertTrue(any(f"tc:{self.task}" in cb for cb in all_callbacks))
            self.assertTrue(any(f"fp:resched:{self.task}" in cb for cb in all_callbacks))
            self.assertTrue(any(f"fp:socratic:{self.task}" in cb for cb in all_callbacks))
            self.assertTrue(any(f"sn:{self.task}" in cb for cb in all_callbacks))

    def test_evening_digest_due_and_suppression(self):
        """Verifies evening digest timing window (20:00 - 22:00) and quiet hours suppression."""
        from app.proactive_agent import record_proactive_sent

        tz = ZoneInfo("Asia/Qyzylorda")
        # 21:00 local time -> due
        evening = datetime(2030, 1, 8, 21, 0, tzinfo=tz).astimezone(timezone.utc).timestamp()
        # 14:00 local time -> NOT due
        afternoon = datetime(2030, 1, 8, 14, 0, tzinfo=tz).astimezone(timezone.utc).timestamp()
        # 22:30 local time (quiet hours) -> NOT due
        night = datetime(2030, 1, 8, 22, 30, tzinfo=tz).astimezone(timezone.utc).timestamp()

        with db(write=True) as c:
            self.assertTrue(evening_digest_due(c, self.user, now=evening))
            self.assertFalse(evening_digest_due(c, self.user, now=afternoon))
            self.assertFalse(evening_digest_due(c, self.user, now=night))

            # Deduplication
            record_proactive_sent(c, self.user, "evening", "2030-01-08")
            self.assertFalse(evening_digest_due(c, self.user, now=evening))

    def test_build_evening_digest_content(self):
        """Verifies evening digest summary calculation and rollover options."""
        tz = ZoneInfo("Asia/Qyzylorda")
        evening = datetime(2030, 1, 8, 21, 0, tzinfo=tz).astimezone(timezone.utc).timestamp()

        with db() as c:
            digest = build_evening_digest(c, self.user, now=evening)
            self.assertIn("Итоги учебного дня", digest["text"])
            self.assertIn("08.01", digest["text"])
            self.assertIn("Algebra", digest["text"])

            kb = digest["reply_markup"]["inline_keyboard"]
            all_callbacks = [b["callback_data"] for row in kb for b in row]
            self.assertTrue(any("fp:rollover:today" in cb for cb in all_callbacks))
            self.assertTrue(any("fp:tomorrow" in cb for cb in all_callbacks))

    def test_handle_followup_resched_callback(self):
        """Verifies fp:resched moves the task deadline to tomorrow."""
        action = f"fp:resched:{self.task}"

        with db(write=True) as c:
            text, markup = handle_followup_callback(c, self.user, action)
            self.assertIn("Задача перенесена на завтра", text)
            self.assertIn("Algebra", text)

            # Check updated deadline in DB
            row = c.execute("SELECT deadline FROM tasks WHERE id=?", (self.task,)).fetchone()
            dl_dt = datetime.fromisoformat(row["deadline"])
            self.assertEqual(dl_dt.day, 9)  # 2030-01-08 -> 2030-01-09

    def test_handle_followup_rollover_callback(self):
        """Verifies fp:rollover:today batch reschedules uncompleted tasks to tomorrow."""
        tz = ZoneInfo("Asia/Qyzylorda")
        check_time = datetime(2030, 1, 8, 21, 0, tzinfo=tz).astimezone(timezone.utc).timestamp()
        action = "fp:rollover:today"

        with db(write=True) as c:
            text, markup = handle_followup_callback(c, self.user, action, now=check_time)
            self.assertIn("Успешно перенесено задач на завтра", text)

            # Verify task deadline moved to next day
            row = c.execute("SELECT deadline FROM tasks WHERE id=?", (self.task,)).fetchone()
            dl_dt = datetime.fromisoformat(row["deadline"])
            self.assertEqual(dl_dt.day, 9)

    def test_handle_followup_tomorrow_plan_callback(self):
        """Verifies fp:tomorrow shows scheduled tasks for the next day."""
        tz = ZoneInfo("Asia/Qyzylorda")
        check_time = datetime(2030, 1, 8, 21, 0, tzinfo=tz).astimezone(timezone.utc).timestamp()

        with db(write=True) as c:
            # Move task to tomorrow first
            handle_followup_callback(c, self.user, f"fp:resched:{self.task}", now=check_time)

            text, markup = handle_followup_callback(c, self.user, "fp:tomorrow", now=check_time)
            self.assertIn("План занятий на завтра", text)
            self.assertIn("Algebra", text)

    def test_tick_followups_enqueues_jobs(self):
        """Verifies tick_followups enqueues follow-up messages into jobs table."""
        tz = ZoneInfo("Asia/Qyzylorda")
        check_time = datetime(2030, 1, 8, 18, 30, tzinfo=tz).astimezone(timezone.utc).timestamp()

        with db(write=True) as c:
            enqueued = tick_followups(c, now=check_time)
            self.assertGreaterEqual(enqueued, 1)

            # Verify reply job in database
            job = c.execute(
                "SELECT * FROM jobs WHERE user_id=? AND dedupe_key LIKE 'proactive-followup:%'",
                (self.user,),
            ).fetchone()
            self.assertIsNotNone(job)
            self.assertEqual(job["kind"], "reply")

    def test_telegram_task_actions_recognizes_fp(self):
        """Verifies recognizes in telegram_task_actions handles fp: action strings."""
        self.assertTrue(recognizes(f"fp:resched:{self.task}"))
        self.assertTrue(recognizes("fp:rollover:today"))
        self.assertTrue(recognizes("fp:tomorrow"))


if __name__ == "__main__":
    unittest.main()
