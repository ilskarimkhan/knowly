"""Real schedule writes behind bound, reviewed Telegram controls; no AI/network."""

import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi import HTTPException

from app.db import db, revision
from app.models import Schedule
from app.planner import load_schedule
from app.service import enqueue, save_schedule
from app.telegram_schedule import KEEP_ZONE, handle, recognizes
from tests import test_stage1_privacy as fixture


class TelegramSchedule(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.Stage1Privacy.asyncSetUp
    asyncTearDown = fixture.Stage1Privacy.asyncTearDown
    make_document = fixture.Stage1Privacy.make_document

    def binding(self):
        with db() as c:
            return c.execute(
                "SELECT source_id FROM document_policy WHERE document_id=?", (self.document,)
            ).fetchone()["source_id"], "77"

    def action(self, mode="r", zone=KEEP_ZONE, mask=31, start=1020, end=1140):
        with db(write=True) as c:
            base = revision(c, self.user)
        return f"sc:{mode}:{base}:{zone}:{mask}:{start}:{end}"

    def click(self, action, job=None):
        return handle(self.user, action, self.binding(), job)

    def controls(self, markup):
        return [item["callback_data"][2:] for row in markup["inline_keyboard"] for item in row]

    async def test_setup_review_then_confirm_and_no_ai(self):
        text, markup = self.click("schedule")
        self.assertIn("пока не настроены", text)
        edit = self.controls(markup)[0]
        text, markup = self.click(edit)
        self.assertIn("часовой пояс", text)
        chosen = self.controls(markup)[0]
        text, markup = self.click(chosen)
        self.assertIn("Выберите дни", text)
        next_start = next(action for action in self.controls(markup) if action.startswith("sc:s:"))
        text, markup = self.click(next_start)
        self.assertIn("начинать", text)
        start = next(
            action
            for action in self.controls(markup)
            if action.endswith(":1020:1140") and action.startswith("sc:e:")
        )
        text, markup = self.click(start)
        finish = next(
            action
            for action in self.controls(markup)
            if action.startswith("sc:r:") and action.endswith(":1020:1140")
        )
        text, markup = self.click(finish)
        self.assertIn("заменит все", text)
        with db() as c:
            self.assertIsNone(
                c.execute("SELECT 1 FROM schedules WHERE user_id=?", (self.user,)).fetchone()
            )
        save = self.controls(markup)[0]
        self.assertTrue(save.startswith("sc:w:"))
        self.click(save)
        with db() as c:
            saved = load_schedule(c, self.user)
        self.assertEqual(saved.timezone, "Asia/Qyzylorda")
        self.assertEqual([slot.weekday for slot in saved.available_windows], [0, 1, 2, 3, 4])
        self.assertTrue(
            all(slot.start.hour == 17 and slot.end.hour == 19 for slot in saved.available_windows)
        )

    async def test_selected_timezone_and_preserved_blocked_exceptions(self):
        with db(write=True) as c:
            save_schedule(
                c,
                self.user,
                Schedule(
                    timezone="Asia/Qyzylorda",
                    available_windows=[{"weekday": 0, "start": "16:00", "end": "18:00"}],
                    blocked_windows=[{"weekday": 1, "start": "10:00", "end": "11:00"}],
                    exceptions=[{"date": "2030-01-07", "start": "12:00", "end": "13:00"}],
                ),
            )
            before = load_schedule(c, self.user)
        self.click(self.action("w", zone=3, mask=96, start=600, end=720))
        with db() as c:
            after = load_schedule(c, self.user)
        self.assertEqual(after.timezone, "America/New_York")
        self.assertEqual(after.blocked_windows, before.blocked_windows)
        self.assertEqual(after.exceptions, before.exceptions)
        self.assertEqual([slot.weekday for slot in after.available_windows], [5, 6])

    async def test_unlisted_existing_timezone_never_silently_replaced(self):
        with db(write=True) as c:
            save_schedule(c, self.user, Schedule(timezone="Europe/Berlin", available_windows=[]))
        text, markup = self.click("schedule")
        self.assertIn("Europe/Berlin", text)
        preset = next(action for action in self.controls(markup) if action.startswith("sc:r:"))
        text, markup = self.click(preset)
        self.assertIn("Europe/Berlin", text)
        self.click(self.controls(markup)[0])
        with db() as c:
            self.assertEqual(load_schedule(c, self.user).timezone, "Europe/Berlin")

    async def test_stale_confirmation_preserves_new_schedule(self):
        old = self.action("w")
        self.click(self.action("w", mask=96, start=600, end=720))
        with self.assertRaises(HTTPException) as caught:
            self.click(old)
        self.assertEqual(caught.exception.status_code, 409)
        with db() as c:
            self.assertEqual(
                [slot.weekday for slot in load_schedule(c, self.user).available_windows], [5, 6]
            )

    async def test_idempotent_same_durable_job_does_not_save_twice(self):
        action = self.action("w")
        with db(write=True) as c:
            job = enqueue(c, self.user, "telegram_ui", {"action": action}, str(uuid4()))
        self.click(action, job)
        with db() as c:
            first = revision(c, self.user)
        self.click(action, job)
        with db() as c:
            self.assertEqual(revision(c, self.user), first)
            self.assertTrue(
                json.loads(
                    c.execute("SELECT result FROM jobs WHERE id=?", (job,)).fetchone()["result"]
                )["telegram_ui_effect"]
            )

    async def test_concurrent_same_revision_only_one_confirmation_wins(self):
        actions = (self.action("w"), self.action("w", mask=96, start=600, end=720))
        binding = self.binding()

        def submit(action):
            try:
                handle(self.user, action, binding)
                return "saved"
            except HTTPException as error:
                return error.status_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(submit, actions))
        self.assertCountEqual(outcomes, ["saved", 409])

    async def test_unbound_foreign_and_disabled_cannot_read_or_save(self):
        action = self.action("w")
        with self.assertRaises(HTTPException) as caught:
            handle(self.other, "schedule", self.binding())
        self.assertEqual(caught.exception.status_code, 403)
        with db(write=True) as c:
            c.execute("UPDATE source_options SET enabled=0 WHERE user_id=?", (self.user,))
        for candidate in ("schedule", action):
            with self.assertRaises(HTTPException) as caught:
                self.click(candidate)
            self.assertEqual(caught.exception.status_code, 403)

    async def test_strict_grammar_and_empty_days_cannot_write(self):
        valid = self.action("w")
        self.assertTrue(recognizes(valid))
        for action in (
            "sc:w:0:0:31:1140:1020",
            "sc:w:0:0:128:1020:1140",
            "sc:w:0:7:31:1020:1140",
            "sc:w:0:0:31:1021:1140",
            "sc:w:00:0:31:1020:1140",
            "sc:w:0:0:31:1020:1440",
            "sc:unknown:0:0:31:1020:1140",
            None,
            "sc:w:0:0:31:1020:1140:extra",
        ):
            self.assertFalse(recognizes(action), action)
        with self.assertRaises(HTTPException) as caught:
            self.click(self.action("w", mask=0))
        self.assertEqual(caught.exception.status_code, 422)

    async def test_generated_callbacks_fit_telegram_limit(self):
        for mode in ("t", "d", "s", "e", "r"):
            _, markup = self.click(self.action(mode))
            for action in self.controls(markup):
                self.assertLessEqual(len(("k:" + action).encode()), 64)
                if action.startswith("sc:"):
                    self.assertTrue(recognizes(action), action)


@unittest.skipUnless(
    os.getenv("KNOWLY_TEST_POSTGRES") and os.getenv("KNOWLY_TEST_DISPOSABLE") == "1",
    "Disposable PostgreSQL not configured",
)
class TelegramSchedulePostgreSQL(TelegramSchedule):
    @classmethod
    def setUpClass(cls):
        from tests import test_postgres

        cls.postgres_url = os.environ["KNOWLY_TEST_POSTGRES"]
        test_postgres.PostgreSQL.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests import test_postgres

        test_postgres.PostgreSQL.tearDownClass()
