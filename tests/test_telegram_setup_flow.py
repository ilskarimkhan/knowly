"""Webhook → controls → durable worker → real schedule/draft writes."""

import json
import unittest
from unittest.mock import patch

from app.db import db
from app.planner import load_schedule
from tests import test_telegram_ui as fixtures


class TelegramSetupFlow(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.TelegramUI.asyncSetUp
    asyncTearDown = fixtures.TelegramUI.asyncTearDown
    post = fixtures.TelegramUI.post
    message = fixtures.TelegramUI.message
    callback = fixtures.TelegramUI.callback
    drain = fixtures.TelegramUI.drain
    proposal = fixtures.TelegramUI.proposal

    def control(self, prefix):
        markup = self.sent.call_args.kwargs["reply_markup"]
        return next(
            item["callback_data"][2:]
            for row in markup["inline_keyboard"]
            for item in row
            if item["callback_data"].startswith("k:" + prefix)
        )

    async def test_schedule_is_saved_only_after_review_without_ai(self):
        with patch("app.agent.ai.generate", side_effect=AssertionError("No AI for timetable UI")):
            self.assertEqual((await self.callback("schedule"))["status"], "sent")
            await self.callback(self.control("sc:r:"))
            with db() as c:
                self.assertIsNone(
                    c.execute("SELECT 1 FROM schedules WHERE user_id=?", (self.user,)).fetchone()
                )
            confirm = self.control("sc:w:")
            self.assertEqual((await self.callback(confirm, "save-time"))["status"], "accepted")
            await self.drain()
            with db() as c:
                schedule = load_schedule(c, self.user)
                self.assertEqual(len(schedule.available_windows), 5)
                before = c.execute(
                    "SELECT revision FROM user_state WHERE user_id=?", (self.user,)
                ).fetchone()["revision"]
            await self.callback(confirm, "save-time")
            await self.drain()
            with db() as c:
                self.assertEqual(
                    c.execute(
                        "SELECT revision FROM user_state WHERE user_id=?", (self.user,)
                    ).fetchone()["revision"],
                    before,
                )

    async def test_missing_task_fields_are_corrected_then_explicitly_applied(self):
        ident = self.proposal()
        with db(write=True) as c:
            row = c.execute("SELECT actions FROM proposals WHERE id=?", (ident,)).fetchone()
            envelope = json.loads(row["actions"])
            envelope["actions"][0]["task"].update(deadline=None, duration_minutes=None)
            c.execute("UPDATE proposals SET actions=? WHERE id=?", (json.dumps(envelope), ident))
        await self.callback("e:0:" + ident)
        await self.callback(self.control("h:m:"))
        await self.callback(self.control("q:m:"))
        await self.drain()
        await self.callback(self.control("h:d:"))
        await self.callback(self.control("q:d:"))
        await self.drain()
        with db() as c:
            self.assertIsNone(
                c.execute("SELECT 1 FROM tasks WHERE user_id=?", (self.user,)).fetchone()
            )
            envelope = json.loads(
                c.execute("SELECT actions FROM proposals WHERE id=?", (ident,)).fetchone()[
                    "actions"
                ]
            )
            self.assertIsNone(envelope["original_values"]["0"]["deadline"])
            self.assertTrue({"duration_minutes", "deadline"} <= set(envelope["corrections"]["0"]))
        await self.callback("a:" + ident)
        await self.drain()
        with db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                1,
            )
