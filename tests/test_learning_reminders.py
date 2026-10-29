"""Explicit reminder consent, delivery guards and per-day deduplication."""

import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import uuid4

from app import learning
from app.api_review import Card
from app.db import db
from app.learning_reminders import allowed, schedule_due
from tests.test_calendar import CalendarFixture


class LearningReminders(CalendarFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        subject = learning.create_subject(self.user, "Math")["id"]
        topic = learning.create_topic(self.user, subject, "Fractions")["id"]
        self.card = learning.create_card(
            self.user, Card(topic_id=topic, kind="mistake", prompt="1+1?", answer="2")
        )["id"]
        self.now = datetime(2030, 1, 7, 12, 0, tzinfo=timezone.utc).timestamp()
        with db(write=True) as c:
            c.execute(
                "UPDATE learning_cards SET due_at=? WHERE user_id=? AND id=?",
                (self.now - 100, self.user, self.card),
            )

    def body(self, **kw):
        value = {
            "source_id": self.bot,
            "channel_id": "77",
            "timezone": "UTC",
            "reminder_time": "09:00",
            "quiet_start": "22:00",
            "quiet_end": "08:00",
            "expected_version": 0,
            "acknowledges_notifications": True,
        }
        return {**value, **kw}

    async def test_opt_in_and_single_daily_notification_then_revoke(self):
        with db(write=True) as c:
            self.assertEqual(schedule_due(c, self.now), 0)
        result = await self.client.put("/api/learning/reminders", json=self.body())
        self.assertEqual(result.status_code, 200, result.text)
        with db(write=True) as c:
            self.assertEqual(schedule_due(c, self.now), 1)
            self.assertEqual(schedule_due(c, self.now + 10), 0)
            self.assertEqual(schedule_due(c, self.now + 3700), 0)
            job = c.execute(
                "SELECT payload FROM jobs WHERE user_id=? AND dedupe_key=?",
                (self.user, "learning-reminder:2030-01-07"),
            ).fetchone()
            payload = json.loads(job["payload"])
            self.assertNotIn("1+1", payload["text"])
            self.assertTrue(allowed(c, self.user, payload, self.now))
            c.execute(
                "UPDATE learning_cards SET due_at=? WHERE user_id=? AND id=?",
                (self.now + 86400, self.user, self.card),
            )
            self.assertFalse(allowed(c, self.user, payload, self.now))
            c.execute(
                "UPDATE learning_cards SET due_at=? WHERE user_id=? AND id=?",
                (self.now - 1, self.user, self.card),
            )
        self.assertEqual(
            (
                await self.client.post(
                    "/api/learning/reminders/disable", json={"expected_version": 1}
                )
            ).status_code,
            200,
        )
        with db(read_only=True) as c:
            self.assertFalse(allowed(c, self.user, payload, self.now))

    async def test_quiet_hours_and_invalid_destination(self):
        invalid = await self.client.put("/api/learning/reminders", json=self.body(channel_id="999"))
        self.assertEqual(invalid.status_code, 403)
        self.assertEqual(
            (
                await self.client.put(
                    "/api/learning/reminders",
                    json=self.body(reminder_time="00:00", quiet_start="11:00", quiet_end="13:00"),
                )
            ).status_code,
            200,
        )
        with db(write=True) as c:
            self.assertEqual(schedule_due(c, self.now), 0)
            self.assertEqual(schedule_due(c, self.now + 3600), 1)
            payload = json.loads(
                c.execute(
                    "SELECT payload FROM jobs WHERE user_id=? AND dedupe_key=?",
                    (self.user, "learning-reminder:2030-01-07"),
                ).fetchone()["payload"]
            )
            self.assertFalse(allowed(c, self.user, payload, self.now))
            self.assertTrue(allowed(c, self.user, payload, self.now + 3600))
            self.assertFalse(allowed(c, self.user, payload, self.now + 86400))

    async def test_version_and_binding_changes_fail_closed(self):
        self.assertEqual(
            (await self.client.put("/api/learning/reminders", json=self.body())).status_code, 200
        )
        self.assertEqual(
            (await self.client.put("/api/learning/reminders", json=self.body())).status_code, 409
        )
        with db(write=True) as c:
            schedule_due(c, self.now)
            payload = json.loads(
                c.execute(
                    "SELECT payload FROM jobs WHERE user_id=? AND dedupe_key=?",
                    (self.user, "learning-reminder:2030-01-07"),
                ).fetchone()["payload"]
            )
            c.execute(
                "UPDATE source_options SET enabled=0 WHERE user_id=? AND source_id=?",
                (self.user, self.bot),
            )
            self.assertFalse(allowed(c, self.user, payload, self.now))


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class LearningRemindersPostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests.test_postgres import PostgreSQL

        PostgreSQL.tearDownClass()

    def test_parallel_scheduling_and_backend_only_policy(self):
        import time

        from app.learning_reminders import configure

        user, source = str(uuid4()), str(uuid4())
        with db(write=True) as c:
            c.execute("INSERT INTO sources VALUES(?,?,?,?)", (source, user, "telegram", '["77"]'))
            c.execute("INSERT INTO source_options VALUES(?,?,?,1)", (source, user, '["77"]'))
        subject = learning.create_subject(user, "Math")["id"]
        try:
            topic = learning.create_topic(user, subject, "Topic")["id"]
            learning.create_card(
                user, Card(topic_id=topic, kind="mistake", prompt="2+2", answer="4")
            )
            configure(user, source, "77", "UTC", "00:00", None, None, 0)
            now = time.time() + 1

            def tick(_):
                with db(write=True) as c:
                    return schedule_due(c, now)

            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(sorted(pool.map(tick, range(2))), [0, 1])
            with db(read_only=True) as c:
                self.assertEqual(
                    c.execute(
                        "SELECT count(*) AS n FROM jobs WHERE user_id=? AND dedupe_key LIKE ?",
                        (user, "learning-reminder:%"),
                    ).fetchone()["n"],
                    1,
                )
                row = c.execute(
                    "SELECT c.relrowsecurity,has_table_privilege('anon',c.oid,'SELECT') AS anon_read,has_table_privilege('authenticated',c.oid,'SELECT') AS auth_read FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relname='learning_reminders'"
                ).fetchone()
                self.assertTrue(row["relrowsecurity"])
                self.assertFalse(row["anon_read"])
                self.assertFalse(row["auth_read"])
        finally:
            with db(write=True) as c:
                c.execute("DELETE FROM jobs WHERE user_id=?", (user,))
                c.execute("DELETE FROM learning_reminders WHERE user_id=?", (user,))
                c.execute("DELETE FROM learning_subjects WHERE user_id=?", (user,))
                c.execute("DELETE FROM changes WHERE user_id=?", (user,))
                c.execute("DELETE FROM source_options WHERE user_id=?", (user,))
                c.execute("DELETE FROM sources WHERE user_id=?", (user,))
                c.execute("DELETE FROM quota_counters WHERE subject=?", ("user:" + user,))
                c.execute("DELETE FROM user_state WHERE user_id=?", (user,))
