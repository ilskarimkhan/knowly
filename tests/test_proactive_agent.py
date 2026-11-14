"""Tests for proactive Telegram chat briefings and deadline proximity alerts."""

import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from unittest.mock import patch

from app.db import db
from app.models import Task
from app.service import add_task
from tests.test_calendar import CalendarFixture


class TestProactiveAgent(CalendarFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        # Ensure user has a linked telegram chat and active source options
        with db(write=True) as c:
            c.execute(
                "UPDATE source_options SET agent_channels=? WHERE source_id=? AND user_id=?",
                ('["77"]', self.bot, self.user),
            )

    def test_morning_briefing_due_and_suppression(self):
        from app.proactive_agent import morning_briefing_due

        tz = ZoneInfo("Asia/Qyzylorda")
        # 09:00 local time -> should be due
        morning = datetime(2030, 1, 8, 9, 0, tzinfo=tz).astimezone(timezone.utc).timestamp()
        # 05:00 local time (quiet hours) -> should NOT be due
        night = datetime(2030, 1, 8, 5, 0, tzinfo=tz).astimezone(timezone.utc).timestamp()
        # 14:00 local time (afternoon, not morning window) -> should NOT be due for morning brief
        afternoon = datetime(2030, 1, 8, 14, 0, tzinfo=tz).astimezone(timezone.utc).timestamp()

        with db() as c:
            self.assertTrue(morning_briefing_due(c, self.user, now=morning))
            self.assertFalse(morning_briefing_due(c, self.user, now=night))
            self.assertFalse(morning_briefing_due(c, self.user, now=afternoon))

    def test_morning_briefing_deduplication(self):
        from app.proactive_agent import morning_briefing_due, record_proactive_sent

        tz = ZoneInfo("Asia/Qyzylorda")
        morning = datetime(2030, 1, 8, 9, 30, tzinfo=tz).astimezone(timezone.utc).timestamp()

        with db(write=True) as c:
            self.assertTrue(morning_briefing_due(c, self.user, now=morning))
            record_proactive_sent(c, self.user, "briefing", "2030-01-08")
            # After recording, should no longer be due on the same day
            self.assertFalse(morning_briefing_due(c, self.user, now=morning))

    def test_build_morning_briefing_content(self):
        from app.proactive_agent import build_morning_briefing

        tz = ZoneInfo("Asia/Qyzylorda")
        morning = datetime(2030, 1, 8, 9, 0, tzinfo=tz).astimezone(timezone.utc).timestamp()

        with db() as c:
            briefing = build_morning_briefing(c, self.user, now=morning)
            self.assertIn("Доброе утро", briefing["text"])
            self.assertIn("Algebra", briefing["text"])
            self.assertIn("reply_markup", briefing)
            controls = briefing["reply_markup"]["inline_keyboard"]
            self.assertTrue(any(btn["text"] for row in controls for btn in row))

    def test_deadline_alerts_due_and_content(self):
        from app.proactive_agent import deadline_alerts_due, build_deadline_alert

        tz = ZoneInfo("Asia/Qyzylorda")
        # Task deadline is 2030-01-08T18:00:00+05:00
        # Alert at 16:30 (1.5 hours before deadline) -> should be detected
        alert_time = datetime(2030, 1, 8, 16, 30, tzinfo=tz).astimezone(timezone.utc).timestamp()
        # Alert at 14:00 (4 hours before deadline) -> should NOT be detected
        too_early = datetime(2030, 1, 8, 14, 0, tzinfo=tz).astimezone(timezone.utc).timestamp()

        with db() as c:
            alerts = deadline_alerts_due(c, self.user, now=alert_time, horizon_hours=2)
            self.assertEqual(len(alerts), 1)
            self.assertEqual(alerts[0]["id"], self.task)

            no_alerts = deadline_alerts_due(c, self.user, now=too_early, horizon_hours=2)
            self.assertEqual(len(no_alerts), 0)

            # Build alert message
            msg = build_deadline_alert(alerts[0], "Asia/Qyzylorda", now=alert_time)
            self.assertIn("Скоро дедлайн", msg["text"])
            self.assertIn("Algebra", msg["text"])
            buttons = msg["reply_markup"]["inline_keyboard"][0]
            callbacks = [b["callback_data"] for b in buttons]
            self.assertTrue(any(cb.startswith("k:tc:") for cb in callbacks))
            self.assertTrue(any(cb.startswith("k:tp:") for cb in callbacks))

    def test_tick_proactive_enqueues_reply_jobs(self):
        from app.proactive_agent import tick_proactive

        tz = ZoneInfo("Asia/Qyzylorda")
        morning = datetime(2030, 1, 8, 9, 0, tzinfo=tz).astimezone(timezone.utc).timestamp()

        with db(write=True) as c:
            enqueued = tick_proactive(c, now=morning)
            self.assertGreaterEqual(enqueued, 1)

            # Verify a reply job exists in jobs table
            job = c.execute(
                "SELECT kind, payload FROM jobs WHERE user_id=? AND kind='reply' ORDER BY rowid DESC LIMIT 1",
                (self.user,),
            ).fetchone()
            self.assertIsNotNone(job)
            payload = json.loads(job["payload"])
            self.assertIn("Доброе утро", payload["text"])
            self.assertEqual(payload["channel_id"], "77")
